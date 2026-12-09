"""앱 상태 저장소 회귀 (HYO-310) — 파일 저장소와 DB 저장소가 같은 일에 같은 답을 하는가 + 가져오기 · 내보내기 · 정기 실행 담당.

  .venv/bin/python db/test_app_state.py    # Postgres 바이너리 + psycopg 필요. 없으면 건너뜀(0). 임시 클러스터 · localhost만

보는 것:
- 같은 모양: 행동 로그 · 실행 기록(최근 먼저 · limit) · has_runs · 작업(새로 · 바꾸기 · 최근 100개)을 두 저장소에 똑같이 시키고 견준다
- 가져오기: 줄 수 대조 · 깨진 줄 건너뜀 수 · 원본은 pre-db/<시각>/로(지우지 않음) · 두 번 해도 한 번 · 가져온 뒤 다시 생긴 파일은 거부 ·
  넣고 옮기기 전에 멈춘 경우 마저 옮기기 · 하나라도 막히면 셋 다 안 넣음 · 기록 없이 행만 있으면 거부
- 내보내기: 되돌린 파일을 다시 가져오면 같은 내용 · 이미 있는 파일은 덮지 않음
- 정기 실행 담당: 같은 DB의 둘 중 하나만 · 담당이 닫으면 다른 쪽이 이어받음 · 담당 아닌 앱의 Scheduler는 아무것도 안 돌림
- appdb: 실사용 모드는 기본 local · RADAR_DB=off면 없음
- 백엔드: 같은 HTTP 시나리오(detect 실행 · 작업 · 알림 이벤트)를 파일 모드와 DB 모드로 돌려 응답을 견준다 · DB 모드는 다시 켜도 기록이 남는다
"""
import json
import os
import shutil
import signal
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

from db import app_state, migrate  # noqa: E402
from db.app_state import FileStore, PgStore, StateError  # noqa: E402
from db.local import DbError, LocalCluster, free_port, pg_bin  # noqa: E402


def fresh_db(cluster, name):
    """클러스터 안에 빈 DB 하나 + 마이그레이션 → URL."""
    with migrate.connect(cluster.url("postgres"), autocommit=True) as c:
        c.execute(f'DROP DATABASE IF EXISTS "{name}"')
        c.execute(f'CREATE DATABASE "{name}"')
    url = cluster.url(name)
    with migrate.connect(url) as conn:
        migrate.apply(conn)
    return url


def docs(store):
    return [d for _, d in store.events()]


def write_sources(d, events, runs, jobs, extra_event_lines=""):
    d.mkdir(parents=True, exist_ok=True)
    (d / "events.jsonl").write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in events) + extra_event_lines, encoding="utf-8")
    (d / "runs.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in runs), encoding="utf-8")
    (d / "jobs.json").write_text(json.dumps(jobs, ensure_ascii=False), encoding="utf-8")


def http(port, method, path, body=None):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method,
                                 data=None if body is None else json.dumps(body).encode(), headers={"content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read() or b"null")


def wait_until(cond, timeout=30):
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
    import scheduling

    ok, names = 0, []

    def check(name, cond, info=""):
        nonlocal ok
        names.append(name)
        print(f"  {'ok  ' if cond else 'FAIL'} {name}" + ("" if cond else f" — {str(info)[:600]}"))
        ok += bool(cond)

    def raises(fn, frag):
        try:
            fn()
            return ""
        except (StateError, DbError) as e:
            return str(e) if frag in str(e) else f"다른 오류: {e}"

    d = Path(tempfile.mkdtemp(prefix="radar-state-test-"))
    cl = LocalCluster(d / "pg")
    procs = []
    try:
        cl.start()

        # --- 같은 모양 ---
        fs, ps = FileStore(str(d / "f")), PgStore(fresh_db(cl, "parity"))
        (d / "f").mkdir()
        check("빈 저장소: has_runs False · 빈 목록", fs.has_runs() is False and ps.has_runs() is False and fs.runs() == ps.runs() == [] and docs(fs) == docs(ps) == [] and fs.load_jobs() == ps.load_jobs() == [])
        evs = [{"at": "2026-12-09T10:00:00+09:00", "event": "app_opened", "item": None, "source": "app", "mode": "real"},
               {"at": "2026-12-09T10:00:00", "event": "item_opened", "item": "x-1", "source": "app", "mode": "real", "detail": {"n": 1.5, "한글": "값"}},
               {"at": "이상한 시각", "event": "run", "item": "r", "source": "backend", "mode": "stub", "detail": {"nested": {"a": [1, 2, None]}}}]
        for e in evs:
            fs.append_event(e)
            ps.append_event(e)
        check("행동 로그: 같은 순서 · 같은 내용 (시간대 없는 · 이상한 시각도 그대로)", docs(fs) == docs(ps) == evs, (docs(fs), docs(ps)))
        runs = [{"id": f"run-{i}", "flow": "detect" if i % 2 else "revisit", "at": f"2026-12-0{1 + i % 9}T16:00:00+09:00", "ok": i % 3 != 0,
                 "summary": [f"줄 {i}"], "drafts": []} for i in range(60)]
        for r in runs:
            fs.append_run(r)
            ps.append_run(r)
        check("실행 기록: 최근 먼저 50개 · limit 5 · 500", fs.runs() == ps.runs() == runs[::-1][:50] and fs.runs(5) == ps.runs(5) and fs.runs(500) == ps.runs(500) == runs[::-1])
        check("has_runs True", fs.has_runs() and ps.has_runs())
        jobs = [{"id": f"job-{i}", "kind": "detect", "state": "queued", "created": "2026-12-09T10:00:00+09:00", "result": None} for i in range(105)]
        for j in jobs:
            fs.put_job(j)
            ps.put_job(j)
        upd = {**jobs[103], "state": "done", "result": {"ok": True}}
        fs.put_job(upd)
        ps.put_job(upd)
        check("작업: 최근 100개 · 쓴 순서 · 바꾼 것은 자리 그대로", fs.load_jobs() == ps.load_jobs() and len(ps.load_jobs()) == 100
              and ps.load_jobs()[0]["id"] == "job-5" and ps.load_jobs()[98] == upd, [j["id"] for j in ps.load_jobs()][:3])
        ps.close()

        # --- 가져오기 ---
        src = d / "data"
        write_sources(src, evs, runs, jobs[:3], extra_event_lines="{깨진 줄\n\n")
        url = fresh_db(cl, "imp")
        from datetime import datetime
        with migrate.connect(url) as conn:
            res = app_state.import_files(conn, str(src), now=datetime(2026, 12, 9, 12, 0, 0))
        got = {x["source"]: (x["rows"], x["skipped"], x["state"]) for x in res}
        check("가져오기: 행 수 · 깨진 줄 1 건너뜀", got == {"events.jsonl": (3, 1, "imported"), "runs.jsonl": (60, 0, "imported"), "jobs.json": (3, 0, "imported")}, got)
        bk = src / "pre-db" / "20261209-120000"
        check("원본은 pre-db/<시각>/로 옮김 (지우지 않음) · 데이터 폴더엔 없음",
              all((bk / n).is_file() and not (src / n).exists() for n in app_state.SOURCES), sorted(os.listdir(src)))
        st = PgStore(url)
        old = FileStore(str(bk))
        check("가져온 내용 = 옮긴 원본을 파일 저장소로 읽은 것", docs(st) == docs(old) and st.runs(500) == old.runs(500) and st.load_jobs() == old.load_jobs())
        with migrate.connect(url) as conn:
            check("두 번째: 할 것 없음", app_state.import_files(conn, str(src)) == [])
        (src / "events.jsonl").write_text(json.dumps({"at": "x", "event": "late"}) + "\n", encoding="utf-8")
        with migrate.connect(url) as conn:
            err = raises(lambda: app_state.import_files(conn, str(src)), "다시 생긴 파일")
        check("가져온 뒤 다시 생긴 파일은 섞지 않고 거부 · 행 그대로", err and "다른 오류" not in err and len(docs(st)) == 3, err)
        (src / "events.jsonl").unlink()
        shutil.copy(bk / "runs.jsonl", src / "runs.jsonl")  # 넣고 옮기기 전에 멈춘 경우 — 같은 원본이 제자리에
        shutil.rmtree(bk)  # 옮길 자리가 비어 있게
        with migrate.connect(url) as conn:
            res = app_state.import_files(conn, str(src))
        check("넣고 옮기기 전에 멈춘 원본: 옮기기만 마저 · 행은 그대로", [x["state"] for x in res] == ["moved"] and (bk / "runs.jsonl").is_file()
              and len(st.runs(500)) == 60, res)
        st.close()

        src2 = d / "data2"
        write_sources(src2, evs, runs, [])
        (src2 / "jobs.json").write_text("{깨진", encoding="utf-8")
        url2 = fresh_db(cl, "imp2")
        with migrate.connect(url2) as conn:
            err = raises(lambda: app_state.import_files(conn, str(src2)), "읽을 수 없다")
            n = app_state.counts(conn)
        check("하나라도 막히면 셋 다 안 넣음 · 원본 제자리", err and "다른 오류" not in err and n["events"][0] == 0 and n["runs"][0] == 0
              and (src2 / "events.jsonl").exists(), (err, n))
        (src2 / "jobs.json").write_text("[]", encoding="utf-8")
        PgStore(url2).append_event({"at": "x", "event": "e"})
        with migrate.connect(url2) as conn:
            err = raises(lambda: app_state.import_files(conn, str(src2)), "가져오기 기록이 없다")
        check("가져오기 기록 없이 행만 있으면 거부", err and "다른 오류" not in err, err)

        # --- 내보내기 ---
        st = PgStore(url)
        out = d / "export"
        n = app_state.export_files(st, str(out))
        url3 = fresh_db(cl, "imp3")
        with migrate.connect(url3) as conn:
            app_state.import_files(conn, str(out))
        st3 = PgStore(url3)
        check("내보내고 다시 가져오면 같은 내용", n == {"events.jsonl": 3, "runs.jsonl": 60, "jobs.json": 3}
              and docs(st3) == docs(st) and st3.runs(500) == st.runs(500) and st3.load_jobs() == st.load_jobs(), n)
        out2 = d / "export2"
        out2.mkdir()
        (out2 / "runs.jsonl").write_text("손대지 마\n", encoding="utf-8")
        err = raises(lambda: app_state.export_files(st, str(out2)), "덮지 않는다")
        check("내보내기는 이미 있는 파일을 덮지 않는다", err and (out2 / "runs.jsonl").read_text(encoding="utf-8") == "손대지 마\n", err)
        st3.close()

        # --- 정기 실행 담당 ---
        a, b = PgStore(url), PgStore(url)
        check("같은 DB의 둘 중 하나만 담당 (다시 물어도 그대로)", a.runner_lease() and not b.runner_lease() and a.runner_lease() and not b.runner_lease())
        a.close()
        check("담당이 닫으면 다른 쪽이 이어받는다", wait_until(b.runner_lease, 10))

        class FakeSvc:
            def __init__(self, store):
                self.store, self.calls = store, 0

            def runs(self, limit=50):
                self.calls += 1
                return []

            def run(self, flow, trigger=None):
                self.calls += 1
                return {"ok": True}

        viewer = FakeSvc(PgStore(url))
        sch = scheduling.Scheduler(viewer)
        check("담당 아닌 앱의 정기 실행: 아무것도 안 돌린다 · 실행 기록도 안 읽는다", sch.tick() == [] and viewer.calls == 0 and sch.viewer)
        b.close()
        check("담당이 사라지면 이어받아 돈다", sch.tick() == ["detect", "revisit"] and not sch.viewer)
        viewer.store.close()
        st.close()

        # --- appdb ---
        check("appdb: 실사용 모드는 기본 local · off면 없음 · 스텁은 없음",
              appdb.mode({}, real=True) == "local" and appdb.mode({"RADAR_DB": "off"}, real=True) is None and appdb.mode({}) is None)

        # --- 백엔드: 파일 모드와 DB 모드가 같은 응답 ---
        base = {k: v for k, v in os.environ.items() if not k.startswith("RADAR_")}

        def scenario(data, db_on):
            port = free_port()
            env = {**base, "RADAR_APP_DATA": str(data), "RADAR_SCHEDULE": "off", "PYTHONIOENCODING": "utf-8", **({"RADAR_DB": "local"} if db_on else {})}
            log = open(d / f"server-{data.name}.out", "a")
            p = subprocess.Popen([sys.executable, str(REPO / "desktop" / "backend" / "server.py"), "--port", str(port)],
                                 cwd=REPO, env=env, stdout=log, stderr=subprocess.STDOUT)
            procs.append(p)

            def up():
                try:
                    return http(port, "GET", "/health") is not None
                except OSError:
                    return False
            if not wait_until(up, 90):
                raise RuntimeError(f"백엔드가 안 떴다: {(d / f'server-{data.name}.out').read_text()[-800:]}")
            return p, port

        def stop(p):
            p.send_signal(signal.SIGTERM)
            p.wait(30)

        def view(port, data):
            r = http(port, "GET", "/runs")["items"]
            j = http(port, "GET", "/jobs")["items"]
            n = http(port, "GET", "/notifications")["items"]
            v = {"runs": [(x["flow"], x["ok"], x.get("summary")) for x in r],
                 "jobs": [(x["kind"], x["state"], x.get("message")) for x in j],
                 "notifications": [(x.get("kind"), x.get("clicked"), (x.get("item") or {}).get("id")) for x in n]}
            return json.loads(json.dumps(v, ensure_ascii=False).replace(str(data), "<data>"))  # 요약 문장의 데이터 폴더 경로만 다르다

        def drive(port, data):
            http(port, "POST", "/runs/detect", {})
            job = http(port, "POST", "/jobs/revisit", {})["job"]
            wait_until(lambda: http(port, "GET", f"/jobs/{job['id']}")["state"] in ("done", "error"), 120)
            http(port, "POST", "/events", {"event": "notification_shown", "item": "it-1", "detail": {"kind": "detect", "nid": "n-1"}})
            http(port, "POST", "/events", {"event": "notification_clicked", "item": "it-1", "detail": {"kind": "detect", "nid": "n-1"}})
            return view(port, data)

        p, port = scenario(d / "app-file", False)
        vf = drive(port, d / "app-file")
        stop(p)
        p, port = scenario(d / "app-db", True)
        vd = drive(port, d / "app-db")
        stop(p)
        check("백엔드: 파일 모드와 DB 모드의 /runs · /jobs · /notifications가 같다", vf == vd and vf["runs"] and vf["jobs"] and vf["notifications"], (vf, vd))
        check("DB 모드: 데이터 폴더에 runs · events · jobs 파일을 만들지 않는다",
              not any((d / "app-db" / n).exists() for n in app_state.SOURCES), sorted(os.listdir(d / "app-db")))
        p, port = scenario(d / "app-db", True)
        again = view(port, d / "app-db")
        stop(p)
        check("DB 모드: 다시 켜도 기록이 남는다", again == vd, again)
        out = (d / "server-app-db.out").read_text(encoding="utf-8")
        check("DB 모드: 켤 때 DB 줄 · 끌 때 DB를 껐다 (두 번)", out.count("DB — 로컬 Postgres") == 2 and out.count("DB를 껐다") == 2, out[-600:])

        # --- 재생 Guard가 DB 쓰기를 잡는다 (파일만 보면 DB로 옮긴 뒤 빈 감시가 된다) ---
        from pipeline.replay import Guard, IsolationError
        ac = LocalCluster(d / "app-db" / "pg")
        g = Guard([], [d / "app-db"])
        stopped = g.before.get(str((d / "app-db").resolve() / "pg"))  # Guard는 경로를 resolve한다 (/var → /private/var)
        ac.start()
        try:
            g.check("꺼진 DB가 켜짐")
            caught_start = False
        except IsolationError:
            caught_start = True
        g = Guard([], [d / "app-db"])
        g.check("그대로")  # 켜진 채 아무도 안 썼으면 통과
        PgStore(ac.url()).append_event({"at": "x", "event": "late"})
        try:
            g.check("행동 로그 한 줄")
            caught = False
        except IsolationError:
            caught = True
        ac.stop()
        check("재생 Guard: DB에 한 줄 써도 · 꺼진 DB가 켜져도 잡는다", stopped == "stopped" and caught_start and caught, (stopped, caught_start, caught))
    except Exception:  # noqa: BLE001
        traceback.print_exc()
    finally:
        for p in procs:
            if p.poll() is None:
                p.kill()
        for pg in [cl] + [LocalCluster(d / x / "pg") for x in ("app-db",)]:
            try:
                pg.stop()
            except Exception:  # noqa: BLE001
                pass
        shutil.rmtree(d, ignore_errors=True)
    print(f"{ok}/{len(names)} 통과")
    return 0 if ok == len(names) and names else 1


if __name__ == "__main__":
    sys.exit(main())
