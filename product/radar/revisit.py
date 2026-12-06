"""revisit 흐름 — 스파이크 langgraph_spike/runtime.py에서 옮겨 왔다.

list(radar.py list) ─조건마다 병렬─▶ judge(에이전트 + Verdict 구조화 출력) ─▶ decide(radar.py decide --apply)
판정 결과를 손으로 옮기지 않는다 — 변화·알림·기록은 radar.py decide가 정한다 (R3·R4·R8).
에이전트는 실행 엔진(engines.py)이 돌린다 — API · 스텁은 LoopRunner(직접 쓴 루프 loop.py), 구독 CLI는 ClaudeCliRunner (HYO-99).
순서 · 병렬은 plain Python(asyncio)이 부른다 — 처음(0009)엔 LangGraph StateGraph + Send였다 (ADR 0030, HYO-220).
"""

import asyncio
import os

from common import ops
from common.core import check_scope
from common.prompts import REVISIT_INSTRUCTIONS, condition_prompt
from common.schemas import Verdict

from . import corpus, repofile
from .engines import as_runner, limit  # noqa: F401 — limit은 예전 자리(revisit.limit)에서 부르는 곳이 있다
from .tools import PAGE_BUDGET, revisit_tools

# 도구 턴 상한 (HYO-263) = ops.REVISIT_MAX_TURNS 14(HYO-262: 열기·검색 4 + 파일 읽기 6 + 거절 뒤 여유 4) + 이어 읽기 PAGE_BUDGET 3 = 17.
# 열기·검색(corpus_grep 포함) 4 + 이어 읽기 3 + 파일 읽기 6 = 13번이 최대라 예산 거절에 4번이 남는다.
# 구독 CLI는 끝난 뒤 num_turns > 상한 + 2면 답을 버린다 (도구 n번이면 n+2턴 → n ≤ 17까지 맞는다). API 엔진 루프는 도구 턴 17 + 마지막 답 1
REVISIT_MAX_TURNS = ops.REVISIT_MAX_TURNS + PAGE_BUDGET


def revisit_flow(ctx, model, only=None, before_apply=None):
    """→ 흐름 하나 (`await flow(now)` → {report, p3}).
    only = 판정할 (ADR, 조건) 모음 — 지난 실행에서 모델 오류로 끝난 조건만 다시 판정할 때 (HYO-281). None이면 범위 안 조건 전부.
      decide에도 같은 범위를 넘긴다 — 안 그러면 판정하지 않은 조건을 「not checked」로 채워 지난 확정 결과를 덮는다.
    before_apply(decision, p3) = ADR에 쓰기 전에 부른다 (write-ahead, HYO-281) — 부르는 쪽이 알림을 먼저 남긴다. 그 뒤 앱이 멈춰도
      ADR이 「충족을 알았다(last_determined: met)」로 바뀐 채 알림만 사라지는 일이 없다. False를 돌려주면 쓰지 않는다(로그인 오류로 끝난 실행).
      없으면 예전처럼 결정 뒤 바로 쓴다(eval · 스파이크와 같은 결과)."""
    runner = as_runner(model)
    pick = (lambda a, c: True) if only is None else (lambda a, c: (a["id"], c.get("id")) in only)

    async def judge_node(inp):
        adr, cond = inp["adr"], inp["cond"]
        try:
            r = await runner.run(name="condition-judge", system=REVISIT_INSTRUCTIONS, user=condition_prompt(adr, cond, inp["now"]),
                                 schema=Verdict, tools=revisit_tools(ctx), ctx=ctx, max_turns=REVISIT_MAX_TURNS)
        except Exception as e:  # 400·파싱 실패·recursion limit — 안전 실패 (R1)
            row, err = ops.error_row(adr, cond, e)
            return {"rows": [row], "p3": [err]}
        # 병렬이라 ctx.calls 대신 이 판정에서 부른 도구 수로 센다 (엔진이 센다 — 루프는 tool_result 수, CLI는 도구 기록)
        err = [] if r.tool_calls else [{"adr": adr["id"], "condition_id": cond.get("id"), "kind": "tool_call_missing"}]
        return {"rows": [ops.verdict_row(adr, cond, r.structured)], "p3": err}

    async def flow(now):
        served = None
        if ctx.env.get("RADAR_CORPUS"):  # 검색이 URL을 보여 주게 됐다 — 이번 실행에 연 것만 근거 (INV-2, corpus.fresh_served_log)
            served = ctx.env["RADAR_SERVED_LOG"] = corpus.fresh_served_log(ctx.env)
        # 이번 실행에 읽은 repo 범위 — 판정 뒤 근거 확인에 쓴다 (repofile.enforce, HYO-262). radar.py INV-2는 repo: URL을 보지 않는다
        log = ctx.env[repofile.SERVED_ENV] = repofile.fresh_log(ctx.env)
        try:
            adrs = ops.radar(ctx, "list", ctx.adr_dir, "--in-scope")
            rows = [ops.human_row(a, c) for a in adrs for c in a.get("revisit_when") or [] if c.get("check_type") == "human" and pick(a, c)]
            outs = await asyncio.gather(*(judge_node({"adr": a, "cond": c, "now": now})
                                          for a in adrs for c in a.get("revisit_when") or [] if c.get("check_type") != "human" and pick(a, c)))
            rows += [r for o in outs for r in o["rows"]]   # 사람 조건 줄 다음에 판정 줄 — 조건 순서대로 (decide가 받는 순서)
            p3 = [p for o in outs for p in o["p3"]]
            rows, held_repo = repofile.enforce(ctx.env, rows)
            rows, held_corpus = corpus.enforce(ctx.env, rows)   # 코퍼스의 커뮤니티 글이 1차 근거로 둔갑하지 않게 (꺼져 있으면 그대로)
            held = held_repo + held_corpus
        finally:
            ctx.env.pop(repofile.SERVED_ENV, None)
            try:
                os.remove(log)
            except OSError:
                pass
        try:
            # radar.py decide가 served 기록을 읽는다(INV-2) — 지우는 것은 그 뒤. 범위(only)는 실제로 판정 줄을 만든 조건 — 그 사이 ADR에서 빠진 조건은 없다
            scope = None if only is None else [(r["adr"], r["condition_id"]) for r in rows]
            if before_apply is None:
                d = ops.decide(ctx, rows, now, only=scope)
            else:
                d = ops.decide(ctx, rows, now, apply=False, only=scope)
                d["files_written"] = ops.apply(ctx, d) if before_apply(d, p3) is not False else []
        finally:
            if served:  # 이번 실행 것이라 다음 실행에 쓸모가 없다 — 남기면 임시 폴더에 쌓인다 (HYO-264)
                try:
                    os.remove(served)
                except OSError:
                    pass
        d["overrides"] = held + d["overrides"]
        return {"report": ops.revisit_report(ctx, d, now), "rows": rows, "p3": p3}

    return flow


async def revisit(ctx, model, now, model_name, only=None, before_apply=None):
    check_scope(ctx)
    runner = as_runner(model)
    log = runner.attach_log(ctx, "revisit", model_name)
    s = await revisit_flow(ctx, runner, only=only, before_apply=before_apply)(now)
    return s["report"], {"p3_errors": s.get("p3") or [], **log.totals()}
