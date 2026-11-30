"""큰 repo 파일을 「목차 → 찾기 → 줄 범위 읽기」로 준다 (HYO-262). API 엔진 · 구독 CLI 엔진(MCP 서버)이 같은 함수를 부른다.

왜: 구독 `claude -p`는 도구 결과가 50,000자를 넘으면 파일로만 남기고, 내장 도구를 끈 모델은 그 파일을 못 읽는다.
대상 repo에는 4만 자 넘는 글 파일이 decision-radar 46개 · medical-mate-ai 15개 있고(2026-11-30), ADR 0002 c2의 힌트
`medical-mate-ai/evals/RESULTS.md`는 100,776자(2,041줄)다.

요약(맵리듀스)을 하지 않는다 — 근거는 원문이어야 하고, 「최신 측정」처럼 조각끼리 비교해야 하는 조건은 조각별 요약이 못 푼다.
대신 코드가 파일 구조(목차)를 뽑아 주고, 모델은 찾기(find)로 위치를 잡아 그 줄 범위(lines)만 원문으로 읽는다 (탐색형 · docs/study-notes.md).

  read(ctx, repo, path, find, lines)   도구 본체. 작은 파일 · 폴더 · 실패는 ops.read_repo_file 결과 그대로
  enforce(env, rows)                    판정 뒤 — 근거의 `repo:` URL이 이번 실행에 읽은 범위 안인지 (radar.py INV-2는 repo: URL을 검사하지 않는다)

읽은 범위는 RADAR_REPO_SERVED(실행마다 새 파일, revisit 흐름이 만든다)에 한 줄씩 남긴다. 두 엔진 모두 같은 파일에 쓴다
(MCP 서버는 부모의 env를 받는다). 판정끼리 병렬이라 실행 단위로 센다 — 웹 URL의 served 기록(INV-2)과 같은 단위다.
흐름 코드(detect_ops.read_stack)는 이 모듈을 거치지 않고 ops.read_repo_file 전체 본문을 쓴다.
"""

import json
import os
import posixpath
import re
import tempfile

from common import ops

REPO_PAGE_CHARS = 16_000   # MCP가 {"result": "<JSON 글>"}로 한 번 더 싼 크기 — CLI 한도(50,000자 · 25,000토큰)보다 넉넉히 아래 (한글이 많아도)
OUTLINE_MAX = 150          # 목차 줄 수 상한 — 넘으면 자르고 알린다
FIND_SHOWN = 20            # 찾기에서 보여 주는 줄 수
LINE_CHARS = 200           # 목차 · 찾기 결과 한 줄의 글자 상한
SERVED_ENV = "RADAR_REPO_SERVED"

LARGE_NOTE = ("파일이 길어 본문 대신 목차와 앞부분만 준다. find=\"찾을 글\"로 그 글이 있는 줄 번호를 찾고, lines=\"시작-끝\"으로 그 범위 원문을 읽는다. "
              "읽지 않은 부분에 없다고 판단하지 않는다. 근거는 읽은 범위의 url(#L시작-끝)을 쓴다")
MORE_NOTE = "요청한 범위가 길어 next_line 앞까지만 준다 — 이어 읽으려면 lines=\"next_line-끝\""
_LINES = re.compile(r"^\s*(\d+)\s*(?:-\s*(\d+)\s*)?$")
_FRAG = re.compile(r"^L(\d+)(?:-L?(\d+))?$")


def result_chars(res):
    """CLI가 재는 크기 — MCP 서버가 도구 결과를 {"result": "<JSON 글>"}로 한 번 더 싼 글의 글자 수."""
    return len(json.dumps({"result": json.dumps(res, ensure_ascii=False)}, ensure_ascii=False))


def url_key(url):
    """`repo:<repo>/<path>[#L..]` → (`repo:<repo>/<정규화한 path>`, 조각). 폴더 url의 끝 /는 유지한다."""
    base, _, frag = str(url or "").partition("#")
    if not base.startswith("repo:"):
        return base, frag
    repo, _, path = base[5:].partition("/")
    slash = path.endswith("/") or path in ("", ".")
    path = posixpath.normpath(path.replace("\\", "/")) if path else "."
    path = "" if path == "." else path
    return f"repo:{repo}/{path}" + ("/" if slash and path else ""), frag


# ── 목차 ──────────────────────────────────────────────────────────────

_MD_HEAD = re.compile(r"#{1,6}\s")
_JSON_KEY = re.compile(r'^(\s*)"((?:[^"\\]|\\.)*)"\s*:')
_PY_DEF = re.compile(r"(?:async\s+def|def|class)\s+\w+")
_TS_DEF = re.compile(r"(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:function|class|const|interface|type|enum)\s+\w+")


def outline(path, lines):
    """파일 형식대로 목차 [(줄 번호, 글)] — 모델이 아니라 코드가 만든다. 모르는 형식은 [] (찾기 · 줄 범위로 읽는다)."""
    ext = os.path.splitext(path)[1].lower()
    out = []
    if ext in (".md", ".markdown"):
        fence = False
        for i, line in enumerate(lines, 1):
            if line.lstrip().startswith(("```", "~~~")):
                fence = not fence
            elif not fence and _MD_HEAD.match(line):
                out.append((i, line.strip()))
    elif ext == ".json":   # 들여쓴 JSON의 가장 얕은 키 줄 (한 줄짜리 JSON은 목차 없음)
        keys = [(i, len(m.group(1)), line.strip()) for i, line in enumerate(lines, 1) if (m := _JSON_KEY.match(line))]
        if keys:
            top = min(d for _, d, _ in keys)
            out = [(i, t) for i, d, t in keys if d == top]
    elif ext in (".py", ".pyi"):
        out = [(i, line.rstrip()) for i, line in enumerate(lines, 1) if _PY_DEF.match(line)]   # 맨 앞(들여쓰기 없음)만
    elif ext in (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"):
        out = [(i, line.rstrip()) for i, line in enumerate(lines, 1) if _TS_DEF.match(line)]
    return [(i, t[:LINE_CHARS]) for i, t in out]


# ── 도구 본체 ─────────────────────────────────────────────────────────

def _served(env, key, rng):
    """읽은 범위 한 줄 — rng = None(전체) · (시작, 끝). 기록 파일이 없으면(revisit 밖) 남기지 않는다."""
    path = (env or {}).get(SERVED_ENV)
    if not path:
        return
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps({"url": key, "range": list(rng) if rng else None}, ensure_ascii=False) + "\n")


def _fit(head, body_lines, start, end, total):
    """start~end 줄을 한도 안으로 — 넘으면 끝 줄을 줄인다. → (결과, 실제 끝 줄)."""
    def page(e):
        return {**head, "lines": [start, e], "total_lines": total, "next_line": e + 1 if e < end else None,
                **({"page_note": MORE_NOTE} if e < end else {}), "body": "\n".join(body_lines[start - 1:e])}
    e = end
    res = page(e)
    while result_chars(res) > REPO_PAGE_CHARS and e > start:
        e = start + max(0, int((e - start) * REPO_PAGE_CHARS / result_chars(res)) - 1)
        res = page(e)
    if result_chars(res) > REPO_PAGE_CHARS:   # 한 줄이 한도보다 길다 (압축된 JSON 등) — 그 줄을 자른다
        res = {**res, "body": res["body"][:REPO_PAGE_CHARS // 3], "line_truncated": True}
    return res, e


def read(ctx, repo, path, find="", lines=""):
    """read_repo_file 도구 본체 → JSON 글. 작은 파일(find · lines 없음) · 폴더 · 실패는 ops 결과 그대로다."""
    res = json.loads(ops.read_repo_file(ctx, repo, path))
    find, lines = str(find or "").strip(), str(lines or "").strip()
    if res.get("ok") is not True or not isinstance(res.get("body"), str):
        if res.get("ok") is True:   # 폴더 목록
            _served(ctx.env, url_key(res.get("url"))[0], None)
        return json.dumps(res, ensure_ascii=False)
    key = url_key(res["url"])[0]
    head = {k: v for k, v in res.items() if k not in ("body", "url")}
    body_lines = res["body"].split("\n")
    total = len(body_lines)

    if lines:
        m = _LINES.match(lines)
        if not m:
            return json.dumps({**head, "ok": False, "url": key, "status": "bad_lines",
                               "error": "lines는 `시작-끝`(예: `120-180`) 또는 `줄번호`다", "total_lines": total}, ensure_ascii=False)
        a = max(1, int(m.group(1)))
        b = min(total, int(m.group(2) or m.group(1)))
        if a > total or b < a:
            return json.dumps({**head, "ok": False, "url": key, "status": "bad_lines", "error": f"범위 밖이다 (전체 {total}줄)",
                               "total_lines": total}, ensure_ascii=False)
        out, e = _fit(head, body_lines, a, b, total)
        _served(ctx.env, key, (a, e))
        return json.dumps({"url": f"{key}#L{a}-{e}", **out}, ensure_ascii=False)

    if find:
        low = find.lower()
        hits = [(i, line) for i, line in enumerate(body_lines, 1) if low in line.lower()]
        shown = [{"line": i, "text": line.strip()[:LINE_CHARS]} for i, line in hits[:FIND_SHOWN]]
        for i, _ in hits[:FIND_SHOWN]:   # 보여 준 줄은 읽은 것이다
            _served(ctx.env, key, (i, i))
        out = {**head, "url": key, "find": find, "total_lines": total, "total_matches": len(hits), "matches": shown}
        if not hits:
            out["page_note"] = "이 파일에서 그 글자를 못 찾았다 — 글자 그대로(대소문자만 무시) 찾은 것이라 다른 표기일 수 있다"
        elif len(hits) > FIND_SHOWN:
            out["page_note"] = f"{len(hits)}곳 중 앞의 {FIND_SHOWN}곳만 — 더 좁은 글로 찾거나 lines로 읽는다"
        return json.dumps(out, ensure_ascii=False)

    if result_chars(res) <= REPO_PAGE_CHARS:   # 작은 파일 — 예전 그대로 전체
        _served(ctx.env, key, None)
        return json.dumps(res, ensure_ascii=False)

    toc = outline(path, body_lines)
    out = {**head, "url": key, "type": "large_file", "total_lines": total, "total_chars": len(res["body"]),
           "outline": [{"line": i, "text": t} for i, t in toc[:OUTLINE_MAX]], "outline_truncated": len(toc) > OUTLINE_MAX,
           "page_note": LARGE_NOTE}
    room = REPO_PAGE_CHARS - result_chars(out)
    if room > 2_000:   # 남은 자리에 앞부분 — 목차가 길면 앞부분은 줄인다
        e, size = 1, len(body_lines[0])
        while e < total and (size + 1 + len(body_lines[e])) * 2 < room:   # 래핑하면 따옴표 · 줄바꿈이 늘어 넉넉히 반
            size += 1 + len(body_lines[e])
            e += 1
        out["head_lines"] = [1, e]
        out["head"] = "\n".join(body_lines[:e])
        while result_chars(out) > REPO_PAGE_CHARS and e > 1:
            e = max(1, e * 3 // 4)
            out["head_lines"], out["head"] = [1, e], "\n".join(body_lines[:e])
        _served(ctx.env, key, (1, e))
    if result_chars(out) > REPO_PAGE_CHARS:   # 목차만으로도 넘친다
        while out["outline"] and result_chars(out) > REPO_PAGE_CHARS:
            out["outline"] = out["outline"][:len(out["outline"]) * 3 // 4]
            out["outline_truncated"] = True
    return json.dumps(out, ensure_ascii=False)


# ── 판정 뒤 근거 확인 ─────────────────────────────────────────────────

def fresh_log(env):
    """이번 실행의 읽은 범위 기록(빈 파일). 실행이 끝나면 지운다(revisit 흐름)."""
    fd, path = tempfile.mkstemp(prefix="radar-repo-served-", suffix=".jsonl")
    os.close(fd)
    return path


def _load(env):
    path = (env or {}).get(SERVED_ENV)
    seen = {}
    if not path or not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                d = json.loads(line)
            except ValueError:   # 병렬 쓰기로 깨진 줄은 버린다 — 그 범위는 인정되지 않을 뿐(보수적)
                continue
            seen.setdefault(d.get("url"), []).append(tuple(d["range"]) if d.get("range") else None)
    return seen


def covered(seen, url):
    """근거 url이 읽은 범위 안인가. 조각(#L a-b)이 있으면 그 범위가 읽은 한 범위 안, 없으면 그 파일을 어디든 읽었으면 인정."""
    base, frag = url_key(url)
    got = seen.get(base)
    if not got:
        return False
    if None in got:   # 전체를 읽었다 (작은 파일 · 폴더 목록)
        return True
    if not frag:
        return True
    m = _FRAG.match(frag)
    if not m:
        return False
    a, b = int(m.group(1)), int(m.group(2) or m.group(1))
    return any(lo <= a and b <= hi for lo, hi in got)


def enforce(env, rows):
    """판정 줄들 → (고친 줄들, overrides). 읽은 범위 밖의 `repo:` 근거는 버리고, 그래서 근거가 하나도 안 남은 판정은 undetermined (R1).
    기록 파일이 없으면(revisit 밖 · 흐름이 안 만듦) 그대로."""
    seen = _load(env)
    if seen is None:
        return rows, []
    out, held = [], []
    for row in rows:
        ev = row.get("evidence") or []
        bad = [e.get("url") for e in ev if isinstance(e, dict) and str(e.get("url", "")).startswith("repo:") and not covered(seen, e.get("url"))]
        if not bad:
            out.append(row)
            continue
        keep = [e for e in ev if not (isinstance(e, dict) and e.get("url") in bad)]
        head = {"adr": row.get("adr"), "condition_id": row.get("condition_id")}
        held.append({**head, "rule": "repo_served", "dropped_urls": bad})
        row = {**row, "evidence": keep}
        if not keep and (row.get("result") in ("met", "not_met") or row.get("observed_value") is not None):
            held.append({**head, "rule": "repo_served", "action": "undetermined", "from": row.get("result")})
            row = {**{k: v for k, v in row.items() if k != "observed_value"}, "result": "undetermined",
                   "reason": "근거로 적은 repo 범위를 이번 실행에 읽지 않았다 — 확인하지 못했다"}
        out.append(row)
    return out, held
