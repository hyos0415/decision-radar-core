"""파이프라인 운영 · 찾기 세션 실행 (HYO-306 2단계 보강). 설계 docs/design/role-ops.md §8.

  python -m roles.ops.lookup --week 2026-W50 [--diag 진단 출력 폴더] [--out 폴더] [--policy roles/ops-lookup.yaml] [--dry-run]
  python -m roles.ops.run --week 2026-W50 --stage 2 …      (진단 → 통과하고 lookups가 있으면 이어서 찾기. `--no-lookup`이면 진단만)

진단 세션이 통과시킨 `proposals.json`의 `lookups`(검사를 통과한 질문)만 입력이다 → 정책 실행기(roles/policy.py: 실행 루트에 `lookups.json` 하나 · D2 · 증거 없음 ·
`WebSearch` + 우리 MCP `web_fetch`(허용 도메인 · 예산) · 구독 `claude -p`) → check_facts → 통과하면 `facts.json`(확인일 checked를 **코드가** 붙인 것) · `fact-proposals.json` · `.md`.
- 출력 폴더 기본 `~/.decision-radar/ops/<주>/lookup/` — 남기는 것: lookups.json · result.json · attempts.jsonl(진단과 **따로** 센다) · run/(모델 출력 원본 · inputs.json) · web/ · web-log.jsonl(웹 원문 = D0).
  facts.json · fact-proposals.json · .md는 **통과했을 때만**
- 통과한 사실마다 코드가 `record_fact` 제안을 만든다(subject · claim · source_url · quote · checked · valid_until). 위험도 A2 · 「에이전트(3단계)」는 코드 표(roles/ops/actions.py)가 붙인다 — 3단계가 사실 저장소(ADR repo)에 PR로 올린다. 이 단계는 아무것도 고치지 않는다
- 종료 코드 0 = 통과(또는 찾을 것 없음), 1 = 모델 실행 실패 · 검사 실패(버린 것), 2 = 시도 상한을 넘어 실행하지 않음
"""
import argparse
import datetime as dt
import json
import shutil
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from roles import policy as rp  # noqa: E402
from roles.ops import actions as act, check_facts, facts as factsmod, items as itemchk  # noqa: E402

DEFAULT_POLICY = rp.ROLES / "ops-lookup.yaml"
PROMPT = "현재 폴더의 lookups.json만 읽고, 질문마다 공개 웹에서 찾아 사실(원문 인용 포함) 또는 못 찾은 이유를 낸다."


def default_out(week):
    return Path.home() / ".decision-radar" / "ops" / week / "lookup"


def attempts(out):
    p = Path(out) / "attempts.jsonl"
    return [x for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.is_file() else []


def fact_proposals(found, root):
    """통과한 사실 → record_fact 제안 목록. 확인일(checked)은 web-log에서 코드가 붙인다."""
    out = []
    for f in found["facts"]:
        out.append({"kind": "record_fact", "lookup_id": f["lookup_id"], "subject": f["subject"], "claim": f["claim"], "source_url": f["source_url"], "quote": f["quote"],
                    "checked": check_facts.checked_date(root, f["source_url"]), "valid_until": f["valid_until"]})
    return out


def render_md(week, lookups, found, props):
    q = {x["id"]: x for x in lookups}
    risk = act.risk_of("record_fact")
    out = [f"# 찾은 사실 — {week}", "",
           "> 공개 웹에서 찾은 사실의 **기록 제안**이다 — 아무것도 기록하지 않았다. 사람이 PR에서 보고 merge하면 다음부터 재사용한다. "
           f"위험도 {risk} · {act.who_label('record_fact')}는 코드 표(`roles/ops/actions.py`)가 붙였다.", ""]
    out += ["## 사실", ""]
    if not props:
        out += ["찾은 사실이 없다.", ""]
    for p in props:
        out += [f"### {p['subject']} — `{p['lookup_id']}`", "", f"- 질문: {q[p['lookup_id']]['question']}", f"- 사실: {p['claim']}",
                f"- 출처: {p['source_url']}", f"- 원문 인용: 「{p['quote']}」", f"- 확인일 {p['checked']} · 유효 기간 ~ {p['valid_until']}",
                f"- 제안: `record_fact` ({risk} · {act.who_label('record_fact')})", ""]
    if found["unresolved"]:
        out += ["## 못 찾은 것", ""]
        out += [f"- `{u['lookup_id']}` {q[u['lookup_id']]['question']} — {u['reason']}" for u in found["unresolved"]] + [""]
    return "\n".join(out) + "\n"


def main(argv=None, bin=None, web_env=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--week", required=True, help="YYYY-Www")
    ap.add_argument("--diag", help="진단 출력 폴더(proposals.json이 있는 곳, 기본 ~/.decision-radar/ops/<주>/diagnose)")
    ap.add_argument("--out", help="출력 폴더 (기본 ~/.decision-radar/ops/<주>/lookup)")
    ap.add_argument("--policy", default=str(DEFAULT_POLICY))
    ap.add_argument("--dry-run", action="store_true", help="질문 · 명령만 보인다 (모델 · 파일 없음)")
    a = ap.parse_args(argv)
    if not factsmod.WEEK_RE.match(a.week):
        raise SystemExit(f"주 형식이 아니다: {a.week}")
    pol = rp.load(a.policy)
    diag = Path(a.diag) if a.diag else Path.home() / ".decision-radar" / "ops" / a.week / "diagnose"
    out = Path(a.out) if a.out else default_out(a.week)
    try:
        prop = json.loads((diag / "proposals.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        print(f"찾기: {diag / 'proposals.json'}이 없다 — 진단이 통과해야 질문이 있다")
        return 1
    lookups = prop.get("lookups") or []
    print(f"찾기 {a.week}: 질문 {len(lookups)}건")
    if not lookups:
        print("  찾을 것이 없다 — 세션을 열지 않는다")
        return 0
    for x in lookups:
        print(f"  {x['id']} ({x.get('flag_id') or x.get('item_id')}): {x['question']}")
    if a.dry_run:
        print("  명령: " + " ".join(x if len(x) < 60 else x[:57] + "…" for x in rp.claude_cmd(pol, bin, "<임시 mcp.json>")))
        print("(--dry-run: 돌리지 않았다)")
        return 0
    n = len(attempts(out))
    if n >= pol["limits"]["sessions_per_week"]:
        print(f"시도 {n}회 — 정책 상한 {pol['limits']['sessions_per_week']}을 넘어 실행하지 않는다 ({out / 'attempts.jsonl'})")
        return 2
    out.mkdir(parents=True, exist_ok=True)
    lk_text = json.dumps({"week": a.week, "lookups": lookups}, ensure_ascii=False, indent=1) + "\n"
    (out / "lookups.json").write_text(lk_text, encoding="utf-8")
    files = {"lookups.json": {"text": lk_text, "grade": "D1", "origin": f"{diag / 'proposals.json'} (check_proposals 통과분의 lookups)"}}
    try:
        res = rp.run(pol, files, PROMPT, keep=out / "run", bin=bin, web_env=web_env)
    except rp.PolicyError as e:   # 정책 밖 입력 — 실행하지 않았다
        res = {"status": "run_failed", "errors": [f"정책: {e}"], "meta": {}, "output": None}
    with open(out / "attempts.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"at": dt.datetime.now().astimezone().isoformat(timespec="seconds"), "status": res["status"]}, ensure_ascii=False) + "\n")
    (out / "result.json").write_text(json.dumps({"week": a.week, "status": res["status"], "errors": res["errors"][:30], "item_errors": res.get("item_errors"), "meta": res["meta"],
                                                 "policy": {"role": pol["role"], "sha256": pol["_sha256"]}, "cli_version": rp.cli_version(bin)},
                                                ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    for name in ("facts.json", "fact-proposals.json", "fact-proposals.md"):   # 지난 시도의 통과본이 이번과 어긋난 채 남지 않게
        (out / name).unlink(missing_ok=True)
    for name in ("web", "web-log.jsonl"):                                       # 웹 원문 · 기록은 마지막 시도의 것만 (run/ 아래 사본에서 올린다)
        shutil.rmtree(out / name) if (out / name).is_dir() else (out / name).unlink(missing_ok=True)
        src = out / "run" / name
        if src.exists():
            shutil.move(str(src), str(out / name))
    if res["status"] == "passed":
        found = res["output"]
        props = fact_proposals(found, out)
        checked = {p["lookup_id"]: p["checked"] for p in props}
        facts_doc = {"week": a.week, "facts": [dict(f, checked=checked[f["lookup_id"]]) for f in found["facts"]], "unresolved": found["unresolved"]}
        (out / "facts.json").write_text(json.dumps(facts_doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        (out / "fact-proposals.json").write_text(json.dumps({"week": a.week, "proposals": props}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        (out / "fact-proposals.md").write_text(render_md(a.week, lookups, found, props), encoding="utf-8")
        if res.get("item_errors"):
            print("  " + itemchk.header(res["item_errors"]))
        print(f"  통과 → {out / 'fact-proposals.md'} · 사실 {len(props)}건 · 못 찾음 {len(found['unresolved'])}건")
        return 0
    print(f"  {res['status']} — 사실을 사람에게 보내지 않는다 ({out / 'result.json'})")
    for e in res["errors"][:8]:
        print(f"    {e[:160]}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
