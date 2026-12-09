"""앱 DB 켜고 끄기 (HYO-309) — server.serve가 uvicorn 앞뒤로 부른다. 층 자체는 레포 `db/` (docs/design/db.md).

env (기본은 꺼짐 — 지금 동작 그대로. 쓰는 곳이 생기는 일 2에서 실사용 기본을 켠다):
  RADAR_DB=local     데이터 폴더 아래 `pg/`의 로컬 클러스터를 켜고(없으면 만들고), 백엔드가 끝날 때 끈다
  RADAR_DB_URL=…     이미 떠 있는 서버에 붙기만 한다 — 켜고 끄지 않는다. RADAR_DB=local과 같이 주면 거부
  둘 다 없거나 RADAR_DB=off   DB 없음
어느 쪽이든 시작 때 마이그레이션을 적용한다. 실패하면 백엔드가 뜨지 않는다(반쯤 된 DB로 돌지 않게).
"""
import os
from dataclasses import dataclass
from typing import Optional

from db import migrate
from db.local import DbError, LocalCluster


@dataclass
class AppDb:
    url: str
    cluster: Optional[LocalCluster]  # None = 밖의 서버 (켜고 끄지 않는다)
    state: str                       # created · started · reused · external
    applied: list

    def line(self):
        where = f"로컬 Postgres {self.cluster.describe()['version']} 127.0.0.1:{self.cluster.conf()['port']} ({self.cluster.root})" if self.cluster else "밖의 서버(RADAR_DB_URL)"
        how = {"created": "새로 만들어 켬", "started": "켬", "reused": "남은 서버를 그대로 씀", "external": "붙기만 함"}[self.state]
        return f"DB — {where} · {how} · 마이그레이션 " + (", ".join(self.applied) if self.applied else "최신")


def mode(env=None):
    env = os.environ if env is None else env
    m, url = env.get("RADAR_DB", "").strip().lower(), env.get("RADAR_DB_URL", "").strip()
    if m not in ("", "off", "local"):
        raise DbError(f"RADAR_DB={m}는 모르는 값이다 — local · off")
    if m == "local" and url:
        raise DbError("RADAR_DB=local과 RADAR_DB_URL을 같이 줬다 — 하나만")
    if m == "off":
        return None
    return "local" if m == "local" else ("external" if url else None)


def start(data_dir, env=None) -> Optional[AppDb]:
    env = os.environ if env is None else env
    m = mode(env)
    if m is None:
        return None
    cluster = None
    if m == "local":
        cluster = LocalCluster(os.path.join(data_dir, "pg"), env=env)
        state, url = cluster.start(), cluster.url()
    else:
        state, url = "external", env["RADAR_DB_URL"].strip()
    try:
        with migrate.connect(url) as conn:
            applied = migrate.apply(conn)
    except migrate.MigrationError as e:
        stop(AppDb(url, cluster, state, []))
        raise DbError(f"마이그레이션 실패: {e}") from None
    except Exception as e:  # noqa: BLE001 — 접속 실패(psycopg.OperationalError 등)도 한 줄로
        stop(AppDb(url, cluster, state, []))
        raise DbError(f"DB에 붙지 못했다: {str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__}") from None
    return AppDb(url, cluster, state, applied)


def stop(db: Optional[AppDb]):
    """로컬 클러스터만 끈다. 밖의 서버는 건드리지 않는다. 돌려주는 값: 껐나."""
    if db is None or db.cluster is None:
        return False
    return db.cluster.stop()
