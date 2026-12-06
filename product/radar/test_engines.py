"""실행 엔진 회귀 — 구독 없이 돈다 (HYO-99 2단계). 가짜 CLI(fake_cli.py)가 MCP 서버(mcp_tools.py)를 실제로 띄워 도구를 부른다.

  python product/radar/test_engines.py

1. ClaudeCliRunner가 API 키를 지우고 · 내장 도구를 끄고 · 사용자 설정을 안 읽고 · strict MCP로만 띄우는지
2. MCP 서버가 허용한 읽기 도구만 보이고, 도구 기록이 부모 ctx.events·도구 수에 합쳐지는지 (P3 tool_call_missing의 근거)
3. revisit 가드(본 URL만 · 열기·검색 4회)가 LangChain 판과 같은 함수로 집행되는지
4. 실패(로그인·한도 is_error · 결과 모양 이상 · 시간 초과 · 턴 초과)가 EngineError로 끊기는지 — 노드가 model_error로 센다
5. 호출 기록이 billing=subscription · cost_usd None · cost_usd_equiv로 남는지
6. read_repo_file (HYO-262): 폴더 목록(git 추적만) · 비밀 파일 차단(대소문자 · 심볼릭 링크) · revisit 파일 읽기 상한이 두 엔진에서 같고
   예산 둘을 다 쓰고 거절당해도 턴 상한 안인지
"""

import asyncio
import json
import os
import sys
import subprocess
import tempfile
import time
from pathlib import Path

sys.path[0] = str(Path(__file__).resolve().parents[1])  # product/

from radar import engines, mcp_tools  # noqa: E402  — 먼저: spike/common을 import 경로에 올린다
from common import ops  # noqa: E402
from common.core import SKILL_RADAR, Ctx  # noqa: E402
from common.schemas import Verdict  # noqa: E402
from radar.detect_schemas import Triage  # noqa: E402
from radar.tools import DETECT_TOOLS, LOOKUP_BUDGET, REVISIT_TOOLS, detect_tools  # noqa: E402

FAKE = str(Path(__file__).resolve().parent / "fake_cli.py")
fails = []


def check(name, ok, detail=None):
    print(f"  {'ok  ' if ok else 'FAIL'} {name}" + ("" if ok else f" — {detail}"))
    if not ok:
        fails.append(name)


def make_ctx(td):
    repo = Path(td) / "repo"
    (repo / "data").mkdir(parents=True)
    (repo / "data" / "stats.json").write_text('{"doc_count": 120000}', encoding="utf-8")
    targets = Path(td) / "radar-targets.json"
    targets.write_text(json.dumps([{"repo": "medical-mate", "path": str(repo)}]), encoding="utf-8")
    env = {**os.environ, "ANTHROPIC_API_KEY": "sk-test-should-be-stripped", "ANTHROPIC_AUTH_TOKEN": "tok-test",
           "RADAR_TARGETS": str(targets), "RADAR_ADR_DIR": str(Path(td) / "adr"), "RADAR_DRY_RUN": "1"}
    c = Ctx.from_env(env, radar_py=SKILL_RADAR)
    CTX.append(c)
    return c


CTX = []  # 대본을 넣을 ctx (runner는 ctx.env로 CLI를 띄운다)


def script(td, name, obj):
    p = Path(td) / f"{name}.json"
    p.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    os.environ["RADAR_FAKE_CLI"] = str(p)
    for c in CTX:
        c.env["RADAR_FAKE_CLI"] = str(p)


VERDICT = {"result": "met", "reason": "corpus_stats 120000 >= 100000", "observed_value": 120000,
           "evidence": [{"url": "repo:medical-mate/data/stats.json", "source_type": "repo"}]}


async def main():
    with tempfile.TemporaryDirectory() as td:
        ctx = make_ctx(td)
        r = engines.ClaudeCliRunner(bin=FAKE, timeout=60)
        log = r.attach_log(ctx, "revisit", "claude-sonnet-5-5")

        # 1·2·5 revisit 판정: 허용 도구(read_repo_file) + 가드에 걸리는 fetch(본 적 없는 URL)
        script(td, "ok", {"calls": [{"tool": "read_repo_file", "args": {"repo": "medical-mate", "path": "data/stats.json"}},
                                     {"tool": "snapshot_fetch", "args": {"url": "https://invented.example/page"}}],
                           "structured": VERDICT})
        before = len(ctx.events)
        res = await r.run(name="condition-judge", system="sys", user="조건: 코퍼스 10만 건 이상. source_hint repo:medical-mate/data/stats.json",
                          schema=Verdict, tools=REVISIT_TOOLS, ctx=ctx, max_turns=8)
        check("구조화 출력이 스키마로 검증된다", isinstance(res.structured, Verdict) and res.structured.result == "met", res)
        check("도구 수 = MCP 서버가 받은 호출(거절 포함) 2", res.tool_calls == 2, res.tool_calls)
        new = ctx.events[before:]
        reads = [e for e in new if e.get("type") == "assistant" and e["message"]["content"][0]["name"] == "Read"]
        check("도구 기록(Read)이 부모 transcript에 합쳐진다", len(reads) == 1 and reads[0]["message"]["content"][0]["input"]["file_path"].endswith("stats.json"), new)
        call = [e for e in new if e.get("type") == "llm_call"]
        check("호출 기록: billing subscription · cost_usd None · cost_usd_equiv", len(call) == 1 and call[0]["billing"] == "subscription"
              and call[0]["cost_usd"] is None and call[0]["cost_usd_equiv"] == 0.0123 and call[0]["agent"] == "condition-judge", call)
        check("totals는 llm_log와 같은 칸", log.totals()["model_calls"] == 1 and log.totals()["input_tokens"] == 105, log.totals())

        # 1 격리 — fake가 본 env·인자
        script(td, "env", {"structured": VERDICT})
        p = await asyncio.create_subprocess_exec(*r.bin, "-p", stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                                                 env=ctx.env)  # 대조: runner를 안 거치고 ctx.env 그대로 띄우면 키가 보인다
        o, _ = await p.communicate(b"x")
        raw = json.loads(o)
        check("대조: runner를 거치지 않으면 fake가 키를 본다 (검사가 무력하지 않다)", raw["_seen_env"]["api_key"] is True, raw["_seen_env"])
        cmd_seen = {}
        orig = engines.asyncio.create_subprocess_exec

        async def spy(*a, **kw):
            cmd_seen["argv"], cmd_seen["env"], cmd_seen["cwd"] = a, kw.get("env"), kw.get("cwd")
            return await orig(*a, **kw)
        engines.asyncio.create_subprocess_exec = spy
        try:
            await r.run(name="x", system="s", user="u", schema=Verdict, tools=REVISIT_TOOLS, ctx=ctx, max_turns=8)
        finally:
            engines.asyncio.create_subprocess_exec = orig
        argv = list(cmd_seen["argv"])
        check("API 키를 지운다 (구독으로만)", not {"ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"} & set(cmd_seen["env"]), sorted(cmd_seen["env"])[:5])
        check("내장 도구 끔 · 사용자 설정 안 읽음 · strict MCP · 세션 저장 안 함", argv[argv.index("--tools") + 1] == ""
              and argv[argv.index("--setting-sources") + 1] == "" and "--strict-mcp-config" in argv and "--no-session-persistence" in argv, argv)
        check("--bare를 쓰지 않는다 (구독 로그인을 안 읽는다)", "--bare" not in argv)
        check("빈 실행 폴더에서 띄운다", engines.RUN_NAME.match(Path(cmd_seen["cwd"]).name) and str(Path(cmd_seen["cwd"])) not in str(Path.cwd()))
        check("허용 목록 = revisit 도구 3개", [x for x in argv if x.startswith("mcp__radar__")] ==
              ["mcp__radar__snapshot_fetch", "mcp__radar__snapshot_search", "mcp__radar__read_repo_file"], argv)

        # 2 detect 도구에는 read_repo_file이 없다 — 서버도 안 보이고 허용 목록에도 없다
        script(td, "detect", {"calls": [{"tool": "read_repo_file", "args": {"repo": "medical-mate", "path": "data/stats.json"}}],
                              "structured": {"candidates": [], "excluded": []}})
        res = await r.run(name="detect-triage", system="s", user="u", schema=Triage, tools=DETECT_TOOLS, ctx=ctx, max_turns=8)
        check("detect: 허용 밖 도구는 안 불린다 (도구 수 0)", res.tool_calls == 0, res)

        # 3 코퍼스가 켜지면 detect에 corpus_grep이 붙고 MCP로 실제로 돈다 (DCI, HYO-201) — 꺼지면 예전 두 개
        check("detect 도구: 코퍼스 끔 = snapshot 두 개 + repo_grep", [t.name for t in detect_tools(ctx)] == ["snapshot_fetch", "snapshot_search", "repo_grep"])
        check("detect 도구: 초안 단계에는 repo_grep이 없다 (거르기가 찾아본 결과를 받는다)",
              [t.name for t in detect_tools(ctx, "draft")] == ["snapshot_fetch", "snapshot_search"])
        corpus, snap = Path(td) / "items.jsonl", Path(td) / "snap"
        snap.mkdir()
        corpus.write_text(json.dumps({"url": "https://github.com/vllm-project/vllm/releases/tag/v1", "title": "vllm v1",
                                      "text": "Breaking: drop CUDA 12"}) + "\n", encoding="utf-8")
        ctx.env.update({"RADAR_CORPUS": str(corpus), "RADAR_SNAPSHOT_DIR": str(snap)})
        tools = detect_tools(ctx)
        check("detect 도구: 코퍼스 켬 = + corpus_grep", [t.name for t in tools] == ["snapshot_fetch", "snapshot_search", "repo_grep", "corpus_grep"])
        script(td, "grep", {"calls": [{"tool": "corpus_grep", "args": {"pattern": "cuda 1[23]"}}],
                            "structured": {"candidates": [], "excluded": []}})
        res = await r.run(name="detect-triage", system="s", user="u", schema=Triage, tools=tools, ctx=ctx, max_turns=8)
        cmd = [e for e in ctx.events if "snapshot grep" in json.dumps(e)]
        check("corpus_grep이 MCP로 불린다 (radar.py snapshot grep)", res.tool_calls == 1 and cmd, res)
        out = json.loads(ops.corpus_grep(ctx, "cuda 1[23]"))
        check("corpus_grep은 맞은 항목 · 줄을 돌려준다", out["ok"] and out["results"][0]["lines"] == ["Breaking: drop CUDA 12"], out)
        for k in ("RADAR_CORPUS", "RADAR_SNAPSHOT_DIR"):
            ctx.env.pop(k)

        # 3b 우리 코드 찾기 (HYO-205) — repo_grep이 MCP로 돌고, 「안 쓴다」는 말은 그 기록과 대조된다
        from radar import detect_ops
        code = Path(td) / "code"
        (code / "src").mkdir(parents=True)
        (code / "fixture").mkdir()
        (code / "src" / "app.py").write_text("import zz_widget\n\nzz_widget.spin()\n", encoding="utf-8")
        (code / "README.md").write_text("zz_gadget 을 쓴다고 적힌 문서", encoding="utf-8")               # 문서는 코드가 아니다
        (code / "fixture" / "fake.py").write_text("import zz_gadget\n", encoding="utf-8")              # exclude — 내 스택이 아닌 폴더
        subprocess.run(["git", "init", "-q", str(code)], check=True)
        subprocess.run(["git", "-C", str(code), "add", "-A"], check=True)
        ctx.targets, ctx.excludes = {"mine": str(code), "nogit": str(Path(td) / "repo")}, {"mine": ["fixture"]}
        out = json.loads(ops.repo_grep(ctx, "zz_widget"))
        check("repo_grep: 쓰는 곳을 줄 단위로 센다", out["ok"] and out["by_repo"] == {"mine": 2} and out["hits"][0]["path"] == "src/app.py", out)
        check("repo_grep: git이 아닌 repo는 0곳이 아니라 못 읽음", out["unread_repos"] == ["nogit"], out)
        ctx.targets = {"mine": str(code)}
        out = json.loads(ops.repo_grep(ctx, "zz_gadget"))
        check("repo_grep: 문서 · exclude 폴더는 우리 코드가 아니다 (0곳)", out["ok"] and out["total"] == 0 and not out["unread_repos"], out)
        check("repo_grep: 정규식 오류는 ok=false", json.loads(ops.repo_grep(ctx, "zz_(")).get("ok") is False)
        tmap = Path(td) / "targets-code.json"
        tmap.write_text(json.dumps([{"repo": "mine", "path": str(code), "exclude": ["fixture"]}]), encoding="utf-8")
        ctx.env["RADAR_TARGETS"] = str(tmap)
        n0 = len(ctx.events)
        script(td, "rgrep", {"calls": [{"tool": "repo_grep", "args": {"pattern": "zz_absent"}}], "structured": {"candidates": [], "excluded": []}})
        res = await r.run(name="detect-triage", system="s", user="u", schema=Triage, tools=DETECT_TOOLS, ctx=ctx, max_turns=8)
        rec = [e["message"]["content"][0] for e in ctx.events[n0:] if e.get("type") == "assistant" and e["message"]["content"][0]["name"] == "Grep"]
        check("repo_grep이 MCP로 불리고 기록(패턴 · 개수)이 부모에 남는다", res.tool_calls == 1 and rec and rec[0]["input"]["pattern"] == "zz_absent"
              and rec[0]["input"]["total"] == 0, rec)
        ex = lambda **kw: {"url": "u", "reason": "미사용", **kw}   # noqa: E731
        cu = lambda e: detect_ops.check_unused(ctx, [e])[0].get("usage_check")   # noqa: E731
        check("대조: 주장이 없으면 건드리지 않는다", cu(ex()) is None)
        check("대조: 돌린 패턴이 0곳이면 확인됨", cu(ex(unused_claim=True, checked=["zz_absent"]))["verified"] is True)
        check("대조: 패턴을 안 적으면 확인 안 됨", cu(ex(unused_claim=True))["verified"] is False)
        check("대조: 돌린 적 없는 패턴이면 확인 안 됨", cu(ex(unused_claim=True, checked=["zz_never_ran"]))["why"] == "적은 패턴을 실제로 돌린 기록이 없다")
        ops.repo_grep(ctx, "zz_widget")   # 지금 대상(mine만)으로 다시 — 기록은 패턴마다 마지막 것
        check("대조: 쓰는 곳이 나온 패턴이면 확인 안 됨", cu(ex(unused_claim=True, checked=["zz_widget"]))["why"] == "쓰는 곳이 나왔다")
        ctx.targets = {"mine": str(code), "nogit": str(Path(td) / "repo")}
        ops.repo_grep(ctx, "zz_absent2")
        check("대조: 코드를 못 읽은 repo가 있으면 확인 안 됨", cu(ex(unused_claim=True, checked=["zz_absent2"]))["why"] == "코드를 못 읽은 repo가 있다")
        rep = detect_ops.detect_report(ctx, "2026-11-20T00:00:00+09:00", skipped=[], dropped=[], written=[], failed=[],
                                       excluded=detect_ops.check_unused(ctx, [ex(unused_claim=True, checked=["zz_absent"]), ex(unused_claim=True)]))
        check("보고서: 확인된 것과 안 된 것을 따로 센다", rep["unused"]["verified"] == ["u"] and rep["unused"]["unverified"][0]["why"] == "찾아본 패턴을 적지 않았다", rep["unused"])
        # 3c 보안 소식은 「안 쓴다」로 못 뺀다 — 관문의 security 표시 · 되돌릴 것 고르기 · 초안에 적는 줄 (사용자 2026-11-20)
        snapd = Path(td) / "snap-sec"
        snapd.mkdir()
        (snapd / "gate.json").write_text(json.dumps({
            "https://x/sec": {"kept_by": [{"technology": "python", "tier": "L0", "change": "security"}]},
            "https://x/brk": {"kept_by": [{"technology": "fastapi", "tier": "L4", "change": "breaking"}]}}), encoding="utf-8")
        check("보안 표시: gate.json이 없으면 빈 집합 (예전 입력 · 픽스처는 그대로)", detect_ops.security_urls(ctx) == set())
        ctx.env["RADAR_SNAPSHOT_DIR"] = str(snapd)
        sec = detect_ops.security_urls(ctx)
        check("보안 표시: 관문이 security로 남긴 url만", sec == {"https://x/sec"}, sec)
        exs = [{"url": "https://x/sec", "reason": "문제 모듈 미사용", "unused_claim": True, "checked": ["zz_absent"]},
               {"url": "https://x/sec", "reason": "HTTP/2 서버를 열지 않는다"},                      # 표시 없이 버린 것도 말로 잡는다 (W47)
               {"url": "https://x/sec", "reason": "스택에 없는 기술의 권고"},
               {"url": "https://x/brk", "reason": "미사용", "unused_claim": True, "checked": ["zz_absent"]}]
        back = detect_ops.unused_security(exs, sec)
        check("되돌릴 것: 버린 보안 소식은 이유와 무관하게 전부 — 보안이 아닌 소식은 그대로 (HYO-206)", back == exs[:3], back)
        # 3d 자리 질의가 고른 후보는 거르기가 다시 빼지 못한다 — 대상 repo가 적힌 자리만 넘긴다
        gate = json.loads((snapd / "gate.json").read_text(encoding="utf-8"))
        gate["https://x/model"] = {"kept_by": [], "slots": [{"slot": "judge", "name": "채점", "repo": "mine", "role": "루브릭 채점", "fit": 2, "reason": "비교해 볼 만"},
                                                            {"slot": "old", "name": "뺀 repo의 자리", "repo": "gone", "role": "r", "fit": 2, "reason": "x"}]}
        gate["https://x/other"] = {"kept_by": [], "slots": [{"slot": "old", "name": "n", "repo": "gone", "role": "r", "fit": 2, "reason": "x"}]}
        (snapd / "gate.json").write_text(json.dumps(gate), encoding="utf-8")
        ctx.targets = {"mine": str(code)}
        sl = detect_ops.slot_reasons(ctx)
        check("자리 후보: 대상 repo의 자리만 (뺀 repo의 자리는 넘기지 않는다)", list(sl) == ["https://x/model"] and [h["slot"] for h in sl["https://x/model"]] == ["judge"], sl)
        exs2 = exs + [{"url": "https://x/model", "reason": "코드에 아직 채점 모델 사용처 없음"}, {"url": "https://x/other", "reason": "스택 밖"}]
        pairs = detect_ops.to_rescue(exs2, sec, set(sl))
        check("되돌릴 것: 보안 3 + 자리 후보 1, 이유가 붙는다", [(e["url"], w) for e, w in pairs] ==
              [("https://x/sec", "security"), ("https://x/sec", "security"), ("https://x/sec", "security"), ("https://x/model", "slot")], pairs)
        sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # 레포 루트 — pipeline 패키지
        from pipeline import detect_feed
        sj ={"per_slot": {"judge": [{"id": "a", "fit": 3, "reason": "r1", "rank": 1}], "gate": [{"id": "a", "fit": 2, "reason": "r2", "rank": 2}, {"id": "b", "fit": 2, "reason": "r3", "rank": 1}]},
              "slot_names": {"judge": "채점", "gate": "관문"}, "slot_repos": {"judge": "mine", "gate": "mine"}, "slot_roles": {"judge": "루브릭 채점"}}
        hits = detect_feed.slot_hits(sj, "a")
        check("입력 만들기: 항목이 든 자리를 전부 넘긴다 (repo · 역할 · 이유)", [(h["slot"], h["repo"], h["fit"], h["role"]) for h in hits] ==
              [("judge", "mine", 3, "루브릭 채점"), ("gate", "mine", 2, None)], hits)
        check("입력 만들기: 예전 slots.json(repo 없음)도 돈다", detect_feed.slot_hits({"per_slot": {"j": [{"id": "a", "fit": 2, "reason": "r"}]}}, "a")[0]["repo"] is None)
        # 3e 거르기의 답을 코드가 맞춘다 (HYO-206 — W46 세 번에서 갈린 것): 관문과 어긋나는 「스택에 없다」 · 답을 빠뜨린 소식 · 같은 내용 붙이기 · 이름
        nots = [{"url": "https://x/sec", "reason": "어느 manifest에도 없는 의존성이다", "why": "not_ours"},
                {"url": "https://x/sec", "reason": "보안 내용이 없는 patch", "why": "routine"},
                {"url": "https://x/brk", "reason": "어느 manifest에도 없는 의존성이다", "why": "not_ours"}]
        check("되돌릴 것: 보안 소식은 「우리 것이 아니다」든 「일상 릴리스」든 되돌린다 — 보안 아닌 소식은 같은 이유여도 그대로",
              detect_ops.unused_security(nots, sec) == nots[:2], detect_ops.unused_security(nots, sec))
        feed3 = [{"url": u} for u in ("https://x/sec", "https://x/brk", "https://x/model", "https://x/gone")]
        c3 = [{"technology": "Python", "source_urls": ["https://x/sec"]}]
        miss = detect_ops.unanswered(feed3, c3, [{"url": "https://x/brk", "reason": "r"}])
        check("답 없는 소식: 후보에도 버린 것에도 없는 url", miss == ["https://x/model", "https://x/gone"], miss)
        pairs = detect_ops.to_rescue([], sec | {"https://x/gone2"}, set(sl), ["https://x/model", "https://x/gone", "https://x/sec"])
        check("답 없는 소식: 다시 묻는다 — 자리 후보 · 보안이면 그 이유로", [(e["url"], w) for e, w in pairs] ==
              [("https://x/model", "slot"), ("https://x/gone", "missing"), ("https://x/sec", "security")], pairs)
        c4 = [{"technology": "Langfuse", "source_urls": ["https://x/a"]}, {"technology": "Python", "source_urls": ["https://x/sec"]}]
        e4 = [{"url": "https://x/b", "reason": "a와 같은 내용", "why": "duplicate", "duplicate_of": "https://x/a"},
              {"url": "https://x/c", "reason": "같은 내용", "why": "duplicate", "duplicate_of": "https://x/none"},
              {"url": "https://x/d", "reason": "일상 릴리스", "why": "routine", "duplicate_of": "https://x/a"},
              {"url": "https://x/sec", "reason": "후보에도 있는 url"}]
        left, folded = detect_ops.fold_duplicates(c4, e4)
        check("같은 내용: 가리킨 후보의 근거에 붙이고 버린 것에서 뺀다", c4[0]["source_urls"] == ["https://x/a", "https://x/b"]
              and folded == [{"url": "https://x/b", "into": "https://x/a", "reason": "a와 같은 내용"}], (c4, folded))
        check("같은 내용: 후보를 가리키지 않거나 duplicate가 아니면 그대로 · 후보에도 있는 url의 버린 줄은 뺀다",
              [e["url"] for e in left] == ["https://x/c", "https://x/d"], left)
        gate["https://x/two"] = {"kept_by": [{"technology": "langfuse", "tier": "L5", "change": "security"}, {"technology": "langfuse", "tier": "L3", "change": "security"}]}
        gate["https://x/mix"] = {"kept_by": [{"technology": "langchain", "tier": "L4", "change": "breaking"}, {"technology": "python", "tier": "L0", "change": "eol"}]}
        (snapd / "gate.json").write_text(json.dumps(gate), encoding="utf-8")
        tech = detect_ops.gate_tech(ctx)
        check("관문 이름: 관문이 한 기술로 남긴 소식만 (같은 기술의 두 등급은 하나 · 기술이 둘이면 뺀다)",
              tech == {"https://x/sec": "python", "https://x/brk": "fastapi", "https://x/two": "langfuse"}, tech)
        # 자리 후보의 이름은 자리 질의가 붙인 모델 이름 — 대상 repo의 자리만 · 관문 이름보다 먼저 · 자리마다 다르면 고르지 않는다
        slot = lambda repo, model: {"slot": "s", "name": "n", "repo": repo, "role": "r", "fit": 2, "reason": "x", "model": model}   # noqa: E731
        gate["https://x/new"] = {"kept_by": [{"technology": "claude-sonnet-5-5", "tier": "L2", "change": "breaking"}], "slots": [slot("mine", "Claude Fable 5.2"), slot("mine", "Claude Fable 5.2")]}
        gate["https://x/gone-slot"] = {"kept_by": [{"technology": "openai", "tier": "L5", "change": "deprecation"}], "slots": [slot("gone", "GPT-6.1 Terra")]}
        gate["https://x/split"] = {"kept_by": [], "slots": [slot("mine", "Kimi K3.1"), slot("mine", "Kimi K3.1 Pro")]}
        (snapd / "gate.json").write_text(json.dumps(gate), encoding="utf-8")
        tech = detect_ops.gate_tech(ctx)
        check("자리 후보 이름: 자리 질의의 모델 이름이 관문 이름보다 먼저 · 뺀 repo의 자리는 안 본다 · 이름이 갈리면 고르지 않는다",
              (tech.get("https://x/new"), tech.get("https://x/gone-slot"), tech.get("https://x/split"), tech.get("https://x/model")) ==
              ("Claude Fable 5.2", "openai", None, None), tech)
        hit = detect_feed.slot_hits({"per_slot": {"j": [{"id": "a", "fit": 2, "reason": "r", "model": "Kimi K3.1 Pro"}]}}, "a")[0]
        check("입력 만들기: 자리 질의의 모델 이름을 넘긴다", hit["model"] == "Kimi K3.1 Pro", hit)
        c5 = [{"technology": "Python", "source_urls": ["https://x/sec"]}, {"technology": "FastAPI", "source_urls": ["https://x/sec", "https://x/brk"]},
              {"technology": "Kimi", "source_urls": ["https://x/model"]}, {"technology": "Py", "source_urls": ["https://x/sec", "https://x/model"]},
              {"technology": "python", "source_urls": ["https://x/sec"]}]
        ren = detect_ops.fix_names(c5, tech)
        check("이름 고정: 근거가 전부 관문 소식이고 기술이 하나일 때만 관문 이름으로", [c["technology"] for c in c5] == ["python", "FastAPI", "Kimi", "Py", "python"]
              and ren == [{"source_urls": ["https://x/sec"], "model": "Python", "gate": "python"}], (c5, ren))
        rep = detect_ops.detect_report(ctx, "2026-11-21T00:00:00+09:00", skipped=[], dropped=[], written=[], failed=[], excluded=[],
                                       notes={"folded": folded, "missing": miss, "unanswered": [], "renamed": ren})
        check("보고서: 코드가 맞춘 것을 따로 적는다 · 맞춘 것이 없으면 칸이 없다", rep["triage"]["missing"] == miss and "triage" not in
              detect_ops.detect_report(ctx, "2026-11-21T00:00:00+09:00", skipped=[], dropped=[], written=[], failed=[], excluded=[],
                                       notes={"folded": [], "missing": [], "unanswered": [], "renamed": []}), rep)
        ops.repo_grep(ctx, "zz_absent")
        lines = detect_ops.usage_lines(ctx, ["zz_absent", "zz_widget", "zz_never_ran"])
        check("초안에 적는 줄: 개수는 기록에서 읽는다", "mine 0곳" in lines[0] and "mine 2곳" in lines[1] and "돌린 기록 없음" in lines[2], lines)
        body = detect_ops.with_usage(ctx, {"research_note": ["a"]}, {"checked": ["zz_absent"]})
        check("초안 서술에 코드 찾기 줄을 코드가 덧붙인다", body["research_note"][0] == "a" and "zz_absent" in body["research_note"][1], body)
        check("찾아본 것이 없으면 서술은 그대로", detect_ops.with_usage(ctx, {"research_note": ["a"]}, {}) == {"research_note": ["a"]})
        ctx.env.pop("RADAR_SNAPSHOT_DIR")
        ctx.targets, ctx.excludes = {"medical-mate": str(Path(td) / "repo")}, {}
        ctx.env["RADAR_TARGETS"] = str(Path(td) / "radar-targets.json")

        # 4 실패
        for nm, sc, kw in [("is_error(로그인·한도)", {"is_error": True, "subtype": "error_during_execution", "structured": None}, {}),
                           ("결과 모양 이상", {"stdout": "not json"}, {}),
                           ("structured_output 없음", {"structured": None}, {}),
                           ("스키마 불일치", {"structured": {"result": "met"}}, {}),
                           ("턴 초과", {"structured": VERDICT, "num_turns": 30}, {}),
                           ("시간 초과 → 프로세스 종료", {"structured": VERDICT, "sleep": 20}, {"timeout": 2})]:
            script(td, "f", sc)
            rr = engines.ClaudeCliRunner(bin=FAKE, **({"timeout": 60} | kw))
            t0 = time.time()
            try:
                await rr.run(name="x", system="s", user="u", schema=Verdict, tools=REVISIT_TOOLS, ctx=ctx, max_turns=8)
                check(f"실패: {nm} → EngineError", False, "예외 없음")
            except engines.EngineError as e:
                check(f"실패: {nm} → EngineError", "engine_error" in str(e), e)
            if nm.startswith("시간"):
                check("시간 초과는 제한 시간 안에 끊긴다", time.time() - t0 < 15, time.time() - t0)

        # 로그아웃 상태의 claude -p는 JSON이 아니라 「Not logged in」 글자만 내고 exit 1 (HYO-278) — 원문이 EngineError에 남아야 앱이 로그인 안내로 바꾼다
        script(td, "f", {"stdout": "Not logged in \u00b7 Please run /login"})
        rr = engines.ClaudeCliRunner(bin=FAKE, timeout=60)
        try:
            await rr.run(name="x", system="s", user="u", schema=Verdict, tools=REVISIT_TOOLS, ctx=ctx, max_turns=8)
            check("로그아웃 CLI 글자 → EngineError", False, "예외 없음")
        except engines.EngineError as e:
            check("로그아웃 CLI 글자 → EngineError에 원문이 남고 로그인 실패로 가려진다", "Not logged in" in str(e) and engines.is_login_error(str(e)), e)
        check("로그인 판별: 다른 실패는 로그인 문제로 보지 않는다", not any(engines.is_login_error(x) for x in [
            "engine_error: 턴 20 > 14 (condition-judge)", "engine_error: timeout 300s (x)", "engine_error: error_max_turns null", None, ""]))

    # 3 가드 — 서버 세션을 직접 (LangChain 판과 같은 check_lookup)
    with tempfile.TemporaryDirectory() as td:
        ctx = make_ctx(td)
        seen = Path(td) / "seen.txt"
        seen.write_text("source_hint: https://docs.example/guard/page", encoding="utf-8")
        env = {**ctx.env, "RADAR_SEEN_FILE": str(seen)}
        _, s = mcp_tools.build(["snapshot_fetch", "snapshot_search"], guard=True, env=env)
        out = json.loads(s.call("snapshot_fetch", {"url": "https://invented.example/x"}, lambda: '{"ok": true}'))
        check("가드: 본 적 없는 URL은 not_offered", out.get("status") == "not_offered", out)
        out = json.loads(s.call("snapshot_fetch", {"url": "docs.example/guard/page/"}, lambda: '{"ok": true, "body": "see https://docs.example/next"}'))
        check("가드: 프롬프트에 나온 URL은 연다 (scheme·끝 / 무시)", out.get("ok") is True, out)
        out = json.loads(s.call("snapshot_fetch", {"url": "https://docs.example/next"}, lambda: '{"ok": true}'))
        check("가드: 도구 결과에 나온 URL도 연다", out.get("ok") is True, out)
        for _ in range(LOOKUP_BUDGET):
            out = json.loads(s.call("snapshot_search", {"query": "q"}, lambda: '{"ok": true, "results": []}'))
        check(f"가드: 열기·검색 합쳐 {LOOKUP_BUDGET}회 넘으면 거절 (거절도 센다)", out.get("status") == "lookup_budget_exhausted", out)
        _, s2 = mcp_tools.build(["snapshot_fetch"], guard=False, env=env)
        out = json.loads(s2.call("snapshot_fetch", {"url": "https://invented.example/x"}, lambda: '{"ok": true}'))
        check("가드 없는 판(detect)은 거절하지 않는다", out.get("ok") is True, out)
        try:
            mcp_tools.main(["--allow", "propose_adr"])
            check("쓰기 도구는 서버가 거부", False)
        except SystemExit as e:
            check("쓰기 도구는 서버가 거부", "읽기 도구만" in str(e), e)

    # LangChain 판 가드도 같은 함수 — 시그니처가 갈라지면 여기서 걸린다
    from radar.tools import check_lookup, lookup_guard
    check("LangChain 가드 = check_lookup", lookup_guard.__code__.co_names.count("check_lookup") == 1 and callable(check_lookup))

    await repo_files()
    await repo_nav()
    await read_budget()
    await hyo263()
    await run_retention()


async def run_retention():
    """판정 폴더 — 정해진 곳 · mcp.json은 지움 · result.json · 14일 지난 것만 정리 (HYO-264)."""
    with tempfile.TemporaryDirectory() as td:
        ctx = make_ctx(td)
        root = Path(td) / "cli-runs"
        ctx.env[engines.RUNS_ENV] = str(root)
        r = engines.ClaudeCliRunner(bin=FAKE, timeout=60)
        script(td, "ok-run", {"calls": [{"tool": "read_repo_file", "args": {"repo": "medical-mate", "path": "data/stats.json"}}], "structured": VERDICT})
        await r.run(name="condition-judge", system="s", user="조건", schema=Verdict, tools=REVISIT_TOOLS, ctx=ctx, max_turns=8)
        runs = sorted(root.iterdir())
        names = sorted(p.name for p in runs[0].iterdir()) if runs else []
        check("판정 폴더: RADAR_CLI_RUNS 아래 · 이름 = 시각-에이전트-", len(runs) == 1 and engines.RUN_NAME.match(runs[0].name)
              and "-condition-judge-" in runs[0].name, [p.name for p in runs])
        check("판정 폴더: mcp.json(환경 변수)은 지우고 seen · tools · result는 남긴다", names == ["result.json", "seen.txt", "tools.jsonl"], names)
        res = json.loads((runs[0] / "result.json").read_text(encoding="utf-8")) if runs else {}
        check("result.json: 성공 · 턴 · 도구 수 · 답", res.get("ok") is True and res.get("tool_calls") == 1 and res.get("num_turns") == 3
              and res.get("structured_output", {}).get("result") == "met", res)
        check("result.json에 API 키가 없다", "sk-test-should-be-stripped" not in json.dumps(res) and "tok-test" not in json.dumps(res))

        script(td, "err-run", {"is_error": True, "subtype": "error_during_execution", "structured": None})
        try:
            await r.run(name="condition-judge", system="s", user="조건", schema=Verdict, tools=REVISIT_TOOLS, ctx=ctx, max_turns=8)
            raised = False
        except engines.EngineError:
            raised = True
        failed = [json.loads((p / "result.json").read_text(encoding="utf-8")) for p in root.iterdir()]
        bad = [x for x in failed if x.get("ok") is False]
        check("실패한 판정도 폴더를 남기고 result.json에 오류 원문", raised and len(bad) == 1 and "error_during_execution" in bad[0].get("error", "")
              and not any((p / "mcp.json").exists() for p in root.iterdir()), bad)

        old = time.time() - 15 * 86400
        stale = root / "20261101-000000-condition-judge-abcdef"
        other = root / "not-ours"
        for p in (stale, other):
            p.mkdir()
            os.utime(p, (old, old))
        fresh = sorted(root.iterdir())
        n = engines.prune_runs(ctx.env)
        left = sorted(p.name for p in root.iterdir())
        check("정리: 14일 지난 판정 폴더만 지운다 (이름 모양이 다른 폴더 · 최근 폴더는 남긴다)", n >= 1 and not stale.exists() and other.exists()
              and len(left) == len(fresh) - 1, (n, left))
        check("남길 날 수: 못 읽는 값은 14 · 0이면 지난 것 전부",
              engines.keep_days({engines.KEEP_ENV: "x"}) == 14 and engines.keep_days({engines.KEEP_ENV: "0"}) == 0 and engines.keep_days({}) == 14)
        r.attach_log(ctx, "revisit", "m")   # 흐름 시작에 정리가 돈다 — 0일이면 이름 맞는 지난 폴더가 다 지워진다
        ctx.env[engines.KEEP_ENV] = "0"
        r.attach_log(ctx, "revisit", "m")
        check("흐름 시작(attach_log)에 정리 · 0일이면 이름 맞는 폴더는 모두 지움, 남의 폴더는 그대로",
              sorted(p.name for p in root.iterdir()) == ["not-ours"], sorted(p.name for p in root.iterdir()))


MARK = "SECRET-MARKER-262"
FAKE_KEY = "-----BEGIN " + "OPENSSH PRIVATE KEY-----\n" + MARK + "\n"


def write_tree(root, files):
    for rel, body in files.items():
        p = Path(root) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")


async def repo_files():
    """6 폴더 목록 · 비밀 파일 (HYO-262)."""
    with tempfile.TemporaryDirectory() as td:
        ctx = make_ctx(td)  # medical-mate = git이 아닌 폴더
        rd = lambda path, repo="g": ops.read_repo_file(ctx, repo, path)   # noqa: E731
        js = lambda path, repo="g": json.loads(rd(path, repo))            # noqa: E731

        out = js(".", "medical-mate")
        check("폴더 목록: git이 아닌 대상은 목록을 주지 않는다", out.get("status") == "not_listable" and "stats.json" not in json.dumps(out) and "dirs" not in out, out)
        check("폴더 목록: git이 아닌 대상도 파일 읽기는 그대로", js("data/stats.json", "medical-mate").get("ok") is True)

        g = Path(td) / "gitrepo"
        write_tree(g, {"README.md": "r", "src/app.py": "x", "src/deep/mod.py": "y", "gone.py": "z", ".env": MARK, "prod.env": MARK,
                       "conf/.env.local": MARK, ".env.example": "API_KEY=", "keys/id_ed25519": MARK, "keys/id_ed25519.pub": "ssh-ed25519 AAAA",
                       "keys/server.pem": MARK, "keys/renamed.txt": FAKE_KEY})
        subprocess.run(["git", "init", "-q", str(g)], check=True)
        subprocess.run(["git", "-C", str(g), "add", "-A", "-f"], check=True)
        subprocess.run(["git", "-C", str(g), "remote", "add", "origin", f"https://{MARK}@example.invalid/x.git"], check=True)
        write_tree(g, {"untracked.txt": "u", "src/untracked.py": "u", "logs/a.log": "u"})
        (g / "gone.py").unlink()
        ctx.targets = {"g": str(g)}

        n0 = len(ctx.events)
        root = js(".")
        check("폴더 목록: 루트(.) — 추적하는 것만 (추적 안 한 파일 · 폴더 · .git · 지운 파일은 없다)", root.get("ok") is True and root.get("type") == "directory"
              and root["dirs"] == ["conf", "keys", "src"] and root["files"] == [".env", ".env.example", "README.md", "prod.env"]
              and root["truncated"] is False and root["total"] == 7, root)
        check("폴더 목록: 근거 url · source_type", root.get("url") == "repo:g/" and root.get("source_type_hint") == "repo", root)
        check("폴더 목록: path 빈 문자열도 루트", js("").get("type") == "directory" and js("") == root, js(""))
        sub = js("src/")
        check("폴더 목록: 하위 폴더 바로 아래만", sub.get("dirs") == ["deep"] and sub.get("files") == ["app.py"] and sub.get("url") == "repo:g/src/", sub)
        check("폴더 목록도 Read로 기록한다 (격리 검사가 본다)", any(e["message"]["content"][0]["name"] == "Read" for e in ctx.events[n0:]))
        empty = js("logs")
        check("폴더 목록: 추적하는 것이 없는 폴더는 빈 목록 + 그렇다는 표시", empty.get("ok") is True and empty.get("total") == 0 and "추적" in empty.get("note", ""), empty)
        check("대조: 파일 · 없는 파일은 예전 그대로", js("src/app.py").get("body") == "x" and js("src/no.py") == {"ok": False, "status": 404})
        check("repo 밖 거절 유지 (..·절대 경로·루트의 부모)", all(js(p).get("error") == "path outside repo" for p in ("..", "../repo/data/stats.json", "src/../..", str(Path(td)))))
        old_max = getattr(ops, "LIST_MAX", None)
        ops.LIST_MAX = 4
        try:
            cut = js(".")
        finally:
            ops.LIST_MAX = old_max
        check("폴더 목록: 길면 자르고 잘렸다고 알린다", cut.get("truncated") is True and cut.get("total") == 7 and len(cut["dirs"]) + len(cut["files"]) == 4
              and "잘림" in cut.get("note", ""), cut)

        for p in (".env", ".ENV", "prod.env", "conf/.env.local", "src/../.env", str(g / ".env"), ".env.missing", ".envrc", ".netrc",
                  "keys/id_ed25519", "keys/server.pem", "keys/renamed.txt", ".git/config", ".GIT/config", ".git", ".env."):
            raw = rd(p)
            check(f"비밀 파일 거절: {p.replace(str(g), '<repo>')}", json.loads(raw).get("status") == "secret_file" and MARK not in raw, raw)
        check("예시 파일(.env.example)과 공개 키(.pub)는 읽는다", js(".env.example").get("body") == "API_KEY=" and js("keys/id_ed25519.pub").get("ok") is True)

        outside = Path(td) / "outside"
        write_tree(outside, {"o.txt": MARK})
        try:
            os.symlink(g / ".env", g / "innocent.txt")
            os.symlink(g / "README.md", g / ".env.link")
            os.symlink(g / ".env", g / ".env.local.example")
            os.symlink(g / ".git", g / "gitdir", target_is_directory=True)
            os.symlink(outside / "o.txt", g / "out.txt")
            os.symlink(outside, g / "outdir", target_is_directory=True)
        except OSError as e:  # Windows에서 권한이 없으면 링크를 못 만든다
            print(f"  skip 심볼릭 링크 검사 — 링크를 못 만든다: {e}")
        else:
            for p, why in (("innocent.txt", "이름을 바꾼 링크 → .env"), (".env.link", "부른 이름이 비밀"), (".env.local.example", "예시 이름 링크 → .env"),
                           ("gitdir/config", "링크 → .git 안"), ("gitdir", "링크 → .git 폴더")):
                raw = rd(p)
                check(f"링크 우회 거절: {why}", json.loads(raw).get("status") == "secret_file" and MARK not in raw, raw)
            check("링크 우회 거절: repo 밖을 가리키는 파일 · 폴더", all(js(p).get("error") == "path outside repo" for p in ("out.txt", "outdir", "outdir/o.txt")))


async def repo_nav():
    """6 큰 repo 파일 — 목차 → 찾기 → 줄 범위 · 읽은 범위만 근거 · 바이너리 · 폴더 목록 안내 (HYO-262)."""
    from radar import repofile
    with tempfile.TemporaryDirectory() as td:
        ctx = make_ctx(td)
        g = Path(td) / "nav"
        md = ["# 결과", "", "앞부분"] + [f"줄 {i} 측정 기록 " + "가" * 40 for i in range(4, 2000)]
        md[999] = "## 인젝션 측정 (2026-11-20)"
        md[1000] = "공격 28건 중 25건 막음"
        md[1500] = "```"
        md[1501] = "# 코드 블록 안 — 제목 아님"
        md[1502] = "```"
        big_json = json.dumps({"alpha": list(range(3000)), "beta": {"x": [1] * 3000}, "gamma": "끝"}, indent=1)
        write_tree(g, {"RESULTS.md": "\n".join(md), "data.json": big_json, "small.md": "# 작다\n본문",
                       "mod.py": "\n".join(["import os", "class A:", "    def m(self):", "        pass"] + ["x = 1"] * 4000 + ["def tail():", "    return 1"])})
        (g / "img.png").write_bytes(bytes(range(256)) * 50)
        subprocess.run(["git", "init", "-q", str(g)], check=True)
        subprocess.run(["git", "-C", str(g), "add", "-A"], check=True)
        ctx.targets = {"g": str(g)}
        log = ctx.env[repofile.SERVED_ENV] = repofile.fresh_log(ctx.env)
        rd = lambda path, **kw: json.loads(repofile.read(ctx, "g", path, **kw))   # noqa: E731

        small = rd("small.md")
        check("작은 파일은 예전 그대로 전체", small.get("body") == "# 작다\n본문" and "outline" not in small, small)
        big = rd("RESULTS.md")
        raw = repofile.read(ctx, "g", "RESULTS.md")
        check("큰 파일: 본문 대신 목차 + 앞부분 · CLI 한도 안", big.get("type") == "large_file" and "body" not in big and big.get("total_lines") == 1999
              and repofile.result_chars(json.loads(raw)) <= repofile.REPO_PAGE_CHARS, {k: big.get(k) for k in ("type", "total_lines", "head_lines")})
        heads = [o["text"] for o in big.get("outline", [])]
        check("목차(md): 제목과 줄 번호 · 코드 블록 안의 #은 제목이 아니다", {"line": 1000, "text": "## 인젝션 측정 (2026-11-20)"} in big["outline"]
              and heads[0] == "# 결과" and not any("코드 블록" in h for h in heads), big["outline"])
        found = rd("RESULTS.md", find="28건")
        check("찾기: 맞은 줄 번호와 그 줄", found.get("total_matches") == 1 and found["matches"] == [{"line": 1001, "text": "공격 28건 중 25건 막음"}], found)
        part = rd("RESULTS.md", lines="995-1005")
        check("줄 범위: 그 범위 원문 + #L 근거 url", part.get("url") == "repo:g/RESULTS.md#L995-1005" and part["body"].split("\n")[6] == "공격 28건 중 25건 막음"
              and part.get("next_line") is None, part.get("url"))
        long = rd("RESULTS.md", lines="1-1999")
        check("줄 범위가 길면 한도 안에서 자르고 next_line", long.get("next_line") and long["lines"][1] + 1 == long["next_line"]
              and repofile.result_chars(long) <= repofile.REPO_PAGE_CHARS, {k: long.get(k) for k in ("lines", "next_line")})
        check("줄 범위 이상한 값 · 범위 밖은 거절", rd("RESULTS.md", lines="abc").get("status") == "bad_lines" and rd("RESULTS.md", lines="5000-6000").get("status") == "bad_lines")
        js = rd("data.json")
        check("목차(json): 최상위 키와 줄 번호", [o["text"].split(":")[0] for o in js.get("outline", [])] == ['"alpha"', '"beta"', '"gamma"'], js.get("outline"))
        py = rd("mod.py")
        check("목차(py): 맨 앞 정의만 (메서드 · 들여쓴 것 제외)", [o["text"] for o in py.get("outline", [])] == ["class A:", "def tail():"], py.get("outline"))
        binary = rd("img.png")
        check("바이너리는 예외 없이 not_text", binary.get("status") == "not_text", binary)
        listing = json.loads(ops.read_repo_file(ctx, "g", "."))
        check("폴더 목록: 추적하는 것만 보인다는 안내가 늘 붙는다", "추적하는 것만" in listing.get("note", ""), listing.get("note"))

        # 판정 뒤 — 읽은 범위 밖의 repo 근거는 버린다
        row = lambda url, result="met", **kw: {"adr": "0002", "condition_id": "c2", "result": result, "reason": "r",   # noqa: E731
                                              "evidence": [{"url": url, "source_type": "repo"}], **kw}
        rows, held = repofile.enforce(ctx.env, [row("repo:g/RESULTS.md#L998-1003"), row("repo:g/RESULTS.md#L1200-1210"), row("repo:g/small.md"),
                                                row("repo:g/./RESULTS.md"), row("repo:g/never.md", "not_met"),
                                                row(f"repo:g/data.json#L{js['total_lines'] - 3}-{js['total_lines'] - 2}", None, observed_value=3.0), row("https://x.example/a")])
        got = [r["result"] for r in rows]
        check("근거 확인: 읽은 범위 안 · 전체를 읽은 파일 · 조각 없는 url(그 파일을 읽었음) · 웹 url은 그대로",
              got[0] == "met" and got[2] == "met" and got[3] == "met" and got[6] == "met", got)
        check("근거 확인: 읽지 않은 범위 · 안 읽은 파일 · 안 읽은 줄의 numeric → undetermined",
              got[1] == "undetermined" and got[4] == "undetermined" and got[5] == "undetermined" and "observed_value" not in rows[5], got)
        check("근거 확인: 한 일은 overrides에 repo_served로", {h["rule"] for h in held} == {"repo_served"} and len([h for h in held if h.get("dropped_urls")]) == 3, held)

        # 두 엔진이 같은 본체 · 같은 기록
        app, s = mcp_tools.build(["read_repo_file"], guard=True, env=ctx.env)
        s.ctx.targets = ctx.targets   # 실제로는 RADAR_TARGETS 파일에서 읽는다 — 이 검사는 손으로 넣은 repo g를 쓴다
        via_mcp = json.loads(s.call("read_repo_file", {"repo": "g", "path": "RESULTS.md", "lines": "1-3"}, lambda: repofile.read(s.ctx, "g", "RESULTS.md", "", "1-3")))
        listed = {t.name: t for t in await app.list_tools()}
        mt = listed["read_repo_file"]
        props = set((getattr(mt, "input_schema", None) or getattr(mt, "inputSchema", None) or {}).get("properties", {}))
        api_tool = next(t for t in REVISIT_TOOLS if t.name == "read_repo_file")
        check("MCP 서버도 find · lines를 받는다 (API 도구 스키마와 같은 칸)", props == set(api_tool.schema["properties"]) == {"repo", "path", "find", "lines"},
              (props, api_tool.schema))
        check("MCP로 읽은 범위도 같은 기록에", via_mcp.get("url") == "repo:g/RESULTS.md#L1-3"
              and any('"range": [1, 3]' in line for line in open(log, encoding="utf-8")), via_mcp.get("url"))
        ctx.env.pop(repofile.SERVED_ENV)
        check("기록 파일이 없으면(revisit 밖) 근거 확인은 그대로 통과", repofile.enforce(ctx.env, [row("repo:g/never.md")])[0][0]["result"] == "met")


async def read_budget():
    """6 revisit의 파일 읽기 상한 — 두 엔진 (HYO-262)."""
    from radar import loop
    from radar import tools as rt
    budget = getattr(rt, "READ_BUDGET", 6)
    read = next(t for t in REVISIT_TOOLS if t.name == "read_repo_file")
    args = {"repo": "medical-mate", "path": "data/stats.json"}
    with tempfile.TemporaryDirectory() as td:
        ctx = make_ctx(td)
        check("예산 합이 턴 상한 안 (열기·검색 + 읽기 + 거절 뒤 여유 2 이상)", ops.REVISIT_MAX_TURNS >= LOOKUP_BUDGET + budget + 2,
              (LOOKUP_BUDGET, budget, ops.REVISIT_MAX_TURNS))
        check("읽기 도구 설명에 횟수 · 폴더 목록", f"{budget}회" in read.description and "목록" in read.description, read.description)

        # API 엔진 루프 — 턴을 넘어, 그리고 한 턴에 여러 번 불러도 같은 상한
        conv = loop.Conversation.start("조건")
        for n, k in enumerate((budget - 2, 4, 1)):   # 둘째 턴이 상한에 걸친다
            calls = [{"type": "tool_use", "id": f"r{n}-{i}", "name": "read_repo_file", "input": dict(args)} for i in range(k)]
            conv.messages.append({"role": "assistant", "content": calls})
            loop.run_tools(conv, calls, REVISIT_TOOLS, ctx)
        got = [json.loads(text).get("status") for _, text in conv.results()]
        check(f"API 엔진: {budget}회까지 읽고 그 뒤는 거절 (같은 턴의 호출도 센다)", got == [None] * budget + ["read_budget_exhausted"] * 3, got)
        last = json.loads(conv.results()[-1][1])
        check("거절 문구: 지금까지 본 것으로 답하라 · 확인 못 했으면 undetermined", "지금까지 본 것으로 답하라" in last.get("error", "") and "undetermined" in last.get("error", ""), last)

        # CLI 엔진의 MCP 서버
        app, s = mcp_tools.build(["snapshot_search", "read_repo_file"], guard=True, env=ctx.env)
        got = [json.loads(s.call("read_repo_file", dict(args), lambda: ops.read_repo_file(s.ctx, **args))).get("status") for _ in range(budget + 2)]
        check("CLI 엔진(MCP): 같은 상한 · 같은 거절", got == [None] * budget + ["read_budget_exhausted"] * 2, got)
        out = json.loads(s.call("snapshot_search", {"query": "q"}, lambda: '{"ok": true, "results": []}'))
        check("읽기 예산을 다 써도 열기·검색 예산은 따로", out.get("ok") is True, out)
        listed = {t.name: t.description for t in await app.list_tools()}
        check("두 엔진의 도구 설명이 같은 글자", listed["read_repo_file"] == read.description, listed.get("read_repo_file"))
        _, s2 = mcp_tools.build(["read_repo_file"], guard=False, env=ctx.env)
        got = [json.loads(s2.call("read_repo_file", dict(args), lambda: '{"ok": true}')).get("ok") for _ in range(budget + 2)]
        check("가드 없는 판은 읽기를 세지 않는다", all(got), got)
        check("상한은 모델 도구에만 — 흐름 코드의 읽기(detect read_stack)는 세지 않는다",
              all(json.loads(ops.read_repo_file(ctx, **args))["ok"] for _ in range(budget + 3)))

        # 끝에서 끝까지 — 두 예산을 다 쓰고 한 번씩 더 불러 거절당해도 판정의 답이 버려지지 않는다
        snap = Path(td) / "snap"
        snap.mkdir()
        ctx.env.update({"RADAR_SNAPSHOT_DIR": str(snap)})
        calls = ([{"tool": "snapshot_search", "args": {"query": f"q{i}"}} for i in range(LOOKUP_BUDGET + 1)]
                 + [{"tool": "read_repo_file", "args": dict(args)} for _ in range(budget + 1)])
        script(td, "budget", {"calls": calls, "structured": VERDICT})
        r = engines.ClaudeCliRunner(bin=FAKE, timeout=60)
        n0 = len(ctx.events)
        try:
            res = await r.run(name="condition-judge", system="s", user="u", schema=Verdict, tools=REVISIT_TOOLS, ctx=ctx, max_turns=ops.REVISIT_MAX_TURNS)
        except engines.EngineError as e:
            res = e
        n_reads = sum(1 for e in ctx.events[n0:] if e.get("type") == "assistant" and e["message"]["content"][0]["name"] == "Read")
        check("CLI 엔진 끝까지: 예산 초과 · 거절을 포함해도 턴 상한 안", not isinstance(res, Exception) and res.tool_calls == len(calls), res)
        check(f"CLI 엔진 끝까지: 실제로 읽은 것은 {budget}번", n_reads == budget, n_reads)

        seq = iter(calls)

        class OneByOne:  # API 쪽은 대역 모델이 같은 순서를 한 턴에 하나씩 부른다
            async def acall(self, req):
                c = next(seq, None)
                if c is None:
                    return loop.Reply(content=[{"type": "text", "text": json.dumps(VERDICT)}])
                return loop.Reply(content=[{"type": "tool_use", "id": f"s{len(req.messages)}", "name": c["tool"], "input": c["args"]}], stop_reason="tool_use")

        try:
            kind, val, conv = await loop.arun(OneByOne(), name="condition-judge", system="s", conv=loop.Conversation.start("u"), schema=Verdict,
                                              tools=REVISIT_TOOLS, ctx=ctx, max_turns=ops.REVISIT_MAX_TURNS)
        except loop.LoopError as e:
            kind, val = "error", e
        check("API 엔진 끝까지: 같은 순서가 턴 상한 안에서 답한다", kind == "final", val)


# ── HYO-263: 큰 페이지 나눠 읽기 · revisit 코퍼스 검색 (구독 CLI 엔진 — MCP 서버 · 가짜 CLI) ──────────────────

BIG = "".join(f'줄 {i}: "gemini-4-carbon" price \\ note\n' for i in range(3000))   # 따옴표 · 역슬래시 · 줄바꿈이 많다 — MCP 래핑하면 늘어난다
HN, GH = "https://blog.example/foo-v2-released", "https://github.com/org/foo/releases/tag/v2"
FOO_ADR = """---
status: hold
date: '2026-11-16'
technology: Foo
use: 시험
affected:
- repo: r
  component: c
evidence:
- url: https://docs.example/small
  source_type: official_doc
revisit_when:
- id: c1
  check_type: web
  condition: Foo가 v2를 릴리스했다
  source_hint: https://docs.example/small
---
# Foo
"""


def corpus_row(source, id_, url, title, text):
    return {"id": id_, "source": source, "channels": [], "title": title, "url": url, "created_at": "2026-11-20T00:00:00Z", "text": text,
            "signals": {}, "links": [], "meta": {}, "first_seen": "2026-11-20", "new": True}


async def hyo263():
    """MCP 서버가 큰 페이지를 CLI 한도 안으로 나눠 주고 · 이어 읽기를 열기·검색과 따로 세고 · 코퍼스 글이 근거로 둔갑하지 못하게 한다.
    고치기 전: 3000줄 페이지가 통째로 나가(래핑 14만자) CLI가 파일로만 남겼고, HN 글을 official_doc이라 적으면 met이 그대로 통과했다."""
    from mcp.client import Client
    from radar import tools
    from radar.revisit import revisit_flow
    with tempfile.TemporaryDirectory() as td:
        ctx = make_ctx(td)
        snap = Path(td) / "snap"
        (snap / "pages").mkdir(parents=True)
        (snap / "pages" / "big.md").write_text(BIG, encoding="utf-8")
        (snap / "pages" / "small.md").write_text("Foo 소식\n", encoding="utf-8")
        (snap / "index.json").write_text(json.dumps({"docs.example/big": {"source_type": "official_doc", "file": "pages/big.md"},
                                                     "docs.example/small": {"source_type": "official_doc", "file": "pages/small.md"}}), encoding="utf-8")
        cp = Path(td) / "corpus" / "2026-W44" / "items.jsonl"
        cp.parent.mkdir(parents=True)
        cp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in (
            corpus_row("hn", "hn:1", HN, "Foo v2 released", "Foo v2 is out, says the author"),
            corpus_row("github", "github-release:org/foo@v2", GH, "org/foo v2", "Release notes: foo v2"))), encoding="utf-8")
        adr = Path(ctx.adr_dir)
        adr.mkdir(parents=True, exist_ok=True)
        (adr / "0001-foo.md").write_text(FOO_ADR, encoding="utf-8")
        served = Path(td) / "served.log"
        served.write_text("", encoding="utf-8")
        ctx.env.update(RADAR_SNAPSHOT_DIR=str(snap), RADAR_CORPUS=str(cp), RADAR_SERVED_LOG=str(served), TMPDIR=td)
        wrapped = lambda res: len(json.dumps(res.structured_content, ensure_ascii=False))   # noqa: E731 — CLI가 모델에게 보이는 글 (래핑한 것)

        # MCP 프로토콜 그대로 — 큰 페이지 · offset · find · 도구 목록
        app, sess = mcp_tools.build(["snapshot_fetch", "snapshot_search", "corpus_grep"], guard=False, env=ctx.env)
        async with Client(app) as c:
            tl = {t.name: t for t in (await c.list_tools()).tools}
            props = tl["snapshot_fetch"].input_schema["properties"]
            check("MCP: snapshot_fetch에 offset(정수) · find(글) 칸이 있다 · 설명에 이어 읽는 법", props.get("offset", {}).get("type") == "integer" and props.get("find", {}).get("type") == "string"
                  and "next_offset" in tl["snapshot_fetch"].description, props)
            res = await c.call_tool("snapshot_fetch", {"url": "https://docs.example/big"})
            first = json.loads(res.structured_content["result"])
            check(f"MCP: 큰 페이지({len(BIG)}자) 첫 쪽이 CLI 한도 안 — 래핑 {wrapped(res)}자 ≤ 16,000 (CLI는 50,000자 · 25,000토큰 넘으면 파일로만 남긴다)", wrapped(res) <= 16_000, wrapped(res))
            got, nxt, n, widest = first["body"], first.get("next_offset"), 1, wrapped(res)
            while nxt and n < 30:
                res = await c.call_tool("snapshot_fetch", {"url": "https://docs.example/big", "offset": nxt})
                pg = json.loads(res.structured_content["result"])
                got, nxt, n, widest = got + pg["body"], pg.get("next_offset"), n + 1, max(widest, wrapped(res))
            check(f"MCP: offset으로 {n}쪽을 이으면 본문 그대로 · 모든 쪽이 한도 안", got == BIG and n >= 3 and widest <= 16_000, (n, len(got), widest))
            res = await c.call_tool("snapshot_fetch", {"url": "https://docs.example/big", "find": "줄 2500:"})
            pg = json.loads(res.structured_content["result"])
            check("MCP: find는 그 글이 처음 나오는 곳 앞뒤를 준다", pg.get("found") and "줄 2500:" in pg["body"] and pg.get("offset", 0) > 0 and wrapped(res) <= 16_000,
                  {k: v for k, v in pg.items() if k != "body"})
            res = await c.call_tool("snapshot_fetch", {"url": "https://docs.example/small"})
            check("MCP: 작은 페이지는 예전 그대로 (offset · next_offset 칸 없음)", "next_offset" not in json.loads(res.structured_content["result"]))
            res = await c.call_tool("corpus_grep", {"pattern": "foo v2"})
            check("MCP: corpus_grep이 코퍼스를 찾는다 (radar.py snapshot grep)", json.loads(res.structured_content["result"]).get("total") == 2)

        # 가드 세션 — 이어 읽기는 열기·검색과 따로 센다 (고치기 전: offset을 줘도 열기로 세어 4회째에 거절)
        seen = Path(td) / "seen.txt"
        seen.write_text("source_hint: https://docs.example/big", encoding="utf-8")
        _, g = mcp_tools.build(["snapshot_fetch", "snapshot_search", "corpus_grep"], guard=True, env={**ctx.env, "RADAR_SEEN_FILE": str(seen)})
        opened = '{"url": "docs.example/big", "ok": true, "status": 200, "body": "x"}'
        outs = [json.loads(g.call("snapshot_fetch", {"url": "docs.example/big", **kw}, lambda: opened)) for kw in ({}, {"offset": 10}, {"find": "x"}, {"offset": 20}, {"offset": 30})]
        check("가드(MCP): 이어 읽기 3회는 통과 · 4번째는 page_budget_exhausted", [o.get("status") for o in outs] == [200, 200, 200, 200, "page_budget_exhausted"]
              and [o.get("continuation") for o in outs] == [None, True, True, True, True], [(o.get("status"), o.get("continuation")) for o in outs])
        more = [json.loads(g.call(name, inp, lambda: '{"ok": true}')) for name, inp in (("snapshot_search", {"query": "a"}), ("corpus_grep", {"pattern": "b"}), ("snapshot_search", {"query": "c"}), ("corpus_grep", {"pattern": "d"}))]
        check("가드(MCP): 이어 읽기를 다 써도 열기·검색 4회 중 3회가 남아 있다 (corpus_grep도 열기·검색) · 그다음은 거절", [o.get("status") for o in more] == [None, None, None, "lookup_budget_exhausted"],
              [o.get("status") for o in more])
        _, g2 = mcp_tools.build(["snapshot_fetch"], guard=True, env={**ctx.env, "RADAR_SEEN_FILE": str(seen)})
        o = json.loads(g2.call("snapshot_fetch", {"url": "docs.example/big", "offset": 7}, lambda: opened))
        check("가드(MCP): 처음 여는 URL에 offset을 줘도 열기다 (이어 읽기 표시 없음)", o.get("status") == 200 and "continuation" not in o, o)

        # revisit 흐름 전체 (가짜 CLI → 진짜 MCP 서버 → radar.py) — HN 글을 열고 official_doc이라 적은 met은 근거가 못 된다
        async def verdict(fetch, result, ev_url, ev_type, calls=None):
            script(td, "v", {"calls": calls if calls is not None else [{"tool": "snapshot_search", "args": {"query": "foo v2 released"}},
                                                                       {"tool": "snapshot_fetch", "args": {"url": fetch}}],
                             "structured": {"result": result, "reason": "시험", "observed_value": None, "evidence": [{"url": ev_url, "source_type": ev_type}]}})
            served.write_text(ev_url.replace("https://", "") + "\n", encoding="utf-8")   # 지난 실행이 남긴 기록 — 이번 실행의 근거를 넓히면 안 된다
            runner = engines.ClaudeCliRunner(bin=FAKE, timeout=60)
            s = await revisit_flow(ctx, runner)("2026-11-30T09:00:00+09:00")
            return s["report"]["results"][0], s["report"]["overrides"]
        r0, ov = await verdict(HN, "met", HN.replace("https://", ""), "official_doc")
        check("CLI e2e: HN 글(코퍼스)을 열고 official_doc이라 적은 met → undetermined · 한 일이 overrides에 남는다", r0["result"] == "undetermined"
              and any(o.get("rule") == "corpus_community" for o in ov), (r0, ov))
        r0, _ = await verdict(GH, "met", GH.replace("https://", ""), "release_note", calls=[{"tool": "snapshot_search", "args": {"query": "foo v2 released"}},
                                                                                         {"tool": "snapshot_fetch", "args": {"url": GH}}])
        check("CLI e2e 대조: 코퍼스의 GitHub 릴리스(release_note)는 met 그대로", r0["result"] == "met", r0)
        r0, _ = await verdict(GH, "met", GH.replace("https://", ""), "release_note", calls=[{"tool": "snapshot_search", "args": {"query": "foo v2 released"}}])
        check("CLI e2e: 검색 결과로만 본 URL은 (지난 실행의 served 기록에 있어도) 근거가 못 된다", r0["result"] == "undetermined", r0)
        # 러너 — 코퍼스가 켜지면 revisit에 corpus_grep을 허용한다 (끄면 예전 셋)
        cmd_seen = {}
        orig = engines.asyncio.create_subprocess_exec

        async def spy(*a, **kw):
            cmd_seen["argv"] = a
            return await orig(*a, **kw)
        engines.asyncio.create_subprocess_exec = spy
        try:
            script(td, "plain", {"structured": VERDICT})
            r = engines.ClaudeCliRunner(bin=FAKE, timeout=60)
            await r.run(name="x", system="s", user="u", schema=Verdict, tools=tools.revisit_tools(ctx), ctx=ctx, max_turns=11)
            allowed_on = [x for x in cmd_seen["argv"] if str(x).startswith("mcp__radar__")]
            off_env = {k: v for k, v in ctx.env.items() if k != "RADAR_CORPUS"}
            await r.run(name="x", system="s", user="u", schema=Verdict, tools=tools.revisit_tools(Ctx.from_env(off_env, radar_py=SKILL_RADAR)), ctx=ctx, max_turns=11)
            allowed_off = [x for x in cmd_seen["argv"] if str(x).startswith("mcp__radar__")]
        finally:
            engines.asyncio.create_subprocess_exec = orig
        check("러너: 코퍼스 켬 = revisit 허용 도구에 corpus_grep (4개) · 끔 = 예전 셋", allowed_on == ["mcp__radar__snapshot_fetch", "mcp__radar__snapshot_search", "mcp__radar__read_repo_file", "mcp__radar__corpus_grep"]
              and allowed_off == ["mcp__radar__snapshot_fetch", "mcp__radar__snapshot_search", "mcp__radar__read_repo_file"], (allowed_on, allowed_off))



FAKE_CODEX = str(Path(__file__).resolve().parent / "fake_codex_app.py")


async def codex_checks():
    """HYO-275 2단계 — CodexCliRunner (가짜 codex = fake_codex_app.py). 진짜 codex · 모델은 부르지 않는다. 이벤트 모양 · MCP 연결은 실제 codex로 못 봤다(미확인)."""
    print("\n— HYO-275: CodexCliRunner —")
    from radar import fake_codex_app
    from radar.detect_schemas import DraftBody, Rescued

    def cscript(td, name, obj):
        p = Path(td) / f"codex-{name}.json"
        p.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
        os.environ["RADAR_FAKE_CODEX_APP"] = str(p)
        for c in CTX:
            c.env["RADAR_FAKE_CODEX_APP"] = str(p)

    def seen(log):
        return [json.loads(x) for x in Path(log).read_text(encoding="utf-8").splitlines() if x.strip()]

    with tempfile.TemporaryDirectory() as td:
        log, runs = Path(td) / "codex-log.jsonl", Path(td) / "runs"
        ctx = make_ctx(td)
        ctx.env.update({"RADAR_FAKE_CODEX_LOG": str(log), "RADAR_CLI_RUNS": str(runs), "OPENAI_API_KEY": "sk-test-openai", "CODEX_API_KEY": "sk-test-codex"})
        r = engines.CodexCliRunner(bin=FAKE_CODEX, timeout=60)
        clog = r.attach_log(ctx, "revisit", "codex")
        call = [{"tool": "read_repo_file", "args": {"repo": "medical-mate", "path": "data/stats.json"}}]

        # 1 판정 한 번 — 구조화 출력 · 도구 기록 합치기 · 호출 기록
        cscript(td, "ok", {"calls": call, "structured": VERDICT})
        before = len(ctx.events)
        res = await r.run(name="condition-judge", system="SYS-TEXT", user="USER-TEXT", schema=Verdict, tools=REVISIT_TOOLS, ctx=ctx, max_turns=8)
        check("codex: 구조화 출력이 스키마로 검증된다 · 도구 수 = MCP 서버가 받은 호출 1", isinstance(res.structured, Verdict) and res.structured.result == "met" and res.tool_calls == 1, res)
        new = ctx.events[before:]
        reads = [e for e in new if e.get("type") == "assistant" and e["message"]["content"][0]["name"] == "Read"]
        check("codex: 도구 기록(Read)이 부모 transcript에 합쳐진다 (MCP 서버가 env_vars로 RADAR_TOOL_LOG를 받았다)", len(reads) == 1 and reads[0]["message"]["content"][0]["input"]["file_path"].endswith("stats.json"), new)
        rec = [e for e in new if e.get("type") == "llm_call"]
        check("codex: 호출 기록 — engine codex-cli · billing subscription · 비용 None · 사용량은 turn.completed에서", len(rec) == 1 and rec[0]["engine"] == "codex-cli"
              and rec[0]["billing"] == "subscription" and rec[0]["cost_usd"] is None and rec[0]["input_tokens"] == 1000 and rec[0]["output_tokens"] == 50
              and rec[0]["model"] == "codex/default" and rec[0]["tool_calls"] == 1 and rec[0]["num_turns"] == 2, rec)
        check("codex: totals는 llm_log와 같은 칸", clog.totals() == {"model_calls": 1, "input_tokens": 1000, "output_tokens": 50}, clog.totals())

        # 2 명령줄 · 격리 — 가짜가 본 것
        a = seen(log)[-1]
        argv = a["argv"]
        opt = lambda k: argv[argv.index(k) + 1]   # noqa: E731
        check("codex 명령줄: exec · read-only · git 검사 끔 · 세션 저장 안 함 · 사용자 설정 안 읽음 · --json · 프롬프트는 stdin(-)",
              argv[0] == "exec" and opt("-s") == "read-only" and "--skip-git-repo-check" in argv and "--ephemeral" in argv and "--ignore-user-config" in argv
              and "--json" in argv and argv[-1] == "-" and "-o" in argv and "--output-schema" in argv, argv)
        check("codex: 내장 셸 · 앱 · 플러그인 · 그림 보기 · 웹 검색을 끈다", [argv[i + 1] for i, x in enumerate(argv) if x == "--disable"] == ["shell_tool", "unified_exec", "apps", "plugins", "view_image"]
              and 'web_search="disabled"' in argv, argv)
        check("codex: 모델 기본(default)이면 -m을 안 준다 · effort medium", "-m" not in argv and 'model_reasoning_effort="medium"' in argv, argv)
        ov = {x.split("=", 1)[0]: json.loads(x.split("=", 1)[1]) for x in argv if x.startswith("mcp_servers.") and x.split("=", 1)[1][:1] in '"[0123456789'}
        check("codex: MCP 서버는 radar 하나뿐 — 우리 mcp_tools.py · revisit 가드 · 허용 도구만 (enabled_tools)",
              {k.split(".")[1] for k in ov} == {"radar"} and ov["mcp_servers.radar.command"] == sys.executable
              and ov["mcp_servers.radar.args"][0].endswith("mcp_tools.py") and ov["mcp_servers.radar.args"][-1] == "--guard"
              and ov["mcp_servers.radar.args"][2] == "snapshot_fetch,snapshot_search,read_repo_file"
              and ov["mcp_servers.radar.enabled_tools"] == ["snapshot_fetch", "snapshot_search", "read_repo_file"], ov)
        envs = ov["mcp_servers.radar.env_vars"]
        check("codex: MCP 서버에는 RADAR_* 이름만 env_vars로 (값을 명령줄에 안 싣는다 · 키 이름 없음)",
              {"RADAR_TOOL_LOG", "RADAR_SEEN_FILE", "RADAR_PY", "RADAR_TARGETS", "PYTHONIOENCODING"} <= set(envs)
              and all(k.startswith("RADAR_") or k == "PYTHONIOENCODING" for k in envs) and not any("sk-test" in x for x in argv), envs)
        check("codex: 빈 작업 폴더(work/)에서 띄운다 · 판정 폴더 밖", a["cwd_files"] == [] and Path(a["cwd"]).name == "work" and engines.RUN_NAME.match(Path(a["cwd"]).parent.name), a)
        check("codex: OpenAI · Codex · Anthropic 키를 지운다 (구독으로만) — 대조: 지우기 전 ctx.env에는 있다",
              not any(a["keys"].values()) and ctx.env["OPENAI_API_KEY"] and ctx.env["ANTHROPIC_API_KEY"], a["keys"])
        check("codex: 지시는 프롬프트 앞에 붙는다 (시스템 프롬프트 플래그가 없다) · 사용자 입력은 그대로 뒤에", a["stdin_head"].startswith(engines.CODEX_TASK_HEAD) and "SYS-TEXT" in a["stdin_head"], a["stdin_head"])
        check("codex: --output-schema가 strict 모양이다 (가짜가 아니면 거부한다)", a["strict_problems"] == [] and a["schema_title"] == "Verdict", a)
        run_dir = next(p for p in runs.iterdir() if "condition-judge" in p.name)
        files = {p.name for p in run_dir.iterdir()}
        info = json.loads((run_dir / "result.json").read_text(encoding="utf-8"))
        check("codex: 판정 폴더 — seen.txt · tools.jsonl · result.json(+ events.jsonl) · work/ · mcp.json 없음", {"seen.txt", "tools.jsonl", "result.json", "events.jsonl", "work"} <= files
              and "mcp.json" not in files and (run_dir / "seen.txt").read_text(encoding="utf-8") == "USER-TEXT", files)
        check("codex: result.json — ok · 턴 · 도구 · 사용량 · 실제 명령줄(argv)이 남는다", info["ok"] is True and info["num_turns"] == 2 and info["tool_calls"] == 1 and info["tool_events"] == 1
              and info["max_turns"] == 8 and info["usage"]["input_tokens"] == 1000 and info["cmd"][0] == "exec" and info["structured_output"]["result"] == "met", info)
        ev = [json.loads(x) for x in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()]
        check("codex: events.jsonl은 이벤트 요약 (도구 이름 · 상태, 본문 없음)", any(e.get("tool") == "read_repo_file" and e.get("status") == "completed" for e in ev), ev)

        # 2b 모델 지정 · detect(가드 없음)
        r2 = engines.CodexCliRunner(model="gpt-test", bin=FAKE_CODEX, timeout=60)
        cscript(td, "triage", {"structured": {"candidates": [], "excluded": []}})
        res = await r2.run(name="detect-triage", system="s", user="u", schema=Triage, tools=DETECT_TOOLS, ctx=ctx, max_turns=8)
        a = seen(log)[-1]
        argv = a["argv"]
        mcp_args = json.loads(next(x for x in argv if x.startswith("mcp_servers.radar.args=")).split("=", 1)[1])
        check("codex: 모델을 주면 -m · detect(가드 없음)는 --guard를 안 준다 · 도구 목록은 detect 것", argv[argv.index("-m") + 1] == "gpt-test" and "--guard" not in mcp_args
              and json.loads(next(x for x in argv if x.startswith("mcp_servers.radar.enabled_tools=")).split("=", 1)[1]) == [t.name for t in DETECT_TOOLS], argv)
        os.environ["RADAR_CODEX_BIN"] = FAKE_CODEX
        try:
            check("codex: bin을 안 주면 RADAR_CODEX_BIN을 쓴다 (.py는 파이썬으로)", engines.CodexCliRunner().bin == [sys.executable, FAKE_CODEX])
        finally:
            os.environ.pop("RADAR_CODEX_BIN")

        # 3 앱 스키마 넷 — strict 모양 · 선택 키는 null로 와도 지워서 스키마로 검증된다 (가짜가 빠진 키를 null로 채워 낸다)
        for model in (Triage, Rescued, DraftBody, Verdict):
            check(f"codex: {model.__name__} strict 스키마가 가짜의 strict 검사를 통과한다 (additionalProperties · required · 범위 키워드 없음)",
                  fake_codex_app.strict_problems(engines.codex_output_schema(model)) == [], model.__name__)
        cscript(td, "triage2", {"structured": {"candidates": [{"technology": "LEANN", "dependency": False, "affected": [{"repo": "medical-mate", "component": "retrieval"}],
                                                               "source_urls": ["https://x.example/a"]}],
                                               "excluded": [{"url": "https://x.example/b", "reason": "일상 릴리스"}]}})
        res = await r.run(name="detect-triage", system="s", user="u", schema=Triage, tools=DETECT_TOOLS, ctx=ctx, max_turns=8)
        ex = res.structured.excluded[0]
        check("codex Triage: null로 온 선택 키(checked · why · duplicate_of …)를 지워 기본값으로 검증된다", res.structured.candidates[0].checked == [] and ex.why == "other"
              and ex.unused_claim is False and ex.duplicate_of == "", res.structured)
        cscript(td, "draft", {"structured": {"title": "t", "use": "u", "evidence": [{"url": "https://x.example/a", "source_type": "release_note"}], "context": "c", "decision": "d",
                                              "research_note": [], "revisit_when": [{"id": "c1", "check_type": "web", "condition": "새 릴리스", "source_hint": "x.example/a",
                                                                                     "threshold": None, "basis": "b"}]}})
        res = await r.run(name="detect-draft", system="s", user="u", schema=DraftBody, tools=detect_tools(ctx, "draft"), ctx=ctx, max_turns=8)
        check("codex DraftBody: 중첩 $ref(재검토 조건 · 근거)의 null(threshold)도 처리된다", res.structured.revisit_when[0].threshold is None and res.structured.evidence[0].source_type == "release_note", res.structured)
        cscript(td, "resc", {"structured": {"candidates": [], "excluded": []}})
        res = await r.run(name="detect-rescue", system="s", user="u", schema=Rescued, tools=DETECT_TOOLS, ctx=ctx, max_turns=8)
        check("codex Rescued: 빈 답도 검증된다", res.structured.candidates == [] and res.structured.excluded == [], res.structured)
        raw = {"type": "object", "properties": {"a": {"type": "integer", "minimum": 1}}}
        sp = Path(td) / "nonstrict.json"
        sp.write_text(json.dumps(raw), encoding="utf-8")
        p = subprocess.run([sys.executable, FAKE_CODEX, "exec", "--output-schema", str(sp), "-o", str(Path(td) / "x.json"), "--json", "-"], input=b"x", capture_output=True)
        check("대조: strict 아닌 스키마는 가짜가 turn.failed로 거부한다 (검사가 무력하지 않다)", p.returncode == 1 and b"turn.failed" in p.stdout and b"additionalProperties" in p.stdout, p.stdout)

        # 4 턴 상한 — codex에는 --max-turns가 없다: 이벤트 수로 끊는다
        async def boom(**kw):
            try:
                await r.run(name="condition-judge", system="s", user="u", schema=Verdict, tools=REVISIT_TOOLS, ctx=ctx, **kw)
            except engines.EngineError as e:
                return str(e)
            return None
        cscript(td, "limit-ok", {"extra_tool_events": 3, "structured": VERDICT})
        check("턴 상한: 도구 호출이 max_turns와 같으면 통과", await boom(max_turns=3) is None)
        cscript(td, "limit", {"extra_tool_events": 40, "sleep": 0, "structured": VERDICT})
        t0 = time.time()
        msg = await boom(max_turns=3)
        check("턴 상한: max_turns를 넘으면 그 자리에서 끊고 EngineError(턴 4 > 3) — 노드가 model_error로 센다", msg and msg.startswith("engine_error: 턴 4 > 3 (condition-judge)"), msg)
        run_dirs = sorted(runs.iterdir())
        info = json.loads((run_dirs[-1] / "result.json").read_text(encoding="utf-8"))
        check("턴 상한: result.json에 실패 · 센 이벤트 수가 남는다", info["ok"] is False and info["tool_events"] >= 4 and info["max_turns"] == 3, info)
        cscript(td, "limit-real", {"calls": call * 3, "structured": VERDICT})
        msg = await boom(max_turns=2)
        check("턴 상한: 실제 MCP 호출이 넘어도 같다 (3번째 호출 이벤트에서 끊는다)", msg and "턴 3 > 2" in msg, msg)

        # 4b revisit 가드는 MCP 서버가 그대로 집행한다 — 본 적 없는 URL은 열기 전에 거절 (기록의 refused)
        cscript(td, "guard", {"calls": [{"tool": "snapshot_fetch", "args": {"url": "https://invented.example/page"}}], "structured": VERDICT})
        await r.run(name="guard-case", system="s", user="본 글에는 https://seen.example/x 만 있다", schema=Verdict, tools=REVISIT_TOOLS, ctx=ctx, max_turns=8)
        gdir = next(p for p in runs.iterdir() if "guard-case" in p.name)
        tl = [json.loads(x) for x in (gdir / "tools.jsonl").read_text(encoding="utf-8").splitlines()]
        check("가드: 본 적 없는 URL 열기는 서버가 거절한다 (refused)", len(tl) == 1 and tl[0]["refused"] is True, tl)

        # 5 내장 도구 · radar 밖 도구 이벤트는 안전 실패
        for key, why in (("shell", "내장 도구(command_execution)"), ("foreign_tool", "허용하지 않은 도구 other/danger")):
            cscript(td, key, {key: True, "structured": VERDICT})
            msg = await boom(max_turns=8)
            check(f"안전 실패: {why} 이벤트가 보이면 끊는다", msg and why in msg, msg)

        # 6 실패 — 로그인 · 한도 · 시간 초과 · 모양 이상
        cscript(td, "out", {"stderr": "Not logged in. Please run `codex login`", "exit": 1})
        msg = await boom(max_turns=8)
        check("로그인 안 됨(stderr): EngineError에 문구가 실리고 is_login_error가 잡는다 (HYO-278 — 요약이 `codex login`을 말한다)", msg and engines.is_login_error(msg), msg)
        cscript(td, "out2", {"turn_failed": "401 Unauthorized: token_expired"})
        msg = await boom(max_turns=8)
        check("로그인 안 됨(turn.failed): 같다", msg and engines.is_login_error(msg), msg)
        cscript(td, "limit-msg", {"turn_failed": "You've hit your usage limit"})
        msg = await boom(max_turns=8)
        check("대조: 구독 한도 실패는 로그인 오류로 읽지 않는다 (model_error 그대로)", msg and "usage limit" in msg and not engines.is_login_error(msg), msg)
        cscript(td, "garbage", {"stdout": "이건 JSON이 아니다\n", "exit": 0})
        msg = await boom(max_turns=8)
        check("모양 이상: 마지막 답이 없고 이벤트도 아니면 EngineError (조용히 빈 답으로 두지 않는다)", msg and msg.startswith("engine_error: codex 실패"), msg)
        cscript(td, "nolast", {"no_last": True, "structured": VERDICT})
        res = await r.run(name="condition-judge", system="s", user="u", schema=Verdict, tools=REVISIT_TOOLS, ctx=ctx, max_turns=8)
        check("-o 파일이 없어도 마지막 agent_message로 받는다 (그 밖에는 실패)", res.structured.result == "met", res)
        cscript(td, "bad", {"structured": {**VERDICT, "result": "maybe"}})
        msg = await boom(max_turns=8)
        check("스키마 불일치: pydantic이 잡는다 (enum 밖 값)", msg and "스키마 불일치" in msg, msg)
        cscript(td, "slow", {"sleep": 30, "structured": VERDICT})
        slow = engines.CodexCliRunner(bin=FAKE_CODEX, timeout=2)
        t0 = time.time()
        try:
            await slow.run(name="condition-judge", system="s", user="u", schema=Verdict, tools=REVISIT_TOOLS, ctx=ctx, max_turns=8)
            msg = None
        except engines.EngineError as e:
            msg = str(e)
        check("시간 초과: 프로세스 트리를 끊고 EngineError(timeout)", msg and "timeout 2s" in msg and time.time() - t0 < 15, msg)

        # 7 claude 쪽은 그대로 — 표지는 더해졌을 뿐이다
        check("대조: claude의 로그아웃 문구 · 모델 실패는 예전 그대로", engines.is_login_error("Not logged in · Please run /login") and not engines.is_login_error("engine_error: 턴 20 > 14 (condition-judge)")
              and not engines.is_login_error("engine_error: error_max_turns"))
        check("codex 로그인 표지(미확인 — 바이너리 문자열에서 고름)", all(engines.is_login_error(t) for t in (
            "Not logged in", "no Codex credentials were found. Run codex login", "Not signed in. Please run 'codex login'", "stored credentials could not be read")))


if __name__ == "__main__":
    asyncio.run(main())
    asyncio.run(codex_checks())
    print(f"\n{'FAILED ' + str(len(fails)) if fails else 'all passed'}")
    sys.exit(1 if fails else 0)
