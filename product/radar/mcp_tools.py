"""읽기 도구 MCP 서버 (stdio) — 구독 CLI 엔진(`claude -p`)에게 제품의 읽기 도구를 준다 (HYO-99 §1-3).

  python product/radar/mcp_tools.py --allow snapshot_fetch,snapshot_search [--guard]

- 도구 본체는 API 엔진의 도구(tools.py — loop.py가 부른다)와 같다 — common/ops를 그대로 부르고, 설명도 같은 글자(ops.DOCS · tools.GUARDED_DOCS)
- **쓰기 도구는 없다** (propose_adr 안 줌). ADR 쓰기는 흐름의 코드(detect의 write 단계 · hitl.write_adr)만 → R8·R9가 구조로 지켜진다
- `--guard`(revisit 판정): 본 글(첫 프롬프트 RADAR_SEEN_FILE + 도구 결과)에 나온 URL만 열고, 열기·검색 합쳐 LOOKUP_BUDGET회 (HYO-137) —
  API 엔진 판과 같은 함수(tools.check_lookup). 거절도 열기·검색 수에 든다(API 엔진 판에서 거절이 도구 결과로 세어지는 것과 같게)
  · read_repo_file은 따로 READ_BUDGET회 (tools.check_read, 거절 포함 — HYO-262)
  이미 연 URL의 이어 읽기(offset · find)는 따로 PAGE_BUDGET회 (HYO-263, tools.check_page) — corpus_grep은 열기·검색에 든다
- 열기 · 검색 · grep의 결과는 pages.py가 CLI 한도(글 결과 50,000자 · 25,000토큰) 안으로 나눠 준다 — 이 서버의 결과는 {"result": "<JSON 글>"}로 싸여 모델에게 간다
- 호출 기록: 도구 한 번마다 RADAR_TOOL_LOG(JSONL)에 {"tool", "input", "events"} 한 줄 — events는 ops가 ctx.record로 남긴 것(스킬 transcript 모양).
  부모(engines.ClaudeCliRunner)가 실행 뒤 읽어 자기 ctx.events에 합치고 도구 수를 센다
- 환경: 부모가 넘긴 RADAR_* (ADR 폴더 · 스냅숏 · dry-run …)로 Ctx.from_env. radar.py 경로는 RADAR_PY (없으면 스킬 radar.py)
"""

import argparse
import json
import os
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # product/

from mcp.server.mcpserver import MCPServer  # noqa: E402

import radar  # noqa: E402,F401  — spike/common을 import 경로에 올린다 (radar/_spike)
from common import ops  # noqa: E402
from common.core import SKILL_RADAR, Ctx  # noqa: E402
from radar import pages, repofile  # noqa: E402
from radar.tools import (DOCS, GUARDED_DOCS, LOOKUPS, _SCHEME, check_lookup, check_page, check_read, continues,  # noqa: E402
                         mark_continuation, opened_key)

READ_TOOLS = ("snapshot_fetch", "snapshot_search", "corpus_grep", "repo_grep", "read_repo_file")


class Session:
    """서버 프로세스 하나 = 에이전트 실행 한 번. 본 글·열기 수·기록을 여기 둔다."""

    def __init__(self, env, guard):
        self.ctx = Ctx.from_env(env, radar_py=env.get("RADAR_PY") or SKILL_RADAR)
        self.guard = guard
        seen = env.get("RADAR_SEEN_FILE")
        self.seen = _SCHEME.sub("", Path(seen).read_text(encoding="utf-8")) if seen and Path(seen).exists() else ""
        self.lookups = 0
        self.reads = 0
        self._count = threading.Lock()  # MCP 서버는 동기 도구를 스레드에서 돌린다 — 동시에 불려도 예산을 넘지 않게
        self.pages = 0       # 이어 읽기(이미 연 URL의 offset · find) — 열기·검색과 따로 센다 (HYO-263)
        self.opened = set()  # 열린 URL(정규화)
        self.log = env.get("RADAR_TOOL_LOG")

    def call(self, name, inp, fn):
        before = len(self.ctx.events)
        refused, cont = None, False
        with self._count:
            if self.guard and name in LOOKUPS:
                cont = name == "snapshot_fetch" and continues(self.opened, inp.get("url"), inp.get("offset"), inp.get("find"))
                if cont:
                    refused = check_page(self.pages)
                    self.pages += 1
                else:
                    refused = check_lookup(self.seen, self.lookups, inp.get("url") if name == "snapshot_fetch" else None)
                    self.lookups += 1
            elif self.guard and name == "read_repo_file":
                refused = check_read(self.reads)
                self.reads += 1
        out = json.dumps(refused, ensure_ascii=False) if refused else fn()
        if cont and not refused:
            out = mark_continuation(out)
        if name == "snapshot_fetch" and opened_key(out):
            self.opened.add(opened_key(out))
        self.seen += "\n" + _SCHEME.sub("", out)
        if self.log:
            with open(self.log, "a", encoding="utf-8") as f:
                f.write(json.dumps({"tool": name, "input": inp, "refused": bool(refused), "events": self.ctx.events[before:]},
                                   ensure_ascii=False) + "\n")
        return out


def build(allow, guard, env=None):
    s = Session(dict(os.environ) if env is None else env, guard)
    app = MCPServer("radar")
    docs = {**DOCS, **(GUARDED_DOCS if guard else {})}

    if "snapshot_fetch" in allow:
        @app.tool(name="snapshot_fetch", description=docs["snapshot_fetch"])
        def snapshot_fetch(url: str, offset: int = 0, find: str = "") -> str:
            inp = {"url": url, **({"offset": offset} if offset else {}), **({"find": find} if find else {})}   # 호출 기록은 쓴 칸만
            return s.call("snapshot_fetch", inp, lambda: pages.fetch(s.ctx, url, offset, find))

    if "snapshot_search" in allow:
        @app.tool(name="snapshot_search", description=docs["snapshot_search"])
        def snapshot_search(query: str) -> str:
            return s.call("snapshot_search", {"query": query}, lambda: pages.search(s.ctx, query))

    if "corpus_grep" in allow:
        @app.tool(name="corpus_grep", description=docs["corpus_grep"])
        def corpus_grep(pattern: str) -> str:
            return s.call("corpus_grep", {"pattern": pattern}, lambda: pages.grep(s.ctx, pattern))

    if "repo_grep" in allow:
        @app.tool(name="repo_grep", description=docs["repo_grep"])
        def repo_grep(pattern: str) -> str:
            return s.call("repo_grep", {"pattern": pattern}, lambda: ops.repo_grep(s.ctx, pattern))

    if "read_repo_file" in allow:
        @app.tool(name="read_repo_file", description=docs["read_repo_file"])
        def read_repo_file(repo: str, path: str, find: str = "", lines: str = "") -> str:
            inp = {"repo": repo, "path": path, **({"find": find} if find else {}), **({"lines": lines} if lines else {})}   # 호출 기록은 쓴 칸만
            # 가드(revisit 판정)면 큰 파일을 목차 · 찾기 · 줄 범위로 (API 엔진의 tools.guarded_read와 같은 본체) — 가드 없는 판은 예전 그대로
            fn = (lambda: repofile.read(s.ctx, repo, path, find, lines)) if guard else (lambda: ops.read_repo_file(s.ctx, repo, path))
            return s.call("read_repo_file", inp, fn)

    return app, s


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--allow", required=True, help="쉼표로 — " + ",".join(READ_TOOLS))
    ap.add_argument("--guard", action="store_true", help="revisit 판정용 가드(본 URL만 · 열기·검색 예산 · 파일 읽기 예산)")
    a = ap.parse_args(argv)
    allow = [x for x in a.allow.split(",") if x]
    bad = [x for x in allow if x not in READ_TOOLS]
    if bad:
        raise SystemExit(f"읽기 도구만 줄 수 있다: {bad}")
    app, _ = build(allow, a.guard)
    app.run("stdio")


if __name__ == "__main__":
    main()
