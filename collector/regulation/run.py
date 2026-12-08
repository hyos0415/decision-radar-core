"""주간 사슬의 규제 단계 — 감시 대상마다 법령 · 게시판을 얼리고 앞 주와 비교한다 (HYO-294, 설계 docs/design/regulation.md §2).

  python -m collector.regulation.run --watch-root ../adr/regulation --snapshots ../radar-snapshots --week 2026-W50

- 감시 대상 = `<watch-root>/<대상>/watch.yaml` (ADR repo `regulation/<대상>/`)
- 결과 = `<snapshots>/regulation/<주>/<대상>/laws.json · boards.json` + `<snapshots>/regulation/<주>/index.json`(대상별 신호 줄 · 실패)
- 앞 주 = 이 주보다 앞선 `regulation/<주>/<대상>/`의 가장 최근 것. 없으면 첫 실행(기준선 신호)
- 받기 실패가 하나라도 있으면 종료 코드 1 — 그래도 얼린 파일과 index.json은 남긴다(실패도 기록이다)
- 모델 없음 · 법무 메모 · Linear 이슈는 다음 단계(HYO-68)
"""
import argparse
import contextlib
import io
import json
import re
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from collector.regulation import boards, laws  # noqa: E402

WEEK_RE = re.compile(r"^\d{4}-W\d{2}$")
KINDS = {"laws": laws, "boards": boards}


def targets(watch_root):
    root = Path(watch_root)
    return sorted(d.name for d in root.iterdir() if (d / "watch.yaml").is_file()) if root.is_dir() else []


def prev_file(reg_root, week, target, kind):
    """이 주보다 앞선 주 중 가장 최근의 <대상>/<kind>.json — 없으면 None."""
    root = Path(reg_root)
    if not root.is_dir():
        return None
    weeks = sorted((d.name for d in root.iterdir() if d.is_dir() and WEEK_RE.match(d.name) and d.name < week), reverse=True)
    for w in weeks:
        f = root / w / target / f"{kind}.json"
        if f.is_file():
            return f
    return None


def run(watch_root, snapshots, week, mains=None, today=None):
    """mains = {"laws": main, "boards": main} — 테스트가 바꿔 끼운다. 돌려주는 값: (종료 코드, index dict)."""
    mains = mains or {k: m.main for k, m in KINDS.items()}
    reg_root = Path(snapshots) / "regulation"
    out_week = reg_root / week
    index = {"week": week, "targets": {}}
    failed = False
    for t in targets(watch_root):
        out = out_week / t
        out.mkdir(parents=True, exist_ok=True)
        entry = {}
        for kind, main in mains.items():
            argv = ["--watch", str(Path(watch_root) / t / "watch.yaml"), "--out", str(out / f"{kind}.json")]
            prev = prev_file(reg_root, week, t, kind)
            if prev:
                argv += ["--prev", str(prev)]
            if today:
                argv += ["--today", today]
            buf = io.StringIO()
            try:
                with contextlib.redirect_stdout(buf):
                    rc = main(argv)
            except Exception as e:   # 한 대상 · 한 종류가 죽어도 나머지는 돈다
                rc, buf = 1, io.StringIO(f"죽음: {type(e).__name__}: {str(e)[:200]}")
            lines = [x.strip() for x in buf.getvalue().splitlines() if x.strip()]
            entry[kind] = {"rc": rc, "prev": str(prev.relative_to(reg_root)) if prev else None, "lines": lines}
            failed = failed or rc != 0
            print(f"[{t} · {kind}] " + (" / ".join(lines) or f"종료 코드 {rc}"))
        index["targets"][t] = entry
    out_week.mkdir(parents=True, exist_ok=True)
    (out_week / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return (1 if failed else 0), index


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--watch-root", required=True, help="ADR repo regulation/ 폴더")
    ap.add_argument("--snapshots", required=True, help="radar-snapshots 폴더")
    ap.add_argument("--week", required=True, help="YYYY-Www")
    ap.add_argument("--today", help="YYYY-MM-DD (시험용)")
    a = ap.parse_args(argv)
    if not WEEK_RE.match(a.week):
        raise SystemExit(f"주 형식이 아니다: {a.week}")
    if not targets(a.watch_root):
        print(f"감시 대상 없음: {a.watch_root}")
    rc, _ = run(a.watch_root, a.snapshots, a.week, today=a.today)
    return rc


if __name__ == "__main__":
    sys.exit(main())
