"""감시 목록의 법령 조문을 얼리고 지난 주와 비교한다 (HYO-291, 설계 docs/design/regulation.md §4 · §5).

  python -m collector.regulation.laws --watch watch.yaml --out laws.json [--prev 지난주.json] [--today 2026-12-08]

얼린 파일 하나에 판 · 조문 텍스트 · 신호(signals) · 받기 실패(errors)가 다 든다. 신호는 스크립트 규칙만 — 모델 없음.
- current_changed : 지금 시행 중인 감시 조문의 텍스트가 지난 주와 다르다
- upcoming_new     : 시행 예정 판에서 감시 조문이 **바로 앞 판**과 다르고(처음 바뀌는 판만 — 뒤 판들은 같은 개정을 품는다),
                     그 판 · 그 조문을 지난 주에 알리지 않았다. 감시 목록에 새로 넣은 조문은 이미 본 판이어도 한 번 알린다(baseline)
- upcoming_due     : 감시 조문을 바꾸는 시행 예정 판의 시행일이 7일 안이다
- missing_article  : 감시 목록의 조문이 지금 판에도 시행 예정 판에도 없다 — 목록을 고칠 일
                     (시행 예정 판에서 새로 생기는 조문은 upcoming_new로 잡히고 missing_article이 아니다)
받기 실패는 0건이 아니라 errors로 남기고 종료 코드 1 (출처 건강 검사와 같은 규칙).
"""
import argparse
import datetime as dt
import json
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from collector.regulation.drf import DRF, DRFError  # noqa: E402

DUE_DAYS = 7


def _ymd(s):
    return dt.datetime.strptime(str(s), "%Y%m%d").date()


def snapshot(watch, client, today):
    """watch = {"laws": [{"name", "articles": [...]}]} → 얼릴 dict. client는 DRF(또는 같은 모양의 가짜)."""
    out = {"fetched": today.isoformat(), "laws": {}, "errors": []}
    for law in watch.get("laws") or []:
        name = law["name"]
        wanted = [str(a) for a in law.get("articles") or []]
        try:
            cur = client.versions(name, "current")
            if not cur:
                out["errors"].append({"law": name, "reason": "not_found: 지금 시행 중인 판이 없다(이름 확인)"})
                continue
            c = cur[0]
            arts = client.articles(c["mst"], c["effective"], wanted)
            entry = {"current": {**c, "articles": arts}, "upcoming": []}
            # 시행 예정 판은 앞선 개정을 다 품는다 — 지금 판이 아니라 **바로 앞 판**과 비교해야 한 개정이 한 번만 잡힌다.
            # 같은 시행일에 공포판이 여럿이면 공포일 순(2026-12-08 의료기기법 2027-12-31에 공포판 셋)
            before = arts
            for u in sorted(client.versions(name, "upcoming"), key=lambda v: (v["effective"], v["promulgated"], v["mst"])):
                ua = client.articles(u["mst"], u["effective"], wanted)
                changed = {k: v for k, v in ua.items() if v.get("hash") != before.get(k, {}).get("hash")}
                entry["upcoming"].append({**u, "changed": changed})
                before = ua
            out["laws"][name] = entry
        except DRFError as e:
            out["errors"].append({"law": name, "reason": str(e)})
    return out


def diff(prev, cur, today):
    """지난 주 얼린 것(prev, 없으면 None)과 이번 주(cur) → 신호 목록."""
    sig = []
    first = prev is None
    for name, e in cur["laws"].items():
        c = e["current"]
        # 시행 예정 판에서 새로 생기는 조문(2027-03-09 개인정보 보호법 제28조의12 등)은 목록 잘못이 아니다 — upcoming_new가 잡는다.
        # 처음 생기는 판에서 「없음 → 있음」이라 그 판의 changed에 반드시 든다
        not_yet = {k for u in e["upcoming"] for k, a in u["changed"].items() if not a.get("missing")}
        for k, a in c["articles"].items():
            if a.get("missing") and k not in not_yet:
                sig.append({"kind": "missing_article", "law": name, "article": k})
        p = (prev or {}).get("laws", {}).get(name)
        if p:
            for k, a in c["articles"].items():
                pa = p["current"]["articles"].get(k)
                if a.get("hash") and pa and pa.get("hash") and a["hash"] != pa["hash"]:
                    sig.append({"kind": "current_changed", "law": name, "article": k,
                                "from": p["current"]["effective"], "to": c["effective"]})
        # 판마다 지난 주에 이미 알린 조문 — 판 단위로만 보면 감시 목록에 새로 넣은 조문의 예정 변경이 묻힌다
        # (2026-12-08 개인정보 보호법 2027-03-09 판: 제2조만 알렸고, 뒤에 넣은 제28조의12 · 제37조의2는 신호가 없었다)
        told = {(u["mst"], u["effective"]): set(u["changed"]) for u in (p or {}).get("upcoming", [])}
        watched_before = set((p or {}).get("current", {}).get("articles", {}))
        for u in e["upcoming"]:
            if not u["changed"]:
                continue
            arts = sorted(u["changed"])
            new = sorted(set(arts) - told.get((u["mst"], u["effective"]), set()))
            if new:
                # baseline: 첫 실행이거나 이번에 감시를 시작한 조문뿐 — 「이번 주에 생긴 개정」이 아니다
                sig.append({"kind": "upcoming_new", "law": name, "effective": u["effective"],
                            "promulgated": u["promulgated"], "articles": new,
                            "baseline": first or not (set(new) & watched_before)})
            if 0 <= (_ymd(u["effective"]) - today).days <= DUE_DAYS:
                sig.append({"kind": "upcoming_due", "law": name, "effective": u["effective"], "articles": arts})
    return sig


def art_label(key):
    """「28의12」 → 「제28조의12」, 「2」 → 「제2조」 — 법령 표기대로."""
    no, _, branch = str(key).partition("의")
    return f"제{no}조의{branch}" if branch else f"제{no}조"


def summary_lines(snap):
    lines = []
    for s in snap["signals"]:
        if s["kind"] == "current_changed":
            lines.append(f"바뀜 · {s['law']} {art_label(s['article'])} (시행 {s['from']} → {s['to']})")
        elif s["kind"] == "upcoming_new":
            tag = " (기준선 — 이번에 감시 시작)" if s.get("baseline") else ""
            lines.append(f"시행 예정 · {s['law']} {s['effective']} 시행 — 감시 조문 {', '.join(map(art_label, s['articles']))} 바뀜{tag}")
        elif s["kind"] == "upcoming_due":
            lines.append(f"곧 시행 · {s['law']} {s['effective']} — {', '.join(map(art_label, s['articles']))}")
        elif s["kind"] == "missing_article":
            lines.append(f"감시 목록 확인 · {s['law']} {art_label(s['article'])}가 지금 판에도 시행 예정 판에도 없다")
    for e in snap["errors"]:
        lines.append(f"받기 실패 · {e['law']}: {e['reason']}")
    return lines


def main(argv=None, client=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--watch", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--prev")
    ap.add_argument("--today", help="YYYY-MM-DD (시험용). 없으면 오늘")
    a = ap.parse_args(argv)
    import yaml  # PyYAML — 수집기 공통 의존성
    watch = yaml.safe_load(Path(a.watch).read_text(encoding="utf-8")) or {}
    today = dt.date.fromisoformat(a.today) if a.today else dt.date.today()
    prev = json.loads(Path(a.prev).read_text(encoding="utf-8")) if a.prev and Path(a.prev).exists() else None
    if client is None:
        from collector.envfile import env_value
        try:
            client = DRF(env_value("LAW_OC"))
        except DRFError as e:
            snap = {"fetched": today.isoformat(), "laws": {}, "errors": [{"law": "*", "reason": str(e)}], "signals": []}
            Path(a.out).write_text(json.dumps(snap, ensure_ascii=False, indent=1), encoding="utf-8")
            print("\n".join(summary_lines(snap)))
            return 1
    snap = snapshot(watch, client, today)
    snap["signals"] = diff(prev, snap, today)
    Path(a.out).write_text(json.dumps(snap, ensure_ascii=False, indent=1), encoding="utf-8")
    calls = getattr(client, "calls", None)
    print(f"법령 {len(snap['laws'])} · 신호 {len(snap['signals'])} · 실패 {len(snap['errors'])}" + (f" · 호출 {calls}" if calls is not None else ""))
    for line in summary_lines(snap):
        print("  " + line)
    return 1 if snap["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
