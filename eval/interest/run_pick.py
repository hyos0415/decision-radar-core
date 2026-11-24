"""주 10건 고르기 평가 (HYO-47, 등록: `eval/interest/prereg-2026-11-24-expand.md` 「주 10건 고르기를 잰다」).

  python eval/interest/run_pick.py cands --snapshots-root ../radar-snapshots --work <작업>     # 후보 · 평가 대상 (모델 없음)
  python eval/interest/run_pick.py rate  --work <작업> [--engine stub]                         # 평가자: 후보 본문 → 0~3 (≤100개/세션)
  python eval/interest/run_pick.py pick  --work <작업> [--engine stub]                         # 제품 choose_week 그대로 (주 × 깊이 + 반복)
  python eval/interest/run_pick.py score --work <작업>
이어서 돌릴 수 있다 — 있는 raw 파일은 다시 만들지 않는다.
"""
import argparse
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from pipeline import interest as PI                         # noqa: E402
import run_expand as E                                        # noqa: E402
import run_interest as RI                                     # noqa: E402

HERE = Path(__file__).resolve().parent
WEEKS = E.WEEKS
ACTIVE8 = ["hybrid-sparse-retrieval", "embeddings-rerankers", "graph-rag", "vector-index-efficiency",
           "agent-runtime", "llm-eval", "small-local-models", "guardrails-pii"]
DEPTHS = (30, 60, 100)
RATE_BATCH = 100
SEED = 20261124


def read_json(p):
    return json.loads(Path(p).read_text(encoding="utf-8"))


def write_json(p, obj):
    Path(p).parent.mkdir(parents=True, exist_ok=True)
    Path(p).write_text(json.dumps(obj, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")


def profile8():
    prof = read_json(HERE / "profile-w46.json")
    prof["interests"] = [it for it in prof["interests"] if it["id"] in ACTIVE8]
    return prof


def labels_all(work):
    """gold-v2 + 지금까지 새 판정 전부 — {관심사: {문서: {grade, why}}} (앞의 것이 이긴다)."""
    out = read_json(HERE / "gold-v2.json")
    for f in ("gold-expand.json", "gold-expand-60.json", "gold-expand-100.json"):
        for i, docs in read_json(HERE / f).items():
            for d, v in docs.items():
                out.setdefault(i, {}).setdefault(d, v)
    return out


def build_per(week, depth, runs, labels, items):
    """제품 interest.run이 만드는 per[관심사]['picks'] 모양 — 등급 2만, 검색 순위순."""
    per = {}
    for i in ACTIVE8:
        rows = []
        for n, d in enumerate(runs[i][:depth], 1):
            lab = labels.get(i, {}).get(d)
            if lab and lab["grade"] == 2 and d in items:
                x = items[d]
                rows.append({"id": d, "title": x.get("title"), "url": x.get("url"), "source": x.get("source"), "rank": n, "grade": 2, "why": lab["why"]})
        per[i] = {"topic": next(it["topic"] for it in profile8()["interests"] if it["id"] == i), "picks": rows, "topical": []}
    return per


def cmd_cands(a):
    work, labels = Path(a.work), labels_all(a.work)
    docs = {}
    depths = tuple(int(x) for x in a.depths.split(",")) if a.depths else DEPTHS
    for w in WEEKS:
        items = {it["id"]: it for it in RI.lane_b_items(Path(a.snapshots_root) / w)}
        runs = read_json(Path(a.src) / w / "R1d100.json")
        for depth in depths:
            per = build_per(w, depth, runs, labels, items)
            cands = PI.pick_candidates(per)
            write_json(work / "cands" / f"{w}-{depth}.json", {"per": per, "cands": cands})
            for c in cands:
                docs.setdefault(c["id"], {"id": c["id"], "title": c["title"], "source": c["source"], "week": w,
                                           "text": " ".join(PI.item_text(items[c["id"]]).split())[:PI.BODY_CHARS], "interests": []})["interests"].append(c["interest"])
            print(f"{w} 깊이 {depth}: 후보 {len(cands)}")
    if a.depths:      # 일부 깊이만 다시 만들 때는 평가 대상 · 평가 파일을 건드리지 않는다 (이미 매긴 점수 재사용)
        rated = ratings(work)
        miss = [d for d in docs if d not in rated]
        print(f"평가 점수 없는 후보 {len(miss)}개" + (" — rate를 먼저 돌린다" if miss else ""))
        return
    write_json(work / "rate_docs.json", list(docs.values()))
    print(f"평가 대상 글 {len(docs)}개 · 세션 {-(-len(docs) // RATE_BATCH)}")


RATE_SYSTEM = """너는 기술 스택 관리자의 조수다. 사용자의 관심사 정의와 글 목록을 받는다. 글마다 **사용자가 직접 받아서 실험해 볼 가치**를 0~3으로 매긴다.

점수
- 3: 사용자의 관심사에 직접 닿는 **특정한 새** 도구 · 모델 · 라이브러리 · 기법이고, 받아서 돌려 볼 수 있다(코드 · 가중치 · 논문 + 구현). 지금 해 볼 가치가 확실하다.
- 2: 해 볼 만하다. 관심사에 닿고 새것이지만 확실하지는 않다(초기 · 작은 개선 · 간접적).
- 1: 참고 정도. 관심사와 닿아 있으나 실험할 대상은 아니다(의견 · 토론 · 일반 소식 · 서베이).
- 0: 불필요. 홍보 · 제품 소개 · 이미 아는 것 자체 · 스택 밖 · 관심사 밖.

규칙
- 글의 제목과 본문 앞부분만 본다. 링크를 따라가지 않는다. 관심사의 「이미 아는 것」을 다룬 글은 그것의 큰 새 버전이 아니면 낮게 준다.
- 목록의 모든 번호에 정확히 한 번씩 답한다. why는 한국어 한 줄(40자 안쪽)."""
RATE_SCHEMA = {"type": "object", "required": ["labels"], "properties": {"labels": {"type": "array", "items": {
    "type": "object", "required": ["n", "score", "why"],
    "properties": {"n": {"type": "integer"}, "score": {"type": "integer", "enum": [0, 1, 2, 3]}, "why": {"type": "string"}}}}}}


def call_rate(user, model, timeout=900):
    b = os.environ.get("RADAR_CLAUDE_BIN") or shutil.which("claude") or "claude"
    cmd = [b, "-p", "--output-format", "json", "--system-prompt", RATE_SYSTEM, "--json-schema", json.dumps(RATE_SCHEMA, ensure_ascii=False),
           "--tools", "", "--setting-sources", "", "--no-session-persistence", "--model", model, "--effort", "medium", "--permission-mode", "dontAsk"]
    env = {k: v for k, v in os.environ.items() if k not in PI.STRIP_ENV}
    with tempfile.TemporaryDirectory(prefix="radar-rate-") as run:
        p = subprocess.run(cmd, input=user.encode("utf-8"), capture_output=True, cwd=run, env=env, timeout=timeout)
    res = json.loads(p.stdout.decode("utf-8"))
    if res.get("is_error") or res.get("structured_output") is None:
        raise SystemExit(f"claude 실패: {res.get('subtype')} {str(res.get('result'))[:300]}")
    return res["structured_output"], res


def profile_text(prof):
    return "\n".join(f"- {it['id']} ({it['topic']}): {it.get('description') or ''}"
                     + (f" · 이미 아는 것: {', '.join(it['examples'])}" if it.get("examples") else "")
                     + (f" · 관련: {', '.join(it['relates_to'])}" if it.get("relates_to") else "") for it in prof["interests"])


def cmd_rate(a):
    work = Path(a.work)
    docs = read_json(work / "rate_docs.json")
    prof = profile8()
    order = list(range(len(docs)))
    random.Random(SEED).shuffle(order)
    nb = -(-len(docs) // RATE_BATCH)
    size = -(-len(docs) // nb)
    for b in range(nb):
        path = work / "rate" / f"{b}.json"
        if path.exists():
            continue
        part = [docs[k] for k in order[b * size:(b + 1) * size]]
        listing = "\n\n".join(f"[{n}]\n제목: {d['title']}\n출처: {d['source']}\n본문 앞부분: {d['text']}" for n, d in enumerate(part, 1))
        user = f"관심사:\n{profile_text(prof)}\n\n글 {len(part)}개:\n\n{listing}"
        for attempt in (1, 2):
            if a.engine == "stub":
                so, res = {"labels": [{"n": n, "score": n % 4, "why": "stub"} for n in range(1, len(part) + 1)]}, {}
            else:
                so, res = call_rate(user, "claude-sonnet-5-5")
            got = {x["n"]: x for x in so.get("labels") or [] if isinstance(x.get("n"), int) and 1 <= x["n"] <= len(part)}
            if len(got) == len(part):
                break
            print(f"  세션 {b} 시도 {attempt}: 번호 {len(got)}/{len(part)}")
        if len(got) != len(part):
            raise SystemExit(f"세션 {b}: 두 번 다 번호가 어긋났다")
        write_json(path, {"ids": [d["id"] for d in part], "labels": {part[n - 1]["id"]: {"score": x["score"], "why": x["why"]} for n, x in got.items()},
                          "usage": res.get("usage"), "cost_usd_equiv": res.get("total_cost_usd"), "engine": a.engine})
        print(f"  세션 {b}: {len(part)}개 · 3점 {sum(x['score'] == 3 for x in got.values())} · 2점 {sum(x['score'] == 2 for x in got.values())}")


def ratings(work):
    out = {}
    for p in sorted((Path(work) / "rate").glob("*.json")):
        out.update({d: v["score"] for d, v in read_json(p)["labels"].items()})
    return out


def cmd_pick(a):
    work, prof = Path(a.work), profile8()
    reps = {"P1@60": (60, 0), "P1@100": (100, 0), "P1@100r": (100, 1), "P1@30": (30, 0), "P1@30r": (30, 1), "P1@60r": (60, 1)}
    only = set(a.arms.split(",")) if a.arms else set(reps)
    for w in WEEKS:
        for name, (depth, rep) in reps.items():
            if name not in only:
                continue
            path = work / "pick" / f"{w}-{name}.json"
            if path.exists():
                continue
            d = read_json(work / "cands" / f"{w}-{depth}.json")
            engine = a.engine
            picks, info = PI.choose_week(d["per"], prof, engine, PI.DEFAULT_MODEL)
            write_json(path, {"week": w, "arm": name, "picks": picks, "info": info})
            print(f"  {w} {name}: 후보 {info['candidates']} → {len(picks)}건 ({info.get('engine')})")


def cmd_score(a):
    work, prof = Path(a.work), profile8()
    rate = ratings(work)
    rows = {}
    rng = random.Random(SEED)
    for w in WEEKS:
        for depth in DEPTHS:
            d = read_json(work / "cands" / f"{w}-{depth}.json")
            cands = d["cands"]
            sc = {c["id"]: rate.get(c["id"]) for c in cands}
            miss = [k for k, v in sc.items() if v is None]
            if miss:
                raise SystemExit(f"평가 없는 후보 {len(miss)}개 ({w} 깊이 {depth}) — rate를 먼저 돌린다")
            n3 = sum(v == 3 for v in sc.values())

            def stat(ids):
                s = [sc[i] for i in ids]
                return {"mean": round(sum(s) / len(s), 3), "ge2": round(sum(x >= 2 for x in s) / len(s), 3),
                        "got3": sum(x == 3 for x in s), "of3": n3, "n": len(s)}
            arms = {"P3 규칙": [x["id"] for x in PI.pick_fallback(cands, prof)]}
            rnd = [stat(rng.sample([c["id"] for c in cands], min(10, len(cands)))) for _ in range(200)]
            rows[(w, depth, "P4 무작위")] = {"mean": round(sum(r["mean"] for r in rnd) / 200, 3), "ge2": round(sum(r["ge2"] for r in rnd) / 200, 3),
                                          "got3": round(sum(r["got3"] for r in rnd) / 200, 2), "of3": n3, "n": 10}
            rows[(w, depth, "P3 규칙")] = stat(arms["P3 규칙"])
            rows[(w, depth, "oracle 상위 10")] = stat([i for i, _ in sorted(sc.items(), key=lambda kv: -kv[1])[:10]])
            for name in {30: ("P1@30", "P1@30r"), 60: ("P1@60", "P1@60r"), 100: ("P1@100", "P1@100r")}[depth]:
                f = work / "pick" / f"{w}-{name}.json"
                if f.exists():
                    rows[(w, depth, name)] = stat([p["id"] for p in read_json(f)["picks"]])
            rows[(w, depth, "후보")] = {"n": len(cands), "mean": round(sum(sc.values()) / len(sc), 3), "of3": n3}
    out = {f"{w}|{dp}|{arm}": v for (w, dp, arm), v in rows.items()}
    write_json(work / "score_pick.json", out)
    arms = ["P1@30", "P1@30r", "P1@60", "P1@60r", "P1@100", "P1@100r", "P3 규칙", "P4 무작위", "oracle 상위 10", "후보"]
    print("주 · 팔 별 평균 점수 (3점 만점)")
    for arm in arms:
        if arm in ("P3 규칙", "P4 무작위", "oracle 상위 10", "후보"):
            for dp in DEPTHS:
                v = [rows[(w, dp, arm)]["mean"] for w in WEEKS]
                print(f"{arm:12} 깊이{dp:>4}  주별 {v}  평균 {round(sum(v) / len(v), 3)}")
        else:
            dp = int(arm.split("@")[1].rstrip("r"))
            v = [rows[(w, dp, arm)]["mean"] for w in WEEKS if (w, dp, arm) in rows]
            if v:
                print(f"{arm:12} 주별 {v}  평균 {round(sum(v) / len(v), 3)}  점수3 잡음 {[rows[(w, dp, arm)]['got3'] for w in WEEKS if (w, dp, arm) in rows]} / {[rows[(w, dp, arm)]['of3'] for w in WEEKS if (w, dp, arm) in rows]}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("cands")
    p.add_argument("--snapshots-root", required=True)
    p.add_argument("--work", required=True)
    p.add_argument("--src", required=True, help="R1d100.json이 든 작업 폴더 (<주>/R1d100.json)")
    p.add_argument("--depths", default="", help="쉼표로 구분한 깊이만 만든다(예: 30). 평가 대상은 건드리지 않는다")
    for name in ("rate", "pick"):
        p = sub.add_parser(name)
        p.add_argument("--work", required=True)
        p.add_argument("--engine", choices=("claude", "stub"), default="claude")
        if name == "pick":
            p.add_argument("--arms", default="", help="쉼표로 구분한 팔만 돌린다(예: P1@30,P1@30r,P1@60r)")
    p = sub.add_parser("score")
    p.add_argument("--work", required=True)
    a = ap.parse_args(argv)
    {"cands": cmd_cands, "rate": cmd_rate, "pick": cmd_pick, "score": cmd_score}[a.cmd](a)


if __name__ == "__main__":
    main()
