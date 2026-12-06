# AGENTS.md — Codex 등 코딩 에이전트용 안내

이 파일은 일부러 짧다. **작업 규칙의 단일 원본은 [`CLAUDE.md`](CLAUDE.md)다** — 규칙을 여기에 복사하지 않는다(복사본은 어긋난다). 시작하기 전에 `CLAUDE.md`를 읽고 그대로 따른다.

- 이 레포의 비공개 개발 사본에서는 `CLAUDE.md`가 언어(사용자에게는 한국어) · 작업 절차 · 규율 · 브랜치 → PR 흐름을 말한다.
- 공개 사본의 `CLAUDE.md`에는 「스택」 절(의존성 → component 표 · 외부 모델 · 평가셋)만 남아 있다. 그럴 때 작업 절차는 [`README.md`](README.md)의 「실행하기」 · 「처음 설정」을 따른다.

## 테스트 (macOS · Linux는 `.venv/bin/python`, Windows는 `.venv/Scripts/python`)

```bash
.venv/bin/python pipeline/tests/test_importance.py
.venv/bin/python pipeline/tests/test_slots.py
.venv/bin/python pipeline/tests/test_interest.py
.venv/bin/python pipeline/tests/test_codex_env.py     # Codex 스위치 — 가짜 codex로 모델 없이
.venv/bin/python collector/tests/test_weekly.py
.venv/bin/python collector/tests/test_collector.py
```

고친 곳에 따라 `CLAUDE.md` 「작업 절차」의 나머지 회귀도 돌린다. 모델 · API는 부르지 않는다 — 테스트는 모두 스텁이나 가짜 CLI다.

## Codex 스위치

- 주간 사슬의 모델 단계(관문 · 기술 등급 · 자리 질의 · 관심사 질의)를 구독 `codex exec`로 돌리려면 `.env` 또는 환경에 `RADAR_AGENT=codex`. 기본은 `claude`다.
- 모델은 `RADAR_CODEX_MODEL`(없으면 `-m`을 빼고 codex 기본). 단계별 지정(`RADAR_GATE` · `weekly-tiers --model` · `RADAR_SLOTS_ENGINE` · `RADAR_INTEREST_ENGINE`)이 스위치보다 먼저다.
- 스위치 구현은 `pipeline/agent.py`, `codex exec` 명령줄은 `pipeline/importance/codex_backend.py`의 `build_cmd`. 자세한 사용법은 `README.md` 「Codex로 쓰려면」.
- 앱 엔진은 `RADAR_APP_ENGINE=codex-cli`(없고 `RADAR_AGENT=codex`면 기본) — `product/radar/engines.py`의 `CodexCliRunner`. 가짜 codex는 `product/radar/fake_codex_app.py`(MCP 도구를 실제로 부르고 `--json` 이벤트를 낸다), 회귀는 `product/radar/test_engines.py` · `desktop/backend/test_backend.py`.
- 테스트에서 실제 `codex exec`를 부르지 않는다. 가짜 codex는 `pipeline/tests/fake_codex.py`(환경 변수 `RADAR_CODEX_BIN`에 꽂는다).
- 데스크톱 앱의 detect · revisit 엔진은 아직 Claude 전용이다.
