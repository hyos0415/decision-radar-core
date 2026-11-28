"""ES 실습 (HYO-261) — Arena 코퍼스 c-all@v1과 캐시된 BGE-M3 벡터를 실습 클러스터에 넣는다.

  <arena venv>/bin/python infra/es-lab/load.py --siblings <형제 폴더들의 부모> --cache <arena/.cache>

인덱스 `lab-1shard`(샤드 1) · `lab-3shard`(샤드 3), 둘 다 레플리카 0. 샤드 수 말고는 같다.
분석기 · BM25(k1·b)는 Arena S2, 벡터 설정(hnsw · m · ef_construction · cosine)은 S4와 같은 코드에서 가져온다.
임베딩은 새로 만들지 않는다 — 캐시에 없는 청크가 있으면 멈춘다. 같은 이름의 인덱스는 지우고 다시 만든다.
클러스터 이름이 jhs-es-lab이 아니면 아무것도 하지 않는다(Arena 데이터를 지우지 않게).
"""
import argparse
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from arena import cli, compare_embed, embed, es   # noqa: E402
from arena.strategies.s2_bm25 import S2BM25        # noqa: E402
from arena.strategies.s4_dense import FIELD, S4Dense   # noqa: E402

CLUSTER = "jhs-es-lab"
BGE_ID, BGE_REV = compare_embed.BASE_ID, compare_embed.BASE_REV
INDICES = {"lab-1shard": 1, "lab-3shard": 3}


def body(corpus_version, shards):
    b = S2BM25(corpus_version)._body()
    b["settings"]["index"]["number_of_shards"] = shards
    b["mappings"]["properties"][FIELD] = S4Dense(corpus_version, None)._body()["mappings"]["properties"][FIELD]
    return b


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--url", default="http://127.0.0.1:9211")
    ap.add_argument("--siblings", default=str(REPO.parent), help="radar-snapshots · adr · 얼린 대상 repo가 있는 폴더")
    ap.add_argument("--cache", default=str(REPO / "arena" / ".cache"))
    args = ap.parse_args(argv)

    root = es.expect(*es.call(args.url, "GET", "/"), "info")
    if root.get("cluster_name") != CLUSTER:
        raise SystemExit(f"클러스터가 {root.get('cluster_name')!r}다 — {CLUSTER}에만 넣는다 (--url 확인)")

    corpus_args = compare_embed.corpus_args(args.siblings)
    corpus_args.repo[0] = f"decision-radar={REPO}"
    cfg, policy, _, _, chunks, _, _ = cli.build(corpus_args)
    namespace = embed.namespace_name(cfg["version"], policy["version"], BGE_ID, BGE_REV)
    cache = embed.EncodingCache(Path(args.cache) / namespace)
    vectors, missing = [], []
    for c in chunks:
        hit = cache.get(c["chunk_id"], embed.text_sha256(c["text"]))
        if hit is None:
            missing.append(c["chunk_id"])
        else:
            vectors.append(hit[0])
    if missing:
        raise SystemExit(f"캐시에 없는 청크 {len(missing)}/{len(chunks)}개 (첫 {missing[0]}) — --cache 폴더를 확인한다: {cache.dir}")

    rows = [(c["chunk_id"], {"chunk_id": c["chunk_id"], "doc_id": c["doc_id"], "source_type": c["source_type"],
                             "text": c["text"], FIELD: v.tolist()}) for c, v in zip(chunks, vectors)]
    for name, shards in INDICES.items():
        es.call(args.url, "DELETE", "/" + name)
        es.expect(*es.call(args.url, "PUT", "/" + name, body(cfg["version"], shards)), f"{name} 생성")
        es.bulk_index(args.url, name, rows, batch=100)
        es.expect(*es.call(args.url, "POST", f"/{name}/_refresh"), "refresh")
        n = es.expect(*es.call(args.url, "GET", f"/{name}/_count"), "count")["count"]
        if n != len(chunks):
            raise SystemExit(f"{name}: 색인 {n} ≠ 청크 {len(chunks)}")
        print(f"{name}: 샤드 {shards} · 청크 {n}")


if __name__ == "__main__":
    main()
