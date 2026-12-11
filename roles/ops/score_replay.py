"""시점 재현 채점 (HYO-306, 설계 docs/design/role-ops.md §11). 코드만 — 모델 없음. 읽기만 한다(재현 폴더에 score.json · score.md만 쓴다).

  python -m roles.ops.score_replay --week 2026-W48 [--tag t1] [--exclude id,id] [--exclude-file 제외.yaml] [--adr ../adr] [--root ~/.decision-radar/ops/replay]
  python -m roles.ops.score_replay --weeks 2026-W47,2026-W48 [--tag t1]      (여러 주를 합친 표 — 폴더 `<root>/_combined/<주들>-<태그>/`)

재현 폴더(`roles/ops/replay.py`가 만든 `<주>-<태그>/diagnose/`)의 초안 사전 분류(proposals.json의 triage)를 **정답 = 지금 ADR repo 항목 상태**와 맞춰 본다.
정답 (ADR repo `.radar/items/<항목>.yaml`)
  기각   lifecycle CLOSED + history에 to CLOSED · reason reject · by human — 사람이 기각했다
  남김   lifecycle DONE, 또는 연결 ADR(`docs/adr/<번호>-*.md`)의 status가 adopted — 채택 · 반영했다 (사람이 기각한 항목은 ADR status가 adopted여도 기각이 먼저다)
  없음   lifecycle USER_REVIEW(아직 안 정했다) · 그 밖(사람이 아닌 닫힘 등) — 채점에서 뺀다
지표 이름은 고정이다(사전 등록에 쓴다 — 이름을 바꾸지 않는다):
  human_reject_n · human_reject_reject_candidate · human_reject_unsure · human_reject_keep
  human_keep_n · human_keep_reject_candidate(잘못 잡음) · human_keep_unsure · human_keep_keep
  reason_kind_counts(채점한 항목 전부의 rule) · reason_kind_counts_reject_candidate(기각 후보의 rule) · other_n
  excluded_no_truth_n(정답 없음) · excluded_manual_n(--exclude · --exclude-file 합쳐서) · missing_triage_n(분류가 없는 항목)
  check_failed_n(채점한 항목 중 코드가 검사 실패로 내린 것 — rule check_failed. 에이전트 분류는 unsure로 센다. 항목 단위 검사, HYO-306 #518)
`--exclude-file`(yaml) `{exclude: [{item: <id>, why: <사유>}]}` — 그 시점 증거로는 볼 수 없던 결정(예: 11/20에 감시 대상에서 뺀 repo)을 사유와 함께 뺀다.
 score.json의 `excluded_manual`에 {item, why}로 남고 score.md에 「제외 — 그 시점 증거로 볼 수 없던 결정」 표로 보인다. `--exclude id,id`는 그대로(사유 없음).
"""
import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import yaml  # noqa: E402

DEFAULT_ROOT = Path.home() / ".decision-radar" / "ops" / "replay"
REASON_KEYS = ("note", "comment", "why", "message", "text", "detail", "reason_text")      # 사람 기각 이유 글이 들어 있을 수 있는 history 칸 (지금 ADR repo에는 reason: reject만 있다)


def default_adr():
    import os
    from roles.ops import facts as factsmod
    a = os.environ.get("RADAR_ADR_REPO")
    return Path(a) if a else factsmod.REPO.parent / "adr"


def load_item(adr, item_id):
    p = Path(adr) / ".radar" / "items" / f"{item_id}.yaml"
    try:
        y = yaml.safe_load(p.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return None
    return y if isinstance(y, dict) else None


def adr_status(adr, number):
    """연결 ADR 파일의 frontmatter status — 없으면 None."""
    if number in (None, ""):
        return None
    for f in sorted((Path(adr) / "docs" / "adr").glob(f"{number}-*.md")):
        m = re.search(r"^status:\s*['\"]?([A-Za-z\-]+)", f.read_text(encoding="utf-8", errors="replace")[:1500], re.M)
        return m.group(1) if m else "?"
    return None


def truth(item, adr):
    """항목 yaml → {label: reject | keep | None, why, lifecycle, adr_status, human_reason}. 규칙은 이 파일 머리말."""
    if not item:
        return {"label": None, "why": "항목 yaml 없음", "lifecycle": None, "adr_status": None, "human_reason": ""}
    life = item.get("lifecycle")
    st = adr_status(adr, item.get("adr"))
    hist = [h for h in item.get("history") or [] if isinstance(h, dict)]
    human_reject = [h for h in hist if h.get("by") == "human" and h.get("to") == "CLOSED" and h.get("reason") == "reject"]
    reason = " / ".join(str(h[k]) for h in hist if h.get("by") == "human" for k in REASON_KEYS if h.get(k))
    base = {"lifecycle": life, "adr_status": st, "human_reason": reason}
    if life == "USER_REVIEW":
        return dict(base, label=None, why="아직 사람이 안 정했다 (USER_REVIEW)")
    if life == "CLOSED" and human_reject:
        return dict(base, label="reject", why="사람이 기각했다 (CLOSED · reject · by human)")
    if life == "DONE":
        return dict(base, label="keep", why="DONE — 남겼다")
    if st == "adopted" and life != "CLOSED":
        return dict(base, label="keep", why="연결 ADR status adopted — 남겼다")
    return dict(base, label=None, why=f"정답을 못 가른다 (lifecycle {life} · ADR status {st})")


LABEL_KO = {"reject": "기각", "keep": "남김", None: "정답 없음"}


def _excluded(item_id, excl):
    return any(item_id == x or item_id.endswith("-" + x) or item_id.endswith("-detect-" + x) for x in excl)


def load_exclude_file(path):
    """`--exclude-file` yaml → [{item, why}]. 모양이 틀리면 SystemExit — 조용히 안 빼면 채점이 달라진다."""
    try:
        y = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as e:
        raise SystemExit(f"--exclude-file을 읽을 수 없다: {path} ({type(e).__name__})")
    rows = y.get("exclude") if isinstance(y, dict) else None
    if not isinstance(rows, list) or not rows or any(not isinstance(r, dict) or not isinstance(r.get("item"), str) or not r["item"].strip() or not isinstance(r.get("why"), str) or not r["why"].strip() for r in rows):
        raise SystemExit(f"--exclude-file 모양: {{exclude: [{{item: <id>, why: <사유>}}, ...]}} — item · why가 비면 안 된다 ({path})")
    return [{"item": r["item"].strip(), "why": r["why"].strip()} for r in rows]


def score_dir(rdir, adr, exclude=(), exclude_why=None):
    """재현 폴더 하나 → 채점 dict. exclude_why = {항목 id 또는 그 꼬리: 사유} (`--exclude-file`)."""
    exclude_why = exclude_why or {}
    exclude = list(exclude) + list(exclude_why)
    rdir = Path(rdir)
    diag = rdir / "diagnose"
    try:
        prop = json.loads((diag / "proposals.json").read_text(encoding="utf-8"))
        ev = json.loads((diag / "evidence.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise SystemExit(f"채점할 것이 없다 — {diag}에 통과한 proposals.json · evidence.json이 있어야 한다 ({type(e).__name__})")
    tri = {t["item"]: t for t in prop.get("triage") or []}
    meta = {}
    try:
        meta = json.loads((rdir / "replay.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    c = {"human_reject_n": 0, "human_reject_reject_candidate": 0, "human_reject_unsure": 0, "human_reject_keep": 0,
         "human_keep_n": 0, "human_keep_reject_candidate": 0, "human_keep_unsure": 0, "human_keep_keep": 0}
    kinds, kinds_rc = {}, {}
    ex = {"no_truth": 0, "manual": 0, "missing_triage": 0}
    rows, manual = [], []
    check_failed = 0
    for iid, m in sorted(ev.get("items", {}).items()):
        t = tri.get(iid)
        tr = truth(load_item(adr, iid), adr)
        row = {"item": iid, "week": ev.get("week"), "human": LABEL_KO[tr["label"]], "human_why": tr["why"], "lifecycle": tr["lifecycle"], "adr_status": tr["adr_status"],
               "human_reason": tr["human_reason"], "agent": t["suggestion"] if t else None, "rule": t["rule"] if t else None,
               "cited": sorted({q["file"] for q in (t["reasons"] if t else [])}), "draft_source": m.get("draft_source"), "scored": False, "skip": None}
        if _excluded(iid, exclude):
            ex["manual"] += 1
            row["skip"] = "--exclude"
            why = next((w for k, w in exclude_why.items() if _excluded(iid, [k])), "")
            row["exclude_why"] = why
            manual.append({"item": iid, "why": why, "human": LABEL_KO[tr["label"]], "agent": t["suggestion"] if t else None})
        elif t is None:
            ex["missing_triage"] += 1
            row["skip"] = "분류 없음"
        elif tr["label"] is None:
            ex["no_truth"] += 1
            row["skip"] = "정답 없음"
        else:
            row["scored"] = True
            if t["rule"] == "check_failed":   # 코드가 내린 항목 — 에이전트 분류는 unsure로 센다 (예전 출력에 suggestion이 다르게 남아 있어도)
                t = dict(t, suggestion="unsure")
                check_failed += 1
            side = "human_reject" if tr["label"] == "reject" else "human_keep"
            c[f"{side}_n"] += 1
            c[f"{side}_{t['suggestion']}"] += 1
            kinds[t["rule"]] = kinds.get(t["rule"], 0) + 1
            if t["suggestion"] == "reject_candidate":
                kinds_rc[t["rule"]] = kinds_rc.get(t["rule"], 0) + 1
        rows.append(row)
    out = {"week": ev.get("week"), "tag": meta.get("tag"), "replay_dir": str(rdir), "scored_n": sum(1 for r in rows if r["scored"]), **c,
           "reason_kind_counts": dict(sorted(kinds.items())), "reason_kind_counts_reject_candidate": dict(sorted(kinds_rc.items())),
           "other_n": kinds.get("other", 0), "excluded_no_truth_n": ex["no_truth"], "excluded_manual_n": ex["manual"], "missing_triage_n": ex["missing_triage"],
           "check_failed_n": check_failed, "excluded_manual": manual, "items": rows}
    return out


def combine(scores):
    """주별 채점 → 합친 채점 (숫자 칸은 더하고 항목은 이어 붙인다)."""
    keys = [k for k, v in scores[0].items() if isinstance(v, int)]
    out = {"week": "+".join(str(s["week"]) for s in scores), "tag": scores[0].get("tag"), "replay_dir": [s["replay_dir"] for s in scores]}
    for k in keys:
        out[k] = sum(s[k] for s in scores)
    for k in ("reason_kind_counts", "reason_kind_counts_reject_candidate"):
        d = {}
        for s in scores:
            for r, n in s[k].items():
                d[r] = d.get(r, 0) + n
        out[k] = dict(sorted(d.items()))
    out["excluded_manual"] = [r for s in scores for r in s.get("excluded_manual", [])]
    out["items"] = [r for s in scores for r in s["items"]]
    return out


def render_md(s):
    pct = lambda a, b: f"{a}/{b}"  # noqa: E731
    out = [f"# 시점 재현 채점 — {s['week']}" + (f" ({s['tag']})" if s.get("tag") else ""), "",
           "> 정답 = 지금 ADR repo 항목 상태(사람 결정). 에이전트는 기각 후보 · 판단 불가 · 남김만 낸다 — 기각은 사람이 정한다. 통과율이 아니라 **잡은 것 · 놓친 것 · 잘못 잡은 것**이다.", "",
           f"채점한 항목 {s['scored_n']}건 · 정답 없음으로 뺀 {s['excluded_no_truth_n']}건 · `--exclude`로 뺀 {s['excluded_manual_n']}건 · 분류가 없는 {s['missing_triage_n']}건", "",
           "## 지표", "", "| 사람 결정 | n | reject_candidate | unsure | keep |", "|---|---|---|---|---|",
           f"| 기각 | {s['human_reject_n']} | {pct(s['human_reject_reject_candidate'], s['human_reject_n'])} (잡음) | {s['human_reject_unsure']} | {s['human_reject_keep']} (놓침) |",
           f"| 남김 | {s['human_keep_n']} | {pct(s['human_keep_reject_candidate'], s['human_keep_n'])} (잘못 잡음) | {s['human_keep_unsure']} | {s['human_keep_keep']} |", "",
           "## 이유 종류 (rule)", "", "| 범위 | 분포 |", "|---|---|",
           "| 채점한 항목 전부 | " + (" · ".join(f"{k} {v}" for k, v in s["reason_kind_counts"].items()) or "—") + " |",
           "| 기각 후보만 | " + (" · ".join(f"{k} {v}" for k, v in s["reason_kind_counts_reject_candidate"].items()) or "—") + " |", "",
           f"`other_n` = {s['other_n']} — 이유 종류 목록에 안 맞는 항목이 많으면 목록을 고칠 근거다(결과를 본 뒤 정한다).",
           f"`check_failed_n` = {s.get('check_failed_n', 0)} — 근거 인용이 검사에 걸려 코드가 내린 항목(unsure로 센다).", "",
           "## 항목별", "", "| 항목 | 사람 결정 | 에이전트 | 이유 종류 | 근거 인용 파일 | 사람이 적은 이유 | 비고 |", "|---|---|---|---|---|---|---|"]
    for r in s["items"]:
        hum = r["human"] + (f" ({r['adr_status']})" if r["human"] == "남김" and r.get("adr_status") not in (None, "adopted") else "")
        cited = "<br>".join(f"`{c.split('/', 1)[-1]}`" for c in r["cited"]) or "—"
        note = r["skip"] or ("" if r.get("draft_source") is None else f"초안 본문 {r['draft_source']}")
        out.append(f"| `{r['item']}` | {hum} | {r['agent'] or '—'} | {r['rule'] or '—'} | {cited} | {r['human_reason'] or ''} | {note} |")
    if s.get("excluded_manual"):
        out += ["", "## 제외 — 그 시점 증거로 볼 수 없던 결정", "", "| 항목 | 사람 결정 | 에이전트 | 사유 |", "|---|---|---|---|"]
        out += [f"| `{r['item']}` | {r['human']} | {r['agent'] or '—'} | {r['why'] or '—'} |" for r in s["excluded_manual"]]
    out += ["", "남김 중 괄호는 연결 ADR의 status다 — `adopted`가 아니면(예: rejected · hold) 사람이 PR은 merge했지만 ADR 결정은 채택이 아니다. 채점은 규칙대로 「남김」으로 센다.", ""]
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--week")
    g.add_argument("--weeks", help="쉼표로 구분한 주 — 합친 표")
    ap.add_argument("--tag", default="t1")
    ap.add_argument("--exclude", default="", help="채점에서 뺄 항목 id (쉼표로 구분 — 전체 id 또는 `detect-` 뒤 이름)")
    ap.add_argument("--exclude-file", help="채점에서 뺄 항목과 사유 yaml — {exclude: [{item: <id>, why: <사유>}]}. --exclude와 함께 쓸 수 있다")
    ap.add_argument("--adr", help="ADR repo 폴더 (기본 RADAR_ADR_REPO > <운영 레포 부모>/adr)")
    ap.add_argument("--root", help="재현 폴더들의 부모 (기본 ~/.decision-radar/ops/replay)")
    a = ap.parse_args(argv)
    root = Path(a.root) if a.root else DEFAULT_ROOT
    adr = Path(a.adr) if a.adr else default_adr()
    excl = [x.strip() for x in a.exclude.split(",") if x.strip()]
    why = {r["item"]: r["why"] for r in load_exclude_file(a.exclude_file)} if a.exclude_file else {}
    weeks = [a.week] if a.week else [w.strip() for w in a.weeks.split(",") if w.strip()]
    scores = []
    for w in weeks:
        s = score_dir(root / f"{w}-{a.tag}", adr, excl, why)
        scores.append(s)
        if a.week:
            (root / f"{w}-{a.tag}" / "score.json").write_text(json.dumps(s, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            (root / f"{w}-{a.tag}" / "score.md").write_text(render_md(s), encoding="utf-8")
    if a.weeks:
        s = combine(scores)
        d = root / "_combined" / f"{'+'.join(weeks)}-{a.tag}"
        d.mkdir(parents=True, exist_ok=True)
        (d / "score.json").write_text(json.dumps(s, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        (d / "score.md").write_text(render_md(s), encoding="utf-8")
        where = d
    else:
        where = root / f"{weeks[0]}-{a.tag}"
    print(f"채점 {s['week']}: {s['scored_n']}건 — 기각 {s['human_reject_n']}건 중 후보 {s['human_reject_reject_candidate']} · 불확실 {s['human_reject_unsure']} · 남김 {s['human_reject_keep']} / "
          f"남김 {s['human_keep_n']}건 중 잘못 잡음 {s['human_keep_reject_candidate']} · 불확실 {s['human_keep_unsure']} · 남김 {s['human_keep_keep']} · other {s['other_n']}")
    print(f"  → {where / 'score.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
