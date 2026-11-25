"""Google Gemini Decision 1 백엔드 — 관문(변화 분류) 후보 비교 (HYO-258 · importance-policy §8 「변경 (2026-11-25, 사용자 — 결과 0건)」).

Jev와 같은 종류의 API다: 글을 쓰지 않고 선택지 + 확률만 낸다 (질문 타입 noul · choice · score). 그래서 `JevBackend`를 상속하고
**요청·응답 모양이 다른 곳만** 덮는다 — 질문 정의(`prompts.jev_change_questions` · `jev_tier_question`) · 문턱(p ≥ 0.5 고정) · 호출 기록 · 재시도는 Jev와 같다.

요청·응답 모양의 근거 (구글 문서 aistudio.google.com/docs/decisions-api — 서브에이전트가 2026-11-25에 읽은 요약. 원문 대조는 못 했다):
  - 엔드포인트  `POST https://generativelanguage.googleapis.com/v1beta/decisions` · 헤더 `x-goog-api-key`
  - 요청 본문   {"model": "gemini-decision-1", "input": <문자열 | 콘텐츠 블록>, "questions": {이름: 질문}}    (Jev의 `state`가 아니라 `input`. JSON 객체를 그대로 못 받는다 —
                문서 권장대로 JSON을 **문자열로 직렬화해 텍스트로** 넣는다)
  - 질문        noul {"type","instructions"} (`criteria`는 선택) · choice {"type","instructions","criteria":{선택지: 설명}} — Jev와 같다
  - 응답        {"answers": {이름: {"type":"noul","noul":p,"confidence"} | {"type":"choice","choice","probabilities","confidence"}}, "usage": {"total_input_tokens", "total_output_tokens", …}}
                **응답에 `model` 필드가 없다** → 요청한 고정 ID가 실제로 답했는지 못 가린다 (run_info의 `model_unreported`)
  - 확률 범위   yes/no는 항상 0.01~0.99 — 문턱 0.5에는 영향이 없다
  - 가격        입력 $0.10/Mtok · 출력 0 (글). 무료 티어는 비용이 0이지만 「제품 개선에 입력이 쓰인다」고 가격 페이지 요약에 적혀 있다 — 우리가 보내는 것은 공개 릴리스 노트·스택 기술 이름뿐이다
  - 한도(Free) 요청 200/분 · 입력 5만 토큰/분 · 1만/일 → 한 요청이 3~4천 토큰이라 **토큰 한도가 먼저** 닿는다. 429를 맞고 재시도하는 대신 미리 속도를 맞춘다(`pace_tpm`).
                유료(Tier 1)는 요청 1,500/분 · 입력 100만 토큰/분 · 5만/일이라 사실상 안 닿는다 — 키가 유료면 `RADAR_GEMINI_PACE_TPM=900000`으로 올린다. 어느 티어인지는 키가 속한
                프로젝트의 결제 설정이 정하고 코드는 알 수 없다 (AI Studio의 API 키 페이지에서 본다)

이 모양에서 Jev와 다르게 한 것 두 가지 (결과를 보기 전에 정했다):
  1) noul 질문의 `criteria`(예/아니오 설명)는 **보내지 않는다** — 문서에서 선택 필드이고 키 이름(`true_description`·`false_description`)을 원문으로 확인하지 못했다. 같은 뜻이 `instructions`에 이미 들어 있다
  2) `state` 객체를 `input` 문자열(JSON 텍스트)로 바꿔 보낸다 — 질문 문구의 `state.title`·`state.body`는 그 JSON의 키 이름이라 그대로 읽힌다
"""
import collections
import json
import os
import time

from .jev_backend import JevBackend
from .keys import find_env_file

BASE_URL = "https://generativelanguage.googleapis.com"
DECISIONS_PATH = "/v1beta/decisions"
MODEL_ID = "gemini-decision-1"
PINNED_MODELS = {MODEL_ID}                   # 문서가 지원하는 모델은 이것 하나다. alias를 만들지 않는다
ALLOWED_HOSTS = {"generativelanguage.googleapis.com"}
INPUT_USD_PER_MTOK = 0.10                    # 정가 환산 — 무료 티어에서는 실제 청구가 0이다 (호출 기록의 cost_usd는 정가 기준)
PACE_TPM = 45_000                            # 기본값 = Free 한도 입력 5만 토큰/분의 90%. 키가 유료(Tier 1 이상)면 RADAR_GEMINI_PACE_TPM으로 올린다 (Tier 1은 입력 100만/분 → 90만)
PACE_ENV = "RADAR_GEMINI_PACE_TPM"
WINDOW_S = 60.0
DEFAULT_FIRST_ESTIMATE = 4_000               # 첫 요청 전에는 얼마나 들지 모르므로 보수적으로 잡는다


def gemini_key():
    """`.env`에서 GEMINI_API_KEY 한 줄만 읽는다 (os.environ은 건드리지 않는다 — jev_backend.typesafe_key와 같은 방식)."""
    f = find_env_file()
    if f:
        for line in f.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("GEMINI_API_KEY="):
                v = line.split("=", 1)[1].strip().strip('"').strip("'")
                if v:
                    return v
    raise SystemExit(".env에 GEMINI_API_KEY가 없다 (RADAR_ENV_FILE로 경로를 줄 수 있다)")


def default_pace_tpm():
    """인자도 없고 환경 변수도 없으면 Free 기준(PACE_TPM). 환경 변수는 비밀이 아닌 설정이라 os.environ에서 읽는다 (키와 달리)."""
    raw = os.environ.get(PACE_ENV)
    if raw is None or not raw.strip():
        return PACE_TPM
    try:
        v = int(raw.strip().replace("_", "").replace(",", ""))
    except ValueError:
        raise SystemExit(f"{PACE_ENV}={raw!r}는 정수가 아니다")
    if v <= 0:
        raise SystemExit(f"{PACE_ENV}={raw!r}는 양수여야 한다")
    return v


class GeminiDecisionBackend(JevBackend):
    PINNED = PINNED_MODELS
    ALLOWED = ALLOWED_HOSTS
    PATH = DECISIONS_PATH
    REPORTS_MODEL = False

    def __init__(self, model=MODEL_ID, *, base_url=BASE_URL, pace_tpm=None, clock=time.monotonic, **kw):
        """pace_tpm: 분당 입력 토큰 상한 — 직전 1분에 쓴 토큰 + 직전 요청만큼이 넘으면 창이 비길 때까지 기다린다 (없으면 default_pace_tpm()).
        clock: 테스트가 시간을 꽂는 자리."""
        self.pace_tpm, self.clock = (pace_tpm if pace_tpm is not None else default_pace_tpm()), clock
        self._window = collections.deque()           # (시각, 입력 토큰)
        self._last_i = DEFAULT_FIRST_ESTIMATE
        super().__init__(model, base_url=base_url, **kw)

    # -- Jev와 다른 자리
    def _load_key(self):
        return gemini_key()

    def _headers(self):
        h = super()._headers()
        h.pop("Authorization")
        h["x-goog-api-key"] = self.key
        return h

    def _body(self, state, questions):
        text = state if isinstance(state, str) else json.dumps(state, ensure_ascii=False)
        qs = {}
        for name, q in questions.items():
            q = dict(q)
            if q.get("type") == "noul":
                q.pop("criteria", None)              # 위 docstring 1)
            qs[name] = q
        return {"model": self.model, "input": text, "questions": qs}

    def _usage(self, data):
        usage = data.get("usage") or {}
        i, o = usage.get("total_input_tokens"), usage.get("total_output_tokens")
        if isinstance(i, int) and not isinstance(i, bool):
            self._window.append((self.clock(), i))
            self._last_i = i
        return i, o

    def _returned_model(self, data):
        return None                                   # 응답에 모델 필드가 없다

    def _cost(self, input_tokens):
        return round(input_tokens * INPUT_USD_PER_MTOK / 1e6, 8)

    def _pace(self):
        """직전 1분에 쓴 입력 토큰이 한도를 넘지 않게 미리 기다린다. 429를 맞고 물러서는 것보다 싸고, 재시도 횟수를 쓰지 않는다."""
        for _ in range(10):                          # 시계가 안 가는 환경(가짜 시계)에서 무한히 돌지 않게
            now = self.clock()
            while self._window and now - self._window[0][0] >= WINDOW_S:
                self._window.popleft()
            used = sum(t for _, t in self._window)
            if not self._window or used + self._last_i <= self.pace_tpm:
                return
            self.retry.SLEEPER.sleep(WINDOW_S - (now - self._window[0][0]) + 0.5)

    def _once(self, body):
        self._pace()
        return super()._once(body)
