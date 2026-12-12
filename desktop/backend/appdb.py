"""앱 DB 켜고 끄기 (HYO-309 · HYO-310) — server.main이 RadarService보다 먼저 부르고, serve가 끝날 때 끈다. 층 자체는 레포 `db/` (docs/design/db.md).

env:
  RADAR_DB=local     데이터 폴더 아래 `pg/`의 로컬 클러스터를 켜고(없으면 만들고), 백엔드가 끝날 때 끈다
  RADAR_DB_URL=…     이미 떠 있는 서버에 붙기만 한다 — 켜고 끄지 않는다. RADAR_DB=local과 같이 주면 거부
  RADAR_DB=off       DB 없음 (파일 저장소)
  아무것도 없으면    **실사용 모드는 local**(HYO-310), 스텁 · 데모는 DB 없음
어느 쪽이든 시작 때 마이그레이션을 적용하고, 로컬 클러스터면 곧바로 운영 읽기 계정 ops_reader의 로그인을 연다(db/roles.py, HYO-316 — 밖의 서버는 그 서버의 역할이 우리 몫이 아니라 건너뛰고 한 줄로 알린다). 처음이면 파일(runs · events · jobs)을 한 번 가져온다(db/app_state.import_files).
하나라도 실패하면 백엔드가 뜨지 않는다(반쯤 된 DB로 돌지 않게).

되돌리기: `.venv/bin/python desktop/backend/appdb.py export --out <폴더> [--data-dir ~/.decision-radar]` — DB 내용을 예전 파일 모양으로.
  앱을 끈 뒤 그 파일들을 데이터 폴더에 두고 `RADAR_DB=off`로 켠다.
"""
import argparse
import os
import sys
from dataclasses import dataclass, field
from typing import Optional

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

from db import app_state, migrate, roles  # noqa: E402
from db.local import DbError, LocalCluster  # noqa: E402


@dataclass
class AppDb:
    url: str
    cluster: Optional[LocalCluster]  # None = 밖의 서버 (켜고 끄지 않는다)
    state: str                       # created · started · reused · external
    applied: list
    store: Optional[app_state.PgStore] = None
    imported: list = field(default_factory=list)
    ops_reader: str = "skipped"      # enabled · unchanged(운영 읽기 계정 — 로컬 클러스터만) · skipped(밖의 서버라 건너뜀)

    def line(self):
        where = f"로컬 Postgres {self.cluster.describe()['version']} 127.0.0.1:{self.cluster.conf()['port']} ({self.cluster.root})" if self.cluster else "밖의 서버(RADAR_DB_URL)"
        how = {"created": "새로 만들어 켬", "started": "켬", "reused": "남은 서버를 그대로 씀", "external": "붙기만 함"}[self.state]
        out = f"DB — {where} · {how} · 마이그레이션 " + (", ".join(self.applied) if self.applied else "최신")
        out += ("\n  운영 읽기 계정 ops_reader " + ("로그인을 열었다" if self.ops_reader == "enabled" else "준비돼 있다")
                if self.ops_reader != "skipped" else "\n  운영 읽기 계정 단계는 건너뜀 — 밖의 서버(RADAR_DB_URL)의 역할은 우리 몫이 아니다")
        for x in self.imported:
            out += (f"\n  가져옴: {x['source']} {x['rows']}행" + (f" (읽을 수 없는 줄 {x['skipped']} 건너뜀)" if x["skipped"] else "")
                    if x["state"] == "imported" else f"\n  가져왔던 원본을 옮김: {x['source']}") + f" → 원본 {x['backup']}"
        return out


def mode(env=None, real=False):
    env = os.environ if env is None else env
    m, url = env.get("RADAR_DB", "").strip().lower(), env.get("RADAR_DB_URL", "").strip()
    if m not in ("", "off", "local"):
        raise DbError(f"RADAR_DB={m}는 모르는 값이다 — local · off")
    if m == "local" and url:
        raise DbError("RADAR_DB=local과 RADAR_DB_URL을 같이 줬다 — 하나만")
    if m == "off":
        return None
    if m == "local":
        return "local"
    if url:
        return "external"
    return "local" if real else None


def start(data_dir, env=None, real=False) -> Optional[AppDb]:
    env = os.environ if env is None else env
    m = mode(env, real)
    if m is None:
        return None
    cluster = None
    if m == "local":
        cluster = LocalCluster(os.path.join(data_dir, "pg"), env=env)
        state, url = cluster.start(), cluster.url()
    else:
        state, url = "external", env["RADAR_DB_URL"].strip()
    db = AppDb(url, cluster, state, [])
    try:
        with migrate.connect(url) as conn:
            db.applied = migrate.apply(conn)
            if cluster is not None:  # 밖의 서버(RADAR_DB_URL)의 역할은 우리 몫이 아니다 — 건너뛴다
                db.ops_reader = roles.ensure_ops_reader(cluster)
            db.imported = app_state.import_files(conn, data_dir)
    except migrate.MigrationError as e:
        stop(db)
        raise DbError(f"마이그레이션 실패: {e}") from None
    except app_state.StateError as e:
        stop(db)
        raise DbError(f"파일 가져오기 실패: {e}") from None
    except DbError:
        stop(db)
        raise
    except Exception as e:  # noqa: BLE001 — 접속 실패(psycopg.OperationalError 등)도 한 줄로
        stop(db)
        raise DbError(f"DB에 붙지 못했다: {str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__}") from None
    db.store = app_state.PgStore(url)
    return db


def stop(db: Optional[AppDb]):
    """저장소 접속을 닫고, 로컬 클러스터만 끈다. 밖의 서버는 건드리지 않는다. 돌려주는 값: 서버를 껐나."""
    if db is None:
        return False
    if db.store is not None:
        db.store.close()
    if db.cluster is None:
        return False
    return db.cluster.stop()


def main(argv=None):
    ap = argparse.ArgumentParser(prog="appdb.py")
    ap.add_argument("cmd", choices=["export"])
    ap.add_argument("--out", required=True, help="파일을 쓸 폴더 (이미 있는 파일은 덮지 않는다)")
    ap.add_argument("--data-dir", default=os.environ.get("RADAR_APP_DATA") or os.path.expanduser("~/.decision-radar"))
    a = ap.parse_args(argv)
    c = LocalCluster(os.path.join(a.data_dir, "pg"))
    if not c.initialized():
        sys.exit(f"{c.root}에 DB가 없다")
    was_running = c.running()
    try:
        c.start()
        store = app_state.PgStore(c.url())
        try:
            n = app_state.export_files(store, a.out)
        finally:
            store.close()
    except (DbError, app_state.StateError) as e:
        sys.exit(str(e))
    finally:
        if not was_running:
            c.stop()  # 앱이 켜 둔 서버는 그대로 둔다
    print(" · ".join(f"{k} {v}행" for k, v in n.items()) + f" → {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
