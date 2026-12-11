"""사실 저장소(HYO-306 순서 2) 테스트 — 반영 도구 record_facts · 진단이 사실을 읽는 증거(known-facts) · 만료 사실 인용 검사. 가짜 claude · 임시 폴더. 실제 모델 · 웹 · ADR repo를 건드리지 않는다.

  python roles/ops/test_record_facts.py

규율 3: 통과는 증거가 아니다 — W50 Fable · Nemotron이 새 파일에 들어가 검사를 통과하는 것(무력하지 않다)과, 일부러 망가뜨린 것(손으로 고친 제안 · 깨진 기존 파일 · 만료 사실 인용)이 전부 걸리는 것을 같이 본다.
registry/tests/test_facts.py가 스키마 · 검사 층을 따로 본다.
"""
import contextlib
import copy
import datetime as dt
import hashlib
import io
import json
import os
import sys
import tempfile
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

import yaml  # noqa: E402

from registry import facts as fx  # noqa: E402
from roles.ops import check_proposals, evidence as evmod, lookup, record_facts as rf  # noqa: E402
from roles.ops.test_ops import WEEK  # noqa: E402
from roles.ops.test_ops_diagnose import DWorld, check_root, put, read  # noqa: E402
from roles.ops.test_ops_lookup import (CHECKED, FABLE_QUOTE, FABLE_URL, NEMO_QUOTE, NEMO_URL, d2_world, days, facts_root, go_stage2,  # noqa: E402
                                       good_found, good_lookups)

RADAR_PY = REPO / ".claude/skills/jhs-decisions/scripts/radar.py"


def tech_context():
    import importlib.util
    spec = importlib.util.spec_from_file_location("radar_for_record", RADAR_PY)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.TECH_CONTEXT


def adr_dir(td, with_tech=True, extra_tech=()):
    adr = Path(td) / f"adr-{len(list(Path(td).glob('adr-*')))}"
    adr.mkdir()
    if with_tech:
        graph = [{"@id": "tech:claude-fable-5-2", "@type": "Technology", "label": "Claude Fable 5.2", "alt": ["fable-5.2"]}] + list(extra_tech)
        (adr / "radar-technologies.yaml").write_text("# 기술 분류\n" + json.dumps({"@context": tech_context(), "@graph": graph}, ensure_ascii=False, indent=1), encoding="utf-8")
    return adr


def lookup_dir(td, found=None, log=None, week=WEEK, mutate=None):
    """찾기 출력 폴더 모양 — lookups.json · web/ · web-log.jsonl · fact-proposals.json (check_facts가 통과하는 W50 Fable · Nemotron)."""
    root = facts_root(td, found, log)
    props = lookup.fact_proposals(found or good_found(), root)
    if mutate:
        mutate(props)
    (root / "fact-proposals.json").write_text(json.dumps({"week": week, "proposals": props}, ensure_ascii=False, indent=1), encoding="utf-8")
    return root


def run(adr, root, *extra, week=WEEK):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = rf.main(["--week", week, "--adr", str(adr), "--lookup-dir", str(root), *extra])
    return rc, buf.getvalue()


def load(adr):
    return yaml.safe_load((Path(adr) / fx.FACT_FILE).read_text(encoding="utf-8"))


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


# ── 반영 도구 ──

def test_w50_fable_and_nemotron_go_into_a_new_file_and_pass_the_check():
    with tempfile.TemporaryDirectory() as td:
        adr, root = adr_dir(td), lookup_dir(td)
        before = sha(root / "fact-proposals.json")
        rc, out = run(adr, root)
        assert rc == 0, out
        path = adr / fx.FACT_FILE
        text = path.read_text(encoding="utf-8")
        assert text.startswith("# 찾은 사실") and "쓰는 규칙" in text                 # 머리 주석 + @context로 만든다
        d = load(adr)
        assert d["@context"] == fx.FACT_CONTEXT and fx.check_file(path) == (True, "")    # 새 파일이 검사를 통과한다 (SHACL + 코드)
        f, n = d["@graph"]
        assert f["@id"] == "fact:claude-fable-5-2-1" and n["@id"] == "fact:nemotron-3-5-rerank-1b-bf16-1"
        assert f["about"] == "Claude Fable 5.2" and f["source"] == FABLE_URL and f["quote"] == FABLE_QUOTE
        assert f["checked"] == CHECKED and f["validUntil"] == days(60) and f["foundBy"] == f"ops-lookup {WEEK}"
        assert n["source"] == NEMO_URL and n["quote"] == NEMO_QUOTE and n["validUntil"] == days(180)
        assert f["lookup"].startswith("Claude Fable 5.2는") and "technology" in f and "technology" not in n   # 등록된 기술만 technology를 붙인다
        assert f["technology"] == "tech:claude-fable-5-2"
        for e in d["@graph"]:
            assert set(e) <= fx.FACT_KEYS and all(isinstance(v, str) for v in e.values()), e                    # 글자 값 전부 (따옴표)
        assert text.count('checked: "') == 2 and 'checked: 2' not in text
        assert "ADR repo" in out and "PR" in out and "git diff" in out and "커밋 · push · PR은 하지 않았다" in out
        assert not (adr / ".git").exists() and sorted(p.name for p in adr.iterdir()) == ["radar-facts.yaml", "radar-technologies.yaml"]
        assert sha(root / "fact-proposals.json") == before                                                    # 입력은 건드리지 않는다


def test_ids_select_and_unknown_id_fails_without_writing():
    with tempfile.TemporaryDirectory() as td:
        adr, root = adr_dir(td), lookup_dir(td)
        rc, out = run(adr, root, "--ids", "L2")
        assert rc == 0, out
        assert [e["@id"] for e in load(adr)["@graph"]] == ["fact:nemotron-3-5-rerank-1b-bf16-1"]
        rc, out = run(adr, root, "--ids", "L1,L9")
        assert rc == 1 and "L9" in out and [e["@id"] for e in load(adr)["@graph"]] == ["fact:nemotron-3-5-rerank-1b-bf16-1"]
        adr2 = adr_dir(td)
        rc, out = run(adr2, root, "--ids", "L9")
        assert rc == 1 and not (adr2 / fx.FACT_FILE).exists()


def test_same_about_and_source_refreshes_instead_of_adding():
    with tempfile.TemporaryDirectory() as td:
        adr = adr_dir(td)
        assert run(adr, lookup_dir(td))[0] == 0
        p = adr / fx.FACT_FILE
        old = p.read_text(encoding="utf-8").split("\n")
        # 한 주 뒤 같은 출처를 다시 확인 — 확인일 · 인용 · 유효 기간 · 찾은 곳이 바뀐다 (확인일은 web-log에서 나온다)
        later = (dt.date.fromisoformat(CHECKED) + dt.timedelta(days=7)).isoformat()
        log = [{"n": 1, "url": FABLE_URL, "final_url": FABLE_URL, "status": 200, "ok": True, "bytes": 10, "sha256": "x", "at": f"{later}T10:00:00+09:00", "refused": None, "offset": 0},
               {"n": 2, "url": NEMO_URL, "final_url": NEMO_URL, "status": 200, "ok": True, "bytes": 10, "sha256": "x", "at": f"{later}T10:01:00+09:00", "refused": None, "offset": 0}]
        root2 = lookup_dir(td, None, log, week="2026-W51")
        rc, out = run(adr, root2, week="2026-W51")
        assert rc == 0 and out.count("\n  갱신 ") == 2 and "\n  추가 " not in out, out
        d = load(adr)
        assert len(d["@graph"]) == 2                                                                               # 개체 수 그대로
        assert [e["@id"] for e in d["@graph"]] == ["fact:claude-fable-5-2-1", "fact:nemotron-3-5-rerank-1b-bf16-1"]
        assert all(e["checked"] == later and e["foundBy"] == "ops-lookup 2026-W51" for e in d["@graph"])
        new = p.read_text(encoding="utf-8").split("\n")
        assert len(new) == len(old)
        changed = [(a, b) for a, b in zip(old, new) if a != b]
        assert len(changed) == 4 and all(a.strip().split(":")[0] in ("checked", "foundBy") for a, _ in changed), changed     # 바뀐 것은 줄 네 개뿐
        assert fx.check_file(p) == (True, "")
        # 같은 값을 또 반영하면 그대로
        rc, out = run(adr, root2, week="2026-W51")
        assert rc == 0 and "그대로" in out and "바뀐 것이 없다" in out and p.read_text(encoding="utf-8").split("\n") == new


def test_different_source_for_same_about_is_a_new_entry():
    with tempfile.TemporaryDirectory() as td:
        adr = adr_dir(td)
        assert run(adr, lookup_dir(td))[0] == 0
        other = "https://www.anthropic.com/pricing"

        def mut(props):
            props[0]["source_url"] = other
        found = good_found()
        found["facts"][0]["source_url"] = other
        root = facts_root(td, found, [
            {"n": 1, "url": other, "final_url": other, "status": 200, "ok": True, "bytes": 1, "sha256": "x", "at": f"{CHECKED}T10:00:00+09:00", "refused": None, "offset": 0},
            {"n": 2, "url": NEMO_URL, "final_url": NEMO_URL, "status": 200, "ok": True, "bytes": 1, "sha256": "x", "at": f"{CHECKED}T10:01:00+09:00", "refused": None, "offset": 0}])
        (root / "web" / "1.txt").write_text("Pricing\n" + FABLE_QUOTE + "\n", encoding="utf-8")
        props = lookup.fact_proposals(found, root)
        (root / "fact-proposals.json").write_text(json.dumps({"week": WEEK, "proposals": props}, ensure_ascii=False), encoding="utf-8")
        rc, out = run(adr, root, "--ids", "L1")
        assert rc == 0, out
        ids = [e["@id"] for e in load(adr)["@graph"]]
        assert ids == ["fact:claude-fable-5-2-1", "fact:nemotron-3-5-rerank-1b-bf16-1", "fact:claude-fable-5-2-2"], ids      # 다른 출처 → -2
        assert "추가 fact:claude-fable-5-2-2" in out and fx.check_file(adr / fx.FACT_FILE)[0]


def test_existing_comments_order_and_quotes_are_untouched():
    with tempfile.TemporaryDirectory() as td:
        adr = adr_dir(td)
        p = adr / fx.FACT_FILE
        human = (fx.new_file_text() + '\n  # ── 사람이 단 주석: 요금제 사실 ──\n\n'
                 '  - "@id": "fact:gpt-6-luna-1"\n    "@type": "Fact"\n    about: "GPT-6 Luna"\n    claim: "예전에 넣은 사실이다."\n'
                 f'    source: "{FABLE_URL}"\n    quote: "일부러 손으로 적은 인용 문장이다 123"\n    checked: "2026-11-01"\n    validUntil: "2027-01-01"\n\n  # ── 끝 주석 ──\n')
        p.write_text(human, encoding="utf-8")
        assert fx.check_file(p) == (True, "")
        rc, out = run(adr, lookup_dir(td))
        assert rc == 0, out
        new = p.read_text(encoding="utf-8")
        assert new.startswith(human)                                                                                # 추가는 끝에만 — 앞은 한 바이트도 안 바뀐다
        assert "# ── 사람이 단 주석: 요금제 사실 ──" in new and new.index("fact:gpt-6-luna-1") < new.index("fact:claude-fable-5-2-1")
        assert [e["@id"] for e in load(adr)["@graph"]] == ["fact:gpt-6-luna-1", "fact:claude-fable-5-2-1", "fact:nemotron-3-5-rerank-1b-bf16-1"]
        # 갱신도 그 개체의 칸 줄만 — 다른 줄(주석 · 다른 개체)은 그대로
        later = (dt.date.fromisoformat(CHECKED) + dt.timedelta(days=3)).isoformat()
        log = [{"n": 1, "url": FABLE_URL, "final_url": FABLE_URL, "status": 200, "ok": True, "bytes": 1, "sha256": "x", "at": f"{later}T10:00:00+09:00", "refused": None, "offset": 0},
               {"n": 2, "url": NEMO_URL, "final_url": NEMO_URL, "status": 200, "ok": True, "bytes": 1, "sha256": "x", "at": f"{later}T10:00:00+09:00", "refused": None, "offset": 0}]
        rc, out = run(adr, lookup_dir(td, None, log), "--ids", "L1")
        assert rc == 0, out
        after = p.read_text(encoding="utf-8").split("\n")
        diff = [(a, b) for a, b in zip(new.split("\n"), after) if a != b]
        assert len(after) == len(new.split("\n")) and len(diff) == 1 and diff[0][0].strip().startswith("checked"), diff      # 같은 주라 foundBy는 그대로 — 확인일 한 줄만
        assert "# ── 끝 주석 ──" in "\n".join(after)


def test_existing_flow_style_entry_cannot_be_refreshed_by_lines_and_fails_safe():
    """같은 about · 출처가 블록 모양이 아니면(손으로 흐름 모양으로 적음) 줄 단위로 못 고친다 — 쓰지 않고 알린다."""
    with tempfile.TemporaryDirectory() as td:
        adr = adr_dir(td)
        p = adr / fx.FACT_FILE
        flow = (fx.new_file_text() + '\n  - {"@id": "fact:claude-fable-5-2-1", "@type": "Fact", about: "Claude Fable 5.2", claim: "손으로 적음", '
                f'source: "{FABLE_URL}", quote: "손으로 적은 인용 문장 열두자 넘음", checked: "2026-11-01", validUntil: "2027-01-01"}}\n')
        p.write_text(flow, encoding="utf-8")
        rc, out = run(adr, lookup_dir(td), "--ids", "L1")
        assert rc == 1 and "줄 단위로 고칠 수 없다" in out and p.read_text(encoding="utf-8") == flow


def test_dry_run_writes_nothing_but_still_checks():
    with tempfile.TemporaryDirectory() as td:
        adr, root = adr_dir(td), lookup_dir(td)
        rc, out = run(adr, root, "--dry-run")
        assert rc == 0 and "dry-run" in out and "추가 fact:claude-fable-5-2-1" in out and "아무것도 쓰지 않았다" in out, out
        assert not (adr / fx.FACT_FILE).exists()
        assert run(adr, root)[0] == 0
        before = sha(adr / fx.FACT_FILE)
        later = (dt.date.fromisoformat(CHECKED) + dt.timedelta(days=2)).isoformat()
        log = [{"n": 1, "url": FABLE_URL, "final_url": FABLE_URL, "status": 200, "ok": True, "bytes": 1, "sha256": "x", "at": f"{later}T10:00:00+09:00", "refused": None, "offset": 0},
               {"n": 2, "url": NEMO_URL, "final_url": NEMO_URL, "status": 200, "ok": True, "bytes": 1, "sha256": "x", "at": f"{later}T10:00:00+09:00", "refused": None, "offset": 0}]
        rc, out = run(adr, lookup_dir(td, None, log), "--dry-run")
        assert rc == 0 and "갱신" in out and sha(adr / fx.FACT_FILE) == before            # 갱신도 dry-run은 안 쓴다
        # dry-run도 검사는 한다 — 깨진 결과는 1
        adr2 = adr_dir(td)
        (adr2 / fx.FACT_FILE).write_text(fx.new_file_text() + '\n  - "@id": "fact:x-1"\n    "@type": "Fact"\n    about: "x"\n', encoding="utf-8")
        rc, out = run(adr2, root, "--dry-run")
        assert rc == 1 and "검사 실패" in out and "dry-run이라 쓰지 않았다" in out


def test_failed_check_after_write_restores_the_file_exactly():
    with tempfile.TemporaryDirectory() as td:
        # 기존 파일이 이미 깨져 있다(블록에 필수 칸 없음) → 덧붙인 뒤 검사가 실패 → 원래 바이트로 되돌린다
        adr = adr_dir(td)
        p = adr / fx.FACT_FILE
        broken = fx.new_file_text() + '\n  # 사람이 적다 만 것\n  - "@id": "fact:half-1"\n    "@type": "Fact"\n    about: "half"\n'
        p.write_bytes(broken.encode("utf-8"))
        before = p.read_bytes()
        rc, out = run(adr, lookup_dir(td))
        assert rc == 1 and "검사 실패" in out and "되돌렸다" in out, out
        assert p.read_bytes() == before
        # 파일이 없던 경우 — 검사가 실패하면 파일을 만들지 않는다 (claim이 두 줄: 검사 통과한 제안이어도 SHACL이 한 줄을 요구한다)
        adr2 = adr_dir(td)
        rc, out = run(adr2, lookup_dir(td, mutate=lambda props: props[0].update(claim="첫 줄입니다\n둘째 줄입니다")))
        assert rc == 1 and "되돌렸다" in out and not (adr2 / fx.FACT_FILE).exists(), out
        # 기술 파일 없이 반영(기술은 안 붙는다)은 통과 — 위 실패가 우연이 아니다
        adr3 = adr_dir(td, with_tech=False)
        assert run(adr3, lookup_dir(td))[0] == 0 and 'technology: "' not in (adr3 / fx.FACT_FILE).read_text(encoding="utf-8")
        # 검사가 예외로 죽어도 되돌린다
        adr4 = adr_dir(td)
        (adr4 / fx.FACT_FILE).write_text(fx.new_file_text(), encoding="utf-8")
        orig, before4 = fx.check_file, (adr4 / fx.FACT_FILE).read_bytes()
        fx.check_file = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
        try:
            rc, out = run(adr4, lookup_dir(td))
        finally:
            fx.check_file = orig
        assert rc == 1 and (adr4 / fx.FACT_FILE).read_bytes() == before4


def test_hand_edited_or_wrong_proposals_are_caught_and_nothing_is_written():
    muts = {
        "지어낸 인용": (lambda p: p[0].update(quote="이 문장은 원문 어디에도 없는 지어낸 문장이다 zzz qqq"), "인용이"),
        "다른 출처 원문의 인용": (lambda p: p[0].update(quote=NEMO_QUOTE), "인용이"),
        "한 글자 바꾼 인용": (lambda p: p[0].update(quote=FABLE_QUOTE.replace("Pro", "Max")), "인용이"),
        "열어 보지 않은 주소": (lambda p: p[0].update(source_url="https://github.com/never/opened"), "web-log에 성공으로 없다"),
        "허용 밖 도메인": (lambda p: p[0].update(source_url="https://evil.example.com/p"), "허용 목록"),
        "http": (lambda p: p[0].update(source_url=FABLE_URL.replace("https", "http")), "https만"),
        "손으로 고친 확인일": (lambda p: p[0].update(checked="2026-12-01"), "확인일"),
        "유효 기간 181일": (lambda p: p[0].update(valid_until=days(181)), "밖이다"),
        "유효 기간 과거": (lambda p: p[0].update(valid_until=days(-3)), "밖이다"),
        "짧은 인용": (lambda p: p[1].update(quote="CUDA GPU"), "너무 짧다"),
        "kind가 다름": (lambda p: p[0].update(kind="merge"), "record_fact가 아니다"),
        "칸이 더 있음": (lambda p: p[0].update(risk="A0"), "칸이"),
        "칸이 빠짐": (lambda p: p[0].pop("claim"), "칸이"),
        "빈 subject": (lambda p: p[0].update(subject=" "), "비었다"),
        "없는 lookup_id": (lambda p: p[0].update(lookup_id="L77"), "없는 lookup_id"),
        "lookup_id 중복": (lambda p: p[1].update(lookup_id="L1"), "둘이다"),
    }
    with tempfile.TemporaryDirectory() as td:
        for name, (mut, needle) in muts.items():
            adr = adr_dir(td)
            rc, out = run(adr, lookup_dir(td, mutate=mut))
            assert rc == 1 and needle in out and "아무것도 쓰지 않았다" in out, (name, needle, out)
            assert not (adr / fx.FACT_FILE).exists(), name                                                          # 하나라도 걸리면 아무것도 쓰지 않는다
        # 좋은 것은 통과 — 위 실패가 우연이 아니다 / 입력 파일이 없는 경우
        assert run(adr_dir(td), lookup_dir(td))[0] == 0
        root = lookup_dir(td)
        (root / "fact-proposals.json").unlink()
        assert run(adr_dir(td), root)[0] == 1
        root = lookup_dir(td)
        (root / "web-log.jsonl").unlink()
        rc, out = run(adr_dir(td), root)
        assert rc == 1 and "web-log" in out
        rc, out = run(adr_dir(td), lookup_dir(td, week="2026-W49"))
        assert rc == 1 and "2026-W49" in out
        rc, out = run(Path(td) / "없는-폴더", lookup_dir(td))
        assert rc == 1 and "ADR repo 폴더가 없다" in out


def test_no_proposals_means_nothing_to_do():
    with tempfile.TemporaryDirectory() as td:
        adr = adr_dir(td)
        root = lookup_dir(td, found={"facts": [], "unresolved": [{"lookup_id": "L1", "reason": "못 찾음"}, {"lookup_id": "L2", "reason": "못 찾음"}]})
        rc, out = run(adr, root)
        assert rc == 0 and "반영할 제안이 없다" in out and not (adr / fx.FACT_FILE).exists()


def test_quotes_with_special_characters_survive_the_round_trip():
    """따옴표 · 역슬래시 · 줄 끝 문자 · 한글 · 콜론이 든 인용이 YAML에서 그대로 돌아온다 (줄 단위 쓰기가 값을 망치지 않는다)."""
    tricky = 'It says "no" \\ backslash: colon # hash — 한글 and a tab\there'
    with tempfile.TemporaryDirectory() as td:
        adr = adr_dir(td)
        found = good_found()
        found["facts"][0]["quote"] = tricky
        root = facts_root(td, found)
        (root / "web" / "1.txt").write_text("Page\n" + tricky + "\nend\n", encoding="utf-8")
        props = lookup.fact_proposals(found, root)
        (root / "fact-proposals.json").write_text(json.dumps({"week": WEEK, "proposals": props}, ensure_ascii=False), encoding="utf-8")
        rc, out = run(adr, root, "--ids", "L1")
        assert rc == 0, out
        assert load(adr)["@graph"][0]["quote"] == tricky
    assert rf.q("a b") == '"a\\u2028b"' and yaml.safe_load("x: " + rf.q("a b\u0085c"))["x"] == "a b\u0085c"


# ── 진단이 사실을 읽는다 ──

def write_facts(adr, valid_until_a="2027-02-09", valid_until_b="2026-11-20"):
    """유효 하나(Fable) · 만료 하나(옛 사실)를 가진 radar-facts.yaml."""
    text = fx.new_file_text() + f'''
  - "@id": "fact:claude-fable-5-2-1"
    "@type": "Fact"
    about: "Claude Fable 5.2"
    claim: "Claude Fable 5.2는 Claude Pro 요금제에 포함되지 않는다."
    source: "{FABLE_URL}"
    quote: "{FABLE_QUOTE}"
    checked: "2026-12-11"
    validUntil: "{valid_until_a}"
    foundBy: "ops-lookup 2026-W50"

  - "@id": "fact:gpt-6-luna-1"
    "@type": "Fact"
    about: "GPT-6 Luna"
    claim: "옛날 요금제는 월 정액 EXPIRED-CLAIM-MARK 였다."
    source: "https://platform.openai.com/docs/pricing"
    quote: "EXPIRED-QUOTE-MARK 인용은 만료 칸에 실리지 않는다"
    checked: "2026-06-01"
    validUntil: "{valid_until_b}"
'''
    (Path(adr) / fx.FACT_FILE).write_text(text, encoding="utf-8")


def build_ev(w, today="2026-12-11", out=None):
    env = evmod.Env(WEEK, w.snaps, w.last, w.data, w.adr, today=dt.date.fromisoformat(today))
    out = out or w.tmp / f"ev-{len(list(w.tmp.glob('ev-*')))}"
    return out, evmod.build(WEEK, out, env)


def test_known_facts_evidence_splits_valid_and_expired_by_code():
    w = DWorld()
    out0, ev0 = build_ev(w)
    assert "evidence/known-facts.json" not in ev0["files"]                      # 사실 파일이 없으면 증거도 없다
    write_facts(w.adr)
    out, ev = build_ev(w)
    rel = "evidence/known-facts.json"
    assert rel in ev["files"] and ev["files"][rel]["grade"] == "D1" and ev["files"][rel]["derived"]
    kf = json.loads(read(out / rel))
    assert kf["today"] == "2026-12-11" and kf["errors"] == [] and list(kf)[-2:] == ["valid", "expired"]
    assert [e["@id"] for e in kf["valid"]] == ["fact:claude-fable-5-2-1"] and set(kf["valid"][0]) == {"@id", "about", "claim", "source", "quote", "checked", "validUntil", "foundBy"}
    assert [e["@id"] for e in kf["expired"]] == ["fact:gpt-6-luna-1"] and set(kf["expired"][0]) == {"@id", "about", "claim", "source", "validUntil"}    # quote 없음
    assert "EXPIRED-QUOTE-MARK" not in read(out / rel) and "EXPIRED-CLAIM-MARK" in read(out / rel)
    assert ev["items"] and all(rel in meta["files"] for meta in ev["items"].values())                           # 모든 초안 분류에서 보인다
    assert all(rel in v["files"] for k, v in ev["flags"].items() if k.endswith(":drafts"))
    # 날짜는 코드가 오늘로 가른다 — 모델이 정하지 않는다: 유효 기간 끝날 당일은 유효 · 다음 날은 만료
    out, ev = build_ev(w, today="2027-02-09")
    assert [e["@id"] for e in json.loads(read(out / rel))["valid"]] == ["fact:claude-fable-5-2-1"]
    out, ev = build_ev(w, today="2027-02-10")
    kf = json.loads(read(out / rel))
    assert kf["valid"] == [] and [e["@id"] for e in kf["expired"]] == ["fact:claude-fable-5-2-1", "fact:gpt-6-luna-1"]
    assert "It is not included" not in read(out / rel)                          # 만료되면 인용 문장도 증거에서 사라진다
    # 검사에 걸린 파일은 반쯤 맞는 사실을 쓰지 않는다 (valid · expired 비움, errors에 이유)
    (w.adr / fx.FACT_FILE).write_text(read(w.adr / fx.FACT_FILE).replace('source: "' + FABLE_URL, 'source: "https://evil.example.com/a'), encoding="utf-8")
    out, ev = build_ev(w)
    kf = json.loads(read(out / rel))
    assert kf["valid"] == [] and kf["expired"] == [] and any("허용 도메인" in e for e in kf["errors"])


def make_diag(w):
    """사실이 든 세계에서 진단을 돌려 통과한 출력 → (출력 폴더, 검사 실행 루트)."""
    write_facts(w.adr)
    rc, out = w.go2("good")
    assert rc == 0, read(out / "result.json")
    ev = json.loads(read(out / "evidence.json"))
    assert "evidence/known-facts.json" in ev["files"]
    return out, check_root(out)


def with_reason(out, root, quote, file="evidence/known-facts.json"):
    prop = json.loads(read(out / "proposals.json"))
    prop["triage"][0].update(suggestion="reject_candidate", rule="not_on_subscription", reasons=[{"quote": quote, "file": file}])
    put(root / "proposals.json", json.dumps(prop, ensure_ascii=False))
    return check_proposals.check(root)


def test_diagnosis_may_cite_valid_facts_but_not_expired_ones():
    w = DWorld()
    out, (parent, r) = make_diag(w)
    put(r / "proposals.json", read(out / "proposals.json"))
    assert check_proposals.check(r) == []
    # 유효한 사실의 인용 · claim은 근거로 쓸 수 있다
    assert with_reason(out, r, FABLE_QUOTE) == []
    assert with_reason(out, r, "Claude Fable 5.2는 Claude Pro 요금제에 포함되지 않는다.") == []
    assert with_reason(out, r, " ".join(FABLE_QUOTE.split()) + "\n") == []                       # 공백 차이는 무시
    # 만료된 사실을 근거로 쓰면 실패 — claim · 출처 · 이름 어느 부분을 대도
    for quote in ("옛날 요금제는 월 정액 EXPIRED-CLAIM-MARK 였다.", "EXPIRED-CLAIM-MARK", "https://platform.openai.com/docs/pricing"):
        errs = with_reason(out, r, quote)
        assert any("만료된 사실" in e for e in errs), (quote, errs)
    # 만료 칸에 없는 지어낸 인용은 그냥 인용 실패 (만료 검사와 별개)
    errs = with_reason(out, r, "이 문장은 known-facts 어디에도 없는 지어낸 문장이다")
    assert any("인용이" in e and "만료" not in e for e in errs)
    # 다른 증거 파일의 인용은 그대로 통과한다 — 만료 검사가 known-facts에만 걸린다
    other, line = next((f, x.strip()) for f in json.loads(read(r / "evidence.json"))["files"] if f != "evidence/known-facts.json" and f.startswith("evidence/triage/")
                       for x in read(r / f).splitlines() if len(x.strip()) > 20)
    assert with_reason(out, r, line, other) == []
    # 같은 글이 유효한 사실에도 있으면(같은 about 둘) 유효 부분에서 맞는 것이므로 통과 — 만료에서'만' 맞을 때만 실패한다
    assert with_reason(out, r, "Claude Fable 5.2") == []
    import shutil
    shutil.rmtree(parent)


def test_expiry_is_judged_by_the_evidence_not_by_the_model():
    """검사는 증거 파일에 실린 expired 구간만 본다 — 같은 제안도 오늘 날짜(증거를 만든 날)에 따라 통과 · 실패가 갈린다."""
    w = DWorld()
    write_facts(w.adr, valid_until_a="2027-02-09")
    quote = "Claude Fable 5.2는 Claude Pro 요금제에 포함되지 않는다."
    for today, expect_fail in (("2026-12-11", False), ("2027-02-09", False), ("2027-02-10", True)):
        out = w.tmp / f"d-{today}"
        env = evmod.Env(WEEK, w.snaps, w.last, w.data, w.adr, today=dt.date.fromisoformat(today))
        from roles.ops import facts as factsmod
        facts = factsmod.collect(WEEK, env.snapshots, env.last_weekly, env.data_dir, loaded=factsmod.load_runs(env.data_dir))
        out.mkdir()
        (out / "facts.json").write_text(json.dumps(facts, ensure_ascii=False, indent=1), encoding="utf-8")
        ev = evmod.build(WEEK, out, env, facts)
        rel = "evidence/known-facts.json"
        parent, r = check_root(out)
        items = sorted(ev["items"])
        prop = {"week": WEEK, "diagnoses": [{"flag_id": x["id"], "observed": [{"quote": "원문", "file": "facts.json"}], "hypothesis": "가설이다 일 수 있다", "confidence": "낮음", "proposed": [], "unknown": []}
                                             for x in facts["flags"] if x["level"] in ("fault", "gap")],
                "triage": [{"item": it, "suggestion": "keep", "rule": "none", "reasons": []} for it in items], "unknown": [], "lookups": []}
        for d in prop["diagnoses"]:                                                     # 깃발마다 첫 줄을 그대로 인용해 형식을 맞춘다
            f = next(iter(json.loads(read(r / "evidence.json"))["flags"][d["flag_id"]]["files"]), None)
            d["observed"] = [{"quote": next(x.strip() for x in read(r / f).splitlines() if len(x.strip()) > 12), "file": f}] if f else [{"quote": facts["flags"][0]["text"], "file": "facts.json"}]
        prop["triage"][0].update(suggestion="reject_candidate", rule="not_on_subscription", reasons=[{"quote": quote, "file": rel}])
        put(r / "proposals.json", json.dumps(prop, ensure_ascii=False))
        errs = check_proposals.check(r)
        errs = [e for e in errs if "깃발" not in e and "observed" not in e and "diagnoses" not in e]
        assert bool(errs) == expect_fail, (today, errs)
        if expect_fail:
            assert any("만료된 사실" in e for e in errs)
        import shutil
        shutil.rmtree(parent)


def test_known_split_cuts_at_the_expired_line_even_when_truncated():
    text = '{\n "today": "x",\n "valid": [\n  {"a": "VALID-LINE"}\n ],\n "expired": [\n  {"a": "EXPIRED-LINE"\n'      # 잘린 파일
    v, x = check_proposals.known_split(text)
    assert "VALID-LINE" in v and "EXPIRED-LINE" not in v and "EXPIRED-LINE" in x
    assert check_proposals.known_split('{\n "valid": []\n}') == ('{\n "valid": []\n}', "")


def test_prompt_tells_the_model_how_to_use_known_facts():
    t = (REPO / "roles/ops-diagnose.prompt.md").read_text(encoding="utf-8")
    assert "known-facts.json" in t and "valid" in t and "expired" in t and "근거가 아니다" in t and "lookups" in t


# ── 끝까지: 진단 → 찾기 → record_facts → 다음 진단이 읽는다 ──

def test_end_to_end_lookup_to_record_facts_to_next_diagnosis():
    w = d2_world()
    rc, out = go_stage2(w)
    assert rc == 0
    lo = out / "lookup"
    adr = w.adr                                                                 # 진단 세계의 ADR repo (radar-technologies.yaml 있음 — 기술 목록은 비어 있다)
    assert not (adr / fx.FACT_FILE).exists()
    rc, msg = run(adr, lo, week=WEEK)
    assert rc == 0, msg
    d = load(adr)
    assert [e["@id"] for e in d["@graph"]] == ["fact:claude-fable-5-2-1", "fact:nemotron-3-5-rerank-1b-bf16-1"]
    assert fx.check_file(adr / fx.FACT_FILE) == (True, "")
    assert all(e["checked"] == dt.date.today().isoformat() for e in d["@graph"])
    # 다음 주 진단 — 방금 merge된 셈 치고 읽는다. 두 사실은 유효로 보인다
    rc, out2 = w.go2("good")
    assert rc == 0, read(out2 / "result.json")
    kf = json.loads(read(out2 / "evidence/known-facts.json"))
    assert [e["about"] for e in kf["valid"]] == ["Claude Fable 5.2", "nemotron-3-5-rerank-1b-bf16"] and kf["expired"] == [] and kf["errors"] == []
    assert kf["valid"][0]["quote"] == FABLE_QUOTE and kf["valid"][1]["source"] == NEMO_URL
    # 진단 세션이 받은 파일 목록에도 있다 (모델이 읽을 수 있다)
    assert "evidence/known-facts.json" in w.calls()[-1]["files"]


def test_record_facts_does_not_touch_anything_but_the_facts_file():
    with tempfile.TemporaryDirectory() as td:
        adr, root = adr_dir(td), lookup_dir(td)
        snap = {str(p): sha(p) for p in Path(td).rglob("*") if p.is_file()}
        assert run(adr, root)[0] == 0
        now = {str(p): sha(p) for p in Path(td).rglob("*") if p.is_file()}
        new = set(now) - set(snap)
        assert new == {str(adr / fx.FACT_FILE)} and all(now[k] == snap[k] for k in snap), (new, [k for k in snap if now.get(k) != snap[k]])


def main():
    tests = [(n, f) for n, f in globals().items() if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print("ok  ", name)
        except Exception:  # noqa: BLE001
            failed += 1
            print("FAIL", name)
            traceback.print_exc()
    print(f"{len(tests) - failed}/{len(tests)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
