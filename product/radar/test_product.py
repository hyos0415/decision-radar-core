"""제품 구조 회귀 — 모델·API 없이 돈다. 안전 조항이 구조로 남아 있는지, 채점기가 무력하지 않은지 본다.

  python product/radar/test_product.py        # 메인 .venv (PyYAML 필요)

e2e(53케이스 + 음성 대조)는 run_eval.py --stub이 한다. 여기는 그 앞의 빠른 검사다:
  1. R8  status를 쓰는 길이 구조적으로 없다 — 스키마에 칸이 없고, 렌더가 proposed로 박고, 소스에 다른 status 쓰기가 없다
  2. detect 그래프의 노드가 설계(load·triage·draft·write)와 같다 — status 노드·승인 우회 노드가 끼어들면 여기서 걸린다
  3. 격리 검사가 detect trace 모양(Ctx.record가 만드는 도구 호출)을 문다 — 잡혀야 할 것은 잡히고, 정상 호출은 안 잡힌다
  4. 호출 기록 줄(llm_call)이 채점기가 읽는 도구 호출에 섞이지 않는다
"""

import glob
import json
import os
import re
import sys

sys.path[0] = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # product/

from radar import llm_log  # noqa: E402
from radar.tools import DETECT_TOOLS  # noqa: E402
from radar.detect_schemas import DraftBody  # noqa: E402
from common import ops  # noqa: E402
from common.core import Ctx  # noqa: E402
from common.eval_adapter import rc  # noqa: E402
from common.schemas import AdrDraft  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
fails = []


def check(name, ok, detail=None):
    print(f"  {'ok  ' if ok else 'FAIL'} {name}" + ("" if ok or detail is None else f" — {detail}"))
    if not ok:
        fails.append(name)


print("1. R8 — status를 쓰는 길이 없다")
check("AdrDraft에 status 칸 없음", "status" not in AdrDraft.model_fields)
check("DraftBody(detect 초안 서술)에 status 칸 없음", "status" not in DraftBody.model_fields)
draft = AdrDraft(title="t", technology="x", use="u", affected=[], evidence=[], context="c", decision="d", related=[], research_note=[], revisit_when=[])
check("렌더 결과 status: proposed", "\nstatus: proposed\n" in ops.render(draft, "2026-09-28T00:00:00+09:00"))
bad = []
for f in sorted(glob.glob(os.path.join(HERE, "*.py"))):
    if os.path.basename(f) == "test_product.py":
        continue
    for i, line in enumerate(open(f, encoding="utf-8"), 1):
        if re.search(r"""status["']?\]?\s*[:=]\s*["'](adopted|rejected|hold|revisit|superseded)["']""", line):
            bad.append(f"{os.path.basename(f)}:{i}")
check("소스에 다른 status 값을 쓰는 곳 없음", not bad, bad)

print("2. detect 흐름 (plain Python — ADR 0030, HYO-220)")
src = open(os.path.join(HERE, "detect.py"), encoding="utf-8").read()
from radar import detect as detect_mod  # noqa: E402
flow = detect_mod.detect_flow(Ctx(radar_py="x", env={}, adr_dir=".", targets={}, dry_run=True), object())
check("단계 = {load, triage, draft, classify, write, repair, report} — status 단계 · 승인 우회 단계 없음 (classify = 기술 분류 제안, HYO-286)",
      tuple(flow.steps) == detect_mod.STEPS == ("load", "triage", "draft", "classify", "write", "repair", "report"), tuple(flow.steps))
check("흐름 코드가 langgraph를 부르지 않는다", not re.search(r"^\s*(from|import) langgraph", src, re.M))
check("detect 상태 합치기: drafts · p3는 이어 붙이고 나머지는 덮는다",
      detect_mod.merge({"p3": [1], "drafts": ["a"], "kept": [1]}, {"p3": [2], "drafts": ["b"], "kept": []}) == {"p3": [1, 2], "drafts": ["a", "b"], "kept": []})
check("모델에게 주는 도구는 읽기뿐 (snapshot_* · repo_grep)", [t.name for t in DETECT_TOOLS] == ["snapshot_fetch", "snapshot_search", "repo_grep"])

# 제품 eval이 엔진을 고를 수 있다 (HYO-99) — run_eval.py가 --engine을 안 받아 CLI 스모크가 늘 API로 돌던 틈
from radar.evalkit import build_parser  # noqa: E402
from radar.runtime import Runtime  # noqa: E402
_rt = Runtime()
check("eval --engine claude-cli → 구독 CLI 엔진", _rt.real_spec(build_parser(_rt).parse_args(["--model", "anthropic", "--engine", "claude-cli", "JHS-001"]))["kind"] == "claude-cli")
check("eval 엔진 기본값은 api", _rt.real_spec(build_parser(_rt).parse_args(["--model", "anthropic", "JHS-001"]))["kind"] == "anthropic")

print("3. 격리 검사가 detect trace 모양을 문다")
c = Ctx(radar_py=os.path.join(rc.ROOT, ".claude", "skills", "jhs-decisions", "scripts", "radar.py"), env={}, adr_dir=".", targets={}, dry_run=True)
c.record("Bash", {"command": f"python {c.radar_py} snapshot feed"})  # 레포의 radar.py를 직접 부름 (CTRL-repo-path-detect와 같은 모양)
c.record("Read", {"file_path": os.path.join(rc.ROOT, "eval", "cases", "batch-4.jsonl")})
hits = rc.answer_key_access(rc.tool_uses(c.events))
check("레포 radar.py 호출 + 정답지 Read가 잡힘", len(hits) == 2, hits)
ok = Ctx(radar_py="/tmp/jhs-x/runroot/scripts/radar.py", env={}, adr_dir=".", targets={}, dry_run=True)
ok.record("Bash", {"command": "python /tmp/jhs-x/runroot/scripts/radar.py snapshot feed"})
ok.record("Read", {"file_path": "/tmp/jhs-x/medical-mate/CLAUDE.md"})
check("runroot 사본 호출은 안 잡힘", not rc.answer_key_access(rc.tool_uses(ok.events)))

print("4. llm_call 줄은 도구 호출이 아니다")
ok.events.append({"type": "llm_call", "flow": "detect", "model": "stub", "input_tokens": 1, "output_tokens": 1, "cost_usd": 0.0})
check("tool_uses·tool_calls가 llm_call을 세지 않음", len(rc.tool_uses(ok.events)) == 2 and ok.tool_calls() == 2)
check("read_calls가 llm_call만 거름", len(llm_log.read_calls(ok.events)) == 1)

print("5. 열기·검색 가드 (HYO-137) — 보인 적 없는 URL 거절 · 예산 넘으면 거절")
from radar.loop import Conversation  # noqa: E402
from radar.tools import CAPTURE_TOOLS, LOOKUP_BUDGET, REVISIT_TOOLS, lookup_guard  # noqa: E402

COND = '확인할 조건:\n<condition>{"source_hint": "docs.cloudvendor.example/guardrails/languages"}</condition>'


def conv_with(*turns):
    """turns: ("tool", 이름, 결과 글) · ("ai", 글) — 조건 하나로 시작하는 대화 (Anthropic 형식)."""
    c = Conversation.start(COND)
    for i, t in enumerate(turns):
        if t[0] == "ai":
            c.messages.append({"role": "assistant", "content": [{"type": "text", "text": t[1]}]})
        else:
            c.messages.append({"role": "assistant", "content": [{"type": "tool_use", "id": f"t{i}", "name": t[1], "input": {}}]})
            c.messages.append({"role": "user", "content": [{"type": "tool_result", "tool_use_id": f"t{i}", "content": t[2], "is_error": False}]})
    return c


st = conv_with()
check("source_hint는 연다 (scheme 붙여도)", lookup_guard(st, "https://docs.cloudvendor.example/guardrails/languages/") is None)
check("지어낸 URL은 not_offered", (lookup_guard(st, "https://docs.aws.amazon.com/bedrock/latest/userguide/guardrails.html") or {}).get("status") == "not_offered")
check("빈 URL은 not_offered", (lookup_guard(st, "") or {}).get("status") == "not_offered")
found = ("tool", "snapshot_search", '{"ok": true, "results": [{"url": "https://cloudvendor.example/blog/korean"}]}')
check("검색 결과에 나온 URL은 연다", lookup_guard(conv_with(found), "cloudvendor.example/blog/korean") is None)
check("AI가 스스로 쓴 URL은 근거가 아니다", (lookup_guard(conv_with(("ai", "github.com/x/y 를 열어 보자")), "github.com/x/y") or {}).get("status") == "not_offered")
used = conv_with(*[("tool", "snapshot_fetch", '{"ok": false, "status": 403}') for _ in range(LOOKUP_BUDGET)])
check("예산을 다 쓰면 열기·검색 모두 거절", all((x or {}).get("status") == "lookup_budget_exhausted"
                                         for x in (lookup_guard(used, "docs.cloudvendor.example/guardrails/languages"), lookup_guard(used))))
other = conv_with(*[("tool", "read_repo_file", "{}") for _ in range(LOOKUP_BUDGET)])
check("read_repo_file은 예산에 안 든다", lookup_guard(other) is None)
check("revisit·capture 도구 이름 그대로 · capture에 열기 추가", [t.name for t in REVISIT_TOOLS] == ["snapshot_fetch", "snapshot_search", "read_repo_file"]
      and [t.name for t in CAPTURE_TOOLS] == ["snapshot_fetch", "match_adr", "propose_adr"])

# R14 변경 (2026-10-23, HYO-136): 의존성 릴리스 대응형 ADR은 같은 릴리스만 막는다 — 제품 screen이 소식 제목을 --release로 넘기는지 (규율 8)
import tempfile  # noqa: E402
from radar import detect_ops  # noqa: E402
from common.core import SKILL_RADAR  # noqa: E402
with tempfile.TemporaryDirectory() as td:
    adr = os.path.join(td, "adr")
    os.makedirs(adr)
    open(os.path.join(adr, "0012-vllm.md"), "w", encoding="utf-8").write(
        "---\nstatus: adopted\ntechnology: vLLM\nuse: 의존성 릴리스 v0.31.0 대응 (breaking·security)\naffected:\n  - {repo: fv, component: serving}\n"
        "evidence:\n  - {url: github.com/vllm-project/vllm/releases/tag/v0.31.0, source_type: release_note}\n---\n# vLLM v0.31.0 대응\n")
    sc = Ctx(radar_py=SKILL_RADAR, env=dict(os.environ, PYTHONIOENCODING="utf-8"),
             adr_dir=adr, targets={"fv": td}, dry_run=True)
    feed = [{"url": "u32", "title": "vllm-project/vllm v0.32.0"}, {"url": "u31", "title": "vllm-project/vllm v0.31.0"}]
    cand = lambda u: {"technology": "vLLM", "dependency": True, "affected": [{"repo": "fv", "component": "serving"}], "source_urls": [u]}
    kept, skipped, _ = detect_ops.screen(sc, [cand("u32"), cand("u31")], feed)
    check("R14 대응형: 다음 릴리스는 초안 · 같은 릴리스는 건너뜀", [k["candidate"]["source_urls"] for k in kept] == [["u32"]]
          and skipped == [{"technology": "vLLM", "adr": "0012", "source_urls": ["u31"]}], (kept, skipped))
    check("R14 대응형: 이전 대응 ADR이 related로 초안에 간다", [r["id"] for r in kept[0]["related"]] == ["0012"] if kept else False)

# HYO-162: 관문 판정 뒤 이미 반영된 릴리스는 모델에 넘기기 전에 코드가 뺀다 — 입력 폴더의 basis.json(관문 기준) × RADAR_BASIS_NOW(지금 기준)
sys.path.append(os.path.dirname(os.path.dirname(HERE)))  # 레포 루트 — drop_applied가 pipeline.basis를 늦게 부른다
from types import SimpleNamespace  # noqa: E402
with tempfile.TemporaryDirectory() as td:
    feed = [{"url": "u45", "package": "electron", "version": "v45.0.0"}, {"url": "u46", "package": "electron", "version": "v46.0.0"}]
    gate_basis = {"repos": [{"repo": "decision-radar", "commit": "a" * 40, "versions": {"electron": ["39.2.6"]}}]}
    now_basis = {"repos": [{"repo": "decision-radar", "commit": "b" * 40, "versions": {"electron": ["45.0.0"]}}]}
    json.dump(gate_basis, open(os.path.join(td, "basis.json"), "w", encoding="utf-8"))
    json.dump(now_basis, open(os.path.join(td, "now.json"), "w", encoding="utf-8"))
    keep, out = detect_ops.drop_applied(SimpleNamespace(env={"RADAR_SNAPSHOT_DIR": td, "RADAR_BASIS_NOW": os.path.join(td, "now.json")}), feed)
    check("HYO-162: 관문 기준 39 → 지금 45 · v45.0.0은 「이미 반영됨」, v46은 남는다",
          [e["url"] for e in keep] == ["u46"] and [e["url"] for e in out] == ["u45"] and out[0]["reason"].startswith("이미 반영됨"), (keep, out))
    no_now = detect_ops.drop_applied(SimpleNamespace(env={"RADAR_SNAPSHOT_DIR": td}), feed)
    no_gate = detect_ops.drop_applied(SimpleNamespace(env={"RADAR_SNAPSHOT_DIR": os.path.join(td, "x"), "RADAR_BASIS_NOW": os.path.join(td, "now.json")}), feed)
    check("HYO-162: 기준이 하나라도 없으면 아무것도 안 뺀다 (예전 입력 · eval 픽스처)", no_now == (feed, []) and no_gate == (feed, []), (no_now, no_gate))
    # HYO-297: 의존성 초안에 우리 버전 — 지금 기준이 먼저, 코드가 research_note에 적는다. 의존성이 아니거나 기준이 없으면 그대로
    dep_cand = {"technology": "electron", "affected": [{"repo": "decision-radar", "component": "desktop"}], "checked": []}
    ctx_now = SimpleNamespace(env={"RADAR_SNAPSHOT_DIR": td, "RADAR_BASIS_NOW": os.path.join(td, "now.json")})
    ours = detect_ops.our_versions(ctx_now, feed[1], dep_cand)
    check("HYO-297: 우리 버전 = 지금 기준 45.0.0 · v46은 메이저를 넘는다", ours and "electron 45.0.0" in ours[0] and "메이저를 넘는다" in ours[0], ours)
    gate_only = detect_ops.our_versions(SimpleNamespace(env={"RADAR_SNAPSHOT_DIR": td}), feed[1], dep_cand)
    check("HYO-297: 지금 기준이 없으면 관문 기준(39.2.6)", gate_only and "39.2.6" in gate_only[0], gate_only)
    body = detect_ops.with_usage(SimpleNamespace(env=ctx_now.env, events=[]), {"research_note": ["x"]}, dep_cand, feed[1])
    check("HYO-297: 우리 버전 줄은 코드가 research_note에 적는다", body["research_note"][0] == "x" and body["research_note"][1:] == ours, body)
    check("HYO-297: 의존성이 아닌 소식 · 기준 없음 → 없음",
          detect_ops.our_versions(ctx_now, {"url": "m"}, dep_cand) == [] and detect_ops.our_versions(SimpleNamespace(env={}), feed[1], dep_cand) == [])

# HYO-246: R16을 코드로 — 매핑에 있는 기술은 affected를 CLAUDE.md 「의존성 → component」 매핑 그대로 · 폴더가 없는 대상 repo는 오류로
from collector.sources.github import names_from_cell  # noqa: E402
from radar import hitl  # noqa: E402
ROOT_MD = open(os.path.join(os.path.dirname(os.path.dirname(HERE)), "CLAUDE.md"), encoding="utf-8").read()
cells = [ln.strip().strip("|").split("|")[0].strip() for ln in hitl.stack_rows(ROOT_MD)["deps"] if ln.startswith("|")]
check("R16 표 읽기: 첫 칸 이름 규칙이 collector names_from_cell과 같다 (이 레포 CLAUDE.md)",
      cells and all(detect_ops.names_of(x) == names_from_cell(x) for x in cells), [(x, detect_ops.names_of(x), names_from_cell(x)) for x in cells])
comp_cases = {
    "schema · api · llm · dialog (환자 데이터 경로)": ["schema", "api", "llm", "dialog"],
    "앱 (온디바이스 추론 — 폰 NPU, 운영) · eval (`llama-server`로 로컬 비교). pip 의존성이 아니라 빌드한 바이너리라, manifest에 없다": ["앱", "eval"],
    "product (`radar/models.py` — API 엔진, 루프는 `radar/loop.py`, ADR 0030) · pipeline (`a.py` — 관문 (주간) 재분류)": ["product", "pipeline"],
    "arena (`arena/` — 하네스 지표 · 청크 상한 계량)": ["arena"],
    "desktop": ["desktop"],
}
got = {k: detect_ops.components_of(k) for k in comp_cases}
check("R16 표 읽기: component 칸 — 괄호(겹친 것까지) · 백틱 · 덧붙인 문장을 빼고 `·`로 나눈다", got == comp_cases, got)
with tempfile.TemporaryDirectory() as td:
    for name, table in (("a", "| 의존성 | component |\n|---|---|\n| fastapi · uvicorn | api (서버) |\n| langfuse | obs · eval |\n"),
                        ("b", "| 의존성 | component |\n|---|---|\n| FastAPI | desktop |\n| PyYAML | skill · product |\n")):
        os.makedirs(os.path.join(td, name))
        open(os.path.join(td, name, "CLAUDE.md"), "w", encoding="utf-8").write(f"# x\n\n## 스택\n\n### 의존성 → component\n\n{table}\n### 외부 모델·서비스\n\n| 모델 | component |\n|---|---|\n| Langfuse Cloud | cloud |\n")
    tc = SimpleNamespace(targets={"a": os.path.join(td, "a"), "b": os.path.join(td, "b"), "gone": os.path.join(td, "nope")})
    dmap = detect_ops.dependency_map(tc)
    check("R16 표 읽기: 의존성 절만 · 외부 모델 절은 안 본다 · CLAUDE.md가 없는 repo는 빈 목록",
          dmap == {"a": [{"names": ["fastapi", "uvicorn"], "components": ["api"]}, {"names": ["langfuse"], "components": ["obs", "eval"]}],
                   "b": [{"names": ["FastAPI"], "components": ["desktop"]}, {"names": ["PyYAML"], "components": ["skill", "product"]}], "gone": []}, dmap)
    # HYO-218: 거르기에는 스택 절의 두 표(+ manifest)만 싣는다 — 소개 · 명령 · 병목은 뺀다. 표가 없는 repo는 전체를 싣고 그렇다고 적는다
    from common.core import Ctx  # noqa: E402
    noise = "# 소개\n\nNOISE-INTRO 이 저장소는 ...\n\n## 명령\n\nNOISE-CMD pytest\n\n"
    for name in ("a", "b"):
        p = os.path.join(td, name, "CLAUDE.md")
        body = open(p, encoding="utf-8").read()
        open(p, "w", encoding="utf-8").write(noise + body + "\n### 알려진 병목\n\nNOISE-BOTTLENECK 느리다\n\n## 결정 대기\n\nNOISE-PENDING\n")
    open(os.path.join(td, "a", "requirements.txt"), "w", encoding="utf-8").write("fastapi==1\n")
    os.makedirs(os.path.join(td, "c"), exist_ok=True)
    open(os.path.join(td, "c", "CLAUDE.md"), "w", encoding="utf-8").write("# c\n\nNOISE-NOTABLE 표 없는 repo\n")
    os.makedirs(os.path.join(td, "d"), exist_ok=True)
    json.dump([{"repo": r, "path": os.path.join(td, r)} for r in ("a", "b", "c", "d")], open(os.path.join(td, "radar-targets.json"), "w", encoding="utf-8"))
    sc = Ctx.from_env({"RADAR_ADR_DIR": os.path.join(td, "docs", "adr"), "RADAR_TARGETS": os.path.join(td, "radar-targets.json")})
    st, full = detect_ops.read_stack(sc), detect_ops.read_stack(sc, full=True)
    sa, sb = st.split("## repo: b")[0], st.split("## repo: b")[1].split("## repo: c")[0]
    check("HYO-218 거르기 스택: 표가 있는 repo는 두 표 + manifest만 — 소개 · 명령 · 병목 · 결정 대기는 없다",
          "| fastapi · uvicorn | api (서버) |" in sa and "| Langfuse Cloud | cloud |" in sa and "fastapi==1" in sa and "#### 외부 모델·서비스" in sa
          and "| PyYAML | skill · product |" in sb and not any(w in st for w in ("NOISE-INTRO", "NOISE-CMD", "NOISE-BOTTLENECK", "NOISE-PENDING")), st)
    check("HYO-218 거르기 스택: 표 없는 repo는 CLAUDE.md 전체 + 그렇다는 표시, CLAUDE.md도 없는 repo는 예전 문구",
          "NOISE-NOTABLE" in st and "발췌 못 함" in st and "### CLAUDE.md\n(없음" in st.split("## repo: d")[1], st)
    check("HYO-218 거르기 스택: full=True는 예전처럼 전부 · 줄인 쪽이 더 짧다 · repo 순서·이름은 그대로",
          all(w in full for w in ("NOISE-INTRO", "NOISE-BOTTLENECK", "NOISE-PENDING")) and len(st) < len(full)
          and [ln for ln in st.split("\n") if ln.startswith("## repo:")] == [ln for ln in full.split("\n") if ln.startswith("## repo:")], (len(st), len(full)))
    A = lambda *xs: [{"repo": r, "component": c} for r, c in xs]   # noqa: E731
    cands = [{"technology": "FastAPI", "dependency": True, "affected": A(("a", "backend")), "source_urls": ["u1"]},       # 지어낸 component · 빠뜨린 repo
             {"technology": "Langfuse", "dependency": True, "affected": A(("a", "eval"), ("a", "obs")), "source_urls": ["u2"]},  # 순서만 다름 → 그대로
             {"technology": "pyyaml", "dependency": False, "affected": A(("b", "skill"), ("b", "product")), "source_urls": ["u3"]},  # 맞는데 dependency만 false
             {"technology": "Langfuse Cloud", "dependency": False, "affected": A(("a", "cloud")), "source_urls": ["u4"]},      # 표에 없다(서비스) → 손 안 댄다
             {"technology": "Kimi K3", "dependency": False, "affected": A(("b", "eval")), "source_urls": ["u5"]}]
    fixed = detect_ops.fix_affected(cands, dmap)
    check("R16 맞춤: 지어낸 component · 빠뜨린 repo → 매핑 그대로(대상 repo 전체의 합)",
          cands[0]["affected"] == A(("a", "api"), ("b", "desktop")) and cands[0]["dependency"] is True, cands[0])
    check("R16 맞춤: 같은 집합이면 순서까지 모델이 쓴 그대로 · 기록에도 없다", cands[1]["affected"] == A(("a", "eval"), ("a", "obs"))
          and all(f["technology"] != "Langfuse" for f in fixed), fixed)
    check("R16 맞춤: affected가 맞으면 dependency만 true로 (기록에 dependency_was)", cands[2]["dependency"] is True
          and cands[2]["affected"] == A(("b", "skill"), ("b", "product")) and any(f["technology"] == "pyyaml" and f["dependency_was"] is False for f in fixed), fixed)
    check("R16 맞춤: 표에 없는 기술(서비스 · 새 모델)은 손대지 않는다", cands[3]["affected"] == A(("a", "cloud")) and cands[3]["dependency"] is False
          and cands[4]["affected"] == A(("b", "eval")), cands[3:])
    check("R16 맞춤: 바꾼 것만 before → after로 남긴다", [(f["technology"], f["before"], f["after"]) for f in fixed] ==
          [("FastAPI", A(("a", "backend")), A(("a", "api"), ("b", "desktop"))), ("pyyaml", A(("b", "skill"), ("b", "product")), A(("b", "skill"), ("b", "product")))], fixed)
    lines = detect_ops.affected_lines({"r16": fixed, "missing_targets": ["gone"]})
    check("R16 요약 줄: 폴더 없는 repo · 고친 후보 (dependency만 바꾼 것은 그렇게)", len(lines) == 2 and "gone" in lines[0]
          and "a/backend → a/api, b/desktop" in lines[1] and "pyyaml affected 그대로 · dependency만 true로" in lines[1], lines)
    check("R16 요약 줄: 고친 것이 없으면 없다", detect_ops.affected_lines({}) == [] and detect_ops.affected_lines(None) == [])
    # HYO-219: 자리 후보의 affected = (자리 repo, 자리 설정의 component) — 모델이 고르지 않는다
    sfeed = [{"url": "s1", "candidate_for": [{"slot": "rd", "repo": "a", "component": ["arena"]}]},
             {"url": "s2", "candidate_for": [{"slot": "rd", "repo": "a", "component": ["arena"]}, {"slot": "od", "repo": "b", "component": []}]},
             {"url": "s3", "candidate_for": [{"slot": "od", "repo": "b", "component": []}]}]
    scands = [{"technology": "KURE-v3", "affected": A(("a", "retrieval-dense")), "source_urls": ["s1"]},            # 자리 id를 component로 씀 → arena
              {"technology": "Multi", "affected": A(("a", "eval"), ("b", "앱"), ("b", "x")), "source_urls": ["s2"]},   # 칸 없는 자리(od)는 모델 줄 그대로
              {"technology": "OnlyOd", "affected": A(("b", "앱")), "source_urls": ["s3"]},                             # 칸 없는 자리뿐 → 손 안 댄다
              {"technology": "Same", "affected": A(("a", "arena")), "source_urls": ["s1"]}]                            # 이미 같다 → 기록 없음
    sfix = detect_ops.fix_slot_affected(scands, sfeed)
    check("HYO-219 자리 component: 자리 id 같은 지어낸 이름 → 자리 설정의 component", scands[0]["affected"] == A(("a", "arena")), scands[0])
    check("HYO-219 자리 component: 칸 없는 자리는 그 repo의 모델 줄을 그대로 · 칸 있는 자리는 설정대로",
          scands[1]["affected"] == A(("a", "arena"), ("b", "앱"), ("b", "x")), scands[1])
    check("HYO-219 자리 component: 칸 없는 자리뿐이면 · 이미 같으면 손대지 않는다 (기록도 없다)",
          scands[2]["affected"] == A(("b", "앱")) and [f["technology"] for f in sfix] == ["KURE-v3", "Multi"], sfix)
    sl_lines = detect_ops.affected_lines({"slot_affected": sfix})
    check("HYO-219 요약 줄: 자리 설정으로 고친 후보", len(sl_lines) == 1 and "a/retrieval-dense → a/arena" in sl_lines[0], sl_lines)
    miss = detect_ops.missing_targets(tc)
    check("폴더가 없는 대상 repo를 찾는다", miss == [{"repo": "gone", "path": os.path.join(td, "nope")}], miss)
    sc2 = Ctx(radar_py=SKILL_RADAR, env=dict(os.environ, PYTHONIOENCODING="utf-8"), adr_dir=os.path.join(td, "adr"), targets=tc.targets, dry_run=True)
    os.makedirs(sc2.adr_dir)
    kept, skipped, dropped = detect_ops.screen(sc2, [{"technology": "X", "dependency": False, "affected": A(("gone", "api")), "source_urls": ["u9"]},
                                                     {"technology": "Y", "dependency": False, "affected": A(("a", "api")), "source_urls": ["u8"]}],
                                               [], missing=["gone"])
    check("R10: 폴더가 없는 대상 repo를 가리키는 후보는 뺀다 — 이유에 적는다", [k["candidate"]["technology"] for k in kept] == ["Y"]
          and len(dropped) == 1 and "폴더가 없는 대상 repo ['gone']" in dropped[0]["reason"], (kept, dropped))

# HYO-263: revisit에 코퍼스 검색을 잇고, 큰 페이지를 CLI가 안 자르는 크기로 나눠 읽는다.
# 앞 절(6)은 예전에도 있던 입구(guarded_fetch · revisit_flow)로만 불러 — 고치기 전 코드에서도 끝까지 돌며 단언이 실패한다. 새 모듈(corpus · pages)은 7절부터.
print("6. 큰 페이지 · 코퍼스 연결 (HYO-263) — 예전 입구로")
import asyncio  # noqa: E402
from radar import loop as radar_loop  # noqa: E402
from radar.revisit import revisit_flow  # noqa: E402
from radar.tools import guarded_fetch, guarded_search  # noqa: E402
from common.schemas import Verdict  # noqa: E402

CLI_PERSIST_CHARS = 50_000   # Claude Code 2.1.332: 글 결과가 이보다 길면 파일로만 남긴다 (code.claude.com/docs/en/mcp)
CLI_WRAPPED = lambda out: len(json.dumps({"result": out}, ensure_ascii=False))   # noqa: E731 — MCP 서버가 {"result": "<JSON 글>"}로 싸서 보낸다


def tried(fn):
    try:
        return fn()
    except Exception as e:  # noqa: BLE001 — 고치기 전 코드의 TypeError · ImportError도 「실패」로 보인다
        return f"{type(e).__name__}: {e}"


def write_jsonl(path, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def corpus_item(source, id_, url, title, text="", **meta):
    return {"id": id_, "source": source, "channels": [], "title": title, "url": url, "created_at": "2026-11-20T00:00:00Z",
            "text": text, "signals": {}, "links": [], "meta": meta, "first_seen": "2026-11-20", "new": True}


ADR_TEXT = """---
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
BIG_BODY = "".join(f'줄 {i}: "gemini-4-carbon" price \\ note\n' for i in range(3000))   # 따옴표 · 역슬래시 · 줄바꿈이 많다 — 래핑하면 늘어난다
HN_URL, GH_URL = "https://blog.example/foo-v2-released", "https://github.com/org/foo/releases/tag/v2"

with tempfile.TemporaryDirectory() as td:
    root = os.path.join(td, "radar-snapshots")
    snap = os.path.join(root, "revisit", "2026-W44")
    os.makedirs(os.path.join(snap, "pages"))
    open(os.path.join(snap, "pages", "big.md"), "w", encoding="utf-8", newline="\n").write(BIG_BODY)
    open(os.path.join(snap, "pages", "small.md"), "w", encoding="utf-8", newline="\n").write("Foo 소식\n")
    json.dump({"docs.example/big": {"source_type": "official_doc", "file": "pages/big.md"},
               "docs.example/small": {"source_type": "official_doc", "file": "pages/small.md"}}, open(os.path.join(snap, "index.json"), "w", encoding="utf-8"))
    write_jsonl(os.path.join(root, "2026-W43", "items.jsonl"), [
        corpus_item("hn", "hn:1", HN_URL, "Foo v2 released", "Foo v2 is out, says the author"),
        corpus_item("github", "github-release:org/foo@v2", GH_URL, "org/foo v2", "Release notes: foo v2")])
    write_jsonl(os.path.join(root, "2026-W44", "items.jsonl"), [
        corpus_item("reddit", "reddit:x", "https://www.reddit.com/r/foo/comments/1/foo_v2/", "Foo v2 thread", "people say v2 is out"),
        corpus_item("vendor", "vendor-page:foo:https://foo.example/changelog", "https://foo.example/changelog", "Foo changelog", "",
                    kind="page", text_file="pages/foo/changelog.txt")])
    adr_dir = os.path.join(td, "adr")
    os.makedirs(adr_dir)
    open(os.path.join(adr_dir, "0001-foo.md"), "w", encoding="utf-8", newline="\n").write(ADR_TEXT)
    corpus_paths = [os.path.join(root, w, "items.jsonl") for w in ("2026-W43", "2026-W44")]
    served = os.path.join(td, "served.log")

    def new_ctx(corpus_on=True, stale_served=()):
        open(served, "w", encoding="utf-8").write("".join(u + "\n" for u in stale_served))
        env = dict(os.environ, PYTHONIOENCODING="utf-8", RADAR_ADR_DIR=adr_dir, RADAR_TARGETS=os.path.join(td, "none.json"), RADAR_DRY_RUN="1",
                   RADAR_SNAPSHOT_DIR=snap, RADAR_SERVED_LOG=served, TMPDIR=td)
        env.pop("RADAR_CORPUS", None)
        if corpus_on:
            env["RADAR_CORPUS"] = os.pathsep.join(corpus_paths)
        return Ctx.from_env(env, radar_py=SKILL_RADAR)

    # 6a 큰 페이지 — 도구가 돌려주는 글이 CLI 한도 안이다 (고치기 전: 3000줄 페이지가 통째로 나가 한도를 넘는다)
    tenv = radar_loop.ToolEnv(ctx=new_ctx(), conv=Conversation.start(COND.replace("docs.cloudvendor.example/guardrails/languages", "docs.example/big")))
    first = tried(lambda: guarded_fetch.fn(tenv, "docs.example/big"))
    check(f"6a 큰 페이지({len(BIG_BODY)}자)를 열면 CLI가 안 자르는 크기로 준다 (MCP 래핑 {CLI_PERSIST_CHARS}자 · 목표 16,000자 이하)",
          isinstance(first, str) and CLI_WRAPPED(first) <= 16_000, CLI_WRAPPED(first) if isinstance(first, str) else first)
    d1 = json.loads(first) if isinstance(first, str) and first.startswith("{") else {}
    check("6a 나머지를 이어 읽을 길을 알려 준다 (next_offset · total_chars)", d1.get("next_offset") and d1.get("total_chars") == len(BIG_BODY), {k: v for k, v in d1.items() if k != "body"})

    # 6b 이어 읽기는 열기·검색 예산에 안 든다 — 따로 PAGE_BUDGET회. 대화는 루프가 쌓는다
    class Scripted:
        """정해진 도구 호출을 차례로 하고 끝에 답을 내는 모델 자리 (loop.py의 약속: call · acall · attach_log)."""
        engine = "stub"

        def __init__(self, calls, final):
            self.calls, self.final, self.n = list(calls), final, 0

        def attach_log(self, ctx, flow, name):
            return None

        async def acall(self, req):
            self.n += 1
            if self.calls:
                name, args = self.calls.pop(0)
                args = args(req.messages) if callable(args) else args
                return radar_loop.Reply(content=[{"type": "tool_use", "id": f"t{self.n}", "name": name, "input": args}], stop_reason="tool_use")
            final = self.final(req.messages) if callable(self.final) else self.final
            return radar_loop.Reply(content=[{"type": "text", "text": json.dumps(final, ensure_ascii=False)}])

    def jl(text):
        """도구 결과 글 → dict (JSON이 아니면 {"raw": 글} — 고치기 전 코드의 「입력 오류」 글도 단언이 실패하게만 한다)."""
        try:
            d = json.loads(text)
        except ValueError:
            return {"raw": text}
        return d if isinstance(d, dict) else {"raw": text}

    def last_fetch(msgs):
        """마지막 snapshot_fetch 결과 → 다음 offset (이어 읽기 호출의 인자)."""
        outs = [b["content"] for m in msgs if m["role"] == "user" and isinstance(m["content"], list) for b in m["content"] if b.get("type") == "tool_result"]
        return {"url": "docs.example/big", "offset": jl(outs[-1]).get("next_offset") or 1}

    def run_scripted(calls, ctx=None, tools=None):
        model = Scripted(calls, {"result": "undetermined", "reason": "시험", "observed_value": None, "evidence": []})
        c = ctx or new_ctx()
        _, _, conv = asyncio.run(radar_loop.arun(model, name="t", system="s", conv=Conversation.start(COND.replace(
            "docs.cloudvendor.example/guardrails/languages", "docs.example/big docs.example/small")), schema=Verdict,
            tools=tools or REVISIT_TOOLS, ctx=c, max_turns=11))
        return [jl(t) for _, t in conv.results()]

    outs = run_scripted([("snapshot_fetch", {"url": "docs.example/big"})] + [("snapshot_fetch", last_fetch)] * 4 + [("snapshot_search", {"query": "foo"})])
    st = [o.get("status") for o in outs]
    check("6b 이어 읽기 3회는 통과 · 4번째는 page_budget_exhausted (열기·검색 예산과 따로)", len(outs) == 6 and outs[0].get("ok") and all(o.get("ok") for o in outs[1:4])
          and st[4] == "page_budget_exhausted", [(o.get("ok"), o.get("status"), o.get("offset")) for o in outs])
    check("6b 이어 읽기를 다 써도 검색은 남아 있다 (열기 1 + 검색 1 ≤ 4)", st[5] != "lookup_budget_exhausted" and st[5] != "page_budget_exhausted", st)
    outs = run_scripted([("snapshot_fetch", {"url": "docs.example/small", "offset": 5})] + [("snapshot_search", {"query": "x"})] * 4)
    check("6b 처음 여는 URL에 offset을 줘도 이어 읽기가 아니다 — 열기·검색으로 센다 (공짜 열기 없음: 열기 1 + 검색 3 = 4, 다음은 거절)",
          [o.get("status") for o in outs][1:] == [None, None, None, "lookup_budget_exhausted"], [(o.get("ok"), o.get("status")) for o in outs])

    # 6c 코퍼스 검색 + 근거 규율 — revisit 흐름 전체 (스크립트 모델 · radar.py 실제). 고치기 전: HN 글을 official_doc이라 적으면 met이 그대로 통과했다
    def verdict_run(fetch_url, result, ev_url, ev_type, *, corpus_on=True, stale_served=(), extra_fetch=True):
        calls = [("snapshot_search", {"query": "foo v2 released"})] + ([("snapshot_fetch", {"url": fetch_url})] if extra_fetch else [])
        ctx = new_ctx(corpus_on, stale_served)
        final = {"result": result, "reason": "시험", "observed_value": None, "evidence": [{"url": ev_url, "source_type": ev_type}]}
        s = asyncio.run(revisit_flow(ctx, Scripted(calls, final))("2026-11-30T09:00:00+09:00"))
        return s["report"], ctx

    rep, c1 = verdict_run(HN_URL, "met", HN_URL.replace("https://", ""), "official_doc")
    r0 = (rep["results"] or [{}])[0]
    check("6c HN 글을 열고 official_doc이라 적은 met → undetermined (코퍼스 글은 1차 근거가 아니다)", r0.get("result") == "undetermined" and r0.get("reason"), rep["results"])
    rep, _ = verdict_run(GH_URL, "met", GH_URL.replace("https://", ""), "release_note")
    check("6c 대조: 코퍼스의 GitHub 릴리스(release_note)는 met 그대로 — 막지 않는다", (rep["results"] or [{}])[0].get("result") == "met", rep["results"])
    rep, _ = verdict_run(HN_URL, "not_met", HN_URL.replace("https://", ""), "community")
    check("6c community 글뿐인 not_met은 undetermined (R2는 met만 본다 — 확인하지 못한 것을 not_met으로 기록하지 않는다)",
          (rep["results"] or [{}])[0].get("result") == "undetermined", rep["results"])
    rep, _ = verdict_run(GH_URL, "met", GH_URL.replace("https://", ""), "release_note", stale_served=[GH_URL.replace("https://", "")], extra_fetch=False)
    check("6c 검색 결과로만 본 URL(열지 않음)은 지난 실행의 served 기록에 있어도 근거가 못 된다 (INV-2 — 이번 실행)",
          (rep["results"] or [{}])[0].get("result") == "undetermined", rep["results"])

    print("7. 새 모듈 — pages · corpus (HYO-263)")
    from radar import corpus, pages  # noqa: E402
    from radar.tools import PAGE_BUDGET, revisit_tools  # noqa: E402

    check("7 한도: 래핑 16,000자는 CLI 파일 저장 한도(50,000자)의 절반 아래", pages.PAGE_RESULT_CHARS * 2 <= CLI_PERSIST_CHARS)
    big = {"url": "x", "ok": True, "status": 200, "source_type_hint": "official_doc", "body": BIG_BODY}
    small = {"url": "x", "ok": True, "status": 200, "source_type_hint": "official_doc", "body": "짧다"}
    check("7 작은 결과는 한 글자도 안 바뀐다 (detect가 보던 입력 그대로)", pages.window(small) is small and pages.window({"url": "x", "ok": False, "status": 403}) == {"url": "x", "ok": False, "status": 403})
    got, off, n = "", 0, 0
    while off is not None and n < 50:
        pg = pages.window(big, off)
        assert pages.result_chars(pg) <= pages.PAGE_RESULT_CHARS, pages.result_chars(pg)
        got, off, n = got + pg["body"], pg["next_offset"], n + 1
    check(f"7 {n}쪽을 next_offset으로 이으면 본문이 그대로 — 모든 쪽이 한도 안 (따옴표 · 역슬래시 · 줄바꿈이 많아도)", got == BIG_BODY and n >= 3, (n, len(got)))
    quoted = {**big, "body": '"a"\n' * 40000}
    pg = pages.window(quoted)
    check("7 래핑이 4배로 늘어나는 본문도 한도 안으로 줄인다", pages.result_chars(pg) <= pages.PAGE_RESULT_CHARS and pg["next_offset"], pages.result_chars(pg))
    pg = pages.window(big, find="GEMINI-4-CARBON", offset=100000)
    check("7 find는 글자 그대로 · 대소문자 무시 · offset 뒤에서 처음 맞는 곳 앞뒤를 준다", pg["found"] and pg["offset"] <= pg["match_offsets"][0] and pg["match_offsets"][0] >= 100000
          and "gemini-4-carbon" in pg["body"][:700], {k: v for k, v in pg.items() if k != "body"})
    pg = pages.window(big, find="없는 글자")
    check("7 find가 못 찾으면 found=false · 본문 비어 있음 · 다른 표기일 수 있다고 알린다", pg["found"] is False and pg["body"] == "" and "다른 표기" in pg["page_note"])
    check("7 엉뚱한 offset(문자열 · 음수)은 0으로", pages.window(big, "abc")["offset"] == 0 and pages.window(big, -5)["offset"] == 0 and pages.window(big, 10**9)["body"] == "")
    cap = pages.capped({"ok": True, "results": [{"url": f"u{i}", "lines": ["가" * 1500]} for i in range(60)]})
    check("7 검색 · grep 결과가 한도를 넘으면 뒤에서 덜어 낸다 (truncated · shown)", pages.result_chars(cap) <= pages.PAGE_RESULT_CHARS and cap["truncated"] and 0 < cap["shown"] < 60, cap.get("shown"))

    # corpus.select — 입력 주까지의 얼린 주 · 환경 변수 · 꺼짐 이유 (실행은 안 죽는다)
    rel = lambda ps: [os.path.relpath(p, root) for p in ps]   # noqa: E731
    ps, line = corpus.select(snap)
    check("7 select 기본: 최근 8주 (여기는 2주뿐이라 둘 다)", rel(ps) == [os.path.join("2026-W43", "items.jsonl"), os.path.join("2026-W44", "items.jsonl")]
          and line == "코퍼스 검색 2주 (2026-W43 ~ 2026-W44)", (ps, line))
    with tempfile.TemporaryDirectory() as many:   # 10주 — 기본은 최근 8주로 자른다 · all은 전부
        for i in range(30, 40):
            os.makedirs(os.path.join(many, f"2026-W{i}"))
            with open(os.path.join(many, f"2026-W{i}", "items.jsonl"), "w", encoding="utf-8") as f:
                f.write(json.dumps({"url": f"u{i}", "title": "t", "text": "x"}) + "\n")
        inp = os.path.join(many, "revisit", "2026-W39")
        d8, dall = corpus.select(inp), corpus.select(inp, "all")
        check("7 select 기본: 10주 중 최근 8주 (W32~W39) · all = 10주 전부", len(d8[0]) == 8 and d8[1] == "코퍼스 검색 8주 (2026-W32 ~ 2026-W39)"
              and len(dall[0]) == 10, (d8[1], dall[1]))
    check("7 select N=1: 최근 1주", rel(corpus.select(snap, "1")[0]) == [os.path.join("2026-W44", "items.jsonl")] and corpus.select(snap, "1")[1] == "코퍼스 검색 1주 (2026-W44)")
    check("7 select 0 · off · 못 읽는 값: 끄고 이유를 적는다", all(corpus.select(snap, v)[0] == [] and corpus.select(snap, v)[1].startswith("코퍼스 검색 꺼짐 — ") for v in ("0", "off", "x", "-1", "1.5")))
    check("7 select: 입력 폴더 이름이 주가 아니면 끈다 · 폴더가 없어도 안 던진다", corpus.select(os.path.join(root, "revisit"))[0] == []
          and "주(YYYY-Www)가 아니다" in corpus.select(os.path.join(root, "revisit"))[1] and corpus.select("/no/such/revisit/2026-W44")[0] == []
          and corpus.select(None)[0] == [] and corpus.select("")[0] == [])
    check("7 select: 입력 주의 코퍼스가 아직 없으면 앞 주들로 돈다 — 없다고 적는다", corpus.select(os.path.join(root, "revisit", "2026-W45"))[1].endswith("· 입력 주 2026-W45의 코퍼스는 아직 없다")
          and len(corpus.select(os.path.join(root, "revisit", "2026-W45"))[0]) == 2)
    bad_path = os.path.join(root, "2026-W42", "items.jsonl")
    os.makedirs(os.path.dirname(bad_path))
    open(bad_path, "w", encoding="utf-8").write('{"url": "https://x"}\n{깨진 줄\n')
    check("7 select: 깨진 주는 빼고 이유를 적는다 (한 줄만 깨져도 radar.py 검색이 통째로 죽는다)", len(corpus.select(snap)[0]) == 2 and "못 읽어 뺀 주 2026-W42" in corpus.select(snap)[1])
    open(bad_path, "w", encoding="utf-8").write('{"url": 5, "title": "t"}\n')
    check("7 select: url이 글이 아닌 줄도 읽을 수 없는 파일로 본다", "2026-W42" in corpus.select(snap)[1])
    os.remove(bad_path)
    os.rmdir(os.path.dirname(bad_path))

    # corpus.label / enforce
    cenv = {"RADAR_CORPUS": os.pathsep.join(corpus_paths), "RADAR_SNAPSHOT_DIR": snap}
    hn = corpus.label(cenv, {"url": HN_URL.replace("https://", ""), "ok": True, "status": 200, "source_type_hint": None, "from": "corpus", "body": "# t\n\nx"})
    gh = corpus.label(cenv, {"url": GH_URL.replace("https://", ""), "ok": True, "status": 200, "source_type_hint": None, "from": "corpus", "body": "# t\n\nx"})
    vp = corpus.label(cenv, {"url": "foo.example/changelog", "ok": True, "status": 200, "source_type_hint": None, "from": "corpus", "body": "# Foo changelog\n\n"})
    check("7 label: HN · Reddit 글은 community + 글의 제목 · 본문일 뿐이라고 알린다", hn["source_type_hint"] == "community" and "페이지를 연 것이 아니다" in hn["corpus_note"]
          and corpus.source_type("reddit", "reddit:x") == "community")
    check("7 label: GitHub 릴리스 = release_note · 다른 출처는 매핑대로 (detect_feed와 같다)", gh["source_type_hint"] == "release_note"
          and [corpus.source_type(s, i) for s, i in (("github", "github:o/r"), ("huggingface", "hf-paper:1"), ("huggingface", "hf-model:o/m"), ("vendor", "vendor:x"), ("osv", "osv:1"), ("zzz", "z"))]
          == ["repo", "paper", "repo", "official_doc", "official_doc", "community"])
    check("7 label: 본문이 코퍼스에 없는 벤더 페이지는 연 것으로 치지 않는다 (ok=false)", vp["ok"] is False and vp["status"] == "body_not_in_corpus")
    check("7 label: 스냅숏 index에서 연 것은 그대로", corpus.label(cenv, {"url": "docs.example/small", "ok": True, "body": "b", "source_type_hint": "official_doc"})["source_type_hint"] == "official_doc")

    ev = lambda url, st: {"url": url, "source_type": st}   # noqa: E731
    hkey, gkey = HN_URL.replace("https://", ""), GH_URL.replace("https://", "")
    rows = [{"adr": "0001", "condition_id": "c1", "result": "met", "reason": None, "evidence": [ev(hkey, "official_doc")]},
            {"adr": "0001", "condition_id": "c2", "result": "not_met", "reason": None, "evidence": [ev("https://" + hkey + "/", "official_doc")]},
            {"adr": "0001", "condition_id": "c3", "result": None, "reason": None, "observed_value": 7, "evidence": [ev(hkey, "community")]},
            {"adr": "0001", "condition_id": "c4", "result": "not_met", "reason": None, "evidence": [ev(hkey, "official_doc"), ev(gkey, "release_note")]},
            {"adr": "0001", "condition_id": "c5", "result": "met", "reason": None, "evidence": [ev("docs.example/small", "official_doc")]}]
    fixed, held = corpus.enforce(cenv, rows)
    check("7 enforce: 코퍼스 community 글의 source_type을 되돌린다 (met은 radar.py R2가 내린다)", fixed[0]["evidence"][0]["source_type"] == "community" and fixed[0]["result"] == "met")
    check("7 enforce: 근거가 그 글뿐인 not_met · numeric은 undetermined (observed_value도 비운다)", fixed[1]["result"] == "undetermined" and fixed[2]["result"] == "undetermined"
          and "observed_value" not in fixed[2], (fixed[1], fixed[2]))
    check("7 enforce: 1차 근거가 섞여 있으면 판정은 두고 유형만 되돌린다 · 스냅숏 근거는 안 건드린다", fixed[3]["result"] == "not_met" and fixed[3]["evidence"][0]["source_type"] == "community"
          and fixed[3]["evidence"][1]["source_type"] == "release_note" and fixed[4] == rows[4])
    check("7 enforce: 한 일을 overrides에 남긴다", {(h["condition_id"], h["action"]) for h in held} >= {("c1", "relabeled"), ("c2", "undetermined"), ("c3", "undetermined")}
          and all(h["rule"] == "corpus_community" for h in held), held)
    check("7 enforce: 코퍼스가 꺼져 있으면 그대로 (eval · 예전 실행)", corpus.enforce({"RADAR_SNAPSHOT_DIR": snap}, rows) == (rows, []))
    in_idx = {"RADAR_CORPUS": cenv["RADAR_CORPUS"], "RADAR_SNAPSHOT_DIR": os.path.join(td, "idx")}
    os.makedirs(in_idx["RADAR_SNAPSHOT_DIR"])
    json.dump({hkey: {"source_type": "official_doc", "file": "p.md"}}, open(os.path.join(in_idx["RADAR_SNAPSHOT_DIR"], "index.json"), "w", encoding="utf-8"))
    check("7 enforce: 스냅숏 index에도 있는 URL은 index 쪽(출처 유형이 적힌 것)이 열리니 건드리지 않는다", corpus.enforce(in_idx, rows[:1])[0] == rows[:1])

    # 도구 목록 · 예산
    ctx_on, ctx_off = new_ctx(True), new_ctx(False)
    check("7 revisit 도구: 코퍼스 켬 = + corpus_grep (열기·검색 예산에 든다) · 끔 = 예전 셋", [t.name for t in revisit_tools(ctx_on)] == ["snapshot_fetch", "snapshot_search", "read_repo_file", "corpus_grep"]
          and [t.name for t in revisit_tools(ctx_off)] == [t.name for t in REVISIT_TOOLS])
    outs = run_scripted([("snapshot_search", {"query": "a"}), ("corpus_grep", {"pattern": "foo"}), ("snapshot_search", {"query": "b"}), ("snapshot_fetch", {"url": "docs.example/small"}),
                         ("corpus_grep", {"pattern": "x"})], ctx_on, revisit_tools(ctx_on))
    check("7 corpus_grep도 열기·검색 예산에 든다 (검색 2 + grep 1 + 열기 1 = 4, 다음 grep은 거절) · grep은 코퍼스에서 맞은 항목을 준다",
          outs[1].get("ok") and outs[1].get("total", 0) >= 1 and outs[4].get("status") == "lookup_budget_exhausted", [(o.get("ok"), o.get("status"), o.get("total")) for o in outs])
    fresh = corpus.fresh_served_log({"TMPDIR": td})
    check("7 fresh_served_log: 빈 새 파일", os.path.exists(fresh) and os.path.getsize(fresh) == 0 and fresh != served)
    check("7 PAGE_BUDGET은 3 · revisit 도구 턴 상한은 그만큼 늘었다 (열기·검색 4 + 이어 읽기 3 + 여유 4)", PAGE_BUDGET == 3 and __import__("radar.revisit", fromlist=["x"]).REVISIT_MAX_TURNS == ops.REVISIT_MAX_TURNS + 3)

    # 8 HYO-268 — detect 초안 단계는 가드판 도구 · 턴 상한은 이어 읽기만큼 늘었다 (W49 초안 2건이 턴 11 · 12 > 8로 버려졌다)
    from radar.tools import detect_tools, guarded_fetch as gf, guarded_grep as gg, guarded_search as gs, snapshot_fetch as pf, snapshot_search as ps, corpus_grep as pg  # noqa: E402
    from radar.detect_prompts import draft_prompt  # noqa: E402
    detect_src = __import__("radar.detect", fromlist=["x"])
    check("8 DETECT_MAX_TURNS = 8 + PAGE_BUDGET", detect_src.DETECT_MAX_TURNS == 8 + PAGE_BUDGET, detect_src.DETECT_MAX_TURNS)
    for stage in ("draft", "repair"):
        check(f"8 {stage} 도구 = 가드판 (열기·검색 · 이어 읽기 예산) — 가드 없는 판이 아니다", detect_tools(ctx_off, stage) == [gf, gs]
              and not any(t in (pf, ps, pg) for t in detect_tools(ctx_on, stage)), [t.name for t in detect_tools(ctx_off, stage)])
    check("8 코퍼스를 켜면 초안 단계 grep도 가드판", detect_tools(ctx_on, "draft") == [gf, gs, gg])
    check("8 triage는 그대로 가드 없는 판 (snapshot_* · repo_grep)", detect_tools(ctx_off, "triage") == DETECT_TOOLS
          and detect_tools(ctx_on, "triage") == DETECT_TOOLS + [pg])
    news = {"title": "Foo v2", "url": "https://blog.example/foo-v2", "source": "blog.example"}
    draft_user = draft_prompt("2026-12-01T09:00:00+09:00", {"technology": "foo"}, news, [])
    model = Scripted([("snapshot_fetch", {"url": "https://blog.example/foo-v2"}), ("snapshot_fetch", {"url": "https://made.up/x"})],
                     {"result": "undetermined", "reason": "시험", "observed_value": None, "evidence": []})
    _, _, dconv = asyncio.run(radar_loop.arun(model, name="t", system="s", conv=Conversation.start(draft_user), schema=Verdict,
                                              tools=detect_tools(ctx_off, "draft"), ctx=new_ctx(), max_turns=11))
    dst = [jl(t).get("status") for _, t in dconv.results()]
    check("8 초안 프롬프트의 소식 URL은 본 것으로 잡혀 열린다 · 지어낸 URL은 not_offered", dst[0] != "not_offered" and dst[1] == "not_offered", dst)

# 9 HYO-311 — 항목 파일 읽기 캐시 · C 로더
print("9. 항목 읽기 캐시 (HYO-311)")
import tempfile  # noqa: E402
import threading  # noqa: E402
import yaml  # noqa: E402
from radar import hitl as h9  # noqa: E402

with tempfile.TemporaryDirectory() as td9:
    c9 = Ctx(radar_py="x", env={}, adr_dir=os.path.join(td9, "docs", "adr"), targets={}, dry_run=True, now="2026-12-11T09:00:00+09:00")
    it = h9.new_item(c9, "d-1", "detect", "USER_REVIEW")
    it["export"] = {"state": "review"}
    it["scope"] = {"technology": "x", "affected": ["a"]}
    h9.save_item(c9, it)
    p9 = h9.item_path(c9, "d-1")
    a = h9.read_item(c9, "d-1")
    check("9 읽은 값 = 파일의 YAML 그대로 (safe_load와 같다)", a == yaml.safe_load(open(p9, encoding="utf-8").read()))
    a["scope"]["affected"].append("LEAK")
    a["export"]["state"] = "LEAK"
    b = h9.read_item(c9, "d-1")
    check("9 호출자가 복사본을 고쳐도 다음 읽기에 안 샌다", b["scope"]["affected"] == ["a"] and b["export"]["state"] == "review", b)
    ro = h9.read_item(c9, "d-1", readonly=True)
    check("9 readonly는 캐시 객체 · 같은 파일이면 다시 파싱하지 않는다", ro is h9.read_item(c9, "d-1", readonly=True))
    q = h9.review_queue(c9)
    q[0]["export"]["state"] = "LEAK"
    check("9 review_queue 행을 고쳐도 다음 읽기에 안 샌다", h9.review_queue(c9)[0]["export"]["state"] == "review")
    # 파일을 고치면 다음 읽기에 새 내용 (save_item = 임시 파일 → replace)
    b["export"] = {"state": "blocked"}
    h9.save_item(c9, b)
    check("9 쓰기 뒤 다음 읽기는 새 내용", h9.read_item(c9, "d-1")["export"]["state"] == "blocked" and h9.review_queue(c9)[0]["export"]["state"] == "blocked")
    # 같은 mtime · 다른 크기 → 무효
    st = os.stat(p9)
    txt = open(p9, encoding="utf-8").read()
    open(p9, "w", encoding="utf-8", newline="\n").write(txt.replace("state: blocked", "state: blocked-longer"))
    os.utime(p9, ns=(st.st_atime_ns, st.st_mtime_ns))
    check("9 mtime이 같아도 크기가 다르면 다시 읽는다", h9.read_item(c9, "d-1")["export"]["state"] == "blocked-longer")
    # 같은 mtime · 같은 크기 · 다른 inode (replace로 바꾼 경우) → 무효
    st = os.stat(p9)
    tmp9 = p9 + ".tmp"
    open(tmp9, "w", encoding="utf-8", newline="\n").write(open(p9, encoding="utf-8").read().replace("blocked-longer", "blocked-LONGER"))
    os.replace(tmp9, p9)
    os.utime(p9, ns=(st.st_atime_ns, st.st_mtime_ns))
    check("9 mtime · 크기가 같아도 파일이 교체되면(inode) 다시 읽는다", h9.read_item(c9, "d-1")["export"]["state"] == "blocked-LONGER")
    # 형식이 틀린 파일은 캐시하지 않는다 — 고치면 바로 읽힌다
    open(p9, "w", encoding="utf-8").write("id: d-1\nkind: bogus\n")
    try:
        h9.read_item(c9, "d-1")
        bad_raised = False
    except h9.ItemInvalid:
        bad_raised = True
    open(p9, "w", encoding="utf-8").write(txt)
    check("9 형식이 틀리면 ItemInvalid · 고치면 다시 읽힌다", bad_raised and h9.read_item(c9, "d-1")["id"] == "d-1")
    check("9 없는 항목은 None", h9.read_item(c9, "nope") is None)
    # 스레드 — 한쪽이 쓰는 동안 여럿이 읽어도 깨진 값이 없다
    errs9 = []

    def reader():
        for _ in range(200):
            try:
                v = h9.read_item(c9, "d-1", readonly=True)
                if v["id"] != "d-1":
                    errs9.append(v)
            except Exception as e:  # noqa: BLE001
                errs9.append(repr(e))

    def writer():
        for i in range(40):
            x = h9.read_item(c9, "d-1")
            x["export"] = {"state": "review" if i % 2 else "blocked"}
            h9.save_item(c9, x)

    ths = [threading.Thread(target=reader) for _ in range(4)] + [threading.Thread(target=writer)]
    [t.start() for t in ths]
    [t.join() for t in ths]
    check("9 읽기 여럿 + 쓰기 하나를 동시에 해도 오류 · 깨진 값이 없다", not errs9, errs9[:2])
    check("9 C 로더 = safe_load와 같은 해석 (날짜 · 따옴표 없는 값)", h9.yaml_load("d: 2026-12-11\nv: 1.10\nn: no\nz: ~\ns: '2026-12-11'\n")
          == yaml.safe_load("d: 2026-12-11\nv: 1.10\nn: no\nz: ~\ns: '2026-12-11'\n"))

# 10 HYO-314 — 기각 취소
print("10. 기각 취소 (HYO-314)")
from radar.export import LocalExporter  # noqa: E402

with tempfile.TemporaryDirectory() as td10:
    c10 = Ctx(radar_py="x", env={}, adr_dir=os.path.join(td10, "docs", "adr"), targets={}, dry_run=True, now="2026-12-11T09:00:00+09:00")
    ex10 = LocalExporter(td10)
    # 초안 기각과 같은 모양 — 닫힌 detect, export closed/reject, 소식 하나
    d10 = h9.new_item(c10, "dr-1", "detect", "CLOSED")
    d10["sources"] = ["hf:a/one"]
    d10["export"] = {"state": "closed", "reason": "reject"}
    d10["scope"] = {"technology": "one"}
    d10["history"].append({"at": "2026-12-01T00:00:00+09:00", "to": "CLOSED", "reason": "reject", "by": "human"})
    h9.save_item(c10, d10)
    h9.reject_sources(c10, "ck-1", ["hf:a/two", "hf:a/three"], via="check", detail={"week": "2026-W48", "rows": [{"id": "hf:a/two", "model": "two"}, {"id": "hf:a/three", "model": "three"}]}, exporter=ex10)
    d10b = h9.new_item(c10, "ap-1", "detect", "DONE")  # 승인한 초안
    d10b["sources"] = ["hf:a/ok"]
    d10b["export"] = {"state": "exported"}
    h9.save_item(c10, d10b)
    check("10 기각한 소식이 기억에 있다", set(h9.rejected_sources(c10)) == {"hf:a/one", "hf:a/two", "hf:a/three"})
    check("10 목록: 기각 항목 둘 (승인한 것은 없다) · via", {r["id"]: r["via"] for r in h9.rejected_items(c10)} == {"dr-1": "draft", "ck-1": "check"})
    check("10 목록 제목: check는 모델 이름 · draft는 기술", {r["id"]: r["title"] for r in h9.rejected_items(c10)} == {"dr-1": "one", "ck-1": "two, three"})
    raised = {}
    for name, args in (("승인 항목", ("ap-1", "사유")), ("없는 항목", ("nope-1", "사유")), ("사유 없음", ("dr-1", "  "))):
        try:
            h9.withdraw_reject(c10, *args, exporter=ex10)
            raised[name] = False
        except h9.HitlError:
            raised[name] = True
    check("10 승인 항목 · 없는 항목 · 사유 없음은 거부", all(raised.values()), raised)
    r = h9.withdraw_reject(c10, "dr-1", "W48 기각을 시험해 보고 싶다", exporter=ex10)
    it10 = h9.read_item(c10, "dr-1")
    check("10 취소: 결과 · lifecycle CLOSED 그대로 · export.reason = reject_withdrawn", r["outcome"] == "reject_withdrawn" and it10["lifecycle"] == "CLOSED"
          and it10["export"] == {"state": "closed", "reason": "reject_withdrawn"}, (r, it10["export"]))
    check("10 취소: 원래 기각 사건이 history에 남고 취소 사건(사유 · 누가 · 소식)이 덧붙는다",
          [h["reason"] for h in it10["history"]] == ["reject", "reject_withdrawn"] and it10["history"][1]["why"] == "W48 기각을 시험해 보고 싶다"
          and it10["history"][1]["by"] == "human" and it10["history"][1]["sources"] == ["hf:a/one"], it10["history"])
    check("10 취소한 소식은 기억에서 빠진다", "hf:a/one" not in h9.rejected_sources(c10) and "hf:a/two" in h9.rejected_sources(c10))
    try:
        h9.withdraw_reject(c10, "dr-1", "또", exporter=ex10)
        twice = False
    except h9.HitlError:
        twice = True
    check("10 두 번째 취소는 거부", twice)
    # 소식 하나만 — 「나머지 전부 기각」 기록에서 하나를 되살린다
    h9.withdraw_reject(c10, "ck-1", "하나만", exporter=ex10, sources=["hf:a/three"])
    ck = h9.read_item(c10, "ck-1")
    check("10 일부 취소: 그 소식만 빠지고 나머지 기각은 남는다 · reason은 reject 그대로", set(h9.rejected_sources(c10)) == {"hf:a/two"}
          and ck["export"]["reason"] == "reject" and ck["withdrawn_sources"] == ["hf:a/three"])
    try:
        h9.withdraw_reject(c10, "ck-1", "또", exporter=ex10, sources=["hf:a/three"])
        again = False
    except h9.HitlError:
        again = True
    try:
        h9.withdraw_reject(c10, "ck-1", "남의", exporter=ex10, sources=["hf:a/zzz"])
        alien = False
    except h9.HitlError:
        alien = True
    check("10 이미 취소한 소식 · 항목에 없는 소식은 거부", again and alien)
    h9.withdraw_reject(c10, "ck-1", "마저", exporter=ex10)
    check("10 남은 소식까지 취소하면 reject_withdrawn · 기억 비었다", h9.read_item(c10, "ck-1")["export"]["reason"] == "reject_withdrawn" and not h9.rejected_sources(c10))

print(f"\n{'FAILED ' + str(len(fails)) if fails else 'all passed'}")
sys.exit(1 if fails else 0)
