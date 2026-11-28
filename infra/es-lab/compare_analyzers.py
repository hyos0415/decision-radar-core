"""분석기 비교 — nori와 standard를 gold@v1.2 질의로 채점한다 (HYO-261, 탐색).

  <arena venv>/bin/python infra/es-lab/compare_analyzers.py

`lab-analyzer`(샤드 1 · 레플리카 0)를 새로 만들어 같은 청크를 세 필드로 색인한다: text(nori) · text.en(english) · text.std(standard).
글은 `lab-1shard`에서 `_reindex`로 옮긴다. BM25 설정(k1 · b)은 Arena S2와 같다.
채점은 Arena 하네스 그대로다 — 청크 100개 → 문서로 묶어 상위 20 → ranx nDCG@10. 짝 비교는 paired bootstrap 95% 구간(compare_embed.compare).

정답지는 다른 전략들의 상위 문서를 모아 판정한 것이라, 새 방식이 올린 문서 가운데 **판정하지 않은 것**이 있으면 0점이 된다.
그래서 judged@10(상위 10 중 판정한 문서 비율)과, 판정 안 한 문서를 빼고 다시 센 nDCG@10(condensed)을 함께 낸다.
"""
import argparse
import json
import random
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from arena import compare_embed, es, harness          # noqa: E402
from arena.strategies.s2_bm25 import S2BM25            # noqa: E402

INDEX, SOURCE = "lab-analyzer", "lab-1shard"
GOLD = compare_embed.GOLD
CONFIGS = {
    "nori + english (S2)": ["text", "text.en"],
    "standard + english": ["text.std", "text.en"],
    "nori만": ["text"],
    "standard만": ["text.std"],
    "english만": ["text.en"],
}
PAIRS = (("nori + english (S2)", "standard + english"), ("nori만", "standard만"))     # (지금, 비교 대상)
CHUNK_K, DOC_K = 100, 20                               # Arena CLI 기본값


class Fields:
    def __init__(self, url, fields):
        self.url, self.fields = url, fields

    def search(self, query, k):
        body = {"size": k, "_source": False, "query": {"multi_match": {"query": query, "fields": self.fields, "type": "best_fields"}}}
        res = es.expect(*es.call(self.url, "POST", f"/{INDEX}/_search", body), "search")
        return [(h["_id"], float(h["_score"])) for h in res["hits"]["hits"]]


def build(url):
    body = S2BM25("c-all@v1")._body()
    body["mappings"]["properties"]["text"]["fields"]["std"] = {"type": "text", "analyzer": "standard", "similarity": "bm25_s2"}
    es.call(url, "DELETE", "/" + INDEX)
    es.expect(*es.call(url, "PUT", "/" + INDEX, body), "인덱스 생성")
    res = es.expect(*es.call(url, "POST", "/_reindex?wait_for_completion=true&refresh=true", {
        "source": {"index": SOURCE, "_source": ["chunk_id", "doc_id", "source_type", "text"]},
        "dest": {"index": INDEX}}, timeout=600), "reindex")
    if res.get("failures"):
        raise SystemExit(f"reindex 실패 {len(res['failures'])}건: {res['failures'][0]}")
    want = es.expect(*es.call(url, "GET", f"/{SOURCE}/_count"), "count")["count"]
    got = es.expect(*es.call(url, "GET", f"/{INDEX}/_count"), "count")["count"]
    if got != want:
        raise SystemExit(f"색인 {got} ≠ 원본 {want}")
    res = es.expect(*es.call(url, "POST", f"/{INDEX}/_search", {"size": 10000, "_source": ["doc_id", "text"]}), "search")
    rows = res["hits"]["hits"]
    if len(rows) != got:
        raise SystemExit(f"청크 목록 {len(rows)} ≠ {got}")
    return {h["_id"]: h["_source"]["doc_id"] for h in rows}, [h["_source"]["text"] for h in rows]


def mean(d):
    return sum(d.values()) / len(d)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default="http://127.0.0.1:9211")
    ap.add_argument("--json", help="질의별 값까지 이 파일에 쓴다")
    args = ap.parse_args(argv)
    root = es.expect(*es.call(args.url, "GET", "/"), "info")
    if root.get("cluster_name") != "jhs-es-lab":
        raise SystemExit(f"클러스터가 {root.get('cluster_name')!r}다 — jhs-es-lab에서만 돌린다")

    chunk_to_doc, texts = build(args.url)
    hangul = sum(bool(re.search("[가-힣]", t)) for t in texts)
    queries = harness.load_queries(GOLD / "queries.jsonl")
    qrels = harness.load_qrels(GOLD / "qrels.json")
    harness.check_gold(queries, qrels, set(chunk_to_doc.values()))
    judged = {}
    for line in (GOLD / "judgments.jsonl").read_text(encoding="utf-8").splitlines():
        j = json.loads(line)
        judged.setdefault(j["qid"], set()).add(j["doc_id"])
    qtype = {q["qid"]: q["type"] for q in queries}
    splits = {s: [q["qid"] for q in queries if q["split"] == s] for s in ("test", "dev")}

    out = {}
    for name, fields in CONFIGS.items():
        run, _ = harness.run_queries(Fields(args.url, fields), queries, chunk_to_doc, k_docs=CHUNK_K, chunk_k=CHUNK_K)
        top = {q: dict(list(docs.items())[:DOC_K]) for q, docs in run.items()}
        condensed = {q: {d: s for d, s in docs.items() if d in judged[q]} for q, docs in run.items()}
        out[name] = {
            "ndcg": compare_embed.per_query_ndcg(qrels, top),
            "condensed": compare_embed.per_query_ndcg(qrels, condensed),
            "judged": {q: (sum(d in judged[q] for d in list(docs)[:10]) / len(list(docs)[:10]) if docs else 1.0) for q, docs in run.items()},
        }

    print(f"청크 {len(texts)} · 그중 한글이 든 청크 {hangul} · 질의 {len(queries)} (test {len(splits['test'])} · dev {len(splits['dev'])})\n")
    print("| 필드 | test nDCG@10 | test judged@10 | test condensed | dev nDCG@10 | dev judged@10 | dev condensed |")
    print("|---|---|---|---|---|---|---|")
    for name, r in out.items():
        cells = []
        for s in ("test", "dev"):
            cells += [f"{mean({q: r[k][q] for q in splits[s]}):.3f}" for k in ("ndcg", "judged", "condensed")]
        print(f"| {name} | " + " | ".join(cells) + " |")

    for base, cand in PAIRS:
        for metric, label in (("ndcg", "nDCG@10"), ("condensed", "condensed nDCG@10")):
            print(f"\n== test · {cand} − {base} · {label}")
            rows = compare_embed.compare(out[base][metric], out[cand][metric], qtype, splits["test"], random.Random(compare_embed.SEED))
            for t, x in rows.items():
                print(f"  {t:<4} n={x['n']:<3} {x['base']:.3f} → {x['cand']:.3f}  차이 {x['diff']:+.3f}  95% {x['ci95']}  이김/같음/짐 {x['wins']}/{x['ties']}/{x['losses']}")

    if args.json:
        Path(args.json).write_text(json.dumps({"configs": CONFIGS, "per_query": out}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
