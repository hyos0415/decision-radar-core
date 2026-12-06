"""가짜 `codex exec` — 스키마만 보고 스키마에 맞는 답을 만들어 주는 판 (HYO-275). 모델을 부르지 않는다.

fake_codex.py(대본 한 개로 한 답)와 달리 관문 · 등급 · 자리 질의 · 관심사 질의를 한 사슬에서 돌릴 때 쓴다 — 단계마다 스키마가 다르다.
- `--output-schema`가 OpenAI strict 모양(모든 객체 additionalProperties=false · 모든 키 required)이 아니면 turn.failed로 거부한다 (실제 API가 거부하는 것)
- 본 것(argv · cwd · stdin 앞 · 스키마 · 키 유무)은 env RADAR_FAKE_CODEX_LOG(JSONL)에 줄마다 남긴다
- env RADAR_FAKE_CODEX_FAIL=1이면 turn.failed
"""
import json
import os
import re
import sys
from pathlib import Path


def strict_problems(node, path="$"):
    out = []
    if isinstance(node, dict):
        props = node.get("properties")
        if isinstance(props, dict):
            if node.get("additionalProperties") is not False:
                out.append(f"{path}: additionalProperties")
            if sorted(node.get("required") or []) != sorted(props):
                out.append(f"{path}: required != properties")
        for k in ("minimum", "maximum"):
            if k in node:
                out.append(f"{path}: {k}")
        for k, v in node.items():
            out += strict_problems(v, f"{path}.{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            out += strict_problems(v, f"{path}[{i}]")
    return out


def answer(schema, stdin):
    props = set((schema.get("properties") or {}))
    if "tiers" in props:
        return {"tiers": ["L6"], "unsure": False, "reason": "fake"}
    if "items" in props:                                           # 관문 묶음 — 「=== 소식 [n] ===」
        ns = [int(x) for x in re.findall(r"=== 소식 \[(\d+)\] ===", stdin)]
        return {"items": [{"n": n, "changes": [], "reason": "fake"} for n in ns]}
    if "changes" in props:
        return {"changes": [], "reason": "fake"}
    if "judgments" in props:                                       # 자리 질의 — 후보는 한 줄에 JSON 하나
        slot = re.search(r"^- id: (\S+)", stdin, re.M).group(1)
        ids = [json.loads(ln)["id"] for ln in stdin.splitlines() if ln.startswith('{"id"')]
        return {"judgments": [{"id": i, "release": True, "model": None if n % 2 else f"M{n}",
                               "matches": [{"slot": slot, "fit": 2, "reason": "fake", "switch": None, "missing": None}]}
                              for n, i in enumerate(ids)]}
    if "labels" in props:                                          # 관심사 판정 — 「글 N개:」
        n = int(re.search(r"글 (\d+)개", stdin).group(1))
        return {"labels": [{"n": k, "grade": 2, "why": "fake"} for k in range(1, n + 1)]}
    if "picks" in props:                                           # 주 10건 고르기 — 「후보 N개:」
        n = int(re.search(r"후보 (\d+)개", stdin).group(1))
        return {"picks": [{"c": f"c{k}", "reason": "fake"} for k in range(1, n + 1)]}
    raise SystemExit(f"fake_codex_auto: 모르는 스키마 {sorted(props)}")


def main():
    argv = sys.argv[1:]
    if argv == ["--version"]:
        print("codex-cli 0.0.0-fake-auto")
        return 0
    stdin = sys.stdin.buffer.read().decode("utf-8")
    opt = {argv[i]: argv[i + 1] for i in range(len(argv) - 1) if argv[i].startswith("-")}
    schema = json.loads(Path(opt["--output-schema"]).read_text(encoding="utf-8"))
    problems = strict_problems(schema)
    log = os.environ.get("RADAR_FAKE_CODEX_LOG")
    if log:
        with open(log, "a", encoding="utf-8") as f:
            f.write(json.dumps({"argv": argv, "cwd": os.getcwd(), "stdin_head": stdin[:200], "schema_keys": sorted(schema.get("properties") or {}),
                                "strict_problems": problems, "openai_key": "OPENAI_API_KEY" in os.environ, "codex_key": "CODEX_API_KEY" in os.environ,
                                "anthropic_key": "ANTHROPIC_API_KEY" in os.environ}, ensure_ascii=False) + "\n")
    print(json.dumps({"type": "turn.started"}))
    if problems or os.environ.get("RADAR_FAKE_CODEX_FAIL"):
        print(json.dumps({"type": "turn.failed", "error": {"message": "invalid_json_schema: " + "; ".join(problems[:3]) if problems else "fake fail"}}))
        return 1
    Path(opt["-o"]).write_text(json.dumps(answer(schema, stdin), ensure_ascii=False), encoding="utf-8")
    print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 100, "output_tokens": 10}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
