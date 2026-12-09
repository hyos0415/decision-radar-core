"""정기 실행 — 앱이 떠 있으면 앱이 백엔드에 시킨다 (desktop-app.md §2). 꺼져 있던 동안 지난 칸은 켜질 때 한 번 따라잡는다.

  detect   매주 화 16:00 칸 + 새 주 입력이 오면 바로 (HYO-296). 화 16:00 주간 사슬(collector.weekly)이 detect/<주>/를 게시한다.
           칸이 열리면 5분 확인마다 pull해 보고, 이미 돌린 입력이면 기록 없이 건너뛴다(service `same_input`, HYO-142) → 게시된 확인에서 돈다.
           예전에는 화 18:00 고정이었다 (HYO-84 — 10:00이면 지난주 스냅숏을 읽었다. 사슬은 30~40분이라 한 시간 반을 그냥 기다렸다)
  revisit  detect와 같은 칸 · 같은 방식 — 새 revisit/<주>/(같은 사슬이 만든다)가 오면 돈다. 예전에는 월 09:00이라 화요일 출처를 엿새 뒤 읽었다.
           revisit 조건엔 날짜 조건도 있어 매주 한 번은 돌아야 한다 — 칸 뒤 INPUT_WAIT까지 새 출처가 없으면(사슬 실패) 가진 것으로 돈다
  같은 확인에서 둘 다 차례면 detect 먼저 (SLOTS 순서)

기본은 꺼짐 — `RADAR_SCHEDULE=on`일 때만 돈다. 개발 데이터가 저절로 바뀌면(detect 초안 → 대기 항목이 낡음) 화면을 볼 때 헷갈린다.
실사용 모드(`RADAR_APP_MODE=real`)만 기본 켜짐 — 주간 실행은 앱이 한다 (사용자 10/26, server.serve). 실행 전 radar-snapshots pull은 service.run이 한다.
앱이 꺼져 있을 때의 정기 실행(D2)은 여기서 다루지 않는다.

칸을 쓰지 않는 기록 (HYO-281) — 실행 기록의 `hold`:
  engine  실행 앞 엔진 검사에 막혔다(로그아웃 · API 키 로그인). 모델 0번 · 부작용 없음 → 칸을 쓰지 않고 5분마다 다시 본다. 로그인하면 그때 돈다
  missed  앱이 꺼져 있어 detect 입력이 낡았다(FEED_MAX_AGE_H). 입력마다 한 번 남겨 보이고, 새 주 입력이 오면 그 칸에 돈다
  login   돌았는데 판정이 로그인 오류로 끝났다(HYO-278). revisit은 기록 칸을 쓰지 않았다 — LOGIN_RETRY_MAX번째부터는 칸을 쓴 것으로 본다
다시 돌기 (HYO-281): 실행이 못 다룬 항목 — detect는 거르기 · 되살리기 · 초안이 모델 오류로 끝난 소식(`failed_urls`), revisit은 판정이
모델 오류로 끝난 조건(`failed_conds`) — 을 RETRY_AFTER 뒤 그것만 다시 돈다(`trigger: retry`, 최대 RETRY_MAX번). 다시 돌기도 칸을 쓰지 않는다 —
새 입력이 늦게 와도 그 칸에 돈다. 흐름마다 가장 최근 기록만 보므로 정기 · 손 실행이 끼면 사슬이 거기서 다시 시작한다.
"""

import datetime as dt
import threading

SLOTS = {"detect": (1, 16, 0), "revisit": (1, 16, 0)}  # (요일 월=0, 시, 분) — 칸이 열리는 시각. 실제로는 새 주 입력이 와야 돈다 (머리말)
INPUT_WAIT = {"revisit": dt.timedelta(hours=48)}  # 칸 뒤 이만큼 새 입력을 기다린다 — 지나면 가진 입력으로 돈다. 없는 흐름(detect)은 끝까지 기다린다
DAY = "월화수목금토일"
CHECK_SECONDS = 300
LOGIN_RETRY_MAX = 2  # 엔진 검사는 로그인됐다는데 판정이 로그인 오류로 끝나는 실행 — 같은 칸에서 이만큼 돌면 멈춘다 (5분마다 돌지 않게)
RETRY_MAX = 2  # 못 다룬 항목을 다시 도는 횟수 (첫 실행 뒤) — 매번 똑같이 실패하는 오류(입력이 너무 김 · 턴 상한)에 쓰는 사용량의 상한이기도 하다
RETRY_AFTER = dt.timedelta(hours=3)  # 다시 돌기까지 — 5시간 사용량 창에 걸렸어도 두 번째(6시간 뒤)는 새 창이다


def last_slot(flow, now):
    """now 이전(같으면 포함)의 가장 최근 칸."""
    wd, h, m = SLOTS[flow]
    cand = now.replace(hour=h, minute=m, second=0, microsecond=0) - dt.timedelta(days=(now.weekday() - wd) % 7)
    return cand if cand <= now else cand - dt.timedelta(days=7)


def waiting(flow, now):
    """이번 칸에서 아직 새 입력을 기다릴 때인가 — INPUT_WAIT가 있는 흐름만, 칸 뒤 그 시간 안이면 True."""
    w = INPUT_WAIT.get(flow)
    return w is not None and now < last_slot(flow, now) + w


def run_at(r):
    try:
        return dt.datetime.fromisoformat(r["at"])
    except (KeyError, TypeError, ValueError):
        return None


def due(flow, now, runs):
    """지난 칸 이후로 그 흐름을 돌린 적이 없으면 돌릴 차례다. runs: 실행 기록(at = ISO 시각).
    칸을 쓰지 않는 기록(위 `hold` · 다시 돌기)은 세지 않는다."""
    since = last_slot(flow, now)
    login = 0
    for r in runs:
        if r.get("flow") != flow:
            continue
        at = run_at(r)
        if at is None or at < since:
            continue
        if r.get("hold") in ("engine", "missed") or r.get("trigger") == "retry":
            continue
        if r.get("hold") == "login":
            login += 1
            if login < LOGIN_RETRY_MAX:
                continue
        return False
    return True


def retry_due(now, runs, flow="detect"):
    """그 흐름의 못 다룬 항목을 다시 돌 차례면 그 기록, 아니면 None. 가장 최근 기록(칸을 쓰지 않는 기록은 건너뛴다)만 본다 —
    그 기록이 못 다룬 항목(`failed_urls` · `failed_conds`)을 남겼고, 상한(`attempt`) 안이고, RETRY_AFTER가 지났으면. 다시 돈 기록이 다음 사슬이 된다."""
    for r in runs:
        if r.get("flow") != flow or r.get("hold"):
            continue
        if not r.get("ok") or not (r.get("failed_urls") or r.get("failed_conds")) or (r.get("attempt") or 0) >= RETRY_MAX:
            return None
        at = run_at(r)
        return r if at is not None and now - at >= RETRY_AFTER else None
    return None


def describe(now, runs, enabled, only=None):
    flows = []
    for flow, (wd, h, m) in SLOTS.items():
        if only is not None and flow not in only:  # 데모 모드는 detect만 (service.flows)
            continue
        ls = last_slot(flow, now)
        last = next((r["at"] for r in runs if r.get("flow") == flow), None)
        flows.append({"flow": flow, "slot": f"매주 {DAY[wd]} {h:02d}:{m:02d} 이후 · 새 주 입력이 오면", "last_slot": ls.isoformat(timespec="minutes"),
                      "next_slot": (ls + dt.timedelta(days=7)).isoformat(timespec="minutes"), "last_run": last,
                      "due": due(flow, now, runs)})
    return {"enabled": enabled, "flows": flows}


class Scheduler:
    def __init__(self, svc, interval=CHECK_SECONDS):
        self.svc, self.interval = svc, interval
        self.viewer = False  # 지난 확인에서 다른 앱이 담당이었나 (로그를 바뀔 때만 남긴다)
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self._loop, name="radar-schedule", daemon=True)

    def start(self):
        self.thread.start()
        return self

    def tick(self, now=None):
        """할 차례인 흐름을 돌린다 → 돌린 흐름 목록."""
        now = now or dt.datetime.now().astimezone()
        done = []
        # 정기 실행 담당은 한 곳 (HYO-310) — 같은 DB를 보는 앱이 여럿이면 잠금을 잡은 앱만 돈다. 파일 저장소는 늘 담당.
        # 담당이 꺼지면(접속이 끊기면 잠금도 풀린다) 다음 확인에서 다른 앱이 잡는다
        lease = getattr(getattr(self.svc, "store", None), "runner_lease", None)
        if lease is not None and not lease():
            if not self.viewer:
                print("[schedule] 다른 앱이 정기 실행을 맡고 있다 — 이 앱은 보기 · 승인만 (잠금이 풀리면 이어받는다)", flush=True)
            self.viewer = True
            return done
        if self.viewer:
            print("[schedule] 정기 실행 담당을 이어받았다", flush=True)
        self.viewer = False
        sync_prs = getattr(self.svc, "sync_prs", None)
        if sync_prs:  # 검토 PR의 merge·close를 Inbox에 (HYO-158) — 실행보다 먼저: 사람이 답한 초안이 다음 detect의 겹침 검사에 보이게
            try:
                for line in sync_prs():
                    print(f"[review-pr] {line}", flush=True)
            except Exception as e:  # PR 확인이 죽어도 정기 실행은 돈다
                print(f"[review-pr] {type(e).__name__}: {e}", flush=True)
        flows = getattr(self.svc, "flows", SLOTS)
        for flow in SLOTS:
            if flow in flows and due(flow, now, self.svc.runs()):
                self._ran(done, flow, self.svc.run(flow, trigger="schedule"))
        retry = getattr(self.svc, "retry_failed", None)
        for flow in SLOTS:
            if retry and flow in flows:
                rec = retry_due(now, self.svc.runs(), flow)
                if rec:
                    self._ran(done, f"{flow}:retry", retry(rec))
        return done

    def _ran(self, done, name, res):
        if (res or {}).get("skipped"):  # 기록 없이 건너뜀(같은 입력 · 이미 알린 막힘 등) — 5분마다 사용량을 다시 읽지 않는다
            return
        done.append(name)
        usage = getattr(self.svc, "usage", None)
        if usage:
            usage.after_run()  # 사이드바 사용량 (HYO-271)

    def _loop(self):
        while not self.stop_event.is_set():
            try:
                self.tick()
            except Exception as e:  # 정기 실행이 죽어도 앱은 산다 — 실행 기록(runs)에 실패가 남고 다음 칸에 다시 돈다
                print(f"[schedule] {type(e).__name__}: {e}", flush=True)
            self.stop_event.wait(self.interval)
