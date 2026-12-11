"""파이프라인 운영 역할 — 증거 묶음 (HYO-306 2단계). 코드만, 모델 없음. 설계 docs/design/role-ops.md §7.

  python -m roles.ops.evidence --week 2026-W50 --out 폴더 [--snapshots ..] [--last-weekly ..] [--data-dir ..] [--adr ..] [--facts facts.json]

facts.json의 깃발마다 진단에 필요한 **원문**을 골라 `<out>/evidence/` 아래에 복사하고 `<out>/evidence.json`(파일 → 출처 · 등급 · sha256 · 어떤 깃발용 · 잘랐는지)을 만든다.
모델은 이 폴더만 읽는다 — 무엇이 증거로 들어가는지는 코드가 정한다(규율 1). 읽기만 한다(--out 밖에는 아무것도 쓰지 않는다).

등급 (constraints.md §1)
  D1  이 레포 · ADR repo · radar-snapshots · 앱 데이터 폴더의 운영 기록 — 넣는다
  D2  감시 대상 repo(adr/radar-targets.json의 경로, 이 레포 자신은 빼고) 파일 — **검증용으로 좁게만** 넣는다: manifest(requirements*.txt · pyproject.toml · package.json · compose yaml) ·
      그 repo CLAUDE.md의 스택/의존성 절 · LICENSE. 소스 코드 등 나머지는 `withheld`에 이유와 함께 적는다. D2는 `evidence-d2/<repo>/` 아래 따로 두고 `evidence.json`에 grade D2로 적는다 —
      바이트 상한도 따로(MAX_D2_TOTAL). 이 세션에는 네트워크 도구가 없다(정책이 거부 — policy.validate). 인용이 D2에서 왔으면 diagnose.py가 제안에 `d2: true`를 붙인다
  D3  .env · 토큰 · auth.json · 키 파일 — 어떤 경우에도 넣지 않는다. 복사한 글에 키 모양 문자열이 있으면 [가림]으로 바꾼다
크기: 파일당 줄 수 · 줄 길이 · 전체 바이트 상한 — 자르면 evidence.json에 자른 양을 적고, 상한에 걸려 못 넣은 것은 `withheld`(budget)로 적는다.
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import yaml  # noqa: E402

from pipeline.importance import policy as gatepolicy  # noqa: E402   (프리릴리스 판정 — 관문 · detect와 같은 함수)
from registry import facts as factstore  # noqa: E402   (사실 저장소 radar-facts.yaml — RDF 없이 그냥 YAML로 읽는 함수만 쓴다)
from roles.ops import facts as factsmod  # noqa: E402

REPO = factsmod.REPO
MAX_LINES = 160          # 파일당 줄 수
MAX_LINE_CHARS = 600     # 줄당 글자 수
MAX_TOTAL = 400_000      # 증거 전체 바이트 (넘으면 나머지는 withheld: budget)
MAX_D2_TOTAL = 120_000   # D2(감시 대상 repo 파일) 전체 바이트 — D1 상한과 따로 센다
D2_DIR = "evidence-d2"
D2_MAX_FILES = 12        # 감시 대상 repo 하나당 manifest 파일 수
D2_GLOBS = ("requirements*.txt", "pyproject.toml", "package.json", "compose*.yaml", "compose*.yml", "docker-compose*.yaml", "docker-compose*.yml")
D2_SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", ".next", "out"}
D2_STACK_HEAD = re.compile(r"(?i)스택|의존성|dependenc|stack")
D2_LICENSE = ("LICENSE", "LICENSE.md", "LICENSE.txt", "LICENCE", "COPYING")
D2_WHY = "D2 — 이 경로로는 넣지 않는다 (감시 대상 repo는 manifest · 스택 절 · LICENSE만 evidence-d2/ 아래로, 소스 코드는 넣지 않는다)"
CORPUS_LINES = 60        # 수집 코퍼스 항목 본문 줄 수
STREAK_WEEKS = 4         # 출처 고장 앞 주 몇 개를 볼까
FLOW_WINDOW = dt.timedelta(hours=3)
REDACT = "[가림]"
SECRET_RES = [
    re.compile(r"sk-ant-[A-Za-z0-9_\-]{10,}"), re.compile(r"sk-[A-Za-z0-9]{20,}"), re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"), re.compile(r"AKIA[0-9A-Z]{16}"), re.compile(r"xox[abprs]-[A-Za-z0-9\-]{10,}"),
    re.compile(r"AIza[0-9A-Za-z_\-]{30,}"), re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{20,}"),                                                          # 첫 묶음은 남기고 값만 가린다
    re.compile(r"(?i)((?:api_key|api-key|apikey|secret|token|password|passwd)[\"']?\s*[:=]\s*)['\"]?[^\s'\",]{8,}"),
]
D3_NAME = re.compile(r"(?i)(^\.env(\..*)?$|^auth\.json$|token|secret|credential|\.pem$|\.key$|^id_(rsa|ed25519)|^\.netrc$)")
STEP_MODULE = {"collect": "collector.run", "freeze": "collector.snapshot", "health": "collector.health", "tiers": "pipeline.importance",
               "skill": "pipeline.union", "gate": "pipeline.profile_filter", "slots": "pipeline.slots", "interest": "pipeline.interest",
               "feed": "pipeline.detect_feed", "topics": "pipeline.topics", "revisit": "pipeline.revisit_feed",
               "regulation": "collector.regulation.run", "legal": "collector.regulation.memo"}
STEP_HEAD = re.compile(r"^=== (\d{4}-\d\d-\d\dT[\d:]+) python -m (\S+)")


def redact(text):
    n = 0
    for rx in SECRET_RES:
        text, k = rx.subn((lambda m: m.group(1) + REDACT) if rx.groups else REDACT, text)
        n += k
    return text, n


def sha(b):
    return hashlib.sha256(b if isinstance(b, bytes) else b.encode("utf-8")).hexdigest()


def slug(s):
    return re.sub(r"[^\w.\-가-힣]+", "_", s).strip("_")[:90] or "x"


class Env:
    """증거를 모을 곳 — 테스트는 임시 폴더로 바꿔 끼운다."""

    def __init__(self, week, snapshots=None, last_weekly=None, data_dir=None, adr=None, repo=None, today=None):
        self.week = week
        self.today = today or dt.date.today()          # 사실의 유효 · 만료를 가르는 날 — 코드가 정한다(모델이 아니다). 테스트는 바꿔 끼운다
        self.snapshots = Path(snapshots or os.environ.get("RADAR_SNAPSHOT_REPO") or REPO.parent / "radar-snapshots")
        self.last_weekly = Path(last_weekly or REPO / "collector" / "out" / "last-weekly.json")
        # 운영 기록(collector/out · pipeline/out)이 있는 레포 — last-weekly.json이 가리키는 곳. 못 찾으면 이 레포
        guess = self.last_weekly.resolve().parents[2] if len(self.last_weekly.resolve().parents) > 2 else REPO
        self.ops_root = Path(repo) if repo else (guess if (guess / "collector").is_dir() else REPO)
        self.data_dir = Path(data_dir or os.environ.get("RADAR_APP_DATA") or Path.home() / ".decision-radar")
        a = adr or os.environ.get("RADAR_ADR_REPO")
        if not a and os.environ.get("RADAR_ADR_DIR"):
            a = Path(os.environ["RADAR_ADR_DIR"]).parents[1]
        self.adr = Path(a or self.ops_root.parent / "adr")
        # 시점 재현(roles/ops/replay.py)이 바꿔 끼우는 자리 — 정기 실행에서는 기본값 그대로다
        self.manifest_dir = "manifest"         # 우리 쪽 사실 증거를 둘 `evidence/` 아래 폴더 (재현은 실행마다 따로 — 시점이 다르다)
        self.d2_prefix = ""                    # D2 파일 이름 앞에 붙일 것
        self.draft_fallback = None             # (adr 번호, 초안 표 한 줄) → (글, 출처, 종류) | None — cli-runs에 초안 본문이 없을 때

    def d2_roots(self):
        """감시 대상 repo 경로 — 이 레포 자신은 D1이다."""
        try:
            targets = json.loads((self.adr / "radar-targets.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        mine = {self.ops_root.resolve(), REPO.resolve()}
        out = []
        for t in targets if isinstance(targets, list) else []:
            p = (self.ops_root / t.get("path", "")).resolve()
            if p not in mine:
                out.append((t.get("repo"), p))
        return out

    def grade_of(self, path):
        p = Path(path)
        if D3_NAME.search(p.name) or any(D3_NAME.search(x) for x in p.parts[-3:-1] if x.startswith(".env")):
            return "D3"
        rp = p.resolve()
        for _, root in self.d2_roots():
            if rp == root or root in rp.parents:
                return "D2"
        return "D1"


class Builder:
    def __init__(self, out, env):
        self.out, self.env = Path(out), env
        self.files, self.flags, self.items, self.withheld = {}, {}, {}, []
        self.total = 0
        self.total_d2 = 0

    def flag(self, fid):
        return self.flags.setdefault(fid, {"files": [], "withheld": []})

    def withhold(self, fid, what, grade, reason):
        w = {"what": str(what), "grade": grade, "reason": reason, "flag": fid}
        self.withheld.append(w)
        self.flag(fid)["withheld"].append({k: w[k] for k in ("what", "grade", "reason")})

    def add_text(self, fid, dest, text, source, grade="D1", selection=None, max_lines=MAX_LINES, derived=False):
        """증거 글 하나를 evidence/<dest>에 둔다. 돌려주는 값: 그 상대 경로 · 못 넣으면 None."""
        if grade in ("D2", "D3"):
            self.withhold(fid, source, grade, "D3 — 어떤 경우에도 넣지 않는다" if grade == "D3" else D2_WHY)
            return None
        lines = text.splitlines()
        total_lines = len(lines)
        kept = [(ln if len(ln) <= MAX_LINE_CHARS else ln[:MAX_LINE_CHARS - 1] + "…") for ln in lines[:max_lines]]
        body = "\n".join(kept) + "\n"
        body, hidden = redact(body)
        rel = f"evidence/{dest}"
        if rel in self.files:                     # 같은 파일을 다른 깃발도 쓴다
            if fid not in self.files[rel]["flags"]:
                self.files[rel]["flags"].append(fid)
                self.flag(fid)["files"].append(rel)
            return rel
        size = len(body.encode("utf-8"))
        if self.total + size > MAX_TOTAL:
            self.withhold(fid, source, grade, f"budget — 증거 전체 상한 {MAX_TOTAL}바이트")
            return None
        self.total += size
        p = self.out / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
        cut = {"lines_total": total_lines, "lines_kept": len(kept)} if total_lines > len(kept) or any(len(ln) > MAX_LINE_CHARS for ln in lines[:max_lines]) else None
        self.files[rel] = {"source": str(source), "grade": grade, "sha256": sha(body), "bytes": size, "flags": [fid], "selection": selection,
                           "truncated": cut, "redacted": hidden, "derived": derived}
        self.flag(fid)["files"].append(rel)
        return rel

    def add_file(self, fid, dest, path, selection=None, max_lines=MAX_LINES, lines=None):
        """파일을 읽어 증거로 — 등급을 먼저 본다. lines = (시작, 끝) 1부터."""
        path = Path(path)
        g = self.env.grade_of(path)
        if g != "D1":
            self.withhold(fid, path, g, "D3 — 어떤 경우에도 넣지 않는다" if g == "D3" else D2_WHY)
            return None
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            self.flag(fid).setdefault("missing", []).append(str(path))
            return None
        if lines:
            text = "\n".join(text.splitlines()[lines[0] - 1:lines[1]])
        return self.add_text(fid, dest, text, path, "D1", selection, max_lines)

    def add_d2(self, fid, repo, dest, text, source, selection, max_lines=MAX_LINES):
        """감시 대상 repo의 글 하나를 `evidence-d2/<repo>/<dest>`에 둔다(좁은 D2). D3 이름 · 키 모양 글자는 여기서도 걸린다. 못 넣으면 None."""
        if D3_NAME.search(Path(dest).name):
            self.withhold(fid, source, "D3", "D3 — 어떤 경우에도 넣지 않는다")
            return None
        rel = f"{D2_DIR}/{slug(repo)}/{dest}"
        if rel in self.files:
            if fid not in self.files[rel]["flags"]:
                self.files[rel]["flags"].append(fid)
                self.flag(fid)["files"].append(rel)
            return rel
        lines = text.splitlines()
        kept = [(ln if len(ln) <= MAX_LINE_CHARS else ln[:MAX_LINE_CHARS - 1] + "…") for ln in lines[:max_lines]]
        body, hidden = redact("\n".join(kept) + "\n")
        size = len(body.encode("utf-8"))
        if self.total_d2 + size > MAX_D2_TOTAL:
            self.withhold(fid, source, "D2", f"budget — D2 전체 상한 {MAX_D2_TOTAL}바이트")
            return None
        self.total_d2 += size
        p = self.out / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
        cut = {"lines_total": len(lines), "lines_kept": len(kept)} if len(lines) > len(kept) or any(len(ln) > MAX_LINE_CHARS for ln in lines[:max_lines]) else None
        self.files[rel] = {"source": str(source), "grade": "D2", "sha256": sha(body), "bytes": size, "flags": [fid], "selection": selection,
                           "truncated": cut, "redacted": hidden, "derived": False}
        self.flag(fid)["files"].append(rel)
        return rel

    def add_d2_repo(self, fid, iid, repo, root):
        """감시 대상 repo 하나에서 manifest · CLAUDE.md 스택 절 · LICENSE만 → 넣은 상대 경로 목록. 나머지는 withheld로 적는다."""
        root = Path(root)
        got = []
        for f in d2_manifests(root):
            try:
                text = f.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            rel = f.relative_to(root).as_posix()
            got.append(self.add_d2(fid, repo, self.env.d2_prefix + slug(rel), text, f, f"감시 대상 {repo}의 manifest `{rel}` — 의존성 검증용"))
        stack = d2_stack_sections(root)
        if stack:
            got.append(self.add_d2(fid, repo, self.env.d2_prefix + "CLAUDE-md-stack.md", stack, root / "CLAUDE.md", f"감시 대상 {repo}의 CLAUDE.md 중 스택 · 의존성 절만", 260))
        lic = next((root / n for n in D2_LICENSE if (root / n).is_file()), None)
        if lic:
            got.append(self.add_d2(fid, repo, self.env.d2_prefix + "LICENSE", lic.read_text(encoding="utf-8", errors="replace"), lic, f"감시 대상 {repo}의 LICENSE (앞부분)", 40))
        self.withhold(fid, f"{iid}: {root} 소스 코드 · 그 밖의 파일", "D2", "D2 — 좁게 넣는다: manifest · CLAUDE.md 스택 절 · LICENSE만 (소스 코드는 넣지 않는다)")
        return [g for g in got if g]

    def add_json(self, fid, dest, obj, source, selection=None, max_lines=MAX_LINES):
        return self.add_text(fid, dest, json.dumps(obj, ensure_ascii=False, indent=1) + "\n", source, "D1", selection, max_lines, derived=True)

    def add_context(self, fid, dest, path, needles, around=8, selection=None):
        """파일에서 낱말이 나오는 줄 부근(±around)만 — 못 찾으면 앞 40줄."""
        try:
            lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            self.flag(fid).setdefault("missing", []).append(str(path))
            return None
        hit = [i for i, ln in enumerate(lines) if any(n and n in ln for n in needles)]
        keep = sorted({j for i in hit for j in range(max(0, i - around), min(len(lines), i + around + 1))}) or list(range(min(40, len(lines))))
        text = "\n".join(f"{j + 1}: {lines[j]}" for j in keep)
        return self.add_text(fid, dest, text, path, self.env.grade_of(path), selection or f"{needles} 부근 ±{around}줄 (줄 번호를 앞에 붙임)")


def d2_manifests(root):
    """감시 대상 repo에 **실제 있는** manifest — 루트와 한 단계 아래 폴더(infra/ 등). 파일 수 상한."""
    root = Path(root)
    bases = [root]
    if root.is_dir():
        bases += sorted(d for d in root.iterdir() if d.is_dir() and d.name not in D2_SKIP_DIRS and not d.name.startswith("."))
    out = []
    for base in bases:
        for g in D2_GLOBS:
            for f in sorted(base.glob(g)):
                if f.is_file() and f not in out:
                    out.append(f)
    return out[:D2_MAX_FILES]


def d2_stack_sections(root):
    """CLAUDE.md에서 제목이 스택 · 의존성인 절만(다음 같은 · 높은 단계 제목 앞까지). 없으면 None."""
    try:
        lines = (Path(root) / "CLAUDE.md").read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    heads = [(i, len(m.group(1)), m.group(2)) for i, ln in enumerate(lines) for m in [re.match(r"^(#{1,6})\s+(.*)$", ln)] if m]
    keep = []
    for k, (i, lvl, title) in enumerate(heads):
        if not D2_STACK_HEAD.search(title) or any(a <= i < b for a, b in keep):
            continue
        end = next((j for j, l2, _ in heads[k + 1:] if l2 <= lvl), len(lines))
        keep.append((i, end))
    return "\n\n".join("\n".join(lines[a:b]).rstrip() for a, b in keep) or None


# ── 원문 고르기 ──────────────────────────────────────────────────────

def week_sections(log_path, week, tz=None):
    """last-weekly-steps.log → 그 주 구간 [(시각, 모듈, 글)] — `=== <시각> python -m <모듈> …`로 나뉜다."""
    try:
        text = Path(log_path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    start, end = factsmod.week_bounds(week, tz)
    secs, cur = [], None
    for ln in text.splitlines():
        m = STEP_HEAD.match(ln)
        if m:
            cur = [m.group(1), m.group(2), [ln]]
            secs.append(cur)
        elif cur is not None:
            cur[2].append(ln)
    out = []
    for t, mod, body in secs:
        at = dt.datetime.fromisoformat(t).replace(tzinfo=start.tzinfo)
        if start <= at < end:
            out.append((t, mod, "\n".join(body)))
    return out


def gate_error_lines(path):
    out = []
    try:
        for i, ln in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
            try:
                d = json.loads(ln)
            except ValueError:
                continue
            if isinstance(d, dict) and (d.get("error") or d.get("type") not in (None, "llm_call")):
                out.append(f"{i}: {ln}")
    except OSError:
        return None
    return out


def chain_evidence(b, fl, facts):
    env, week = b.env, facts["week"]
    name = fl["id"].split(":", 1)[1]
    if name == "missing":
        return
    secs = week_sections(env.ops_root / "collector" / "out" / "last-weekly-steps.log", week)
    mod = STEP_MODULE.get(name)
    if secs is None:
        b.flag(fl["id"]).setdefault("missing", []).append(str(env.ops_root / "collector/out/last-weekly-steps.log"))
    else:
        hit = [s for s in secs if mod and s[1] == mod] or (secs[-1:] if name == "publish" else [])
        if not hit:
            b.flag(fl["id"]).setdefault("notes", []).append(f"사슬 로그에 그 주 {name} 단계 구간이 없다")
        for t, m, body in hit:
            b.add_text(fl["id"], f"chain/{slug(name)}-step-log.txt", body, env.ops_root / "collector/out/last-weekly-steps.log", "D1",
                       f"{week} 구간 `=== {t} python -m {m}` (그 단계 한 구간)")
    if name == "gate":
        errs = gate_error_lines(env.ops_root / "pipeline" / "out" / week / "gate-calls.jsonl")
        if errs is None:
            b.flag(fl["id"]).setdefault("missing", []).append(str(env.ops_root / "pipeline/out" / week / "gate-calls.jsonl"))
        else:
            b.add_text(fl["id"], "chain/gate-call-errors.jsonl", "\n".join(errs) or "(error 줄 없음)", env.ops_root / "pipeline/out" / week / "gate-calls.jsonl",
                       "D1", "error가 있는 줄만 (앞에 줄 번호)")


def health_evidence(b, fl, facts):
    env, week = b.env, facts["week"]
    key = fl["id"][len("source:"):]
    if key == "missing":
        return
    cur = env.snapshots / week / "source-health.json"
    try:
        doc = json.loads(cur.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        b.flag(fl["id"]).setdefault("missing", []).append(str(cur))
        return
    prob = next((p for p in doc.get("problems") or [] if p.get("key") == key), None)
    if prob is None:
        return
    b.add_json(fl["id"], f"source/{slug(key)}-health.json", prob, cur, f"source-health.json의 problems 중 {key} 항목 전체")
    # 앞 주 같은 출처 상태 (streak)
    y, w = int(week[:4]), int(week[-2:])
    mon = dt.date.fromisocalendar(y, w, 1)
    hist = []
    for k in range(1, STREAK_WEEKS + 1):
        d = mon - dt.timedelta(days=7 * k)
        wk = f"{d.isocalendar()[0]}-W{d.isocalendar()[1]:02d}"
        try:
            pd = json.loads((env.snapshots / wk / "source-health.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            hist.append({"week": wk, "file": False})
            continue
        pp = next((p for p in pd.get("problems") or [] if p.get("key") == key), None)
        hist.append({"week": wk, "file": True, "problem": bool(pp), "reasons": pp.get("reasons") if pp else None, "evidence": pp.get("evidence") if pp else None})
    b.add_json(fl["id"], f"source/{slug(key)}-history.json", {"key": key, "weeks": hist}, env.snapshots / "<앞 주>/source-health.json",
               f"앞 {STREAK_WEEKS}주의 같은 항목 (코드가 만든 요약)")
    kind, name = prob.get("kind"), prob.get("name") or ""
    code = env.ops_root / "collector" / "sources" / f"{name}.py"
    if kind == "source" and code.is_file():
        b.add_file(fl["id"], f"source/{slug(name)}-collector.py", code, f"그 출처의 수집 코드 collector/sources/{name}.py")
    needles = [name] if kind == "source" else [(prob.get("url") or key.split(":", 1)[-1])]
    for cfg in ("vendors.yaml", "pool.yaml", "source-health.yaml"):
        if (env.ops_root / "collector" / cfg).is_file():
            b.add_context(fl["id"], f"source/{slug(name or key)}-{cfg}", env.ops_root / "collector" / cfg, needles)
    secs = week_sections(env.ops_root / "collector" / "out" / "last-weekly-steps.log", week) or []
    for t, m, body in secs:
        if m == "collector.run":
            b.add_text(fl["id"], f"source/{slug(name or key)}-collect-log.txt", body, env.ops_root / "collector/out/last-weekly-steps.log", "D1",
                       f"{week} 구간 `=== {t} python -m {m}` (수집 단계 한 구간)")


def runs_by_seq(loaded):
    return {seq: doc for seq, doc in loaded["rows"]}


def cli_runs(env, doc, nxt_at=None, tz=None):
    """그 실행 시간대(실행 시각 ~ 다음 실행 · 3시간)의 `~/.decision-radar/cli-runs/*/result.json` → [(폴더, result)]."""
    root = env.data_dir / "cli-runs"
    if not root.is_dir():
        return []
    tz = tz or dt.datetime.now().astimezone().tzinfo
    t0 = factsmod._at(doc.get("at"), tz)
    if not t0:
        return []
    t1 = min(t0 + FLOW_WINDOW, nxt_at) if nxt_at else t0 + FLOW_WINDOW
    out = []
    for d in sorted(root.iterdir()):
        try:
            r = json.loads((d / "result.json").read_text(encoding="utf-8"))
            st = dt.datetime.strptime(r["started"], "%Y-%m-%dT%H:%M:%S%z")
        except (OSError, ValueError, KeyError):
            continue
        if t0 - dt.timedelta(minutes=2) <= st < t1:
            out.append((d, r))
    return out


def next_run_at(loaded, seq, tz):
    """이 실행(seq) 다음에 시작한 실행의 시각 중 가장 이른 것 — 실행 시간대의 끝. seq 순서가 아니라 시각 순서로 본다."""
    me = factsmod._at(dict(loaded["rows"]).get(seq, {}).get("at"), tz)
    ts = [t for t in (factsmod._at(doc.get("at"), tz) for s, doc in loaded["rows"]) if t and me and t > me]
    return min(ts) if ts else None


def run_evidence(b, fl, facts, loaded):
    env = b.env
    sec, key = fl["id"].split(":", 1)
    parts = key.split(":")
    if len(parts) < 2 or not parts[0].isdigit():
        return
    seq, kind = int(parts[0]), parts[1]
    doc = runs_by_seq(loaded).get(seq)
    if doc is None:
        return
    keep = {k: v for k, v in doc.items() if k not in ("drafts", "verdicts")}
    b.add_json(fl["id"], f"run/{seq}-run.json", {**keep, "drafts_n": len(doc.get("drafts") or []), "verdicts_n": len(doc.get("verdicts") or [])},
               f"{loaded['where']} seq {seq}", f"앱 실행 기록 한 건 전체 (초안 · verdicts 목록 빼고 개수만) — {loaded['state']}")
    tz = dt.datetime.now().astimezone().tzinfo
    bad = [(d, r) for d, r in cli_runs(env, doc, next_run_at(loaded, seq, tz), tz)
           if r.get("ok") is False or r.get("is_error") or r.get("subtype") not in (None, "success")]
    for d, r in bad[:6]:
        b.add_json(fl["id"], f"run/{seq}-cli-{slug(d.name)}.json", r, d / "result.json", "그 실행 시간대에 실패한 `claude -p` 호출의 result.json")
    if not bad:
        b.flag(fl["id"]).setdefault("notes", []).append("그 실행 시간대에 실패로 남은 cli-runs 호출이 없다")


def legal_evidence(b, fl, facts):
    env, week = b.env, facts["week"]
    key = fl["id"].split(":", 1)[1]
    if key == "missing":
        return
    if key.endswith(":rc"):
        t, k = key.split(":")[0], key.split(":")[1]
        src = env.snapshots / "regulation" / week / "index.json"
        try:
            tg = json.loads(src.read_text(encoding="utf-8")).get("targets", {}).get(t, {}).get(k)
        except (OSError, ValueError):
            b.flag(fl["id"]).setdefault("missing", []).append(str(src))
            return
        b.add_json(fl["id"], f"legal/{slug(t)}-{slug(k)}-regulation.json", tg, src, f"regulation/{week}/index.json의 {t}/{k} 항목")
        return
    src = env.snapshots / "legal" / week / "index.json"
    try:
        doc = json.loads(src.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        b.flag(fl["id"]).setdefault("missing", []).append(str(src))
        return
    memos = [m for m in doc.get("memos") or [] if isinstance(m, dict) and f"{m.get('target')}:{m.get('law')}:" in key + ":"]
    if memos:
        for i, m in enumerate(memos):
            b.add_json(fl["id"], f"legal/{slug(key)}-{i}-memo.json", m, src, f"legal/{week}/index.json의 memos 중 이 메모 항목")
    else:
        b.add_json(fl["id"], f"legal/{slug(key)}-index.json", {k: v for k, v in doc.items() if k not in ("memos", "listed")}, src,
                   "legal/<주>/index.json의 머리 (memos · listed 목록은 뺌)")


# ── 초안 사전 분류 (note: detect N건) ────────────────────────────────

OPS_MANIFESTS = ("requirements.txt", "product/requirements.txt", "arena/requirements.txt", "registry/requirements.txt", "desktop/package.json", "infra/compose.yaml")
ADR_STATE_FILES = ("radar-slots.yaml", "radar-technologies.yaml")


def manifest_files(env):
    """우리 쪽 사실 — 이 레포 manifest · CLAUDE.md 스택 절 · ADR repo 자리 · 기술 분류."""
    root = env.ops_root
    out = []
    for g in OPS_MANIFESTS:
        if (root / g).is_file():
            out.append((f"{env.manifest_dir}/" + slug(g), root / g, None))
    for n in ADR_STATE_FILES:
        if (env.adr / n).is_file():
            out.append((f"{env.manifest_dir}/" + n, env.adr / n, None))
    return out


def claude_md_stack(root):
    try:
        text = (Path(root) / "CLAUDE.md").read_text(encoding="utf-8")
    except OSError:
        return None
    dev = re.search(r"^작업 기기는.*$", text, re.M)                  # 실행 기기 한 줄 (M1 Mac) — gpu_only 판단의 우리 쪽 사실
    m = re.search(r"^## 스택 · 평가셋 · 알려진 병목.*?(?=^### 평가셋)", text, re.S | re.M)
    # 「알려진 병목」 절은 뺀다 — 지난 초안이 왜 기각됐는지의 사람 말이 들어 있어, 넣으면 사전 분류가 아니라 답 베끼기가 된다(과거 데이터 확인도 무력해진다)
    parts = [x.group(0) for x in (dev, m) if x]
    return "\n\n".join(parts) if parts else None


ITEM_DROP = ("fingerprint", "stack", "lifecycle", "export", "updated")


def item_view(doc):
    """항목 yaml → 사전 분류에 쓰는 부분. 사람의 결정(history의 by: human) · 닫힘 상태는 뺀다 — 분류는 사람이 결정하기 전 것이다."""
    d = {k: v for k, v in doc.items() if k not in ITEM_DROP}
    d["history"] = [h for h in doc.get("history") or [] if h.get("by") != "human"]
    return d


def find_item_yamls(env, doc):
    """run 문서의 초안마다 ADR repo `.radar/items/*.yaml` — adr 번호와 created(실행 시각)가 같은 것."""
    idir = env.adr / ".radar" / "items"
    out = {}
    if not idir.is_dir():
        return out
    for p in sorted(idir.glob("*.yaml")):
        try:
            if str(doc.get("at")) not in p.read_text(encoding="utf-8")[:2000]:
                continue
            y = yaml.safe_load(p.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError):
            continue
        if isinstance(y, dict) and y.get("created") == doc.get("at"):
            out[str(y.get("adr"))] = (p, y)
    return out


def corpus_items(env, week, ids):
    """항목 yaml의 sources(id, 끝에 `#앵커`가 붙을 수 있다) → 그 주 코퍼스의 소식 {sources의 id: 소식}."""
    want = {i: i.split("#", 1)[0] for i in ids}
    found = {}
    try:
        with open(env.snapshots / week / "items.jsonl", encoding="utf-8") as f:
            for ln in f:
                if '"id"' in ln and any(w in ln[:500] for w in want.values()):
                    d = json.loads(ln)
                    for i, w in want.items():
                        if d.get("id") == w:
                            found[i] = d
    except OSError:
        pass
    return found


KNOWN_FACTS = "known-facts.json"
FACT_VALID_KEYS = ("@id", "about", "technology", "claim", "source", "quote", "checked", "validUntil", "foundBy")
FACT_EXPIRED_KEYS = ("@id", "about", "claim", "source", "validUntil")      # 만료 사실은 인용 근거가 아니다 — quote는 넣지 않는다


def known_facts(env):
    """ADR repo radar-facts.yaml → 진단에 보여 줄 「이미 아는 사실」 (D1) 또는 None(파일이 없다). 오늘 날짜로 **코드가** 유효 · 만료로 가른다.
    파일이 검사(registry/facts.py 코드 검사)에 걸리면 반쯤 맞는 사실을 쓰지 않는다 — valid · expired를 비우고 errors에 적는다. 파일 모양: errors · valid · expired 순서(만료가 끝 — check_proposals가 줄로 가른다)."""
    p = env.adr / factstore.FACT_FILE
    if not p.is_file():
        return None
    doc, err = factstore.read_doc(p)
    errs = [err] if err else factstore.code_errors(doc)
    valid, expired = [], []
    if not errs:
        v, x = factstore.split_by_date(doc, env.today)
        valid = [{k: e[k] for k in FACT_VALID_KEYS if k in e} for e in v]
        expired = [{k: e[k] for k in FACT_EXPIRED_KEYS if k in e} for e in x]
    return {"today": env.today.isoformat(), "source": f"ADR repo {factstore.FACT_FILE}", "errors": errs,
            "how_to_read": "valid는 근거로 인용해도 된다(quote는 그 출처 원문의 글자 그대로). expired는 근거가 아니다 — 필요하면 lookups로 다시 찾을 질문을 낸다",
            "valid": valid, "expired": expired}


def triage_evidence(b, fl, facts, loaded):
    env = b.env
    seq = int(fl["id"].split(":")[1])
    doc = runs_by_seq(loaded).get(seq)
    if not doc:
        return
    fid = fl["id"]
    ctx = {"summary": doc.get("summary"), "excluded": [{k: (str(v)[:200]) for k, v in x.items()} for x in (doc.get("excluded") or [])[:40]]}
    b.add_json(fid, f"triage/run-{seq}-context.json", ctx, f"{loaded['where']} seq {seq}", "그 실행의 요약 줄과 건너뛴 항목(이유 포함, 앞 40건)")
    for dest, p, sel in manifest_files(env):
        b.add_file(fid, dest, p, sel or "우리 쪽 사실 — 전체 (줄 상한 안에서)", max_lines=260)
    stack = claude_md_stack(env.ops_root)
    if stack:
        b.add_text(fid, f"{env.manifest_dir}/CLAUDE-md-stack.md", stack, env.ops_root / "CLAUDE.md", "D1", "CLAUDE.md의 「작업 기기」 줄 · 「스택」 절(평가셋 앞까지). 「알려진 병목」 절은 뺀다", 260)
    drafts = [x for x in doc.get("drafts") or [] if isinstance(x, dict)]
    ymap = find_item_yamls(env, doc)
    tz = dt.datetime.now().astimezone().tzinfo
    runs = cli_runs(env, doc, next_run_at(loaded, seq, tz), tz)
    table = []
    for dr in drafts:
        adr = str(dr.get("adr"))
        path, y = ymap.get(adr, (None, None))
        iid = (y or {}).get("id") or f"adr-{adr}"
        table.append({"item": iid, "adr": adr, "title": dr.get("title"), "technology": dr.get("technology"),
                      "tech_id": ((y or {}).get("tech_proposal") or {}).get("id"), "broader": ((y or {}).get("tech_proposal") or {}).get("broader"),
                      "sources": (y or {}).get("sources")})
    b.add_json(fid, f"triage/run-{seq}-drafts.json", table, f"{loaded['where']} seq {seq} + ADR repo .radar/items", "같은 실행의 초안 표 (같은 계열 · 겹침을 대 보라고, 코드가 만든 요약)")
    kf = known_facts(env)
    kf_rel = None
    if kf is not None:      # 이미 아는 사실 — 모든 초안 분류에서 보인다 (유효는 근거 · 만료는 다시 찾을 대상)
        kf_rel = b.add_json(fid, KNOWN_FACTS, kf, env.adr / factstore.FACT_FILE,
                            f"ADR repo {factstore.FACT_FILE} — 오늘({env.today.isoformat()}) 기준으로 코드가 유효 · 만료로 나눴다 (만료 칸에는 quote가 없다)", max_lines=400)
    for dr in drafts:
        adr = str(dr.get("adr"))
        path, y = ymap.get(adr, (None, None))
        iid = (y or {}).get("id") or f"adr-{adr}"
        files = [kf_rel] if kf_rel else []
        if y:
            files.append(b.add_json(fid, f"triage/{iid}/item.json", item_view(y), path,
                                    "항목 yaml — fingerprint · stack · 닫힘 상태 · 사람의 결정은 뺐다 (분류는 사람이 정하기 전 것)"))
        body = next(((d, r) for d, r in runs if r.get("agent") == "detect-draft" and (r.get("structured_output") or {}).get("title") == dr.get("title")), None)
        draft_source = None
        if body:
            draft_source = "cli-runs"
            files.append(b.add_json(fid, f"triage/{iid}/draft.json", body[1].get("structured_output"), body[0] / "result.json", "초안 본문 — 초안 작성 호출의 structured_output"))
            files.append(b.add_file(fid, f"triage/{iid}/draft-prompt.txt", body[0] / "seen.txt", "초안 작성 호출이 받은 후보 · 소식 · 관련 ADR (seen.txt)", max_lines=40))
        else:
            fb = env.draft_fallback(adr, dr) if env.draft_fallback else None
            if fb:       # 시점 재현 — (글, 출처, 종류): ADR repo에 처음 커밋된 판 · 닫힌 PR의 파일(detect가 쓴 초안, 사람이 고치기 전)
                draft_source = fb[2]
                files.append(b.add_text(fid, f"triage/{iid}/draft.md", fb[0], fb[1], "D1", f"초안 본문 — {fb[2]} (detect가 쓴 초안, 사람이 고치기 전)", 200))
            else:
                b.flag(fid).setdefault("notes", []).append(f"{iid}: 초안 본문(cli-runs detect-draft)을 못 찾았다")
        cit = corpus_items(env, doc.get("input") or facts["week"], (y or {}).get("sources") or [])
        code_rule = None
        for sid, c in cit.items():
            keep = {k: c.get(k) for k in ("id", "title", "url", "created_at", "meta")}
            text = (c.get("text") or "")
            rel = b.add_text(fid, f"triage/{iid}/source-{slug(sid)}.txt", json.dumps(keep, ensure_ascii=False, indent=1) + "\n--- 본문 ---\n" + text,
                             env.snapshots / (doc.get("input") or facts["week"]) / "items.jsonl", "D1", "수집 코퍼스의 그 소식(id로 찾음) — 본문 앞부분", CORPUS_LINES + 20, derived=True)
            files.append(rel)
            if rel and code_rule is None and gatepolicy.is_prerelease_item(c):
                code_rule = prerelease_rule(c, rel)
        for aff in ((y or {}).get("scope") or {}).get("affected") or []:
            repo = aff.get("repo")
            for name, root in env.d2_roots():
                if name == repo:
                    files += b.add_d2_repo(fid, iid, repo, root)     # 좁은 D2 — manifest · 스택 절 · LICENSE만. 나머지는 withheld로 적힌다
        b.items[iid] = {"adr": adr, "run_seq": seq, "draft_source": draft_source, "files": [f for f in files if f]}
        if code_rule:
            b.items[iid]["code_rule"] = code_rule


def prerelease_rule(item, rel):
    """코드가 정하는 프리릴리스 기각 후보 (규율 1) — 관문 · detect와 같은 판정 `pipeline.importance.policy.is_prerelease_item`
    (llama.cpp 빌드 번호는 GitHub 표시를 안 본다 — HYO-298 #521). 근거 인용은 증거 파일에 실제로 있는 글자: GitHub 표시 줄 또는 태그."""
    meta = item.get("meta") or {}
    tag = gatepolicy.item_tag(item)
    quote = '"prerelease": true' if meta.get("prerelease") is True else f'"tag": "{tag}"'
    return {"rule": "prerelease", "reasons": [{"quote": quote, "file": rel}], "why": f"태그 {tag!r} — 프리릴리스(코드 판정)"}


def write_evidence(b, week, out, extra=None):
    """Builder가 모은 것 → `evidence.json`을 쓰고 돌려준다 (build와 시점 재현이 같이 쓴다)."""
    ev = {"version": 1, "week": week,
          "limits": {"max_lines": MAX_LINES, "max_line_chars": MAX_LINE_CHARS, "max_total_bytes": MAX_TOTAL, "max_d2_bytes": MAX_D2_TOTAL},
          "totals": {"files": len(b.files), "bytes": b.total + b.total_d2, "d1_bytes": b.total, "d2_bytes": b.total_d2},
          "files": dict(sorted(b.files.items())), "flags": b.flags, "items": b.items, "withheld": b.withheld}
    ev.update(extra or {})
    (Path(out) / "evidence.json").write_text(json.dumps(ev, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return ev


def build(week, out, env=None, facts=None, loaded=None):
    """증거 묶음을 out에 만든다 → evidence dict. facts 없으면 모은다."""
    env = env or Env(week)
    out = Path(out)
    if facts is None:
        facts = factsmod.collect(week, env.snapshots, env.last_weekly, env.data_dir, loaded=loaded)
    loaded = loaded or factsmod.load_runs(env.data_dir)
    for d in ("evidence", D2_DIR):
        if (out / d).exists():
            shutil.rmtree(out / d)
    out.mkdir(parents=True, exist_ok=True)
    b = Builder(out, env)
    order = {"fault": 0, "gap": 1, "note": 2}
    for fl in sorted(facts["flags"], key=lambda x: order.get(x["level"], 3)):
        b.flag(fl["id"])
        sec = fl["section"]
        try:
            if sec == "chain":
                chain_evidence(b, fl, facts)
            elif sec == "source":
                health_evidence(b, fl, facts)
            elif sec in ("detect", "revisit") and fl["id"].count(":") >= 2:
                if fl["id"].endswith(":drafts"):
                    triage_evidence(b, fl, facts, loaded)
                elif fl["level"] == "fault":
                    run_evidence(b, fl, facts, loaded)
            elif sec == "legal":
                legal_evidence(b, fl, facts)
        except Exception as e:  # noqa: BLE001 — 한 깃발의 증거 실패가 묶음 전체를 막지 않는다. 사실로 남긴다
            b.flag(fl["id"]).setdefault("notes", []).append(f"증거 모으기 오류: {type(e).__name__}: {str(e)[:120]}")
    return write_evidence(b, week, out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--week", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--snapshots")
    ap.add_argument("--last-weekly")
    ap.add_argument("--data-dir")
    ap.add_argument("--adr", help="ADR repo 폴더")
    a = ap.parse_args(argv)
    env = Env(a.week, a.snapshots, a.last_weekly, a.data_dir, a.adr)
    ev = build(a.week, a.out, env)
    print(f"증거 {ev['totals']['files']}개 · {ev['totals']['bytes']}바이트 · 못 넣은 것 {len(ev['withheld'])} · 항목 {len(ev['items'])}")
    for fid, v in ev["flags"].items():
        print(f"  {fid}: 파일 {len(v['files'])} · withheld {len(v['withheld'])}" + (f" · 없음 {v['missing']}" if v.get("missing") else "")
              + (f" · {v['notes']}" if v.get("notes") else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
