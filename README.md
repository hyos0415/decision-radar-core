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

이 사본만으로는 API 키 · 실제 모델 없이 도는 것까지 돌릴 수 있습니다. 실제 주간 실행에는 수집 스냅숏과 결정 기록 레포가 더 필요합니다(만드는 법은 아래 「처음 설정」). Python 3.12, Node 22.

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

설치본은 이 레포의 백엔드를 띄웁니다. 묶을 때 레포 위치를 적어 두므로 레포를 옮기면 다시 묶습니다. 설치본 파일은 릴리스에 올리지 않습니다. 묶은 기기의 경로가 들어가고 서명이 ad-hoc이라 다른 기기에서는 돌지 않기 때문입니다. 화면을 고치면서 볼 때는 `npm run dev`를 씁니다. Windows 설치본(`dist\win-unpacked`)은 확인하지 않았습니다.

### 실제 모델로 돌릴 때

실행 엔진은 둘입니다.

- **API 키**(`--engine api`): `.env`의 `ANTHROPIC_API_KEY`로 부릅니다. 다른 사람이 쓰거나 서비스로 돌릴 때는 이 경로를 씁니다.
- **내 Claude Code 로그인**(`--engine claude-cli`): 내 기기에 설치하고 로그인한 공식 `claude` CLI를 `claude -p`로 부릅니다. 이 도구는 인증 정보를 읽거나 저장하지 않습니다. 로그인도 공식 CLI의 흐름(`claude auth login`)에 맡깁니다. 구독 사용은 [Anthropic의 약관과 사용 한도](https://code.claude.com/docs/en/legal-and-compliance)를 따릅니다. 그 한도는 개인의 일반적인 사용을 전제로 합니다.

## 처음 설정

내 프로젝트를 감시하며 주마다 돌리려면 레포 두 개(결정 기록 · 수집 스냅숏)가 더 필요합니다. `scripts/init_radar.py`가 뼈대를 만듭니다. 순서대로 따라 합니다.

**1. 준비물**

- Python 3.12, Node 22, git
- `claude` CLI를 설치하고 Claude 구독 계정으로 로그인해 둔 것 (`claude auth login`). 기본 엔진이 이 CLI를 `claude -p`로 부릅니다. API 키로 돌리려면 `.env`의 `ANTHROPIC_API_KEY`와 `--engine api`
- `GITHUB_TOKEN`: GitHub API로 릴리스 · 저장소 소식을 받을 때 씁니다 (`.env` 또는 환경 변수). **없으면 `gh auth token`으로 내 `gh` 로그인의 토큰을 빌립니다** — 그럴 때는 수집이 한 줄로 알리고, 수집 기록 `run.json`의 `github.auth`에 `env` · `gh` · `none`으로 남습니다. 내 `gh` 로그인을 쓰지 못하게 하려면 `RADAR_GH_TOKEN_FALLBACK=0`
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

대상 프로젝트는 `requirements.txt` · `package.json`과, 있으면 루트 `CLAUDE.md`의 「의존성 → component」 표에서 스택을 읽습니다. 수집 스냅숏에는 남의 글 원문이 들어가니 비공개로 둡니다.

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

**6. 주간 사슬을 미리 보기**

```bash
python -m collector.weekly --dry-run     # 부를 명령만 출력 (모델 · 네트워크 없음)
```

**7. 예약**

한 기기에서만 예약합니다. 두 기기가 같은 주를 얼리면 두 번째는 거부되고 push가 엇갈립니다.

```bash
python -m collector.schedule_mac --check       # macOS: 예약과 같은 환경으로 claude · 로그인 · git 원격 · 대상 폴더 확인 (등록 안 함)
python -m collector.schedule_mac --install     # 확인이 통과하면 등록
# Windows: collector/schedule_windows.ps1 (사용법은 collector/README.md)
```

**한 주에 드는 구독 세션** — 아래는 레포 주인이 두 프로젝트를 감시하며 관찰한 값입니다. 프로젝트 수 · 소식 수에 따라 달라지니 어림으로만 봅니다. 한도는 구독 요금제를 따릅니다.

- 관문(`claude -p`): 소식 10개를 한 세션에 묻습니다. 소식이 250개 안팎이면 세션 25개쯤
- detect: 프로젝트 둘에서 17\~21세션쯤
- 기술 등급: 의존성이 바뀌어 지문이 달라진 기술만 다시 분류합니다. 바뀐 게 없으면 0
- 처음 한 번은 등급을 전부 매기느라 더 듭니다. 첫 주는 `--dry-run`으로 단계를 본 뒤 한 단계씩(`--from <단계>`) 돌려 보는 편이 안전합니다

**스택에 기술 더하기** — 모델 id나 외부 서비스(예: 쓰는 LLM, 호스팅 서비스)처럼 의존성 파일에 안 나오는 기술은 ADR repo의 `radar-stack-extra.json`에 적습니다. 항목 하나는 `{"name": "…", "usage": "무엇에 쓰나", "source": "어디서 알았나"}`입니다. 찾는 순서는 환경 변수 `RADAR_STACK_EXTRA`(파일 경로) → ADR repo의 `radar-stack-extra.json` → 이 레포 기본값(`pipeline/importance/stack-extra.json`)이고, 어느 파일을 썼는지는 주간 보고서(`collector/out/last-tiers.json`의 `stack_extra`)에 남습니다.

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
