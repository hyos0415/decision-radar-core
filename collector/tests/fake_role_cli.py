"""가짜 `claude` — 역할 실행기(roles/policy.py) 배관을 구독 없이 검증한다 (HYO-305). `bin=`으로 꽂는다.

본 것을 env RADAR_FAKE_ROLE_LOG(JSON 줄)에 남긴다: argv · 실행 루트 파일 목록 · API 키가 env에 있었나.
env RADAR_FAKE_ROLE_MODE:
  good(기본)   실행 루트의 sources/ 첫 파일 · fact-profile.md 첫 칸에서 메모를 만든다 — 검사를 통과해야 한다
  fabricate    원문에 없는 인용 · conclusion  결론 어휘 · turns  턴 99 · error  is_error · notjson  JSON 아닌 출력
"""
import json
import os
import re
import sys
from pathlib import Path


def memo(mode):
    root = Path.cwd()
    src = sorted((root / "sources").glob("*.txt"))[0]
    body = [x.strip() for x in src.read_text(encoding="utf-8").splitlines()[1:] if len(x.strip()) > 8]
    quote = body[0][:40]
    field = re.search(r"^- ([^:\n]+):", (root / "fact-profile.md").read_text(encoding="utf-8"), re.M).group(1).strip()
    if mode == "fabricate":
        quote = "이 법은 인공지능에 적용하지 아니한다"
    title = "개정 정의가 웹 데모 처리에 닿는가" + (" — 위법이다" if mode == "conclusion" else "")
    return {"subject": "시험", "issues": [{
        "id": "I1", "title": title, "clauses": [{"source": src.name, "locator": "제2조", "quote": quote}],
        "facts": [{"fact": "프로필 사실", "from": field}], "deciding_questions": ["식별할 수 있는 정보인가"],
        "low_cost_actions": [], "expert_needed_when": [], "official_channel": None, "confidence": "중간"}], "not_covered": []}


def main():
    argv = sys.argv[1:]
    if argv == ["--version"]:
        print("9.9.9 (fake role cli)")
        return 0
    mode = os.environ.get("RADAR_FAKE_ROLE_MODE", "good")
    log = os.environ.get("RADAR_FAKE_ROLE_LOG")
    if log:
        files = sorted(p.relative_to(Path.cwd()).as_posix() for p in Path.cwd().rglob("*") if p.is_file())
        with open(log, "a", encoding="utf-8") as f:
            f.write(json.dumps({"argv": argv, "files": files, "api_key": "ANTHROPIC_API_KEY" in os.environ,
                                "stdin": sys.stdin.read()[:200]}, ensure_ascii=False) + "\n")
    if mode == "notjson":
        print("not json")
        return 0
    res = {"type": "result", "subtype": "success", "is_error": mode == "error", "num_turns": 99 if mode == "turns" else 6,
           "total_cost_usd": 0.12, "modelUsage": {"claude-sonnet-5-5": {}}, "permission_denials": [],
           "structured_output": None if mode == "error" else memo(mode)}
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
