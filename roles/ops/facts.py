"""파이프라인 운영 역할 — 사실 모으기 (HYO-306 1단계). 코드만, 모델 없음. 설계 docs/design/role-ops.md.

  python -m roles.ops.facts --week 2026-W50 [--out facts.json] [--snapshots ../radar-snapshots] [--last-weekly collector/out/last-weekly.json] [--data-dir ~/.decision-radar]

한 주의 운영 사실을 `facts.json` 하나로 모은다 — 모델은 이 파일만 읽고 보고서를 쓴다(규율 1: 무엇이 이상한지의 후보 `flags`도 여기서 코드가 만든다).
읽기만 한다: radar-snapshots 파일 · 사슬 요약(last-weekly.json) · 앱 실행 기록(DB `radar.runs` 읽기 또는 runs.jsonl). 아무것도 쓰지 않는다(--out만).

facts.json 모양
  sources   {출처 id: {kind, where, present}} — 보고서가 인용할 수 있는 출처. 사실마다 `src`로 붙는다
  chain · source_health · app_runs · legal · regulation   섹션마다 {src, available, …}
  compare   지난 주와 비교할 숫자 [{id, label, this, prev, delta, src}] — 보고서는 직접 계산하지 않고 여기 것만 쓴다
  flags     코드가 잡은 「사람이 볼 것」 후보 [{id, level, section, text, src}] — level: fault(고장) · gap(확인 못 함) · note(알림)
            fault · gap은 보고서의 「사람이 볼 것」에 빠지면 검사(check_report)가 실패시킨다

DB가 꺼져 있으면 조용히 0건을 내지 않는다 — `app_runs.state = "db_off"` · 「DB 꺼짐 — 앱을 켠 뒤 다시」를 사실로 남기고 gap 깃발을 세운다(규율 3).
"""
import argparse
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
WEEK_RE = re.compile(r"^(\d{4})-W(\d{2})$")
DB_OFF = "DB 꺼짐 — 앱을 켠 뒤 다시"
KEEP_SUMMARY = 6      # 실행 요약 줄 수 · 줄 길이 (보고서 입력이 커지지 않게)
KEEP_LINE = 200
KEEP_LIST = 10


def _load(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _cut(s, n=KEEP_LINE):
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[:n - 1] + "…"


def week_bounds(week, tz=None):
    """ISO 주 → (시작, 끝) — 화요일 00:00부터 다음 화요일 00:00 전까지 (사슬이 화 16:00에 돈다 · docs 날짜 표기). tz 없으면 이 기기 시간대."""
    m = WEEK_RE.match(week or "")
    if not m:
        raise ValueError(f"주 형식이 아니다: {week!r}")
    mon = dt.date.fromisocalendar(int(m.group(1)), int(m.group(2)), 1)
    tz = tz or dt.datetime.now().astimezone().tzinfo
    start = dt.datetime.combine(mon + dt.timedelta(days=1), dt.time(0, 0), tzinfo=tz)
    return start, start + dt.timedelta(days=7)


def prev_week(week):
    start, _ = week_bounds(week)
    y, w, _ = (start.date() - dt.timedelta(days=7)).isocalendar()
    return f"{y}-W{w:02d}"


def _at(v, tz):
    try:
        t = dt.datetime.fromisoformat(v)
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo else t.replace(tzinfo=tz)


# ── 실행 기록 (앱 상태) ──────────────────────────────────────────────

def load_runs(data_dir):
    """앱 실행 기록 전부 → {"state": ok | file | db_off | none | error, "where", "rows": [(seq, doc)], "note"}.
    usage/usage_log.py `_app_event_records`와 같은 규칙: runs.jsonl이 있으면 파일, 없고 `pg/local.json`이 있으면 DB.
    DB가 꺼져 있으면 빈 목록이 아니라 db_off다 — 앱이 DB를 켜고 끈다. 읽기만 한다(SELECT)."""
    d = Path(data_dir)
    f = d / "runs.jsonl"
    if f.is_file():
        rows = []
        for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if isinstance(rec, dict):
                rows.append((i, rec))
        return {"state": "file", "where": f"{f} (줄 번호가 seq)", "rows": rows, "note": None}
    pg = d / "pg"
    if not (pg / "local.json").is_file():
        return {"state": "none", "where": None, "rows": [], "note": f"실행 기록 없음 — {f} · {pg / 'local.json'} 둘 다 없다"}
    try:
        sys.path.insert(0, str(REPO))
        from db.app_state import PgStore
        from db.local import LocalCluster
        c = LocalCluster(pg)
        if not c.running():
            return {"state": "db_off", "where": f"{pg} (radar.runs)", "rows": [], "note": DB_OFF}
        store = PgStore(c.url())
        try:
            rows = store._run(lambda cn: cn.execute("SELECT seq, doc FROM radar.runs ORDER BY seq").fetchall())
        finally:
            store.close()
        return {"state": "ok", "where": "radar.runs", "rows": [(s, doc) for s, doc in rows], "note": None}
    except Exception as e:  # noqa: BLE001 — 접속 실패도 0건으로 보이면 안 된다
        return {"state": "error", "where": f"{pg} (radar.runs)", "rows": [], "note": f"실행 기록을 읽지 못했다: {type(e).__name__}: {str(e)[:150]}"}


def run_entry(seq, doc):
    usage = doc.get("usage") if isinstance(doc.get("usage"), dict) else {}
    drafts = [x for x in doc.get("drafts") or [] if isinstance(x, dict)]
    e = {"src": f"run:{seq}", "seq": seq, "id": doc.get("id"), "flow": doc.get("flow"), "at": doc.get("at"), "ok": doc.get("ok"),
         "trigger": doc.get("trigger"), "engine": doc.get("engine"), "model": usage.get("model"), "input": doc.get("input"),
         "summary": [_cut(x) for x in (doc.get("summary") or [])[:KEEP_SUMMARY]],
         "drafts_n": len(drafts), "drafts": [{"adr": x.get("adr"), "title": _cut(x.get("title"), 100), "technology": x.get("technology"),
                                              "validate_errors_n": len(x.get("validate_errors") or [])} for x in drafts[:KEEP_LIST]],
         "alerts_n": len(doc.get("alerts") or []), "excluded_n": len(doc.get("excluded") or []),
         "failed_urls_n": len(doc.get("failed_urls") or []), "failed_urls": [_cut(u, 120) for u in (doc.get("failed_urls") or [])[:KEEP_LIST]],
         "failed_conds_n": len(doc.get("failed_conds") or []), "failed_conds": list((doc.get("failed_conds") or [])[:KEEP_LIST]),
         "model_errors_n": len(doc.get("model_errors") or []), "hold": doc.get("hold"), "error": _cut(doc["error"]) if doc.get("error") else None,
         "attempt": doc.get("attempt"), "retry_of": doc.get("retry_of"),
         "model_calls": usage.get("model_calls")}
    return e


def runs_in(rows, week, tz):
    start, end = week_bounds(week, tz)
    out = []
    for seq, doc in rows:
        t = _at(doc.get("at"), tz)
        if t and start <= t < end:
            out.append(run_entry(seq, doc))
    return out


# ── 섹션 ─────────────────────────────────────────────────────────────

def chain_section(path, week):
    d = _load(path) if path else None
    sec = {"src": "chain", "available": False, "path": str(path) if path else None}
    if d is None:
        sec["note"] = "그 주 사슬 요약 없음 — last-weekly.json이 없거나 못 읽는다"
    elif d.get("week") != week:
        sec["note"] = f"그 주 사슬 요약 없음 — last-weekly.json은 {d.get('week')} 것이다 (가장 최근 한 번만 남는다)"
        sec["file_week"] = d.get("week")
    else:
        sec.update(available=True, week=d.get("week"), started=d.get("started"), finished=d.get("finished"), targets=_cut(d.get("targets") or ""),
                   steps=[{"name": s.get("name"), "ok": s.get("ok"), "skipped": bool(s.get("skipped")), "seconds": s.get("seconds"),
                           "detail": _cut(s.get("detail") or ""), **({"warn": True} if s.get("warn") else {})} for s in d.get("steps") or []])
        steps = sec["steps"]
        sec["summary"] = {"total": len(steps),
                          "ok": sum(s["ok"] is True and not s["skipped"] for s in steps),
                          "skipped": sum(s["skipped"] for s in steps),
                          "failed": sum(s["ok"] is False and not s["skipped"] for s in steps)}
    return sec


def health_section(snaps, week):
    p = Path(snaps) / week / "source-health.json" if snaps else None
    d = _load(p) if p else None
    sec = {"src": "health", "available": d is not None, "path": str(p) if p else None}
    if d is None:
        sec["note"] = "source-health.json 없음 — 그 주를 얼리지 않았거나 못 읽는다"
        return sec
    probs = [{"key": x.get("key"), "kind": x.get("kind"), "name": x.get("name"), "streak": x.get("streak"), "since": x.get("since"),
              "reasons": [_cut(f"{r.get('rule')}: {r.get('detail')}") for r in (x.get("reasons") or [])[:3]]} for x in d.get("problems") or []]
    sec.update(checked=d.get("checked"), line=d.get("line"), problems_n=len(probs), problems=probs[:KEEP_LIST], known_n=len(d.get("known") or []))
    return sec


def legal_section(snaps, week, kind):
    """kind = legal | regulation — `<snapshots>/<kind>/<주>/index.json`."""
    p = Path(snaps) / kind / week / "index.json" if snaps else None
    d = _load(p) if p else None
    sec = {"src": kind, "available": d is not None, "path": str(p) if p else None}
    if d is None:
        sec["note"] = f"{kind}/{week}/index.json 없음 — 신호가 없었거나 그 단계가 안 돌았다"
        return sec
    if kind == "legal":
        memos = [m for m in d.get("memos") or [] if isinstance(m, dict)]
        listed = [r for r in d.get("listed") or [] if isinstance(r, dict)]
        reasons = {}
        for r in listed:
            reasons[r.get("reason") or "?"] = reasons.get(r.get("reason") or "?", 0) + 1
        sec.update(cap=d.get("cap"), linear=d.get("linear"), summary_issue=d.get("summary_issue"), memos_n=len(memos),
                   memos_passed_n=sum(1 for m in memos if m.get("status") == "passed"),
                   memos=[{"target": m.get("target"), "law": m.get("law"), "kind": m.get("kind"), "status": m.get("status"),
                           "linear": m.get("linear"), "errors": [_cut(x, 120) for x in (m.get("errors") or [])[:2]],
                           "linear_error": _cut(m["linear_error"], 120) if m.get("linear_error") else None} for m in memos[:KEEP_LIST]],
                   listed_n=len(listed), listed_reasons=reasons)
    else:
        tg = {}
        for t, v in (d.get("targets") or {}).items():
            kinds = {}
            for k, x in (v or {}).items():
                if isinstance(x, dict):
                    kinds[k] = {"rc": x.get("rc"), "lines": [_cut(s, 160) for s in (x.get("lines") or [])[:4]]}
            tg[t] = kinds
        sec.update(targets=tg)
    return sec


def app_runs_section(loaded, week, tz):
    sec = {"src": "runs", "state": loaded["state"], "where": loaded["where"], "note": loaded["note"]}
    sec["runs"] = runs_in(loaded["rows"], week, tz) if loaded["state"] in ("ok", "file") else []
    start, end = week_bounds(week, tz)
    sec["window"] = {"from": start.isoformat(timespec="minutes"), "to": end.isoformat(timespec="minutes"),
                     "in_progress": dt.datetime.now(start.tzinfo) < end}   # 주가 아직 안 끝났다 — 이번 주 숫자는 중간값이다
    return sec


# ── 깃발 · 비교 ──────────────────────────────────────────────────────

def _flag(fl, level, section, text, src, key):
    fl.append({"id": f"{section}:{key}", "level": level, "section": section, "text": text, "src": list(src)})


def make_flags(f):
    fl = []
    ch = f["chain"]
    if not ch["available"]:
        _flag(fl, "gap", "chain", ch["note"], ["chain"], "missing")
    for s in ch.get("steps") or []:
        if not s["ok"]:
            _flag(fl, "fault", "chain", f"사슬 단계 {s['name']} 실패 — {s['detail']}", ["chain"], s["name"])
        elif s.get("warn"):
            _flag(fl, "note", "chain", f"사슬 단계 {s['name']} 주의 — {s['detail']}", ["chain"], s["name"])
    h = f["source_health"]
    if not h["available"]:
        _flag(fl, "gap", "source", h["note"], ["health"], "missing")
    for p in h.get("problems") or []:
        _flag(fl, "fault", "source", f"출처 고장 {p['name']} ({p['kind']}) — {'; '.join(p['reasons'])[:150]}", ["health"], p["key"])
    ar = f["app_runs"]
    if ar["state"] in ("db_off", "error", "none"):
        _flag(fl, "gap", "app_runs", ar["note"], [ar["src"]], "unavailable")
    elif ar["state"] in ("ok", "file"):
        for flow in ("detect", "revisit"):
            mine = [r for r in ar["runs"] if r["flow"] == flow]
            if not mine:
                _flag(fl, "gap", flow, f"그 주 {flow} 실행 기록이 없다 — 아직 안 돌았거나 앱이 꺼져 있었다", [ar["src"]], "none")
        for r in ar["runs"]:
            sid = r["src"]
            tag = f"{r['flow']} seq {r['seq']}"
            if r["ok"] is False:
                _flag(fl, "fault", r["flow"], f"{tag} 실패 — {r['error'] or r['hold'] or '이유 없음'}", [sid], f"{r['seq']}:failed")
            elif r["hold"]:
                _flag(fl, "fault", r["flow"], f"{tag} 칸을 쓰지 않고 멈춤 (hold {r['hold']})", [sid], f"{r['seq']}:hold")
            if r["failed_urls_n"] or r["failed_conds_n"]:
                _flag(fl, "fault", r["flow"], f"{tag} 못 다룬 항목 — 소식 {r['failed_urls_n']}건 · 조건 {r['failed_conds_n']}개", [sid], f"{r['seq']}:unhandled")
            if r["model_errors_n"]:
                _flag(fl, "fault", r["flow"], f"{tag} 모델 오류 {r['model_errors_n']}건", [sid], f"{r['seq']}:model_errors")
            if r["flow"] == "detect" and r["drafts_n"]:
                _flag(fl, "note", "detect", f"{tag} 초안 {r['drafts_n']}건 — 사람이 검토한다", [sid], f"{r['seq']}:drafts")
            if r["flow"] == "revisit" and r["alerts_n"]:
                _flag(fl, "note", "revisit", f"{tag} 재검토 조건 충족 알림 {r['alerts_n']}건", [sid], f"{r['seq']}:alerts")
    lg = f["legal"]
    if lg["available"]:
        for m in lg["memos"]:
            if m["status"] == "run_failed":
                _flag(fl, "fault", "legal", f"법무 메모 {m['law']} 실행 실패 — {'; '.join(m['errors'])[:120]}", ["legal"], f"{m['target']}:{m['law']}:run_failed")
            elif m["status"] == "check_failed":
                _flag(fl, "note", "legal", f"법무 메모 {m['law']} 검사 실패로 버림 — {'; '.join(m['errors'])[:120]}", ["legal"], f"{m['target']}:{m['law']}:check_failed")
            if m.get("linear_error"):
                _flag(fl, "fault", "legal", f"법무 메모 {m['law']} Linear 실패 — {m['linear_error']}", ["legal"], f"{m['target']}:{m['law']}:linear")
        if lg.get("linear") == "error":
            _flag(fl, "fault", "legal", "법무 메모 Linear 올리기 오류", ["legal"], "linear_error")
        rows = {k: v for k, v in (lg.get("listed_reasons") or {}).items() if k != "baseline"}
        if rows:
            _flag(fl, "note", "legal", "메모 없이 목록만 남은 신호 — " + " · ".join(f"{k} {v}건" for k, v in sorted(rows.items())), ["legal"], "listed")
    rg = f["regulation"]
    if rg["available"] and not lg["available"]:
        _flag(fl, "note", "legal", f"규제 결과는 있는데 법무 메모 결과(legal/{f['week']}/index.json)가 없다 — 법무 단계가 안 돌았거나 쓸 것이 없었다", ["legal", "regulation"], "missing")
    for t, kinds in (rg.get("targets") or {}).items():
        for k, v in kinds.items():
            if v.get("rc") not in (0, None):
                _flag(fl, "fault", "legal", f"규제 신호 받기 {t}/{k} 실패 (rc {v['rc']})", ["regulation"], f"{t}:{k}:rc")
    return fl


def make_compare(f, prev):
    """이번 주 · 지난 주 숫자와 차이를 코드가 계산한다 — 보고서는 계산하지 않는다 (지어낸 숫자를 막기 위해)."""
    rows = []

    def add(key, label, a, b, src):
        rows.append({"id": key, "label": label, "this": a, "prev": b, "delta": (a - b) if isinstance(a, (int, float)) and isinstance(b, (int, float)) else None, "src": src})

    ar, pr = f["app_runs"], prev["app_runs"]
    if ar["state"] in ("ok", "file") and pr["state"] in ("ok", "file"):
        for flow in ("detect", "revisit"):
            add(f"{flow}_runs", f"{flow} 실행 수", sum(1 for r in ar["runs"] if r["flow"] == flow), sum(1 for r in pr["runs"] if r["flow"] == flow), ["runs"])
        add("detect_drafts", "detect 초안 수 합", sum(r["drafts_n"] for r in ar["runs"] if r["flow"] == "detect"),
            sum(r["drafts_n"] for r in pr["runs"] if r["flow"] == "detect"), ["runs"])
        add("runs_total", "앱 실행 기록 행 수", len(ar["runs"]), len(pr["runs"]), ["runs"])
    for key, label, sec, field, sid in (("source_problems", "출처 고장 수", f["source_health"], "problems_n", "health"),
                                        ("source_checked", "점검한 출처 수", f["source_health"], "checked", "health"),
                                        ("legal_memos", "법무 메모 수", f["legal"], "memos_n", "legal"),
                                        ("legal_listed", "메모 없이 목록만 남은 신호 수", f["legal"], "listed_n", "legal")):
        psec = prev[{"health": "source_health", "legal": "legal"}[sid]]
        if sec["available"] and psec["available"]:
            add(key, label, sec[field], psec[field], [sid, sid + "-prev"])
    return rows


def collect(week, snapshots=None, last_weekly=None, data_dir=None, loaded=None, tz=None):
    """주 → facts dict. loaded = load_runs 결과를 미리 준 것(시험용)."""
    snapshots = snapshots or os.environ.get("RADAR_SNAPSHOT_REPO") or REPO.parent / "radar-snapshots"
    data_dir = data_dir or os.environ.get("RADAR_APP_DATA") or Path.home() / ".decision-radar"
    last_weekly = last_weekly or REPO / "collector" / "out" / "last-weekly.json"
    tz = tz or dt.datetime.now().astimezone().tzinfo
    pw = prev_week(week)
    loaded = loaded or load_runs(data_dir)
    f = {"version": 1, "week": week, "prev_week": pw,
         "chain": chain_section(last_weekly, week),
         "source_health": health_section(snapshots, week),
         "app_runs": app_runs_section(loaded, week, tz),
         "legal": legal_section(snapshots, week, "legal"),
         "regulation": legal_section(snapshots, week, "regulation")}
    prev = {"app_runs": app_runs_section(loaded, pw, tz), "source_health": dict(health_section(snapshots, pw), src="health-prev"),
            "legal": dict(legal_section(snapshots, pw, "legal"), src="legal-prev")}
    f["previous"] = {"week": pw,"source_health": {k: prev["source_health"].get(k) for k in ("src", "available", "checked", "line", "problems_n")},
                     "legal": {k: prev["legal"].get(k) for k in ("src", "available", "memos_n", "listed_n")},
                     "chain": {"src": "chain-prev", "available": False, "note": "지난 주 사슬 요약은 남지 않는다 (last-weekly.json은 가장 최근 한 번만)"}}
    f["compare"] = make_compare(f, prev)
    f["flags"] = make_flags(f)
    src = {"chain": ("last-weekly.json", f["chain"]["path"], f["chain"]["available"]),
           "health": ("source-health.json", f["source_health"]["path"], f["source_health"]["available"]),
           "health-prev": ("source-health.json (지난 주)", prev["source_health"]["path"], prev["source_health"]["available"]),
           "legal": ("legal/<주>/index.json", f["legal"]["path"], f["legal"]["available"]),
           "legal-prev": ("legal/<주>/index.json (지난 주)", prev["legal"]["path"], prev["legal"]["available"]),
           "regulation": ("regulation/<주>/index.json", f["regulation"]["path"], f["regulation"]["available"])}
    f["sources"] = {k: {"kind": v[0], "where": v[1], "present": bool(v[2])} for k, v in src.items()}
    ar = f["app_runs"]
    f["sources"]["runs"] = {"kind": "앱 실행 기록", "where": ar["where"], "present": ar["state"] in ("ok", "file")}
    label = "radar.runs seq" if ar["state"] == "ok" else "runs.jsonl 줄"
    for r in ar["runs"]:
        f["sources"][r["src"]] = {"kind": "앱 실행 한 건", "where": f"{label} {r['seq']}", "present": True}
    return f


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--week", required=True)
    ap.add_argument("--out", help="facts.json을 쓸 파일 (없으면 표준출력)")
    ap.add_argument("--snapshots")
    ap.add_argument("--last-weekly")
    ap.add_argument("--data-dir")
    a = ap.parse_args(argv)
    f = collect(a.week, a.snapshots, a.last_weekly, a.data_dir)
    text = json.dumps(f, ensure_ascii=False, indent=1) + "\n"
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(text, encoding="utf-8")
        print(f"사실 {a.out} · 깃발 {len(f['flags'])} · 실행 기록 {len(f['app_runs']['runs'])}")
    else:
        print(text, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
