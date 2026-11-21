"""벤더 changelog 페이지 diff → 날짜 블록마다 항목 하나 (HYO-168 가).

수집기는 바뀐 벤더 페이지마다 page-diff 항목 하나를 만든다(`collector/snapshot.py`). changelog는 한 주에 여러 소식이
더해지는데 한 항목으로 묶이면 관문이 그중 한 줄로만 판정한다 — 2026-W44 OpenAI changelog diff(더해진 줄 34)에
「Oct 26 · Released GPT-6.1 Terra」와 「Oct 22 · gpt-6-luna Decisions API」가 함께 있었고, 관문은 「luna 가격·한도 변경」으로
남겨 Terra는 아무도 보지 않았다.

얼린 코퍼스는 그대로 두고 읽을 때 쪼갠다 — 지난 주 스냅숏에도 같은 코드가 바로 걸린다 (재생 HYO-164).
- 대상: URL에 changelog · release-notes가 든 페이지만. deprecations 표는 행마다 날짜가 있어 쪼개지 않는다
- 날짜 줄(「Oct 26」 · 「October 23, 2026」 · 「2026-10-26」, 앞의 # · 뒤의 아이콘 글자 · `{% … %}` 앵커 꼬리는 무시)에서 블록을 나눈다.
  내용 없는 블록(목차의 날짜 줄)은 버리고, 같은 날짜 블록은 합친다
- 블록 항목: id · url에 `#<날짜>`를 붙인다(detect 입력의 index가 url로 찾는다). 첫 날짜 앞의 줄(메뉴 등)과 빠진 줄은
  원래 항목(원래 id)에 남긴다 — 둘 다 없으면 원래 항목은 없어진다
- 날짜 줄이 없으면 그대로 둔다
- 한 달 넘은 블록은 뺀다 (HYO-254): 블록 날짜가 그 주(first_seen) 월요일보다 STALE_DAYS일 넘게 앞서면 새 소식이 아니라
  옛 항목을 고친 것이다. 2026-W47 Anthropic 릴리스 노트는 주소를 옮긴 뒤 줄 비교로 4~5개월 전 출시 기록(Opus 5 · Sonnet 5)이
  「더해진 줄」이 됐고, detect는 날짜를 보고 빼거나 초안으로 올리며 흔들렸다 — 날짜로 가르는 일은 코드가 한다 (규율 1).
  날짜로 메운 항목(meta.backfill, HYO-172)은 이미 「마지막 정상 날짜 뒤」 블록만이라 빼지 않는다. 주소 옮김 줄 비교(by: line)는 뺀다
"""
import datetime as dt
import re

STALE_DAYS = 30  # W41~W47: 날짜 블록 59건 중 9건(ADR 인용 0) — 17일 된 OpenAI 블록(늦게 올라온 소식일 수 있다)은 남는다
SPLIT_URL = re.compile(r"(?i)changelog|release-notes|release_notes")
_MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
_MONTH = r"(?:" + "|".join(_MONTHS) + r")[a-z]*\.?"
_TAG = re.compile(r"\{%.*?%\}")  # 마크다운 원문의 앵커 꼬리 — Gemini 「## November 4, 2026  {% id="11-04-2026" %}」 (HYO-172)
DATE_LINE = re.compile(r"(?i)^(?:" + _MONTH + r"\s+\d{1,2}(?:st|nd|rd|th)?(?:,\s*\d{4})?|\d{4}-\d{2}-\d{2})$")
TITLE_CHARS = 140


def date_of(line):
    """날짜만 있는 줄이면 그 날짜 문구, 아니면 None. 앞의 #과 공백, 끝의 아이콘 글자(사용자 영역 U+E000~U+F8FF)는 뗀다."""
    s = re.sub(r"[-]", "", line).strip().lstrip("#").strip()
    s = _TAG.sub("", s).strip()
    return s if DATE_LINE.match(s) else None


def parse_date(s, year=None):
    """date_of가 돌려준 문구 → datetime.date. 연도 없는 「Oct 26」은 year로 채운다(없으면 None). 못 읽으면 None."""
    s = s.strip()
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})$", s)
    if m:
        y, mo, d = map(int, m.groups())
    else:
        m = re.match(r"(?i)^([a-z]{3})[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?(?:,\s*(\d{4}))?$", s)
        if not m or m.group(1).lower() not in _MONTHS:
            return None
        mo, d = _MONTHS.index(m.group(1).lower()) + 1, int(m.group(2))
        y = int(m.group(3)) if m.group(3) else year
        if y is None:
            return None
    try:
        return dt.date(y, mo, d)
    except ValueError:
        return None


def blocks_after(text, after, year=None):
    """페이지 전문에서 날짜가 after(date)보다 뒤인 날짜 블록만 — 날짜 줄을 포함한 줄 목록 (HYO-172 빈 주 메우기).
    snapshot이 이 줄들로 page-diff 항목을 만들면 split_item이 다시 날짜마다 쪼갠다."""
    out, keep = [], False
    for line in _lines(text):
        d = date_of(line)
        if d:
            when = parse_date(d, year)
            keep = bool(when and when > after)
        if keep:
            out.append(line)
    return out


def latest_date(text, year=None):
    """페이지 전문의 날짜 줄 중 가장 늦은 날짜. 없으면 None."""
    ds = [parse_date(d, year) for d in (date_of(l) for l in _lines(text)) if d]
    ds = [d for d in ds if d]
    return max(ds) if ds else None


def slug(date):
    return re.sub(r"[^0-9a-z]+", "-", date.lower()).strip("-")


def _lines(v):
    if not v:
        return []
    return v.splitlines() if isinstance(v, str) else [str(x) for x in v]


def split_item(item):
    """page-diff 항목 하나 → 항목 목록. 쪼갤 게 없으면 [item]."""
    meta = item.get("meta") or {}
    if meta.get("kind") != "page-diff" or not SPLIT_URL.search(item.get("url") or ""):
        return [item]
    head, blocks, cur = [], {}, None
    for line in _lines(item.get("text")):
        d = date_of(line)
        if d:
            cur = d
            blocks.setdefault(cur, [])
        elif cur is None:
            head.append(line)
        elif line.strip():
            blocks[cur].append(line)
    blocks = {d: ls for d, ls in blocks.items() if ls}
    if not blocks:
        return [item]
    vendor = meta.get("vendor", "?")
    path = re.sub(r"^https?://", "", item.get("url") or "").rstrip("/")
    out = []
    if any(l.strip() for l in head) or _lines(meta.get("removed")):
        out.append(dict(item, text="\n".join(head)))
    for d, ls in blocks.items():
        gist = " · ".join(l.strip() for l in ls[:4])
        title = f"[{vendor}] {path} {d}: {gist}"
        out.append(dict(item, id=f"{item['id']}#{slug(d)}", url=f"{item['url']}#{slug(d)}",
                        title=title if len(title) <= TITLE_CHARS else title[:TITLE_CHARS].rstrip() + "…",
                        text="\n".join(ls), signals={"added_lines": len(ls), "removed_lines": 0},
                        meta=dict(meta, removed="", entry_date=d, parent=item["id"])))
    return out


def stale_age(entry, days=None):
    """날짜 블록 항목이 그 주 월요일보다 days(기본 STALE_DAYS)일 넘게 앞서면 나이(일), 아니면 None (HYO-254).
    날짜 블록이 아닌 항목 · 주(first_seen)나 날짜를 못 읽는 항목 · 날짜로 메운 항목은 None — 모르면 남긴다."""
    days = STALE_DAYS if days is None else days
    meta = entry.get("meta") or {}
    week = entry.get("first_seen") or ""
    m = re.fullmatch(r"(\d{4})-W(\d{2})", week)
    if not meta.get("entry_date") or not m:
        return None
    backfill = meta.get("backfill") or {}
    if backfill and backfill.get("by") != "line":
        return None
    try:
        monday = dt.date.fromisocalendar(int(m.group(1)), int(m.group(2)), 1)
    except ValueError:
        return None
    when = parse_date(meta["entry_date"], int(m.group(1)))  # 연도 없는 「Jan 2」는 주 연도로 — 월요일 연도(2025-12-29)로 채우면 1년 전이 된다. 미래로 읽히면 남는다
    if not when:
        return None
    age = (monday - when).days
    return age if age > days else None


def expand(items, stale=None):
    """항목 목록에서 changelog diff만 쪼갠다. 순서는 원래 자리에 블록을 끼워 넣는다.
    한 달 넘은 블록(stale_age)은 뺀다 — stale에 목록을 주면 뺀 블록을 거기 담는다(집계 · 요약 줄용)."""
    out = []
    for it in items:
        for e in split_item(it):
            if stale_age(e) is not None:
                if stale is not None:
                    stale.append(e)
                continue
            out.append(e)
    return out
