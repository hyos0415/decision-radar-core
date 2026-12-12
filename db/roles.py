"""앱 DB의 역할별 계정 — 로그인 단계 (HYO-316, docs/design/db.md §3).

역할 자체와 권한은 마이그레이션이 만든다(`db/migrations/0003_ops_reader_rls.sql` — NOLOGIN · GRANT · RLS). 그 파일은 git에 있고 sha256으로
얼려지므로 비밀번호를 쓰지 않는다. **로그인을 열고 비밀번호를 정하는 것은 이 파일(코드)이 한다.**

  <데이터 폴더>/pg/roles.json   {"ops_reader": "<비밀번호>"} (0600) — local.json과 같은 폴더 · 같은 권한 방식

- `ensure_ops_reader(cluster)`: 마이그레이션 뒤에 부른다. 되풀이해도 안전하다 — 파일이 있고 역할이 이미 로그인 가능하면 비밀번호를 바꾸지 않는다.
  파일이 없어졌으면 새 비밀번호를 정해 다시 건다.
- `ops_reader_url(cluster)`: 운영 읽기 계정의 접속 주소.

**보호 장치가 아닌 것**: 이 함수가 거는 `default_transaction_read_only = on` · `statement_timeout`은 실수를 막는 편의일 뿐이다 — 그 접속의 세션이
`SET`으로 끌 수 있다. 실제 경계는 마이그레이션의 GRANT(radar.runs SELECT 하나)와 RLS(detect · revisit 행만)다. `db/test_roles.py`가 설정을 끈 뒤에도
막히는지 본다.

비밀번호는 로그 · 오류 메시지에 싣지 않는다. (Postgres는 오류 난 `ALTER ROLE ... PASSWORD '…'` 문장을 서버 로그 `server.log`에 남길 수 있다 —
그 파일도 같은 폴더 · 같은 계정 소유다.)
"""
import json
import secrets
from pathlib import Path
from urllib.parse import quote

from db.local import DbError, LocalCluster, _write_private
from db.migrate import connect

OPS_READER = "ops_reader"
ROLES_FILE = "roles.json"
OPS_STATEMENT_TIMEOUT = "5s"


def _roles_path(cluster: LocalCluster) -> Path:
    return cluster.root / ROLES_FILE


def _read_roles(cluster):
    """{역할: 비밀번호} — 파일이 없거나 깨졌으면 빈 것."""
    try:
        data = json.loads(_roles_path(cluster).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, str) and v} if isinstance(data, dict) else {}


def _lit(s):
    # CREATE/ALTER ROLE ... PASSWORD는 파라미터를 못 받는다 — 우리가 만든 urlsafe 문자열만 오므로 따옴표만 겹쳐 쓴다
    return "'" + s.replace("'", "''") + "'"


def ensure_ops_reader(cluster: LocalCluster):
    """ops_reader를 로그인 가능하게 한다. 돌려주는 값: "enabled"(이번에 열었다) · "unchanged"(이미 열려 있어 비밀번호도 그대로)."""
    with connect(cluster.url(), autocommit=True) as conn:
        row = conn.execute("SELECT rolcanlogin FROM pg_roles WHERE rolname = %s", (OPS_READER,)).fetchone()
        if row is None:
            raise DbError(f"{OPS_READER} 역할이 없다 — 마이그레이션(0003_ops_reader_rls)을 먼저 적용한다")
        pws = _read_roles(cluster)
        if row[0] and OPS_READER in pws:
            state = "unchanged"
        else:
            pw = pws.get(OPS_READER) or secrets.token_urlsafe(18)
            # 파일을 먼저 쓴다 — ALTER 뒤에 죽어도 비밀번호를 잃지 않는다
            _write_private(_roles_path(cluster), json.dumps({**pws, OPS_READER: pw}, indent=2) + "\n")
            conn.execute(f'ALTER ROLE "{OPS_READER}" LOGIN PASSWORD ' + _lit(pw))
            state = "enabled"
        # 편의 설정 — 보호 장치가 아니다(위 머리말). 되풀이해도 같은 값
        conn.execute(f'ALTER ROLE "{OPS_READER}" SET default_transaction_read_only = on')
        conn.execute(f'ALTER ROLE "{OPS_READER}" SET statement_timeout = \'{OPS_STATEMENT_TIMEOUT}\'')
    return state


def ops_reader_url(cluster: LocalCluster):
    pw = _read_roles(cluster).get(OPS_READER)
    if not pw:
        raise DbError(f"{_roles_path(cluster)}에 {OPS_READER} 비밀번호가 없다 — ensure_ops_reader를 먼저 부른다")
    c = cluster.conf()
    return f"postgresql://{OPS_READER}:{quote(pw, safe='')}@127.0.0.1:{c['port']}/{quote(c['database'], safe='')}"
