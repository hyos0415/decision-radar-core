-- 운영 역할용 읽기 전용 계정 `ops_reader` + radar.runs 행 보안 (HYO-316, docs/design/db.md §3).
-- 이 파일은 적용한 뒤 고치지 않는다 (db/migrate.py 머리말 — sha256으로 얼린다). 바꾸려면 새 번호로 더한다.
--
-- 경계가 어디서 집행되나 — **GRANT와 RLS**다.
--   1. GRANT: ops_reader는 스키마 radar의 USAGE와 radar.runs의 SELECT만 받는다. 다른 표(events · jobs · imports ·
--      public.schema_migrations)에는 아무 권한이 없다. 쓰기(INSERT · UPDATE · DELETE · TRUNCATE) · DDL · CREATE ROLE도 없다.
--   2. RLS: radar.runs의 행도 정책이 허락한 것만 보인다 — flow가 detect · revisit인 행. 앞으로 다른 flow가 생겨도
--      정책을 일부러 넓히기 전엔 안 보인다. flow가 NULL인 행도 안 보인다.
-- 비밀번호 · LOGIN은 이 파일에 쓰지 않는다 — 파일이 git에 있다. 로그인 단계는 `db/roles.py`의 ensure_ops_reader가 한다
-- (그 전의 ops_reader는 NOLOGIN이라 접속할 수 없다). `default_transaction_read_only` · `statement_timeout`도 거기서 거는 편의일 뿐
-- 보호 장치가 아니다(세션이 SET으로 끌 수 있다) — 실제 경계는 위 GRANT와 RLS다.
--
-- 주의: 슈퍼유저 · 표 소유자(앱의 radar_admin)는 RLS를 우회한다(FORCE를 걸지 않았다 — 앱은 소유자 계정으로 쓴다).
-- 그래서 「새지 않는지」 검사는 반드시 ops_reader 접속으로 해야 한다. 관리자로 검사하면 정책이 어긋나도 모른다.

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'ops_reader') THEN
    CREATE ROLE ops_reader NOLOGIN;
  END IF;
END
$$;

GRANT USAGE ON SCHEMA radar TO ops_reader;
GRANT SELECT ON radar.runs TO ops_reader;

ALTER TABLE radar.runs ENABLE ROW LEVEL SECURITY;

CREATE POLICY runs_ops_reader ON radar.runs FOR SELECT TO ops_reader
  USING (flow IN ('detect', 'revisit'));
COMMENT ON POLICY runs_ops_reader ON radar.runs IS
  '운영 역할(ops_reader)은 detect · revisit 실행 기록만 본다. 다른 flow · flow가 NULL인 행은 정책을 일부러 넓히기 전엔 안 보인다 (HYO-316)';
