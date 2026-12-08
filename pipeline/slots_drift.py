"""자리 데이터 ↔ 코드 대조 (HYO-297) — ADR repo `radar-slots.yaml`의 「지금 맡은 것」(current) · 「지금 쓰는 방식」(now_via)이
코드가 실제로 부르는 모델 · 방식(구독 CLI면 `claude -p` · `codex exec`)과 같은가.

  python -m pipeline.slots_drift --slots ../adr/radar-slots.yaml

계기: 관문은 W48(HYO-169)부터 claude-haiku-5-5, 등급 재분류는 12/01(HYO-266)부터 구독, eval judge는 HYO-210부터 Claude인데
자리 파일은 그대로였다 → W50 관문 후보 초안(Amazon Ergo 등 4건)이 「현재 담당 gpt-6.1-sol」과 비교하자고 썼다(adr #121로 고침).
코드를 바꿀 때 사람이 ADR repo 파일까지 기억하는 데 기대지 않는다 — 주간 사슬 `slots` 단계가 매주 대 보고, 어긋나면 단계 줄 · Linear 이슈 하나.

대 보는 자리 (이 레포 코드가 정답인 것만):
  gate-classifier  관문 — pipeline.agent.gate_default (= collector/weekly.py DEFAULT_GATE)
  gate-tiers       주간 등급 재분류 — pipeline.agent.tiers_default
  eval-judge       eval/judge/run_judge.py JUDGES[DEFAULT_JUDGE]
  agent-engine     앱 detect · revisit — product/radar/engines.py CLAUDE_CLI_MODEL (앱 엔진이 claude-cli일 때 — 앱 env는 여기서 모른다)
codex 기본 모델(「default」 — codex가 고른다)이면 이름을 몰라 대 보지 않는다. judge · 엔진 상수는 파일을 import하지 않고 ast로 읽는다(사슬에서 무거운 import를 피한다).
"""
import argparse
import ast
import json
import os
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pipeline import agent  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
JUDGE_PY = REPO / "eval" / "judge" / "run_judge.py"
ENGINES_PY = REPO / "product" / "radar" / "engines.py"
TITLE = "[자리 데이터] radar-slots.yaml 「지금 맡은 것」이 코드와 다르다"


def _consts(path, *names):
    """파이썬 파일의 맨 위 상수 → {이름: 값}. 못 읽으면 {}."""
    try:
        tree = ast.parse(Path(path).read_text(encoding="utf-8"))
    except (OSError, SyntaxError, ValueError):
        return {}
    out = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name) and node.targets[0].id in names:
            try:
                out[node.targets[0].id] = ast.literal_eval(node.value)
            except ValueError:
                pass
    return out


VIA = {"claude-cli": "claude -p", "codex-cli": "codex exec"}   # 백엔드 접두 → now_via에 있어야 할 낱말 (구독 CLI). 그 밖(API 등)은 대 보지 않는다


def code_models(env=None, judge_py=JUDGE_PY, engines_py=ENGINES_PY):
    """자리 id → (코드가 부르는 모델 이름, 부르는 방식 낱말 | None, 어디서 읽었나)."""
    out = {}
    for sid, spec, where in (("gate-classifier", agent.gate_default(env), "pipeline/agent.gate_default (= collector/weekly.py DEFAULT_GATE)"),
                             ("gate-tiers", agent.tiers_default(env), "pipeline/agent.tiers_default")):
        backend, _, model = spec.partition("/")
        if model and model != agent.CODEX_DEFAULT_MODEL:
            out[sid] = (model, VIA.get(backend), where)
    j = _consts(judge_py, "JUDGES", "DEFAULT_JUDGE")
    if isinstance(j.get("JUDGES"), dict) and j.get("DEFAULT_JUDGE") in j["JUDGES"]:   # claude judge는 구독 claude -p (codex · gemini는 손으로 고를 때만)
        out["eval-judge"] = (j["JUDGES"][j["DEFAULT_JUDGE"]], "claude -p" if j["DEFAULT_JUDGE"] == "claude" else None,
                             "eval/judge/run_judge.py JUDGES[DEFAULT_JUDGE]")
    e = _consts(engines_py, "CLAUDE_CLI_MODEL")
    if e.get("CLAUDE_CLI_MODEL"):
        out["agent-engine"] = (e["CLAUDE_CLI_MODEL"], "claude -p", "product/radar/engines.py CLAUDE_CLI_MODEL (앱 엔진 claude-cli)")
    return out


def check(slots_path, env=None, **kw):
    """→ 어긋난 자리 [{slot, field, file, code, where}]. field = current(모델) · now_via(부르는 방식 — 모델은 같고 API → 구독만 바뀐 gate-tiers).
    자리 파일에 없는 자리는 보지 않는다. 파일을 못 읽으면 예외 (사슬이 단계 줄에 적는다)."""
    from pipeline.slots import load_slots
    slots = {s["id"]: s for s in load_slots(slots_path)["slots"]}
    rows = []
    for sid, (model, via, where) in code_models(env, **kw).items():
        s = slots.get(sid)
        if s is None:
            continue
        for field, want in (("current", model), ("now_via", via)):
            got = [str(x) for x in (s.get(field) or [])]
            if want and want.lower() not in " ".join(got).lower():
                rows.append({"slot": sid, "field": field, "file": got, "code": want, "where": where})
    return rows


def line(rows):
    """주간 사슬 단계 줄에 붙는 꼬리 — 어긋남이 없으면 빈 문자열."""
    if not rows:
        return ""
    return " · 자리 데이터 어긋남 " + "; ".join(f"{r['slot']} {r['field']}: 파일 {', '.join(r['file']) or '없음'} ≠ 코드 {r['code']}" for r in rows)


def issue_body(rows, week):
    lines = [f"주간 사슬 {week}의 `slots` 단계가 ADR repo `radar-slots.yaml`의 `current`(지금 맡은 것)를 코드와 대 봤다 (HYO-297).", ""]
    lines += [f"- **{r['slot']}** `{r['field']}`: 파일 `{', '.join(r['file']) or '없음'}` · 코드 `{r['code']}` ({r['where']})" for r in rows]
    lines += ["", "왜 중요한가: 자리 질의 · detect 초안이 「지금 맡은 것」과 후보를 견준다. 낡으면 초안이 틀린 대상과 비교한다 "
              "(W50 관문 초안 4건이 gpt-6.1-sol과 비교 — adr #121).",
              "고치는 곳: ADR repo `radar-slots.yaml`의 그 자리 `current` · `now_via` (브랜치 → PR). 코드 쪽이 잘못이면 코드를 고친다. 고치면 사람이 닫는다.",
              "", "자동 생성 — `pipeline/slots_drift.py` (HYO-297)"]
    return "\n".join(lines)


def alert(rows, week, linear):
    """열린 같은 제목 이슈가 있으면 댓글, 없으면 새 이슈 → 한 줄. linear = collector.health.Linear."""
    from collector import health
    d = linear.q("""query($team: ID!, $title: String!) { issues(first: 5, filter: {team: {id: {eq: $team}}, title: {eq: $title},
                 state: {type: {nin: ["completed", "canceled"]}}}) { nodes { id identifier } } }""", team=health.LINEAR_TEAM, title=TITLE)
    nodes = d["issues"]["nodes"]
    if nodes:
        linear.comment(nodes[0]["id"], f"{week}: 아직 어긋남 —" + line(rows).replace(" · 자리 데이터 어긋남", ""))
        return f"댓글 {nodes[0]['identifier']}"
    return f"이슈 {linear.create(TITLE, issue_body(rows, week))['identifier']}"


def main(argv=None):
    ap = argparse.ArgumentParser(prog="pipeline.slots_drift", description=__doc__.splitlines()[0])
    ap.add_argument("--slots", required=True, help="ADR repo radar-slots.yaml")
    ap.add_argument("--alert-week", help="어긋나면 Linear에 알린다 (주간 사슬 slots 단계 — LINEAR_API_KEY 없으면 건너뜀)")
    ap.add_argument("--state", help="--alert-week: 주마다 한 번만 알리게 남기는 파일")
    a = ap.parse_args(argv)
    rows = check(a.slots)
    if not a.alert_week:
        print(json.dumps({"drift": rows, "code": {k: {"model": v[0], "via": v[1]} for k, v in code_models().items()}}, ensure_ascii=False, indent=1))
        return 1 if rows else 0
    if not rows:
        print("어긋남 없음")
        return 0
    from collector import health
    key = health.env_value("LINEAR_API_KEY")
    if not key:
        print("LINEAR_API_KEY 없음 (.env) — Linear 알림을 건너뛴다")
        return 0
    st_path = Path(a.state) if a.state else None
    st = json.loads(st_path.read_text(encoding="utf-8")) if st_path and st_path.exists() else {}
    if a.alert_week not in st:
        st[a.alert_week] = alert(rows, a.alert_week, health.Linear(key))
        if st_path:
            st_path.parent.mkdir(parents=True, exist_ok=True)
            st_path.write_text(json.dumps(st, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(st[a.alert_week])
    return 0


if __name__ == "__main__":
    sys.exit(main())
