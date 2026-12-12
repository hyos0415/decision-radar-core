#!/usr/bin/env bash
# 개발 환경 준비 + 검사 (macOS) — HYO-93. 다시 돌려도 안전하다 (있는 것은 건너뛴다).
#
#   bash scripts/setup_dev.sh            # 설치(루트 ./setup.sh) + 백엔드 회귀 · lint · build
#   bash scripts/setup_dev.sh --quick    # 설치만 (회귀 · lint · build 건너뜀)
#
# 설치 단계(Python 3.12 · .venv · 의존성 · Node · npm ci)는 루트 ./setup.sh 한 곳이다 (HYO-304, docs/design/setup-sh.md §3) —
# 여기는 그것을 부른 뒤 검사만 한다. 그래서 개발자 길과 처음 온 사람의 길이 어긋나지 않는다.
# 데이터 등록부 빌드 · 테스트도 하려면 이 스크립트 대신 `./setup.sh --with-registry`를 먼저 돌린다.
# API 키 · .env · 형제 폴더는 필요 없다 — 앱은 스텁 모드로 돈다 (desktop/README.md).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
QUICK=0
[ "${1:-}" = "--quick" ] && QUICK=1

./setup.sh --no-start

if [ "$QUICK" = 1 ]; then
  printf '\n== 검사 건너뜀 (--quick)\n'
else
  printf '\n== 검사 — 백엔드 회귀(스텁, 키 없음) · lint · build\n'
  PYTHONUTF8=1 .venv/bin/python desktop/backend/test_backend.py | tail -1
  (cd desktop && npm run lint && npm run build >/dev/null && echo "lint · build 통과")
fi

printf '\n준비 끝. 앱 띄우기:  cd desktop && npm run dev\n'
printf '처음 뜰 때 손쉬운 사용(전역 단축키 Cmd+Shift+Space)·알림 권한을 물을 수 있다 — 막히는 곳은 HYO-77에 적는다\n'
