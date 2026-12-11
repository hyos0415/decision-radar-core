"""사실 저장소(registry/facts.py, HYO-306) 테스트 — 스키마 · SHACL · 코드 검사.

  python registry/tests/test_facts.py      # rdflib · pySHACL 필요 (registry/requirements.txt)

규율 3: 통과는 증거가 아니다 — 좋은 표본이 통과하는 것과 일부러 망가뜨린 것이 걸리는 것을 같이 본다. 두 층(SHACL · 코드)이 서로의 안전망이 되지 않게
**SHACL만으로 걸려야 할 것은 SHACL 단독으로**, **코드만으로 걸려야 할 것은 코드 단독으로**(그때 SHACL은 통과) 확인한다 — 한쪽이 무력해져도 다른 쪽이 가리는 것을 막는다.
"""
import copy
import datetime as dt
import json
import os
import sys
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

import yaml  # noqa: E402

from registry import build, facts  # noqa: E402

SRC = REPO / "registry"
FABLE = "https://support.anthropic.com/en/articles/fable-5-2-plans"
NEMO = "https://huggingface.co/nvidia/nemotron-3-5-rerank-1b-bf16/raw/main/README.md"
SAMPLE = '''
  - "@id": "fact:claude-fable-5-2-1"
    "@type": "Fact"
    about: "Claude Fable 5.2"
    technology: "tech:claude-fable-5-2"
    claim: "Claude Fable 5.2는 Claude Pro 요금제에 포함되지 않는다."
    source: "%s"
    quote: "It is not included in the Claude Pro plan."
    checked: "2026-12-11"
    validUntil: "2027-02-09"
    foundBy: "ops-lookup 2026-W50"
    lookup: "Fable 5.2는 Pro 구독으로 쓸 수 있나?"

  - "@id": "fact:nemotron-3-5-rerank-1b-bf16-1"
    "@type": "Fact"
    about: "nemotron-3-5-rerank-1b-bf16"
    claim: "모델 카드는 bf16 예제가 CUDA GPU를 요구한다고 적는다."
    source: "%s"
    quote: "The bfloat16 transformers example requires a CUDA GPU"
    checked: "2026-12-11"
    validUntil: "2027-05-09"
''' % (FABLE, NEMO)
TECH = [{"@id": "tech:claude-fable-5-2", "@type": "Technology", "label": "Claude Fable 5.2", "alt": ["fable-5.2"]},
        {"@id": "tech:gemini-4", "@type": "Technology", "label": "Gemini 4"}]


def _radar():
    import importlib.util
    spec = importlib.util.spec_from_file_location("radar_for_facts", REPO / ".claude/skills/jhs-decisions/scripts/radar.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def tech_doc():
    return {"@context": _radar().TECH_CONTEXT, "@graph": copy.deepcopy(TECH)}


def doc(extra=""):
    """머리 + 표본(+덧붙일 개체) → dict. facts.new_file_text()가 만든 모양 그대로 읽는다."""
    return yaml.safe_load(facts.new_file_text() + SAMPLE + extra)


def first(d, i=0):
    return d["@graph"][i]


def shacl_fails(d, needle, tech=True):
    ok, report = facts.shacl(d, tech_doc() if tech else None)
    assert not ok, f"SHACL이 잡지 못했다: {needle}"
    assert needle in report, f"SHACL이 다른 이유로 실패했다 — 기대 {needle!r}\n{report}"


def code_fails(d, needle):
    """코드 검사가 잡아야 하고, 그때 SHACL은 통과해야 한다 — SHACL이 가려 준 것이 아니라 코드가 잡았다는 증거."""
    errs = facts.code_errors(d)
    assert any(needle in e for e in errs), f"코드 검사가 잡지 못했다: {needle} — {errs}"
    ok, report = facts.shacl(d, tech_doc())
    assert ok, f"이 변이는 SHACL 몫이 아니다(코드만 걸려야 한다)\n{report}"
    assert facts.check_doc(d, tech_doc())[0] is False


# ── 표본 · 형식 ──

def test_sample_passes_both_layers():
    d = doc()
    assert facts.code_errors(d) == [], facts.code_errors(d)
    ok, report = facts.shacl(d, tech_doc())
    assert ok, report
    assert facts.check_doc(d, tech_doc()) == (True, "")
    assert len(d["@graph"]) == 2


def test_sample_reads_as_rdf_with_typed_dates_and_iris():
    from rdflib import Literal, URIRef
    from rdflib.namespace import XSD
    d = doc()
    g = facts.graph(d, tech_doc())
    R = build.NS
    f = URIRef(build.BASE + "/fact/claude-fable-5-2-1")
    assert g.value(f, URIRef(R + "checked")) == Literal("2026-12-11", datatype=XSD.date)
    assert g.value(f, URIRef(R + "source")) == URIRef(FABLE)                 # "@type": "@id" — 글자가 아니라 IRI
    assert g.value(f, URIRef(R + "technology")) == URIRef(build.BASE + "/tech/claude-fable-5-2")


def test_context_is_the_constant_and_matches_the_ontology():
    """새 파일의 @context가 상수와 같고, 상수의 용어가 모두 ontology.ttl의 속성 · 클래스로 이어진다 (한쪽만 고치면 걸린다)."""
    d = yaml.safe_load(facts.new_file_text() + SAMPLE)
    assert d["@context"] == facts.FACT_CONTEXT
    ont = (SRC / "ontology.ttl").read_text(encoding="utf-8")
    for term, v in facts.FACT_CONTEXT.items():
        target = v["@id"] if isinstance(v, dict) else v
        if not target.startswith("radar:"):
            continue
        name = target.split(":", 1)[1]
        assert f"radar:{name} a owl:" in ont, f"{term} → {target}이 ontology.ttl에 없다"
    assert facts.FACT_CONTEXT["checked"]["@type"] == "xsd:date" and facts.FACT_CONTEXT["validUntil"]["@type"] == "xsd:date"
    assert facts.FACT_CONTEXT["source"]["@type"] == "@id" and facts.FACT_CONTEXT["technology"]["@type"] == "@id"     # 빠지면 IRI가 글자가 된다
    assert facts.FACT_CONTEXT["tech"].endswith("/tech/") and facts.FACT_CONTEXT["tech"] == _radar().TECH_CONTEXT["tech"]   # 기술 분류의 접두와 같다
    sh = (SRC / "shapes.ttl").read_text(encoding="utf-8")
    assert "radar:FactShape" in sh and "sh:targetClass radar:Fact" in sh


def test_header_comment_and_empty_graph_text():
    t = facts.new_file_text()
    assert t.startswith("# 찾은 사실") and "쓰는 규칙" in t and "registry.facts" in t and t.endswith('"@graph":\n')
    d = yaml.safe_load(t)
    assert d["@graph"] is None and d["@context"] == facts.FACT_CONTEXT      # 개체가 없는 새 파일 — 뒤에 줄 단위로 붙는다


# ── SHACL 몫 — 코드 검사 없이 SHACL만으로 걸린다 ──

def test_shacl_required_fields_each_caught():
    for k in facts.REQUIRED:
        d = doc()
        del first(d)[k]
        ok, report = facts.shacl(d, tech_doc())
        assert not ok and "정확히 하나" in report, (k, report)


def test_shacl_date_format_caught():
    for bad in ("내년쯤", "2026-13-45", "20261211"):
        d = doc()
        first(d)["validUntil"] = bad
        shacl_fails(d, "validUntil")
        d = doc()
        first(d)["checked"] = bad
        shacl_fails(d, "checked")


def test_shacl_checked_must_precede_valid_until():
    d = doc()
    first(d)["validUntil"] = first(d)["checked"]                              # 같은 날
    shacl_fails(d, "checked")
    d = doc()
    first(d)["validUntil"] = "2026-12-01"                                     # 과거
    shacl_fails(d, "checked")
    d = doc()
    first(d)["validUntil"] = "2026-12-12"                                     # 하루 뒤는 통과 — 위 실패가 우연이 아니다
    assert facts.shacl(d, tech_doc())[0]


def test_shacl_http_and_non_url_source_caught():
    d = doc()
    first(d)["source"] = FABLE.replace("https", "http")
    shacl_fails(d, "source")
    d = doc()
    first(d)["source"] = "ftp://github.com/a"
    shacl_fails(d, "source")


def test_shacl_short_quote_caught():
    d = doc()
    first(d)["quote"] = "CUDA GPU임"                                          # 6글자
    shacl_fails(d, "quote")
    d = doc()
    first(d)["quote"] = "a" * 11
    shacl_fails(d, "quote")
    d = doc()
    first(d)["quote"] = "a" * 12                                              # 경계는 통과
    assert facts.shacl(d, tech_doc())[0]


def test_shacl_unknown_or_missing_technology_caught():
    d = doc()
    first(d)["technology"] = "tech:no-such-thing"
    shacl_fails(d, "등록된 기술")
    shacl_fails(doc(), "등록된 기술", tech=False)                              # 기술 파일이 없으면 technology가 걸린다
    d = doc()
    del first(d)["technology"]
    assert facts.shacl(d, None)[0]                                            # technology는 선택 — 없으면 기술 파일이 없어도 통과


def test_shacl_two_values_and_blank_edges_caught():
    d = doc()
    first(d)["claim"] = " 앞에 공백이 있다"
    shacl_fails(d, "claim")
    d = doc()
    first(d)["claim"] = "첫 줄\n둘째 줄"                                       # 한 줄이어야 한다
    shacl_fails(d, "claim")
    d = doc()
    first(d)["about"] = ["둘", "셋"]                                          # 값이 둘
    shacl_fails(d, "about")


def test_shacl_context_without_iri_coercion_would_slip():
    """@context에서 source의 "@type": "@id"를 빼면 값이 IRI가 아니라 글자가 된다 — sh:nodeKind sh:IRI가 SHACL에서 잡는다 (코드의 @context 검사와 별개)."""
    d = doc()
    d["@context"] = dict(d["@context"], source="radar:source")
    ok, report = facts.shacl(d, tech_doc())
    assert not ok and "source" in report, report


# ── 코드 몫 — SHACL은 통과하는데 코드가 잡는다 ──

def test_code_source_host_outside_allow_list():
    for bad in ("https://evil.example.com/a", "https://gist.github.com/a", "https://github.com.evil.com/a", "https://x.huggingface.co/a"):
        d = doc()
        first(d)["source"] = bad
        code_fails(d, "허용 도메인")
    d = doc()
    first(d)["source"] = FABLE.replace("https://", "https://u:p@")
    code_fails(d, "userinfo")
    d = doc()
    first(d)["source"] = FABLE.replace(".com/", ".com:8443/")
    code_fails(d, "443")
    ok = doc()
    first(ok)["source"] = "https://GitHub.com/a/b"                            # host 대소문자는 같은 곳
    assert facts.code_errors(ok) == []


def test_code_valid_until_over_180_days():
    d = doc()
    first(d)["checked"], first(d)["validUntil"] = "2026-12-11", "2027-06-09"       # 180일 — 통과
    assert facts.code_errors(d) == [] and facts.shacl(d, tech_doc())[0]
    first(d)["validUntil"] = "2027-06-10"                                          # 181일
    code_fails(d, "180일을 넘는다")


def test_code_duplicate_id():
    d = doc()
    d["@graph"].append(copy.deepcopy(first(d)))                                    # 같은 값 그대로 — RDF로는 한 노드로 합쳐져 SHACL이 못 본다
    code_fails(d, "@id가 겹친다")


def test_code_context_changed():
    for mut in (lambda c: c.pop("checked"), lambda c: c.update(about="radar:title"), lambda c: c.update(source="radar:source"),
                lambda c: c.update(extra="radar:extra")):
        d = doc()
        mut(d["@context"])
        assert any("@context" in e for e in facts.code_errors(d)), d["@context"]
    assert not any("@context" in e for e in facts.code_errors(doc()))


def test_code_unquoted_date_and_other_yaml11_traps():
    """따옴표 없는 2026-12-11은 PyYAML이 날짜 개체로 읽는다 — 글자가 아니다. 코드가 잡는다 (SHACL은 글로 바뀐 값을 보아 통과할 수 있다)."""
    d = yaml.safe_load((facts.new_file_text() + SAMPLE).replace('checked: "2026-12-11"', "checked: 2026-12-11", 1))
    assert isinstance(first(d)["checked"], dt.date)
    assert any("글자가 아니다" in e and "따옴표" in e for e in facts.code_errors(d))
    assert facts.check_doc(d, tech_doc())[0] is False
    d = yaml.safe_load((facts.new_file_text() + SAMPLE).replace('about: "Claude Fable 5.2"', "about: no", 1))
    assert first(d)["about"] is False
    assert any("글자가 아니다" in e for e in facts.code_errors(d))


def test_code_date_with_time_part():
    """rdflib은 xsd:date에 시각이 붙은 글도 받아들인다(SHACL이 못 잡는다) — 코드가 YYYY-MM-DD 모양을 따로 본다."""
    d = doc()
    first(d)["checked"] = "2026-12-11T10:00:00"
    code_fails(d, "YYYY-MM-DD")


def test_code_id_shape_unknown_key_and_type():
    d = doc()
    first(d)["@id"] = "fact:Fable 5.2"
    assert any("@id는" in e for e in facts.code_errors(d))
    d = doc()
    first(d)["@id"] = "fact:claude-fable"                                          # 번호 없음
    assert any("@id는" in e for e in facts.code_errors(d))
    d = doc()
    first(d)["confidence"] = "높음"                                                # JSON-LD는 정의 없는 키를 조용히 버린다 — 코드가 잡는다
    assert any("모르는 키" in e for e in facts.code_errors(d))
    d = doc()
    first(d)["@type"] = "Technology"
    assert any("\"Fact\"" in e for e in facts.code_errors(d))
    assert facts.code_errors({"@context": facts.FACT_CONTEXT, "@graph": "목록 아님"})


# ── 이름 · 날짜 · 기술 연결 ──

def test_slug_and_next_id():
    assert facts.slug("Claude Fable 5.2") == "claude-fable-5-2" and facts.slug("nemotron-3-5-rerank-1b-bf16") == "nemotron-3-5-rerank-1b-bf16"
    assert facts.slug("  GPT-6 Luna (Pro) ") == "gpt-6-luna-pro" and facts.slug("한글 모델 1") == "한글-모델-1" and facts.slug("!!!") == "fact"
    ids = ["fact:claude-fable-5-2-1", "fact:claude-fable-5-2-3", "fact:other-9"]
    assert facts.next_id("Claude Fable 5.2", ids) == "fact:claude-fable-5-2-4" and facts.next_id("New Thing", ids) == "fact:new-thing-1"
    assert facts.ID_RE.match(facts.next_id("한글 모델", [])) and facts.ID_RE.match(facts.next_id("!!!", []))


def test_split_by_date_boundaries():
    d = doc()
    first(d, 0)["validUntil"], first(d, 1)["validUntil"] = "2026-12-20", "2026-12-19"
    v, x = facts.split_by_date(d, dt.date(2026, 12, 19))
    assert [e["@id"] for e in v] == ["fact:claude-fable-5-2-1", "fact:nemotron-3-5-rerank-1b-bf16-1"] and x == []     # 당일은 아직 유효
    v, x = facts.split_by_date(d, dt.date(2026, 12, 20))
    assert [e["@id"] for e in v] == ["fact:claude-fable-5-2-1"] and [e["@id"] for e in x] == ["fact:nemotron-3-5-rerank-1b-bf16-1"]
    v, x = facts.split_by_date(d, "2027-01-01")
    assert v == [] and len(x) == 2
    first(d)["validUntil"] = "내년쯤"                                              # 읽을 수 없는 날짜는 근거로 쓰지 않는 쪽(만료)
    assert [e["@id"] for e in facts.split_by_date(d, dt.date(2026, 12, 1))[1]] == ["fact:claude-fable-5-2-1"]


def test_tech_for_uses_registry_normalisation():
    t = tech_doc()
    assert facts.tech_for("Claude Fable 5.2", t) == "tech:claude-fable-5-2"
    assert facts.tech_for("claude_fable-5.2", t) == "tech:claude-fable-5-2"        # radar.py와 같은 정규화: [-_.\s]+ → -
    assert facts.tech_for("fable-5.2", t) == "tech:claude-fable-5-2"               # 별칭
    assert facts.tech_for("Nemotron rerank", t) is None and facts.tech_for("x", None) is None
    t["@graph"].append({"@id": "tech:dup", "@type": "Technology", "label": "gemini 4"})   # 같은 정규화 이름이 서로 다른 기술이면 붙이지 않는다
    assert facts.tech_for("Gemini 4", t) is None
    radar = _radar()
    assert facts.normalize("Claude Fable 5.2") == radar.norm_tech("Claude Fable 5.2") == facts.normalize("claude-fable-5-2")


def test_allow_hosts_come_from_the_lookup_policy():
    pol = yaml.safe_load((REPO / "roles/ops-lookup.yaml").read_text(encoding="utf-8"))
    assert set(facts.allow_hosts()) == set(pol["web"]["allow_domains"]) and "huggingface.co" in facts.allow_hosts()
    assert facts.source_problem(FABLE) is None and facts.source_problem(FABLE, ("example.org",))


# ── 파일 · CLI ──

def test_check_file_and_cli(tmp=None):
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "radar-facts.yaml"
        p.write_text(facts.new_file_text() + SAMPLE, encoding="utf-8")
        ok, rep = facts.check_file(p)
        assert not ok and "등록된 기술" in rep                                      # 같은 폴더에 기술 파일이 없다 → technology가 걸린다
        (Path(td) / "radar-technologies.yaml").write_text(json.dumps(tech_doc(), ensure_ascii=False), encoding="utf-8")
        assert facts.check_file(p) == (True, "")
        import contextlib
        import io
        with contextlib.redirect_stdout(io.StringIO()) as buf:
            assert facts.main([str(p)]) == 0
            p.write_text(facts.new_file_text() + SAMPLE.replace("https://", "http://", 1), encoding="utf-8")
            assert facts.main([str(p)]) == 1
        assert "통과" in buf.getvalue() and "source" in buf.getvalue()
        p.write_text("이건: [yaml 아니다", encoding="utf-8")
        assert facts.check_file(p)[0] is False
        assert facts.check_file(Path(td) / "없다.yaml")[0] is False


def test_adr_repo_facts_file_when_present():
    """ADR repo에 radar-facts.yaml이 생기면 그 파일이 검사를 통과한다. 파일이나 repo가 없으면 건너뛴다 (CI에는 없다)."""
    root = Path(os.environ.get("RADAR_ADR_REPO") or REPO.parent / "adr")
    p = root / facts.FACT_FILE
    if not p.exists():
        print("  (ADR repo radar-facts.yaml 없음 — 건너뜀)")
        return
    ok, rep = facts.check_file(p)
    assert ok, rep


def main():
    tests = [(n, f) for n, f in globals().items() if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"PASS {name}")
        except Exception:  # noqa: BLE001
            failed += 1
            print(f"FAIL {name}\n{traceback.format_exc()}")
    print(f"\n{len(tests) - failed}/{len(tests)} 통과")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
