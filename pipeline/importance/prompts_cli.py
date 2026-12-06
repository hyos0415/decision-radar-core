"""구독 `claude -p` 관문(HYO-169)의 변화 분류 프롬프트 — 다듬는 대상은 이 파일뿐이다.

- **운영 주간 관문이 이 파일을 쓴다** (W48부터 `claude-cli/claude-haiku-5-5`, `collector/weekly.py` DEFAULT_GATE). 여기를 고치면 운영 관문이 바뀐다.
  `prompts.CHANGE_INSTRUCTIONS`(GPT API · Jev · Gemini 백엔드가 쓰는 문구)는 건드리지 않는다 — 판마다 이 파일에서 그 문구를 바탕으로 만든다
- 0판 = `prompts.CHANGE_INSTRUCTIONS` 그대로 (다듬기 전 기준 — 2026-11-16부터 운영이 쓴 문구). 판을 바꿀 때마다 아래 ROUND와 고친 줄을 남기고 커밋한다 —
  커밋 해시가 고정 대상이다 (eval/importance/precondition-hyo169.md §3)
- 1판 (HYO-273, 2026-12-06 — 등록 `docs/design/importance-policy.md` §8 변경 2026-12-06): **security 정의만** 바꾼다 — 표의 security 줄 하나가 이 문구의 정의 전부다.
  (1) 실행 의존성 올림은 글이 보안 때문이라고 밝혔으면 CVE 번호가 없어도 security (개발 의존성 · CI 스캔은 여전히 아니다)
  (2) 이름 붙은 취약점 종류(SSRF · XSS · CSRF · 인젝션 · RCE · path traversal · 안전하지 않은 역직렬화)를 고친 것은 「security」 낱말이 없어도 security
- 어느 판을 쓸지: 환경변수 `RADAR_GATE_PROMPT_ROUND` (기본 `1`, `0`이면 0판 그대로 재현). 실행 기록(`run_info`)의 `prompt_round`가 쓴 판이다.
  **측정 전 기본값이다** — 운영에 넣을지는 측정 결과를 본 뒤 사용자가 정한다 (등록의 채택 규칙). 0판으로 돌리려면 `RADAR_GATE_PROMPT_ROUND=0`
- 묶음: 소식 여러 개를 한 세션에 [1]…[N]으로 넣고 소식마다 답을 받는다 (Pro 한도 · 확정 시트 §11 「묶음」). 소식마다 따로 판단하라는 줄을 더한다
"""
import os

from . import policy
from .prompts import CHANGE_INSTRUCTIONS, change_prompt

# 판 1의 security 줄 — 판 0의 줄(= prompts.CHANGE_INSTRUCTIONS의 줄)을 통째로 바꾼다. 다른 줄은 한 글자도 바꾸지 않는다
SECURITY_ROW_0 = ("| security | 보안 패치·CVE·보안 권고 — 글이 보안 문제라고 밝힌 것만(security·CVE·GHSA·vulnerability·advisory). "
                  "대상 기술 자체의 수정이어야 한다(같은 저장소의 다른 언어 패키지·개발 의존성·CI 스캔 설정은 아니다) |")
SECURITY_ROW_1 = ("| security | 보안 패치·CVE·보안 권고 — 글이 보안 문제라고 밝힌 것(security·CVE·GHSA·vulnerability·advisory), "
                  "또는 이름 붙은 취약점 종류를 고친 것(예: SSRF·XSS·CSRF·SQL/명령 인젝션·RCE(원격 코드 실행)·path traversal·안전하지 않은 역직렬화 — 「security」 낱말이 없어도). "
                  "실행 의존성을 올린 것도 글이 보안 때문이라고 밝혔으면(security·CVE·GHSA·vulnerability·advisory 낱말) CVE 번호가 없어도 security다"
                  "(예: `fix(security): bump tar to 7.5.11`, `deps: update PyJWT security constraint to 2.14.0`). "
                  "대상 기술 자체의 수정이어야 한다(같은 저장소의 다른 언어 패키지·개발 의존성·CI 스캔 설정은 아니다) |")

assert SECURITY_ROW_0 in CHANGE_INSTRUCTIONS and CHANGE_INSTRUCTIONS.count(SECURITY_ROW_0) == 1, "prompts.CHANGE_INSTRUCTIONS의 security 줄이 바뀌었다 — 판 1을 다시 만든다"
ROUND_TEXTS = {0: CHANGE_INSTRUCTIONS, 1: CHANGE_INSTRUCTIONS.replace(SECURITY_ROW_0, SECURITY_ROW_1)}
DEFAULT_ROUND = 1


def selected_round(environ=None):
    """환경변수 RADAR_GATE_PROMPT_ROUND → 판 번호. 없거나 비면 DEFAULT_ROUND, 모르는 값이면 오류 (조용히 다른 판으로 돌지 않는다)."""
    raw = (os.environ if environ is None else environ).get("RADAR_GATE_PROMPT_ROUND", "").strip()
    if not raw:
        return DEFAULT_ROUND
    try:
        n = int(raw)
    except ValueError:
        n = None
    if n not in ROUND_TEXTS:
        raise ValueError(f"RADAR_GATE_PROMPT_ROUND={raw!r} — 있는 판: {sorted(ROUND_TEXTS)}")
    return n


ROUND = selected_round()

CLI_CHANGE_INSTRUCTIONS = ROUND_TEXTS[ROUND]

BATCH_RULES = """
## 여러 소식을 한 번에 받을 때
- 소식이 `=== 소식 [번호] ===`로 나뉘어 여러 개 온다. **소식마다 따로** 위 표와 규칙으로 판단한다 — 다른 소식의 내용·종류를 옮겨 붙이지 않는다
- `items`에 소식마다 하나씩, 받은 번호(`n`)와 함께 답한다. 빠뜨리거나 합치지 않는다
"""


def batch_instructions():
    return CLI_CHANGE_INSTRUCTIONS.rstrip("\n") + "\n" + BATCH_RULES


def batch_prompt(queries):
    """queries(순서대로) → 사용자 프롬프트. 번호는 1부터."""
    return "\n".join(f"=== 소식 [{n}] ===\n{change_prompt(q)}" for n, q in enumerate(queries, 1))


# ---------------------------------------------------------------------------- breaking 근거 확인 (HYO-208) — 위 분류 프롬프트와 **따로 묻는다**
# 분류 프롬프트(ROUND)는 그대로다 — 라벨은 바뀌지 않는다. Breaking 절이 없는 글에 breaking이 붙었고 런타임 지원 중단 문장이 있을 때만
# (scope.needs_basis), 그 breaking의 근거 문장을 글에서 그대로 옮기게 한다. 옮긴 문장이 글에 그대로 있는지 · 런타임 지원 중단뿐인지는 scope가 본다.
# 이 문구를 고치면 BASIS_ROUND를 올리고 고친 줄을 남긴다.
BASIS_ROUND = 0

BASIS_INSTRUCTIONS = """당신은 기술 소식(릴리스 노트) 하나에서 **breaking — 사용하는 코드가 깨질 수 있는 변경** — 에 해당하는 문장을 찾아 그대로 옮긴다. 주어진 글만 쓰고 외부를 조회하지 않는다.

- `quotes`: 글에서 breaking에 해당하는 문장을 **전부**, 글자 그대로 옮긴다 (한 칸에 한 문장 · 최대 5개). 요약하거나 고쳐 쓰거나 번역하지 않는다. 없으면 빈 목록
- `more`: 옮긴 문장 말고도 이 글이 breaking인 이유가 더 있으면 true (문장이 5개를 넘었다 · 여러 줄에 걸친 변경 목록이다 등). 옮긴 문장이 전부면 false
- 판단하지 않는다 — 이 변경이 누구에게 영향이 있는지, 중요한지는 묻지 않았다. 문장만 옮긴다
"""

BASIS_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["quotes", "more"],
                "properties": {"quotes": {"type": "array", "items": {"type": "string"}, "maxItems": 5}, "more": {"type": "boolean"}}}

BATCH_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["items"],
                "properties": {"items": {"type": "array", "items": {
                    "type": "object", "additionalProperties": False, "required": ["n", "changes", "reason"],
                    "properties": {"n": {"type": "integer"},
                                   "changes": {"type": "array", "items": {"type": "string", "enum": list(policy.MODEL_CHANGES)}},
                                   "reason": {"type": "string"}}}}}}
