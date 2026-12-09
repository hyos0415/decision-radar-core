"""앱 DB 층 (HYO-309 — HYO-301 DB 견적의 일 1). 설계: docs/design/db.md.

- `local`: 앱이 켜고 끄는 로컬 Postgres 클러스터 (Postgres 수명 = 앱 수명)
- `migrate`: 접속 계층 하나(`connect`) + 번호 붙인 `.sql` 마이그레이션 실행기
"""
