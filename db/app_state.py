"""앱 상태 저장소 (HYO-310) — 실행 기록 · 행동 로그 · 작업. 파일 | DB 두 가지가 같은 모양으로 읽고 쓴다. 설계 docs/design/db.md §3.

- `FileStore`: 예전 그대로 `<데이터>/runs.jsonl` · `events.jsonl` · `jobs.json` — 스텁 · 데모 · 테스트(Postgres 없이 돈다)
- `PgStore`: `radar.runs` · `radar.events` · `radar.jobs` (db/migrations/0002). 실사용 모드의 기본
- `import_files`: 처음 DB로 켤 때 파일을 한 번 가져온다 — 한 트랜잭션 · 줄 수 대조 · 원본은 `<데이터>/pre-db/<시각>/`로 옮긴다(지우지 않는다).
  가져온 뒤 같은 이름 파일이 다시 생겼으면(DB를 끈 채 쓴 기록) 섞지 않고 멈춘다
- `export_files`: 되돌리기 — DB 내용을 예전 파일 모양으로 쓴다
- `runner_lease`: 정기 실행 담당은 한 곳 — advisory lock을 잡은 앱만. 앱이 죽으면 접속과 함께 풀린다. 파일 저장소는 늘 담당

읽는 쪽 약속 (service · jobs · scheduling이 기대하는 모양):
  events()      [(순번, 기록)] 쓴 순서 — 깨진 줄은 건너뛴다
  runs(limit)   최근 것 먼저 limit개
  has_runs()    실행 기록이 하나라도 있나 (실사용 첫 시작 판단, HYO-271 — 예전엔 runs.jsonl 파일이 있나)
  load_jobs()   쓴 순서 최근 KEEP개 · put_job(job) 하나 쓰기(있으면 바꾼다)
"""
import datetime as dt
import hashlib
import json
import os
import shutil
import threading

EVENTS_FILE = "events.jsonl"
RUNS_FILE = "runs.jsonl"
JOBS_FILE = "jobs.json"
SOURCES = (EVENTS_FILE, RUNS_FILE, JOBS_FILE)
JOBS_KEEP = 100
BACKUP_DIR = "pre-db"
RUNNER_LOCK = 0x52554E52  # "RUNR" — 정기 실행 담당 advisory lock 번호 (migrate.LOCK_KEY와 다르다)


class StateError(Exception):
    """저장소를 쓸 수 없다 — 메시지 한 줄이 사람에게 그대로 보인다."""


def _ts(v):
    try:
        t = dt.datetime.fromisoformat(v)
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo else None  # 시간대 없는 시각은 칸에 넣지 않는다(doc에는 그대로) — 기기 시간대를 짐작하지 않는다


def _lines(path):
    """jsonl → (dict 목록, 건너뛴 줄 수). 빈 줄은 세지 않는다."""
    out, skipped = [], 0
    with open(path, encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                skipped += 1
                continue
            if isinstance(rec, dict):
                out.append(rec)
            else:
                skipped += 1
    return out, skipped


# ── 파일 ─────────────────────────────────────────────────────────


class FileStore:
    kind = "file"

    def __init__(self, data_dir):
        self.data_dir = data_dir
        self.events_path = os.path.join(data_dir, EVENTS_FILE)
        self.runs_path = os.path.join(data_dir, RUNS_FILE)
        self.jobs_path = os.path.join(data_dir, JOBS_FILE)
        self._jobs_lock = threading.Lock()

    def append_event(self, rec):
        with open(self.events_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def events(self):
        try:
            lines = open(self.events_path, encoding="utf-8").read().splitlines()
        except OSError:
            return []
        out = []
        for i, line in enumerate(lines):
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if isinstance(rec, dict):
                out.append((i, rec))
        return out

    def append_run(self, rec):
        with open(self.runs_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def runs(self, limit=50):
        try:
            lines = open(self.runs_path, encoding="utf-8").read().splitlines()
        except OSError:
            return []
        return [json.loads(x) for x in reversed(lines[-limit:]) if x.strip()]

    def has_runs(self):
        return os.path.exists(self.runs_path)

    def load_jobs(self):
        try:
            items = json.load(open(self.jobs_path, encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return items if isinstance(items, list) else []

    def put_job(self, job):
        with self._jobs_lock:
            items = self.load_jobs()
            for i, j in enumerate(items):
                if j.get("id") == job["id"]:
                    items[i] = job
                    break
            else:
                items.append(job)
            tmp = self.jobs_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(items[-JOBS_KEEP:], f, ensure_ascii=False, indent=1)
            os.replace(tmp, self.jobs_path)

    def runner_lease(self):
        return True

    def close(self):
        pass


# ── DB ───────────────────────────────────────────────────────────


class PgStore:
    """접속 하나를 잠금으로 줄 세워 쓴다(요청 스레드 · 작업 일꾼 · 정기 실행). 읽고 쓰는 일이 작아 풀이 필요 없다.
    정기 실행 담당 잠금은 따로 접속 하나 — 잡은 동안 열어 둔다."""
    kind = "db"

    def __init__(self, url):
        self.url = url
        self._lock = threading.Lock()
        self._conn = None
        self._lease_conn = None
        self._lease_lock = threading.Lock()

    def _c(self):
        from db.migrate import connect
        if self._conn is None or self._conn.closed:
            self._conn = connect(self.url, autocommit=True)
        return self._conn

    def _run(self, fn):
        """한 번 다시 붙는다 — 서버가 다시 켜졌거나 접속이 끊겼을 때."""
        import psycopg
        with self._lock:
            try:
                return fn(self._c())
            except psycopg.OperationalError:
                try:
                    self._conn and self._conn.close()
                finally:
                    self._conn = None
                return fn(self._c())

    def append_event(self, rec):
        from psycopg.types.json import Jsonb
        self._run(lambda c: c.execute(
            "INSERT INTO radar.events (at, event, item, source, mode, doc) VALUES (%s, %s, %s, %s, %s, %s)",
            (_ts(rec.get("at")), str(rec.get("event") or ""), rec.get("item"), rec.get("source"), rec.get("mode"), Jsonb(rec))))

    def events(self):
        rows = self._run(lambda c: c.execute("SELECT seq, doc FROM radar.events ORDER BY seq").fetchall())
        return [(seq, doc) for seq, doc in rows]

    def append_run(self, rec):
        from psycopg.types.json import Jsonb
        self._run(lambda c: c.execute("INSERT INTO radar.runs (id, flow, at, ok, doc) VALUES (%s, %s, %s, %s, %s)",
                                      (rec.get("id"), rec.get("flow"), _ts(rec.get("at")), rec.get("ok"), Jsonb(rec))))

    def runs(self, limit=50):
        rows = self._run(lambda c: c.execute("SELECT doc FROM radar.runs ORDER BY seq DESC LIMIT %s", (limit,)).fetchall())
        return [r[0] for r in rows]

    def has_runs(self):
        return self._run(lambda c: c.execute("SELECT EXISTS (SELECT 1 FROM radar.runs)").fetchone()[0])

    def load_jobs(self):
        rows = self._run(lambda c: c.execute(
            "SELECT doc FROM (SELECT seq, doc FROM radar.jobs ORDER BY seq DESC LIMIT %s) t ORDER BY seq", (JOBS_KEEP,)).fetchall())
        return [r[0] for r in rows]

    def put_job(self, job):
        from psycopg.types.json import Jsonb
        self._run(lambda c: c.execute(
            "INSERT INTO radar.jobs (id, kind, state, created, doc) VALUES (%s, %s, %s, %s, %s) "
            "ON CONFLICT (id) DO UPDATE SET kind = EXCLUDED.kind, state = EXCLUDED.state, created = EXCLUDED.created, doc = EXCLUDED.doc",
            (job["id"], job.get("kind") or "", job.get("state") or "", _ts(job.get("created")), Jsonb(job))))

    def runner_lease(self):
        """정기 실행 담당인가. 이미 잡았으면 True, 아니면 지금 잡아 본다(다른 앱이 잡고 있으면 False)."""
        from db.migrate import connect
        with self._lease_lock:
            if self._lease_conn is not None and not self._lease_conn.closed:
                try:
                    self._lease_conn.execute("SELECT 1")
                    return True
                except Exception:  # noqa: BLE001 — 접속이 끊기면 잠금도 풀렸다. 다시 잡아 본다
                    self._lease_conn = None
            try:
                conn = connect(self.url, autocommit=True)
            except Exception:  # noqa: BLE001
                return False
            if conn.execute("SELECT pg_try_advisory_lock(%s)", (RUNNER_LOCK,)).fetchone()[0]:
                self._lease_conn = conn
                return True
            conn.close()
            return False

    def close(self):
        for c in (self._conn, self._lease_conn):
            try:
                c and c.close()
            except Exception:  # noqa: BLE001
                pass
        self._conn = self._lease_conn = None


# ── 가져오기 · 내보내기 ──────────────────────────────────────────


def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _read_source(path, name):
    if name == JOBS_FILE:
        try:
            items = json.load(open(path, encoding="utf-8"))
        except ValueError as e:
            raise StateError(f"{path}를 읽을 수 없다 ({e}) — 가져오지 않았다") from None
        if not isinstance(items, list):
            raise StateError(f"{path}가 목록이 아니다 — 가져오지 않았다")
        good = [j for j in items if isinstance(j, dict) and j.get("id")]
        return good, len(items) - len(good)
    return _lines(path)


def import_files(conn, data_dir, now=None):
    """파일 → DB 한 번. 돌려주는 값: [{source, rows, skipped, backup, state}] — state: imported · moved(가져왔던 원본을 옮기기만) .
    conn은 autocommit이 아니어야 한다. 하나라도 막히면 StateError — 아무것도 넣지 않는다(원본 셋을 한 트랜잭션으로)."""
    from psycopg.types.json import Jsonb
    now = now or dt.datetime.now()
    backup = os.path.join(data_dir, BACKUP_DIR, now.strftime("%Y%m%d-%H%M%S"))
    present = [n for n in SOURCES if os.path.isfile(os.path.join(data_dir, n))]
    if not present:
        return []
    out, moves = [], []
    with conn.transaction():
        done = {s: (h, b) for s, h, b in conn.execute("SELECT source, sha256, backup FROM radar.imports")}
        for name in present:
            path = os.path.join(data_dir, name)
            h = _sha(path)
            table = {EVENTS_FILE: "events", RUNS_FILE: "runs", JOBS_FILE: "jobs"}[name]
            if name in done:
                if done[name][0] == h:  # 지난번에 넣고 옮기기 전에 멈췄다 — 옮기기만 마저
                    moves.append((path, done[name][1]))
                    out.append({"source": name, "rows": 0, "skipped": 0, "backup": done[name][1], "state": "moved"})
                    continue
                raise StateError(f"{path}: 이미 DB로 가져온 뒤에 다시 생긴 파일이다(DB를 끈 채 쓴 기록?) — 섞지 않는다. "
                                 f"확인한 뒤 옮기거나 지우고 다시 켠다 (지난 원본: {done[name][1]})")
            n_have = conn.execute(f"SELECT count(*) FROM radar.{table}").fetchone()[0]
            if n_have:
                raise StateError(f"{path}: radar.{table}에 이미 {n_have}행이 있는데 가져오기 기록이 없다 — 섞지 않는다. 손으로 확인한다")
            recs, skipped = _read_source(path, name)
            for rec in recs:
                if name == EVENTS_FILE:
                    conn.execute("INSERT INTO radar.events (at, event, item, source, mode, doc) VALUES (%s, %s, %s, %s, %s, %s)",
                                 (_ts(rec.get("at")), str(rec.get("event") or ""), rec.get("item"), rec.get("source"), rec.get("mode"), Jsonb(rec)))
                elif name == RUNS_FILE:
                    conn.execute("INSERT INTO radar.runs (id, flow, at, ok, doc) VALUES (%s, %s, %s, %s, %s)",
                                 (rec.get("id"), rec.get("flow"), _ts(rec.get("at")), rec.get("ok"), Jsonb(rec)))
                else:
                    conn.execute("INSERT INTO radar.jobs (id, kind, state, created, doc) VALUES (%s, %s, %s, %s, %s) "
                                 "ON CONFLICT (id) DO UPDATE SET kind = EXCLUDED.kind, state = EXCLUDED.state, created = EXCLUDED.created, doc = EXCLUDED.doc",
                                 (rec["id"], rec.get("kind") or "", rec.get("state") or "", _ts(rec.get("created")), Jsonb(rec)))
            got = conn.execute(f"SELECT count(*) FROM radar.{table}").fetchone()[0]
            want = len({r["id"] for r in recs}) if name == JOBS_FILE else len(recs)
            if got != want:
                raise StateError(f"{path}: 넣은 행 {got} ≠ 읽은 항목 {want} — 되돌렸다")
            dest = os.path.join(backup, name)
            conn.execute("INSERT INTO radar.imports (source, rows, skipped, sha256, backup) VALUES (%s, %s, %s, %s, %s)",
                         (name, got, skipped, h, dest))
            moves.append((path, dest))
            out.append({"source": name, "rows": got, "skipped": skipped, "backup": dest, "state": "imported"})
    for src, dest in moves:  # 커밋한 뒤에 옮긴다 — 옮기다 멈추면 다음 시작에 sha가 같아 옮기기만 마저 한다
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        if os.path.exists(dest):
            raise StateError(f"{dest}가 이미 있다 — 원본 {src}를 옮기지 못했다")
        shutil.move(src, dest)
    return out


def export_files(store, out_dir):
    """되돌리기 — DB 내용을 예전 파일 모양으로 out_dir에 쓴다. 이미 있는 파일은 덮지 않는다. 돌려주는 값: {파일: 행 수}."""
    os.makedirs(out_dir, exist_ok=True)
    paths = {n: os.path.join(out_dir, n) for n in SOURCES}
    there = [p for p in paths.values() if os.path.exists(p)]
    if there:
        raise StateError(f"이미 있다 — 덮지 않는다: {', '.join(there)}")
    events = [doc for _, doc in store.events()]
    runs = list(reversed(store.runs(limit=10**9)))
    jobs = store.load_jobs()
    with open(paths[EVENTS_FILE], "w", encoding="utf-8") as f:
        f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in events)
    with open(paths[RUNS_FILE], "w", encoding="utf-8") as f:
        f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in runs)
    with open(paths[JOBS_FILE], "w", encoding="utf-8") as f:
        json.dump(jobs, f, ensure_ascii=False, indent=1)
    return {EVENTS_FILE: len(events), RUNS_FILE: len(runs), JOBS_FILE: len(jobs)}


def counts(conn):
    """{표: (행 수, 최대 seq)} — 감시(replay Guard)용. 표가 없으면 빈 것."""
    if conn.execute("SELECT to_regclass('radar.events') IS NULL").fetchone()[0]:
        return {}
    return {t: tuple(conn.execute(f"SELECT count(*), coalesce(max(seq), 0) FROM radar.{t}").fetchone()) for t in ("events", "runs", "jobs")}
