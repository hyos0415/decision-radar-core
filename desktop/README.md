# desktop — Decision Radar 데스크톱 앱 (E6, HYO-49)

설계: `docs/design/desktop-app.md` · 결정: ADR adr/0011, Linear HYO-50 · Inbox HYO-51 · Decisions HYO-52.
**프론트엔드는 학습 모드가 아니다** — 굴러가게만 한다.

```
Electron main (src/main)      트레이 · 창 · 백엔드 자식 프로세스 기동/종료 · 헬스 체크
  │  <레포 .venv python> desktop/backend/server.py --port P --data-dir D
  ▼
FastAPI 백엔드 (backend/)     product/radar의 capture_turn2·hitl을 함수로 부른다 — 코어 동작은 바꾸지 않는다
  ▲  fetch http://127.0.0.1:P (JSON만)
Renderer (src/renderer)       React + TS + Tailwind + shadcn/ui(neutral) · Geist + Pretendard · 다크 기준·시스템 테마
```

## 실행

```bash
cd desktop
npm install
npm run dev          # Electron 창 + 트레이 + 백엔드 자동 기동. 처음엔 개발 데이터를 만든다 (몇 초)
```

- `npm install`의 `postinstall`(`scripts/postinstall.mjs`)이 Electron 실행 파일을 받고, macOS에서는 ad-hoc으로 다시 서명한다. Electron 42부터 설치 때 실행 파일을 받지 않고(→ electron-vite가 `Electron uninstall`로 멈춤), macOS 알림이 서명된 앱에서만 뜬다(→ `failed: UNErrorDomain 1`) (HYO-146, 10/28 M1 확인). `--ignore-scripts`로 설치했다면 `node scripts/postinstall.mjs`를 한 번 돌린다

- Python: `RADAR_PYTHON` → `<레포>/.venv` → 메인 worktree의 `.venv` 순으로 찾는다
- 개발 데이터: `desktop/.dev-data/` (gitignore) — **샘플 세트**(`desktop/backend/sample/`, HYO-304): 누구나 알아볼 지어낸 예시. 프로젝트 `my-chatbot` · `my-blog`, 결정 5개(+ 「실험해 보기」 예시 1개), Inbox에 「Gemini Neon 사용해 보기」 · 「GPT Astra 6.3 확인해 보기」 · 「ImagePress로 이미지 용량 줄이기」 대기 3건 + 자리 질의 「확인 필요」, `run`은 지어낸 소식(pydantic 보안 · React)으로 초안 2건 · revisit는 Pebble 3 조건 충족 알림 1건. 데이터 폴더의 `sample-set.json`이 표시이고, service가 그것을 보면 코어 스텁 대본 대신 `sample/stub_script.json`을 쓴다. eval 픽스처(`eval/fixture/`, 53케이스 정답지가 쓴다)는 건드리지 않는다 — `test_backend.py` 회귀는 예전처럼 `devdata.seed(dir)`(픽스처 갈래)을 쓴다. 이미 만든 `.dev-data`는 다시 만들지 않으니 새 샘플은 `<python> desktop/backend/devdata.py --reset`
- 개발 데이터 폴더는 `RADAR_APP_DATA`(명시) > `--data-dir` > `desktop/.dev-data` 순이다. (10/08~12/08엔 다른 스택의 예시 데이터를 고르는 프로필 `RADAR_DEVDATA=andbread`가 있었다 — 혼자 일하게 되어 뺐다, HYO-300)
- 백엔드만: `<python> desktop/backend/server.py --port 8765`
- 회귀: `<python> desktop/backend/test_backend.py` (스텁, 임시 폴더, 네트워크 없음) · 화면은 `npm run build`(타입 검사 포함)
- 환경 변수: `RADAR_PYTHON` · `RADAR_APP_DATA`(데이터 폴더) · `RADAR_BACKEND_URL`(이미 떠 있는 백엔드에 붙고 띄우지 않음) · `RADAR_SCREENSHOT=<png>`(백엔드 준비 뒤 화면을 저장하고 종료 — 확인용, `RADAR_SCREENSHOT_DELAY_MS`)
- 창을 닫으면 트레이로 숨는다. 끝내기는 트레이 메뉴 「종료」 — 백엔드 자식 프로세스도 같이 끈다(Windows는 `taskkill /T`)
- 백엔드는 localhost 출처만 CORS로 허용한다(개발 화면 `localhost:5173`이 다른 포트라서). `npm start`(빌드본, file://)는 아직 확인하지 않았다

## 화면 문구 (HYO-117)

화면 · 트레이 · 알림 문구는 모두 `src/copy.ts`에서 고친다. 컴포넌트에 문구를 직접 쓰지 않는다.

- 해요체, 한 문장이면 마침표 없이 — [토스 UX 라이팅 원칙](https://toss.tech/article/8-writing-principles-of-toss)을 따른다
- 한국어가 기본. 사이드바만 영어
- 고정 용어는 그대로: Inbox · Decisions · ADR · detect · revisit · capture
- 사용자에게 「백엔드」라고 하지 않는다. 서버가 보내는 `message` · `errors`는 고치지 않는다(받은 그대로 보여 준다)

## 안전

| 무엇 | 어떻게 |
|---|---|
| 실제 모델(과금) | 기본은 스텁. **데모 모드**(아래)에서만 — `RADAR_APP_MODEL=anthropic`과 `RADAR_APP_DEMO=1`을 같이 줘야 하고, 하나만 있으면 시작을 거부한다. **실사용 모드**(아래, `RADAR_APP_MODE=real`)는 레포 주인 기기에서만 |
| 내보내기(git push) | 스텁·데모는 없다. 백엔드가 물려받은 `RADAR_EXPORT`를 지우고 **로컬 내보내기**(`RADAR_EXPORT=local` — git을 부르지 않고 승인 기록만, `export.LocalExporter`) + `RADAR_DRY_RUN=1`로 띄운다. Electron main도 자식 환경에서 `RADAR_EXPORT`를 지운다 |
| 쓰는 곳 | 데이터 폴더의 ADR 사본뿐(스텁: `adr-fixture`, 데모: `adr` = 실제 ADR repo의 복사본). 실제 ADR repo는 읽기만 한다 |
| 키 | 백엔드만 `.env`를 읽는다(스텁 모드는 읽지도 않는다). main·화면에는 넘기지 않는다 |
| status | 화면에 status 칸이 없다. edit에 status·번호 칸이 오면 코어(`hitl.check_edit`)가 거부한다 (R8) |

## 백엔드 API (D1)

**계약은 OpenAPI다 (HYO-91).** 요청·응답은 `backend/schemas.py`의 pydantic 모델이고(코어 `AdrDraft` 재사용), FastAPI가 응답을 그 모델로 검사한다 — 어긋나면 500이라 `test_backend.py`에서 드러난다.
`<python> backend/export_openapi.py` → `openapi.json`(커밋) → `npm run gen:api` → `src/renderer/src/lib/api.gen.ts`(openapi-typescript, 커밋). `api.ts`는 생성 타입에 화면이 쓰던 이름으로 별칭만 준다.
CI는 둘 다 다시 뽑아 커밋된 것과 다르면 실패한다. 아래 표는 사람이 읽는 요약이고, 칸의 정확한 모양은 `openapi.json`이 이긴다.
edit의 `draft`만 모양 검사 없이(dict) 받는다 — 모델로 받으면 `status` 같은 모르는 칸이 조용히 버려져 「status 칸 거부」(R8)가 무력해진다.
입력 칸이 빠졌거나 타입이 틀리면 422(`detail`이 목록), 서비스가 거부하면 400·404·409·413·500(`detail` 한 줄).

| | 무엇 | 감싸는 코어 |
|---|---|---|
| `GET /health` | `{ok, mode(stub · demo), model, flows, data_dir, adr_dir, demo?}` — `flows`는 이 모드에서 돌릴 수 있는 흐름(데모는 `detect`만), `demo`는 `{adr_source, adr_copy, snapshot, funnel}` | — |
| `GET /inbox` | 대기 항목 — capture(승인 대기 thread) + detect 초안(검토 대기 별도 파일) + pending(접수된 capture: queued · running · error · linked · no_draft — 화면 설계 ①) + revisit(충족 알림, `adr`·`message` — 화면 설계 ③) + check(자리 질의 「확인 필요」 주당 하나, HYO-245 — 아래). 오래된 순, `waiting_days`·`state`(awaiting_approval · stale · review …)·`actions`·`why`(detect만: 관문 판정 「왜 왔나」, 예 `anthropic L5 × deprecation` — 관문 없이 만든 입력이면 null) | `StateStore.threads` + checkpoint `get_state` · `hitl.review_queue` · `gate.json` |
| `GET /inbox/{id}` | + `draft`(detect는 초안 파일을 읽어 편집용으로) · `markdown`(저장될 ADR 미리보기) · `changes`(대기 중 바뀐 점) · `usage`(capture 항목을 만드는 데 든 사용량) · `affected_errors`(affected repo가 레이더 대상이 아니면 이유 — 그대로 승인하면 쓰지 않는다, R18) | `ops.render` · 지문 `compute`·`same`·`diff` (읽기만) |
| `POST /inbox/{id}/approve` `{stale_answer?}` | → `{outcome, message, adr?, path?, changes?, answers?, errors?, validate_errors?, usage?}` (`usage` = capture 2턴에서 모델을 불렀을 때) | capture `capture_turn2(approve)` · detect `hitl.review_item(approve)` |
| `POST /inbox/{id}/edit` `{draft, stale_answer?}` | 고친 초안. 검사 실패면 `edit_errors` — 쓰지 않는다 | capture `capture_turn2(edit)` · detect `check_edit` → `rewrite_adr`(같은 번호) → `review_item` |
| `POST /inbox/{id}/reject` | detect는 초안 파일을 지우고 닫는다 | capture `capture_turn2(reject)` · detect `hitl.review_item(reject)` |
| `POST /inbox/{id}/ack` | **확인함** (HYO-92) — `kind: pending`(끝난 접수)·`kind: revisit`(충족 알림)을 Inbox에서 치운다. ADR은 안 바꾼다(R8). 초안(capture·detect)·`check`에는 409 | `jobs.ack` · `<data>/alerts.json` |
| `kind: check` (`GET /inbox` · `/inbox/{id}`) | **자리 질의 「확인 필요」** (HYO-245) — 자리 질의가 적합도 1로 본 출시(detect로는 안 간다, `pipeline.detect_feed`의 `check.json`)를 **주당 항목 하나**(`check-<주차>`, 제목 `자리 질의 확인 필요 — <주차> · N건`, `state: check`)로. 열린 줄이 하나라도 있는 동안만 보인다. 상세의 `check` = `{week, open, total, groups: [{slot, name, repo, rows: [{id, model, title, url, source, reason, switch, other_slots, state(open · drafted · rejected), actions, new_item, adr, message}]}]}` — 줄은 처음 자리 아래 한 번. 다른 데서 이미 거부한 소식(HYO-142 기억)은 빠진다. 줄 상태는 `<data>/check-rows.json`(재시작해도 그대로) | 실사용 `radar-snapshots/detect/<주차>/check.json` · 스텁 `<data>/lists/<주차>/check.json` |
| `POST /inbox/{id}/check/draft` `{row}` | **초안 만들기** — 그 줄 하나로 detect 한 건 입력(`detect_feed.check_input`, 자리를 `gate.json`에 적어 거르기가 못 뺀다 — candidate_for)을 임시 폴더에 만들고 detect를 그대로 돌린다. 초안은 보통 detect 항목으로 Inbox에(실사용 + 검토 PR이면 PR도) → `drafted` + `new_item`·`adr`. 초안이 안 나오면 `no_draft` + 이유(줄은 열린 채). **모델을 부르는 유일한 답** — 실사용은 거르기 + 초안 세션 둘. `runs.jsonl`에는 안 남긴다(정기 detect 판단을 흔들지 않게) — 사용량은 응답 `usage`와 행동 로그 `check_draft`. 스텁은 판단표에 그 줄을 덧붙여 돈다(배관 확인) | `detect` (스냅숏 모드 + dry-run) |
| `GET /rejected` · `POST /rejected/{item_id}/redraft` `{source?, why}` | **기각 취소** (HYO-314, 사이드바 「기각」) — 기각한 detect 초안 · 「확인 필요」 후보(소식마다 한 줄, 최근 순, 취소 여부 · 취소 뒤 새 초안). redraft는 사유를 받아 `hitl.withdraw_reject`로 기각을 풀고(기록은 history에 남는다 — 승인은 취소하지 않는다) 그 소식 하나로 detect 한 건을 돌려 새 detect 항목을 만든다 → `drafted` + `new_item`·`adr` · 소식 원문을 못 찾으면 `no_draft`(취소는 남는다). 이미 취소한 소식은 사유 없이 초안만 다시. 모델을 부른다 | `hitl.rejected_items` · `withdraw_reject` · `detect` |
| `POST /inbox/{id}/check/reject` `{row}` · `/check/reject-rest` | **기각** · **나머지 전부 기각** — 소식(같은 모델로 접힌 `also` 글까지)을 detect 거부와 같은 기억에 남긴다: 초안 없는 닫힌 detect 항목(`export: closed · reject · via check`) — 다음에 관문 · 자리 질의로 같은 소식이 와도 detect가 뺀다. 실사용은 그 기록을 커밋 1개로 main에 push(다른 기기도 안다). 나머지 전부 기각은 기록 하나, 항목이 Inbox에서 빠진다(`check: null`). 응답 `check` = 답한 뒤 목록. 행동 로그 `check_reject` · `reject_rest` | `hitl.reject_sources` → `rejected_sources` |
| `POST /jobs/{capture\|detect\|revisit}` `{conversation?}` | **작업 + 폴링** (HYO-85) — 202 `{job}`으로 바로 돌아온다. 입력 오류는 4xx(작업이 되지 않음). 한 줄 일꾼이 접수 순서대로 돈다 (실험은 따로 — 아래) | `jobs.py` → `submit_capture` · `run` |
| `POST /jobs/experiment` `{adr, export?}` | **실험해 보기** (HYO-116) — 승인한 결정 하나를 레시피로(`pipeline/experiment.py` — 의존성 올려 보기 · 임베딩 정답지 비교(HYO-240)). 돌릴 수 없는 결정(레시피 없음 · 버전 못 읽음 · 검사 설정 없음 · Arena 환경 없음)은 접수할 때 409 + 이유 · 없는 번호 404 · local이 아닌 레시피도 409(앱 확인 단계는 다음 조각) · 내보내지 않는 레시피(`exports: false` — 임베딩 비교)에 `export`를 보내면 409, 화면은 체크 상자 대신 「내보내지 않는다」를 보인다. **실사용만 실제로 돈다** — 대상 repo 격리 사본에서 설치 · 검사, `export`면 레시피 조건(통과)에서 브랜치 push + draft PR. 스텁 · 데모는 레시피 고르기만 진짜이고 돌리기는 흉내(`stub: true`), `export`는 409. 결과는 작업의 `result`(ExperimentResult) · `<data>/experiments.jsonl` · `<data>/experiments/<번호>-<시각>/`, 행동 로그 `experiment_done`. ADR · status는 안 바꾼다(R8). 쓰기 잠금을 잡지 않는다. **실험은 자기 줄에서 돈다**(HYO-248) — 실험(분 단위)이 도는 동안에도 capture · 실행은 기다리지 않는다. 실험끼리는 줄 선다. npm 의존성(package.json)도 돈다 | `jobs.py` → `run_experiment` |
| `GET /jobs` · `/jobs/{id}` | 상태 창 — `{id, kind, state(queued · running · done · error), created, started, finished, message(한 줄), result(아래 동기 엔드포인트와 같은 모양), error, item(capture가 만든 Inbox 항목), mode}`. 끝나면 화면이 Inbox를 다시 읽고 알림. 백엔드가 다시 뜨면 끝나지 않은 작업은 error(다시 돌리지 않음) | `<data>/jobs.json` |
| `POST /capture` `{conversation, repo?, topic?}` | 빠른 capture(동기 — 작업 API로 옮기는 동안 남겨 둔다) → `awaiting`(Inbox에 승인 대기) · `linked`(같은 결정이 이미 있음, `link_candidates`) · `no_draft`, + `usage`. `repo`(HYO-95) = 사람이 정한 대상 repo — 초안의 affected repo로 고정된다(`capture.PinRepo`), 대상 밖이면 400. 없으면 「자동」. `topic`(HYO-127) = 화제 탭에서 연 capture면 `{id, week}` — 행동 로그 `capture_submitted`에만 남고 동작은 그대로(작업 API도 같다) | `capture_turn1` (R9: 쓰기 0) |
| `GET /topics?week=` | **화제 탭** (레인 C, HYO-127) — `{week, weeks(새 것 먼저), method, k, counts, items}`. `items` = 그 주 파일의 상위 k개 `{id, week, rank, section(multi · single), title, url, n_sources, sources, n_items, signal, posts[{source, title, url, signal}], saved, capture_seed}` — `capture_seed`는 capture 창에 미리 채울 글(`화제 (주차): 제목` + 글 줄 최대 5 + `결정 질문: `). `week` 없으면 가장 새 주차. 화제 파일이 없으면 `week: null, weeks: [], items: []`(오류 아님), 주차 파일이 있는데 모르는 주차면 404. 읽기만 | `<화제 폴더>/<주차>.json` (`python -m pipeline.topics run --out`) |
| `GET /topics/saved` · `POST /topics/{id}/save` `{week}` · `POST /topics/{id}/unsave` | 저장한 화제 `{items: [{id, week, title, url, n_sources, sources, n_items, posts, saved_at}]}`(최근 저장 먼저). 저장은 주차 파일에서 **복사본**을 `<data>/topics-saved.json`에 둔다 — 주차 파일을 다시 만들거나 지워도 남는다. 응답 `{ok, saved, message}`, 두 번 저장은 멱등(이미 저장함), 주차·화제가 없으면 404, 저장하지 않은 것을 빼면 404 | `<data>/topics-saved.json` |
| `GET /targets` | 레이더 대상 repo `{items: [{repo}]}` (`radar-targets.json`) — 빠른 capture의 repo 드롭다운 (HYO-95) | `Ctx.targets` |
| `GET /decisions` · `/decisions/{id}` | ADR 목록(번호·제목·status·technology·재검토 조건별 최근 결과·요약) · 상세(+원문 · `experiment` = 맞는 실험 레시피와 비용 · 못 돌리면 이유 · `experiments` = 지난 실험, 최근 것 먼저 — HYO-116). **읽기만** — 앱이 ADR 파일을 직접 고치는 엔드포인트는 없다(R8) | `radar.py list` + 파일 제목 |
| `GET /decisions/proposals` | **제안 정리** (HYO-247) — proposed ADR마다 `age_days` · `last_experiment` · `todo`(남은 일) · `recommendation`({status, reason} \| null — 코드 규칙, 모델 아님: affected repo가 감시 대상에 없다 → rejected · 의존성 고정 줄 없음 → superseded · 실험 통과 + 고정 버전이 이미 그 버전 → adopted · 모델 후보 + 「안 바꿈」 → hold · 그 밖은 null). 스텁 실험은 근거로 세지 않는다. `replacements` = 대체한 결정으로 고를 수 있는 ADR | `proposals.py` · `experiment.plan` · `tryout` |
| `POST /decisions/status-pr` `{changes: [{adr, status(adopted·rejected·hold·superseded), reason(한 줄·필수), replaced_by?(대체됨이면 필수)}]}` | **status PR 만들기** (HYO-247) — 사람이 고른 변경들을 **브랜치 1개 · 커밋 1개 · PR 1개**로(origin/main 위, 작업 사본 무변경 — 검토 PR과 같은 길). frontmatter status만 바꾸고 제목 아래 `> 날짜 채택 — 사용자 결정. 이유` 한 줄, 대체됨은 `watch: always`도 뗀다. 고친 글을 임시 폴더에서 `radar.py validate` — 실패하면 아무것도 push하지 않는다(409). 이유 빠짐 · 번호 빠짐 400 · 이미 정리된 ADR 409 · 없는 번호 404. **스텁 · 데모는 PR을 내지 않고** 하려던 일만 `stub: true`로 돌려준다 | `export.GitExporter.push_edits` · `GhPr.create` |
| `POST /runs/detect` · `/runs/revisit` · `GET /runs` | 흐름을 한 번 돌리고(동기) 요약(`summary`·`drafts`·`alerts`·`excluded`·`usage`) — `excluded`는 detect가 버린 소식마다 `{url, title, reason, why}`(why = 관문이 남긴 이유, HYO-97) — `<data>/runs.jsonl`. detect 입력이 수집 스냅숏에서 왔으면(`funnel.json`) `summary` 첫 줄이 건수(수집 → 레인 A → 관문 남김 → detect 입력). 이 모드의 `flows` 밖이면 409 | `detect` · `revisit` 그래프 (스냅숏 모드 + dry-run) |
| `GET /engine?refresh=` | **실행 엔진 상태** (HYO-99) — `{mode, engine(claude-cli · codex-cli · api · 스텁 null), ready, reason, cli{installed, path, version, logged_in, auth_method, subscription_type, error}, api_key, capture_ready, login_command}`. `claude --version` · `claude auth status --json`을 **읽기만**(env에서 API 키를 지우고). `ready`는 claude-cli면 구독(`auth_method: claude.ai`) 로그인일 때만 — 다른 방식이면 `claude -p`가 API로 과금된다. codex-cli면 `codex --version` · `codex login status`를 읽고(`auth_method: chatgpt` = 구독 · `api-key` = 구독 아님 → 준비 안 됨 · `subscription_type`은 null), 로그인 창은 `codex login`을 연다. CLI 상태는 15초 다시 쓴다(`refresh=true`면 새로). 스텁에서도 CLI는 읽는다 — 이메일·조직은 담지 않는다 | `engine_status.py` |
| `GET /usage` | **구독 사용량** (HYO-271) — `{engine, supported, source(claude-usage-screen · codex-app-server), five_hour{used_percent, resets_at, resets_text, window_minutes}, weekly{…}, plan, fetched_at, stale_seconds, stale, refreshing, error, note}`. 캐시(메모리 + `<data>/usage.json`)를 바로 돌려준다 — 읽기는 백그라운드. claude-cli는 `claude`를 의사 터미널에 띄워 `/usage` 화면을 읽고(전용 빈 폴더 `<data>/usage-probe/`, 프롬프트 없음, Windows는 아직 못 읽음), codex-cli는 `codex app-server`의 `account/rateLimits/read` 한 번. **모델 호출 0 · 토큰·키체인·사용량 HTTP를 앱이 건드리지 않는다**. api 엔진은 `note`(사용량 정보 없음), 스텁은 엔진 null. 갱신: 백엔드 시작 · 작업이 끝난 뒤 · 30분마다 · 손으로. 실패하면 이전 값을 `stale`로 두고 `error`를 적는다 | `usage_status.py` |
| `POST /usage/refresh` | 백그라운드로 다시 읽는다 → `{started}` (이미 읽는 중이면 끝난 뒤 한 번 더). 화면은 `GET /usage`의 `refreshing`으로 끝을 본다 | `usage_status.py` |
| `POST /engine/login` | OS 터미널에 `claude auth login --claudeai`를 연다 → `{opened, command, detail}`. 로그인은 사람이 터미널에서 마치고 화면은 `GET /engine?refresh=true`로 다시 본다. **앱은 로그인 코드·토큰을 받지 않는다**(HYO-114 약관). Windows 새 콘솔(`cmd /k`) · macOS `.command`를 Terminal로 · Linux `x-terminal-emulator` — 못 열면 `opened: false` + 직접 칠 `command`. 화면 버튼은 HYO-139 | `engine_status.py` |
| `GET /schedule` | 정기 실행 칸·지난 실행·차례 여부. 켜기: `RADAR_SCHEDULE=on`(기본 꺼짐) — detect · revisit 둘 다 화 16:00 칸이 열리면 주간 사슬이 새 주 입력(`detect/<주>/` · `revisit/<주>/`)을 게시한 뒤 5분 확인에서 돈다(HYO-296 — 이미 돌린 입력이면 기록 없이 건너뛰고 다시 본다. revisit은 칸 뒤 48시간까지 새 출처가 없으면 가진 것으로 돈다. 같은 확인에서 둘 다 차례면 detect 먼저. 예전: revisit 월 09:00 · detect 화 18:00), 앱이 꺼져 있던 동안 지난 칸은 켜질 때 한 번 따라잡는다. 실패 처리(HYO-281): 모델을 부르기 전에 멈춘 실행(엔진 검사 `hold: engine` · 72시간 넘은 detect 입력 `hold: missed`)과 로그인 오류로 끝난 실행(`hold: login`, revisit은 기록 칸을 쓰지 않음 · 2번째부터는 칸을 씀)은 칸을 쓰지 않는다. 모델 오류로 못 다룬 항목(detect: 거르기 · 되살리기 · 초안이 실패한 소식 `failed_urls`, revisit: 판정이 실패한 조건 `failed_conds` — `decide --only`)은 3시간 뒤 그것만 다시 돈다(`trigger: retry`, 최대 2번). revisit 충족 알림은 ADR에 쓰기 전에 Inbox에 남긴다(write-ahead). 커밋 못 한 기록 칸은 다음 실사용 실행 전에 커밋하거나 버린다. 사람이 알아야 할 정기 실행은 `notify` 한 줄 → 앱이 OS 알림 | `scheduling.py` |
| `POST /events` `{event, item?, detail?}` | 화면 행동 로그 (`app_opened` · `item_opened` · `notification_shown` · `notification_clicked` · `capture_opened` · `decision_opened` · `topics_opened`(화제 탭 엶) · `topic_opened`(화제 링크 누름, item=화제 id)) | — |
| `GET /notifications?limit=` | **지난 알림** (HYO-110) — `notification_shown` 한 줄이 한 통, 최근 것 먼저(기본 100통). `{id, at, kind, title, body, clicked, clicked_at, items}` — `items`는 알림이 가리킨 항목마다 지금 상태 `status`(`inbox` 지금 Inbox에 있음 + `kind`·`title`·`state` / `answered` 답함 + `answer`·`outcome`·`answered_at` / `gone`) · `adr`(revisit 항목 · 승인으로 쓴 ADR — 거부·버림·다시 판정으로 지운 초안이면 null) · `new_item` · `opened`(알림 뒤에 `item_opened`). 새로 저장하지 않는다 — 행동 로그를 읽기만 | `<data>/events.jsonl` |

`outcome`: `written` · `rejected` · `stale`(바뀐 점을 보이고 계속·다시 판정·버림을 `stale_answer`로 다시 보낸다) · `edit_errors` · `discarded` · `rejudge`(원래 대화로 capture 1턴을 다시 돌려 새 대기 항목) · `blocked` · `recovered` · `error`.
detect 초안은 Inbox에서 승인·수정·거부한다 (로컬 내보내기 — 승인은 사본에 `proposed`로 남고 별도 파일에 승인이 적힌다, git 없음). 검토 대기 초안은 아직 「세상」이 아니어서(지문이 보지 않는다) 다른 대기 항목을 낡게 하지 않는다 — 승인하면 낡게 한다.
읽기(Inbox·상세·Decisions)는 쓰기 잠금을 기다리지 않는다 — 실제 모델 실행(분 단위) 중에도 화면이 멈추지 않는다.

**화제 폴더 (HYO-127)** — `RADAR_TOPICS_DIR`(없으면 실사용은 `<snapshot_repo>/topics` — 수집 PC 주간 사슬의 `topics` 단계가 push한다(#399), 그 밖은 `<data>/topics`)의 `<YYYY-Www>.json`이다. 주차 이름이 아닌 파일은 무시한다. 스텁 개발 데이터는 처음 뜰 때 합성 항목(`backend/topics_example.jsonl`, 제목이 전부 `[예시]`)으로 `2026-W42.json`을 만든다(`devdata.ensure_topics`) — 비공개 스냅숏 repo 없이도 화제 탭이 보인다. 데모 모드는 만들지 않는다. 저장·저장 빼기는 행동 로그에 `topic_saved`(detail.week) · `topic_unsaved`.

**자리 질의 「확인 필요」 예시 (HYO-245)** — 스텁 개발 데이터(default 프로필)는 서버가 뜰 때 `<data>/lists/<주차>/check.json`이 하나도 없으면 합성 예시(`backend/check_example.json` — 샘플 세트면 `sample/check.json`, 전부 `[예시]`, 자리 repo는 그 세트의 대상 repo)를 목록 예시 주차에 둔다(`devdata.ensure_check`) — Inbox에 「확인 필요」 항목이 뜨고 초안 만들기(스텁 detect 한 건) · 기각을 눌러 볼 수 있다. 시드(`devdata.seed`)에는 넣지 않는다(회귀의 Inbox 건수를 흔들지 않게). 다시 보려면 `<data>/check-rows.json`을 지운다(기각 기록은 `<data>/adr-fixture/.radar/items/`에 남는다).

**모델 사용량 (`usage`, HYO-98)** — 모델을 부르는 응답(실행 · capture 1턴 · 승인/수정/거부의 capture 2턴)과 Inbox capture 상세에 붙는다:
`{model, model_calls, input_tokens, output_tokens, cost_usd, estimated}`. 호출마다 남는 `llm_call` 기록(`product/radar/llm_log.py`)의 합이고, 행동 로그(`run` · `capture_submitted` · `approve`/`edit`/`reject` 이벤트 detail)에도 같은 값이 남는다.
비용은 모델별 단가표(`product/spike/common/env.py` `PRICES`)로 셈한다 — 표에 없는 모델이 섞이면 `cost_usd: null`(모름, 0이 아니다), 로컬 모델(`ollama/…`)은 0, 스텁은 `estimated: true`(글자 수/4 추정 · 비용 0). 프롬프트 캐시 토큰은 아직 따로 세지 않는다.

## 데모 모드 (HYO-85 — 실제 모델, 과금)

```bash
# 1) detect 입력 만들기 (HYO-84): 수집 스냅숏 → 관문(Sol) → radar.py 스냅숏 폴더
python -m pipeline.profile_filter run --snapshot ../radar-snapshots/2026-W41 --gate gpt-6.1-sol --tiers tiers.json --real-api --out pipeline/out/w41
python -m pipeline.detect_feed --run pipeline/out/w41 --out pipeline/out/w41/detect-snapshot
# 2) 앱(또는 백엔드만) — 환경 변수 셋이 있어야 한다
RADAR_APP_DEMO=1 RADAR_APP_MODEL=anthropic RADAR_DEMO_SNAPSHOT=pipeline/out/w41/detect-snapshot npm run dev
```

- 데이터 폴더 = `RADAR_APP_DATA` 또는 `desktop/.dev-data-demo` (`--data-dir`은 보지 않는다 — Electron이 스텁 폴더를 넘기므로). 스텁 픽스처가 든 폴더면 거부
- 처음 뜰 때 실제 ADR repo(`RADAR_DEMO_ADR`, 기본 `../adr`)를 `<data>/adr`로 복사한다 — 그 뒤로는 사본에만 쓴다. 처음부터 다시 하려면 데이터 폴더를 지운다
- detect만 실제 모델(Sonnet 5.5)로 돈다. revisit은 409. capture도 실제 모델이 대화를 읽는다
- W41 실측(10/8): detect 작업 14초 · 호출 2회 · 입력 3.8만 토큰 — 약 $0.1

## 실사용 모드 (HYO-99 3단계 — 레포 주인 기기, 실제 ADR repo에 push)

```bash
RADAR_APP_MODE=real npm run app:install   # 평소 — 설치본으로 묶어 /Applications에 (아래 「설치본」, 2026-11-22부터)
RADAR_APP_MODE=real npm run dev           # 고치면서 볼 때 — 설치본과 동시에는 안 뜬다
# 둘 다 [RADAR_REAL_ADR=../adr] [RADAR_SNAPSHOT_REPO=../radar-snapshots] [RADAR_APP_ENGINE=claude-cli|codex-cli|api]
```

- 시작 검사: ADR repo가 git 작업 사본의 맨 위 · main · origin 있음 · `docs/adr`·`radar-targets.json` 있음 · 데이터 폴더와 안 겹침 · (claude-cli · codex-cli 엔진이면) CLI 바이너리. 틀리면 시작을 거부한다. 데모·`RADAR_APP_MODEL`과 같이 주면 거부
- 데이터 폴더 = `RADAR_APP_DATA` 또는 `~/.decision-radar` (행동 로그 = 실사용 지표라 레포 밖에 둔다)
- **앱 DB** (HYO-309 · HYO-310): 실행 기록 · 행동 로그 · 작업은 로컬 Postgres(`<데이터>/pg/`, Homebrew `postgresql@19` 필요)에 쓴다. 백엔드가 켤 때 켜고 끝날 때 끈다. 처음 DB로 켜질 때 `runs.jsonl` · `events.jsonl` · `jobs.json`을 한 번 가져오고 원본은 `<데이터>/pre-db/<시각>/`로 옮긴다(시작 줄에 행 수). `RADAR_DB=off`면 예전처럼 파일. 되돌리기 · 들여다보기는 `docs/design/db.md` §3. 스텁 · 데모는 파일(`RADAR_DB=local`로 켤 수 있다)
- **판정 폴더** (HYO-264): 구독 CLI 판정 하나마다 `<데이터>/cli-runs/<시각>-<에이전트>-…/`에 `seen.txt`(받은 프롬프트) · `tools.jsonl`(도구 호출) · `result.json`(결과 · 턴 · 오류)을 남긴다. `model_error`의 원인을 볼 때 쓴다. 14일(`RADAR_CLI_KEEP_DAYS`)이 지난 것은 흐름이 시작할 때 지운다. 환경 변수가 든 `mcp.json`은 판정이 끝나면 바로 지운다
- **앱 로그** (HYO-225): 백엔드 출력은 줄마다 시각을 붙여 `app.getPath('logs')/backend-<real|dev>-YYYY-MM-DD.log`에도 쌓인다 — macOS `~/Library/Logs/decision-radar-desktop/`, Windows `%APPDATA%\decision-radar-desktop\logs\`. 띄울 때 터미널 출력을 돌려 두지 않아도 남는다. 검토 PR 반영이 막히면 gh 오류 문구까지 한 번만 찍고(같은 막힘은 5분마다 다시 안 찍는다), 풀리면 「다시 됨」 한 줄
- 엔진: detect·revisit = 구독 CLI(`claude -p`, 기본) · 구독 CLI(`codex exec`, HYO-275) 또는 api. capture는 API — `.env`에 `ANTHROPIC_API_KEY`가 없으면 capture가 409
- **Codex 엔진** (HYO-275): `RADAR_APP_ENGINE=codex-cli`, 또는 `RADAR_APP_ENGINE`이 없고 `RADAR_AGENT=codex`(`.env`도 읽는다)이면 detect·revisit 판정 하나가 `codex exec` 한 번이다(`engines.CodexCliRunner`). 모델은 `RADAR_CODEX_MODEL`(없으면 `-m`을 빼고 codex 기본), 바이너리는 `RADAR_CODEX_BIN` 또는 PATH — 시작할 때 없으면 거부한다. 빈 작업 폴더 · `-s read-only` · `--ignore-user-config` · 내장 셸 · 웹 검색 · 앱 · 플러그인 끔 · OpenAI · Anthropic 키는 env에서 지움. 읽기 도구는 우리 MCP 서버(`mcp_tools.py`) 하나를 `-c mcp_servers.radar.*`로 넘긴다(쓰기 도구 없음, revisit 가드 그대로). codex에는 `--max-turns`가 없어서 `--json` 이벤트의 도구 호출 수를 세어 상한을 넘는 순간 프로세스 트리를 끊는다. 내장 도구나 radar 밖 도구의 이벤트가 보여도 같다. 판정 폴더에는 `events.jsonl`(이벤트 요약)이 더해지고 `result.json`에 실제 명령줄이 남는다. API 그림자 · 스킬 그림자는 Claude 비교 장치라 이 엔진에서는 꺼진 채다. 로그인 안 된 기기의 실행은 `login_required: codex에 로그인되어 있지 않다`로 기록한다. **실행 앞 엔진 검사**(claude-cli · codex-cli 공통): 상태를 끝까지 읽었는데 로그아웃이거나 구독이 아닌 로그인(API 키 — env 키를 지워도 API로 과금된다)이면 모델을 부르지 않고 실패로 기록한다(`login_required: …` · `engine_not_ready: …`). 상태를 못 읽으면(시간 초과 · 모르는 출력) 막지 않고 요약에 한 줄 — 확실하지 않은 걸로 막으면 정기 실행이 그 주 내내 막힌다
- **Claude 전용으로 남은 것**: capture(API 키 · 사람 승인에서 멈추는 루프) · API 그림자 · 스킬 그림자 · 스킬 줄(`RADAR_UNION=on`)
- 실행 전에 radar-snapshots를 **pull만** 하고 가장 새 `detect/<주차>/`(pipeline.detect_feed 출력)를 detect 입력으로 쓴다 — 만드는 쪽은 수집 PC의 주간 작업. ADR repo는 원격을 따라잡는다(ff)
- 그래프 실행은 dry-run — detect 초안은 작업 사본에만 쓰고 Inbox 검토 대기. **승인 = 커밋 1개를 main에 push**, 거부 = 초안을 지우고 닫힌 항목 기록만 커밋
- revisit 직후 `revisit_last_checked`만 바뀐 ADR은 승인 없이 커밋·push한다(`hitl.export_record` — 기록용 칸 밖이 바뀌었으면 거부하고 작업 사본에 남긴다)
- **정기 실행 · API 그림자의 기본값은 데이터 폴더의 이력이 정한다** (HYO-271) — 이력이 있는 폴더(실행 기록이 있다 — 파일이면 `runs.jsonl`, 앱 DB면 `radar.runs` 행)는 예전처럼 **기본 켜짐**(`RADAR_SCHEDULE=off` · `RADAR_SHADOW=off`로 끈다) · detect · revisit 화 16:00 사슬 게시 뒤(HYO-296). 이력이 없는 **새 데이터 폴더의 첫 실사용 시작**(`runs.jsonl`도 `real-defaults.json`도 없다)은 정기 실행 · API 그림자 · 스킬 그림자가 **꺼진 채** 열린다 — 처음 켜자마자 지난 칸을 따라잡는 실행이 사용량을 쓰지 않게. 이 선택은 `<data>/real-defaults.json`에 남아 재시작해도 같다(수동 실행으로 이력이 생겨도 그대로). 켜려면 `RADAR_SCHEDULE=on RADAR_SHADOW=on RADAR_SKILL_SHADOW=on`으로 시작하거나 그 파일의 `schedule` · `shadow`를 `true`로 고친다 — 환경 변수를 직접 준 칸은 언제나 그 값이 이긴다(파일은 안 바뀐다). 시작 로그에 꺼 둔 칸과 켜는 법이 한 줄 찍힌다. 상태는 `GET /health`의 `real.shadow` · `GET /schedule`로 본다
- **검토 PR** (HYO-158, `RADAR_REVIEW=app`으로 끈다): detect 초안마다 ADR repo에 브랜치 `radar/<항목>`(origin/main 위 커밋 1개 — 작업 사본은 안 건드린다) + PR. **merge = 채택**(PR 브랜치에서 고친 뒤 merge = 수정 채택) · **close = 기각**. 앱이 5분마다(정기 확인) PR 상태를 읽어 Inbox 항목을 닫는다 — merge면 로컬 초안을 비우고 main을 따라잡은 뒤 항목 기록을 커밋. 앱의 승인·거부 버튼은 그 PR을 merge·close한다(고치기는 PR에서). `gh` 로그인이 필요하다
- **revisit 입력** (HYO-159): revisit은 가장 새 `radar-snapshots/revisit/<주>/`(조건의 `source_hint` 문서 + 같은 주 detect 입력 · 벤더 페이지, 수집 PC가 화요일에 만든다)를 본다. 없으면 detect 입력으로 돌고 요약 줄에 그렇다고 적는다 — 그때 출처 문서는 판정 불가로 남는다. API 그림자도 같은 폴더를 본다
- **revisit 코퍼스 검색** (HYO-263): 입력 주까지 얼린 주(`radar-snapshots/<주>/items.jsonl`) 중 최근 8주를 판정 모델의 검색(`snapshot_search` BM25 · `corpus_grep`)이 본다 — 그림자도 같다. `RADAR_REVISIT_CORPUS_WEEKS`로 끄거나(`0`·`off`) 바꾼다(`N` = 최근 N주, `all` = 전부, 비우면 8주). 코퍼스가 없거나 깨졌거나 값을 못 읽으면 검색 없이 돌고 요약에 `코퍼스 검색 꺼짐 — 이유`가 남는다. 코퍼스의 HN · Reddit 글은 1차 근거가 못 된다(열 때 유형을 붙이고 판정 뒤 코드가 한 번 더 막는다). 큰 페이지는 한 번에 약 1만 6천 자 아래로 나눠 주고(`offset`·`find`로 이어 읽는다) 이어 읽기는 열기·검색 4회와 따로 3회까지다
- **API 그림자** (엔진이 claude-cli일 때, `RADAR_SHADOW=off`로 끈다): detect·revisit이 끝나면 **같은 입력**(실행 직전에 뜬 ADR 사본 + 같은 detect 입력)을 API 엔진으로 한 번 더 돌려 `<data>/shadow.jsonl`에 두 엔진 결과를 나란히 한 줄 — detect는 후보·초안·제외, revisit은 조건별 판정·알림, 각자 사용량. **Inbox·알림·실행 기록·ADR repo에는 아무것도 안 쓴다**. 잠금 밖 백그라운드라 화면을 막지 않고, 죽거나 키가 없으면 그 사실만 남는다. 4주 뒤 엔진 비교용 (사용자 10/26). API 과금이다
- **스킬 그림자** (HYO-166, 비교 프로토콜 §7 「같은 순간 짝」 — 위 API 그림자와 다른 것. 엔진이 claude-cli일 때, `RADAR_SKILL_SHADOW=off`로 끈다): **정기** detect가 끝나면 같은 기기에서 `skill@v1` detect를 라이브 모드(웹 검색) · 구독 `claude -p` · 같은 모델과 effort로 한 번 (`pipeline/skill_line.py` — 합집합 스킬 줄과 같은 실행기). 실행 루트는 tag에서 꺼낸 스킬만 든 빈 폴더(eval 러너 `prepare_runroot`), ADR은 제품 실행 직전에 뜬 사본(git 아님). 원격은 dry-run + 도구 규칙(git push · gh) + 가짜 gh · GH_TOKEN + git push 주소 바꿔치기로 막는다. 출력 · transcript는 `<data>/shadow-skill/<주>/`에만, 성공 · 실패 · 이유는 `<data>/shadow-skill/index.jsonl` 한 줄. **PR · issue · 알림 · Inbox · events · runs · 화면 · API에 아무것도 안 낸다 — 11/22까지 봉인**(사용자도 열지 않는다, index.jsonl의 ok만 본다). 주마다 한 번(k=1) · 손 실행 · 건너뛴 실행에는 안 붙는다 · 제품 실행 결과와 무관하게 돈다 · `RADAR_SKILL_SHADOW_UNTIL`(기본 2026-11-22) 뒤에는 안 돈다. 구독 세션 주 1개

## 설치본 (HYO-251 — Dock · 메뉴 막대 · 알림에 「Electron」 대신 Decision Radar)

```bash
RADAR_APP_MODE=real npm run app:install   # macOS: 묶어서 /Applications/Decision Radar.app에 넣는다
npm run app:pack                          # 묶기만 — dist/mac-arm64/Decision Radar.app
```

- 이 기기에서만 쓰는 개인 설치본이다 — 설치 프로그램 없이 .app 폴더, ad-hoc 서명. 남에게 주지 않는다
- 설치본은 레포 밖에서 뜨지만 **백엔드는 레포의 것**을 띄운다. 묶을 때 `resources/launch.json`에 적어 두는 것: 레포 위치(메인 worktree — worktree에서 묶어도 메인, `RADAR_PACK_REPO`로 바꾼다) · 그때의 `RADAR_*` 환경 전부(실사용이면 `RADAR_APP_MODE=real`) · 커밋. 바꾸려면 다시 묶는다
- 그래서 **백엔드(Python) · 코어 변경은 앱을 다시 띄우면 들어가고, `desktop/src` 변경은 다시 묶어야 들어간다**
- Finder · Dock에서 띄우면 macOS가 터미널 환경을 주지 않는다 — 시작할 때 로그인 셸(`$SHELL -ilc`)의 환경을 받아 온다(PATH는 덮어쓰고 나머지는 없는 것만). 그래야 `gh` · `node` · `claude`를 찾는다
- 설정 · 로그 폴더(`decision-radar-desktop`)와 한 번만 뜨기 잠금은 개발 모드와 같다 — **설치본과 `npm run dev`는 동시에 뜨지 않는다**(나중에 띄운 쪽이 먼저 뜬 창을 앞으로 부르고 꺼진다). 정기 실행이 두 번 돌지 않게. 데이터 폴더(`~/.decision-radar`)도 같다
- `app:install`은 /Applications의 같은 앱(번들 ID `io.github.hyos0415.decision-radar`)만 바꾼다 — 떠 있으면 멈추고 트레이에서 종료하라고 한다
- **아이콘**: `resources/icon.png` (1024×1024 PNG, 지금은 임시). 바꾼 뒤 다시 묶는다. 개발 모드도 Dock · 창 아이콘으로 이 파일을 쓴다
- **로그인할 때 열기** (HYO-252): 트레이 메뉴의 체크 — 설치본에서만 보인다. 정기 실행(월 revisit · 화 detect)은 앱이 떠 있을 때만 돌므로 켜 두면 놓치지 않는다(못 돈 칸은 다음에 뜰 때 따라잡는다)
- 앱 버전(`package.json` version)은 공개 사본 릴리스 번호와 맞춘다 — 설치본의 「Decision Radar 정보」에 보인다
- 설치본 파일은 릴리스에 올리지 않는다 — 묶은 기기의 레포 위치가 들어가고 ad-hoc 서명이라 받은 사람 기기에서는 돌지 않는다. 각자 소스에서 묶는다

## Mac 검증 (10/26 — Windows로 쓰다 Mac으로 옮겼다)

CI(`.github/workflows/desktop.yml`) 백엔드 검사는 처음엔 Windows에서 PR마다 돌았다. macOS는 켤 때만 돈다 — GitHub의 Mac 러너는 사용 시간을 10배로 센다(private repo).

> **변경 (2026-11-21, 사용자 — HYO-242, 11월 무료 시간을 거의 다 씀)**: 백엔드 검사는 PR마다 **우분투**(1배)에서 돈다. Windows(2배)도 켤 때만 — PR에 `windows` 라벨 · Actions 탭 수동 실행. main push에서는 돌지 않고, draft PR은 건너뛰며(「Ready for review」로 바꿀 때 돈다), 같은 PR에 새 push가 오면 앞선 실행을 멈춘다. 주 기기가 M1이 되어 Windows는 교육장 기기에서 쓸 때 확인한다

> **변경 (2026-12-08, 사용자 — HYO-300)**: Windows 기기가 없어졌다. CI의 Windows 잡(`backend-windows`)을 뺐다. Windows는 확인하지 않는다

- **한 번 돌려 보기**: PR에 `mac` 라벨을 붙이거나 Actions 탭에서 desktop → Run workflow(수동 실행은 Mac도 돈다). 끝나면 라벨을 뗀다 (붙어 있으면 push마다 돈다)
- **M1을 러너로 등록** (차감 없음 — 그 기기가 켜져 있을 때만 돈다):
  1. GitHub → Settings → Actions → Runners → New self-hosted runner → macOS · ARM64. 나오는 명령으로 받고 `./config.sh` (라벨은 기본값 `self-hosted, macOS, ARM64` 그대로)
  2. 로그인할 때 뜨게: `./svc.sh install && ./svc.sh start`
  3. Settings → Secrets and variables → Actions → Variables에 `MAC_RUNNER` = `on` — 이제 PR마다 M1에서 돈다(main push 검사는 2026-11-21에 껐다). 러너가 꺼져 있으면 그 검사는 대기 상태로 남는다(24시간 뒤 실패) → 오래 비울 땐 `off`
  - 쓰기 권한이 있는 팀원의 PR 코드도 이 Mac에서 실행된다는 점을 알고 켠다

**CI가 못 보는 것 — 기기 앞에서 손으로** (Mac으로 옮길 때 · Mac 쪽 코드를 바꿨을 때):
- [ ] `RADAR_APP_MODE=real npm run dev`가 뜬다 — 시작 검사 통과 (`claude`는 `which claude`, 안 잡히면 `RADAR_CLAUDE_BIN`)
- [ ] `curl localhost:<포트>/engine` → `ready: true` · `auth_method: claude.ai` · detect·revisit 한 번 (구독 사용량을 쓴다)
- [ ] `POST /engine/login` → Terminal 창이 뜨고 `claude auth login --claudeai`가 돈다 (Windows는 새 콘솔 창) · 끝낸 뒤 `GET /engine?refresh=true`
- [ ] 승인 1건이 `../adr` main에 push된다 · revisit 기록 커밋이 push된다
- [ ] 앱을 끄면 백엔드·`claude` 자식 프로세스가 남지 않는다 (`ps aux | grep -E "uvicorn|claude -p"`)

**스텁 모드에서 무엇이 진짜인가.** 그래프·도구·`radar.py`·HITL(write-ahead·지문·edit 검사)은 코어 그대로 돈다. 가짜는 모델의 판단뿐이다 —
capture는 대화에 나온 기술·repo로 미리 적은 대본(`product/radar/stub_script.json`)을 고르고(`service.pick_stub`, 맞는 게 없으면 기본 대본 + 표시),
detect·revisit는 eval 스냅숏(`<data>/snapshots` — Jev v0.9.0 릴리스로 0001 c1 충족, 소식 6건)에 정해진 판단표로 답한다. 웹에는 나가지 않는다.

## 행동 로그 (실사용 지표 — 비교 프로토콜 §7)

`<data>/events.jsonl`(실사용 모드는 앱 DB `radar.events` — 한 줄이 한 행, `doc`에 같은 모양, HYO-310), 한 줄에 하나:

```json
{"at": "2026-10-06T16:36:51+09:00", "event": "approve", "item": "2026-10-06-capture-e4598395", "source": "backend", "mode": "stub", "detail": {"outcome": "written", "adr": "0006"}}
```

- `source: backend` — `approve` · `edit` · `reject`(detail에 outcome·stale_answer·adr·errors) · `item_created` · `capture_submitted`(outcome·글자 수·대본) · `run`(flow·초안·알림 수)
- `source: app` — 화면이 `POST /events`로 보낸 것
- 알림 이벤트의 detail (`GET /notifications`가 읽는다): `kind` · `title`·`body`(OS 알림 문구 그대로) · `items`(묶은 알림이면 항목 id 목록 — 없으면 `[item]`) · `nid`(알림 하나의 id — `notification_shown`과 `notification_clicked`에 같은 값을 넣으면 클릭을 정확히 짝짓는다. 없으면 같은 item·kind의 바로 앞 알림에 붙인다)
- **무시**는 기록하지 않고 계산한다: 알림(`notification_shown`)·항목 생성 뒤 답이 없는 항목

## 마일스톤 2 — 빠른 capture · 알림 · Decisions · 실행 (HYO-51·52)

- **빠른 capture 창**: 전역 단축키 기본 `CommandOrControl+Shift+Space`(`RADAR_CAPTURE_SHORTCUT`로 바꿈). 같은 렌더러 번들을 `#/capture` 해시로 띄운 틀 없는 창이고, 숨기고 다시 보여 재사용한다. 블러·Esc로 닫힘. 등록 실패는 로그와 트레이 메뉴 라벨에 나온다. 사이드바 「빠른 capture」로도 연다. (`RADAR_CAPTURE_KEEP=1`: 블러로 안 닫힘 — 스크린샷 확인용)
- **알림·폴링**: 백엔드 준비 뒤 main이 5초마다(`RADAR_POLL_MS`) `/inbox`·`/runs`를 본다. 첫 폴링은 기준선만 잡는다. 알림은 새 Inbox 항목에서만 낸다 — detect 초안·revisit 충족도 Inbox 항목이라 새 실행은 화면만 새로 고친다 (HYO-111). 항목마다 한 통, 제목은 항목 종류(`kind`)별(승인 대기 초안 · 검토 대기 detect 초안 · 접수한 capture · 재검토 조건 충족). 폴링당 3통을 넘치면 나머지는 「새 Inbox 항목 N건」 한 통. OS 알림 + `notification_shown`/`notification_clicked` 이벤트(`item` = 첫 항목, `detail` = `{kind, count, items, title, body, nid}` — `title`·`body`는 OS 알림 문구 그대로, `nid`는 알림 하나의 id로 shown·clicked가 같은 값), 클릭하면 메인 창이 그 Inbox 항목으로 간다. 트레이 툴팁에 대기 수. 네트워크는 127.0.0.1 백엔드뿐.
- **지난 알림 (HYO-113)**: 사이드바 벨을 누르면 메인 영역 왼쪽에 `GET /notifications` 목록 패널이 열린다(최근 것 먼저, 행 40px). 행을 누르면 항목이 Inbox에 있으면 그 항목, 다시 판정으로 생긴 새 항목(`new_item`)이 Inbox에 있으면 그 항목, 답한 뒤 `adr`이 있으면 Decisions의 ADR로 간다(거부한 항목은 빼고). 셋 다 아니면 누를 수 없다. 읽음(`clicked` 또는 항목의 `opened`)은 흐리게만 표시하고 배지·굵은 글씨는 쓰지 않는다(HYO-110). Esc·벨·바깥 클릭으로 닫히고, Inbox 상세 패널과 따로 열고 닫힌다.
- **Decisions**: 읽기 전용 표 + 오른쪽 상세(재검토 조건·ADR 원문). status 편집 없음(R8). **실행**: detect/revisit 스텁 실행 · 기록. 트레이 메뉴에서도 실행 가능.
- 확인: `npm run build` 통과. 백엔드 v1이 없는 worktree에서 임시 mock(v0+v1)에 `RADAR_BACKEND_URL`로 붙여 CDP로 화면·알림 이벤트 확인. macOS 동작(전역 단축키 권한·트레이 템플릿·알림)은 확인하지 못했다.
