"""관심사 질의 1단계 — GitHub topic 색인(R1) · 모델 질의 확장(R2). 등록: `eval/interest/prereg-2026-11-24-expand.md` (HYO-47).

  python eval/interest/run_expand.py rank   --snapshots-root ../radar-snapshots --out <작업>          # R0 · R1 (모델 없음)
  python eval/interest/run_expand.py expand --snapshots-root ../radar-snapshots --out <작업> [--engine stub]  # 주마다 claude -p 1
  python eval/interest/run_expand.py rank2  --snapshots-root ../radar-snapshots --out <작업>          # R2 (모델 없음)
  python eval/interest/run_expand.py pool   --out <작업>                                              # 세 팔 상위 30의 미판정 → pool.json
  python eval/interest/run_interest.py judge --pool <작업>/pool.json --snapshots-root ../radar-snapshots \
      --profile eval/interest/profile-w46.json --out <작업>/judge                                     # 관심사마다 claude -p
  python eval/interest/run_expand.py score  --snapshots-root ../radar-snapshots --out <작업> [--new-gold <작업>/judge/labels.json]
"""
import argparse
import json
import os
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

from pipeline import interest as PI                        # noqa: E402  제품 BM25 그대로
import run_interest as RI                                    # noqa: E402  판정 · 지표 · bootstrap 그대로

HERE = Path(__file__).resolve().parent
WEEKS = ["2026-W43", "2026-W44", "2026-W45", "2026-W46"]
ARMS = ("R0", "R1", "R2", "R3a", "R3b")
R3_WEIGHTS = {"R3a": 2, "R3b": 4}      # 원 질의 가중치 (등록 변경 2026-11-24) — 확장 질의는 1
K = 60                       # 순위 길이 (제품 TOPK) — 주 지표는 @30
RRF_K = 60
PRF_TOP = 10                 # 확장 세션에 보이는 관심사별 R1 상위 제목 수
MAX_EXTRA = 3
MODEL = "claude-sonnet-5-5"


def read_json(p):
    return json.loads(Path(p).read_text(encoding="utf-8"))


def write_json(p, obj):
    Path(p).parent.mkdir(parents=True, exist_ok=True)
    Path(p).write_text(json.dumps(obj, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")


def profile():
    return {it["id"]: it for it in RI.active_interests(read_json(HERE / "profile-w46.json"))}


def queries():
    return {r["interest"]: r["text"] for r in map(json.loads, (HERE / "queries-v2.jsonl").read_text(encoding="utf-8").splitlines())
            if r["lang"] == "en"}


def index_for(snapshot, topics):
    """제품 BM25 색인 — R0는 topic 색인을 끄고, R1 · R2는 켠다 (`pipeline.interest.INDEX_TOPICS`, 색인 만들 때만 읽는다).
    잴 때(11/24)는 item_text를 바꿔 끼웠다 — 채택 뒤 제품 index_text로 옮겼고 같은 글을 만든다 (test_interest)."""
    lane_b = RI.lane_b_items(snapshot)
    orig = PI.INDEX_TOPICS
    PI.INDEX_TOPICS = topics
    try:
        return PI.BM25(lane_b), {it["id"]: it for it in lane_b}
    finally:
        PI.INDEX_TOPICS = orig


def rrf(lists, k=RRF_K, depth=K, weights=None):
    score = {}
    for n, rows in enumerate(lists):
        w = weights[n] if weights else 1.0
        for r, d in enumerate(rows, 1):
            score[d] = score.get(d, 0.0) + w / (k + r)
    return [d for d, _ in sorted(score.items(), key=lambda kv: (-kv[1], kv[0]))][:depth]


def cmd_rank(a):
    qs, out = queries(), Path(a.out)
    for w in WEEKS:
        for arm, topics in (("R0", False), ("R1", True)):
            idx, _ = index_for(Path(a.snapshots_root) / w, topics)
            write_json(out / w / f"{arm}.json", {i: [d for d, _ in idx.search(q, K)] for i, q in qs.items()})
        print(f"{w}: R0 · R1")


EXPAND_SYSTEM = """너는 검색 질의를 다듬는 조수다. 관심사마다 정의(카드)와, 지금 질의로 찾은 이번 주 상위 글 제목들을 받는다.
그 관심사에 속하는데 **지금 질의 낱말로는 걸리지 않았을 글**을 찾을 영어 키워드 질의를 관심사마다 0~3개 만든다.

규칙
- 질의는 영어 낱말 목록 (예: "coding agent fleet, worktree manager, parallel sessions"). 문장 아님, 10낱말 안쪽
- 지금 질의와 같은 낱말을 되풀이하지 않는다. 동의어 · 하위 주제 · 커뮤니티에서 실제로 쓰는 표현 · 제품 범주 이름을 쓴다
- 상위 제목이 이미 관심사를 잘 덮으면 0개도 된다. 관심사 밖으로 넓히지 않는다(카드의 제외를 지킨다)
- 모든 관심사 id에 정확히 한 번씩 답한다"""
EXPAND_SCHEMA = {"type": "object", "required": ["queries"], "properties": {"queries": {"type": "array", "items": {
    "type": "object", "required": ["interest", "extra"], "properties": {
        "interest": {"type": "string"}, "extra": {"type": "array", "items": {"type": "string"}, "maxItems": MAX_EXTRA}}}}}}


def call_expand(user, model=MODEL, timeout=900):
    b = os.environ.get("RADAR_CLAUDE_BIN") or shutil.which("claude") or "claude"
    cmd = [b, "-p", "--output-format", "json", "--system-prompt", EXPAND_SYSTEM, "--json-schema", json.dumps(EXPAND_SCHEMA),
           "--tools", "", "--setting-sources", "", "--no-session-persistence", "--model", model, "--effort", "medium",
           "--permission-mode", "dontAsk"]
    env = {k: v for k, v in os.environ.items() if k not in RI.STRIP_ENV}
    with tempfile.TemporaryDirectory(prefix="radar-expand-") as run:
        p = subprocess.run(cmd, input=user.encode("utf-8"), capture_output=True, cwd=run, env=env, timeout=timeout)
    res = json.loads(p.stdout.decode("utf-8"))
    if res.get("is_error") or res.get("structured_output") is None:
        raise SystemExit(f"claude 실패: {res.get('subtype')} {str(res.get('result'))[:300]}")
    return res["structured_output"], res


def check_expand(so, ids):
    got = {}
    for x in (so or {}).get("queries") or []:
        if x.get("interest") in ids and x["interest"] not in got:
            got[x["interest"]] = [q.strip() for q in (x.get("extra") or []) if isinstance(q, str) and q.strip()][:MAX_EXTRA]
    return got, [i for i in ids if i not in got]


def cmd_expand(a):
    prof, qs, out = profile(), queries(), Path(a.out)
    for w in WEEKS:
        path = out / w / "expand.json"
        if path.exists():
            continue
        r1 = read_json(out / w / "R1.json")
        _, by = index_for(Path(a.snapshots_root) / w, True)
        blocks = []
        for i in qs:
            titles = "\n".join(f"  - {(by[d].get('title') or d)[:120]}" for d in r1[i][:PRF_TOP])
            blocks.append(f"### {i}\n{RI.interest_card(prof[i])}\n지금 질의: {qs[i]}\n지금 질의 상위 {PRF_TOP} 제목:\n{titles}")
        user = "\n\n".join(blocks)
        for attempt in (1, 2):
            if a.engine == "stub":
                so, res = {"queries": [{"interest": i, "extra": [f"{i} stub"]} for i in qs]}, {}
            else:
                so, res = call_expand(user)
            got, missing = check_expand(so, list(qs))
            if not missing:
                break
            print(f"  {w} 시도 {attempt}: 빠진 관심사 {missing}")
        if missing:
            raise SystemExit(f"{w}: 두 번 다 관심사가 빠졌다 {missing}")
        write_json(path, {"week": w, "engine": a.engine, "model": MODEL if a.engine != "stub" else None, "extra": got,
                          "usage": res.get("usage"), "cost_usd_equiv": res.get("total_cost_usd")})
        print(f"{w}: 확장 질의 {sum(len(v) for v in got.values())}개")


def cmd_rank2(a):
    qs, out = queries(), Path(a.out)
    for w in WEEKS:
        ex = read_json(out / w / "expand.json")["extra"]
        idx, _ = index_for(Path(a.snapshots_root) / w, True)
        r2 = {}
        for i, q in qs.items():
            lists = [[d for d, _ in idx.search(x, K)] for x in [q, *ex.get(i, [])]]
            r2[i] = rrf(lists)
        write_json(out / w / "R2.json", r2)
        print(f"{w}: R2")


def cmd_rank3(a):
    qs, out = queries(), Path(a.out)
    for w in WEEKS:
        ex = read_json(out / w / "expand.json")["extra"]
        idx, _ = index_for(Path(a.snapshots_root) / w, True)
        for arm, wt in R3_WEIGHTS.items():
            res = {}
            for i, q in qs.items():
                lists = [[d for d, _ in idx.search(x, K)] for x in [q, *ex.get(i, [])]]
                res[i] = rrf(lists, weights=[wt] + [1.0] * (len(lists) - 1))
            write_json(out / w / f"{arm}.json", res)
        print(f"{w}: R3a · R3b")


def gold_all(new_gold=None):
    g = {i: {d: v["grade"] for d, v in docs.items()} for i, docs in read_json(HERE / "gold-v2.json").items()}
    if new_gold and Path(new_gold).exists():
        for i, docs in read_json(new_gold).items():
            for d, v in docs.items():
                g.setdefault(i, {}).setdefault(d, v["grade"])        # 얼린 판정이 이긴다
    return g


def cmd_pool(a):
    out, gold = Path(a.out), gold_all()
    pool, seen = {}, set()
    for w in WEEKS:
        runs = {arm: read_json(out / w / f"{arm}.json") for arm in ARMS}
        for i in gold:
            for arm in ARMS:
                for d in runs[arm].get(i, [])[:RI.K_DOCS]:
                    if d not in gold[i] and (i, d) not in seen:
                        seen.add((i, d))
                        pool.setdefault(i, []).append([w, d])
    write_json(out / "pool.json", pool)
    n = sum(len(v) for v in pool.values())
    print(f"미판정 {n}쌍 · 관심사 {len(pool)} · 세션 ≈ {sum(-(-len(v) // RI.BATCH_MAX) for v in pool.values())}")


def cmd_score(a):
    out, gold = Path(a.out), gold_all(a.new_gold)
    week_ids = {w: {it["id"] for it in RI.lane_b_items(Path(a.snapshots_root) / w)} for w in WEEKS}
    rows = {}
    for w in WEEKS:
        runs = {arm: read_json(out / w / f"{arm}.json") for arm in ARMS}
        for i, grades in gold.items():
            g = {d: v for d, v in grades.items() if d in week_ids[w]}
            for arm in ARMS:
                ranked = [(d, 0) for d in runs[arm].get(i, [])]
                for mg in (1, 2):
                    rows[(arm, w, i, mg, 30)] = RI.per_query_metrics(ranked, g, mg)
                    rows[(arm, w, i, mg, 60)] = recall_at(ranked, g, mg, 60)

    def macro(arm, key, mg=1, depth=30):
        vals = [rows[(arm, w, i, mg, depth)][key] for w in WEEKS for i in gold if rows[(arm, w, i, mg, depth)][key] is not None]
        return round(sum(vals) / len(vals), 3) if vals else None, len(vals)

    table = {arm: {"recall30": macro(arm, "recall")[0], "n": macro(arm, "recall")[1], "recall30_grade2": macro(arm, "recall", 2)[0],
                   "ndcg10": macro(arm, "ndcg10")[0], "judged30": macro(arm, "judged")[0], "recall60": macro(arm, "recall", 1, 60)[0]}
             for arm in ARMS}

    def diff(x, y):
        d = {}
        for i in gold:
            for w in WEEKS:
                rx, ry = rows[(x, w, i, 1, 30)]["recall"], rows[(y, w, i, 1, 30)]["recall"]
                if rx is not None and ry is not None:
                    d.setdefault(i, []).append(rx - ry)
        flat = [v for vs in d.values() for v in vs]
        wins, losses = sum(v > 0 for v in flat), sum(v < 0 for v in flat)
        return {"mean": round(sum(flat) / len(flat), 3) if flat else None, "ci95_cluster": RI.cluster_ci(d),
                "wins": wins, "losses": losses, "ties": len(flat) - wins - losses}

    comps = {"R1-R0": diff("R1", "R0"), "R2-R1": diff("R2", "R1"), "R2-R0": diff("R2", "R0"),
             "R3a-R1": diff("R3a", "R1"), "R3b-R1": diff("R3b", "R1"), "R3a-R2": diff("R3a", "R2"), "R3b-R2": diff("R3b", "R2")}
    cost = [read_json(out / w / "expand.json") for w in WEEKS]
    res = {"weeks": WEEKS, "table": table, "comparisons": comps,
           "expand": {"sessions": sum(1 for c in cost if c.get("engine") != "stub"),
                      "input_tokens": sum(((c.get("usage") or {}).get("input_tokens") or 0) for c in cost),
                      "output_tokens": sum(((c.get("usage") or {}).get("output_tokens") or 0) for c in cost)},
           "new_gold": a.new_gold}
    write_json(out / "score.json", res)
    print(json.dumps({k: res[k] for k in ("table", "comparisons", "expand")}, ensure_ascii=False, indent=1))


def recall_at(ranked, grades, mg, depth):
    top = {d for d, _ in ranked[:depth]}
    rel = {d for d, g in grades.items() if g >= mg}
    return {"recall": (len(rel & top) / len(rel)) if rel else None}


R4_ORIG_WEIGHT = 3          # R4b — 원 질의 가중치 (등록 변경 60dfd61, 격자 고정)
ARMS4 = ("R1", "R4a", "R4b")


def alias_queries(it):
    """관심사 → 별칭마다 · 예시마다 · 영어 머리말 1개 (등록: 별칭 단위 질의 분해). 중복 · 빈 값은 뺀다."""
    out, seen = [], set()
    for q in [RI.TOPIC_EN[it["id"]], *(it.get("aliases") or []), *(it.get("examples") or [])]:
        k = q.strip().lower()
        if k and k not in seen:
            seen.add(k)
            out.append(q.strip())
    return out


def cmd_rank4(a):
    prof, qs, out = profile(), queries(), Path(a.out)
    for w in WEEKS:
        idx, _ = index_for(Path(a.snapshots_root) / w, True)
        ra, rb, nq = {}, {}, {}
        for i, q in qs.items():
            lists = [[d for d, _ in idx.search(x, K)] for x in alias_queries(prof[i])]
            orig = [d for d, _ in idx.search(q, K)]
            ra[i] = rrf(lists)
            rb[i] = rrf([orig, *lists], weights=[R4_ORIG_WEIGHT] + [1.0] * len(lists))
            nq[i] = len(lists)
        write_json(out / w / "R4a.json", ra)
        write_json(out / w / "R4b.json", rb)
        print(f"{w}: R4a · R4b (관심사당 별칭 질의 {min(nq.values())}~{max(nq.values())}개)")


def cmd_pool60(a):
    out, gold = Path(a.out), gold_all(a.new_gold)
    pool, seen = {}, set()
    for w in WEEKS:
        runs = {arm: read_json(out / w / f"{arm}.json") for arm in ARMS4}
        for i in gold:
            for arm in ARMS4:
                for d in runs[arm].get(i, [])[:K]:
                    if d not in gold[i] and (i, d) not in seen:
                        seen.add((i, d))
                        pool.setdefault(i, []).append([w, d])
    write_json(out / "pool60.json", pool)
    n = sum(len(v) for v in pool.values())
    print(f"미판정 {n}쌍 · 관심사 {len(pool)} · 세션 {sum(-(-len(v) // RI.BATCH_MAX) for v in pool.values())}")


def cmd_score4(a):
    out, gold = Path(a.out), gold_all(a.new_gold)
    week_ids = {w: {it['id'] for it in RI.lane_b_items(Path(a.snapshots_root) / w)} for w in WEEKS}
    rows = {}
    for w in WEEKS:
        runs = {arm: read_json(out / w / f"{arm}.json") for arm in ARMS4}
        for i, grades in gold.items():
            g = {d: v for d, v in grades.items() if d in week_ids[w]}
            for arm in ARMS4:
                ranked = [(d, 0) for d in runs[arm].get(i, [])]
                for mg in (1, 2):
                    for depth in (30, 60):
                        rows[(arm, w, i, mg, depth)] = recall_at(ranked, g, mg, depth)
                rows[(arm, w, i, "nd")] = RI.per_query_metrics(ranked, g, 1)
                top = [d for d, _ in ranked[:K]]
                rows[(arm, w, i, "j60")] = sum(d in grades for d in top) / max(len(top), 1)

    def macro(arm, mg, depth):
        v = [rows[(arm, w, i, mg, depth)]["recall"] for w in WEEKS for i in gold if rows[(arm, w, i, mg, depth)]["recall"] is not None]
        return round(sum(v) / len(v), 3), len(v)

    table = {}
    for arm in ARMS4:
        nd = [rows[(arm, w, i, "nd")]["ndcg10"] for w in WEEKS for i in gold if rows[(arm, w, i, "nd")]["ndcg10"] is not None]
        j = [rows[(arm, w, i, "j60")] for w in WEEKS for i in gold]
        table[arm] = {"recall60": macro(arm, 1, 60)[0], "recall60_grade2": macro(arm, 2, 60)[0], "recall30": macro(arm, 1, 30)[0],
                      "ndcg10": round(sum(nd) / len(nd), 3), "judged60": round(sum(j) / len(j), 3), "n": macro(arm, 1, 60)[1]}

    def diff(x, y, depth, mg=1):
        d = {}
        for i in gold:
            for w in WEEKS:
                rx, ry = rows[(x, w, i, mg, depth)]["recall"], rows[(y, w, i, mg, depth)]["recall"]
                if rx is not None and ry is not None:
                    d.setdefault(i, []).append(rx - ry)
        flat = [v for vs in d.values() for v in vs]
        wins, losses = sum(v > 0 for v in flat), sum(v < 0 for v in flat)
        return {"mean": round(sum(flat) / len(flat), 3), "ci95_cluster": RI.cluster_ci(d), "wins": wins, "losses": losses,
                "ties": len(flat) - wins - losses}

    comps = {f"{x}-R1@{dp}": diff(x, "R1", dp) for x in ("R4a", "R4b") for dp in (60, 30)}
    comps.update({f"{x}-R1@60 grade2": diff(x, "R1", 60, 2) for x in ("R4a", "R4b")})
    res = {"table": table, "comparisons": comps}
    write_json(out / "score4.json", res)
    print(json.dumps(res, ensure_ascii=False, indent=1))


DEPTH_HI = 100          # 깊이 100 실험 A단계 (등록 변경, HYO-47)


def cmd_rank100(a):
    qs, out = queries(), Path(a.out)
    for w in WEEKS:
        idx, _ = index_for(Path(a.snapshots_root) / w, True)
        write_json(out / w / "R1d100.json", {i: [d for d, _ in idx.search(q, DEPTH_HI)] for i, q in qs.items()})
        print(f"{w}: R1 상위 {DEPTH_HI}")


def cmd_pool100(a):
    out, gold = Path(a.out), gold_all(a.new_gold)
    pool, seen = {}, set()
    for w in WEEKS:
        run = read_json(out / w / "R1d100.json")
        for i in gold:
            for d in run.get(i, [])[:DEPTH_HI]:
                if d not in gold[i] and (i, d) not in seen:
                    seen.add((i, d))
                    pool.setdefault(i, []).append([w, d])
    write_json(out / "pool100.json", pool)
    print(f"미판정 {sum(len(v) for v in pool.values())}쌍 · 세션 {sum(-(-len(v) // RI.BATCH_MAX) for v in pool.values())}")


def cmd_score100(a):
    out, gold = Path(a.out), gold_all(a.new_gold)
    week_ids = {w: {it['id'] for it in RI.lane_b_items(Path(a.snapshots_root) / w)} for w in WEEKS}
    d1, d2, extra2, seg_n, seg_g2, judged = {}, {}, [], 0, 0, []
    for w in WEEKS:
        run = read_json(out / w / "R1d100.json")
        for i, grades in gold.items():
            g = {d: v for d, v in grades.items() if d in week_ids[w]}
            top = run[i]
            for mg, store in ((1, d1), (2, d2)):
                rel = {d for d, v in g.items() if v >= mg}
                if rel:
                    store.setdefault(i, []).append(len(rel & set(top[:DEPTH_HI])) / len(rel) - len(rel & set(top[:K])) / len(rel))
            seg = top[K:DEPTH_HI]
            extra2.append(sum(g.get(d, 0) == 2 for d in seg))
            seg_n += len(seg)
            seg_g2 += extra2[-1]
            judged.append(sum(d in grades for d in top[:DEPTH_HI]) / max(len(top[:DEPTH_HI]), 1))

    def summ(store):
        flat = [v for vs in store.values() for v in vs]
        return {"mean": round(sum(flat) / len(flat), 4), "ci95_cluster": RI.cluster_ci(store), "n": len(flat)}

    rec = {}
    for mg, name in ((1, "grade>=1"), (2, "grade2")):
        for depth in (60, 100):
            v = [len({d for d, x in {d: x for d, x in {k: val for k, val in gold[i].items() if k in week_ids[w]}.items() if x >= mg}.items()}
                     & set(read_json(out / w / "R1d100.json")[i][:depth]))
                 / len({d for d, x in gold[i].items() if x >= mg and d in week_ids[w]})
                 for w in WEEKS for i in gold if any(x >= mg and d in week_ids[w] for d, x in gold[i].items())]
            rec[f"recall@{depth} {name}"] = round(sum(v) / len(v), 3)
    res = {"recall": rec, "gain_grade>=1": summ(d1), "gain_grade2": summ(d2),
           "extra_grade2_per_interest_week": round(sum(extra2) / len(extra2), 3), "seg61_100_grade2_density": round(seg_g2 / seg_n, 4),
           "judged@100": round(sum(judged) / len(judged), 3)}
    write_json(out / "score100.json", res)
    print(json.dumps(res, ensure_ascii=False, indent=1))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("rank", "expand", "rank2", "rank3", "rank4", "score", "score4", "pool60", "rank100", "pool100", "score100"):
        p = sub.add_parser(name)
        if name not in ("pool60", "pool100"):
            p.add_argument("--snapshots-root", required=True)
        p.add_argument("--out", required=True)
        if name == "expand":
            p.add_argument("--engine", choices=("claude", "stub"), default="claude")
        if name in ("score", "score4", "pool60", "pool100", "score100"):
            p.add_argument("--new-gold")
    p = sub.add_parser("pool")
    p.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    {"rank": cmd_rank, "expand": cmd_expand, "rank2": cmd_rank2, "rank3": cmd_rank3, "rank4": cmd_rank4, "pool": cmd_pool, "pool60": cmd_pool60,
     "rank100": cmd_rank100, "pool100": cmd_pool100, "score100": cmd_score100, "score": cmd_score, "score4": cmd_score4}[a.cmd](a)


if __name__ == "__main__":
    main()
