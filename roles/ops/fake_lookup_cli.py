"""가짜 `claude` — 찾기 세션(roles/ops-lookup.yaml) 배관을 구독 · 네트워크 없이 검증한다 (HYO-306 2단계 보강). `bin=`으로 꽂는다.

실행 루트에 `lookups.json`이 있으면 찾기 세션처럼, 없으면 진단 세션처럼(fake_diag_cli) 동작한다 — `run --stage 2`가 한 `bin`으로 두 세션을 부르기 때문이다.
찾기 동작: 명령줄의 `--mcp-config` 파일에서 서버 env를 읽어 **진짜 가드 코드**(`web_fetch_mcp.WebSession`)에 고정 응답(OPSWEB_FIXTURES)을 물려 돌린다 — 모델 대신 계획표
(env RADAR_FAKE_LOOKUP_PLAN = JSON 파일: {lookup_id: {url, quote, claim, subject, days | unresolved, extra_fetches}})대로 `fetch`를 부르고 found.json을 만든다.
본 것을 env RADAR_FAKE_DIAG_LOG(JSON 줄)에 남긴다: argv · 실행 루트 파일 목록 · API 키 여부 · MCP 설정 · 호출 결과 앞부분.
env RADAR_FAKE_LOOKUP_MODE:
  good(기본)   계획표대로 사실 · 못 찾음 — 검사를 통과해야 한다
  fake_quote 지어낸 인용 · other_url_quote  다른 주소 원문의 인용 · not_logged  열지 않은 주소를 출처로 · bad_domain  허용 밖 도메인 · http  http 주소 · userinfo  userinfo 주소
  past_date  valid_until 오늘 · far_date  181일 뒤 · bad_date  형식 틀림 · drop_lookup  질문 하나 빠짐 · dup_lookup  질문이 facts · unresolved 양쪽 · bad_lookup_id  없는 질문
  short_quote  너무 짧은 인용 · risk  모델이 위험도 칸을 씀(형식)
  (항목 단위 검사, #518: fake_quote · other_url_quote · not_logged · bad_domain · http · userinfo · past_date · far_date · bad_date · short_quote는 **그 사실 하나**의 흠이라 그 사실만 내려간다.
   drop_lookup · dup_lookup · bad_lookup_id · risk는 구조 오류라 전체 실패)
  env RADAR_FAKE_LOOKUP_ONLY=<lookup id>  이면 mode의 흠을 그 질문의 사실에만 넣는다(나머지는 good) — 흠 없는 사실이 살아남는지 시험용
  turns 턴 99 · error is_error · notjson JSON 아닌 출력
"""
import datetime as dt
import json
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from roles.ops import fake_diag_cli, web_fetch_mcp as web  # noqa: E402


def mcp_env(argv):
    cfg = json.loads(Path(argv[argv.index("--mcp-config") + 1]).read_text(encoding="utf-8"))
    return cfg["mcpServers"]["opsweb"]["env"]


def build(root, argv, mode):
    env = mcp_env(argv)
    s = web.WebSession.from_env(env)
    lookups = json.loads((root / "lookups.json").read_text(encoding="utf-8"))["lookups"]
    plan = json.loads(Path(os.environ["RADAR_FAKE_LOOKUP_PLAN"]).read_text(encoding="utf-8"))
    today = dt.date.today()
    facts, unresolved, seen = [], [], []
    only, real = os.environ.get("RADAR_FAKE_LOOKUP_ONLY"), mode
    for lk in lookups:
        p = plan[lk["id"]]
        mode = real if only in (None, lk["id"]) else "good"   # 흠은 이 질문에만(ONLY) — 아래 분기는 이 지역 mode를 본다
        for u in p.get("extra_fetches") or []:
            seen.append(s.fetch(u)[:80])
        if "unresolved" in p:
            unresolved.append({"lookup_id": lk["id"], "reason": p["unresolved"]})
            continue
        if mode != "not_logged":
            seen.append(s.fetch(p["url"])[:80])
        if mode == "other_url_quote" and p.get("other_url"):
            seen.append(s.fetch(p["other_url"])[:80])
        url, quote = p["url"], p["quote"]
        if mode == "fake_quote":
            quote = "이 문장은 원문 어디에도 없는 지어낸 문장이다 zzz qqq"
        elif mode == "other_url_quote":
            quote = p["other_quote"]
        elif mode == "short_quote":
            quote = "CUDA"
        elif mode == "bad_domain":
            url = "https://evil.example.com/page"
        elif mode == "http":
            url = url.replace("https://", "http://", 1)
        elif mode == "userinfo":
            url = url.replace("https://", "https://user:pw@", 1)
        days = {"past_date": 0, "far_date": 181}.get(mode, p.get("days", 90))
        valid = (today + dt.timedelta(days=days)).isoformat() if mode != "bad_date" else "내년쯤"
        f = {"lookup_id": lk["id"], "subject": p["subject"], "claim": p["claim"], "source_url": url, "quote": quote, "valid_until": valid}
        if mode == "risk":
            f["risk"] = "A0"
        facts.append(f)
    mode = real
    if mode == "drop_lookup":
        (facts or unresolved).pop(0)
    elif mode == "dup_lookup" and facts:
        unresolved.append({"lookup_id": facts[0]["lookup_id"], "reason": "중복"})
    elif mode == "bad_lookup_id" and facts:
        facts[0]["lookup_id"] = "L99"
    return {"facts": facts, "unresolved": unresolved}, env, seen


def main():
    argv = sys.argv[1:]
    root = Path.cwd()
    if argv == ["--version"] or not (root / "lookups.json").is_file():
        return fake_diag_cli.main()
    mode = os.environ.get("RADAR_FAKE_LOOKUP_MODE", "good")
    log = os.environ.get("RADAR_FAKE_DIAG_LOG")
    if mode == "notjson":
        print("not json")
        return 0
    files = sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())     # 서버가 web/를 쓰기 전 — 모델이 시작할 때 보는 실행 루트
    out, env, seen = build(root, argv, mode)
    if log:
        with open(log, "a", encoding="utf-8") as f:
            f.write(json.dumps({"argv": argv, "files": files, "api_key": "ANTHROPIC_API_KEY" in os.environ, "stdin": sys.stdin.read()[:200], "lookup": True,
                                "mcp_env": {k: v for k, v in env.items() if k != "OPSWEB_ROOT"}, "fetched": seen}, ensure_ascii=False) + "\n")
    res = {"type": "result", "subtype": "success", "is_error": mode == "error", "num_turns": 99 if mode == "turns" else 9, "total_cost_usd": 0.2,
           "modelUsage": {"claude-sonnet-5-5": {}}, "permission_denials": [], "structured_output": None if mode == "error" else out}
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
