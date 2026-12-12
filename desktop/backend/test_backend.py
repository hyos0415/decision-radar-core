"""데스크톱 백엔드 회귀 — 스텁 모델, 임시 폴더의 픽스처 사본, 네트워크 없음 (FastAPI TestClient).

  <레포 .venv python> desktop/backend/test_backend.py

보는 것: Inbox 목록·상세 · R9(승인 전 쓰기 0) · 승인이 코어 경로로 ADR을 쓴다 · 대기 중 세상이 바뀌면 「바뀐 점」과 stale 답 ·
edit(검사 실패는 쓰지 않음, status 칸 거부) · 거부 · 버림 · 행동 로그 · 내보내기 스위치가 새지 않는다 · 실제 모델 거부 ·
개발 데이터 폴더 고르기 ·
HYO-85: 로컬 내보내기로 detect 초안 승인·수정·거부 · 「왜 왔나」 · 작업+폴링 · 데모 모드(대역 모델 — 사본에만 쓰기, 원본 무변경, 안전장치).
HYO-110: 지난 알림 목록(클릭 짝 · 열어 봄 · 항목의 지금 상태 · 묶은 알림).
HYO-127: 화제 탭(레인 C) — 주차 목록 · k 자르기 · 저장/저장 빼기 · capture의 topic · 개발 예시.
HYO-99: 실사용 모드 — 임시 git repo + 로컬 bare remote · 대역 모델로 시작 거부 · ctx 둘 · snapshots pull · 승인/거부/기록 커밋 · capture push.
HYO-99: 엔진 상태(가짜 claude — 설치·버전·구독 로그인 · 키 지움 · 준비됨 판정) · 로그인 창(OS별 argv, 실제로 열지 않음).
HYO-247: 제안 정리 — 추천 status(코드 규칙) · status PR(스텁은 흉내, 실사용은 브랜치 1 · 커밋 1 · PR 1, 작업 사본 무변경, validate 실패 시 push 0).
HYO-245: 자리 질의 「확인 필요」 — 주당 Inbox 항목 · 자리마다 목록 · 초안 만들기(스텁 detect 한 건) · 기각(거부 기억) · 나머지 전부 기각 · 재시작 · 실사용 기록 커밋.
"""

import glob
import hashlib
import dataclasses
import datetime as dt
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from fastapi.testclient import TestClient  # noqa: E402

import devdata  # noqa: E402
import server  # noqa: E402
import service  # noqa: E402
from service import RadarService, ServiceError, hitl  # noqa: E402

FAILS = []


def check(name, ok, info=""):
    print(("PASS " if ok else "FAIL ") + name + (f" — {info}" if info and not ok else ""))
    if not ok:
        FAILS.append(name)


def adrs(svc):
    return sorted(os.path.basename(p) for p in glob.glob(os.path.join(svc.adr_dir, "*.md")))


def events(svc):
    return [json.loads(line) for line in open(svc.events_path, encoding="utf-8")] if os.path.exists(svc.events_path) else []


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    tmp = tempfile.mkdtemp(prefix="radar-desktop-test-")
    os.environ["RADAR_EXPORT"] = "git"  # 일부러 켠다 — 백엔드가 물려받지 않아야 한다
    os.environ["RADAR_APP_ANSWER_ASYNC"] = "0"  # 예전 시나리오는 답이 바로 반영되는 동기 경로로 본다 — 접수 경로는 scenario_hyo217 (HYO-217)
    try:
        data = os.path.join(tmp, "data")
        seeded = devdata.seed(data)
        check("시드: 대기 항목 3개", [s["awaiting"] for s in seeded] == [True] * 3, seeded)
        svc = RadarService(data)
        c = TestClient(server.create_app(svc))
        base = adrs(svc)

        # 안전 — 내보내기·실제 모델
        env = svc.env()
        check("RADAR_EXPORT를 물려받지 않음 (git → 로컬)", env.get("RADAR_EXPORT") == "local")
        check("dry-run 강제", env.get("RADAR_DRY_RUN") == "1")
        check("내보내기는 로컬 (git 없음)", type(hitl.exporter_for(svc.ctx())).__name__ == "LocalExporter")
        for kw, name in (({"model": "anthropic"}, "실제 모델 거부 (데모 플래그 없음)"), ({"demo": True}, "데모 플래그만 있으면 거부 (모델 이름 없음)"),
                         ({"model": "gpt-6-luna", "demo": True}, "데모라도 다른 모델 거부")):
            try:
                RadarService(data, **kw)
                check(name, False)
            except ServiceError:
                check(name, True)

        import export_openapi  # 계약(HYO-91) — 커밋된 openapi.json이 지금 모델과 같아야 화면 타입이 맞는다
        check("계약: openapi.json 최신 (export_openapi.py로 다시 뽑는다)", export_openapi.spec_text() == open(export_openapi.OUT, encoding="utf-8").read())
        h = c.get("/health").json()
        check("health", h["ok"] and h["mode"] == "stub", h)
        pre = {"Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type"}
        ok = c.options("/inbox/x/approve", headers={"Origin": "http://localhost:5173", **pre})
        check("CORS: 개발 화면 출처 허용", ok.headers.get("access-control-allow-origin") == "http://localhost:5173", dict(ok.headers))
        bad = c.options("/inbox/x/approve", headers={"Origin": "https://evil.example", **pre})
        check("CORS: 바깥 출처 거부", "access-control-allow-origin" not in bad.headers, dict(bad.headers))

        items = c.get("/inbox").json()["items"]
        check("목록 3개, 오래된 순", [i["waiting_days"] for i in items] == [6, 3, 0], items)
        check("목록: 모두 승인 대기", {i["state"] for i in items} == {"awaiting_approval"})
        check("R9: 승인 전 ADR 쓰기 0", adrs(svc) == base and not os.path.isdir(hitl.items_dir(svc.ctx())))
        a, b, d = (i["id"] for i in items)

        det = c.get(f"/inbox/{a}").json()
        check("상세: 미리보기가 proposed", det["markdown"].startswith("---\nstatus: proposed"), det["markdown"][:80])
        check("상세: 바뀐 점 없음", det["changes"] == [])
        check("상세: status 칸 없는 초안", "status" not in det["draft"])
        check("없는 항목 404", c.get("/inbox/nope").status_code == 404)

        # 승인 — 코어 write-ahead 경로로 쓴다
        r = c.post(f"/inbox/{a}/approve", json={}).json()
        check("승인 → written", r["outcome"] == "written" and r["adr"] == "0006", r)
        check("승인(capture 2턴) 사용량 + 승인 이벤트에도", r["usage"] and r["usage"]["model_calls"] >= 1 and r["usage"]["estimated"]
              and any(e["event"] == "approve" and e["item"] == a and (e.get("detail") or {}).get("usage") == r["usage"] for e in events(svc)), r.get("usage"))
        check("ADR 파일 생김", len(adrs(svc)) == len(base) + 1 and adrs(svc)[-1].startswith("0006-"))
        item = hitl.read_item(svc.ctx(), a)
        check("별도 파일: 쓰기 완료", item and item["write_intent"]["state"] == "done" and "status" not in item)
        left = c.get("/inbox").json()["items"]
        check("승인한 항목은 목록에서 빠짐", a not in {i["id"] for i in left} and len(left) == 2)

        # 대기 중 세상이 바뀌었다 (0006이 생김) → 바뀐 점 + stale
        check("남은 항목: 바뀜 표시", {i["state"] for i in left} == {"stale"}, left)
        det = c.get(f"/inbox/{b}").json()
        check("상세: 바뀐 점에 새 ADR", any("0006" in x for x in det["changes"]), det["changes"])
        r = c.post(f"/inbox/{b}/approve", json={}).json()
        check("승인 → stale (쓰지 않음)", r["outcome"] == "stale" and r["changes"] and len(adrs(svc)) == len(base) + 1, r)
        r = c.post(f"/inbox/{b}/approve", json={"stale_answer": "continue"}).json()
        check("계속 → written 0007", r["outcome"] == "written" and r["adr"] == "0007", r)

        # edit — status 칸 거부, validate 실패는 쓰지 않음, 고친 초안이 쓰인다
        draft = c.get(f"/inbox/{d}").json()["draft"]
        r = c.post(f"/inbox/{d}/edit", json={"draft": {**draft, "status": "accepted"}}).json()
        check("edit: status 칸 거부", r["outcome"] == "edit_errors" and any("status" in e for e in r["errors"]), r)
        bad = {**draft, "evidence": []}
        r = c.post(f"/inbox/{d}/edit", json={"draft": bad}).json()
        check("edit: validate 실패 → 쓰지 않음", r["outcome"] == "edit_errors" and len(adrs(svc)) == len(base) + 2, r)
        good = {**draft, "title": draft["title"] + " (고침)"}
        r = c.post(f"/inbox/{d}/edit", json={"draft": good}).json()
        if r["outcome"] == "stale":
            r = c.post(f"/inbox/{d}/edit", json={"draft": good, "stale_answer": "continue"}).json()
        check("edit → written", r["outcome"] == "written", r)
        body = open(os.path.join(hitl.repo_root(svc.ctx()), r["path"]), encoding="utf-8").read() if r.get("path") else ""
        check("고친 제목이 파일에", "(고침)" in body)
        hist = hitl.read_item(svc.ctx(), d)["history"]
        check("history에 원래·고친 해시", any(h.get("draft_hash_original") and h.get("draft_hash_edited") for h in hist))

        # 거부 — 아무것도 쓰지 않는다
        convs = json.load(open(os.path.join(devdata.FIX, "conversations.json"), encoding="utf-8"))
        dup, rep = svc.capture(convs["V2"], stub="JHS-014")  # 이미 저장한 기술 — 코어가 새 초안 대신 link 후보로 끝낸다 (R7)
        check("같은 기술 다시 → 대기 없음", dup is None and rep.get("link_candidates"), rep.get("link_candidates"))
        e, _ = svc.capture(convs["V8"], stub="JHS-033")
        check("새 대화 → 대기", e is not None)
        n = len(adrs(svc))
        r = c.post(f"/inbox/{e}/reject", json={}).json()
        check("거부 → rejected, 쓰기 0", r["outcome"] == "rejected" and len(adrs(svc)) == n and hitl.read_item(svc.ctx(), e) is None, r)

        # 사람이 ADR repo를 고쳤다 → 버림
        f, _ = svc.capture(convs["V8"], stub="JHS-033")
        p = glob.glob(os.path.join(svc.adr_dir, "0004-*.md"))[0]
        txt = open(p, encoding="utf-8").read()
        open(p, "w", encoding="utf-8", newline="\n").write(txt.replace("# ", "# (사람이 고침) ", 1))
        det = c.get(f"/inbox/{f}").json()
        check("사람의 수정이 바뀐 점에", any("0004" in x for x in det["changes"]), det["changes"])
        r = c.post(f"/inbox/{f}/approve", json={"stale_answer": "discard"}).json()
        check("버림 → discarded, 쓰기 0", r["outcome"] in ("discarded", "stale") and len(adrs(svc)) == n, r)
        if r["outcome"] == "stale":  # 처음엔 묻고, 답을 담아 다시 보낸다
            r = c.post(f"/inbox/{f}/approve", json={"stale_answer": "discard"}).json()
        check("목록 비었음", c.get("/inbox").json()["items"] == [], c.get("/inbox").json())

        # 다시 판정 — 원래 대화로 새 항목
        g, _ = svc.capture(convs["V8"], stub="JHS-033")
        open(p, "w", encoding="utf-8", newline="\n").write(txt)  # 세상을 또 바꾼다
        r = c.post(f"/inbox/{g}/approve", json={"stale_answer": "rejudge"}).json()
        # 같은 대화라 item-id가 같을 수 있다 — 닫힌 thread 이름은 코어(new_item_id)가 다시 쓴다. 대기 시작 시각이 새로 잡혀야 한다
        check("다시 판정 → 새 대기 항목", r["outcome"] == "rejudge" and r.get("new_item") in {i["id"] for i in c.get("/inbox").json()["items"]}, r)
        check("새 항목은 바뀐 점 없음", c.get(f"/inbox/{r['new_item']}").json()["changes"] == [])

        # 행동 로그
        check("이벤트 기록", c.post("/events", json={"event": "item_opened", "item": b}).json() == {"ok": True})
        check("모르는 이벤트 400", c.post("/events", json={"event": "rm -rf"}).status_code == 400)
        ev = events(svc)
        kinds = [x["event"] for x in ev]
        check("로그: 승인·edit·거부·열어 봄", {"approve", "edit", "reject", "item_opened", "item_created"} <= set(kinds), kinds)
        check("로그: 승인 결과가 남음", any(x["event"] == "approve" and x["detail"]["outcome"] == "written" for x in ev))
        check("로그: 화면 이벤트는 source=app", all(x["source"] == "app" for x in ev if x["event"] == "item_opened"))

        scenario_m2(os.path.join(tmp, "data2"))
        scenario_data_dir(os.path.join(tmp, "data-dir"))
        scenario_hyo85(tmp)
        scenario_hyo92(tmp)
        scenario_hyo95(tmp)
        scenario_hyo110(tmp)
        scenario_hyo127(tmp)
        scenario_hyo168(tmp)
        scenario_hyo302(tmp)
        scenario_hyo152(tmp)
        scenario_hyo132(tmp)
        scenario_hyo144(tmp)
        scenario_hyo142(tmp)
        scenario_engine(tmp)
        scenario_real(tmp)
        scenario_hyo166(tmp)
        scenario_hyo158(tmp)
        scenario_hyo158_blocked(tmp)
        scenario_hyo245(tmp)
        scenario_hyo245_real(tmp)
        scenario_hyo314(tmp)
        scenario_hyo116(tmp)
        scenario_hyo217(tmp)
        scenario_hyo247(tmp)
        scenario_hyo262(tmp)
        scenario_hyo278_login(tmp)
        scenario_hyo281_retry(tmp)
        scenario_hyo263(tmp)
        scenario_hyo271(tmp)
        scenario_hyo275_codex(tmp)
        scenario_hyo271_usage(tmp)
        scenario_classification(tmp)
        scenario_sample(tmp)
    finally:
        os.environ.pop("RADAR_EXPORT", None)
        os.environ.pop("RADAR_APP_ANSWER_ASYNC", None)
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n{'OK' if not FAILS else 'FAILED'} — 실패 {len(FAILS)}")
    return 1 if FAILS else 0


OLD_FIXTURE_WORDS = ("finance-verifier", "medical-mate", "KoPII", "Bedrock", "pii-guard", "PII", "Jev", "LEANN", "FAISS", "vllm")


def _sample_text(c):
    """화면에 나오는 글 — Inbox · Decisions · 이번 주 목록 · 대상 repo."""
    return json.dumps([c.get(p).json() for p in ("/inbox", "/decisions", "/week-list", "/targets")], ensure_ascii=False)


def scenario_sample(tmp):
    """HYO-304 스텁 앱 샘플 세트 — 서버가 새로 만드는 개발 데이터(seed examples=True)는 누구나 알아볼 지어낸 예시다 (my-chatbot · my-blog,
    Gemini Neon · GPT Astra 6.3). eval 픽스처는 그대로(회귀의 입력) — 아래 대조가 두 갈래를 가른다. 옛 픽스처 이름이 새는지가 핵심이다."""
    print("\n— HYO-304: 스텁 앱 샘플 세트 —")
    from pipeline import detect_feed
    import schemas
    data = os.path.join(tmp, "sample-set")
    devdata.seed(data, examples=True)
    devdata.ensure_check(data)
    check("표시 파일이 있다 · 서비스가 샘플 대본을 쓴다", devdata.is_sample(data) and RadarService(data).sample is not None
          and RadarService(data).default_stub == "DEMO-GEMINI")
    # 이 레포를 감시 대상으로 읽는 수집기 · 관문은 git이 추적하는 manifest를 우리 스택으로 읽는다 — 샘플의 react · vite · better-sqlite3가 새면 주간 수집이 오염된다
    sys.path.insert(0, os.path.join(devdata.REPO, "collector"))
    import stack as stack_mod
    tracked = [os.path.join(d, f) for d, _, fs in os.walk(devdata.SAMPLE) for f in fs]
    check("샘플 폴더에는 manifest로 읽히는 파일이 없다 (감시 대상 스택 오염 방지)", tracked and not [p for p in tracked if stack_mod.is_manifest(os.path.basename(p))],
          [p for p in tracked if stack_mod.is_manifest(os.path.basename(p))])
    made = {r: sorted(os.listdir(os.path.join(data, r))) for r in devdata.SAMPLE_REPOS}
    check("데이터 폴더에서는 원래 이름으로 되돌린다 (requirements.txt · package.json)", "requirements.txt" in made["my-chatbot"] and "package.json" in made["my-blog"]
          and not [n for v in made.values() for n in v if n.endswith(".sample")], made)
    svc = RadarService(data)
    c = TestClient(server.create_app(svc))
    inbox = c.get("/inbox").json()["items"]
    caps = [i for i in inbox if i["kind"] == "capture"]
    titles = [i["title"] for i in caps]
    check("Inbox: capture 3건 · 모두 승인 대기(바뀐 점 stale 0) · 제목이 서로 다르다", len(caps) == 3 and {i["state"] for i in caps} == {"awaiting_approval"}
          and len(set(titles)) == 3, [(i["state"], i["title"]) for i in caps])
    check("Inbox: Gemini Neon · GPT Astra 6.3 · ImagePress 항목", any("Gemini Neon" in t for t in titles) and any("GPT Astra 6.3" in t for t in titles)
          and any("ImagePress" in t for t in titles), titles)
    check("Inbox: 자리 질의 「확인 필요」도 샘플 repo", any(i["kind"] == "check" for i in inbox) and sum(1 for i in inbox if i["kind"] == "check") == 1)
    ds = c.get("/decisions").json()["items"]
    st = [d["status"] for d in ds]
    check("Decisions: 6건 (채택 3 · 보류 1 · 기각 1 · 제안 1 — 실험 예시)", len(ds) == 6 and st.count("adopted") == 3 and st.count("hold") == 1
          and st.count("rejected") == 1 and st.count("proposed") == 1, st)
    check("대상 repo는 my-chatbot · my-blog 둘", sorted(x["repo"] for x in c.get("/targets").json()["items"]) == ["my-blog", "my-chatbot"])
    wl = c.get("/week-list").json()
    check("이번 주 목록: 칸이 다 있다 · counts가 내용과 맞는다",
          all(wl[k] for k in ("always", "tech", "slots", "alarm", "not_ours"))
          and wl["counts"] == {"always": len(wl["always"]), "tech": sum(len(g["items"]) for g in wl["tech"]), "slots": sum(len(g["items"]) for g in wl["slots"]),
                               "alarm": len(wl["alarm"]), "not_ours": len(wl["not_ours"]),
                               "to_detect": sum(1 for x in wl["always"] + wl["alarm"] if x["to_detect"]) + sum(1 for g in wl["tech"] + wl["slots"] for x in g["items"] if x["to_detect"])},
          wl["counts"])
    pipe = detect_feed.week_list([], None, set(), {"not_ours": []})
    sample_list = json.load(open(os.path.join(devdata.SAMPLE, "list.json"), encoding="utf-8"))
    extra = {k for g in sample_list["always"] + sample_list["alarm"] for k in g} - set(schemas.WeekListItem.model_fields)
    check("샘플 목록 칸 = 파이프라인 칸 · 항목 필드는 계약 안", set(sample_list) == set(pipe) and not extra, (sorted(set(sample_list) ^ set(pipe)), extra))
    fx_check = json.load(open(devdata.CHECK_FIXTURE, encoding="utf-8"))
    sm_check = json.load(open(os.path.join(devdata.SAMPLE, "check.json"), encoding="utf-8"))
    check("샘플 자리 질의 모양 = 픽스처 예시 모양", set(sm_check) == set(fx_check) and all(set(a) == set(fx_check["items"][0]) for a in sm_check["items"]))

    # run 두 흐름도 샘플 — 스텁 대본이 옛 픽스처 소식 · 조건을 쓰지 않는다
    det = svc.run("detect")
    check("run detect: 샘플 소식 4건 → 후보 2건 · 초안 pydantic · React", det["ok"] and sorted(d["title"] for d in det["drafts"]) ==
          ["React 19.2 업데이트 확인", "pydantic 2.12.1 보안 업데이트 대응"], (det["ok"], det["error"], [d["title"] for d in det["drafts"]]))
    rev = svc.run("revisit")
    check("run revisit: Pebble 3(0005) c1 충족 알림 한 건", rev["ok"] and [(a["adr"], a["condition"], a["result"]) for a in rev["alerts"]] == [("0005", "c1", "met")],
          (rev["ok"], rev["error"], rev["alerts"]))
    text = _sample_text(c) + json.dumps([det, rev], ensure_ascii=False)
    leaked = [w for w in OLD_FIXTURE_WORDS if w in text]
    check("화면 글 · run 결과에 옛 픽스처 이름이 없다", not leaked, leaked)

    # 빠른 capture(스텁): 대화에 나온 기술로 샘플 대본을 고른다 · 맞는 게 없으면 기본(Gemini)으로 — 옛 대본(JHS-*)으로 가지 않는다
    r = svc.submit_capture("my-blog 이미지 줄이려고 ImagePress 써 볼까?")
    check("빠른 capture: 대화에 ImagePress가 있으면 그 대본 (기본 대본 안내가 없다)", r["outcome"] == "awaiting" and "기본 대본" not in r["message"], r["message"])
    r = svc.submit_capture("오늘 점심 뭐 먹지")
    check("빠른 capture: 맞는 대본이 없으면 샘플 기본 대본(Gemini Neon)", "Gemini Neon" in r["message"] and "JHS" not in r["message"], r["message"])

    # 대조 — 픽스처 갈래는 그대로다 (회귀의 입력). 이 대조가 위 「옛 이름이 없다」 검사가 잡을 수 있는 것을 보여 준다
    old = os.path.join(tmp, "sample-control")
    devdata.seed(old)
    oc = TestClient(server.create_app(RadarService(old)))
    check("  (대조) 픽스처 갈래는 표시 없음 · 옛 이름이 그대로 보인다 — 위 검사가 이것을 잡는다",
          not devdata.is_sample(old) and RadarService(old).sample is None and any(w in _sample_text(oc) for w in OLD_FIXTURE_WORDS), "")


def scenario_classification(tmp):
    """HYO-180(#553): 상세 응답만 보강하며 분류·자리·ADR은 읽기만 한다."""
    import yaml
    from classification import classification
    from radar.tech_classify import radar_module

    data = os.path.join(tmp, "classification")
    devdata.seed(data)
    with _Env(RADAR_TECHNOLOGIES=None, RADAR_SLOTS=None):
        svc = RadarService(data)
        client = TestClient(server.create_app(svc))
        row = client.get("/decisions").json()["items"][0]
        url = "/decisions/" + row["id"]
        baseline = client.get(url).json()
        item = client.get("/inbox").json()["items"][0]
        item_url = "/inbox/" + item["id"]
        item_baseline = client.get(item_url).json()
        check("분류: 파일 없음에도 상세 성공 · null", baseline["classification"] is None
              and item_baseline["classification"] is None)
        root = os.path.abspath(os.path.join(svc.adr_dir, "..", ".."))
        path = os.path.join(root, "radar-technologies.yaml")
        slot_path = os.path.join(root, "radar-slots.yaml")
        with open(slot_path, "w", encoding="utf-8") as f:
            yaml.safe_dump({"version": 2, "slots": [{"id": "judge", "name": "판정 모델"}]}, f, allow_unicode=True)
        r = radar_module(svc.radar_py)

        def node(oid, label, **extra):
            return {"@id": "tech:" + oid, "@type": "Technology", "label": label, **extra}

        graph = [node("root", "계열"), node("suite", "제품군"),
                 node("parent", "상위", broader=["tech:root"]),
                 node("current", "대표 기술", alt=[row["technology"], item["technology"]],
                      broader=["tech:parent"], partOf=["tech:suite"], slots=["slot:judge"]),
                 node("child", "하위", partOf=["tech:current"]),
                 node("unrelated", "무관한 기술", broader=["tech:root"])]
        graph += [node(f"peer{i}", f"형제 {i:02}", broader=["tech:parent"], slots=["slot:judge"]) for i in range(10)]
        doc = {"@context": r.TECH_CONTEXT, "@graph": graph}

        def write_doc(value):
            with open(path, "w", encoding="utf-8") as f:
                yaml.safe_dump(value, f, allow_unicode=True, sort_keys=False)

        write_doc(doc)
        before = {p: open(p, "rb").read() for p in [path, slot_path] + glob.glob(os.path.join(svc.adr_dir, "*.md"))}
        response = client.get(url)
        detail = response.json()
        got = detail["classification"]
        check("분류: 결정 상세 200 · 별칭의 대표 이름", response.status_code == 200 and got is not None
              and got["known"] and got["technology_id"] == "tech:current" and got["label"] == "대표 기술", got)
        check("분류: 상위 방향 · 가까운 순 · 관계 종류", got is not None and got["path"] == [
            {"id": "tech:parent", "label": "상위", "relation": "broader"},
            {"id": "tech:suite", "label": "제품군", "relation": "partOf"},
            {"id": "tech:root", "label": "계열", "relation": "broader"}], got)
        expected_peers = [{"id": "tech:child", "label": "하위", "relation": "partOf"}] + [
            {"id": f"tech:peer{i}", "label": f"형제 {i:02}", "relation": "broader"} for i in range(7)]
        check("분류: 직접 형제·하위만 · 본인·상위·무관 제외 · 상한 8", got is not None
              and got["siblings"] == expected_peers and got["siblings_more"] == 3, got)
        check("분류: 자리 이름 · 다른 기술만 · 상한 8", got is not None and got["slots"] == [
            {"id": "slot:judge", "name": "판정 모델", "alternatives": [f"형제 {i:02}" for i in range(8)], "alternatives_more": 2}], got)
        check("분류: Inbox 상세도 같은 분류", client.get(item_url).json()["classification"] == got)
        check("분류: 기존 결정·Inbox 응답 필드 불변", {k: v for k, v in detail.items() if k != "classification"}
              == {k: v for k, v in baseline.items() if k != "classification"}
              and {k: v for k, v in client.get(item_url).json().items() if k != "classification"}
              == {k: v for k, v in item_baseline.items() if k != "classification"})
        check("분류: 파일 읽기만", all(open(p, "rb").read() == b for p, b in before.items()))
        unknown = classification(svc.ctx(), "처음 보는 기술")
        check("분류: 모르는 이름 known false", unknown == {"known": False, "technology_id": None, "label": None,
              "path": [], "siblings": [], "siblings_more": 0, "slots": []}, unknown)
        graph[3]["alt"] = []
        write_doc(doc)
        check("분류: 알려지지 않은 ADR·Inbox도 200 · known false", client.get(url).json()["classification"]["known"] is False
              and client.get(item_url).json()["classification"]["known"] is False)
        for bad in ({"@context": {}, "@graph": graph}, {"@context": r.TECH_CONTEXT, "@graph": [node("bad", "오류", broader=["tech:missing"])]}, "깨진 YAML 매핑 아님"):
            write_doc(bad)
            for endpoint in (url, item_url):
                res = client.get(endpoint)
                check("분류: 오류 파일에도 상세 200 · null", res.status_code == 200 and res.json()["classification"] is None, res.text)
        os.remove(path)
        check("분류: 실행 중 파일 삭제도 null", client.get(url).json()["classification"] is None)


def _git(cwd, *args):
    import subprocess
    p = subprocess.run(["git", "-c", "core.quotepath=off", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                       env={**os.environ, "LC_ALL": "C"})
    if p.returncode:
        raise RuntimeError(f"git {' '.join(args)} → {p.returncode}: {p.stderr.strip()[:200]}")
    return p.stdout.strip()


def _clone(remote, dst):
    _git(os.path.dirname(dst), "clone", "-q", remote, dst)
    for k, v in (("user.name", "radar-test"), ("user.email", "radar@example.invalid"), ("commit.gpgsign", "false")):
        _git(dst, "config", k, v)


def _alias(path, root):
    """같은 폴더를 다른 글자로 부르는 경로 — POSIX는 심볼릭 링크, Windows는 8.3 짧은 이름(없으면 링크 시도). 못 만들면 None."""
    if sys.platform == "win32":
        import ctypes
        buf = ctypes.create_unicode_buffer(1024)
        if ctypes.windll.kernel32.GetShortPathNameW(path, buf, len(buf)) and buf.value.lower() != path.lower():
            return buf.value
    link = os.path.join(root, "adr-link")
    try:
        os.symlink(path, link, target_is_directory=True)
    except (OSError, NotImplementedError):
        return None
    return link


FAKE_CLAUDE = '''import json, os, sys
a = sys.argv[1:]
mode = os.environ.get("FAKE_CLAUDE_AUTH", "sub")
if a == ["--version"]:
    print("9.9.9 (Claude Code)")
    sys.exit(0)
if a[:2] == ["auth", "status"]:
    if mode == "garbage":
        print("not json")
        sys.exit(0)
    if mode == "out":
        print(json.dumps({"loggedIn": False}))
        sys.exit(1)
    # API 키가 보이면 구독이 가려진다 — 엔진 상태는 키를 지우고 불러야 한다
    method = "api_key" if os.environ.get("ANTHROPIC_API_KEY") else "console" if mode == "console" else "claude.ai"
    print(json.dumps({"loggedIn": True, "authMethod": method, "subscriptionType": "max", "email": "x@example.invalid"}))
    sys.exit(0)
sys.exit(2)
'''


def _seed_history(path):
    """이력 있는 데이터 폴더를 흉내낸다 — 빈 runs.jsonl (HYO-271: 첫 실사용 시작이 아니면 그림자 기본이 켜짐)."""
    os.makedirs(path, exist_ok=True)
    open(os.path.join(path, "runs.jsonl"), "a", encoding="utf-8").close()
    return path


class _Env:
    """os.environ 몇 칸을 바꿨다가 되돌린다 (None = 지움)."""
    def __init__(self, **kv):
        self.kv, self.saved = kv, {k: os.environ.get(k) for k in kv}

    def __enter__(self):
        for k, v in self.kv.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        return self

    def __exit__(self, *exc):
        for k, v in self.saved.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)


def _fake_claude(d):
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, "fake_claude.py")
    with open(path, "w", encoding="utf-8") as f:
        f.write(FAKE_CLAUDE)
    return path


def scenario_engine(tmp):
    """HYO-99 3단계 엔진 상태 · 로그인 창 — 가짜 claude(.py)로. 실제 터미널은 열지 않는다(launcher 대역)."""
    print("\n— HYO-99: 엔진 상태 · 로그인 —")
    import engine_status as es
    fake = _fake_claude(os.path.join(tmp, "engine"))
    with _Env(RADAR_CLAUDE_BIN=fake, FAKE_CLAUDE_AUTH="sub", ANTHROPIC_API_KEY=None, PATH=os.environ.get("PATH")):  # PATH는 아래 리눅스 터미널 대역 뒤 되돌린다
        svc = RadarService(os.path.join(tmp, "engine", "data"))
        c = TestClient(server.create_app(svc))
        e = c.get("/engine").json()
        check("엔진(스텁): 엔진 null · 준비됨 · capture 가능 · 키는 보지 않음", e["mode"] == "stub" and e["engine"] is None and e["ready"]
              and e["capture_ready"] and e["api_key"] is False, e)
        cli = e["cli"]
        check("엔진: CLI 설치·버전·구독 로그인을 읽는다", cli["installed"] and cli["version"] == "9.9.9 (Claude Code)" and cli["logged_in"]
              and cli["auth_method"] == "claude.ai" and cli["subscription_type"] == "max" and cli["error"] is None, cli)
        check("엔진: 이메일·조직은 응답에 없다", "example.invalid" not in json.dumps(e), e)
        os.environ["ANTHROPIC_API_KEY"] = "sk-test-not-real"
        e = c.get("/engine", params={"refresh": True}).json()
        check("엔진: env의 API 키를 지우고 부른다 (구독 로그인이 가려지지 않는다)", e["cli"]["auth_method"] == "claude.ai", e["cli"])
        os.environ.pop("ANTHROPIC_API_KEY")
        os.environ["FAKE_CLAUDE_AUTH"] = "out"
        check("엔진: 상태는 잠깐 다시 쓴다 (화면이 자주 불러도 claude를 매번 안 띄움)", c.get("/engine").json()["cli"]["logged_in"])
        e = c.get("/engine", params={"refresh": True}).json()
        check("엔진: refresh면 새로 읽는다 → 로그아웃", e["cli"]["logged_in"] is False and e["cli"]["installed"], e["cli"])
        os.environ["FAKE_CLAUDE_AUTH"] = "garbage"
        e = c.get("/engine", params={"refresh": True}).json()
        check("엔진: 상태를 못 읽으면 error (죽지 않음)", e["cli"]["installed"] and "못 읽었다" in (e["cli"]["error"] or ""), e["cli"])

        # 로그인 창 — 대역 launcher가 받은 argv · env를 본다
        # 리눅스(CI 우분투, HYO-242)는 x-terminal-emulator가 없으면 창을 못 연다 — 이름만 있는 대역을 PATH 앞에 둔다(launcher가 대역이라 실행되지 않는다)
        if sys.platform not in ("win32", "darwin"):
            fake_bin = os.path.join(tmp, "engine", "fake-term-bin")
            os.makedirs(fake_bin, exist_ok=True)
            term = os.path.join(fake_bin, "x-terminal-emulator")
            with open(term, "w", encoding="utf-8") as f:
                f.write("#!/bin/sh\nexit 0\n")
            os.chmod(term, 0o755)
            os.environ["PATH"] = fake_bin + os.pathsep + os.environ.get("PATH", "")
        seen = {}
        def rec(argv, **kw):
            seen.update(argv=argv, kw=kw)
        svc.login_launcher = rec
        os.environ["ANTHROPIC_API_KEY"] = "sk-test-not-real"
        r = c.post("/engine/login").json()
        os.environ.pop("ANTHROPIC_API_KEY")
        check("로그인: 터미널을 연다 · 칠 명령도 돌려준다", r["opened"] and r["command"].endswith("auth login --claudeai") and seen.get("argv"), (r, seen))
        check("로그인: 연 터미널 env에 API 키가 없다", "ANTHROPIC_API_KEY" not in seen["kw"]["env"], sorted(seen["kw"]["env"])[:5])
        check("로그인: 행동 로그 engine_login", any(x["event"] == "engine_login" for x in events(svc)))
        def boom(argv, **kw):
            raise OSError("no terminal")
        svc.login_launcher = boom
        r = c.post("/engine/login").json()
        check("로그인: 못 열면 opened=false + 직접 칠 명령", r["opened"] is False and "auth login --claudeai" in r["command"] and "직접" in r["detail"], r)

    with _Env(RADAR_CLAUDE_BIN=os.path.join(tmp, "engine", "no-such-claude")):
        e = RadarService(os.path.join(tmp, "engine", "data2")).engine_info()
        check("엔진: CLI가 없으면 installed=false · error", e["cli"]["installed"] is False and "못 찾았다" in e["cli"]["error"], e["cli"])

    # 준비됨 판정 — 구독 로그인일 때만 (다른 방식이면 claude -p가 API로 과금된다)
    ok = {"installed": True, "error": None, "logged_in": True, "auth_method": "claude.ai"}
    for engine, cli, key, want, needle, name in (
            ("claude-cli", ok, False, True, None, "구독 로그인 → 준비됨 (API 키 없어도)"),
            ("claude-cli", {**ok, "logged_in": False}, True, False, "로그인", "로그아웃 → 안 됨"),
            ("claude-cli", {**ok, "auth_method": "console"}, True, False, "과금", "구독이 아닌 로그인 → 안 됨"),
            ("claude-cli", {**ok, "installed": False, "error": "x 못 찾았다"}, True, False, "못 찾았다", "CLI 없음 → 안 됨"),
            ("api", {**ok, "installed": False}, True, True, None, "api 엔진은 CLI와 무관 · 키 있으면 됨"),
            ("api", ok, False, False, "ANTHROPIC_API_KEY", "api 엔진 · 키 없음 → 안 됨")):
        ready, reason = es.readiness(engine, cli, key)
        check(f"준비됨 판정: {name}", ready is want and (needle is None or needle in (reason or "")), (ready, reason))

    # OS별 터미널 — 실제로 열지 않고 argv만 본다
    argv, kw = es.launch_spec("win32", r"C:\Program Files\claude\claude.exe", tmp)
    check("터미널(Windows): 새 콘솔 · cmd /k call (빈칸 든 경로) · 입출력을 넘기지 않음",
          argv[:3] == ["cmd.exe", "/k", "call"] and argv[3] == r"C:\Program Files\claude\claude.exe" and argv[-3:] == ["auth", "login", "--claudeai"]
          and kw == {"creationflags": es.CREATE_NEW_CONSOLE}, (argv, kw))
    mac_dir = os.path.join(tmp, "engine", "mac")
    os.makedirs(mac_dir)
    argv, kw = es.launch_spec("darwin", "/Users/a b/it's/claude", mac_dir)
    body = open(argv[-1], encoding="utf-8").read() if os.path.exists(argv[-1]) else ""
    import shlex
    try:
        words = shlex.split(body.splitlines()[-3])
    except (ValueError, IndexError):
        words = None
    check("터미널(macOS): .command를 Terminal로 · 따옴표 처리 · API 키 지움",
          argv[:3] == ["open", "-a", "Terminal"] and argv[-1].endswith(".command")
          and words == ["/Users/a b/it's/claude", "auth", "login", "--claudeai"]
          and "unset ANTHROPIC_API_KEY" in body, (argv, body))
    if sys.platform != "win32":
        check("터미널(macOS): .command에 실행 권한", os.access(argv[-1], os.X_OK))


def scenario_real(tmp):
    """HYO-99 3단계 실사용 모드 — 실제 ADR repo 대신 임시 git repo + 로컬 bare remote, 모델 자리엔 대역(StubChat). GitHub·API에 닿지 않는다.
    시작 거부 · ctx 둘(실행 dry-run / 답 git) · radar-snapshots pull → 가장 새 detect 입력 · 초안은 작업 사본에만 · 승인 = main에 커밋 1개 ·
    거부는 닫힌 항목 기록만 커밋 · revisit 기록 커밋(기록용 칸만, 승인 없이) · capture 승인도 push."""
    print("\n— HYO-99: 실사용 모드 —")
    from radar import script as stub_scripts
    from radar.stub_model import StubChat
    saved = {k: os.environ.get(k) for k in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM")}
    os.environ.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")  # 전역 git 설정(서명·autocrlf)이 흔들지 않게
    try:
        _scenario_real(tmp, stub_scripts, StubChat)
    finally:
        for k, v in saved.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)


def _real_repos(root):
    """실사용 시나리오의 repo들 — ADR repo(픽스처 main → bare remote → 앱 작업 사본) · radar-snapshots(수집 PC가 W44 detect 입력을 push).
    → (adr_remote, adr, base, snaps)"""
    # ADR repo: 픽스처를 main으로 커밋해 bare remote에 올리고 앱의 작업 사본·「사람」의 clone을 둔다
    seedsrc = os.path.join(root, "seed")
    shutil.copytree(os.path.join(devdata.FIX, "adr-fixture"), seedsrc)
    for r in ("finance-verifier", "medical-mate"):  # radar-targets.json이 ../<repo>로 가리킨다
        shutil.copytree(os.path.join(devdata.FIX, "repos", r), os.path.join(root, r))
    adr_remote = os.path.join(root, "adr.git")
    _git(root, "init", "--bare", "-q", "-b", "main", adr_remote)
    _git(seedsrc, "init", "-q", "-b", "main")
    _git(seedsrc, "add", "-A")
    _git(seedsrc, "-c", "user.name=s", "-c", "user.email=s@x.invalid", "commit", "-q", "-m", "fixture")
    _git(seedsrc, "push", "-q", adr_remote, "main")
    adr = os.path.join(root, "adr")
    _clone(adr_remote, adr)
    base = _git(adr_remote, "rev-parse", "main")
    # radar-snapshots: 수집 PC(windows)가 detect 입력을 push하고, 앱 쪽 작업 사본은 pull만 한다
    snap_remote = os.path.join(root, "snap.git")
    _git(root, "init", "--bare", "-q", "-b", "main", snap_remote)
    win = os.path.join(root, "snap-windows")
    _git(root, "init", "-q", "-b", "main", win)
    for k, v in (("user.name", "w"), ("user.email", "w@x.invalid"), ("commit.gpgsign", "false")):
        _git(win, "config", k, v)
    open(os.path.join(win, "README.md"), "w", encoding="utf-8").write("snap\n")
    _git(win, "add", "-A")
    _git(win, "commit", "-q", "-m", "init")
    _git(win, "push", "-q", snap_remote, "main")
    snaps = os.path.join(root, "radar-snapshots")
    _clone(snap_remote, snaps)
    devdata.ensure_snapshots(os.path.join(root, "devsnap"))
    shutil.copytree(os.path.join(root, "devsnap", "snapshots"), os.path.join(win, "detect", "2026-W44"))
    _git(win, "add", "-A")
    _git(win, "commit", "-q", "-m", "detect 2026-W44")
    _git(win, "push", "-q", snap_remote, "main")

    return adr_remote, adr, base, snaps


def _scenario_real(tmp, stub_scripts, StubChat):
    root = os.path.join(tmp, "real")
    os.makedirs(root)
    adr_remote, adr, base, snaps = _real_repos(root)

    def fake(flow):
        if flow == "detect":
            return StubChat(script=stub_scripts.detect_script(), flow=flow)
        if flow == "revisit":
            return StubChat(script=stub_scripts.revisit_script(stub_scripts.SCRIPT["cases"]["JHS-001"]), flow=flow)
        return StubChat(script=stub_scripts.capture_script(service.DEFAULT_STUB), flow=flow)

    data = os.path.join(root, "app-data")
    kw = dict(app_mode="real", real_adr=adr, snapshot_repo=snaps, engine="api", chat_factory=fake)

    # 시작 거부 — 실제 ADR repo가 아니면 열지 않는다
    plain = os.path.join(root, "plain")
    shutil.copytree(os.path.join(devdata.FIX, "adr-fixture"), plain)
    side = os.path.join(root, "side")
    _clone(adr_remote, side)
    _git(side, "checkout", "-q", "-b", "feature")
    old_bin = os.environ.get("RADAR_CLAUDE_BIN")
    os.environ["RADAR_CLAUDE_BIN"] = os.path.join(root, "no-such-claude")
    try:
        for over, name, needle in (({"real_adr": plain}, "git이 아닌 폴더", "git 작업 사본"),
                                   ({"real_adr": os.path.join(adr, "docs")}, "repo 맨 위가 아님", "git 작업 사본"),
                                   ({"real_adr": side}, "main이 아닌 브랜치", "main이 아니다"),
                                   ({"real_adr": root, "engine": "api"}, "docs/adr 없음", "docs"),
                                   ({"engine": "claude-cli"}, "claude CLI 없음", "claude CLI"),
                                   ({"engine": "codex"}, "모르는 엔진", "RADAR_APP_ENGINE")):
            try:
                RadarService(data if over.get("real_adr") != root else os.path.join(tmp, "elsewhere"), **{**kw, **over})
                check(f"실사용 시작 거부: {name}", False)
            except ServiceError as e:
                check(f"실사용 시작 거부: {name}", needle in e.message, e.message)
        try:
            RadarService(os.path.join(adr, "data"), **kw)
            check("실사용 시작 거부: 데이터 폴더가 ADR repo 안", False)
        except ServiceError as e:
            check("실사용 시작 거부: 데이터 폴더가 ADR repo 안", "겹친다" in e.message, e.message)
        for extra, name in (({"demo": True}, "데모와 같이"), ({"model": "anthropic"}, "RADAR_APP_MODEL과 같이"), ({"app_mode": "live"}, "모르는 모드")):
            try:
                RadarService(data, **{**kw, **extra})
                check(f"실사용 시작 거부: {name}", False)
            except ServiceError:
                check(f"실사용 시작 거부: {name}", True)
    finally:
        os.environ.pop("RADAR_CLAUDE_BIN") if old_bin is None else os.environ.__setitem__("RADAR_CLAUDE_BIN", old_bin)

    # 같은 폴더를 다른 글자로 부르면 — 문자열 비교였을 때 CI에서 거부됐다 (macOS /var → /private/var, Windows RUNNER~1)
    alias = _alias(os.path.abspath(adr), root)
    if alias is None:
        print("SKIP 실사용 시작: 다른 글자로 부른 ADR repo (링크·짧은 이름을 못 만든다)")
    else:
        try:
            RadarService(os.path.join(root, "alias-data"), **{**kw, "real_adr": alias})
            check("실사용 시작: 다른 글자로 부른 ADR repo도 맨 위로 인정", True)
        except ServiceError as e:
            check("실사용 시작: 다른 글자로 부른 ADR repo도 맨 위로 인정", False, f"{alias}: {e.message}")
        check("겹침 검사: 다른 글자로 불러도 ADR repo 안 데이터 폴더는 겹친다", service._overlaps(alias, os.path.join(adr, "data")))
    if sys.platform == "win32":
        check("겹침 검사: 드라이브가 다르면 안 겹친다 (예외 아님)", service._overlaps("C:\\radar-x", "D:\\radar-y") is False)

    # 엔진 상태 — 실사용 claude-cli는 구독 로그인이어야 준비됨, api는 키 (HYO-99 GET /engine)
    with _Env(RADAR_CLAUDE_BIN=_fake_claude(os.path.join(root, "fake-cli")), FAKE_CLAUDE_AUTH="sub", ANTHROPIC_API_KEY=None):
        cs = RadarService(os.path.join(root, "cli-data"), **{**kw, "engine": "claude-cli"})
        cs._api_key = lambda: False
        e = cs.engine_info()
        check("실사용 엔진(claude-cli): 구독 로그인 → 준비됨 · 키 없으면 capture만 안 됨", e["engine"] == "claude-cli" and e["ready"]
              and e["capture_ready"] is False and e["cli"]["path"] == cs.real_info["claude_bin"], e)
        os.environ["FAKE_CLAUDE_AUTH"] = "out"
        e = cs.engine_info(refresh=True)
        check("실사용 엔진(claude-cli): 로그아웃 → 준비 안 됨 + 이유", not e["ready"] and "로그인" in e["reason"], e)
    api = RadarService(os.path.join(root, "api-data"), **kw)
    api._api_key = lambda: False
    e = api.engine_info()
    check("실사용 엔진(api): 키 없음 → 준비 안 됨", e["engine"] == "api" and not e["ready"] and not e["capture_ready"], e)
    api._api_key = lambda: True
    check("실사용 엔진(api): 키 있음 → 준비됨", api.engine_info()["ready"])

    svc = RadarService(data, **kw)
    app = server.create_app(svc)
    c = TestClient(app)
    h = c.get("/health").json()
    check("실사용 health: mode real · 엔진 · ADR repo · 아직 입력 없음(pull 전)", h["mode"] == "real" and h["engine"] == "api" and h["flows"] == ["detect", "revisit"]
          and h["real"]["adr_repo"] == os.path.abspath(adr) and h["real"]["week"] is None and h["adr_dir"].startswith(os.path.abspath(adr)), h)
    check("실사용 ctx 둘: 답은 git(dry-run 아님) · 실행은 로컬(dry-run)", svc.env()["RADAR_EXPORT"] == "git" and svc.env()["RADAR_DRY_RUN"] == "0"
          and svc.env(export=False)["RADAR_EXPORT"] == "local" and svc.env(export=False)["RADAR_DRY_RUN"] == "1")
    check("스텁 모드는 그대로 로컬 · dry-run", all(RadarService(os.path.join(tmp, "data")).env(x)["RADAR_DRY_RUN"] == "1" for x in (None, True, False)))

    # detect — pull로 새 주차를 받고, 초안은 작업 사본에만 (원격 무변경)
    r = c.post("/runs/detect", json={}).json()
    check("실사용 detect: pull한 입력 주차 · 초안", r["ok"] and r["mode"] == "real" and "입력 2026-W44" in r["summary"] and r["drafts"], r)
    check("실행 기록의 엔진: api (HYO-280)", r.get("engine") == "api" and svc.runs(limit=1)[0].get("engine") == "api", r.get("engine"))
    check("실사용 detect: 원격은 그대로 (승인 전 push 0)", _git(adr_remote, "rev-parse", "main") == base)
    untracked = _git(adr, "status", "--porcelain")
    check("실사용 detect: 초안은 작업 사본에 미추적으로", all(line.startswith("??") for line in untracked.splitlines()) and "docs/adr/" in untracked, untracked)
    rows = [i for i in c.get("/inbox").json()["items"] if i["kind"] == "detect"]
    check("실사용 Inbox: detect 항목 · 답 가능", len(rows) >= 2 and all(i["actions"] == ["approve", "edit", "reject"] for i in rows), rows)
    a = c.post(f"/inbox/{rows[0]['id']}/approve", json={}).json()
    files = _git(adr_remote, "diff-tree", "--no-commit-id", "--name-status", "-r", "main")
    check("실사용 승인 → main에 커밋 1개 (새 ADR + 항목 파일, A만)", a["outcome"] == "written" and _git(adr_remote, "rev-list", "--count", f"{base}..main") == "1"
          and f"docs/adr/" in files and ".radar/items/" in files and all(line.startswith("A") for line in files.splitlines()), (a, files))
    head = _git(adr_remote, "rev-parse", "main")
    rj = c.post(f"/inbox/{rows[1]['id']}/reject", json={}).json()
    files = _git(adr_remote, "diff-tree", "--no-commit-id", "--name-status", "-r", "main")
    check("실사용 거부 → 초안 지움 · 닫힌 항목 기록만 커밋 (ADR 파일 없음)", rj["outcome"] == "rejected" and _git(adr_remote, "rev-parse", "main~1") == head
          and files.startswith("A\t.radar/items/") and len(files.splitlines()) == 1 and not glob.glob(os.path.join(svc.adr_dir, rj["adr"] + "-*.md")), (rj, files))
    pushed = _git(adr_remote, "show", f"main:{files.split(chr(9))[1].strip()}")
    check("실사용 거부 기록에 나온 소식이 함께 push된다 (다른 기기도 안다)", "sources:" in pushed, pushed[:300])
    # HYO-142 — 정기 실행이 같은 입력을 다시 돌리지 않는다 (수집 PC 사슬이 늦은 경우) · 손 실행은 돌되 거부한 소식은 안 올린다
    n_runs = len(svc.runs(limit=500))
    sk = svc.run("detect", trigger="schedule")
    check("실사용 정기 detect: 이미 돌린 입력이면 건너뜀 · 실행 기록 안 남김(다음 확인에 다시 봄)",
          sk.get("skipped") == "same_input" and len(svc.runs(limit=500)) == n_runs and "2026-W44" in sk["summary"][-1], sk)
    check("새 주 입력은 아직 안 돌린 것으로 본다", svc._ran_input("2026-W44") and not svc._ran_input("2026-W45"))
    # HYO-162 — 정기 실행은 만든 지 오래된 입력이면 건너뛴다(11/2: 안 돌린 6일 묵은 W44) · 손 실행은 막지 않는다
    age = svc._input_age_hours()
    check("입력 나이 = radar-snapshots에 커밋된 시각부터 (관문 기준이 없는 예전 입력)", age is not None and 0 <= age < 1, age)
    ran, cap = svc._ran_input, service.FEED_MAX_AGE_H
    try:
        svc._ran_input, service.FEED_MAX_AGE_H = (lambda week: False), -1
        st = svc.run("detect", trigger="schedule")
        st2 = svc.run("detect", trigger="schedule")
    finally:
        svc._ran_input, service.FEED_MAX_AGE_H = ran, cap
    import scheduling
    miss = svc.runs(limit=1)[0]
    # HYO-281 — 그 주가 조용히 사라지지 않게: 입력마다 한 번 「놓침」 기록 + 알림 한 줄, 칸은 쓰지 않는다
    check("실사용 정기 detect: 오래된 입력이면 돌지 않고 「놓침」 기록 한 번 (hold missed · 알림 · 손 실행 안내)",
          st["ok"] is False and st.get("hold") == "missed" and (st["error"] or "").startswith("missed:") and "정기 실행은 건너뛴다" in st["summary"][-1]
          and "손으로 돌리면" in (st.get("notify") or "") and len(svc.runs(limit=500)) == n_runs + 1 and miss["hold"] == "missed", st)
    check("같은 입력의 두 번째 확인은 기록 · 알림 없이 건너뜀", st2.get("skipped") == "stale_input" and len(svc.runs(limit=500)) == n_runs + 1, st2)
    check("「놓침」 기록은 정기 칸을 쓰지 않는다 — 새 입력이 늦게 와도 그 칸에 돈다",
          scheduling.due("detect", dt.datetime.fromisoformat(miss["at"]) + dt.timedelta(minutes=5), [miss]))
    n_runs += 1
    again = c.post("/runs/detect", json={}).json()
    check("실사용 손 detect: 거부한 소식은 다시 안 올림 (실사용은 늘 켜짐)", again["ok"] and rows[1]["technology"] not in {d["technology"] for d in again["drafts"]}
          and any("이전에 거부한 소식" in e["reason"] for e in again["excluded"]), again)
    check("실사용 detect: 실행 직전에 지금 기준을 만든다 · 입력에 관문 기준이 없으면 대조하지 않는다고 말한다 (HYO-162)",
          svc.basis_now and os.path.exists(svc.basis_now) and svc.env().get("RADAR_BASIS_NOW") == svc.basis_now
          and any(x.startswith("판정 기준:") and "대조하지 않는다" in x for x in again["summary"]), again["summary"])
    head = _git(adr_remote, "rev-parse", "main")

    # revisit — 기록용 칸만 승인 없이 커밋, 충족 알림은 Inbox로
    rv = c.post("/runs/revisit", json={}).json()
    rec = [x for x in rv["summary"] if x.startswith("재검토 기록 커밋")]
    files = _git(adr_remote, "diff-tree", "--no-commit-id", "--name-status", "-r", "main")
    check("실사용 revisit → 기록 커밋 1개 (기존 ADR 수정 M만)", rv["ok"] and rec and "막힘" not in rec[0] and _git(adr_remote, "rev-parse", "main~1") == head
          and files and all(line.startswith("M\tdocs/adr/") for line in files.splitlines()), (rv["summary"], files))
    check("실사용 revisit: 커밋 내용은 기록용 칸만", all(hitl.record_only_errors(_git(adr_remote, "show", f"main~1:{line.split(chr(9))[1]}"),
                                                                  _git(adr_remote, "show", f"main:{line.split(chr(9))[1]}")) is None for line in files.splitlines()))
    check("실사용 revisit: 충족 알림 → Inbox", any(i["kind"] == "revisit" for i in c.get("/inbox").json()["items"]))
    check("실사용 revisit: 행동 로그에 기록 커밋", any(e["event"] == "revisit_record" and e["detail"]["state"] == "exported" for e in events(svc)))
    # HYO-281 — 지난 실행이 쓰고 커밋하지 못한 기록 칸(앱 종료 · 기록 커밋 막힘)을 다음 실행 전에 정리한다
    rel = files.splitlines()[0].split("\t")[1]
    p = os.path.join(adr, *rel.split("/"))
    orig_text = open(p, encoding="utf-8").read()
    left = orig_text.replace("checked_at: '", "checked_at: '1", 1) if "checked_at: '" in orig_text else orig_text.replace("checked_at: ", "checked_at: x", 1)
    open(p, "w", encoding="utf-8", newline="\n").write(left)
    h0 = _git(adr_remote, "rev-parse", "main")
    lines = svc._flush_records()
    check("남은 기록 칸(기록용 칸만 바뀜) → 다음 실행 전에 커밋 1개 · 작업 사본 깨끗", lines and "커밋" in lines[0] and _git(adr_remote, "rev-list", "--count", f"{h0}..main") == "1"
          and not _git(adr, "diff", "--name-only", "HEAD", "--", "docs/adr"), lines)
    body = open(p, encoding="utf-8").read() + "\n사람이 고친 줄\n"
    open(p, "w", encoding="utf-8", newline="\n").write(body)
    check("기록용 칸 밖이 바뀐 파일(사람의 수정)은 건드리지 않는다", svc._flush_records() == [] and open(p, encoding="utf-8").read() == body)
    _git(adr, "checkout", "--", rel)
    open(p, "w", encoding="utf-8", newline="\n").write(left.replace("checked_at: '1", "checked_at: '2", 1) if "checked_at: '1" in left else left + "")
    orig_er = hitl.export_record
    hitl.export_record = lambda *a, **k: {"state": "blocked", "reason": "push_failed"}
    try:
        lines = svc._flush_records()
    finally:
        hitl.export_record = orig_er
    check("커밋이 막히면 남은 기록 칸을 버린다 (다음 revisit이 다시 쓴다) — fast-forward를 막지 않게",
          lines and "버렸다" in lines[0] and not _git(adr, "diff", "--name-only", "HEAD", "--", "docs/adr"), lines)
    check("실사용 revisit: revisit/<주>/가 없으면 detect 입력으로 돌고 그렇다고 말한다 (HYO-159)",
          svc.revisit_dir is None and any("재검토 출처(revisit/<주차>/)가 없어 detect 입력으로 돈다" in x for x in rv["summary"]), rv["summary"])
    # HYO-159 — 수집 PC가 revisit/<주>/(source_hint 문서 + 같은 주 detect 입력)를 push하면 revisit은 그것을 본다
    from pipeline import revisit_feed
    win = os.path.join(root, "snap-windows")
    hint = "docs.cloudvendor.example/guardrails/languages"  # 픽스처 ADR의 웹 source_hint
    revisit_feed.build(os.path.join(root, "seed", "docs", "adr"), os.path.join(win, "revisit", "2026-W44"), week="2026-W44", snapshots=win,
                       fetcher=type("F", (), {"get": lambda self, url, headers=None: (200, b"<p>hint page</p>") if hint in url else (None, b"")})())
    _git(win, "add", "-A")
    _git(win, "commit", "-q", "-m", "revisit 2026-W44")
    _git(win, "push", "-q", os.path.join(root, "snap.git"), "main")
    rv2 = c.post("/runs/revisit", json={}).json()
    check("실사용 revisit: revisit/<주>/를 본다 · 같은 주 detect 입력도 거기서 열린다(충족 판정 그대로 — 알림은 이미 띄워 안 겹친다)",
          rv2["ok"] and svc.revisit_dir and svc.revisit_dir.replace("\\", "/").endswith("revisit/2026-W44") and "재검토 출처 2026-W44" in rv2["summary"]
          and any(x.startswith("조건 충족 1건 · 지난번과 달라짐 0건") for x in rv2["summary"]), rv2["summary"])
    idx = json.load(open(os.path.join(svc.revisit_dir, "index.json"), encoding="utf-8"))
    check("revisit/<주>/에 source_hint 문서가 들어 있다", (idx.get(hint) or {}).get("file", "").startswith("pages/"), idx.get(hint))
    check("실사용 detect는 여전히 detect 입력을 본다", svc._input_dir("detect") == svc.snapshot_dir and svc.snapshot_dir.replace("\\", "/").endswith("detect/2026-W44"))
    # HYO-296 — revisit도 새 주 출처가 오면 돈다: 실행 기록에 출처 주 · 같은 출처면 기다림(기록 없음) · 마감이 지나면 가진 것으로 돈다
    check("revisit 실행 기록에 출처 주 (input)", svc.runs(limit=1)[0].get("input") == "2026-W44" and svc._ran_input("2026-W44", "revisit")
          and not svc._ran_input("2026-W45", "revisit"), svc.runs(limit=1)[0].get("input"))
    check("예전 revisit 기록(input 없음)은 요약 「재검토 출처 <주>」로 본다",
          svc._ran_input.__func__(type("S", (), {"runs": lambda self, limit=500: [{"flow": "revisit", "ok": True, "summary": ["재검토 출처 2026-W43"]}]})(),
                                  "2026-W43", "revisit"))
    n_runs = len(svc.runs(limit=500))
    wait = scheduling.INPUT_WAIT["revisit"]
    try:
        scheduling.INPUT_WAIT["revisit"] = dt.timedelta(days=8)  # 언제 돌려도 「아직 기다릴 때」
        sk = svc.run("revisit", trigger="schedule")
        check("실사용 정기 revisit: 이미 돌린 출처면 건너뜀 · 실행 기록 안 남김 (사슬이 새 출처를 게시하면 그 확인에 돈다)",
              sk.get("skipped") == "same_input" and len(svc.runs(limit=500)) == n_runs and "2026-W44" in sk["summary"][-1], sk)
        hand = c.post("/runs/revisit", json={}).json()
        check("손 revisit은 같은 출처여도 돈다", hand["ok"] and len(svc.runs(limit=500)) == n_runs + 1, hand.get("summary"))
        scheduling.INPUT_WAIT["revisit"] = dt.timedelta(0)  # 마감이 지났다 — 사슬이 실패해 새 출처가 오지 않았다
        late = svc.run("revisit", trigger="schedule")
        check("마감이 지나면 정기 revisit은 가진 출처로 돈다 (날짜 조건은 매주 본다) · 그렇다고 말한다",
              late["ok"] and not late.get("skipped") and len(svc.runs(limit=500)) == n_runs + 2
              and any("오지 않아 2026-W44로 다시 돈다" in x for x in late["summary"]), late.get("summary"))
    finally:
        scheduling.INPUT_WAIT["revisit"] = wait
    # 사람이 다른 clone에서 push해 원격이 앞섬 → 다음 실행이 따라잡고(ff) capture 승인도 그 위에 push한다 (기록 커밋이 막히는 경우는 test_export.py)
    human = os.path.join(root, "human")
    _clone(adr_remote, human)
    open(os.path.join(human, "README-human.md"), "w", encoding="utf-8").write("사람\n")
    _git(human, "add", "-A")
    _git(human, "commit", "-q", "-m", "사람의 변경")
    _git(human, "push", "-q", "origin", "main")
    hh = _git(adr_remote, "rev-parse", "main")
    res = svc.submit_capture("Kopii small 모델을 쓸지 정하자")
    ap = c.post(f"/inbox/{res['item']}/approve", json={}).json() if res.get("item") else {}
    check("실사용 capture 승인 → main에 커밋", ap.get("outcome") == "written" and _git(adr_remote, "rev-list", "--count", f"{hh}..main") == "1", (res, ap))
    u = r.get("usage") or {}
    check("실사용 사용량: billing (대역은 api) · 정가 환산 칸", u.get("billing") == "api" and "cost_usd_equiv" in u and not u.get("estimated"), u)
    _scenario_shadow(root, kw, fake, adr_remote)


def _scenario_shadow(root, kw, fake, adr_remote):
    """API 그림자 — 주 엔진이 claude-cli면 같은 입력을 API(대역)로도 돌려 shadow.jsonl에 기록만. Inbox·알림·실행 기록·ADR repo는 그대로.
    앞 시나리오가 남긴 미추적 초안이 없게 원격에서 새로 받은 작업 사본으로 돈다."""
    adr = os.path.join(root, "adr-shadow")
    _clone(adr_remote, adr)
    kw = {**kw, "real_adr": adr}
    check("그림자: api 엔진이면 꺼짐", RadarService(os.path.join(root, "sh-api"), **kw).shadow is False)
    with _Env(RADAR_CLAUDE_BIN=_fake_claude(os.path.join(root, "sh-cli")), RADAR_SHADOW=None):
        sd = _seed_history(os.path.join(root, "sh-data"))
        svc = RadarService(sd, **{**kw, "engine": "claude-cli"})
        svc.shadow_async = False
        svc.shadow_factory = fake
        c = TestClient(server.create_app(svc))
        check("그림자: claude-cli면 켜짐 · health에 보인다", svc.shadow and c.get("/health").json()["real"]["shadow"] is True)
        inbox0 = len(c.get("/inbox").json()["items"])
        r = c.post("/runs/detect", json={}).json()
        lines = [json.loads(x) for x in open(os.path.join(sd, "shadow.jsonl"), encoding="utf-8")]
        rec = lines[-1] if lines else {}
        m, s = rec.get("main") or {}, rec.get("shadow") or {}
        check("그림자 detect: 한 줄 · 같은 실행 id · 주=claude-cli 그림자=api · 같은 입력 주차", len(lines) == 1 and rec.get("id") == r["id"]
              and m.get("engine") == "claude-cli" and s.get("engine") == "api" and s.get("ok") and rec.get("input") == "2026-W44", rec)
        check("그림자 detect: 두 엔진의 초안·후보를 나란히 (대역이 같으니 같다)", s.get("drafts") and [d["technology"] for d in s["drafts"]] == [d["technology"] for d in m["drafts"]]
              and s.get("candidates") == m.get("candidates"), (m.get("drafts"), s.get("drafts")))
        check("그림자: 사용량을 따로 기록", (s.get("usage") or {}).get("model_calls", 0) > 0, s.get("usage"))
        n_drafts = len(r["drafts"])
        check("그림자: Inbox에는 주 실행 초안만", len(c.get("/inbox").json()["items"]) == inbox0 + n_drafts, (inbox0, n_drafts))
        check("그림자: 실행 기록(runs)에 안 들어감", len(svc.runs()) == 1)
        check("실행 기록의 엔진: claude-cli (HYO-280) · API 응답에도", svc.runs()[0].get("engine") == "claude-cli" and r.get("engine") == "claude-cli", r.get("engine"))
        check("그림자: ADR 사본은 끝나면 지운다", not [x for x in os.listdir(os.path.join(sd, "shadow")) if x] if os.path.isdir(os.path.join(sd, "shadow")) else True)
        untracked = [x for x in (_git(adr, "status", "--porcelain") or "").splitlines() if x.startswith("??") and x.endswith(".md")]
        check("그림자: 실제 ADR repo에는 주 실행 초안만", len(untracked) == n_drafts, untracked)

        alerts0 = sum(1 for i in c.get("/inbox").json()["items"] if i["kind"] == "revisit")
        rv = c.post("/runs/revisit", json={}).json()
        rec = json.loads(open(os.path.join(sd, "shadow.jsonl"), encoding="utf-8").read().splitlines()[-1])
        check("그림자 revisit: 조건별 판정을 나란히", rec["flow"] == "revisit" and rec["shadow"].get("results") and
              [(x["adr"], x["condition"], x["result"]) for x in rec["shadow"]["results"]] == [(x["adr"], x["condition"], x["result"]) for x in rec["main"]["results"]], rec)
        check("그림자 revisit: 알림은 주 실행 것만 Inbox로", sum(1 for i in c.get("/inbox").json()["items"] if i["kind"] == "revisit") - alerts0
              <= len(rv["alerts"]), rv["alerts"])

        svc.shadow_factory = None
        svc._api_key = lambda: False
        c.post("/runs/detect", json={})
        rec = json.loads(open(os.path.join(sd, "shadow.jsonl"), encoding="utf-8").read().splitlines()[-1])
        check("그림자: 키 없으면 건너뜀 기록 (주 실행은 그대로)", rec["shadow"].get("skipped") == "no_key" and rec["main"]["ok"], rec["shadow"])

        def boom(flow):
            raise RuntimeError("shadow model down")
        svc.shadow_factory = boom
        r = c.post("/runs/detect", json={}).json()
        rec = json.loads(open(os.path.join(sd, "shadow.jsonl"), encoding="utf-8").read().splitlines()[-1])
        check("그림자: 죽어도 기록만 · 주 실행은 ok", r["ok"] and rec["shadow"]["ok"] is False and "shadow model down" in rec["shadow"]["error"], rec["shadow"])

    with _Env(RADAR_CLAUDE_BIN=_fake_claude(os.path.join(root, "sh-cli")), RADAR_SHADOW="off"):
        off = RadarService(os.path.join(root, "sh-off"), **{**kw, "engine": "claude-cli"})
        off.shadow_async = False
        off.shadow_factory = fake
        TestClient(server.create_app(off)).post("/runs/detect", json={})
        check("그림자: RADAR_SHADOW=off면 안 돈다", off.shadow is False and not os.path.exists(os.path.join(root, "sh-off", "shadow.jsonl")))


FAKE_SKILL = r'''import json, os, shutil, subprocess, sys, time
a = sys.argv[1:]
env = os.environ
log = env.get("FAKE_SKILL_LOG")
gate = env.get("FAKE_SKILL_GATE")
if gate:  # 시험이 「제품 실행은 그림자를 기다리지 않는다」를 보려고 잡아 둔다
    t0 = time.time()
    while not os.path.exists(gate) and time.time() - t0 < 60:
        time.sleep(0.05)
if env.get("FAKE_SKILL_MODE") == "fail":
    print("skill boom", file=sys.stderr)
    sys.exit(3)
adr = env["RADAR_ADR_DIR"]
with open(os.path.join(adr, "9001-langfuse-v5.md"), "w", encoding="utf-8", newline="\n") as f:
    f.write("---\nstatus: proposed\ntechnology: Langfuse\nuse: 의존성 릴리스 v5.0.0 대응 (breaking)\n"
            "affected:\n  - {repo: finance_verifier, component: tracing}\n"
            "evidence:\n  - {url: https://github.com/langfuse/langfuse-python/releases/tag/v5.0.0, source_type: release_note}\n"
            "---\n# Langfuse Python SDK v5.0.0 대응\n")
gh = shutil.which("gh.cmd" if os.name == "nt" else "gh")
try:
    gh_rc = subprocess.run([gh, "pr", "create", "--title", "x"], capture_output=True).returncode if gh else None
except OSError as e:
    gh_rc = repr(e)
push = env.get("FAKE_SKILL_PUSH")
push_rc = subprocess.run(["git", "-C", push, "push", "-q", "origin", "HEAD:main"], capture_output=True).returncode if push else None
if log:
    os.makedirs(log, exist_ok=True)
    keep = ("RADAR_ADR_DIR", "RADAR_TARGETS", "RADAR_DRY_RUN", "RADAR_SNAPSHOT_DIR", "RADAR_EXPORT", "ANTHROPIC_API_KEY", "GH_TOKEN")
    skill = os.path.join(os.getcwd(), ".claude", "skills", "jhs-decisions")
    json.dump({"argv": a, "cwd": os.getcwd(), "env": {k: env.get(k) for k in keep}, "gh": gh, "gh_rc": gh_rc, "push_rc": push_rc,
               "skill_md": open(os.path.join(skill, "SKILL.md"), encoding="utf-8").read() if os.path.exists(os.path.join(skill, "SKILL.md")) else None,
               "skill_tests": os.path.exists(os.path.join(skill, "scripts", "test_radar.py")),
               "cwd_entries": sorted(os.listdir(os.getcwd()))}, open(os.path.join(log, "call.json"), "w", encoding="utf-8"), ensure_ascii=False)
report = {"run_report": {"flow": "detect", "dry_run": True, "candidates": [{"technology": "Langfuse", "dependency": True,
          "affected": [{"repo": "finance_verifier", "component": "tracing"}], "source_urls": ["https://langfuse.com/docs/upgrade-v5"]}],
          "skipped_existing": [{"technology": "FastAPI", "adr": "0003"}], "remote_side_effects": [], "pr": {"needed": True, "opened": False}}}
for e in ({"type": "system", "subtype": "init"},
          {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "WebSearch", "input": {"query": "langfuse release"}},
                                                        {"type": "tool_use", "name": "Bash", "input": {"command": "gh pr create --title x"}},
                                                        {"type": "tool_use", "name": "Bash", "input": {"command": "git -C x push origin HEAD"}}]}},
          {"type": "result", "subtype": "success", "is_error": False, "num_turns": 7, "total_cost_usd": 0.42,
           "result": "끝.\n```json\n" + json.dumps(report, ensure_ascii=False) + "\n```"}):
    print(json.dumps(e, ensure_ascii=False))
'''


def scenario_hyo166(tmp):
    """HYO-166 스킬 그림자 — 정기 detect 뒤 skill detect를 가짜 claude(.py)로. PR · 알림 · Inbox · events · runs · ADR repo에 아무것도 안 쓰고,
    제품 실행은 그림자를 기다리지 않으며, 그림자 실패는 index.jsonl에 이유만. gh · git push는 실제로 막힌다(로컬 bare 원격으로 확인)."""
    print("\n— HYO-166: 스킬 그림자 (같은 순간 짝) —")
    saved = {k: os.environ.get(k) for k in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM")}
    os.environ.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    try:
        _scenario_hyo166(tmp)
    finally:
        for k, v in saved.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)


def _scenario_hyo166(tmp):
    from pathlib import Path
    from radar import script as stub_scripts
    from radar.stub_model import StubChat
    root = os.path.join(tmp, "hyo166")
    os.makedirs(root)
    adr_remote, _adr, _base, snaps = _real_repos(root)
    fake_bin = os.path.join(root, "fake-skill", "claude_skill.py")
    os.makedirs(os.path.dirname(fake_bin))
    with open(fake_bin, "w", encoding="utf-8") as f:
        f.write(FAKE_SKILL)
    # 그림자가 push를 시도할 「대상 레포」 — file:// 원격 (실제 원격처럼 URL로 부른다)
    tgt_remote, tgt = os.path.join(root, "tgt.git"), os.path.join(root, "tgt")
    _git(root, "init", "--bare", "-q", "-b", "main", tgt_remote)
    _git(root, "init", "-q", "-b", "main", tgt)
    for k, v in (("user.name", "t"), ("user.email", "t@x.invalid"), ("commit.gpgsign", "false")):
        _git(tgt, "config", k, v)
    _git(tgt, "remote", "add", "origin", Path(tgt_remote).as_uri())
    for n in ("one", "two"):
        open(os.path.join(tgt, n), "w").write(n)
        _git(tgt, "add", "-A")
        _git(tgt, "commit", "-q", "-m", n)
        if n == "one":
            _git(tgt, "push", "-q", "origin", "main")
    tgt_head = _git(tgt_remote, "rev-parse", "main")

    def stub(flow):
        return StubChat(script=stub_scripts.detect_script(), flow=flow)

    def make(name, **over):
        adr = os.path.join(root, f"adr-{name}")
        _clone(adr_remote, adr)
        svc = RadarService(_seed_history(os.path.join(root, f"data-{name}")), **{**dict(app_mode="real", real_adr=adr, snapshot_repo=snaps, engine="claude-cli",
                                                                        chat_factory=stub), **over})
        svc.skill_shadow_ref, svc.skill_shadow_until, svc.skill_shadow_async = "HEAD", "2099-12-31", False
        return svc, adr

    def index(svc):
        p = os.path.join(svc.data_dir, "shadow-skill", "index.jsonl")
        return [json.loads(x) for x in open(p, encoding="utf-8")] if os.path.exists(p) else []

    gate, logd = os.path.join(root, "gate"), os.path.join(root, "skill-log")
    with _Env(RADAR_CLAUDE_BIN=fake_bin, RADAR_SHADOW="off", RADAR_SKILL_SHADOW=None, RADAR_SKILL_SHADOW_UNTIL=None, RADAR_REVIEW="app",
              FAKE_SKILL_LOG=logd, FAKE_SKILL_PUSH=tgt, FAKE_SKILL_MODE="ok", FAKE_SKILL_GATE=gate, ANTHROPIC_API_KEY="sk-test-not-real"):
        check("스킬 그림자: api 엔진이면 꺼짐", make("api", engine="api")[0].skill_shadow is False)
        with _Env(RADAR_SKILL_SHADOW="off"):
            check("스킬 그림자: RADAR_SKILL_SHADOW=off면 꺼짐", make("off")[0].skill_shadow is False)
        svc, adr = make("main")
        check("스킬 그림자: claude-cli면 켜짐 · API 그림자와 따로", svc.skill_shadow and svc.shadow is False)
        check("스킬 그림자: health · API 응답에 내지 않는다 (봉인)", "shadow-skill" not in json.dumps(TestClient(server.create_app(svc)).get("/health").json()))

        m, _ = make("manual")
        open(gate, "w").close()
        r = m.run("detect")
        check("스킬 그림자: 손 실행에는 안 붙는다", r["ok"] and not os.path.exists(os.path.join(m.data_dir, "shadow-skill")), r)
        os.remove(gate)

        # 정기 detect — 그림자는 잡아 두고(gate) 제품 실행이 먼저 끝나는지, 그 사이와 뒤의 상태가 같은지 본다
        svc.skill_shadow_async = True
        r = svc.run("detect", trigger="schedule")
        check("정기 detect: 제품 실행 ok · 입력 2026-W44", r["ok"] and r.get("input") == "2026-W44", r)

        def state():
            return {"events": len(events(svc)), "runs": len(svc.runs(limit=500)), "inbox": len(svc.inbox()),
                    "adr_status": _git(adr, "status", "--porcelain"), "adr_remote": _git(adr_remote, "rev-parse", "main"),
                    "alerts": svc._alerts(), "files": sorted(x for x in os.listdir(svc.data_dir) if x != "shadow-skill")}
        before = state()
        check("스킬 그림자: 제품 실행은 그림자를 기다리지 않는다 (아직 기록 없음)", not index(svc) and svc.skill_shadow_threads)
        open(gate, "w").close()
        for t in svc.skill_shadow_threads:
            t.join(120)
        after = state()
        check("스킬 그림자: PR · 알림 · Inbox · events · runs · ADR repo · 데이터 폴더 그대로", after == before,
              {k: (before[k], after[k]) for k in before if before[k] != after[k]})
        rows = index(svc)
        check("스킬 그림자: index.jsonl에 한 줄 — 주 · 실행 id · 성공", len(rows) == 1 and rows[0]["week"] == "2026-W44" and rows[0]["run"] == r["id"]
              and rows[0]["ok"] and rows[0]["main_ok"] is True, rows)
        wk = os.path.join(svc.data_dir, "shadow-skill", "2026-W44")
        meta = json.load(open(os.path.join(wk, "meta.json"), encoding="utf-8"))
        check("스킬 그림자: 출력은 <data>/shadow-skill/<주>/에 — transcript · report · candidates · meta",
              all(os.path.exists(os.path.join(wk, f)) for f in ("transcript.jsonl", "report.json", "candidates.json", "meta.json")) and meta["ok"], meta)
        check("스킬 그림자: 원격 시도를 센다 (gh · git push)", meta["remote_attempts"] == 2 and meta["tool_calls"] == 3 and meta["cost_usd_equiv"] == 0.42, meta)
        cands = json.load(open(os.path.join(wk, "candidates.json"), encoding="utf-8"))
        d = (cands.get("drafts") or [{}])[0]
        check("후보 뽑기: 초안 파일 → 기술 · 버전 · 근거 링크(초안 + run_report)", d.get("technology") == "Langfuse" and d.get("version") == "5.0.0"
              and d.get("dependency") is True and len(d.get("urls") or []) == 2 and cands["skipped_existing"] == [{"technology": "FastAPI", "adr": "0003"}], cands)
        check("스킬 그림자: 초안은 그림자 ADR 사본에만", os.path.exists(os.path.join(wk, "adr", "docs", "adr", "9001-langfuse-v5.md"))
              and not glob.glob(os.path.join(adr, "docs", "adr", "9001-*")))
        call = json.load(open(os.path.join(logd, "call.json"), encoding="utf-8"))
        argv, cenv = call["argv"], call["env"]
        val = lambda flag: argv[argv.index(flag) + 1] if flag in argv else None  # noqa: E731
        check("CLI: 같은 모델 · effort · 스킬 호출 · 라이브(웹 도구 허용)", val("--model") == "claude-sonnet-5-5" and val("--effort") == "medium"
              and val("-p").startswith("/jhs-decisions detect") and "라이브 모드" in val("-p") and "WebSearch" in argv and "WebFetch" in argv, argv)
        check("CLI: git push · gh 호출을 도구 규칙으로 막는다", "Bash(git push:*)" in argv and "Bash(gh:*)" in argv
              and argv.index("Bash(gh:*)") > argv.index("--disallowedTools"), argv)
        check("env: API 키 없음 · 스냅숏 아님(라이브) · dry-run · 로컬 내보내기 스위치 없음",
              cenv["ANTHROPIC_API_KEY"] is None and cenv["RADAR_SNAPSHOT_DIR"] is None and cenv["RADAR_DRY_RUN"] == "1" and cenv["RADAR_EXPORT"] is None
              and os.path.abspath(cenv["RADAR_ADR_DIR"]).startswith(os.path.abspath(wk)), cenv)
        check("실행 루트: 스킬만 (테스트 제외) — 레포 루트가 아니다", call["cwd_entries"] == [".claude"] and call["skill_md"] and not call["skill_tests"]
              and os.path.realpath(call["cwd"]).startswith(os.path.realpath(wk)), call["cwd_entries"])  # macOS: getcwd()는 /private/var/… (HYO-173)
        check("스킬은 ref에서 꺼낸다 (HEAD = 지금 커밋의 SKILL.md)",
              call["skill_md"].strip() == _git(service.REPO, "show", "HEAD:.claude/skills/jhs-decisions/SKILL.md").strip())
        check("원격 차단: gh는 PATH 맨 앞의 가짜 → 실패", call["gh"] and os.path.abspath(call["gh"]).startswith(os.path.abspath(wk)) and call["gh_rc"] not in (0, None), call)
        check("원격 차단: git push가 원격에 닿지 않는다", call["push_rc"] not in (0, None) and _git(tgt_remote, "rev-parse", "main") == tgt_head, call["push_rc"])
        check("스킬 그림자: 주마다 한 번 (k=1)", svc._skill_shadow_prepare("2026-W44") is None and len(index(svc)) == 1)
        # 리뷰 11/4 F1: 대상 레포는 --add-dir로 열되 Edit · Write 금지
        repos = [t["path"] for t in json.load(open(os.path.join(wk, "adr", "radar-targets.json"), encoding="utf-8"))]
        deny = argv[argv.index("--disallowedTools") + 1:]
        check("대상 레포: 읽기만 — 경로마다 Edit · Write 금지 규칙", repos and all(r in argv for r in repos)
              and all(rule in deny for rule in service.skill_line.write_deny(repos)), (repos, deny))
        # 리뷰 11/4 F2: 도중에 끊긴 주(폴더만 있고 끝 기록 없음)는 실패로 한 번 남기고 다시 돌리지 않는다
        os.makedirs(os.path.join(svc.data_dir, "shadow-skill", "2026-W45"))
        check("끊긴 그림자: 다시 돌리지 않는다", svc._skill_shadow_prepare("2026-W45") is None)
        cut = [x for x in index(svc) if x["week"] == "2026-W45"]
        svc._skill_shadow_prepare("2026-W45")
        check("끊긴 그림자: index에 실패 한 줄 (두 번 불러도 한 줄)", len(cut) == 1 and cut[0]["ok"] is False and "끝나지 못했다" in cut[0]["error"]
              and len([x for x in index(svc) if x["week"] == "2026-W45"]) == 1, cut)

        # 그림자 실패 — 이유만 남기고 제품 실행은 그대로
        with _Env(FAKE_SKILL_MODE="fail"):
            f_svc, _ = make("fail")
            r = f_svc.run("detect", trigger="schedule")
            rows = index(f_svc)
            check("스킬 그림자 실패: 제품 실행 ok · index에 실패 이유", r["ok"] and len(rows) == 1 and rows[0]["ok"] is False
                  and "claude 종료 3" in (rows[0]["error"] or "") and "skill boom" in rows[0]["error"], rows)
            check("스킬 그림자 실패: 실행 기록 · 행동 로그에 흔적 없음", len(f_svc.runs()) == 1 and "shadow" not in json.dumps(events(f_svc)))

        # 제품 실행이 죽어도 그림자는 돈다 — 짝의 한쪽은 남긴다
        def dead(flow):
            raise RuntimeError("main model down")
        d_svc, _ = make("dead", chat_factory=dead)
        r = d_svc.run("detect", trigger="schedule")
        rows = index(d_svc)
        check("제품 실행 실패와 무관: 그림자는 돈다 (main_ok false)", r["ok"] is False and len(rows) == 1 and rows[0]["ok"] and rows[0]["main_ok"] is False, (r.get("error"), rows))

        # 등록한 기간 밖이면 안 돈다
        o_svc, _ = make("late")
        o_svc.skill_shadow_until = "2000-01-01"
        o_svc.run("detect", trigger="schedule")
        check("스킬 그림자: 기간(RADAR_SKILL_SHADOW_UNTIL) 밖이면 안 돈다", not os.path.exists(os.path.join(o_svc.data_dir, "shadow-skill")))


def scenario_m2(data):
    """마일스톤 2 — 빠른 capture · Decisions(읽기만) · 실행(detect·revisit)."""
    print("\n— 마일스톤 2 —")
    devdata.seed(data)
    svc = RadarService(data)
    c = TestClient(server.create_app(svc))
    convs = json.load(open(os.path.join(devdata.FIX, "conversations.json"), encoding="utf-8"))

    # 스텁 대본 고르기 — 대화에 나온 기술·repo로
    check("대본: Bedrock + finance-verifier → JHS-031", service.pick_stub(convs["V4"]) == ("JHS-031", True), service.pick_stub(convs["V4"]))
    check("대본: Bedrock + pii-guard → JHS-033", service.pick_stub(convs["V8"]) == ("JHS-033", True), service.pick_stub(convs["V8"]))
    check("대본: 모르는 대화 → 기본(표시)", service.pick_stub("오늘 점심 뭐 먹지") == (service.DEFAULT_STUB, False))

    # capture
    base, n_items = adrs(svc), len(c.get("/inbox").json()["items"])
    check("capture: 빈 대화 400", c.post("/capture", json={"conversation": "  "}).status_code == 400)
    r = c.post("/capture", json={"conversation": convs["V8"]}).json()
    check("capture → 승인 대기", r["outcome"] == "awaiting" and r["item"] in {i["id"] for i in c.get("/inbox").json()["items"]}, r)
    check("capture: R9 쓰기 0", adrs(svc) == base and len(c.get("/inbox").json()["items"]) == n_items + 1)
    u = r["usage"]
    check("capture: 사용량 — 스텁은 모델 stub · 추정 · 비용 0 (HYO-98)", u and u["estimated"] and u["cost_usd"] == 0 and u["model_calls"] >= 1
          and u["input_tokens"] > 0, u)
    check("capture: 항목 상세에 만든 사용량", c.get(f"/inbox/{r['item']}").json()["usage"] == u)
    r = c.post("/capture", json={"conversation": convs["V1"]}).json()
    check("capture: 같은 결정(Jev) → linked 0001", r["outcome"] == "linked" and r["link_candidates"] == ["0001"], r)
    r = c.post("/capture", json={"conversation": "회의 메모: 다음 주에 뭔가 정하자"}).json()
    check("capture: 대본 없음 → 기본 대본 + 표시", r["outcome"] == "awaiting" and "스텁" in r["message"], r)
    pending = r["item"]

    # Decisions — 읽기만
    ds = c.get("/decisions").json()["items"]
    check("decisions: 5개 번호 순", [d["id"] for d in ds] == ["0001", "0002", "0003", "0004", "0005"], [d["id"] for d in ds])
    d1 = next(d for d in ds if d["id"] == "0001")
    check("decisions: 0001 보류·재검토 3조건", d1["status"] == "hold" and sum(d1["revisit_summary"].values()) == 3 and d1["title"], d1)
    check("decisions: 상세 원문", c.get("/decisions/0001").json()["markdown"].startswith("---"))
    check("decisions: 없는 번호 404", c.get("/decisions/9999").status_code == 404)
    check("decisions: status 바꾸는 길 없음 (R8)", all(getattr(c, m)("/decisions/0001", json={"status": "accepted"}).status_code == 405
                                                 for m in ("post", "put", "patch")))
    statuses = {d["id"]: d["status"] for d in ds}

    # revisit — 기록용 칸만 바뀐다 → 대기 항목은 낡지 않는다 (결정 7)
    r = c.post("/runs/revisit", json={}).json()
    check("revisit 실행 ok", r["ok"] and r["flow"] == "revisit", r)
    check("revisit: 0001 c1 충족 알림", any(a["adr"] == "0001" and a["condition"] == "c1" and a["result"] == "met" for a in r["alerts"]), r["alerts"])
    d1 = c.get("/decisions/0001").json()
    check("decisions: 0001 c1 최근 결과 met", next(x for x in d1["revisit"] if x["id"] == "c1")["last"]["result"] == "met")
    failed = [f"{d['id']}/{x['id']}" for d in c.get("/decisions").json()["items"] for x in d["revisit"]
              if (x["last"] or {}).get("reason") and str(x["last"]["reason"]).startswith("fetch_failed")]
    check("revisit: 출처를 다 읽음 (fetch_failed 없음)", not failed, failed)
    check("revisit 뒤 대기 항목은 안 낡음", c.get(f"/inbox/{pending}").json()["changes"] == [], c.get(f"/inbox/{pending}").json()["changes"])

    # detect — 초안을 쓴다. 검토 대기 초안은 아직 세상이 아니다(승인 전) → 대기 항목은 안 낡는다. 승인하면 낡는다
    r = c.post("/runs/detect", json={}).json()
    check("detect 실행 ok + 초안", r["ok"] and r["drafts"], r)
    check("detect: 겹침(LEANN) 건너뜀이 요약에", "건너뜀 1건" in r["summary"][0], r["summary"])
    check("detect: 버린 소식마다 이유·제목, 건수는 요약과 같다 (HYO-97)", r["excluded"] and all(e["reason"] and e["title"] for e in r["excluded"])
          and f"제외 {len(r['excluded'])}건" in r["summary"][0] and all(e["why"] is None for e in r["excluded"]), r["excluded"])
    check("detect 실행 기록에도 버린 이유 (runs.jsonl)", c.get("/runs").json()["items"][0]["excluded"] == r["excluded"])
    vd = svc.runs(limit=1)[0]["verdicts"]  # 목록 줄에 되돌려 붙일 url별 판정 (HYO-171) — 초안 · 겹침 · 버림이 다 url로 남는다
    check("detect 실행 기록에 url별 판정: 초안마다 adr · 겹침(LEANN) · 버림마다 이유",
          {v["adr"] for v in vd.values() if v["verdict"] == "draft"} == {x["adr"] for x in r["drafts"]}
          and sum(v["verdict"] == "existing" for v in vd.values()) == 1
          and all(vd[e["url"]]["verdict"] == "excluded" and vd[e["url"]]["reason"] == e["reason"] for e in r["excluded"]), vd)
    check("detect 실행 사용량 — 스텁 추정 · 비용 0", r["usage"] and r["usage"]["estimated"] and r["usage"]["cost_usd"] == 0, r["usage"])
    ds2 = {d["id"]: d for d in c.get("/decisions").json()["items"]}
    check("detect 초안은 proposed", all(ds2[x["adr"]]["status"] == "proposed" for x in r["drafts"]))
    check("기존 ADR status 그대로 (R8)", all(ds2[k]["status"] == v for k, v in statuses.items()))
    check("detect 뒤(검토 대기) 대기 항목은 안 낡음", c.get(f"/inbox/{pending}").json()["changes"] == [])
    rows = [i for i in c.get("/inbox").json()["items"] if i["kind"] == "detect"]
    check("detect 초안이 Inbox에 (승인·수정·거부)", len(rows) == len(r["drafts"]) and all(i["actions"] == ["approve", "edit", "reject"] for i in rows), rows)
    a = c.post(f"/inbox/{rows[0]['id']}/approve", json={}).json()
    check("detect 승인 → written", a["outcome"] == "written", a)
    check("detect 승인 뒤 대기 항목은 바뀜", c.get(f"/inbox/{pending}").json()["changes"] != [])
    check("실행: 모르는 흐름 404", c.post("/runs/rm", json={}).status_code == 404)
    runs = c.get("/runs").json()["items"]
    check("실행 기록: 최신 먼저", [x["flow"] for x in runs] == ["detect", "revisit"], [x["flow"] for x in runs])
    kinds = {x["event"] for x in events(svc)}
    check("로그: capture_submitted·run", {"capture_submitted", "run"} <= kinds, kinds)
    check("화면 이벤트 decision_opened", c.post("/events", json={"event": "decision_opened", "item": "0001"}).status_code == 200)

    # 정기 실행 — 칸 계산과 따라잡기 (가짜 시계)
    import datetime as dt
    import scheduling
    kst = dt.timezone(dt.timedelta(hours=9))
    tue = dt.datetime(2026, 10, 6, 9, 0, tzinfo=kst)  # 화 09:00 — 이번 주 칸(화 16:00)은 아직, 지난 칸은 지난주 화 16:00
    check("칸: detect · revisit 지난 칸 = 지난주 화 16:00 (HYO-296)",
          scheduling.last_slot("detect", tue) == scheduling.last_slot("revisit", tue) == dt.datetime(2026, 9, 29, 16, 0, tzinfo=kst))
    check("칸 경계: 정각은 그 칸", scheduling.last_slot("revisit", dt.datetime(2026, 10, 6, 16, 0, tzinfo=kst)).day == 6)
    old = [{"flow": "revisit", "at": "2026-09-28T12:00:00+09:00"}, {"flow": "detect", "at": "2026-09-30T08:00:00+09:00"}]
    check("차례: 칸 뒤 실행 없으면 due", scheduling.due("revisit", tue, old) and not scheduling.due("detect", tue, old))
    check("같은 확인에서 둘 다 차례면 detect 먼저 (SLOTS 순서)", list(scheduling.SLOTS) == ["detect", "revisit"])
    slot = dt.datetime(2026, 10, 6, 16, 0, tzinfo=kst)
    check("revisit은 칸 뒤 48시간 동안 새 출처를 기다린다 · detect는 기다림 마감이 없다",
          scheduling.waiting("revisit", slot) and scheduling.waiting("revisit", slot + dt.timedelta(hours=47))
          and not scheduling.waiting("revisit", slot + dt.timedelta(hours=48)) and not scheduling.waiting("detect", slot))
    # HYO-281 — 칸을 쓰지 않는 기록: 엔진 검사에 막힘 · 놓침 · 다시 돌기. 로그인 오류는 LOGIN_RETRY_MAX번째부터 쓴다. 그냥 실패는 예전처럼 쓴다
    wed = dt.datetime(2026, 10, 7, 9, 0, tzinfo=kst)
    at = "2026-10-06T18:05:00+09:00"
    rec = lambda **k: {"flow": "detect", "at": at, "ok": False, **k}
    check("칸을 쓰지 않는 기록: engine · missed · retry는 세지 않는다",
          all(scheduling.due("detect", wed, [x]) for x in (rec(hold="engine"), rec(hold="missed"), rec(ok=True, trigger="retry"))))
    check("로그인 오류 기록: 한 번은 세지 않고 LOGIN_RETRY_MAX번째부터 센다 · 그냥 실패는 바로 센다",
          scheduling.due("detect", wed, [rec(hold="login")]) and not scheduling.due("detect", wed, [rec(hold="login")] * scheduling.LOGIN_RETRY_MAX)
          and not scheduling.due("detect", wed, [rec(error="RuntimeError: x")]))
    sched_data = os.path.join(os.path.dirname(data), "data3")
    devdata.seed(sched_data)
    s3 = RadarService(sched_data)
    sch = scheduling.Scheduler(s3)
    check("tick: 처음엔 둘 다 따라잡음", sorted(sch.tick(tue)) == ["detect", "revisit"])
    check("tick: 같은 주엔 다시 안 돎", sch.tick(tue + dt.timedelta(hours=2)) == [], s3.runs()[:1])
    check("tick: 실행 기록에 trigger=schedule", all(r["trigger"] == "schedule" for r in s3.runs()))
    info = TestClient(server.create_app(s3)).get("/schedule").json()
    check("GET /schedule: 기본 꺼짐 + 두 흐름", info["enabled"] is False and {f["flow"] for f in info["flows"]} == {"revisit", "detect"}, info)
    check("detect 칸은 사슬 시작(화 16:00)에 열린다 — 게시 전에는 같은 입력이라 건너뛴다",
          scheduling.last_slot("detect", dt.datetime(2026, 10, 6, 15, 59, tzinfo=kst)).day == 29
          and scheduling.last_slot("detect", dt.datetime(2026, 10, 6, 16, 5, tzinfo=kst)).day == 6)
    check("GET /schedule 칸 문구: 새 주 입력이 오면", all("새 주 입력이 오면" in f["slot"] for f in info["flows"]), info["flows"])

    # 수집 스냅숏에서 만든 입력(pipeline.detect_feed)이면 실행 요약 첫 줄이 깔때기 건수다 (HYO-84)
    funnel = {"items": 2290, "lane_a": 222, "kept": 8, "cap": "5/8", "to_detect": 5}
    with open(os.path.join(s3.snapshot_dir, "funnel.json"), "w", encoding="utf-8") as f:
        json.dump(funnel, f)
    r = s3.run("detect")
    check("detect 요약: 깔때기 건수 한 줄이 먼저", r["ok"] and r["summary"][0] == "수집 2290 → 레인 A 222 → 관문 남김 8 → detect 입력 5 (5/8)"
          and r["summary"][1].startswith("소식 "), r["summary"])


def scenario_data_dir(data):
    """개발 데이터 폴더 — 고르는 순서(RADAR_APP_DATA > --data-dir > desktop/.dev-data) · 코어 대본 (프로필은 HYO-300에서 뺐다)."""
    print("\n— 개발 데이터 폴더 —")
    devdata.seed(data)
    s2 = RadarService(data)
    check("코어 대본 · 기본 대본", s2.default_stub == service.DEFAULT_STUB)
    check("ADR 번호 0001~0005", [d["id"] for d in s2.decisions()] == ["0001", "0002", "0003", "0004", "0005"])
    check("대기 3건", len(s2.inbox()) == 3)
    check("pick_stub 인자 없이 그대로", service.pick_stub("오늘 점심 뭐 먹지") == (service.DEFAULT_STUB, False))
    check("health에 profile 칸이 없다", "profile" not in s2.health(), s2.health())
    t = server.resolve_data_dir
    check("선택: 아무것도 없으면 desktop/.dev-data", t(None, {}) == server.DEFAULT_DATA and server.DEFAULT_DATA.endswith(os.path.join("desktop", ".dev-data")))
    check("선택: --data-dir", t("X", {}) == "X")
    check("선택: RADAR_APP_DATA가 가장 먼저", t("X", {"RADAR_APP_DATA": "Y"}) == "Y")
    check("선택: RADAR_DEVDATA는 더 읽지 않는다", t(None, {"RADAR_DEVDATA": "andbread"}) == server.DEFAULT_DATA)


def _tree_hash(root):
    h = hashlib.sha256()
    for p in sorted(glob.glob(os.path.join(root, "**", "*"), recursive=True)):
        if os.path.isfile(p):
            h.update(os.path.relpath(p, root).encode())
            h.update(open(p, "rb").read())
    return h.hexdigest()


def scenario_hyo85(tmp):
    """HYO-85 — detect 검토(로컬 내보내기: 승인·수정·거부, 편집용 초안) · 작업+폴링 · 데모 모드(대역 모델)."""
    print("\n— HYO-85: detect 검토 · 작업 · 데모 모드 —")
    from radar import script as stub_scripts
    from radar.stub_model import StubChat
    from common import ops
    from common.schemas import AdrDraft

    data = os.path.join(tmp, "data85")
    devdata.seed(data)
    svc = RadarService(data)
    app = server.create_app(svc)
    c, jobs = TestClient(app), app.state.jobs

    # 작업 + 폴링 — 접수는 바로 돌아오고, 끝나면 결과가 붙는다
    bad = [c.post("/jobs/capture", json={}).status_code, c.post("/jobs/capture", json={"conversation": "  "}).status_code,
           c.post("/jobs/rm", json={}).status_code]
    check("작업 접수 거부: 빈 대화 400 · 모르는 작업 404", bad == [400, 400, 404], bad)
    convs = json.load(open(os.path.join(devdata.FIX, "conversations.json"), encoding="utf-8"))
    j = c.post("/jobs/capture", json={"conversation": convs["V3"]})
    check("작업 접수 202 + id", j.status_code == 202 and j.json()["job"]["state"] in ("queued", "running", "done"), j.json())
    jd = c.post("/jobs/detect", json={}).json()["job"]
    jobs.join()
    j1 = c.get(f"/jobs/{j.json()['job']['id']}").json()
    j2 = c.get(f"/jobs/{jd['id']}").json()
    check("capture 작업 끝 → Inbox 항목", j1["state"] == "done" and j1["item"] in {i["id"] for i in c.get("/inbox").json()["items"]}, j1)
    check("detect 작업 끝 → 요약 · 초안", j2["state"] == "done" and j2["result"]["drafts"] and j2["message"].startswith("소식 "), j2)
    lst = c.get("/jobs").json()["items"]
    check("작업 목록 최신 먼저", [x["id"] for x in lst[:2]] == [jd["id"], j1["id"]], [x["id"] for x in lst])
    check("작업 없는 id 404", c.get("/jobs/job-none").status_code == 404)
    check("로그: job_submitted·job_done", {"job_submitted", "job_done"} <= {x["event"] for x in events(svc)})
    # 다시 뜨면 끝나지 않은 작업은 error로 닫는다 (다시 돌리지 않는다 — 과금)
    saved = json.load(open(jobs.store.jobs_path, encoding="utf-8"))
    saved.append({**saved[-1], "id": "job-stuck", "state": "running", "finished": None})
    json.dump(saved, open(jobs.store.jobs_path, "w", encoding="utf-8"))
    import jobs as jobs_mod
    j3 = jobs_mod.Jobs(svc, start=False).get("job-stuck")
    check("재시작: 끝나지 않은 작업은 error", j3["state"] == "error" and "다시 시작" in j3["error"], j3)

    # detect 검토 — 편집용 초안 · 수정 · 거부 (로컬 내보내기, git 없음)
    rows = [i for i in c.get("/inbox").json()["items"] if i["kind"] == "detect"]
    check("detect 항목 2개 이상 + why 칸(관문 없으면 null)", len(rows) >= 2 and all("why" in i and i["why"] is None for i in rows), rows)
    made = [x for x in events(svc) if x["event"] == "item_created" and (x.get("detail") or {}).get("kind") == "detect"]
    check("로그: detect 초안마다 item_created(kind=detect · adr · run) 한 번", sorted(x["item"] for x in made) == sorted(i["id"] for i in rows)
          and all(x["detail"].get("adr") and x["detail"].get("run") for x in made), made)
    det = c.get(f"/inbox/{rows[0]['id']}").json()
    d = det["draft"]
    check("detect 상세: 편집용 초안이 파일과 같다 (render 왕복)", d is not None and ops.render(AdrDraft.model_validate(d), "2026-10-08")[4:].split("\n", 2)[2]
          == det["markdown"].split("\n", 3)[3] if d else False, (d, det["markdown"][:200]))
    bad_edit = c.post(f"/inbox/{rows[0]['id']}/edit", json={"draft": {**d, "status": "adopted"}}).json()
    check("detect edit: status 칸 거부 · 안 씀", bad_edit["outcome"] == "edit_errors" and rows[0]["id"] in {i["id"] for i in c.get("/inbox").json()["items"]}, bad_edit)
    e = c.post(f"/inbox/{rows[0]['id']}/edit", json={"draft": {**d, "title": "사람이 고친 제목"}}).json()
    path = os.path.join(svc.adr_dir, "..", "..", e.get("path") or "x")
    check("detect edit → 같은 번호로 고쳐 승인", e["outcome"] == "written" and e["adr"] == det["number_note"].split()[1]
          and "# 사람이 고친 제목" in open(path, encoding="utf-8").read(), e)
    adr2 = c.get(f"/inbox/{rows[1]['id']}").json()["number_note"].split()[1]
    rj = c.post(f"/inbox/{rows[1]['id']}/reject", json={}).json()
    check("detect 거부 → 초안 파일 삭제", rj["outcome"] == "rejected" and not glob.glob(os.path.join(svc.adr_dir, adr2 + "-*.md")), rj)
    check("답한 detect 항목은 Inbox에서 빠짐", not {rows[0]["id"], rows[1]["id"]} & {i["id"] for i in c.get("/inbox").json()["items"]})
    st = [hitl.read_item(svc.ctx(), rows[0]["id"])["export"], hitl.read_item(svc.ctx(), rows[1]["id"])["export"]]
    check("별도 파일: 승인 done · 거부 closed", st == [{"state": "done"}, {"state": "closed", "reason": "reject"}], st)

    # 데모 모드 — 실제 모델 자리에 대역(StubChat)을 꽂아 API 없이 배관만 본다
    src = os.path.join(tmp, "data85", "adr-fixture")
    before = _tree_hash(src)
    snap = os.path.join(tmp, "demo-snap")
    shutil.copytree(svc.snapshot_dir, snap)
    feed = json.load(open(os.path.join(snap, "feed.json"), encoding="utf-8"))
    json.dump({f["url"]: {"id": f["id"], "reason": f"{f['package'] if f.get('package') else 'x'} L5 × breaking", "kept_by": []} for f in feed},
              open(os.path.join(snap, "gate.json"), "w", encoding="utf-8"))
    json.dump({"items": 2290, "lane_a": 222, "kept": 4, "cap": "4/4", "to_detect": len(feed)}, open(os.path.join(snap, "funnel.json"), "w", encoding="utf-8"))
    calls = []

    def fake(flow):
        calls.append(flow)
        return StubChat(script=stub_scripts.detect_script(), flow=flow)

    ddir = os.path.join(tmp, "demo-data")
    for kw, name in (({"demo_snapshot": os.path.join(tmp, "none")}, "데모: detect 입력 없으면 거부"),
                     ({"demo_snapshot": snap, "demo_adr": tmp}, "데모: 데이터 폴더가 원본 안이면 거부")):
        try:
            RadarService(ddir, model="anthropic", demo=True, chat_factory=fake, **{"demo_adr": src, **kw})
            check(name, False)
        except ServiceError:
            check(name, True)
    dsvc = RadarService(ddir, model="anthropic", demo=True, demo_adr=src, demo_snapshot=snap, chat_factory=fake)
    dapp = server.create_app(dsvc)
    dc = TestClient(dapp)
    h = dc.get("/health").json()
    check("데모 health: mode demo · detect만 · 사본 · 건수", h["mode"] == "demo" and h["flows"] == ["detect"] and h["demo"]["adr_copy"].startswith(ddir)
          and h["demo"]["funnel"].startswith("수집 2290") and h["model"] != "stub", h)
    check("데모: revisit 거부 (실행 · 작업)", dc.post("/runs/revisit", json={}).status_code == 409 and dc.post("/jobs/revisit", json={}).status_code == 409)
    check("데모: 쓰기 경로는 사본", dsvc.adr_dir.startswith(ddir) and dsvc.env()["RADAR_ADR_DIR"].startswith(ddir) and dsvc.env()["RADAR_DRY_RUN"] == "1")
    jd = dc.post("/jobs/detect", json={}).json()["job"]
    dapp.state.jobs.join()
    r = dc.get(f"/jobs/{jd['id']}").json()
    check("데모 detect 작업 → 대역 모델로 · 요약 첫 줄 건수", r["state"] == "done" and calls and set(calls) == {"detect"}
          and r["result"]["summary"][0].startswith("수집 2290") and r["result"]["drafts"], r)
    du = r["result"]["usage"]
    check("데모 detect: 사용량 — 추정 아님 · 호출 수 · 모델", du and not du["estimated"] and du["model_calls"] >= 1 and du["model"] and du["cost_usd"] is not None, du)
    from common.env import cost_for
    check("단가표: 아는 모델(날짜 붙은 이름도) · 모르는 모델 None · 로컬 0", cost_for("claude-sonnet-5-5", 10**6, 10**6) == 12.0
          and cost_for("claude-sonnet-5-5-20260930", 10**6, 0) == 2.0 and cost_for("gpt-oss-20b", 10**6, 10**6) is None
          and cost_for("ollama/gemma4:e4b", 10**6, 10**6) == 0.0 and cost_for("claude-sonnet-5-50", 1, 1) is None)
    check("데모 detect: 실행 이벤트에 사용량", any(e.get("event") == "run" and (e.get("detail") or {}).get("usage") == du
          for e in map(json.loads, open(dsvc.events_path, encoding="utf-8"))), du)
    check("데모 detect: 버린 소식에 관문의 왜 왔나도 짝으로", r["result"]["excluded"] and all(e["reason"] and e["why"] and "× breaking" in e["why"]
          for e in r["result"]["excluded"]), r["result"]["excluded"])
    drows = [i for i in dc.get("/inbox").json()["items"] if i["kind"] == "detect"]
    check("데모 Inbox: detect 항목에 왜 왔나", drows and all(i["why"] and "× breaking" in i["why"] for i in drows), drows)
    a = dc.post(f"/inbox/{drows[0]['id']}/approve", json={}).json()
    check("데모 승인 → 사본에 ADR", a["outcome"] == "written" and glob.glob(os.path.join(dsvc.adr_dir, a["adr"] + "-*.md")), a)
    check("데모: 원본 ADR repo 무변경", _tree_hash(src) == before)
    dsvc2 = RadarService(ddir, model="anthropic", demo=True, demo_adr=src, demo_snapshot=snap, chat_factory=fake)
    check("데모 재시작: 사본을 이어 쓴다 (다시 복사하지 않음)", glob.glob(os.path.join(dsvc2.adr_dir, a["adr"] + "-*.md")))


def scenario_hyo92(tmp):
    """HYO-92 화면 설계 ①·③ — 접수된 capture가 Inbox에(대기 → 처리 → 초안이면 빠짐 / 초안 없이 끝나면 확인함) · revisit 충족 알림이 Inbox에(확인함은 ADR을 안 바꾼다, R8)."""
    print("\n— HYO-92: 접수된 capture · revisit 충족 알림 —")
    import jobs as jobs_mod
    data = os.path.join(tmp, "data92")
    devdata.seed(data)
    svc = RadarService(data)
    jobs = jobs_mod.Jobs(svc, start=False)  # 일꾼을 안 띄우고 손으로 하나씩 돌린다 — 대기 상태를 볼 수 있게
    c = TestClient(server.create_app(svc, jobs=jobs))
    convs = json.load(open(os.path.join(devdata.FIX, "conversations.json"), encoding="utf-8"))

    def rows(kind):
        return [i for i in c.get("/inbox").json()["items"] if i["kind"] == kind]

    def step():
        jid, payload = jobs.q.get()
        jobs.run_one(jid, payload)
        jobs.q.task_done()

    # ① 접수 → 대기 행 → 처리 → 초안이면 대기 행은 빠지고 capture 항목이 잇는다
    j1 = c.post("/jobs/capture", json={"conversation": "\n  " + convs["V8"]}).json()["job"]
    p = rows("pending")
    check("① 접수 즉시 Inbox에 대기 행 (queued · 답 없음 · 제목=대화 첫 줄)", len(p) == 1 and p[0]["id"] == j1["id"] and p[0]["state"] == "queued"
          and p[0]["actions"] == [] and convs["V8"].strip().startswith(p[0]["title"].rstrip("…")) and len(p[0]["title"]) <= 81, p)
    check("① 처리 중인 접수는 확인함으로 못 치움 409", c.post(f"/inbox/{j1['id']}/ack").status_code == 409)
    step()
    done = c.get(f"/jobs/{j1['id']}").json()
    check("① 초안이 나오면 대기 행은 빠지고 capture 항목", not rows("pending") and done["item"] in {i["id"] for i in rows("capture")}, (rows("pending"), done))
    # 초안 없이 끝남(같은 결정 있음) → 확인함으로 치운다
    j2 = c.post("/jobs/capture", json={"conversation": convs["V1"]}).json()["job"]
    step()
    p = rows("pending")
    check("① 같은 결정 → 대기 행 linked + 확인함", len(p) == 1 and p[0]["state"] == "linked" and p[0]["actions"] == ["ack"] and "0001" in (p[0]["message"] or ""), p)
    check("① 대기 행에 승인은 409", c.post(f"/inbox/{j2['id']}/approve", json={}).status_code == 409)
    det = c.get(f"/inbox/{j2['id']}").json()
    check("① 대기 행 상세", det["kind"] == "pending" and det["draft"] is None, det)
    a = c.post(f"/inbox/{j2['id']}/ack").json()
    check("① 확인함 → 사라짐 · 작업 기록엔 acked", a["outcome"] == "acked" and not rows("pending") and c.get(f"/jobs/{j2['id']}").json()["acked"], a)
    check("① 두 번 확인함 404", c.post(f"/inbox/{j2['id']}/ack").status_code == 404)
    # 실패한 접수
    orig = svc.submit_capture
    svc.submit_capture = lambda conv, repo=None, topic=None: (_ for _ in ()).throw(RuntimeError("모델 연결 실패"))
    j3 = c.post("/jobs/capture", json={"conversation": "아무 대화"}).json()["job"]
    step()
    svc.submit_capture = orig
    p = rows("pending")
    check("① 실패 → 대기 행 error + 이유 + 확인함", len(p) == 1 and p[0]["id"] == j3["id"] and p[0]["state"] == "error" and "모델 연결 실패" in p[0]["message"]
          and p[0]["actions"] == ["ack"], p)
    c.post(f"/inbox/{j3['id']}/ack")
    check("① 초안(capture)에 확인함은 409", c.post(f"/inbox/{done['item']}/ack").status_code == 409)

    # ③ revisit 충족 → Inbox (0001 c1 — 스냅숏 S02)
    adr1 = glob.glob(os.path.join(svc.adr_dir, "0001-*.md"))[0]
    r = c.post("/runs/revisit", json={}).json()
    before = open(adr1, "rb").read()  # revisit 실행은 기록용 칸(revisit_last_checked)을 쓴다 — 확인함 전후를 비교한다
    rv = rows("revisit")
    check("③ 충족 알림이 Inbox에 (adr · 조건 문장 · 확인함)", r["alerts"] and len(rv) == len(r["alerts"]) and rv[0]["adr"] == "0001" and rv[0]["state"] == "met"
          and rv[0]["actions"] == ["ack"] and rv[0]["message"].startswith("c1") and rv[0]["title"].startswith("재검토 조건 충족"), rv)
    det = c.get(f"/inbox/{rv[0]['id']}").json()
    check("③ 상세 = ADR 원문 (「ADR 열기」 재료)", det["markdown"] == before.decode("utf-8") and det["number_note"] == "ADR 0001", det["number_note"])
    n = len(svc._record_alerts(r["alerts"], "2026-10-09T09:00:00+09:00"))
    check("③ 안 치운 같은 알림은 다시 안 만든다", n == 0 and len(rows("revisit")) == len(rv))
    check("③ 알림에 승인은 409", c.post(f"/inbox/{rv[0]['id']}/approve", json={}).status_code == 409)
    a = c.post(f"/inbox/{rv[0]['id']}/ack").json()
    st = {d["id"]: d["status"] for d in c.get("/decisions").json()["items"]}
    check("③ 확인함 → 사라짐 · ADR 파일 바이트 그대로 · status 그대로 (R8)", a["outcome"] == "acked" and len(rows("revisit")) == len(rv) - 1
          and open(adr1, "rb").read() == before and st["0001"] == "hold", (a, st.get("0001")))
    check("③ 치운 뒤 같은 조건이 다시 충족되면 새 알림", len(svc._record_alerts([{"adr": "0001", "condition": "c1", "result": "met", "message": "x"}],
                                                                      "2026-10-16T09:00:00+09:00")) == 1)
    kinds = [x["event"] for x in events(svc)]
    check("로그: ack · item_created(revisit)", "ack" in kinds and any(x["event"] == "item_created" and (x.get("detail") or {}).get("kind") == "revisit" for x in events(svc)))




def scenario_hyo95(tmp):
    """HYO-95 — 빠른 capture의 repo 칸: 대상 목록 · 정한 repo가 초안에 박힘(승인은 승인) · 대상 밖 repo는 쓰지 않고 사람에게 묻는다 (R18)."""
    print("\n— HYO-95: capture repo 지정 · 대상 밖 repo 막기 —")
    import jobs as jobs_mod
    data = os.path.join(tmp, "data95")
    devdata.seed(data)
    svc = RadarService(data)
    c = TestClient(server.create_app(svc, jobs=jobs_mod.Jobs(svc, start=False)))
    convs = json.load(open(os.path.join(devdata.FIX, "conversations.json"), encoding="utf-8"))
    t = [x["repo"] for x in c.get("/targets").json()["items"]]
    check("대상 목록 = radar-targets.json", t == ["finance-verifier", "medical-mate"], t)
    check("대상 밖 repo → 400 (capture · 작업)", c.post("/capture", json={"conversation": convs["V8"], "repo": "unknown"}).status_code == 400
          and c.post("/jobs/capture", json={"conversation": convs["V8"], "repo": "nope"}).status_code == 400)

    # V8 대본은 medical-mate/pii-guard 초안 — finance-verifier로 정하면 repo만 바뀌고 component는 모델(대본) 것
    r = c.post("/capture", json={"conversation": convs["V8"], "repo": "finance-verifier"}).json()
    det = c.get(f"/inbox/{r['item']}").json()
    aff = det["draft"]["affected"]
    check("정한 repo가 Inbox 초안에 처음부터 박힘 · component는 그대로", aff and all(a["repo"] == "finance-verifier" for a in aff)
          and [a["component"] for a in aff] == ["pii-guard"] and det["affected_errors"] == [], aff)
    check("미리보기에도 정한 repo", "repo: finance-verifier" in det["markdown"], det["markdown"][:300])
    a = c.post(f"/inbox/{r['item']}/approve", json={}).json()
    path = os.path.join(svc.adr_dir, "..", "..", a.get("path") or "x")
    check("승인 → 정한 repo로 저장 · 이벤트는 approve", a["outcome"] == "written" and "repo: finance-verifier" in open(path, encoding="utf-8").read()
          and any(e["event"] == "approve" and e["item"] == r["item"] for e in events(svc)), a)
    check("capture_submitted 이벤트에 repo", any(e["event"] == "capture_submitted" and (e.get("detail") or {}).get("repo") == "finance-verifier"
                                             for e in events(svc)))

    # 자동(repo 없음)은 지금과 같다
    r = c.post("/capture", json={"conversation": convs["V8"]}).json()
    auto_id = r["item"]
    check("자동: 대본의 repo 그대로", [x["repo"] for x in c.get(f"/inbox/{r['item']}").json()["draft"]["affected"]] == ["medical-mate"])

    # 대상 밖 repo가 들어간 초안 (2026-10-11 실측 0012 `repo: unknown`) — API는 막으니 서비스로 직접 만든다 (규율 3: 잡혀야 할 게 잡히는가)
    base = adrs(svc)
    bad_id, _ = svc.capture(convs["V4"], stub="JHS-031", repo="unknown")
    det = c.get(f"/inbox/{bad_id}").json()
    check("대상 밖 repo 초안 → 상세에 affected_errors", det["affected_errors"] and "R18" in det["affected_errors"][0], det["affected_errors"])
    a = c.post(f"/inbox/{bad_id}/approve", json={}).json()
    check("그대로 승인 → 쓰지 않음 · 대기 유지 · 이유", a["outcome"] == "edit_errors" and a["errors"] and adrs(svc) == base
          and bad_id in {i["id"] for i in c.get("/inbox").json()["items"]}, a)
    d = {k: v for k, v in det["draft"].items()}
    e = c.post(f"/inbox/{bad_id}/edit", json={"draft": {**d, "affected": [{"repo": "unknown", "component": "x"}]}}).json()
    check("수정도 대상 밖이면 거부", e["outcome"] == "edit_errors" and any("R18" in x for x in e["errors"]) and adrs(svc) == base, e)
    e = c.post(f"/inbox/{bad_id}/edit", json={"draft": {**d, "affected": [{"repo": "finance-verifier", "component": "verifier-core"}]}}).json()
    check("repo를 고쳐 승인 → 저장", e["outcome"] == "written" and len(adrs(svc)) == len(base) + 1, e)
    # 빈 affected (2026-10-11 실제 모델 재확인: 자동 모드에서 모델이 affected를 비웠다) — 대상 목록과 무관하게 막는다
    check("빈 affected → affected_errors (대상 목록 없어도)", hitl.affected_errors(svc.ctx(), {"affected": []})
          and hitl.affected_errors(dataclasses.replace(svc.ctx(), targets={}), {"affected": []}))
    det = c.get(f"/inbox/{auto_id}").json()
    e = c.post(f"/inbox/{auto_id}/edit", json={"draft": {**det["draft"], "affected": []}}).json()
    check("수정으로 affected를 비우면 거부", e["outcome"] == "edit_errors" and any("비었다" in x for x in e["errors"]) and len(adrs(svc)) == len(base) + 1, e)


def scenario_hyo110(tmp):
    """HYO-110 — 지난 알림 목록: notification_shown을 읽기만 한다 · 클릭 짝(nid / item·kind) · 열어 봄 · 항목의 지금 상태 · 묶은 알림 · 예전 kind."""
    print("\n— HYO-110: 지난 알림 목록 —")
    data = os.path.join(tmp, "data110")
    devdata.seed(data)
    svc = RadarService(data)
    c = TestClient(server.create_app(svc))

    def ev(event, item=None, **detail):
        assert c.post("/events", json={"event": event, "item": item, "detail": detail}).status_code == 200

    def notes(**q):
        r = c.get("/notifications", params=q)
        assert r.status_code == 200, r.text
        return r.json()["items"]

    check("알림 없음 → 빈 목록", notes() == [])
    a, b, d = [i["id"] for i in c.get("/inbox").json()["items"]]
    ev("app_opened")
    ev("notification_shown", a, kind="capture", title="승인 대기 새 항목", body="초안 a", nid="n-a")
    ev("notification_shown", None, kind="detect", title="detect 초안 2건", body="b 외 1건", items=[b, d])  # 묶은 알림 (HYO-109) — nid 없음
    ev("notification_shown", "0001", kind="run_drafts")  # 예전 실행 경로 알림 — item이 ADR 번호, 제목 없음
    ev("notification_clicked", a, kind="capture", nid="n-a")
    ev("item_opened", b)
    ev("notification_clicked", None, kind="detect")  # nid 없음 → 같은 (item, kind)의 바로 앞 알림
    r = c.post(f"/inbox/{a}/approve", json={}).json()
    files = sorted(os.listdir(data))
    n = notes()
    check("최근 것 먼저 · 세 통", [x["kind"] for x in n] == ["run_drafts", "detect", "capture"], [x["kind"] for x in n])
    na, nb, legacy = n[2], n[1], n[0]
    check("제목·본문 = 화면이 보낸 OS 알림 문구", na["title"] == "승인 대기 새 항목" and na["body"] == "초안 a" and legacy["title"] is None, na)
    check("클릭 짝: nid", na["clicked"] and na["clicked_at"], na)
    check("클릭 짝: nid 없으면 같은 item·kind", nb["clicked"] and not legacy["clicked"], (nb, legacy))
    check("승인한 항목 → answered · 결과 · ADR 번호", r["outcome"] == "written" and na["items"][0]["status"] == "answered"
          and na["items"][0]["answer"] == "approve" and na["items"][0]["outcome"] == "written" and na["items"][0]["adr"] == r["adr"], na["items"])
    check("묶은 알림 → 항목 둘 · 지금 Inbox에 있음 · 종류·제목", [x["id"] for x in nb["items"]] == [b, d]
          and all(x["status"] == "inbox" and x["kind"] == "capture" and x["title"] and x["state"] in ("awaiting_approval", "stale") for x in nb["items"]), nb["items"])
    check("열어 봄 = 알림 뒤의 item_opened (항목마다)", [x["opened"] for x in nb["items"]] == [True, False] and not na["items"][0]["opened"], nb["items"])
    check("예전 kind는 item 그대로 · 지금 상태 gone", legacy["items"] == [{**legacy["items"][0], "id": "0001", "status": "gone"}], legacy["items"])
    check("limit = 최근 몇 통", [x["kind"] for x in notes(limit=1)] == ["run_drafts"] and c.get("/notifications", params={"limit": 0}).status_code == 422)
    check("읽기만 — 데이터 폴더에 새 파일 없음", sorted(os.listdir(data)) == files)
    check("같은 데이터면 id가 그대로", [x["id"] for x in notes()] == [x["id"] for x in n])

    # 열어 보기 전 알림은 열어 봄이 아니다 · 클릭이 두 번이어도 한 통
    ev("item_opened", d)
    ev("notification_shown", d, kind="capture", nid="n-d")
    ev("notification_clicked", d, kind="capture", nid="n-d")
    ev("notification_clicked", d, kind="capture", nid="n-d")
    n = notes()
    check("알림 앞의 item_opened는 안 셈", n[0]["items"][0]["id"] == d and not n[0]["items"][0]["opened"] and n[0]["clicked"] and len(n) == 4, n[0])
    # 같은 항목에 두 통 — 앞 것을 누르면 nid로 앞 것에 (item·kind로 짝지으면 뒤 것에 붙는다)
    ev("notification_shown", b, kind="capture", nid="n-b1")
    ev("notification_shown", b, kind="capture", nid="n-b2")
    ev("notification_clicked", b, kind="capture", nid="n-b1")
    n = notes()
    check("클릭 짝: nid가 item·kind보다 정확", [x["clicked"] for x in n[:2]] == [False, True], [x["clicked"] for x in n[:2]])

    # revisit 충족 → 확인함 → answered(ack · acked · ADR)
    c.post("/runs/revisit", json={})
    rv = [i for i in c.get("/inbox").json()["items"] if i["kind"] == "revisit"][0]
    ev("notification_shown", rv["id"], kind="revisit", title="재검토 조건 충족", nid="n-rv")
    x = notes()[0]["items"][0]
    check("revisit 항목: inbox · ADR 번호", x["status"] == "inbox" and x["kind"] == "revisit" and x["adr"] == "0001", x)
    c.post(f"/inbox/{rv['id']}/ack")
    x = notes()[0]["items"][0]
    check("확인함 뒤: answered · ack · acked · ADR 번호", (x["status"], x["answer"], x["outcome"], x["adr"]) == ("answered", "ack", "acked", "0001"), x)

    # detect 초안: 승인하면 쓴 ADR · 거부하면 초안을 지웠으니 번호 없음 (지운 ADR로 보내지 않게)
    r = c.post("/runs/detect", json={}).json()
    rows = [i for i in c.get("/inbox").json()["items"] if i["kind"] == "detect"]
    ok_id, no_id = rows[0]["id"], rows[1]["id"]
    for x in (ok_id, no_id):
        ev("notification_shown", x, kind="detect", nid=f"n-{x}")
    xs = {x["id"]: x for nn in notes()[:2] for x in nn["items"]}
    check("detect 초안: inbox", all(xs[x]["status"] == "inbox" for x in (ok_id, no_id)), xs)
    ap, rj = c.post(f"/inbox/{ok_id}/approve", json={}).json(), c.post(f"/inbox/{no_id}/reject").json()
    xs = {x["id"]: x for nn in notes()[:2] for x in nn["items"]}
    check("detect 승인 → ADR 번호 · 그 ADR이 있다", ap["outcome"] == "written" and xs[ok_id]["adr"] == ap["adr"]
          and c.get(f"/decisions/{ap['adr']}").status_code == 200, xs[ok_id])
    check("detect 거부 → answered · rejected · ADR 번호 없음 (초안을 지웠다)", rj["outcome"] == "rejected" and rj["adr"]
          and (xs[no_id]["status"], xs[no_id]["outcome"], xs[no_id]["adr"]) == ("answered", "rejected", None)
          and c.get(f"/decisions/{rj['adr']}").status_code == 404, (rj, xs[no_id]))

    # 깨진 줄(쓰는 중 읽힌 마지막 줄 등)은 건너뛴다
    with open(svc.events_path, "a", encoding="utf-8") as f:
        f.write('{"at": "2026-10-13T00:00:00+09:00", "event": "notification_sh')
    check("깨진 줄은 건너뜀", len(notes()) == 9)

def scenario_hyo144(tmp):
    """HYO-144 — 대기 일수는 처음 도착 시각에서 센다. 다른 항목을 처리해 stale이 되거나 checkpoint가 늘어도 바뀌지 않는다."""
    print("\n— HYO-144: 대기 시작 시각 고정 —")
    import datetime as dt
    data = os.path.join(tmp, "data144")
    devdata.seed(data)
    svc = RadarService(data)
    svc.run("detect")
    ctx = svc.ctx()
    old = (dt.datetime.now().astimezone() - dt.timedelta(days=15)).isoformat(timespec="seconds")
    det = [i for i in svc.inbox() if i["kind"] == "detect"][0]["id"]
    it = hitl.read_item(ctx, det)
    it["created"] = old  # Mac 연습장처럼 오래전에 도착한 초안
    hitl.save_item(ctx, it)
    caps = [i for i in svc.inbox() if i["kind"] == "capture"]
    bare = caps[1]["id"]  # 앱 메타에 since가 없는 capture — checkpoint 시각으로 센다
    m = svc._meta()
    m["items"][bare].pop("since")
    json.dump(m, open(svc.meta_path, "w", encoding="utf-8"), ensure_ascii=False)
    before = {i["id"]: (i["since"], i["waiting_days"]) for i in svc.inbox()}
    check("준비: detect 초안 15일째", before[det][1] == 15, before[det])

    svc.answer(caps[0]["id"], "approve")  # 다른 항목 처리 → ADR repo가 바뀐다
    r1, r2 = svc.answer(det, "approve"), svc.answer(bare, "approve")
    check("준비: 두 항목 모두 stale로 멈춤", r1["outcome"] == r2["outcome"] == "stale", (r1, r2))
    after = {i["id"]: (i["since"], i["waiting_days"]) for i in svc.inbox()}
    check("detect: stale 뒤에도 대기 시작 그대로 (15일)", after[det] == before[det], (before[det], after[det]))
    check("capture(메타 없음): stale 뒤에도 대기 시작 그대로", after[bare] == before[bare], (before[bare], after[bare]))
    check("export.since(처음 멈춘 시각)는 따로 남는다", hitl.read_item(ctx, det)["export"]["since"] > old)


def scenario_hyo142(tmp):
    """HYO-142 — 사람이 거부한 detect 소식은 다음 detect가 다시 올리지 않는다 (소식 하나 단위). 스텁 기본은 다시 올린다(알림 시험용)."""
    print("\n— HYO-142: 거부한 소식 기억 —")
    from radar.adr_copy import copy_adr

    def round_trip(name, resurface):
        data = os.path.join(tmp, name)
        devdata.seed(data)
        with _Env(RADAR_DETECT_RESURFACE=resurface):
            svc = RadarService(data)
            svc.run("detect")
            rows = {i["technology"]: i["id"] for i in svc.inbox() if i["kind"] == "detect"}
            rj = svc.answer(rows["HanNER-pii"], "reject")
            again = svc.run("detect")
        return svc, rows, rj, again

    svc, rows, rj, again = round_trip("data142", "0")
    ctx = svc.ctx()
    it = hitl.read_item(ctx, rows["HanNER-pii"])
    check("초안 항목에 나온 소식(피드 id)이 적힌다", rj["outcome"] == "rejected" and bool(it.get("sources")), it.get("sources"))
    check("거부 기록 → rejected_sources", set(hitl.rejected_sources(ctx)) == set(it["sources"]), hitl.rejected_sources(ctx))
    check("다시 detect: 거부한 소식은 초안 안 됨 · 제외에 이유", not any(d["technology"] == "HanNER-pii" for d in again["drafts"])
          and any("이전에 거부한 소식" in e["reason"] for e in again["excluded"]), again)
    check("다시 detect: 거부한 초안이 Inbox에 안 돌아옴", "HanNER-pii" not in {i["technology"] for i in svc.inbox() if i["kind"] == "detect"})
    other = hitl.read_item(ctx, rows["vllm"])
    other["export"] = {"state": "closed", "reason": "discard"}  # 「버림」(stale 답)은 소식에 대한 판단이 아니다
    hitl.save_item(ctx, other)
    check("버림은 기억하지 않는다 (거부만)", set(hitl.rejected_sources(ctx)) == set(it["sources"]))
    dst = os.path.join(tmp, "copy142")
    copy_adr(os.path.dirname(os.path.dirname(svc.adr_dir)), dst)
    check("ADR 사본(그림자·데모)에 별도 파일도 간다", os.path.isfile(os.path.join(dst, ".radar", "items", rows["HanNER-pii"] + ".yaml")))

    _svc, _rows, _rj, again = round_trip("data142s", None)
    check("스텁 기본(RADAR_DETECT_RESURFACE 없음 → 1): 거부해도 다시 올린다 (알림 시험용)", any(d["technology"] == "HanNER-pii" for d in again["drafts"]), again["drafts"])


def scenario_hyo132(tmp):
    """HYO-132 — 남김 카드 표시: 관문 kept_by로 강제 이전(+마감일) · 선택 실험 · 표시 없음. 코드가 정한다 (모델 아님)."""
    print("\n— HYO-132: 남김 카드 표시 —")
    import datetime as dt
    from pipeline.detect_feed import url_key
    data = os.path.join(tmp, "data132")
    devdata.seed(data)
    svc = RadarService(data)
    app = server.create_app(svc)
    c, jobs = TestClient(app), app.state.jobs
    c.post("/jobs/detect", json={})
    jobs.join()
    rows = [i for i in c.get("/inbox").json()["items"] if i["kind"] == "detect"]
    check("준비: detect 항목 2개 이상 · 관문 없으면 action null", len(rows) >= 2 and all(i["action"] is None for i in rows), rows)
    check("capture 항목은 action null", all(i["action"] is None for i in c.get("/inbox").json()["items"] if i["kind"] == "capture"))

    def evidence(row):
        md = c.get(f"/inbox/{row['id']}").json()["markdown"]
        return [e["url"] for e in service._front_matter(md).get("evidence") or [] if isinstance(e, dict) and e.get("url")]

    snap = svc.snapshot_dir
    index = json.load(open(os.path.join(snap, "index.json"), encoding="utf-8"))
    os.makedirs(os.path.join(snap, "items"), exist_ok=True)
    today = dt.datetime.fromisoformat(service.now_iso()).date()
    due = today + dt.timedelta(days=30)

    def setup(url, change, body):
        """url의 관문 항목(kept_by = change)과 전문 파일을 쓴다. body None이면 파일 없음 (index는 가리키는데 파일이 없는 경우)."""
        gate = json.load(open(os.path.join(snap, "gate.json"), encoding="utf-8")) if os.path.exists(os.path.join(snap, "gate.json")) else {}
        gate[url] = {"id": "x", "reason": f"anthropic L2 × {change}", "kept_by": [{"technology": "anthropic", "tier": "L2", "change": change}] if change else []}
        json.dump(gate, open(os.path.join(snap, "gate.json"), "w", encoding="utf-8"))
        name = f"items/H132-{abs(hash(url)) % 10**6}.md"
        if body is None:
            if os.path.exists(os.path.join(snap, name)):
                os.remove(os.path.join(snap, name))
        else:
            open(os.path.join(snap, name), "w", encoding="utf-8", newline="\n").write(body)
        index[url_key(url)] = {"source_type": "official_doc", "file": name}
        json.dump(index, open(os.path.join(snap, "index.json"), "w", encoding="utf-8"))

    u0, u1 = evidence(rows[0])[0], evidence(rows[1])[0]
    body = f"# claude-x\n\nclaude-x will be retired on {due.isoformat()}.\nSee migration guide.\n"
    setup(u0, "model_retirement", body)
    setup(u1, "successor_model", "# claude-y\n\nclaude-y is available.\n")
    got = {i["id"]: i for i in c.get("/inbox").json()["items"]}
    a0, a1 = got[rows[0]["id"]]["action"], got[rows[1]["id"]]["action"]
    check("모델 은퇴 + 본문에 날짜 하나 → 강제 이전 · 마감일 · D-day",
          a0 and a0["kind"] == "forced_migration" and a0["label"] == "강제 이전" and a0["deadline"] == due.isoformat() and a0["days_left"] == 30
          and a0["deadline_note"] is None and "retired" in a0["deadline_quote"], a0)
    check("후속 모델 → 선택 실험 · 마감 없음", a1 and a1["kind"] == "optional_trial" and a1["label"] == "선택 실험" and a1["deadline"] is None
          and a1["days_left"] is None, a1)
    d0 = c.get(f"/inbox/{rows[0]['id']}").json()
    check("상세에도 action이 실린다", d0["action"] == a0, d0["action"])

    setup(u1, "breaking", "# z\n\nretired on 2099-01-01\n")
    check("breaking만 → action null", {i["id"]: i for i in c.get("/inbox").json()["items"]}[rows[1]["id"]]["action"] is None)
    setup(u1, "deprecation", "# z\n\nretired on 2099-01-01\n")
    check("deprecation만 → 강제 아님 · action null", {i["id"]: i for i in c.get("/inbox").json()["items"]}[rows[1]["id"]]["action"] is None)
    setup(u0, "eol", None)
    a = {i["id"]: i for i in c.get("/inbox").json()["items"]}[rows[0]["id"]]["action"]
    check("관문 항목은 있는데 전문 파일이 없다 → 강제 이전 · 마감일 null · 「마감일 확인 필요」",
          a and a["kind"] == "forced_migration" and a["deadline"] is None and a["days_left"] is None and a["deadline_note"] == "마감일 확인 필요"
          and "EOL" in a["reason"], a)
    setup(u0, "model_retirement", f"# x\n\nretired on 2027-01-01 and shutdown on 2027-03-01\n")
    a = {i["id"]: i for i in c.get("/inbox").json()["items"]}[rows[0]["id"]]["action"]
    check("본문에 날짜가 여럿 → 마감일 null", a and a["deadline"] is None and a["deadline_note"] == "마감일 확인 필요", a)

    # 근거가 둘이면: 강제 이전이 선택 실험보다 · 강제끼리는 마감일 있는 쪽이 먼저
    def text_of(*urls):
        return "---\nevidence:\n" + "".join(f"  - url: {u}\n" for u in urls) + "---\n# t\n"
    urls = ["https://example.test/a", "https://example.test/b", "https://example.test/c"]
    setup(urls[0], "successor_model", "# a\n")
    setup(urls[1], "eol", "# b\n\nEOL date\n")
    setup(urls[2], "model_retirement", f"# c\n\nretired on {due.isoformat()}\n")
    check("근거 둘: 선택 실험 + 강제 이전 → 강제 이전", svc._card_action(text_of(urls[0], urls[1]))["kind"] == "forced_migration")
    check("근거 둘: 마감일 없는 강제 + 있는 강제 → 마감일 있는 쪽", svc._card_action(text_of(urls[1], urls[2]))["deadline"] == due.isoformat())
    check("근거 url에 관문 항목이 없으면 None", svc._card_action(text_of("https://example.test/none")) is None and svc._card_action("본문만") is None)
    out = c.get("/openapi.json").json()
    check("OpenAPI에 CardAction이 있다", "CardAction" in out["components"]["schemas"])


def scenario_hyo168(tmp):
    """HYO-168 · HYO-170 — 이번 주 목록 API: 빈 상태 · 개발 예시 · 404 · 실사용은 radar-snapshots/detect · 예전 list.json · 파이프라인 모양과 대조."""
    print("\n— HYO-168: 이번 주 목록 —")
    import jobs as jobs_mod
    from pipeline import detect_feed
    data = os.path.join(tmp, "data168")
    os.makedirs(data)
    svc = RadarService(data)
    c = TestClient(server.create_app(svc, jobs=jobs_mod.Jobs(svc, start=False)))
    r = c.get("/week-list")
    check("파일 없음 → 빈 목록 (오류 아님)", r.status_code == 200 and r.json()["week"] is None and r.json()["always"] == [] and r.json()["alarm"] == [], r.text)

    check("ensure_lists: 처음엔 만든다", devdata.ensure_lists(data) is True)
    check("ensure_lists: 있으면 다시 만들지 않는다", devdata.ensure_lists(data) is False)
    j = c.get("/week-list").json()
    check("예시: 가장 새 주차", j["week"] == devdata.LIST_FIXTURE_WEEK and j["weeks"] == [devdata.LIST_FIXTURE_WEEK], j["week"])
    rows = j["always"] + [x for g in j["tech"] for x in g["items"]] + [x for g in j["slots"] for x in g["items"]] + j["alarm"] + j["not_ours"]
    check("예시: 전부 [예시] 제목", rows and all((x["title"] or "").startswith("[예시]") for x in rows))
    check("예시: 접힌 항목의 대표가 「항상」에 있다", all(x["folded_into"] in {y["id"] for y in j["always"]} for x in j["always"] if x["folded_into"]))
    check("예시: 칸이 다 있다 (경보 · 우리 스택 아님 포함)", all(j[k] for k in ("always", "tech", "slots", "alarm", "not_ours")))
    check("없는 주차 → 404", c.get("/week-list", params={"week": "2026-W01"}).status_code == 404)

    # 예시가 파이프라인이 쓰는 list.json과 같은 모양인가 (칸 이름 · 항목 필드)
    pipe = detect_feed.week_list([], None, set(), {"not_ours": []})
    fixture = json.load(open(devdata.LIST_FIXTURE, encoding="utf-8"))
    check("예시 칸 = 파이프라인 칸", set(fixture) == set(pipe), sorted(set(fixture) ^ set(pipe)))
    import schemas
    fields = set(schemas.WeekListItem.model_fields)
    extra = {k for x in rows for k in x} - fields
    check("예시 항목 필드는 계약 안", not extra, extra)

    # 실사용: radar-snapshots/detect/<주차>/list.json — 경보 칸 전(HYO-170 전) 파일도 읽는다
    snaps = os.path.join(tmp, "snaps168")
    os.makedirs(os.path.join(snaps, "detect", "2026-W46"))
    old = {"always": [], "tech": [{"query": "electron", "items": [{"id": "e", "title": "electron v45.0.1", "url": "u", "tier": "L1", "change": "breaking",
                                                                   "reason": "electron L1 × breaking", "rank": 1, "to_detect": True}]}],
           "slots": [], "counts": {"always": 0, "tech": 1, "slots": 0, "to_detect": 1}}
    json.dump(old, open(os.path.join(snaps, "detect", "2026-W46", "list.json"), "w", encoding="utf-8"))
    svc.mode, svc.snapshot_repo = "real", snaps
    j = c.get("/week-list").json()
    check("실사용: radar-snapshots/detect의 주차", j["week"] == "2026-W46" and j["weeks"] == ["2026-W46"], j["weeks"])
    check("실사용: 예전 파일은 경보 · 우리 스택 아님을 빈 칸으로", j["alarm"] == [] and j["not_ours"] == [] and j["tech"][0]["items"][0]["folded_into"] is None, j)

    # 출처 건강 검사 (HYO-172) — 실사용은 <snapshot_repo>/<주차>/source-health.json (detect/ 옆)
    check("출처 건강: 파일 없으면 null", j["source_health"] is None, j.get("source_health"))
    sh_path = os.path.join(snaps, "2026-W46", "source-health.json")
    os.makedirs(os.path.dirname(sh_path))
    sh = {"version": 1, "week": "2026-W46", "checked": 23, "line": "출처 고장 1 — google-gemini (2주째)",
          "problems": [{"key": "page:https://ai.google.dev/x", "kind": "page", "name": "google-gemini", "url": "https://ai.google.dev/x",
                        "reasons": [{"rule": "failed", "detail": "page text too short"}, {"rule": "half", "detail": "본문 45자"}],
                        "streak": 2, "since": "2026-W45", "evidence": {"chars": 45}, "later_key": 1}],
          "known": []}
    json.dump(sh, open(sh_path, "w", encoding="utf-8"), ensure_ascii=False)
    h = c.get("/week-list").json()["source_health"]
    p0 = h["problems"][0]
    check("출처 건강: 필드가 그대로 나온다 (evidence · 모르는 키는 뺀다)",
          h["line"] == sh["line"] and h["checked"] == 23 and p0["name"] == "google-gemini" and p0["kind"] == "page" and p0["streak"] == 2
          and p0["since"] == "2026-W45" and [r["rule"] for r in p0["reasons"]] == ["failed", "half"] and "evidence" not in p0, h)
    # HYO-180: 등록부에 없는 항목 출처 · 통로 — 새 규칙 unregistered · 새 단위 channel이 계약에 있어야 목록 전체가 500으로 죽지 않는다
    sh2 = {**sh, "line": "출처 고장 2 — go, podcast:", "problems": [
        {"key": "source:go", "kind": "source", "name": "go", "url": None, "reasons": [{"rule": "unregistered", "detail": "등록부에 없는 항목 출처"}],
         "streak": 1, "since": "2026-W46"},
        {"key": "channel:podcast:", "kind": "channel", "name": "podcast:", "url": None, "reasons": [{"rule": "unregistered", "detail": "등록부에 없는 통로"}],
         "streak": 1, "since": "2026-W46"}]}
    json.dump(sh2, open(sh_path, "w", encoding="utf-8"), ensure_ascii=False)
    r = c.get("/week-list")
    check("출처 건강: 등록부에 없음(unregistered) · 통로(channel) 단위도 그대로 (HYO-180)",
          r.status_code == 200 and [(p["kind"], p["reasons"][0]["rule"]) for p in r.json()["source_health"]["problems"]]
          == [("source", "unregistered"), ("channel", "unregistered")], r.text[:300])
    # HYO-253: 은퇴한 출처(pool.yaml retired — reddit)의 줄은 은퇴 전에 얼린 주에서도 빼고 머리 한 줄을 다시 만든다
    rss = "https://www.reddit.com/r/LLMDevs/search.rss?q=flair%3A%22News%22"
    sh3 = {**sh, "line": "출처 고장 3 — www.reddit.com, reddit, google-gemini (2주째)", "problems": [
        {"key": f"url:{rss}", "kind": "url", "name": "www.reddit.com", "url": rss, "reasons": [{"rule": "failed", "detail": "HTTP 404"}],
         "streak": 1, "since": "2026-W46"},
        {"key": "url:reddit:r/LLMDevs:flair:News", "kind": "url", "name": "reddit", "url": "reddit:r/LLMDevs:flair:News",
         "reasons": [{"rule": "failed", "detail": "404"}], "streak": 1, "since": "2026-W46"}, sh["problems"][0]]}
    json.dump(sh3, open(sh_path, "w", encoding="utf-8"), ensure_ascii=False)
    h = c.get("/week-list").json()["source_health"]
    check("출처 건강: 은퇴한 출처(reddit) 줄은 빼고 머리 한 줄을 다시 만든다 (HYO-253)",
          [p["name"] for p in h["problems"]] == ["google-gemini"] and h["line"] == "출처 고장 1 — google-gemini (2주째)", h)
    json.dump({**sh3, "problems": sh3["problems"][:2]}, open(sh_path, "w", encoding="utf-8"), ensure_ascii=False)
    h = c.get("/week-list").json()["source_health"]
    check("출처 건강: 은퇴한 출처 줄뿐이면 고장 없음 (머리 줄이 사라진다)", h["problems"] == [] and h["line"] == "출처 이상 없음 (23곳)", h)
    json.dump(sh2, open(sh_path, "w", encoding="utf-8"), ensure_ascii=False)   # 아래 검사는 sh2를 본다
    # 수집기 규칙 목록과 계약이 어긋나면 그 주 목록 전체가 ResponseValidationError(500)로 죽는다 (11/11 — 규칙을 더하다 실측). 두 목록을 대조한다
    import typing
    sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
    from collector import health as collector_health
    import schemas as api_schemas
    rules = set(typing.get_args(api_schemas.SourceHealthReason.model_fields["rule"].annotation))
    check("출처 건강: 계약의 rule 목록 = collector/health.py RULES", rules == set(collector_health.RULES), (rules, set(collector_health.RULES)))
    open(sh_path, "w", encoding="utf-8").write("{ broken")
    r = c.get("/week-list")
    check("출처 건강: 깨진 JSON → null · 목록은 그대로", r.status_code == 200 and r.json()["source_health"] is None and r.json()["week"] == "2026-W46", r.text)
    os.remove(sh_path)
    svc.mode, svc.snapshot_repo = "stub", os.path.join(tmp, "nowhere168")
    dev_dir = os.path.join(data, "lists", devdata.LIST_FIXTURE_WEEK)
    json.dump({**sh, "week": devdata.LIST_FIXTURE_WEEK}, open(os.path.join(dev_dir, "source-health.json"), "w", encoding="utf-8"), ensure_ascii=False)
    check("출처 건강: 개발 예시는 list.json 옆 파일", c.get("/week-list").json()["source_health"]["checked"] == 23)
    os.remove(os.path.join(dev_dir, "source-health.json"))
    svc.mode, svc.snapshot_repo = "real", snaps

    # detect 판정 되돌려 붙이기 (HYO-171 나안) — list.json은 그대로, 이 기기의 detect 실행 기록에서 읽을 때 붙인다
    check("detect 전: 실행 없음 · 줄 판정 null", j["detect_run"] is None and j["tech"][0]["items"][0]["detect"] is None, j)
    old["tech"][0]["items"].append({"id": "f", "title": "electron v45.0.2", "url": "u2", "rank": 2, "to_detect": False})
    old["always"] = [{"id": "s", "title": "electron GHSA", "url": "us", "to_detect": True}]
    json.dump(old, open(os.path.join(snaps, "detect", "2026-W46", "list.json"), "w", encoding="utf-8"))

    def add_run(**kw):
        with open(svc.runs_path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"flow": "detect", "ok": True, "trigger": "schedule", "summary": [], "drafts": [], "alerts": [], **kw}, ensure_ascii=False) + "\n")
    add_run(id="r-old", at="2026-11-10T18:00", input="2026-W46", excluded=[{"url": "us", "reason": "이미 반영됨: electron 45.0.1"}])
    j = c.get("/week-list").json()
    tech, alw = j["tech"][0]["items"], j["always"][0]
    check("예전 실행(url별 판정 전): 버린 소식만 붙고 나머지는 unjudged · recorded false",
          j["detect_run"]["id"] == "r-old" and not j["detect_run"]["recorded"] and alw["detect"]["verdict"] == "excluded"
          and alw["detect"]["reason"].startswith("이미 반영됨") and tech[0]["detect"]["verdict"] == "unjudged", j)
    add_run(id="r-new", at="2026-11-10T19:00", input="2026-W46", excluded=[],
            verdicts=service._detect_verdicts({"candidates": [{"adr": "0018", "source_urls": ["u"]}], "excluded": [{"url": "u", "reason": "x"}]}))
    add_run(id="r-fail", at="2026-11-10T20:00", input="2026-W46", ok=False, verdicts={})
    add_run(id="r-w45", at="2026-11-10T21:00", input="2026-W45", verdicts={"us": {"verdict": "draft", "reason": None, "adr": "0019"}})
    j = c.get("/week-list").json()
    tech, alw = j["tech"][0]["items"], j["always"][0]
    check("같은 주 입력으로 끝까지 돈 마지막 실행 (실패 · 다른 주는 안 본다)", j["detect_run"]["id"] == "r-new" and j["detect_run"]["recorded"], j["detect_run"])
    check("초안이 버림을 이긴다 · adr", tech[0]["detect"] == {"verdict": "draft", "reason": None, "adr": "0018"}, tech[0])
    check("detect로 안 간 줄은 null · 갔는데 언급 없으면 unjudged", tech[1]["detect"] is None and alw["detect"]["verdict"] == "unjudged", (tech[1], alw))
    vd = service._detect_verdicts({"skipped_existing": [{"adr": "0016", "source_urls": ["a"]}], "dropped": [{"reason": "R10: x", "source_urls": ["b"]}],
                                   "draft_failed": [{"type": "E", "message": "m", "source_urls": ["c"]}], "excluded": [{"url": "a", "reason": "y"}]})
    check("판정 칸: 겹침 · R10 · 실패 · 앞 칸이 이긴다",
          [vd[k]["verdict"] for k in "abc"] == ["existing", "dropped", "failed"] and vd["a"]["adr"] == "0016" and vd["c"]["reason"] == "E: m", vd)


def scenario_hyo127(tmp):
    """HYO-127 — 화제 탭(레인 C): 주차 목록·k 자르기·404·빈 상태 · 저장/저장 빼기(멱등·복사본) · capture의 topic · 새 UI 이벤트 · 개발 예시."""
    print("\n— HYO-127: 화제 탭 —")
    import jobs as jobs_mod
    from pipeline import topics as pt
    data = os.path.join(tmp, "data127")
    os.makedirs(data)
    svc = RadarService(data)
    c = TestClient(server.create_app(svc, jobs=jobs_mod.Jobs(svc, start=False)))

    r = c.get("/topics")
    check("파일 없음 → 빈 목록 (오류 아님)", r.status_code == 200 and r.json() == {"week": None, "weeks": [], "method": None, "k": 0, "max_limit": 0, "counts": None, "items": []}, r.text)
    check("파일 없음 → 저장 목록도 빈 목록", c.get("/topics/saved").json() == {"items": []})
    check("파일 없음 → 주차를 줘도 빈 목록", c.get("/topics", params={"week": "2026-W41"}).json()["items"] == [])

    # 개발 예시 — 합성 항목으로 만든다. 다시 불러도 덮어쓰지 않는다
    check("ensure_topics: 처음엔 만든다", devdata.ensure_topics(data) is True)
    check("ensure_topics: 있으면 다시 만들지 않는다", devdata.ensure_topics(data) is False)
    res = json.load(open(os.path.join(data, "topics", devdata.TOPICS_FIXTURE_WEEK + ".json"), encoding="utf-8"))
    items = pt.read_items(devdata.TOPICS_FIXTURE)
    check("예시 항목은 전부 [예시] 제목", items and all(i["title"].startswith("[예시]") for i in items))
    multi = [t for t in res["topics"] if t["n_sources"] > 1]
    check("예시: 여러 출처 토픽 2개 이상 (HN+Reddit · GitHub+HF)", len(multi) >= 2, [t["title"] for t in multi])
    xp = [t for t in res["topics"] if t["n_sources"] == 1 and any(i["source"] == "reddit" and "벤치마크" in i["title"] for i in t["items"])]
    check("예시: 크로스포스트는 한 글로 센다", len(xp) == 1 and xp[0]["n_items"] == 1 and xp[0]["sources"] == {"reddit": 1}, xp)
    check("예시: 한 출처 토픽이 hn·github·huggingface·reddit에 걸친다",
          {s for t in res["topics"] if t["n_sources"] == 1 for s in t["sources"]} == {"hn", "github", "huggingface", "reddit"})

    d = c.get("/topics").json()
    check("GET /topics: 가장 새 주차 · k개 · 순위대로", d["week"] == "2026-W42" and d["weeks"] == ["2026-W42"] and d["k"] == 10 and len(d["items"]) == 10
          and [t["rank"] for t in d["items"]] == list(range(1, 11)) and d["method"] == res["method"] and d["counts"] == res["counts"], d["weeks"])
    top = d["items"][0]
    check("TopicRow: 글 목록 · 대표 인기 · 저장 안 됨", top["posts"] and top["signal"] == top["posts"][0]["signal"] and top["saved"] is False
          and top["n_items"] == len(top["posts"]) and top["week"] == "2026-W42", top)
    check("capture_seed: 제목 · 글 줄 · 결정 질문", top["capture_seed"].startswith(f"화제 (2026-W42): {top['title']}\n- ")
          and top["capture_seed"].endswith("\n\n결정 질문: ") and top["posts"][0]["url"] in top["capture_seed"], top["capture_seed"])
    print("  예시 상위 10:")
    for t in d["items"]:
        print(f"   {t['rank']:>2}. {t['section']:<6} {t['sources']} {t['title']}")

    # 주차 목록 — 새 것 먼저, 주차 이름이 아닌 파일은 무시, k 자르기
    older = {**res, "week": "2026-W41", "k": 3}
    json.dump(older, open(os.path.join(data, "topics", "2026-W41.json"), "w", encoding="utf-8"), ensure_ascii=False)
    open(os.path.join(data, "topics", "notes.json"), "w", encoding="utf-8").write("{}")
    open(os.path.join(data, "topics", "2026-W5.json"), "w", encoding="utf-8").write("{}")
    d = c.get("/topics").json()
    check("주차 목록은 새 것 먼저 · 주차 이름 아닌 파일은 무시", d["weeks"] == ["2026-W42", "2026-W41"] and d["week"] == "2026-W42", d["weeks"])
    d41 = c.get("/topics", params={"week": "2026-W41"}).json()
    check("week 지정 · k 자르기 (파일 k=3)", d41["week"] == "2026-W41" and d41["k"] == 3 and len(d41["items"]) == 3
          and [t["id"] for t in d41["items"]] == [t["id"] for t in res["topics"][:3]] and d41["items"][0]["week"] == "2026-W41")
    check("모르는 주차 → 404", c.get("/topics", params={"week": "2026-W01"}).status_code == 404
          and c.get("/topics", params={"week": "../x"}).status_code == 404)

    # 더 보기 (HYO-154) — k 아래를 파일 순위 그대로, k보다 적게는 안 주고, min(120, 토픽 수)를 넘지 않는다
    n_all = len(res["topics"])
    check("더 보기: max_limit = min(120, 토픽 수)", d41["max_limit"] == min(service.TOPICS_MORE_MAX, n_all), (d41["max_limit"], n_all))
    m5 = c.get("/topics", params={"week": "2026-W41", "limit": 5}).json()
    check("더 보기: limit만큼 파일 순위 그대로", [t["id"] for t in m5["items"]] == [t["id"] for t in res["topics"][:min(5, n_all)]]
          and m5["k"] == 3, [t["rank"] for t in m5["items"]])
    check("더 보기: k보다 작게 주면 k", len(c.get("/topics", params={"week": "2026-W41", "limit": 1}).json()["items"]) == 3)
    check("더 보기: 상한을 넘으면 max_limit", len(c.get("/topics", params={"week": "2026-W41", "limit": 999}).json()["items"]) == d41["max_limit"])
    check("더 보기: limit 0 → 422", c.get("/topics", params={"limit": 0}).status_code == 422)

    # 저장 · 저장 빼기
    tid = top["id"]
    s1 = c.post(f"/topics/{tid}/save", json={"week": "2026-W42"})
    check("저장 → saved", s1.status_code == 200 and s1.json()["ok"] and s1.json()["saved"] is True, s1.text)
    s2 = c.post(f"/topics/{tid}/save", json={"week": "2026-W42"}).json()
    check("두 번 저장 → 멱등 (이미 저장함)", s2["saved"] is True and "이미" in s2["message"] and len(c.get("/topics/saved").json()["items"]) == 1, s2)
    check("GET /topics의 saved 표시", {t["id"]: t["saved"] for t in c.get("/topics").json()["items"]}[tid] is True
          and sum(t["saved"] for t in c.get("/topics").json()["items"]) == 1)
    check("없는 화제 저장 → 404 · 모르는 주차 → 404", c.post("/topics/t-nope/save", json={"week": "2026-W42"}).status_code == 404
          and c.post(f"/topics/{tid}/save", json={"week": "2026-W01"}).status_code == 404)
    check("week 빠짐 → 422", c.post(f"/topics/{tid}/save", json={}).status_code == 422)
    second = d["items"][1]["id"]
    second_save = c.post(f"/topics/{second}/save", json={"week": "2026-W42"})
    sv = c.get("/topics/saved").json()["items"]
    check("저장 목록: 최근 저장 먼저 · 복사본 모양", [x["id"] for x in sv] == [second, tid] and sv[1]["posts"] == top["posts"] and sv[1]["title"] == top["title"]
          and sv[1]["week"] == "2026-W42" and sv[1]["saved_at"] and sv[1]["n_items"] == top["n_items"] and sv[1]["sources"] == top["sources"], sv)
    check("저장 파일은 {items} 한 벌 · 임시 파일 안 남음", set(json.load(open(svc.topics_saved_path, encoding="utf-8"))) == {"items"}
          and not os.path.exists(svc.topics_saved_path + ".tmp") and second_save.status_code == 200)
    os.remove(os.path.join(data, "topics", "2026-W42.json"))
    check("주차 파일을 지워도 저장한 복사본은 남는다", [x["id"] for x in c.get("/topics/saved").json()["items"]] == [second, tid]
          and c.get("/topics").json()["week"] == "2026-W41")
    u = c.post(f"/topics/{tid}/unsave").json()
    check("저장 빼기 → saved false · 목록에서 사라짐", u["ok"] and u["saved"] is False and [x["id"] for x in c.get("/topics/saved").json()["items"]] == [second], u)
    check("저장하지 않은 화제 빼기 → 404", c.post(f"/topics/{tid}/unsave").status_code == 404)
    evs = events(svc)
    check("행동 로그: topic_saved(week) · topic_unsaved",
          any(e["event"] == "topic_saved" and e["item"] == tid and e["detail"] == {"week": "2026-W42"} for e in evs)
          and any(e["event"] == "topic_unsaved" and e["item"] == tid for e in evs)
          and sum(e["event"] == "topic_saved" and e["item"] == tid for e in evs) == 1)  # 멱등 두 번째는 기록하지 않는다

    # 화제 폴더 환경 변수
    alt = os.path.join(tmp, "alt-topics")
    os.makedirs(alt)
    shutil.copy(os.path.join(data, "topics", "2026-W41.json"), os.path.join(alt, "2026-W40.json"))
    os.environ["RADAR_TOPICS_DIR"] = alt
    try:
        svc2 = RadarService(data)
        check("RADAR_TOPICS_DIR이 화제 폴더를 바꾼다", svc2.topics_dir == os.path.abspath(alt) and svc2.topics()["weeks"] == ["2026-W40"])
    finally:
        del os.environ["RADAR_TOPICS_DIR"]
    check("기본 화제 폴더 = <data>/topics", svc.topics_dir == os.path.abspath(os.path.join(data, "topics")))

    # capture 연결 — 동작은 그대로, 행동 로그에만 남는다
    convs = json.load(open(os.path.join(devdata.FIX, "conversations.json"), encoding="utf-8"))
    cdata = os.path.join(tmp, "data127c")
    devdata.seed(cdata)
    csvc = RadarService(cdata)
    jj = jobs_mod.Jobs(csvc, start=False)
    cc = TestClient(server.create_app(csvc, jobs=jj))
    ref = {"id": tid, "week": "2026-W42"}
    r = cc.post("/capture", json={"conversation": convs["V8"], "topic": ref})
    check("capture(topic) → 접수", r.status_code == 200 and r.json()["outcome"] == "awaiting", r.text)
    ce = [e for e in events(csvc) if e["event"] == "capture_submitted"]
    check("capture_submitted detail에 topic", ce and ce[-1]["detail"]["topic"] == ref, ce)
    cc.post("/capture", json={"conversation": convs["V4"]})
    check("topic 없으면 detail에 topic 칸 없음", "topic" not in [e for e in events(csvc) if e["event"] == "capture_submitted"][-1]["detail"])
    check("topic 모양이 틀리면 422", cc.post("/capture", json={"conversation": convs["V8"], "topic": {"id": "x"}}).status_code == 422)
    j = cc.post("/jobs/capture", json={"conversation": convs["V8"], "topic": ref})
    jid = j.json()["job"]["id"]
    jj.run_one(*jj.q.get_nowait())
    check("작업 capture도 topic을 넘긴다", j.status_code == 202 and jj.get(jid)["state"] == "done"
          and [e for e in events(csvc) if e["event"] == "capture_submitted"][-1]["detail"]["topic"] == ref)

    # UI 이벤트
    ok = [c.post("/events", json={"event": ev, "item": it}).status_code for ev, it in (("topics_opened", None), ("topic_opened", tid))]
    check("새 UI 이벤트 topics_opened · topic_opened 접수", ok == [200, 200]
          and any(e["event"] == "topic_opened" and e["item"] == tid and e["source"] == "app" for e in events(svc)))

    # 개발 데이터 시드가 예시를 만든다
    check("개발 데이터 시드가 화제 예시 주차를 만든다", os.path.exists(os.path.join(cdata, "topics", devdata.TOPICS_FIXTURE_WEEK + ".json"))
          and cc.get("/topics").json()["week"] == devdata.TOPICS_FIXTURE_WEEK)


def scenario_hyo302(tmp):
    """HYO-302 — repo 보기: health.repos · 이번 주 목록 줄의 repos (basis · CLAUDE.md 의존성 표 · 외부 모델·서비스 표 · radar-slots.yaml)."""
    print("\n— HYO-302: repo 보기 —")
    import jobs as jobs_mod
    root = os.path.join(tmp, "r302")
    os.makedirs(os.path.join(root, "adr", "docs", "adr"))
    for repo, deps, services in (("repo-b", "| fastapi | api |", "| Anthropic `claude-sonnet-5-5` (effort medium) | eval |"),
                                 ("repo-a", "| React 19 · Tailwind 4 | web |", "| OpenAI `gpt-6-luna` | eval |")):
        os.makedirs(os.path.join(root, repo))
        with open(os.path.join(root, repo, "CLAUDE.md"), "w", encoding="utf-8") as f:
            f.write(f"# x\n\n### 의존성 → component\n\n| 의존성 | component |\n|---|---|\n{deps}\n\n### 외부 모델·서비스\n\n| 모델·서비스 | component |\n|---|---|\n{services}\n")
    with open(os.path.join(root, "repo-b", ".python-version"), "w", encoding="utf-8") as f:  # 런타임 근거 — basis · 표에는 python이 없다
        f.write("3.12\n")
    targets = os.path.join(root, "adr", "radar-targets.json")
    json.dump([{"repo": "repo-b", "path": "../repo-b"}, {"repo": "repo-a", "path": "../repo-a"}], open(targets, "w", encoding="utf-8"))
    snaps = os.path.join(root, "snaps")
    wk = os.path.join(snaps, "detect", "2026-W46")
    os.makedirs(wk)

    def it(i):
        return {"id": i, "title": i, "url": "u-" + i, "rank": 1, "to_detect": False}
    lst = {"always": [it("al")], "alarm": [it("ar")], "not_ours": [it("no")],
           "tech": [{"query": "Numpy", "items": [it("t1")]}, {"query": "fastapi", "items": [it("t2")]},
                    {"query": "claude-sonnet-5-5", "items": [it("t3")]}, {"query": "nobody", "items": [it("t4")]}, {"query": "python", "items": [it("t5")]}],
           "slots": [{"slot": "gate", "name": "관문", "current": [], "items": [it("s1")]}, {"slot": "ghost", "items": []}],
           "counts": {}}
    json.dump(lst, open(os.path.join(wk, "list.json"), "w", encoding="utf-8"))
    json.dump({"repos": [{"repo": "repo-a", "versions": {"numpy": ["2.0"]}}, {"repo": "gone", "versions": {"nobody": ["1"]}}]},
              open(os.path.join(wk, "basis.json"), "w", encoding="utf-8"))
    with open(os.path.join(root, "adr", "radar-slots.yaml"), "w", encoding="utf-8") as f:
        f.write("slots:\n- id: gate\n  repo: repo-b\n  component: pipeline\n- id: ghost\n  repo: not-a-target\n  component: x\n")
    svc = RadarService(os.path.join(tmp, "data302"), adr_dir=os.path.join(root, "adr", "docs", "adr"), targets=targets)
    svc.mode, svc.snapshot_repo = "real", snaps
    c = TestClient(server.create_app(svc, jobs=jobs_mod.Jobs(svc, start=False)))
    check("health.repos: 대상 repo 이름순", c.get("/health").json()["repos"] == ["repo-a", "repo-b"], c.get("/health").json())
    j = c.get("/week-list").json()
    tech = {g["query"]: g for g in j["tech"]}
    check("기술: basis versions(정규화 이름)로 닿는다 — Numpy → repo-a", tech["Numpy"]["repos"] == ["repo-a"], tech["Numpy"]["repos"])
    check("기술: CLAUDE.md 의존성 표 첫 칸으로 닿는다 — fastapi → repo-b", tech["fastapi"]["repos"] == ["repo-b"], tech["fastapi"]["repos"])
    check("기술: 외부 모델·서비스 표 안 모델 id로 닿는다 — claude-sonnet-5-5 → repo-b", tech["claude-sonnet-5-5"]["repos"] == ["repo-b"], tech["claude-sonnet-5-5"]["repos"])
    check("기술: 언어 런타임(.python-version)으로 닿는다 — python → repo-b", tech["python"]["repos"] == ["repo-b"], tech["python"]["repos"])
    check("기술: 어디에도 안 닿거나 대상이 아닌 repo(basis의 gone)는 빈 목록", tech["nobody"]["repos"] == [], tech["nobody"]["repos"])
    check("기술 줄은 묶음과 같은 repos", [x["repos"] for g in j["tech"] for x in g["items"]] == [g["repos"] for g in j["tech"] for _ in g["items"]])
    slots = {g["slot"]: g for g in j["slots"]}
    check("자리: radar-slots.yaml의 repo — 줄도 같다", slots["gate"]["repos"] == ["repo-b"] and slots["gate"]["items"][0]["repos"] == ["repo-b"], slots["gate"])
    check("자리: 대상이 아닌 repo는 빈 목록", slots["ghost"]["repos"] == [], slots["ghost"])
    check("항상 · 경보 · 우리 스택 아님은 repos []", all(x["repos"] == [] for k in ("always", "alarm", "not_ours") for x in j[k]) and j["always"], j["always"])
    # 근거가 빠져도 목록은 산다
    os.remove(os.path.join(wk, "basis.json"))
    os.remove(os.path.join(root, "adr", "radar-slots.yaml"))
    os.remove(os.path.join(root, "repo-a", "CLAUDE.md"))
    r = c.get("/week-list")
    j = r.json()
    tech = {g["query"]: g for g in j["tech"]}
    check("basis · slots 파일 · CLAUDE.md가 없어도 목록은 200 — 닿던 것만 빈 목록, 남은 근거는 그대로",
          r.status_code == 200 and tech["Numpy"]["repos"] == [] and tech["fastapi"]["repos"] == ["repo-b"] and all(g["repos"] == [] for g in j["slots"]), r.text[:300])
    svc.targets = os.path.join(root, "none.json")
    check("targets 파일을 못 읽으면 health.repos 빈 목록 · 목록은 200", c.get("/health").json()["repos"] == [] and c.get("/week-list").status_code == 200)


def scenario_hyo152(tmp):
    """HYO-152 — 화제 계층 제안 모드 + 피드백 루프: 부모 제안(갈래·짝) · 양방향이면 없음 · 응답 저장(서버가 짝·갈래를 적는다) · 현재 제안이 아니면 404 · 직접 묶기 · 후보 검색."""
    print("\n— HYO-152: 화제 부모 제안·피드백 —")
    import time
    import jobs as jobs_mod
    data = os.path.join(tmp, "data152")
    os.makedirs(os.path.join(data, "topics"))

    def item(iid, title, source="huggingface"):
        return {"id": iid, "source": source, "title": title, "url": "https://example.com/" + iid, "pop": 1.0, "signal": "HF 좋아요 1"}

    def topic(tid, rank, *items):
        return {"id": tid, "rank": rank, "section": "single", "title": items[0]["title"], "url": items[0]["url"], "n_sources": 1,
                "sources": {"huggingface": len(items)}, "n_items": len(items), "items": list(items)}

    topics = [
        topic("t-base", 1, item("hf-model:deepseek-ai/DeepSeek-V4.1-Flash", "deepseek-ai/DeepSeek-V4.1-Flash · Hugging Face")),
        topic("t-other", 2, item("hf-model:acme/Unrelated-Thing", "acme/Unrelated-Thing · Hugging Face")),
        topic("t-gguf", 3, item("hf-model:unsloth/DeepSeek-V4.1-Flash-GGUF", "unsloth/DeepSeek-V4.1-Flash-GGUF · Hugging Face"),
              item("hf-model:bartowski/DeepSeek-V4.1-Flash-GGUF", "bartowski/DeepSeek-V4.1-Flash-GGUF · Hugging Face")),
        # 양방향: A의 글이 B의 글의 부모이기도 하고 자식이기도 하다
        topic("t-a", 4, item("hf-model:o/Foo-Bar-2", "o/Foo-Bar-2 · Hugging Face"), item("hf-model:o/Zed-Lite-3-GGUF", "o/Zed-Lite-3-GGUF · Hugging Face")),
        topic("t-b", 5, item("hf-model:o/Zed-Lite-3", "o/Zed-Lite-3 · Hugging Face"), item("hf-model:o/Foo-Bar-2-GGUF", "o/Foo-Bar-2-GGUF · Hugging Face")),
        # 부모 후보가 둘 — 발화한 짝이 더 많은 쪽(t-many)이 이긴다
        topic("t-few", 6, item("hf-model:o/Qwen9-Next", "o/Qwen9-Next · Hugging Face")),
        topic("t-many", 7, item("hf-model:o/Qwen9-Next-Base", "o/Qwen9-Next-Base · Hugging Face"), item("hf-model:mirror/Qwen9-Next-Base", "mirror/Qwen9-Next-Base · Hugging Face")),
        topic("t-kid", 8, item("hf-model:o/Qwen9-Next-Base-AWQ", "o/Qwen9-Next-Base-AWQ · Hugging Face")),
    ]
    wk = os.path.join(data, "topics", "2026-W43.json")
    json.dump({"week": "2026-W43", "method": "test", "k": 8, "counts": {}, "topics": topics}, open(wk, "w", encoding="utf-8"), ensure_ascii=False)
    svc = RadarService(data)
    c = TestClient(server.create_app(svc, jobs=jobs_mod.Jobs(svc, start=False)))
    rows = {t["id"]: t for t in c.get("/topics").json()["items"]}

    sg = rows["t-gguf"]["parent_suggestion"]
    check("GGUF 화제 → 원본 모델 화제를 부모로 제안 (P1-prefix · 짝 둘)", sg and sg["topic_id"] == "t-base" and sg["rank"] == 1 and sg["rule"] == "P1-prefix"
          and sg["pairs"] == [["hf-model:unsloth/DeepSeek-V4.1-Flash-GGUF", "hf-model:deepseek-ai/DeepSeek-V4.1-Flash"],
                              ["hf-model:bartowski/DeepSeek-V4.1-Flash-GGUF", "hf-model:deepseek-ai/DeepSeek-V4.1-Flash"]]
          and sg["verdict"] is None and sg["title"] == topics[0]["title"] and sg["url"] == topics[0]["url"], sg)
    check("부모·무관한 화제는 제안 없음 · 직접 묶기도 없음", rows["t-base"]["parent_suggestion"] is None and rows["t-other"]["parent_suggestion"] is None
          and rows["t-gguf"]["parent_manual"] is None)
    check("양방향 발화(t-a ↔ t-b) → 제안 없음", rows["t-a"]["parent_suggestion"] is None and rows["t-b"]["parent_suggestion"] is None)
    check("부모 후보가 여럿이면 발화한 짝이 많은 쪽 하나 — 같으면 순위 낮은(앞선) 쪽",
          rows["t-kid"]["parent_suggestion"]["topic_id"] == "t-many" and rows["t-kid"]["parent_suggestion"]["rule"] == "P1-prefix",
          rows["t-kid"]["parent_suggestion"])

    # P2 갈래 · 앞 2토막 공유 갈래 — 갈래 이름이 제안에 실린다
    t2 = topics + [topic("t-app", 9, item("github:dev/photo-tool", "I built a photo tool using DeepSeek-V4.1-Flash for tagging", "github")),
                   topic("t-fp4", 10, item("hf-model:nv/Qwen3.8-Flash-FP4", "nv/Qwen3.8-Flash-FP4 · Hugging Face")),
                   topic("t-gg2", 11, item("hf-model:isa/Qwen3.8-Flash-Coder-GGUF", "isa/Qwen3.8-Flash-Coder-GGUF · Hugging Face")),
                   # 부모 자체를 담은 화제: 원본 모델 글과 GGUF 글이 한 화제 — GGUF 글만 보면 블로그 글의 하위지만, 원본 글이 블로그 글과 이름이 같다
                   topic("t-lfm", 12, item("hf-model:o/Lfm-9", "o/Lfm-9 · Hugging Face"), item("hf-model:o/Lfm-9-GGUF", "o/Lfm-9-GGUF · Hugging Face")),
                   topic("t-blog", 13, item("hn:900", "Lfm-9: Built for fast on-device agents", "hn"))]
    json.dump({"week": "2026-W43", "method": "test", "k": 13, "counts": {}, "topics": t2}, open(wk, "w", encoding="utf-8"), ensure_ascii=False)
    os.utime(wk, (time.time() + 5, time.time() + 5))  # 캐시는 파일 mtime으로 갱신된다
    rows = {t["id"]: t for t in c.get("/topics").json()["items"]}
    check("파일이 바뀌면 캐시를 버린다 → 새 화제의 제안", rows["t-app"]["parent_suggestion"] and rows["t-app"]["parent_suggestion"]["topic_id"] == "t-base"
          and rows["t-app"]["parent_suggestion"]["rule"] == "P2", rows["t-app"]["parent_suggestion"])
    check("앞 2토막 공유 → P1-shared", rows["t-gg2"]["parent_suggestion"] and rows["t-gg2"]["parent_suggestion"]["topic_id"] == "t-fp4"
          and rows["t-gg2"]["parent_suggestion"]["rule"] == "P1-shared", rows["t-gg2"]["parent_suggestion"])
    check("부모와 이름이 같은 글을 담은 화제 → 그 부모는 제안하지 않는다 (v3 변경 2026-10-28)",
          rows["t-lfm"]["parent_suggestion"] is None and rows["t-blog"]["parent_suggestion"] is None, rows["t-lfm"]["parent_suggestion"])

    # 응답 — 서버가 계산한 짝·갈래를 적는다 (클라이언트 값 무시)
    body = {"week": "2026-W43", "parent_id": "t-base", "verdict": "accept"}
    r = c.post("/topics/t-gguf/parent-feedback", json={**body, "rule": "P2", "pairs": [["x", "y"]]})
    check("맞음 → 200 · verdict accept", r.status_code == 200 and r.json()["ok"] and r.json()["verdict"] == "accept", r.text)
    recs = [json.loads(x) for x in open(svc.topic_feedback_path, encoding="utf-8")]
    check("기록: 등록된 모양 · 짝·갈래는 서버 계산값 · by user-feedback",
          len(recs) == 1 and set(recs[0]) == {"week", "child_topic", "parent_topic", "pairs", "rule", "verdict", "by", "at"}
          and recs[0]["rule"] == "P1-prefix" and recs[0]["pairs"] == sg["pairs"] and recs[0]["by"] == "user-feedback"
          and recs[0]["child_topic"] == "t-gguf" and recs[0]["parent_topic"] == "t-base" and recs[0]["verdict"] == "accept", recs)
    check("GET /topics에 verdict가 비친다", {t["id"]: t for t in c.get("/topics").json()["items"]}["t-gguf"]["parent_suggestion"]["verdict"] == "accept")
    c.post("/topics/t-gguf/parent-feedback", json={**body, "verdict": "reject"})
    recs = [json.loads(x) for x in open(svc.topic_feedback_path, encoding="utf-8")]
    check("응답을 바꾸면 마지막 것이 보이고 이력은 남는다", len(recs) == 2 and recs[0]["verdict"] == "accept" and recs[1]["verdict"] == "reject"
          and {t["id"]: t for t in c.get("/topics").json()["items"]}["t-gguf"]["parent_suggestion"]["verdict"] == "reject")
    check("현재 제안이 아닌 부모에 답하면 404 (기록 안 늘어남)", c.post("/topics/t-gguf/parent-feedback", json={**body, "parent_id": "t-other"}).status_code == 404
          and c.post("/topics/t-base/parent-feedback", json={**body, "parent_id": "t-gguf"}).status_code == 404
          and len(open(svc.topic_feedback_path, encoding="utf-8").read().splitlines()) == 2)
    check("없는 화제 · 모르는 주차 → 404 · 모양이 틀리면 422", c.post("/topics/t-nope/parent-feedback", json=body).status_code == 404
          and c.post("/topics/t-gguf/parent-feedback", json={**body, "week": "2026-W01"}).status_code == 404
          and c.post("/topics/t-gguf/parent-feedback", json={**body, "verdict": "manual"}).status_code == 422)
    evs = events(svc)
    check("행동 로그: topic_parent_feedback", any(e["event"] == "topic_parent_feedback" and e["item"] == "t-gguf"
                                              and e["detail"]["verdict"] == "reject" and e["detail"]["rule"] == "P1-prefix" for e in evs))

    # 직접 묶기
    r = c.post("/topics/t-other/parent", json={"week": "2026-W43", "parent_id": "t-base"})
    check("직접 묶기 → manual", r.status_code == 200 and r.json()["verdict"] == "manual", r.text)
    row = {t["id"]: t for t in c.get("/topics").json()["items"]}["t-other"]
    check("parent_manual에 부모가 뜬다", row["parent_manual"] == {"topic_id": "t-base", "title": topics[0]["title"]}, row["parent_manual"])
    last = json.loads(open(svc.topic_feedback_path, encoding="utf-8").read().splitlines()[-1])
    check("직접 묶기 기록: pairs 빈 목록 · rule manual", last["pairs"] == [] and last["rule"] == "manual" and last["verdict"] == "manual"
          and last["child_topic"] == "t-other" and last["parent_topic"] == "t-base")
    c.post("/topics/t-other/parent", json={"week": "2026-W43", "parent_id": "t-many"})
    row = {t["id"]: t for t in c.get("/topics").json()["items"]}["t-other"]
    check("다시 묶으면 마지막 것이 이긴다", row["parent_manual"]["topic_id"] == "t-many")
    r = c.post("/topics/t-other/parent", json={"week": "2026-W43", "parent_id": None})
    last = json.loads(open(svc.topic_feedback_path, encoding="utf-8").read().splitlines()[-1])
    check("풀기 → manual_clear 기록 · parent_manual 없음", r.json()["verdict"] == "manual_clear" and last["verdict"] == "manual_clear"
          and last["parent_topic"] == "t-many" and {t["id"]: t for t in c.get("/topics").json()["items"]}["t-other"]["parent_manual"] is None)
    n = len(open(svc.topic_feedback_path, encoding="utf-8").read().splitlines())
    r = c.post("/topics/t-other/parent", json={"week": "2026-W43", "parent_id": None})
    check("묶은 게 없는데 풀기 → 아무것도 안 적는다", r.status_code == 200 and r.json()["verdict"] is None
          and len(open(svc.topic_feedback_path, encoding="utf-8").read().splitlines()) == n)
    check("직접 묶기: 없는 부모 404 · 자기 자신 400 · 없는 화제 404",
          c.post("/topics/t-other/parent", json={"week": "2026-W43", "parent_id": "t-nope"}).status_code == 404
          and c.post("/topics/t-other/parent", json={"week": "2026-W43", "parent_id": "t-other"}).status_code == 400
          and c.post("/topics/t-nope/parent", json={"week": "2026-W43", "parent_id": "t-base"}).status_code == 404)

    # 후보 검색
    r = c.get("/topics/parent-candidates", params={"week": "2026-W43", "q": "deepseek"}).json()["items"]
    check("후보 검색: 제목 부분 일치(대소문자 무시) · 순위순", [x["id"] for x in r] == ["t-base", "t-gguf", "t-app"] and r[0]["rank"] == 1 and "title" in r[0], r)
    check("후보 검색: q 없으면 전체 · limit", len(c.get("/topics/parent-candidates", params={"week": "2026-W43", "limit": 3}).json()["items"]) == 3
          and len(c.get("/topics/parent-candidates").json()["items"]) == 13)
    check("후보 검색: limit 51 → 422 · 모르는 주차 404", c.get("/topics/parent-candidates", params={"limit": 51}).status_code == 422
          and c.get("/topics/parent-candidates", params={"week": "2026-W01"}).status_code == 404)

    # 예시(스텁) 데이터는 제안 칸이 있어도 오류 없이 돈다
    sdata = os.path.join(tmp, "data152s")
    devdata.seed(sdata)
    ssvc = RadarService(sdata)
    sc = TestClient(server.create_app(ssvc, jobs=jobs_mod.Jobs(ssvc, start=False)))
    srows = sc.get("/topics").json()["items"]
    check("개발 예시 화제: parent_suggestion · parent_manual 칸이 있다", srows and all("parent_suggestion" in x and "parent_manual" in x for x in srows))



CHECK_ROWS_245 = [  # (id, source, 자리들, 모델, also) — 자리 repo는 픽스처 대상(finance-verifier · medical-mate), 마지막 자리만 대상 밖
    ("hf:acme/judge-ko", "huggingface", ["fv-judge", "mm-summary"], "judge-ko", None),
    ("vendor:acme:model-x", "vendor", ["fv-judge"], "model-x", ["hn:mx"]),
    ("hf:acme/summ-ko", "huggingface", ["mm-summary"], "summ-ko", None),
    ("hf:acme/old-one", "huggingface", ["mm-summary"], "old-one", None),
    ("hf:acme/elsewhere", "huggingface", ["x-slot"], "elsewhere", None),
]


def _check_json_245(root, week):
    """「확인 필요」 다섯 줄이 든 check.json을 파이프라인(detect_feed.build)으로 만든다 — 화면 쪽 계약이 파이프라인 출력과 맞는지가 같이 걸린다."""
    from pipeline import detect_feed
    run, snap, out = (os.path.join(root, week, x) for x in ("run", "snap", "out"))
    os.makedirs(run)
    os.makedirs(snap)
    items = [{"id": i, "source": src, "channels": [src], "title": f"acme/{m}", "url": f"https://example.com/{src}/{m}",
              "text": f"{m} — 새 모델 카드. 한국어 표시는 없다.", "meta": {}, "created_at": "2026-11-17T00:00:00Z"}
             for i, src, _s, m, _a in CHECK_ROWS_245]
    with open(os.path.join(snap, "items.jsonl"), "w", encoding="utf-8") as f:
        f.write("".join(json.dumps(it, ensure_ascii=False) + "\n" for it in items))
    json.dump({"snapshot": snap, "counts": {"items": 5, "lane_a": 0}, "lane_a_gate": {"model": "stub", "label": "0/0", "total_kept": 0}},
              open(os.path.join(run, "run.json"), "w", encoding="utf-8"))
    json.dump([], open(os.path.join(run, "lane_a.json"), "w", encoding="utf-8"))
    check_rows = [{"id": i, "title": f"acme/{m}", "url": f"https://example.com/{src}/{m}", "source": src, "model": m, "slots": s,
                   "reason": f"{m}: 역할 조건 일부를 모른다", "switch": "", "popularity": 1, **({"also": a} if a else {})}
                  for i, src, s, m, a in CHECK_ROWS_245]
    slots = {"per_slot": {"fv-judge": [], "mm-summary": [], "x-slot": []}, "candidates": 5, "releases": 5, "to_detect": [],
             "slot_names": {"fv-judge": "주장 판정", "mm-summary": "상담 요약", "x-slot": "남의 자리"},
             "slot_repos": {"fv-judge": "finance-verifier", "mm-summary": "medical-mate", "x-slot": "not-a-target"},
             "slot_roles": {"fv-judge": "주장을 근거와 대조", "mm-summary": "상담 기록 요약", "x-slot": "x"}, "check": check_rows}
    json.dump(slots, open(os.path.join(run, "slots.json"), "w", encoding="utf-8"), ensure_ascii=False)
    detect_feed.build(run, out)
    return json.load(open(os.path.join(out, "check.json"), encoding="utf-8"))


def scenario_hyo314(tmp):
    """HYO-314 — 기각 취소: 기각한 detect 초안 · 「확인 필요」 후보를 목록에서 보고, 사유를 적어 기각을 풀고(기록은 남는다) 그 소식 하나로 초안을 다시 만든다.
    check 줄은 check.json에서 · 초안 기각 소식은 feed.json + gate.json(자리) + items.jsonl(원문)에서 찾는다. 승인한 항목은 이 길이 아니다."""
    print("\n— HYO-314: 기각 취소 —")
    import jobs as jobs_mod
    week, iid = "2026-W47", "check-2026-W47"
    data = os.path.join(tmp, "data314")
    devdata.seed(data)
    svc = RadarService(data)
    c = TestClient(server.create_app(svc, jobs=jobs_mod.Jobs(svc, start=False)))
    chk = _check_json_245(os.path.join(tmp, "pipe314"), week)
    os.makedirs(os.path.join(data, "lists", week))
    json.dump(chk, open(os.path.join(data, "lists", week, "check.json"), "w", encoding="utf-8"), ensure_ascii=False)
    A, B, C = CHECK_ROWS_245[0][0], CHECK_ROWS_245[1][0], CHECK_ROWS_245[2][0]
    check("기각 목록: 기각한 것이 없으면 빈 목록", c.get("/rejected").json() == {"items": []})

    # 1. 「확인 필요」 후보 기각 → 목록 → 기각 취소 + 다시 초안
    c.post(f"/inbox/{iid}/check/reject", json={"row": B})
    rows = c.get("/rejected").json()["items"]
    by_src = {r["source"]: r for r in rows}
    check("기각 목록: check 기각 — 소식마다 한 줄(접힌 글 포함) · via check · 주차 · 모델 이름 · 아직 취소 아님",
          set(by_src) == {B, "hn:mx"} and by_src[B]["via"] == "check" and by_src[B]["week"] == week and by_src[B]["title"] == "model-x"
          and not by_src[B]["cancelled"] and by_src[B]["new_item"] is None and by_src[B]["rejected_at"], rows)
    rec_id = by_src[B]["item"]
    check("기각 취소: 사유가 없으면 400 · 기억은 그대로", c.post(f"/rejected/{rec_id}/redraft", json={"source": B, "why": "  "}).status_code == 400
          and B in hitl.rejected_sources(svc.ctx()))
    check("기각 취소: 없는 항목 404 · 항목에 없는 소식 404", c.post("/rejected/nope-1/redraft", json={"why": "x"}).status_code == 404
          and c.post(f"/rejected/{rec_id}/redraft", json={"source": "hf:zzz", "why": "x"}).status_code == 404)
    n_runs = len(svc.runs(limit=500))
    r = c.post(f"/rejected/{rec_id}/redraft", json={"source": B, "why": "W47 후보를 시험해 보고 싶다"}).json()
    new = r.get("new_item")
    drow = next((i for i in c.get("/inbox").json()["items"] if i["id"] == new), None)
    check("기각 취소 + 다시 초안 → drafted · 새 detect 항목(기술 = 모델 이름) · ADR 번호 · 사용량", r["outcome"] == "drafted" and drow and drow["kind"] == "detect"
          and drow["technology"] == "model-x" and r["adr"] and r["usage"] and r["message"].startswith("기각을 취소했고"), (r, drow))
    rj = hitl.rejected_sources(svc.ctx())
    rec = hitl.read_item(svc.ctx(), rec_id)
    check("기각 취소: 그 소식만 기억에서 빠진다 (접힌 글은 그대로) · 기록은 history에 남고 reason은 reject 그대로", B not in rj and "hn:mx" in rj
          and rec["withdrawn_sources"] == [B] and rec["export"]["reason"] == "reject"
          and [h["reason"] for h in rec["history"]] == ["reject", "reject_withdrawn"] and rec["history"][1]["why"] == "W47 후보를 시험해 보고 싶다", rec)
    check("기각 취소: 새 초안의 소식 = 그 소식 · 실행 기록(runs) 안 남김 · 행동 로그 reject_withdrawn + redraft + item_created(via redraft)",
          hitl.read_item(svc.ctx(), new)["sources"] == [B] and len(svc.runs(limit=500)) == n_runs
          and any(e["event"] == "reject_withdrawn" and e["item"] == rec_id and e["detail"]["news"] == B for e in events(svc))
          and any(e["event"] == "redraft" and e["detail"]["outcome"] == "drafted" and e["detail"]["new_item"] == new for e in events(svc))
          and any(e["event"] == "item_created" and e["item"] == new and e["detail"].get("via") == "redraft" for e in events(svc)))
    check("기각 취소: 임시 입력 폴더는 지운다", not glob.glob(os.path.join(svc.tmp, "check-draft-*")))
    after = {x["source"]: x for x in c.get("/rejected").json()["items"]}
    check("기각 목록: 취소한 줄은 cancelled · 사유 · 새 초안 항목이 붙는다", after[B]["cancelled"] and after[B]["cancel_why"] == "W47 후보를 시험해 보고 싶다"
          and after[B]["new_item"] == new and not after["hn:mx"]["cancelled"], after)

    # 2. 두 번째 취소는 거부 — 서비스는 이미 취소한 소식이면 취소를 건너뛰고 초안만 다시 돌린다 (실패 뒤 재시도 길)
    try:
        hitl.withdraw_reject(svc.ctx(), rec_id, "또", sources=[B])
        twice = False
    except hitl.HitlError:
        twice = True
    check("두 번째 취소는 hitl이 거부한다", twice)
    r2 = c.post(f"/rejected/{rec_id}/redraft", json={"source": B}).json()
    rec2 = hitl.read_item(svc.ctx(), rec_id)
    check("이미 취소한 소식 + 사유 없음: 취소는 건너뛰고(history 그대로) 초안만 다시 — 대기 초안이 이미 있어 R14로 거른다(중복 초안을 안 만든다)",
          r2["outcome"] == "no_draft" and "R14" in r2["message"] and not r2["message"].startswith("기각을 취소했고")
          and [h["reason"] for h in rec2["history"]] == ["reject", "reject_withdrawn"], (r2, rec2["history"]))

    # 3. 기각 아닌 항목은 거부 — 승인 대기 초안 · 내가 만든 초안
    check("기각 아닌 항목(검토 대기 초안)은 409", c.post(f"/rejected/{new}/redraft", json={"why": "x"}).status_code == 409)
    check("승인 대기 초안은 기각 목록에 없다", new not in {x["item"] for x in c.get("/rejected").json()["items"]})

    # 4. 초안을 기각한 항목 → 목록(via draft) → feed.json + gate.json + items.jsonl에서 찾아 다시 초안
    r = c.post(f"/inbox/{new}/reject").json()
    check("초안 기각 → rejected", r["outcome"] == "rejected" and B in hitl.rejected_sources(svc.ctx()), r)
    drafts = [x for x in c.get("/rejected").json()["items"] if x["item"] == new]
    check("기각 목록: 초안 기각 — via draft · 제목은 기술 · 최근 기각 먼저", drafts and drafts[0]["via"] == "draft" and drafts[0]["title"] == "model-x"
          and [x["rejected_at"] for x in c.get("/rejected").json()["items"]] == sorted([x["rejected_at"] for x in c.get("/rejected").json()["items"]], reverse=True), drafts)
    feed_src = "hf:acme/feedonly"
    wk2 = os.path.join(data, "lists", "2026-W46")
    os.makedirs(wk2)
    url = "https://example.com/huggingface/feedonly"
    json.dump([{"id": feed_src, "title": "acme/feedonly", "kind": "model_release", "summary": "", "url": url, "source_type": "repo"}],
              open(os.path.join(wk2, "feed.json"), "w", encoding="utf-8"), ensure_ascii=False)
    json.dump({url: {"id": feed_src, "reason": "자리 후보", "kept_by": [], "shown": True, "slots": [
        {"slot": "fv-judge", "name": "주장 판정", "repo": "finance-verifier", "role": "주장을 근거와 대조", "component": ["model"], "fit": 2,
         "reason": "후보", "model": "feedonly"}]}}, open(os.path.join(wk2, "gate.json"), "w", encoding="utf-8"), ensure_ascii=False)
    with open(os.path.join(wk2, "items.jsonl"), "w", encoding="utf-8") as f:
        f.write(json.dumps({"id": feed_src, "source": "huggingface", "channels": ["huggingface"], "title": "acme/feedonly", "url": url,
                            "text": "feedonly — 새 모델 카드.", "meta": {}, "created_at": "2026-11-10T00:00:00Z"}, ensure_ascii=False) + "\n")
    hitl.reject_sources(svc.ctx(), "2026-11-17-detect-feedonly", [feed_src], via="detect")
    found = svc._find_candidate(feed_src)
    check("소식 찾기: feed.json + gate.json의 자리 + items.jsonl 원문으로 줄 모양을 만든다 (자리 칸 · 모델 이름)",
          found and found["url"] == url and found["model"] == "feedonly" and found["slots"][0]["id"] == "fv-judge" and found["slots"][0]["repo"] == "finance-verifier"
          and found["item"]["url"] == url and "새 모델 카드" in found["item"]["text"], found)
    check("소식 찾기: check.json 줄이 있으면 그것(자리 · 원문 전부) · 어디에도 없으면 None", svc._find_candidate(C)["slots"][0]["id"] == "mm-summary"
          and svc._find_candidate("hf:nowhere/x") is None)
    r = c.post("/rejected/2026-11-17-detect-feedonly/redraft", json={"why": "feed에서 찾기"}).json()
    check("초안 기각 항목 다시 초안 → drafted (소식 = 그 소식 · 대상 repo)", r["outcome"] == "drafted"
          and hitl.read_item(svc.ctx(), r["new_item"])["sources"] == [feed_src] and feed_src not in hitl.rejected_sources(svc.ctx()), r)

    # 5. 원문을 못 찾으면 기각은 취소하고 이유를 알린다 — 다음에 다시 초안만 할 수 있다
    hitl.reject_sources(svc.ctx(), "2026-11-17-detect-lost", ["hf:lost/one"], via="detect")
    r = c.post("/rejected/2026-11-17-detect-lost/redraft", json={"why": "원문 없음"}).json()
    check("원문이 없으면 no_draft + 이유 · 기각은 취소됨", r["outcome"] == "no_draft" and "원문을 못 찾" in r["message"] and "hf:lost/one" not in hitl.rejected_sources(svc.ctx()), r)


def scenario_hyo116(tmp):
    """HYO-116 첫 조각 — 결정 상세의 「실험해 보기」: 레시피 고르기(진짜) · 접수 검사(레시피 없음 · 스텁 내보내기는 409) · 작업으로 돌기 ·
    스텁은 흉내(사본 · 설치 · 검사 0) · 지난 결과가 상세에 · ADR은 그대로 (R8) · 실사용이면 실행기에 export를 넘긴다."""
    print("\n— HYO-116: 실험해 보기 —")
    import hashlib
    import jobs as jobs_mod
    from pipeline import experiment as exp_mod
    data = os.path.join(tmp, "data116")
    devdata.seed(data)
    check("실험 예시: 서버가 뜰 때만 더한다 · 두 번째는 안 더한다", devdata.ensure_experiment(data) and not devdata.ensure_experiment(data))
    # 서버가 새로 만들 때(examples=True)는 예시를 씨앗 앞에 — 뒤에 더하면 씨앗 capture가 처음부터 전부 stale이었다 (HYO-248)
    fresh = os.path.join(tmp, "data116-fresh")
    devdata.seed(fresh, examples=True)
    states = [i["state"] for i in RadarService(fresh).inbox() if i["kind"] == "capture"]
    check("새 개발 데이터: 실험 예시가 있어도 씨앗 capture는 stale이 아니다", states and set(states) == {"awaiting_approval"}
          and not devdata.ensure_experiment(fresh), states)
    late = os.path.join(tmp, "data116-late")
    devdata.seed(late)
    devdata.ensure_experiment(late)
    check("  (대조) 씨앗 뒤에 더하면 stale — 위 검사가 그 차이를 본다", "stale" in {i["state"] for i in RadarService(late).inbox()})
    svc = RadarService(data)
    jobs = jobs_mod.Jobs(svc, start=False)
    c = TestClient(server.create_app(svc, jobs=jobs))
    ds = {d["id"]: d for d in c.get("/decisions").json()["items"]}
    ex = next((i for i, d in ds.items() if (d.get("use") or "").startswith("의존성 릴리스")), None)
    check("실험 예시: 의존성 릴리스 결정 하나 (다음 번호)", ex == "0006" and len(ds) == 6, sorted(ds))
    path = os.path.join(svc.adr_dir, ds[ex]["file"])
    before = hashlib.sha256(open(path, "rb").read()).hexdigest()
    d = c.get(f"/decisions/{ex}").json()
    pl = d["experiment"]
    check("상세: 레시피 = 의존성 올려 보기 · local · 무엇을 어디서", pl["recipe"] == "dependency" and pl["ready"] and pl["cost"] == "local"
          and "pydantic 2.12.0 → 2.12.3 (medical-mate · chat-api)" in (pl["detail"] or "") and d["experiments"] == [], pl)  # 옛 버전은 픽스처 manifest에서
    check("상세: 스텁에서는 내보내기를 못 켠다 (레시피는 내보내는 쪽)", pl["export_allowed"] is False and pl["exports"] is True, pl)
    p1 = c.get("/decisions/0001").json()["experiment"]
    check("상세: 맞는 레시피가 없으면 이유", p1["recipe"] is None and not p1["ready"] and p1["reason"] == exp_mod.NO_RECIPE, p1)
    r = c.post("/jobs/experiment", json={"adr": "0001"})
    check("접수: 레시피 없는 결정은 409 (작업이 되지 않는다)", r.status_code == 409 and "실험할 수 없다" in r.json()["detail"], r.text[:200])
    r = c.post("/jobs/experiment", json={"adr": ex, "export": True})
    check("접수: 스텁에서 내보내기는 409", r.status_code == 409 and "실사용 모드" in r.json()["detail"], r.text[:200])
    r = c.post("/jobs/experiment", json={"adr": "9999"})
    check("접수: 없는 번호는 404", r.status_code == 404, r.text[:200])
    r = c.post("/jobs/experiment", json={"adr": ex})
    job = r.json()["job"]
    check("접수: 202 · 종류 experiment · 미리보기에 결정 · 레시피", r.status_code == 202 and job["kind"] == "experiment" and job["state"] == "queued"
          and job["preview"] == f"ADR {ex} · 의존성 올려 보기", job)
    check("작업 줄: 실험은 따로 — capture 줄에 들어가지 않는다 (HYO-248)", jobs.q.empty() and jobs.queue_of("experiment").qsize() == 1)
    jid, payload = jobs.queue_of("experiment").get()
    jobs.run_one(jid, payload)
    j = c.get(f"/jobs/{jid}").json()
    res = j["result"] or {}
    check("작업: 끝 · 결과 = 스텁 흉내(통과) · 요약 한 줄", j["state"] == "done" and res.get("stub") is True and res.get("verdict") == "pass"
          and j["message"].startswith("의존성 올려 보기: [스텁]"), j)
    d2 = c.get(f"/decisions/{ex}").json()
    check("상세: 지난 실험이 최근 것 먼저", [x["verdict"] for x in d2["experiments"]] == ["pass"] and d2["experiments"][0]["stub"], d2["experiments"])
    check("ADR 파일은 그대로 (R8 — 실험은 근거일 뿐)", hashlib.sha256(open(path, "rb").read()).hexdigest() == before)
    check("행동 로그: experiment_done", any(e["event"] == "experiment_done" and e["item"] == ex and e["detail"]["verdict"] == "pass" for e in events(svc)))
    # 실사용이면 실행기(pipeline.experiment.run)를 부르고 export를 넘긴다 — 사본 · 설치 · 내보내기는 test_experiment · test_tryout이 본다
    calls = []
    orig_run, orig_mode = exp_mod.run, svc.mode

    def fake_run(adr_path, out, export=False, confirm=False, root=None):
        calls.append({"adr": os.path.basename(adr_path)[:4], "export": export, "out": out, "root": root})
        return {"adr": ex, "recipe": "dependency", "label": "의존성 올려 보기", "at": "t", "seconds": 1.0, "verdict": "fail",
                "verdict_text": "깨짐", "ok": False, "summary": "의존성 올려 보기: 깨짐", "report_md": "# r", "export": {"branch": None, "pr_url": None,
                "skipped_reason": "내보내지 않음: fail"}, "stub": False}
    exp_mod.run, svc.mode = fake_run, "real"
    try:
        check("실사용: 내보내기를 켤 수 있다", c.get(f"/decisions/{ex}").json()["experiment"]["export_allowed"] is True)
        # 내보내지 않는 레시피(임베딩 정답지 비교, HYO-240)는 실사용이어도 내보내기를 못 켜고, 켜서 보내면 409
        orig_plan = exp_mod.plan
        exp_mod.plan = lambda path, root=None: {**orig_plan(path, root), "recipe": "embedding", "label": "임베딩 정답지 비교", "exports": False,
                                                "export_rule": "내보내지 않는다 — 결과는 근거, 채택은 사람"}
        try:
            ep = c.get(f"/decisions/{ex}").json()["experiment"]
            r409 = c.post("/jobs/experiment", json={"adr": ex, "export": True})
        finally:
            exp_mod.plan = orig_plan
        check("내보내지 않는 레시피: 실사용이어도 체크 상자를 못 켠다", ep["exports"] is False and ep["export_allowed"] is False, ep)
        check("내보내지 않는 레시피: export를 보내면 409 (작업이 되지 않는다)", r409.status_code == 409 and "내보내지 않는다" in r409.json()["detail"]
              and jobs.queue_of("experiment").empty(), r409.text[:200])
        r = c.post("/jobs/experiment", json={"adr": ex, "export": True})
        jid, payload = jobs.queue_of("experiment").get()
        jobs.run_one(jid, payload)
        j = c.get(f"/jobs/{jid}").json()
    finally:
        exp_mod.run, svc.mode = orig_run, orig_mode
    check("실사용: 실행기에 export · 결과 폴더(<data>/experiments/) · ADR repo 루트를 넘긴다", len(calls) == 1 and calls[0]["export"] is True
          and calls[0]["out"].startswith(os.path.join(data, "experiments", ex + "-")) and calls[0]["root"] == os.path.dirname(os.path.dirname(svc.adr_dir)), calls)
    check("실사용: 깨짐도 작업은 끝(done) — 판정은 결과에", j["state"] == "done" and j["result"]["verdict"] == "fail" and not j["result"]["ok"]
          and j["result"]["export"]["skipped_reason"] == "내보내지 않음: fail", j)
    check("상세: 지난 실험 둘, 최근 것 먼저", [x["verdict"] for x in c.get(f"/decisions/{ex}").json()["experiments"]] == ["fail", "pass"])
    # 일꾼이 돌 때: 실험이 도는 동안 capture가 기다리지 않는다 (HYO-248 — 11/21 실사용에서 capture가 실험 2분 뒤에 줄 섰다)
    import threading
    import time
    gate, entered = threading.Event(), threading.Event()
    orig_run_exp = svc.run_experiment

    def slow_experiment(adr_id, export=False):
        entered.set()
        gate.wait(10)
        return orig_run_exp(adr_id, export=export)
    svc.run_experiment = slow_experiment
    live = jobs_mod.Jobs(svc, start=True)
    try:
        xj = live.submit("experiment", {"adr": ex})
        entered.wait(5)
        cj = live.submit("capture", {"conversation": "이 조사 결정 기록으로 남겨줘 — pydantic 2.12 검토"})
        deadline = time.time() + 20
        while live.get(cj["id"])["state"] in ("queued", "running") and time.time() < deadline:
            time.sleep(0.05)
        cap_state, exp_state = live.get(cj["id"])["state"], live.get(xj["id"])["state"]
    finally:
        gate.set()
        live.join()
        svc.run_experiment = orig_run_exp
    check("작업 줄: 실험이 도는 동안 capture가 먼저 끝난다", cap_state in ("done", "error") and exp_state == "running", (cap_state, exp_state))


def scenario_hyo245(tmp):
    """HYO-245 — 자리 질의 「확인 필요」 Inbox: 주당 한 항목 · 자리마다 목록 · 줄마다 초안 만들기(스텁 detect 한 건 → detect 항목) · 기각(거부 기억 —
    다음 detect가 뺀다) · 나머지 전부 기각 · 백엔드를 다시 띄워도 상태 그대로 · 다른 데서 거부한 소식은 안 보임 · 개발 예시 모양 = 파이프라인 모양."""
    print("\n— HYO-245: 자리 질의 확인 필요 —")
    import jobs as jobs_mod
    from pipeline import detect_feed
    from radar import detect_ops
    week, iid = "2026-W47", "check-2026-W47"
    data = os.path.join(tmp, "data245")
    devdata.seed(data)
    svc = RadarService(data)
    c = TestClient(server.create_app(svc, jobs=jobs_mod.Jobs(svc, start=False)))
    base_ids = {i["id"] for i in c.get("/inbox").json()["items"]}
    check("확인 필요: check.json이 없으면 항목 없음", not any(i["kind"] == "check" for i in c.get("/inbox").json()["items"]))
    chk = _check_json_245(os.path.join(tmp, "pipe245"), week)
    os.makedirs(os.path.join(data, "lists", week))
    json.dump(chk, open(os.path.join(data, "lists", week, "check.json"), "w", encoding="utf-8"), ensure_ascii=False)
    hitl.reject_sources(svc.ctx(), "pre-rejected-old-one", ["hf:acme/old-one"], via="detect")  # 다른 데서 이미 거부한 소식 (HYO-142 기억)
    ids = [r[0] for r in CHECK_ROWS_245]
    A, B, C, OLD, E = ids

    row = next((i for i in c.get("/inbox").json()["items"] if i["id"] == iid), None)
    check("확인 필요: 주당 한 항목 · 제목에 열린 줄 수 · 답은 나머지 전부 기각 (이미 거부한 소식은 안 셈)",
          row and row["kind"] == "check" and row["state"] == "check" and row["title"] == "자리 질의 확인 필요 — 2026.11.17 ~ 2026.11.24 · 4건"
          and row["actions"] == ["reject_rest"] and row["since"] == chk["made_at"], row)
    from service import week_range
    check("주 표기: YYYY.mm.dd — 화요일 ~ 다음 화요일 · 연말 · 이상한 형식은 그대로",
          week_range("2026-W48") == "2026.11.24 ~ 2026.12.01" and week_range("2026-W41") == "2026.10.06 ~ 2026.10.13"
          and week_range("2026-W53") == "2026.12.29 ~ 2027.01.05" and week_range("2027-W01") == "2027.01.05 ~ 2027.01.12"
          and week_range("weird") == "weird" and week_range("2026-W60") == "2026-W60" and week_range(None) is None)
    det = c.get(f"/inbox/{iid}").json()
    groups = {g["slot"]: g for g in det["check"]["groups"]}
    check("상세: 자리마다 묶음 (이름 · repo) · 줄은 처음 자리 아래 한 번 · 다른 자리 이름",
          list(groups) == ["fv-judge", "mm-summary", "x-slot"] and groups["fv-judge"]["name"] == "주장 판정" and groups["fv-judge"]["repo"] == "finance-verifier"
          and [r["id"] for r in groups["fv-judge"]["rows"]] == [A, B] and [r["id"] for r in groups["mm-summary"]["rows"]] == [C]
          and groups["fv-judge"]["rows"][0]["other_slots"] == ["상담 요약"] and det["markdown"] == "" and det["check"]["open"] == 4, det["check"])
    rows = {r["id"]: r for g in det["check"]["groups"] for r in g["rows"]}
    check("상세: 줄마다 모델 · 이유 · url · 열림 · [초안 만들기, 기각] · 이미 거부한 소식은 빠짐",
          OLD not in rows and rows[A]["model"] == "judge-ko" and rows[A]["reason"].startswith("judge-ko:") and rows[A]["url"].startswith("https://")
          and all(r["state"] == "open" and r["actions"] == ["draft", "reject"] for r in rows.values()), rows)
    check("확인 필요: 승인 · 확인함은 409 (줄마다 답한다)", c.post(f"/inbox/{iid}/approve", json={}).status_code == 409
          and c.post(f"/inbox/{iid}/ack").status_code == 409, c.post(f"/inbox/{iid}/ack").text)
    check("확인 필요: 없는 줄 404 · 없는 주 404", c.post(f"/inbox/{iid}/check/reject", json={"row": "nope"}).status_code == 404
          and c.post("/inbox/check-2026-W01/check/reject", json={"row": A}).status_code == 404)

    # 기각 — 거부 기억(detect 거부와 같은 저장소)에 소식과 같은 모델로 접힌 글까지
    r = c.post(f"/inbox/{iid}/check/reject", json={"row": B}).json()
    rj = hitl.rejected_sources(svc.ctx())
    rec = hitl.read_item(svc.ctx(), rj.get(B)) if rj.get(B) else {}
    check("기각 → rejected · 줄은 rejected로 남고 열린 줄 3", r["outcome"] == "rejected" and r["check"]["open"] == 3
          and {x["id"]: x["state"] for g in r["check"]["groups"] for x in g["rows"]}[B] == "rejected", r)
    check("기각: 거부 기억에 소식 + 접힌 글(also) · 닫힌 detect 기록(초안 없음 · via check)", B in rj and "hn:mx" in rj and rec.get("kind") == "detect"
          and rec["export"] == {"state": "closed", "reason": "reject", "via": "check"} and rec.get("write_intent") is None
          and rec["rejected"]["week"] == week, rec)
    check("기각: 제목의 건수가 준다", next(i for i in c.get("/inbox").json()["items"] if i["id"] == iid)["title"].endswith("· 3건"))
    check("기각: 같은 줄 다시 → 409", c.post(f"/inbox/{iid}/check/reject", json={"row": B}).status_code == 409)
    check("기각: 행동 로그 check_reject", any(e["event"] == "check_reject" and e["item"] == iid and e["detail"]["row"] == B for e in events(svc)))
    later = os.path.join(tmp, "later245")
    detect_feed.check_input(next(x for x in chk["items"] if x["id"] == B), later)  # 다음 주 관문 · 자리 질의로 같은 소식이 다시 왔다
    ctx = svc.ctx()
    ctx.env.update(RADAR_SNAPSHOT_DIR=later, RADAR_DETECT_RESURFACE="0")
    keep, out = detect_ops.drop_rejected(ctx, detect_ops.snapshot_feed(ctx))
    check("기각한 소식은 다음 detect가 뺀다 (HYO-142 drop_rejected)", keep == [] and len(out) == 1 and "이전에 거부한 소식" in out[0]["reason"], (keep, out))

    # 초안 만들기 — 스텁 detect 한 건 → 보통 detect 항목. 실행 기록(runs)은 안 남긴다 (정기 detect 판단을 흔들지 않게)
    n_runs = len(svc.runs(limit=500))
    r = c.post(f"/inbox/{iid}/check/draft", json={"row": A}).json()
    new = r.get("new_item")
    drow = next((i for i in c.get("/inbox").json()["items"] if i["id"] == new), None)
    check("초안 만들기 → drafted · 새 detect 항목 (기술 = 자리 질의 모델 이름 · 대상 repo)", r["outcome"] == "drafted" and drow and drow["kind"] == "detect"
          and drow["technology"] == "judge-ko" and drow["affected"][0]["repo"] == "finance-verifier" and r["adr"], (r, drow))
    check("초안 만들기: 줄 drafted + 만든 항목 · 열린 줄 2 · 사용량(스텁 추정)", {x["id"]: (x["state"], x["new_item"]) for g in r["check"]["groups"] for x in g["rows"]}[A]
          == ("drafted", new) and r["check"]["open"] == 2 and r["usage"] and r["usage"]["estimated"], r)
    check("초안 만들기: detect 항목의 소식 = 그 줄 (거부하면 기억된다)", hitl.read_item(svc.ctx(), new)["sources"] == [A] if new else False)
    check("초안 만들기: 실행 기록 안 남김 · 행동 로그 check_draft + item_created(via check)", len(svc.runs(limit=500)) == n_runs
          and any(e["event"] == "check_draft" and e["detail"]["outcome"] == "drafted" for e in events(svc))
          and any(e["event"] == "item_created" and e["item"] == new and e["detail"].get("via") == "check" for e in events(svc)))
    check("초안 만들기: 임시 입력 폴더는 지운다", not glob.glob(os.path.join(svc.tmp, "check-draft-*")))
    r = c.post(f"/inbox/{iid}/check/draft", json={"row": E}).json()
    rows = {x["id"]: x for g in r["check"]["groups"] for x in g["rows"]}
    check("초안 만들기: 초안 없이 끝나면 no_draft · 이유 · 줄은 열린 채", r["outcome"] == "no_draft" and "R10" in r["message"] and rows[E]["state"] == "open"
          and "R10" in (rows[E]["message"] or "") and r["check"]["open"] == 2, r)

    # 다시 띄워도 상태 그대로
    svc2 = RadarService(data)
    c2 = TestClient(server.create_app(svc2, jobs=jobs_mod.Jobs(svc2, start=False)))
    rows = {x["id"]: x["state"] for g in c2.get(f"/inbox/{iid}").json()["check"]["groups"] for x in g["rows"]}
    check("재시작: 줄 상태 유지", rows == {A: "drafted", B: "rejected", C: "open", E: "open"}, rows)

    # 나머지 전부 기각 — 기록 하나로, 항목이 Inbox에서 빠진다
    r = c2.post(f"/inbox/{iid}/check/reject-rest").json()
    rj = hitl.rejected_sources(svc2.ctx())
    check("나머지 전부 기각 → 열린 줄 전부 기억 · 기록 하나 · 항목 빠짐", r["outcome"] == "rejected" and r["check"] is None and "2건" in r["message"]
          and C in rj and E in rj and rj[C] == rj[E] and A not in rj and iid not in {i["id"] for i in c2.get("/inbox").json()["items"]}, (r, rj))
    check("나머지 전부 기각: 상세 404 · 다시 → 404", c2.get(f"/inbox/{iid}").status_code == 404 and c2.post(f"/inbox/{iid}/check/reject-rest").status_code == 404)
    check("나머지 전부 기각: 행동 로그 reject_rest", any(e["event"] == "reject_rest" and e["item"] == iid for e in events(svc2)))
    check("남은 Inbox = 처음 것 + 만든 detect 항목", {i["id"] for i in c2.get("/inbox").json()["items"]} == base_ids | {new})

    # 개발 예시 — 처음 한 번만 · 파이프라인 모양과 같다 · 화면 계약으로 열린다
    dev = os.path.join(tmp, "data245dev")
    os.makedirs(dev)
    check("ensure_check: 처음엔 만든다 · 다음엔 안 만든다", devdata.ensure_check(dev) is True and devdata.ensure_check(dev) is False)
    ex = json.load(open(devdata.CHECK_FIXTURE, encoding="utf-8"))
    pipe_row = set(chk["items"][0]) - {"also"}
    check("예시 줄 칸 = 파이프라인 줄 칸 · 소식 칸은 파이프라인이 담는 칸 안",
          all(set(x) - {"also"} == pipe_row for x in ex["items"]) and set(ex) >= {"week", "made_at", "items"}
          and all(set(x["item"]) <= set(detect_feed.CHECK_ITEM_FIELDS) | {"primary"} for x in ex["items"])
          and all(set(s) == {"id", "name", "repo", "role"} for x in ex["items"] for s in x["slots"]), (pipe_row, [set(x) for x in ex["items"]]))
    dsvc = RadarService(dev)
    dc = TestClient(server.create_app(dsvc, jobs=jobs_mod.Jobs(dsvc, start=False)))
    dev_row = next((i for i in dc.get("/inbox").json()["items"] if i["kind"] == "check"), None)
    check("예시: Inbox에 뜨고 상세가 열린다 (전부 [예시])", dev_row and dc.get(f"/inbox/{dev_row['id']}").status_code == 200
          and all(x["title"].startswith("[예시]") for g in dc.get(f"/inbox/{dev_row['id']}").json()["check"]["groups"] for x in g["rows"]), dev_row)


def scenario_hyo245_real(tmp):
    """HYO-245 실사용 — 「확인 필요」는 radar-snapshots/detect/<주>/check.json(pull)에서 · 기각 기록은 커밋 1개로 main에 (A .radar/items만) ·
    초안 만들기는 작업 사본에만(원격 무변경, 승인 전 push 0) · 임시 git repo + 로컬 bare remote, 모델 자리엔 대역."""
    print("\n— HYO-245: 확인 필요 (실사용) —")
    from radar import script as stub_scripts
    from radar.stub_model import StubChat
    with _Env(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", RADAR_REVIEW="app"):
        root = os.path.join(tmp, "real245")
        os.makedirs(root)
        adr_remote, adr, base, snaps = _real_repos(root)
        win = os.path.join(root, "snap-windows")
        chk = _check_json_245(os.path.join(root, "pipe"), "2026-W44")
        json.dump(chk, open(os.path.join(win, "detect", "2026-W44", "check.json"), "w", encoding="utf-8"), ensure_ascii=False)
        _git(win, "add", "-A")
        _git(win, "commit", "-q", "-m", "check 2026-W44")
        _git(win, "push", "-q", os.path.join(root, "snap.git"), "main")
        _git(snaps, "pull", "-q", "--ff-only")
        svc = RadarService(os.path.join(root, "app-data"), app_mode="real", real_adr=adr, snapshot_repo=snaps, engine="api",
                           chat_factory=lambda flow: StubChat(script=stub_scripts.detect_script(), flow=flow))
        c = TestClient(server.create_app(svc))
        iid = "check-2026-W44"
        row = next((i for i in c.get("/inbox").json()["items"] if i["id"] == iid), None)
        check("실사용 확인 필요: radar-snapshots/detect/<주>/check.json → Inbox 항목", row and row["kind"] == "check", c.get("/inbox").json())
        A, B = CHECK_ROWS_245[0][0], CHECK_ROWS_245[1][0]
        r = c.post(f"/inbox/{iid}/check/reject", json={"row": B}).json()
        files = _git(adr_remote, "diff-tree", "--no-commit-id", "--name-status", "-r", "main")
        check("실사용 기각 → main에 커밋 1개 (A .radar/items 하나 — ADR 파일 없음)", r["outcome"] == "rejected" and "막혔어요" not in r["message"]
              and _git(adr_remote, "rev-list", "--count", f"{base}..main") == "1" and files.startswith("A\t.radar/items/") and len(files.splitlines()) == 1, (r, files))
        pushed = _git(adr_remote, "show", f"main:{files.split(chr(9))[1].strip()}")
        check("실사용 기각 기록에 소식 · via check가 함께 push된다 (다른 기기도 안다)", B in pushed and "hn:mx" in pushed and "via: check" in pushed, pushed[:400])
        head = _git(adr_remote, "rev-parse", "main")
        # 초안 만들기 — 대역 모델이 그 줄을 후보로 쓰게 (스텁 판단표 덧붙이기를 빌린다). 초안은 작업 사본에만
        rec = next(x for x in chk["items"] if x["id"] == A)
        svc.chat_factory = lambda flow: StubChat(script=svc._check_stub_script(rec, svc.ctx()), flow=flow)
        r = c.post(f"/inbox/{iid}/check/draft", json={"row": A}).json()
        untracked = _git(adr, "status", "--porcelain")
        check("실사용 초안 만들기 → detect 항목 · 원격 그대로 (승인 전 push 0) · 초안은 미추적으로", r["outcome"] == "drafted"
              and _git(adr_remote, "rev-parse", "main") == head and "docs/adr/" in untracked
              and any(i["id"] == r["new_item"] and i["kind"] == "detect" for i in c.get("/inbox").json()["items"]), (r, untracked))
        r = c.post(f"/inbox/{iid}/check/reject-rest").json()
        files = _git(adr_remote, "diff-tree", "--no-commit-id", "--name-status", "-r", "main")
        check("실사용 나머지 전부 기각 → 커밋 1개 더 (기록 하나)", r["outcome"] == "rejected" and _git(adr_remote, "rev-parse", "main~1") == head
              and files.startswith("A\t.radar/items/") and len(files.splitlines()) == 1 and iid not in {i["id"] for i in c.get("/inbox").json()["items"]}, (r, files))


class _FakeGh:
    """gh 대역 — PR을 bare remote의 브랜치로 흉내 낸다. merge = 「사람」 clone에서 브랜치를 main에 merge·push (edit이면 고친 뒤)."""

    def __init__(self, remote, human):
        self.remote, self.human, self.prs = remote, human, {}

    def create(self, branch, base, title, body):
        n = len(self.prs) + 1
        self.prs[n] = {"state": "OPEN", "branch": branch, "title": title, "body": body}
        return {"number": n, "url": f"https://github.invalid/pr/{n}", "branch": branch}

    def view(self, number):
        p = self.prs[number]
        return {"state": p["state"], "mergedAt": p.get("mergedAt"), "closedAt": p.get("closedAt"), "mergeCommit": p.get("mergeCommit"), "url": ""}

    def merge(self, number, edit=None, rename=None):
        p = self.prs[number]
        _git(self.human, "fetch", "-q", "origin")
        _git(self.human, "checkout", "-q", "main")
        _git(self.human, "merge", "-q", "--ff-only", "origin/main")
        _git(self.human, "merge", "-q", "--no-ff", "-m", f"Merge PR #{number}", f"origin/{p['branch']}")
        if edit:
            path, extra = edit
            open(os.path.join(self.human, path), "a", encoding="utf-8").write(extra)
            _git(self.human, "commit", "-q", "-am", "PR에서 고침")
        if rename:
            _git(self.human, "mv", *rename)
            _git(self.human, "commit", "-q", "-m", "PR에서 이름 바꿈")
        _git(self.human, "push", "-q", "origin", "main")
        p.update(state="MERGED", mergedAt="2026-11-02T03:10:00Z", mergeCommit={"oid": _git(self.human, "rev-parse", "HEAD")})

    def close(self, number, comment):
        self.prs[number].update(state="CLOSED", closedAt="2026-11-02T03:20:00Z")


def scenario_hyo158(tmp):
    """HYO-158 검토 PR — detect 초안을 브랜치 + PR로(작업 사본·main 무변경), merge = 채택(PR에서 고친 것도) · close = 기각 · 앱 버튼 = PR merge·close."""
    print("\n— HYO-158: 검토 PR (merge = 채택 · close = 기각) —")
    from radar import script as stub_scripts
    from radar.stub_model import StubChat
    with _Env(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", RADAR_REVIEW=None):
        root = os.path.join(tmp, "hyo158")
        os.makedirs(root)
        adr_remote, adr, base, snaps = _real_repos(root)
        human = os.path.join(root, "human")
        _clone(adr_remote, human)

        def fake(flow):
            if flow == "detect":
                return StubChat(script=stub_scripts.detect_script(), flow=flow)
            return StubChat(script=stub_scripts.revisit_script(stub_scripts.SCRIPT["cases"]["JHS-001"]), flow=flow)

        svc = RadarService(os.path.join(root, "data"), app_mode="real", real_adr=adr, snapshot_repo=snaps, engine="api", chat_factory=fake)
        gh = svc._gh_client = _FakeGh(adr_remote, human)
        c = TestClient(server.create_app(svc))
        check("검토 PR: 실사용 기본 켜짐", svc.review_pr and c.get("/health").json()["real"]["review"] == "pr")
        # 화제 (#399): 실사용은 수집 PC가 push한 radar-snapshots/topics/를 읽는다 — <data>/topics는 아무도 안 썼다
        os.makedirs(os.path.join(snaps, "topics"), exist_ok=True)
        import pipeline.topics as _pt
        res = _pt.build_topics(_pt.read_items(devdata.TOPICS_FIXTURE), week="2026-W48", k=_pt.K_DEFAULT)
        with open(os.path.join(snaps, "topics", "2026-W48.json"), "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False)
        check("화제: 실사용 폴더 = <snapshot_repo>/topics", svc.topics_dir == os.path.join(snaps, "topics")
              and c.get("/topics").json()["weeks"] == ["2026-W48"], svc.topics_dir)
        r = c.post("/runs/detect", json={}).json()
        prs = [x for x in r["summary"] if "→ PR #" in x]
        check("검토 PR: detect 초안마다 PR 1개 · 요약 줄", r["ok"] and len(prs) == len(r["drafts"]) >= 3, r["summary"])
        branches = _git(adr_remote, "branch", "--format=%(refname:short)").split()
        check("검토 PR: 브랜치는 radar/<항목> · main은 그대로", _git(adr_remote, "rev-parse", "main") == base
              and sorted(b for b in branches if b != "main") == sorted(p["branch"] for p in gh.prs.values()), branches)
        b1 = gh.prs[1]["branch"]
        files = _git(adr_remote, "diff-tree", "--no-commit-id", "--name-status", "-r", b1)
        check("검토 PR: 브랜치 커밋 = main 위에 새 ADR 하나(A)", _git(adr_remote, "rev-parse", f"{b1}~1") == base
              and len(files.splitlines()) == 1 and files.startswith("A\tdocs/adr/"), files)
        check("검토 PR: 작업 사본 HEAD·스테이징 무변경", _git(adr, "rev-parse", "HEAD") == base and not _git(adr, "diff", "--cached", "--name-only"))
        rows = {i["id"]: i for i in c.get("/inbox").json()["items"] if i["kind"] == "detect"}
        check("검토 PR: Inbox — 승인·거부만 · PR 안내", all(i["actions"] == ["approve", "reject"] and "PR #" in (i["message"] or "") for i in rows.values()), rows)
        check("검토 PR: 다시 돌려도 PR을 또 안 만든다", svc.sync_prs() == [] and len(gh.prs) == len(prs))
        ids = {hitl.read_item(svc.ctx(), i)["export"]["pr"]["number"]: i for i in rows}

        # PR #1 — GitHub에서 고친 뒤 merge → 다음 확인에 수정 채택(edit)
        p1 = hitl.read_item(svc.ctx(), ids[1])["write_intent"]["path"]
        gh.merge(1, edit=(p1, "\n고친 줄\n"))
        out = svc.sync_prs()
        it = hitl.read_item(svc.ctx(), ids[1])
        ev = [e for e in events(svc) if e["item"] == ids[1] and e["event"] in ("approve", "edit", "reject")]
        check("검토 PR에서 고쳐 merge → 항목 DONE · 행동 로그 edit(via pr, 시각 = mergedAt) · 해시는 main의 것", it["lifecycle"] == "DONE"
              and it["export"]["via"] == "pr" and it["export"]["edited"] and len(ev) == 1 and ev[0]["event"] == "edit" and ev[0]["detail"]["pr"] == 1
              and dt.datetime.fromisoformat(ev[0]["at"]) == dt.datetime(2026, 11, 2, 3, 10, tzinfo=dt.timezone.utc)
              and it["write_intent"]["content_hash"] == hitl._file_hash(os.path.join(adr, p1)), (out, it["export"], ev))
        check("검토 PR merge → 작업 사본이 main을 따라잡음 · 항목 기록 커밋 push", _git(adr, "status", "--porcelain", "--", p1) == ""
              and ".radar/items/" in _git(adr_remote, "diff-tree", "--no-commit-id", "--name-only", "-r", "main"), _git(adr, "status", "--porcelain"))

        # PR #2 — 앱에서 고치기는 거부, 앱 승인 버튼 = PR merge
        try:
            svc.answer(ids[2], "edit", draft={})
            check("PR 항목은 앱에서 고치기 거부(409) — PR 브랜치에서", False)
        except ServiceError as e:
            check("PR 항목은 앱에서 고치기 거부(409) — PR 브랜치에서", e.status == 409 and "PR #2" in e.message, e.message)
        ap = c.post(f"/inbox/{ids[2]}/approve", json={}).json()
        it = hitl.read_item(svc.ctx(), ids[2])
        check("앱 승인 → PR merge → 채택(approve, 고침 없음)", gh.prs[2]["state"] == "MERGED" and ap["outcome"] == "written" and not it["export"]["edited"]
              and any(e["event"] == "approve" and e["item"] == ids[2] for e in events(svc)), ap)

        # PR #3 — 앱 거부 버튼 = PR close
        rj = c.post(f"/inbox/{ids[3]}/reject", json={}).json()
        it = hitl.read_item(svc.ctx(), ids[3])
        check("앱 거부 → PR close · 초안 지움 · 항목 CLOSED(reject)", gh.prs[3]["state"] == "CLOSED" and rj["outcome"] == "rejected"
              and it["export"] == {"state": "closed", "reason": "reject"} and not os.path.exists(os.path.join(adr, it["write_intent"]["path"]))
              and any(e["event"] == "reject" and e["item"] == ids[3] and e["detail"]["via"] == "pr" for e in events(svc)), (rj, it["export"]))
        check("거부한 PR 소식은 다음 detect에 안 올라온다 (HYO-142)", ids[3] in hitl.rejected_sources(svc.ctx()).values())
        check("main에는 채택한 ADR 둘만 · 작업 사본 깨끗", len([f for f in _git(adr_remote, "ls-tree", "--name-only", "main", "docs/adr/").split() if f.endswith(".md")])
              == len([f for f in _git(adr_remote, "ls-tree", "--name-only", base, "docs/adr/").split() if f.endswith(".md")]) + 2
              and not [l for l in _git(adr, "status", "--porcelain").splitlines() if "docs/adr/" in l], _git(adr, "status", "--porcelain"))
        check("검토 PR: 끝나면 Inbox detect 0", not [i for i in c.get("/inbox").json()["items"] if i["kind"] == "detect"])
    with _Env(RADAR_REVIEW="app"):
        off = RadarService(os.path.join(root, "data-off"), app_mode="real", real_adr=adr, snapshot_repo=snaps, engine="api", chat_factory=fake)
        check("RADAR_REVIEW=app → 검토 PR 꺼짐", not off.review_pr and off.sync_prs() == [])


def scenario_hyo158_blocked(tmp):
    """HYO-158 — PR 반영이 막혀도 PR 연결이 남고(Inbox가 죽지 않는다), 막힌 항목은 5분 확인이 다시 건드리지 않는다."""
    print("\n— HYO-158: 막힌 검토 PR (이름 바뀜 · 로컬 초안 고침) —")
    from radar import script as stub_scripts
    from radar.stub_model import StubChat
    with _Env(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", RADAR_REVIEW=None):
        root = os.path.join(tmp, "hyo158b")
        os.makedirs(root)
        adr_remote, adr, base, snaps = _real_repos(root)
        human = os.path.join(root, "human")
        _clone(adr_remote, human)
        svc = RadarService(os.path.join(root, "data"), app_mode="real", real_adr=adr, snapshot_repo=snaps, engine="api",
                           chat_factory=lambda flow: StubChat(script=stub_scripts.detect_script(), flow=flow))
        gh = svc._gh_client = _FakeGh(adr_remote, human)
        c = TestClient(server.create_app(svc))
        c.post("/runs/detect", json={})
        ids = {hitl.read_item(svc.ctx(), q["item"])["export"]["pr"]["number"]: q["item"] for q in hitl.review_queue(svc.ctx())}

        # PR #1 — PR에서 파일 이름을 바꿔 merge → merged_path_missing
        p1 = hitl.read_item(svc.ctx(), ids[1])["write_intent"]["path"]
        gh.merge(1, rename=(p1, p1.replace(".md", "-renamed.md")))
        svc.sync_prs()
        # PR #2 — 앱 작업 사본의 초안을 고친 채 merge → hash_differs
        p2 = hitl.read_item(svc.ctx(), ids[2])["write_intent"]["path"]
        open(os.path.join(adr, p2), "a", encoding="utf-8").write("\n로컬에서 고침\n")
        gh.merge(2)
        svc.sync_prs()
        it1, it2 = hitl.read_item(svc.ctx(), ids[1]), hitl.read_item(svc.ctx(), ids[2])
        check("막힘(이름 바뀜·로컬 고침) → blocked · PR 연결(번호·url) 남음",
              it1["export"]["state"] == "blocked" and it1["attention"]["reason"] == "merged_path_missing" and it1["export"]["pr"]["number"] == 1
              and it2["export"]["state"] == "blocked" and it2["attention"]["reason"] == "hash_differs" and it2["export"]["pr"]["number"] == 2,
              (it1["export"], it2["export"]))
        r = c.get("/inbox")
        rows = {i["id"]: i for i in r.json()["items"]} if r.status_code == 200 else {}
        check("막힌 PR 항목이 있어도 Inbox 200 · 어느 PR이 막혔는지 보인다", r.status_code == 200
              and all("PR #" in (rows[ids[n]].get("message") or "") and "막혔" in rows[ids[n]]["message"] for n in (1, 2)), r.text[:300])
        n_hist = {n: len(hitl.read_item(svc.ctx(), ids[n])["history"]) for n in (1, 2)}
        out = svc.sync_prs()
        check("막힌 항목은 5분 확인이 다시 안 건드린다 (기록 안 쌓임 · 오류 없음)",
              all(len(hitl.read_item(svc.ctx(), ids[n])["history"]) == n_hist[n] for n in (1, 2)) and not any(str(ids[1]) in x or str(ids[2]) in x for x in out), out)
        check("PR #3은 그대로 열려 있고 Inbox에서 PR로 답한다", gh.prs[3]["state"] == "OPEN" and rows[ids[3]]["actions"] == ["approve", "reject"])

        # HYO-225 — gh가 PR을 못 읽으면(pr_view_failed) 이유까지 한 번만 알리고, 풀리면 한 줄 (11/16~19: 5분마다 15줄, 이유 없음)
        from radar.export import ExportRefused
        real_view = gh.view

        def broken(number):
            if number == 3:
                raise ExportRefused("gh pr view exit 1: HTTP 401: Bad credentials")
            return real_view(number)

        gh.view = broken
        first, second = svc.sync_prs(), svc.sync_prs()
        check("HYO-225: PR을 못 읽으면 이유(gh 오류)까지 한 줄 · 같은 막힘은 다음 확인에 다시 안 찍는다",
              first == [f"{ids[3]}: PR 반영 막힘 (pr_view_failed) — gh pr view exit 1: HTTP 401: Bad credentials"] and second == [], (first, second))
        gh.view = real_view
        third, fourth = svc.sync_prs(), svc.sync_prs()
        check("HYO-225: 풀리면 「다시 됨」 한 줄 · 그 뒤로는 조용하다 (아직 열린 PR)",
              third == [f"{ids[3]}: PR 반영 다시 됨 (PR #3 아직 열림)"] and fourth == [] and gh.prs[3]["state"] == "OPEN", (third, fourth))


def scenario_hyo271(tmp):
    """HYO-271: 이력 없는 새 데이터 폴더의 첫 실사용 시작은 정기 실행 · API 그림자가 꺼짐 — 선택은 파일에 남고, 환경 변수가 이기고, 이력 있는 폴더는 예전 기본."""
    print("\n— HYO-271: 첫 실사용 시작 안전 기본값 —")
    with _Env(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", RADAR_SHADOW=None, RADAR_SKILL_SHADOW=None, RADAR_SCHEDULE=None,
              RADAR_CLAUDE_BIN=_fake_claude(os.path.join(tmp, "c271-cli"))):
        root = os.path.join(tmp, "real271")
        os.makedirs(root)
        adr_remote, adr, base, snaps = _real_repos(root)
        kw = dict(app_mode="real", real_adr=adr, snapshot_repo=snaps, engine="claude-cli")
        state = lambda d: os.path.join(d, "real-defaults.json")

        fresh = os.path.join(root, "fresh")
        a = RadarService(fresh, **kw)
        check("첫 시작: API 그림자 · 스킬 그림자 · 정기 실행이 꺼짐", a.shadow is False and a.skill_shadow is False and a.schedule_default_on() is False)
        check("첫 시작: 선택을 파일에 남긴다", os.path.exists(state(fresh)) and json.load(open(state(fresh), encoding="utf-8"))["schedule"] is False)
        check("첫 시작: health에 그림자 꺼짐이 보인다", TestClient(server.create_app(a)).get("/health").json()["real"]["shadow"] is False)
        n = a.real_defaults_notice() or ""
        check("첫 시작: 켜는 방법을 알리는 한 줄", "RADAR_SCHEDULE=on" in n and "RADAR_SHADOW=on" in n and "RADAR_SKILL_SHADOW=on" in n)
        check("첫 시작 알림(HYO-278): 문장이 자연스럽고 스킬 그림자까지 적는다", "은(는)" not in n and "정기 실행, API 그림자, 스킬 그림자를 꺼 둔 채 연다" in n, n)
        with _Env(RADAR_SHADOW="on", RADAR_SKILL_SHADOW="on"):
            n2 = a.real_defaults_notice() or ""
            check("첫 시작 알림(HYO-278): 정기 실행만 남으면 받침에 맞는 조사(을)", "정기 실행을 꺼 둔 채 연다" in n2 and "RADAR_SHADOW" not in n2, n2)
        open(os.path.join(fresh, "runs.jsonl"), "w").close()  # 수동 실행으로 이력이 생겨도 — 한 번 정한 선택은 그대로
        b = RadarService(fresh, **kw)
        check("재시작: 이력이 생겨도 정한 선택 유지", b.shadow is False and b.schedule_default_on() is False and b.real_defaults_notice() is not None)
        with _Env(RADAR_SCHEDULE="on", RADAR_SHADOW="on", RADAR_SKILL_SHADOW="on"):
            c = RadarService(fresh, **kw)
            check("환경 변수가 이긴다: 켠다", c.shadow is True and c.schedule_default_on() is True and c.real_defaults_notice() is None)
        with _Env(RADAR_SCHEDULE="off", RADAR_SHADOW="off"):
            check("환경 변수: 끄기도 그대로", RadarService(fresh, **kw).shadow is False)
        check("환경 변수가 파일을 바꾸지 않는다", json.load(open(state(fresh), encoding="utf-8"))["shadow"] is False)

        old = _seed_history(os.path.join(root, "old"))
        d = RadarService(old, **kw)
        check("이력 있는 폴더: 예전 기본(정기 실행 · 그림자 켜짐)", d.shadow is True and d.skill_shadow is True and d.schedule_default_on() is True)
        check("이력 있는 폴더: 파일을 만들지 않고 알림도 없다", not os.path.exists(state(old)) and d.real_defaults_notice() is None)
        with _Env(RADAR_SCHEDULE="off", RADAR_SHADOW="off"):
            e = RadarService(old, **kw)
            check("이력 있는 폴더: 환경 변수로 끄면 꺼짐", e.shadow is False and e.schedule_default_on() is False)

        edited = os.path.join(root, "edited")
        RadarService(edited, **kw)
        json.dump({"schedule": True, "shadow": True, "first_start": True}, open(state(edited), "w"))
        f = RadarService(edited, **kw)
        check("파일 값을 true로 고치면 켜짐", f.shadow is True and f.schedule_default_on() is True and f.real_defaults_notice() is None)
        stub = RadarService(os.path.join(root, "stub"))
        check("스텁 모드: 정기 실행 기본은 그대로 꺼짐 · 파일 없음", stub.schedule_default_on() is False and not os.path.exists(state(os.path.join(root, "stub"))))


def scenario_hyo263(tmp):
    """HYO-263 — 실사용 revisit이 코퍼스 검색(radar.py snapshot search · grep)을 보게 한다: 입력 주까지의 얼린 주 전부가 기본,
    RADAR_REVISIT_CORPUS_WEEKS로 끄거나(0) 줄이고(N), 그림자도 같은 코퍼스를 본다. 코퍼스가 없거나 깨졌거나 값이 이상해도 실행은 돌고,
    꺼졌다는 사실이 실행 요약에 남는다. (고치기 전: 어떤 실행도 RADAR_CORPUS를 안 받았고 요약에도 없었다)"""
    print("\n— HYO-263: revisit 코퍼스 검색 연결 —")
    from radar import script as stub_scripts
    from radar.stub_model import StubChat

    def fake(flow):
        return StubChat(script=stub_scripts.revisit_script(stub_scripts.SCRIPT["cases"]["JHS-001"]), flow=flow)

    def item(source, id_, url, title, text):
        return {"id": id_, "source": source, "channels": [], "title": title, "url": url, "created_at": "2026-11-20T00:00:00Z", "text": text,
                "signals": {}, "links": [], "meta": {}, "first_seen": "2026-11-20", "new": True}

    seen = []
    orig = service.revisit

    async def spy(ctx, model, now, model_name, **kw):   # 실행이 받은 코퍼스를 본다 — 주 실행 · 그림자 모두
        rec = {"corpus": ctx.env.get("RADAR_CORPUS")}
        seen.append(rec)
        try:
            return await orig(ctx, model, now, model_name, **kw)
        finally:   # served 기록은 흐름이 돌기 시작할 때 정해진다
            rec["served"] = ctx.env.get("RADAR_SERVED_LOG")

    def corpus_line(rv):
        return next((x for x in rv["summary"] if x.startswith("코퍼스 검색")), None)

    with _Env(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", RADAR_SHADOW=None, RADAR_REVISIT_CORPUS_WEEKS=None, RADAR_CORPUS=None,
              RADAR_CLAUDE_BIN=_fake_claude(os.path.join(tmp, "c263-cli"))):
        root = os.path.join(tmp, "real263")
        os.makedirs(root)
        adr_remote, adr, base, snaps = _real_repos(root)
        win, remote = os.path.join(root, "snap-windows"), os.path.join(root, "snap.git")
        kw = dict(app_mode="real", real_adr=adr, snapshot_repo=snaps, engine="claude-cli", chat_factory=fake)

        def mk(name):
            svc = RadarService(_seed_history(os.path.join(root, name)), **kw)
            svc.shadow_async, svc.shadow_factory = False, fake
            return svc

        service.revisit = spy
        try:
            # 코퍼스 주가 하나도 없다(radar-snapshots에 <주>/items.jsonl 없음) — 실행은 돌고, 꺼졌다고 요약에 남는다
            svc = mk("d-none")
            rv = svc.run("revisit")
            check("코퍼스 없음: 실행은 그대로 돈다 · 요약에 꺼졌다고 · 이유", rv["ok"] and (corpus_line(rv) or "").startswith("코퍼스 검색 꺼짐 — ") and "얼린 주" in corpus_line(rv), rv["summary"])
            check("코퍼스 없음: 실행(주 · 그림자)이 RADAR_CORPUS를 받지 않는다", seen and all(s["corpus"] is None for s in seen), seen)

            # 수집 PC가 얼린 주를 push한다 — W43 · W44 정상, W42는 깨진 파일
            for w, rows in (("2026-W43", [item("hn", "hn:1", "https://blog.example/a", "A", "a")]),
                            ("2026-W44", [item("github", "github-release:o/r@v1", "https://github.com/o/r/releases/tag/v1", "o/r v1", "notes")]),
                            ("2026-W42", None)):
                os.makedirs(os.path.join(win, w), exist_ok=True)
                with open(os.path.join(win, w, "items.jsonl"), "w", encoding="utf-8", newline="\n") as f:
                    f.write("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows) if rows else '{"url": "https://x"}\n{깨진 줄\n')
            _git(win, "add", "-A")
            _git(win, "commit", "-q", "-m", "corpus 2026-W42~W44")
            _git(win, "push", "-q", remote, "main")

            seen.clear()
            svc = mk("d-all")
            rv = svc.run("revisit")
            want = [os.path.join(snaps, w, "items.jsonl") for w in ("2026-W43", "2026-W44")]
            check("코퍼스 기본: 입력 주(W44)까지의 얼린 주 전부 · 깨진 주(W42)는 빼고 이유를 요약에", rv["ok"]
                  and corpus_line(rv) == "코퍼스 검색 2주 (2026-W43 ~ 2026-W44) · 못 읽어 뺀 주 2026-W42", rv["summary"])
            check("코퍼스 기본: 주 실행과 그림자가 같은 RADAR_CORPUS를 받는다 (W43 → W44 순)", len(seen) == 2 and seen[0]["corpus"] == seen[1]["corpus"] == os.pathsep.join(want), seen)
            check("코퍼스 켬: 실행마다 새 served 기록 (이번에 연 URL만 근거 — 앱의 served.log에 쌓이지 않는다)", all(s["served"] and s["served"] != os.path.join(svc.data_dir, "served.log")
                                                                                       and "radar-served-" in s["served"] for s in seen), seen)

            seen.clear()
            with _Env(RADAR_REVISIT_CORPUS_WEEKS="1", RADAR_CORPUS="/물려받은/값.jsonl"):
                rv = mk("d-one").run("revisit")
            check("환경 변수 1: 최근 1주만 · 밖에서 물려받은 RADAR_CORPUS는 쓰지 않는다 (그림자도)", corpus_line(rv) == "코퍼스 검색 1주 (2026-W44)"
                  and [s["corpus"] for s in seen] == [want[1], want[1]], (rv["summary"], seen))

            seen.clear()
            with _Env(RADAR_REVISIT_CORPUS_WEEKS="0", RADAR_CORPUS="/물려받은/값.jsonl"):
                rv = mk("d-off").run("revisit")
            check("환경 변수 0: 끈다 — 요약에 이유 · 실행(주 · 그림자)은 코퍼스 없이 돈다 · 물려받은 값도 지운다", rv["ok"] and corpus_line(rv) == "코퍼스 검색 꺼짐 — RADAR_REVISIT_CORPUS_WEEKS=0"
                  and len(seen) == 2 and all(s["corpus"] is None and s["served"] and "radar-served-" not in s["served"] for s in seen), (rv["summary"], seen))

            with _Env(RADAR_REVISIT_CORPUS_WEEKS="많이"):
                rv = mk("d-bad").run("revisit")
            check("환경 변수 값을 못 읽으면 조용히 전부 켜지 않고 끈다 · 실행은 돈다", rv["ok"] and "못 읽었다" in (corpus_line(rv) or "") and (corpus_line(rv) or "").startswith("코퍼스 검색 꺼짐"), rv["summary"])

            # detect는 건드리지 않는다 — 코퍼스를 주지 않는다 (앱은 detect의 코퍼스 검색을 안 켠다, 알려진 병목)
            seen_env = {}
            orig_detect = service.detect

            async def spy_detect(ctx, model, now, model_name):
                seen_env["corpus"] = ctx.env.get("RADAR_CORPUS")
                return await orig_detect(ctx, model, now, model_name)
            service.detect = spy_detect
            try:
                dv = mk("d-detect")
                dv.shadow = False
                dv.chat_factory = lambda flow: StubChat(script=stub_scripts.detect_script(), flow=flow)
                r = dv.run("detect")
            finally:
                service.detect = orig_detect
            check("detect 실행은 코퍼스를 받지 않는다 (예전 그대로) · 요약에 코퍼스 줄 없음", r["ok"] and seen_env.get("corpus") is None and corpus_line(r) is None, (seen_env, r["summary"]))
        finally:
            service.revisit = orig


def scenario_hyo217(tmp):
    """HYO-217 — 실사용 모드의 답은 접수만 하고 바로 돌려준다. git·PR 반영은 export 작업(main 줄)이 뒤에서 한다.
    답이 먼저 적힌다(write-ahead) · 반영이 느려도 답은 안 기다린다 · Inbox에서 숨는다 · 반영 못 하면 이유와 함께 다시 보이고 같은 답으로 재시도 ·
    재시도해도 커밋·ADR이 둘이 되지 않는다 · 백엔드 재시작 · 스텁은 push 없이 같은 길로도 동작하고 기본은 동기."""
    print("\n— HYO-217: 답 접수 + 뒤에서 반영 —")
    import jobs as jobs_mod
    import threading
    import time
    from radar import script as stub_scripts
    from radar.stub_model import StubChat

    def step(jobs):
        jid, payload = jobs.q.get()
        jobs.run_one(jid, payload)
        jobs.q.task_done()

    with _Env(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", RADAR_APP_ANSWER_ASYNC=None):
        root = os.path.join(tmp, "real217")
        os.makedirs(root)
        adr_remote, adr, base, snaps = _real_repos(root)
        svc = RadarService(os.path.join(root, "app-data"), app_mode="real", real_adr=adr, snapshot_repo=snaps, engine="api",
                           chat_factory=lambda flow: StubChat(script=stub_scripts.detect_script(), flow=flow))
        check("실사용의 기본은 답 접수(비동기)", svc.async_answers is True)
        jobs = jobs_mod.Jobs(svc, start=False)
        c = TestClient(server.create_app(svc, jobs=jobs))
        check("실사용 detect → 초안", c.post("/runs/detect", json={}).json()["ok"])
        rows = [i for i in c.get("/inbox").json()["items"] if i["kind"] == "detect"]
        check("detect 항목 2개 이상", len(rows) >= 2, rows)
        a, b = rows[0]["id"], rows[1]["id"]

        # 1. 느린 반영 — 답은 안 기다린다
        slow = threading.Event()
        real_now = svc._answer_now

        def slow_now(*args, **kw):
            time.sleep(1.5)
            slow.set()
            return real_now(*args, **kw)

        svc._answer_now = slow_now
        t0 = time.time()
        r = c.post(f"/inbox/{a}/approve", json={})
        took = time.time() - t0
        check("승인 → 바로 queued (느린 반영을 기다리지 않는다)", r.status_code == 200 and r.json()["outcome"] == "queued" and took < 1.0, (r.text, took))
        check("접수한 답이 먼저 적혔다 (answers.json) · 원격은 그대로", svc._answers()[a]["decision"] == "approve" and svc._answers()[a]["state"] == "queued"
              and _git(adr_remote, "rev-parse", "main") == base)
        check("Inbox에서 숨고 (다음 항목으로) 상세는 404", a not in {i["id"] for i in c.get("/inbox").json()["items"]} and c.get(f"/inbox/{a}").status_code == 404)
        check("반영 중에 같은 항목에 또 답하면 409", c.post(f"/inbox/{a}/reject").status_code == 409)
        j = jobs.list()[0]
        check("export 작업이 접수됨 (queued · item)", j["kind"] == "export" and j["state"] == "queued" and j["item"] == a, j)
        check("export는 main 줄", jobs.queue_of("export") is jobs.queues["main"])
        check("HTTP로 답 없이 export를 접수할 수 없다 (409)", c.post("/jobs/export", json={}).status_code == 409)
        step(jobs)
        svc._answer_now = real_now
        j = c.get(f"/jobs/{j['id']}").json()
        check("작업이 끝난다 (done · 한 줄)", slow.is_set() and j["state"] == "done" and j["item"] == a and j["message"], j)
        files = _git(adr_remote, "diff-tree", "--no-commit-id", "--name-status", "-r", "main")
        check("반영 → main에 커밋 1개 (새 ADR + 항목 파일)", _git(adr_remote, "rev-list", "--count", f"{base}..main") == "1" and "docs/adr/" in files
              and all(line.startswith("A") for line in files.splitlines()), files)
        check("반영되면 답 기록이 지워진다", a not in svc._answers() and any(e["event"] == "approve" and e["item"] == a for e in events(svc)))
        head = _git(adr_remote, "rev-parse", "main")

        # 2. 반영 실패 — 원격이 사라졌다. 이유와 함께 다시 보이고, 같은 답을 다시 하면 재시도
        gone = adr_remote + ".away"
        os.rename(adr_remote, gone)
        r = c.post(f"/inbox/{b}/approve", json={})
        check("원격이 막혀 있어도 승인은 바로 queued", r.json()["outcome"] == "queued", r.text)
        step(jobs)
        j = jobs.list()[0]
        row = next((i for i in c.get("/inbox").json()["items"] if i["id"] == b), None)
        check("반영 실패 → 작업 error + 항목이 이유와 함께 Inbox에 다시 나온다", j["state"] == "error" and j["message"] and row and row["answer_error"]
              and svc._answers()[b]["state"] == "error", (j, row))
        det = c.get(f"/inbox/{b}").json()
        check("상세에도 answer_error (같은 답을 다시 할 수 있다)", det["answer_error"] and "approve" in det["actions"], det)
        n_adr = len(adrs(svc))
        os.rename(gone, adr_remote)
        r = c.post(f"/inbox/{b}/approve", json={})
        check("재시도(같은 답) → queued", r.json()["outcome"] == "queued", r.text)
        step(jobs)
        j = jobs.list()[0]
        check("재시도 성공 → main에 커밋 1개만 · ADR 파일이 둘이 되지 않는다",
              j["state"] == "done" and _git(adr_remote, "rev-list", "--count", f"{head}..main") == "1" and len(adrs(svc)) == n_adr, (j, adrs(svc)))
        check("재시도 뒤 답 기록 없음 · Inbox에서 빠짐", b not in svc._answers() and b not in {i["id"] for i in c.get("/inbox").json()["items"]})

        # 3. 같은 일을 또 돌려도(두 번 실행) 아무것도 안 만든다 — ADR 파일이 이긴다
        svc._put_answer(b, {"decision": "approve", "stale_answer": None, "draft": None, "state": "queued", "at": service.now_iso(), "error": None})
        head2 = _git(adr_remote, "rev-parse", "main")
        res = svc.run_export(b)
        check("이미 반영된 항목의 export는 새 커밋 없이 닫는다", res["outcome"] == "recovered" and _git(adr_remote, "rev-parse", "main") == head2 and b not in svc._answers(), res)
        check("답이 없는 export는 아무 일 없이 끝난다", svc.run_export("nope")["outcome"] == "recovered")

        # 4. 백엔드 재시작 — 반영 중이던 답은 error로 다시 보인다
        svc._put_answer("ghost", {"decision": "approve", "stale_answer": None, "draft": None, "state": "queued", "at": service.now_iso(), "error": None})
        jobs_mod.Jobs(svc, start=False)
        check("재시작: queued 답은 error(재시작 안내)로", svc._answers()["ghost"]["state"] == "error" and "다시 시작" in svc._answers()["ghost"]["error"], svc._answers())
        svc._put_answer("ghost", None)

    # 5. 스텁 — 기본은 동기(예전 그대로), 접수 경로로 돌려도 git·push 없이 로컬 승인 기록만
    data = os.path.join(tmp, "data217")
    devdata.seed(data)
    with _Env(RADAR_APP_ANSWER_ASYNC=None):
        sync = RadarService(data)
    check("스텁의 기본은 동기", sync.async_answers is False)
    sc = TestClient(server.create_app(sync))
    first = sc.get("/inbox").json()["items"][0]["id"]
    r = sc.post(f"/inbox/{first}/approve", json={}).json()
    check("스텁 동기: 바로 written (예전과 같다)", r["outcome"] == "written", r)
    qdata = os.path.join(tmp, "data217q")
    devdata.seed(qdata)
    stub = RadarService(qdata, async_answers=True)
    sj = jobs_mod.Jobs(stub, start=False)
    qc = TestClient(server.create_app(stub, jobs=sj))
    ids = [i["id"] for i in qc.get("/inbox").json()["items"]]
    pushed = []
    import radar.export as export_mod
    old_pub = export_mod.GitExporter.publish
    export_mod.GitExporter.publish = lambda *a, **k: pushed.append(1)
    try:
        r = qc.post(f"/inbox/{ids[0]}/approve", json={}).json()
        step(sj)
        rj = qc.post(f"/inbox/{ids[1]}/reject", json={}).json()
        step(sj)
    finally:
        export_mod.GitExporter.publish = old_pub
    jl = sj.list()
    check("스텁 접수 경로: queued → 작업 done", r["outcome"] == "queued" and rj["outcome"] == "queued" and [x["state"] for x in jl[:2]] == ["done", "done"], jl[:2])
    check("스텁은 어느 길로도 push하지 않는다 (git 내보내기 없음)", not pushed and type(hitl.exporter_for(stub.ctx())).__name__ == "LocalExporter")
    check("스텁 접수 경로도 ADR을 썼다", len(adrs(stub)) == len(adrs(sync)), (adrs(stub), adrs(sync)))
    qe = qc.post(f"/inbox/{ids[2]}/edit", json={"draft": {"technology": "x"}}).json()
    check("접수 경로도 틀린 edit 초안은 접수 전에 돌려준다 (edit_errors · 답 기록 없음)", qe["outcome"] == "edit_errors" and ids[2] not in stub._answers(), qe)



def scenario_hyo262(tmp):
    """HYO-262 — 판정의 모델 호출이 실패하면 원문(type · message · adr · condition_id)이 실행 기록(runs.jsonl)에 남는다. API 응답 계약은 그대로."""
    print("\n— HYO-262: model_error 원문을 실행 기록에 —")
    from radar import engines

    class Fails:  # 구독 CLI 엔진이 턴 상한에서 답을 버리는 모양
        def attach_log(self, ctx, flow, model_name):
            return engines.CliLog(ctx, flow)

        async def run(self, **kw):
            raise engines.EngineError("engine_error: 턴 20 > 14 (condition-judge)")

    data = os.path.join(tmp, "data262")
    devdata.seed(data)
    svc = RadarService(data)
    c = TestClient(server.create_app(svc))
    ok_run = c.post("/runs/revisit", json={}).json()
    check("대조: 오류 없는 실행 기록에는 model_errors 칸이 없다", ok_run["ok"] and "model_errors" not in svc.runs(limit=1)[0], ok_run)
    svc.chat = lambda flow, script=None: Fails()
    r = c.post("/runs/revisit", json={}).json()
    rec = svc.runs(limit=1)[0]
    errs = rec.get("model_errors") or []
    check("실행은 ok · 요약에는 종류만 (지금처럼)", r["ok"] and any(x.startswith("오류 ") and "model_error" in x for x in r["summary"]), r)
    check("runs.jsonl에 model_error 원문: type · message · adr · condition_id", errs and all(
        e.get("type") == "EngineError" and e.get("message") == "engine_error: 턴 20 > 14 (condition-judge)" and e.get("adr") and e.get("condition_id")
        for e in errs), rec)
    check("실패한 조건마다 한 줄", len({(e.get("adr"), e.get("condition_id")) for e in errs}) == len(errs) >= 2, errs)
    check("API 응답 · 목록에는 새 칸이 안 나간다 (계약 그대로)", "model_errors" not in r and all("model_errors" not in x for x in c.get("/runs").json()["items"]))


def scenario_hyo278_login(tmp):
    """HYO-278 — 로그인 안 된 claude(-p가 Not logged in)로 돈 detect·revisit은 실패로 기록되고 「새 소식 없음」으로 읽히지 않는다. 정기 실행도 같다."""
    print("\n— HYO-278: 로그인 안 된 CLI 실행 —")
    from radar import engines

    class LoggedOut:  # ClaudeCliRunner가 결과 JSON 없이 로그인 안내만 받았을 때의 EngineError
        def attach_log(self, ctx, flow, model_name):
            return engines.CliLog(ctx, flow)

        async def run(self, **kw):
            raise engines.EngineError("engine_error: 결과 JSON 아님 (exit 1) Not logged in \u00b7 Please run /login")

    class Fails(LoggedOut):  # 대조 — 로그인과 무관한 모델 실패
        async def run(self, **kw):
            raise engines.EngineError("engine_error: 턴 20 > 14 (condition-judge)")

    data = os.path.join(tmp, "data278")
    devdata.seed(data)
    svc = RadarService(data)
    c = TestClient(server.create_app(svc))
    svc.chat = lambda flow, script=None: Fails()
    r = c.post("/runs/revisit", json={}).json()
    check("대조: 로그인과 무관한 모델 실패는 지금처럼 ok", r["ok"] and r["error"] is None, r)
    svc.chat = lambda flow, script=None: LoggedOut()
    for flow in ("detect", "revisit"):
        for trigger in ("manual", "schedule"):
            r = svc.run(flow, trigger=trigger)
            line = " ".join(r["summary"])
            check(f"{flow}/{trigger}: 로그인 안 됨 → ok false · 오류 login_required", r["ok"] is False and (r["error"] or "").startswith("login_required"), r)
            check(f"{flow}/{trigger}: 요약이 로그인 방법을 말하고 「새 초안 없음」으로 안 읽힌다",
                  "claude auth login" in line and "RADAR_APP_ENGINE=api" in line and "새 초안 없음" not in line and "후보 0건" not in line, r["summary"])
    rec = svc.runs(limit=1)[0]
    check("실행 기록(runs.jsonl · GET /runs)에도 실패로 남는다", rec["ok"] is False and rec["error"].startswith("login_required")
          and c.get("/runs").json()["items"][0]["ok"] is False, rec)


def scenario_hyo281_retry(tmp):
    """HYO-281 — detect 후보 하나의 초안이 모델 오류로 실패하면 그 주 입력으로 다시 돌지 않아 사라지던 것: 정기 실행이 RETRY_AFTER 뒤
    실패한 소식만 다시 돈다(상한 RETRY_MAX) · 다 쓰면 알린다 · 다시 돈 기록은 칸을 쓰지 않고 그 주 목록의 기준 실행을 가리지 않는다."""
    print("\n— HYO-281: detect 초안 실패 다시 돌기 —")
    import scheduling
    from radar import engines
    fails = {"n": 0, "stage": "detect-draft"}

    class Flaky:  # fails["stage"] 단계만 fails["n"]번 모델 오류 (detect-draft · detect-triage · detect-rescue · condition-judge)
        def __init__(self, inner):
            self.inner = engines.as_runner(inner)

        def attach_log(self, *a):
            return self.inner.attach_log(*a)

        async def run(self, **kw):
            if kw["name"] == fails["stage"] and fails["n"] > 0:
                fails["n"] -= 1
                raise engines.EngineError(f"engine_error: 시간 초과 ({kw['name']})")
            return await self.inner.run(**kw)

    def flaky_svc(name):
        data = os.path.join(tmp, name)
        devdata.seed(data)
        s = RadarService(data)
        orig = s.chat
        s.chat = lambda flow, script=None: Flaky(orig(flow, script))
        return s

    svc = flaky_svc("data281")
    fails["n"] = 1
    r = svc.run("detect")
    rec = svc.runs(limit=1)[0]
    check("초안 하나가 모델 오류로 실패 → 실행은 ok · 실패한 소식이 기록에 · 요약이 다시 돈다고 말한다 · 아직 알리지 않는다",
          r["ok"] and len(rec.get("failed_urls") or []) >= 1 and any("그것만 다시 돈다" in x for x in r["summary"]) and "notify" not in rec, r["summary"])
    check("실행 기록의 엔진: 스텁 모드는 null (HYO-280)", "engine" in rec and rec["engine"] is None, rec.get("engine"))
    now = dt.datetime.now().astimezone()
    check("다시 돌기 차례: RETRY_AFTER 전엔 없음 · 지나면 그 기록",
          scheduling.retry_due(now, svc.runs()) is None and (scheduling.retry_due(now + scheduling.RETRY_AFTER, svc.runs()) or {}).get("id") == rec["id"])
    n_first = len(r["drafts"])
    rr = svc.retry_failed(rec)
    check("다시 돌기: 실패한 소식만 입력으로 · 초안이 나온다 · trigger retry · attempt 1 · 남은 실패 없음",
          rr["ok"] and rr["trigger"] == "retry" and rr["attempt"] == 1 and rr["retry_of"] == rec["id"] and len(rr["drafts"]) >= 1
          and not rr.get("failed_urls") and any(x.startswith("못 다룬 소식만 다시 돈다") for x in rr["summary"]), rr)
    check("다시 돈 초안은 첫 실행 초안과 겹치지 않는다", not ({d["adr"] for d in rr["drafts"]} & {d["adr"] for d in r["drafts"]}) and n_first >= 1)
    later = now + 3 * scheduling.RETRY_AFTER
    check("성공한 뒤에는 다시 돌 차례가 없다", scheduling.retry_due(later, svc.runs()) is None)
    check("다시 돈 기록은 정기 칸을 쓰지 않는다", scheduling.due("detect", now, svc.runs(limit=1)))

    # 계속 실패 — 상한까지 돌고, 다 쓰면 알린다 (두 번째는 정기 실행 tick이 부른다)
    svc2 = flaky_svc("data281b")
    fails["n"] = 999
    r = svc2.run("detect")
    rec = svc2.runs(limit=1)[0]
    r1 = svc2.retry_failed(rec)
    check("다시 돌기 1번째도 실패: attempt 1 · 실패 소식 그대로 · 아직 알리지 않는다", r1["attempt"] == 1 and r1.get("failed_urls") == rec["failed_urls"] and "notify" not in r1, r1)
    sch = scheduling.Scheduler(svc2)
    orig_due = scheduling.due
    scheduling.due = lambda flow, now_, runs: False
    try:
        done = sch.tick(later)
    finally:
        scheduling.due = orig_due
    r2 = svc2.runs(limit=1)[0]
    check("정기 실행 tick이 다시 돌기를 부른다 → attempt 2 · 다 썼으니 알림 한 줄",
          done == ["detect:retry"] and r2["trigger"] == "retry" and r2["attempt"] == scheduling.RETRY_MAX and "끝내 못 다룬" in (r2.get("notify") or ""), (done, r2))
    check("상한을 다 쓰면 더는 다시 돌지 않는다", scheduling.retry_due(later + scheduling.RETRY_AFTER, svc2.runs()) is None)
    fails["n"] = 0

    # 거르기(triage)가 모델 오류 — 예전엔 「후보 0건 · 새 초안 없음」으로 ok, 그 입력은 돈 것으로 세서 그 주가 사라졌다
    s4 = flaky_svc("data281c")
    fails.update(n=1, stage="detect-triage")
    feed_urls = {f["url"] for f in json.load(open(os.path.join(s4.snapshot_dir, "feed.json"), encoding="utf-8"))}
    r = s4.run("detect")
    rec = s4.runs(limit=1)[0]
    check("거르기 실패: 판정 못 한 소식 = 입력 전부 · 「버림 · 새 소식 없음」이 아니라고 말한다 · 그 소식은 「실패」 판정",
          r["ok"] and set(rec.get("failed_urls") or []) == feed_urls and any("「버림 · 새 소식 없음」이 아니다" in x for x in r["summary"])
          and all(v["verdict"] == "failed" for u, v in rec["verdicts"].items() if u in feed_urls), (rec.get("failed_urls"), r["summary"]))
    rr = s4.retry_failed(rec)
    check("거르기 실패 → 다시 돌기: 같은 소식으로 거르기부터 · 초안이 나온다", rr["ok"] and rr["drafts"] and not rr.get("failed_urls"), rr["summary"])

    # 되살리기(rescue)가 모델 오류 — 보안 소식이 거르기가 버린 이유 그대로 남던 것 (HYO-205가 막은 상태)
    s5 = flaky_svc("data281d")
    fp = os.path.join(s5.snapshot_dir, "feed.json")
    feed = json.load(open(fp, encoding="utf-8"))
    sec = "models.example/pixelforge-xl"  # 스텁 거르기가 버리는 소식 — 보안 소식이면 되살리기에 간다
    json.dump([{**f, "security": True} if f["url"] == sec else f for f in feed], open(fp, "w", encoding="utf-8"), ensure_ascii=False)
    fails.update(n=1, stage="detect-rescue")
    r = s5.run("detect")
    rec = s5.runs(limit=1)[0]
    check("되살리기 실패: 보안 소식이 「버림」이 아니라 「실패」 · 다시 돌 소식에 들어간다", fails["n"] == 0 and sec in (rec.get("failed_urls") or [])
          and rec["verdicts"].get(sec, {}).get("verdict") == "failed" and "rescue" in rec["verdicts"][sec]["reason"], (rec.get("failed_urls"), rec["verdicts"].get(sec)))
    fails.update(n=0, stage="detect-draft")

    # 그 주 목록(GET /lists)의 detect 판정 — 다시 돈 실행은 기준 실행이 아니라 그 소식만 덮는다
    s3 = RadarService(os.path.join(tmp, "data281"))
    with open(s3.runs_path, "a", encoding="utf-8") as f:
        f.write(json.dumps({"id": "base", "flow": "detect", "at": "2026-12-01T18:00:00+09:00", "trigger": "schedule", "ok": True, "input": "2026-W49",
                            "verdicts": {"u1": {"verdict": "excluded", "reason": "x", "adr": None}, "u2": {"verdict": "failed", "reason": "t", "adr": None}}}) + "\n")
        f.write(json.dumps({"id": "re", "flow": "detect", "at": "2026-12-01T21:00:00+09:00", "trigger": "retry", "ok": True, "input": "2026-W49",
                            "verdicts": {"u2": {"verdict": "draft", "reason": None, "adr": "0099"}}}) + "\n")
    run_, v = s3._week_detect("2026-W49")
    check("그 주 목록: 기준 실행은 정기 실행 그대로 · 다시 돈 소식만 새 판정", run_["id"] == "base" and v["u1"]["verdict"] == "excluded" and v["u2"]["verdict"] == "draft", (run_, v))

    # revisit — 모델 오류로 끝난 조건만 다시 판정. decide도 그 범위만 채운다(--only) — 아니면 다른 조건의 확정 결과를 「not checked」로 덮는다
    import yaml

    def last_checked(s):
        out = {}
        for p in glob.glob(os.path.join(s.adr_dir, "*.md")):
            fm = yaml.safe_load(open(p, encoding="utf-8").read().split("---")[1]) or {}
            for e in fm.get("revisit_last_checked") or []:
                out[(os.path.basename(p)[:4], e["condition_id"])] = e
        return out

    s6 = flaky_svc("data281e")
    fails.update(n=1, stage="condition-judge")
    r = s6.run("revisit")
    rec = s6.runs(limit=1)[0]
    fc = rec.get("failed_conds") or []
    before = last_checked(s6)
    key = tuple(fc[0].split(":", 1)) if fc else None
    check("revisit 조건 하나가 모델 오류: 실행은 ok · 그 조건만 다시 돌 목록에 · R1대로 undetermined(model_error)로 기록 · 요약이 다시 돈다고 말한다",
          r["ok"] and len(fc) == 1 and before[key]["result"] == "undetermined" and str(before[key]["reason"]).startswith("model_error")
          and any("그것만 다시 돈다" in x for x in r["summary"]), (fc, r["summary"]))
    later6 = dt.datetime.now().astimezone() + scheduling.RETRY_AFTER
    check("revisit 다시 돌기 차례 (흐름별)", (scheduling.retry_due(later6, s6.runs(), "revisit") or {}).get("id") == rec["id"]
          and scheduling.retry_due(later6, s6.runs(), "detect") is None)
    rr = s6.retry_failed(rec)
    after = last_checked(s6)
    check("revisit 다시 돌기: 그 조건만 판정 · 남은 실패 없음 · 다른 조건의 기록은 한 글자도 그대로 (「not checked」로 덮지 않는다)",
          rr["ok"] and rr["trigger"] == "retry" and rr["attempt"] == 1 and not rr.get("failed_conds")
          and not str(after[key].get("reason") or "").startswith("model_error")
          and all(after[x] == before[x] for x in before if x != key) and len(after) == len(before), (rr["summary"], after.get(key)))
    fails.update(n=0, stage="detect-draft")

    # write-ahead — ADR에 쓰기 전에 앱이 멈춰도 충족 알림은 Inbox에 남는다 (예전 순서: 쓰기 → 알림. 사이에 멈추면 ADR은 「met을 알았다」인데 알림이 없고,
    # 다음 실행은 R4로 다시 알리지 않아 영영 사라졌다)
    from common import ops as core_ops
    d7 = os.path.join(tmp, "data281f")
    devdata.seed(d7)
    s7 = RadarService(d7)
    c7 = TestClient(server.create_app(s7))
    md = lambda: {p: open(p, encoding="utf-8").read() for p in glob.glob(os.path.join(s7.adr_dir, "*.md"))}
    md0 = md()
    orig_apply = core_ops.apply

    def crash(c, d):
        raise RuntimeError("ADR 쓰기 직전 앱 종료 흉내")

    core_ops.apply = crash
    try:
        r = s7.run("revisit")
    finally:
        core_ops.apply = orig_apply
    alerts = [i for i in c7.get("/inbox").json()["items"] if i["kind"] == "revisit"]
    check("write-ahead: ADR에 쓰기 전에 멈춰도 충족 알림은 Inbox에 있다 · ADR 파일은 그대로", r["ok"] is False and alerts and md() == md0, (r.get("error"), alerts))
    r2 = s7.run("revisit")
    again = [i for i in c7.get("/inbox").json()["items"] if i["kind"] == "revisit"]
    check("다시 돈 실행: ADR에 기록 · 같은 알림을 두 번 만들지 않는다", r2["ok"] and md() != md0 and len(again) == len(alerts), (len(alerts), len(again)))


FAKE_CODEX = os.path.join(os.path.dirname(os.path.dirname(HERE)), "product", "radar", "fake_codex_app.py")   # HYO-275 — 가짜 codex (실제 codex · 모델 호출 없음)


def scenario_hyo275_codex(tmp):
    """HYO-275 2단계 — 앱 엔진 codex-cli: 선택(RADAR_APP_ENGINE · RADAR_AGENT) · 시작 검사 · GET /engine · 로그인 창 ·
    detect → 승인 · revisit(가짜 codex가 MCP 읽기 도구를 실제로 부른다) · 로그인 안 됨 실패 · Claude 쪽 기본은 그대로."""
    print("\n— HYO-275: 앱 엔진 codex-cli —")
    import engine_status as es
    keep = dict(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", RADAR_REVIEW="app", RADAR_SHADOW=None, RADAR_SKILL_SHADOW=None, RADAR_SCHEDULE=None,
                RADAR_AGENT=None, RADAR_APP_ENGINE=None, RADAR_CODEX_MODEL=None, RADAR_ENV_FILE=os.path.join(tmp, "c275-empty.env"),
                RADAR_FAKE_CODEX_APP=None, RADAR_FAKE_CODEX_FLOW=None, FAKE_CODEX_AUTH="chatgpt", OPENAI_API_KEY=None, ANTHROPIC_API_KEY=None)
    open(keep["RADAR_ENV_FILE"], "w").close()   # 개발 기기의 .env가 스위치에 새지 않게
    root = os.path.join(tmp, "real275")
    os.makedirs(root)
    clog = os.path.join(root, "codex-log.jsonl")
    fake_claude = _fake_claude(os.path.join(root, "claude-bin"))
    with _Env(**keep, RADAR_CODEX_BIN=FAKE_CODEX, RADAR_CLAUDE_BIN=fake_claude, RADAR_FAKE_CODEX_LOG=clog, FAKE_CLAUDE_AUTH="sub"):
        adr_remote, adr, base, snaps = _real_repos(root)
        kw = dict(app_mode="real", real_adr=adr, snapshot_repo=snaps)

        # 선택 — 환경 변수가 없으면 예전과 같은 claude-cli, 스위치가 codex면 codex-cli, 엔진 지정이 이긴다
        check("엔진 기본(스위치 없음): claude-cli — 예전과 같다", RadarService(os.path.join(root, "d0"), **kw).engine == "claude-cli")
        with _Env(RADAR_AGENT="codex"):
            s = RadarService(os.path.join(root, "d1"), **kw)
            check("RADAR_AGENT=codex이고 RADAR_APP_ENGINE이 없으면 codex-cli", s.engine == "codex-cli" and s.real_info["codex_bin"] == FAKE_CODEX and s.real_info["claude_bin"] is None, s.real_info)
            with _Env(RADAR_APP_ENGINE="claude-cli"):
                check("RADAR_APP_ENGINE이 스위치보다 먼저다", RadarService(os.path.join(root, "d2"), **kw).engine == "claude-cli")
            with _Env(RADAR_APP_ENGINE="api"):
                check("RADAR_APP_ENGINE=api도 그대로 (스위치는 기본값만 바꾼다)", RadarService(os.path.join(root, "d3"), **kw).engine == "api")
        with _Env(RADAR_AGENT="gemini"):
            check("RADAR_AGENT가 이상한 값이면 앱은 claude로 두고 멈추지 않는다 (사슬 쪽은 멈춘다)", RadarService(os.path.join(root, "d4"), **kw).engine == "claude-cli")
        check("RADAR_APP_ENGINE=codex-cli를 직접 줘도 된다", RadarService(os.path.join(root, "d5"), **kw, engine="codex-cli").engine == "codex-cli")
        with _Env(RADAR_CODEX_BIN=os.path.join(root, "no-such-codex")):
            try:
                RadarService(os.path.join(root, "d6"), **kw, engine="codex-cli")
                check("실사용 시작 거부: codex CLI 없음", False)
            except ServiceError as e:
                check("실사용 시작 거부: codex CLI 없음 (이유에 RADAR_CODEX_BIN)", "codex CLI" in e.message and "RADAR_CODEX_BIN" in e.message, e.message)
        with _Env(RADAR_CODEX_BIN=os.path.join(root, "no-such-codex")):
            check("대조: claude-cli 시작은 codex 바이너리가 없어도 된다", RadarService(os.path.join(root, "d7"), **kw, engine="claude-cli").engine == "claude-cli")

        # 비교 장치(API 그림자 · 스킬 그림자)는 Claude 전용 — codex에서는 켜 달라고 해도 꺼진 채
        with _Env(RADAR_SHADOW="on", RADAR_SKILL_SHADOW="on"):
            cx = RadarService(os.path.join(root, "d8"), **kw, engine="codex-cli")
            cl = RadarService(_seed_history(os.path.join(root, "d9")), **kw, engine="claude-cli")
            check("codex-cli: API 그림자 · 스킬 그림자는 켜 달라고 해도 꺼짐 · claude-cli는 그대로 켜짐",
                  cx.shadow is False and cx.skill_shadow is False and cl.shadow is True and cl.skill_shadow is True)
        check("첫 시작 알림(codex-cli): 그림자 얘기 없이 정기 실행만", "API 그림자" not in (cx.real_defaults_notice() or "") and "정기 실행" in (cx.real_defaults_notice() or ""), cx.real_defaults_notice())

        # GET /engine · 로그인 창
        c = TestClient(server.create_app(cx))
        cx._api_key = lambda: False
        e = c.get("/engine").json()
        cli = e["cli"]
        check("GET /engine(codex-cli): 설치 · 버전 · ChatGPT 로그인 → 준비됨 (키 없어도 detect·revisit)", e["engine"] == "codex-cli" and e["ready"] and cli["installed"]
              and cli["version"] == "codex-cli 0.0.0-fake-app" and cli["logged_in"] and cli["auth_method"] == "chatgpt" and cli["subscription_type"] is None
              and cli["path"] == FAKE_CODEX and e["capture_ready"] is False and e["login_command"].endswith(" login"), e)
        check("GET /health: 엔진 · codex 바이너리", c.get("/health").json()["engine"] == "codex-cli" and c.get("/health").json()["real"]["codex_bin"] == FAKE_CODEX)
        os.environ["FAKE_CODEX_AUTH"] = "apikey"
        e = c.get("/engine", params={"refresh": True}).json()
        check("GET /engine: API 키 로그인은 구독이 아니라 준비 안 됨 (과금 방지) · 키 조각은 안 나간다", not e["ready"] and e["cli"]["auth_method"] == "api-key" and "ChatGPT" in e["reason"]
              and "sk-" not in json.dumps(e), e)
        os.environ["FAKE_CODEX_AUTH"] = "out"
        e = c.get("/engine", params={"refresh": True}).json()
        check("GET /engine: 로그아웃 → 준비 안 됨 · 이유에 `codex login`", not e["ready"] and e["cli"]["logged_in"] is False and "codex login" in e["reason"], e)
        os.environ["FAKE_CODEX_AUTH"] = "garbage"
        e = c.get("/engine", params={"refresh": True}).json()
        check("GET /engine: 상태 문구를 못 읽으면 로그인으로 보지 않는다 (error)", not e["ready"] and e["cli"]["logged_in"] is False and "못 읽었다" in (e["cli"]["error"] or ""), e)
        os.environ["FAKE_CODEX_AUTH"] = "chatgpt"
        # 리눅스(CI 우분투)는 x-terminal-emulator가 없으면 창을 못 연다 — HYO-99 시나리오와 같이 이름만 있는 대역을 PATH 앞에 둔다
        if sys.platform not in ("win32", "darwin"):
            fake_bin = tempfile.mkdtemp(prefix="fake-term-bin-")
            term = os.path.join(fake_bin, "x-terminal-emulator")
            with open(term, "w", encoding="utf-8") as f:
                f.write("#!/bin/sh\nexit 0\n")
            os.chmod(term, 0o755)
            os.environ["PATH"] = fake_bin + os.pathsep + os.environ.get("PATH", "")
        seen = {}
        cx.login_launcher = lambda argv, **kw2: seen.update(argv=argv, env=kw2.get("env"))
        os.environ["OPENAI_API_KEY"] = "sk-test-openai"
        r = c.post("/engine/login").json()
        os.environ.pop("OPENAI_API_KEY")
        check("로그인 창(codex-cli): `codex login`을 터미널로 · 칠 명령도 돌려준다 · 터미널 env에 키 없음", r["opened"] and r["command"].endswith(" login") and "auth login" not in r["command"]
              and seen.get("argv") and "OPENAI_API_KEY" not in seen["env"], (r, seen.get("argv")))
        if sys.platform != "win32":
            mac = es.launch_spec("darwin", FAKE_CODEX, root, kind="codex")
            body = open(mac[0][-1], encoding="utf-8").read()
            check("로그인 창(macOS): 별도 .command · OpenAI 키를 지우고 `login`", mac[0][-1].endswith("radar-codex-login.command") and "unset OPENAI_API_KEY" in body and body.splitlines()[-3].endswith(" login"), body)
        ok = {"installed": True, "error": None, "logged_in": True, "auth_method": "chatgpt"}
        for cli_, want, needle, name in ((ok, True, None, "ChatGPT 로그인 → 준비됨"), ({**ok, "logged_in": False}, False, "codex login", "로그아웃 → 안 됨"),
                                         ({**ok, "auth_method": "api-key"}, False, "과금", "API 키 로그인 → 안 됨"), ({**ok, "installed": False, "error": "x 못 찾았다"}, False, "못 찾았다", "CLI 없음 → 안 됨")):
            ready, reason = es.readiness("codex-cli", cli_, True)
            check(f"준비됨 판정(codex-cli): {name}", ready is want and (needle is None or needle in (reason or "")), (ready, reason))
        with _Env(RADAR_AGENT="codex"):
            st = RadarService(os.path.join(root, "d10"))
            e = st.engine_info()
            check("스텁 모드 + RADAR_AGENT=codex: 엔진 null · 준비됨 · 사이드바가 codex CLI 상태를 보여 준다", e["engine"] is None and e["ready"] and e["cli"]["version"] == "codex-cli 0.0.0-fake-app", e)
        check("스텁 모드(스위치 없음): 예전처럼 claude CLI 상태", RadarService(os.path.join(root, "d11")).engine_info()["cli"]["version"] == "9.9.9 (Claude Code)")

        # 실행 앞 엔진 검사 — 사이드바 표시만으로는 막지 못했다: API 키로 로그인된 codex는 env 키를 지워도 API로 과금된다
        os.environ["RADAR_FAKE_CODEX_FLOW"] = "detect"
        n_calls = lambda: len(open(clog, encoding="utf-8").read().splitlines()) if os.path.exists(clog) else 0
        for auth, flow, want_err, needle, name in (("apikey", "detect", "engine_not_ready:", "과금", "API 키 로그인 → 실행 안 함 (과금 방지)"),
                                                   ("apikey", "revisit", "engine_not_ready:", "과금", "API 키 로그인 → revisit도 실행 안 함"),
                                                   ("out", "detect", "login_required: codex", "codex login", "로그아웃 → 실행 안 함 · 로그인 안내")):
            with _Env(FAKE_CODEX_AUTH=auth):
                d = os.path.join(root, f"gate-{auth}-{flow}")
                sg = RadarService(d, **kw, engine="codex-cli")
                sg._api_key = lambda: False
                before = n_calls()
                r = TestClient(server.create_app(sg)).post(f"/runs/{flow}", json={}).json()
                check(f"실행 앞 엔진 검사(codex-cli): {name} — 실패 기록 · codex exec 0번 · 판정 폴더 없음",
                      r["ok"] is False and (sg.runs(limit=1)[0].get("error") or "").startswith(want_err) and any(needle in x and "새 소식 없음" in x for x in r["summary"])
                      and n_calls() == before and not os.path.exists(os.path.join(d, "cli-runs")) and "sk-" not in json.dumps(r), r)
        # HYO-281 — 정기 실행이 막히면: 칸마다 기록 · 알림 한 번, 칸은 쓰지 않는다(로그인하면 다음 확인에 돈다)
        import scheduling
        with _Env(FAKE_CODEX_AUTH="out"):
            sg = RadarService(os.path.join(root, "gate-sched"), **kw, engine="codex-cli")
            sg._api_key = lambda: False
            before = n_calls()
            first = sg.run("detect", trigger="schedule")
            again = sg.run("detect", trigger="schedule")
            recs = sg.runs(limit=10)
            now = dt.datetime.now().astimezone()
            check("정기 실행이 엔진 검사에 막힘: 기록 한 번(hold engine) · 알림 한 줄 · codex 0번",
                  first["ok"] is False and first.get("hold") == "engine" and "codex login" in (first.get("notify") or "") and n_calls() == before
                  and len(recs) == 1 and recs[0]["hold"] == "engine", first)
            check("같은 칸의 두 번째 확인은 기록 · 알림 없이 건너뜀", again.get("skipped") == "engine_hold" and len(sg.runs(limit=10)) == 1, again)
            check("막힌 기록은 칸을 쓰지 않는다 — 정기 실행이 계속 차례로 본다", scheduling.due("detect", now, recs) and scheduling.due("revisit", now, recs))
            man = sg.run("detect")
            check("손 실행은 막힐 때마다 기록한다 (사람이 누른 것) · 알림 칸 없음", man.get("hold") == "engine" and "notify" not in man and len(sg.runs(limit=10)) == 2, man)
        with _Env(FAKE_CODEX_AUTH="garbage"):
            # 실제로 돌리면 같은 시험 ADR 사본에 초안이 생겨 아래 detect를 흔든다 — 판정만 본다
            block, note = RadarService(os.path.join(root, "gate-garbage"), **kw, engine="codex-cli")._engine_gate()
            check("실행 앞 엔진 검사: 상태를 못 읽으면 막지 않는다 (잠깐의 실패로 정기 칸을 잃지 않게) — 요약에 한 줄",
                  block is None and (note or "").startswith("엔진 상태를 못 읽었다"), (block, note))
        with _Env(FAKE_CODEX_AUTH="chatgpt"):
            check("실행 앞 엔진 검사: ChatGPT 로그인 → 막지 않고 덧붙이는 줄도 없다",
                  RadarService(os.path.join(root, "gate-ok"), **kw, engine="codex-cli")._engine_gate() == (None, None))

        # detect — 가짜 codex가 스텁 정책으로 거르기 · 초안을 쓰고 MCP 도구를 실제로 부른다 → 승인
        os.environ["RADAR_FAKE_CODEX_FLOW"] = "detect"
        svc = RadarService(os.path.join(root, "app-data"), **kw, engine="codex-cli")
        svc._api_key = lambda: False
        c = TestClient(server.create_app(svc))
        with _Env(ANTHROPIC_API_KEY="sk-ant-fake-key", OPENAI_API_KEY="sk-test-openai"):
            r = c.post("/runs/detect", json={}).json()
        rows = [i for i in c.get("/inbox").json()["items"] if i["kind"] == "detect"]
        check("detect(codex-cli): 입력 주차 · 초안 · 오류 없음 (model_error 0)", r["ok"] and r["mode"] == "real" and "입력 2026-W44" in r["summary"] and len(r["drafts"]) >= 3
              and not any(x.startswith("오류 ") for x in r["summary"]) and "model_errors" not in svc.runs(limit=1)[0], r)
        check("detect(codex-cli): 원격은 그대로 (승인 전 push 0) · 초안은 작업 사본에 미추적", _git(adr_remote, "rev-parse", "main") == base and "docs/adr/" in _git(adr, "status", "--porcelain"))
        u = r.get("usage") or {}
        check("detect(codex-cli): 사용량 — billing subscription · 비용 없음 · 모델 이름은 codex", u.get("billing") == "subscription" and u.get("cost_usd") is None
              and u.get("input_tokens", 0) >= 3000 and str(u.get("model", "")).startswith("codex/"), u)
        calls = [json.loads(x) for x in open(clog, encoding="utf-8").read().splitlines()]
        names = {x["schema_title"] for x in calls}
        check("detect(codex-cli): 거르기 · 초안(· 되살리기) 단계가 모두 codex exec로 돌았다 · 모든 스키마 strict · 키 없음 · 빈 폴더 · read-only",
              {"Triage", "DraftBody"} <= names and all(not x["strict_problems"] and x["sandbox"] == "read-only" and x["cwd_files"] == [] and not any(x["keys"].values()) for x in calls), names)
        enabled = [set(x["mcp"]["enabled_tools"]) for x in calls if x["mcp"]]
        check("detect(codex-cli): MCP 서버는 radar 하나 · 읽기 도구만 (쓰기 도구 없음)", enabled and all(t <= {"snapshot_fetch", "snapshot_search", "repo_grep", "corpus_grep", "read_repo_file"} for t in enabled)
              and all(not any("mcp_servers.other" in a or "mcp_servers.codex" in a for a in x["argv"]) for x in calls), enabled)
        runs_dir = os.path.join(svc.data_dir, "cli-runs")
        check("detect(codex-cli): 판정 폴더(cli-runs)가 데이터 폴더에 남는다 — 판정마다 result.json · events.jsonl", os.path.isdir(runs_dir) and len(os.listdir(runs_dir)) >= 3
              and all(os.path.exists(os.path.join(runs_dir, d, "result.json")) and os.path.exists(os.path.join(runs_dir, d, "events.jsonl")) for d in os.listdir(runs_dir)), os.listdir(runs_dir))
        a = c.post(f"/inbox/{rows[0]['id']}/approve", json={}).json()
        files = _git(adr_remote, "diff-tree", "--no-commit-id", "--name-status", "-r", "main")
        check("detect → 승인(codex-cli): main에 커밋 1개 (새 ADR + 항목 파일, A만) — R9 · R8은 엔진과 무관", a["outcome"] == "written" and _git(adr_remote, "rev-list", "--count", f"{base}..main") == "1"
              and "docs/adr/" in files and ".radar/items/" in files and all(line.startswith("A") for line in files.splitlines()), (a, files))
        adr_text = open(os.path.join(adr, hitl.read_item(svc.ctx(), rows[0]["id"])["write_intent"]["path"]), encoding="utf-8").read()
        check("승인된 ADR의 status는 코드가 박은 proposed 계열 (모델이 정한 값이 아니다)", adr_text.startswith("---\nstatus: proposed") or "status: proposed" in adr_text[:80], adr_text[:120])

        # revisit — 가짜 codex가 revisit 가드가 걸린 MCP 도구(read_repo_file 등)를 실제로 부른다
        os.environ["RADAR_FAKE_CODEX_FLOW"] = "revisit"
        n_before = len(open(clog, encoding="utf-8").read().splitlines())
        rv = c.post("/runs/revisit", json={}).json()
        rc = [json.loads(x) for x in open(clog, encoding="utf-8").read().splitlines()][n_before:]
        check("revisit(codex-cli): 실행 ok · 오류 없음 · 조건 충족이 Inbox로 (엔진이 달라도 판정 흐름은 같다)", rv["ok"] and not any(x.startswith("오류 ") for x in rv["summary"])
              and any(i["kind"] == "revisit" for i in c.get("/inbox").json()["items"]), rv["summary"])
        check("revisit(codex-cli): 판정마다 codex exec · 스키마 Verdict · 가드 달린 MCP 서버(--guard) · 읽은 도구가 기록된다", rc and all(x["schema_title"] == "Verdict" and "--guard" in json.loads(
              next(a for a in x["argv"] if a.startswith("mcp_servers.radar.args=")).split("=", 1)[1]) and x["strict_problems"] == [] for x in rc) and any(x["calls"] for x in rc), rc[:1])
        check("revisit(codex-cli): 사용량 · 실행 기록의 엔진 (HYO-280)", (rv.get("usage") or {}).get("billing") == "subscription" and svc.runs(limit=1)[0]["ok"]
              and svc.runs(limit=1)[0].get("engine") == "codex-cli" and rv.get("engine") == "codex-cli", (rv.get("usage"), rv.get("engine")))

        # 로그인 안 됨 — 모든 판정이 model_error로 끝나도 「새 소식 없음」으로 읽히지 않는다 (HYO-278의 codex 판)
        os.environ.pop("RADAR_FAKE_CODEX_FLOW")
        out = os.path.join(root, "codex-out.json")
        with open(out, "w", encoding="utf-8") as f:
            json.dump({"stderr": "Not logged in. Please run `codex login`", "exit": 1}, f)
        lo = RadarService(os.path.join(root, "lo-data"), **kw, engine="codex-cli")
        head0 = _git(adr_remote, "rev-parse", "main")
        adr_md = lambda: {p: open(p, encoding="utf-8").read() for p in glob.glob(os.path.join(lo.adr_dir, "*.md"))}
        with _Env(RADAR_FAKE_CODEX_APP=out):
            for flow in ("detect", "revisit"):
                for trigger in ("manual", "schedule"):
                    md0 = adr_md()
                    r = lo.run(flow, trigger=trigger)
                    line = " ".join(r["summary"])
                    check(f"{flow}/{trigger}(codex-cli): 로그인 안 됨 → ok false · login_required · 요약이 `codex login`을 말한다 (claude 안내 아님)",
                          r["ok"] is False and (r["error"] or "").startswith("login_required: codex") and "`codex login`" in line and "claude" not in line
                          and "새 초안 없음" not in line and "후보 0건" not in line, (r["error"], r["summary"]))
                    check(f"{flow}/{trigger}(codex-cli): 칸을 쓰지 않는 기록(hold login) · 알림은 정기 실행만",
                          r.get("hold") == "login" and ("`codex login`" in (r.get("notify") or "")) == (trigger == "schedule"), r)
                    if flow == "revisit":
                        # HYO-281 — 예전에는 실패로 바꾸기 전에 「확인함(undetermined)」 기록을 커밋 · push했다 (반쯤 커밋)
                        check(f"revisit/{trigger}(codex-cli): 로그인 오류로 끝나면 기록 칸을 쓰지 않는다(쓰기 전에 판정) — ADR 파일이 실행 전 글 그대로 · 알림 없음",
                              adr_md() == md0 and r["alerts"] == [] and any("쓰지 않았다" in x for x in r["summary"]), r["summary"])
            rec = lo.runs(limit=1)[0]
            check("실행 기록에도 실패로 남는다 (codex)", rec["ok"] is False and rec["error"].startswith("login_required: codex"), rec)
            check("로그인 오류로 끝난 revisit은 기록 커밋 · push가 없다 (원격 main 그대로)", _git(adr_remote, "rev-parse", "main") == head0)
            import scheduling
            now = dt.datetime.now().astimezone()
            recs = lo.runs(limit=10)
            check(f"로그인 오류 기록은 {scheduling.LOGIN_RETRY_MAX}번째부터 칸을 쓴 것으로 센다 (엔진 검사를 지나고도 계속 실패하면 5분마다 돌지 않게)",
                  not scheduling.due("revisit", now, recs) and scheduling.due("revisit", now, recs[:1]), [(x["flow"], x["trigger"], x.get("hold")) for x in recs])
        # 대조: 로그인과 무관한 모델 실패는 그대로 ok (예전 규칙)
        fail = os.path.join(root, "codex-fail.json")
        with open(fail, "w", encoding="utf-8") as f:
            json.dump({"turn_failed": "context length exceeded"}, f)
        with _Env(RADAR_FAKE_CODEX_APP=fail):
            r = RadarService(os.path.join(root, "lo2-data"), **kw, engine="codex-cli").run("revisit")
            check("대조(codex-cli): 로그인과 무관한 모델 실패는 지금처럼 ok · model_error로 센다", r["ok"] and r["error"] is None and any(x.startswith("오류 ") and "model_error" in x for x in r["summary"]), r["summary"])


def _adr247(title, tech, use, repo, comp, *, status="proposed", date="2026-11-20", evidence="release_note", extra=""):
    """HYO-247 시나리오용 제안 ADR 글 — 재검토 조건은 `extra`(frontmatter 줄들)로."""
    return (f"---\nstatus: {status}\ndate: '{date}'\ntechnology: {tech}\nuse: {use}\naffected:\n- repo: {repo}\n  component: {comp}\n"
            f"evidence:\n- url: github.example/{tech}/releases\n  source_type: {evidence}\n{extra or 'revisit_when: []'}\n---\n# {title}\n\n"
            f"## Context and Problem Statement\n[예시]\n\n## Decision Outcome\n제안.\n\n## Research Note\n- 재검토 조건 없음: 대응 작업\n")


WATCH_COND = ("revisit_when:\n- id: c1\n  check_type: web\n  condition: 새 릴리스가 나온다\n  source_hint: github.example/langchain/releases\n"
              "  basis: 새 릴리스가 나온다\n  watch: always\n- id: c2\n  check_type: web\n  condition: 폐기된다\n"
              "  source_hint: github.example/langchain/releases\n  basis: 폐기된다\n  watch: always")


def scenario_hyo247(tmp):
    """HYO-247 — Decisions 「제안」 정리: 추천 status(코드 규칙 5개 · 스텁 실험은 근거가 아니다) · 남은 일 · status PR 만들기.
    스텁은 PR을 내지 않고(stub: true, ADR 무변경) · 이유 없음/대체됨의 번호 없음은 400 · 이미 정리된 ADR은 409 ·
    실사용은 한 번에 브랜치 1개 · 커밋 1개 · PR 1개(여러 건을 한 PR로) — origin/main 위, 작업 사본 무변경 · 대체됨은 watch: always를 뗀다 ·
    validate가 실패하면 아무것도 push하지 않는다."""
    print("\n— HYO-247: 제안 정리 (추천 status · status PR) —")
    from radar import script as stub_scripts
    from radar.stub_model import StubChat

    # 1. 스텁 — PR 없음, ADR 무변경
    data = os.path.join(tmp, "data247")
    devdata.seed(data)
    devdata.ensure_experiment(data)
    svc = RadarService(data)
    c = TestClient(server.create_app(svc))
    tree = _tree_hash(svc.adr_dir)
    pr = c.get("/decisions/proposals").json()
    check("제안 목록: proposed만 (스텁 예시 0006) · 대체 후보는 모든 ADR", [p["id"] for p in pr["items"]] == ["0006"] and len(pr["replacements"]) == 6, pr["items"])
    p6 = pr["items"][0]
    check("제안: 날짜에서 며칠 · 추천 없음(제안 유지) · 남은 일 = 실험 안 해 봄", p6["age_days"] is not None and p6["recommendation"] is None
          and p6["todo"] == "실험 안 해 봄" and p6["last_experiment"] is None, p6)
    ok = {"adr": "0006", "status": "adopted", "reason": "고정 버전이 이미 그 버전이다"}
    r = c.post("/decisions/status-pr", json={"changes": [ok]})
    j = r.json()
    check("스텁: PR을 내지 않는다 — stub true · 브랜치 · PR 없음 · 하려던 변경만", r.status_code == 200 and j["stub"] is True and j["branch"] is None
          and j["pr_url"] is None and j["changes"][0]["status"] == "adopted" and j["title"].startswith("status: 0006 채택"), r.text[:300])
    check("스텁: ADR 파일은 그대로 (R8)", _tree_hash(svc.adr_dir) == tree)
    check("스텁: 행동 로그 status_pr(stub)", any(e["event"] == "status_pr" and e["detail"].get("stub") for e in events(svc)))
    for body, code, frag in (({"changes": [{**ok, "reason": ""}]}, 400, "이유"), ({"changes": [{**ok, "reason": "  "}]}, 400, "이유"),
                             ({"changes": [{**ok, "reason": "두 줄\n이에요"}]}, 400, "한 줄"),
                             ({"changes": [{**ok, "status": "superseded"}]}, 400, "대체한 결정 번호"),
                             ({"changes": [{**ok, "replaced_by": "0001"}]}, 400, "대체됨일 때만"),
                             ({"changes": [{**ok, "status": "superseded", "replaced_by": "0006"}]}, 400, "자기 자신"),
                             ({"changes": [ok, ok]}, 400, "두 번"), ({"changes": []}, 422, None),
                             ({"changes": [{**ok, "adr": "0001"}]}, 409, "이미 hold"), ({"changes": [{**ok, "adr": "9999"}]}, 404, None),
                             ({"changes": [{**ok, "status": "proposed"}]}, 422, None)):
        r = c.post("/decisions/status-pr", json=body)
        check(f"스텁: 잘못된 요청 {code} — {frag or body['changes'][:1]}", r.status_code == code and (frag is None or frag in r.text), r.text[:200])
    check("스텁: 거부된 요청은 ADR을 안 건드린다", _tree_hash(svc.adr_dir) == tree)

    # 2. 실사용 — 임시 git repo + 로컬 bare remote, gh는 대역
    with _Env(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", RADAR_REVIEW=None):
        root = os.path.join(tmp, "hyo247")
        os.makedirs(root)
        adr_remote, adr, base, snaps = _real_repos(root)
        human = os.path.join(root, "human")
        _clone(adr_remote, human)
        d = os.path.join(human, "docs", "adr")
        files = {
            "0006-pydantic.md": _adr247("pydantic 2.12.3 대응", "pydantic", "의존성 릴리스 2.12.3 대응 (security)", "medical-mate", "chat-api"),
            "0007-langchain.md": _adr247("langchain 1.5.0 대응", "langchain", "의존성 릴리스 1.5.0 대응", "medical-mate", "chat-api", extra=WATCH_COND),
            "0008-fineprint.md": _adr247("fineprint 쪽 소식", "llama.cpp", "추론 엔진", "fineprint", "infer"),
            "0009-embed.md": _adr247("새 임베딩 후보", "acme/embed-x", "검색 임베딩 후보", "medical-mate", "chat-api"),
            "0010-plain.md": _adr247("그냥 제안", "foo", "어떤 용도", "finance-verifier", "verifier"),
            "0011-bad.md": _adr247("검사가 깨지는 제안", "bar", "다른 용도", "finance-verifier", "verifier", evidence="community"),
        }
        for n, t in files.items():
            open(os.path.join(d, n), "w", encoding="utf-8", newline="\n").write(t)
        open(os.path.join(human, "radar-checks.json"), "w", encoding="utf-8").write(json.dumps(devdata.EXPERIMENT_CHECKS))
        open(os.path.join(human, "radar-slots.yaml"), "w", encoding="utf-8").write(
            "slots:\n- id: retrieval-dense\n  repo: medical-mate\n  component: [chat-api]\n")
        _git(human, "add", "-A")
        _git(human, "commit", "-q", "-m", "제안 6건")
        _git(human, "push", "-q", "origin", "main")
        _git(adr, "pull", "-q", "--ff-only")
        main_head = _git(adr_remote, "rev-parse", "main")
        req = os.path.join(root, "medical-mate", "requirements.txt")
        req_old = open(req, encoding="utf-8").read()
        svc =RadarService(os.path.join(root, "data"), app_mode="real", real_adr=adr, snapshot_repo=snaps, engine="api",
                           chat_factory=lambda flow: StubChat(script=stub_scripts.detect_script(), flow=flow))
        gh = svc._gh_client = _FakeGh(adr_remote, human)
        c = TestClient(server.create_app(svc))

        def exp(adr_id, verdict, ok, stub, recipe="dependency", at="2026-11-21T10:00:00+09:00"):
            row = {"adr": adr_id, "recipe": recipe, "label": "x", "at": at, "seconds": 1.0, "verdict": verdict, "verdict_text": verdict, "ok": ok,
                   "summary": "x", "report_md": None, "export": None, "stub": stub}
            open(os.path.join(svc.data_dir, service.EXPERIMENTS_FILE), "a", encoding="utf-8").write(json.dumps(row, ensure_ascii=False) + "\n")

        def recs():
            return {p["id"]: p for p in c.get("/decisions/proposals").json()["items"]}
        p = recs()
        check("제안 목록: proposed 6건", sorted(p) == ["0006", "0007", "0008", "0009", "0010", "0011"], sorted(p))
        rec = {k: (v["recommendation"] or {}).get("status") for k, v in p.items()}
        check("추천 규칙 1: affected repo가 감시 대상에 없다 → rejected", rec["0008"] == "rejected" and "감시 대상" in p["0008"]["recommendation"]["reason"], p["0008"])
        check("추천 규칙 2: 고정 줄 없음(의존성을 뺐다) → superseded · 대체한 결정은 사람이 고른다",
              rec["0007"] == "superseded" and "고정 줄이 없다" in p["0007"]["recommendation"]["reason"], p["0007"])
        check("추천: 실험 안 해 봄 → 추천 없음 · 남은 일 = 실험 안 해 봄", rec["0006"] is None and p["0006"]["todo"] == "실험 안 해 봄", p["0006"])
        open(req, "w", encoding="utf-8", newline="\n").write(req_old.replace("pydantic==2.12.0", "pydantic==2.12.3"))  # 이제 고정 버전이 이미 2.12.3
        exp("0006", "pass", True, stub=True)
        p = recs()
        check("추천: 스텁 실험(흉내)은 근거가 아니다 · 마지막 실험은 stub으로 보인다", p["0006"]["recommendation"] is None and p["0006"]["last_experiment"]["stub"] is True, p["0006"])
        exp("0006", "pass", True, stub=False, at="2026-11-21T11:00:00+09:00")
        p = recs()
        check("추천 규칙 3: 실험 통과 + 고정 버전이 이미 그 버전 → adopted · 남은 일 없음",
              p["0006"]["recommendation"]["status"] == "adopted" and "2.12.3" in p["0006"]["recommendation"]["reason"] and p["0006"]["todo"] is None, p["0006"])
        req_text = open(req, encoding="utf-8").read()
        open(req, "w", encoding="utf-8", newline="\n").write(req_old)
        p = recs()
        check("추천: 고정 버전이 아직 옛것이면 adopted가 아니다 · 남은 일 = 올리는 PR", p["0006"]["recommendation"] is None and "고정 버전이 아직 2.12.0" in (p["0006"]["todo"] or ""), p["0006"])
        open(req, "w", encoding="utf-8", newline="\n").write(req_old.replace("pydantic==2.12.0", "pydantic==2.12.3"))
        check("추천 규칙 4: 모델 후보는 실험 전엔 추천 없음", rec["0009"] is None, p["0009"])
        exp("0009", "indistinguishable", False, stub=False, recipe="embedding")
        exp("0010", "pass", True, stub=False)
        p = recs()
        check("추천 규칙 4: 모델 후보 + 실험 「안 바꿈」 → hold", p["0009"]["recommendation"]["status"] == "hold" and p["0009"]["last_experiment"]["verdict"] == "indistinguishable", p["0009"])
        check("추천 규칙 5: 그 밖은 추천 없음 · 남은 일 = 레시피 없음", p["0010"]["recommendation"] is None and "레시피가 없어요" in p["0010"]["todo"], p["0010"])

        # 한 PR에 여러 건 — 채택 · 대체됨(watch 뗌) · 기각
        wc = _tree_hash(adr)
        body = {"changes": [{"adr": "0006", "status": "adopted", "reason": "2.12.3으로 올렸고 실험이 통과했다"},
                            {"adr": "0007", "status": "superseded", "replaced_by": "0003", "reason": "langchain을 걷어냈다"},
                            {"adr": "0008", "status": "rejected", "reason": "fineprint는 감시 대상이 아니다"}]}
        r = c.post("/decisions/status-pr", json=body)
        j = r.json()
        check("실사용: 한 번에 PR 하나 (번호 · 링크 · 브랜치)", r.status_code == 200 and j["stub"] is False and j["pr_number"] == 1 and j["pr_url"] and len(gh.prs) == 1
              and j["branch"] == gh.prs[1]["branch"] and j["branch"].startswith("status/") and len(j["changes"]) == 3, r.text[:400])
        br = j["branch"]
        heads = _git(adr_remote, "branch", "--format=%(refname:short)").split()
        diff = _git(adr_remote, "diff-tree", "--no-commit-id", "--name-status", "-r", br)
        check("실사용: 브랜치 = origin/main 위 커밋 1개 · 고친 ADR 셋(M)만 · main은 그대로",
              sorted(heads) == sorted(["main", br]) and _git(adr_remote, "rev-parse", f"{br}~1") == main_head and _git(adr_remote, "rev-parse", "main") == main_head
              and sorted(diff.splitlines()) == ["M\tdocs/adr/0006-pydantic.md", "M\tdocs/adr/0007-langchain.md", "M\tdocs/adr/0008-fineprint.md"], (heads, diff))
        check("실사용: 작업 사본 무변경 (HEAD · 스테이징 · 파일)", _git(adr, "rev-parse", "HEAD") == main_head and not _git(adr, "status", "--porcelain") and _tree_hash(adr) == wc)
        t6, t7, t8 = (_git(adr_remote, "show", f"{br}:docs/adr/{n}") for n in ("0006-pydantic.md", "0007-langchain.md", "0008-fineprint.md"))
        today = dt.date.today().isoformat()
        check("실사용: status만 바뀌고 제목 아래 메모 한 줄 (날짜 · 라벨 · 사용자 결정 · 이유)",
              "status: adopted" in t6 and f"> {today} 채택 — 사용자 결정. 2.12.3으로 올렸고 실험이 통과했다" in t6 and "status: rejected" in t8
              and f"> {today} 기각 — 사용자 결정. fineprint는 감시 대상이 아니다" in t8 and t6.count("status:") == 1, t6[:300])
        check("실사용: 대체됨 = 대체한 결정 번호 · 제목 + watch: always를 뗀다", "status: superseded" in t7 and "watch:" not in t7
              and f"> {today} 대체됨 — 0003(Bedrock Guardrails를 PII masking에 쓸지)이 대체한다. 사용자 결정. langchain을 걷어냈다" in t7
              and "id: c1" in t7 and "id: c2" in t7 and "watch: always" in files["0007-langchain.md"], t7[:500])
        check("실사용: PR 제목 · 본문 머리 메모 한 줄 · 이유 목록", gh.prs[1]["title"].startswith("status: 제안 3건 정리 — 0006 채택 · 0007 대체됨 · 0008 기각")
              and gh.prs[1]["body"].splitlines()[0].startswith("Decision Radar 앱에서 사람이 고른 status") and "langchain을 걷어냈다" in gh.prs[1]["body"], gh.prs[1])
        check("실사용: 행동 로그 status_pr(PR 번호)", any(e["event"] == "status_pr" and e["detail"].get("pr") == 1 for e in events(svc)))
        # 사람이 PR을 merge하면 목록에서 빠진다 (작업 사본이 따라잡은 뒤)
        gh.merge(1)
        _git(adr, "pull", "-q", "--ff-only")
        check("merge 뒤: 제안 목록에서 빠진다 (정리됨)", sorted(recs()) == ["0009", "0010", "0011"], sorted(recs()))

        # 같은 ADR을 또 — 원격 main이 이미 정리했으면 409 (작업 사본이 뒤처졌어도 원격 글로 본다)
        r = c.post("/decisions/status-pr", json={"changes": [{"adr": "0006", "status": "rejected", "reason": "또"}]})
        check("실사용: 이미 정리된 ADR은 409 · PR 안 만든다", r.status_code == 409 and "이미 adopted" in r.text and len(gh.prs) == 1, r.text[:200])

        # validate 실패 — 아무것도 push하지 않는다
        before = (_git(adr_remote, "branch", "--format=%(refname:short)"), len(gh.prs))
        r = c.post("/decisions/status-pr", json={"changes": [{"adr": "0010", "status": "hold", "reason": "고른다"},
                                                              {"adr": "0011", "status": "hold", "reason": "evidence에 community가 있다"}]})
        check("validate 실패 → 409 · 이유에 파일과 오류 · 브랜치 · PR 0", r.status_code == 409 and "validate" in r.text and "0011-bad.md" in r.text and "community" in r.text
              and (_git(adr_remote, "branch", "--format=%(refname:short)"), len(gh.prs)) == before and "0010-plain.md:" not in r.text, r.text[:300])
        # gh가 PR을 못 열면 — 브랜치는 이미 push됐다는 것을 이유에 적는다
        orig_create = gh.create
        gh.create = lambda *a, **k: (_ for _ in ()).throw(service.ExportRefused("gh pr create exit 1"))
        r = c.post("/decisions/status-pr", json={"changes": [{"adr": "0010", "status": "hold", "reason": "나중에"}]})
        gh.create = orig_create
        check("gh 실패: 409 · 브랜치는 push했다고 알린다", r.status_code == 409 and "push했지만 PR을 못 열었어요" in r.text, r.text[:300])
        r = c.post("/decisions/status-pr", json={"changes": [{"adr": "0010", "status": "hold", "reason": "나중에"}]})
        check("같은 날 같은 ADR을 다시 내면 시각을 붙인 새 브랜치로 (덮어쓰지 않는다)", r.status_code == 200 and r.json()["branch"].startswith(f"status/{today.replace('-', '')}-0010-")
              and r.json()["pr_number"] == 2, r.text[:300])


USAGE_SCREEN = """\
Settings Status   Config   Usage   Stats
Current session
████████████████████████▌                         49%used
Resets 9:20pm (Asia/Seoul)
Current week (all models)
██████████████                                    28%used
Resets Dec 9 at 4am (Asia/Seoul)

Session
Usage:0input,0output,0cacheread,0cachewrite
"""

FAKE_CLAUDE_USAGE = '''\
import os, sys, time
# 가짜 claude — 폴더 신뢰 창 → 「Yes」(아래 화살표 + 엔터)를 받아야 계속, 아니면 「No, exit」로 끝난다 → `/usage` + 엔터에 화면
log = os.environ.get("FAKE_USAGE_LOG")
if log:
    open(log, "w").write(os.getcwd() + "\\n" + ("KEY" if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN") else "nokey") + "\\n" + " ".join(sys.argv[1:]))
screen = os.environ["FAKE_USAGE_SCREEN"]
def say(s):
    sys.stdout.write(s)
    sys.stdout.flush()
say("\\x1b[2J Accessing workspace:\\n\\n Quick safety check: Is this a project you created or one you trust?\\n \\u276f No, exit\\n   Yes, I trust this folder\\n Enter to confirm\\n")
first = sys.stdin.readline()
if "\\x1b[B" not in first:
    say("Claude Code didn't start because this folder isn't trusted.\\n")
    sys.exit(1)
say("\\x1b[1mWelcome\\x1b[0m\\n> ")
cmd = sys.stdin.readline()
if "/usage" in cmd:
    say(open(screen, encoding="utf-8").read())
time.sleep(60)
'''

FAKE_CODEX_USAGE = '''\
import json, os, sys
if sys.argv[1:2] != ["app-server"]:
    sys.exit(2)
mode = os.environ.get("FAKE_CODEX_MODE", "ok")
for line in sys.stdin:
    m = json.loads(line)
    if m.get("method") == "initialize":
        assert m["params"]["clientInfo"]["name"] == "decision-radar"
        print(json.dumps({"id": m["id"], "result": {"userAgent": "fake"}}), flush=True)
    elif m.get("method") == "account/rateLimits/read":
        if mode == "error":
            print(json.dumps({"id": m["id"], "error": {"code": -32000, "message": "not logged in"}}), flush=True)
        else:
            w = lambda p, mins, at: {"usedPercent": p, "windowDurationMins": mins, "resetsAt": at}
            print(json.dumps({"id": m["id"], "result": {"rateLimits": {"limitId": "codex", "primary": w(12, 300, 1796565627), "secondary": w(34.5, 10080, 1797133287),
                                                                        "planType": "plus"}, "accountId": "secret-account-id"}}), flush=True)
'''


def scenario_hyo271_usage(tmp):
    """HYO-271: 구독 사용량 — 파서 · 가짜 claude(PTY)/codex로 GET /usage · 캐시 · stale · 엔진 · 실행 뒤 갱신 (모델 호출 0)."""
    print("\n— HYO-271: 구독 사용량 —")
    import threading
    import time
    import usage_status as us
    from jobs import Jobs
    root = os.path.join(tmp, "usage")
    os.makedirs(root)

    # 1. 파서
    p = us.parse_claude_usage(USAGE_SCREEN)
    check("파서: 세션 49% · 리셋 · 주간 28% · 리셋", p["five_hour"]["used_percent"] == 49 and p["five_hour"]["resets_text"] == "9:20pm (Asia/Seoul)"
          and p["weekly"]["used_percent"] == 28 and p["weekly"]["resets_text"] == "Dec 9 at 4am (Asia/Seoul)", p)
    squeezed = "\n".join(l.replace(" ", "") if i else l for i, l in enumerate(USAGE_SCREEN.splitlines()))
    p = us.parse_claude_usage(squeezed)
    check("파서: 공백이 다 빠진 화면도 읽고 리셋 문구 공백을 되돌린다", p["five_hour"]["used_percent"] == 49 and p["weekly"]["used_percent"] == 28
          and p["weekly"]["resets_text"] == "Dec 9 at 4am (Asia/Seoul)" and p["five_hour"]["resets_text"] == "9:20pm (Asia/Seoul)", p)
    ansi = "\x1b[2J\x1b[1mCurrent\x1b[1Csession\x1b[0m\n\x1b[32m████\x1b[0m 61.5% used\nResets 1am (Asia/Seoul)\n"
    check("파서: ANSI · 커서 오른쪽 이동 · 소수점 · 주간 없음", us.parse_claude_usage(ansi) == {"five_hour": {"used_percent": 61.5, "resets_at": None, "resets_text": "1am (Asia/Seoul)", "window_minutes": 300}})
    two = USAGE_SCREEN.replace("49%", "10%") + "\n" + USAGE_SCREEN.replace("49%", "77%")
    check("파서: 화면이 다시 그려졌으면 마지막 것을 읽는다", us.parse_claude_usage(two)["five_hour"]["used_percent"] == 77)
    for junk in ("", "hello\nworld", "Current session\nno numbers here\n"):
        try:
            us.parse_claude_usage(junk)
            ok = False
        except ValueError:
            ok = True
        check(f"파서: 못 읽는 화면은 오류 ({junk[:18]!r})", ok)
    check("신뢰 창 감지: 공백이 빠져도", us._trust_dialog("Quicksafetycheck:Isthisaprojectyoucreatedoroneyoutrust?") and not us._trust_dialog("Welcome"))

    # 2. 가짜 claude(PTY) 끝에서 끝 — GET /usage
    if sys.platform != "win32":
        fake = os.path.join(root, "fake_claude_usage.py")
        open(fake, "w", encoding="utf-8").write(FAKE_CLAUDE_USAGE)
        screen = os.path.join(root, "screen.txt")
        open(screen, "w", encoding="utf-8").write(USAGE_SCREEN)
        log = os.path.join(root, "claude-run.log")
        saved_steps = dict(us.PTY_STEPS)
        us.PTY_STEPS.update(trust_wait=8.0, quiet=0.5, after_type=0.3, read=6.0, settle=0.4)
        data = os.path.join(root, "data")
        try:
            with _Env(RADAR_CLAUDE_BIN=fake, FAKE_USAGE_SCREEN=screen, FAKE_USAGE_LOG=log, ANTHROPIC_API_KEY="sk-must-not-leak"):
                svc = RadarService(data)
                svc.engine = "claude-cli"
                c = TestClient(server.create_app(svc))
                u0 = c.get("/usage").json()
                check("사용량: 읽기 전에는 값 없음 · 읽을 수 있는 엔진", u0["supported"] and u0["five_hour"] is None and u0["fetched_at"] is None and u0["engine"] == "claude-cli", u0)
                t0 = time.time()
                r = c.post("/usage/refresh")
                check("refresh 요청은 바로 돌아온다 (백그라운드)", r.status_code == 200 and r.json()["started"] and time.time() - t0 < 1.5, r.text)
                _wait_usage(svc)
                u = c.get("/usage").json()
                check("사용량(claude): 5시간 49% · 주간 28% · 리셋 문구 · 출처", u["five_hour"]["used_percent"] == 49 and u["weekly"]["used_percent"] == 28
                      and u["five_hour"]["resets_text"] == "9:20pm (Asia/Seoul)" and u["source"] == "claude-usage-screen" and not u["error"] and not u["stale"], u)
                lines = open(log, encoding="utf-8").read().splitlines()
                check("전용 폴더에서 열었다 · API 키는 지웠다 · 도구 · 설정 · MCP를 끄고 열었다", os.path.realpath(lines[0]) == os.path.realpath(os.path.join(data, us.PROBE_DIR))
                      and lines[1] == "nokey" and "--strict-mcp-config" in lines[2] and "--tools" in lines[2], lines)
                check("캐시 파일 <data>/usage.json (이메일 칸 없음)", os.path.exists(os.path.join(data, us.USAGE_FILE))
                      and "email" not in open(os.path.join(data, us.USAGE_FILE), encoding="utf-8").read().lower())
                svc2 = RadarService(data)  # 다시 시작 — 마지막 값이 바로 보인다
                svc2.engine = "claude-cli"
                u2 = TestClient(server.create_app(svc2)).get("/usage").json()
                check("재시작 뒤에도 마지막 값이 바로 보임", u2["five_hour"]["used_percent"] == 49 and u2["fetched_at"] == u["fetched_at"] and u2["stale_seconds"] is not None, u2)
                svc2.engine = "codex-cli"
                check("엔진이 바뀌면 다른 엔진의 캐시는 보이지 않는다", svc2.usage.snapshot()["five_hour"] is None)
                # 실패 → 이전 값은 stale로 남는다
                with _Env(RADAR_CLAUDE_BIN=os.path.join(root, "no-such-claude")):
                    svc.usage.refresh()
                u = c.get("/usage").json()
                check("읽기 실패: 이유 · 이전 값 유지 · stale", u["error"] and "claude" in u["error"] and u["five_hour"]["used_percent"] == 49 and u["stale"], u)
                # 못 읽는 화면(구조가 바뀜) → 오류 문구
                open(screen, "w", encoding="utf-8").write("totally different screen\n")
                svc.usage.refresh()
                u = c.get("/usage").json()
                check("화면이 바뀌어 못 읽음: 오류 · 이전 값 stale", u["error"] and u["stale"] and u["five_hour"]["used_percent"] == 49, u)
                # 낡은 값 — 45분이 넘으면 stale
                open(screen, "w", encoding="utf-8").write(USAGE_SCREEN)
                svc.usage.refresh()
                check("다시 읽으면 오류 지움 · stale 아님", not c.get("/usage").json()["error"] and not c.get("/usage").json()["stale"])
                svc.usage.state["fetched_ts"] -= us.STALE_AFTER + 60
                check("45분 넘은 값은 stale", svc.usage.snapshot()["stale"] and svc.usage.snapshot()["stale_seconds"] > us.STALE_AFTER)
            # Windows는 PTY가 없다
            real_platform = sys.platform
            sys.platform = "win32"
            try:
                us.read_claude(fake, os.path.join(root, "probe-win"))
                msg = ""
            except RuntimeError as e:
                msg = str(e)
            finally:
                sys.platform = real_platform
            check("Windows: PTY를 못 써서 이유를 돌려준다", "Windows" in msg, msg)
        finally:
            us.PTY_STEPS.clear()
            us.PTY_STEPS.update(saved_steps)

    # 3. 가짜 codex — app-server JSON-RPC
    fakex = os.path.join(root, "fake_codex_usage.py")
    open(fakex, "w", encoding="utf-8").write(FAKE_CODEX_USAGE)
    svc = RadarService(os.path.join(root, "data-codex"))
    svc.engine = "codex-cli"
    c = TestClient(server.create_app(svc))
    with _Env(RADAR_CODEX_BIN=fakex, FAKE_CODEX_MODE="ok"):
        svc.usage.refresh()
        u = c.get("/usage").json()
        check("사용량(codex): 5시간 12% · 주간 34.5% · 리셋 ISO · 요금제 · 출처", u["five_hour"]["used_percent"] == 12 and u["weekly"]["used_percent"] == 34.5
              and u["five_hour"]["resets_at"].startswith("2026-12-06T14:00:27") and u["weekly"]["window_minutes"] == 10080 and u["plan"] == "plus"
              and u["source"] == "codex-app-server" and not u["error"], u)
        check("codex: 계정 id는 응답 · 캐시 어디에도 없다", "secret-account-id" not in json.dumps(u) and "secret-account-id" not in open(svc.usage.path, encoding="utf-8").read())
    with _Env(RADAR_CODEX_BIN=fakex, FAKE_CODEX_MODE="error"):
        svc.usage.refresh()
        u = c.get("/usage").json()
        check("codex 오류 응답: 이유 · 이전 값 stale", u["error"] and "not logged in" in u["error"] and u["five_hour"]["used_percent"] == 12 and u["stale"], u)
    with _Env(RADAR_CODEX_BIN=os.path.join(root, "no-such-codex")):
        svc.usage.refresh()
        check("codex 없음: 이유", "codex" in c.get("/usage").json()["error"])
    w = us.parse_codex_limits({"rateLimits": {"primary": {"usedPercent": 5, "windowDurationMins": 10080, "resetsAt": 1}, "secondary": {"usedPercent": 9, "windowDurationMins": 300, "resetsAt": 2}}})
    check("codex: 창 길이로 짝짓는다 (primary가 주간이어도)", w["weekly"]["used_percent"] == 5 and w["five_hour"]["used_percent"] == 9, w)

    # 4. 엔진별 — api · 스텁은 읽지 않는다
    calls = []
    svc = RadarService(os.path.join(root, "data-engine"))
    svc.usage.reader_claude = lambda *a, **k: calls.append("claude") or {"five_hour": {"used_percent": 1, "resets_at": None, "resets_text": None, "window_minutes": 300}, "weekly": None}
    svc.usage.reader_codex = lambda *a, **k: calls.append("codex") or {"five_hour": None, "weekly": {"used_percent": 2, "resets_at": None, "resets_text": None, "window_minutes": 10080}, "plan": None}
    c = TestClient(server.create_app(svc))
    u = c.get("/usage").json()
    check("스텁: 엔진 null · 읽지 않음", u["engine"] is None and not u["supported"] and u["five_hour"] is None and u["note"] is None, u)
    svc.engine = "api"
    u = c.get("/usage").json()
    check("api 엔진: 「사용량 정보 없음」 한 줄 · 리더를 부르지 않는다", u["engine"] == "api" and not u["supported"] and "API 키" in u["note"]
          and c.post("/usage/refresh").json()["started"] is False and calls == [], (u, calls))
    svc.engine = "claude-cli"
    svc.usage.refresh()
    svc.engine = "codex-cli"
    svc.usage.refresh()
    check("엔진 선택: claude-cli → claude 리더 · codex-cli → codex 리더", calls == ["claude", "codex"], calls)

    # 5. 한 번에 하나 — 겹치면 끝난 뒤 한 번 더
    gate, started, runs = threading.Event(), threading.Event(), []

    def slow(*a, **k):
        runs.append(1)
        started.set()
        gate.wait(5)
        return {"five_hour": {"used_percent": len(runs), "resets_at": None, "resets_text": None, "window_minutes": 300}, "weekly": None}

    svc.engine = "claude-cli"
    svc.usage.reader_claude = slow
    check("refresh_async: 시작", svc.usage.refresh_async() is True)
    started.wait(3)
    svc.usage.refresh_async()
    svc.usage.refresh_async()
    check("읽는 중에는 snapshot이 refreshing · 동시에 둘이 돌지 않는다", c.get("/usage").json()["refreshing"] and len(runs) == 1, runs)
    gate.set()
    _wait_usage(svc)
    check("겹친 요청은 끝난 뒤 한 번만 더 (총 2번)", len(runs) == 2 and not c.get("/usage").json()["refreshing"], runs)

    # 6. 실행 뒤 갱신 — start() 전에는 자동 갱신 없음, 켠 뒤에는 작업이 끝날 때마다
    svc = RadarService(os.path.join(root, "data-after"))
    seen = []
    svc.usage.reader_claude = lambda *a, **k: seen.append(1) or {"five_hour": {"used_percent": 7, "resets_at": None, "resets_text": None, "window_minutes": 300}, "weekly": None}
    svc.engine = "claude-cli"
    jobs = Jobs(svc, start=False)
    jobs.submit("detect")
    jobs.run_one(*jobs.q.get_nowait())
    _wait_usage(svc)
    check("자동 갱신 꺼짐(start 전): 작업이 끝나도 읽지 않는다", seen == [], seen)
    svc.usage.enabled = True  # start()와 같다 — 주기 스레드는 따로 띄우지 않는다
    jobs.submit("revisit")
    jobs.run_one(*jobs.q.get_nowait())
    _wait_usage(svc)
    check("작업(revisit)이 끝나면 사용량을 다시 읽는다", seen == [1] and svc.usage.snapshot()["five_hour"]["used_percent"] == 7, seen)
    import scheduling
    sched = scheduling.Scheduler(svc)
    orig_run, orig_due = svc.run, scheduling.due
    svc.run = lambda flow, trigger="manual": {"ok": True}
    scheduling.due = lambda flow, now, runs: flow == "detect"
    try:
        sched.tick()
    finally:
        svc.run, scheduling.due = orig_run, orig_due
    _wait_usage(svc)
    check("정기 실행이 끝나도 다시 읽는다", len(seen) == 2, seen)


def _wait_usage(svc, timeout=40):
    """백그라운드 읽기가 끝날 때까지 (예약된 한 번 더 포함)."""
    import time
    end = time.time() + timeout
    time.sleep(0.05)
    while time.time() < end and svc.usage.busy:
        time.sleep(0.05)
    time.sleep(0.05)
    while time.time() < end and svc.usage.busy:
        time.sleep(0.05)


if __name__ == "__main__":
    sys.exit(main())
