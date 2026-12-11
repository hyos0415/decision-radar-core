"""파이프라인 운영 · 점검 보고 실행 (HYO-306 1단계). 설계 docs/design/role-ops.md.

  python -m roles.ops.run --week 2026-W50 [--out 폴더] [--snapshots ../radar-snapshots] [--last-weekly collector/out/last-weekly.json]
        [--data-dir ~/.decision-radar] [--policy roles/ops.yaml] [--dry-run]

사실 모으기(roles.ops.facts, 코드) → 정책 실행기(roles/policy.py: 실행 루트에 facts.json만 · 읽기 도구 · 구독 `claude -p`) → check_report → 통과하면 report.json + report.md.
- 출력 폴더 기본 `~/.decision-radar/ops/<주>/` — 운영 사실(D1)이 git · 다른 레포 이력으로 퍼지지 않는 앱 데이터 폴더다. 사슬 · 앱 연결(예약)은 이번 범위 밖
- 남기는 것: facts.json · result.json(상태 · 검사 오류 · 모델 · 턴) · attempts.jsonl(시도 기록 — 정책 sessions_per_week로 센다) · run/(모델 출력 원본 · inputs.json).
  report.json · report.md는 **검사를 통과했을 때만** 있다 — 실패한 실행의 보고서는 run/report.json에만 남고 사람에게 가지 않는다
- 종료 코드 0 = 통과, 1 = 모델 실행 실패 · 검사 실패(정상 동작 — 버린 것), 2 = 시도 상한을 넘어 실행하지 않음
"""
import argparse
import datetime as dt
import json
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from roles import policy as rp  # noqa: E402
from roles.ops import facts as factsmod  # noqa: E402

DEFAULT_POLICY = rp.ROLES / "ops.yaml"
PROMPT = "현재 폴더의 facts.json만 읽고 이번 주 운영 점검 보고서를 낸다."


def default_out(week):
    return Path.home() / ".decision-radar" / "ops" / week


def attempts(out):
    p = Path(out) / "attempts.jsonl"
    return [x for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.is_file() else []


def _day(iso):
    return dt.datetime.fromisoformat(iso).strftime("%Y.%m.%d")


def render_md(report, facts):
    """통과한 보고서 → 사람이 읽는 마크다운. 출처 id는 줄 끝에 달고, 아래 표가 id → 어디인지를 푼다."""
    w = facts["app_runs"]["window"]
    src = lambda ids: " `[" + ", ".join(ids) + "]`"  # noqa: E731
    out = [f"# 운영 점검 보고 — {report['week']} ({_day(w['from'])} ~ {_day(w['to'])})", "",
           f"**{report['status']}** — {report['headline']}", ""]
    if w.get("in_progress"):
        out += ["> 이 주는 아직 끝나지 않았다 — 숫자는 중간값이다.", ""]
    names = {"chain": "수집 사슬", "source": "출처", "detect": "detect", "revisit": "revisit", "legal": "법무 · 규제"}
    cited = set()
    for s in report["sections"]:
        out += [f"## {names[s['key']]}", ""]
        for ln in s["lines"]:
            out.append(f"- {ln['text']}{src(ln['src'])}")
            cited |= set(ln["src"])
        out.append("")
    out += ["## 사람이 볼 것", ""]
    if report["watch"]:
        for i, x in enumerate(report["watch"], 1):
            out += [f"{i}. **{x['what']}** — {x['why']}{src(x['src'])}"]
            cited |= set(x["src"])
    else:
        out.append("없음")
    out += ["", "## 지난 주 대비", ""]
    out += [f"- {x['text']}{src(x['src'])}" for x in report["vs_prev"]] or ["없음"]
    for x in report["vs_prev"]:
        cited |= set(x["src"])
    if report["unknown"]:
        out += ["", "## 알 수 없는 것", ""] + [f"- {x}" for x in report["unknown"]]
    out += ["", "## 출처", ""]
    for k in sorted(cited):
        s = facts["sources"][k]
        out.append(f"- `{k}` — {s['kind']}: {s['where'] or '없음'}" + ("" if s["present"] else " (없음)"))
    return "\n".join(out) + "\n"


def stage2(argv, bin=None, loaded=None, web_env=None):
    """2단계 = 진단 · 제안 → (통과하고 lookups가 있으면) 찾기 세션. `--no-lookup`이면 진단만 · `--dry-run`은 진단의 dry-run만(모델 · 웹 없음).

    두 세션은 따로다 — 진단은 D2를 보지만 네트워크가 없고, 찾기는 네트워크가 있지만 D2 · 증거가 없다(constraints.md §2-6). 출력은 `~/.decision-radar/ops/<주>/{diagnose,lookup}/`
    (`--out`을 주면 진단은 그 폴더, 찾기는 그 아래 `lookup/`. `--lookup-out`으로 따로 정할 수 있다). 찾기의 시도 상한은 진단과 따로 센다."""
    from roles.ops import diagnose, lookup
    ap = argparse.ArgumentParser(add_help=False)
    ap.add_argument("--no-lookup", action="store_true")
    ap.add_argument("--lookup-out")
    ap.add_argument("--lookup-policy")
    mine, rest = ap.parse_known_args(argv)
    rc = diagnose.main(rest, bin=bin, loaded=loaded)
    if rc != 0 or mine.no_lookup or "--dry-run" in rest:
        return rc
    sub = argparse.ArgumentParser(add_help=False)
    sub.add_argument("--week")
    sub.add_argument("--out")
    known, _ = sub.parse_known_args(rest)
    diag = Path(known.out) if known.out else diagnose.default_out(known.week)
    lout = mine.lookup_out or (str(Path(known.out) / "lookup") if known.out else None)
    largs = ["--week", known.week, "--diag", str(diag)] + (["--out", lout] if lout else []) + (["--policy", mine.lookup_policy] if mine.lookup_policy else [])
    return lookup.main(largs, bin=bin, web_env=web_env)


def main(argv=None, bin=None, loaded=None, web_env=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if "--stage" in argv:   # 2단계(진단 · 제안)는 roles/ops/diagnose.py — 같은 인자를 넘긴다 (HYO-306 2단계)
        i = argv.index("--stage")
        stage = argv[i + 1] if i + 1 < len(argv) else ""
        rest = argv[:i] + argv[i + 2:]
        if stage == "2":
            return stage2(rest, bin, loaded, web_env)
        if stage != "1":
            raise SystemExit(f"--stage는 1(점검 보고) 또는 2(진단 · 제안)다: {stage!r}")
        argv = rest
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--week", required=True, help="YYYY-Www")
    ap.add_argument("--out", help="출력 폴더 (기본 ~/.decision-radar/ops/<주>)")
    ap.add_argument("--snapshots", help="radar-snapshots 폴더")
    ap.add_argument("--last-weekly", help="사슬 요약 last-weekly.json")
    ap.add_argument("--data-dir", help="앱 데이터 폴더 (기본 RADAR_APP_DATA > ~/.decision-radar)")
    ap.add_argument("--policy", default=str(DEFAULT_POLICY), help="역할 정책 파일")
    ap.add_argument("--dry-run", action="store_true", help="사실 · 명령만 보인다 (모델 · 파일 없음)")
    a = ap.parse_args(argv)
    if not factsmod.WEEK_RE.match(a.week):
        raise SystemExit(f"주 형식이 아니다: {a.week}")
    pol = rp.load(a.policy)
    out = Path(a.out) if a.out else default_out(a.week)
    facts = factsmod.collect(a.week, a.snapshots, a.last_weekly, a.data_dir, loaded=loaded)
    lv = {}
    for fl in facts["flags"]:
        lv[fl["level"]] = lv.get(fl["level"], 0) + 1
    print(f"운영 점검 {a.week}: 실행 기록 {len(facts['app_runs']['runs'])}건({facts['app_runs']['state']}) · 깃발 {lv or '없음'}")
    for fl in facts["flags"]:
        print(f"  [{fl['level']}] {fl['id']} — {fl['text'][:100]}")
    if a.dry_run:
        print("  명령: " + " ".join(x if len(x) < 60 else x[:57] + "…" for x in rp.claude_cmd(pol, bin)))
        print("(--dry-run: 돌리지 않았다)")
        return 0
    n = len(attempts(out))
    if n >= pol["limits"]["sessions_per_week"]:
        print(f"시도 {n}회 — 정책 상한 {pol['limits']['sessions_per_week']}을 넘어 실행하지 않는다 ({out / 'attempts.jsonl'})")
        return 2
    out.mkdir(parents=True, exist_ok=True)
    facts_text = json.dumps(facts, ensure_ascii=False, indent=1) + "\n"
    (out / "facts.json").write_text(facts_text, encoding="utf-8")
    files = {"facts.json": {"text": facts_text, "grade": "D1", "origin": "roles/ops/facts.py"}}
    try:
        res = rp.run(pol, files, PROMPT, keep=out / "run", bin=bin)
    except rp.PolicyError as e:   # 정책 밖 입력 — 실행하지 않았다
        res = {"status": "run_failed", "errors": [f"정책: {e}"], "meta": {}, "output": None}
    with open(out / "attempts.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"at": dt.datetime.now().astimezone().isoformat(timespec="seconds"), "status": res["status"]}, ensure_ascii=False) + "\n")
    (out / "result.json").write_text(json.dumps({"week": a.week, "status": res["status"], "errors": res["errors"][:30], "meta": res["meta"],
                                                 "policy": {"role": pol["role"], "sha256": pol["_sha256"]}, "cli_version": rp.cli_version(bin)},
                                                ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    for name in ("report.json", "report.md"):   # 지난 시도의 통과본이 이번 사실과 어긋난 채 남지 않게
        (out / name).unlink(missing_ok=True)
    if res["status"] == "passed":
        (out / "report.json").write_text(json.dumps(res["output"], ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        (out / "report.md").write_text(render_md(res["output"], facts), encoding="utf-8")
        print(f"  통과 → {out / 'report.md'}")
        return 0
    print(f"  {res['status']} — 보고서를 사람에게 보내지 않는다 ({out / 'result.json'})")
    for e in res["errors"][:8]:
        print(f"    {e[:160]}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
