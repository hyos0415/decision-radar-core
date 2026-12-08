"""실행 엔진 — 에이전트 단계 하나를 무엇으로 돌리나 (HYO-99, 「흐름은 지휘자, 에이전트 단계만 갈아 끼운다」).

흐름(detect · revisit)은 그대로다. 단계는 `await runner.run(...)` 한 줄로 에이전트를 부르고 스키마로 검증된 답과 도구 호출 수를 받는다.

  LoopRunner        직접 쓴 에이전트 루프(loop.py) + 모델 자리(API · 스텁). 처음엔 LangChain create_agent였다 (ADR 0030, HYO-220)
  ClaudeCliRunner   구독 `claude -p` 한 번 = 에이전트 한 번, 도구는 읽기 전용 MCP 서버 — 루프는 Claude Code가 돈다
  CodexCliRunner    구독 `codex exec` 한 번 = 에이전트 한 번, 같은 읽기 전용 MCP 서버 — 루프는 codex가 돈다 (HYO-275, `RADAR_APP_ENGINE=codex-cli`)

capture는 루프 중간에 사람 승인(HITL)으로 멈춰야 해서 구독 CLI로 갈지 않는다 (HYO-99 §1-5) — capture.py가 loop를 직접 부른다.
"""

import asyncio
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import NamedTuple

from . import loop
from .loop import limit  # noqa: F401 — 예전 자리(engines.limit · revisit.limit)에서 부르는 곳이 있다


class AgentResult(NamedTuple):
    structured: object   # 스키마(pydantic)로 검증된 최종 답
    tool_calls: int      # 이 실행에서 부른 도구 수 (P3 tool_call_missing)


class LoopRunner:
    """모델 자리(models.AnthropicModel · stub_model.StubChat)를 받아 에이전트 루프를 돈다. 단계마다 새 대화로 시작한다."""

    def __init__(self, model):
        self.model = model
        self.engine = getattr(model, "engine", "api")

    def attach_log(self, ctx, flow, model_name):
        return self.model.attach_log(ctx, flow, model_name)

    async def run(self, *, name, system, user, schema, tools, ctx, max_turns):
        kind, val, conv = await loop.arun(self.model, name=name, system=system, conv=loop.Conversation.start(user), schema=schema,
                                          tools=tools, ctx=ctx, max_turns=max_turns)
        return AgentResult(val, conv.tool_calls)


class EngineError(RuntimeError):
    """CLI 엔진 실패 — 로그인 안 됨 · 구독 한도 · 시간 초과 · 결과 모양 이상. 흐름 단계가 model_error로 센다 (안전 실패)."""


LOGIN_MARKERS = ("not logged in", "/login", "please run claude auth", "invalid authentication", "authentication_error",
                 "authentication failed", "oauth token has expired", "invalid api key",
                 # codex (HYO-275) — 실제 로그아웃 출력은 아직 못 봤다(미확인). 바이너리 문자열 · `codex login status`의 「Not logged in」(위 「not logged in」이 잡는다)에서 고른 표지
                 "codex login", "no codex credentials", "not signed in", "stored credentials", "401 unauthorized", "token_expired")


def is_login_error(text):
    """CLI 실패 문구가 「로그인이 안 됐다」인가 — 앱이 이 실패를 「새 소식 없음」으로 읽지 않게 가린다 (HYO-278).
    `claude -p`는 로그아웃 상태에서 `Not logged in · Please run /login`을 내고 exit 1로 끝난다 (결과 JSON일 때도, 글자만일 때도 있다).
    `codex exec`의 표지는 미확인이다 — 못 잡으면 판정이 model_error로 끝나고, 원인은 판정 폴더(result.json · events.jsonl)에 남는다."""
    t = str(text or "").lower()
    return any(m in t for m in LOGIN_MARKERS)


class CliLog:
    """llm_log.CallLog와 같은 모양의 호출 기록 — CLI 실행 한 번 = llm_call 한 줄 (그 안의 여러 턴을 합친 사용량)."""

    def __init__(self, ctx, flow):
        self.ctx, self.flow, self.calls, self._lock = ctx, flow, [], threading.Lock()

    def add(self, rec):
        with self._lock:
            rec = {"type": "llm_call", "flow": self.flow, **rec, "seq": len(self.calls) + 1}
            self.calls.append(rec)
            self.ctx.events.append(rec)

    def totals(self):
        return {"model_calls": len(self.calls), "input_tokens": sum(c["input_tokens"] for c in self.calls),
                "output_tokens": sum(c["output_tokens"] for c in self.calls)}


MCP_SERVER = Path(__file__).resolve().parent / "mcp_tools.py"

# 판정 폴더 (HYO-264) — 판정 하나 = 폴더 하나. seen.txt(받은 프롬프트) · tools.jsonl(도구 호출) · result.json(결과 모양 · 턴 · 오류)을 남긴다.
# model_error의 원인을 볼 수 있는 유일한 도구 호출 기록이라 바로 지우지 않고 KEEP_DAYS일만 남긴다 (2026-11-30: 지우지 않아 약 2,700개가 쌓였다).
# mcp.json(MCP 서버에 넘긴 환경 변수 전체)은 진단에 쓸모가 없어 판정이 끝나면 바로 지운다.
RUNS_ENV, KEEP_ENV, KEEP_DAYS = "RADAR_CLI_RUNS", "RADAR_CLI_KEEP_DAYS", 14
RUN_FILES_KEPT = ("seen.txt", "tools.jsonl", "result.json")


def runs_root(env):
    """판정 폴더를 만들 곳 — RADAR_CLI_RUNS(앱은 데이터 폴더의 cli-runs/) · 없으면 임시 폴더의 radar-cli-runs/."""
    return Path((env or {}).get(RUNS_ENV) or os.path.join(tempfile.gettempdir(), "radar-cli-runs"))


def keep_days(env):
    """남길 날 수 — 못 읽는 값은 기본(14일). 0이면 지난 판정 폴더를 모두 지운다."""
    try:
        return max(0.0, float((env or {}).get(KEEP_ENV) or KEEP_DAYS))
    except ValueError:
        return float(KEEP_DAYS)


def prune_runs(env, now=None):
    """keep_days가 지난 판정 폴더를 지운다 → 지운 수. 예전 자리(임시 폴더 바로 아래 radar-cli-*)도 같은 기준으로 지운다. 어떤 실패에도 던지지 않는다."""
    cutoff = (now or time.time()) - keep_days(env) * 86400
    n = 0
    # 이름 모양이 맞는 것만 지운다 — RADAR_CLI_RUNS를 다른 폴더로 잘못 줘도 그 안의 남의 폴더는 건드리지 않는다
    for parent, ours in ((runs_root(env), RUN_NAME.match), (Path(tempfile.gettempdir()), LEGACY_NAME.match)):
        try:
            olds = [p for p in parent.iterdir() if ours(p.name) and p.is_dir() and not p.is_symlink() and p.stat().st_mtime < cutoff]
        except OSError:
            continue
        for p in olds:
            shutil.rmtree(p, ignore_errors=True)
            n += 1
    return n


RUN_NAME = re.compile(r"\d{8}-\d{6}-[A-Za-z0-9_-]+-[A-Za-z0-9_]{6,}$")   # mkdtemp(prefix="YYYYMMDD-HHMMSS-<agent>-")
LEGACY_NAME = re.compile(r"radar-cli-[A-Za-z0-9_]{6,}$")                # 예전 mkdtemp(prefix="radar-cli-") — radar-cli-runs는 안 맞는다
STRIP_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")  # 남아 있으면 Claude Code가 API 키로 과금한다 — 구독으로만 돌린다


def _kill_tree(proc):
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
        else:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except (ProcessLookupError, OSError):
        pass


class ClaudeCliRunner:
    """구독 `claude -p` 한 번 = 에이전트 한 번 (HYO-99 §2, 0단계 스파이크 product/spike/cli_engine/README.md).

    - 빈 실행 폴더 · `--setting-sources ""`(사용자 설정·hook 안 읽음) · `--no-session-persistence` · `--tools ""`(내장 도구 끔)
      · `--strict-mcp-config`로 읽기 MCP 서버(mcp_tools.py)만. `--bare`는 구독 로그인(OAuth)을 안 읽어서 못 쓴다
    - env에서 API 키를 지운다 → 구독(`apiKeySource: none`)으로만. 비용은 `cost_usd: None`, CLI가 주는 정가 환산은 `cost_usd_equiv`
    - 도구 기록(RADAR_TOOL_LOG)을 부모 ctx.events에 합치고 ctx.calls에 더한다 → 채점기·P3(tool_call_missing)가 지금처럼 돈다
    - 동시 실행은 세마포어(구독 한도) · 시간 초과는 프로세스 트리 종료
    """

    engine = "claude-cli"

    def __init__(self, model=None, effort="medium", *, bin=None, timeout=None, concurrency=None, radar_py=None):
        model = model or CLAUDE_CLI_MODEL
        self.model, self.effort = model, effort
        b = bin or os.environ.get("RADAR_CLAUDE_BIN") or shutil.which("claude") or "claude"
        self.bin = [sys.executable, b] if b.endswith(".py") else [b]  # .py = 테스트용 가짜 CLI (fake_cli.py)
        self.timeout = timeout or int(os.environ.get("RADAR_CLI_TIMEOUT", "300"))
        self._sem = asyncio.Semaphore(concurrency or int(os.environ.get("RADAR_CLI_CONCURRENCY", "2")))
        self.radar_py = radar_py
        self.log = None

    def attach_log(self, ctx, flow, model_name):
        self.log = CliLog(ctx, flow)
        prune_runs(ctx.env)   # 흐름 하나에 한 번 — 오래된 판정 폴더 정리 (HYO-264)
        return self.log

    def _cmd(self, system, schema, mcp_cfg, allowed):
        return [*self.bin, "-p", "--output-format", "json", "--system-prompt", system,
                "--json-schema", json.dumps(schema.model_json_schema(), ensure_ascii=False),
                "--tools", "", "--setting-sources", "", "--no-session-persistence",
                "--mcp-config", str(mcp_cfg), "--strict-mcp-config", "--allowedTools", *allowed,
                "--model", self.model, "--effort", self.effort, "--permission-mode", "dontAsk"]

    async def run(self, *, name, system, user, schema, tools, ctx, max_turns):
        root = runs_root(ctx.env)
        root.mkdir(parents=True, exist_ok=True)
        run = Path(tempfile.mkdtemp(prefix=time.strftime("%Y%m%d-%H%M%S-") + "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in name) + "-",
                                    dir=root))
        info = {"agent": name, "started": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
        try:
            out = await self._run_in(run, info, name=name, system=system, user=user, schema=schema, tools=tools, ctx=ctx, max_turns=max_turns)
            info["ok"] = True
            return out
        except Exception as e:
            info.update(ok=False, error=f"{type(e).__name__}: {str(e)[:500]}")
            raise
        finally:  # 환경 변수가 든 mcp.json은 바로 지우고, 결과 한 줄을 남긴다 (HYO-264)
            try:
                (run / "mcp.json").unlink(missing_ok=True)
                (run / "result.json").write_text(json.dumps(info, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            except OSError:
                pass

    async def _run_in(self, run, info, *, name, system, user, schema, tools, ctx, max_turns):
        from .tools import guarded_fetch, guarded_read, guarded_search  # 순환 import 피함
        names = [t.name for t in tools]
        guard = any(t is guarded_fetch or t is guarded_search or t is guarded_read for t in tools)
        log_path, seen_path = run / "tools.jsonl", run / "seen.txt"
        seen_path.write_text(user, encoding="utf-8")
        env = {k: v for k, v in ctx.env.items() if k not in STRIP_ENV}
        env.update({"PYTHONIOENCODING": "utf-8", "RADAR_TOOL_LOG": str(log_path), "RADAR_SEEN_FILE": str(seen_path),
                    "RADAR_PY": self.radar_py or ctx.radar_py})
        for k in STRIP_ENV:
            env.pop(k, None)
        server = {"command": sys.executable, "args": [str(MCP_SERVER), "--allow", ",".join(names), *(["--guard"] if guard else [])], "env": env}
        (run / "mcp.json").write_text(json.dumps({"mcpServers": {"radar": server}}, ensure_ascii=False), encoding="utf-8")
        cmd = self._cmd(system, schema, run / "mcp.json", [f"mcp__radar__{n}" for n in names])
        async with self._sem:
            t0 = time.time()
            proc = await asyncio.create_subprocess_exec(*cmd, cwd=run, env=env, stdin=asyncio.subprocess.PIPE,
                                                        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                                                        **({} if sys.platform == "win32" else {"start_new_session": True}))
            try:
                out, err = await asyncio.wait_for(proc.communicate(user.encode("utf-8")), timeout=self.timeout)
            except asyncio.TimeoutError:
                _kill_tree(proc)
                raise EngineError(f"engine_error: timeout {self.timeout}s ({name})")
            wall = round(time.time() - t0, 1)
        tool_lines = [json.loads(x) for x in log_path.read_text(encoding="utf-8").splitlines()] if log_path.exists() else []
        for t in tool_lines:  # 도구 기록을 부모에 — 스킬 transcript와 같은 모양으로 채점기가 읽는다
            ctx.events.extend(t.get("events") or [])
        ctx.calls += len(tool_lines)
        try:
            res = json.loads(out.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            tail = (err.decode("utf-8", "replace").strip() or out.decode("utf-8", "replace").strip())[-300:]  # 로그인 안내(「Not logged in」)는 stdout으로 나온다
            raise EngineError(f"engine_error: 결과 JSON 아님 (exit {proc.returncode}) {tail}")
        self._record(name, res, wall, len(tool_lines))
        info.update(subtype=res.get("subtype"), is_error=res.get("is_error"), num_turns=res.get("num_turns"), max_turns=max_turns,
                    tool_calls=len(tool_lines), wall_s=wall, structured_output=res.get("structured_output"))
        if res.get("is_error") or res.get("subtype") != "success":
            raise EngineError(f"engine_error: {res.get('subtype')} {str(res.get('result'))[:300]}")
        if res.get("num_turns", 0) > max_turns + 2:  # 도구 없이 2턴 · 도구 n번이면 n+2턴 (스파이크). API 엔진 루프의 턴 상한(loop.limit)과 같은 몫
            raise EngineError(f"engine_error: 턴 {res.get('num_turns')} > {max_turns} ({name})")
        so = res.get("structured_output")
        if so is None:
            raise EngineError(f"engine_error: structured_output 없음 ({name})")
        try:
            return AgentResult(schema.model_validate(so), len(tool_lines))
        except ValueError as ex:  # pydantic ValidationError — CLI가 스키마를 어겼다
            raise EngineError(f"engine_error: 스키마 불일치 ({name}): {str(ex)[:200]}")

    def _record(self, name, res, wall, n_tools):
        if self.log is None:
            return
        u = res.get("usage") or {}
        mu = res.get("modelUsage") or {}
        model = next(iter(mu), None) or self.model
        self.log.add({"agent": name, "model": model, "engine": self.engine, "billing": "subscription",
                      "input_tokens": u.get("input_tokens", 0) + u.get("cache_creation_input_tokens", 0) + u.get("cache_read_input_tokens", 0),
                      "output_tokens": u.get("output_tokens", 0), "estimated": False, "cost_usd": None,
                      "cost_usd_equiv": res.get("total_cost_usd"), "num_turns": res.get("num_turns"), "tool_calls": n_tools,
                      "wall_s": wall, "attempts": 1, **({"error": str(res.get("result"))[:200]} if res.get("is_error") else {})})


# ── Codex CLI (HYO-275) ───────────────────────────────────────────────────

CODEX_STRIP_ENV = ("OPENAI_API_KEY", "CODEX_API_KEY", *STRIP_ENV)  # 남아 있으면 codex가 API 키로 과금한다 — ChatGPT 구독으로만 돌린다
CODEX_TASK_HEAD = ("아래 지시와 사용자 입력대로 일한다. 쓸 수 있는 도구는 `radar` 서버의 읽기 도구뿐이다 — 셸 · 파일 · 웹 검색 · 패치 같은 "
                   "내장 도구는 쓰지 않는다. 최종 답은 주어진 JSON 스키마 하나뿐이다.\n\n")
CODEX_SEP = "\n\n---\n\n"
CODEX_FORBIDDEN_ITEMS = ("command_execution", "file_change", "web_search")   # codex 내장 도구 — 켜 두지 않지만, 이벤트에 보이면 안전 실패로 끊는다
CODEX_UNSUPPORTED_KEYS = ("default", "examples", "minItems", "maxItems", "uniqueItems", "minLength", "maxLength", "pattern", "format")
CODEX_MCP_NAME = "radar"
CLAUDE_CLI_MODEL = "claude-sonnet-5-5"   # 앱 detect · revisit 엔진(claude-cli)의 기본 모델 — ADR repo radar-slots.yaml agent-engine과 주간 사슬이 대조한다 (HYO-297)
DEFAULT_CODEX_MODEL = "default"   # `-m`을 빼고 codex가 고른다 (pipeline.agent.CODEX_DEFAULT_MODEL과 같다)


def _repo_on_path():
    root = str(Path(__file__).resolve().parents[2])
    if root not in sys.path:
        sys.path.insert(1, root)


def _drop_unsupported(node):
    """strict 출력(OpenAI)이 안 받는 키워드를 지운다 — 속성 이름(`properties`의 키)은 건드리지 않는다. 범위·길이는 pydantic이 답을 다시 검사한다."""
    if isinstance(node, list):
        return [_drop_unsupported(x) for x in node]
    if not isinstance(node, dict):
        return node
    out = {}
    for k, v in node.items():
        if k in CODEX_UNSUPPORTED_KEYS:
            continue
        out[k] = ({n: _drop_unsupported(sub) for n, sub in v.items()} if k in ("properties", "$defs", "definitions") and isinstance(v, dict)
                  else _drop_unsupported(v))
    return out


def codex_output_schema(schema):
    """pydantic 모델 → `codex exec --output-schema` 파일에 쓸 strict 스키마 (모든 키 required · additionalProperties false · 선택 키는 null 허용)."""
    _repo_on_path()
    from pipeline.importance.codex_backend import strict_schema
    return strict_schema(_drop_unsupported(schema.model_json_schema()))


def _resolve_ref(node, root):
    for _ in range(20):
        if not (isinstance(node, dict) and str(node.get("$ref", "")).startswith("#/")):
            break
        cur = root
        for part in node["$ref"][2:].split("/"):
            cur = cur.get(part, {}) if isinstance(cur, dict) else {}
        node = cur
    return node


def prune_codex_nulls(value, node, root):
    """strict로 받은 답에서, 원래 선택 키였던 null을 지운다 (`$ref` · anyOf를 따라간다) → claude가 키를 안 낼 때와 같은 모양."""
    node = _resolve_ref(node, root)
    if isinstance(node, dict) and isinstance(node.get("anyOf"), list):
        for br in node["anyOf"]:
            b = _resolve_ref(br, root)
            if isinstance(b, dict) and ((isinstance(value, dict) and b.get("properties")) or (isinstance(value, list) and b.get("items"))):
                node = b
                break
    if isinstance(value, dict) and isinstance(node, dict):
        props, req = node.get("properties") or {}, set(node.get("required") or [])
        return {k: prune_codex_nulls(v, props.get(k), root) for k, v in value.items() if not (v is None and k in props and k not in req)}
    if isinstance(value, list) and isinstance(node, dict):
        return [prune_codex_nulls(v, node.get("items"), root) for v in value]
    return value


class _CodexStream:
    """`codex exec --json`의 줄별 이벤트를 읽는다 — 도구 호출 수 · 사용량 · 실패 · 끊을 이유. 이벤트 모양은 codex 쪽 약속이라 모르는 줄은 넘긴다."""

    def __init__(self, names, max_turns):
        self.names, self.max_turns = set(names), max_turns
        self.tool_ids, self.anon = set(), 0
        self.usage = {"input_tokens": 0, "cached_input_tokens": 0, "output_tokens": 0}
        self.failed, self.errors, self.junk, self.last_text, self.violation = None, [], [], None, None
        self.lines = []   # events.jsonl — 요약만 (결과 본문은 tools.jsonl에 있다)

    @property
    def tool_events(self):
        return len(self.tool_ids) + self.anon

    def feed(self, line):
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            if line.strip():
                self.junk.append(line.strip()[:200])
            return
        if not isinstance(ev, dict):
            return
        t, it = ev.get("type"), ev.get("item") if isinstance(ev.get("item"), dict) else {}
        rec = {"type": t}
        if t in ("item.started", "item.updated", "item.completed"):
            ty = it.get("type")
            rec.update(item=ty, **{k: it[k] for k in ("server", "tool", "status") if k in it})
            if ty == "mcp_tool_call":
                if it.get("id") is not None:
                    self.tool_ids.add(it["id"])
                elif t == "item.started":
                    self.anon += 1
                if it.get("server") not in (None, CODEX_MCP_NAME) or (it.get("tool") and it["tool"] not in self.names):
                    self.violation = self.violation or f"engine_error: 허용하지 않은 도구 {it.get('server')}/{it.get('tool')}"
                if self.tool_events > self.max_turns:
                    self.violation = self.violation or f"engine_error: 턴 {self.tool_events} > {self.max_turns}"
            elif ty in CODEX_FORBIDDEN_ITEMS:
                self.violation = self.violation or f"engine_error: 내장 도구({ty}) 사용"
            elif ty == "agent_message" and t == "item.completed":
                self.last_text = it.get("text")
        elif t == "turn.completed":
            for k in self.usage:
                self.usage[k] += int((ev.get("usage") or {}).get(k) or 0)
        elif t in ("turn.failed", "error"):
            msg = str((ev.get("error") or {}).get("message") or ev.get("message"))[:300]
            rec["message"] = msg
            if t == "turn.failed":
                self.failed = msg
            else:
                self.errors.append(msg)
        self.lines.append(rec)


class CodexCliRunner(ClaudeCliRunner):
    """구독 `codex exec` 한 번 = 에이전트 한 번 (HYO-275) — ClaudeCliRunner와 같은 약속(run · attach_log · 판정 폴더 · 도구 기록 합치기)에 실행 모양만 다르다.

    - 빈 실행 폴더(`work/`) · `-s read-only` · `--skip-git-repo-check` · `--ephemeral` · `--ignore-user-config`(사용자 config.toml 안 읽음)
      · 내장 셸 · 웹 검색 · 앱 · 플러그인을 끈다 — 읽기 도구는 MCP 서버(mcp_tools.py) 하나(`mcp_servers.radar`, `-c`로 넘긴다)뿐
    - 시스템 프롬프트 플래그가 없다 → 지시를 프롬프트(stdin) 앞에 붙인다. 최종 답은 strict `--output-schema` + `-o`(마지막 답 파일)
    - env에서 OpenAI · Anthropic 키를 지운다 → ChatGPT 구독으로만. MCP 서버에는 RADAR_* 이름만 `env_vars`로 넘긴다 (값을 명령줄에 싣지 않는다)
    - **턴 상한**: codex에는 `--max-turns`가 없다 → `--json` 이벤트 스트림에서 MCP 도구 호출 수를 세어 max_turns를 넘는 순간 프로세스 트리를 끊고
      EngineError(턴 N > M)로 센다. revisit 가드(본 URL만 · 열기·검색·읽기 예산)는 MCP 서버가 그대로 집행한다
    - 내장 도구 이벤트(command_execution · file_change · web_search)나 radar 밖 도구 호출이 보이면 같은 방식으로 끊는다 (안전 실패)
    """

    engine = "codex-cli"

    def __init__(self, model=None, effort="medium", *, bin=None, timeout=None, concurrency=None, radar_py=None):
        _repo_on_path()
        from pipeline import agent
        self.model = (model or agent.codex_model()).strip() or DEFAULT_CODEX_MODEL
        self.effort = effort
        b = bin or os.environ.get("RADAR_CODEX_BIN") or shutil.which("codex") or "codex"
        self.bin = [sys.executable, b] if b.endswith(".py") else [b]  # .py = 테스트용 가짜 codex
        self.timeout = timeout or int(os.environ.get("RADAR_CLI_TIMEOUT", "600"))
        self._sem = asyncio.Semaphore(concurrency or int(os.environ.get("RADAR_CLI_CONCURRENCY", "2")))
        self.radar_py = radar_py
        self.log = None

    def _cmd(self, schema_path, last_path, names, guard, forward_env):
        """`codex exec` 명령줄 — 프롬프트는 stdin(`-`)."""
        toml = json.dumps   # 문자열 · 문자열 목록은 JSON이 곧 TOML이다
        cmd = [*self.bin, "exec", *([] if self.model in ("", DEFAULT_CODEX_MODEL) else ["-m", self.model]),
               "-s", "read-only", "--skip-git-repo-check", "--ephemeral", "--ignore-user-config",
               "--disable", "shell_tool", "--disable", "unified_exec", "--disable", "apps", "--disable", "plugins", "--disable", "view_image",  # 로컬 그림 읽기도 (HYO-282)
               "-c", f'model_reasoning_effort="{self.effort}"', "-c", 'web_search="disabled"', "-c", 'approval_policy="never"']
        if names:
            srv = f"mcp_servers.{CODEX_MCP_NAME}"
            cmd += ["-c", f"{srv}.command={toml(sys.executable)}",
                    "-c", f"{srv}.args={toml([str(MCP_SERVER), '--allow', ','.join(names), *(['--guard'] if guard else [])])}",
                    "-c", f"{srv}.env_vars={toml(forward_env)}", "-c", f"{srv}.enabled_tools={toml(list(names))}",
                    "-c", f'{srv}.default_tools_approval_mode="approve"',
                    "-c", f"{srv}.startup_timeout_sec=60", "-c", f"{srv}.tool_timeout_sec={min(self.timeout, 300)}"]
        else:
            cmd += ["-c", "mcp_servers={}"]
        if sys.platform == "win32":
            cmd += ["-c", 'windows.sandbox="unelevated"']
        return cmd + ["--output-schema", str(schema_path), "-o", str(last_path), "--json", "-"]

    async def _run_in(self, run, info, *, name, system, user, schema, tools, ctx, max_turns):
        from .tools import guarded_fetch, guarded_read, guarded_search  # 순환 import 피함
        names = [t.name for t in tools]
        guard = any(t is guarded_fetch or t is guarded_search or t is guarded_read for t in tools)
        log_path, seen_path, schema_path, last_path = run / "tools.jsonl", run / "seen.txt", run / "schema.json", run / "last.json"
        work = run / "work"   # codex의 작업 폴더 — 비어 있다
        work.mkdir()
        seen_path.write_text(user, encoding="utf-8")
        schema_path.write_text(json.dumps(codex_output_schema(schema), ensure_ascii=False), encoding="utf-8")
        env = {k: v for k, v in ctx.env.items() if k not in CODEX_STRIP_ENV}
        env.update({"PYTHONIOENCODING": "utf-8", "RADAR_TOOL_LOG": str(log_path), "RADAR_SEEN_FILE": str(seen_path),
                    "RADAR_PY": self.radar_py or ctx.radar_py})
        for k in CODEX_STRIP_ENV:
            env.pop(k, None)
        forward = sorted({k for k in env if k.startswith("RADAR_")} | {"PYTHONIOENCODING"})
        cmd = self._cmd(schema_path, last_path, names, guard, forward)
        info["cmd"] = cmd[len(self.bin):]   # result.json에 남긴다 — 실제 확인 때 그대로 다시 돌려 볼 수 있다 (프롬프트는 seen.txt)
        st = _CodexStream(names, max_turns)
        async with self._sem:
            t0 = time.time()
            proc = await asyncio.create_subprocess_exec(*cmd, cwd=work, env=env, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                                                        stderr=asyncio.subprocess.PIPE, limit=1 << 26,
                                                        **({} if sys.platform == "win32" else {"start_new_session": True}))
            try:
                err = await asyncio.wait_for(self._drive(proc, (CODEX_TASK_HEAD + system + CODEX_SEP + user).encode("utf-8"), st), timeout=self.timeout)
            except asyncio.TimeoutError:
                _kill_tree(proc)
                raise EngineError(f"engine_error: timeout {self.timeout}s ({name})")
            finally:
                (run / "events.jsonl").write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in st.lines), encoding="utf-8")
            wall = round(time.time() - t0, 1)
        tool_lines = [json.loads(x) for x in log_path.read_text(encoding="utf-8").splitlines()] if log_path.exists() else []
        for t in tool_lines:  # 도구 기록을 부모에 — 스킬 transcript와 같은 모양으로 채점기가 읽는다
            ctx.events.extend(t.get("events") or [])
        ctx.calls += len(tool_lines)
        info.update(num_turns=len(tool_lines) + 1, max_turns=max_turns, tool_calls=len(tool_lines), tool_events=st.tool_events, wall_s=wall,
                    exit_code=proc.returncode, usage=st.usage)
        if st.violation:
            raise EngineError(f"{st.violation} ({name})")
        last = last_path.read_text(encoding="utf-8") if last_path.exists() else None
        if not (last or "").strip() and st.last_text and not st.failed:
            last = st.last_text   # -o가 안 만들어졌을 때만 — 마지막 agent_message
        if st.failed or not (last or "").strip():
            tail = st.failed or "; ".join(st.errors)[:300] or err.decode("utf-8", "replace").strip()[-300:] or " ".join(st.junk)[-300:]  # 로그인 안내가 어디로 나오는지 미확인 — 다 본다
            raise EngineError(f"engine_error: codex 실패 (exit {proc.returncode}) {tail}")
        if len(tool_lines) > max_turns:   # 서버가 센 호출 수도 같은 상한 (이벤트로 못 세었을 때의 안전망)
            raise EngineError(f"engine_error: 턴 {len(tool_lines)} > {max_turns} ({name})")
        try:
            so = json.loads(last)
        except json.JSONDecodeError:
            raise EngineError(f"engine_error: 마지막 답이 JSON 아님 ({name}): {last[:200]}")
        self._record(name, st, wall, len(tool_lines))
        info["structured_output"] = so
        try:
            root = schema.model_json_schema()
            return AgentResult(schema.model_validate(prune_codex_nulls(so, root, root)), len(tool_lines))
        except ValueError as ex:  # pydantic ValidationError — codex가 스키마를 어겼다
            raise EngineError(f"engine_error: 스키마 불일치 ({name}): {str(ex)[:200]}")

    async def _drive(self, proc, prompt, st):
        """프롬프트를 stdin으로 주고, stdout 이벤트를 줄마다 읽으며 끊을 이유가 생기면 바로 프로세스 트리를 끊는다 → stderr 전체."""
        async def feed():
            try:
                proc.stdin.write(prompt)
                await proc.stdin.drain()
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                try:
                    proc.stdin.close()
                except OSError:
                    pass

        async def read_out():
            killed = False
            while True:
                line = await proc.stdout.readline()
                if not line:
                    break
                st.feed(line.decode("utf-8", "replace"))
                if st.violation and not killed:
                    killed = True
                    _kill_tree(proc)

        _, _, err = await asyncio.gather(feed(), read_out(), proc.stderr.read())
        await proc.wait()
        return err

    def _record(self, name, st, wall, n_tools):
        if self.log is None:
            return
        self.log.add({"agent": name, "model": f"codex/{self.model}", "engine": self.engine, "billing": "subscription",
                      "input_tokens": st.usage["input_tokens"], "output_tokens": st.usage["output_tokens"],
                      "cached_input_tokens": st.usage["cached_input_tokens"], "estimated": False, "cost_usd": None,
                      "cost_usd_equiv": None, "num_turns": n_tools + 1, "tool_calls": n_tools, "wall_s": wall, "attempts": 1})


def as_runner(model_or_runner):
    """흐름 입구에서 — 모델이 오면 LoopRunner로 감싼다 (eval 어댑터·데스크톱이 모델을 넘기는 자리를 안 바꾼다)."""
    return model_or_runner if hasattr(model_or_runner, "run") and hasattr(model_or_runner, "attach_log") else LoopRunner(model_or_runner)
