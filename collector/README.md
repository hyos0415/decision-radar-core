# 수집기 (HYO-71 출처 어댑터)

수집 파이프라인 ①단계. 제한된 출처 풀에서 한 주치 원자료를 모아 **공통 항목 형식**(`item.py`)으로 낸다. 설계와 기준의 근거는 `docs/design/doc-pipeline.md`. 표준 라이브러리 + PyYAML만 쓴다.

```bash
python -m collector.run --out collector/out/<날짜>                          # 여섯 출처 전부 (Reddit 때문에 약 12분)
python -m collector.run --sources hn,github,huggingface --out <폴더>        # 일부만
python -m collector.run --sources vendor --only aws-bedrock --out <폴더>   # AWS What's New만 (공개 목록 15일, HYO-260)
python collector/tests/test_collector.py                                    # 오프라인 테스트
```

**정기 실행 (2026-10-02~)**: 화 16:00 전체 · 목 16:00 AWS만. `--out` 없이 돌면 `collector/out/<UTC 시각>-<label>/`에 쌓인다. 화요일 작업은 **한 줄 `python -m collector.weekly`** — 수집 → 얼림(push) → 등급 → 관문 → detect 입력 → revisit 출처 → 게시 (HYO-99 3단계 · HYO-159). 사슬은 OS와 무관한 이 파이썬 한 곳에 있고, OS마다 다른 것은 예약 등록뿐이다. 예약 등록 스크립트는 macOS(launchd)만 있다 — Windows 작업 스케줄러용 `schedule_windows.ps1`은 2026-12-08에 뺐다(Windows 기기 없음, HYO-300). 다른 OS는 cron 등으로 `python -m collector.weekly`를 건다.

운영 점검은 launchd 별도 작업으로 화요일 19:30에 `python -m roles.ops.weekly`를 실행한다(1단계 점검 → 2단계 진단 → 찾기, 첫 자동 실행 2026-12-15/W51). 기존 `python -m collector.schedule_mac --install`이 주간 사슬 · AWS · 운영 세 작업을 설치한다. 사슬(화 16:00) 뒤 앱 정기 detect · revisit가 돌아야 점검할 결과가 생기므로 사슬 단계와 분리했다. 앱이 꺼져 있으면 보고서에 「확인 못 함」으로 남는다.

```bash
# macOS (launchd — 잠자기 중 놓친 실행은 깨어날 때 돈다). --print는 plist만 보여 준다 (어느 OS에서나)
.venv/bin/python -m collector.schedule_mac --print
.venv/bin/python -m collector.schedule_mac --check [--call] # 예약 실행과 같은 최소 환경으로 claude · 구독 로그인 · git 원격 · 대상 폴더 확인 (등록 안 함, --call = Haiku claude -p 1회)
.venv/bin/python -m collector.schedule_mac --install      # ~/Library/LaunchAgents + launchctl bootstrap. claude를 설치·로그인한 셸에서 — 찾은 경로를 plist RADAR_CLAUDE_BIN · PATH에 넣는다 (launchd는 셸 PATH를 안 읽는다, HYO-182)
.venv/bin/python -m collector.schedule_mac --remove
python -m collector.weekly --dry-run                      # 사슬이 부를 명령만 출력
python -m collector.weekly --from gate --week 2026-W44 [--no-push]   # 중간부터 다시 (앞 단계는 건너뜀)
python collector/tests/test_weekly.py                     # 오프라인 — 가짜 러너 · 임시 git
```

- 관문(`pipeline.profile_filter --gate claude-cli/claude-haiku-5-5`, `RADAR_GATE`/`--gate`로 바꿈 — W47까지 `gpt-6.1-sol` API, HYO-169)은 **수집을 돌리는 기기에 구독 로그인된 `claude`가 있어야** 한다(맥 예약은 plist의 `RADAR_CLAUDE_BIN` — `schedule_mac --check`로 확인). 소식 10개를 한 세션에 묻는다. 일부 소식만 오류(구독 한도 등)로 버려지면 사슬은 계속 가되 `lane_a.json`의 `gate.status == "error"` 수를 `last-weekly.json` gate 단계 detail(`관문 오류 N건 버림`)과 `"warn": true`에 남기고, 끝날 때 콘솔 맨 끝에 `주의 [gate]: …`를 찍는다 (HYO-243). 모델에 물은 소식이 전부 오류면 관문에서 멈추고 feed·게시는 없다 (단계 로그 `collector/out/last-weekly-steps.log` · 예약 작업 콘솔 `last-weekly.log` · 요약 `last-weekly.json`). Sol로 돌리려면 `RADAR_GATE=gpt-6.1-sol` + `.env`의 `OPENAI_API_KEY`.
- **Codex로 돌리기 (HYO-275, 1단계 — 주간 사슬)**: 스위치 하나 `RADAR_AGENT=claude|codex`(기본 `claude`, 환경 변수 → 레포 `.env`). `codex`면 모델 단계 넷이 구독 `codex exec`(ChatGPT 로그인)로 돈다 — 관문 `codex-cli/<모델>` · 주간 등급 `weekly-tiers`(`--model` 기본이 같은 `codex-cli/<모델>`) · 자리 질의 · 관심사 질의(`--engine codex`). 모델은 `RADAR_CODEX_MODEL`, 없으면 `default` = `-m`을 빼고 codex가 고른다(`--ignore-user-config`라 사용자 config.toml이 아니라 codex 내장 기본). 스위치는 **기본값만** 바꾼다 — `RADAR_GATE` · `--gate` · `weekly-tiers --model` · `RADAR_SLOTS_ENGINE` · `RADAR_INTEREST_ENGINE`(`--engine`)이 먼저다. 실행 모양은 관문 때와 같다(`pipeline/importance/codex_backend.py`: 빈 임시 폴더 · `-s read-only` · `--ephemeral` · `--ignore-user-config` · MCP 없음 · `--output-schema` · 프롬프트는 stdin · 실행마다 `OPENAI_API_KEY` · `CODEX_API_KEY` 지움). `python -m collector.weekly --dry-run`이 단계마다 `codex exec` 명령줄을 보여 준다. 맥 예약은 `RADAR_AGENT=codex python -m collector.schedule_mac --check`(codex 경로 · `codex login status`가 ChatGPT인지 · `--call`은 `codex exec` 1회) → `--install`(plist에 `RADAR_AGENT` · `RADAR_CODEX_BIN` · PATH — claude 경로는 안 넣는다). **아직 claude인 것**: 스킬 줄(`RADAR_UNION=on`)과 데스크톱 앱의 detect · revisit 엔진 — 다음 단계. 한도 메시지의 모양은 아직 모른다(관문 때 11/12에 `model_not_found`만 확인) — 실패는 Claude 때와 같이 단계 로그에 그대로 남는다.
- **화제** (`pipeline.topics`, HYO-127 · #399): `feed` 뒤에 얼린 주로 레인 C 화제를 만들어 `topics/<주>.json`에 쓴다 — 모델 없음. 실사용 앱 화제 탭이 이 폴더를 읽는다(전에는 이 단계가 없어 실사용 화제 탭이 늘 비었다). 실패해도 detect는 게시한다. 화제가 없는 지난 주는 `--from topics --week <주>`로 채운다(이미 있으면 「이미 만듦」).
- 게시는 `radar-snapshots`의 `detect/<주>/` · `revisit/<주>/` · `regulation/<주>/`(규제 감지, HYO-294 — `docs/design/regulation.md` §7) · `legal/<주>/`(법무 메모, HYO-305) · `topics/<주>.json`만 커밋·push한다 (그 밖의 경로가 스테이징돼 있으면 거부). 이미 커밋돼 있으면 「이미 만듦」으로 건너뛰고 유료 관문도 다시 돌리지 않는다. detect만 커밋된 주를 다시 돌리면(`--from gate --week <주>`) revisit 출처만 받아 따로 커밋한다.
- **revisit 출처** (`pipeline.revisit_feed`, HYO-159): ADR들의 `revisit_when` 중 웹 `source_hint` URL을 그 자리에서 받아 `revisit/<주>/`(index.json · pages · hints.json)로 얼린다. 같은 주 detect 입력 항목과 주간 수집본 벤더 페이지도 같은 폴더에 복사한다. 데스크톱 실사용 revisit이 이 폴더를 본다 — 모델은 웹에 안 나간다. 실패(네트워크)해도 detect 입력은 게시하고, 앱은 지난 주 출처를 본다. 출처를 하나도 못 받으면 단계 실패로 남는다. 본문이 짧은 페이지(스크립트로 그리는 문서)는 `hints.json`의 `thin`.
- 프로필·대상·ADR 경로는 env `RADAR_PROFILE` · `RADAR_TARGETS` · `RADAR_ADR_DIR`, 없으면 `<레포 부모>/adr/...`.
- **한 기기에서만** 돌린다 (아래 주간 스냅숏 참고) — 기기를 옮길 때는 옛 기기의 예약부터 지운다(`--remove`).

출력: `items.jsonl`(항목 한 줄에 하나) + `run.json`(출처별 요청 수·실패·건수·벤더 규칙 결과·200이 아닌 응답).

**GitHub 토큰 (HYO-271)** — `GITHUB_TOKEN`을 환경 변수 → 레포 `.env`(`collector/envfile.py`, HYO-278 — 예약 실행은 셸 환경 변수를 안 준다) 순으로 보고, 없으면 `gh auth token`으로 `gh` 로그인의 토큰을 빌린다 (`sources/github.py` `token_with_source` — 벤더의 GitHub 릴리스 · `pipeline/union.py`도 같은 함수). 빌릴 때는 stderr에 한 줄 알리고, 어떤 토큰을 썼는지 `run.json`의 `github.auth`(`env` · `dotenv` · `gh` · `none` · GitHub를 안 불렀으면 `unused`)와 GitHub 출처 보고의 `auth`에 남긴다. 내 `gh` 로그인을 쓰지 못하게 하려면 `RADAR_GH_TOKEN_FALLBACK=0`(`off` · `false`도 된다) — 이때 `GITHUB_TOKEN`이 없으면 비인증(`none`)으로 돈다 — 한 줄로 알린다(한도가 작다: 시간당 60회, 검색 분당 약 10회). 맥 예약(launchd)처럼 `.env`에 토큰을 두지 않고 `gh` 로그인에 기대는 기기는 `run.json`이 `gh`로 찍힌다.

**PyPI 의존성의 출처 (HYO-278)** — 대상 repo의 CLAUDE.md에 「의존성 → component」 표(행이 하나라도)가 있으면 PyPI 릴리스 조회 목록은 그 표에서만 나온다(예전 그대로). 표가 없거나 CLAUDE.md가 없는 대상은 `requirements*.txt` · `pyproject.toml`(git 추적 파일 − exclude, 관문과 같은 `pipeline/importance/signals.py` 리더)에서 읽고, 읽은 대상은 `run.json` `dependencies.pypi_from_manifests`에 남는다. 관문의 스택 이름(`pipeline/profile_filter.py` `load_stack`)도 같은 규칙이다.

**User-Agent** — 수집기는 `decision-radar-collector/0.1`로 요청한다(개인 정보 없음). 연락처를 요구하는 출처가 생기면 `RADAR_USER_AGENT`로 통째로 바꾼다 (예: `my-radar/1 (me@example.org)`).

## 주간 스냅숏 (HYO-72)

weekly 예약 실행은 수집이 끝나면 `collector.snapshot freeze --push`로 한 주를 **`corpus@<ISO 주차>`**로 얼려 private data repo `hyos0415/radar-snapshots`(로컬 `../radar-snapshots`, 환경 변수 `RADAR_SNAPSHOT_REPO`)에 push한다. 폴더 형식은 그 repo의 README.

얼린 뒤에는 `.venv` 파이썬으로 `python -m pipeline.importance weekly-tiers`가 돈다 (HYO-122 PR 3) — 관문 등급 파일 `../radar-snapshots/tiers.json`(고정 경로, `RADAR_TIERS`)을 내 스택에 맞춘다. 지문이 바뀐 기술만 Sonnet 5.5(구독 `claude -p` — `claude-cli/claude-sonnet-5-5`, 2026-12-01부터 · HYO-266. 그 전엔 API)로 다시 분류하고, 분류한 게 있으면 그 파일만 커밋·push한다. 보고서는 `collector/out/last-tiers.json`(새 기술 · 지문 바뀜 · 사라진 기술 · 실패 · 호출 · 비용). API로 돌리려면 `--model claude-sonnet-5-5` — 그때 키가 없으면 분류를 건너뛰고 「미분류 N」을 로그에 남긴다. 예약을 바꾼 뒤에는 `schedule_mac --install`을 다시 실행해 등록을 갱신한다.

```bash
python -m collector.snapshot status                    # 얼린 주차 · 안 얼린 실행
python -m collector.snapshot freeze --push             # 손으로 (예약 실행이 실패했을 때)
python collector/tests/test_snapshot.py                # 오프라인 테스트
```

- 한 주 = weekly 실행 ∪ 지난 스냅숏 이후의 aws 실행. 주차는 weekly 시각(KST)의 ISO 주. 이름이 `<UTC>-weekly|aws`인 폴더만 본다 (손으로 돌린 시험 폴더는 빠진다)
- first-seen 원장(`first_seen.jsonl`)으로 다시 나온 항목에 `new: false` — 지우지 않는다
- 벤더 페이지는 전문을 `pages/`에 두고 지난 주와 줄 단위로 비교해 `page-diff` 항목을 만든다. 그래서 수집기는 페이지만 `TEXT_MAX`에서 자르지 않고 블록마다 줄을 바꾼다
- 얼린 주는 고치지 않는다 (같은 주를 다른 실행으로 다시 얼리면 거부). 놓친 주는 다음 manifest의 `missing_weeks`
- 주소를 옮긴 페이지(`vendors.yaml`의 `replaces`)는 옛 페이지를 한 주 `replaced`로 두고, 옛 주소의 마지막 정상 주 이후 날짜 블록을 page-diff로 메운다 (HYO-172). 옛 주소가 **지난주까지 정상**이었으면(주소만 옮김 — 리다이렉트로 받던 본문) 날짜로 메우지 않고 지난주 본문과 줄 비교한다 — 폐기 페이지는 날짜를 못 읽거나 앞으로의 은퇴일이 가장 늦은 날짜라 날짜 메우기로는 그 주 변경이 빠진다 (HYO-175~178)

### 출처 건강 검사 (HYO-172)

얼릴 때 출처마다 지난 4주와 비교해 이상(실패 · 0건 · 절반 미만 · 다른 도메인 · 3주째 그대로 · 등록부에 없음)만 `<주>/source-health.json`에 쓴다. 출처 단위와 항목 수는 데이터 등록부(`registry/registry.json`, HYO-180)로 묶어 센다 — **새 출처 · 통로를 붙이면 `registry/sources.ttl`에도 적는다**(`registry/README.md`). 규칙은 doc-pipeline §4-7. 주간 사슬 `health` 단계가 `.env`의 `LINEAR_API_KEY`로 Linear 이슈를 만든다(없으면 건너뜀 — 앱 「이번 주」 머리 한 줄은 보인다). 일부러 둘 이상은 `source-health.yaml`에 예외로.

```bash
python -m collector.health check --week 2026-W45     # 얼린 주를 다시 검사해 출력만
python -m collector.health alert --week 2026-W46 --dry-run
python collector/tests/test_health.py
```

## 규제 원문 · 변화 감지 (HYO-68 · HYO-291)

설계 `docs/design/regulation.md`. 감시 목록(`watch.yaml` — 법령 · 조문)의 조문을 **국가법령정보 Open API**로 받아 조문 단위로 얼리고, 지난 주 얼린 파일과 비교해 신호를 낸다. 모델은 쓰지 않는다. 키는 `.env`의 `LAW_OC`(`.env.example`) — 요청 주소에 들어가므로 오류 · 출력 어디에도 주소를 남기지 않는다(`collector/regulation/drf.py`).

- **판은 시행일로 고른다** — `target=eflaw`의 `nw=3`(지금 시행 중) · `nw=2`(시행 예정), 본문은 `efYd=<시행일>`. `target=law`는 가장 최근 공포판을 주어 아직 시행 전 조항이 섞인다
- **신호**: `current_changed`(시행 중 조문이 바뀜) · `upcoming_new`(감시 조문을 바꾸는 시행 예정 판이 새로 보임 — **바로 앞 판과 비교**해 한 개정은 한 번만) · `upcoming_due`(그 판의 시행일이 7일 안) · `missing_article`(목록의 조문이 없다). 받기 실패는 `errors`, 종료 코드 1
- **게시판** (`boards.py`, HYO-292): `watch.yaml`의 `boards`(`privacy.go.kr/guide` · `mfds.go.kr/m_1059` · `mfds.go.kr/m_1060`)를 목록에서 읽고, 제목이 `keywords`에 걸린 글만 상세 · 첨부를 받는다(걸리지 않은 글은 상세를 안 받는다 — 사이트 부담). 같은 글은 글 번호, 첨부는 이름으로 알아본다. 신호 `board_new` · `board_changed`(제목 — privacy.go.kr은 첨부만 바꾸고 「_파일수정게시」를 붙인다 · 첨부 이름 · 받은 첨부의 sha256). 식약처는 한 쪽이 닷새치뿐인 주가 있어 지난 수집 이후가 덮일 때까지 쪽을 넘긴다(최대 3). pipc.go.kr은 기본 요청을 막아 쓰지 않는다
- 주간 사슬: `regulation` 단계(HYO-294 — `collector.regulation.run`, 감시 대상마다 laws · boards를 얼려 `regulation/<주>/`) → `legal` 단계(HYO-305 — `collector.regulation.memo`)
- **법무 메모** (`memo.py`, HYO-305): 법령 신호마다 법무 역할(`roles/legal.yaml`, 구독 `claude -p --restricted`, 읽기 도구만)이 사실 프로필 + 조문 원문(현행 · 시행 예정 · 이전 판)만 보고 쟁점 · 가르는 질문을 쓴다 → `scripts/legal/check_memo.py` 통과분만 Linear 이슈(주 3건). 기준선 · 게시판 · 감시 목록 확인 신호는 목록만. 결과 `radar-snapshots/legal/<주>/` — 메모 · 검토 범위 · 입력 목록(등급 · sha256 · 출처)만, 입력 사본은 안 남긴다 (`docs/design/role-legal.md` §5-1)

```bash
python -m collector.regulation.laws --watch watch.yaml --out laws.json [--prev 지난주.json]
python -m collector.regulation.boards --watch watch.yaml --out boards.json [--prev 지난주.json] [--files 첨부폴더]
python -m collector.regulation.memo --watch-root ../adr/regulation --snapshots ../radar-snapshots --week 2026-W51 [--dry-run] [--include-baseline] [--max N] [--no-linear] [--out 폴더]
python collector/tests/test_regulation.py
python collector/tests/test_legal_memo.py
```

## 기준은 설정 파일에 있다

| 파일 | 무엇 |
|---|---|
| `pool.yaml` | 서브레딧·flair, HN 점수·지연, GitHub 두 통로·의존성 repo 덮어쓰기, HF 태스크 — doc-pipeline §4 결정 그대로 |
| `vendors.yaml` | 벤더 → 경로 매핑 (손으로 관리) · 일부러 뺀 것 · 벤더가 아닌 것 · 옮긴 주소(`replaces`) |
| `source-health.yaml` | 출처 건강 검사의 알려진 예외 (HYO-172) |

기준을 바꾸면 파일의 `version`을 올린다. `run.json`에 버전이 남는다.

## 출처별

| 출처 | 모듈 | 요점 |
|---|---|---|
| Reddit | `sources/reddit.py` | RSS, **요청 간격 61초**, top 100 + 기술 flair, 글 ID로 합침. 점수는 없고 통로별 순위만 |
| HN | `sources/hn.py` | Algolia, 25점 이상, **2~9일 전** 글을 하루씩 잘라 받음 (질의당 1,000건 상한) |
| GitHub | `sources/github.py` | 통로 ① 7일 안 ★100 · 통로 ② 8~30일 ★500 · 통로 ③ 스타 급증(topic 검색 후보 → `stargazers/history`; HYO-267: 후보 전부의 ★를 보고서 `star_surge.counts`에 저장하고, 다음 주에 직전 얼린 주차 `runs/`의 값과 비교해 증가분 < `surge_min_week`이면 history를 건너뛴다 — `pool.yaml` `prefilter_by_delta`. 첫 주·기록 없음은 전부 조회, 30일 ≥ 3,000이지만 7일 < 300인 꾸준함은 놓친다) · 의존성 릴리스: ① 대상 repo CLAUDE.md 표(npm 표시 행 제외) → PyPI `project_urls`로 repo 찾기 ② 대상 repo의 모든 `package.json`(dependencies+devDependencies) → npm registry `repository`로 repo 찾기 (`pool.yaml` `dependency_repos`가 먼저) → 릴리스 API (최근 8일) |
| HF | `sources/huggingface.py` | trending 100 + 태스크 7개 × 20 + Daily Papers 7일 |
| 벤더 | `sources/vendor.py` | 규칙(대상 repo 「외부 모델·서비스」 ∪ 살아 있는 ADR의 technology) → `vendors.yaml` 경로. 매핑이 없으면 `run.json`의 `no_route`에 남는다 |
| 공식 보안 채널 | `sources/security.py` | HYO-170 다 (doc-pipeline §4-6). **OSV**: 대상 repo manifest의 PyPI · npm 이름을 버전 없이 `querybatch`로 묻고, 창(8일) 안에 **발행된** 공지 + 악성 패키지 기록(`MAL-`)은 창 안에 **수정된** 것도 → 공지 하나 = 항목 하나(별칭 GHSA · PYSEC 합침). 등급 파일(`RADAR_TIERS`) `retired` 기술은 묻지 않는다. **런타임**: `pool.yaml` `security.runtimes` 피드 — Python `security-announce` · Node.js `vulnerability.xml`(본문이 비어 글 페이지를 받는다). 통로 `security-advisories` · `runtime-security:<이름>` → 레인 A, `meta.dependency`로 관문이 그 기술 하나로 판정(Node.js → electron) |

**대상 repo는 두 목록이다** (2026-10-08, 나안 — 수집은 같이, 결정 기록은 각자의 ADR repo):

| 목록 | 누가 읽나 | 무엇 |
|---|---|---|
| `adr/radar-targets.json` | 스킬 · 제품 · 데스크톱 · `pipeline/`(레인 A) · 수집기 | **내 스택** |
| `collector/targets-collect-only.json` (env `RADAR_COLLECT_ONLY`) | **수집기만** | 다른 사람의 repo — 의존성 릴리스·벤더 규칙에만 합쳐진다. `path` = 이 레포와 같은 부모 아래의 형제 폴더 이름(절대 경로도 됨). 수집 노트북에 클론돼 있어야 하고, 없으면 `run.json`의 `collect_only.missing`에 남는다. **수집 직전에 `git pull --ff-only`로 당긴다**(아무도 그 노트북에서 작업하지 않아 그대로 두면 옛 스택을 읽는다 — 결과는 `collect_only.refresh`). 두 목록에 같은 이름이 있으면 수집을 거부한다 |

내 스택 repo는 당기지 않는다(그 노트북에서 작업하는 사본이다). 단 `radar-targets.json`에 `"mirror": true`가 붙은 항목은 **레이더 전용 읽기 사본**이라 수집 직전에 당긴다(`collect_only.my_mirrors_refresh`) — 예: medical-mate-ai는 작업 사본이 다른 브랜치에 있어 `../medical-mate-ai-radar`(main 클론)를 대상으로 둔다 (2026-10-08). 목록에 있는데 폴더가 없으면 `collect_only.my_targets_missing`에 남는다 — 조용히 빠지면 그 주 수집이 영구히 빈다

**manifest는 git이 추적하는 파일만 읽는다** (HYO-122, `stack.py`) — 수집기(package.json)와 관문(`pipeline/importance`, requirements·package.json·Dockerfile·compose)이 같은 리더를 쓴다. 미추적·ignored 사본(`.dev-data-*` 등)과 `.claude`·`node_modules` 같은 폴더는 안 읽는다. 다른 사람의 사본이 레포 안에 추적돼 있으면 대상 항목에 `"exclude": ["desktop/backend/profiles"]`(root 기준 경로·폴더·glob)를 적는다 (`radar-targets.json` · `targets-collect-only.json` 둘 다). git이 아닌 폴더는 걸어서 읽고 `run.json`의 `github.dependencies.manifests`에 모드(`git`|`walk`)와 뺀 파일을 남긴다.

**등급·관문은 내 스택을 원격 기본 브랜치 HEAD로 읽는다** (HYO-162, `pipeline/basis.py`) — 주간 사슬이 대상마다 `origin`을 `collector/out/targets/repos/<repo>`에 얕게 clone해 두고 맞춘 뒤, 그 사본을 가리키는 대상 목록을 `weekly-tiers`·`profile_filter`에 넘긴다. 작업 사본(다른 브랜치·커밋 안 한 변경·묵은 clone)이 판정에 섞이지 않는다. 원격을 못 읽은 레포는 작업 사본으로 읽고 `last-weekly.json`의 `targets` 줄에 이유를 남긴다. 관문이 읽은 기준(레포별 커밋 · 우리 버전)은 `detect/<주>/basis.json`으로 같이 게시되고, 데스크톱 detect가 실행 직전의 원격 HEAD와 대조해 그 사이 이미 반영된 릴리스를 「이미 반영됨」으로 뺀다. 수집 단계(`collector.run`)는 예전처럼 작업 사본을 읽는다.

## 첫 실행에서 고친 것 (2026-10-02)

- PyPI `project_urls`의 첫 GitHub 링크가 **후원 페이지**(`github.com/sponsors/…`)인 패키지가 있었다(pydantic·uvicorn) → 키 우선순위(Source·Repository 먼저) + 소유자 `sponsors` 제외
- 벤더 규칙의 「경로 없음」에 **로컬 서빙 모델**과 **이 프로젝트 자신**이 섞였다 → `not_vendor`로 분리. ADR의 오픈소스 기술(LEANN·kb-arena)은 대상 repo 의존성이 아니라 GitHub 통로에 안 잡혀서 벤더 매핑에 릴리스 피드로 넣었다
- 남은 「경로 없음」: **TypeSafe Jev** (변경 기록 페이지를 못 찾음. SDK `typesafe_sdk` 릴리스는 의존성 통로로 들어온다)
