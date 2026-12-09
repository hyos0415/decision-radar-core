"""로컬 Postgres 클러스터 — 앱이 켜고 끈다 (HYO-309, docs/design/db.md §2).

규칙(HYO-301 댓글 12/09): **DB에 쓰는 것은 앱 하나**다. 화 16:00 사슬은 git · 파일에만 쓴다. 그래서
Postgres 수명 = 앱 수명 — 백엔드가 시작할 때 켜고 끝날 때 끈다. 「누가 아직 쓰나」를 셀 필요가 없다.
앱이 죽어 남은 서버는 다음 시작 때 그대로 쓴다(`start`가 「재사용」으로 돌려준다).

  <데이터 폴더>/pg/
    local.json   포트 · 관리자 계정 · 비밀번호 · DB 이름 (0600) — initdb보다 먼저 쓴다: 비밀번호를 잃지 않게
    data/        PGDATA
    server.log   서버 로그 (pg_ctl -l)

- localhost TCP만(`listen_addresses = '127.0.0.1'`) · 유닉스 소켓 끔 · 로컬에서도 비밀번호(scram-sha-256) — B → C로 옮길 때
  접속 방식이 바뀌지 않게 (HYO-301 견적 「B에서 지킬 것」)
- 포트는 처음 만들 때 빈 포트를 골라 `local.json` · `postgresql.conf`에 박는다. 기본 5432를 쓰지 않는다(다른 Postgres와 안 부딪히게)
- 바이너리: `RADAR_PG_BIN`(폴더) > PATH > Homebrew `postgresql@19`

명령줄 (사람이 들여다볼 때):
  .venv/bin/python -m db.local status [--data-dir ~/.decision-radar]
  .venv/bin/python -m db.local start|stop|url [--data-dir …]
"""
import argparse
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

ADMIN = "radar_admin"
DATABASE = "radar"
HOMEBREW_BIN = ("/opt/homebrew/opt/postgresql@19/bin", "/usr/local/opt/postgresql@19/bin")
START_TIMEOUT_S = 30


class DbError(Exception):
    """DB를 켜거나 쓸 수 없다 — 메시지 한 줄이 사람에게 그대로 보인다."""


def pg_bin(name, env=None):
    env = os.environ if env is None else env
    d = env.get("RADAR_PG_BIN")
    if d:
        p = Path(d) / name
        if p.is_file():
            return str(p)
        raise DbError(f"RADAR_PG_BIN={d}에 {name}이 없다")
    found = shutil.which(name)
    if found:
        return found
    for d in HOMEBREW_BIN:
        p = Path(d) / name
        if p.is_file():
            return str(p)
    raise DbError(f"Postgres 실행 파일 {name}을 찾지 못했다 — `brew install postgresql@19` 또는 RADAR_PG_BIN=<bin 폴더>")


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def port_in_use(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


class LocalCluster:
    def __init__(self, root, env=None):
        self.root = Path(root)
        self.data = self.root / "data"
        self.conf_path = self.root / "local.json"
        self.log = self.root / "server.log"
        self.env = os.environ if env is None else env

    # --- 상태 ---
    def initialized(self):
        return (self.data / "PG_VERSION").is_file()

    def conf(self):
        try:
            return json.loads(self.conf_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise DbError(f"{self.conf_path}가 없다 — 클러스터가 아직 없거나 반쯤 만들어졌다") from None

    def running(self):
        if not self.initialized():
            return False
        r = self._pg_ctl("status", check=False)
        return r.returncode == 0

    def url(self, database=DATABASE):
        c = self.conf()
        return f"postgresql://{quote(c['user'], safe='')}:{quote(c['password'], safe='')}@127.0.0.1:{c['port']}/{quote(database, safe='')}"

    def describe(self):
        if not self.initialized():
            return {"root": str(self.root), "initialized": False, "running": False}
        c = self.conf()
        return {"root": str(self.root), "initialized": True, "running": self.running(), "port": c["port"],
                "user": c["user"], "database": c["database"], "version": (self.data / "PG_VERSION").read_text().strip()}

    # --- 수명 ---
    def ensure_init(self):
        """없으면 만든다. 이미 있으면 아무것도 안 한다. 돌려주는 값: 새로 만들었나."""
        if self.initialized():
            self.conf()  # 비밀번호 파일이 없으면 여기서 멈춘다 — 접속할 길이 없다
            return False
        if self.data.exists() and any(self.data.iterdir()):
            raise DbError(f"{self.data}가 비어 있지 않은데 Postgres 클러스터가 아니다 — 손으로 확인한다")
        self.root.mkdir(parents=True, exist_ok=True)
        conf = {"port": free_port(), "user": ADMIN, "password": secrets.token_urlsafe(24), "database": DATABASE}
        _write_private(self.conf_path, json.dumps(conf, indent=2) + "\n")
        pwfile = self.root / ".initdb-pw"
        _write_private(pwfile, conf["password"] + "\n")
        try:
            r = subprocess.run([pg_bin("initdb", self.env), "-D", str(self.data), "-U", ADMIN, f"--pwfile={pwfile}",
                                "--auth=scram-sha-256", "-E", "UTF8", "--no-locale", "--no-instructions"],
                               capture_output=True, text=True)
        finally:
            pwfile.unlink(missing_ok=True)
        if r.returncode != 0:
            raise DbError(f"initdb 실패: {_tail(r.stderr or r.stdout)}")
        with open(self.data / "postgresql.conf", "a", encoding="utf-8") as f:
            f.write("\n# Decision Radar (db/local.py, HYO-309) — localhost TCP만 · 소켓 없음 · 포트 고정\n"
                    f"listen_addresses = '127.0.0.1'\nport = {conf['port']}\nunix_socket_directories = ''\n")
        return True

    def start(self):
        """켠다. 돌려주는 값: "created"(새로 만들어 켬) · "started"(있던 것을 켬) · "reused"(이미 돌고 있었다 — 앱이 죽어 남은 서버)."""
        created = self.ensure_init()
        if self.running():
            state = "reused"
        else:
            port = self.conf()["port"]
            if port_in_use(port):
                raise DbError(f"포트 {port}를 다른 프로그램이 쓰고 있다 — {self.data}의 서버가 아니다")
            r = self._pg_ctl("start", "-l", str(self.log), "-t", str(START_TIMEOUT_S), check=False)
            if r.returncode != 0:
                raise DbError(f"Postgres를 켜지 못했다: {_tail(r.stderr or r.stdout)} · 로그 {self.log}: {_tail(_read(self.log))}")
            state = "created" if created else "started"
        self._ensure_database()
        return state

    def stop(self):
        """끈다. 돌려주는 값: 돌고 있던 것을 껐나."""
        if not self.running():
            return False
        r = self._pg_ctl("stop", "-m", "fast", "-t", str(START_TIMEOUT_S), check=False)
        if r.returncode != 0:
            raise DbError(f"Postgres를 끄지 못했다: {_tail(r.stderr or r.stdout)}")
        return True

    # --- 안 ---
    def _pg_ctl(self, *args, check=True):
        cmd = [pg_bin("pg_ctl", self.env), "-D", str(self.data), "-w", "-s", *args]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if check and r.returncode != 0:
            raise DbError(f"pg_ctl {args[0]} 실패: {_tail(r.stderr or r.stdout)}")
        return r

    def _ensure_database(self):
        from db.migrate import connect
        with connect(self.url("postgres"), autocommit=True) as conn:
            if conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (DATABASE,)).fetchone() is None:
                conn.execute(f'CREATE DATABASE "{DATABASE}"')


def _write_private(path, text):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)


def _read(path):
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return ""


def _tail(text, n=3):
    lines = [x for x in (text or "").strip().splitlines() if x.strip()]
    return " / ".join(lines[-n:]) or "(출력 없음)"


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m db.local")
    ap.add_argument("cmd", choices=["status", "start", "stop", "url"])
    ap.add_argument("--data-dir", default=os.environ.get("RADAR_APP_DATA") or os.path.expanduser("~/.decision-radar"),
                    help="앱 데이터 폴더 (그 아래 pg/) — 기본 RADAR_APP_DATA > ~/.decision-radar")
    a = ap.parse_args(argv)
    c = LocalCluster(Path(a.data_dir) / "pg")
    try:
        if a.cmd == "status":
            print(json.dumps(c.describe(), ensure_ascii=False, indent=2))
        elif a.cmd == "start":
            print(c.start())
        elif a.cmd == "stop":
            print("껐다" if c.stop() else "돌고 있지 않았다")
        else:
            print(c.url())
    except DbError as e:
        sys.exit(str(e))
    return 0


if __name__ == "__main__":
    sys.exit(main())
