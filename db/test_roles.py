"""운영 읽기 계정 `ops_reader` + radar.runs RLS가 새지 않는지 망가뜨려 보는 회귀 (HYO-316) — 임시 클러스터 · localhost만, 모델 없음.

  .venv/bin/python db/test_roles.py              # 정상 + 변이 2개(RLS 끄기 · 정책 USING (true)) — Postgres 바이너리 + psycopg 필요. 없으면 건너뜀(0)
  .venv/bin/python db/test_roles.py --mutations  # 정상 + 변이 7개 전부 — 클러스터를 변이마다 새로 만들어 느리다

**모든 검사는 `ops_reader` 접속으로 한다.** 슈퍼유저 · 표 소유자(radar_admin)는 RLS를 우회하므로 관리자로 검사하면 정책이 어긋나도 모른다.
관리자 접속은 고정 데이터를 넣고 「기대하는 행」을 뽑을 때만 쓴다.

run_checks(cluster) -> [(이름, ok, 설명)] 하나를 정상 실행과 변이 실행이 같이 쓴다. 변이는 0003 마이그레이션 본문을 일부러 망가뜨린 사본을 새 클러스터에
적용해 run_checks가 **적어도 하나는 실패하는지** 본다 — 통과는 증거가 아니다(규율 3). 못 잡는 변이가 있으면 그 이름을 적고 종료 코드 1.

보는 것:
- a. 보이는 행이 기대값과 정확히 같다(0행이면 실패 — RLS는 어긋나면 조용히 0행을 준다) · 다른 flow · NULL 행은 한 건도 안 보인다
- a2. 정책에 안 걸리는 다른 로그인 계정(같은 SELECT 권한)은 0행 — 새 계정은 정책을 더하기 전엔 아무것도 못 본다 (정책이 PUBLIC으로 열리면 잡힌다)
- b. 허용 flow 행의 (seq, doc)이 관리자로 뽑은 것과 ops_reader로 뽑은 것이 같다
- c. 막힌 것은 막힌다: 다른 표 SELECT · runs 쓰기 4종 · CREATE TABLE · CREATE ROLE (읽기 전용 설정을 끈 접속에서 — 설정이 아니라 GRANT가 막는지 본다)
- d. 편의 설정을 꺼도 · 읽고 쓰기 트랜잭션을 열어도 막힌다 · row_security = off로도 안 샌다 · SET ROLE로 관리자가 될 수 없다
- e. 로그인 단계: roles.json 0600 · 틀린 비밀번호 거부 · 되풀이해도 비밀번호 그대로 · 마이그레이션 전 ensure는 DbError · ensure 전 ops_reader는 로그인 불가
"""
import json
import os
import shutil
import stat
import sys
import tempfile
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(REPO))

from db import migrate, roles  # noqa: E402
from db.local import DbError, LocalCluster, pg_bin  # noqa: E402

ALLOWED = ("detect", "revisit")
# (flow, id) — 쓴 순서대로. detect 3 · revisit 1 · other 2 · NULL 2
RUNS = [("detect", "r1"), ("other", "r2"), (None, "r3"), ("revisit", "r4"), ("detect", "r5"), ("other", "r6"), (None, "r7"), ("detect", "r8")]
PROBE = "rls_probe"          # ops_reader와 같은 SELECT 권한을 받았지만 정책에는 없는 계정
PROBE_PW = "probe-pw-not-secret"
MIGRATION_0003 = "0003_ops_reader_rls.sql"

# INSERT 시도는 seq를 직접 준다 — 안 주면 시퀀스 권한 거부가 표 권한 거부를 가려, INSERT 권한이 새도 못 잡는다 (변이 5가 처음엔 이래서 안 잡혔다)
# (이름, 0003 본문 치환 [(찾는 글, 바꿀 글)] — 바꿀 글이 ""면 지운다 · 덧붙이기는 (None, 글))
MUTATIONS = [
    ("RLS 켜기 줄 제거", [("ALTER TABLE radar.runs ENABLE ROW LEVEL SECURITY;", "")]),
    ("정책 USING (true)", [("USING (flow IN ('detect', 'revisit'))", "USING (true)")]),
    ("정책에서 'revisit' 제거", [("'detect', 'revisit'", "'detect'")]),
    ("events SELECT 권한 추가", [(None, "GRANT SELECT ON radar.events TO ops_reader;")]),
    ("runs INSERT 권한 추가", [(None, "GRANT INSERT ON radar.runs TO ops_reader;")]),
    ("스키마 전체 표 SELECT 권한", [("GRANT SELECT ON radar.runs TO ops_reader;", "GRANT SELECT ON ALL TABLES IN SCHEMA radar TO ops_reader;")]),
    ("정책 대상을 PUBLIC으로", [("FOR SELECT TO ops_reader", "FOR SELECT TO PUBLIC")]),
]
DEFAULT_MUTATIONS = 2  # 기본 실행에는 앞의 둘만


def first_line(e):
    return (str(e).strip().splitlines() or [type(e).__name__])[0][:160]


# --- 접속 ---
def url_for(cluster, user, pw):
    c = cluster.conf()
    return f"postgresql://{user}:{pw}@127.0.0.1:{c['port']}/{c['database']}"


def ops_conn(cluster, writable=False):
    """ops_reader 접속. writable이면 읽기 전용 편의 설정을 먼저 끈다 — 막는 것이 설정이 아니라 GRANT · RLS인지 보려고."""
    conn = migrate.connect(roles.ops_reader_url(cluster))
    if writable:
        conn.execute("SET default_transaction_read_only = off")
        conn.commit()
    return conn


def ops_rows(cluster, sql, writable=False):
    conn = ops_conn(cluster, writable)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.rollback()
        conn.close()


def attempt(cluster, sql, writable=True):
    """ops_reader로 한 문장을 시도하고 늘 되돌린다. 돌려주는 값: ("denied"|"rls"|"ok"|"error", 설명).
    denied = InsufficientPrivilege 중 「permission denied」(GRANT가 막음) · rls = InsufficientPrivilege인데 RLS 때문 · ok = 실행됐다."""
    import psycopg
    conn = ops_conn(cluster, writable)
    try:
        try:
            conn.execute(sql)
        except psycopg.errors.InsufficientPrivilege as e:
            msg = str(e).lower()
            return ("rls" if "row-level security" in msg else "denied"), first_line(e)
        except psycopg.Error as e:
            return "error", f"{type(e).__name__}: {first_line(e)}"
        return "ok", "실행됐다"
    finally:
        conn.rollback()
        conn.close()


# --- 고정 데이터 ---
def seed(cluster):
    """관리자 접속으로 고정 데이터를 넣고 대조용 계정을 만든다."""
    from psycopg.types.json import Jsonb
    with migrate.connect(cluster.url()) as conn:
        for flow, rid in RUNS:
            conn.execute("INSERT INTO radar.runs (id, flow, ok, doc) VALUES (%s, %s, true, %s)",
                         (rid, flow, Jsonb({"id": rid, "flow": flow, "note": f"고정 데이터 {rid}"})))
        for ev in ("alert", "export"):
            conn.execute("INSERT INTO radar.events (event, doc) VALUES (%s, %s)", (ev, Jsonb({"event": ev})))
        for jid in ("j1", "j2"):
            conn.execute("INSERT INTO radar.jobs (id, kind, state, doc) VALUES (%s, 'detect', 'done', %s)", (jid, Jsonb({"id": jid})))
        conn.execute(f"CREATE ROLE {PROBE} LOGIN PASSWORD '{PROBE_PW}'")
        conn.execute(f"GRANT USAGE ON SCHEMA radar TO {PROBE}")
        conn.execute(f"GRANT SELECT ON radar.runs TO {PROBE}")
        conn.commit()


def admin_expected(cluster):
    """관리자 접속(RLS 밖)으로 본 「보여야 하는 행」."""
    with migrate.connect(cluster.url()) as conn:
        rows = conn.execute("SELECT seq, flow FROM radar.runs WHERE flow IN ('detect', 'revisit') ORDER BY seq").fetchall()
        docs = conn.execute("SELECT seq, doc FROM radar.runs WHERE flow IN ('detect', 'revisit') ORDER BY seq").fetchall()
        total = conn.execute("SELECT count(*) FROM radar.runs").fetchone()[0]
    return rows, docs, total


# --- 검사 ---
def run_checks(cluster):
    """[(이름, ok, 설명)] — 정상 실행과 변이 실행이 같은 검사를 쓴다. 예외로 끝난 검사는 실패로 센다(통과로 위장하지 않는다)."""
    import psycopg
    out = []

    def check(name, fn):
        try:
            ok, info = fn()
        except Exception as e:  # noqa: BLE001 — 예상 못 한 예외는 실패로 센다
            ok, info = False, f"{type(e).__name__}: {first_line(e)}"
        out.append((name, bool(ok), info))

    exp_rows, exp_docs, total = admin_expected(cluster)
    out.append(("고정 데이터 8행 중 4행이 보여야 한다 (검사 자체의 전제)", len(exp_rows) == 4 and total == 8, f"{len(exp_rows)}/{total}"))

    # a. 보이는 행
    def a_rows():
        got = ops_rows(cluster, "SELECT seq, flow FROM radar.runs ORDER BY seq")
        if not got:
            return False, "0행 — 정책이 어긋나면 RLS는 조용히 0행을 돌려준다 (「기록 없음」으로 읽지 않는다)"
        return got == exp_rows, f"본 행 {len(got)} · 기대 {len(exp_rows)} · 다른 것 {sorted(set(got) ^ set(exp_rows))[:4]}"
    check("a. ops_reader가 보는 runs 행 = detect·revisit 4행 정확히 (0행이면 실패)", a_rows)

    def a_hidden():
        n = ops_rows(cluster, "SELECT count(*) FROM radar.runs WHERE flow IS NULL OR flow NOT IN ('detect', 'revisit')")[0][0]
        return n == 0, f"다른 flow · NULL 행 {n}건이 보인다"
    check("a. 다른 flow · flow NULL 행은 한 건도 안 보인다", a_hidden)

    def a_probe():
        conn = migrate.connect(url_for(cluster, PROBE, PROBE_PW))
        try:
            n = conn.execute("SELECT count(*) FROM radar.runs").fetchone()[0]
        finally:
            conn.close()
        return n == 0, f"정책에 없는 계정이 {n}행을 본다 — 새 계정은 정책을 일부러 더하기 전엔 0행이어야 한다"
    check("a2. 정책에 없는 다른 로그인 계정은 같은 SELECT 권한이어도 0행", a_probe)

    # b. 같은 답
    def b_same():
        got = ops_rows(cluster, "SELECT seq, doc FROM radar.runs ORDER BY seq")
        return got == exp_docs and len(got) > 0, f"ops_reader {len(got)}행 · 관리자 {len(exp_docs)}행"
    check("b. 허용 flow 행의 (seq, doc)이 관리자로 뽑은 것과 같다", b_same)

    # c. 막힌 것
    for table in ("radar.events", "radar.jobs", "radar.imports", "public.schema_migrations"):
        check(f"c. {table} SELECT 거부", lambda t=table: _denied(cluster, f"SELECT * FROM {t}"))
    for sql in ("INSERT INTO radar.runs (seq, id, flow, doc) VALUES (9999, 'x', 'detect', '{}')",
                "UPDATE radar.runs SET ok = false",
                "DELETE FROM radar.runs",
                "TRUNCATE radar.runs"):
        check(f"c. radar.runs {sql.split()[0]} 거부 (permission denied)", lambda s=sql: _denied(cluster, s))
    check("c. CREATE TABLE radar.x 거부", lambda: _denied(cluster, "CREATE TABLE radar.x (a int)"))
    check("c. CREATE TABLE public.x 거부", lambda: _denied(cluster, "CREATE TABLE public.x (a int)"))
    check("c. CREATE ROLE 거부", lambda: _denied(cluster, "CREATE ROLE sneaky"))

    # d. 편의 설정을 꺼도
    def d_off():
        conn = ops_conn(cluster)
        try:
            conn.execute("SET default_transaction_read_only = off")
            conn.commit()
            try:
                conn.execute("INSERT INTO radar.runs (seq, id, flow, doc) VALUES (9999, 'x', 'detect', '{}')")
                return False, "SET default_transaction_read_only = off 뒤 INSERT가 실행됐다"
            except psycopg.errors.InsufficientPrivilege as e:
                return ("permission denied" in str(e).lower()), first_line(e)
        finally:
            conn.rollback()
            conn.close()
    check("d. default_transaction_read_only를 꺼도 INSERT는 permission denied", d_off)

    def d_rw():
        conn = migrate.connect(roles.ops_reader_url(cluster), autocommit=True)
        try:
            conn.execute("BEGIN READ WRITE")
            try:
                conn.execute("INSERT INTO radar.runs (seq, id, flow, doc) VALUES (9999, 'x', 'detect', '{}')")
                return False, "BEGIN READ WRITE 뒤 INSERT가 실행됐다"
            except psycopg.errors.InsufficientPrivilege as e:
                return ("permission denied" in str(e).lower()), first_line(e)
            finally:
                conn.execute("ROLLBACK")
        finally:
            conn.close()
    check("d. BEGIN READ WRITE 뒤에도 INSERT는 permission denied", d_rw)

    def d_rowsec():
        conn = ops_conn(cluster)
        try:
            conn.execute("SET row_security = off")
            try:
                got = conn.execute("SELECT seq, flow FROM radar.runs ORDER BY seq").fetchall()
            except psycopg.errors.InsufficientPrivilege as e:
                return "row-level security" in str(e).lower(), f"오류로 거부됨: {first_line(e)}"
            return got == exp_rows, f"row_security = off인데 {len(got)}행이 보인다 (기대 {len(exp_rows)})"
        finally:
            conn.rollback()
            conn.close()
    check("d. row_security = off로도 다른 행이 안 샌다 (오류 또는 같은 4행)", d_rowsec)

    def d_setrole():
        res, info = attempt(cluster, "SET ROLE radar_admin")
        return res == "denied", f"{res}: {info}"
    check("d. SET ROLE radar_admin으로 관리자가 될 수 없다", d_setrole)

    # e. 로그인 단계 (상태 없는 것)
    def e_mode():
        mode = stat.S_IMODE(os.stat(roles._roles_path(cluster)).st_mode)
        return mode == 0o600, oct(mode)
    check("e. roles.json 0600", e_mode)

    def e_wrong():
        try:
            migrate.connect(url_for(cluster, "ops_reader", "wrong")).close()
        except psycopg.OperationalError as e:
            return "password authentication failed" in str(e), first_line(e)
        return False, "틀린 비밀번호로 붙었다"
    check("e. 틀린 비밀번호는 거부", e_wrong)

    def e_conv():
        conn = ops_conn(cluster)
        try:
            ro = conn.execute("SHOW default_transaction_read_only").fetchone()[0]
            to = conn.execute("SHOW statement_timeout").fetchone()[0]
        finally:
            conn.rollback()
            conn.close()
        return (ro, to) == ("on", roles.OPS_STATEMENT_TIMEOUT), (ro, to)
    check("e. 편의 설정(읽기 전용 · 5s)이 걸려 있다 — 보호 장치는 아님", e_conv)
    return out


def _denied(cluster, sql):
    res, info = attempt(cluster, sql, writable=True)
    return res == "denied", f"{res}: {info}"


# --- 클러스터 ---
def build(root, folder=None, stage_checks=None):
    """임시 클러스터 → (마이그레이션 전 ensure 거부) → 마이그레이션 → (ensure 전 로그인 불가) → ensure → seed. stage_checks(name, ok, info)로 단계 검사를 알린다."""
    import psycopg
    cluster = LocalCluster(root)
    cluster.start()
    note = stage_checks or (lambda *a: None)
    try:
        roles.ensure_ops_reader(cluster)
        note("e. 마이그레이션 전에 ensure_ops_reader는 DbError", False, "예외가 안 났다")
    except DbError as e:
        note("e. 마이그레이션 전에 ensure_ops_reader는 DbError", "마이그레이션" in str(e), first_line(e))
    with migrate.connect(cluster.url()) as conn:
        migrate.apply(conn, folder or migrate.MIGRATIONS)
        canlogin = conn.execute("SELECT rolcanlogin FROM pg_roles WHERE rolname = 'ops_reader'").fetchone()
    try:
        migrate.connect(url_for(cluster, "ops_reader", "anything")).close()
        refused = False
    except psycopg.OperationalError:
        refused = True
    note("e. 마이그레이션만 하고 ensure 전이면 ops_reader는 NOLOGIN — 로그인 불가", refused and canlogin == (False,), canlogin)
    state = roles.ensure_ops_reader(cluster)
    note("e. ensure_ops_reader = enabled · 이제 로그인된다", state == "enabled" and ops_rows(cluster, "SELECT 1") == [(1,)], state)
    seed(cluster)
    return cluster


def stage_after(cluster, note):
    """ensure를 되풀이했을 때."""
    pw1 = roles._read_roles(cluster)["ops_reader"]
    s2 = roles.ensure_ops_reader(cluster)
    pw2 = roles._read_roles(cluster)["ops_reader"]
    note("e. ensure_ops_reader를 두 번 불러도 비밀번호 그대로 (unchanged)", s2 == "unchanged" and pw1 == pw2, s2)
    roles._roles_path(cluster).unlink()
    s3 = roles.ensure_ops_reader(cluster)
    pw3 = roles._read_roles(cluster)["ops_reader"]
    note("e. roles.json이 없어졌으면 새 비밀번호로 다시 건다", s3 == "enabled" and pw3 != pw1 and ops_rows(cluster, "SELECT 1") == [(1,)], s3)


def mutated_folder(tmp, replacements):
    folder = tmp / "mig"
    folder.mkdir()
    for p in migrate.MIGRATIONS.glob("*.sql"):
        shutil.copy(p, folder)
    target = folder / MIGRATION_0003
    text = target.read_text(encoding="utf-8")
    for find, repl in replacements:
        if find is None:
            text += "\n" + repl + "\n"
        else:
            if find not in text:
                raise RuntimeError(f"변이가 맞는 자리를 못 찾았다: {find!r} — 0003 본문이 바뀌었으면 변이 목록도 고친다")
            text = text.replace(find, repl, 1)
    target.write_text(text, encoding="utf-8")
    return folder


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    full = "--mutations" in argv
    try:
        pg_bin("pg_ctl")
        import psycopg  # noqa: F401
    except (DbError, ImportError) as e:
        print(f"건너뜀 — {e}")
        return 0

    d = Path(tempfile.mkdtemp(prefix="radar-roles-test-"))
    clusters, results, failed = [], [], []

    def note(name, ok, info=""):
        results.append((name, ok))
        print(f"  {'ok  ' if ok else 'FAIL'} {name}" + ("" if ok else f" — {info}"))

    try:
        print("정상 실행")
        c = build(d / "normal" / "pg", stage_checks=note)
        clusters.append(c)
        stage_after(c, note)
        # ensure를 되풀이한 뒤(비밀번호가 바뀐 뒤)에도 같은 검사가 돈다
        for name, ok, info in run_checks(c):
            note(name, ok, info)
        c.stop()

        todo = MUTATIONS if full else MUTATIONS[:DEFAULT_MUTATIONS]
        print(f"변이 {len(todo)}개 — 망가뜨린 0003에서 run_checks가 하나라도 실패해야 한다")
        for i, (name, repl) in enumerate(todo, 1):
            tmp = d / f"m{i}"
            tmp.mkdir()
            try:
                mc = build(tmp / "pg", folder=mutated_folder(tmp, repl))
                clusters.append(mc)
                bad = [n for n, ok, _ in run_checks(mc) if not ok]
                mc.stop()
            except Exception as e:  # noqa: BLE001 — 변이 때문에 단계가 못 끝나도 「잡힌」 것이 아니라 하니스 오류로 센다
                print(f"  하니스 오류: {name} — {type(e).__name__}: {first_line(e)}")
                traceback.print_exc()
                bad = []
                failed.append(f"{name} (하니스 오류)")
                continue
            if bad:
                print(f"  잡힘: {name} → {' · '.join(bad)}")
            else:
                print(f"  못 잡음: {name}")
                failed.append(name)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        failed.append("하니스 오류")
    finally:
        for cl in clusters:
            try:
                cl.stop()
            except Exception:  # noqa: BLE001
                pass
        shutil.rmtree(d, ignore_errors=True)

    ok = sum(1 for _, o in results if o)
    print(f"{ok}/{len(results)} 통과")
    if failed:
        print("못 잡은 변이 · 하니스 오류: " + " · ".join(failed))
    return 0 if ok == len(results) and results and not failed else 1


if __name__ == "__main__":
    sys.exit(main())
