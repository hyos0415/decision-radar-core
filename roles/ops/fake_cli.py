"""가짜 `claude` — 운영 점검 보고(roles/ops) 배관을 구독 없이 검증한다 (HYO-306). `bin=`으로 꽂는다.

실행 루트의 facts.json에서 보고서를 만든다(모델 대신 코드). 본 것을 env RADAR_FAKE_OPS_LOG(JSON 줄)에 남긴다: argv · 실행 루트 파일 목록 · API 키가 env에 있었나.
env RADAR_FAKE_OPS_MODE:
  good(기본)   facts의 글을 그대로 옮긴 보고서 — 검사를 통과해야 한다
  number       facts에 없는 숫자 · other_src  다른 출처의 숫자를 인용 줄에 · word  facts에 없는 영문 낱말 · path  facts에 없는 경로 · seq  없는 실행 번호
  src          facts.sources에 없는 출처 · drop_watch  「사람이 볼 것」을 비움 · status  fault가 있는데 「정상」 · badflag  없는 flag_id
  format       필수 칸 빠짐 · order  항목 순서 바뀜 · week  다른 주
  turns        턴 99 · error  is_error · notjson  JSON 아닌 출력
"""
import json
import os
import sys
from pathlib import Path

KEYS = ("chain", "source", "detect", "revisit", "legal")


def build(facts):
    musts = [x for x in facts["flags"] if x["level"] in ("fault", "gap")]
    ch, hl, ar = facts["chain"], facts["source_health"], facts["app_runs"]
    first = (ch.get("steps") or [{}])[0]
    lines = {"chain": [{"text": f"{first.get('name')}: {first.get('detail')}" if ch["available"] else ch["note"], "src": ["chain"]}],
             "source": [{"text": hl.get("line") or hl.get("note"), "src": ["health"]}]}
    for flow in ("detect", "revisit"):
        mine = [r for r in ar["runs"] if r["flow"] == flow]
        lines[flow] = [{"text": (mine[0]["summary"] or [f"{flow} 기록"])[0], "src": [mine[0]["src"]]} if mine
                       else {"text": ar["note"] or f"{flow} 실행 기록 없음", "src": ["runs"]}]
    lg = facts["legal"]
    lines["legal"] = [{"text": lg["note"] if not lg["available"] else f"법무 메모 {lg['memos_n']}건", "src": ["legal"]}]
    return {"week": facts["week"], "status": "볼 것 있음" if musts else "정상", "headline": f"{facts['week']} 점검: {'볼 것 있음' if musts else '정상'}",
            "sections": [{"key": k, "lines": lines[k]} for k in KEYS],
            "watch": [{"what": x["text"], "why": x["text"], "src": x["src"], "flag_ids": [x["id"]]} for x in musts],
            "vs_prev": [{"text": f"{c['label']}: {c['this']} (지난 주 {c['prev']}, 차이 {c['delta']})", "src": c["src"]} for c in facts["compare"]],
            "unknown": ["지난 주 사슬 요약은 남지 않는다"]}


def mutate(r, mode, facts):
    if mode == "number":
        r["sections"][1]["lines"][0]["text"] += " · 987654건"
    elif mode == "other_src":
        # chain 출처의 숫자(걸린 초)를 detect 줄에 — 그 줄이 인용한 출처(run)의 사실에는 없다
        sec = next(s for s in facts["chain"].get("steps") or [{}])
        r["sections"][2]["lines"][0]["text"] += f" · {sec.get('seconds')}초"
    elif mode == "word":
        r["sections"][0]["lines"][0]["text"] += " · deploy_step 실패"
    elif mode == "path":
        r["sections"][0]["lines"][0]["text"] += " · /tmp/evil/secret.json"
    elif mode == "seq":
        r["sections"][2]["lines"][0]["text"] += " · seq 4242"
    elif mode == "src":
        r["sections"][0]["lines"][0]["src"] = ["run:777"]
    elif mode == "drop_watch":
        r["watch"] = []
    elif mode == "status":
        r["status"] = "정상"
    elif mode == "badflag":
        r["watch"].append({"what": "x", "why": "y", "src": ["chain"], "flag_ids": ["nope:nope"]})
    elif mode == "format":
        r.pop("unknown")
    elif mode == "order":
        r["sections"].reverse()
    elif mode == "week":
        r["week"] = "2026-W01"
    return r


def main():
    argv = sys.argv[1:]
    if argv == ["--version"]:
        print("9.9.9 (fake ops cli)")
        return 0
    mode = os.environ.get("RADAR_FAKE_OPS_MODE", "good")
    log = os.environ.get("RADAR_FAKE_OPS_LOG")
    if log:
        files = sorted(p.relative_to(Path.cwd()).as_posix() for p in Path.cwd().rglob("*") if p.is_file())
        with open(log, "a", encoding="utf-8") as f:
            f.write(json.dumps({"argv": argv, "files": files, "api_key": "ANTHROPIC_API_KEY" in os.environ,
                                "stdin": sys.stdin.read()[:200]}, ensure_ascii=False) + "\n")
    if mode == "notjson":
        print("not json")
        return 0
    facts = json.loads(Path("facts.json").read_text(encoding="utf-8"))
    res = {"type": "result", "subtype": "success", "is_error": mode == "error", "num_turns": 99 if mode == "turns" else 3,
           "total_cost_usd": 0.05, "modelUsage": {"claude-sonnet-5-5": {}}, "permission_denials": [],
           "structured_output": None if mode == "error" else mutate(build(facts), mode, facts)}
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
