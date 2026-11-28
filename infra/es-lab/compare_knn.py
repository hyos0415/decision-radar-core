"""실습 3 — 샤드 1 대 3: 근사 벡터 검색(kNN)이 정확 검색과 얼마나 같은가 (HYO-261).

  python3 infra/es-lab/compare_knn.py            # 지금 세그먼트 상태 그대로
  python3 infra/es-lab/compare_knn.py --merge    # 샤드마다 세그먼트 1개로 합친 뒤 (되돌리려면 load.py로 다시 적재)

질의는 청크 벡터 200개(씨앗 고정)다. 자기 자신을 빼려고 11개를 받아 나머지 10개를 lab-1shard의 정확 검색(script_score)과 비교한다.
그래서 num_candidates의 최솟값은 11이다. num_candidates는 샤드마다 따로 적용된다 — 샤드가 3개면 후보를 최대 3배 본다.
시간은 요청 왕복의 중앙값이다. 노드 3개가 한 기계라 운영 성능이 아니다.
"""
import argparse
import random
import statistics
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from arena import es   # noqa: E402

INDICES = ("lab-1shard", "lab-3shard")
CANDIDATES = (11, 20, 50, 100, 200)
N_QUERIES, SEED, K = 200, 20261128, 10
FIELD = "embedding"


def search(url, index, body):
    res = es.expect(*es.call(url, "POST", f"/{index}/_search", body), "search")
    return res["hits"]["hits"]


def segments(url):
    rows = es.expect(*es.call(url, "GET", "/_cat/segments/lab-1shard,lab-3shard?format=json&h=index,shard,prirep,docs.count"), "segments")
    out = {}
    for r in rows:
        if r["prirep"] == "p":
            out.setdefault((r["index"], int(r["shard"])), []).append(int(r["docs.count"]))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default="http://127.0.0.1:9211")
    ap.add_argument("--merge", action="store_true")
    args = ap.parse_args(argv)

    if args.merge:
        for index in INDICES:
            es.expect(*es.call(args.url, "POST", f"/{index}/_forcemerge?max_num_segments=1", timeout=600), "forcemerge")
            es.expect(*es.call(args.url, "POST", f"/{index}/_refresh"), "refresh")
    print("세그먼트 (주 샤드 · 세그먼트마다 문서 수)")
    for (index, shard), docs in sorted(segments(args.url).items()):
        print(f"  {index} 샤드 {shard}: {len(docs)}개 {sorted(docs, reverse=True)}")

    ids = [h["_id"] for h in search(args.url, "lab-1shard", {"size": 10000, "_source": False, "sort": ["chunk_id"]})]
    sample = random.Random(SEED).sample(ids, N_QUERIES)
    hits = search(args.url, "lab-1shard", {"size": N_QUERIES, "_source": False, "fields": [FIELD], "query": {"ids": {"values": sample}}})
    vectors = {h["_id"]: h["fields"][FIELD] for h in hits}
    if len(vectors) != N_QUERIES or any(len(v) != 1024 for v in vectors.values()):
        raise SystemExit("질의 벡터를 인덱스에서 제대로 못 읽었다")

    exact = {}
    for q in sample:
        body = {"size": K + 1, "_source": False, "query": {"script_score": {
            "query": {"match_all": {}},
            "script": {"source": f"cosineSimilarity(params.v, '{FIELD}') + 1.0", "params": {"v": vectors[q]}}}}}
        exact[q] = [h["_id"] for h in search(args.url, "lab-1shard", body) if h["_id"] != q][:K]

    print(f"\n질의 {N_QUERIES}개 · recall@{K} = 정확 검색 상위 {K} 가운데 kNN이 찾은 비율")
    print(f"{'인덱스':<12}{'num_candidates':>15}{'recall@10':>11}{'놓친 질의':>8}{'중앙값 ms':>10}")
    for index in INDICES:
        for c in CANDIDATES:
            recalls, times = [], []
            for q in sample:
                body = {"size": K + 1, "_source": False,
                        "knn": {"field": FIELD, "query_vector": vectors[q], "k": K + 1, "num_candidates": c}}
                t = time.perf_counter()
                found = [h["_id"] for h in search(args.url, index, body) if h["_id"] != q][:K]
                times.append((time.perf_counter() - t) * 1000)
                recalls.append(len(set(found) & set(exact[q])) / K)
            print(f"{index:<12}{c:>15}{statistics.mean(recalls):>11.4f}{sum(r < 1 for r in recalls):>10}{statistics.median(times):>12.1f}")


if __name__ == "__main__":
    main()
