"""국가법령정보 Open API(DRF) 클라이언트 — 시행일 기준 판 목록과 조문 텍스트 (HYO-291).

- 키(OC)는 `LAW_OC`(os.environ → .env, `collector/envfile.py`). 요청 주소에 들어가므로 **오류 · 로그 어디에도 주소를 남기지 않는다**
- 판은 `target=eflaw`(시행일 법령)로 고른다 — `nw=3` 지금 시행 중 · `nw=2` 시행 예정. `target=law`는 가장 최근 공포판을 주어
  아직 시행 전인 조항이 섞인다(2026-12-08 의료기기법 MST 291321이 「시행 2027-10-21」로 찍혔다)
- 본문은 `lawService.do?target=eflaw&MST=…&efYd=<시행일>` — 그 날짜에 시행되는 조문
"""
import hashlib
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = "https://www.law.go.kr/DRF/"
UA = "decision-radar-collector/0.1"   # 개인 식별 정보 없는 일반 이름 (collector/fetch.py와 같다)
WHICH = {"current": "3", "upcoming": "2"}
TEXT_KEYS = ("조문내용", "항내용", "호내용", "목내용")


class DRFError(Exception):
    """받기 실패 — 0건이 아니라 실패로 센다. 메시지에 키 · 주소를 넣지 않는다."""


def _urlopen(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


def article_key(unit):
    """조문번호 + 가지번호 → 「23」 · 「28의8」."""
    no = str(unit.get("조문번호", "")).strip()
    branch = str(unit.get("조문가지번호") or "").strip()
    return f"{no}의{branch}" if branch else no


def article_text(unit):
    """조문내용 · 항 · 호 · 목의 본문만 문서 순서대로 줄로 잇는다 — 번호 칸(항번호 등)은 본문 줄과 겹치므로 뺀다.

    조문내용(「제2조(정의) …」)을 맨 앞에 둔다 — API JSON은 「항」 키가 조문내용보다 먼저 오기도 한다.
    """
    head = unit.get("조문내용")
    out = [head.strip()] if isinstance(head, str) and head.strip() else []

    def walk(x, top=False):
        if isinstance(x, dict):
            for k, v in x.items():
                if top and k == "조문내용":
                    continue
                if k in TEXT_KEYS:
                    for s in (v if isinstance(v, list) else [v]):
                        if isinstance(s, str) and s.strip():
                            out.append(s.strip())
                elif isinstance(v, (dict, list)):
                    walk(v)
        elif isinstance(x, list):
            for i in x:
                walk(i)

    walk(unit, top=True)
    return "\n".join(out)


def text_hash(text):
    """공백 · 줄바꿈만 무시한 sha256 — API가 줄을 다르게 나눠도 같은 조문은 같은 해시."""
    return hashlib.sha256(re.sub(r"\s+", "", text).encode("utf-8")).hexdigest()


class DRF:
    def __init__(self, oc, urlopen=_urlopen, interval=1.0, sleep=time.sleep):
        if not oc:
            raise DRFError("no_key: LAW_OC가 없다 (.env)")
        self._oc = oc
        self._urlopen = urlopen
        self._interval = interval
        self._sleep = sleep
        self._last = None
        self.calls = 0

    def _call(self, path, **q):
        if self._last is not None and self._interval:
            gap = self._interval - (time.monotonic() - self._last)
            if gap > 0:
                self._sleep(gap)
        self._last = time.monotonic()
        self.calls += 1
        url = BASE + path + "?" + urllib.parse.urlencode({"OC": self._oc, "type": "JSON", **q})
        what = f"{path} target={q.get('target')}"
        try:
            body = self._urlopen(url)
        except urllib.error.HTTPError as e:
            raise DRFError(f"http_{e.code}: {what}") from None
        except (urllib.error.URLError, OSError) as e:
            raise DRFError(f"network: {what}: {type(e).__name__}") from None
        text = body.decode("utf-8", "replace") if isinstance(body, bytes) else body
        try:
            data = json.loads(text)
        except ValueError:
            # 키 검증 실패 등은 JSON이 아닌 안내문으로 온다 — 앞부분만, 키는 지운다
            raise DRFError(f"not_json: {what}: {text[:80].replace(self._oc, '<OC>')!r}") from None
        return data

    def versions(self, name, which):
        """이름이 정확히 같은 법령의 판 목록. which = current(지금 시행 중) | upcoming(시행 예정)."""
        d = self._call("lawSearch.do", target="eflaw", query=name, nw=WHICH[which], display="100")
        hits = (d.get("LawSearch") or {}).get("law") or []
        hits = hits if isinstance(hits, list) else [hits]
        seen, out = set(), []
        for h in hits:
            if h.get("법령명한글") != name:
                continue
            v = {"name": name, "mst": str(h.get("법령일련번호")), "effective": str(h.get("시행일자")),
                 "promulgated": str(h.get("공포일자")), "status": h.get("현행연혁코드"), "kind": h.get("제개정구분명")}
            k = (v["mst"], v["effective"])
            if k not in seen:
                seen.add(k)
                out.append(v)
        return out

    def articles(self, mst, effective, wanted):
        """그 판 · 그 시행일에 시행되는 조문들. wanted에 없는 조문은 뺀다(비면 전부). 없는 조문은 missing."""
        d = self._call("lawService.do", target="eflaw", MST=mst, efYd=effective)
        body = d.get("법령")
        if not isinstance(body, dict):
            raise DRFError(f"no_body: lawService target=eflaw MST={mst} efYd={effective}")
        units = (body.get("조문") or {}).get("조문단위") or []
        units = units if isinstance(units, list) else [units]
        got = {}
        for u in units:
            if u.get("조문여부") != "조문":
                continue
            k = article_key(u)
            if wanted and k not in wanted:
                continue
            text = article_text(u)
            got[k] = {"title": u.get("조문제목"), "text": text, "hash": text_hash(text),
                      "effective": u.get("조문시행일자"), "changed_flag": u.get("조문변경여부")}
        for k in wanted or []:
            got.setdefault(k, {"missing": True})
        return got
