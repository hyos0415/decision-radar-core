"""법무 메모 — 규제 신호 → 법무 역할(roles/legal.yaml) → 검사 → Linear (HYO-305). 설계 docs/design/regulation.md §6 · role-legal.md.

  python -m collector.regulation.memo --watch-root ../adr/regulation --snapshots ../radar-snapshots --week 2026-W51
        [--include-baseline] [--max N] [--no-linear] [--dry-run] [--out 폴더] [--policy roles/legal.yaml]

- 입력: `<snapshots>/regulation/<주>/<대상>/laws.json · boards.json`(collector.regulation.run이 얼린 것) · `<watch-root>/<대상>/fact-profile.md`
- 메모를 쓰는 신호(법령 — 조문 원문이 laws.json에 있다):
  current_changed(지금 판 조문이 바뀜 — 같은 법은 메모 하나, 이전 판 원문을 같이 준다) · upcoming_new(시행 예정 판이 감시 조문을 바꿈 — 현행 · 예정 원문)
  · upcoming_due(곧 시행 — 같은 판을 앞서 메모했으면 목록만)
- 메모 없이 목록만: 기준선(첫 실행 · 이번에 감시를 시작한 조문 — `--include-baseline`이면 메모) · missing_article(감시 목록 확인)
  · 게시판 신호(첨부 원문을 아직 받지 않는다) · 사실 프로필 없음 · 원문 없음 · 앞선 주에 이미 메모함 · 한 주 상한(정책 sessions_per_week, `--max`로 더 낮춘다)을 넘음
- 출력: `<out>`(기본 `<snapshots>/legal/<주>/`)의 index.json + `<대상>/<NN>-<법>/`(memo.json · scope.md · inputs.json)
  — 주간 사슬 게시 단계가 legal/<주>/를 커밋한다. 사실 프로필(D1) · 원문 사본은 남기지 않는다: inputs.json의 등급 · sha256 · 출처
  (ADR repo 커밋 · regulation/<주>/laws.json)로 가리킨다 — 원문 파일은 같은 laws.json에서 sources_for로 똑같이 다시 만들어진다
- Linear(정책 A2, 사람 승인 없음): 검사를 통과한 메모마다 이슈 하나 · 메모 없이 볼 것(기준선 제외)이 있으면 그 주 요약 이슈 하나.
  LINEAR_API_KEY가 없으면 건너뛴다. 다시 돌리면 index.json에 있는 것은 다시 돌리지도 다시 올리지도 않는다
  (실행 실패 — 로그인 · 한도 · 시간 — 만 다시 시도한다)
- 종료 코드 1 = 모델 실행 실패 · Linear 실패가 있다(사슬은 계속). 검사 실패는 정상 동작이다 — 메모를 사람에게 보내지 않고 버린 것
"""
import argparse
import json
import re
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from collector import health  # noqa: E402
from collector.regulation import laws as lawmod  # noqa: E402
from collector.regulation.run import WEEK_RE, prev_file  # noqa: E402
from roles import policy as rp  # noqa: E402

KIND_ORDER = {"current_changed": 0, "upcoming_due": 1, "upcoming_new": 2}
KIND_KO = {"current_changed": "지금 판 조문이 바뀜", "upcoming_new": "시행 예정 개정", "upcoming_due": "곧 시행"}
DEFAULT_POLICY = rp.ROLES / "legal.yaml"
PROMPT_TAIL = "현재 폴더의 scope.md · fact-profile.md · sources/만 읽고 검토 메모를 낸다."


def _load(path):
    if path is None:
        return None
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def slug(name):
    return re.sub(r"[\s/\\:]+", "", name)


def arts_label(arts):
    return ", ".join(lawmod.art_label(a) for a in arts)


def header(law, label, edition, v):
    return (f"# {law} {label} — {edition} · 시행 {v.get('effective')} · 공포 {v.get('promulgated')} · "
            f"국가법령정보 DRF MST {v.get('mst')}\n\n")


def _text(a):
    return a.get("text") if isinstance(a, dict) and not a.get("missing") and a.get("text") else None


def sources_for(cand, cur, prev):
    """후보 하나 → {"sources/<법>-<조>-<판>.txt": 원문}. 판 = 현행 · 시행예정<날짜> · 이전<날짜>."""
    law = cand["law"]
    e = (cur.get("laws") or {}).get(law) or {}
    c = e.get("current") or {}
    files = {}
    for art in cand["articles"]:
        label = lawmod.art_label(art)
        t = _text((c.get("articles") or {}).get(art))
        if t:
            files[f"sources/{slug(law)}-{label}-현행.txt"] = header(law, label, "현행 판", c) + t
        if cand["kind"] in ("upcoming_new", "upcoming_due"):
            for u in e.get("upcoming") or []:
                if u.get("effective") == cand["effective"]:
                    t = _text((u.get("changed") or {}).get(art))
                    if t:
                        files[f"sources/{slug(law)}-{label}-시행예정{u['effective']}.txt"] = header(law, label, "시행 예정 판", u) + t
        if cand["kind"] == "current_changed" and prev:
            pc = ((prev.get("laws") or {}).get(law) or {}).get("current") or {}
            t = _text((pc.get("articles") or {}).get(art))
            if t:
                files[f"sources/{slug(law)}-{label}-이전{pc.get('effective')}.txt"] = header(law, label, "이전 판(지난 주 얼린 것)", pc) + t
    return files


def article_notes(cand, cur):
    """스크립트가 laws.json으로 이미 아는 사실 — 모델이 추측하지 않게 검토 범위에 적는다 (규율 1).
    시행 예정 판의 조문이 현행 판에 없으면 신설이다 (2026-12-09 첫 실행: 메모가 「현행 판이 없어 신설인지 대조 못 함」이라고 적었다)."""
    if cand["kind"] not in ("upcoming_new", "upcoming_due"):
        return []
    arts = (((cur.get("laws") or {}).get(cand["law"]) or {}).get("current") or {}).get("articles") or {}
    return [f"{lawmod.art_label(a)}은(는) 현행 판에 없다 — 시행 예정 판에서 새로 생기는 조문이다(신설)" for a in cand["articles"] if not _text(arts.get(a))]


def scope_text(cand):
    law, arts = cand["law"], arts_label(cand["articles"])
    if cand["kind"] == "current_changed":
        what = f"지금 판의 {arts}이(가) 바뀌었다 (시행 {cand.get('from')} → {cand['effective']}). sources/에 이전 판과 현행 판을 같이 둔다"
    elif cand["kind"] == "upcoming_new":
        what = f"{cand['effective']} 시행 예정 판(공포 {cand.get('promulgated')})이 감시 조문 {arts}을(를) 바꾼다. sources/에 현행 판과 시행 예정 판을 같이 둔다"
    else:
        what = f"{cand['effective']} 시행이 다가온다 — 감시 조문 {arts}. sources/에 현행 판과 시행 예정 판을 같이 둔다"
    notes = "".join(f"  - {n}\n" for n in cand.get("notes") or [])
    return (f"# 검토 범위\n\n- 대상: {cand['target']}\n- 법: {law}\n- 변화: {what}\n"
            + (f"- 스크립트가 원문 목록으로 확인한 것:\n{notes}" if notes else "") + "\n"
            f"이 변화가 사실 프로필의 어느 사실에 닿는지 쟁점을 찾는다. 받아 온 원문은 이 조문들뿐이다 — 다른 조문 · 다른 법은 not_covered에 적는다.\n")


def git_origin(path):
    """파일 → 「<레포 이름>@<커밋 12자>:<레포 안 경로>」 (커밋 안 된 변경이 있으면 「 · 커밋 안 된 변경」). git이 아니면 경로 그대로.
    입력 사본을 남기지 않으니 나중에 같은 입력을 다시 만들 때 이 줄과 sha256으로 찾는다."""
    import subprocess
    p = Path(path).resolve()
    run = lambda *a: subprocess.run(["git", "-C", str(p.parent), *a], capture_output=True, text=True)  # noqa: E731
    top = run("rev-parse", "--show-toplevel")
    if top.returncode != 0:
        return str(p)
    rel = p.relative_to(Path(top.stdout.strip()).resolve()).as_posix()
    head = run("rev-parse", "--short=12", "HEAD").stdout.strip() or "?"
    dirty = bool(run("status", "--porcelain", "--", p.name).stdout.strip())
    return f"{Path(top.stdout.strip()).name}@{head}:{rel}" + (" · 커밋 안 된 변경" if dirty else "")


def done_before(out_root, week):
    """앞선 주 legal/<주>/index.json에서 검사를 통과한 메모의 key → 주."""
    seen = {}
    root = Path(out_root)
    if not root.is_dir():
        return seen
    for d in sorted(root.iterdir()):
        if d.is_dir() and WEEK_RE.match(d.name) and d.name < week:
            for m in (_load(d / "index.json") or {}).get("memos", []):
                if m.get("status") == "passed":
                    seen[m["key"]] = d.name
    return seen


def candidates(reg_root, week, watch_root, include_baseline=False, before=None):
    """→ (메모 후보 목록, 목록만 남길 것). 후보 = {key, target, law, kind, articles, effective, ...} — 급한 순서(바뀜 → 곧 시행 → 예정)."""
    reg_root, before = Path(reg_root), before or {}
    memo, listed = [], []

    def lst(target, kind, line, reason, **kw):
        listed.append({"target": target, "kind": kind, "line": line, "reason": reason, **kw})

    wdir = reg_root / week
    for tdir in sorted(d for d in wdir.iterdir() if d.is_dir()) if wdir.is_dir() else []:
        t = tdir.name
        cur = _load(tdir / "laws.json")
        mine = []
        if cur:
            changed = {}
            for s in cur.get("signals") or []:
                k, law = s.get("kind"), s.get("law")
                if k == "current_changed":
                    g = changed.setdefault(law, {"target": t, "law": law, "kind": k, "articles": [], "effective": s.get("to"), "from": s.get("from")})
                    g["articles"].append(s["article"])
                    continue
                if k == "missing_article":
                    lst(t, k, f"감시 목록 확인 · {law} {lawmod.art_label(s['article'])}가 지금 판에도 시행 예정 판에도 없다", "watchlist")
                    continue
                if k not in ("upcoming_new", "upcoming_due"):
                    lst(t, k, f"모르는 신호 {k} · {law}", "unknown")
                    continue
                arts = sorted(s.get("articles") or [])
                line = f"{KIND_KO[k]} · {law} {s.get('effective')} — {arts_label(arts)}"
                if s.get("baseline") and not include_baseline:
                    lst(t, k, line + " (기준선 — 이번에 감시 시작)", "baseline")
                    continue
                c = {"target": t, "law": law, "kind": k, "articles": arts, "effective": s.get("effective"), "promulgated": s.get("promulgated"),
                     "baseline": bool(s.get("baseline"))}
                if k == "upcoming_due":
                    prior = [w for key, w in before.items() if key.startswith(f"{t}|{law}|{c['effective']}|")]
                    if prior:
                        lst(t, k, line + f" (메모는 {min(prior)})", "memo_before")
                        continue
                    c["key"] = f"{t}|{law}|{c['effective']}|due"
                else:
                    c["key"] = f"{t}|{law}|{c['effective']}|{','.join(arts)}"
                mine.append(c)
            for g in changed.values():
                g["articles"] = sorted(g["articles"])
                g["key"] = f"{t}|{g['law']}|current|{g['effective']}|{','.join(g['articles'])}"
                mine.append(g)
        boards = _load(tdir / "boards.json")
        for s in (boards or {}).get("signals") or []:
            what = "새 글" if s.get("kind") == "board_new" else "바뀐 글"
            line = f"{what} · {s.get('board')} {s.get('date')} 「{s.get('title')}」"
            if s.get("baseline"):
                lst(t, s.get("kind"), line + " (첫 실행 — 기준선)", "baseline")
            else:
                lst(t, s.get("kind"), line + " — 첨부 원문을 아직 받지 않아 메모 없음", "board", url=s.get("url"))
        profile = Path(watch_root) / t / "fact-profile.md"
        prev_path = prev_file(reg_root, week, t, "laws") if any(c["kind"] == "current_changed" for c in mine) else None
        prev = _load(prev_path)
        cur_origin = f"radar-snapshots:regulation/{week}/{t}/laws.json"
        prev_origin = f"radar-snapshots:regulation/{Path(prev_path).relative_to(reg_root).as_posix()}" if prev_path else None
        for c in mine:
            line = f"{KIND_KO[c['kind']]} · {c['law']} {c['effective']} — {arts_label(c['articles'])}"
            if c["key"] in before:
                lst(t, c["kind"], line + f" (메모는 {before[c['key']]})", "memo_before")
            elif not profile.is_file():
                lst(t, c["kind"], line + f" — 사실 프로필 없음 ({profile})", "no_profile")
            else:
                c["sources"] = sources_for(c, cur, prev)
                c["origins"] = {r: prev_origin if "-이전" in r else cur_origin for r in c["sources"]}
                c["notes"] = article_notes(c, cur)
                if not c["sources"]:
                    lst(t, c["kind"], line + " — laws.json에 조문 원문이 없다", "no_source")
                else:
                    c["profile"] = str(profile)
                    c["line"] = line
                    memo.append(c)
    memo.sort(key=lambda c: (KIND_ORDER[c["kind"]], c["target"], c["law"], c["effective"] or ""))
    return memo, listed


def render(entry, memo, week):
    """통과한 메모 → Linear 이슈 본문 (마크다운)."""
    one = lambda s: " ".join(str(s).split())  # noqa: E731
    out = [f"**{one(memo.get('subject', ''))}**", "",
           f"신호: {KIND_KO[entry['kind']]} · {entry['law']} {arts_label(entry['articles'])} (시행 {entry['effective']})", "",
           "> 결론이 아니라 쟁점과 질문이다. 인용은 받아 온 원문과 글자 단위로 대조했다(`check_memo`). 판단 · 질의 · 레포 변경은 사람이 한다.", ""]
    for it in memo.get("issues") or []:
        out.append(f"### {it.get('id')}. {one(it.get('title', ''))} — 닿을 확신 {it.get('confidence')}")
        for c in it.get("clauses") or []:
            out += [f"- **조문** {c.get('locator')} (`{c.get('source')}`)", f"  > {one(c.get('quote', ''))}"]
        for f in it.get("facts") or []:
            out.append(f"- **우리 사실** {one(f.get('fact', ''))} — 프로필 「{f.get('from')}」")
        for title, key in (("가르는 질문", "deciding_questions"), ("낮은 비용의 대응", "low_cost_actions"), ("이러면 전문가", "expert_needed_when")):
            vals = it.get(key) or []
            if vals:
                out.append(f"- **{title}**")
                out += [f"  - {one(v)}" for v in vals]
        if it.get("official_channel"):
            out.append(f"- **공식 질의 통로** {one(it['official_channel'])}")
        out.append("")
    if memo.get("not_covered"):
        out += ["### 못 본 것 (받아 온 원문이 없다)"] + [f"- {one(x)}" for x in memo["not_covered"]] + [""]
    out.append(f"원문 · 메모: `radar-snapshots/legal/{week}/{entry['dir']}/` · 역할 정책 `roles/legal.yaml` · 설계 `docs/design/role-legal.md` (HYO-305)")
    return "\n".join(out)


def summary_body(week, rows):
    out = [f"{week} 규제 신호 중 **메모 없이 사람이 볼 것**이다 (법무 메모 단계, HYO-305). 기준선 신호는 빼고 적는다.", ""]
    out += [f"- [{r['target']}] {r['line']}" for r in rows]
    out += ["", f"전체 기록: `radar-snapshots/legal/{week}/index.json` · 원신호: `radar-snapshots/regulation/{week}/`"]
    return "\n".join(out)


def main(argv=None, linear=None, bin=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--watch-root", required=True, help="ADR repo regulation/ 폴더 (대상마다 fact-profile.md)")
    ap.add_argument("--snapshots", required=True, help="radar-snapshots 폴더")
    ap.add_argument("--week", required=True, help="YYYY-Www")
    ap.add_argument("--out", help="출력 폴더 (기본 <snapshots>/legal/<주>)")
    ap.add_argument("--policy", default=str(DEFAULT_POLICY), help="역할 정책 파일")
    ap.add_argument("--include-baseline", action="store_true", help="기준선 신호도 메모한다 (손으로 돌릴 때)")
    ap.add_argument("--max", type=int, help="이번에 돌릴 세션 상한 — 정책 상한보다 낮게만")
    ap.add_argument("--no-linear", action="store_true", help="Linear에 올리지 않는다")
    ap.add_argument("--dry-run", action="store_true", help="후보 · 목록 · 명령만 출력한다 (모델 · 파일 · Linear 없음)")
    a = ap.parse_args(argv)
    if not WEEK_RE.match(a.week):
        raise SystemExit(f"주 형식이 아니다: {a.week}")
    pol = rp.load(a.policy)
    snaps = Path(a.snapshots)
    out = Path(a.out) if a.out else snaps / "legal" / a.week
    index = _load(out / "index.json") or {}
    # 다시 돌릴 때: 통과 · 검사 실패는 그대로 둔다(같은 입력이면 같은 일) — 실행 실패(로그인 · 한도 · 시간)만 다시 시도한다
    index["memos"] = [m for m in index.get("memos", []) if m.get("status") != "run_failed"]
    have = {m["key"]: m for m in index["memos"]}
    cands, listed = candidates(snaps / "regulation", a.week, a.watch_root, a.include_baseline, done_before(out.parent, a.week))
    cap = pol["limits"]["sessions_per_week"] if a.max is None else min(a.max, pol["limits"]["sessions_per_week"])
    left = cap - len(have)
    todo = []
    for c in cands:
        if c["key"] in have:
            continue
        if left <= 0:
            listed.append({"target": c["target"], "kind": c["kind"], "line": c["line"] + f" — 한 주 상한 {cap}을 넘어 메모 안 씀", "reason": "cap"})
            continue
        left -= 1
        todo.append(c)
    print(f"법무 메모 {a.week}: 후보 {len(cands)} · 이번에 돌림 {len(todo)} · 이미 함 {len(have)} · 목록만 {len(listed)} (상한 {cap})")
    for r in listed:
        print(f"  목록 [{r['target']}] {r['line']}")
    if a.dry_run:
        for c in todo:
            print(f"  돌릴 것 [{c['target']}] {c['line']} · 원문 {sorted(c['sources'])}")
        print("  명령: " + " ".join(x if len(x) < 60 else x[:57] + "…" for x in rp.claude_cmd(pol, bin)))
        print("(--dry-run: 돌리지 않았다)")
        return 0
    if not todo and not listed and not index["memos"]:
        print("신호 없음 — 아무것도 쓰지 않는다")
        return 0
    memos = list(index.get("memos", []))
    per_target = {}
    for m in memos:
        per_target[m["target"]] = per_target.get(m["target"], 0) + 1
    failed = False
    for c in todo:
        per_target[c["target"]] = n = per_target.get(c["target"], 0) + 1
        rel = f"{c['target']}/{n:02d}-{slug(c['law'])}"
        # 파일마다 출처의 등급 — 실행기가 역할의 grades · 자리 등급과 대 본다 (사실 프로필 D1 · 검토 범위 D1 · 법령 원문 D0)
        files = {"fact-profile.md": {"text": Path(c["profile"]).read_text(encoding="utf-8"), "grade": "D1", "origin": git_origin(c["profile"])},
                 "scope.md": {"text": scope_text(c), "grade": "D1", "origin": "collector/regulation/memo.py scope_text"},
                 **{r: {"text": t, "grade": "D0", "origin": c["origins"][r]} for r, t in c["sources"].items()}}
        try:
            res = rp.run(pol, files, scope_text(c) + "\n" + PROMPT_TAIL, keep=out / rel, keep_copy=("scope.md",), bin=bin)
        except rp.PolicyError as e:   # 정책 밖 입력 — 실행하지 않았다
            res = {"status": "run_failed", "errors": [f"정책: {e}"], "meta": {}, "output": None}
        entry = {k: c.get(k) for k in ("key", "target", "law", "kind", "articles", "effective", "baseline")}
        entry.update(status=res["status"], errors=res["errors"][:10], dir=rel, meta=res["meta"], linear=None)
        failed = failed or res["status"] == "run_failed"
        print(f"  메모 [{c['target']}] {c['line']} → {res['status']}" + (f" ({res['errors'][0][:120]})" if res["errors"] else ""))
        if res["output"] is not None and res["status"] == "passed":
            entry["_memo"] = res["output"]
        memos.append(entry)
    index.update(week=a.week, policy={"role": pol["role"], "file": "roles/" + Path(pol["_path"]).name, "sha256": pol["_sha256"],
                                      "limits": pol["limits"], "engine": pol["engine"]},
                 cap=cap, memos=memos, listed=listed)
    if todo:
        index["cli_version"] = rp.cli_version(bin)
    # Linear (A2) — 통과한 메모마다 이슈 · 메모 없이 볼 것 요약 이슈 하나
    key = None if a.no_linear else health.env_value("LINEAR_API_KEY")
    index["linear"] = "off" if a.no_linear else ("ok" if key or linear else "no_key")
    client = linear or (health.Linear(key) if key else None)
    if client and not a.no_linear:
        for m in memos:
            if m["status"] != "passed" or m.get("linear"):
                continue
            memo = m.pop("_memo", None) or _load(out / m["dir"] / pol["output"])
            title = f"[규제 메모] {m['target']} · {m['law']} {arts_label(m['articles'])} — {KIND_KO[m['kind']]} {m['effective']}"
            try:
                m["linear"] = client.create(title, render(m, memo, a.week))["identifier"]
                print(f"  Linear {m['linear']} {title}")
            except Exception as e:  # noqa: BLE001 — 한 건이 실패해도 나머지는 올린다
                m["linear_error"] = f"{type(e).__name__}: {str(e)[:200]}"
                index["linear"], failed = "error", True
        rows = [r for r in listed if r["reason"] != "baseline"]
        rows += [{"target": m["target"], "line": f"{KIND_KO[m['kind']]} · {m['law']} {arts_label(m['articles'])} — 메모 {m['status']}: "
                  f"{(m['errors'] or [''])[0][:120]}"} for m in memos if m["status"] != "passed"]
        if rows and not index.get("summary_issue"):
            try:
                index["summary_issue"] = client.create(f"[규제 신호] {a.week} — 메모 없이 볼 것 {len(rows)}건", summary_body(a.week, rows))["identifier"]
                print(f"  Linear {index['summary_issue']} 요약 {len(rows)}건")
            except Exception as e:  # noqa: BLE001
                index["summary_issue_error"] = f"{type(e).__name__}: {str(e)[:200]}"
                index["linear"], failed = "error", True
    for m in memos:
        m.pop("_memo", None)
    out.mkdir(parents=True, exist_ok=True)
    (out / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"  기록 {out / 'index.json'} · Linear {index['linear']}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
