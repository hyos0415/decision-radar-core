# 앱 DB — 로컬 Postgres (B: 팀 재현)

2026-12-09. 출발점은 Linear HYO-301(팀에서 쓸 때 필요한 것 — 견적 메모)의 댓글 두 개다(DB 견적 · 「Postgres 수명 = 앱 수명」). 이 문서는 그 규칙을 코드 옆에 둔다. 첫 구현은 HYO-309(DB 1: 로컬 Postgres — 앱이 켜고 끄기 · 마이그레이션 · 접속 계층)다.

## 1. 무엇을 어디에

| 어디 | 무엇 | 왜 |
|---|---|---|
| git | ADR · 역할 정책 · 감시 목록 · 사실 프로필 — **원본** | 사람이 PR로 검토한다. 권한 변경이 가장 검토가 필요한 변경이다 |
| git(radar-snapshots) · 파일 | 화 16:00 사슬의 결과 — **원본** | 사슬은 DB에 쓰지 않는다 |
| DB | 앱 상태(실행 기록 · 이벤트 · 작업 잠금) · Inbox 상태 · 주간 기록의 색인 · 정책 적용본 | 잠금 · 트랜잭션 · 추가만 하는 이벤트 · 여러 주 질의 · 역할별 행 보안(RLS) |
| 로컬 디스크 | 원문 파일(코퍼스) | DB에는 경로 + sha256 + 등급만 |

색인과 적용본은 git에서 다시 만들 수 있는 사본이다. DB를 지워도 원본은 남는다.

## 2. 수명 — DB에 쓰는 것은 앱 하나

- 화 16:00 사슬은 git · 파일에만 쓴다. 앱이 켜질 때 지난 결과를 읽어 색인을 맞춘다(일 4)
- 앱의 정기 detect · revisit은 원래 앱이 열려 있을 때만 돈다
- 그래서 **Postgres 수명 = 앱 수명**이다. 백엔드(`desktop/backend/server.py`)가 시작할 때 켜고, Electron이 SIGTERM으로 끄면 끈다. 쓰는 쪽이 하나라 「누가 아직 쓰나」를 세지 않는다
- 앱이 죽어 서버가 남으면 다음 시작 때 그대로 쓴다(`reused`). 서버가 죽어 `postmaster.pid`가 남아도 다음 시작 때 다시 켠다
- 노트북을 덮으면 잠들어 전부 멈춘다 — 따로 다루지 않는다
- 실제 팀(C)으로 가면 사슬이 서버로 옮겨 가므로 서버 DB를 쓴다. 이 규칙은 B 한정이다

## 3. 구현 (HYO-309)

- `db/local.py` — 클러스터 하나 = `<앱 데이터 폴더>/pg/`(실사용 `~/.decision-radar/pg`). `local.json`(포트 · 관리자 계정 · 비밀번호, 0600)을 initdb보다 먼저 쓴다. localhost TCP만 · 유닉스 소켓 끔 · 로컬에서도 비밀번호(scram-sha-256) · 포트는 처음 만들 때 빈 포트를 골라 고정. 바이너리는 `RADAR_PG_BIN` > PATH > Homebrew `postgresql@19`
- `db/migrate.py` — 접속 계층 하나(`connect(url)`)와 마이그레이션 실행기. `db/migrations/NNNN_이름.sql`을 번호순으로, 파일마다 트랜잭션 하나로. 기록은 `public.schema_migrations`(sha256 포함). **적용한 파일은 고치지 않는다** — 바뀌었거나 사라졌으면 아무것도 적용하지 않고 멈춘다. ORM · alembic 없음
- `desktop/backend/appdb.py` — env를 읽어 켜고 · 마이그레이션하고 · (처음이면) 파일을 가져오고 · 끈다. `server.main`이 `RadarService`보다 **먼저** 부른다(서비스가 만들어지면서 실행 기록을 읽는다)

| env | 뜻 |
|---|---|
| `RADAR_DB=off` | DB 없음 — 파일 저장소 |
| (없음) | **실사용 모드는 `local`**(HYO-310), 스텁 · 데모는 DB 없음 |
| `RADAR_DB=local` | 데이터 폴더의 로컬 클러스터를 켜고(없으면 만들고) 끝날 때 끈다 |
| `RADAR_DB_URL=postgresql://…` | 떠 있는 서버에 붙기만 한다. 켜고 끄지 않는다 |

시작 때 마이그레이션 · 가져오기가 실패하거나 붙지 못하면 백엔드가 뜨지 않는다 — 반쯤 된 DB로 돌지 않게.

### 앱 상태 (HYO-310)

- `db/app_state.py` — 저장소 두 가지가 같은 모양으로 읽고 쓴다: `FileStore`(예전 `runs.jsonl` · `events.jsonl` · `jobs.json` — 스텁 · 데모 · 테스트가 Postgres 없이 돈다) | `PgStore`(`radar.runs` · `radar.events` · `radar.jobs`, `db/migrations/0002`). 각 행의 `doc`이 예전 파일의 한 줄 그대로고, `seq`가 쓴 순서다
- **가져오기** (처음 DB로 켤 때 한 번): 세 파일을 한 트랜잭션으로 넣고 행 수를 대조한 뒤, 커밋하고 나서 원본을 `<데이터>/pre-db/<시각>/`로 옮긴다(지우지 않는다). 기록은 `radar.imports`(행 수 · 건너뛴 깨진 줄 · sha256 · 옮긴 곳)
  - 가져온 뒤 같은 이름 파일이 다시 생겼으면(DB를 끈 채 쓴 기록) 섞지 않고 시작을 거부한다
  - 넣고 옮기기 전에 멈췄으면(sha256이 같은 원본) 다음 시작에 옮기기만 마저 한다
  - 기록 없이 표에 행만 있으면 거부한다
- **정기 실행 담당은 한 곳**: `PgStore.runner_lease` — advisory lock을 잡은 앱만 정기 실행을 돈다. 앱이 죽으면 접속과 함께 풀리고 다음 확인(5분)에 다른 앱이 이어받는다. 파일 저장소는 늘 담당
- **다른 읽는 쪽**: `usage/usage_log.py`(지표)는 `events.jsonl`이 없고 옆에 `pg/`가 있으면 DB에서 읽는다 — DB가 꺼져 있으면 「앱을 켠 뒤 다시」로 멈춘다(조용히 0건을 돌려주지 않는다). `pipeline/replay.py` Guard는 DB 표의 (행 수, 최대 seq)도 앞뒤로 견준다(꺼져 있으면 `stopped`)
- 알림 id(`n<순번>`)는 옮기는 순간 한 번 바뀐다(줄 번호 → seq). 화면은 이 id를 저장하지 않는다

### 운영 읽기 계정 (HYO-316)

- **무엇을**: 운영 역할(`roles/ops`)이 앱 DB를 읽을 때 쓸 계정 `ops_reader`. `radar.runs` 한 표의 SELECT만 받고, 그 표에도 행 보안(RLS)이 걸려 detect · revisit 실행 기록만 보인다. `radar.events` · `radar.jobs` · `radar.imports` · `public.schema_migrations`는 권한이 없고, 쓰기 · DDL · CREATE ROLE도 없다
- **경계는 GRANT와 RLS가 집행한다.** `db/migrations/0003_ops_reader_rls.sql`이 역할(NOLOGIN) · `GRANT USAGE ON SCHEMA radar` · `GRANT SELECT ON radar.runs` · `ENABLE ROW LEVEL SECURITY`(FORCE 아님) · 정책 `runs_ops_reader`(`flow IN ('detect','revisit')`, 새 flow는 정책을 일부러 넓히기 전엔 안 보이고 flow가 NULL인 행도 안 보인다)를 만든다. 비밀번호 · LOGIN은 SQL에 없다 — 파일이 git에 있고 sha256으로 얼려지므로
- **로그인은 코드가 연다**: `db/roles.py` `ensure_ops_reader(cluster)`가 마이그레이션 직후(`appdb.start`) 비밀번호를 정해 `<데이터>/pg/roles.json`(0600)에 두고 `LOGIN`을 건다. 되풀이해도 비밀번호는 그대로. 밖의 서버(`RADAR_DB_URL`)에서는 건너뛴다. `ops_reader_url(cluster)`가 접속 주소
- 같은 함수가 `default_transaction_read_only = on` · `statement_timeout = 5s`도 거는데 **편의일 뿐 보호 장치가 아니다**(세션이 `SET`으로 끌 수 있다). 막는 것은 GRANT와 RLS다
- **관리자(슈퍼유저 · 표 소유자 radar_admin)는 RLS를 우회한다** — 앱은 소유자 계정으로 쓴다. 그래서 「새지 않는지」 검사는 반드시 `ops_reader` 접속으로 한다(관리자로 보면 정책이 어긋나도 모른다). RLS가 어긋나면 에러 없이 0행이 돌아오므로 0행도 실패로 센다
- **검사**: `db/test_roles.py` — 보이는 행이 기대와 정확히 같은지 · 관리자로 뽑은 것과 같은 답인지 · 막힌 표 · 쓰기 · DDL이 permission denied인지 · 읽기 전용 설정을 꺼도 · `row_security = off` · `SET ROLE`로도 안 새는지 · 같은 권한을 받은 다른 계정이 0행인지. `--mutations`는 0003을 일부러 망가뜨린 7가지(RLS 끄기 · `USING (true)` · 조건 줄이기 · events SELECT · runs INSERT · 스키마 전체 SELECT · 정책 대상 PUBLIC)가 모두 잡히는지 본다
- **소비자는 아직 안 붙었다**: 운영 역할 실행기(`roles/ops/*`)는 아직 이 계정을 쓰지 않는다(지금은 파일 · 관리자 계정으로 읽는다). 붙이는 일은 W51 채점 뒤의 다른 일이다

들여다보기: `.venv/bin/python -m db.local status|start|stop|url` · `.venv/bin/python -m db.migrate status|apply --url "$(.venv/bin/python -m db.local url)"` · `psql "$(.venv/bin/python -m db.local url)"`.

되돌리기: 앱을 끄고 `.venv/bin/python desktop/backend/appdb.py export --out <빈 폴더>` → 그 파일 셋을 데이터 폴더에 두고 `RADAR_DB=off`로 켠다. 다시 DB로 오면 「가져온 뒤 다시 생긴 파일」로 거부되니, 그때는 손으로 정한다.

## 4. B에서 지킬 것 (C로 옮길 때 깨지지 않게)

표준 Postgres 기능만 · 접속 계층 하나 · 마이그레이션 파일 · 원문은 경로 + 해시와 저장소 인터페이스 · 로컬에서도 계정/비밀번호 접속.

## 5. 남은 일 (HYO-301 댓글의 표)

| # | 일 | 규모 |
|---|---|---|
| 2 | 앱 상태 이전 — 실행 기록 · 이벤트 · 작업 잠금(정기 실행 한 곳) — **HYO-310**(위 §3) | M |
| 2+ | 남은 앱 상태 파일(alerts · answers · check-rows · experiments · shadow · usage) — 작고 앱 안에서만, 필요해지면 | S |
| 3 | 정책 동기화(git → DB 적용본) + 역할별 DB 계정 + RLS + 「새지 않는지」 망가뜨려 보는 테스트 — **3a(읽기 계정 `ops_reader` + `radar.runs` RLS + `db/test_roles.py`) 끝, HYO-316**(위 §3). 나머지 = 정책 동기화 · 다른 표 · 다른 역할 | M |
| 4 | 주간 기록 색인(코퍼스 · 메모 · 규제 메타) | M |
| 5 | Inbox 상태를 ADR repo에서 DB로 + `hitl-state.md` 다시 설계 | L (설계 먼저) |
| 6 | 정기 백업(pg_dump) | S |

앱은 지금도 관리자 계정 하나로 붙는다. 운영 역할용 읽기 계정 `ops_reader`만 3a에서 만들었고(소비자는 아직 안 붙음), 나머지 역할별 계정은 일 3의 남은 몫이다.
