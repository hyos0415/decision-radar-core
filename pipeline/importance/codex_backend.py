"""구독 `codex exec` 백엔드 — GPT Sol을 Claude CLI 후보와 같은 조건으로 잰다 (HYO-169, 2026-11-12 사용자: 「Sol도 test로 — API로 하면 공정하지 않다」).

- 모델 이름 `codex-cli/<모델 id>` (예 `codex-cli/gpt-6-sol`) — make_backend가 고른다. effort medium (Claude CLI 후보 · 운영 Sol API와 같다)
- ChatGPT 구독의 codex는 운영 모델 `gpt-6.1-sol`을 받지 않는다(`model_not_found`, 11/12 확인) — 한 판 앞 `gpt-6-sol`만 된다
- `ClaudeCliBackend`의 문구(`prompts_cli`) · 묶음 · 순서 섞기 · 번호 되짚기 · 안전 실패를 그대로 쓴다. 다른 것은 실행 한 번의 모양뿐이다
- codex에는 시스템 프롬프트를 바꾸는 플래그가 없다 — 분류 지시를 사용자 메시지 앞에 붙인다. codex 자체 기본 지시(약 1.4만 토큰)는 그대로 붙는다
- 격리: 빈 실행 폴더 · `--ignore-user-config` · `mcp_servers={}` · `--ephemeral` · `-s read-only` · 프롬프트는 stdin(`-`) ·
  `--output-schema`(묶음 · 단건 스키마) · `-o`(마지막 답 파일) · `--json`(사용량 이벤트). Windows는 `windows.sandbox="unelevated"`
- env에서 OpenAI 키를 지운다 → ChatGPT 구독으로만
- 실패(로그인 · 한도 · 시간 초과 · 마지막 답 없음 · JSON 아님)는 CliError — 한 번 더 시도하고, 관문 · 평가는 안전 실패로 다룬다
- 모델 id `default`(HYO-275)는 `-m`을 빼고 codex가 알아서 고르게 한다 — `--ignore-user-config`라 사용자 config.toml의 model이 아니라 codex 내장 기본이다
- `run_structured`는 같은 실행 모양을 관문 밖(자리 질의 · 관심사 질의 — pipeline/slots.py · interest.py)에서 쓰게 한 것이다 (HYO-275)
- 테스트: env `RADAR_CODEX_BIN`에 `.py`(가짜 codex, `pipeline/tests/fake_codex.py`)를 꽂는다
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .cli_backend import CliError, ClaudeCliBackend, _kill_tree

PREFIX = "codex-cli/"
STRIP_ENV = ("OPENAI_API_KEY", "CODEX_API_KEY", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
TASK_HEAD = ("아래 지시대로 분류 답만 낸다. 셸 · 파일 · 웹 같은 도구를 쓰지 않는다. "
             "최종 답은 주어진 JSON 스키마 하나뿐이다.\n\n")
SEP = "\n\n---\n\n"


DEFAULT_MODEL_ID = "default"   # `-m`을 빼고 codex가 고르게 한다 (HYO-275)
# codex 내장 도구 끄기 (HYO-282) — 셸(shell_tool · unified_exec) · 앱 · 플러그인 · 로컬 그림 보기 · 웹 검색. 관문 · 등급 · 자리 · 관심사와 eval 채점기(codex)가 쓴다
NO_TOOLS = ("--disable", "shell_tool", "--disable", "unified_exec", "--disable", "apps", "--disable", "plugins", "--disable", "view_image",
            "-c", 'web_search="disabled"')


def build_cmd(bin, model, effort, schema_path, last_path):
    """`codex exec` 한 번의 명령줄 — 관문 · 자리 질의 · 관심사 질의가 같다. 프롬프트는 stdin(`-`)."""
    # 도구를 모두 끈다 (HYO-282) — 이 단계들은 도구가 필요 없다(프롬프트는 stdin, 답은 --output-schema로 codex가 파일에 쓴다). `-s read-only`는
    # 쓰기만 막고 디스크 전체를 읽게 둔다 — 셸이 켜져 있으면 모델이 레포 · .env를 읽을 수 있었다(실측 12/06: `head -1 …/CLAUDE.md` 성공).
    # 입력은 인터넷에서 모은 소식 글이라 글 속 지시가 그 읽기를 시킬 수 있다. Claude 쪽 사슬의 `--tools ""`와 같은 자리, 앱 엔진(engines.CodexCliRunner)과 같은 끄기
    cmd = [*bin, "exec", *([] if model in ("", DEFAULT_MODEL_ID) else ["-m", model]),
           "-s", "read-only", "--skip-git-repo-check", "--ephemeral", "--ignore-user-config", *NO_TOOLS,
           "-c", f'model_reasoning_effort="{effort}"', "-c", "mcp_servers={}",
           "--output-schema", str(schema_path), "-o", str(last_path), "--json"]
    if sys.platform == "win32":
        cmd += ["-c", 'windows.sandbox="unelevated"']
    return cmd + ["-"]


def resolve_bin(bin=None):
    b = bin or os.environ.get("RADAR_CODEX_BIN") or shutil.which("codex") or "codex"
    return [sys.executable, b] if b.endswith(".py") else [b]


def env_without_keys():
    env = {k: v for k, v in os.environ.items() if k not in STRIP_ENV}
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def exec_once(bin, model, effort, system, prompt, schema, timeout, tmp_prefix="radar-gate-codex-"):
    """한 번 실행 → (Claude CLI 결과 모양으로 맞춘 dict, 걸린 초). 실패는 CliError."""
    with tempfile.TemporaryDirectory(prefix=tmp_prefix) as run:
        sp, lp = Path(run) / "schema.json", Path(run) / "last.json"
        sp.write_text(json.dumps(schema, ensure_ascii=False), encoding="utf-8")
        t0 = time.perf_counter()
        proc = subprocess.Popen(build_cmd(bin, model, effort, sp, lp), cwd=run, env=env_without_keys(), stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            out, err = proc.communicate((TASK_HEAD + system + SEP + prompt).encode("utf-8"), timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_tree(proc)
            proc.communicate()
            raise CliError(f"timeout {timeout}s")
        wall = round(time.perf_counter() - t0, 3)
        last = lp.read_text(encoding="utf-8") if lp.exists() else None
    usage, failed = {}, None
    for line in out.decode("utf-8", "replace").splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if ev.get("type") == "turn.completed":
            usage = ev.get("usage") or {}
        elif ev.get("type") in ("turn.failed", "error"):
            failed = str((ev.get("error") or {}).get("message") or ev.get("message"))[:300]
    if failed or not (last or "").strip():
        raise CliError(f"codex 실패 (exit {proc.returncode}) {failed or err.decode('utf-8', 'replace')[-300:]}")
    try:
        so = json.loads(last)
    except json.JSONDecodeError:
        raise CliError(f"마지막 답이 JSON 아님: {last[:200]}")
    return {"subtype": "success", "is_error": False, "structured_output": so, "num_turns": 1, "total_cost_usd": None,
            "usage": {"input_tokens": usage.get("input_tokens", 0), "output_tokens": usage.get("output_tokens", 0)},
            "modelUsage": {model: {}}}, wall


def strict_schema(schema):
    """`--output-schema`는 OpenAI 구조화 출력(strict)이라 모든 객체에 `additionalProperties: false`와 「모든 키 required」가 있어야 한다 —
    `claude --json-schema`용 스키마(자리 질의의 선택 키 `switch` · `missing` 등)를 그 모양으로 바꾼다. 선택 키는 null 허용으로 두고
    (`prune_nulls`가 답에서 지운다), 범위 키워드(minimum · maximum)는 뺀다 — 범위는 스크립트가 다시 검사한다 (규율 1). 입력은 바꾸지 않는다."""
    if isinstance(schema, list):
        return [strict_schema(x) for x in schema]
    if not isinstance(schema, dict):
        return schema
    out = {k: strict_schema(v) for k, v in schema.items() if k not in ("minimum", "maximum")}
    props = schema.get("properties")
    if isinstance(props, dict):
        req = set(schema.get("required") or [])
        out["additionalProperties"] = False
        out["required"] = list(props)
        for k in props:
            if k not in req:
                p = out["properties"][k]
                if isinstance(p.get("type"), str):
                    p["type"] = [p["type"], "null"]
                if "enum" in p:
                    p["enum"] = [*p["enum"], None]
    return out


def prune_nulls(value, schema):
    """strict로 바꿔 받은 답에서, 원래 선택 키였던 null을 지운다 → `claude`가 키를 안 낼 때와 같은 모양."""
    if isinstance(value, dict) and isinstance(schema, dict):
        props, req = schema.get("properties") or {}, set(schema.get("required") or [])
        return {k: prune_nulls(v, props.get(k)) for k, v in value.items() if not (v is None and k in props and k not in req)}
    if isinstance(value, list) and isinstance(schema, dict):
        return [prune_nulls(v, schema.get("items")) for v in value]
    return value


def run_structured(system, prompt, schema, *, model=None, effort="medium", timeout=900, bin=None, tmp_prefix="radar-codex-"):
    """구독 `codex exec` 한 번 → (structured_output, 원본). 자리 질의 · 관심사 질의의 `claude -p` 자리 (HYO-275). 실패는 CliError."""
    from .. import agent
    res, _wall = exec_once(resolve_bin(bin), model or agent.codex_model(), effort, system, prompt,
                           strict_schema(schema), timeout, tmp_prefix)
    return prune_nulls(res["structured_output"], schema), res


class CodexCliBackend(ClaudeCliBackend):
    engine = "codex-cli"

    def __init__(self, model, *, log=None, effort=None, bin=None, timeout=None, batch=None, seed=None):
        super().__init__(model, log=log, effort=effort, bin=bin or "codex", timeout=timeout, batch=batch, seed=seed)
        self.bin = resolve_bin(bin)
        self.model = model[len(PREFIX):] if model.startswith(PREFIX) else model
        self.name = PREFIX + self.model

    @staticmethod
    def _env():
        return env_without_keys()

    def _cmd(self, schema_path, last_path):
        return build_cmd(self.bin, self.model, self.effort, schema_path, last_path)

    def _once(self, system, prompt, schema, timeout=None):
        """한 번 실행 → (Claude CLI 결과 모양으로 맞춘 dict, 걸린 초). 실패는 CliError."""
        return exec_once(self.bin, self.model, self.effort, system, prompt, schema, timeout or self.timeout)
