-- 앱 상태 (HYO-310) — 실행 기록 · 행동 로그 · 작업. 예전 파일 <데이터>/runs.jsonl · events.jsonl · jobs.json을 옮긴 것.
-- doc = 예전 파일의 한 줄(한 항목) 그대로. 칸은 질의 · 순서용으로 뽑아 둔 것이라 doc과 어긋나면 doc이 이긴다.
-- seq = 쓴 순서(파일의 줄 순서). 읽는 쪽은 seq로 줄 세운다 — 시각(at)은 같은 초에 여럿일 수 있다.
-- 이 파일은 적용한 뒤 고치지 않는다 (db/migrate.py 머리말).

CREATE TABLE radar.events (
  seq    bigserial PRIMARY KEY,
  at     timestamptz,           -- doc.at을 읽을 수 있으면
  event  text NOT NULL,
  item   text,
  source text,
  mode   text,
  doc    jsonb NOT NULL
);
CREATE INDEX events_event_at ON radar.events (event, at);
CREATE INDEX events_item ON radar.events (item);

CREATE TABLE radar.runs (
  seq  bigserial PRIMARY KEY,
  id   text,
  flow text,
  at   timestamptz,
  ok   boolean,
  doc  jsonb NOT NULL
);
CREATE INDEX runs_flow_seq ON radar.runs (flow, seq);

CREATE TABLE radar.jobs (
  seq     bigserial PRIMARY KEY,
  id      text NOT NULL UNIQUE,
  kind    text NOT NULL,
  state   text NOT NULL,
  created timestamptz,
  doc     jsonb NOT NULL
);

-- 파일 → DB 한 번 가져오기 기록. 같은 원본을 두 번 넣지 않고, 가져온 뒤 다시 생긴 파일을 알아본다
CREATE TABLE radar.imports (
  source      text PRIMARY KEY,     -- events.jsonl · runs.jsonl · jobs.json
  rows        integer NOT NULL,     -- 넣은 행
  skipped     integer NOT NULL,     -- 읽을 수 없어 건너뛴 줄 (앱도 읽을 때 건너뛰던 것)
  sha256      text NOT NULL,        -- 원본 파일
  backup      text NOT NULL,        -- 원본을 옮겨 둔 곳
  imported_at timestamptz NOT NULL DEFAULT now()
);
