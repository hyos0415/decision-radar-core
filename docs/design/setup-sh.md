# 설치 스크립트 한 장 — 루트 `./setup.sh` (HYO-304)

상태: **설계 초안** (2026-12-12). 설계 PR 뒤에 코드 PR이 이어졌다(`setup.sh` · `scripts/setup_dev.sh` · 내보내기 규칙 세 곳 · README) — 이 문서의 §0~§8이 그대로 구현됐고, 구현하며 바뀐 것은 §10에 적는다.
공개 사본(`decision-radar-core`)에서 처음 보는 사람이 **clone 다음 명령 하나로 앱이 뜨는 데까지** 가게 하는 스크립트다. 이 레포의 주인은 setup이 필요 없다(기기를 바꿀 때만).

## 0. 이 PR이 확인 지점이다 — 정해 둔 기본값

| 번호 | 정한 것 | 기본값 | 바꾸고 싶으면 |
|---|---|---|---|
| 1 | 어디까지 해 주나 | 스텁 모드 앱이 샘플 데이터로 뜨는 데까지. 실사용 설정은 **안내만** | 범위를 넓히면 키 · 구독 로그인을 스크립트가 만지게 된다 — 권하지 않는다 |
| 2 | `scripts/setup_dev.sh`와의 관계 | 설치 단계는 `setup.sh` 한 곳, `setup_dev.sh`는 그것을 부른 뒤 **검사만** 한다 (§3) | 두 개를 따로 두면 서로 어긋난다 — 이미 어긋나 있다 |
| 3 | Python | `uv`로 3.12를 받는다. `uv`가 없으면 **멈추고 설치 한 줄을 알려 준다**(몰래 설치하지 않는다) | y/N 확인 후 설치로 바꿀 수 있다 |
| 4 | Node | 없으면 멈추고 안내. 대신 `--backend-only`로 Node 없이 백엔드만 | Node까지 스크립트가 받으면 범위가 커진다 |
| 5 | 위치 | 루트 `./setup.sh` | `scripts/setup.sh`는 내보내기 규칙을 안 바꿔도 된다 (§7) |

## 1. 목표와 멈추는 곳

**목표**: `git clone` → `./setup.sh` → 스텁 모드 데스크톱 앱이 샘플 데이터로 뜨고 Inbox에 초안이 보인다. API 키 · `.env` · 형제 폴더 · 구독 로그인이 없어도 된다.

**멈추는 곳**: 앱이 뜨거나(Node가 있을 때), 백엔드가 `/health`에 답하고 합성 케이스 스텁이 통과하는 것까지(Node가 없을 때, `--backend-only`). 거기서 끝낸다.

스텁이 통과한다는 것은 배관이 이어졌다는 뜻이지 모델 판단을 쟀다는 뜻이 아니다 — 끝 메시지에도 이 한 줄을 넣는다.

## 2. 하지 않는 것

| 하지 않는 것 | 이유 |
|---|---|
| 실사용 설정(`init_radar.py` · `RADAR_APP_MODE=real` · 구독 CLI 로그인) | 키와 로그인은 사람이 직접 한다. 끝 메시지에 README 「처음 설정」으로 가는 한 줄만 찍는다 |
| 주간 예약(launchd) 설치 | 한 기기에서만 돌려야 한다 — 두 기기에서 같은 주를 얼리면 거부되고 push가 엇갈린다. 설치 스크립트가 무심코 깔 일이 아니다 |
| Postgres(`postgresql@19`) 설치 | **스텁 모드는 DB를 쓰지 않는다**(앱 DB는 실사용 모드에서만 켠다 — `docs/design/db.md`). setup에 brew를 넣지 않는다 |
| Elasticsearch · Neo4j · 로컬 임베딩 모델(torch 등) | 검색 실험 하네스(`arena/`) 몫이다. 앱 스텁 경로에 필요 없다 |
| 시스템에 무언가 설치(brew · apt) | 설치하는 것은 이 폴더 안(`.venv` · `desktop/node_modules`)과 `uv`가 받는 3.12뿐이다 |
| 공개 push · 태그 | 별개 일이다 — §8 |

## 3. `setup_dev.sh`와의 관계 (이 설계의 핵심 결정)

지금 둘이 어긋난 곳: README는 `registry/requirements.txt`까지 깔라 하고 `setup_dev.sh`는 안 깐다. 시스템 Python 3.12를 요구하는 것도 README의 「3.12를 따로 설치」와 다르다. 설치 경로가 둘이면 한쪽만 고쳐진다.

**결정**:

- `./setup.sh` — 처음 온 사람의 길. 설치(Python · 의존성 · Node · npm ci)와 앱 띄우기 안내까지.
- `scripts/setup_dev.sh` — 개발자의 길. 안에서 `./setup.sh --no-start`를 부른 뒤 **검사만** 더한다(백엔드 회귀 · lint · build). 설치 단계 코드는 `setup_dev.sh`에서 지운다.

설치하는 의존성 파일:

| 파일 | 기본 | 이유 |
|---|---|---|
| `requirements.txt` | 설치 | 스킬 · 수집기 · 제품의 공통(PyYAML) |
| `product/requirements.txt` | 설치 | 앱 백엔드(fastapi · uvicorn) · 제품(anthropic · mcp) · `psycopg` — psycopg는 DB를 켤 때만 import하지만 같은 파일이라 같이 깔린다 |
| `registry/requirements.txt` | **`--with-registry`일 때만** | 데이터 등록부를 **빌드 · 테스트**할 때만 쓴다(실행 경로는 `registry.json`만 읽는다 — 그 파일 머리말). 처음 사람에게 rdflib · pyshacl을 강요하지 않는다. README의 설치 줄도 이 구분에 맞춰 고친다 |
| `arena/requirements.txt` | 설치 안 함 | torch 등 수 GB — 검색 실험용 |

## 4. 단계

각 단계는 **다시 돌려도 안전하다** — 이미 된 것은 「있음, 건너뜀」이라고 말하고 지나간다.

| 단계 | 하는 일 | 실패하면 (한국어 한 줄 + 고치는 명령) |
|---|---|---|
| 0. 환경 점검 | Apple Silicon macOS인지 · 레포 맨 위에서 돌았는지 · `RADAR_*` 환경 변수가 셸에 있는지 본다 | macOS가 아니면 「이 스크립트는 Apple Silicon macOS만 확인했다」고 알리고 멈추지 않고 계속하되 보증하지 않는다는 한 줄만 찍는다 (§6) |
| 1. Python 3.12 | `uv python install 3.12` → `uv venv --python 3.12 .venv`. `.venv`가 이미 3.12면 그대로 쓰고, 3.12가 아니면 **지우지 않고** 「`rm -rf .venv` 하고 다시」라고만 말한다 | `uv`가 없으면: 「`uv`가 없다 — 설치: `brew install uv` 또는 https://docs.astral.sh/uv/ 의 안내」 |
| 2. 의존성 | `uv pip install -r requirements.txt -r product/requirements.txt` (`--with-registry`면 registry 것도). 끝에 `pip check`에 해당하는 `uv pip check` | 어느 파일에서 실패했는지 파일 이름을 말한다 |
| 3. Node | `node`가 있고 20 이상(CI는 22)인지 본다 | 없으면: 「Node 22가 없다 — `brew install node@22`. Node 없이 백엔드만 보려면 `./setup.sh --backend-only`」 |
| 4. 앱 의존성 | `cd desktop && npm ci` | 로그를 끝 20줄만 보인다 |
| 5. 첫 결과 확인 | 합성 케이스 스텁(`python product/radar/run_eval.py --stub --synthetic`)이 통과하는지 본다 — 평범한 `--stub`은 공개 사본에서 케이스가 없어 멈추므로 쓰지 않는다 | 실패하면 설치는 됐다고 말하고, 어느 검사가 막혔는지 출력한다 |
| 6. 끝 메시지 | 앱 띄우는 명령 · 실사용 설정은 README 「처음 설정」 · 스텁 통과의 뜻(§1) | — |

**`--backend-only`**: 3 · 4단계를 건너뛰고, 5단계 대신 백엔드를 스텁 모드로 잠깐 띄워 `/health`를 확인한 뒤 끈다. 끝 메시지는 「Node를 깔면 `./setup.sh`를 다시 돌린다」.

**`--no-start`**: 끝 메시지에서 앱 띄우는 안내를 빼고 설치와 확인만 한다. `setup_dev.sh`가 부를 때 쓴다.

### 앱은 어떻게 띄우나

`cd desktop && npm run dev` (화면을 보며 고칠 때와 같다). 설치본(`npm run app:pack`)은 **setup.sh가 만들지 않는다** — 묶을 때 셸의 `RADAR_*` 환경 변수가 설치본 안에 그대로 적혀 들어가고(README 「실행하기」), 설치본은 묶은 기기의 경로가 들어가 다른 기기에서는 돌지 않기 때문이다. 처음 사람의 첫 결과에 설치본은 필요 없다.

만약 이후에 setup.sh가 묶기까지 하게 바꾼다면: 묶기 전에 `env -u`로 `RADAR_*`를 모두 지우고, 묶은 뒤 출력의 환경 줄이 「없음 — 스텁 모드」인지 확인해야 한다. 지금 설계는 이 위험을 아예 피하려고 묶지 않는다.

### 0단계의 `RADAR_*` 점검

셸에 `RADAR_APP_MODE=real` 같은 값이 남아 있으면 `npm run dev`가 실사용 모드로 뜨려 하다 시작 검사에서 거부된다. 처음 사람에게는 이유를 알 수 없는 실패다. 그래서 0단계에서 `RADAR_*`가 하나라도 있으면 **이름만** 나열하고(값은 찍지 않는다 — 키가 들어 있을 수 있다) 「스텁으로 돌리려면 `env -u`로 지우거나 새 셸에서」라고 알린 뒤 멈춘다.

## 5. 메시지의 말투

- 한국어. 단계마다 `== N/6 이름`을 찍는다(`setup_dev.sh`와 같은 모양).
- 실패 한 번에 한 줄 — **무엇이 없고, 무엇을 치면 되는지**. 스택 트레이스는 `--verbose`일 때만.
- 하지 않은 것은 하지 않았다고 말한다(「실사용 설정은 하지 않았다 — README 「처음 설정」」). 조용히 건너뛰지 않는다.

## 6. 플랫폼

Apple Silicon macOS만 확인한다(이 레포의 개발 · 검증 기기와 같다). Linux는 시험하지 않았다 — 스크립트가 막지는 않되 「확인하지 않았다」고 찍는다. **새 Windows 분기를 더하지 않는다.**

## 7. 공개 사본 규칙 (내보내기와 만나는 곳)

이 스크립트는 공개 사본 안에서 돈다. 그래서:

- **참조는 내보내는 경로만** — 비공개 경로(`eval/cases` · `experiments/` · `usage/` · `scripts/export_public.py` · 내보내기 테스트)를 부르지 않는다. 내보내지 않는 파일을 부르면 공개 사본에서만 깨진다.
- **내보내기 규칙은 다음 코드 PR에서 바꾼다** — 이 PR에서는 건드리지 않는다. 바꿀 것: `scripts/export_public.py`의 `INCLUDE`에 `"setup.sh"` 한 줄 · `docs/public-core.md` 표에 한 줄 · `scripts/test_export_public.py` 기대값. `docs/design/`은 이미 `INCLUDE`에 있어 이 문서는 다음 내보내기에 저절로 나간다.
- **새 경로라 옛 이력은 안 바뀔 것으로 본다** — 그래도 가정이다. 코드 PR에서 `test_export_public.py`(2\~3분)로 「갈라짐」이 안 나오는지 확인한다. 갈라지면 그때 멈추고 다시 정한다.
- **내보내기 테스트에 더할 검사**: 내보낸 트리에 `setup.sh`가 있다 · 실행 비트가 있다(`git`의 mode 100755) · `bash -n`을 통과한다 · 안에서 부르는 경로가 모두 내보낸 트리에 있다.
- **`--dry-run`**: 스크립트에 `--dry-run`을 둬서 각 단계가 하려는 명령만 찍게 한다. 내보내기 테스트가 네트워크 · 설치 없이 단계 목록과 경로를 확인하는 데 쓴다.

## 8. 이 설계 밖 (이어서 할 일, 순서대로)

1. 이 문서 PR 승인 → merge (사람이)
2. 코드 PR: `setup.sh` · `setup_dev.sh`가 그것을 부르게 정리 · 내보내기 규칙 세 곳 · README 「실행하기」를 `./setup.sh`로 · 내보내기 테스트 검사
3. 재내보내기 → `PUBLIC-EXPORT-REPORT.md`를 **사람이 본다**
4. 보고서를 본 뒤에만 공개 push와 태그 — 공개는 되돌릴 수 없다. 공개 사본의 README 버전 표기 어긋남도 이때 정리한다
5. 웹 데모는 그 뒤. 지금 범위에 넣지 않는다

## 9. 열린 질문 (정답 모름 — 코드 PR 전에 정한다)

- `uv` 설치를 스크립트가 물어서 해 줄지(y/N). 기본은 **안 한다** — 원격 스크립트를 받아 실행하는 줄을 공개 저장소의 설치 스크립트에 넣는 것이 신뢰 문제라서다.
- 합성 케이스 스텁이 몇 초인지 아직 재지 않았다. 오래 걸리면 5단계를 `--quick`에서 뺀다.
- `uv python install 3.12`가 받는 3.12 빌드로 `pip check` 수준 검사와 `desktop/backend/test_backend.py`가 그대로 통과하는지 — 코드 PR에서 **빈 기기 상태에 가까운 환경**(`.venv` · `node_modules` 없는 새 clone)에서 한 번 돌려 확인한다.

## 10. 구현하며 바뀐 것 · 확인한 것 (2026-12-12)

- **5단계 결과는 종료 코드만 믿지 않는다** — `run_eval --stub --synthetic` 출력에서 통과 · 실패 · 음성 대조 숫자를 읽어 보인다(합성 5개 통과 · 음성 대조 6/6 잡힘). 실패가 하나라도 있거나 숫자가 안 읽히면 멈춘다.
- **`--verbose`** 를 더했다: 실패 로그를 끝 20줄이 아니라 전부 보인다.
- **빈 새 clone에서 확인**: `--backend-only` 6.8초(Python 3.12.12 · 의존성 · 스텁 · `/health` 응답), 같은 clone에서 전체 실행 40초(`.venv` 재사용 · `npm ci` 포함). `uv` 없음 · Node 없음 · 3.12가 아닌 `.venv` 세 경우는 한국어 한 줄로 멈춘다. **앱 창을 띄워 보지는 않았다** — `npm run dev`까지만 안내한다.
- §9의 열린 질문 중 둘은 닫혔다: 합성 스텁은 4초 · `npm ci`는 7초(npm 캐시가 있는 기기 — 빈 기기는 더 걸린다, 재 보지 않았다) · `uv`의 3.12로 백엔드 스텁 `/health`가 뜬다. `uv` 설치 y/N은 계속 **안 한다**.
- 내보내기 테스트는 `EXPORT_TEST_BRANCH`(기본 `main`)로 merge 전의 PR 브랜치도 시험할 수 있다 — `export_public.py --branch`를 그대로 넘긴다.
