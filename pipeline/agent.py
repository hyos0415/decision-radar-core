"""주간 사슬의 모델 단계가 어느 구독 CLI를 쓸지 고르는 스위치 하나 — `RADAR_AGENT=claude|codex` (HYO-275).

- 기본은 `claude` — 안 켜면 예전과 완전히 같다 (관문 `claude-cli/claude-haiku-5-5` · 등급 `claude-cli/claude-sonnet-5-5` ·
  자리 · 관심사 질의 `claude -p`). 스위치는 **기본값만** 바꾼다: 단계별 지정(RADAR_GATE · `weekly-tiers --model` · `--engine` ·
  RADAR_SLOTS_ENGINE · RADAR_INTEREST_ENGINE)은 언제나 이긴다
- `codex` — 관문 · 주간 등급 · 자리 질의 · 관심사 질의가 모두 구독 `codex exec`로 돈다 (ChatGPT 로그인). 모델은 `RADAR_CODEX_MODEL`,
  없으면 `default` = `-m`을 빼고 codex가 고른다 (`--ignore-user-config`라 사용자 config.toml이 아니라 codex 내장 기본)
- 이 파일은 가볍게 둔다 (pipeline.* 어디서든 가져온다) — 실행 모양은 `pipeline/importance/codex_backend.py`
"""
import os

ENV = "RADAR_AGENT"
AGENTS = ("claude", "codex")
CODEX_MODEL_ENV = "RADAR_CODEX_MODEL"
CODEX_DEFAULT_MODEL = "default"
CLAUDE_GATE = "claude-cli/claude-haiku-5-5"      # collector/weekly.py DEFAULT_GATE와 같다 (collector/weekly.py는 이 값을 그대로 DEFAULT_GATE로 둔다)
CLAUDE_TIERS = "claude-cli/claude-sonnet-5-5"    # pipeline/importance/cli.py WEEKLY_MODEL


def _get(key, env):
    """env가 주어지면 그 사전만 본다(테스트). 없으면 os.environ → 이 레포의 `.env` 한 줄 (수집기 · 관문 키와 같은 찾는 순서, 값을 os.environ에 넣지 않는다)."""
    if env is not None:
        return env.get(key)
    if os.environ.get(key):
        return os.environ[key]
    from .importance.keys import env_key
    return env_key(key)


def current(env=None):
    """지금 고른 에이전트 — `claude`(기본) 또는 `codex`. 다른 값이면 조용히 claude로 두지 않고 멈춘다 (오타가 엉뚱한 구독을 쓰게 하지 않는다)."""
    v = (_get(ENV, env) or "claude").strip().lower()
    if v not in AGENTS:
        raise SystemExit(f"{ENV}={v!r} — claude · codex 중 하나여야 한다")
    return v


def codex_model(env=None):
    return (_get(CODEX_MODEL_ENV, env) or "").strip() or CODEX_DEFAULT_MODEL


def gate_default(env=None):
    """관문 기본 백엔드 (`RADAR_GATE` · `--gate`가 없을 때)."""
    return f"codex-cli/{codex_model(env)}" if current(env) == "codex" else CLAUDE_GATE


def tiers_default(env=None):
    """주간 등급 재분류 기본 백엔드 (`weekly-tiers --model`이 없을 때)."""
    return f"codex-cli/{codex_model(env)}" if current(env) == "codex" else CLAUDE_TIERS


def engine_default(env_name, env=None):
    """자리 · 관심사 질의의 기본 엔진 — 단계별 env(`RADAR_SLOTS_ENGINE` · `RADAR_INTEREST_ENGINE`)가 먼저, 없으면 스위치를 따른다."""
    env = os.environ if env is None else env
    return env.get(env_name) or current(env)
