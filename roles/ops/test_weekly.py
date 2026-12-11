"""주간 운영 실행 회귀 — 가짜 CLI · 임시 폴더만 사용한다."""
import contextlib
import datetime as dt
import io
import json
import os
import sys
import traceback
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from roles.ops import weekly
from roles.ops.test_ops import World, WEEK, FAKE
from roles.ops.test_ops_lookup import d2_world, good_lookups, good_plan, plan_file, fixtures


def go(w, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()) as buf:
        rc = weekly.main(["--week", WEEK, "--data-dir", str(w.data)] + kwargs.pop("extra", []), **kwargs)
    return rc, buf.getvalue()


@contextlib.contextmanager
def fake_world(mode="good"):
    w = d2_world()
    original = weekly.run.main
    def call(args):
        args = args + ["--snapshots", str(w.snaps), "--last-weekly", str(w.last)]
        if "--stage" in args:
            args += ["--adr", str(w.adr)]
        return original(args, bin=str(Path(__file__).with_name("fake_lookup_cli.py")) if "--stage" in args else FAKE)
    env = {"RADAR_FAKE_OPS_MODE": mode, "RADAR_FAKE_OPS_LOG": str(w.log),
           "RADAR_FAKE_DIAG_LOG": str(w.log), "RADAR_FAKE_DIAG_LOOKUPS": json.dumps(good_lookups()),
           "RADAR_FAKE_LOOKUP_PLAN": plan_file(w.tmp, good_plan())}
    lookup_main = weekly.lookup.main
    def lookup(args):
        return lookup_main(args, bin=str(Path(__file__).with_name("fake_lookup_cli.py")), web_env={"OPSWEB_FIXTURES": fixtures(w.tmp)})
    with patch.dict(os.environ, env), patch.object(weekly.run, "main", side_effect=call), patch.object(weekly.lookup, "main", side_effect=lookup):
        yield w


def test_three_stages_and_idempotence():
    with fake_world() as w:
        rc, text = go(w)
        assert rc == 0, text
        root = w.data / "ops" / WEEK
        assert all((root / p).is_file() for p in ("report.json", "diagnose/proposals.json", "lookup/fact-proposals.json"))
        calls = w.calls()
        assert len(calls) == 3 and "evidence.json" not in calls[0]["files"] and "evidence.json" in calls[1]["files"] and calls[2]["lookup"]
        assert go(w)[0] == 0 and w.calls() == calls
        lines = (root / "weekly.log").read_text().splitlines()
        assert len(lines) == 6 and all("건너뜀" in x for x in lines[3:])


def test_report_failure_still_runs_diagnosis_and_lookup():
    with fake_world("word") as w:
        rc, text = go(w)
        assert rc == 1 and "점검: 검사 실패" in text, text
        assert (w.data / "ops" / WEEK / "lookup/fact-proposals.json").is_file()
        assert len(w.calls()) == 3


def test_cap_is_skipped_and_next_stages_run():
    with fake_world() as w:
        root = w.data / "ops" / WEEK
        root.mkdir(parents=True)
        (root / "attempts.jsonl").write_text("{}\n{}\n")
        rc, text = go(w)
        assert rc == 0 and "점검: 상한 — 건너뜀" in text, text
        assert len(w.calls()) == 2 and (root / "lookup/fact-proposals.json").is_file()


def test_exception_does_not_stop_next_stage():
    w = World()
    diag = w.data / "ops" / WEEK / "diagnose"

    calls = []

    def run_stub(args):          # 첫 호출(점검)은 예외, 둘째 호출(진단)은 통과하고 proposals.json을 남긴다
        calls.append(args)
        if len(calls) == 1:
            raise RuntimeError("시험 예외")
        diag.mkdir(parents=True, exist_ok=True)
        (diag / "proposals.json").write_text("{}")
        return 0
    with patch.object(weekly.run, "main", side_effect=run_stub) as run, patch.object(weekly.lookup, "main", return_value=0) as lookup:
        rc, text = go(w)
        assert rc == 1 and "점검: 예외" in text and run.call_count == 2 and lookup.call_count == 1


def test_lookup_is_skipped_not_failed_when_diagnosis_has_no_output():
    w = World()
    with patch.object(weekly.run, "main", side_effect=[0, 1]) as run, patch.object(weekly.lookup, "main", side_effect=AssertionError("호출 금지")) as lookup:
        rc, text = go(w)
        assert rc == 1 and "진단: 검사 실패" in text and "찾기: 건너뜀 — 진단 결과 없음" in text, text
        assert run.call_count == 2 and lookup.call_count == 0


def test_dry_run_calls_nothing_and_writes_nothing():
    w = World()
    with patch.object(weekly.run, "main", side_effect=AssertionError("호출 금지")) as run, patch.object(weekly.lookup, "main", side_effect=AssertionError("호출 금지")) as lookup:
        rc, text = go(w, extra=["--dry-run"])
        assert rc == 0 and text.count("실행 예정") == 3 and run.call_count == lookup.call_count == 0
        assert not (w.data / "ops").exists()


def test_tuesday_kst_week_and_iso_year_boundary():
    assert weekly.current_week(dt.datetime(2026, 12, 15, 19, 30, tzinfo=weekly.KST)) == "2026-W51"
    assert weekly.current_week(dt.datetime(2025, 12, 30, 10, 30, tzinfo=dt.timezone.utc)) == "2026-W01"
    w = World()
    with contextlib.redirect_stdout(io.StringIO()) as buf:
        assert weekly.main(["--dry-run", "--data-dir", str(w.data)], now=dt.datetime(2026, 12, 15, 19, 30, tzinfo=weekly.KST)) == 0
    assert buf.getvalue().count("2026-W51") == 3


def main():
    tests = [(n, f) for n, f in globals().items() if n.startswith("test_")]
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
    return int(bool(failed))


if __name__ == "__main__":
    sys.exit(main())
