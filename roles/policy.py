"""역할 정책 파일 → 실행 권한 (HYO-305 — 첫 역할 법무). 설계 docs/design/constraints.md §5 · role-legal.md §4.

정책 파일(`roles/<역할>.yaml`)이 경계를 정하고 이 모듈이 그대로 집행한다 — 시스템 프롬프트는 경계가 아니다(규율 1).

- `load` · `validate`: 모르는 칸 · 읽기 아닌 도구 · A3 행동 · max_action을 넘는 행동 · 모르는 엔진/검사 · 실행 루트 밖을 가리키는 glob은 거부
- `stage`: 실행 루트에 파일을 넣는다. 파일마다 부르는 쪽이 출처의 등급을 말하고, `data.inputs` 자리 밖 · 자리 등급과 다름 · 역할 `grades` 밖이면 실행하지 않는다
- `run(keep=)`: 출력과 입력 목록(`inputs.json` — 경로 · 등급 · sha256 · 출처)만 남긴다. 입력 사본은 남기지 않는다
- `claude_cmd`: `claude -p --restricted`(파일 도구를 실행 루트 안으로 가둔다) · `--tools`/`--allowedTools` = 정책 도구만 ·
  `--strict-mcp-config`(MCP 없음) · `--setting-sources ""`(사용자 설정 · hook 안 읽음) · `--no-session-persistence` · `--json-schema`
- `run`: 빈 임시 실행 루트 → `claude -p`(API 키는 env에서 지운다 — 구독으로만) → 결과 모양 · 턴 상한 → 출력 파일 → 정책의 검사 → (keep) 실행 루트 사본

이 실행기는 읽기 전용 역할만 돌린다(법무 · 운영 점검 보고 `roles/ops.yaml` · 운영 진단 · 제안 `roles/ops-diagnose.yaml`) + 웹으로 **찾기만** 하는 역할(`roles/ops-lookup.yaml`, HYO-306 2단계 보강).
- 웹 도구는 `WebSearch`(내장)와 `web_fetch`(우리 MCP 서버 `roles/ops/web_fetch_mcp.py` — https · 허용 도메인 정확히 일치 · 매 redirect hop 검사 · 예산, 정책의 `web:` 칸). `web:` 칸 없이 `web_fetch`는 거부
- **네트워크 도구와 D2 · D3는 한 세션에 두지 않는다** — `validate`가 어느 쪽에서든 거부한다(민감 데이터 + 믿을 수 없는 글 + 밖으로 나가는 요청이 한 곳에 모이는 lethal trifecta를 구조로 끊는다, constraints.md §2-6)
입력 자리(`data.inputs`)의 glob은 조각 수가 같게 맞추되, **맨 끝 조각만** `**`(그 폴더 아래 어떤 깊이든)를 받는다 — `evidence/**` (HYO-306 2단계). 앞 · 가운데 `**`는 거부. 쓰기 · 실행 도구가 필요한 역할(HYO-306 3단계 등)은 그 경계를 정한 뒤 여기를 넓힌다. 웹은 위 두 도구(찾기 전용 · A1)까지만 열었다.
테스트: 찾기 세션 `roles/ops/test_ops_lookup.py`(가짜 CLI `roles/ops/fake_lookup_cli.py` + 고정 응답 웹).
테스트 (운영 역할은 `roles/ops/test_ops.py` — 가짜 CLI `roles/ops/fake_cli.py`): `collector/tests/test_legal_memo.py` — 가짜 CLI `collector/tests/fake_role_cli.py`를 `bin`으로 꽂는다.
"""
import fnmatch
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path, PurePosixPath

import yaml

ROLES = Path(__file__).resolve().parent
REPO = ROLES.parent

READ_TOOLS = ("Read", "Grep", "Glob")
NET_TOOLS = ("WebSearch", "web_fetch")        # 밖으로 나가는 요청이 있는 도구 — D2 · D3와 한 세션에 못 둔다 (아래 validate)
MCP_NAME = "opsweb"                           # web_fetch를 주는 MCP 서버 이름 → 도구 이름 `mcp__opsweb__web_fetch`
WEB_SERVER = ROLES / "ops" / "web_fetch_mcp.py"
GRADES = ("D0", "D1", "D2", "D3")
RISKS = ("A0", "A1", "A2", "A3")
ENGINES = ("claude-cli",)
EFFORTS = ("low", "medium", "high", "xhigh", "max")
STRIP_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")   # 남아 있으면 Claude Code가 API 키로 과금한다 (pipeline/importance/cli_backend.py와 같다)

KEYS = {"role", "title", "persona", "design", "prompt", "schema", "output", "data", "tools", "actions", "max_action", "engine",
        "limits", "approver", "checks"}
OPTIONAL = {"web"}                              # 있어도 없어도 되는 칸 — 웹 도구(web_fetch)를 줄 때만
WEB_KEYS = {"allow_domains", "max_fetches", "max_page_reads", "max_bytes"}
SUBKEYS = {"data": {"grades", "inputs"}, "engine": {"kind", "model", "effort"}, "limits": {"max_turns", "timeout_s", "sessions_per_week"}}


class PolicyError(ValueError):
    """정책 파일이 형식에 맞지 않거나, 실행 루트가 정책 밖이다 — 실행하지 않는다."""


def _check_memo(root):
    path = REPO / "scripts" / "legal" / "check_memo.py"
    spec = importlib.util.spec_from_file_location("radar_check_memo", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.check(str(root))


def _check_report(root):
    from roles.ops import check_report   # 실행 루트의 report.json을 같은 곳의 facts.json과 대 본다 (HYO-306)
    return check_report.check(str(root))


def _check_proposals(root):
    from roles.ops import check_proposals   # proposals.json을 같은 곳의 facts.json · evidence.json · evidence/와 대 본다 (HYO-306 2단계)
    return check_proposals.check(str(root))


def _check_facts(root):
    from roles.ops import check_facts   # found.json을 같은 곳의 lookups.json · web-log.jsonl · web/와 대 본다 (HYO-306 2단계 보강)
    return check_facts.check(str(root))


# 항목 단위 검사(HYO-306 #518): 이 검사들은 오류를 구조 · 안전(전체 실패)과 항목(그 항목만 내림)으로 나눈다. 모듈이 check_items · apply_items · check(post=True)를 낸다.
# 나머지 검사(법무 메모 · 점검 보고)는 예전 그대로 하나라도 걸리면 전체 실패다
ITEM_CHECKS = {"check_proposals": "roles.ops.check_proposals", "check_facts": "roles.ops.check_facts"}

CHECKS = {"check_memo": _check_memo, "check_report": _check_report, "check_proposals": _check_proposals, "check_facts": _check_facts}   # 이름 → 실행 루트를 받아 오류 목록을 돌려주는 함수


def validate(p):
    """정책 dict → 오류 목록 (빈 목록이면 통과)."""
    if not isinstance(p, dict):
        return ["정책이 매핑이 아니다"]
    errs = [f"모르는 칸: {k}" for k in sorted(set(p) - KEYS - OPTIONAL)]
    errs += [f"빠진 칸: {k}" for k in sorted(KEYS - set(p))]
    for k, allowed in SUBKEYS.items():
        v = p.get(k)
        if not isinstance(v, dict):
            errs.append(f"{k}: 매핑이어야 한다")
            continue
        errs += [f"{k}.{x}: 모르는 칸" for x in sorted(set(v) - allowed)]
        errs += [f"{k}.{x}: 빠짐" for x in sorted(allowed - set(v))]
    for k in ("role", "title", "persona", "design", "prompt", "schema", "output", "approver"):
        if k in p and (not isinstance(p[k], str) or not p[k].strip()):
            errs.append(f"{k}: 빈 글자")
    data = p.get("data") if isinstance(p.get("data"), dict) else {}
    grades = data.get("grades") or []
    if not isinstance(grades, list) or not grades or any(g not in GRADES for g in grades):
        errs.append(f"data.grades: {GRADES} 중에서 하나 이상")
    inputs = data.get("inputs") or []
    if not isinstance(inputs, list) or not inputs:
        errs.append("data.inputs: 자리 하나 이상")
    for s in inputs if isinstance(inputs, list) else []:
        if not isinstance(s, dict) or set(s) != {"path", "grade"}:
            errs.append(f"data.inputs: {{path, grade}} 모양이어야 한다 ({s!r})")
            continue
        g = s["path"]
        # `**`는 맨 끝 조각으로만(`evidence/**` — 그 폴더 아래 어떤 깊이든) 받는다. 앞이나 가운데의 `**/…`는 여전히 거부 (HYO-306 2단계)
        if (not isinstance(g, str) or not g or g.startswith("/") or ".." in PurePosixPath(g).parts
                or ("**" in g and (PurePosixPath(g).parts[-1] != "**" or len(PurePosixPath(g).parts) < 2
                                   or any("*" in x for x in PurePosixPath(g).parts[:-1])))
                or ("**" in PurePosixPath(g).parts[-1] and PurePosixPath(g).parts[-1] != "**")):
            errs.append(f"data.inputs: 실행 루트 안의 상대 glob이어야 한다 ({g!r})")
        if s["grade"] not in GRADES:
            errs.append(f"data.inputs {g!r}: 등급은 {GRADES} 중 하나")
        elif isinstance(grades, list) and s["grade"] not in grades:
            errs.append(f"data.inputs {g!r}: 등급 {s['grade']}는 이 역할이 볼 수 없다 (data.grades {grades})")
    tools = p.get("tools")
    if not isinstance(tools, list) or not tools:
        errs.append("tools: 하나 이상")
    else:
        errs += [f"tools: {t!r}는 받지 않는다 — 이 실행기는 읽기 도구 {READ_TOOLS}와 웹 도구 {NET_TOOLS}만" for t in tools if t not in READ_TOOLS + NET_TOOLS]
        net = [t for t in tools if t in NET_TOOLS]
        bad_grades = [g for g in ("D2", "D3") if isinstance(grades, list) and g in grades]
        if net and bad_grades:    # 규율 1 — 어느 쪽에서 봐도 같은 규칙이다: 네트워크 도구가 있는 정책은 D2 · D3를 못 보고, D2 · D3를 보는 정책은 네트워크 도구가 없다
            errs.append(f"tools {net} + data.grades {bad_grades}: 네트워크 도구와 D2 · D3는 한 세션에 둘 수 없다 (세션을 나눈다 — constraints.md §2-6)")
        web = p.get("web")
        if "web_fetch" in tools and web is None:
            errs.append("tools: web_fetch는 정책에 web: 칸(허용 도메인 · 예산)이 있을 때만")
        if web is not None and "web_fetch" not in tools:
            errs.append("web: 칸은 tools에 web_fetch가 있을 때만")
    if p.get("web") is not None:
        w = p["web"]
        if not isinstance(w, dict):
            errs.append("web: 매핑이어야 한다")
        else:
            errs += [f"web.{x}: 모르는 칸" for x in sorted(set(w) - WEB_KEYS)] + [f"web.{x}: 빠짐" for x in sorted(WEB_KEYS - set(w))]
            doms = w.get("allow_domains")
            if not isinstance(doms, list) or not doms or any(not isinstance(d, str) or not d or d != d.lower() or "/" in d or ":" in d or "*" in d or d.startswith(".")
                                                              for d in doms):
                errs.append("web.allow_domains: 소문자 host(정확한 일치) 목록 — 경로 · 포트 · 와일드카드 · 하위 도메인 점 접두는 안 된다")
            for k, lo in (("max_fetches", 1), ("max_page_reads", 0), ("max_bytes", 1000)):
                v = w.get(k)
                if k in w and (not isinstance(v, int) or isinstance(v, bool) or v < lo):
                    errs.append(f"web.{k}: {lo} 이상의 정수")
    mx = p.get("max_action")
    if mx not in RISKS:
        errs.append(f"max_action: {RISKS} 중 하나")
    elif mx == "A3":
        errs.append("max_action: A3는 사람의 일이다 — 정책 파일에 둘 수 없다")
    actions = p.get("actions")
    if not isinstance(actions, dict) or not actions:
        errs.append("actions: 하나 이상")
    else:
        for name, r in actions.items():
            if r not in RISKS:
                errs.append(f"actions.{name}: {RISKS} 중 하나")
            elif r == "A3":
                errs.append(f"actions.{name}: A3는 사람의 일이다")
            elif mx in RISKS and RISKS.index(r) > RISKS.index(mx):
                errs.append(f"actions.{name}: {r} > max_action {mx}")
    eng = p.get("engine") if isinstance(p.get("engine"), dict) else {}
    if eng.get("kind") not in ENGINES:
        errs.append(f"engine.kind: {ENGINES} 중 하나")
    if not isinstance(eng.get("model"), str) or not eng.get("model"):
        errs.append("engine.model: 빈 글자")
    if eng.get("effort") not in EFFORTS:
        errs.append(f"engine.effort: {EFFORTS} 중 하나")
    lim = p.get("limits") if isinstance(p.get("limits"), dict) else {}
    for k, lo in (("max_turns", 1), ("timeout_s", 1), ("sessions_per_week", 0)):
        v = lim.get(k)
        if not isinstance(v, int) or isinstance(v, bool) or v < lo:
            errs.append(f"limits.{k}: {lo} 이상의 정수")
    checks = p.get("checks")
    if not isinstance(checks, list) or not checks:
        errs.append("checks: 하나 이상 — 검사 없이 사람에게 가는 출력은 없다")
    else:
        errs += [f"checks: 모르는 검사 {c!r} (아는 것 {sorted(CHECKS)})" for c in checks if c not in CHECKS]
    return errs


def load(path):
    """정책 파일 → dict (+ `_path` · `_dir` · `_sha256` · `_system` · `_schema`). 형식이 틀리면 PolicyError."""
    path = Path(path)
    if not path.suffix:
        path = ROLES / f"{path}.yaml"
    raw = path.read_bytes()
    p = yaml.safe_load(raw.decode("utf-8"))
    errs = validate(p)
    if errs:
        raise PolicyError(f"{path}: " + " · ".join(errs))
    base = path.parent
    p = dict(p, _path=str(path), _dir=str(base), _sha256=hashlib.sha256(raw).hexdigest())
    p["_system"] = (base / p["prompt"]).read_text(encoding="utf-8")
    p["_schema"] = json.loads((base / p["schema"]).read_text(encoding="utf-8"))
    return p


def _matches(rel, pattern):
    """조각 수가 같고 조각마다 fnmatch — `sources/*.txt`가 `sources/a/b.txt`를 받지 않는다."""
    a, b = PurePosixPath(rel).parts, PurePosixPath(pattern).parts
    if b and b[-1] == "**":                     # `dir/**` — 그 폴더 아래의 어떤 깊이든 (폴더 앞 조각은 fnmatch, 파일 하나 이상)
        return len(a) > len(b) - 1 and all(fnmatch.fnmatchcase(x, y) for x, y in zip(a, b[:-1]))
    return len(a) == len(b) and all(fnmatch.fnmatchcase(x, y) for x, y in zip(a, b))


def slot(policy, rel):
    """상대 경로가 들어가는 정책 자리 {path, grade} — 없으면 None."""
    return next((s for s in policy["data"]["inputs"] if _matches(rel, s["path"])), None)


def outside(policy, root):
    """실행 루트에서 정책 `data.inputs` 자리 밖의 파일 (상대 경로 목록)."""
    root = Path(root)
    rels = sorted(f.relative_to(root).as_posix() for f in root.rglob("*") if f.is_file() or f.is_symlink())
    return [r for r in rels if slot(policy, r) is None]


def stage(policy, root, files):
    """files = {실행 루트 기준 상대 경로: {"text", "grade", "origin"}} → 실행 루트에 쓰고 입력 목록을 돌려준다.

    부르는 쪽이 파일마다 **출처의 등급**을 말한다. 자리 밖 경로 · 자리의 등급과 다른 등급 · 역할의 grades 밖 등급이면 PolicyError —
    D2 파일을 sources/ 이름으로 넣어도 등급에서 걸린다. 등급을 부르는 쪽이 정하는 한계는 데이터 등록부(HYO-180)가 맡을 자리다."""
    root = Path(root)
    manifest = []
    for rel, f in files.items():
        rp = PurePosixPath(rel)
        if rp.is_absolute() or ".." in rp.parts:
            raise PolicyError(f"실행 루트 밖 경로: {rel!r}")
        if not isinstance(f, dict) or not isinstance(f.get("text"), str) or not f.get("grade"):
            raise PolicyError(f"{rel}: 글 · 등급이 없다 — 파일마다 출처의 등급을 말해야 한다")
        s = slot(policy, rel)
        if s is None:
            raise PolicyError(f"정책({policy['role']}) data.inputs 자리 밖의 파일: {rel}")
        if f["grade"] not in policy["data"]["grades"]:
            raise PolicyError(f"{rel}: 등급 {f['grade']}는 역할 {policy['role']}이(가) 볼 수 없다 (grades {policy['data']['grades']})")
        if f["grade"] != s["grade"]:
            raise PolicyError(f"{rel}: 등급 {f['grade']}가 자리 {s['path']}의 등급 {s['grade']}와 다르다")
        p = root / rp
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f["text"], encoding="utf-8")
        data = f["text"].encode("utf-8")
        manifest.append({"path": rel, "grade": f["grade"], "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data),
                         "origin": f.get("origin")})
    bad = outside(policy, root)
    if bad:
        raise PolicyError(f"정책({policy['role']}) data.inputs 자리 밖의 파일: {bad[:5]}")
    return sorted(manifest, key=lambda m: m["path"])


def resolve_bin(bin=None):
    b = bin or os.environ.get("RADAR_CLAUDE_BIN") or shutil.which("claude") or "claude"
    return [sys.executable, b] if str(b).endswith(".py") else [str(b)]


def web_mcp_config(policy, root, extra_env=None):
    """정책 `web:` 칸 → MCP 서버 설정(dict). 서버는 이 env로만 설정된다 — 허용 목록 · 예산 · 실행 루트(저장 위치). extra_env는 시험용(고정 응답 폴더)."""
    w = policy["web"]
    env = {"OPSWEB_ROOT": str(root), "OPSWEB_ALLOW": ",".join(w["allow_domains"]), "OPSWEB_MAX_FETCHES": str(w["max_fetches"]),
           "OPSWEB_MAX_PAGE_READS": str(w["max_page_reads"]), "OPSWEB_MAX_BYTES": str(w["max_bytes"]), **(extra_env or {})}
    return {"mcpServers": {MCP_NAME: {"command": sys.executable, "args": [str(WEB_SERVER)], "env": env}}}


def claude_cmd(policy, bin=None, mcp_config=None):
    """`claude -p` 명령줄. 웹 도구가 있는 정책이면 `mcp_config`(임시 JSON 경로 — 이 서버 하나)를 `--mcp-config`로 건다. 없으면 MCP는 없다(`--strict-mcp-config`)."""
    web = "web_fetch" in policy["tools"]
    tools = ",".join(t for t in policy["tools"] if t != "web_fetch")                  # --tools = 내장 도구만
    allowed = ",".join([*(t for t in policy["tools"] if t != "web_fetch"), *([f"mcp__{MCP_NAME}__web_fetch"] if web else [])])
    eng = policy["engine"]
    cmd = [*resolve_bin(bin), "-p", "--output-format", "json", "--system-prompt", policy["_system"],
           "--json-schema", json.dumps(policy["_schema"], ensure_ascii=False),
           "--restricted", "--tools", tools, "--allowedTools", allowed, "--strict-mcp-config", "--setting-sources", "",
           "--no-session-persistence", "--model", eng["model"], "--effort", eng["effort"], "--permission-mode", "dontAsk"]
    if web:
        cmd += ["--mcp-config", str(mcp_config or "<임시 mcp.json>")]
    return cmd


def child_env():
    env = {k: v for k, v in os.environ.items() if k not in STRIP_ENV}
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def cli_version(bin=None):
    try:
        r = subprocess.run([*resolve_bin(bin), "--version"], capture_output=True, stdin=subprocess.DEVNULL, env=child_env(), timeout=60)
        return (r.stdout or r.stderr).decode("utf-8", "replace").strip()[:80] or "unknown"
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"unknown ({type(e).__name__})"


def _kill(proc):
    try:
        proc.kill()
    except (ProcessLookupError, OSError):
        pass


def run(policy, files, prompt, keep=None, keep_copy=(), bin=None, web_env=None):
    """한 번 실행 → {"status": passed | check_failed | run_failed, "output", "errors", "meta", "kept"}.

    run_failed = 모델 실행이 안 됨(로그인 · 한도 · 시간 · 모양 · 턴 상한) · check_failed = 출력이 검사에 걸림(정상 동작 — 버린 것).
    keep을 주면 그 폴더에 출력 파일 · keep_copy의 입력 · `inputs.json`(입력 목록: 경로 · 등급 · sha256 · 출처)을 남긴다.
    입력 사본(사실 프로필 · 원문)은 남기지 않는다 — 원본이 git에 있으니 해시로 가리킨다(D1 사본이 다른 레포 이력에 퍼지지 않게).
    웹 도구가 있는 정책이면 임시 MCP 설정(실행 루트 밖)을 만들어 걸고, 서버가 실행 루트에 쓴 `web/` · `web-log.jsonl`(웹 원문 = D0)도 keep에 남긴다. web_env는 시험용 서버 env."""
    lim = policy["limits"]
    meta = {"role": policy["role"], "model": policy["engine"]["model"], "effort": policy["engine"]["effort"]}
    out = {"status": "run_failed", "output": None, "errors": [], "meta": meta, "kept": None}
    with tempfile.TemporaryDirectory(prefix=f"radar-role-{policy['role']}-") as td:
        root = Path(td) / "run"
        root.mkdir()
        manifest = stage(policy, root, files)
        meta["inputs"] = [m["path"] for m in manifest]
        mcp = None
        if "web_fetch" in policy["tools"]:
            mcp = Path(td) / "mcp.json"
            mcp.write_text(json.dumps(web_mcp_config(policy, root, web_env), ensure_ascii=False), encoding="utf-8")
        t0 = time.perf_counter()
        proc = subprocess.Popen(claude_cmd(policy, bin, mcp), cwd=root, env=child_env(), stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            so, se = proc.communicate(prompt.encode("utf-8"), timeout=lim["timeout_s"])
        except subprocess.TimeoutExpired:
            _kill(proc)
            proc.communicate()
            so, se = None, b""
            out["errors"] = [f"시간 초과 {lim['timeout_s']}초"]
        meta["seconds"] = round(time.perf_counter() - t0, 1)
        if (root / "web-log.jsonl").is_file():
            meta["web_calls"] = len([x for x in (root / "web-log.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()])
        res = None
        if so is not None:
            try:
                res = json.loads(so.decode("utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError):
                out["errors"] = [f"결과 JSON 아님 (exit {proc.returncode}) {se.decode('utf-8', 'replace')[-300:]}"]
        if isinstance(res, dict):
            meta.update(num_turns=res.get("num_turns"), cost_usd_equiv=res.get("total_cost_usd"),
                        served_model=next(iter(res.get("modelUsage") or {}), None),
                        permission_denials=len(res.get("permission_denials") or []))
            structured = res.get("structured_output")
            if res.get("is_error") or res.get("subtype") != "success":
                out["errors"] = [f"실행 오류: {res.get('subtype')} {str(res.get('result'))[:200]}"]
            elif not isinstance(structured, dict):
                out["errors"] = ["structured_output 없음"]
            elif isinstance(res.get("num_turns"), int) and res["num_turns"] > lim["max_turns"]:
                out["errors"] = [f"턴 {res['num_turns']} > 상한 {lim['max_turns']}"]
            else:
                out["output"] = structured
                (root / policy["output"]).write_text(json.dumps(structured, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
                errs, found = [], {}
                for c in policy["checks"]:
                    if c in ITEM_CHECKS:
                        mod = importlib.import_module(ITEM_CHECKS[c])
                        fatal, items = mod.check_items(root)
                        errs += [f"{c}: {e}" for e in fatal]
                        if items:
                            found[c] = (mod, items)
                    else:
                        errs += [f"{c}: {e}" for e in CHECKS[c](root)]
                if not errs and found:   # 항목 오류만 있다 — 그 항목만 내리고 나머지는 살린다. 내린 뒤 출력을 엄격히 다시 본다(안전망)
                    info = {"downgraded": [], "dropped": []}
                    cur = structured
                    (root / (policy["output"] + ".raw")).write_text(json.dumps(structured, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
                    for c, (mod, items) in found.items():
                        cur, one = mod.apply_items(cur, items)
                        info["downgraded"] += one["downgraded"]
                        info["dropped"] += one["dropped"]
                        (root / policy["output"]).write_text(json.dumps(cur, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
                        errs += [f"{c}(내린 뒤): {e}" for e in mod.check(root, post=True)]
                    out["output"] = cur
                    out["item_errors"] = dict(info, n=len(info["downgraded"]) + len(info["dropped"]))
                out["errors"] = errs
                out["status"] = "check_failed" if errs else "passed"
        if keep:
            keep = Path(keep)
            if keep.exists():
                shutil.rmtree(keep)
            keep.mkdir(parents=True)
            for name in (policy["output"], policy["output"] + ".raw", *keep_copy, *(("web-log.jsonl",) if policy.get("web") else ())):
                if (root / name).is_file():
                    shutil.copy2(root / name, keep / name)
            if policy.get("web") and (root / "web").is_dir():
                shutil.copytree(root / "web", keep / "web")
            (keep / "inputs.json").write_text(json.dumps({"policy": {"role": policy["role"], "sha256": policy["_sha256"]}, "inputs": manifest},
                                                         ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            out["kept"] = str(keep)
    return out
