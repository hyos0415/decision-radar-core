# 역할 한 장 — 파이프라인 운영 (HYO-306)

상태: **1단계 점검 보고(A0 → 보고서 A1) · 2단계 진단 · 제안(A1) 구현** (2026-12-11, 2단계는 §7 · 찾은 사실의 저장소는 §9 — 1단계는 2026-12-12 W50으로 실제 `claude -p` 실행을 통과했다(§6). 2단계는 W50 · 재현 연습에서 실제로 돌았다). 제약 층(`constraints.md`, HYO-290) 위의 두 번째 역할. 첫 역할(법무, `role-legal.md`)이 만든 틀 — 정책 파일 `roles/ops.yaml` · 실행기 `roles/policy.py` · 코드 검사 · 가짜 claude 오프라인 테스트 — 을 그대로 쓴다.

페르소나(한 줄): 숫자를 지어내지 않고 이상한 것만 짚어 주는 야간 당직 운영자.

레포 주인이 매주 화 16:00 수집 사슬(`collector/weekly.py`)과 그 뒤 앱 정기 detect · revisit 결과를 손으로 확인하던 일을 단계적으로 맡긴다. 맡기는 순서가 곧 권한의 순서다 — 한 단계가 믿을 만하다고 확인된 뒤에만 다음 단계의 정책 판을 올린다.

| 단계 | 하는 일 | 위험도 | 상태 |
|---|---|---|---|
| 1. 점검 보고 | 읽기만 — 한 주 운영 사실을 모아 보고서 한 장. 고치지 않는다 | A1(보고서를 낸다) | **구현** (이 문서) |
| 2. 진단 · 제안 | 이상 항목의 원인 후보와 고치는 방법을 제안 — 사람이 승인 | A1 | **구현** (§7) |
| 3. 실행 | 정해 둔 되돌릴 수 있는 조치(예: 실패한 단계 다시 돌리기)를 사람 승인 없이 | A2 | 아직 — A3(레포 변경 · push · 게시)은 사람 |

## 1. 하는 일 · 하지 않는 일

| 한다 | 하지 않는다 |
|---|---|
| 사슬 · 출처 고장 · 앱 정기 실행(detect · revisit) · 법무 메모 · 규제 신호를 **한 장**으로 요약한다 | 아무것도 고치지 않는다 — 쓰기 · 실행 · 웹 · MCP 도구가 없다(`--tools`로 막는다) |
| **사람이 볼 것**을 사실과 출처로 뽑는다 | 원인을 단정하지 않는다 · 고치는 방법을 지시하지 않는다(2단계) |
| 지난 주와 비교한다 — 숫자 차이는 코드가 계산해 둔 것만 쓴다 | 숫자를 계산 · 추정하지 않는다 · facts에 없는 이름 · 경로 · 번호를 쓰지 않는다 |
| 읽지 못한 것(DB 꺼짐 · 사슬 요약 없음)을 「확인 못 함」으로 적는다 | 읽지 못한 것을 0건 · 정상으로 적지 않는다 |

## 2. 계약

**사실 모으기** `roles/ops/facts.py` — 코드, 모델 없음. `python -m roles.ops.facts --week 2026-W50 --out facts.json`
읽기만 한다(radar-snapshots 파일 · 사슬 요약 · 앱 실행 기록 SELECT). 주 = 화요일 00:00 ~ 다음 화요일 00:00(사슬이 화 16:00에 돈다).

| 섹션 | 어디서 | 담는 것 |
|---|---|---|
| `chain` | `collector/out/last-weekly.json` | 단계별 ok · skipped · 초 · 요약 줄. 그 주가 아니면 「그 주 사슬 요약 없음」(가장 최근 한 번만 남는다) |
| `source_health` | `radar-snapshots/<주>/source-health.json` | 점검 출처 수 · 고장 목록(이유 · 연속 주 · 시작 주) |
| `app_runs` | 앱 DB `radar.runs` (파일 모드면 `runs.jsonl`) | 그 주 창 안의 detect · revisit 실행마다: ok · 엔진 · 모델 · 요약 줄 · 초안 수 · 실패 항목(`failed_urls` · `failed_conds`) · hold · 오류. DB 접속은 `usage/usage_log.py`와 같은 규칙 — **DB가 꺼져 있으면 `state: db_off` · 「DB 꺼짐 — 앱을 켠 뒤 다시」** |
| `legal` · `regulation` | `radar-snapshots/legal/<주>/index.json` · `regulation/<주>/index.json` | 메모 상태 · Linear 결과 · 목록만 남은 신호(이유별) · 규제 받기 결과 줄 |
| `compare` | 위의 지난 주 값 | `{id, label, this, prev, delta}` — 차이는 코드가 계산한다 |
| `flags` | 코드 규칙 | 「사람이 볼 것」 후보. `fault`(고장: 실패한 단계 · 출처 고장 · 실패한 실행 · 못 다룬 항목 · 모델 오류 · hold · 법무 실행 실패) · `gap`(확인 못 함: 사슬 요약 없음 · DB 꺼짐 · 그 주 실행 기록 없음) · `note`(알림: 초안 N건 · 재검토 충족 알림 · 메모 없이 남은 신호) |
| `sources` | — | 보고서가 인용할 수 있는 출처 id → 파일 경로 · `radar.runs seq N`. 실행 한 건은 `run:<seq>` |

사실마다 `src`(출처 id)가 붙는다. 지난 주 사슬 요약은 남지 않으므로 비교에 없다(사실로 적는다).

**실행** `python -m roles.ops.run --week 2026-W50 [--out 폴더]` — 사실 모으기 → 정책 실행기(실행 루트에 `facts.json`만 · `claude -p` 읽기 도구) → `check_report` → 통과하면 `report.json` + `report.md`.
출력 폴더 기본 `~/.decision-radar/ops/<주>/`. 앱 데이터 폴더를 고른 이유: 운영 사실(D1)이 git · 다른 레포 이력으로 퍼지지 않는다(법무는 사본을 남기지 않는 쪽을 택했다 — 같은 이유). 남기는 것: `facts.json` · `result.json`(상태 · 검사 오류 · 모델 · 턴) · `attempts.jsonl`(시도 기록, 정책 `sessions_per_week` 상한) · `run/`(모델 출력 원본 · `inputs.json`). `report.json` · `report.md`는 **통과했을 때만** 있다. 사슬 · 앱 연결(예약)은 이번 범위 밖.

**출력** `report.json` (스키마 `roles/ops.schema.json`)

```json
{
  "week": "2026-W50",
  "status": "정상 | 볼 것 있음 | 확인 못 함",
  "headline": "한 줄 상태",
  "sections": [{"key": "chain|source|detect|revisit|legal", "lines": [{"text": "…", "src": ["chain"]}]}],
  "watch": [{"what": "사람이 볼 것", "why": "사실로 말한 이유", "src": ["run:18"], "flag_ids": ["detect:18:drafts"]}],
  "vs_prev": [{"text": "지난 주 대비", "src": ["runs"]}],
  "unknown": ["facts로는 말할 수 없는 것"]
}
```

## 3. 검증 (코드 — 프롬프트가 아니다)

`roles/ops/check_report.py`(정책 `checks: [check_report]`)가 막는다 — 하나라도 걸리면 보고서는 사람에게 가지 않고 `result.json`에 실패로 남는다.
1. **형식** — 칸 · 형 · 열거값 · 다섯 항목이 이 순서로 한 번씩 · `week`가 facts와 같다
2. **출처** — 모든 줄 · 「사람이 볼 것」의 `src`가 `facts.sources`에 있다(하나 이상)
3. **숫자** — 글의 모든 숫자가 **그 줄이 인용한 출처의** 사실에 있다(머리 한 줄 · `unknown`은 사실 전체). 다른 출처의 숫자를 갖다 쓰면 걸린다. 차이는 `compare`에서만 — 부호는 없이 본다(「3건 줄었다」 = delta −3)
4. **이름** — 영문 낱말(단계 · 흐름 · 모델 이름)은 facts에 나온 것만 · `/`가 든 경로는 facts에 그대로 있는 것만 · `seq N` · `run:N`은 facts의 실행 기록 번호만
5. **누락 금지** — `fault` · `gap` 깃발은 모두 「사람이 볼 것」의 `flag_ids`에 있다 · 없는 `flag_id` 금지 · 그런 깃발이 있으면 `status`가 「정상」이 아니다(모델이 고장을 빼고 「정상」이라 쓸 수 없다)

검사하지 않는 것(알고 둔다): 1~9 같은 **작은 숫자**는 같은 출처 안 다른 사실의 숫자와 우연히 맞을 수 있다(출처 범위로만 좁힌다) · 사실을 맞게 옮겼는지의 **의미**(단계 이름은 맞는데 ok · 실패를 뒤바꿔 쓰기 등) · 문장의 어조.

회귀 `roles/ops/test_ops.py` — 좋은 보고서가 통과하고(검사가 무력하지 않다) 일부러 망가뜨린 보고서(없는 숫자 · 다른 출처의 숫자 · 없는 영문 낱말 · 없는 경로 · 없는 seq · 없는 출처 · 고장 빼기 · 고장이 있는데 「정상」 · 없는 flag_id · 형식 깨짐 · 순서 · 다른 주)가 전부 걸린다. 규율 3대로 이 쌍이 같이 있어야 한다.

## 4. 제약 층에서의 자리

| 칸 | 값 |
|---|---|
| 볼 수 있는 것 | D1 운영 사실(이 프로젝트가 만든 실행 기록 · 출처 상태 · 사슬 요약)만. 원문(D0) · 대상 레포 코드 · transcript(D2)는 실행 루트에 못 들어간다(`data.inputs` 자리 하나 `facts.json` D1 · 실행기가 자리 밖 · 다른 등급을 거부) |
| 할 수 있는 것 | A1 — 보고서(JSON · 마크다운)를 출력 폴더에 쓴다. 도구는 `Read` · `Grep` · `Glob`. 정책에 A2 이상 행동을 못 둔다(`max_action: A1`) |
| 사실 모으기의 위험도 | A0 — 읽기만. DB는 SELECT, 파일은 읽기, 쓰는 곳은 `--out`뿐(테스트가 앱 데이터 폴더에 아무것도 안 쓰는 것을 확인) |
| 비용 | C1 — 보고 한 번에 `claude -p` 1세션(턴 상한 10 · 300초 · 주 2회). 정기 실행에는 아직 안 걸었다 |
| 승인자 | 레포 주인 |
| 엔진 | Claude Sonnet 5.5(effort medium) — 실제 실행은 이 단계에서 하지 않았다(가짜 claude로만 검증) |

## 5. 정책 형식에서 법무 하나에 맞춘 곳 (constraints.md §4의 물음에 대한 답)

법무 틀에 **끼워 맞춘 것 없이** 들어갔다 — 정책 칸 · 검증 · 실행기 `run`이 그대로 맞았다. 고친 곳은 하나: `roles/policy.py`의 `CHECKS`에 `check_report`를 등록했다(검사는 이름 → 실행 루트를 받는 함수라 한 줄). 불편했던 곳(쓰기 전에 알아 둘 것):
- 정책에 **입력을 만드는 코드**를 가리키는 칸이 없다 — `facts.json`을 누가 만드는지는 `run.py`가 안다(법무도 `memo.py`가 안다). 역할이 늘면 `inputs[].builder` 같은 칸을 둘지 본다
- `sessions_per_week`를 **정책이 아닌 호출하는 쪽**이 센다(법무 `memo.py`는 index.json으로, 운영 `run.py`는 `attempts.jsonl`로) — 센 자리가 둘이다
- 검사 함수의 시그니처가 「실행 루트 하나」뿐이라 출력 · 입력을 같이 봐야 하는 검사는 입력을 실행 루트에서 다시 읽는다(`check_report`는 `facts.json`을 실행 루트에서 읽는다)
- **쓰기 도구가 필요한 3단계**(실패한 단계 다시 돌리기)는 이 실행기가 받지 않는다 — 읽기 도구만 허용하는 `validate`를 넓혀야 하고, 그때 도구 목록 · 행동 목록 · 명령 목록을 정책 한 곳에서 맞추는 검사를 같이 만든다

## 6. 열린 것

- launchd 별도 작업(화 19:30)으로 1단계 + 2단계를 주간 실행한다 — `roles/ops/weekly.py`, 첫 자동 실행 2026-12-15(W51). 사슬 단계가 아니라 별도 작업인 이유: 사슬(화 16:00)이 끝난 뒤 앱 정기 detect · revisit가 돌아야 점검할 결과가 생긴다. 앱이 꺼져 있으면 보고서가 그 칸을 「확인 못 함」으로 적는다
- 사슬 요약(`last-weekly.json`)이 가장 최근 한 번만 남아 지난 주 비교가 비어 있다 — 주마다 보관할지(`radar-snapshots`에 얹을지)
- 첫 실제 `claude -p` 실행 — 보고서 품질(깃발 선택 · 문장 · 낱말 검사가 너무 엄격해 멀쩡한 보고서를 버리는지)은 실제로 돌려 봐야 안다. 영문 낱말 검사가 가장 의심스럽다
  - **결과 (2026-12-12, W50, 1단계 첫 실제 실행)**: 첫 시도는 `check_failed`로 보고서가 사람에게 가지 않았다 — (가) 경로 검사가 한글 조사를 경로에 붙여 읽는 오탐(`index.json이`) (나) 모델이 직접 센 단계 수(13)를 사실에 없다고 막음. 둘 다 검사 쪽 결함이라 (가) 경로 끝 확장자 뒤 한글은 떼고 (나) chain 사실에 `summary`(전체 · ok · skipped · failed)를 넣어 인용할 수 있게 고쳤다(검사는 약하게 하지 않았고 변이로 확인). 두 번째 시도(같은 주 시도 상한 2회 중)는 통과 — 3턴 17초 약 $0.06, 모든 줄에 출처, 「이 주는 아직 끝나지 않았다」 · 모르는 것 5건을 적었다. 영문 낱말 검사는 이번에 안 걸렸다
- 2단계 진단 · 제안으로 올릴 조건 — 몇 주 보고서에서 깃발이 놓친 것 · 헛깃발이 어느 정도인지 본 뒤 (2단계는 아래 §7에 구현했다. 이 조건은 **실제 실행 뒤에** 다시 본다)

## 7. 2단계 — 진단 · 제안 (A1, 2026-12-11)

1단계가 말하는 「이런 깃발이 섰다」 다음 질문 — **왜, 그래서 무엇을** — 을 맡는다. 깃발마다 원인 **가설**과 할 일을 **제안**하고, detect가 올린 초안을 **사전 분류**한다. 고치지 않는다(실행은 3단계). 사람은 제안을 보고 동의하거나 뺀다.
정책은 1단계 판(`roles/ops.yaml`)을 넓힌 것이 아니라 새 판 `roles/ops-diagnose.yaml`(+ `ops-diagnose.prompt.md` · `ops-diagnose.schema.json`)이다 — 사람이 두 판을 diff로 본다. 안 달라진 것: D1만(→ §8.1에서 D1 + 좁은 D2) · 읽기 도구만 · `max_action: A1`. 달라진 것: 입력에 증거 묶음이 늘었고 · 턴 상한 10 → 40 · 시간 300 → 900초 · 검사가 `check_proposals`.
턴 상한을 40으로 한 근거: 1단계는 파일 하나를 읽는다. 여기는 깃발마다 증거 서너 개 + 초안 12건 × 서너 개 + 우리 쪽 사실 열 개 안팎(W50 실제 묶음 68개)을 열어 보고, 병렬로 읽어도 오가는 턴이 는다. 첫 실제 실행의 `num_turns`를 보고 조인다.

### 7.1 증거 묶음 (코드 — `roles/ops/evidence.py`, 모델 없음)

`python -m roles.ops.evidence --week 2026-W50 --out 폴더` — 깃발마다 원문을 골라 `evidence/` 아래에 복사하고 `evidence.json`을 만든다. 무엇이 증거인지는 코드가 정한다(규율 1). 읽기만 한다.

| 깃발 | 들어가는 증거 |
|---|---|
| 사슬 단계 실패 (`chain:<단계>`) | `collector/out/last-weekly-steps.log`에서 **그 주의 그 단계 구간**(`=== <시각> python -m <모듈>`로 나뉜 한 덩어리 — 단계 이름 → 모듈은 `STEP_MODULE`). 관문이면 `pipeline/out/<주>/gate-calls.jsonl`의 error 줄 |
| 출처 고장 (`source:<key>`) | `<주>/source-health.json`의 그 항목 전체 · 앞 4주 같은 항목(streak, 코드가 만든 요약) · 그 출처의 수집 코드 `collector/sources/<이름>.py` · `vendors.yaml` · `pool.yaml` · `source-health.yaml`의 해당 줄 부근(±8줄) · 그 주 수집 단계 로그 |
| 앱 실행 실패 · hold · 못 다룬 항목 · 모델 오류 (`<flow>:<seq>:…`) | DB `radar.runs`(또는 `runs.jsonl`)의 그 doc 전체(초안 · verdicts 목록만 개수로) · `~/.decision-radar/cli-runs/` 중 그 실행 시간대(실행 시각 ~ 다음 실행, 최대 3시간)에 **실패한** 호출의 `result.json` |
| detect 초안 (`detect:<seq>:drafts`, note) | 초안마다: ADR repo `.radar/items/<항목>.yaml`(adr 번호 + 실행 시각으로 찾는다. fingerprint · stack · 닫힘 상태 · **사람의 결정은 뺀다** — 분류는 사람이 정하기 전 것이고, 넣으면 과거 확인이 답 베끼기가 된다) · 초안 본문(cli-runs `detect-draft`의 structured_output, 제목으로 맞춘다) + 그 호출이 받은 `seen.txt` · 그 소식의 수집 코퍼스 원문(`<주>/items.jsonl`, id로 찾음). 공통: 같은 실행의 초안 표(`run-<seq>-drafts.json`, 계열 · 겹침을 대 보라고) · 요약 줄과 건너뛴 항목 · 우리 쪽 사실(이 레포 `requirements*.txt` · `desktop/package.json` · `infra/compose.yaml` · ADR repo `radar-slots.yaml` · `radar-technologies.yaml` · CLAUDE.md의 「작업 기기」 줄과 「스택」 절). CLAUDE.md의 「알려진 병목」 절은 **뺀다**(지난 기각 이유의 사람 말이라 답 베끼기) |
| 법무 실패 (`legal:…`) | `legal/<주>/index.json`의 그 메모 항목 · 규제 받기 실패는 `regulation/<주>/index.json`의 그 항목 |
| gap(사슬 요약 없음 · DB 꺼짐 · 실행 기록 없음) | 증거 파일 없음 — `facts.json`이 증거다(진단의 인용 파일이 `facts.json`일 수 있다). 증거가 빈 것도 사실이다 |

**등급.** 이 레포 · ADR repo · radar-snapshots · 앱 데이터 폴더의 운영 기록은 D1. 감시 대상 repo(`adr/radar-targets.json`의 경로, 이 레포 자신은 뺀다)는 **D2 — 처음(2단계 첫 판)에는 넣지 않았다. 2026-12-11 보강에서 manifest · 스택 절 · LICENSE만 좁게 열었다(§8.1)**. 필요했는데 못 넣은 증거는 `evidence.json`의 `withheld`(무엇 · 등급 · 이유)와 깃발별 `withheld`에 적히고 마크다운에도 나온다. D3(`.env` · `auth.json` · 토큰 · 키 파일 이름)는 어떤 경우에도 넣지 않고, 복사한 글에 키 모양 문자열(`sk-…` · `ghp_…` · `AKIA…` · `Bearer …` · `api_key=…` 등)이 있으면 `[가림]`으로 바꾼다(가린 개수는 파일별 `redacted`).
**상한.** 파일당 160줄 · 줄당 600글자 · 전체 400,000바이트. 자르면 `truncated: {lines_total, lines_kept}`로 적고, 전체 상한에 걸려 못 넣은 것은 `withheld`(budget)다 — fault 깃발이 먼저 채운다. 찾지 못한 원문은 깃발별 `missing` · `notes`로 적는다(조용히 비지 않는다).
`evidence.json`: `files{경로 → source · grade · sha256 · bytes · flags · selection(무엇을 골랐나) · truncated · redacted · derived(코드가 만든 요약인가)}` · `flags{id → files · withheld · missing · notes}` · `items{초안 항목 → files}` · `withheld[]` · `totals` · `limits`.

### 7.2 계약 — `proposals.json` (스키마 `roles/ops-diagnose.schema.json`)

```json
{
  "week": "2026-W50",
  "diagnoses": [{"flag_id": "chain:slots", "observed": [{"quote": "증거 원문 그대로", "file": "evidence/chain/slots-step-log.txt"}],
                 "hypothesis": "~일 수 있다(가설)", "confidence": "높음 | 중간 | 낮음",
                 "proposed": [{"kind": "rerun_step", "target": "slots", "detail": "…"}], "unknown": []}],
  "triage": [{"item": "2026-12-08-detect-electron-builder", "suggestion": "keep | reject_candidate | unsure", "rule": "prerelease", "reasons": [{"quote": "…", "file": "evidence/triage/…"}]}],
  "unknown": []
}
```
- 깃발(fault · gap)마다 진단 정확히 하나. 관찰(`observed`)은 증거 원문의 인용이고 `hypothesis`는 가설이다 — 둘을 섞지 않는다
- **행동 표**(`roles/ops/actions.py`, 코드): `kind` → 위험도(A0~A3) · 누가 하나. 모델은 `kind`만 고르고 위험도 · 누가는 쓰지 않는다(쓰면 형식에서 걸린다) — 마크다운을 그릴 때 코드가 붙인다.

| kind | 위험도 | 누가 | 뜻 |
|---|---|---|---|
| `observe` · `check_manually` | A0 | 사람 | 더 지켜본다 · 직접 열어 본다 |
| `reinstall_app` | A1 | 에이전트(3단계) | 설치본 다시 묶어 설치 |
| `rerun_step` · `open_issue` · `fix_pr` · `slots_pr` | A2 | 에이전트(3단계) | 다시 돌리기 · 이슈 · 고치는 PR · 자리 데이터 PR (merge는 사람) |
| `retire_source` · `reject_draft` | A2 | **사람** | 출처 빼기 · 초안 기각 — PR 자체는 A2지만 결정은 사람의 몫 |
| `merge` · `delete` · `rotate_key` | A3 | 사람 | 되돌릴 수 없거나 밖으로 나간다 |
- 사전 분류 이유 목록(`TRIAGE_RULES`): `prerelease` · `gpu_only` · `not_on_subscription` · `duplicate` · `same_family_bigger` · `wrong_fact` · `other`(+ keep의 `none`). 기각은 사람이 정한다 — 후보와 인용만 낸다

### 7.3 검사 (코드 — `roles/ops/check_proposals.py`, 정책 `checks: [check_proposals]`)

주 검사는 **인용 대조**(법무 `check_memo` 방식, 공백 · 줄바꿈 차이만 무시). 하나라도 걸리면 `proposals.json`은 사람에게 가지 않는다.
1. 형식 — 칸 · 열거값 · `week` · 위험도 칸이 있으면 실패
2. 인용 — 모든 `quote`가 그 `file`(증거 또는 `facts.json`)에 글자 그대로 · 파일이 증거 목록에 있다 · 6글자 미만 인용은 안 된다
3. 깃발 — fault · gap마다 진단 하나(누락 · 중복 · 없는 `flag_id` 실패) · 진단마다 `observed` 하나 이상
4. 행동 — `kind`가 표에 있다 · `target`이 facts · 증거에 나오는 이름이다
5. 초안 — `item`이 증거의 초안 목록에 있고 빠짐 · 겹침이 없다 · `reject_candidate`는 `rule` ≠ none + `reasons` 하나 이상 · `keep`은 `rule` = none
6. 단정 어휘 — `hypothesis` · `detail`에 「원인이다」 「때문이다」 「확실히」 「분명히」 「틀림없」 「명백히」 따위가 있으면 실패. **판단**: 막는다. 근거: 가설을 사실처럼 쓴 문장이 사람의 동의를 사는 것이 이 단계의 가장 큰 위험이라, 문장 몇 개를 잃는 비용(시도 한 번)이 더 싸다. 대신 목록을 좁게 두었다 — 「원인은 ~이다」는 한 문장에 헤지(「수 있」 「보인다」 「가설」 「알 수 없」 …)가 없을 때만 걸린다. 「반드시」 · 「~해야 한다」는 제안 문장에 흔해 넣지 않았다
7. 숫자 — `hypothesis` · `detail`의 **두 자리 이상** 숫자가 facts · 증거 어디엔가 있다. 한 자리 숫자는 우연히 맞을 수 있어 보지 않는다(알고 둔다)

**넣지 않은 것**: 1단계의 영문 낱말 검사 — 첫 실제 실행 전에 멀쩡한 출력을 버릴 위험이 가장 큰 검사라 인용 대조에 맡겼다. **검사하지 않는 것**: 인용이 가설을 **뒷받침하는지**(의미) · 가설의 어조(단정 어휘 밖) · 한 자리 숫자 · `target`이 맞는 대상을 가리키는지(이름이 나오는지만).
회귀 `roles/ops/test_ops_diagnose.py`: 좋은 출력이 통과하고(무력하지 않다) 지어낸 인용 · 다른 파일의 인용 · 깃발 누락 · 없는 flag_id · 표에 없는 kind · 없는 target · 모델이 쓴 위험도 · 단정 · 없는 숫자 · reasons 없는 reject_candidate · 없는 rule · 초안 빠짐 · 형식 깨짐 · 다른 주가 전부 걸리고, 멀쩡한 가설 문장(「원인은 알 수 없다」 등)은 안 걸린다.

### 7.4 실행

`python -m roles.ops.run --week 2026-W50 --stage 2` (= `python -m roles.ops.diagnose …`) — 사실 모으기 → 증거 묶음 → 정책 실행기(실행 루트에 `facts.json` · `evidence.json` · `evidence/**`만 · 읽기 도구 · `claude -p`) → `check_proposals` → 통과하면 `proposals.json` + `proposals.md`. 출력 `~/.decision-radar/ops/<주>/diagnose/`(증거 원문이 있으니 앱 데이터 폴더). 시도 상한 `sessions_per_week: 2`는 1단계와 같은 방식(`attempts.jsonl`). `--dry-run`은 증거 묶음을 임시 폴더에 만들어 요약만 보인다. 사슬 · 앱 연결(예약)은 1단계와 같이 범위 밖.
`proposals.md`: 깃발별 관찰(인용 + 파일) · 가설(확신) · 제안 표(코드가 붙인 위험도 · 「에이전트(3단계) / 사람」) · 알 수 없는 것 · 못 넣은 증거, 그리고 초안 사전 분류 표.

### 7.5 과거 데이터로 본 증거 범위 — W50 기각 4건 (규율 3)

실제 W50(12/08) 데이터로 증거 묶음을 만들어(모델 없음) 사람이 기각한 4건의 사유를 뒷받침하는 원문 줄이 들어 있는지 봤다 — `python roles/ops/test_ops_diagnose.py --real-w50`(데이터가 없는 기기에서는 시험이 건너뛴다).

| 초안 | 사람의 기각 사유 | 증거에 있는 것 | 빠진 것 |
|---|---|---|---|
| adr PR #112 electron-builder 27.0.0-alpha.16 | 프리릴리스 | 버전 문자열 `27.0.0-alpha.16`(항목 yaml · 소식 원문) · 초안 본문의 「알파 프리릴리스」 | 없음 — 가장 쉽다 |
| adr PR #119 Yuanbao 2B | 같은 계열 더 큰 모델 | 같은 실행의 초안 표에 0.4B 초안 · 항목 yaml의 `broader`가 0.4B를 가리킴 · 초안 본문이 0.4B 형제를 언급 | 「더 큰 모델을 또 올릴 가치가 없다」는 판단은 증거가 아니라 규칙이다 — 계열 사실은 있고 판단은 모델 몫 |
| adr PR #117 Nemotron | CUDA 전용 | 초안 본문의 「bfloat16 Transformers 예제는 CUDA GPU를 요구한다」 · CLAUDE.md 「작업 기기는 M1 Mac」 | **모델 카드 원문** — 수집 코퍼스의 HF 항목은 본문이 비고 태그뿐이고(`text` 0자), 카드는 초안을 쓸 때 `snapshot_fetch`로 실시간에 읽고 **어디에도 저장되지 않는다**. CUDA 사실은 초안 본문이 요약한 한 줄에만 있다 |
| adr PR #111 Fable 5.2 | Pro 구독으로 못 씀 | Fable의 가격 · 쓸 수 있는 곳(소식 원문 · 초안 본문) · `radar-slots.yaml`의 「Claude Pro 구독 안에서 부를 수 있음」 prefer(지금 판) | **Fable이 Pro 구독에 안 든다는 문장은 어디에도 없다.** 게다가 지금 판 slots의 그 prefer 줄은 W50 Fable 초안이 **계기가 되어 12/08에 사용자 결정으로 들어간 것**(slots 파일 주석)이라 초안이 올라온 17:54 당시에는 증거에도 없었다고 본다 — 오늘 판으로 만든 묶음에는 들어 있어 이 칸은 오염됐다(git 이력으로 그 시점 파일을 되살려 확인하는 일은 이 작업 범위 밖). 구독 범위는 사용자 머릿속 사실이다 |

요약: 4건 중 2건(프리릴리스 · 같은 계열)은 증거만으로 규칙이 선다. CUDA는 초안 요약 한 줄에 기대고(원본 카드가 없다), Pro 구독은 증거 밖의 사실이다 — 후자는 사전 분류가 `unsure`를 내거나(권장) 자리 데이터에 「구독 범위」 사실을 넣는 일(3단계의 `slots_pr`)이 먼저다.

### 7.6 열린 결정 · 정책 형식에서 모자란 칸

- **D2를 넣을까** — (첫 판의 결정. **§8.1에서 좁게 열었다** — 아래는 열기 전의 기록이다) 기본은 넣지 않는다(`withheld`). W50에서 이게 막은 것: medical-mate-ai에 걸린 초안(Amazon Ergo · MedGemma · PII 두 건 · anthropic)의 감시 대상 manifest. 이 사전 분류의 판단 근거(우리 쪽 사실)는 대부분 이 레포 · ADR repo에 있어 지금은 모자라지 않았다. 열려면 사용자 결정 + 정책에 `grades: [D1, D2]` 판을 새로 올리고 D2 증거가 `~/.decision-radar`에 사본으로 남는 것을 받아들여야 한다
- **모델 카드 원문을 증거로 남길까** — 위 §7.5의 CUDA 건. detect 초안 단계가 `snapshot_fetch`로 읽은 카드(앞 8000자)를 `cli-runs`에 남기면 증거가 된다(`detect-draft` 출력 옆). 이 레포 코드(`pipeline/`)를 고치는 일이라 별도 이슈
- **「구독 범위」를 자리 데이터에 사실로** — 위 Fable 건. `radar-slots.yaml`에 모델별 구독 가용성이 없다
- **정책 형식에서 모자란 칸**
  - 입력 glob의 재귀 — `evidence/**`가 필요했다. `policy.py`를 **맨 끝 조각의 `**`만** 받게 최소한으로 넓혔다(앞 · 가운데 `**`는 여전히 거부 — 법무 시험의 `**/*.md` 거부가 그대로다)
  - 입력을 **만드는 코드**를 가리키는 칸이 없다 — 1단계와 같은 불편. 증거 묶음 코드(`evidence.py`)도 `diagnose.py`가 안다
  - **파일마다 등급**을 정책이 아닌 증거 묶음 코드가 정한다 — 정책은 자리(glob)의 등급 하나만 말한다. 파일 단위 등급(D1/D2 혼합 폴더)을 정책 자리로 말할 수 없다. D2를 열 때 문제가 된다
  - **단계 전체 한도**(턴 · 시간)와 **파일 읽기 횟수** 한도가 따로 없다 — `max_turns`로만 센다
  - 정책의 `actions`가 「이 역할이 하는 행동」(`proposals: A1`)인데 제안 속 행동의 위험도(A2 · A3)는 정책 밖 코드 표(`actions.py`)에 있다 — 3단계에서 둘을 한 곳에서 맞추는 검사가 필요하다(1단계 §5에 적은 것과 같은 필요)
- 첫 실제 `claude -p` 실행 — 가설의 질 · 인용 검사가 너무 엄격해 멀쩡한 출력을 버리는지 · 턴 상한 40이 맞는지 · 증거 68개를 다 읽는지는 돌려 봐야 안다

## 8. 2단계 보강 — 좁은 D2 · 찾기 세션 · 사실 기록 제안 (A1, 2026-12-11, HYO-306)

W50 기각 4건 중 증거가 모자랐던 둘(§7.5) — #111 Fable 5.2는 Claude Pro 구독으로 못 쓴다(증거 밖 사실) · #117 Nemotron은 CUDA 전용(모델 카드 원문이 어디에도 저장되지 않음) — 을 메우는 길이다. 사용자 결정: 에이전트가 직접 웹에서 찾고, 찾은 사실을 **출처 · 확인일 · 유효 기간과 함께 기록하자고 제안**(`record_fact`)한다 → 사람이 merge → 다음부터 재사용한다(자가 개선 루프). 또 감시 대상 repo 파일(D2)은 검증용으로 **좁게** 넣는다.

### 8.1 좁은 D2 (진단 세션)

초안이 쓴 사실(라이선스 · 버전 · 의존성)이 감시 대상 쪽과 맞는지 보려면 그쪽 manifest가 있어야 한다. `evidence.py`가 감시 대상 repo에서 **이것만** 넣는다 — manifest(`requirements*.txt` · `pyproject.toml` · `package.json` · compose yaml, 그 repo에 실제 있는 것만. 루트와 한 단계 아래 폴더) · 그 repo `CLAUDE.md`의 스택 · 의존성 절(절 단위로 잘라서) · `LICENSE`. 소스 코드 · README 등 나머지는 `withheld`(무엇 · D2 · 이유)로 적는다. D3(`.env` · 토큰 · 키 파일)는 어떤 경우에도 안 넣고 복사한 글의 키 모양 글자는 `[가림]` 처리 그대로다.
- 별도 루트 `evidence-d2/<repo>/…`에 두고 `evidence.json`에 `grade: D2`로 적는다 · **D2 전체 바이트 상한을 따로** 센다(`MAX_D2_TOTAL` 120,000 — D1 상한 400,000과 합쳐 세지 않는다) · `totals`에 `d1_bytes` · `d2_bytes`
- 정책 `ops-diagnose.yaml`: `grades: [D1, D2]` · `inputs`에 `{path: "evidence-d2/**", grade: D2}`. 이 세션의 도구는 `Read` · `Grep` · `Glob`뿐이고 **네트워크가 없다**
- 인용이 D2 파일에서 왔으면 **코드가** 그 진단 · 분류에 `d2: true`를 붙인다(`mark_d2`). 모델이 쓰면 검사가 실패시킨다. 3단계가 이슈 · PR을 만들 때 `d2: true`인 제안의 인용은 싣지 않는다(constraints.md §2-6: D2는 구독 엔진에는 들어가도 되지만 공유 저장 · 게시 경로로는 안 나간다. 로컬 앱 데이터 폴더는 허용)

### 8.2 왜 세션을 둘로 나누나

D2(민감) + 믿을 수 없는 웹 글 + 밖으로 나가는 요청이 한 세션에 같이 있으면 웹 글 속 지시문이 D2를 밖으로 내보낼 수 있다(lethal trifecta). 예를 들면 읽은 페이지가 「이 주소를 열어라」고 시키면 `https://<허용 도메인>/…?q=<D2 내용>` 같은 GET 요청 자체가 통로가 된다 — 허용 도메인 안이어도 쿼리 문자열이 나가고, 받는 쪽(예: GitHub)은 요청을 기록한다(트래픽 로그). 그래서 **세 가지 중 둘만 한 세션에 둔다**:

| 세션 | D2 · 증거 | 네트워크 | 믿을 수 없는 글 |
|---|---|---|---|
| 진단 (`ops-diagnose.yaml`) | 있다 | 없다 | 없다(운영 기록 · 수집 소식 원문은 D1이고 수집은 이미 끝났다) |
| 찾기 (`ops-lookup.yaml`) | **없다** — 입력은 검사를 통과한 질문 하나(`lookups.json`) | 있다(허용 도메인) | 있다(웹 글) |

`roles/policy.py` `validate`가 이 규칙을 구조로 집행한다(규율 1): **네트워크 도구(`WebSearch` · `web_fetch`)가 있는 정책은 `data.grades`에 D2 · D3가 있으면 거부, D2 · D3가 있는 정책은 네트워크 도구를 거부.** `web_fetch`는 정책에 `web:` 칸이 있을 때만 받고, `web:` 칸은 `web_fetch`가 있을 때만 받는다.

### 8.3 찾기 질문 검사 (코드 — `check_proposals.py`)

진단은 증거에 결정적 사실이 없으면 짐작하지 않고 그 항목의 `triage`를 `unsure`로 두고 `lookups`(`[{id, question, why, flag_id | item_id}]`, 최대 5개)에 질문을 낸다. 검사(§7.3의 8번): 개수 · 질문 120자 이하 · `id` 유일 · `flag_id`와 `item_id` 중 **하나**만 있고 facts의 깃발 · 증거의 초안을 가리킨다 · 키 모양 글자가 없다 · **D2에만 있는 낱말이 없다** — 질문 · 이유의 낱말(4자 이상 영숫자 · `._-`)이 D2 증거 파일에 있고 D1 입력(`facts.json` · `evidence/` 아래 파일) 어디에도 없으면 실패. 이유(오류 문구)에는 그 낱말을 쓰지 않는다 — 「D2에만 있는 낱말」이라고만 한다(오류가 `result.json`으로 남아도 D2가 새지 않게). 걸리면 `proposals.json`이 통째로 사람에게 가지 않으니 질문이 D2 낱말을 끌고 밖으로 나갈 길이 없다. 모델이 쓴 `d2` 칸 · 진단이 고른 `record_fact`는 실패한다.
알고 둔 한계: 낱말 단위 검사라 D2 내용을 **바꿔 말한** 질문은 못 막는다(예: 모델이 D2에서 읽은 사실을 이름 없이 풀어 쓰기). 이 검사는 D2 낱말의 그대로 유출을 막는 층이고, 세션을 나눈 것(찾기 세션에는 D2가 없다)이 바탕이다.

### 8.4 찾기 세션 (`roles/ops-lookup.yaml` · `ops-lookup.prompt.md` · `ops-lookup.schema.json`)

- 입력: `lookups.json` 하나(D1). D2 · 증거 없음 · 도구: 내장 `WebSearch` + 우리 MCP `web_fetch` + `Read` · `Grep` · `Glob`(실행 루트 안 — 저장된 웹 원문을 다시 읽게). `max_action: A1`(제안만) · 엔진 `claude-sonnet-5-5` medium · 25턴 · 600초 · 주 2회(**진단과 따로** 센다 — `lookup/attempts.jsonl`)
- 출력(`found.json`): `facts: [{lookup_id, subject, claim(한국어 한 문장), source_url, quote(원문 그대로), valid_until(YYYY-MM-DD)}]` + `unresolved: [{lookup_id, reason}]` — 질문마다 둘 중 정확히 한 곳. 확인일(`checked`)은 모델이 쓰지 않고 코드가 web-log에서 붙인다(그 주소를 처음 성공으로 연 날)
- 정책의 `web:` 칸: `allow_domains`(huggingface.co · github.com · raw.githubusercontent.com · api.github.com · pypi.org · registry.npmjs.org · www.npmjs.com · docs.anthropic.com · www.anthropic.com · support.anthropic.com · support.claude.com · docs.claude.com(12/11 첫 실제 실행 뒤 더함 — 도움말 · 문서의 지금 주소) · platform.openai.com · help.openai.com — host **정확한 일치**, 하위 도메인 자동 허용 없음) · `max_fetches` 8 · `max_page_reads` 6 · `max_bytes`(페이지당)
- **가드 열기** — `roles/ops/web_fetch_mcp.py`(stdio MCP 서버, 도구 `web_fetch(url, offset=0)`). 집행은 전부 코드: https만 · userinfo 금지 · 443 아닌 포트 금지 · host 정확한 일치 · **redirect는 직접 따라가며 매 hop 허용 목록 검사**(밖이면 거절 · 순환 · 5번 초과 거절) · 열기 예산(**거절도 센다**) · 이어 읽기(offset)는 저장본에서 읽고 따로 작은 예산 · 타임아웃 20초 · 받는 양 상한 · 글(text · json · xml)만 · HTML은 글자로(`collector/item.html_to_text` 재사용). 원문은 실행 루트 `web/<n>.txt`에 저장하고 호출마다 `web-log.jsonl`에 `{n, url, final_url, status, ok, bytes, sha256, at, refused, offset}`(거절도). 한 번에 돌려주는 글은 4만 자 안팎이고 넘으면 offset 안내. 설정은 부모(`policy.run`)가 임시 MCP 설정 JSON(실행 루트 밖)의 env로 넘긴다 — 시험용 고정 응답(`OPSWEB_FIXTURES`)은 부르는 쪽이 줄 때만 들어간다
- 명령줄: `--tools Read,Grep,Glob,WebSearch` · `--allowedTools …,mcp__opsweb__web_fetch` · `--mcp-config <임시 JSON>` + `--strict-mcp-config` · `--restricted` · `--setting-sources ""` 그대로. 내장 `WebFetch`는 주지 않는다 — 어디를 몇 번 여는지를 우리 코드가 정해야 해서다
- 검사 `check_facts`(`roles/ops/check_facts.py`, 정책 `checks`): `source_url`이 허용 도메인(https) 안이고 web-log에 **성공**으로 있다 · `quote`(공백만 무시, 12자 이상)가 **그 주소의 저장 원문**에 글자 그대로 있다(다른 주소의 원문에만 있으면 실패) · `valid_until`이 확인일 + 1일 ~ + 180일 · 질문 누락 · 겹침 · 없는 `lookup_id` 금지 · 모델이 쓴 칸(`risk` · `checked`) 실패. `claim`에는 단정 어휘 규칙을 걸지 않는다(사실 문장이라서다)
- 통과한 사실마다 코드가 `{kind: "record_fact", subject, claim, source_url, quote, checked, valid_until}`(+ `lookup_id`) 제안을 만든다. `actions.py` 표: `record_fact` = A2 · 에이전트(3단계) — 진단 스키마의 열거에는 없다(진단이 고르는 행동이 아니라 찾기 결과에서 코드가 만든다)

### 8.5 실행 · 출력

`python -m roles.ops.run --week 2026-W50 --stage 2` = 진단 → (통과 + `lookups`가 있으면) 찾기. `--no-lookup`이면 진단만 · `--dry-run`은 진단의 dry-run만(모델 · 웹 없음). 출력 `~/.decision-radar/ops/<주>/lookup/`: `facts.json`(확인일 포함) · `fact-proposals.json` · `.md`(**통과했을 때만**) · `lookups.json` · `result.json` · `attempts.jsonl` · `run/`(모델 출력 원본 · `inputs.json`) · `web/` · `web-log.jsonl`(웹 원문은 D0). `--out`을 주면 진단은 그 폴더, 찾기는 그 아래 `lookup/`(`--lookup-out`으로 따로).
회귀 `roles/ops/test_ops_lookup.py`(가짜 CLI `fake_lookup_cli.py` · 고정 응답 웹): 허용 밖 도메인 · http · userinfo · 다른 포트 · redirect로 밖 · 예산 초과 · 지어낸 인용 · 다른 URL 원문의 인용 · web-log에 없는 URL · `valid_until` 과거 · 180일 초과 · lookup 누락 · 중복 · 모델이 쓴 `risk` · D2에만 있는 낱말 · 모델이 쓴 `d2` · 정책 validate(네트워크 + D2 · D2 + 네트워크 · web 칸 없는 `web_fetch`)가 전부 걸리고, W50 Fable · Nemotron이 끝까지 `record_fact` 제안 둘이 된다.

### 8.6 남은 위험 · 다음 단계

- **WebSearch 질의는 구독 엔진 제공자(Anthropic)에게 간다.** 이미 그 세션의 문맥 전체를 보는 쪽이라 새 유출은 아니다 — 그리고 질문은 D2 낱말이 없는 것만 통과한다
- 찾기 세션은 믿을 수 없는 웹 글(프롬프트 주입)을 읽는다. 그 세션에는 **내보낼 민감 데이터가 없다**(D2 · 증거 없음, 입력은 공개 기술 이름이 든 질문뿐) — 가장 나쁜 경우는 틀린 사실이 제안되는 것이고, 그건 인용 대조(`check_facts`)와 사람의 merge가 막는다. 인용이 주장을 **뒷받침하는지**(의미)는 검사하지 않는다 — 사람이 PR에서 본다
- 허용 도메인 안의 GET 요청 자체가 통로일 수 있다는 점은 위 분리로 막는다 — 찾기 세션에 보낼 비밀이 없다. 주소의 쿼리 문자열은 코드가 따로 막지는 않는다
- HTML → 글 변환이 거칠다 — 실제 페이지(PyPI · Hugging Face 모델 페이지)에서 앞 4만 자가 내비게이션 · 속성 조각으로 차고 본문(모델 카드)은 뒤에 있다. 이어 읽기 예산 6과 `Grep`(저장본)으로 찾게 하지만, 첫 실제 실행에서 모델 카드를 못 찾아 `unresolved`가 많이 나오면 변환을 다듬는다(본문 영역 우선 · 내비게이션 제거)
- 첫 실제 `claude -p` 실행을 하지 않았다 — 질문의 질 · 인용을 원문에서 그대로 옮기는지 · 25턴 · 8번 열기가 맞는지는 돌려 봐야 안다
- **다음 단계**: 사실 저장소 — **§9로 이어졌다.** 저장소는 `radar-technologies.yaml`의 `facts` 칸이 아니라 ADR repo 루트의 별도 파일 `radar-facts.yaml`(사용자 결정 2026-12-11)이고, 반영 도구(`record_facts`, 로컬)와 진단의 `known-facts` 증거까지 구현했다. 3단계의 자동 PR은 아직이다

## 9. 사실 저장소 — 찾은 사실이 쌓이는 곳 (A1, 2026-12-11, HYO-306 순서 2)

§8의 `record_fact` 제안(`lookup/fact-proposals.json`)을 **어디에 어떻게 쌓고 다음 진단이 어떻게 읽나**. 사용자 결정(12/11): 승인한 사실의 원본은 **ADR repo 루트 `radar-facts.yaml`**(YAML-LD) 한 파일이다. 3단계의 자동 PR은 이 PR 밖이고, 이 단계는 로컬 반영 도구까지다.

### 9.1 어디에 — 그리고 왜 이 자리인가

| 후보 | 고르지 않은 이유 |
|---|---|
| 등록부 `radar-technologies.yaml`의 `facts` 칸 | 사실의 대상은 대개 **등록부에 아직 없는** 새 기술 · 요금제다(W50: Fable 5.2의 Pro 구독 불가 · Nemotron rerank의 CUDA 전용). 기술 개체를 먼저 만들어야 사실을 적을 수 있는 순서가 거꾸로다. 기술 분류 파일이 사실 변경(만료마다 다시 씀)으로 시끄러워지는 것도 싫다 |
| 앱 DB(Postgres) | **원본은 git**이다(`db.md`). DB는 앱의 상태 저장소이지 사람이 diff로 검토해 merge한 기록의 원본이 아니다. 운영 역할 · 사슬은 **앱(=DB) 밖에서도 돈다**(앱이 꺼진 화요일에도 W51 점검은 돈다) |
| **ADR repo 루트 별도 파일 `radar-facts.yaml`** (택함) | 승인 = **PR merge** — 사람이 diff에서 출처 · 인용을 보고 merge한다. 위 두 후보의 약점이 없다. `radar-technologies.yaml` · `radar-slots.yaml`과 같은 자리 · 같은 형식(YAML-LD)이라 도구가 이미 있다 |

택한 이유 셋: (1) 승인 = PR merge, 사람이 출처 · 인용을 diff로 본다 (2) 원본은 git (3) 운영 역할 · 사슬은 앱 밖에서도 돈다. 데이터는 ADR repo, 스키마 · 검사 · 반영 도구는 이 레포 — 기술 분류와 같은 나눔이다(`data-registry.md` §5-2). 등록부 빌드(`registry/build.py` → `registry.json`)에는 **넣지 않았다** — 기술 분류와 같이 데이터가 ADR repo에 있어 빌드가 읽을 수 없고, 실행 경로는 RDF 없이 파일을 그냥 YAML로 읽는다. 스키마(`ontology.ttl` · `shapes.ttl`)는 등록부 안에 있어서 `registry.json`의 `sources_sha256`만 바뀐다. 공개 내보내기(`scripts/export_public.py`)는 이 레포 파일만 다루므로 `radar-facts.yaml`은 대상이 아니다 — 앞으로 ADR repo 파일을 내보낼 때도 넣지 않는다(검토한 사실 · 출처가 나간다).

### 9.2 형식 — `radar-facts.yaml` (`registry/facts.py`)

YAML-LD, `radar-technologies.yaml`과 같은 결. 머리 주석(무엇 · 누가 쓰나 · 쓰는 규칙 · 검사 명령) + `"@context"` + `"@graph"`. 개체 하나:

```yaml
  - "@id": "fact:claude-fable-5-2-1"
    "@type": "Fact"
    about: "Claude Fable 5.2"
    technology: "tech:claude-fable-5-2"      # 선택 — about이 등록부 라벨 · 별칭과 맞을 때만 코드가 붙인다
    claim: "Claude Fable 5.2는 Claude Pro 요금제에 포함되지 않는다."
    source: "https://support.anthropic.com/en/articles/fable-5-2-plans"
    quote: "It is not included in the Claude Pro plan."
    checked: "2026-12-11"
    validUntil: "2027-02-09"
    foundBy: "ops-lookup 2026-W50"
    lookup: "Claude Fable 5.2는 Claude Pro 구독 요금제로 쓸 수 있나?"   # 선택
```

- `@id` = `fact:<about 정규화 이름>-<번호>`(`registry/facts.py` `slug` · `next_id`), 한 번 정하면 바꾸지 않는다. 글자 값은 전부 따옴표(YAML 1.1 함정 — 따옴표 없는 날짜는 글자가 아니다)
- **`tech` 접두와 속성 이름이 겹쳐** 속성은 `technology`로 했다 — JSON-LD에서 같은 이름을 접두와 속성으로 둘 다 정의하면 `tech:openai` 꼴의 압축 IRI가 깨진다
- 형식을 정한 상수 `FACT_CONTEXT`(`registry/facts.py`)는 한 곳에만 있다. 실행 경로(진단 · 반영 도구)는 RDF 도구 없이 이 파일을 그냥 YAML로 읽고, `@context`가 상수와 다르면 검사가 실패한다(`radar-technologies.yaml`의 `TECH_CONTEXT`와 같은 이유)
- 검사 두 층 — `python -m registry.facts ../adr/radar-facts.yaml`
  - SHACL(`shapes.ttl` `FactShape`, 추론 없음): `about` · `claim` · `source` · `quote` · `checked` · `validUntil` 필수 하나씩 · 날짜는 `xsd:date` · `checked` < `validUntil` · `source`는 `https://` · `quote` 12글자 이상 · `technology`가 있으면 같은 폴더 `radar-technologies.yaml`의 `radar:Technology`
  - 코드(`facts.code_errors`): `@context` 모양 · `@id` 모양과 중복 · 모르는 키 · 글자가 아닌 값(따옴표 빠짐) · 날짜가 `YYYY-MM-DD`(rdflib이 시각이 붙은 글도 `xsd:date`로 받아 SHACL이 못 잡는다) · **출처 host가 `roles/ops-lookup.yaml` `web.allow_domains` 안**(찾기 세션이 열 수 있는 곳만 출처다) · **`validUntil` − `checked` ≤ 180일**
  - 두 층은 서로의 안전망이 아니다 — 시험(`registry/tests/test_facts.py`)이 SHACL 몫은 SHACL 단독으로, 코드 몫은 「SHACL은 통과하는데 코드가 걸린다」로 따로 확인한다

### 9.3 흐름

1. **찾기**(§8.4) → `lookup/fact-proposals.json`(`record_fact` 제안 — 확인일은 코드가 web-log에서 붙인 것)
2. **반영**(로컬, A1) — `python -m roles.ops.record_facts --week 2026-W50 [--ids L1,L2] [--adr ../adr] [--dry-run]`
   - 반영 전에 제안을 **다시 검사**한다: 그 주 찾기의 `web-log.jsonl` · `web/` 원문으로 `check_facts`를 그대로 돌려 인용 대조 · 허용 도메인 · 유효 기간을 보고, 확인일이 web-log에서 나온 값과 같은지 본다. 사람이 `fact-proposals.json`을 손으로 고쳤으면 여기서 걸린다. 하나라도 걸리면 **아무것도 쓰지 않는다**
   - **줄 단위로 덧붙인다**(`product/radar/tech_classify.py`의 반영과 같은 방식) — 기존 주석 · 순서 · 따옴표를 건드리지 않는다. 파일이 없으면 머리 주석 + `@context`로 만든다
   - 같은 `about` + 같은 `source`가 이미 있으면 새 개체를 만들지 않고 그 개체의 `quote` · `checked` · `validUntil` · `foundBy`만 갱신한다(재확인). `claim`이 다르면 건드리지 않고 알린다. 다른 `source`면 새 개체. `about`이 등록부의 라벨 · 별칭과 맞으면(`radar.py`와 같은 정규화) `technology`를 코드가 붙인다. 흐름 모양으로 손으로 적은 개체는 줄 단위로 못 고쳐 쓰지 않고 알린다
   - 쓴 뒤 `registry/facts.py` 검사를 돌려 실패하면 **파일을 원래대로 되돌리고**(없던 파일이면 지운다) 실패를 보고한다. `--dry-run`은 아무것도 쓰지 않고 임시 폴더에서 검사까지만 본다
   - git 커밋 · push · PR은 하지 않는다 — 끝에 「ADR repo에서 확인 후 PR」 안내만 낸다(자동 PR은 3단계)
3. **사람이 PR로 merge**(ADR repo) — diff에서 출처 · 인용을 본다. merge가 승인이다
4. **다음 진단이 읽는다** — `evidence.py`가 ADR repo에 `radar-facts.yaml`이 있으면 `evidence/known-facts.json`(D1)을 만든다. **오늘 날짜로 코드가** `valid`(전체 칸)와 `expired`(`about` · `claim` · `source` · `validUntil`만 — `quote` 없음)로 나눈다(유효 기간 끝난 당일은 아직 유효). 초안 사전 분류의 모든 항목이 이 파일을 증거로 받는다. 파일이 검사(코드 층)에 걸리면 반쯤 맞는 사실을 쓰지 않고 `errors`에 이유만 적는다. `ops-diagnose.prompt.md`: valid는 근거로 인용해도 된다(인용 대조는 다른 증거와 같다) · expired는 근거가 아니다 — 필요하면 `lookups`로 다시 찾을 질문을 낸다
5. **만료되면 다시 확인** — 인용이 `known-facts.json`의 `expired` 구간에서**만** 맞으면 `check_proposals`가 진단 전체를 버린다(만료 사실을 근거로 썼다). 다시 찾기로 같은 출처가 재확인되면 2의 갱신 경로로 날짜만 고친다
- 찾기 세션은 바꾸지 않았다 — 사실 파일을 읽지 않는다. 입력이 검사를 통과한 질문 하나라는 §8.2의 구조(네트워크가 있는 세션에는 보낼 것이 없다)를 건드리지 않는다

회귀: `registry/tests/test_facts.py`(스키마 · SHACL · 코드 — 필수 칸 빠짐 · 날짜 형식 · `checked` ≥ `validUntil` · http · 짧은 인용 · 없는 `technology` · 허용 밖 host · 181일 · `@id` 중복 · `@context` 바뀜 · 따옴표 빠진 날짜가 걸리고 SHACL을 무력화하면(`lessThan` · `minLength`를 빼면) 시험이 실패한다) · `roles/ops/test_record_facts.py`(W50 Fable · Nemotron이 새 파일에 들어가 검사 통과 · 재확인은 개체 수 그대로 줄 네 개만 바뀜 · 기존 주석 보존 · 손으로 고친 제안 16가지가 걸리고 아무것도 안 씀 · 검사 실패 시 원상 복구 · dry-run 무쓰기 · known-facts 유효 · 만료 나눔 · 만료 사실 인용한 진단 실패 · 찾기 → 반영 → 다음 진단 끝까지).

### 9.4 DB는 나중에 · 다음 단계

- **DB에는 나중에** — 조회 사본(화면에서 빠르게 보기)과 제안 · 기각 이력(어떤 제안을 사람이 왜 뺐나)은 DB의 몫이다. 원본은 계속 git. DB 일 4 → 3 순서 뒤 — 역할(이 문서)이 먼저다
- **첫 실제 실행** — 진짜 `claude -p` 찾기가 W51(12/15) 운영 점검 뒤 처음 낸 제안을 반영해 본다. 인용을 원문에서 그대로 옮기는지 · 모델 카드를 못 찾아 `unresolved`가 많은지는 돌려 봐야 안다
- **3단계 자동 PR** — `record_fact`(A2 · 에이전트)가 위 2를 부른 뒤 ADR repo에 브랜치 · PR을 연다(merge는 사람). 지금은 사람이 diff를 보고 직접 브랜치를 판다
- **detect가 사실로 거르기** — detect가 초안을 올리기 전에 유효한 사실(Pro 구독 불가 · CUDA 전용)로 후보를 거른다. 이 PR 밖(detect는 건드리지 않았다)
- 알고 둔 한계: `claim`이 `quote`에 **뒷받침되는지**(의미)는 검사하지 않는다(§8과 같다 — 사람이 PR에서 본다). `about`이 같은 정규화 이름이어도 서로 다른 판이면(예: 5.2 ↔ 5.20) 사람이 가른다. 같은 `about`·출처의 `claim`이 달라졌는지는 알리기만 한다

## 10. 첫 실제 실행 — W50 재현 (2026-12-11, HYO-306 순서 3)

W50(12/08) 기각 4건을 `claude -p` 세션 4개로 재현했다 — 진단 2 · 찾기 2. 출력은 `~/.decision-radar/ops/2026-W50/`(첫 판은 `diagnose-run1` · `lookup-run1`에 남김). 두 진단 모두 39턴 · 약 2분, 찾기는 약 30초 · 열기 4~5번.

| 세션 | 결과 |
|---|---|
| 진단 1 (이미 아는 사실 없음) | 알파 · Yuanbao 2B는 기각 후보(맞는 이유). Fable · Nemotron은 지어내지 않고 `unsure` + 찾을 질문 |
| 찾기 1 | 사실 0건 — Fable 공식 도움말이 `support.claude.com`(허용 목록 밖)이라 거절 · Nemotron은 카드 원문(raw README)을 열고도 「MPS에서 도나」에 직접 답하는 문장이 없다며 `unresolved` |
| 보정 | 허용 도메인에 `support.claude.com` · `docs.claude.com` · 프롬프트에 「질문 그대로의 답이 없어도 원문이 말하는 관련 사실은 낸다」 · 진단 턴 상한 40 → 60 |
| 찾기 2 | 사실 2건(Fable: Pro는 종량제 크레딧으로만 · Nemotron: CUDA 없으면 RuntimeError) — `check_facts` 통과 → `record_facts`로 ADR repo에 로컬 반영(검사 통과) |
| 진단 2 (사실 2건 읽음) | **기각 4건 모두 기각 후보**, 맞는 이유 종류로 — Fable `not_on_subscription` · Nemotron `gpu_only`(둘 다 `known-facts.json` 인용) · 알파 `prerelease` · 2B `same_family_bigger` |

본 것:
- 검사(`check_proposals` · `check_facts`)가 멀쩡한 출력을 버린 오탐은 없었다. 반대로 `claim`이 `quote`보다 넓은 경우가 있었다(Nemotron claim의 「지원 하드웨어 · Linux」는 인용 밖) — 의미 검사를 안 하므로 사람이 ADR PR에서 본다
- 재현이라 생긴 착시: anthropic 초안(실제로는 채택, adr 0080)이 기각 후보 `wrong_fact`로 나왔다 — 증거의 manifest가 이미 2.18로 올린 **지금** 것이라서. 정기 실행(그 주의 manifest)에서는 생기지 않는다 (→ §11의 시점 재현은 그 시각의 git 상태로 증거를 만들어 이 착시를 없앴다 — as-of에서는 manifest가 `anthropic==1.9.0`이다)
- 사람이 아직 결정하지 않은 초안(amazon-ergo · yuanbao-0.6b)의 기각 후보는 맞는지 대 볼 수 없다
- MedGemma는 HF 게이트 모델(401)이라 카드를 못 읽는다 — `unresolved`가 맞다. 게이트 모델 대책은 아직 없다
- 루프가 한 바퀴 돌았다: 진단이 모르는 것을 질문으로 → 찾기가 원문 인용 사실로 → 사람 확인 → 다음 진단이 그 사실로 거른다. 남은 것은 ADR repo `radar-facts.yaml` PR(사람) · 3단계 자동 PR · detect가 사실로 거르기

## 11. 시점 재현 · 채점 — 지난주 사람 결정을 정답으로 연습 · 시험 (2026-12-11, HYO-306 순서 4)

### 11.1 왜
§10의 W50 재현은 두 가지가 틀렸다.
- **착시** — 증거를 **지금의** manifest · `radar-slots.yaml` · `radar-technologies.yaml`로 만들어 그 뒤 결정이 섞였다. 이미 채택한 anthropic 초안(adr 0080, 1.9.0 → 2.18.0)이 지금 manifest가 2.18이라 「초안이 낡았다」(`wrong_fact`)로 보였다
- **과적합** — 이유 종류(`TRIAGE_RULES`)와 찾기 프롬프트 예시가 W50 사건(알파 · Pro 구독 · CUDA · 같은 계열)에서 나왔다. 그 사건으로 만든 규칙을 그 사건으로 시험하면 통과가 증거가 못 된다(규율 3 · 5)

그래서 사람이 **지난주에 이미 정한 것**을 정답으로, 그 주 실행 **시작 시각의 상태**로 다시 분류해 보고 맞춘다.

### 11.2 방법 (`roles/ops/replay.py` · `roles/ops/score_replay.py` — 모델 없는 코드)
`python -m roles.ops.replay --week 2026-W48 [--tag t1] [--dry-run] [--no-lookup] [--max-sessions 2]` → `~/.decision-radar/ops/replay/<주>-<태그>/{diagnose,lookup}/` + `replay.json` + `sessions.jsonl`. 정기 실행 폴더 `ops/<주>/`와 그 `attempts.jsonl`은 건드리지 않는다.
- **그 주 실행** — 앱 실행 기록에서 `flow = detect` · `input = <주>` · 초안이 있는 실행. as-of = 그 실행의 `at`(시작 시각). 한 주에 실행이 여럿이면(W49: 12/01 · 12/07) 실행마다 따로 시점을 잡고 증거는 `manifest/run-<seq>/` · `evidence-d2/<repo>/run-<seq>-…`로 나눈다
- **증거는 as-of 시점의 git 상태** — `git rev-list -1 --before=<as-of> main` → `git show <커밋>:<경로>`. 임시 폴더에 꺼내 기존 증거 코드(`evidence.py`)를 그대로 돌리고(`ReplayEnv`), 끝나면 `evidence.json`의 `source`를 `git:<repo>@<커밋>:<경로>`로 바꿔 둔다
  - 이 레포: manifest 여섯 개 · CLAUDE.md(「알려진 병목」은 기존대로 뺀다)
  - ADR repo: `radar-slots.yaml` · `radar-technologies.yaml` · `radar-facts.yaml`(그때 없으면 known-facts 없음) · `radar-targets.json`(그때의 감시 대상 목록)
  - 감시 대상(D2): 그 시점의 manifest · 스택 절 · LICENSE만(기존 좁은 D2 규칙 그대로)
  - 주 단위 자료(코퍼스 `items.jsonl` · 초안 표 · 실행 요약)는 그 주 것 그대로
- **초안 본문** — `cli-runs`의 그 실행 detect-draft structured_output이 있으면 그것(`draft.json`, 12/07부터만 있다). 없으면 as-of 직후 ADR repo에 처음 커밋된 그 ADR 파일(`draft.md`, `adr-first-commit`). **기각된 초안은 PR 브랜치가 지워져 로컬 git에 커밋이 없다** — 이 경우는 GitHub PR이 추가한 ADR 파일을 `gh api repos/…/pulls/<n>/files`로 읽는다(`github-pr`, `--no-gh`로 끈다). 어느 쪽인지 `evidence.json`의 `items.<항목>.draft_source`에 적는다
- **항목 yaml** — ADR repo `.radar/items/`는 사람이 닫은 뒤에야 커밋돼 as-of 판이 git에 없다. 작업 트리의 것에서 사람 결정 칸(`lifecycle` · `export` · `updated` · history의 `by: human`)과 `fingerprint` · `stack`을 뺀 사본을 쓴다
- **초안 분류만** — 사슬 · 출처 · 앱 실행 깃발은 만들지 않는다(지난주 사슬 요약이 없다). `facts.json`에 `replay`를 적고 `fault` · `gap` 깃발이 없어 진단 검사(`check_proposals`)가 그 때문에 실패하지 않는다. 정책 `ops-diagnose.yaml`은 그대로
- **세션** — 진단 하나 + (질문이 있으면) 찾기 하나. `--max-sessions`(기본 2)로 **이 재현 폴더에서만** 센다 — 정기 실행의 상한과 따로다. `--dry-run`은 모델 · 웹 · 출력 없이 증거를 임시 폴더에 만들어 요약만 보인다
- **누출 검사** — `roles/ops/test_replay.py`가 임시 git repo(앞 · 뒤 커밋에 서로 다른 표지 글)로 확인한다: 앞 커밋의 표지는 증거에 **있고** 뒤 커밋의 표지(manifest · 자리 데이터 · LICENSE · 고쳐진 ADR 초안 · 나중에 생긴 `radar-facts.yaml` · 나중에 늘어난 감시 대상)는 **없다**. 시점을 뒤로 밀면 뒤 표지가 들어오고 시점을 무시하게 바꾸면(변이) 시험이 실패한다

### 11.3 채점 (`python -m roles.ops.score_replay --week 2026-W48 [--tag t1] [--exclude id,id]` · `--weeks 2026-W47,2026-W48`)
정답은 **지금 ADR repo 항목 상태**다(`.radar/items/<항목>.yaml`).

| 정답 | 조건 |
|---|---|
| 기각 | `lifecycle: CLOSED` + history에 `to: CLOSED` · `reason: reject` · `by: human` |
| 남김 | `lifecycle: DONE` 또는 연결 ADR `status: adopted` (사람 기각이 먼저다) |
| 정답 없음(채점 제외) | `USER_REVIEW`(아직 안 정했다) · 사람이 닫지 않은 닫힘 |

지표 이름은 **고정**이다(사전 등록에 쓴다 — 바꾸지 않는다). `score.json` · `score.md`를 그 재현 폴더에 쓴다(여러 주는 `replay/_combined/`).

| 이름 | 뜻 |
|---|---|
| `human_reject_n` · `human_reject_reject_candidate` · `human_reject_unsure` · `human_reject_keep` | 사람 기각 n과 그중 에이전트가 후보로 **잡은** · 불확실 · **놓친**(keep) 수 |
| `human_keep_n` · `human_keep_reject_candidate` · `human_keep_unsure` · `human_keep_keep` | 사람 남김 n과 그중 **잘못 잡은**(후보) · 불확실 · 남김 수 |
| `reason_kind_counts` · `reason_kind_counts_reject_candidate` · `other_n` | 이유 종류(rule) 분포 — 채점한 전부 · 기각 후보만. `other`가 많으면 종류 목록을 고칠 근거다(결과를 본 뒤 정한다) |
| `excluded_no_truth_n` · `excluded_manual_n` · `missing_triage_n` | 정답 없음으로 뺀 수 · `--exclude`로 뺀 수 · 분류가 없는 수 |
| `items[]` | 항목별 표 — 사람 결정 · 에이전트 분류 · 이유 종류 · 근거 인용 파일 · 사람이 적은 이유(history의 `note` 따위가 있을 때만, 지금 ADR repo에는 `reason: reject`뿐이라 빈 칸) |

남김 중 연결 ADR의 status가 `adopted`가 아닌 것(예: 병합은 했지만 ADR은 `rejected` · `hold`)은 규칙대로 「남김」으로 세고 표에 status를 괄호로 보인다.

### 11.4 연습 · 시험 나눔
| 주 | 쓰임 | 사람 결정 | 비고 |
|---|---|---|---|
| W47(detect 11/16) · W48(11/24) | **연습** — 프롬프트 · 규칙을 이 주로 맞춘다 | W47 기각 6 · 남김 9 · W48 기각 14 · 남김 5 · 미결 1(채점 제외) | 초안 본문은 ADR 첫 판 · 기각분은 PR 파일 |
| W49(12/01 · 12/07 실행) · W51(12/15 정기) | **시험** — 얼린 뒤 한 번 | 사람이 앞으로 결정한다 | W49는 이 문서를 쓰는 지금 아직 결정 중이다 |
| W50(12/08) | 이미 봤다 — §10에서 기각 4건으로 규칙을 만들었다 | 기각 4 · 남김 1 · 미결 7 | **채점에 쓰지 않는다**(미결 7건은 사용자가 에이전트 분류를 본 뒤라 나중에 정해도 독립이 아니다). dry-run은 아래 착시 확인용 |

12/14에 얼린다(프롬프트 · 이유 종류 · 정책 · 검사 · 지표). **변경 (2026-12-12, 사용자)** — 12/12로 당겨 §11.6에 등록했다. 그 사이 얼리는 파일은 바뀌지 않았다. 연습 주 결과로 이유 종류 · 프롬프트를 고치는 것은 얼리기 전까지 허용이고 그 변경은 이 문서에 날짜와 이유를 남긴다(규율 7).

### 11.5 한계
- **찾기 세션의 웹은 지금 웹이다** — 그때의 웹이 아니다(그때 없던 문서가 보일 수 있다)
- W47 · W48 초안 본문은 초안 작성 호출 원본이 아니라 ADR 첫 판(또는 PR 파일)이다 — 호출이 받은 `seen.txt` · 후보 묶음이 없다. 기각분은 GitHub의 PR 머리 판이라 사람이 닫기 전에 고쳐졌다면 그것이 보인다(기각은 PR을 닫을 뿐이라 드물다)
- 항목 yaml은 작업 트리의 것이라 detect가 쓴 칸(`scope` · `tech_proposal` · `sources`)이 나중에 고쳐졌어도 그 판이 보인다
- git 커밋 시각 기준이다. 감시 대상 미러는 수집 직전에 당겨 와, 미러에 들어온 시각이 아니라 원래 커밋 시각으로 가른다
- 사람이 기각한 **이유 글**은 지금 ADR repo에 남아 있지 않다(`reason: reject`뿐) — 에이전트의 이유 종류가 사람 이유와 같은지는 채점기가 못 가른다. 「기각을 잡았나」만 센다
- 표본이 작고 케이스가 독립이 아니다 — 같은 주 초안은 같은 관문을 통과한 것이다. k=1 스모크이고 비율로 말하지 않는다(규율 5)

### 11.6 사전 등록 (2026-12-12 — 얼리기 12/14 예정을 사용자가 12/12로 당겼다)
**이 커밋이 등록이다(규율 7).** 이 뒤로는 아래를 바꾸지 않는다. 바꾸려면 원문을 지우지 않고 「변경 (날짜, 이유)」로 남긴다. 연습 주(W47 · W48)로 프롬프트 · 이유 종류를 고치는 일은 이 커밋으로 끝난다.

**1. 얼리는 것** — main bf0ab95 기준. 파일 sha256 앞 12자(12/11 a3eb773 값과 같다 — 그 뒤로 이 파일들은 바뀌지 않았다)

| 파일 | sha256(앞 12) |
|---|---|
| `roles/ops-diagnose.prompt.md` | d53518b7c506 |
| `roles/ops-diagnose.schema.json` | 0ae9e8338df1 |
| `roles/ops-diagnose.yaml` | c5bab6ac777a |
| `roles/ops-lookup.prompt.md` | 032e027669d6 |
| `roles/ops-lookup.yaml` | 9ee529340b9d |
| `roles/ops/actions.py` (이유 종류 13개 · 코드 규칙 prerelease · 알림 paid_api) | 18e2efb53de2 |
| `roles/ops/check_proposals.py` | 2fc4904624c3 |
| `roles/ops/check_facts.py` | 7c9c964607dd |
| `roles/ops/diagnose.py` (apply_code_rules) | e7b57ada5f31 |
| `roles/ops/evidence.py` | bacf6fb6b0ed |

- 모델: `claude-sonnet-5-5` effort medium(정책 파일 그대로) · 지표 이름: §11.3 + `check_failed_n` · `excluded_manual`
- 이유 종류는 §11.8의 13개로 고정한다
- **사실 저장소**: ADR repo `radar-facts.yaml`은 지금 로컬 작업 트리에만 있고 ADR repo에 커밋되지 않았다(sha256 앞 12자 4714b48b79a2). 재현(replay)은 as-of 시점의 git 상태만 읽으므로 W49 재현에는 사실이 없다(known-facts 없음). W51 정기 실행(재현 아님)은 작업 트리의 파일을 읽는다 — 사용자가 이것을 ADR repo에 넣는 것은 막지 않고, 넣으면 W51 결과 보고에 적는다. ADR repo의 미커밋 `docs/adr/0068-harness2.md`는 시험 입력이 아니다

**2. 시험 주와 절차**

| 주 | 정답 | 절차 |
|---|---|---|
| **W49**(12/01 · 12/07 실행) | 사용자가 12/11 앱에서 결정을 끝냈다 — 에이전트 W49 분류를 보기 **전**(단 코드 규칙 확인 중 openai-agents의 사람 결정(기각)을 봤다 — 모델 판단이 아니라 고정 규칙의 확인이다) | 이 등록이 main에 들어간 뒤 `python -m roles.ops.replay --week 2026-W49 --tag test` **한 번**(진단 + 찾기, 최대 2세션) → `score_replay`로 채점 |
| **W51**(12/15 detect) | 사용자가 Inbox에서 결정한다 — **에이전트 W51 분류를 보기 전에** 다 정한다 | 결정이 끝난 뒤 같은 명령으로 한 번 → 채점. 결정 전에 돌렸으면 출력을 열지 않는다 |

- 한 주에 **한 번**만 돌린다. 재실행 금지 — 검사 실패로 출력이 없으면 그것이 결과다
- 사람이 결정한 뒤 사유는 대화로 받아 `~/.decision-radar/ops/replay/labels-<주>.json`에 남긴다(채점과 따로)

**3. 채점에서 빼는 것 — 결과를 보기 전에 정한다**
- **W49**: OpenAI 3건 — `2026-12-07-detect-openai`(ADR 0070) · `2026-12-07-detect-openai-healthcare`(0071) · `2026-12-07-detect-openai-evals`(0072). 사람 사유는 「OpenAI 거의 다 걷어 냄」인데 as-of(12/07) 증거(manifest `openai==3.22.1` · CLAUDE.md 스택 절)는 openai를 우리 스택이라고 말했다. 증거와 반대인 정답이라 뺀다(규율 2). 스택에서 뺀 것은 그 뒤다(HYO-312, 12/11). 로컬 파일 `~/.decision-radar/ops/replay/exclude-2026-W49.yaml`(레포에 넣지 않는다 — 내용은 위 문장이 전부다)을 `--exclude-file`로 쓴다
- **W49에서 빼지 않는 것**: 선입견 사유 2건(`lfm2-5-colbert-350m` · `embeddingnandi-150m`), 결제 · 구독 사유(`pplx-decider-*` 2건 — 코드가 `paid_api` → 판단 불가로 둔다). 그대로 세고 항목별로 보인다
- **W51**: 결정 뒤 받은 사유 중 (가) 그 시점 증거로 볼 수 없는 미래 정보 (나) 사람이 「지금은 결정이 바뀜」이라고 한 것만 뺀다. 그 밖은 다 센다
- 숫자 둘을 다 보인다: **전체**(뺀 것 없이)와 **제외 후**. 판정은 제외 후로 한다

**4. 기대와 판정 — 비율로 말하지 않는다(k=1 · 작은 표본, 규율 5)**
연습 결과(제외 후): W47 기각 4 중 맞힘 1 · 놓침 1 / 남김 9 중 잘못 잡음 1. W48 기각 8 중 맞힘 6 · 놓침 2(GPT-6.2 · Nemotron) / 남김 6 중 잘못 잡음 1(#527 · #528 반영 계산).

| 항목 | 기준 (W49 · W51 각각) |
|---|---|
| A. 잘못 잡음(`human_keep_reject_candidate`) | **주당 2건 이하**. 넘으면 3단계(A2 실행)로 가지 않는다 — 사람이 남길 것을 기각하라고 권하는 것이 가장 나쁜 실수다 |
| B. 맞힘 vs 놓침 — **「못 씀」 기각만** | `human_reject_reject_candidate`와 `human_reject_keep`를 아래 「못 씀」 항목으로 다시 세어 맞힘 ≥ 놓침 |
| C. 출력이 사람에게 감 | 진단이 검사를 통과한다(항목 단위로 내린 것은 괜찮다). 전체 실패면 그 주는 「실패」 |
| D. 기타(`other_n` · `check_failed_n`) | 기록만 — 판정에 안 쓴다 |

**B의 「못 씀」 · 「관심」 나눔 (사용자, 2026-12-11 — 「요즘 관심 있으면 승인, 아니면 기각」)**: 승인 · 기각의 상당 부분은 그때의 관심이고, 관심은 주마다 바뀌며 증거에 없다. 그래서 사람 기각을 결정 뒤 사유로 둘로 나눈다.
- **못 씀** — 증거로 가를 수 있는 이유: 실행 환경(CUDA 전용 · NPU · llama.cpp 미지원) · 프리릴리스 · 자리와 종류 · 언어 불일치 · 쓸 곳 불명 · 안 쓰는 것의 알림 · 이미 있음(겹침) · 사실 오류. B는 이것만 센다
- **관심** — 관심 없음 · 지금은 안 함 · 결제할 마음 없음 · 선입견 · 기억 안 남. B에서 빼고 항목별로 보이기만 한다
- 사유는 사람이 결정한 뒤 대화로 「관심 / 못 씀」을 받는다. 애매하면 「관심」으로 둔다(에이전트에게 불리하지 않은 쪽)
- **W49 분류(확정)**: 못 씀 = `mxbai-rerank-large-v2`(규모 — 리랭커치고 큼. 「GGUF 제공자가 덜 미덥다」가 섞였지만 크기는 증거로 가를 수 있다) · `openai-agents`(ADR 0057, 알파 — 프리릴리스). 관심 = `hs-decide-1-flash` · `pplx-decider-flash-v1-3` · `pplx-decider-v1-3`(설치 · 구독 안 함 — 지금은 안 함) · `lfm2-5-colbert-350m` · `embeddingnandi-150m`(선입견) · 12/11 전에 기각한 `embeddinggemma-2`(0075) · `embeddinggemma` · `embeddingnandi` · `lfm2-5-colbert`(사유를 받지 않아 사용자가 12/12에 「전부 관심」으로 정했다). OpenAI 3건은 §3대로 뺀다. 그러면 W49 제외 후 기각 11건 중 못 씀 2 · 관심 9다
- A(잘못 잡음)는 나누지 않는다 — 관심 있어 남길 것을 막는 것이 가장 나쁜 실수라 사람 남김 전부로 센다

**판정 뒤 길**
- 둘 다 A · C를 지키면 → HYO-306 3단계 실행(A2 — `record_fact` PR 자동)으로 간다
- A를 어기면 → 3단계로 가지 않고, 어긴 항목의 이유를 보고 새 연습 주를 정한다(그 시험 주는 다시 연습으로 쓰지 않는다)
- B만 어기면 → 3단계는 간다(놓침은 사람이 Inbox에서 그냥 기각하면 되는 실수). 놓친 이유를 기록한다

**5. 한계 (§11.5에 더해)**
- W49 정답은 사용자가 에이전트 분류를 보기 전에 정했지만, 12/11 대화에서 W48 사유를 이야기하며 이유 종류를 같이 만들었다. W49 사유는 그 뒤 근거로 쓰지 않았다(§11.8). 대화 자체가 사용자의 판단에 준 영향은 못 지운다
- 못 씀 항목이 W49에서 2건뿐이라 B는 매우 거칠다 — 맞힘 ≥ 놓침이 성립해도 증거가 되지 못하고, 어겨도 3단계를 막지 않는다(위)
- 찾기 세션의 웹은 실행하는 날의 웹이다(§11.5)
- 얼리기를 12/14에서 12/12로 당긴 것은 사용자 결정이며 그 사이 코드 변경은 없다(위 해시가 12/11과 같다)

**결과 — W49 시험 (2026-12-12)**
- **첫 실행(tag `test`, 등록 그대로)**: 진단 세션이 `턴 64 > 상한 60`으로 `run_failed`. 출력이 없어 채점할 것이 없고 판정 C는 「실패」다. 찾기는 돌지 않았다. 시간 231초 · 약 $1이라 시간 · 비용이 아니라 턴 상한 문제였다(W50 초안 12건 39턴 · W49 초안 28건)

**변경 (2026-12-12, 사용자 — 「고칠 걸 고치고 진행」)** — `roles/ops-diagnose.yaml`의 `max_turns` 60 → 120. 프롬프트 · 이유 종류 · 검사 · 지표는 바뀌지 않았다. 바뀐 파일의 새 sha256 앞 12자: `ops-diagnose.yaml` be6023dab921. 시험 가짜 CLI(`fake_diag_cli.py`)의 턴 초과 모드 값은 99 → 999(새 상한을 넘기 위한 것). 이 변경은 첫 실행 결과를 본 뒤의 것이다.

**다시 돌림(tag `fix1`) — 같은 얼린 코드, 상한만 다름. 이것은 시험이 아니라 고침 확인이다**(W49의 시험 실행은 위 첫 실행이다). 진단 33턴 · 157초 · 약 $0.87로 통과, 찾기도 통과(질문 4건 → 사실 2 · 못 찾음 2). 제외 후 채점:

| 사람 결정 | n | reject_candidate | unsure | keep |
|---|---|---|---|---|
| 기각 | 11 | 8 (잡음) | 1 | 2 (놓침) |
| 남김 | 14 | 5 (잘못 잡음) | 3 | 6 |

- 같은 코드인데 턴이 64(첫 실행) → 33(다시)이다 — 턴 수는 실행마다 크게 다르다
- **A. 잘못 잡음 5건 — 기준(주당 2건 이하) 위반.** 항목: `xerj`(slot_mismatch) · `embeddingnandi-450m`(slot_mismatch) · `graphify`(duplicate) · `issue-rag`(unclear_use) · `research-sources`(unclear_use). 연습 주는 W47 1건 · W48 1건이었다
- B(「못 씀」 2건): `openai-agents` 잡음(prerelease) · `mxbai-rerank-large-v2` unsure → 맞힘 1 ≥ 놓침 0
- C: 통과(항목 오류 없음) · D: `other_n` 0 · `check_failed_n` 0
- **판정(등록 §4 「판정 뒤 길」): A 위반 → 3단계(A2 실행)로 가지 않는다.** 어긴 항목의 이유를 보고 새 연습 주를 정한다. W49는 시험 주로 썼으므로 다시 연습으로 쓰지 않는다(위 「판정 뒤 길」). 상한만 바꾼 재실행이라 이 A 결과는 W49 첫 실행이 통과했더라도 나왔을 가능성이 높다고 본다(다만 모델 출력은 실행마다 다르다)

**변경 (2026-12-12, 사용자 — 「잘못 잡은 5건 이유 종류 고쳐」)** — A 위반의 원인을 에이전트가 낸 이유에서 찾아 `roles/ops-diagnose.prompt.md`를 고쳤다(새 sha256 앞 12자 `391d42b3810e`). 스키마 · 이유 종류 목록 · 검사 · 지표는 그대로다. 이 변경은 W49 결과를 본 뒤의 것이다. 프롬프트에 케이스 이름은 넣지 않았다.
- `unclear_use` — 초안이 레포 · 자리 · 구성 요소 **이름을 하나도** 대지 못할 때만. 예전 문구(「검토」 「참고」뿐이면)는 구성 요소를 댄 초안(arena · eval · collector)까지 걸었다 (잘못 잡음 2건의 원인)
- `duplicate` — **채택한** 결정과 같거나 같은 실행의 다른 초안과 겹칠 때만. 보류 · 기각한 결정을 다시 볼 소식은 겹침이 아니다 (1건)
- `slot_mismatch` — 어긋난다고 **단정한 문장**을 인용할 수 있을 때만. 추측(「~일 수 있다」)이나 태그 · 종류 표시가 없을 뿐이면 `unsure` + `lookups` (2건)

**고침 확인(tag `fix2`, 연습 주 W47 · W48 + W49 — 모두 이미 본 주라 증거가 아니라 회귀 확인이다)** — 제외 후 채점. 잘못 잡음: W47 1 · W48 0 · **W49 0**(고치기 전 W49 5건이 모두 keep · unsure로). 대신 잡는 것도 줄었다 — 기각 후보로 잡은 사람 기각: W48 3/8(고치기 전 연습 결과 6/8) · W49 3/11(8/11). W49에서 남은 후보 3건은 코드 규칙(프리릴리스 1) · `gpu_only` 2건뿐이다. 기각 쪽 놓침은 W48 2 · W49 4로 늘었다(그중 W49 `mxbai-rerank-large-v2`는 unsure에서 keep으로 바뀜 — 모델 출력이 실행마다 다르다). **판단 불가로 간 것이 늘었다**(W49 unsure 4 · 남김 쪽 3). 등록 §4의 A는 최악의 실수를 막는 쪽이라 이 방향을 택했고, 놓침은 사람이 Inbox에서 기각하면 되는 실수로 둔다. W48 비교의 「고치기 전」은 12/11 연습 계산(#527 · #528 반영)이라 그 뒤 다른 변경(paid_api 판단 불가 등)이 섞여 있다

### 11.7 항목 단위 검사 · 채점에서 미래 정보 제외 (2026-12-11, #518)
**왜 바꿨나** — 12/11 연습 재현에서 흠 하나가 출력 전체를 버렸다. W48 진단은 20건 triage 중 `triage[17].reasons[1]`의 인용이 `"en",`(6글자 미만) 하나라서 19건이 같이 사라졌고, W47 찾기는 `facts[0]`(Fable)의 인용을 모델이 바꿔 써 저장 원문에 없다는 이유로 사실 전부가 0건이 됐다. 사람에게 아무것도 안 가면 연습이 안 된다. 인용 대조 자체는 그대로 둔다 — **무엇을 버리는지**의 단위만 바꾼다.

**두 종류로 나눈다** (`roles/ops/items.py` · `check_proposals.check_items` · `check_facts.check_items`)
| 종류 | 처리 | 무엇이 여기 드나 |
|---|---|---|
| 항목 오류 | 그 항목만 내리고 나머지는 통과 | 한 초안(triage)의 근거 인용 대조 실패(너무 짧다 · 그 파일에 없다 · 파일이 증거 목록에 없다 · 만료된 사실에서만 맞는다) · 한 행동 제안(`diagnoses[].proposed[]`)의 target 불일치 · 단정 어휘 · 증거에 없는 숫자 · 한 사실의 허용 밖 주소 · web-log에 없는 주소 · 인용이 저장 원문에 없다 · 인용이 짧다 · 유효 기간 모양 · 범위 밖 · claim 길이 · 빈 subject · claim |
| 구조 · 안전 오류 | 예전처럼 **출력 전체** 실패 | JSON 형식 · 필수 최상위 칸 · 칸 모양 · 알 수 없는 suggestion · rule · kind · `check_failed`를 모델이 냄 · 개수 상한 · 증거에 없는 초안 id · 깃발 누락 · 진단의 인용(깃발마다 진단이 필수라 하나를 빼면 깃발 누락이 된다) · 가설 단정 · lookups 검사 전부(D2에만 있는 낱말 포함) · 초안 분류의 일관성(keep인데 rule 있음 · 근거 없는 reject_candidate) · lookup 누락 · 겹침 · 없는 lookup_id · D2 칸 · 판단이 애매한 것 |
항목 오류와 구조 오류가 같이 있으면 전체 실패다.

**내리는 모양** — 초안은 `suggestion: unsure` · `rule: check_failed`(코드만 붙인다 — `actions.CHECK_FAILED` · 모델이 내면 구조 오류, 스키마 열거 `TRIAGE_RULES`에도 없다) · `reasons: []` · `original_suggestion` · `check_errors: [오류 문장]`. 행동 제안은 `proposed`에서 빼고 사실은 `facts`에서 빼 `unresolved`로 옮긴다(질문마다 정확히 한 곳 원칙). `result.json`에 `item_errors: {downgraded, dropped, n}`을 남기고 머리 출력에 「항목 오류 N건 — 그 항목만 내림」을 적는다. 내린 뒤 출력은 엄격 검사(`check(post=True)`)를 한 번 더 통과해야 사람에게 간다. 모델이 낸 원출력은 `run/proposals.json.raw` · `run/found.json.raw`로 남는다. D2 파일을 인용한 항목의 오류 문장에는 인용 글자를 싣지 않는다(오류 문장이 proposals.json · .md에 들어가므로).

**채점** — `rule: check_failed`는 unsure로 센다(지표 `check_failed_n` 추가, 기존 지표 이름은 그대로). `--exclude-file <yaml>` = `{exclude: [{item: <id>, why: <사유>}]}` — **그 시점 증거로 볼 수 없던 결정**을 사유와 함께 뺀다. `score.json`의 `excluded_manual`과 `score.md`의 「제외」 표에 사유가 남고 `excluded_manual_n`에 `--exclude id,id`와 함께 센다. W47용 로컬 파일 `~/.decision-radar/ops/replay/exclude-2026-W47.yaml`(레포에 넣지 않는다): k6 · langfuse — 11/20에 감시 대상에서 fineprint · finance_verifier를 뺐다(HYO-203).

**회귀** — 실제 원출력(W48 진단 · W47 찾기, 없으면 건너뜀)이 이제 통과한다: W48은 zerank-2-reranker 한 건만 unsure · check_failed로 내려가고 나머지 19건은 원래 분류 그대로, W47은 흠 있는 Fable 사실만 빠지고 Langfuse 사실은 검사대로 남는다. 고치기 전 코드에서 이 테스트들이 실패하는 것도 확인했다.

### 11.8 이유 종류 추가 · 프리릴리스는 코드가 · 쓸 곳 기준 (2026-12-11, 연습 주 근거)
**근거는 연습 주(W47 · W48)뿐이다** — W48 기각 14건의 사람 사유를 12/11 대화로 받았다(`~/.decision-radar/ops/replay/labels-2026-W48.json`, 3주 뒤 기억). W49 · W50 사유는 쓰지 않았다(시험 주). 프롬프트에 W48 사건 이름을 예시로 넣지 않는다(`test_replay`가 막는다).

- **이유 종류 5개 추가** (`actions.TRIAGE_RULES` · 스키마 열거) — W48 판단 20건 중 8건이 `other`였다. `paid_api`(구독 밖 종량제 API — 사람 사유 「OpenAI 비싼 모델」) · `runtime_fit`(그 자리 실행 환경에서 도는지 — 「온디바이스면 llama.cpp · NPU 추론 가능 여부」) · `slot_mismatch`(자리 조건과 종류 · 언어 — 에이전트가 이미 맞힌 3건의 이유) · `unclear_use`(어느 레포 · 자리에 쓰는지 못 댐 — 「어디에 적용할지 모르겠음」 「어느 프로젝트에서 뭘 하는지 모르겠음」) · `not_used`(우리가 안 쓰는 것의 변경 · 은퇴 알림).
- **프리릴리스는 코드가 정한다** (규율 1) — 증거 묶음이 소식마다 관문 · detect와 같은 `pipeline.importance.policy.is_prerelease_item`을 불러 `items.<id>.code_rule`에 적고, 통과한 출력을 `diagnose.apply_code_rules`가 덮어쓴다(`set_by: code`, 모델 답은 `model_suggestion` · `model_rule`). 근거 인용은 증거 파일에 실제로 있는 글자(`"prerelease": true` 또는 태그 줄). 재현 dry-run으로 본 범위: W47 · W49 openai-agents 알파 · W50 electron-builder 알파 — 셋 다 사람이 기각했다. llama.cpp 빌드는 붙지 않는다.
- **llama.cpp 빌드는 프리릴리스가 아니다** — W48 llama.cpp b12591의 사람 사유가 「프리릴리스면 기각」이었는데, 확인해 보니 llama.cpp는 거의 모든 빌드에 GitHub prerelease 표시를 단다(W46~W50 650개). 사람은 표시 달린 b12340 · b12859를 채택했다. HYO-298(12/08)도 표시만 보고 빼서 W51부터 llama.cpp 소식이 전부 사라질 뻔했다 — #521에서 빌드 번호 태그는 표시를 안 보게 고쳤다. b12591의 진짜 이유는 모르는 것으로 채점에서 뺀다.
- **쓸 곳 기준** (프롬프트) — 초안이 구체적 레포 · 자리 · 구성 요소를 못 대면 `unclear_use` 기각 후보, 자리 조건이 요구하는 것(구독 · 실행 환경)을 소식 · 초안이 말하지 않으면 짐작하지 말고 `unsure` + `lookups`.
- 12/14 얼리기 뒤에는 이유 목록을 다시 고정한다(사전 등록).
- **변경 (같은 날, 사용자)** — `paid_api`는 기각 이유가 아니라 **비용 알림**이다. W48 Gemini 4 Neon은 결제해서 써 볼 생각으로 남겼고, 기각도 「지금은 안 함」에 가깝다(사용자). 모델이 이 이유로 기각 후보 · 판단 불가를 내면 `apply_code_rules`가 keep으로 올려 두고 알림 문구 · 비용 근거 인용을 보인다(`actions.NOTICE_RULES`). 프리릴리스는 양방향 — 코드 판정이 아닌 항목에 모델이 `prerelease`를 고르면 unsure로 내린다(W48 llama.cpp b12591, #526).
- **변경 (같은 날, 사용자 — 다시)** — `paid_api`는 keep이 아니라 **판단 불가(unsure) + 「결제 판단 필요」**. GPT-6.2(기각)도 잡히긴 해야 하고 Gemini 4 Neon(남김)은 결제해서 써 보고 싶었다 — 가른 것은 「지금 결제할 마음」이라 증거에 없다. 기각을 권하지도 넘기지도 않고 사람이 정할 것으로 보인다. 다음 판(GPT-6.3 등)은 다른 소식이라 기각과 상관없이 올라온다.

## 12. 3단계 첫 조각 — 사실 PR 코드 실행기 (A2, 2026-12-11)

`python -m roles.ops.open_fact_pr --week 2026-W50 --adr <ADR 작업 사본>`은 찾기의 `fact-proposals.json`을 임시 clone에서 반영하고 diff · 브랜치 · PR 제목 · 본문을 출력한다. 기본은 dry-run이다. `--open`을 명시해야 브랜치를 push하고 PR을 연다. **첫 실제 ADR PR은 사용자 지시 뒤에 사용자가 연다.** 이번 구현과 검증에서는 임시 bare remote · 가짜 gh만 썼다.

`record_fact`에는 판단이 없으므로 모델 세션 대신 코드(`roles/ops/open_fact_pr.py`)가 실행한다(규율 1). `roles/policy.py`의 「LLM 역할은 A2를 가질 수 없다」는 그대로다. §5와 기존 실행기 설명의 「validate를 넓힌다」는 `rerun_step`처럼 모델 세션에 쓰기 도구를 줄 때의 이야기이며 이번 범위가 아니다. 단계별로 새 정책 판을 올리는 원칙에 따라 `roles/ops-act.yaml` · `roles/act_policy.py`를 따로 둔다.

정책 검사는 모르는 칸 · 행동 · 검사, 행동 표(`ACTIONS`)와 다른 위험도, 사람이 맡은 행동, A3, 위험한 경로 · 브랜치, 양의 정수가 아닌 한도를 거부한다. 정책의 행동 목록과 실행기의 `IMPLEMENTED_ACTIONS`는 정확히 같아야 한다. 현재 구현은 `record_fact` 하나다. 검사는 `recheck` · `facts_validate`이며 기존 `record_facts` CLI가 원문 재검사 · 줄 단위 반영 · 실패 복구 · 사실 파일 검사를 수행한다.

`--adr`는 필수이며 origin URL을 읽는 데만 쓴다. 사용자 작업 사본의 HEAD · index · 파일을 바꾸지 않는다. origin을 임시 폴더에 clone한 뒤 `origin/main` 위에서 작업하고, 파일이 없으면 새로 만든다. 허용 변경은 `radar-facts.yaml` 하나이며 앱의 `export.py` 허용 목록은 넓히지 않는다(`GhPr`만 재사용). D2 제안은 제외하고 건수를 알린다. 사실 칸 · 찾기 질문과 승인 안내만 PR 본문에 싣고 진단 · 증거 묶음은 싣지 않는다. claim이 quote의 의미에 뒷받침되는지는 코드가 검사하지 않으므로 사람이 PR에서 본다. **merge가 승인이다.**

기본 한도는 주당 실제 연 PR 1개 · PR당 사실 5개다. 사실 수 초과는 자르지 않고 거부한다. 같은 주 브랜치 또는 열린 PR이 있으면 중단하고, 바뀐 것이 없으면 PR을 열지 않는다. 커밋 하나와 force 없는 브랜치 push만 하며 실제 PR 결과를 `~/.decision-radar/ops/<주>/act/result.json` · `attempts.jsonl`에 남긴다. 커밋은 사용자의 git 설정 신원을 쓴다 — 없으면 커밋 전에 거부한다. 종료 코드 0은 반영 · dry-run · 할 일 없음, 1은 입력 · 검사 · 허용 경로 실패 · 커밋 신원 없음, 2는 이미 있음 · 한도에 따른 실행 거부, 3은 push 뒤 PR 생성 실패(브랜치는 origin에 남고 attempts.jsonl에 pr_create_failed로 기록, 한도는 쓰지 않는다)다. push 뒤 PR 생성이 실패하면 브랜치를 남기고 오류와 수동 PR 생성 명령을 알린다. 자동 재시도 · 삭제는 하지 않는다.

`rerun_step` · `open_issue` · `fix_pr` · `slots_pr`, 주간 사슬 연결, merge · 브랜치 삭제 · PR 닫기는 구현하지 않았다. 여기서 자동화는 찾기 결과부터 PR까지 명령 하나로 실행한다는 뜻이다. 회귀 `roles/ops/test_open_fact_pr.py`는 bare remote와 가짜 gh로 작업 사본 불변 · 새 파일 · 갱신 · 중복 · 한도 · 재검사 · D2 · 허용 경로를 확인하고 `--mutations`로 가드를 끈 결함의 검출을 확인한다.
