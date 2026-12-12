#!/usr/bin/env bash
# Decision Radar 처음 설치 — clone 다음 명령 하나로 스텁 모드 앱까지 (HYO-304, 설계 docs/design/setup-sh.md).
#
#   ./setup.sh                 # Python 3.12(uv) · 의존성 · Node 의존성 · 첫 결과 확인 → 앱 띄우는 법 안내
#   ./setup.sh --backend-only  # Node 없이: 백엔드만 스텁 모드로 잠깐 띄워 /health 확인
#   ./setup.sh --with-registry # 데이터 등록부 빌드 · 테스트 의존성(rdflib · pyshacl · owlrl)도
#   ./setup.sh --no-start      # 끝의 「앱 띄우기」 안내를 뺀다 (scripts/setup_dev.sh가 부를 때)
#   ./setup.sh --dry-run       # 하려는 명령만 찍는다 (아무것도 설치 · 실행하지 않는다)
#   ./setup.sh --verbose       # 실패 로그를 줄이지 않고 전부 보인다
#
# API 키 · .env · 형제 폴더 · 구독 로그인 없이 돈다. 이 폴더 안(.venv · desktop/node_modules)과 uv가 받는 Python 3.12 말고는
# 시스템에 아무것도 설치하지 않는다. 실사용 설정 · 주간 예약 · Postgres는 하지 않는다 — README 「처음 설정」.
# Apple Silicon macOS만 확인했다. 다시 돌려도 안전하다 (있는 것은 건너뛴다).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"

BACKEND_ONLY=0; WITH_REGISTRY=0; NO_START=0; DRY=0; VERBOSE=0
for a in "$@"; do
  case "$a" in
    --backend-only) BACKEND_ONLY=1 ;;
    --with-registry) WITH_REGISTRY=1 ;;
    --no-start) NO_START=1 ;;
    --dry-run) DRY=1 ;;
    --verbose) VERBOSE=1 ;;
    -h|--help) sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) printf '모르는 옵션: %s — ./setup.sh --help\n' "$a" >&2; exit 2 ;;
  esac
done

TOTAL=6
step() { printf '\n== %s/%s %s\n' "$1" "$TOTAL" "$2"; }
note() { printf '%s\n' "$*"; }
fail() { printf '\n실패: %s\n' "$1" >&2; exit 1; }
# 명령 한 개를 돌린다. --dry-run이면 찍기만 한다. 실패하면 로그 끝 20줄(--verbose면 전부)을 보이고 멈춘다.
run() {
  local what="$1"; shift
  if [ "$DRY" = 1 ]; then printf '  $ %s\n' "$*"; return 0; fi
  local log; log="$(mktemp)"
  if ! "$@" >"$log" 2>&1; then
    printf '\n실패: %s\n' "$what" >&2
    if [ "$VERBOSE" = 1 ]; then cat "$log" >&2; else tail -n 20 "$log" >&2; fi
    rm -f "$log"; exit 1
  fi
  rm -f "$log"
}
# --dry-run은 기기를 점검만 한다 — 없는 것은 「실제 실행이면 여기서 멈춘다」고만 말한다.
missing() {   # 사유 · 고치는 말
  if [ "$DRY" = 1 ]; then note "  (dry-run) $1 — 실제 실행이면 여기서 멈춘다: $2"; else fail "$1 — $2"; fi
}

VENV_PY=".venv/bin/python"

# ---------------------------------------------------------------- 0. 환경 점검
step 0 "환경 점검"
[ -f requirements.txt ] && [ -d desktop ] && [ -d .claude/skills/jhs-decisions ] \
  || fail "레포 맨 위가 아니다 — setup.sh가 있는 폴더에서 ./setup.sh 로 돌린다"
if [ "$(uname -s)" = "Darwin" ] && [ "$(uname -m)" = "arm64" ]; then
  note "Apple Silicon macOS"
else
  note "주의: $(uname -s) $(uname -m) — 이 스크립트는 Apple Silicon macOS만 확인했다. 계속하지만 보증하지 않는다"
fi
# 셸에 RADAR_*가 남아 있으면 npm run dev가 실사용 모드로 뜨려다 시작 검사에서 거부된다. 값은 찍지 않는다 (키가 들어 있을 수 있다)
RADAR_NAMES="$(env | sed -n 's/^\(RADAR_[A-Za-z0-9_]*\)=.*/\1/p' | sort | tr '\n' ' ')"
if [ -n "$RADAR_NAMES" ]; then
  fail "셸에 RADAR_* 환경 변수가 있다(이름만: ${RADAR_NAMES}) — 스텁으로 돌리려면 RADAR_*가 없는 새 셸에서 다시 돌린다 (또는 unset 이름)"
fi
note "RADAR_* 없음 — 스텁 모드로 설치한다"

# ---------------------------------------------------------------- 1. Python 3.12
step 1 "Python 3.12 (uv)"
if ! command -v uv >/dev/null 2>&1; then
  missing "uv가 없다" "설치: brew install uv (또는 https://docs.astral.sh/uv/ 의 안내). 몰래 설치하지 않는다"
fi
if [ -x "$VENV_PY" ]; then
  "$VENV_PY" -c 'import sys; sys.exit(0 if sys.version_info[:2] == (3, 12) else 1)' \
    || fail ".venv가 Python 3.12가 아니다 — 지우지 않았다. rm -rf .venv 하고 다시 돌린다"
  note ".venv 있음(3.12) — 그대로 쓴다"
else
  run "Python 3.12 받기" uv python install 3.12
  run ".venv 만들기" uv venv --python 3.12 .venv
  [ "$DRY" = 1 ] || note ".venv 만듦 ($("$VENV_PY" --version))"
fi

# ---------------------------------------------------------------- 2. 의존성
step 2 "Python 의존성"
REQS=(-r requirements.txt -r product/requirements.txt)
[ "$WITH_REGISTRY" = 1 ] && REQS+=(-r registry/requirements.txt)
run "Python 의존성 설치 (${REQS[*]})" uv pip install --python "$VENV_PY" "${REQS[@]}"
run "의존성 충돌 검사(uv pip check)" uv pip check --python "$VENV_PY"
[ "$DRY" = 1 ] || note "설치 끝 — 충돌 없음"

# ---------------------------------------------------------------- 3 · 4. Node
if [ "$BACKEND_ONLY" = 1 ]; then
  step 3 "Node.js — 건너뜀 (--backend-only)"
  step 4 "desktop npm ci — 건너뜀 (--backend-only)"
else
  step 3 "Node.js"
  if ! command -v node >/dev/null 2>&1; then
    missing "Node 22가 없다" "brew install node@22. Node 없이 백엔드만 보려면 ./setup.sh --backend-only"
  else
    NODE_MAJOR="$(node -p 'process.versions.node.split(".")[0]')"
    note "node $(node -v) · npm $(npm -v)"
    [ "$NODE_MAJOR" -ge 20 ] || missing "Node $NODE_MAJOR는 오래됐다" "20 이상(CI는 22) — brew install node@22"
  fi
  step 4 "desktop npm ci"
  run "desktop npm ci" npm --prefix desktop ci
  [ "$DRY" = 1 ] || note "desktop/node_modules 준비 끝"
fi

# ---------------------------------------------------------------- 5. 첫 결과 확인
step 5 "첫 결과 확인 (스텁 — 키 · 모델 없음)"
# 공개 사본에는 53케이스 정답지가 없다 — 평범한 --stub은 멈추므로 합성 케이스(--synthetic)로 본다
if [ "$DRY" = 1 ]; then
  printf '  $ %s\n' "$VENV_PY product/radar/run_eval.py --stub --synthetic"
else
  EVAL_OUT="$("$VENV_PY" product/radar/run_eval.py --stub --synthetic 2>&1)" \
    || { printf '%s\n' "$EVAL_OUT" | tail -n 20 >&2; fail "합성 케이스 스텁이 실패했다 (run_eval --stub --synthetic)"; }
  # 출력을 읽어 실제 숫자를 보인다 — 종료 코드만 믿지 않는다
  N_PASS="$(printf '%s\n' "$EVAL_OUT" | grep -c '"pass": true' || true)"
  N_FAIL="$(printf '%s\n' "$EVAL_OUT" | grep -c '"pass": false' || true)"
  CTRL="$(printf '%s\n' "$EVAL_OUT" | sed -n 's/.*"controls": "\([0-9]*\)\/\([0-9]*\) 잡힘".*/\1 \2/p' | tail -n 1)"
  { [ "$N_PASS" -gt 0 ] && [ "$N_FAIL" = 0 ] && [ -n "$CTRL" ] && [ "${CTRL% *}" = "${CTRL#* }" ]; } \
    || fail "스텁 결과가 이상하다 (통과 $N_PASS · 실패 $N_FAIL · 음성 대조 '${CTRL:-없음}') — ./setup.sh --verbose 로 다시, 또는 python product/radar/run_eval.py --stub --synthetic"
  note "합성 케이스 ${N_PASS}개 통과 · 음성 대조 ${CTRL% *}/${CTRL#* } 잡힘"
fi
if [ "$BACKEND_ONLY" = 1 ]; then
  if [ "$DRY" = 1 ]; then
    printf '  $ %s\n' "$VENV_PY desktop/backend/server.py --port <빈 포트> --data-dir <임시 폴더>  →  curl /health  →  끈다"
  else
    TMP="$(mktemp -d)"; LOG="$TMP/server.log"; PID=""
    trap '[ -n "$PID" ] && kill "$PID" 2>/dev/null || true; rm -rf "$TMP"' EXIT
    PORT="$("$VENV_PY" -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')"
    "$VENV_PY" desktop/backend/server.py --port "$PORT" --data-dir "$TMP/data" >"$LOG" 2>&1 &
    PID=$!
    OKH=0
    for _ in $(seq 1 40); do
      if curl -fs "http://127.0.0.1:$PORT/health" >/dev/null 2>&1; then OKH=1; break; fi
      kill -0 "$PID" 2>/dev/null || break
      sleep 0.5
    done
    if [ "$OKH" != 1 ]; then
      printf '\n실패: 백엔드가 /health에 답하지 않았다\n' >&2
      if [ "$VERBOSE" = 1 ]; then cat "$LOG" >&2; else tail -n 20 "$LOG" >&2; fi
      exit 1
    fi
    note "백엔드(스텁) /health 응답 — $(curl -fs "http://127.0.0.1:$PORT/health" | head -c 200)"
  fi
fi

# ---------------------------------------------------------------- 6. 끝
step 6 "끝"
if [ "$DRY" = 1 ]; then
  note "dry-run — 아무것도 설치하거나 실행하지 않았다"
  exit 0
fi
note "스텁이 통과한 것은 배관이 이어졌다는 뜻이지, 모델의 판단을 잰 것이 아니다."
if [ "$BACKEND_ONLY" = 1 ]; then
  note "Node 없이 백엔드만 확인했다. 앱 화면까지 보려면 Node 22를 설치하고 ./setup.sh 를 다시 돌린다."
elif [ "$NO_START" = 0 ]; then
  note ""
  note "앱 띄우기:  cd desktop && npm run dev    (처음 뜰 때 알림 · 손쉬운 사용 권한을 물을 수 있다)"
  note "              스텁 모드 — 샘플 데이터로 뜬다. 설치본(npm run app:pack)은 이 스크립트가 만들지 않는다."
fi
note "하지 않은 것: 실사용 설정(키 · 구독 로그인 · 결정 기록 repo) · 주간 예약 · Postgres — README 「처음 설정」."
