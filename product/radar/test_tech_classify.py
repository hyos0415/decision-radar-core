"""기술 분류 제안 (HYO-286) 단위 테스트 — 모델 답 → 제안(코드 검사) · 분류 파일에 줄 단위로 반영 · 반영 뒤 검사.

  python product/radar/test_tech_classify.py      # 표준 라이브러리 + PyYAML + pydantic. 네트워크 · 모델 없음

내보내기 커밋에 같이 들어가는 것은 test_export.py(e_tech_*)가 본다.
"""
import os
import shutil
import sys
import tempfile
import traceback

sys.path[0] = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # product/
from radar import tech_classify as tc  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RADAR_PY = os.path.join(REPO, ".claude", "skills", "jhs-decisions", "scripts", "radar.py")
radar = tc.radar_module(RADAR_PY)

CTX = "\n".join(f"  {k}: {v!r}".replace("'", '"') if not isinstance(v, dict) else
                f"  {k}: {{\"@id\": \"{v['@id']}\", \"@type\": \"@id\"}}" for k, v in radar.TECH_CONTEXT.items())
FILE = f'''# 머리 주석 — 그대로 남아야 한다
"@context":
{CTX}

"@graph":

  # ── 블록 모양 ──

  - "@id": "tech:openai-agents"
    "@type": "Technology"
    label: "OpenAI Agents SDK"
    alt: ["openai-agents"]
    note: "ADR 0006"

  - "@id": "tech:gemini-4"
    "@type": "Technology"
    label: "Gemini 4"
    note: "계열"

  # ── 흐름 모양 ──

  - {{"@id": "tech:kure-v2", "@type": "Technology", label: "KURE-v2", slots: ["slot:retrieval-dense"], note: "ADR 0048"}}
  - {{"@id": "tech:uv", "@type": "Technology", label: "uv", note: "ADR 0054"}}
'''
SLOTS = "slots:\n  - {id: retrieval-dense}\n  - {id: gate-classifier}\n"


def world():
    d = tempfile.mkdtemp(prefix="techcls-")
    p = os.path.join(d, tc.TECH_FILE)
    open(p, "w", encoding="utf-8").write(FILE)
    open(os.path.join(d, tc.SLOT_FILE), "w", encoding="utf-8").write(SLOTS)
    return d, p


def tech_of(p):
    radar._TECH.pop(p, None)
    return radar.load_technologies(p)


def drafts(*names):
    return [{"adr": f"D{i}", "technology": n} for i, n in enumerate(names, 1)]


def j(adr, same=None, broader=(), part_of=(), slots=(), reason="r"):
    return {"adr": adr, "same_as": same, "broader": list(broader), "part_of": list(part_of), "slots": list(slots), "reason": reason}


TESTS = []


def test(f):
    TESTS.append(f)
    return f


@test
def fixture_is_valid():
    d, p = world()
    t = tech_of(p)
    assert not t["errors"], t["errors"]


@test
def proposals_checked_by_code():
    d, p = world()
    t = tech_of(p)
    graph, slots = tc.load_inputs(p)
    ds = drafts("openai-agents-python", "Qwen3-Embedding-0.6B", "Qwen3-Embedding-8B", "uv", "Gemini 4 Argon", "Foo")
    out = tc.proposals(radar, t, graph, slots, ds, [
        j("D1", same="tech:openai-agents"),                                  # 모델이 같은 기술이라 함 → alias
        j("D2", slots=["retrieval-dense"]),                                  # 새 기술 · 자리
        j("D3", broader=["new:D2"], slots=["slot:retrieval-dense"]),         # 앞선 초안을 broader로
        j("D4"),                                                             # 이름이 이미 분류에 있다 → 모델이 new라 해도 같은 기술
        j("D5", same="tech:gemini-5", broader=["tech:gemini-4"], slots=["gate-classifer"]),  # 없는 대상 · 없는 자리 → 버리고 새 기술
    ])                                                                       # D6: 판정 없음 → 새 기술
    assert out["D1"] == {**out["D1"], "relation": "same", "id": "tech:openai-agents", "alt": ["openai-agents-python"], "run_target": False}
    assert out["D2"]["relation"] == "new" and out["D2"]["id"] == "tech:qwen3-embedding-0-6b" and out["D2"]["slots"] == ["slot:retrieval-dense"]
    assert out["D3"]["broader"] == ["tech:qwen3-embedding-0-6b"]
    assert out["D4"]["relation"] == "same" and out["D4"]["id"] == "tech:uv" and out["D4"]["alt"] == []
    assert out["D5"]["relation"] == "new" and out["D5"]["broader"] == ["tech:gemini-4"] and out["D5"]["slots"] == []
    assert set(out["D5"]["dropped"]) == {"tech:gemini-5", "slot:gate-classifer"}, out["D5"]["dropped"]
    assert out["D6"]["relation"] == "new" and out["D6"]["reason"] == "판정 없음"


@test
def same_name_twice_in_one_run():
    d, p = world()
    t = tech_of(p)
    graph, slots = tc.load_inputs(p)
    out = tc.proposals(radar, t, graph, slots, drafts("Foo Bar", "foo-bar"), [j("D1"), j("D2")])
    assert out["D2"]["relation"] == "same" and out["D2"]["id"] == out["D1"]["id"] and out["D2"]["run_target"] and out["D2"]["alt"] == []


@test
def apply_new_entry_appends_quoted_flow_line():
    d, p = world()
    prop = {"relation": "new", "id": "tech:no", "label": "no", "broader": ["tech:gemini-4"], "partOf": [], "slots": ["slot:gate-classifier"]}
    r = tc.apply_file(RADAR_PY, p, prop, "0080", "2026-12-08")
    text = open(p, encoding="utf-8").read()
    assert r == {"state": "applied"}, r
    assert text.startswith("# 머리 주석") and text.endswith('note: "ADR 0080 — detect 제안 2026-12-08 (HYO-286)"}\n')
    assert 'label: "no"' in text                                             # 따옴표 — YAML 1.1의 no가 False가 되지 않게
    t = tech_of(p)
    assert not t["errors"] and t["names"]["no"] == "tech:no" and t["up"]["tech:no"] == ["tech:gemini-4"]
    assert tc.apply_file(RADAR_PY, p, prop, "0080", "2026-12-08") == {"state": "unchanged"}   # 다시 돌아도 한 번만


@test
def apply_alias_block_and_flow():
    d, p = world()
    a = {"relation": "same", "id": "tech:openai-agents", "label": "openai-agents-python", "alt": ["openai-agents-python"], "slots": ["slot:gate-classifier"]}
    assert tc.apply_file(RADAR_PY, p, a, "0081", "x") == {"state": "applied"}
    b = {"relation": "same", "id": "tech:kure-v2", "label": "nlpai-lab/KURE-v2", "alt": ["nlpai-lab/KURE-v2"], "slots": ["slot:retrieval-dense"]}
    assert tc.apply_file(RADAR_PY, p, b, "0082", "x") == {"state": "applied"}
    c = {"relation": "same", "id": "tech:gemini-4", "label": "Gemini-4", "alt": ["Gemini4"], "slots": []}   # 블록에 alt 줄이 없다 → label 뒤에 넣는다
    assert tc.apply_file(RADAR_PY, p, c, "0083", "x") == {"state": "applied"}
    text = open(p, encoding="utf-8").read()
    assert '    alt: ["openai-agents", "openai-agents-python"]\n    slots: ["slot:gate-classifier"]\n    note: "ADR 0006"' in text, text
    assert '- {"@id": "tech:kure-v2", "@type": "Technology", label: "KURE-v2", alt: ["nlpai-lab/KURE-v2"], slots: ["slot:retrieval-dense"], note: "ADR 0048"}' in text
    assert '    label: "Gemini 4"\n    alt: ["Gemini4"]\n    note: "계열"' in text
    assert "# ── 흐름 모양 ──" in text                                       # 주석 · 모양이 남는다
    t = tech_of(p)
    assert not t["errors"] and t["names"]["openai-agents-python"] == "tech:openai-agents" and t["names"]["gemini4"] == "tech:gemini-4"
    assert tc.apply_file(RADAR_PY, p, a, "0081", "x") == {"state": "unchanged"}


@test
def apply_failure_leaves_file():
    d, p = world()
    before = open(p, encoding="utf-8").read()
    clash = {"relation": "same", "id": "tech:uv", "label": "KURE v2", "alt": ["KURE v2"], "slots": []}   # 다른 기술(KURE-v2)의 이름과 겹친다
    r = tc.apply_file(RADAR_PY, p, clash, "0084", "x")
    assert r["state"] == "failed" and "겹친다" in r["reason"], r
    missing = {"relation": "same", "id": "tech:nope", "label": "x", "alt": ["x"], "slots": [], "run_target": False}
    assert tc.apply_file(RADAR_PY, p, missing, "0085", "x")["state"] == "failed"
    assert open(p, encoding="utf-8").read() == before
    assert not [f for f in os.listdir(d) if f.endswith(".check")]           # 검사용 사본을 남기지 않는다


@test
def run_target_missing_becomes_new_and_drops_missing_broader():
    """같은 실행의 다른 초안을 가리킨 제안 — 그 초안이 거부됐거나 아직이면 대상이 파일에 없다."""
    d, p = world()
    s = {"relation": "same", "id": "tech:qwen3-reranker-4b", "label": "Qwen3-Reranker-4B-GGUF", "alt": ["Qwen3-Reranker-4B-GGUF"],
         "slots": [], "run_target": True}
    assert tc.apply_file(RADAR_PY, p, s, "0086", "x") == {"state": "applied"}
    n = {"relation": "new", "id": "tech:qwen3-embedding-8b", "label": "Qwen3-Embedding-8B", "broader": ["tech:qwen3-embedding-0-6b"], "partOf": [], "slots": []}
    assert tc.apply_file(RADAR_PY, p, n, "0087", "x") == {"state": "applied"}
    t = tech_of(p)
    assert t["names"]["qwen3-reranker-4b-gguf"] == "tech:qwen3-reranker-4b" and t["up"]["tech:qwen3-embedding-8b"] == []


@test
def note_line_reads():
    s = tc.note_line({"relation": "same", "id": "tech:openai-agents", "slots": [], "reason": "근거 URL이 같다."})
    n = tc.note_line({"relation": "new", "id": "tech:x", "broader": ["tech:gemini-4"], "partOf": [], "slots": ["slot:gate-classifier"], "reason": "r"})
    assert "기존 기술 tech:openai-agents와 같은 기술" in s and "radar-technologies.yaml" in s
    assert "새 기술 tech:x · broader tech:gemini-4 · 자리 gate-classifier" in n


@test
def tech_path_env_and_default():
    d, p = world()
    adr = os.path.join(d, "docs", "adr")
    os.makedirs(adr)
    assert tc.tech_path(adr, {}) == os.path.normpath(p)
    assert tc.tech_path(adr, {"RADAR_TECHNOLOGIES": ""}) is None
    shutil.rmtree(d)
    assert tc.tech_path(adr, {}) is None


@test
def model_names_from_hf_repo_and_split():
    """HYO-287 — 거르기가 계열 이름으로 줄인 것(W49 실측)을 코드가 근거의 HF 모델 repo 이름으로 되돌리고, 서로 다른 모델은 나눈다.
    GGUF 변환판(base_relation quantized)은 원본 모델에 묶고, 파인튜닝판은 다른 모델로 둔다. 의존성 릴리스 · HF 아닌 후보는 그대로"""
    from radar import detect_ops
    hf = "https://huggingface.co/"
    feed = [{"url": hf + "google/embeddinggemma-2", "model": {"repo": "google/embeddinggemma-2"}},
            {"url": hf + "unsloth/embeddinggemma-2-GGUF", "model": {"repo": "unsloth/embeddinggemma-2-GGUF", "base_model": "google/embeddinggemma-2",
                                                                    "base_relation": "quantized"}},
            {"url": hf + "FrontiersMind/EmbeddingNandi-150M"}, {"url": hf + "FrontiersMind/EmbeddingNandi-450M"},
            {"url": hf + "harness-hub/Inkling-2-Mini-pi-adapted", "model": {"base_model": "thinkingmachines/Inkling-2-Mini", "base_relation": "adapter"}}]
    aff = [{"repo": "decision-radar", "component": "arena"}]
    cands = [
        {"technology": "EmbeddingGemma", "dependency": False, "affected": aff, "source_urls": [hf + "google/embeddinggemma-2", hf + "unsloth/embeddinggemma-2-GGUF"]},
        {"technology": "EmbeddingNandi", "dependency": False, "affected": [dict(a) for a in aff], "checked": ["x"],
         "source_urls": [hf + "FrontiersMind/EmbeddingNandi-150M", hf + "FrontiersMind/EmbeddingNandi-450M", "https://blog.example/nandi"]},
        {"technology": "Inkling-2-Mini-pi", "dependency": False, "affected": aff, "source_urls": [hf + "harness-hub/Inkling-2-Mini-pi-adapted"]},
        {"technology": "llama.cpp", "dependency": True, "affected": aff, "source_urls": ["https://github.com/ggml-org/llama.cpp/releases/tag/b1"]},
        {"technology": "Utopia", "dependency": False, "affected": aff, "source_urls": ["https://github.com/deeplethe/utopia"]},
    ]
    changes = detect_ops.fix_model_names(cands, feed)
    got = [(c["technology"], c["source_urls"]) for c in cands]
    assert got == [("embeddinggemma-2", [hf + "google/embeddinggemma-2", hf + "unsloth/embeddinggemma-2-GGUF"]),
                   ("EmbeddingNandi-150M", [hf + "FrontiersMind/EmbeddingNandi-150M", "https://blog.example/nandi"]),
                   ("EmbeddingNandi-450M", [hf + "FrontiersMind/EmbeddingNandi-450M"]),
                   ("Inkling-2-Mini-pi-adapted", [hf + "harness-hub/Inkling-2-Mini-pi-adapted"]),
                   ("llama.cpp", ["https://github.com/ggml-org/llama.cpp/releases/tag/b1"]),
                   ("Utopia", ["https://github.com/deeplethe/utopia"])], got
    assert [c["model"] for c in changes] == ["EmbeddingGemma", "EmbeddingNandi", "Inkling-2-Mini-pi"], changes
    cands[1]["affected"][0]["component"] = "changed"     # 나눈 후보끼리 목록을 같이 쓰지 않는다 — 뒤 단계가 제자리에서 고친다
    assert cands[2]["affected"][0]["component"] == "arena" and cands[2]["checked"] == ["x"]


@test
def ids_and_hidden_repo_names():
    """판 단서와 숨은 이름 (HYO-287) — HF repo 경로가 분류의 hidden 이름으로 들어가 다음에 그 이름으로 와도 찾아진다. GitHub은 단서로만"""
    assert tc.repo_id("https://huggingface.co/Google/EmbeddingGemma-2/tree/main") == "hf:google/embeddinggemma-2"
    assert tc.repo_id("https://github.com/ggml-org/llama.cpp.git") == "gh:ggml-org/llama.cpp"
    assert tc.repo_id("https://huggingface.co/papers/2610.37364") is None
    feed = {"https://huggingface.co/x/y-GGUF": {"model": {"base_model": "x/y", "base_relation": "quantized", "created": "2026-09-14"}}}
    assert tc.ids_for(["https://huggingface.co/x/y-GGUF", "https://blog.example/a"], feed) == [
        {"repo": "hf:x/y-gguf", "base_model": "x/y", "base_relation": "quantized", "created": "2026-09-14"}]
    d, p = world()
    t = tech_of(p)
    graph, slots = tc.load_inputs(p)
    ds = [{"adr": "D1", "technology": "Qwen3-Embedding-0.6B", "ids": [{"repo": "hf:qwen/qwen3-embedding-0.6b"}]},
          {"adr": "D2", "technology": "KURE-v2-GGUF", "ids": [{"repo": "hf:someone/kure-v2-gguf"}, {"repo": "gh:x/y"}]},
          {"adr": "D3", "technology": "uv", "ids": [{"repo": "hf:openai-agents/x"}, {"repo": "hf:uv/uv"}]}]
    t["names"]["openai-agents/x"] = "tech:openai-agents"   # 다른 기술(OpenAI Agents SDK)이 이미 가진 이름 — 이 숨은 이름은 뺀다
    out = tc.proposals(radar, t, graph, slots, ds, [j("D1"), j("D2", same="tech:kure-v2"), j("D3")])
    assert out["D1"]["hidden"] == ["qwen/qwen3-embedding-0.6b"] and out["D2"]["hidden"] == ["someone/kure-v2-gguf"], out
    assert out["D3"]["id"] == "tech:uv" and out["D3"]["hidden"] == ["uv/uv"], out["D3"]
    for k in ("D1", "D2"):
        assert tc.apply_file(RADAR_PY, p, out[k], "0090", "x")["state"] == "applied", k
    t = tech_of(p)
    assert t["names"]["qwen/qwen3-embedding-0-6b"] == "tech:qwen3-embedding-0-6b" and t["names"]["someone/kure-v2-gguf"] == "tech:kure-v2"
    text = open(p, encoding="utf-8").read()
    assert 'hidden: ["qwen/qwen3-embedding-0.6b"]' in text and 'hidden: ["someone/kure-v2-gguf"]' in text


def _draft(idx, technology, url):
    body = {"title": f"{technology}을 검토", "use": "검색 임베딩 후보 평가", "evidence": [{"url": url, "source_type": "release_note"}],
            "context": "맥락", "decision": "아직 정하지 않았다", "research_note": ["재검토 조건 없음: 후보 평가라 사람이 정한다"], "revisit_when": []}
    cand = {"technology": technology, "affected": [{"repo": "medical-mate", "component": "retrieval"}], "source_urls": [url],
            "dependency": None, "checked": []}
    return {"w": {"idx": idx, "candidate": cand, "related": []}, "draft": body}


@test
def detect_classify_then_write():
    """detect 흐름의 classify → write (스텁 모델) — 제안이 별도 파일(tech_proposal)과 초안 Research Note에 남는다. 분류 파일이 없으면 모델을 안 부른다."""
    import asyncio
    import yaml
    from common.core import Ctx
    from radar import detect as detect_mod
    from radar.stub_model import StubChat
    d = tempfile.mkdtemp(prefix="techcls-flow-")
    root = os.path.join(d, "adr")
    shutil.copytree(os.path.join(REPO, "eval", "fixture", "adr-fixture"), root)
    open(os.path.join(root, tc.TECH_FILE), "w", encoding="utf-8").write(FILE)
    open(os.path.join(root, tc.SLOT_FILE), "w", encoding="utf-8").write(SLOTS)
    env = {k: v for k, v in os.environ.items() if k not in ("RADAR_TECHNOLOGIES", "RADAR_EXPORT", "RADAR_DRY_RUN")}
    ctx = Ctx(radar_py=RADAR_PY, env=env, adr_dir=os.path.join(root, "docs", "adr"), targets={}, dry_run=True)
    ctx.now = "2026-12-08T09:00:00+09:00"
    stub = StubChat({"detect": {"classify": {"uv tool": {"same_as": "tech:uv", "slots": ["gate-classifier"]}}}}, "detect")
    flow = detect_mod.detect_flow(ctx, stub)
    state = {"now": ctx.now, "feed": [], "p3": [], "drafts": [_draft(0, "Qwen3-Embedding-0.6B", "https://example.invalid/1"),
                                                             _draft(1, "uv tool", "https://example.invalid/2")]}
    assert asyncio.run(flow.steps["classify"](state)) == {}
    t1, t2 = state["drafts"][0]["tech"], state["drafts"][1]["tech"]
    assert t1["relation"] == "new" and t1["id"] == "tech:qwen3-embedding-0-6b", t1
    assert t2["relation"] == "same" and t2["id"] == "tech:uv" and t2["alt"] == ["uv tool"] and t2["slots"] == ["slot:gate-classifier"], t2
    out = flow.steps["write"](state)
    for w in out["written"]:
        assert not w["validate_errors"], w["validate_errors"]
        assert "기술 분류 제안(HYO-286)" in open(w["path"], encoding="utf-8").read()
        item = yaml.safe_load(open(os.path.join(root, ".radar", "items", f"{w['item']}.yaml"), encoding="utf-8"))
        assert item["tech_proposal"]["id"] == w["tech"]["id"]
    os.remove(os.path.join(root, tc.TECH_FILE))  # 분류 파일이 없으면 모델을 부르지 않는다 — 조용히 넘어가지 않고 보고에 남긴다 (HYO-288)
    calls = stub.n
    s2 = {"now": ctx.now, "feed": [], "p3": [], "drafts": [_draft(0, "Foo", "https://example.invalid/3")]}
    out = asyncio.run(flow.steps["classify"](s2))
    assert out == {"classify_skipped": {"reason": "no_file", "path": os.path.join(root, tc.TECH_FILE)}}, out
    assert "tech" not in s2["drafts"][0] and stub.n == calls
    s2.update(out, kept=[], skipped=[], dropped=[], excluded=[], written=[])
    rep = flow.steps["report"](s2)["report"]
    assert rep["classify_skipped"]["path"] == os.path.join(root, tc.TECH_FILE)
    from radar import detect_ops
    assert "기술 분류 제안 건너뜀" in detect_ops.classify_skipped_line(rep)
    assert detect_ops.classify_skipped_line({"flow": "detect"}) is None
    s3 = {"now": ctx.now, "feed": [], "p3": [], "drafts": [_draft(0, "Foo", "https://example.invalid/3")]}
    assert asyncio.run(detect_mod.detect_flow(Ctx(radar_py=RADAR_PY, env={**env, "RADAR_TECHNOLOGIES": ""}, adr_dir=ctx.adr_dir, targets={}, dry_run=True),
                                              stub).steps["classify"](s3)) == {}  # 일부러 끈 것은 남기지 않는다
    assert asyncio.run(flow.steps["classify"]({"now": ctx.now, "feed": [], "p3": [], "drafts": []})) == {}  # 초안이 없으면 건너뜀도 아니다


@test
def copy_adr_takes_tech_files():
    """ADR repo 사본(run_detect · 데모 · 그림자)에도 분류 파일이 간다 — 없으면 사본의 detect classify가 건너뛰었다 (HYO-288)"""
    from radar import adr_copy
    assert adr_copy.TECH_FILES == (tc.TECH_FILE, tc.SLOT_FILE)
    d = tempfile.mkdtemp(prefix="techcls-copy-")
    src = os.path.join(d, "src")
    shutil.copytree(os.path.join(REPO, "eval", "fixture", "adr-fixture"), src)
    open(os.path.join(src, tc.TECH_FILE), "w", encoding="utf-8").write(FILE)
    open(os.path.join(src, tc.SLOT_FILE), "w", encoding="utf-8").write(SLOTS)
    adr_dir, _ = adr_copy.copy_adr(src, os.path.join(d, "copy"))
    assert tc.tech_path(adr_dir, {}) == os.path.join(d, "copy", tc.TECH_FILE)
    assert open(os.path.join(d, "copy", tc.SLOT_FILE), encoding="utf-8").read() == SLOTS
    os.remove(os.path.join(src, tc.TECH_FILE))  # 원본에 없으면 사본에도 없다 — 복사가 실패하지 않는다
    os.remove(os.path.join(src, tc.SLOT_FILE))
    adr_dir, _ = adr_copy.copy_adr(src, os.path.join(d, "copy2"))
    assert tc.tech_path(adr_dir, {}) is None and tc.tech_skipped(adr_dir, {})["reason"] == "no_file"
    shutil.rmtree(d)


def main():
    failed = 0
    for f in TESTS:
        try:
            f()
            print(f"PASS {f.__name__}")
        except Exception:  # noqa: BLE001
            failed += 1
            print(f"FAIL {f.__name__}\n{traceback.format_exc()}")
    print(f"\n{len(TESTS) - failed}/{len(TESTS)} 통과")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
