"""운영 찾기 세션(HYO-306 2단계 보강) 오프라인 테스트 — 가짜 claude(fake_lookup_cli.py) · 고정 응답 웹(fixture) · 임시 폴더. 실제 모델 · 네트워크 · 실사용 폴더를 건드리지 않는다.

  python roles/ops/test_ops_lookup.py

규율 3: 통과는 증거가 아니다 — 좋은 출력이 통과하는 것(W50 Fable · Nemotron)과 일부러 망가뜨린 것이 전부 걸리는 것을 같이 본다.
묶음: 가드(주소 · redirect · 예산 · 크기 · 저장 · 기록) · MCP 서버(stdio로 한 번) · 정책 validate(네트워크 × D2) · 명령줄 · 진단의 찾기 질문 검사(D2에만 있는 낱말) ·
d2 표시(코드가 붙인다) · check_facts 변이 · 끝까지(진단 → 찾기 → record_fact).
"""
import asyncio
import contextlib
import copy
import datetime as dt
import io
import json
import os
import shutil
import sys
import tempfile
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

import yaml  # noqa: E402

from roles import policy as rp  # noqa: E402
from roles.ops import actions as act, check_facts, check_proposals, diagnose, lookup, run as ops_run, web_fetch_mcp as web  # noqa: E402
from roles.ops.test_ops import WEEK  # noqa: E402
from roles.ops.test_ops_diagnose import DWorld, check_root, put, read, result  # noqa: E402

FAKE = str(Path(__file__).resolve().parent / "fake_lookup_cli.py")
LOOKUP_POLICY = rp.ROLES / "ops-lookup.yaml"
DIAG_POLICY = rp.ROLES / "ops-diagnose.yaml"
TODAY = dt.date.today()

FABLE_URL = "https://support.anthropic.com/en/articles/fable-5-2-plans"
FABLE_QUOTE = "It is not included in the Claude Pro plan."
NEMO_URL = "https://huggingface.co/nvidia/nemotron-3-5-rerank-1b-bf16/raw/main/README.md"   # HF 모델 카드는 raw README(마크다운 원문)로 연다 — 모델 페이지 HTML은 앞쪽이 메뉴 조각이다 (프롬프트 「HF · GitHub은 원문 주소」)
NEMO_QUOTE = "The bfloat16 transformers example requires a CUDA GPU"
RESPONSES = {
    FABLE_URL: {"content_type": "text/html; charset=utf-8", "body": "<html><head><script>var ignored = 'SCRIPT-NOISE';</script></head><body><h1>Claude Fable 5.2 plans</h1>"
                                                                      "<p>Claude Fable 5.2 is available on the Max and Team plans.</p><p>" + FABLE_QUOTE + "</p></body></html>"},
    NEMO_URL: {"content_type": "text/plain; charset=utf-8", "body": "---\nlicense: other\n---\n\n# nemotron-3-5-rerank-1b-bf16\n\n" + NEMO_QUOTE + " (compute capability 8.0 or higher).\n"},
    "https://github.com/a/redir-out": {"status": 302, "location": "https://evil.example.com/x", "body": ""},
    "https://github.com/a/redir-ok": {"status": 302, "location": "https://raw.githubusercontent.com/a/ok.txt", "body": ""},
    "https://raw.githubusercontent.com/a/ok.txt": {"content_type": "text/plain", "body": "plain text body from raw host"},
    "https://github.com/a/loop-a": {"status": 301, "location": "https://github.com/a/loop-b", "body": ""},
    "https://github.com/a/loop-b": {"status": 301, "location": "https://github.com/a/loop-a", "body": ""},
    "https://github.com/a/doc.pdf": {"content_type": "application/pdf", "body": "%PDF-1.4"},
    "https://github.com/a/long": {"content_type": "text/plain", "body": "".join(f"줄 {i:06d}\n" for i in range(12000))},      # 12,000줄 × 10자 = 12만 자
    "https://github.com/a/big": {"content_type": "text/plain", "body": "x" * 5000},
    "https://github.com/a/missing": {"status": 404, "content_type": "text/plain", "body": "nope"},
}
for i in range(7):
    RESPONSES[f"https://github.com/a/hop{i}"] = {"status": 302, "location": f"https://github.com/a/hop{i + 1}", "body": ""}


def fixtures(tmp):
    d = Path(tmp) / "fixtures"
    d.mkdir(exist_ok=True)
    (d / "responses.json").write_text(json.dumps(RESPONSES, ensure_ascii=False), encoding="utf-8")
    return str(d)


def session(tmp, allow=None, fetches=8, pages=6, max_bytes=2_000_000, getter=None):
    root = Path(tmp) / f"web-root-{len(list(Path(tmp).glob('web-root-*')))}"
    root.mkdir()
    allow = allow or check_facts.allow_domains()
    return web.WebSession(root, allow, fetches, pages, max_bytes, getter or web.fixture_get(fixtures(tmp))), root


def log_of(root):
    p = Path(root) / "web-log.jsonl"
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.is_file() else []


# ── 가드 (순수 함수 · 세션) ─────────────────────────────────────────

def test_check_url_guards():
    allow = check_facts.allow_domains()
    assert len(allow) == 14 and "huggingface.co" in allow and "api.github.com" in allow
    assert web.check_url("https://huggingface.co/nvidia/x#frag", allow) == (None, "https://huggingface.co/nvidia/x")        # 조각은 뗀다
    assert web.check_url("https://GitHub.com/a/b", allow)[0] is None and web.check_url("https://github.com:443/a", allow)[0] is None
    bad = {
        "http": "http://github.com/a", "ftp": "ftp://github.com/a", "scheme 없음": "//github.com/a", "userinfo": "https://user:pw@github.com/a", "userinfo만 이름": "https://user@github.com/a",
        "@로 host 속임": "https://github.com@evil.com/a", "다른 포트": "https://github.com:8443/a", "포트 형식": "https://github.com:abc/a", "허용 밖 host": "https://evil.example.com/a",
        "하위 도메인": "https://gist.github.com/a", "접미사 속임": "https://github.com.evil.com/a", "접두 속임": "https://evilgithub.com/a", "빈 주소": "", "공백": "https://github.com/a b",
        "줄바꿈": "https://github.com/a\nhttps://evil.com", "None": None,
    }
    for name, u in bad.items():
        why, clean = web.check_url(u, allow)
        assert why and clean is None, f"거절해야 한다: {name} {u!r}"
    assert web.check_url("https://api.github.com/x", ("github.com",))[0], "하위 도메인 자동 허용 없음"


def test_budget_counts_refusals_and_page_reads_separately():
    b = web.Budget(3, 2)
    assert [b.take() for _ in range(4)] == [None, None, None, "열기 예산 3회를 넘었다"]
    assert [b.take(page=True) for _ in range(3)] == [None, None, "이어 읽기 예산 2회를 넘었다"]
    with tempfile.TemporaryDirectory() as td:
        s, root = session(td, fetches=3)
        for u in ("http://github.com/a", "https://evil.example.com/a"):                      # 거절 둘 — 예산을 쓴다
            assert s.fetch(u).startswith("거절")
        assert s.fetch(FABLE_URL).startswith("[web/3.txt")                                  # 세 번째는 열린다
        out = s.fetch(NEMO_URL)                                                              # 네 번째는 멀쩡한 주소여도 예산 초과
        assert out.startswith("거절") and "열기 예산" in out
        assert [r["refused"] is None for r in log_of(root)] == [False, False, True, False]
        assert not (root / "web" / "4.txt").exists()


def test_session_redirects_hops_types_sizes_and_log():
    with tempfile.TemporaryDirectory() as td:
        s, root = session(td, fetches=12, max_bytes=3000)
        out = s.fetch("https://github.com/a/redir-out")                                      # 밖으로 나가는 redirect
        assert out.startswith("거절") and "redirect" in out
        out = s.fetch("https://github.com/a/redir-ok")                                       # 허용 안으로 가는 redirect는 따라간다
        assert "plain text body from raw host" in out and "raw.githubusercontent.com/a/ok.txt" in out
        assert s.fetch("https://github.com/a/loop-a").startswith("거절: redirect 순환")
        assert "redirect 5번 초과" in s.fetch("https://github.com/a/hop0")                   # hop 6번째에서 끊는다
        assert s.fetch("https://github.com/a/doc.pdf").startswith("거절: 글이 아닌 형식")
        assert s.fetch("https://github.com/a/big").startswith("거절: 받는 양 상한")
        assert s.fetch("https://github.com/a/missing").startswith("실패: HTTP 404")
        assert s.fetch("https://github.com/nope/not-in-fixture").startswith("실패: HTTP 404")
        out = s.fetch(FABLE_URL)
        assert FABLE_QUOTE in out and "SCRIPT-NOISE" not in out and "<p>" not in out                    # HTML은 글자로 — script 제거
        log = log_of(root)
        assert len(log) == 9 and [r["n"] for r in log] == list(range(1, 10))
        for r in log:
            assert {"n", "url", "final_url", "status", "ok", "bytes", "sha256", "at", "refused", "offset"} <= set(r), r
        assert [r["ok"] for r in log] == [False, True, False, False, False, False, False, False, True]
        assert log[0]["refused"] and "허용 밖" in log[0]["refused"] and log[1]["final_url"] == "https://raw.githubusercontent.com/a/ok.txt"
        import hashlib
        for r in log:
            if r["ok"]:
                data = (root / "web" / f"{r['n']}.txt").read_bytes()
                assert hashlib.sha256(data).hexdigest() == r["sha256"] and len(data) == r["bytes"]
            else:
                assert not (root / "web" / f"{r['n']}.txt").exists()
        assert sorted(p.name for p in (root / "web").iterdir()) == ["2.txt", "9.txt"]


def test_session_chunks_and_continuation_from_saved_text():
    with tempfile.TemporaryDirectory() as td:
        calls = []
        inner = web.fixture_get(fixtures(td))

        def counting(url, max_bytes):
            calls.append(url)
            return inner(url, max_bytes)
        s, root = session(td, pages=2, getter=counting)
        first = s.fetch("https://github.com/a/long")
        assert len(first) < 41_000 and "[이어 읽기: 같은 주소로 offset=40000]" in first and "줄 000000" in first and "줄 011999" not in first
        second = s.fetch("https://github.com/a/long", 40000)
        assert "40000~80000" in second and "줄 0044" in second and len(calls) == 1                # 이어 읽기는 저장본에서 — 다시 받지 않는다
        third = s.fetch("https://github.com/a/long", 80000)
        assert "줄 011999" in third and "이어 읽기:" not in third and len(calls) == 1             # 끝까지 읽으면 안내가 없다
        out = s.fetch("https://github.com/a/long", 80000)
        assert out.startswith("거절") and "이어 읽기 예산" in out and len(calls) == 1             # 이어 읽기는 따로, 작게
        assert s.budget.fetches == 1 and s.budget.page_reads == 3
        log = log_of(root)
        assert log[1]["offset"] == 40000 and log[1]["ok"] and log[1].get("source_n") == 1 and log[-1]["refused"]
        assert check_facts.opened(root, "https://github.com/a/long") and len(check_facts.opened(root, "https://github.com/a/long")) == 1    # 이어 읽기는 새 출처가 아니다


def test_mcp_server_over_stdio_lists_one_tool_and_enforces_guard():
    """MCP 서버를 실제로 한 번 띄운다 — 도구는 web_fetch 하나 · 허용 밖은 거절 · 허용 안은 고정 응답으로 저장된다."""
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client
    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / "root"
        root.mkdir()
        pol = rp.load(LOOKUP_POLICY)
        cfg = rp.web_mcp_config(pol, root, {"OPSWEB_FIXTURES": fixtures(td)})["mcpServers"]["opsweb"]

        async def go():
            params = StdioServerParameters(command=cfg["command"], args=cfg["args"], env={**os.environ, **cfg["env"]})
            async with stdio_client(params) as (r, w):
                async with ClientSession(r, w) as s:
                    await s.initialize()
                    names = [t.name for t in (await s.list_tools()).tools]
                    bad = await s.call_tool("web_fetch", {"url": "https://evil.example.com/x"})
                    ok = await s.call_tool("web_fetch", {"url": FABLE_URL})
                    return names, "".join(getattr(x, "text", "") for x in bad.content), "".join(getattr(x, "text", "") for x in ok.content)
        names, bad, ok = asyncio.run(asyncio.wait_for(go(), 60))
        assert names == ["web_fetch"], names
        assert bad.startswith("거절") and FABLE_QUOTE in ok
        log = log_of(root)
        assert [r["ok"] for r in log] == [False, True] and (root / "web" / "2.txt").is_file()


# ── 정책 ────────────────────────────────────────────────────────────

def test_lookup_policy_loads_and_command_has_only_policy_tools():
    p = rp.load(LOOKUP_POLICY)
    assert p["role"] == "ops-lookup" and p["max_action"] == "A1" and p["data"]["grades"] == ["D1"] and p["checks"] == ["check_facts"] and "check_facts" in rp.CHECKS
    assert p["tools"] == ["Read", "Grep", "Glob", "WebSearch", "web_fetch"] and p["data"]["inputs"] == [{"path": "lookups.json", "grade": "D1"}]
    assert p["engine"] == {"kind": "claude-cli", "model": "claude-sonnet-5-5", "effort": "medium"}
    assert p["limits"] == {"max_turns": 25, "timeout_s": 600, "sessions_per_week": 2}
    w = p["web"]
    assert w["max_fetches"] == 8 and w["allow_domains"] == ["huggingface.co", "github.com", "raw.githubusercontent.com", "api.github.com", "pypi.org", "registry.npmjs.org", "www.npmjs.com",
                                                             "docs.anthropic.com", "www.anthropic.com", "support.anthropic.com", "support.claude.com", "docs.claude.com",
                                                             "platform.openai.com", "help.openai.com"]
    cmd = rp.claude_cmd(p, FAKE, "/tmp/x/mcp.json")
    assert cmd[cmd.index("--tools") + 1] == "Read,Grep,Glob,WebSearch"
    assert cmd[cmd.index("--allowedTools") + 1] == "Read,Grep,Glob,WebSearch,mcp__opsweb__web_fetch"
    assert cmd[cmd.index("--mcp-config") + 1] == "/tmp/x/mcp.json" and "--strict-mcp-config" in cmd and "--restricted" in cmd and cmd[cmd.index("--setting-sources") + 1] == ""
    joined = " ".join(cmd[cmd.index("--tools"):])
    assert not any(t in joined for t in ("Bash", "Write", "Edit", "WebFetch", "NotebookEdit", "Task"))
    dcmd = rp.claude_cmd(rp.load(DIAG_POLICY), FAKE)
    assert "--mcp-config" not in dcmd and "WebSearch" not in " ".join(dcmd) and "--strict-mcp-config" in dcmd       # 진단 세션에는 네트워크 도구도 MCP 설정도 없다
    cfg = rp.web_mcp_config(p, "/r")["mcpServers"]["opsweb"]
    assert cfg["env"]["OPSWEB_ALLOW"] == ",".join(w["allow_domains"]) and cfg["env"]["OPSWEB_MAX_FETCHES"] == "8" and cfg["env"]["OPSWEB_ROOT"] == "/r"
    assert "OPSWEB_FIXTURES" not in cfg["env"] and Path(cfg["args"][0]) == rp.WEB_SERVER and rp.WEB_SERVER.is_file()           # 시험용 고정 응답은 부르는 쪽이 줄 때만


def test_policy_validate_network_and_d2_never_share_a_session():
    good = yaml.safe_load(read(LOOKUP_POLICY))
    assert rp.validate(good) == []
    dgood = yaml.safe_load(read(DIAG_POLICY))
    assert rp.validate(dgood) == []

    def reject(base, fn, name, needle=None):
        p = copy.deepcopy(base)
        fn(p)
        errs = rp.validate(p)
        assert errs, f"거부해야 한다: {name}"
        if needle:
            assert any(needle in e for e in errs), (name, errs)
    # 네트워크 + D2 · D3 — 어느 쪽에서 시작해도 거부
    reject(good, lambda p: p["data"].update(grades=["D1", "D2"]), "찾기 정책에 D2", "한 세션")
    reject(good, lambda p: (p["data"].update(grades=["D1", "D2"]), p["data"]["inputs"].append({"path": "evidence-d2/**", "grade": "D2"})), "찾기 정책에 D2 자리", "한 세션")
    reject(good, lambda p: p["data"].update(grades=["D1", "D3"]), "찾기 정책에 D3", "한 세션")
    reject(dgood, lambda p: p["tools"].append("WebSearch"), "진단 정책(D2)에 WebSearch", "한 세션")
    reject(dgood, lambda p: (p["tools"].append("web_fetch"), p.update(web=copy.deepcopy(good["web"]))), "진단 정책(D2)에 web_fetch + web", "한 세션")
    reject(dgood, lambda p: p["tools"].extend(["WebSearch", "web_fetch"]), "진단 정책에 둘 다")
    d3only = copy.deepcopy(dgood)
    d3only["data"]["grades"] = ["D1", "D3"]
    d3only["tools"].append("WebSearch")
    assert rp.validate(d3only)
    # D2만 있고 네트워크 없는 정책은 괜찮다 (= 진단 정책)
    # web 칸 · 도구
    reject(good, lambda p: p.pop("web"), "web 칸 없는 web_fetch", "web: 칸")
    reject(good, lambda p: p["tools"].remove("web_fetch"), "web 칸만 있고 web_fetch 없음", "web_fetch")
    ok_ws_only = copy.deepcopy(good)
    ok_ws_only["tools"].remove("web_fetch")
    ok_ws_only.pop("web")
    assert rp.validate(ok_ws_only) == [], "WebSearch만(web 칸 없이)은 받는다"
    reject(good, lambda p: p["tools"].append("Bash"), "정책 밖 도구", "받지 않는다")
    reject(good, lambda p: p["tools"].append("WebFetch"), "내장 WebFetch는 안 준다", "받지 않는다")
    reject(good, lambda p: p["web"].update(allow_domains=["*.github.com"]), "와일드카드")
    reject(good, lambda p: p["web"].update(allow_domains=["github.com/a"]), "경로")
    reject(good, lambda p: p["web"].update(allow_domains=["github.com:8443"]), "포트")
    reject(good, lambda p: p["web"].update(allow_domains=["https://github.com"]), "scheme")
    reject(good, lambda p: p["web"].update(allow_domains=[".github.com"]), "점 접두")
    reject(good, lambda p: p["web"].update(allow_domains=[]), "빈 목록")
    reject(good, lambda p: p["web"].update(allow_domains=["GitHub.com"]), "대문자")
    reject(good, lambda p: p["web"].update(max_fetches=0), "예산 0")
    reject(good, lambda p: p["web"].update(extra=1), "모르는 web 칸")
    reject(good, lambda p: p["web"].pop("max_bytes"), "빠진 web 칸")
    reject(good, lambda p: p.update(max_action="A3"), "A3")


# ── 진단의 찾기 질문 검사 · d2 표시 ──────────────────────────────────

def lk(i, question, why="증거에 그 사실이 없다", **kw):
    d = {"id": f"L{i}", "question": question, "why": why}
    d.update(kw or {"item_id": "2026-12-09-detect-t0"})
    return d


FABLE_Q = "Claude Fable 5.2는 Claude Pro 구독 요금제로 쓸 수 있나?"
NEMO_Q = "nemotron-3-5-rerank-1b-bf16 모델 카드가 bf16 예제에 CUDA GPU를 요구한다고 적었나?"


def good_lookups():
    return [lk(1, FABLE_Q, item_id="2026-12-09-detect-t0"), lk(2, NEMO_Q, item_id="2026-12-09-detect-t1")]


def d2_world():
    w = DWorld()
    put(w.mm / "requirements.txt", "boto3\nanthropic\nzxcvbn-secret-lib\n")       # boto3 · zxcvbn-secret-lib = D2에만 · anthropic = 이 레포 manifest(D1)에도 있다
    return w


def go_diag(w, lookups, mode="good", **env):
    os.environ["RADAR_FAKE_DIAG_LOOKUPS"] = json.dumps(lookups, ensure_ascii=False)
    for k, v in env.items():
        os.environ[k] = v
    try:
        return w.go2(mode)
    finally:
        os.environ.pop("RADAR_FAKE_DIAG_LOOKUPS", None)
        for k in env:
            os.environ.pop(k, None)


def test_lookup_questions_are_checked_and_d2_only_words_are_blocked():
    w = d2_world()
    rc, out = go_diag(w, good_lookups())
    assert rc == 0, result(out)
    prop = json.loads(read(out / "proposals.json"))
    assert [x["id"] for x in prop["lookups"]] == ["L1", "L2"]
    ev = json.loads(read(out / "evidence.json"))
    assert any(m["grade"] == "D2" for m in ev["files"].values()) and "boto3" in read(out / "evidence-d2/medical-mate-ai/requirements.txt")
    root, r = check_root(out)

    def errs_for(lookups, key="lookups"):
        p = copy.deepcopy(prop)
        p[key] = lookups
        put(r / "proposals.json", json.dumps(p, ensure_ascii=False))
        return check_proposals.check(r)
    assert errs_for(good_lookups()) == [] and errs_for([]) == []
    # D2에만 있는 낱말 — 질문 · 이유 둘 다. 이유 글에는 그 낱말을 쓰지 않는다
    for word in ("boto3", "zxcvbn-secret-lib", "ZXCVBN-Secret-Lib?"):
        e = errs_for([lk(1, f"{word} 라이선스는 무엇인가?")])
        assert len(e) == 1 and "D2에만 있는 낱말" in e[0] and word.split("?")[0].lower() not in e[0].lower(), (word, e)
    e = errs_for([lk(1, "이 라이브러리 라이선스는?", why="manifest의 boto3 때문에")])
    assert any("D2에만 있는 낱말" in x for x in e) and not any("boto3" in x for x in e)
    assert errs_for([lk(1, "anthropic 패키지의 최신 라이선스는?")]) == []          # D1에도 있는 낱말은 괜찮다
    assert errs_for([lk(1, "회사 내부 요금제 문의")]) == []
    # 개수 · 길이 · 가리킴 · 겹침 · 모양
    assert any("최대" in x for x in errs_for([lk(i, f"공개 질문 {i}") for i in range(6)]))
    assert errs_for([lk(i, f"공개 질문 {i}") for i in range(5)]) == []
    assert any("120자" in x for x in errs_for([lk(1, "가" * 121)])) and errs_for([lk(1, "가" * 120)]) == []
    assert any("없는 flag_id" in x for x in errs_for([lk(1, "q", flag_id="nope:nope")]))
    assert any("초안 목록에 없다" in x for x in errs_for([lk(1, "q", item_id="2099-nothing")]))
    flag = next(x["id"] for x in json.loads(read(out / "facts.json"))["flags"])
    assert errs_for([lk(1, "q", flag_id=flag)]) == []
    assert any("칸이" in x for x in errs_for([{"id": "L1", "question": "q", "why": "w"}]))                                              # 둘 다 없다
    assert any("칸이" in x for x in errs_for([{"id": "L1", "question": "q", "why": "w", "flag_id": flag, "item_id": "2026-12-09-detect-t0"}]))   # 둘 다 있다
    assert any("겹친다" in x for x in errs_for([lk(1, "a"), lk(1, "b")]))
    assert any("칸이" in x or "id가" in x for x in errs_for([{"id": "L 1", "question": "q", "why": "w", "item_id": "2026-12-09-detect-t0"}]))
    assert any("키 모양" in x for x in errs_for([lk(1, "토큰 sk-ant-" + "api03-ABCDEFGHIJKLMNOPQRSTUV 는?")]))
    assert any("칸이" in x for x in errs_for([dict(lk(1, "q"), risk="A0")]))
    assert any("lookups" in x for x in errs_for("목록 아님"))
    # 모델이 d2 칸을 쓰면 실패 — 최상위 · 진단 · 분류 · 찾기 질문
    for where in ("top", "diag", "triage", "lookup"):
        p = copy.deepcopy(prop)
        if where == "top":
            p["d2"] = True
        elif where == "diag":
            p["diagnoses"][0]["d2"] = True
        elif where == "triage":
            p["triage"][0]["d2"] = True
        else:
            p["lookups"] = [dict(lk(1, "q"), d2=True)]
        put(r / "proposals.json", json.dumps(p, ensure_ascii=False))
        assert any("d2 칸은 코드가" in x for x in check_proposals.check(r)), where
    # record_fact는 진단이 못 고른다
    p = copy.deepcopy(prop)
    p["diagnoses"][0]["proposed"] = [{"kind": "record_fact", "target": p["diagnoses"][0]["flag_id"], "detail": "x"}]
    put(r / "proposals.json", json.dumps(p, ensure_ascii=False))
    assert any("record_fact" in x and "코드가 만든다" in x for x in check_proposals.check(r))
    # 끝까지: 걸린 진단은 사람에게 안 간다 (모델 실행 경로)
    rc2, out2 = go_diag(w, [lk(1, "boto3 라이선스는?")])
    assert rc2 == 1 and result(out2)["status"] == "check_failed" and not (out2 / "proposals.json").exists()
    assert not any("boto3" in e for e in result(out2)["errors"])
    import shutil
    shutil.rmtree(root)


def test_code_marks_d2_citations_and_markdown_says_so():
    w = d2_world()
    rc, out = go_diag(w, [], RADAR_FAKE_DIAG_D2="2026-12-09-detect-t1")
    assert rc == 0, result(out)
    prop = json.loads(read(out / "proposals.json"))
    marked = [t["item"] for t in prop["triage"] if t.get("d2")]
    assert marked == ["2026-12-09-detect-t1"] and not any(d.get("d2") for d in prop["diagnoses"])         # D2 파일을 인용한 것만
    t1 = next(t for t in prop["triage"] if t["item"] == "2026-12-09-detect-t1")
    assert t1["reasons"][0]["file"].startswith("evidence-d2/")
    assert "D2 인용 — 이슈 · PR에 싣지 않는다" in read(out / "proposals.md")
    rc, out0 = go_diag(w, [])                                                                              # D2를 인용하지 않으면 표시가 없다
    assert rc == 0 and "d2" not in read(out0 / "proposals.json") and "D2 인용" not in read(out0 / "proposals.md")


# ── check_facts: 좋은 것은 통과 · 변이는 전부 걸린다 ──────────────────

CHECKED = "2026-12-11"


def facts_root(tmp, found=None, log=None):
    root = Path(tmp) / f"facts-root-{len(list(Path(tmp).glob('facts-root-*')))}"
    (root / "web").mkdir(parents=True)
    (root / "web" / "1.txt").write_text("Claude Fable 5.2 plans\nClaude Fable 5.2 is available on the Max and Team plans.\n" + FABLE_QUOTE + "\n", encoding="utf-8")
    (root / "web" / "2.txt").write_text("nemotron-3-5-rerank-1b-bf16\n" + NEMO_QUOTE + " (compute capability 8.0 or higher).\n", encoding="utf-8")
    log = log if log is not None else [
        {"n": 1, "url": FABLE_URL, "final_url": FABLE_URL, "status": 200, "ok": True, "bytes": 10, "sha256": "x", "at": f"{CHECKED}T10:00:00+09:00", "refused": None, "offset": 0},
        {"n": 2, "url": NEMO_URL, "final_url": NEMO_URL, "status": 200, "ok": True, "bytes": 10, "sha256": "x", "at": f"{CHECKED}T10:01:00+09:00", "refused": None, "offset": 0}]
    (root / "web-log.jsonl").write_text("\n".join(json.dumps(x) for x in log) + "\n", encoding="utf-8")
    (root / "lookups.json").write_text(json.dumps({"week": WEEK, "lookups": good_lookups()}, ensure_ascii=False), encoding="utf-8")
    found = found or good_found()
    (root / "found.json").write_text(json.dumps(found, ensure_ascii=False), encoding="utf-8")
    return root


def days(n):
    return (dt.date.fromisoformat(CHECKED) + dt.timedelta(days=n)).isoformat()


def good_found():
    return {"facts": [
        {"lookup_id": "L1", "subject": "Claude Fable 5.2", "claim": "Claude Fable 5.2는 Pro 요금제에 포함되지 않는다.", "source_url": FABLE_URL, "quote": FABLE_QUOTE, "valid_until": days(60)},
        {"lookup_id": "L2", "subject": "nemotron-3-5-rerank-1b-bf16", "claim": "bf16 예제는 CUDA GPU를 요구한다.", "source_url": NEMO_URL, "quote": NEMO_QUOTE, "valid_until": days(180)}],
        "unresolved": []}


def test_check_facts_good_passes_and_every_mutation_is_caught():
    with tempfile.TemporaryDirectory() as td:
        root = facts_root(td)
        assert check_facts.check(root) == [], check_facts.check(root)
        assert check_facts.checked_date(root, FABLE_URL) == CHECKED and check_facts.checked_date(root, FABLE_URL + "#x") == CHECKED and check_facts.checked_date(root, "https://github.com/z") is None

        def m_found(fn):
            f = good_found()
            fn(f)
            return {"found": f}

        def m_log(fn):
            lg = [json.loads(json.dumps(x)) for x in [
                {"n": 1, "url": FABLE_URL, "final_url": FABLE_URL, "status": 200, "ok": True, "bytes": 10, "sha256": "x", "at": f"{CHECKED}T10:00:00+09:00", "refused": None, "offset": 0},
                {"n": 2, "url": NEMO_URL, "final_url": NEMO_URL, "status": 200, "ok": True, "bytes": 10, "sha256": "x", "at": f"{CHECKED}T10:01:00+09:00", "refused": None, "offset": 0}]]
            fn(lg)
            return {"log": lg}
        cases = {
            "지어낸 인용": (m_found(lambda f: f["facts"][0].update(quote="이 문장은 원문 어디에도 없는 지어낸 문장이다 zzz qqq")), "인용이"),
            "다른 URL 원문의 인용": (m_found(lambda f: f["facts"][0].update(quote=NEMO_QUOTE)), "인용이"),
            "한 글자 틀린 인용": (m_found(lambda f: f["facts"][0].update(quote=FABLE_QUOTE.replace("Pro", "Max"))), "인용이"),
            "너무 짧은 인용": (m_found(lambda f: f["facts"][1].update(quote="CUDA GPU")), "너무 짧다"),
            "web-log에 없는 URL": (m_found(lambda f: f["facts"][0].update(source_url="https://github.com/never/opened")), "web-log에 성공으로 없다"),
            "web-log에 거절로만 있는 URL": (m_log(lambda lg: lg[0].update(ok=False, refused="HTTP 404")), "web-log에 성공으로 없다"),
            "web-log에 실패(ok 아님)로만": (m_log(lambda lg: lg[0].update(ok=False)), "web-log에 성공으로 없다"),
            "허용 밖 도메인": (m_found(lambda f: f["facts"][0].update(source_url="https://evil.example.com/p")), "허용 목록"),
            "http": (m_found(lambda f: f["facts"][0].update(source_url=FABLE_URL.replace("https", "http"))), "https만"),
            "userinfo": (m_found(lambda f: f["facts"][0].update(source_url=FABLE_URL.replace("https://", "https://u:p@"))), "userinfo"),
            "다른 포트": (m_found(lambda f: f["facts"][0].update(source_url=FABLE_URL.replace(".com/", ".com:8443/"))), "443"),
            "하위 도메인": (m_found(lambda f: f["facts"][0].update(source_url=FABLE_URL.replace("support.", "x.support."))), "허용 목록"),
            "valid_until 확인일과 같은 날": (m_found(lambda f: f["facts"][0].update(valid_until=days(0))), "밖이다"),
            "valid_until 과거": (m_found(lambda f: f["facts"][0].update(valid_until=days(-30))), "밖이다"),
            "valid_until 181일": (m_found(lambda f: f["facts"][0].update(valid_until=days(181))), "밖이다"),
            "valid_until 형식": (m_found(lambda f: f["facts"][0].update(valid_until="내년쯤")), "YYYY-MM-DD"),
            "lookup 누락": (m_found(lambda f: f["facts"].pop(0)), "lookup 누락"),
            "lookup 중복(facts 둘)": (m_found(lambda f: f["facts"].append(dict(f["facts"][0]))), "정확히 한 곳"),
            "lookup 중복(facts · unresolved 양쪽)": (m_found(lambda f: f["unresolved"].append({"lookup_id": "L1", "reason": "또"})), "정확히 한 곳"),
            "없는 lookup_id": (m_found(lambda f: f["facts"][0].update(lookup_id="L99")), "없는 lookup_id"),
            "모델이 쓴 risk": (m_found(lambda f: f["facts"][0].update(risk="A0")), "칸이"),
            "모델이 쓴 checked": (m_found(lambda f: f["facts"][0].update(checked=CHECKED)), "칸이"),
            "빈 subject": (m_found(lambda f: f["facts"][0].update(subject=" ")), "비었다"),
            "긴 claim": (m_found(lambda f: f["facts"][0].update(claim="가" * 241)), "한 문장"),
            "빈 reason": (m_found(lambda f: (f["facts"].pop(0), f["unresolved"].append({"lookup_id": "L1", "reason": ""}))), "reason이 비었다"),
            "칸 깨짐": (m_found(lambda f: f.pop("unresolved")), "형식"),
        }
        for name, (mut, needle) in cases.items():
            r = facts_root(td, mut.get("found"), mut.get("log"))
            errs = check_facts.check(r)
            assert errs and any(needle in e for e in errs), (name, needle, errs)
        # 경계값과 공백 차이는 통과 — 위 실패가 우연이 아니다
        ok = good_found()
        ok["facts"][0]["valid_until"] = days(1)
        ok["facts"][1]["quote"] = "  the bfloat16   transformers example requires a CUDA GPU ".replace("the", "The", 1)
        assert check_facts.check(facts_root(td, ok)) == [], check_facts.check(facts_root(td, ok))
        ok = good_found()
        ok["facts"].pop(1)
        ok["unresolved"].append({"lookup_id": "L2", "reason": "카드에 그 문장이 없었다"})
        assert check_facts.check(facts_root(td, ok)) == []
        # 같은 주소를 두 번 열었을 때 — 어느 쪽 원문에든 인용이 있으면 통과, 확인일은 처음 연 날
        two = [{"n": 1, "url": FABLE_URL, "final_url": FABLE_URL, "status": 200, "ok": True, "bytes": 1, "sha256": "x", "at": f"{CHECKED}T10:00:00+09:00", "refused": None, "offset": 0},
               {"n": 2, "url": NEMO_URL, "final_url": NEMO_URL, "status": 200, "ok": True, "bytes": 1, "sha256": "x", "at": f"{CHECKED}T10:01:00+09:00", "refused": None, "offset": 0}]
        assert check_facts.check(facts_root(td, None, two)) == []


# ── 끝까지 (진단 → 찾기 → record_fact) ───────────────────────────────

def plan_file(tmp, plan):
    p = Path(tmp) / "plan.json"
    p.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
    return str(p)


def good_plan(**over):
    plan = {"L1": {"url": FABLE_URL, "quote": FABLE_QUOTE, "subject": "Claude Fable 5.2", "claim": "Claude Fable 5.2는 Claude Pro 요금제에 포함되지 않는다.", "days": 60,
                   "other_url": NEMO_URL, "other_quote": NEMO_QUOTE},
            "L2": {"url": NEMO_URL, "quote": NEMO_QUOTE, "subject": "nemotron-3-5-rerank-1b-bf16", "claim": "모델 카드는 bf16 예제가 CUDA GPU를 요구한다고 적는다.", "days": 150,
                   "other_url": FABLE_URL, "other_quote": FABLE_QUOTE}}
    plan.update(over)
    return plan


def go_stage2(w, *extra, mode="good", plan=None, lookups=None, out=None, web_fixtures=None):
    out = out or w.tmp / f"s2-{len(list(w.tmp.glob('s2-*')))}"
    envs = {"RADAR_FAKE_DIAG_MODE": "good", "RADAR_FAKE_DIAG_LOG": str(w.log), "RADAR_FAKE_LOOKUP_MODE": mode,
            "RADAR_FAKE_LOOKUP_PLAN": plan or plan_file(w.tmp, good_plan()), "RADAR_FAKE_DIAG_LOOKUPS": json.dumps(good_lookups() if lookups is None else lookups, ensure_ascii=False)}
    os.environ.update(envs)
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            rc = ops_run.main(["--stage", "2"] + w.args(out, *extra), bin=FAKE, web_env={"OPSWEB_FIXTURES": web_fixtures or fixtures(w.tmp)})
    finally:
        for k in envs:
            os.environ.pop(k, None)
    return rc, out


def test_end_to_end_w50_fable_and_nemotron_become_record_fact_proposals():
    w = d2_world()
    rc, out = go_stage2(w)
    assert rc == 0, (result(out), result(out / "lookup") if (out / "lookup").exists() else None)
    lo = out / "lookup"
    props = json.loads(read(lo / "fact-proposals.json"))["proposals"]
    assert len(props) == 2 and [p["kind"] for p in props] == ["record_fact", "record_fact"]
    assert [p["lookup_id"] for p in props] == ["L1", "L2"] and props[0]["source_url"] == FABLE_URL and props[1]["source_url"] == NEMO_URL
    for p in props:
        assert set(p) == {"kind", "lookup_id", "subject", "claim", "source_url", "quote", "checked", "valid_until"}, p
        assert p["checked"] == TODAY.isoformat() and TODAY < dt.date.fromisoformat(p["valid_until"]) <= TODAY + dt.timedelta(days=180)    # 확인일은 코드가 web-log에서
    facts = json.loads(read(lo / "facts.json"))
    assert [f["checked"] for f in facts["facts"]] == [TODAY.isoformat()] * 2 and facts["unresolved"] == []
    md = read(lo / "fact-proposals.md")
    assert "record_fact" in md and "A2" in md and "에이전트(3단계)" in md and FABLE_QUOTE in md and "기록하지 않았다" in md
    assert [x for x in (lo / "web").iterdir()] and (lo / "web-log.jsonl").is_file() and not (lo / "run" / "web").exists()
    assert (lo / "attempts.jsonl").is_file() and (lo / "run" / "found.json").is_file() and (lo / "run" / "inputs.json").is_file()
    inputs = json.loads(read(lo / "run" / "inputs.json"))
    assert [i["path"] for i in inputs["inputs"]] == ["lookups.json"] and inputs["inputs"][0]["grade"] == "D1" and inputs["policy"]["role"] == "ops-lookup"
    assert result(lo)["meta"]["web_calls"] == 2 and result(lo)["status"] == "passed"
    # 두 세션의 실행 루트 — 진단: D2는 evidence-d2/ 아래만 · 찾기: lookups.json 말고 증거 없음
    calls = w.calls()
    assert len(calls) == 2 and not calls[0].get("lookup") and calls[1]["lookup"]
    diag_files, look_files = calls[0]["files"], calls[1]["files"]
    ev = json.loads(read(out / "evidence.json"))
    d2 = {f for f, m in ev["files"].items() if m["grade"] == "D2"}
    assert d2 and d2 <= set(diag_files) and all(f.startswith("evidence-d2/") for f in d2)
    assert not any(f.startswith("evidence-d2/") and f not in d2 for f in diag_files)
    assert look_files == ["lookups.json"], look_files
    assert not any(t in " ".join(calls[0]["argv"]) for t in ("WebSearch", "web_fetch", "--mcp-config", "Bash", "Write", "Edit"))     # 진단 명령줄에는 네트워크 도구 없음
    la = calls[1]["argv"]
    assert la[la.index("--tools") + 1] == "Read,Grep,Glob,WebSearch" and "mcp__opsweb__web_fetch" in la[la.index("--allowedTools") + 1] and "--mcp-config" in la
    assert not any(t in " ".join(la) for t in ("Bash", "Write", "Edit", "WebFetch")) and not calls[0]["api_key"] and not calls[1]["api_key"]
    assert calls[1]["mcp_env"]["OPSWEB_ALLOW"] == ",".join(rp.load(LOOKUP_POLICY)["web"]["allow_domains"]) and calls[1]["mcp_env"]["OPSWEB_MAX_FETCHES"] == "8"
    # 찾기 세션이 받은 질문에는 D2 흔적이 없다
    lk_text = read(lo / "lookups.json")
    assert "boto3" not in lk_text and "zxcvbn" not in lk_text and "mm-radar" not in lk_text
    # 찾기 폴더에 진단의 증거 · D2가 새지 않는다
    assert not any(p.name in ("evidence.json", "evidence", "evidence-d2", "facts.json") and p.is_dir() for p in lo.iterdir())
    assert sorted(p.name for p in lo.iterdir()) == ["attempts.jsonl", "fact-proposals.json", "fact-proposals.md", "facts.json", "lookups.json", "result.json", "run", "web", "web-log.jsonl"]


def test_unresolved_is_kept_and_empty_lookups_skip_the_session():
    w = d2_world()
    plan = good_plan(L2={"unresolved": "모델 카드 본문에서 요구 하드웨어 문장을 못 찾았다"})
    rc, out = go_stage2(w, plan=plan_file(w.tmp, plan))
    assert rc == 0
    lo = out / "lookup"
    props = json.loads(read(lo / "fact-proposals.json"))["proposals"]
    assert [p["lookup_id"] for p in props] == ["L1"] and json.loads(read(lo / "facts.json"))["unresolved"][0]["lookup_id"] == "L2"
    assert "못 찾은 것" in read(lo / "fact-proposals.md") and "요구 하드웨어" in read(lo / "fact-proposals.md")
    w2 = d2_world()
    rc, out2 = go_stage2(w2, lookups=[])                                                                 # 질문이 없으면 찾기 세션을 열지 않는다
    assert rc == 0 and len(w2.calls()) == 1 and not (out2 / "lookup").exists()
    w3 = d2_world()
    rc, out3 = go_stage2(w3, "--no-lookup")                                                              # --no-lookup = 진단만
    assert rc == 0 and len(w3.calls()) == 1 and (out3 / "proposals.json").is_file() and not (out3 / "lookup").exists()
    w4 = d2_world()
    out4 = w4.tmp / "dry"
    rc, _ = go_stage2(w4, "--dry-run", out=out4)                                                         # --dry-run = 진단의 dry-run만 (모델 · 웹 없음)
    assert rc == 0 and not out4.exists() and w4.calls() == []


def test_every_lookup_mutation_is_discarded_and_not_proposed():
    w = d2_world()
    rc, out = go_stage2(w)
    assert rc == 0
    caught = {   # 구조 · 안전 오류 — 사실 하나에 갇히지 않는다(질문 누락 · 겹침 · 없는 질문 · 칸 모양). 사실 하나의 흠(인용 · 주소 · 날짜)은 아래 test_item_errors_...에서 그 사실만 내려간다
        "drop_lookup": "lookup 누락", "dup_lookup": "정확히 한 곳", "bad_lookup_id": "없는 lookup_id", "risk": "칸이",
    }
    os.environ["RADAR_FAKE_LOOKUP_PLAN"] = plan_file(w.tmp, good_plan())
    n = 0
    try:
        for mode, needle in caught.items():
            os.environ["RADAR_FAKE_LOOKUP_MODE"] = mode
            lo = w.tmp / f"mut-{mode}"
            with contextlib.redirect_stdout(io.StringIO()):
                rc = lookup.main(["--week", WEEK, "--diag", str(out), "--out", str(lo)], bin=FAKE, web_env={"OPSWEB_FIXTURES": fixtures(w.tmp)})
            assert rc == 1 and result(lo)["status"] == "check_failed", (mode, rc, result(lo))
            assert any(needle in e for e in result(lo)["errors"]), (mode, needle, result(lo)["errors"])
            assert not any((lo / f).exists() for f in ("facts.json", "fact-proposals.json", "fact-proposals.md")), mode       # 걸린 것은 제안이 되지 않는다
            n += 1
        for mode, needle in (("turns", "턴"), ("error", "실행 오류"), ("notjson", "JSON")):
            os.environ["RADAR_FAKE_LOOKUP_MODE"] = mode
            lo = w.tmp / f"mut-{mode}"
            with contextlib.redirect_stdout(io.StringIO()):
                rc = lookup.main(["--week", WEEK, "--diag", str(out), "--out", str(lo)], bin=FAKE, web_env={"OPSWEB_FIXTURES": fixtures(w.tmp)})
            assert rc == 1 and result(lo)["status"] == "run_failed" and any(needle in e for e in result(lo)["errors"]), (mode, result(lo))
            assert not (lo / "fact-proposals.json").exists()
    finally:
        for k in ("RADAR_FAKE_LOOKUP_MODE", "RADAR_FAKE_LOOKUP_PLAN"):
            os.environ.pop(k, None)
    assert n == len(caught) == 4


def test_item_errors_drop_only_that_fact_and_keep_the_rest():
    """#518: 사실 하나의 오류(인용이 저장 원문에 없다 · 다른 주소의 인용 · 열지 않은 주소 · 허용 밖 · http · userinfo · 유효 기간 · 짧은 인용)는 그 사실만 내려가고
    흠 없는 사실은 그대로 제안이 된다. 내린 사실은 unresolved로 옮겨 질문마다 한 곳 원칙을 지킨다."""
    w = d2_world()
    rc, out = go_stage2(w)
    assert rc == 0
    good = json.loads(read(out / "lookup" / "facts.json"))
    assert [f["lookup_id"] for f in good["facts"]] == ["L1", "L2"]
    modes = {"fake_quote": "저장 원문에 없다", "other_url_quote": "저장 원문에 없다", "not_logged": "web-log에 성공으로 없다", "bad_domain": "허용 목록", "http": "https만", "userinfo": "userinfo",
             "past_date": "밖이다", "far_date": "밖이다", "bad_date": "YYYY-MM-DD", "short_quote": "너무 짧다"}
    os.environ["RADAR_FAKE_LOOKUP_PLAN"] = plan_file(w.tmp, good_plan())
    os.environ["RADAR_FAKE_LOOKUP_ONLY"] = "L1"            # L1에만 흠을 넣는다 — L2는 흠 없는 사실이다
    try:
        for mode, needle in modes.items():
            os.environ["RADAR_FAKE_LOOKUP_MODE"] = mode
            lo = w.tmp / f"item-{mode}"
            with contextlib.redirect_stdout(io.StringIO()):
                rc = lookup.main(["--week", WEEK, "--diag", str(out), "--out", str(lo)], bin=FAKE, web_env={"OPSWEB_FIXTURES": fixtures(w.tmp)})
            res = result(lo)
            assert rc == 0 and res["status"] == "passed" and res["errors"] == [], (mode, rc, res["errors"])
            ie = res["item_errors"]
            assert ie["n"] == 1 and ie["downgraded"] == [] and [d["index"] for d in ie["dropped"]] == ["facts[0]"] and any(needle in d["error"] for d in ie["dropped"]), (mode, ie)
            facts = json.loads(read(lo / "facts.json"))
            assert [f["lookup_id"] for f in facts["facts"]] == ["L2"] and facts["facts"][0] == good["facts"][1], mode             # 흠 없는 사실은 그대로
            assert sorted(u["lookup_id"] for u in facts["unresolved"]) == sorted(["L1"] + [u["lookup_id"] for u in good["unresolved"]]), mode
            props = json.loads(read(lo / "fact-proposals.json"))["proposals"]
            assert [p["lookup_id"] for p in props] == ["L2"], mode                                                                # 흠 있는 사실은 제안이 되지 않는다
            assert "L1" not in read(lo / "fact-proposals.md").split("## 사실")[1].split("## 못 찾은 것")[0], mode
            assert (lo / "run" / "found.json.raw").is_file() and len(json.loads(read(lo / "run" / "found.json.raw"))["facts"]) == 2, mode
        # 모든 사실이 흠이면 사실 0건 · record_fact 제안도 0건 — 그래도 통과(질문은 전부 못 찾음으로 남는다)
        os.environ.pop("RADAR_FAKE_LOOKUP_ONLY")
        os.environ["RADAR_FAKE_LOOKUP_MODE"] = "fake_quote"
        lo = w.tmp / "item-all"
        with contextlib.redirect_stdout(io.StringIO()):
            rc = lookup.main(["--week", WEEK, "--diag", str(out), "--out", str(lo)], bin=FAKE, web_env={"OPSWEB_FIXTURES": fixtures(w.tmp)})
        assert rc == 0 and result(lo)["item_errors"]["n"] == 2
        assert json.loads(read(lo / "facts.json"))["facts"] == [] and json.loads(read(lo / "fact-proposals.json"))["proposals"] == []
        # 항목 오류와 구조 오류가 같이 있으면 전체 실패 (질문 하나가 빠졌다)
        os.environ["RADAR_FAKE_LOOKUP_MODE"] = "drop_lookup"
        lo = w.tmp / "item-mixed"
        with contextlib.redirect_stdout(io.StringIO()):
            rc = lookup.main(["--week", WEEK, "--diag", str(out), "--out", str(lo)], bin=FAKE, web_env={"OPSWEB_FIXTURES": fixtures(w.tmp)})
        assert rc == 1 and result(lo)["status"] == "check_failed" and not (lo / "facts.json").exists()
    finally:
        for k in ("RADAR_FAKE_LOOKUP_MODE", "RADAR_FAKE_LOOKUP_PLAN", "RADAR_FAKE_LOOKUP_ONLY"):
            os.environ.pop(k, None)


def test_real_w47_lookup_original_output_now_keeps_langfuse_and_drops_only_fable():
    """#518 회귀(규율 3): 12/11 연습의 W47 찾기 원출력(전체 실패 — facts[0] Fable 인용을 모델이 바꿔 써 저장 원문에 없다) → 이제 그 사실만 빠지고 나머지는 검사대로.
    ~/.decision-radar/ops/replay/2026-W47-t1/lookup/ 이 없으면 건너뜀."""
    src = Path.home() / ".decision-radar" / "ops" / "replay" / "2026-W47-t1" / "lookup"
    if not (src / "run" / "found.json").is_file() or not (src / "web-log.jsonl").is_file() or not (src / "web").is_dir():
        print("     (실제 W47 찾기 원출력이 없어 건너뜀)")
        return
    td = Path(tempfile.mkdtemp(prefix="ops-w47-"))
    shutil.copy2(src / "lookups.json", td / "lookups.json")
    shutil.copy2(src / "web-log.jsonl", td / "web-log.jsonl")
    shutil.copytree(src / "web", td / "web")
    shutil.copy2(src / "run" / "found.json", td / "found.json")
    orig = json.loads(read(td / "found.json"))
    assert check_facts.check(td), "원출력은 엄격 검사로는 여전히 실패(이전 동작 확인)"
    fatal, items = check_facts.check_items(td)
    assert fatal == [] and list(items) == [("fact", 0)] and "저장 원문에 없다" in items[("fact", 0)][0], (fatal, items)
    out, info = check_facts.apply_items(orig, items)
    assert [f["lookup_id"] for f in out["facts"]] == ["L2"] and out["facts"][0] == orig["facts"][1] and "Fable" in orig["facts"][0]["subject"]
    assert sorted(u["lookup_id"] for u in out["unresolved"]) == ["L1", "L3", "L4"] and [d["index"] for d in info["dropped"]] == ["facts[0]"]
    put(td / "found.json", json.dumps(out, ensure_ascii=False))
    assert check_facts.check(td) == [], check_facts.check(td)            # 남은 사실(Langfuse)은 검사대로 통과한다
    shutil.rmtree(td)


def test_lookup_attempts_are_counted_apart_from_diagnose_and_capped():
    w = d2_world()
    rc, out = go_stage2(w)
    assert rc == 0 and len(diagnose.attempts(out)) == 1 and len(lookup.attempts(out / "lookup")) == 1
    os.environ.update(RADAR_FAKE_LOOKUP_MODE="drop_lookup", RADAR_FAKE_LOOKUP_PLAN=plan_file(w.tmp, good_plan()), RADAR_FAKE_DIAG_LOG=str(w.log))
    try:
        args = ["--week", WEEK, "--diag", str(out), "--out", str(out / "lookup")]
        with contextlib.redirect_stdout(io.StringIO()):
            assert lookup.main(args, bin=FAKE, web_env={"OPSWEB_FIXTURES": fixtures(w.tmp)}) == 1                       # 두 번째 시도(걸림) — 지난 통과본이 지워진다
        assert not (out / "lookup" / "fact-proposals.json").exists() and not (out / "lookup" / "facts.json").exists()
        n = len(w.calls())
        with contextlib.redirect_stdout(io.StringIO()):
            assert lookup.main(args, bin=FAKE, web_env={"OPSWEB_FIXTURES": fixtures(w.tmp)}) == 2                       # 세 번째는 정책 상한 2 — 모델을 부르지 않는다
        assert len(w.calls()) == n and len(lookup.attempts(out / "lookup")) == 2 and len(diagnose.attempts(out)) == 1
    finally:
        for k in ("RADAR_FAKE_LOOKUP_MODE", "RADAR_FAKE_LOOKUP_PLAN", "RADAR_FAKE_DIAG_LOG"):
            os.environ.pop(k, None)


def test_guard_blocks_exfil_path_through_fetch_urls_in_a_session():
    """찾기 세션이 허용 밖 주소(질문 속 주소 · redirect)를 열려 해도 코드가 거절하고, 거절도 기록 · 예산에 든다."""
    w = d2_world()
    plan = good_plan()
    plan["L1"]["extra_fetches"] = ["https://github.com/a/redir-out", "http://github.com/a/x", "https://evil.example.com/?q=secret", "https://user:pw@github.com/a/x"]
    rc, out = go_stage2(w, plan=plan_file(w.tmp, plan))
    assert rc == 0
    log = [json.loads(x) for x in read(out / "lookup" / "web-log.jsonl").splitlines()]
    assert [r["ok"] for r in log] == [False, False, False, False, True, True] and all(r["refused"] for r in log[:4])
    assert sorted(p.name for p in (out / "lookup" / "web").iterdir()) == ["5.txt", "6.txt"]                   # 거절된 것은 저장되지 않는다
    assert "evil.example.com" not in "".join(p.read_text(encoding="utf-8") for p in (out / "lookup" / "web").iterdir())


def main():
    tests = [(n, f) for n, f in globals().items() if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print("ok  ", name)
        except Exception:
            failed += 1
            print("FAIL", name)
            traceback.print_exc()
    print(f"{len(tests) - failed}/{len(tests)}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
