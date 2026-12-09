-- 앱 표를 담을 스키마 (HYO-309). 표는 쓰는 곳이 생기는 일에서 더한다 — 실행 기록 · 이벤트 · 작업 잠금은 일 2.
-- 이 파일은 적용한 뒤 고치지 않는다 (db/migrate.py 머리말). 바꾸려면 새 번호로 더한다.
CREATE SCHEMA radar;
COMMENT ON SCHEMA radar IS 'Decision Radar 앱 상태 — 원본은 git · 파일, 여기는 앱이 쓰는 상태와 색인 (docs/design/db.md)';
