"""가짜 `codex` — 구독 없이 CodexCliRunner 배관을 검증한다 (HYO-275 2단계). `RADAR_CODEX_BIN=product/radar/fake_codex_app.py`로 꽂는다.

진짜 `codex exec`처럼: 프롬프트는 stdin · `-c mcp_servers.radar.*`의 MCP 서버를 **실제로** 하나 띄워(stdio, 서버에는 `env_vars`에 적은 환경 변수만 간다)
도구를 부르고 · `--json` 이벤트(thread.started · turn.started · item.started/completed(mcp_tool_call · agent_message) · turn.completed)를 내고 ·
`-o` 파일에 마지막 답을 쓴다. 이벤트 모양은 codex 바이너리 · 문서에서 읽은 추정이라 **실제 codex 모양은 미확인**이다.
- `--output-schema`가 strict(모든 객체 additionalProperties=false · 모든 키 required · 범위 키워드 없음)가 아니면 turn.failed (실제 API가 거부하는 것)
- 답은 기본이 스텁 정책(radar/stub_policy)이다: env RADAR_FAKE_CODEX_FLOW=detect|revisit, RADAR_FAKE_CODEX_SCRIPT(JSON, 없으면 기본 대본).
  스텁 답에서 빠진 선택 키는 strict 모양대로 null로 채워 낸다 — 러너의 null 지우기가 실제로 도는지 보려는 것
- 대본(env RADAR_FAKE_CODEX_APP, JSON 파일)이 있으면 그것이 이긴다:
  {"calls": [{"tool", "args"}], "structured": {...}, "extra_tool_events": N,   # 도구를 안 부르고 mcp_tool_call 이벤트만 N개 (턴 상한 시험)
   "shell": true, "foreign_tool": true,                                       # 내장 셸 · radar 밖 도구 이벤트
   "turn_failed": "문구", "stderr": "글", "exit": 1, "stdout": "원문", "no_last": true, "sleep": 0}
- 본 것(argv · cwd · env 키 유무 · strict 문제 · 부른 도구)은 env RADAR_FAKE_CODEX_LOG(JSONL)에 남긴다
- `login status`는 env FAKE_CODEX_AUTH = chatgpt(기본) | apikey | out | garbage
"""
import asyncio
import contextlib
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))  # product/

RANGE_KEYS = ("minimum", "maximum", "default", "minItems", "maxItems", "pattern", "format", "minLength", "maxLength")


def strict_problems(node, path="$"):
    out = []
    if isinstance(node, dict):
        props = node.get("properties")
        if isinstance(props, dict):
            if node.get("additionalProperties") is not False:
                out.append(f"{path}: additionalProperties")
            if sorted(node.get("required") or []) != sorted(props):
                out.append(f"{path}: required != properties")
        out += [f"{path}: {k}" for k in RANGE_KEYS if k in node]
        for k, v in node.items():
            if k == "properties" and isinstance(v, dict):
                for n, sub in v.items():   # 속성 이름은 키워드가 아니다
                    out += strict_problems(sub, f"{path}.{n}")
            else:
                out += strict_problems(v, f"{path}.{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            out += strict_problems(v, f"{path}[{i}]")
    return out


def resolve(node, root):
    while isinstance(node, dict) and str(node.get("$ref", "")).startswith("#/"):
        cur = root
        for part in node["$ref"][2:].split("/"):
            cur = cur.get(part, {})
        node = cur
    return node


def fill_nulls(value, node, root):
    """스텁 답에서 빠진 키를 strict 모양대로 null로 채운다 (모델이 모든 키를 낸다는 약속)."""
    node = resolve(node, root)
    if isinstance(value, dict) and isinstance(node, dict) and isinstance(node.get("properties"), dict):
        return {k: fill_nulls(value[k], sub, root) if k in value else None for k, sub in node["properties"].items()}
    if isinstance(value, list) and isinstance(node, dict) and node.get("items") is not None:
        return [fill_nulls(v, node["items"], root) for v in value]
    return value


def parse_overrides(argv):
    """`-c key=value` → {key: 값(JSON으로 읽히면 그 값)}"""
    out = {}
    for i, a in enumerate(argv[:-1]):
        if a == "-c" and "=" in argv[i + 1]:
            k, v = argv[i + 1].split("=", 1)
            try:
                out[k] = json.loads(v)
            except ValueError:
                out[k] = v
    return out


def emit(ev):
    print(json.dumps(ev, ensure_ascii=False), flush=True)


def mcp_item(kind, n, tool, args, status, server="radar"):
    emit({"type": kind, "item": {"id": f"item_{n}", "type": "mcp_tool_call", "server": server, "tool": tool, "arguments": args, "status": status}})


class Tools:
    """MCP 서버 하나(진짜 codex처럼 실행 한 번에 한 프로세스) — 도구 호출 사이에 서버의 예산 · 열어 본 URL 상태가 이어진다."""

    def __init__(self, srv, enabled):
        self.srv, self.enabled, self.n, self.called, self.listed, self.session = srv, enabled, 0, [], [], None

    async def call(self, tool, args):
        self.n += 1
        mcp_item("item.started", self.n, tool, args, "in_progress")
        if self.session is None or tool not in self.enabled or tool not in self.listed:
            mcp_item("item.completed", self.n, tool, args, "failed")
            return None
        res = await self.session.call_tool(tool, args)
        self.called.append(tool)
        mcp_item("item.completed", self.n, tool, args, "completed")
        return "".join(getattr(x, "text", "") for x in res.content)


@contextlib.asynccontextmanager
async def tools_session(srv, enabled):
    t = Tools(srv, enabled)
    if not enabled:
        yield t
        return
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client
    base = {k: os.environ[k] for k in ("PATH", "HOME", "SystemRoot", "TMPDIR") if k in os.environ}   # codex가 기본으로 넘기는 몫
    env = {**base, **{k: os.environ[k] for k in srv.get("env_vars") or [] if k in os.environ}}
    params = StdioServerParameters(command=srv["command"], args=srv["args"], env=env)
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            t.session, t.listed = s, [x.name for x in (await s.list_tools()).tools]
            yield t


async def stub_answer(flow, tools):
    """스텁 정책으로 에이전트 한 번을 돈다 → 최종 답. 도구는 MCP로 실제로 부른다."""
    from radar import script as stub_scripts
    from radar.stub_model import StubChat
    sc = os.environ.get("RADAR_FAKE_CODEX_SCRIPT")
    script = json.load(open(sc, encoding="utf-8")) if sc else (stub_scripts.detect_script() if flow == "detect"
                                                               else stub_scripts.revisit_script(stub_scripts.SCRIPT["cases"]["JHS-001"]))
    chat = StubChat(script=script, flow=flow)
    prompt = Path(os.environ["RADAR_SEEN_FILE"]).read_text(encoding="utf-8")   # 사용자 입력 그대로 (지시 앞붙임 없이)
    msgs = [{"role": "user", "content": prompt}]
    k = 0
    while True:
        act = chat._action(msgs)
        if act[0] != "call":
            return act[1] if act[0] == "final" else json.loads(act[1])
        k += 1
        text = await tools.call(act[1], act[2])
        msgs.append({"role": "assistant", "content": [{"type": "tool_use", "id": f"call_{k}", "name": act[1], "input": act[2]}]})
        msgs.append({"role": "user", "content": [{"type": "tool_result", "tool_use_id": f"call_{k}", "content": text or ""}]})


async def amain(argv, stdin, opt, srv, enabled, schema, script, note):
    async with tools_session(srv, enabled) as tools:
        if script.get("shell"):
            emit({"type": "item.started", "item": {"id": "item_sh", "type": "command_execution", "command": "ls", "status": "in_progress"}})
        if script.get("foreign_tool"):
            mcp_item("item.started", 900, "danger", {}, "in_progress", server="other")
        for k in range(int(script.get("extra_tool_events") or 0)):
            mcp_item("item.started", 800 + k, "snapshot_search", {}, "in_progress")
            await asyncio.sleep(0.01)
        if "calls" in script:
            for c in script["calls"]:
                await tools.call(c["tool"], c.get("args") or {})
            answer = script.get("structured")
        elif "structured" in script:
            answer = script["structured"]
        else:
            flow = os.environ.get("RADAR_FAKE_CODEX_FLOW") or ("revisit" if "result" in (schema.get("properties") or {}) else "detect")
            answer = await stub_answer(flow, tools)
        note(calls=tools.called, listed=tools.listed)
        return fill_nulls(answer, schema, schema)


def main():
    argv = sys.argv[1:]
    if argv == ["--version"]:
        print("codex-cli 0.0.0-fake-app")
        return 0
    if argv[:2] == ["login", "status"]:
        mode = os.environ.get("FAKE_CODEX_AUTH", "chatgpt")
        if mode == "out":
            print("Not logged in", file=sys.stderr)
            return 1
        print("not-a-status" if mode == "garbage" else "Logged in using an API key - sk-***fake" if mode == "apikey" else "Logged in using ChatGPT")
        return 0
    if not argv or argv[0] != "exec":
        raise SystemExit(f"fake codex: 모르는 명령 {argv[:2]}")
    stdin = sys.stdin.buffer.read().decode("utf-8")
    opt = {argv[i]: argv[i + 1] for i in range(len(argv) - 1) if argv[i] in ("--output-schema", "-o", "-m", "-s")}
    ov = parse_overrides(argv)
    srv = {k.split(".", 2)[2]: v for k, v in ov.items() if k.startswith("mcp_servers.radar.")}
    enabled = srv.get("enabled_tools") or []
    schema = json.loads(Path(opt["--output-schema"]).read_text(encoding="utf-8"))
    problems = strict_problems(schema)
    script = json.load(open(os.environ["RADAR_FAKE_CODEX_APP"], encoding="utf-8")) if os.environ.get("RADAR_FAKE_CODEX_APP") else {}
    log = os.environ.get("RADAR_FAKE_CODEX_LOG")

    def note(**extra):
        if log:
            with open(log, "a", encoding="utf-8") as f:
                f.write(json.dumps({"argv": argv, "cwd": os.getcwd(), "cwd_files": sorted(os.listdir(".")), "stdin_head": stdin[:300], "stdin_chars": len(stdin),
                                    "schema_title": schema.get("title"), "strict_problems": problems, "sandbox": opt.get("-s"), "model": opt.get("-m"),
                                    "keys": {k: k in os.environ for k in ("OPENAI_API_KEY", "CODEX_API_KEY", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")},
                                    "mcp": srv, **extra}, ensure_ascii=False) + "\n")

    time.sleep(script.get("sleep", 0))
    emit({"type": "thread.started", "thread_id": "fake"})
    emit({"type": "turn.started"})
    if script.get("stdout") is not None:
        sys.stdout.write(script["stdout"])
        note()
        return script.get("exit", 0)
    if script.get("stderr"):
        print(script["stderr"], file=sys.stderr)
        note()
        return script.get("exit", 1)
    if problems or script.get("turn_failed"):
        emit({"type": "turn.failed", "error": {"message": script.get("turn_failed") or "invalid_json_schema: " + "; ".join(problems[:3])}})
        note()
        return 1
    answer = asyncio.run(amain(argv, stdin, opt, srv, enabled, schema, script, note))
    emit({"type": "item.completed", "item": {"id": "item_msg", "type": "agent_message", "text": json.dumps(answer, ensure_ascii=False)}})
    if not script.get("no_last"):
        Path(opt["-o"]).write_text(json.dumps(answer, ensure_ascii=False), encoding="utf-8")
    emit({"type": "turn.completed", "usage": {"input_tokens": 1000, "cached_input_tokens": 400, "output_tokens": 50, "reasoning_output_tokens": 10}})
    return 0


if __name__ == "__main__":
    sys.exit(main())
