"""Codex 스위치(`RADAR_AGENT=codex`, HYO-275 1단계) 오프라인 테스트 — 실제 모델 · 실제 codex를 부르지 않는다 (가짜 codex = fake_codex_auto.py).

  python pipeline/tests/test_codex_env.py

- 기본(스위치 없음)은 예전과 같다: 기본값 · `--dry-run` 출력 · `claude -p` 명령줄(자리 · 관심사) · plist 환경
- `RADAR_AGENT=codex`: 관문 · 주간 등급 · 자리 질의 · 관심사 질의가 `codex exec`로 돈다 — 단계별 지정이 스위치보다 먼저
- 모델 `default`는 `-m`을 뺀다 · `--output-schema`는 strict 모양으로 바뀌어 간다(실제 API가 거부하는 모양을 가짜가 거부한다)
- 맥 예약 `--check` · plist의 codex 갈래, AGENTS.md가 공개 사본 목록에 있고 개인 이름이 없다
"""
import contextlib
import io
import json
import os
import plistlib
import sys
import tempfile
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import argparse  # noqa: E402

import test_interest  # noqa: E402
import test_slots  # noqa: E402
from collector import schedule_mac, weekly  # noqa: E402
from pipeline import agent, interest, slots  # noqa: E402
from pipeline.importance import cli as cli_mod  # noqa: E402
from pipeline.importance import codex_backend, backends  # noqa: E402
from pipeline.importance.backends import NewsQuery, TechQuery  # noqa: E402

FAKE = str(REPO / "pipeline" / "tests" / "fake_codex_auto.py")
SWITCH_KEYS = ("RADAR_AGENT", "RADAR_CODEX_MODEL", "RADAR_CODEX_BIN", "RADAR_GATE", "RADAR_SLOTS_ENGINE", "RADAR_INTEREST_ENGINE",
               "RADAR_SLOTS_MODEL", "RADAR_INTEREST_MODEL", "RADAR_CLAUDE_BIN", "RADAR_ENV_FILE", "RADAR_FAKE_CODEX_LOG", "RADAR_FAKE_CODEX_FAIL",
               "OPENAI_API_KEY", "CODEX_API_KEY", "ANTHROPIC_API_KEY", "RADAR_TIERS", "RADAR_STACK_EXTRA", "RADAR_TARGETS")


@contextlib.contextmanager
def env(**kv):
    """SWITCH_KEYS를 모두 지운 뒤 kv만 둔다 — 개발 기기의 셸 · .env가 테스트에 새지 않게 (RADAR_ENV_FILE은 빈 파일로)."""
    old = {k: os.environ.get(k) for k in SWITCH_KEYS}
    for k in SWITCH_KEYS:
        os.environ.pop(k, None)
    with tempfile.TemporaryDirectory() as d:
        os.environ["RADAR_ENV_FILE"] = str(Path(d) / "empty.env")
        Path(d, "empty.env").write_text("", encoding="utf-8")
        for k, v in kv.items():
            os.environ[k] = v
        try:
            yield Path(d)
        finally:
            for k, v in old.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)


def read_log(p):
    return [json.loads(x) for x in Path(p).read_text(encoding="utf-8").splitlines() if x.strip()]


def dry(env_dict, *argv):
    a = argparse.Namespace(start="collect", week="2026-W50", gate=None, no_push=True, dry_run=True)
    for k, v in zip(("gate",), argv):
        a.gate = v
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        weekly.dry_run(a, env=env_dict, root=Path("/r/jhs-decisions"))
    return buf.getvalue()


# ---------------------------------------------------------------------------- 기본은 예전 그대로

def test_default_is_claude_and_unchanged():
    with env():
        assert agent.current() == "claude"
        assert agent.gate_default() == "claude-cli/claude-haiku-5-5" == weekly.DEFAULT_GATE == weekly.default_gate()
        assert agent.tiers_default() == cli_mod.WEEKLY_MODEL == "claude-cli/claude-sonnet-5-5"
        assert agent.engine_default("RADAR_SLOTS_ENGINE") == "claude" and agent.engine_default("RADAR_INTEREST_ENGINE") == "claude"
        assert agent.current({"RADAR_AGENT": "claude"}) == "claude" and agent.current({"RADAR_AGENT": ""}) == "claude"
    base = dry({})
    assert "codex" not in base and "->" not in base, base                    # 기본 dry-run에는 codex 줄도 추가 줄도 없다
    assert base == dry({"RADAR_AGENT": "claude"}), "RADAR_AGENT=claude가 기본과 다르다"
    assert "--gate claude-cli/claude-haiku-5-5" in base
    assert "weekly-tiers --report" in base and "--model" not in base.split("tiers:")[1].splitlines()[0]
    # 자리 · 관심사 질의의 claude -p 명령줄 (HYO-275 이전과 같은 글자)
    for mod, fn, schema, system in ((slots, slots.judge_claude, slots.SCHEMA, slots.SYSTEM), (interest, interest.judge_claude, interest.JUDGE_SCHEMA, interest.JUDGE_SYSTEM)):
        seen = []

        class Done:
            returncode, stderr = 0, b""
            stdout = json.dumps({"is_error": False, "subtype": "success", "structured_output": {}}).encode()

        orig = mod.subprocess.run
        mod.subprocess.run = lambda cmd, **kw: (seen.append(cmd), Done())[1]
        try:
            with env(RADAR_CLAUDE_BIN="/x/claude", ANTHROPIC_API_KEY="k"):
                fn("U")
        finally:
            mod.subprocess.run = orig
        assert seen[0] == ["/x/claude", "-p", "--output-format", "json", "--system-prompt", system, "--json-schema",
                           json.dumps(schema, ensure_ascii=False), "--tools", "", "--setting-sources", "", "--no-session-persistence",
                           "--model", "claude-sonnet-5-5", "--effort", "medium", "--permission-mode", "dontAsk"], seen[0]


def test_invalid_agent_stops_instead_of_falling_back():
    for bad in ("codx", "gemini"):
        try:
            agent.current({"RADAR_AGENT": bad})
        except SystemExit as e:
            assert "RADAR_AGENT" in str(e)
        else:
            raise AssertionError("오타가 조용히 통과했다")


def test_switch_is_read_from_dotenv_too():
    with env() as d:
        f = d / "x.env"
        f.write_text("OTHER=1\nRADAR_AGENT=codex\nRADAR_CODEX_MODEL=gpt-x\n", encoding="utf-8")
        os.environ["RADAR_ENV_FILE"] = str(f)
        assert agent.current() == "codex" and agent.codex_model() == "gpt-x" and agent.gate_default() == "codex-cli/gpt-x"
        os.environ["RADAR_AGENT"] = "claude"                                  # 환경 변수가 .env보다 먼저
        assert agent.current() == "claude"


# ---------------------------------------------------------------------------- 명령줄

def test_codex_cmd_default_model_drops_dash_m():
    a = codex_backend.build_cmd(["codex"], "default", "medium", "S", "L")
    b = codex_backend.build_cmd(["codex"], "gpt-6-sol", "medium", "S", "L")
    tail = ["-s", "read-only", "--skip-git-repo-check", "--ephemeral", "--ignore-user-config", *codex_backend.NO_TOOLS, "-c", 'model_reasoning_effort="medium"',
            "-c", "mcp_servers={}", "--output-schema", "S", "-o", "L", "--json"]
    assert a == ["codex", "exec", *tail, "-"] and b == ["codex", "exec", "-m", "gpt-6-sol", *tail, "-"], (a, b)
    # HYO-282 — 도구를 모두 끈다: `-s read-only`는 읽기를 막지 않는다(실측: 셸이 켜진 codex가 레포 CLAUDE.md를 읽었다)
    for feat in ("shell_tool", "unified_exec", "apps", "plugins", "view_image"):
        assert ["--disable", feat] in [a[i:i + 2] for i in range(len(a) - 1)], feat
    assert 'web_search="disabled"' in a
    be = backends.make_backend("codex-cli/default", allow_real=True, bin=FAKE)
    assert be.model == "default" and be.name == "codex-cli/default" and "-m" not in be._cmd("S", "L")


def test_strict_schema_for_slots_and_interest_and_null_pruning():
    import fake_codex_auto
    for sch in (slots.SCHEMA, interest.JUDGE_SCHEMA, interest.PICK_SCHEMA):
        assert fake_codex_auto.strict_problems(sch), "원본이 이미 strict라 이 검사가 의미 없다 (가짜가 못 잡는 검사)"
    for sch in (slots.SCHEMA, interest.JUDGE_SCHEMA, interest.PICK_SCHEMA):
        assert fake_codex_auto.strict_problems(codex_backend.strict_schema(sch)) == [], fake_codex_auto.strict_problems(codex_backend.strict_schema(sch))
    before = json.dumps(slots.SCHEMA, sort_keys=True)
    s = codex_backend.strict_schema(slots.SCHEMA)
    assert json.dumps(slots.SCHEMA, sort_keys=True) == before, "원본 스키마를 바꿨다 (claude 쪽 명령줄이 달라진다)"
    m = s["properties"]["judgments"]["items"]["properties"]["matches"]["items"]["properties"]
    assert m["switch"]["type"] == ["string", "null"] and "minimum" not in m["fit"] and m["fit"]["type"] == "integer"
    got = codex_backend.prune_nulls({"judgments": [{"id": "a", "release": True, "model": None,
                                                    "matches": [{"slot": "s", "fit": 2, "reason": "r", "switch": None, "missing": None}]}]}, slots.SCHEMA)
    assert got == {"judgments": [{"id": "a", "release": True, "matches": [{"slot": "s", "fit": 2, "reason": "r"}]}]}, got


# ---------------------------------------------------------------------------- weekly --dry-run

def test_dry_run_lists_codex_for_each_model_step():
    out = dry({"RADAR_AGENT": "codex"})
    lines = out.splitlines()
    assert lines[0].startswith("에이전트: codex") and "default" in lines[0], lines[0]
    steps = {}
    for i, ln in enumerate(lines):
        if ln.startswith("    -> "):
            steps[lines[i - 1].split(":")[0]] = ln
    assert sorted(steps) == ["gate", "interest", "slots", "tiers"], steps       # 모델 단계 넷 모두, 다른 단계에는 없다
    assert "--gate codex-cli/default" in out
    for ln in steps.values():
        assert ln.startswith("    -> codex exec -s read-only ") and " -m " not in ln and "--output-schema <schema.json>" in ln, ln
    named = dry({"RADAR_AGENT": "codex", "RADAR_CODEX_MODEL": "gpt-x"})
    assert named.count("codex exec -m gpt-x -s read-only") == 4 and "--gate codex-cli/gpt-x" in named, named
    # 단계별 지정이 스위치보다 먼저
    mixed = dry({"RADAR_AGENT": "codex", "RADAR_GATE": "claude-cli/claude-haiku-5-5", "RADAR_SLOTS_ENGINE": "claude"})
    got = [ln.split(":")[0] for i, ln in enumerate(mixed.splitlines()) if ln.startswith("    -> ")]
    assert "--gate claude-cli/claude-haiku-5-5" in mixed
    assert len(got) == 2 and "gate: " not in "".join(got), mixed                                      # tiers · interest만 codex
    assert dry({"RADAR_AGENT": "codex"}, "stub").count("--gate stub") == 1
    assert weekly.default_gate({"RADAR_AGENT": "codex"}) == "codex-cli/default"
    assert "codex 로그인" in weekly.gate_hint("codex-cli/default") and "RADAR_CODEX_BIN" in weekly.gate_hint("codex-cli/default")


# ---------------------------------------------------------------------------- 가짜 codex로 끝까지

def test_gate_backend_end_to_end_with_default_model():
    with env() as d:
        log = d / "calls.jsonl"
        os.environ.update({"RADAR_CODEX_BIN": FAKE, "RADAR_FAKE_CODEX_LOG": str(log), "OPENAI_API_KEY": "k", "ANTHROPIC_API_KEY": "k"})
        be = backends.make_backend("codex-cli/default", allow_real=True, batch=10, seed=0)
        qs = [NewsQuery(id=f"n{i}", technology="electron", title=f"Electron {i}", text="notes") for i in range(3)]
        be.prefetch_changes(qs)
        assert [be.classify_changes(q).labels for q in qs] == [[], [], []]
        a = be.classify_tiers(TechQuery(name="requests", usage="HTTP", source="requirements"))
        assert a.labels == ["L6"], a
        rows = read_log(log)
        assert len(rows) == 2 and rows[0]["schema_keys"] == ["items"] and rows[1]["schema_keys"] == ["reason", "tiers", "unsure"], rows   # 묶음 1 + 등급 1
        for r in rows:
            assert "-m" not in r["argv"] and r["strict_problems"] == [] and "radar-gate-codex-" in r["cwd"], r
            assert not (r["openai_key"] or r["codex_key"] or r["anthropic_key"]), "키가 새어 나갔다"


def test_weekly_tiers_uses_codex_when_switched_and_flag_wins():
    with env() as d:
        log = d / "calls.jsonl"
        (d / "demo").mkdir()
        (d / "demo" / "requirements.txt").write_text("requests==2.32.0\n", encoding="utf-8")
        (d / "targets.json").write_text(json.dumps([{"repo": "demo", "path": "demo"}]), encoding="utf-8")
        (d / "extra.json").write_text(json.dumps([{"name": "svc-a", "usage": "시험", "source": "t"}]), encoding="utf-8")
        os.environ.update({"RADAR_CODEX_BIN": FAKE, "RADAR_FAKE_CODEX_LOG": str(log), "RADAR_AGENT": "codex",
                           "RADAR_TIERS": str(d / "tiers.json"), "RADAR_STACK_EXTRA": str(d / "extra.json"), "RADAR_TARGETS": str(d / "targets.json")})
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli_mod.main(["weekly-tiers", "--targets", str(d / "targets.json"), "--no-push", "--report", str(d / "rep.json")])
        rep = json.loads((d / "rep.json").read_text(encoding="utf-8"))
        assert rc == 0 and rep["model"] == "codex-cli/default" and len(rep["classified"]) == rep["technologies"] >= 2, (rc, rep, buf.getvalue())
        rows = read_log(log)
        assert len(rows) == rep["technologies"] and all("-m" not in r["argv"] and r["strict_problems"] == [] for r in rows), rows
        assert json.loads((d / "tiers.json").read_text(encoding="utf-8"))["technologies"]
        # --model이 스위치보다 먼저 — claude 쪽으로 명시하면 codex를 안 부른다 (plan만)
        n = len(rows)
        with contextlib.redirect_stdout(io.StringIO()):
            cli_mod.main(["weekly-tiers", "--targets", str(d / "targets.json"), "--no-push", "--plan", "--model", "claude-cli/claude-sonnet-5-5",
                          "--report", str(d / "rep2.json")])
        assert json.loads((d / "rep2.json").read_text(encoding="utf-8"))["model"] == "claude-cli/claude-sonnet-5-5" and len(read_log(log)) == n
    with env():                                                                  # 스위치 없음 = 예전 기본
        a = argparse.Namespace(model=None)
        assert (cli_mod.WEEKLY_MODEL if agent.current() == "claude" else agent.tiers_default()) == "claude-cli/claude-sonnet-5-5"


def test_slots_and_interest_run_through_fake_codex():
    with env() as d:
        log = d / "calls.jsonl"
        os.environ.update({"RADAR_CODEX_BIN": FAKE, "RADAR_FAKE_CODEX_LOG": str(log), "OPENAI_API_KEY": "k", "CODEX_API_KEY": "k"})
        # 자리 질의 — 엔진 이름만 바꾼다
        res = slots.run(test_slots.ITEMS, test_slots.SLOTS, engine="codex", out=d)
        assert res["engine"] == "codex" and res["judged"] == res["candidates"] > 0 and res["unjudged"] == [], res
        raw = json.loads((d / "slots-raw.json").read_text(encoding="utf-8"))
        assert raw["engine"] == "codex-cli" and raw["billing"] == "subscription" and raw["model"] == "default", raw
        assert all(j["release"] for j in slots.validate(raw["structured_output"], res["candidate_list"], test_slots.SLOTS)[0].values())
        # 관심사 질의 — 판정 세션 + 주 고르기 세션
        res = interest.run(test_interest.ITEMS, test_interest.PROFILE, engine="codex", model=interest.DEFAULT_MODEL, out=d)
        assert res["engine"] == "codex" and res["model"] == "default" and not res["failed"], res
        assert res["pick"]["engine"] == "codex" and res["counts"]["sessions"] >= 2, res["pick"]
        rows = read_log(log)
        keys = {tuple(r["schema_keys"]) for r in rows}
        assert ("judgments",) in keys and ("labels",) in keys and ("picks",) in keys, keys
        for r in rows:
            assert "-m" not in r["argv"] and r["strict_problems"] == [] and "-s" in r["argv"] and "read-only" in r["argv"], r
            assert "--ephemeral" in r["argv"] and "--ignore-user-config" in r["argv"] and "mcp_servers={}" in r["argv"], r
            assert not (r["openai_key"] or r["codex_key"]), r
            assert "radar-slots-codex-" in r["cwd"] or "radar-interest-" in r["cwd"], r["cwd"]
    with env(RADAR_FAKE_CODEX_FAIL="1", RADAR_CODEX_BIN=FAKE, RADAR_CODEX_MODEL="gpt-x") as d:     # 실패는 각 모듈의 오류로 — 사슬은 「계속」 규칙을 그대로 쓴다
        try:
            slots.run(test_slots.ITEMS, test_slots.SLOTS, engine="codex")
        except slots.SlotError as e:
            assert "codex 실패" in str(e)
        else:
            raise AssertionError("실패가 삼켜졌다")
        r = interest.run(test_interest.ITEMS, test_interest.PROFILE, engine="codex", out=d)
        assert r["failed"] and "codex 실패" in next(iter(r["failed"].values())), r["failed"]
    with env(RADAR_CODEX_BIN=FAKE, RADAR_CODEX_MODEL="gpt-x", RADAR_FAKE_CODEX_LOG="/dev/null"):
        assert interest._codex_model("claude-sonnet-5-5") == "gpt-x" and interest._codex_model("gpt-y") == "gpt-y"


def test_engine_default_follows_switch_and_step_env_wins():
    with env(RADAR_AGENT="codex"):
        assert agent.engine_default("RADAR_SLOTS_ENGINE") == "codex"
        os.environ["RADAR_SLOTS_ENGINE"] = "claude"
        assert agent.engine_default("RADAR_SLOTS_ENGINE") == "claude" and agent.engine_default("RADAR_INTEREST_ENGINE") == "codex"


# ---------------------------------------------------------------------------- 맥 예약 · AGENTS.md

class _Done:
    def __init__(self, rc, out):
        self.returncode, self.stdout, self.stderr = rc, out, ""


def _codex_runner(login, calls):
    def run(argv, env=None, **kw):
        calls.append((list(argv), dict(env or {})))
        if argv[0] == "git":
            return _Done(0, "")
        if argv[1:] == ["--version"]:
            return _Done(0, "codex-cli 9.9.9")
        if argv[1:3] == ["login", "status"]:
            return _Done(0, login)
        if argv[1] == "exec":
            return _Done(0, "ok")
        return _Done(1, "")
    return run


def test_schedule_mac_codex_branch():
    ns = argparse.Namespace(weekly_day="Tuesday", weekly_time="16:00", aws_day="Thursday", aws_time="16:00")
    default = schedule_mac.plists(ns, Path("/r"))
    assert default["weekly"]["EnvironmentVariables"] == {"PYTHONIOENCODING": "utf-8", "PATH": ":".join(schedule_mac.BASE_PATH)}   # 기본은 예전 그대로
    pl = schedule_mac.plists(ns, Path("/r"), None, "/Users/u/.npm-global/bin/codex", "gpt-x")["weekly"]
    e = pl["EnvironmentVariables"]
    assert e["RADAR_AGENT"] == "codex" and e["RADAR_CODEX_BIN"] == "/Users/u/.npm-global/bin/codex" and e["RADAR_CODEX_MODEL"] == "gpt-x", e
    assert "RADAR_CLAUDE_BIN" not in e and e["PATH"].split(":")[0] == "/Users/u/.npm-global/bin", e
    assert plistlib.loads(plistlib.dumps(pl)) == pl
    assert "RADAR_CODEX_MODEL" not in schedule_mac.launch_env(None, "/x/codex")
    try:
        schedule_mac.require_codex({"PATH": tempfile.mkdtemp()})
    except SystemExit as ex:
        assert "RADAR_CODEX_BIN" in str(ex)
    else:
        raise AssertionError("codex가 없는데 통과했다")
    base = {"HOME": "/Users/u", "PATH": tempfile.mkdtemp(), "RADAR_CODEX_BIN": "/x/bin/codex", "OPENAI_API_KEY": "k", "RADAR_AGENT": "codex"}
    repo = Path(tempfile.mkdtemp()) / "jhs-decisions"
    calls = []
    rows = {n: (ok, d) for n, ok, d in schedule_mac.check(repo, call=True, runner=_codex_runner("Logged in using ChatGPT", calls), base=base)}
    for name in ("codex 경로", "codex --version", "구독 로그인", "codex exec 호출 (구독 세션 1)"):
        assert rows[name][0], (name, rows[name])
    assert not any(n.startswith("claude") for n in rows), rows                    # codex면 claude는 보지 않는다
    codex_calls = [env_ for argv, env_ in calls if argv[0] == "/x/bin/codex"]
    assert len(codex_calls) == 3 and all("OPENAI_API_KEY" not in x and x["RADAR_CODEX_BIN"] == "/x/bin/codex" and x["RADAR_AGENT"] == "codex" for x in codex_calls)
    rows = {n: ok for n, ok, _ in schedule_mac.check(repo, runner=_codex_runner("Logged in using an API key", []), base=base)}
    assert rows["구독 로그인"] is False and not any("호출" in n for n in rows), rows       # API 키 로그인은 구독이 아니다
    rows = schedule_mac.check(repo, runner=_codex_runner("x", []), base={"PATH": tempfile.mkdtemp(), "RADAR_AGENT": "codex"})
    assert rows[0][:2] == ("codex 경로", False), rows
    rows = schedule_mac.check(repo, runner=_codex_runner("x", []), base={"PATH": tempfile.mkdtemp()})                          # 스위치 없음 = claude 점검
    assert rows[0][0] == "claude 경로", rows


def test_agents_md_is_public_and_has_no_owner_names():
    import re
    sys.path.insert(0, str(REPO / "scripts"))
    import export_public
    assert "AGENTS.md" in export_public.INCLUDE
    text = (REPO / "AGENTS.md").read_text(encoding="utf-8")
    assert "CLAUDE.md" in text and len(text.splitlines()) < 40, "AGENTS.md는 짧게 — 규칙은 CLAUDE.md가 원본"
    for f in ("AGENTS.md", "pipeline/agent.py", "pipeline/tests/fake_codex_auto.py"):
        t = (REPO / f).read_text(encoding="utf-8")
        assert not re.search("jang" + "hyoseong|hyoseong" + "jang|/Users/|~/orca", t.replace("/Users/u/", "").replace("/Users/u", "")), f


def main():
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f) and f.__module__ == __name__]
    bad = 0
    for n, f in tests:
        try:
            f()
            print(f"PASS {n}")
        except Exception:
            bad += 1
            print(f"FAIL {n}")
            traceback.print_exc()
    print(f"{len(tests) - bad}/{len(tests)} 통과")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
