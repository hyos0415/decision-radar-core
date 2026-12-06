# Decision Radar

내 코드에 닿는 기술 변화를 매주 골라 결정 초안으로 올리고, 사람이 받아들인 결정을 실험까지 이어 주는 도구입니다.

*Each week, Decision Radar picks out the library and model changes that actually touch my code, drafts decision records (ADRs) for them, and carries the ones a human accepts into isolated experiments. Docs are in Korean.*

## 하는 일

내가 쓰는 라이브러리와 모델은 매주 새 버전이 나옵니다. 레이더가 한 주에 모으는 소식은 2,300\~3,100건이고, 그중 내 코드에 실제로 닿는 것은 스무\~서른 건뿐입니다. 레이더가 그걸 골라 결정 초안으로 올리고, 결정은 사람이 합니다.

```mermaid
flowchart LR
  A[매주 수집<br/>릴리스 노트 · 보안 공지 · 모델 출시] --> B[관문<br/>소식마다 변화 종류 분류]
  B --> C[detect<br/>우리 스택과 대 보고<br/>결정 초안 쓰기]
  C --> D{사람이 검토<br/>데스크톱 앱}
  D -- 받아들임 --> E[실험<br/>격리된 사본에서]
  E --> F[결정 기록 · 코드 반영<br/>사람이 정함]
  D -- 보류 · 기각 --> G[revisit<br/>재검토 조건을 매주 확인]
  G -. 조건 충족 .-> D
```

- **관문**: 수천 건의 소식을 보안 · 호환 깨짐 · 지원 종료 같은 변화 종류로 분류해 볼 것만 남깁니다. 정답 118건으로 모델을 견줘 고른 Claude Haiku가 묶음 10건씩 봅니다.
- **detect**: 에이전트가 남은 소식을 우리 스택의 의존성 표와 대 보고 결정 초안(ADR)을 씁니다. 영향 범위 · 근거 · 상태 같은 틀리면 안 되는 칸은 프롬프트가 아니라 코드(`radar.py` · `product/radar/`)가 맞춥니다.
- **검토**: 초안은 데스크톱 앱 Inbox로 옵니다. 받아들이거나 기각하는 결정은 사람이 합니다. 레이더는 결정 기록의 상태를 바꾸지 않습니다.
- **실험**: 받아들인 결정은 앱에서 「실험해 보기」로 바로 잽니다. 버전 올림은 대상 프로젝트의 격리된 사본에서 기존 검사를 앞뒤로 돌리고, 통과하면 PR 초안을 엽니다. 임베딩 교체는 검색 정답지로 지금 모델과 짝 비교합니다.
- **revisit**: 보류하거나 기각한 결정에는 "이게 바뀌면 다시 본다"는 조건을 적어 둡니다. 레이더가 매주 그 조건을 확인합니다. 큰 파일은 목차 → 찾기 → 줄 범위로, 긴 페이지는 나눠서 읽고, 실제로 읽은 부분만 근거로 인정합니다.

## 실행하기

이 사본만으로는 API 키 · 실제 모델 없이 도는 것까지 돌릴 수 있습니다. 실제 주간 실행에는 수집 스냅숏과 결정 기록 레포가 더 필요합니다(만드는 법은 아래 「처음 설정」). Python 3.12, Node 22. 시스템 `python`이 3.12가 아니면(더 새롭거나 오래됐으면) 3.12를 따로 설치해 그 인터프리터로 가상환경을 만듭니다(`python3.12 -m venv .venv`, 또는 uv · pyenv).

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt -r product/requirements.txt -r registry/requirements.txt

python product/radar/run_eval.py --stub --synthetic        # 합성 케이스 5개 + 음성 대조 6개
python .claude/skills/jhs-decisions/scripts/test_radar.py  # 안전 규칙층
python desktop/backend/test_backend.py                     # 앱 백엔드 (스텁 · 임시 폴더)
python pipeline/tests/test_tryout.py                       # 버전 올려 보기 + 변이 검사

cd desktop && npm ci && npm run app:pack                   # 데스크톱 앱을 설치본으로 묶기 (스텁 모드, 예시 데이터)
open "dist/mac-arm64/Decision Radar.app"                   # macOS Apple Silicon
```

스텁 통과는 배관이 맞게 이어졌다는 뜻일 뿐, 모델의 판단을 잰 것은 아닙니다.

npm · Electron 없이 파이썬 백엔드만 띄워 API를 보려면(스텁 모드, 키 · 모델 없음) 이렇게 합니다. 주소는 `http://127.0.0.1:<포트>`이고 `/health`로 확인합니다.

```bash
python desktop/backend/server.py --port 8765 --data-dir /tmp/radar-demo
curl http://127.0.0.1:8765/health
```

실사용 모드도 같은 방법으로 띄울 수 있습니다: `RADAR_APP_MODE=real python desktop/backend/server.py --port 8765` (데이터 폴더는 `RADAR_APP_DATA`, 아래 「처음 설정」 5).

설치본은 이 레포의 백엔드를 띄웁니다. 묶을 때 레포 위치를 적어 두므로 레포를 옮기면 다시 묶습니다. **`npm run app:pack`은 `RADAR_*` 환경 변수가 없는 셸에서 돌립니다.** 묶을 때 셸에 있던 `RADAR_*`(`RADAR_APP_MODE=real` 등)가 설치본에 그대로 적혀 들어가기 때문입니다(`desktop/scripts/pack.mjs` — 묶기가 끝나면 적힌 환경을 한 줄로 보여 주고, 없으면 「없음 — 스텁 모드」라고 나옵니다). 스텁 설치본을 원하면 이 줄이 「없음」인지 확인합니다. 설치본 파일은 릴리스에 올리지 않습니다. 묶은 기기의 경로가 들어가고 서명이 ad-hoc이라 다른 기기에서는 돌지 않기 때문입니다. 화면을 고치면서 볼 때는 `npm run dev`를 씁니다. Windows 설치본(`dist\win-unpacked`)은 확인하지 않았습니다.

### 실제 모델로 돌릴 때

실행 엔진은 둘입니다. 아래 `--engine`은 `product/radar/run_eval.py --model anthropic` 같은 터미널 명령에 주는 옵션이고, 데스크톱 앱 실사용 모드(「처음 설정」 5)는 같은 선택을 환경 변수 `RADAR_APP_ENGINE`(`claude-cli` 또는 `api`, 기본 `claude-cli`)으로 합니다. 앱은 여기에 더해 Codex(`codex-cli`)로도 돌 수 있습니다(아래 「처음 설정」의 「Codex로 쓰려면」).

- **API 키**(`--engine api`): `.env`의 `ANTHROPIC_API_KEY`로 부릅니다. 다른 사람이 쓰거나 서비스로 돌릴 때는 이 경로를 씁니다.
- **내 Claude Code 로그인**(`--engine claude-cli`): 내 기기에 설치하고 로그인한 공식 `claude` CLI를 `claude -p`로 부릅니다. 이 도구는 인증 정보를 읽거나 저장하지 않습니다. 로그인도 공식 CLI의 흐름(`claude auth login`)에 맡깁니다. 구독 사용은 [Anthropic의 약관과 사용 한도](https://code.claude.com/docs/en/legal-and-compliance)를 따릅니다. 그 한도는 개인의 일반적인 사용을 전제로 합니다.

## 처음 설정

내 프로젝트를 감시하며 주마다 돌리려면 레포 두 개(결정 기록 · 수집 스냅숏)가 더 필요합니다. `scripts/init_radar.py`가 뼈대를 만듭니다. 순서대로 따라 합니다.

**1. 준비물**

- Python 3.12, Node 22, git
- `claude` CLI를 설치하고 Claude 구독 계정으로 로그인해 둔 것 (`claude auth login`). 기본 엔진이 이 CLI를 `claude -p`로 부릅니다. API 키로 돌리려면 `.env`의 `ANTHROPIC_API_KEY`와 `--engine api`
- `GITHUB_TOKEN`: GitHub API로 릴리스 · 저장소 소식을 받을 때 씁니다. 환경 변수 → 이 레포의 `.env` → `gh auth token`(내 `gh` 로그인) 순으로 찾습니다. 맥 예약 작업은 셸 환경 변수를 받지 못하니 `.env`에 두면 됩니다. **`gh` 로그인의 토큰을 빌릴 때는** 수집이 한 줄로 알립니다. 어떤 토큰을 썼는지는 수집 기록 `run.json`의 `github.auth`에 `env` · `dotenv` · `gh` · `none`으로 남습니다. 내 `gh` 로그인을 쓰지 못하게 하려면 `RADAR_GH_TOKEN_FALLBACK=0`입니다. **셋 다 없으면(`none`)** 한 줄로 알리고 인증 없이 돕니다. 그때는 한도가 작아(시간당 60회, 검색은 분당 약 10회) 저장소 검색과 릴리스 조회 대부분이 실패하고 소식이 거의 모이지 않으니 토큰을 권합니다
- 수집기가 보내는 User-Agent는 `decision-radar-collector/0.1`로 개인 정보가 없습니다. 연락처를 요구하는 출처에 쓰려면 `RADAR_USER_AGENT`로 바꿉니다
- `gh` CLI(선택): 결정 초안을 ADR repo의 검토 PR로 올릴 때 씁니다. 없으면 앱 Inbox에서만 검토합니다 (`RADAR_REVIEW=app`)

**2. 받아서 스텁 앱까지**

위 「실행하기」의 명령을 먼저 한 번 돌려 환경이 맞는지 봅니다. 여기까지는 키도 모델도 쓰지 않습니다.

**3. 두 레포의 뼈대 만들기**

```bash
python scripts/init_radar.py --target ../my-project            # 감시할 내 프로젝트 (여러 번 줄 수 있다)
# 기본 위치는 이 레포 옆 ../adr · ../radar-snapshots. 바꾸려면 --adr <폴더> --snapshots <폴더>
```

만드는 것은 아래뿐이고, 이미 있는 파일은 건드리지 않습니다(다시 돌려도 안전). 원격을 만들거나 push하지는 않습니다.

| 폴더 | 파일 | 용도 |
|---|---|---|
| ADR repo (`../adr`) | `docs/adr/` | 결정 기록. 파일 이름과 머리말 형식은 그 안의 `README.md` |
| | `radar-targets.json` | 감시할 프로젝트 목록 (이 폴더 기준 상대 경로) |
| | `radar-profile.yaml` | 「새로 볼 만한 것」을 고르는 관심사. 예시를 자기 것으로 바꿉니다 |
| | `radar-stack-extra.json` | 매니페스트에 없는 기술 추가분 (아래) |
| 수집 스냅숏 repo (`../radar-snapshots`) | `tiers.json` · `first_seen.jsonl` | 주간 사슬이 채우는 상태. 폴더 형식은 그 안의 `README.md` |

대상 프로젝트의 스택은 `requirements*.txt` · `pyproject.toml` · `package.json`(git이 추적하는 파일)에서 읽어 기술 등급을 매깁니다. 수집기가 PyPI 릴리스를 조회할 의존성은 루트 `CLAUDE.md`의 「의존성 → component」 표가 있으면 **그 표에서만** 고르고, 표가 없으면 `requirements*.txt` · `pyproject.toml`에서 읽습니다(npm은 항상 `package.json`). 무엇을 볼지 표로 직접 정했다면 매니페스트를 더하지 않기 때문입니다. 수집 스냅숏에는 남의 글 원문이 들어가니 비공개로 둡니다.

**4. 원격 붙이기**

GitHub에서 비공개 repo 두 개를 빈 채로 만들고 붙입니다. 앱 실사용 모드는 ADR repo가 `main` 브랜치이고 origin이 있어야 열립니다.

```bash
git -C ../adr remote add origin <ADR repo 주소> && git -C ../adr push -u origin main
git -C ../radar-snapshots remote add origin <data repo 주소> && git -C ../radar-snapshots push -u origin main
```

**5. 실사용 모드 환경 변수**

폴더를 기본 위치에 뒀다면 `RADAR_APP_MODE=real`만 있으면 됩니다. 다른 곳에 뒀다면 `RADAR_REAL_ADR`(ADR repo) · `RADAR_SNAPSHOT_REPO`(수집 스냅숏 repo)를 더하고, 사슬이 읽는 `RADAR_TARGETS` · `RADAR_PROFILE` · `RADAR_ADR_DIR` · `RADAR_TIERS`도 같은 위치로 맞춥니다. `init_radar.py`가 끝에 내 폴더에 맞는 값을 찍어 줍니다.

```bash
RADAR_APP_MODE=real npm run dev      # desktop/ 에서. 시작 검사에 걸리면 이유를 한 줄로 말하고 열지 않습니다
```

실사용 모드의 데이터 폴더는 기본 `~/.decision-radar`이고 `RADAR_APP_DATA`로 바꿉니다. **이력이 없는 새 폴더의 첫 시작은 사용량을 쓰는 것을 꺼 둔 채 열립니다** — 정기 실행 · API 그림자 · 스킬 그림자가 꺼지고, 이 선택은 `<데이터 폴더>/real-defaults.json`에 남아 재시작해도 같습니다. 시작 로그에 무엇을 꺼 뒀는지 한 줄 나옵니다. 켜려면 `RADAR_SCHEDULE=on RADAR_SHADOW=on RADAR_SKILL_SHADOW=on`으로 시작하거나 그 파일의 `schedule` · `shadow`를 `true`로 고칩니다. 환경 변수를 직접 준 칸은 언제나 그 값이 이깁니다. 이미 이력이 있는 폴더는 예전처럼 켜진 채 열립니다.

**6. 주간 사슬을 미리 보기**

```bash
python -m collector.weekly --dry-run     # 부를 명령만 출력 (모델 · 네트워크 없음)
```

모델 없이 사슬의 뼈대를 돌려 보려면 단계를 스텁으로 따로 부릅니다. 수집(네트워크는 쓰고 모델은 안 씁니다) → 등급(스텁) → 관문(스텁) 순이고, 등급 값은 가짜라 배관 확인용일 뿐입니다. 스텁 등급은 실제 `tiers.json`이 아닌 따로 정한 파일에 씁니다.

```bash
python -m collector.run --sources hn,huggingface --out collector/out/try
python -m pipeline.importance weekly-tiers --model stub --no-push --tiers collector/out/try-tiers.json
python -m pipeline.profile_filter run --snapshot collector/out/try --profile ../adr/radar-profile.yaml \
  --gate stub --tiers collector/out/try-tiers.json --out collector/out/try-gate
python -m pipeline.detect_feed --run collector/out/try-gate --out collector/out/try-feed
```

마지막 줄이 detect 입력(`feed.json` · `funnel.json` 등)을 `collector/out/`에 만듭니다. **앱의 detect는 이 폴더를 읽지 않습니다.** 앱이 읽는 것은 `radar-snapshots/detect/<주차>/`뿐이고, 이는 주간 사슬의 게시 단계가 만들어 push한 것을 앱이 받아 옵니다. 그러니 위 스텁 결과는 배관 확인용이고, 앱에서 처음 볼 수 있는 주는 실제 사슬을 손으로 한 번 돌리거나(`python -m collector.weekly`, 위 어림처럼 구독 세션을 씁니다) 예약이 도는 첫 화요일을 기다려야 생깁니다. 스텁 경로에서는 `feed.json`이 비어 있어도(`[]`) 정상입니다 — HN · Hugging Face 소식은 내 스택의 릴리스가 아니고, 스텁 관문은 판단하지 않습니다.

위 수집은 GitHub를 부르지 않습니다. 토큰 · 의존성 읽기를 확인하려면 `--sources github`로 수집합니다(토큰이 없으면 몇 분 걸리고 대부분 한도에 막힙니다). 그 기록 `run.json`에서 어떤 토큰을 썼는지는 맨 위 `github.auth`에, 조회한 의존성은 `sources.github.dependencies`에 있습니다(`pypi_from_manifests`는 `CLAUDE.md` 표가 없어 매니페스트에서 PyPI 의존성을 읽은 대상 목록).

**승인한 초안은 `proposed`로 남습니다.** 앱에서 초안을 승인하거나(Inbox) 그 검토 PR을 merge하면 결정 기록이 `status: proposed`로 ADR repo에 생깁니다. 채택 · 기각 · 보류는 별도의 사람 결정입니다. 앱의 Decisions 「제안」에서 status를 골라 status PR을 올려 merge하거나, 파일의 `status`를 직접 고칩니다. 그러니 방금 승인한 결정이 `proposed`로 보이는 것은 정상입니다.

**7. 예약**

한 기기에서만 예약합니다. 두 기기가 같은 주를 얼리면 두 번째는 거부되고 push가 엇갈립니다.

```bash
python -m collector.schedule_mac --check       # macOS: 예약과 같은 환경으로 claude · 로그인 · git 원격 · 대상 폴더 확인 (등록 안 함)
python -m collector.schedule_mac --install     # 확인이 통과하면 작업 둘을 등록
# Windows: collector/schedule_windows.ps1 (사용법은 collector/README.md)
```

`--install`이 등록하는 작업은 둘입니다. **화 16:00 주간 사슬**(`python -m collector.weekly`: 수집 → 얼림 → 등급 → 관문 → detect 입력 → 게시)과 **목 16:00 AWS What's New 수집**(AWS 공지만 따로 받습니다)입니다. AWS 목록은 공지가 몰리면 한 주 사이에 밀려나서, 주 1회 수집만으로는 빠지는 공지를 주중에 한 번 더 받아 줍니다. 요일 · 시각은 `--weekly-day` `--weekly-time` `--aws-day` `--aws-time`으로 바꿉니다.

**한 주에 드는 구독 세션** — 아래는 레포 주인이 두 프로젝트를 감시하며 관찰한 값입니다. 프로젝트 수 · 소식 수에 따라 달라지니 어림으로만 봅니다. 한도는 구독 요금제를 따릅니다.

- 관문(`claude -p`): 소식 10개를 한 세션에 묻습니다. 소식이 250개 안팎이면 세션 25개쯤
- detect: 프로젝트 둘에서 17\~21세션쯤
- 기술 등급: 의존성이 바뀌어 지문이 달라진 기술만 다시 분류합니다. 바뀐 게 없으면 0
- 처음 한 번은 등급을 전부 매기느라 더 듭니다. 첫 주는 `--dry-run`으로 단계를 본 뒤 한 단계씩(`--from <단계>`) 돌려 보는 편이 안전합니다

**스택에 기술 더하기** — 모델 id나 외부 서비스(예: 쓰는 LLM, 호스팅 서비스)처럼 의존성 파일에 안 나오는 기술은 ADR repo의 `radar-stack-extra.json`에 적습니다. 항목 하나는 `{"name": "…", "usage": "무엇에 쓰나", "source": "어디서 알았나"}`입니다. 찾는 순서는 환경 변수 `RADAR_STACK_EXTRA`(파일 경로) → ADR repo의 `radar-stack-extra.json` → 이 레포 기본값(`pipeline/importance/stack-extra.json`)이고, 어느 파일을 썼는지는 주간 보고서(`collector/out/last-tiers.json`의 `stack_extra`)에 남습니다.

**Codex로 쓰려면** — Claude Code 대신 OpenAI Codex CLI(ChatGPT 구독)를 쓰는 사람을 위한 스위치입니다. 주간 사슬의 모델 단계(관문 · 기술 등급 · 자리 질의 · 관심사 질의)를 구독 `codex exec`로 돌립니다. 켜지 않으면 예전과 같고 기본은 Claude입니다.

- 준비: `codex` CLI를 설치하고 ChatGPT 계정으로 로그인합니다(`codex login`, 확인은 `codex login status`가 「Logged in using ChatGPT」). API 키 로그인이 아니라 구독 로그인이어야 합니다. 도구는 실행마다 `OPENAI_API_KEY` · `CODEX_API_KEY`를 환경에서 지워 구독으로만 돌립니다
- 켜기: `.env`에 `RADAR_AGENT=codex`(또는 셸 환경 변수). 값은 `claude`(기본) · `codex`이고 다른 값이면 멈춥니다. 맥 예약 작업은 셸 환경 변수를 받지 못하니 `.env`에 두거나 `RADAR_AGENT=codex python -m collector.schedule_mac --install`처럼 설치할 때 줍니다(`codex` 경로를 plist에 넣습니다). Windows는 `schedule_windows.ps1 -Agent codex`
- 모델: `RADAR_CODEX_MODEL`. 없으면 `-m`을 빼고 codex가 내장 기본 모델을 고릅니다(사용자 `config.toml`은 읽지 않습니다). 구독에서 쓸 수 있는 모델 이름은 계정마다 다릅니다
- 단계별로 따로 고르기: `RADAR_GATE`(예 `codex-cli/<모델>` · `claude-cli/claude-haiku-5-5`) · `python -m pipeline.importance weekly-tiers --model …` · `RADAR_SLOTS_ENGINE` · `RADAR_INTEREST_ENGINE`(`claude` · `codex` · `stub`)가 스위치보다 먼저입니다
- 미리 보기: `RADAR_AGENT=codex python -m collector.weekly --dry-run`이 단계마다 돌릴 `codex exec` 명령줄을 보여 줍니다. 예약 환경 확인은 `RADAR_AGENT=codex python -m collector.schedule_mac --check`(`codex` 경로 · `codex login status`)
- **앱도 Codex로**: `RADAR_AGENT=codex`이고 `RADAR_APP_ENGINE`이 없으면 데스크톱 앱의 detect · revisit이 구독 `codex exec`로 돕니다(`RADAR_APP_ENGINE=codex-cli`로 직접 골라도 됩니다. 이 값이 스위치보다 먼저입니다). 실사용 모드(`RADAR_APP_MODE=real`)는 시작할 때 `codex` 바이너리(`RADAR_CODEX_BIN` 또는 PATH)가 있는지 봅니다. 사이드바의 「실행 엔진」이 `codex --version` · `codex login status`를 읽어 「Codex(ChatGPT) 구독 연결됨」인지 보여 주고, 로그인 안 된 기기에서 돌리면 「새 소식 없음」이 아니라 실패로 기록하며 `codex login`을 알립니다. `codex exec`는 빈 폴더에서 읽기 전용 · 내장 셸 · 웹 검색 끔으로 돌고, 도구는 우리 읽기 도구 서버(MCP) 하나뿐이며 쓰기 도구는 없습니다. 도구 호출이 턴 상한을 넘으면 그 자리에서 끊고 실패로 셉니다
- **아직 Codex가 아닌 것**: 스킬 줄(`RADAR_UNION=on`) · 앱의 capture(`ANTHROPIC_API_KEY`, 사람 승인에서 멈추는 에이전트 루프) · API 그림자와 스킬 그림자(Claude 엔진의 비교 장치라 Codex 엔진에서는 꺼진 채입니다)는 여전히 Claude입니다

Codex로 이 레포를 고치는 에이전트는 루트의 `AGENTS.md`를 먼저 읽습니다.

세부는 [`collector/README.md`](collector/README.md)(수집 · 예약 · 주간 사슬)와 [`desktop/README.md`](desktop/README.md)(앱 · 실사용 모드)를 봅니다.

## 구조

| 경로 | 내용 |
|---|---|
| `collector/` | 주간 수집 — 출처 설정 · 스냅숏 · 출처 건강 검사 |
| `pipeline/` | 관문 · detect 입력 만들기 · 역할(자리) 질의 · 관심사 질의 · 버전 올려 보기(`tryout.py`) · 실험 실행기(`experiment.py`) |
| `product/radar/` | 에이전트 코어 — detect · revisit · capture 흐름, 직접 쓴 에이전트 루프, 읽기 도구(MCP), 사람 승인 상태 |
| `.claude/skills/jhs-decisions/` | 처음 만든 스킬판(기준선, 얼림)과 `radar.py` — 제품도 부르는 안전 규칙층 |
| `desktop/` | 데스크톱 앱 — Electron · React 화면과 FastAPI 백엔드 |
| `arena/` | 검색 실험 하네스 — 질의 유형별로 검색 방식을 견주는 곳, 임베딩 비교(`compare_embed.py`) |
| `registry/` | 데이터 등록부 — 기술 · 출처 · component · 결정에 이름 하나를 붙이는 RDF · SHACL |
| `eval/` | 평가 러너 · 픽스처 · 합성 케이스 · 실험 기록 |
| `docs/design/` · `docs/decisions/` | 설계 문서(등록 문서 포함) · 결정 경위 |

## 결정 기록 예시

레이더가 쓴 초안이 사람 결정을 거쳐 어떻게 남는지 보여 주는 실제 기록 세 건입니다. 결정 기록 레포에서 그대로 옮겼습니다([`docs/examples/adr/`](docs/examples/adr/)).

| 기록 | 레이더가 올린 것 | 사람이 정한 것 |
|---|---|---|
| [0017 FastAPI 0.162.6](docs/examples/adr/0017-fastapi.md) | Python 3.10 지원 중단이 든 릴리스 대응 초안 | 채택. 앱 실험이 격리된 사본에서 기존 검사를 앞뒤로 통과시켰고, 그 PR을 merge했습니다 |
| [0024 Electron · Node 보안 릴리스](docs/examples/adr/0024-electron.md) | Node 24.x 보안 릴리스가 Electron에 번들된 Node에 닿는지 검토 | 채택. Electron 45.4.1(Node 24.22.3)로 올리고, 앱이 쓰는 Node 서버 API를 점검한 결과도 적었습니다 |
| [0029 Gemini 4 Carbon](docs/examples/adr/0029-gemini-4-carbon.md) | 진료 도우미 앱 평가 후보로 새 모델 검토 | 보류. 정확도는 같지만 느리고 비싸서입니다. 아래 재검토 조건을 레이더가 매주 확인합니다 |

보류한 결정에는 "이게 바뀌면 다시 본다"는 조건을 근거 문장과 함께 남깁니다. 근거 문장이 없는 조건은 코드(`radar.py validate`)가 막습니다. 근거가 입력에 실제로 있는 문장인지는 평가에서 채점합니다.

```yaml
revisit_when:
- id: rv-1
  check_type: web
  condition: Gemini 4 Carbon의 도입 가격 적용 기간(2026-11-30)이 끝난 뒤 공식 가격 페이지의 gemini-4-carbon
    가격이 $2.00/$10.00 per 1M tokens에서 바뀌었는지 확인한다
  source_hint: https://aistudio.google.com/docs/changelog.md#november-10-2026
  basis: available at introductory [pricing](/docs/pricing#gemini-4-carbon) of $2.00
    per 1M input tokens and $10.00 per 1M output tokens through November 30, 2026.
```

## 만들면서 지킨 것

- **안전 규칙은 코드가 집행합니다.** 모델에게 규칙을 더 말하기 전에, 그 규칙을 스크립트로 옮길 수 있는지 먼저 봅니다. 영향 범위가 의존성 표와 다르면 코드가 고칩니다. 근거 없는 판정은 「확인 못 함」으로 돌립니다.
- **통과는 증거가 아닙니다.** 검사마다 일부러 틀린 답(음성 대조)이나 코드를 망가뜨린 변이를 넣어, 잡아야 할 것을 잡는지 확인합니다. 앱 실험이 10초 만에 「통과」를 낸 적이 있는데, 앱 설정이 검사로 새어 핵심 테스트가 처음부터 실패한 가짜 통과였습니다. 그 뒤로는 올리기 전부터 실패한 검사가 있으면 통과라고 하지 않습니다.
- **결과를 보기 전에 기준을 등록합니다.** 검색 실험의 예측과 비교 규칙은 측정 전에 커밋했습니다. 이 사본은 이력째 떼어 내서 커밋 번호는 바뀌었지만, 작성 날짜와 메시지는 그대로라 아래 명령으로 찾을 수 있습니다.

  | 등록한 것 | 작성 날짜 | 찾는 법 | 비공개 레포의 커밋 |
  |---|---|---|---|
  | 검색 실험(Arena) 예측 격자 | 2026-09-29 17:22 | `git log --grep "사전 등록: Retrieval Arena"` | `9e45cd5` |
  | 비교 프로토콜 | 2026-09-29 17:34 | `git log --grep "사전 등록: 스킬"` | `47c9ad2` |
  | 관문 정답지 W41 (측정 전 얼림) | 2026-10-06 17:43 | `git log --grep "레인 A 정답지 W41"` | `7f1eef5` |

## 측정 결과

자세한 숫자와 근거는 [`docs/outcome.md`](docs/outcome.md)에 있습니다.

| 무엇 | 문서 |
|---|---|
| 관문 모델 고르기 (정답 118건) | [`eval/importance/results-hyo169.md`](eval/importance/results-hyo169.md) |
| 관문 첫 정답지 (102건) | [`eval/importance/results-w41.md`](eval/importance/results-w41.md) |
| 검색 실험 최종 test | [`eval/arena/test-final-2026-10-29.md`](eval/arena/test-final-2026-10-29.md) |
| 관심사 질의 | [`eval/interest/results-v2.md`](eval/interest/results-v2.md) · 등록 [`prereg-2026-11-12.md`](eval/interest/prereg-2026-11-12.md) |
| 지난 3주 다시 돌려 보기 | [`docs/decisions/replay-W41-W43.md`](docs/decisions/replay-W41-W43.md) |
| 실사용 중 바꾼 것 | [`docs/decisions/real-use-changes.md`](docs/decisions/real-use-changes.md) |

## 한계

- 한 사람이 두 프로젝트(팀으로 만드는 진료 도우미 앱과 이 도구)를 지켜보며 실사용한 결과입니다. 판단이 안정됐는지는 한 주 입력으로만 확인했습니다.
- 수집은 주 1회라 주중에 나온 소식은 며칠 늦게 봅니다.
- 정답지마다 질의 수가 작습니다(유형당 4~8개). 유형별 차이는 참고로만 봅니다.
- 검색 실험의 코퍼스 원문과 수집 원문은 공개하지 않았습니다. 그래서 Arena 숫자는 이 사본만으로는 다시 낼 수 없습니다.
- 받아들인 결정이 "새 기술로 바꿔서 무언가가 좋아졌다"까지 간 사례는 아직 없습니다. 지금까지 실험 결과는 「올려도 안 깨진다」와 「바꿀 근거가 없다」였습니다.

## 이 사본에 대해

비공개 개발 레포에서 공개할 코드와 문서만 이력째 떼어 낸 사본입니다. 개인 메일은 GitHub noreply 주소로 바꿨습니다. 53케이스 평가 정답지 · 수집 원문 · 개인 문서는 뺐고, 평가는 합성 케이스로 돕니다. 문서와 커밋 메시지의 `HYO-###`는 비공개 작업 관리(Linear)의 이슈 번호라 링크가 열리지 않습니다. 데스크톱 화면(`desktop/src`)은 프론트엔드 담당 팀원이 함께 만들었습니다.

라이선스는 [MIT](LICENSE)입니다.
