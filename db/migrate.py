"""접속 계층 + 마이그레이션 실행기 (HYO-309, docs/design/db.md §3).

- `connect(url)`: 앱이 DB에 닿는 길은 이것 하나다. 주소는 부르는 쪽이 env(`RADAR_DB_URL`)나 로컬 클러스터(`db.local`)에서 정한다
- `apply(conn)`: `db/migrations/NNNN_이름.sql`을 번호 순서로, 아직 안 한 것만, 파일마다 트랜잭션 하나로 적용한다
  - 적용 기록은 `public.schema_migrations`(번호 · 이름 · sha256 · 시각)
  - **적용한 파일은 고치지 않는다** — 내용(sha256)이 기록과 다르면 아무것도 적용하지 않고 멈춘다. 바꾸려면 새 번호로 더한다
  - 동시에 둘이 돌면 advisory lock으로 줄 세운다
- ORM · alembic 없음, 표준 SQL만 (HYO-301 견적 「B에서 지킬 것」 — C에서 관리형 Postgres로 옮길 때 그대로 돌게)

  .venv/bin/python -m db.migrate status|apply [--url URL]   # URL 기본 RADAR_DB_URL
"""
import argparse
import hashlib
import os
import re
import sys
from pathlib import Path

MIGRATIONS = Path(__file__).resolve().parent / "migrations"
NAME = re.compile(r"^(\d{4})_[a-z0-9_]+\.sql$")
LOCK_KEY = 0x52414441  # "RADA" — 이 실행기만 쓰는 advisory lock 번호
CONNECT_TIMEOUT_S = 5


class MigrationError(Exception):
    pass


def connect(url, **kw):
    import psycopg  # 필요할 때만 — DB를 안 쓰는 실행(기본)은 psycopg 없이도 돈다
    return psycopg.connect(url, connect_timeout=CONNECT_TIMEOUT_S, **kw)


def files(folder=MIGRATIONS):
    """[(번호, 이름, sha256, SQL)] 번호순. 이름 규칙 · 번호 중복을 검사한다."""
    out, seen = [], {}
    for p in sorted(Path(folder).iterdir()):
        if p.suffix != ".sql":
            continue
        m = NAME.match(p.name)
        if not m:
            raise MigrationError(f"마이그레이션 이름 규칙(NNNN_소문자.sql)에 안 맞는다: {p.name}")
        if m.group(1) in seen:
            raise MigrationError(f"번호 {m.group(1)}이 둘이다: {seen[m.group(1)]} · {p.name}")
        seen[m.group(1)] = p.name
        body = p.read_bytes()
        out.append((m.group(1), p.name, hashlib.sha256(body).hexdigest(), body.decode("utf-8")))
    return out


LEDGER = """CREATE TABLE IF NOT EXISTS public.schema_migrations (
  version    text PRIMARY KEY,
  name       text NOT NULL,
  sha256     text NOT NULL,
  applied_at timestamptz NOT NULL DEFAULT now()
)"""


def applied(conn):
    """{번호: (이름, sha256)} — 기록 표가 없으면 빈 것."""
    exists = conn.execute("SELECT to_regclass('public.schema_migrations') IS NOT NULL").fetchone()[0]
    if not exists:
        return {}
    return {v: (n, h) for v, n, h in conn.execute("SELECT version, name, sha256 FROM public.schema_migrations")}


def plan(conn, folder=MIGRATIONS):
    """적용할 것 [(번호, 이름, sha256, SQL)]. 적용한 파일이 바뀌었거나 사라졌으면 MigrationError."""
    have, todo = applied(conn), []
    on_disk = files(folder)
    disk_versions = {v for v, *_ in on_disk}
    gone = sorted(v for v in have if v not in disk_versions)
    if gone:
        raise MigrationError(f"적용한 마이그레이션 파일이 없다: {', '.join(have[v][0] for v in gone)}")
    for v, name, h, sql in on_disk:
        if v in have:
            if have[v][1] != h:
                raise MigrationError(f"적용한 마이그레이션 {name}의 내용이 바뀌었다 (기록 {have[v][1][:12]} ≠ 파일 {h[:12]}) — 고치지 말고 새 번호로 더한다")
            continue
        todo.append((v, name, h, sql))
    return todo


def apply(conn, folder=MIGRATIONS):
    """아직 안 한 것을 적용하고 적용한 이름 목록을 돌려준다. conn은 autocommit이 아니어야 한다(파일마다 트랜잭션)."""
    if conn.autocommit:
        raise MigrationError("apply는 트랜잭션 접속으로 부른다 (autocommit=False)")
    if conn.info.transaction_status != 0:  # IDLE — 바깥 트랜잭션 안이면 아래 블록이 savepoint가 되어 커밋되지 않는다
        raise MigrationError("apply는 열린 트랜잭션 없이 부른다")
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK_KEY,))
        conn.execute(LEDGER)
        todo = plan(conn, folder)
    done = []
    for v, name, h, sql in todo:
        with conn.transaction():
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK_KEY,))
            if conn.execute("SELECT 1 FROM public.schema_migrations WHERE version = %s", (v,)).fetchone():
                continue  # 다른 실행기가 먼저 했다
            conn.execute(sql)
            conn.execute("INSERT INTO public.schema_migrations (version, name, sha256) VALUES (%s, %s, %s)", (v, name, h))
        done.append(name)
    return done


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m db.migrate")
    ap.add_argument("cmd", choices=["status", "apply"])
    ap.add_argument("--url", default=os.environ.get("RADAR_DB_URL"))
    a = ap.parse_args(argv)
    if not a.url:
        sys.exit("주소가 없다 — --url 또는 RADAR_DB_URL (로컬 클러스터는 `python -m db.local url`)")
    try:
        with connect(a.url) as conn:
            if a.cmd == "apply":
                names = apply(conn)
                print("적용: " + (", ".join(names) if names else "없음 (최신)"))
            else:
                have = applied(conn)
                for v, name, h, _ in files():
                    print(f"{'적용함' if v in have else '안 함 '}  {name}" + ("  ← 내용 바뀜" if v in have and have[v][1] != h else ""))
    except MigrationError as e:
        sys.exit(str(e))
    return 0


if __name__ == "__main__":
    sys.exit(main())
