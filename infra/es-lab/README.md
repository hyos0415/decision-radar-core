# ES 실습 (HYO-261)

역색인 · 샤드 · 벡터 검색 · 레플리카를 실제 Elasticsearch에서 다뤄 본다. Arena는 노드 1 · 샤드 1 · 레플리카 0으로만 써서 이 부분을 겪은 적이 없다.

- 3노드 ES 9.5.4 · Basic 라이선스 · nori. `127.0.0.1:9211\~9213` (보안 꺼짐, 로컬 전용)
- 데이터: Arena 코퍼스 `c-all@v1` 3,856청크 + 캐시된 BGE-M3 벡터 (새 임베딩 없음)
- **탐색 실습이다.** 등록된 Arena 격자는 바꾸지 않는다. 숫자는 이 코퍼스 · 이 Mac의 것이고, 세 노드가 한 기계라 지연 · 처리량은 운영 성능이 아니다

명령은 레포 루트에서 순서대로 붙여 넣는다. 표의 「관찰」 칸은 본 것을 적는 자리다.

## 준비

```bash
docker compose -f infra/es-lab/compose.yaml up -d
<arena venv>/bin/python infra/es-lab/load.py --siblings <형제 폴더들의 부모> --cache <arena/.cache>
```

요청은 아래 함수로 보낸다 (Kibana Dev Tools를 쓰면 `GET 경로` + 본문 그대로).

```bash
setopt interactive_comments 2>/dev/null   # zsh에 붙여넣을 때 줄 끝 # 설명이 인자로 들어가지 않게
E=http://127.0.0.1:9211
es() { if [ -n "$3" ]; then curl -s -X "$1" "$E/$2" -H 'Content-Type: application/json' -d "$3"; else curl -s -X "$1" "$E/$2"; fi; echo; }

es GET '_cluster/health?pretty'
es GET '_cat/nodes?v'
es GET '_cat/indices/lab-*?v'
```

## 실습 1 — 역색인

| | 볼 것 | 관찰 |
|---|---|---|
| 1-1 | `lab-1shard`에서 디스크를 가장 많이 차지하는 것은? 역색인(`text`) · 벡터 · 원문(`_source`) | |
| 1-2 | `text`(nori)와 `text.en`(english) 중 역색인이 더 큰 쪽은? | |
| 1-3 | 문서를 지우면 남은 단어의 문서 빈도(`doc_freq`)는 바로 줄어드나? | |
| 1-4 | `term` 질의에 `Streaming`(대문자)을 넣으면 `match`와 같은 결과가 나오나? | |
| 1-5 | refresh 전의 문서는 검색되나? id로 바로 가져오기는? | |

```bash
# 글이 토큰으로 바뀌는 과정 — 같은 문장을 세 분석기로
es GET '_analyze?pretty' '{"analyzer":"standard","text":"LEANN이 incremental insert를 지원하기 시작했나"}'
es GET 'lab-1shard/_analyze?pretty' '{"analyzer":"ko_nori","text":"LEANN이 incremental insert를 지원하기 시작했나"}'
es GET 'lab-1shard/_analyze?pretty' '{"field":"text.en","text":"LEANN이 incremental insert를 지원하기 시작했나"}'

# 한 문서의 단어 목록: 빈도(term_freq) · 위치 · 문서 빈도(doc_freq)
# 방향에 주의: 문서 → 단어다. 단어 → 문서 목록(postings)을 그대로 보여 주는 API는 여기서 쓰지 않고, term 질의 결과로 확인한다
es POST 'lab-1shard/_mtermvectors?pretty' '{"ids":["github-release:anthropics/anthropic-sdk-python@v1.10.0#0"],"parameters":{"fields":["text"],"term_statistics":true}}'

# 단어 → 문서: segment가 든 문서와 문서마다의 빈도(freq) · 문서 길이(dl)
es GET 'lab-1shard/_search?pretty' '{"_source":false,"explain":true,"query":{"term":{"text":"segment"}}}'

# match는 질의를 분석한 뒤 찾고, term은 넣은 글자 그대로 역색인에서 찾는다
es GET 'lab-1shard/_search?pretty' '{"size":0,"track_total_hits":true,"query":{"match":{"text":"Streaming"}}}'
es GET 'lab-1shard/_search?pretty' '{"size":0,"track_total_hits":true,"query":{"term":{"text":"Streaming"}}}'
es GET 'lab-1shard/_search?pretty' '{"size":0,"track_total_hits":true,"query":{"term":{"text":"streaming"}}}'

# 점수가 어떻게 만들어졌나 — idf · tf · 문서 길이
es GET 'lab-1shard/_search?pretty' '{"size":1,"explain":true,"_source":["chunk_id"],"query":{"match":{"text":"streaming tool use"}}}'

# 세그먼트와 필드별 디스크 크기
es GET '_cat/segments/lab-*?v'
es POST 'lab-1shard/_disk_usage?run_expensive_tasks=true&pretty'
```

refresh (1-5) — 자동 refresh를 꺼 둔 놀이용 인덱스.

```bash
es PUT lab-refresh '{"settings":{"number_of_shards":1,"number_of_replicas":0,"refresh_interval":"-1"},"mappings":{"properties":{"t":{"type":"text"}}}}'
es PUT 'lab-refresh/_doc/1' '{"t":"hello shard"}'
es GET 'lab-refresh/_search?pretty' '{"query":{"match":{"t":"shard"}}}'
es GET 'lab-refresh/_doc/1?pretty'
es POST 'lab-refresh/_refresh'
es GET 'lab-refresh/_search?pretty' '{"query":{"match":{"t":"shard"}}}'
```

세그먼트는 고치지 않는 파일이다. 작은 놀이용 인덱스에서 삭제와 병합을 본다 (1-3).

```bash
es PUT lab-play '{"settings":{"number_of_shards":1,"number_of_replicas":0},"mappings":{"properties":{"t":{"type":"text"}}}}'
es PUT 'lab-play/_doc/1?refresh=true' '{"t":"shard replica segment"}'
es PUT 'lab-play/_doc/2?refresh=true' '{"t":"shard segment merge"}'
es PUT 'lab-play/_doc/3?refresh=true' '{"t":"segment"}'
es GET '_cat/segments/lab-play?v'
es POST 'lab-play/_mtermvectors?pretty' '{"ids":["1"],"parameters":{"fields":["t"],"term_statistics":true}}'
es GET 'lab-play/_explain/1?pretty' '{"query":{"match":{"t":"segment"}}}'
es DELETE 'lab-play/_doc/2?refresh=true'
es GET '_cat/segments/lab-play?v'
es POST 'lab-play/_mtermvectors?pretty' '{"ids":["1"],"parameters":{"fields":["t"],"term_statistics":true}}'
es POST 'lab-play/_forcemerge?max_num_segments=1'
es POST 'lab-play/_refresh'
es GET '_cat/segments/lab-play?v'
es POST 'lab-play/_mtermvectors?pretty' '{"ids":["1"],"parameters":{"fields":["t"],"term_statistics":true}}'
```

ES는 삭제한 문서를 한동안 남겨 둔다(soft delete — 뒤처진 복사본이 따라잡는 데 쓴다). retention lease가 어느 `seq_no`부터 붙잡는지 보고, 40초쯤 뒤 다시 병합한다.

```bash
es GET 'lab-play/_stats?level=shards&filter_path=indices.*.shards.*.retention_leases,indices.*.shards.*.seq_no&pretty'
es POST 'lab-play/_flush'
sleep 40
es GET 'lab-play/_stats?level=shards&filter_path=indices.*.shards.*.retention_leases,indices.*.shards.*.seq_no&pretty'
es POST 'lab-play/_flush?force=true'
es POST 'lab-play/_forcemerge?max_num_segments=1'
es POST 'lab-play/_refresh'
es GET '_cat/segments/lab-play?v'
es POST 'lab-play/_mtermvectors?pretty' '{"ids":["1"],"parameters":{"fields":["t"],"term_statistics":true}}'
```

## 실습 2 — 샤드 1 대 3, BM25

gold 질의 55개로 두 인덱스의 상위 10을 비교한다 (`text` · `text.en` multi_match, Arena S2와 같은 질의). 샤드 3은 기본 검색과 `dfs_query_then_fetch` 두 번 돌린다.

| | 볼 것 | 관찰 |
|---|---|---|
| 2-1 | 55개 중 상위 10(순서 포함)이 달라지는 질의는 몇 개인가? 1위도 바뀌나? | |
| 2-2 | `dfs_query_then_fetch`를 켜면 몇 개가 남나? | |
| 2-3 | 같은 `routing` 값을 준 문서들은 어느 샤드에 가나? | |
| 2-4 | 만든 인덱스의 샤드 수를 설정으로 바꿀 수 있나? 안 되면 방법은? | |

```bash
python3 infra/es-lab/compare_bm25.py               # 2-1 · 2-2 요약
python3 infra/es-lab/compare_bm25.py --show B01    # 한 질의의 순위와 점수를 나란히
# 점수가 왜 다른가 — explain의 idf 안 n(단어가 든 문서 수) · N(전체 문서 수)을 비교한다. _shard가 어느 샤드인지 알려 준다
es GET 'lab-3shard/_search?pretty' '{"size":3,"explain":true,"_source":["chunk_id"],"query":{"match":{"text":"segment"}}}'
es GET 'lab-3shard/_search?search_type=dfs_query_then_fetch&pretty' '{"size":3,"explain":true,"_source":["chunk_id"],"query":{"match":{"text":"segment"}}}'
```

샤드 배치.

```bash
es GET '_cat/shards/lab-*?v'      # 주 샤드가 노드에, 청크가 샤드에 어떻게 나뉘었나
```

routing · split (2-3 · 2-4).

```bash
es PUT lab-route '{"settings":{"number_of_shards":3,"number_of_replicas":0},"mappings":{"properties":{"t":{"type":"text"}}}}'
es PUT 'lab-route/_doc/1?routing=team-a&refresh=true' '{"t":"one"}'
es PUT 'lab-route/_doc/2?routing=team-a&refresh=true' '{"t":"two"}'
es PUT 'lab-route/_doc/3?routing=team-a&refresh=true' '{"t":"three"}'
es GET '_cat/shards/lab-route?v&h=index,shard,prirep,node,docs'
es GET 'lab-route/_search_shards?routing=team-a&pretty'

es PUT 'lab-route/_settings' '{"index":{"number_of_shards":6}}'        # 어떻게 되나
es PUT 'lab-route/_settings' '{"index.blocks.write":true}'             # split 전에는 쓰기를 막는다
es POST 'lab-route/_split/lab-route-6' '{"settings":{"index.number_of_shards":6}}'
es GET '_cat/shards/lab-route*?v&h=index,shard,prirep,state,node,docs'
```

## 실습 3 — 샤드 1 대 3, 벡터 검색

청크 벡터 200개(씨앗 고정)를 질의로 써서 자기 자신을 뺀 상위 10을 정확 검색(`script_score`)과 비교한다. `num_candidates`는 11 · 20 · 50 · 100 · 200이다. gold 질의가 아니라 청크 벡터를 쓰는 이유는 BGE-M3 가중치가 이 Mac에 없어서다 — 실제 질의와는 분포가 다르다.

| | 볼 것 | 관찰 |
|---|---|---|
| 3-1 | `num_candidates`가 작을 때 정확 검색에 더 가까운 쪽은? 얼마까지 올리면 같아지나? | |
| 3-2 | 걸리는 시간은 어느 쪽이 긴가? | |
| 3-3 | 합치기 전(세그먼트 여러 개)과 후는 어떻게 다른가? 세그먼트 크기 목록과 함께 본다 | |

```bash
python3 infra/es-lab/compare_knn.py            # 지금 상태
python3 infra/es-lab/compare_knn.py --merge    # 샤드마다 세그먼트 1개로 합친 뒤
```

세그먼트가 나뉘는 모양은 적재할 때마다 다르다. 합치기 전 숫자는 다시 적재하면 달라질 수 있다. 합친 것을 되돌리려면 `load.py`를 다시 돌린다.

## 실습 4 — 레플리카와 노드 끄기

먼저 노드 수보다 많은 복사본을 요청해 본다 (4-5). 노드는 3개인데 주 샤드 1 + 복사본 3 = 4벌이다.

```bash
es PUT 'lab-3shard/_settings' '{"index":{"number_of_replicas":3}}'
es GET '_cat/shards/lab-3shard?v&h=index,shard,prirep,state,node,unassigned.reason'
es GET '_cluster/allocation/explain?pretty' '{"index":"lab-3shard","shard":0,"primary":false}'
```

그다음 복사본 1개로 줄이고 노드를 끈다. 끄기 전의 `prirep`(p · r)과 노드를 적어 두고 끈 뒤와 비교한다.

- 상태는 **`lab-3shard`만** 본다. 클러스터 전체 상태는 복사본 0인 다른 `lab-` 인덱스가 끈 노드에 있으면 red가 된다
- 마스터를 못 뽑는 동안 `_cat/shards`는 마지막으로 알던 배치를 보여 줄 수 있다 (꺼진 노드가 STARTED로 남는다)

```bash
es PUT 'lab-3shard/_settings' '{"index":{"number_of_replicas":1}}'
es GET '_cluster/health/lab-3shard?wait_for_status=green&wait_for_no_relocating_shards=true&timeout=60s&pretty'
es GET '_cat/shards/lab-3shard?v'
es GET '_cat/master?v'
docker compose -f infra/es-lab/compose.yaml stop es02        # 끈 노드가 es01이면 E를 9212나 9213으로 바꾼다
es GET '_cluster/health/lab-3shard?pretty'
es GET '_cat/shards/lab-3shard?v&h=index,shard,prirep,state,node,unassigned.reason'
es GET '_cat/master?v'
es GET 'lab-3shard/_search?pretty' '{"size":1,"_source":["chunk_id"],"query":{"match":{"text":"segment"}}}'
# 1분 넘게 기다렸다가 다시 본다
es GET '_cluster/health/lab-3shard?pretty'
es GET '_cat/shards/lab-3shard?v&h=index,shard,prirep,state,node,unassigned.reason'
docker compose -f infra/es-lab/compose.yaml stop es03        # 두 번째 노드
es GET '_cluster/health/lab-3shard?pretty'                   # 응답까지 30초쯤 걸릴 수 있다
es GET 'lab-3shard/_search?pretty' '{"size":1,"_source":["chunk_id"],"query":{"match":{"text":"segment"}}}'
docker compose -f infra/es-lab/compose.yaml start es02 es03
```

| | 볼 것 | 관찰 |
|---|---|---|
| 4-1 | 노드 1개를 끈 직후 상태(green · yellow · red)와 검색은? | |
| 4-2 | 1분 넘게 두면 상태와 복사본 배치는 어떻게 되나? | |
| 4-3 | 2개를 끄면 상태 확인과 검색은 되나? | |
| 4-4 | 마스터 노드를 끄는 것과 다른 노드를 끄는 것의 차이는? | |
| 4-5 | 노드 3개에서 복사본 3개를 요청하면 상태는? 왜? | |
| 4-6 | 주 샤드가 있던 노드를 끄면 그 샤드의 주 샤드는 어떻게 되나? | |

실습 4를 마친 뒤 2 · 3을 다시 돌리려면 `lab-3shard`의 복사본을 0으로 되돌린다.

## 분석기 채점 — nori 대 standard

`lab-analyzer` 인덱스를 만들어 같은 청크를 nori · english · standard 세 필드로 색인하고 gold 질의로 채점한다. 결과는 `analyzer-results.md`.

```bash
<arena venv>/bin/python infra/es-lab/compare_analyzers.py
```

## 끝내기

```bash
docker compose -f infra/es-lab/compose.yaml stop       # 데이터는 볼륨에 남는다
docker compose -f infra/es-lab/compose.yaml down -v    # 실습 데이터까지 지우기 (Arena 볼륨은 남는다)
```
