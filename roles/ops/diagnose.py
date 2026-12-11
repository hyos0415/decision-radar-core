"""파이프라인 운영 · 진단 · 제안 실행 (HYO-306 2단계). 설계 docs/design/role-ops.md §7.

  python -m roles.ops.diagnose --week 2026-W50 [--out 폴더] [--snapshots ..] [--last-weekly ..] [--data-dir ..] [--adr ..] [--policy roles/ops-diagnose.yaml] [--dry-run]
  python -m roles.ops.run --week 2026-W50 --stage 2 …      (같은 것 — 1단계 진입점에서 단계를 고른다)

사실 모으기(코드) → 증거 묶음(코드, roles/ops/evidence.py) → 정책 실행기(roles/policy.py: 실행 루트에 facts.json · evidence.json · evidence/**만 · 읽기 도구 · 구독 `claude -p`)
→ check_proposals → 통과하면 proposals.json + proposals.md.
- 출력 폴더 기본 `~/.decision-radar/ops/<주>/diagnose/` — 1단계 보고서 폴더 아래. 증거에는 운영 기록 원문(D1)이 들어 있으니 git · 다른 레포 이력으로 퍼지지 않는 앱 데이터 폴더다
- 남기는 것: facts.json · evidence.json · evidence/ · result.json · attempts.jsonl(정책 sessions_per_week로 센다) · run/(모델 출력 원본 · inputs.json). proposals.json · .md는 **통과했을 때만**
- 종료 코드 0 = 통과, 1 = 모델 실행 실패 · 검사 실패(정상 동작 — 버린 것), 2 = 시도 상한을 넘어 실행하지 않음
- 증거에 D2(감시 대상 repo의 좁은 파일, `evidence-d2/`)가 들어 있다. 인용이 D2 파일에서 왔으면 **코드가** 그 진단 · 분류에 `d2: true`를 붙인다(`mark_d2` — 모델이 쓰면 검사가 실패시킨다).
  3단계가 이슈 · PR을 만들 때 `d2: true`인 제안의 인용은 싣지 않는다(constraints.md §2-6: D2는 구독 엔진에는 들어가도 되지만 공유 저장 · 게시 경로로는 안 나간다. 이 폴더(앱 데이터 폴더)는 허용)
- 통과한 제안의 `lookups`(웹에서 찾아볼 질문)는 찾기 세션(`roles/ops/lookup.py`, D2 없음 · 네트워크 있음)이 이어받는다 — `run --stage 2`가 이어서 부른다
- 이 단계는 아무것도 고치지 않는다 — 제안의 위험도 · 누가 하나는 코드 표(roles/ops/actions.py)가 붙여 마크다운에 적을 뿐이다
"""
import argparse
import datetime as dt
import json
import sys
import tempfile
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from roles import policy as rp  # noqa: E402
from roles.ops import actions as act, evidence as evmod, facts as factsmod, items as itemchk  # noqa: E402

DEFAULT_POLICY = rp.ROLES / "ops-diagnose.yaml"
PROMPT = "현재 폴더의 facts.json과 evidence.json을 먼저 읽고, 깃발마다 그 증거 파일만 열어 진단 · 제안과 초안 사전 분류를 낸다."


def default_out(week):
    return Path.home() / ".decision-radar" / "ops" / week / "diagnose"


def attempts(out):
    p = Path(out) / "attempts.jsonl"
    return [x for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.is_file() else []


def staged_files(out, ev):
    """출력 폴더의 facts.json · evidence.json · evidence/** → rp.run이 받는 files (등급은 evidence.json이 말한다)."""
    out = Path(out)
    files = {"facts.json": {"text": (out / "facts.json").read_text(encoding="utf-8"), "grade": "D1", "origin": "roles/ops/facts.py"},
             "evidence.json": {"text": (out / "evidence.json").read_text(encoding="utf-8"), "grade": "D1", "origin": "roles/ops/evidence.py"}}
    for rel, meta in ev["files"].items():
        files[rel] = {"text": (out / rel).read_text(encoding="utf-8"), "grade": meta["grade"], "origin": meta["source"]}
    return files


def mark_d2(out, ev):
    """인용이 D2 파일에서 온 진단 · 분류에 `d2: true`를 코드가 붙인다 (모델이 쓴 d2는 check_proposals가 이미 실패시켰다). → 붙인 개수"""
    d2 = {f for f, m in ev["files"].items() if m["grade"] == "D2"}
    n = 0
    for d in out["diagnoses"]:
        if any(q["file"] in d2 for q in d["observed"]):
            d["d2"] = True
            n += 1
    for t in out["triage"]:
        if any(q["file"] in d2 for q in t["reasons"]):
            t["d2"] = True
            n += 1
    return n


def apply_code_rules(out, ev):
    """증거 묶음이 코드로 정한 이유(`items.<id>.code_rule`, 지금은 프리릴리스)를 통과한 출력에 덮어쓴다 (규율 1 — 모델 판단보다 먼저).
    모델이 다르게 냈으면 `model_suggestion` · `model_rule`로 남긴다. 근거 인용은 코드가 증거 파일에서 고른 글자라 검사를 다시 안 거친다. → 덮어쓴 개수"""
    n = 0
    for t in out["triage"]:
        cr = ((ev.get("items") or {}).get(t["item"]) or {}).get("code_rule")
        if not cr and t["rule"] in act.CODE_RULES:
            # 반대 방향 — 코드가 프리릴리스가 아니라고 본 항목을 모델이 그 이유로 고르면 내린다 (W48 llama.cpp b12591: GitHub 표시만 보고 골랐다, #521)
            t["model_suggestion"], t["model_rule"] = t["suggestion"], t["rule"]
            t.update(suggestion="unsure", rule="other", reasons=[], set_by="code",
                     code_note=f"모델이 {t['model_rule']}를 골랐지만 코드 판정(태그 · 빌드 번호)은 아니다 — 사람이 본다")
            t.pop("d2", None)
            n += 1
            continue
        if not cr and t["rule"] in act.NOTICE_RULES:
            # 기각 이유가 아니라 알림 — 구독 밖 유료는 「지금 결제할 만한가」의 문제라 사람이 정한다 (12/11 사용자: W48 Gemini 4 Neon은 결제해서 써 볼 생각으로 남겼다.
            # 기각도 「지금은 안 함」에 가깝다 — GPT-6.2는 지금은 안 쓰지만 잡히긴 해야 한다). 기각을 권하지도 그냥 넘기지도 않고 판단 불가(unsure)로 두어
            # 「사람이 정할 것」으로 보인다. rule은 paid_api 그대로, 비용 근거 인용도 그대로
            if t["suggestion"] != "unsure":
                t["model_suggestion"], t["model_rule"] = t["suggestion"], t["rule"]
            t.update(suggestion="unsure", set_by="code", code_note=act.NOTICE_RULES[t["rule"]])
            n += 1
            continue
        if not cr:
            continue
        if (t["suggestion"], t["rule"]) != ("reject_candidate", cr["rule"]):
            t["model_suggestion"], t["model_rule"] = t["suggestion"], t["rule"]
        t.update(suggestion="reject_candidate", rule=cr["rule"], reasons=list(cr["reasons"]), set_by="code")
        t.pop("d2", None)
        n += 1
    return n


D2_NOTE = "D2 인용 — 이슈 · PR에 싣지 않는다"


def render_md(p, facts, ev):
    """통과한 진단 · 제안 → 사람이 읽는 마크다운. 위험도 · 누가 하나는 코드 표에서 붙는다 — 모델이 쓴 것이 아니다."""
    w = facts["app_runs"]["window"]
    flags = {x["id"]: x for x in facts["flags"]}
    out = [f"# 운영 진단 · 제안 — {p['week']} ({w['from'][:10].replace('-', '.')} ~ {w['to'][:10].replace('-', '.')})", "",
           "> 가설과 제안이다 — 고치지 않았다. 사람이 보고 동의하거나 뺀다. 위험도 · 누가 하나는 코드 표(`roles/ops/actions.py`)가 붙였다.", ""]
    if w.get("in_progress"):
        out += ["> 이 주는 아직 끝나지 않았다 — 숫자는 중간값이다.", ""]
    out += ["## 깃발별 진단", ""]
    if not p["diagnoses"]:
        out += ["고장 · 확인 못 함 깃발이 없다.", ""]
    for d in p["diagnoses"]:
        fl = flags[d["flag_id"]]
        out += [f"### `{d['flag_id']}` — {fl['text']}", "", f"({fl['level']})", "", "**관찰** (증거 원문)", ""]
        out += [f"- 「{q['quote']}」 — `{q['file']}`" for q in d["observed"]]
        if d.get("d2"):
            out += ["", f"> {D2_NOTE}"]
        out += ["", f"**가설** (확신 {d['confidence']}): {d['hypothesis']}", ""]
        if d["proposed"]:
            out += ["**제안**", "", "| 행동 | 대상 | 내용 | 위험도 | 누가 |", "|---|---|---|---|---|"]
            for a in d["proposed"]:
                out.append(f"| `{a['kind']}` | {a['target']} | {a['detail']} | {act.risk_of(a['kind'])} | {act.who_label(a['kind'])} |")
            out.append("")
        if d["unknown"]:
            out += ["**알 수 없는 것**", ""] + [f"- {x}" for x in d["unknown"]] + [""]
        miss = ev["flags"].get(d["flag_id"], {})
        if miss.get("withheld"):
            out += ["**못 넣은 증거**", ""] + [f"- {x['what']} — {x['reason']}" for x in miss["withheld"]] + [""]
    out += ["## 초안 사전 분류", ""]
    if p["triage"]:
        out += ["기각은 사람이 정한다 — 아래는 후보와 근거 인용이다.", "", "| 항목 | 분류 | 이유 종류 | 근거 |", "|---|---|---|---|"]
        for t in p["triage"]:
            why = "<br>".join(f"「{q['quote'][:90]}」 `{q['file'].split('/', 1)[-1]}`" for q in t["reasons"]) or "—"
            if t.get("check_errors"):   # 코드가 내린 항목 — 원래 분류와 걸린 검사를 보인다 (D2 인용 원문은 오류 문장에 짧게만 들어 있다)
                why = f"원래 {t['original_suggestion']} — 검사 실패로 내림: " + "<br>".join(e[:140] for e in t["check_errors"])
            if t.get("d2"):
                why += f"<br>({D2_NOTE})"
            if t.get("set_by") == "code":
                why = ((t["code_note"] + ("<br>" + why if t["reasons"] else "")) if t.get("code_note") else why) + "<br>(코드가 정함" + (f" — 모델은 {t['model_suggestion']} · {t['model_rule']}" if t.get("model_suggestion") else "") + ")"
            out.append(f"| `{t['item']}` | {t['suggestion']} | {t['rule']} ({act.ALL_RULES[t['rule']]}) | {why} |")
        out.append("")
    else:
        out += ["이번 주 사전 분류할 초안이 없다.", ""]
    if p["unknown"]:
        out += ["## 알 수 없는 것", ""] + [f"- {x}" for x in p["unknown"]] + [""]
    if p.get("lookups"):
        out += ["## 웹에서 찾아볼 것", "", "찾기 세션(D2 없음 · 공개 웹만)이 이어받는다 — 결과는 `lookup/`.", ""]
        out += [f"- `{x['id']}` ({x.get('flag_id') or x.get('item_id')}): {x['question']} — {x['why']}" for x in p["lookups"]] + [""]
    out += ["## 증거 묶음", "",
            f"파일 {ev['totals']['files']}개 · {ev['totals']['bytes']}바이트 · 못 넣은 것 {len(ev['withheld'])}건 (D2 · D3 · 상한). 목록은 `evidence.json`."]
    for x in ev["withheld"]:
        out.append(f"- 못 넣음 [{x['grade']}] {x['what']} — {x['reason']}")
    return "\n".join(out) + "\n"


def main(argv=None, bin=None, loaded=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--week", required=True, help="YYYY-Www")
    ap.add_argument("--out", help="출력 폴더 (기본 ~/.decision-radar/ops/<주>/diagnose)")
    ap.add_argument("--snapshots")
    ap.add_argument("--last-weekly")
    ap.add_argument("--data-dir", help="앱 데이터 폴더 (기본 RADAR_APP_DATA > ~/.decision-radar)")
    ap.add_argument("--adr", help="ADR repo 폴더 (기본 RADAR_ADR_REPO > <운영 레포 부모>/adr)")
    ap.add_argument("--policy", default=str(DEFAULT_POLICY))
    ap.add_argument("--dry-run", action="store_true", help="증거 묶음만 임시 폴더에 만들어 요약을 보인다 (모델 · 출력 폴더 없음)")
    a = ap.parse_args(argv)
    if not factsmod.WEEK_RE.match(a.week):
        raise SystemExit(f"주 형식이 아니다: {a.week}")
    pol = rp.load(a.policy)
    out = Path(a.out) if a.out else default_out(a.week)
    env = evmod.Env(a.week, a.snapshots, a.last_weekly, a.data_dir, a.adr)
    loaded = loaded or factsmod.load_runs(env.data_dir)
    facts = factsmod.collect(a.week, env.snapshots, env.last_weekly, env.data_dir, loaded=loaded)
    lv = {}
    for fl in facts["flags"]:
        lv[fl["level"]] = lv.get(fl["level"], 0) + 1
    print(f"운영 진단 {a.week}: 실행 기록 {len(facts['app_runs']['runs'])}건({facts['app_runs']['state']}) · 깃발 {lv or '없음'}")
    if a.dry_run:
        with tempfile.TemporaryDirectory(prefix="ops-evidence-") as td:
            ev = evmod.build(a.week, td, env, facts, loaded)
        print(f"  증거 {ev['totals']['files']}개 · {ev['totals']['bytes']}바이트 · 못 넣은 것 {len(ev['withheld'])} · 초안 {len(ev['items'])}")
        print("  명령: " + " ".join(x if len(x) < 60 else x[:57] + "…" for x in rp.claude_cmd(pol, bin)))
        print("(--dry-run: 돌리지 않았다)")
        return 0
    n = len(attempts(out))
    if n >= pol["limits"]["sessions_per_week"]:
        print(f"시도 {n}회 — 정책 상한 {pol['limits']['sessions_per_week']}을 넘어 실행하지 않는다 ({out / 'attempts.jsonl'})")
        return 2
    out.mkdir(parents=True, exist_ok=True)
    (out / "facts.json").write_text(json.dumps(facts, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    ev = evmod.build(a.week, out, env, facts, loaded)
    print(f"  증거 {ev['totals']['files']}개 · {ev['totals']['bytes']}바이트 · 못 넣은 것 {len(ev['withheld'])} · 초안 {len(ev['items'])}")
    try:
        res = rp.run(pol, staged_files(out, ev), PROMPT, keep=out / "run", bin=bin)
    except rp.PolicyError as e:   # 정책 밖 입력 — 실행하지 않았다
        res = {"status": "run_failed", "errors": [f"정책: {e}"], "meta": {}, "output": None}
    with open(out / "attempts.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"at": dt.datetime.now().astimezone().isoformat(timespec="seconds"), "status": res["status"]}, ensure_ascii=False) + "\n")
    (out / "result.json").write_text(json.dumps({"week": a.week, "status": res["status"], "errors": res["errors"][:30], "item_errors": res.get("item_errors"), "meta": res["meta"],
                                                 "policy": {"role": pol["role"], "sha256": pol["_sha256"]}, "cli_version": rp.cli_version(bin)},
                                                ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    for name in ("proposals.json", "proposals.md"):   # 지난 시도의 통과본이 이번 사실과 어긋난 채 남지 않게
        (out / name).unlink(missing_ok=True)
    if res["status"] == "passed":
        ncode = apply_code_rules(res["output"], ev)
        if ncode:
            print(f"  코드가 정한 이유로 덮어씀 {ncode}건 (프리릴리스)")
        nd2 = mark_d2(res["output"], ev)
        (out / "proposals.json").write_text(json.dumps(res["output"], ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        (out / "proposals.md").write_text(render_md(res["output"], facts, ev), encoding="utf-8")
        if res.get("item_errors"):
            print("  " + itemchk.header(res["item_errors"]))
        print(f"  통과 → {out / 'proposals.md'}" + (f" · D2 인용이 든 제안 {nd2}건(d2 표시)" if nd2 else "") + (f" · 찾을 것 {len(res['output']['lookups'])}건" if res["output"]["lookups"] else ""))
        return 0
    print(f"  {res['status']} — 제안을 사람에게 보내지 않는다 ({out / 'result.json'})")
    for e in res["errors"][:8]:
        print(f"    {e[:160]}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
