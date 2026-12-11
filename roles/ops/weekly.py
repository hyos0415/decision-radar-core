"""운영 점검 → 진단 → 찾기 주간 실행. launchd 별도 작업(화 19:30 KST)."""
import argparse
import datetime as dt
import os
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

from roles.ops import facts, lookup, run

KST = ZoneInfo("Asia/Seoul")


def current_week(now=None):
    y, w, _ = (now or dt.datetime.now(KST)).astimezone(KST).isocalendar()
    return f"{y}-W{w:02d}"


def main(argv=None, now=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--week")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--data-dir")
    a = ap.parse_args(argv)
    week = a.week or current_week(now)
    facts.week_bounds(week, KST)
    data = Path(a.data_dir or os.environ.get("RADAR_APP_DATA") or Path.home() / ".decision-radar")
    out = data / "ops" / week
    common = ["--week", week, "--data-dir", str(data)]
    diagnosed = out / "diagnose" / "proposals.json"
    stages = [
        ("점검", out / "report.json", None, lambda: run.main(common + ["--out", str(out)])),
        ("진단", diagnosed, None,
         lambda: run.main(common + ["--stage", "2", "--no-lookup", "--out", str(out / "diagnose")])),
        # 찾기는 통과한 진단의 질문을 입력으로 받는다 — 진단 결과가 없으면 실패가 아니라 건너뜀(진단 실패는 진단 줄에 이미 적혔다)
        ("찾기", out / "lookup" / "fact-proposals.json", diagnosed,
         lambda: lookup.main(["--week", week, "--diag", str(out / "diagnose"), "--out", str(out / "lookup")])),
    ]
    failed = False
    for name, marker, needs, call in stages:
        try:
            if marker.is_file():
                status = "건너뜀 — 이미 통과"
            elif needs is not None and not needs.is_file() and not a.dry_run:
                status = "건너뜀 — 진단 결과 없음"
            elif a.dry_run:
                status = "실행 예정 (--dry-run: 모델 호출 없음)"
            else:
                rc = call()
                status = {0: "통과", 1: "검사 실패 · 모델 실패", 2: "상한 — 건너뜀"}.get(rc, f"실패 — 종료 코드 {rc}")
                failed |= rc not in (0, 2)
        except (Exception, SystemExit) as e:
            status = f"예외 — {type(e).__name__}: {e}"
            failed = True
        line = f"{week} {name}: {status}".replace("\n", " ")
        print(line)
        if not a.dry_run:
            out.mkdir(parents=True, exist_ok=True)
            with (out / "weekly.log").open("a", encoding="utf-8") as log:
                log.write(line + "\n")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
