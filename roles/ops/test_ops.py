"""운영 점검 보고(HYO-306 1단계) 오프라인 테스트 — 가짜 claude(fake_cli.py) · 임시 폴더. 실제 모델 · 앱 DB · 실사용 폴더를 건드리지 않는다.

  python roles/ops/test_ops.py

규율 3: 통과는 증거가 아니다 — 검사가 **잡아야 할 것을 잡는지**를 먼저 본다. 좋은 보고서가 통과하는 것과(검사가 무력하지 않다) 일부러 망가뜨린 보고서가 전부 걸리는 것을 같이 확인한다.
"""
import contextlib
import copy
import io
import json
import os
import sys
import tempfile
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

import yaml  # noqa: E402

from roles import policy as rp  # noqa: E402
from roles.ops import check_report, facts as factsmod, run as ops_run  # noqa: E402

FAKE = str(Path(__file__).resolve().parent / "fake_cli.py")
WEEK, PREV = "2026-W50", "2026-W49"


def run_doc(day, flow, ok=True, **kw):
    """앱 실행 기록 한 건 — 시각은 주 한가운데(수요일)라 시간대에 안 흔들린다."""
    doc = {"id": f"{day}-{flow}", "flow": flow, "at": f"{day}T10:00:00+09:00", "ok": ok, "mode": "real", "engine": "claude-cli", "trigger": "schedule",
           "error": None, "summary": [f"{flow} 시험 요약 줄"], "drafts": [], "alerts": [], "excluded": [],
           "usage": {"model": "claude-sonnet-5-5", "billing": "subscription", "model_calls": 14}, "input": WEEK}
    doc.update(kw)
    return doc


def drafts(n):
    return [{"adr": f"00{80 + i}", "title": f"초안 {i}", "technology": "tech", "validate_errors": []} for i in range(n)]


class World:
    """임시 radar-snapshots · 사슬 요약 · 앱 데이터 폴더. runs=None이면 runs.jsonl을 만들지 않는다."""

    def __init__(self, runs="default", chain="ok", health=True, legal=True, db_off=False):
        self.tmp = Path(tempfile.mkdtemp(prefix="ops-test-"))
        self.snaps, self.data, self.log = self.tmp / "snaps", self.tmp / "data", self.tmp / "cli.log"
        self.data.mkdir()
        self.last = self.tmp / "last-weekly.json"
        if health:
            self.put(f"{WEEK}/source-health.json", {"week": WEEK, "checked": 13, "line": "출처 고장 1 — vendor", "problems": [
                {"key": "source:vendor", "kind": "source", "name": "vendor", "streak": 1, "since": WEEK,
                 "reasons": [{"rule": "failed", "detail": "수집기가 죽었다: RemoteDisconnected"}]}], "known": []})
            self.put(f"{PREV}/source-health.json", {"week": PREV, "checked": 12, "line": "출처 고장 1 — typesafe", "problems": [
                {"key": "source:typesafe", "kind": "source", "name": "typesafe", "streak": 1, "since": PREV, "reasons": [{"rule": "failed", "detail": "x"}]}]})
        if legal:
            self.put(f"regulation/{WEEK}/index.json", {"week": WEEK, "targets": {"mm": {"laws": {"rc": 0, "lines": ["법령 7 · 신호 2 · 실패 0"]}}}})
            self.put(f"legal/{WEEK}/index.json", {"week": WEEK, "cap": 3, "linear": "ok", "memos": [
                {"key": "k", "target": "mm", "law": "개인정보 보호법", "kind": "upcoming_new", "status": "passed", "errors": [], "linear": "HYO-901"}],
                "listed": [{"target": "mm", "kind": "board_new", "line": "새 글", "reason": "board"}]})
        if chain == "ok":
            self.last.write_text(json.dumps({"week": WEEK, "started": "2026-12-08T16:00:03+09:00", "finished": "2026-12-08T16:34:29+09:00", "steps": [
                {"name": "collect", "ok": True, "skipped": False, "seconds": 777.7, "detail": "종료 코드 0"},
                {"name": "gate", "ok": True, "skipped": False, "seconds": 265.9, "detail": "백엔드 claude-cli/claude-haiku-5-5"},
                {"name": "slots", "ok": False, "skipped": False, "seconds": 5.1, "detail": "종료 코드 1"}]}), encoding="utf-8")
        elif chain == "old":
            self.last.write_text(json.dumps({"week": PREV, "steps": []}), encoding="utf-8")
        if runs == "default":
            runs = [run_doc("2026-12-09", "detect", drafts=drafts(3)), run_doc("2026-12-09", "revisit", summary=["ADR 13개 · 조건 27개 확인"]),
                    run_doc("2026-12-02", "detect", drafts=drafts(5), input=PREV), run_doc("2026-12-02", "revisit", input=PREV)]
        if runs is not None:
            (self.data / "runs.jsonl").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in runs) + "\n", encoding="utf-8")
        if db_off:   # 앱 DB가 있었지만 꺼진 상태 — 클러스터 폴더 없이 local.json만 있으면 running()이 거짓이다
            (self.data / "pg").mkdir()
            (self.data / "pg" / "local.json").write_text(json.dumps({"port": 1, "user": "u", "password": "p", "database": "radar"}), encoding="utf-8")

    def put(self, rel, doc):
        p = self.snaps / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")

    def args(self, out=None, *extra):
        a = ["--week", WEEK, "--snapshots", str(self.snaps), "--last-weekly", str(self.last), "--data-dir", str(self.data)]
        return a + (["--out", str(out)] if out else []) + list(extra)

    def facts(self):
        return factsmod.collect(WEEK, self.snaps, self.last, self.data)

    def go(self, mode="good", out=None, *extra):
        out = out or self.tmp / f"out-{mode}-{len(list(self.tmp.glob('out-*')))}"
        os.environ["RADAR_FAKE_OPS_MODE"], os.environ["RADAR_FAKE_OPS_LOG"] = mode, str(self.log)
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                rc = ops_run.main(self.args(out, *extra), bin=FAKE)
        finally:
            os.environ.pop("RADAR_FAKE_OPS_MODE", None)
            os.environ.pop("RADAR_FAKE_OPS_LOG", None)
        return rc, out

    def calls(self):
        return [json.loads(x) for x in self.log.read_text(encoding="utf-8").splitlines()] if self.log.exists() else []


def result(out):
    return json.loads((out / "result.json").read_text(encoding="utf-8"))


# ── 정책 ────────────────────────────────────────────────────────────

def test_ops_policy_loads_read_only_and_minimal():
    p = rp.load(ops_run.DEFAULT_POLICY)
    assert p["role"] == "ops" and p["tools"] == ["Read", "Grep", "Glob"] and p["data"]["grades"] == ["D1"]
    assert p["data"]["inputs"] == [{"path": "facts.json", "grade": "D1"}], p["data"]["inputs"]
    assert p["max_action"] == "A1" and p["actions"] == {"report": "A1"} and p["checks"] == ["check_report"]
    assert p["engine"] == {"kind": "claude-cli", "model": "claude-sonnet-5-5", "effort": "medium"}
    assert "check_report" in rp.CHECKS and p["_schema"]["required"][:2] == ["week", "status"]
    cmd = rp.claude_cmd(p, FAKE)
    assert cmd[cmd.index("--tools") + 1] == "Read,Grep,Glob" and "--restricted" in cmd and "--strict-mcp-config" in cmd
    assert not any(t in " ".join(cmd) for t in ("Bash", "Write", "Edit", "WebFetch", "--mcp-config"))   # 정책 밖 도구가 명령줄에 없다


def test_ops_policy_validation_rejects_widening():
    """1단계 정책이 넓어지는 변경은 전부 거부 — 고치기(A2) · 쓰기 도구 · 다른 등급 · 다른 입력 자리."""
    good = yaml.safe_load((rp.ROLES / "ops.yaml").read_text(encoding="utf-8"))
    assert rp.validate(good) == []
    bad = {
        "행동 A2가 max_action을 넘음": lambda p: p["actions"].update(restart_step="A2"),
        "쓰기 도구": lambda p: p.update(tools=["Read", "Write"]),
        "Bash": lambda p: p.update(tools=["Read", "Bash"]),
        "D2 자리": lambda p: p["data"]["inputs"].append({"path": "repo-code.txt", "grade": "D2"}),
        "A3": lambda p: p["actions"].update(push="A3"),
        "검사 없음": lambda p: p.update(checks=[]),
        "모르는 칸": lambda p: p.update(network=True),
    }
    for name, fn in bad.items():
        p = copy.deepcopy(good)
        fn(p)
        assert rp.validate(p), f"거부해야 한다: {name}"


def test_run_root_has_only_facts_json():
    w = World()
    rc, out = w.go()
    assert rc == 0
    calls = w.calls()
    assert len(calls) == 1 and calls[0]["files"] == ["facts.json"], calls   # 실행 루트에 facts.json 외 파일이 없다
    assert not calls[0]["api_key"] and "Bash" not in " ".join(calls[0]["argv"])
    p = rp.load(ops_run.DEFAULT_POLICY)
    for rel, grade in (("notes.md", "D1"), ("sources/a.txt", "D0"), ("facts.json", "D2"), ("facts.json", "D0")):   # 자리 밖 · 등급 밖은 stage에서 거부
        with tempfile.TemporaryDirectory() as d:
            try:
                rp.stage(p, d, {"facts.json": {"text": "{}", "grade": "D1"}, rel: {"text": "x", "grade": grade}})
            except rp.PolicyError:
                continue
            raise AssertionError(f"받으면 안 되는데 받았다: {rel} {grade}")


# ── 사실 모으기 ─────────────────────────────────────────────────────

def test_facts_clean_world():
    f = World().facts()
    assert f["week"] == WEEK and f["prev_week"] == PREV
    assert f["chain"]["available"] and [s["name"] for s in f["chain"]["steps"]] == ["collect", "gate", "slots"]
    assert f["source_health"]["problems_n"] == 1 and f["source_health"]["problems"][0]["name"] == "vendor"
    assert f["app_runs"]["state"] == "file" and [r["flow"] for r in f["app_runs"]["runs"]] == ["detect", "revisit"], f["app_runs"]["runs"]
    det = f["app_runs"]["runs"][0]
    assert det["drafts_n"] == 3 and det["src"] == "run:1" and det["model"] == "claude-sonnet-5-5" and det["engine"] == "claude-cli"
    assert f["legal"]["memos_n"] == 1 and f["legal"]["memos"][0]["linear"] == "HYO-901" and f["legal"]["listed_reasons"] == {"board": 1}
    assert f["regulation"]["targets"]["mm"]["laws"]["rc"] == 0
    cmp = {c["id"]: c for c in f["compare"]}
    assert cmp["detect_drafts"]["this"] == 3 and cmp["detect_drafts"]["prev"] == 5 and cmp["detect_drafts"]["delta"] == -2
    assert cmp["source_checked"]["delta"] == 1 and cmp["source_problems"]["delta"] == 0
    assert "legal_memos" not in cmp   # 지난 주 법무 결과가 없으면 비교를 만들지 않는다 — 없는 숫자를 비교하지 않는다
    for s in ("chain", "health", "health-prev", "legal", "regulation", "runs", "run:1", "run:2"):
        assert s in f["sources"], s
    assert f["sources"]["run:1"]["where"] == "runs.jsonl 줄 1" and f["sources"]["legal-prev"]["present"] is False
    lv = {x["id"]: x["level"] for x in f["flags"]}
    assert lv["chain:slots"] == "fault" and lv["source:source:vendor"] == "fault" and lv["detect:1:drafts"] == "note", lv
    # 모든 깃발 · 모든 줄의 출처가 sources에 있다
    assert all(s in f["sources"] for x in f["flags"] for s in x["src"])


def test_facts_chain_other_week_is_gap_not_silence():
    f = World(chain="old").facts()
    assert not f["chain"]["available"] and "그 주 사슬 요약 없음" in f["chain"]["note"] and f["chain"]["file_week"] == PREV
    assert any(x["id"] == "chain:missing" and x["level"] == "gap" for x in f["flags"])
    f = World(chain="none").facts()
    assert "그 주 사슬 요약 없음" in f["chain"]["note"] and any(x["id"] == "chain:missing" for x in f["flags"])


def test_facts_db_off_is_a_fact_not_zero():
    """규율 3 — DB가 꺼져 있으면 0건이 아니라 「DB 꺼짐」이다."""
    w = World(runs=None, db_off=True)
    f = w.facts()
    ar = f["app_runs"]
    assert ar["state"] == "db_off" and ar["note"] == "DB 꺼짐 — 앱을 켠 뒤 다시" and ar["runs"] == [], ar
    assert any(x["level"] == "gap" and x["section"] == "app_runs" and "DB 꺼짐" in x["text"] for x in f["flags"])
    assert not any(x["id"].startswith(("detect:", "revisit:")) for x in f["flags"])   # 「실행 없음」처럼 보이는 깃발을 세우지 않는다
    assert "detect_runs" not in {c["id"] for c in f["compare"]} and f["sources"]["runs"]["present"] is False
    w2 = World(runs=None)   # 파일도 DB도 없다 — 이것도 gap
    f2 = w2.facts()
    assert f2["app_runs"]["state"] == "none" and any(x["id"] == "app_runs:unavailable" for x in f2["flags"])


def test_facts_runs_in_week_and_failures_flagged():
    runs = [run_doc("2026-12-09", "detect", ok=False, error="Boom: x", hold="login"),
            run_doc("2026-12-09", "revisit", failed_conds=["0001:c1", "0002:c1"], model_errors=[{"kind": "model_error"}]),
            run_doc("2026-11-20", "detect", drafts=drafts(9)),            # 다른 주 — 안 센다
            run_doc("2026-12-20", "detect", drafts=drafts(9))]
    f = World(runs=runs).facts()
    assert [r["seq"] for r in f["app_runs"]["runs"]] == [1, 2]
    ids = {x["id"]: x for x in f["flags"]}
    assert ids["detect:1:failed"]["level"] == "fault" and "Boom" in ids["detect:1:failed"]["text"]
    assert ids["revisit:2:unhandled"]["level"] == "fault" and "조건 2개" in ids["revisit:2:unhandled"]["text"]
    assert ids["revisit:2:model_errors"]["level"] == "fault"
    f = World(runs=[run_doc("2026-12-09", "detect")]).facts()
    assert any(x["id"] == "revisit:none" and x["level"] == "gap" for x in f["flags"])


def test_facts_missing_snapshots_are_gaps():
    f = World(health=False, legal=False).facts()
    assert not f["source_health"]["available"] and any(x["id"] == "source:missing" and x["level"] == "gap" for x in f["flags"])
    assert not f["legal"]["available"] and "없음" in f["legal"]["note"]


def test_facts_cli_writes_only_out():
    w = World()
    out = w.tmp / "f" / "facts.json"
    assert factsmod.main(["--week", WEEK, "--snapshots", str(w.snaps), "--last-weekly", str(w.last), "--data-dir", str(w.data), "--out", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["week"] == WEEK
    assert sorted(p.name for p in w.data.iterdir()) == ["runs.jsonl"]   # 앱 데이터 폴더에 아무것도 안 썼다


# ── 검사 ────────────────────────────────────────────────────────────

MODES = {   # 모드 → 걸렸을 때 오류에 들어 있어야 할 글
    "number": "987654", "other_src": "인용한 출처", "word": "deploy", "path": "/tmp/evil/secret.json", "seq": "4242",
    "src": "run:777", "drop_watch": "빠졌다", "status": "정상", "badflag": "nope:nope", "format": "빠진 칸", "order": "다섯 항목", "week": "2026-W01",
}


def test_good_report_passes_check():
    """검사가 무력하지 않다는 것 — 좋은 보고서는 통과하고, 같은 사실로 만든 망가진 보고서는 아래에서 전부 걸린다."""
    w = World()
    rc, out = w.go()
    assert rc == 0, result(out)
    assert result(out)["status"] == "passed" and result(out)["errors"] == []
    rep = json.loads((out / "report.json").read_text(encoding="utf-8"))
    assert rep["status"] == "볼 것 있음" and {x["flag_ids"][0] for x in rep["watch"]} == {"chain:slots", "source:source:vendor"}
    md = (out / "report.md").read_text(encoding="utf-8")
    assert md.startswith("# 운영 점검 보고 — 2026-W50 (2026.12.08 ~ 2026.12.15)") and "## 사람이 볼 것" in md and "radar.runs" not in md and "runs.jsonl 줄 1" in md
    assert (out / "facts.json").is_file() and (out / "run" / "inputs.json").is_file() and (out / "run" / "report.json").is_file()
    assert (out / "attempts.jsonl").read_text(encoding="utf-8").count("passed") == 1


def test_every_mutation_is_caught():
    w = World()
    for mode, needle in MODES.items():
        rc, out = w.go(mode)
        r = result(out)
        assert rc == 1 and r["status"] == "check_failed", (mode, r)
        assert any(needle in e for e in r["errors"]), (mode, needle, r["errors"])
        assert not (out / "report.json").exists() and not (out / "report.md").exists(), mode   # 사람에게 가는 파일이 없다
        assert (out / "run" / "report.json").is_file(), mode                                      # 버린 보고서는 run/에만
    assert len(w.calls()) == len(MODES)


def test_check_data_units():
    """실행기 없이 검사 함수만 — 경계 사례."""
    f = World().facts()
    import importlib.util
    spec = importlib.util.spec_from_file_location("fake_ops_cli", FAKE)
    fk = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fk)
    good = fk.build(f)
    assert check_report.check_data(good, f) == []
    # 숫자: 인용한 출처 안의 숫자는 되고, 다른 출처의 숫자는 안 된다 (compare의 차이는 그 줄이 인용한 출처 것)
    r = copy.deepcopy(good)
    r["vs_prev"][0]["text"] = "초안이 2건 줄었다"              # 2는 runs 출처의 사실(초안 차이 -2)에 있다 — 통과
    assert check_report.check_data(r, f) == []
    r["vs_prev"][0]["text"] = "초안이 31건 줄었다"             # 31은 어느 출처에도 없다 — 계산해서 지어낸 숫자
    assert any("숫자 31" in e for e in check_report.check_data(r, f))
    r = copy.deepcopy(good)
    r["vs_prev"][0]["text"] = "걸린 시간 777.7초"              # 777.7은 chain 출처의 사실 — runs를 인용한 줄에서는 못 쓴다
    assert any("777.7" in e for e in check_report.check_data(r, f))
    r["vs_prev"][0]["src"] = ["runs", "chain"]                 # chain도 인용하면 된다
    assert check_report.check_data(r, f) == []
    f2 = copy.deepcopy(f)
    f2["compare"][0]["delta"] = -37                              # 음수 차이는 글에서 부호 없이 나온다 — 「37건 줄었다」
    r = copy.deepcopy(good)
    r["vs_prev"][0]["text"] = "37건 줄었다"
    assert check_report.check_data(r, f2) == [] and check_report.check_data(r, f)
    r = copy.deepcopy(good)
    r["unknown"].append("지난 주 사슬 요약은 남지 않는다 · 31건")
    assert any("31" in e for e in check_report.check_data(r, f))
    # 머리 한 줄 · 못 본 것은 사실 전체에서 찾는다 — 사실에 있는 숫자는 된다
    r = copy.deepcopy(good)
    r["unknown"].append("깃발 안 숫자 13")
    assert check_report.check_data(r, f) == []
    # 지어낸 항목 · 빈 칸 · 형식
    for fn in (lambda x: x["sections"][0]["lines"].clear(), lambda x: x["sections"][0]["lines"][0].update(src=[]),
               lambda x: x["sections"][0]["lines"][0].update(extra=1), lambda x: x.update(headline="a\nb"), lambda x: x.update(headline=""),
               lambda x: x.update(status="나쁨"), lambda x: x["watch"][0].update(why=""), lambda x: x["watch"][0].pop("flag_ids"),
               lambda x: x["sections"].pop(), lambda x: x.update(extra=1)):
        r = copy.deepcopy(good)
        fn(r)
        assert check_report.check_data(r, f), "걸려야 한다"
    assert check_report.check_data([], f) == ["report.json이 매핑이 아니다"]
    # note 깃발은 빠져도 된다 (fault · gap만 필수)
    assert any(x["level"] == "note" for x in f["flags"]) and not any(x["flag_ids"] == ["detect:1:drafts"] for x in good["watch"])


def test_check_cli_exit_codes():
    w = World()
    rc, out = w.go()
    d =Path(tempfile.mkdtemp(prefix="ops-check-"))
    (d / "facts.json").write_text((out / "facts.json").read_text(encoding="utf-8"), encoding="utf-8")
    assert check_report.check(str(d))[0].startswith("report.json · facts.json 읽기 실패")
    (d / "report.json").write_text((out / "report.json").read_text(encoding="utf-8"), encoding="utf-8")
    assert check_report.check(str(d)) == []
    rep = json.loads((d / "report.json").read_text(encoding="utf-8"))
    rep["sections"][0]["lines"][0]["text"] += " 55555"
    (d / "report.json").write_text(json.dumps(rep, ensure_ascii=False), encoding="utf-8")
    assert any("55555" in e for e in check_report.check(str(d)))


# ── 실행 · 실패 · 상한 ──────────────────────────────────────────────

def test_run_failures_are_recorded_not_reported():
    w = World()
    for mode in ("turns", "error", "notjson"):
        rc, out = w.go(mode)
        r = result(out)
        assert rc == 1 and r["status"] == "run_failed" and r["errors"], (mode, r)
        assert not (out / "report.json").exists() and (out / "attempts.jsonl").is_file() and (out / "facts.json").is_file()


def test_attempt_cap_per_out_folder():
    w = World()
    out = w.tmp / "capped"
    assert w.go("good", out)[0] == 0
    assert w.go("word", out)[0] == 1 and not (out / "report.json").exists()   # 다시 돌린 것이 걸리면 지난번 통과본도 지운다 — 사실이 달라졌을 수 있다
    n = len(w.calls())
    rc, _ = w.go("good", out)
    assert rc == 2 and len(w.calls()) == n and len(ops_run.attempts(out)) == 2   # 정책 상한 2 — 세 번째는 모델을 부르지 않는다


def test_db_off_end_to_end_report_passes_with_gap():
    w = World(runs=None, db_off=True)
    rc, out = w.go()
    assert rc == 0, result(out)
    rep = json.loads((out / "report.json").read_text(encoding="utf-8"))
    assert rep["status"] != "정상" and any("app_runs:unavailable" in x["flag_ids"] for x in rep["watch"])
    assert "DB 꺼짐 — 앱을 켠 뒤 다시" in (out / "report.md").read_text(encoding="utf-8")


def test_dry_run_writes_nothing():
    w = World()
    out = w.tmp / "dry"
    with contextlib.redirect_stdout(io.StringIO()):
        rc = ops_run.main(w.args(out, "--dry-run"), bin=FAKE)
    assert rc == 0 and not out.exists() and w.calls() == []


def test_path_particles_keep_membership_check():
    from roles.ops.fake_cli import build
    f = World().facts()
    f["legal"]["korean_path"] = "~/폴더/파일.md"
    for path in (f"legal/{WEEK}/index.json", "~/폴더/파일.md"):
        r = build(f)
        r["sections"][-1]["lines"] = [{"text": f"{path}이 있다", "src": ["legal"]}]
        assert check_report.check_data(r, f) == [], check_report.check_data(r, f)
        r["sections"][-1]["lines"][0]["text"] = f"{path}이."
        assert check_report.check_data(r, f) == []
    r["sections"][-1]["lines"][0]["text"] = f"legal/{WEEK}/missing.json이 있다"
    assert any("경로" in e for e in check_report.check_data(r, f))


def test_chain_summary_numbers_are_citable_but_not_invented():
    from roles.ops.fake_cli import build
    w = World()
    d = json.loads(w.last.read_text())
    d["steps"] = [{"name": "collect", "ok": True}] * 13 + [{"name": "skill", "ok": True, "skipped": True}] * 7 + [{"name": "slots", "ok": False}] * 9
    w.last.write_text(json.dumps(d), encoding="utf-8")
    f = w.facts()
    assert f["chain"]["summary"] == {"total": 29, "ok": 13, "skipped": 7, "failed": 9}
    r = build(f)
    r["sections"][0]["lines"] = [{"text": "전체 29단계 · ok 13 · skipped 7 · failed 9", "src": ["chain"]}]
    assert check_report.check_data(r, f) == [], check_report.check_data(r, f)
    r["sections"][0]["lines"][0]["text"] = "전체 987654단계"
    assert any("숫자 987654" in e for e in check_report.check_data(r, f))
    f["sources"]["unrelated"] = {"kind": "별도 출처", "where": None, "present": False}
    r["sections"][0]["lines"] = [{"text": "29단계", "src": ["unrelated"]}]
    assert any("숫자 29" in e for e in check_report.check_data(r, f))


def main():
    tests = [(n, f) for n, f in globals().items() if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print("ok  ", name)
        except Exception:
            failed += 1
            print("FAIL", name)
            traceback.print_exc()
    print(f"{len(tests) - failed}/{len(tests)}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
