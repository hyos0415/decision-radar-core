"""자리 데이터 ↔ 코드 대조 (HYO-297) — 오프라인 · 임시 파일만.

  python pipeline/tests/test_slots_drift.py
"""
import sys
import tempfile
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from pipeline import agent, slots_drift  # noqa: E402

STALE = ("version: 2\nslots:\n"
         "  - id: gate-classifier\n    current: [OpenAI gpt-6.1-sol]\n    now_via: [OpenAI API 종량제]\n"
         "  - id: gate-tiers\n    current: [Anthropic claude-sonnet-5-5]\n    now_via: [Anthropic API 종량제 (weekly-tiers)]\n"
         "  - id: agent-engine\n    current: [Anthropic claude-sonnet-5-5 (effort medium)]\n    now_via: [Claude 구독 claude -p]\n"
         "  - id: eval-judge\n    current: [OpenAI gpt-6-sol]\n    now_via: [ChatGPT 구독 codex exec]\n"
         "  - id: medical-ondevice\n    current: [Qwen3.5-2B]\n")


def _file(text):
    p = Path(tempfile.mkdtemp(prefix="slots-drift-")) / "radar-slots.yaml"
    p.write_text(text, encoding="utf-8")
    return p


def test_code_models_read_from_code():
    """코드 상수에서 읽는다 — 관문 · 등급은 agent, judge · 엔진은 파일 상수(ast). 이 레포의 지금 값과 같아야 한다"""
    m = slots_drift.code_models({})
    assert m["gate-classifier"][:2] == (agent.CLAUDE_GATE.split("/", 1)[1], "claude -p"), m
    assert m["gate-tiers"][:2] == (agent.CLAUDE_TIERS.split("/", 1)[1], "claude -p"), m
    assert m["eval-judge"][0] == "claude-sonnet-5-5" and m["agent-engine"][0] == "claude-sonnet-5-5", m


def test_stale_file_caught_field_by_field():
    """W50 그대로의 낡은 파일 → 관문 current · now_via, 등급 now_via(모델은 같고 API → 구독만 바뀜), judge current · now_via. 엔진은 맞다.
    코드가 모르는 자리(medical-ondevice)는 보지 않는다"""
    rows = slots_drift.check(_file(STALE), {})
    got = {(r["slot"], r["field"]) for r in rows}
    assert got == {("gate-classifier", "current"), ("gate-classifier", "now_via"), ("gate-tiers", "now_via"),
                   ("eval-judge", "current"), ("eval-judge", "now_via")}, got
    assert "gate-classifier current: 파일 OpenAI gpt-6.1-sol ≠ 코드 claude-haiku-5-5" in slots_drift.line(rows)
    assert slots_drift.line([]) == ""


def test_codex_default_model_not_compared():
    """RADAR_AGENT=codex에 모델 지정이 없으면 이름을 모른다 → 관문 · 등급은 대 보지 않는다(거짓 경보 없음). 모델을 주면 codex exec와 대 본다"""
    m = slots_drift.code_models({"RADAR_AGENT": "codex"})
    assert "gate-classifier" not in m and "gate-tiers" not in m, m
    m2 = slots_drift.code_models({"RADAR_AGENT": "codex", "RADAR_CODEX_MODEL": "gpt-6.1-sol"})
    assert m2["gate-classifier"][:2] == ("gpt-6.1-sol", "codex exec"), m2


def test_alert_creates_once_then_comments():
    class FakeLinear:
        def __init__(self, open_nodes):
            self.nodes, self.created, self.comments = open_nodes, [], []

        def q(self, query, **v):
            assert v["title"] == slots_drift.TITLE
            return {"issues": {"nodes": self.nodes}}

        def create(self, title, body):
            self.created.append((title, body))
            return {"identifier": "HYO-999"}

        def comment(self, iid, body):
            self.comments.append((iid, body))

    rows = slots_drift.check(_file(STALE), {})
    fl = FakeLinear([])
    assert slots_drift.alert(rows, "2026-W51", fl) == "이슈 HYO-999" and len(fl.created) == 1
    assert "radar-slots.yaml" in fl.created[0][1] and "gpt-6.1-sol" in fl.created[0][1]
    fl2 = FakeLinear([{"id": "x", "identifier": "HYO-1"}])
    assert slots_drift.alert(rows, "2026-W52", fl2) == "댓글 HYO-1" and fl2.comments[0][1].startswith("2026-W52: 아직 어긋남") and not fl2.created


TESTS = [(n, f) for n, f in globals().items() if n.startswith("test_")]


def main():
    bad = 0
    for n, f in TESTS:
        try:
            f()
            print(f"  ok   {n}")
        except Exception:  # noqa: BLE001
            bad += 1
            print(f"  FAIL {n}")
            traceback.print_exc()
    print(f"{len(TESTS) - bad}/{len(TESTS)} 통과")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
