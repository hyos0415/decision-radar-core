"""앱 DB 층 회귀 (HYO-309) — 임시 폴더에 진짜 Postgres 클러스터를 만들어 본다. 네트워크 · 모델 없음, localhost만.

  .venv/bin/python db/test_db.py     # Postgres 바이너리(brew postgresql@19 또는 RADAR_PG_BIN) + psycopg 필요. 없으면 건너뜀(0)

보는 것:
- 만들기: 비밀번호 파일 0600 · localhost TCP만 · 소켓 없음 · 틀린 비밀번호는 거부(로컬에서도 비밀번호)
- 마이그레이션: 두 번 돌려도 한 번 · 적용한 파일이 바뀌거나 사라지면 아무것도 안 하고 멈춤 · 이름 규칙 · 번호 중복
- 수명: 끄고 켜기 · 앱이 죽어 남은 서버 재사용 · 서버가 죽어 남은 postmaster.pid에서 다시 켜기(데이터 그대로)
- appdb env: 마이그레이션 직후 ops_reader 로그인(HYO-316, 로컬만 — 밖의 서버는 건너뜀) · 기본 꺼짐 · local과 URL 같이 주면 거부 · 밖의 서버는 끄지 않는다 · 못 붙으면 한 줄 오류
- 백엔드: `RADAR_DB=local`로 server.py를 띄우면 DB가 켜지고, SIGTERM으로 끄면 DB도 꺼진다
"""
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import traceback
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "desktop" / "backend"))

from db import migrate  # noqa: E402
from db.local import DbError, LocalCluster, free_port, pg_bin  # noqa: E402


def wait_until(cond, timeout=20):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.2)
    return False


def main():
    try:
        pg_bin("pg_ctl")
        import psycopg  # noqa: F401
    except (DbError, ImportError) as e:
        print(f"건너뜀 — {e}")
        return 0
    import appdb

    ok, names = 0, []

    def check(name, cond, info=""):
        nonlocal ok
        names.append(name)
        print(f"  {'ok  ' if cond else 'FAIL'} {name}" + ("" if cond else f" — {info}"))
        ok += bool(cond)

    d = Path(tempfile.mkdtemp(prefix="radar-db-test-"))
    clusters = []
    try:
        # --- 만들기 ---
        c = LocalCluster(d / "a" / "pg")
        clusters.append(c)
        check("처음 start = created", c.start() == "created")
        mode = stat.S_IMODE(os.stat(c.conf_path).st_mode)
        check("local.json 0600 · 비밀번호 임시 파일 안 남김", mode == 0o600 and not (c.root / ".initdb-pw").exists(), oct(mode))
        with migrate.connect(c.url()) as conn:
            show = {k: conn.execute(f"SHOW {k}").fetchone()[0] for k in ("listen_addresses", "unix_socket_directories", "password_encryption")}
        check("localhost TCP만 · 소켓 없음 · scram", show == {"listen_addresses": "127.0.0.1", "unix_socket_directories": "", "password_encryption": "scram-sha-256"}, show)
        bad = c.url().replace(c.conf()["password"], "wrong")
        try:
            migrate.connect(bad).close()
            refused = False
        except Exception as e:  # noqa: BLE001
            refused = "password authentication failed" in str(e)
        check("틀린 비밀번호는 거부 (로컬에서도 비밀번호)", refused)

        # --- 마이그레이션 ---
        with migrate.connect(c.url()) as conn:
            first, second = migrate.apply(conn), migrate.apply(conn)
            schema = conn.execute("SELECT 1 FROM pg_namespace WHERE nspname = 'radar'").fetchone()
            rows = conn.execute("SELECT version, sha256 FROM public.schema_migrations").fetchall()
        real = migrate.files()  # 레포의 마이그레이션 전부 — 시험용 파일은 9000번대
        check("두 번 돌려도 한 번 · radar 스키마", first == [n for _, n, _, _ in real] and second == [] and schema is not None, (first, second))
        check("기록에 sha256", sorted(rows) == [(v, h) for v, _, h, _ in real], rows)

        mig = d / "mig"
        mig.mkdir()
        for p in migrate.MIGRATIONS.glob("*.sql"):
            shutil.copy(p, mig)
        (mig / "9002_t.sql").write_text("CREATE TABLE radar.t (x int);\n", encoding="utf-8")
        with migrate.connect(c.url()) as conn:
            check("새 번호만 적용", migrate.apply(conn, mig) == ["9002_t.sql"])
        (mig / "0001_radar_schema.sql").write_text("-- 고침\nCREATE SCHEMA radar;\n", encoding="utf-8")
        (mig / "9003_u.sql").write_text("CREATE TABLE radar.u (x int);\n", encoding="utf-8")
        with migrate.connect(c.url()) as conn:
            try:
                migrate.apply(conn, mig)
                err = ""
            except migrate.MigrationError as e:
                err = str(e)
            u = conn.execute("SELECT to_regclass('radar.u')").fetchone()[0]
        check("적용한 파일이 바뀌면 멈춤 · 뒤 번호도 안 함", "내용이 바뀌었다" in err and u is None, (err, u))
        shutil.copy(migrate.MIGRATIONS / "0001_radar_schema.sql", mig)
        (mig / "9002_t.sql").unlink()
        with migrate.connect(c.url()) as conn:
            try:
                migrate.apply(conn, mig)
                err = ""
            except migrate.MigrationError as e:
                err = str(e)
        check("적용한 파일이 사라지면 멈춤", "파일이 없다" in err and "9002_t.sql" in err, err)
        for bad_name, body in (("1_x.sql", "x"), ("0004_X.sql", "x")):
            m2 = d / f"bad-{bad_name}"
            m2.mkdir()
            (m2 / bad_name).write_text(body, encoding="utf-8")
            try:
                migrate.files(m2)
                err = ""
            except migrate.MigrationError as e:
                err = str(e)
            check(f"이름 규칙 위반 거부 ({bad_name})", "이름 규칙" in err, err)
        m3 = d / "dup"
        m3.mkdir()
        (m3 / "0001_a.sql").write_text("", encoding="utf-8")
        (m3 / "0001_b.sql").write_text("", encoding="utf-8")
        try:
            migrate.files(m3)
            err = ""
        except migrate.MigrationError as e:
            err = str(e)
        check("번호 중복 거부", "번호 0001이 둘" in err, err)

        # --- 수명 ---
        check("앱이 죽어 남은 서버 = reused (새 객체로 start)", LocalCluster(c.root).start() == "reused")
        check("stop → 꺼짐 · 다시 stop은 False", c.stop() is True and not c.running() and c.stop() is False)
        check("다시 start = started", c.start() == "started")
        pid = int((c.data / "postmaster.pid").read_text().splitlines()[0])
        os.kill(pid, signal.SIGKILL)
        check("서버를 죽이면 running False", wait_until(lambda: not c.running()))
        st = c.start()
        with migrate.connect(c.url()) as conn:
            kept = conn.execute("SELECT count(*) FROM public.schema_migrations").fetchone()[0]
        check("죽은 서버의 pid 파일에서 다시 켜기 · 데이터 그대로", st == "started" and kept == len(real) + 1, (st, kept))
        c.stop()

        # --- appdb env ---
        check("기본 꺼짐", appdb.mode({}) is None and appdb.mode({"RADAR_DB": "off", "RADAR_DB_URL": "x"}) is None)
        for env, frag in (({"RADAR_DB": "local", "RADAR_DB_URL": "postgresql://x"}, "같이"), ({"RADAR_DB": "sqlite"}, "모르는 값")):
            try:
                appdb.mode(env)
                err = ""
            except DbError as e:
                err = str(e)
            check(f"거부: {env}", frag in err, err)
        base = {k: v for k, v in os.environ.items() if k not in ("RADAR_DB", "RADAR_DB_URL")}
        db = appdb.start(str(d / "b"), env={**base, "RADAR_DB": "local"})
        clusters.append(db.cluster)
        check("appdb local: 만들고 켜고 마이그레이션", db.state == "created" and db.applied == [n for _, n, _, _ in real] and db.cluster.running() and "새로 만들어 켬" in db.line(), db)
        check("appdb local: 마이그레이션 직후 ops_reader 로그인을 연다 (HYO-316)", db.ops_reader == "enabled" and (db.cluster.root / "roles.json").is_file() and "ops_reader" in db.line(), db.ops_reader)
        ext = appdb.start(str(d / "c"), env={**base, "RADAR_DB_URL": db.url})
        check("appdb external: 역할 단계는 건너뛴다 · 한 줄로 알린다", ext.ops_reader == "skipped" and "건너뜀" in ext.line(), ext.ops_reader)
        check("appdb external: 붙기만 · 마이그레이션 최신 · 끄지 않는다", ext.state == "external" and ext.applied == [] and appdb.stop(ext) is False and db.cluster.running(), ext)
        check("appdb stop: 로컬은 끈다", appdb.stop(db) is True and not db.cluster.running())
        dead = f"postgresql://u:p@127.0.0.1:{free_port()}/radar"
        try:
            appdb.start(str(d / "c"), env={**base, "RADAR_DB_URL": dead})
            err = ""
        except DbError as e:
            err = str(e)
        check("못 붙으면 한 줄 오류", err.startswith("DB에 붙지 못했다") and "\n" not in err, err)

        # --- 백엔드 ---
        data = d / "app"
        port = free_port()
        env = {**base, "RADAR_DB": "local", "RADAR_APP_DATA": str(data), "RADAR_SCHEDULE": "off", "PYTHONIOENCODING": "utf-8"}
        env.pop("RADAR_APP_MODE", None)
        env.pop("RADAR_APP_DEMO", None)
        log = d / "server.out"
        with open(log, "w") as out:
            p = subprocess.Popen([sys.executable, str(REPO / "desktop" / "backend" / "server.py"), "--port", str(port)],
                                 cwd=REPO, env=env, stdout=out, stderr=subprocess.STDOUT)
        bc = LocalCluster(data / "pg")
        clusters.append(bc)

        def healthy():
            try:
                return urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1).status == 200
            except (OSError, ValueError):
                return False
        up = wait_until(healthy, 60)
        check("백엔드가 뜨면 DB가 돈다", up and bc.running(), log.read_text(encoding="utf-8")[-800:])
        p.send_signal(signal.SIGTERM)
        try:
            p.wait(30)
        except subprocess.TimeoutExpired:
            p.kill()
        text = log.read_text(encoding="utf-8")
        check("SIGTERM으로 끄면 DB도 꺼진다", not bc.running() and "DB —" in text and "DB를 껐다" in text, text[-800:])
    except Exception:  # noqa: BLE001
        traceback.print_exc()
    finally:
        for cl in clusters:
            try:
                cl and cl.stop()
            except Exception:  # noqa: BLE001
                pass
        shutil.rmtree(d, ignore_errors=True)
    print(f"{ok}/{len(names)} 통과")
    return 0 if ok == len(names) and names else 1


if __name__ == "__main__":
    sys.exit(main())
