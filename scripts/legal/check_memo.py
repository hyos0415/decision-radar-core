"""법무 검토 메모 검사 (docs/design/role-legal.md §3).

python check_memo.py <runroot>   — runroot/memo.json · fact-profile.md · sources/*.txt
종료 코드 0 = 통과, 1 = 실패(사유 출력).
"""
import json
import os
import re
import sys

BANNED = ["적법", "위법", "합법", "불법", "문제없", "위반이다", "위반입니다", "위반에 해당한다", "위반에 해당합니다"]


def norm(s):
    # 공백 · 줄바꿈만 무시한다. 다른 글자는 그대로 맞아야 한다
    return re.sub(r"\s+", "", s)


def strings(x, skip_quote=False):
    if isinstance(x, str):
        yield x
    elif isinstance(x, list):
        for i in x:
            yield from strings(i, skip_quote)
    elif isinstance(x, dict):
        for k, v in x.items():
            if skip_quote and k == "quote":
                continue
            yield from strings(v, skip_quote)


def check(root):
    errs = []
    try:
        memo = json.load(open(os.path.join(root, "memo.json"), encoding="utf-8"))
    except (OSError, ValueError) as e:
        return [f"memo.json 읽기 실패: {e}"]
    src_dir = os.path.join(root, "sources")
    sources = {f: norm(open(os.path.join(src_dir, f), encoding="utf-8").read())
               for f in os.listdir(src_dir) if f.endswith(".txt")}
    profile = open(os.path.join(root, "fact-profile.md"), encoding="utf-8").read()
    # 칸 이름 = 목록 줄의 콜론 앞(「- 국외 이전 — 모델: …」). 부분 일치로 보면 「동의」 같은 짧은 말이 어디에나 걸린다
    fields = {m.group(1).strip() for m in re.finditer(r"^- ([^:\n]+):", profile, re.M)}

    issues = memo.get("issues")
    if not isinstance(issues, list) or not issues:
        errs.append("쟁점이 없다")
        issues = []
    for it in issues:
        iid = it.get("id", "?")
        clauses, facts, qs = it.get("clauses") or [], it.get("facts") or [], it.get("deciding_questions") or []
        if not clauses:
            errs.append(f"{iid}: 조항 없음")
        if not facts:
            errs.append(f"{iid}: 사실 없음")
        if not qs:
            errs.append(f"{iid}: 가르는 질문 없음")
        for c in clauses:
            src, quote = c.get("source"), c.get("quote") or ""
            if src not in sources:
                errs.append(f"{iid}: 입력에 없는 출처 {src!r}")
            elif not quote.strip():
                errs.append(f"{iid}: 빈 인용 ({c.get('locator')})")
            elif norm(quote) not in sources[src]:
                errs.append(f"{iid}: 원문에 없는 인용 ({src} {c.get('locator')}): {quote[:60]!r}")
        for f in facts:
            fr = (f.get("from") or "").strip()
            if fr not in fields:
                errs.append(f"{iid}: 사실 프로필에 없는 칸 {fr!r}")
    for s in strings(memo, skip_quote=True):
        for w in BANNED:
            if w in s:
                errs.append(f"결론 어휘 {w!r}: {s[:70]!r}")
    return errs


if __name__ == "__main__":
    e = check(sys.argv[1])
    for x in e:
        print("FAIL", x)
    print("통과" if not e else f"실패 {len(e)}건")
    sys.exit(1 if e else 0)
