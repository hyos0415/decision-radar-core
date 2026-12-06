"""구독 사용량 (HYO-271 — `GET /usage` · `POST /usage/refresh`): 5시간 창 · 주간 창의 사용 % 와 리셋 시각을 사이드바에 바로 보인다.

- **모델을 부르지 않는다** (사용량 0). 로그인된 구독 CLI가 스스로 보여 주는 화면·응답만 읽는다 — OAuth 토큰 · 키체인 · 자격 파일은 열지 않고,
  Anthropic · OpenAI 사용량 HTTP 엔드포인트도 앱이 직접 부르지 않는다 (HYO-114 약관 · 토큰 직접 사용 금지)
- claude-cli: `claude`를 의사 터미널(PTY)에 띄워 `/usage`를 치고 화면 글자를 읽는다. 프롬프트는 보내지 않는다. 폴더 신뢰 창이 뜨면
  전용 빈 폴더(`<data>/usage-probe/`)에만 「신뢰」로 답한다. 화면은 CLI가 바꾸면 깨질 수 있다 — 못 읽으면 이유를 그대로 돌려주고 이전 값을 stale로 둔다
- codex-cli: `codex app-server`(stdio JSON-RPC)에 `account/rateLimits/read`를 한 번 묻는다. 계정 이메일 · 계정 id는 담지 않는다
- api 엔진 · 스텁: 읽을 사용량이 없다 (api는 「사용량 정보 없음」 한 줄, 스텁은 아무것도 안 보인다)
- 갱신: 백엔드 시작 · 작업(detect·revisit·capture)이 끝난 뒤 · 30분마다 · 손으로(`POST /usage/refresh`). 백그라운드 스레드 하나, 겹치면 한 번 더 (요청을 막지 않는다)
- 캐시: 메모리 + `<data>/usage.json` — 다시 켜도 마지막 값이 바로 보인다
"""

import json
import os
import re
import select
import subprocess
import sys
import threading
import time
import datetime as dt

import engine_status

USAGE_FILE = "usage.json"
PROBE_DIR = "usage-probe"
INTERVAL = 30 * 60        # 정기 갱신
STALE_AFTER = 45 * 60     # 이 시간보다 묵은 값은 stale
CLAUDE_TIMEOUT = 30       # PTY 읽기 전체 상한 (초)
CODEX_TIMEOUT = 20
SRC_CLAUDE = "claude-usage-screen"
SRC_CODEX = "codex-app-server"
def _app_version():
    """codex app-server에 알릴 앱 버전 — desktop/package.json에서 읽는다(릴리스 때 한 곳만 올리게, HYO-283). 못 읽으면 "0"."""
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "package.json"), encoding="utf-8") as f:
            return str(json.load(f).get("version") or "0")
    except (OSError, ValueError):
        return "0"


APP_VERSION = _app_version()

# PTY 진행 속도 — 테스트는 줄인다
PTY_STEPS = {"trust_wait": 12.0, "quiet": 2.0, "after_type": 1.5, "read": 10.0, "settle": 1.2}

_CUF = re.compile(r"\x1b\[(\d*)C")  # 커서 오른쪽 n칸 — 잉크가 공백 대신 쓴다
_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[()][A-Za-z0-9]|\x1b[@-Z\\-_]")
_PCT = re.compile(r"(\d+(?:\.\d+)?)\s*%")


def strip_ansi(s):
    s = _CUF.sub(lambda m: " " * int(m.group(1) or 1), s)
    return _ANSI.sub("", s).replace("\r", "\n")


def _norm(line):
    return re.sub(r"\s+", "", line).lower()


def _respace(t):
    """공백이 빠진 리셋 문구를 되돌린다 — "Dec9at4am(Asia/Seoul)" → "Dec 9 at 4am (Asia/Seoul)". 멀쩡한 문구는 그대로."""
    t = re.sub(r"([A-Za-z])(\d)", r"\1 \2", t)
    t = re.sub(r"(\d)at(?=\s*\d)", r"\1 at", t)
    t = re.sub(r"\bat(\d)", r"at \1", t)
    return re.sub(r"(?<=\S)\(", " (", t)


def _window(lines, start):
    """start 줄(구역 머리) 다음 줄들에서 % 와 Resets 줄을 읽는다 — 다음 구역 머리에서 멈춘다."""
    pct = reset = None
    for line in lines[start + 1:start + 8]:
        n = _norm(line)
        if n.startswith("current"):
            break
        if pct is None:
            m = _PCT.search(line)
            if m:
                pct = float(m.group(1))
                continue
        if reset is None and n.startswith("resets"):
            t = re.sub(r"^\s*resets\s*", "", line, flags=re.I).strip()
            reset = _respace(t)
    return pct, reset


def parse_claude_usage(raw):
    """`/usage` 화면 글자 → {five_hour, weekly} (ValueError: 못 읽음). 다시 그려진 화면이 섞여 있으면 마지막 것을 읽는다. 공백이 빠진 줄도 받는다."""
    lines = [l for l in strip_ansi(raw).split("\n")]
    last_session = last_week = None
    for i, line in enumerate(lines):
        n = _norm(line)
        if n.startswith("currentsession"):
            last_session = i
        elif n.startswith("currentweek") and "allmodels" in n:
            last_week = i
    if last_session is None and last_week is None:
        raise ValueError("`/usage` 화면에서 사용량 구역(Current session · Current week)을 못 찾았다")
    out = {}
    for key, idx in (("five_hour", last_session), ("weekly", last_week)):
        if idx is None:
            continue
        pct, reset = _window(lines, idx)
        if pct is None:
            continue
        out[key] = {"used_percent": pct, "resets_at": None, "resets_text": reset, "window_minutes": 300 if key == "five_hour" else 10080}
    if not out:
        raise ValueError("`/usage` 화면에서 % 를 못 읽었다")
    return out


def _trust_dialog(raw):
    """폴더 신뢰 창이 떠 있나 — 공백이 빠져도 보게 공백을 지우고 본다."""
    n = _norm(strip_ansi(raw))
    return "itrustthisfolder" in n or "isthisaprojectyoucreated" in n


def _argv(bin_path):
    return engine_status._argv(bin_path)


def read_claude(bin_path, probe_dir, *, steps=None):
    """claude를 PTY에 띄워 `/usage`를 읽는다 → 파싱 결과. 실패하면 RuntimeError(사람 말)."""
    if sys.platform == "win32":
        raise RuntimeError("Windows에서는 아직 읽지 못함")
    if not bin_path or not (os.path.exists(bin_path) or engine_status.shutil.which(bin_path)):
        raise RuntimeError("claude CLI를 못 찾았다")
    import fcntl, pty, signal, struct, termios  # noqa: E401 — 윈도우에서는 없다 (위에서 걸러진다)
    st = {**PTY_STEPS, **(steps or {})}
    os.makedirs(probe_dir, exist_ok=True)
    env = engine_status._env("claude")
    env.update(TERM="xterm-256color", COLUMNS="140", LINES="50")
    argv = [*_argv(bin_path), "--strict-mcp-config", "--setting-sources", "", "--tools", ""]
    pid, fd = pty.fork()
    if pid == 0:  # 자식 — 전용 빈 폴더에서 연다
        try:
            os.chdir(probe_dir)
            os.execvpe(argv[0], argv, env)
        finally:
            os._exit(127)
    buf = []
    last_data = [time.time()]

    def pump(seconds, until=None):
        """seconds 동안 (또는 until(text)가 참이 될 때까지) 읽는다. 자식이 끝나면 False."""
        end = time.time() + seconds
        while time.time() < end:
            r, _, _ = select.select([fd], [], [], 0.1)
            if r:
                try:
                    data = os.read(fd, 65536)
                except OSError:
                    return False
                if not data:
                    return False
                buf.append(data.decode("utf-8", "replace"))
                last_data[0] = time.time()
            if until and until("".join(buf)):
                return True
        return True

    def quiet_for(seconds, limit):
        """첫 출력이 나온 뒤 seconds 동안 조용해질 때까지 (최대 limit초)."""
        end = time.time() + limit
        while time.time() < end and (not buf or time.time() - last_data[0] < seconds):
            if not pump(0.2):
                return False
        return True

    def send(b):
        os.write(fd, b if isinstance(b, bytes) else b.encode())

    def done_text():
        try:
            return parse_claude_usage("".join(buf))
        except ValueError:
            return None

    deadline = time.time() + CLAUDE_TIMEOUT
    try:
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 140, 0, 0))
        # 1. 시작 — 폴더 신뢰 창이 뜨면 전용 폴더에만 「Yes」(아래 화살표 + 엔터). 창이 안 뜨면 화면이 조용해질 때까지
        if not quiet_for(st["quiet"], min(st["trust_wait"], deadline - time.time())):
            raise RuntimeError("claude가 중간에 끝났다 (시작 중)")
        if _trust_dialog("".join(buf)):  # 기본 선택은 「No, exit」 — 화살표로 「Yes」로 옮긴 뒤 엔터. 이 전용 폴더에서만 여기까지 온다
            send("\x1b[B")
            pump(0.4)
            send("\r")
            if not quiet_for(st["quiet"], min(st["trust_wait"], deadline - time.time())):
                raise RuntimeError("claude가 중간에 끝났다 (폴더 신뢰 뒤)")
        # 2. `/usage` 입력 → 잠깐 뒤 엔터
        mark = len(buf)
        send("/usage")
        pump(st["after_type"])
        send("\r")
        # 3. 화면이 나오고 조용해질 때까지
        pump(min(st["read"], deadline - time.time()), until=lambda t: (done_text() or {}).get("weekly") is not None and time.time() - last_data[0] > st["settle"])
        parsed_from = "".join(buf[mark:]) or "".join(buf)
        try:
            return parse_claude_usage(parsed_from)
        except ValueError:
            return parse_claude_usage("".join(buf))
    finally:
        try:
            send("\x1b")
        except OSError:
            pass
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(pid, sig)
            except (OSError, ProcessLookupError):
                try:
                    os.kill(pid, sig)
                except OSError:
                    pass
            t0 = time.time()
            while time.time() - t0 < 1.5:
                try:
                    if os.waitpid(pid, os.WNOHANG)[0]:
                        break
                except ChildProcessError:
                    break
                time.sleep(0.05)
            else:
                continue
            break
        try:
            os.close(fd)
        except OSError:
            pass


def read_codex(bin_path, *, timeout=CODEX_TIMEOUT):
    """`codex app-server`에 `account/rateLimits/read`를 묻는다 → {five_hour, weekly, plan}. 실패하면 RuntimeError."""
    if not bin_path or not (os.path.exists(bin_path) or engine_status.shutil.which(bin_path)):
        raise RuntimeError("codex CLI를 못 찾았다")
    try:
        p = subprocess.Popen([*_argv(bin_path), "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             text=True, encoding="utf-8", errors="replace", env=engine_status._env("codex"))
    except OSError as e:
        raise RuntimeError(f"codex를 못 띄웠다: {e}")
    import queue
    lines = queue.Queue()

    def reader():
        try:
            for line in p.stdout:
                lines.put(line)
        except (OSError, ValueError):
            pass
        lines.put(None)

    threading.Thread(target=reader, daemon=True).start()
    try:
        for msg in ({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                     "params": {"clientInfo": {"name": "decision-radar", "title": "Decision Radar", "version": APP_VERSION}}},
                    {"jsonrpc": "2.0", "method": "initialized"},
                    {"jsonrpc": "2.0", "id": 2, "method": "account/rateLimits/read", "params": {}}):
            p.stdin.write(json.dumps(msg) + "\n")
            p.stdin.flush()
        end = time.time() + timeout
        while True:
            try:
                line = lines.get(timeout=max(0.05, end - time.time()))
            except queue.Empty:
                raise RuntimeError(f"{timeout}초 안에 답이 없다")
            if line is None:
                raise RuntimeError("codex app-server가 답 없이 끝났다")
            try:
                o = json.loads(line)
            except ValueError:
                continue
            if o.get("id") != 2:
                continue
            if o.get("error"):
                raise RuntimeError(f"codex가 거절했다: {str(o['error'].get('message') if isinstance(o['error'], dict) else o['error'])[:120]}")
            return parse_codex_limits(o.get("result"))
    except (BrokenPipeError, OSError) as e:
        raise RuntimeError(f"codex와 통신 실패: {e}")
    finally:
        try:
            p.stdin.close()
        except OSError:
            pass
        p.terminate()
        try:
            p.wait(timeout=3)
        except subprocess.TimeoutExpired:
            p.kill()


def _codex_window(w, default_minutes):
    if not isinstance(w, dict) or not isinstance(w.get("usedPercent"), (int, float)):
        return None
    ts = w.get("resetsAt")
    at = dt.datetime.fromtimestamp(ts, dt.timezone.utc).isoformat(timespec="seconds") if isinstance(ts, (int, float)) else None
    return {"used_percent": float(w["usedPercent"]), "resets_at": at, "resets_text": None,
            "window_minutes": w.get("windowDurationMins") if isinstance(w.get("windowDurationMins"), int) else default_minutes}


def parse_codex_limits(result):
    """`account/rateLimits/read`의 result → {five_hour, weekly, plan}. 창 길이(300분·10080분)로 짝짓고, 없으면 primary=5시간 · secondary=주간."""
    rl = (result or {}).get("rateLimits") if isinstance(result, dict) else None
    if not isinstance(rl, dict):
        raise RuntimeError("codex 응답에 rateLimits가 없다")
    wins = [w for w in (rl.get("primary"), rl.get("secondary")) if isinstance(w, dict)]
    five = next((w for w in wins if w.get("windowDurationMins") == 300), None)
    week = next((w for w in wins if w.get("windowDurationMins") == 10080), None)
    if five is None and week is None:
        five, week = rl.get("primary"), rl.get("secondary")
    out = {"five_hour": _codex_window(five, 300), "weekly": _codex_window(week, 10080)}
    if out["five_hour"] is None and out["weekly"] is None:
        raise RuntimeError("codex 응답에서 사용량을 못 읽었다")
    plan = rl.get("planType")
    out["plan"] = plan if isinstance(plan, str) else None
    return out


class UsageMonitor:
    """사용량 캐시 + 백그라운드 갱신. `svc.engine`을 갱신할 때마다 본다 — claude-cli는 PTY, codex-cli는 app-server, 그 밖은 읽지 않는다."""

    def __init__(self, svc):
        self.svc = svc
        self.path = os.path.join(svc.data_dir, USAGE_FILE)
        self.probe_dir = os.path.join(svc.data_dir, PROBE_DIR)
        self.lock = threading.Lock()
        self.busy = False
        self.again = False
        self.enabled = False       # start() 전에는 자동 갱신(실행 뒤 · 정기)을 하지 않는다 — 테스트가 PTY를 띄우지 않게
        self.stop = threading.Event()
        self.thread = None
        self.reader_claude = read_claude   # 테스트가 바꿔 끼울 수 있다
        self.reader_codex = read_codex
        self.state = self._load()

    # ── 캐시 ──
    def _load(self):
        try:
            d = json.load(open(self.path, encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self):
        try:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.state, f, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)
        except OSError:
            pass  # 캐시를 못 써도 화면은 메모리 값을 본다

    # ── 화면용 ──
    def snapshot(self):
        engine = self.svc.engine
        base = {"engine": engine, "source": None, "supported": False, "five_hour": None, "weekly": None, "plan": None, "fetched_at": None,
                "stale_seconds": None, "stale": False, "refreshing": self.busy, "error": None, "note": None}
        if engine is None:
            return base
        if engine == "api":
            return {**base, "note": "사용량 정보 없음 — API 키 엔진"}
        s = self.state if self.state.get("engine") == engine else {}
        base["supported"] = True
        base["source"] = SRC_CLAUDE if engine == "claude-cli" else SRC_CODEX
        has = bool(s.get("five_hour") or s.get("weekly"))
        if has:
            base.update(five_hour=s.get("five_hour"), weekly=s.get("weekly"), plan=s.get("plan"), fetched_at=s.get("fetched_at"))
            age = int(max(0, time.time() - s.get("fetched_ts", time.time())))
            base["stale_seconds"] = age
            base["stale"] = bool(s.get("error")) or age > STALE_AFTER
        if s.get("error"):
            base["error"] = s["error"]
        return base

    # ── 갱신 ──
    def _read(self, engine):
        if engine == "claude-cli":
            return self.reader_claude(self.svc._claude_bin(), self.probe_dir), SRC_CLAUDE
        return self.reader_codex(self.svc._codex_bin()), SRC_CODEX

    def _claim(self):
        """읽을 자리를 잡는다 — 이미 누가 읽는 중이면 끝난 뒤 한 번 더만 예약하고 False."""
        with self.lock:
            if self.busy:
                self.again = True
                return False
            self.busy = True
            return True

    def refresh(self):
        """지금 한 번 읽는다 (호출한 스레드에서). 겹치면 한 번 더 돌 예약만 하고 돌아간다 → 읽었으면 True."""
        engine = self.svc.engine
        if engine not in ("claude-cli", "codex-cli") or not self._claim():
            return False
        self._work(engine)
        return True

    def _work(self, engine):
        try:
            while True:
                try:
                    res, src = self._read(engine)
                    new = {"engine": engine, "source": src, "five_hour": res.get("five_hour"), "weekly": res.get("weekly"), "plan": res.get("plan"),
                           "fetched_ts": time.time(), "fetched_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"), "error": None}
                    self.state = new
                except Exception as e:  # noqa: BLE001 — 읽기가 죽어도 앱은 산다. 이전 값은 stale로 둔다
                    msg = str(e) if isinstance(e, RuntimeError) else f"{type(e).__name__}: {str(e)[:120]}"
                    prev = self.state if self.state.get("engine") == engine else {}
                    self.state = {**prev, "engine": engine, "source": SRC_CLAUDE if engine == "claude-cli" else SRC_CODEX, "error": msg[:200]}
                self._save()
                with self.lock:
                    if not self.again:
                        self.busy = False
                        return
                    self.again = False
        except BaseException:
            with self.lock:
                self.busy = False
            raise

    def refresh_async(self):
        """백그라운드로 읽는다 — 요청을 막지 않는다. 이미 읽는 중이면 끝난 뒤 한 번 더."""
        if self.svc.engine not in ("claude-cli", "codex-cli"):
            return False
        if self._claim():
            threading.Thread(target=self._work, args=(self.svc.engine,), name="radar-usage", daemon=True).start()
        return True

    def after_run(self):
        """작업이 끝났다 — 방금 쓴 만큼 보이게 (start() 뒤에만)."""
        if self.enabled:
            self.refresh_async()

    def start(self):
        """백엔드 시작 — 바로 한 번 읽고, 30분마다 다시. 데몬 스레드."""
        self.enabled = True

        def loop():
            self.refresh()
            while not self.stop.wait(INTERVAL):
                self.refresh()

        self.thread = threading.Thread(target=loop, name="radar-usage-loop", daemon=True)
        self.thread.start()
        return self
