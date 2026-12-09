# Decision Radar — 이 레포에서 일하는 법

이 레포는 비공개 개발 레포에서 공개할 코드만 이력째 떼어 낸 사본이다. 처음이면 README부터 읽는다.

이 파일에는 「스택」 절만 남겼다. 레이더가 이 레포를 감시할 때 읽는 의존성 → component 표이고, 코드가 이 표를 읽는다. 나머지 작업 지침은 비공개 레포에만 있다. 문서 · 커밋 메시지의 `HYO-###`는 비공개 작업 관리(Linear)의 이슈 번호다.

## 스택 · 평가셋 · 알려진 병목

기술 결정 기록(결정 기록 repo)의 `jhs-decisions` 스킬이 이 절을 읽고, 이 스택에 영향을 주는 새 릴리스·모델만 골라낸다. 의존성이나 모델을 바꾸면 이 절도 같이 고친다. 관문 · 등급 재분류 · eval judge · 앱 엔진의 모델이나 부르는 방식을 바꾸면 ADR repo `radar-slots.yaml`의 그 자리 `current` · `now_via`도 고친다 — 주간 사슬 `slots` 단계가 코드와 대 보고 어긋나면 Linear에 알린다(`pipeline/slots_drift.py`, HYO-297).

**지금 코드에 있는 것만** 적는다 (2026-10-02, 사용자 결정) — 아직 설계에만 있는 것(Gemini 임베딩 변형 등)은 코드에 들어올 때 추가한다. manifest: `requirements.txt` · `product/requirements.txt` · `arena/requirements.txt` · `registry/requirements.txt` · `infra/compose.yaml` · `desktop/package.json`.

### 의존성 → component

| 의존성 | component |
|---|---|
| PyYAML | skill (`radar.py`) · collector · product |
| openai | pipeline (`pipeline/importance/openai_backend.py` — 관문의 GPT 비교 경로, 운영 관문은 Claude) |
| mcp (MCP 파이썬 SDK 2.x) | product (`radar/mcp_tools.py` — 구독 CLI 엔진의 읽기 도구 서버, HYO-99) |
| anthropic | product (`radar/models.py` — API 엔진, 에이전트 루프는 `radar/loop.py`, ADR 0030) · pipeline (`pipeline/importance/claude_backend.py` — 등급 재분류 API 경로(재생 · `--model claude-sonnet-5-5`), HYO-122) |
| fastapi · uvicorn | desktop (`desktop/backend` — 앱 백엔드, localhost) |
| psycopg 3 (`psycopg[binary]`) | db (`db/` — 앱 DB 접속 · 마이그레이션, 기본 꺼짐 `RADAR_DB=local`, HYO-309) |
| PostgreSQL 19 (Homebrew `postgresql@19`, 앱이 `pg_ctl`로 켜고 끈다 — 상시 서비스 아님) | db (`db/local.py` — 앱 데이터 폴더 `pg/`, HYO-309) |
| ranx · tokenizers (+ ranx가 끄는 numpy·scipy·pandas·numba) | arena (`arena/` — 하네스 지표 · 청크 상한 계량) |
| torch · transformers · sentence-transformers · FlagEmbedding (+ huggingface_hub · safetensors · sentencepiece) | arena (`arena/embed.py` · `arena/strategies/` — 로컬 임베딩 · 희소 인코더 · 재순위, 아래 HF 모델을 돌린다. M1은 mps/cpu) |
| networkx | arena (`arena/graph.py` — S7 그래프 graph@v1 · PPR, HYO-149) |
| rdflib · pyshacl · owlrl | registry (`registry/build.py` — 데이터 등록부 빌드 · SHACL 검사만, 실행 경로는 `registry.json`, HYO-180) |
| Electron 45 · electron-vite 5 · React 19 · Tailwind 4 · shadcn/ui(Radix) · Geist · Pretendard 글꼴 · react-markdown + remark-gfm · remark-frontmatter (npm, `desktop/package.json`) | desktop (E6 데스크톱 앱 화면·껍데기, HYO-49) |
| electron-builder 26 (npm devDependency, `desktop/package.json`) | desktop (설치본 묶기 `npm run app:pack` — `electron-builder.config.cjs`, HYO-251) |
| Elasticsearch (docker `infra/`, 9.5.4 + analysis-nori, basic) | arena |
| Neo4j (docker `infra/`, 5.26.31 + n10s) | arena |

### 외부 모델·서비스

| 모델·서비스 | component |
|---|---|
| Anthropic `claude-sonnet-5-5` (effort medium) — `claude -p`(eval 러너 · eval judge `eval/judge/run_judge.py`, HYO-210 · 제품 구독 CLI 엔진 `engines.ClaudeCliRunner`, HYO-99 · 자리 질의 `pipeline/slots.py` · 관심사 질의 `pipeline/interest.py`, HYO-187 · 관문 주간 등급 재분류 `weekly-tiers`, 2026-12-01부터 HYO-266) · API(스파이크 · 제품 API 엔진 · 재생 `pipeline/replay.py`의 등급 재분류, HYO-122) | eval · product · pipeline |
| Anthropic `claude-haiku-5-5` (effort medium) — `claude -p` 레인 A 관문 (주간 사슬 `DEFAULT_GATE`, 묶음 10, W48부터 — W47까지 OpenAI `gpt-6.1-sol` API, HYO-169) | pipeline |
| OpenAI `gpt-6-luna` (tier-screen, ADR 0007) | eval |
| Hugging Face 로컬 모델 `BAAI/bge-m3`(S3b · S4 · S5) · `nlpai-lab/KURE-v1`(S4.kure dense) · `BAAI/bge-reranker-v2-m3`(S6 재순위) · `naver/splade-v3` · `nlpai-lab/KURE-Sparse-nano`(S3a 희소) | arena |
| OpenAI Codex CLI `codex exec` (구독 ChatGPT 로그인, 모델 `RADAR_CODEX_MODEL` · 없으면 codex 기본, `RADAR_AGENT=codex`일 때만 — 주간 사슬 단계 `pipeline/agent.py` · 앱 엔진 `RADAR_APP_ENGINE=codex-cli` `engines.CodexCliRunner`, HYO-275) | pipeline · product · desktop |

### 평가셋

- 스킬 회귀: 53케이스 정답지(`eval/cases/`)는 비공개다 — 공개 사본에는 없다
- 합성 케이스: `eval/synthetic/` (5케이스 + 음성 대조 6, `run_eval.py --stub --synthetic`) — 53케이스 정답지를 비공개로 두는 공개 사본에서 도는 것 (HYO-235). 스텁만 돌렸다
- 스크립트 테스트: `test_radar.py` 46/46 · `eval/runner/test_leak.py` · `collector/tests/test_collector.py` · `collector/tests/test_snapshot.py` · `collector/tests/test_health.py` · `infra/smoke.py`

### 알려진 병목

2026-12-08 기준이다. 해결되면 지우고, 새로 걸린 것을 적는다.

- **detect 초안이 우리 상황과 안 맞는 것을 올린다** — W50(12/08) 초안 12건 중 4건 기각: 프리릴리스(electron-builder 27 알파) · CUDA 전용 모델(M1에서 못 돈다) · Claude Pro 구독으로 못 쓰는 모델(Fable 5.2) · 같은 계열 큰 모델. 남긴 초안에도 틀린 사실(라이선스 · 우리 버전)이 섞였다. 대책 HYO-297(자리 데이터 · 우리 버전 · LICENSE 본문 대조) · HYO-298(알파 · 베타 · rc 제외)을 12/08에 넣었다 — 효과는 W51 detect(12/15)부터 본다. 실행 기기(M1 · CUDA 없음)를 detect가 보는 곳은 아직 없다. 구독 범위는 ADR repo `radar-slots.yaml` prefer(「Pro 구독」, adr #121)로 점수에만 들어간다
- **소식 검색은 효과를 잰 적이 없다** — detect의 코퍼스 검색(`radar.py snapshot search` BM25 + `corpus_grep`, HYO-201 1·2단계)은 앱 정기 실행에서 꺼져 있다(`run_detect.py --corpus-weeks`로만 켠다). revisit은 11/30부터 최근 8주를 켰다(HYO-263, `RADAR_REVISIT_CORPUS_WEEKS`). 둘 다 효과 측정은 HYO-201(Backlog)
