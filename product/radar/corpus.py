"""재검토에 코퍼스 검색을 잇는다 (HYO-263) — 새 검색 방식은 없다.

검색(BM25) · grep은 radar.py `snapshot search|grep`(HYO-201)이 그대로 한다 (RADAR_CORPUS = 얼린 주의 items.jsonl 경로들, os.pathsep로 이은 것).
여기는 그 둘레만 맡는다:

  select()          앱 revisit에 줄 코퍼스 주를 고른다 — 최근 8주(기본) · 환경 변수로 끄거나 늘리거나 줄인다. 어떤 입력에도 던지지 않는다
  label()           코퍼스에서 연 항목에 출처 유형(source_type_hint)을 붙인다 — radar.py는 코퍼스 항목에 None을 준다
  enforce()         판정 뒤 근거 규율 — HN · Reddit 글이 모델의 말 한마디로 1차 근거가 되지 못하게 코드가 막는다 (규율 1)
  fresh_served_log() 이번 실행에 연 URL만 근거로 인정 (INV-2)

왜 label · enforce가 필요한가: 코퍼스 항목에는 source_type이 없다. 검색이 켜지기 전에는 모델이 열 수 있는 것이 스냅숏 index.json(출처 유형이 적힌 것)뿐이었는데,
이제 HN · Reddit 글까지 열린다. 모델이 그 글을 official_doc이라 적어도 radar.py `decide`는 유형을 모델 말대로 받는다(R2는 「community 아닌 근거가 있나」만 본다).
"""

import json
import os
import re
import tempfile

WEEKS_ENV = "RADAR_REVISIT_CORPUS_WEEKS"   # 비움 = 최근 DEFAULT_WEEKS주(기본) / all = 입력 주까지 전부 / 0 · off = 끔 / N = 최근 N주
DEFAULT_WEEKS = 8
_WEEK = re.compile(r"\d{4}-W\d{2}")
_SCHEME = re.compile(r"^https?://")
COMMUNITY_SOURCES = ("hn", "reddit")       # 글 하나가 외부 주소를 가리키지만, 코퍼스에 있는 것은 그 글의 제목 · 본문이다
OFFICIAL_SOURCES = ("vendor", "osv", "python", "nodejs")   # 공식 보안 채널(osv · python · nodejs)과 벤더 피드

CORPUS_NOTE = "수집 때 얼린 항목이다 — 본문이 8000자에서 잘렸거나(페이지 변경이면 더해진 줄만) 페이지 전체가 아닐 수 있다. 여기에 없다고 '없다'고 판단하지 않는다"
COMMUNITY_NOTE = ("커뮤니티 글(HN · Reddit)의 제목 · 본문이다 — 글이 가리키는 주소의 페이지를 연 것이 아니다. 근거가 아니다. "
                  "글이 가리키는 1차 출처를 따로 열어야 한다")
NO_BODY = ("검색 코퍼스에는 이 페이지의 본문이 없다(수집이 페이지 전문을 따로 저장한다) — 연 것이 아니다. "
           "이것으로는 확인하지 못한 것으로 적는다")


def url_key(url):
    """radar.py cmd_snapshot과 같은 정규화 — scheme · 끝 / 뺀 것."""
    return _SCHEME.sub("", url or "").rstrip("/")


def _off(why):
    return [], f"코퍼스 검색 꺼짐 — {why}"


def _readable(path):
    """radar.py가 이 파일을 읽다 죽지 않을 모양인가 — 모든 줄이 JSON 객체이고 url · title · text가 글(또는 없음)이다.
    한 줄만 깨져도 검색 · 코퍼스 열기가 전부 radar.py 오류가 된다(그 판정들이 model_error로 센다)."""
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                it = json.loads(line)
                if not isinstance(it, dict) or any(not isinstance(it.get(k) or "", str) for k in ("url", "title", "text")):
                    return False
    except (OSError, ValueError):
        return False
    return True


def select(input_dir, setting=None):
    """→ (items.jsonl 경로 목록, 실행 요약 한 줄). 꺼지면 ([], 「코퍼스 검색 꺼짐 — 이유」) — 이유가 요약에 남는다.

    input_dir = revisit 입력 폴더 `<radar-snapshots>/revisit/<주>` (없으면 detect 입력 `…/detect/<주>`) — 이름이 주여야 한다.
    코퍼스 = `<radar-snapshots>/<주>/items.jsonl` 중 그 주까지. 입력 주의 것이 없어도(수집이 늦음) 앞 주들로 돈다 — 없다고 요약에 적는다.
    setting = 환경 변수 RADAR_REVISIT_CORPUS_WEEKS의 값. 못 읽는 값은 끈다(조용히 켜지 않는다).
    기본 = 최근 DEFAULT_WEEKS주 — 전부면 매주 쌓여 검색이 느려지고(8주 · 질의당 약 1.6초), 옛 가격 · 옛 버전 소식이 지금 정보처럼 섞인다 (2026-11-30)."""
    s = str(setting or "").strip().lower()
    n = DEFAULT_WEEKS
    if s in ("0", "off"):
        return _off(f"{WEEKS_ENV}={s}")
    if s == "all":
        n = None
    elif s:
        if not s.isdecimal():
            return _off(f"{WEEKS_ENV}={setting!r}을 못 읽었다 (all · 0 · 주 수)")
        n = int(s)
    try:
        norm = os.path.normpath(str(input_dir or ""))
        week = os.path.basename(norm)
        if not _WEEK.fullmatch(week):
            return _off(f"입력 폴더 이름이 주(YYYY-Www)가 아니다 ({norm})")
        root = os.path.dirname(os.path.dirname(norm))
        have = sorted(w for w in os.listdir(root) if _WEEK.fullmatch(w) and w <= week and os.path.isfile(os.path.join(root, w, "items.jsonl")))
    except (OSError, ValueError) as e:
        return _off(f"코퍼스 폴더를 못 읽었다 ({type(e).__name__})")
    if not have:
        return _off(f"{week}까지 얼린 주(<주>/items.jsonl)가 없다")
    pick = have[-n:] if n else have
    paths, weeks, bad = [], [], []
    for w in pick:
        p = os.path.join(root, w, "items.jsonl")
        if _readable(p):
            paths.append(p)
            weeks.append(w)
        else:
            bad.append(w)
    if not paths:
        return _off(f"읽을 수 있는 얼린 주가 없다 (못 읽음 {', '.join(bad)})")
    line = f"코퍼스 검색 {len(weeks)}주 ({weeks[0]}" + (f" ~ {weeks[-1]})" if len(weeks) > 1 else ")")
    if week not in have:
        line += f" · 입력 주 {week}의 코퍼스는 아직 없다"
    if bad:
        line += f" · 못 읽어 뺀 주 {', '.join(bad)}"
    return paths, line


# ── 코퍼스 항목의 출처 유형 ───────────────────────────────────────────

def source_type(source, item_id):
    """코퍼스 항목 → source_type. pipeline.detect_feed의 매핑과 같다(HN · Reddit = community, vendor = 공식 문서 · 릴리스, huggingface = repo · paper).
    모르는 출처는 community — 애매하면 community (R2)."""
    source, item_id = str(source or ""), str(item_id or "")
    if source in COMMUNITY_SOURCES:
        return "community"
    if item_id.startswith("github-release:"):
        return "release_note"
    if source == "huggingface":
        return "paper" if item_id.startswith("hf-paper:") else "repo"
    if source == "github":
        return "repo"
    return "official_doc" if source in OFFICIAL_SOURCES else "community"


_CACHE = {}


def items(env):
    """RADAR_CORPUS → {url_key: {source_type, empty_body}} — radar.py load_corpus와 같은 규칙(같은 URL은 뒤 파일 · 뒤 줄이 이긴다).
    다 읽지 않는 칸은 버린다. 파일이 바뀌지 않으면 프로세스 안에서 다시 읽지 않는다."""
    paths = [p for p in str((env or {}).get("RADAR_CORPUS") or "").split(os.pathsep) if p]
    try:
        stamp = tuple((p, (st := os.stat(p)).st_mtime_ns, st.st_size) for p in paths)
        if stamp not in _CACHE:
            out = {}
            for p in paths:
                with open(p, encoding="utf-8") as f:
                    for line in f:
                        if not line.strip():
                            continue
                        it = json.loads(line)
                        out[url_key(it.get("url"))] = {
                            "source_type": source_type(it.get("source"), it.get("id")),
                            "empty_body": not (it.get("text") or "").strip() and bool((it.get("meta") or {}).get("text_file"))}
            _CACHE.clear()
            _CACHE[stamp] = out
        return _CACHE[stamp]
    except (OSError, ValueError, AttributeError):   # 못 읽으면 모른다 — label은 community로, 어차피 radar.py도 이 파일을 못 읽는다
        return {}


def label(env, res):
    """snapshot fetch 결과 하나 → 코퍼스에서 열린 것이면 출처 유형 · 안내를 붙인다 (스냅숏 index에서 열린 것은 그대로).
    본문이 코퍼스에 없는 항목(벤더 페이지 — 전문은 pages/ 파일에 따로 있다)은 열린 것으로 치지 않는다: 모델이 빈 페이지로 not_met을 말하지 않게."""
    if not isinstance(res, dict) or res.get("from") != "corpus":
        return res
    it = items(env).get(url_key(res.get("url")))
    if it is not None and it["empty_body"]:
        return {"url": res.get("url"), "ok": False, "status": "body_not_in_corpus", "from": "corpus", "error": NO_BODY}
    st = (it or {}).get("source_type") or "community"
    head = {k: v for k, v in res.items() if k not in ("body", "source_type_hint")}
    return {**head, "source_type_hint": st, "corpus_note": COMMUNITY_NOTE if st == "community" else CORPUS_NOTE, "body": res.get("body")}


# ── 판정 뒤 근거 규율 ─────────────────────────────────────────────────

def _snapshot_urls(env):
    try:
        with open(os.path.join(env["RADAR_SNAPSHOT_DIR"], "index.json"), encoding="utf-8") as f:
            return {url_key(k) for k in json.load(f)}
    except (KeyError, OSError, ValueError, TypeError):
        return set()


def enforce(env, rows):
    """판정 줄들 → (고친 줄들, overrides). 코퍼스 검색이 켜진 revisit에서만 (꺼져 있으면 그대로).

    스냅숏 index에 없고 코퍼스에서만 열리는 community 항목(HN · Reddit · 모르는 출처)이 근거에 있으면:
    - source_type을 community로 되돌린다 → met은 radar.py R2가 undetermined로 내린다 (규칙은 스크립트 몫 — 규율 1)
    - R2는 not_met · numeric은 안 본다. 근거가 전부 그런 글이면 여기서 undetermined로 내린다 — 확인하지 못한 것이다 (R1). observed_value도 비운다"""
    if not (env or {}).get("RADAR_CORPUS"):
        return rows, []
    known, snap = items(env), _snapshot_urls(env)

    def comm(e):
        k = url_key(e.get("url"))
        return k not in snap and (known.get(k) or {}).get("source_type") == "community"
    out, held = [], []
    for row in rows:
        ev = [e for e in row.get("evidence") or [] if isinstance(e, dict)]
        hit = [e for e in ev if comm(e)]
        if not hit:
            out.append(row)
            continue
        relabeled = [e["url"] for e in hit if e.get("source_type") != "community"]
        row = {**row, "evidence": [{**e, "source_type": "community"} if comm(e) else e for e in row.get("evidence") or []]}
        head = {"adr": row.get("adr"), "condition_id": row.get("condition_id")}
        if relabeled:
            held.append({**head, "rule": "corpus_community", "action": "relabeled", "urls": relabeled})
        only = len(hit) == len(ev)
        if only and (row.get("result") == "not_met" or "observed_value" in row):
            held.append({**head, "rule": "corpus_community", "action": "undetermined", "from": row.get("result"), "urls": [e["url"] for e in hit]})
            row = {**{k: v for k, v in row.items() if k != "observed_value"}, "result": "undetermined",
                   "reason": "근거가 코퍼스의 커뮤니티 글뿐이다 — 1차 출처로 확인하지 못했다"}
        out.append(row)
    return out, held


def fresh_served_log(env):
    """이번 실행의 served 기록 파일(빈 것)을 만들어 경로를 돌려준다. radar.py decide의 INV-2(이번에 연 URL만 근거)는
    기록 파일이 없으면 꺼지고, 앱의 served.log는 지난 실행의 것이 쌓인다 — 검색이 URL을 보여 주게 되면서 검색 결과에서 본 URL이
    열지 않은 채 근거로 들어갈 길이 열린다. 실행마다 새 파일이면 열어 본 것만 근거가 된다."""
    try:
        fd, path = tempfile.mkstemp(prefix="radar-served-", suffix=".log", dir=(env or {}).get("TMPDIR") or None)
    except OSError:
        fd, path = tempfile.mkstemp(prefix="radar-served-", suffix=".log")
    os.close(fd)
    return path
