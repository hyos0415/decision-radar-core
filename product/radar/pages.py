"""읽기 도구의 결과를 CLI가 안 자르는 크기로 나눠 준다 (HYO-263). API 엔진 · 구독 CLI 엔진(MCP 서버)이 같은 함수를 부른다.

왜: 구독 `claude -p`는 도구 결과가 크면 파일로만 남기고 대화에는 안내만 준다. 내장 도구를 끈(`--tools ""`) 모델은 그 파일을 못 읽는다.
2026-11-30 재검토에서 두 번 났다 — openai-agents 모델 페이지 51,805자 → 「50.6KB라 앞 2KB만」, Gemini changelog 78,045자 →
「허용 토큰 초과, 파일로만 저장」 (ADR 0006 c3 · 0029 rv-1이 undetermined). 두 숫자는 아래 래핑 크기(result_chars)와 정확히 맞는다.

CLI의 한도 (Claude Code 2.1.332 — 설치된 실행 파일의 상수 · code.claude.com/docs/en/mcp 「MCP output limits and warnings」):
  - 글 결과가 50,000자를 넘으면 파일로 저장한다 (MAX_MCP_OUTPUT_TOKENS를 바꿔도 안 변한다)
  - 25,000토큰을 넘으면 파일로 저장한다 (MAX_MCP_OUTPUT_TOKENS 기본값). 글자 수 추정치가 12,500토큰(= 50,000자 ÷ 4) 이하면 토큰은 세지 않는다
  - 한 메시지의 도구 결과 합이 200,000자를 넘으면 큰 것부터 파일로 저장한다
  이 서버의 도구는 `-> str`이라 결과가 {"result": "<JSON 글>"}로 한 번 더 싸여 모델에게 간다 — CLI가 재는 것은 그 글이다 (result_chars).

PAGE_RESULT_CHARS = 16,000 (repo 파일의 repofile.REPO_PAGE_CHARS와 같은 값): 위 50,000자의 3분의 1 아래다. 토큰 수는 직접 재지 못했다 —
처음엔 24,000자였는데 「한글 1글자 = 1토큰」 가정에 기대 25,000토큰 한도에 너무 붙어서 낮췄다 (2026-11-30). 한글이 글자당 1.5토큰이어도 한도 아래다.

모델은 `offset`(글자 위치)으로 이어 읽거나 `find`(글자 그대로 · 대소문자 무시)로 그 글이 처음 나오는 곳부터 읽는다.
작은 결과(한도 안, offset · find 없음)는 한 글자도 바꾸지 않는다 — detect가 보던 입력(W43~W48 전부 17,368자 이하)은 그대로다.
"""

import json
import re

from common import ops

from . import corpus, repofile

PAGE_RESULT_CHARS = repofile.REPO_PAGE_CHARS   # 웹 페이지 · repo 파일이 같은 한도
FIND_LEAD = 500      # find로 찾은 곳 앞 몇 글자부터 보여 주나
FIND_SHOWN = 10      # 맞은 곳 위치를 몇 개까지 알려 주나

PAGE_NOTE = ("본문이 길어 일부만 준 것이다(offset부터, 전체 total_chars자). 이어 읽기: snapshot_fetch(url, offset=next_offset) · "
             "글 찾기: snapshot_fetch(url, find=\"찾을 글\"). 읽지 않은 부분이 있으면 그곳에 없다고 판단하지 않는다")
END_NOTE = "이 쪽이 본문의 끝까지다(offset부터 전체 total_chars자 중 끝까지). 앞쪽을 읽지 않았으면 그곳에 없다고 판단하지 않는다"
NOT_FOUND = ("이 페이지 전체에서 그 글자를 못 찾았다 — 글자 그대로(대소문자만 무시) 찾은 것이라 다른 표기일 수 있다. 다른 글로 다시 찾거나 offset으로 읽는다")


def result_chars(res):
    """CLI가 재는 크기 — MCP 서버가 도구 결과를 {"result": "<JSON 글>"}로 한 번 더 싼 글의 글자 수."""
    return len(json.dumps({"result": json.dumps(res, ensure_ascii=False)}, ensure_ascii=False))


def as_int(v):
    """모델이 준 offset → 0 이상의 정수 (문자열 · 음수 · 엉뚱한 값은 0)."""
    try:
        return max(0, int(v or 0))
    except (TypeError, ValueError):
        return 0


def window(res, offset=0, find=""):
    """snapshot fetch 결과 하나 → 한도 안으로 자른 결과. 접근 실패(ok=false) · 본문 없음 · 한도 안이고 offset · find도 없으면 그대로."""
    body = res.get("body") if isinstance(res, dict) else None
    offset, find = as_int(offset), str(find or "").strip()
    if not isinstance(body, str) or res.get("ok") is not True:
        return res
    if not offset and not find and result_chars(res) <= PAGE_RESULT_CHARS:
        return res
    head = {k: v for k, v in res.items() if k != "body"}
    total = len(body)
    start = min(offset, total)
    if find:
        hits = [m.start() for m in re.finditer(re.escape(find), body, re.IGNORECASE) if m.start() >= start]
        head.update(find=find, found=bool(hits), match_offsets=hits[:FIND_SHOWN])
        if not hits:
            return {**head, "total_chars": total, "page_note": NOT_FOUND, "body": ""}
        start = max(start, hits[0] - FIND_LEAD)
    end = min(total, start + PAGE_RESULT_CHARS)

    def page(e):
        return {**head, "offset": start, "next_offset": e if e < total else None, "total_chars": total,
                "page_note": PAGE_NOTE if e < total else END_NOTE, "body": body[start:e]}
    size = result_chars(page(end))
    while size > PAGE_RESULT_CHARS and end - start > 1:                      # 따옴표 · 줄바꿈이 많으면 래핑이 커진다 — 비율로 줄인다
        end = start + max(1, int((end - start) * PAGE_RESULT_CHARS / size) - 50)
        size = result_chars(page(end))
    if end < total:                                                        # 줄 중간에서 끊지 않는다 (끝 20% 안의 마지막 줄바꿈)
        cut = body.rfind("\n", start + (end - start) * 4 // 5, end)
        end = cut + 1 if cut > start else end
    return page(end)


def capped(res, key="results"):
    """검색 · grep 결과 목록이 한도를 넘으면 뒤에서부터 덜어 낸다 (truncated · shown으로 알린다). 한도 안이면 그대로."""
    rows = res.get(key) if isinstance(res, dict) else None
    if not isinstance(rows, list) or result_chars(res) <= PAGE_RESULT_CHARS:
        return res
    n = len(rows)
    while n > 0 and result_chars({**res, key: rows[:n], "truncated": True, "shown": n}) > PAGE_RESULT_CHARS:
        n -= 1
    return {**res, key: rows[:n], "truncated": True, "shown": n}


def fetch(ctx, url, offset=0, find=""):
    """snapshot_fetch 도구 본체 — ops.snapshot_fetch(radar.py snapshot fetch)에 코퍼스 출처 유형을 붙이고 한도 안으로 나눈다."""
    res = corpus.label(ctx.env, json.loads(ops.snapshot_fetch(ctx, url)))
    return json.dumps(window(res, offset, find), ensure_ascii=False)


def search(ctx, query):
    return json.dumps(capped(json.loads(ops.snapshot_search(ctx, query))), ensure_ascii=False)


def grep(ctx, pattern):
    return json.dumps(capped(json.loads(ops.corpus_grep(ctx, pattern))), ensure_ascii=False)
