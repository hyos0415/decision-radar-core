"""실습 2 — 샤드 1 대 3: 같은 BM25 질의의 상위 10이 얼마나 달라지나 (HYO-261).

  python3 infra/es-lab/compare_bm25.py              # gold@v1.2 질의 55개 요약
  python3 infra/es-lab/compare_bm25.py --show B01   # 한 질의의 순위와 점수를 나란히

기준은 lab-1shard. lab-3shard를 기본 검색과 `dfs_query_then_fetch`(전체 샤드의 통계를 먼저 모아 점수 계산)로 비교한다.
질의 모양은 Arena S2와 같다(text · text.en multi_match best_fields). 비교 단위는 청크 상위 10이다(Arena처럼 문서로 묶지 않는다).
"""
import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from arena import es   # noqa: E402

QUERIES = REPO / "eval" / "arena" / "gold@v1.2" / "queries.jsonl"
FIELDS = ["text", "text.en"]
RUNS = (("샤드 1 (기준)", "lab-1shard", ""),
        ("샤드 3 기본", "lab-3shard", ""),
        ("샤드 3 dfs", "lab-3shard", "?search_type=dfs_query_then_fetch"))
K = 10


def top(url, index, option, text):
    body = {"size": K, "_source": False, "query": {"multi_match": {"query": text, "fields": FIELDS, "type": "best_fields"}}}
    res = es.expect(*es.call(url, "POST", f"/{index}/_search{option}", body), "search")
    return [(h["_id"], h["_score"]) for h in res["hits"]["hits"]]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default="http://127.0.0.1:9211")
    ap.add_argument("--show", help="qid — 그 질의의 세 순위를 나란히 보여 준다")
    args = ap.parse_args(argv)
    queries = [json.loads(line) for line in QUERIES.read_text(encoding="utf-8").splitlines() if line.strip()]

    if args.show:
        q = next((q for q in queries if q["qid"] == args.show), None)
        if q is None:
            raise SystemExit(f"qid {args.show!r}가 없다")
        print(q["qid"], q["text"])
        for label, index, option in RUNS:
            print(f"\n== {label}")
            for rank, (doc, score) in enumerate(top(args.url, index, option, q["text"]), 1):
                print(f"{rank:>2}  {score:9.4f}  {doc}")
        return

    results = {label: {q["qid"]: top(args.url, index, option, q["text"]) for q in queries} for label, index, option in RUNS}
    base = results[RUNS[0][0]]
    print(f"질의 {len(queries)}개 · 상위 {K} · 기준 {RUNS[0][0]}")
    for label, _, _ in RUNS[1:]:
        order, member, ties, overlap, first, changed = 0, 0, 0, 0, 0, []
        for q in queries:
            a, b = base[q["qid"]], results[label][q["qid"]]
            ids_a, ids_b = [d for d, _ in a], [d for d, _ in b]
            overlap += len(set(ids_a) & set(ids_b))
            first += ids_a[:1] != ids_b[:1]
            if ids_a != ids_b:
                order += 1
                changed.append(q["qid"])
                member += set(ids_a) != set(ids_b)
                # 자리마다 점수가 같으면 동점끼리 순서(또는 10위 경계의 동점)만 바뀐 것이다
                ties += len(a) == len(b) and all(abs(x - y) < 1e-5 for (_, x), (_, y) in zip(a, b))
        print(f"\n== {label}")
        print(f"상위 {K}이 순서까지 다른 질의  {order}")
        print(f"  그중 들어온 문서가 다른 것  {member}")
        print(f"  그중 점수는 같고 동점 순서만  {ties}")
        print(f"1위가 다른 질의                {first}")
        print(f"평균 겹치는 문서 수            {overlap / len(queries):.2f} / {K}")
        if changed:
            print("달라진 qid:", " ".join(changed))


if __name__ == "__main__":
    main()
