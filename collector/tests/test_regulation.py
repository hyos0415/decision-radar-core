"""규제 원문 받기 오프라인 테스트 — 가짜 DRF 응답 · 가짜 클라이언트 (HYO-291).

  python collector/tests/test_regulation.py
"""
import datetime as dt
import json
import sys
import tempfile
import traceback
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from collector.regulation import laws  # noqa: E402
from collector.regulation.drf import DRF, DRFError, article_key, article_text, text_hash  # noqa: E402

OC = "secret-oc-1234"
TODAY = dt.date(2026, 12, 8)


def unit(no, content, items=(), branch=None, kind="조문", title="정의"):
    u = {"조문번호": no, "조문여부": kind, "조문제목": title, "조문내용": content, "조문시행일자": "20261020", "조문변경여부": "N"}
    if branch:
        u["조문가지번호"] = branch
    if items:
        u["항"] = [{"항번호": "①", "항내용": t, "호": [{"호번호": "1.", "호내용": "1. 하위 호"}]} for t in items]
    return u


def law_body(units):
    return {"법령": {"기본정보": {"시행일자": "20261020"}, "조문": {"조문단위": units}}}


def fake_urlopen(routes, seen):
    """URL의 target · nw · MST로 고른 응답을 JSON 바이트로. 들어온 URL은 seen에."""
    def _open(url):
        seen.append(url)
        for key, resp in routes:
            if all(part in url for part in key):
                if isinstance(resp, Exception):
                    raise resp
                return resp if isinstance(resp, bytes) else json.dumps(resp, ensure_ascii=False).encode()
        raise AssertionError(f"route 없음: {url}")
    return _open


# --- drf.py ---

def test_article_key_and_text():
    assert article_key({"조문번호": "28", "조문가지번호": "8"}) == "28의8"
    assert article_key({"조문번호": "23"}) == "23"
    u = unit("23", "제23조(민감정보) 본문", items=["① 첫 항"])
    t = article_text(u)
    # 본문 · 항 · 호 순서, 번호 칸(항번호 「①」 · 호번호 「1.」)은 따로 줄이 되지 않는다
    assert t.splitlines() == ["제23조(민감정보) 본문", "① 첫 항", "1. 하위 호"], t
    # API JSON에서 「항」이 조문내용보다 먼저 와도 본문 줄이 맨 앞 (2026-12-08 실제 응답)
    flipped = {"항": u["항"], "조문번호": "23", "조문여부": "조문", "조문내용": "제23조(민감정보) 본문"}
    assert article_text(flipped).splitlines()[0] == "제23조(민감정보) 본문"


def test_text_hash_ignores_whitespace_only():
    assert text_hash("가 나\n다") == text_hash("가나다")
    assert text_hash("가나다") != text_hash("가나라")
    # 기호가 바뀌면 다른 해시 — 따옴표를 같게 보지 않는다(인용 정본은 API 글자 그대로)
    assert text_hash('"가"') != text_hash("“가”")


def test_versions_exact_name_and_dedupe():
    seen = []
    hits = {"LawSearch": {"law": [
        {"법령명한글": "의료기기법", "법령일련번호": 291321, "시행일자": "20271231", "공포일자": "20261020", "현행연혁코드": "시행예정"},
        {"법령명한글": "의료기기법", "법령일련번호": 291321, "시행일자": "20271231", "공포일자": "20261020", "현행연혁코드": "시행예정"},
        {"법령명한글": "의료기기법 시행령", "법령일련번호": 1, "시행일자": "20270101", "공포일자": "20261020"},
        {"법령명한글": "의료기기법", "법령일련번호": 286715, "시행일자": "20261210", "공포일자": "20260609", "현행연혁코드": "시행예정"},
    ]}}
    d = DRF(OC, urlopen=fake_urlopen([(("nw=2",), hits)], seen), interval=0)
    v = d.versions("의료기기법", "upcoming")
    assert [(x["mst"], x["effective"]) for x in v] == [("291321", "20271231"), ("286715", "20261210")], v
    assert "target=eflaw" in seen[0] and "nw=2" in seen[0]
    # 하나만 올 때(dict)도 받는다
    one = {"LawSearch": {"law": {"법령명한글": "의료기기법", "법령일련번호": 291321, "시행일자": "20261020", "공포일자": "20261020", "현행연혁코드": "현행"}}}
    d2 = DRF(OC, urlopen=fake_urlopen([(("nw=3",), one)], []), interval=0)
    assert d2.versions("의료기기법", "current")[0]["status"] == "현행"


def test_articles_filters_and_missing():
    body = law_body([unit("1", "제1조(목적)"), unit("2", "제2조(정의)"), unit("28", "제28조의8(국외 이전)", branch="8"),
                     {"조문번호": "3", "조문여부": "전문", "조문내용": "제2장 개인정보의 처리"}])
    seen = []
    d = DRF(OC, urlopen=fake_urlopen([(("lawService.do", "MST=283839", "efYd=20260911"), body)], seen), interval=0)
    a = d.articles("283839", "20260911", ["2", "28의8", "99"])
    assert set(a) == {"2", "28의8", "99"}, a
    assert a["99"] == {"missing": True}
    assert a["2"]["text"] == "제2조(정의)" and a["2"]["effective"] == "20261020"
    assert "target=eflaw" in seen[0]


def test_errors_never_carry_the_key():
    # 키 검증 실패는 JSON이 아닌 안내문 — 안내문이 키를 되돌려 줘도 메시지에서 지운다
    msg = f"사용자 정보 검증에 실패하였습니다. OC={OC}".encode()
    d = DRF(OC, urlopen=fake_urlopen([(("lawSearch.do",), msg)], []), interval=0)
    try:
        d.versions("개인정보 보호법", "current")
        raise AssertionError("실패해야 한다")
    except DRFError as e:
        assert OC not in str(e) and "not_json" in str(e), str(e)
    url_with_key = f"https://www.law.go.kr/DRF/lawSearch.do?OC={OC}"
    for exc in (urllib.error.HTTPError(url_with_key, 500, "err", {}, None), urllib.error.URLError(f"down {url_with_key}")):
        d = DRF(OC, urlopen=fake_urlopen([(("lawSearch.do",), exc)], []), interval=0)
        try:
            d.versions("개인정보 보호법", "current")
            raise AssertionError("실패해야 한다")
        except DRFError as e:
            assert OC not in str(e) and "lawSearch.do" in str(e), str(e)
    try:
        DRF("")
        raise AssertionError("키가 없으면 실패해야 한다")
    except DRFError as e:
        assert "no_key" in str(e)


# --- laws.py ---

class FakeClient:
    """판 목록 · 조문을 표로. articles는 (mst, effective)로 찾는다."""

    def __init__(self, current, upcoming, texts, fail=None):
        self._cur, self._up, self._texts, self._fail = current, upcoming, texts, fail or set()

    def versions(self, name, which):
        if name in self._fail:
            raise DRFError("http_500: lawSearch.do target=eflaw")
        return [v for v in (self._cur if which == "current" else self._up) if v["name"] == name]

    def articles(self, mst, effective, wanted):
        t = self._texts[(mst, effective)]
        return {k: ({"text": t[k], "hash": text_hash(t[k]), "effective": effective} if k in t else {"missing": True}) for k in wanted}


def v(name, mst, eff, prom="20260101"):
    return {"name": name, "mst": mst, "effective": eff, "promulgated": prom, "status": "", "kind": ""}


WATCH = {"laws": [{"name": "의료기기법", "articles": ["2", "6"]}]}


def week1_client():
    return FakeClient(
        current=[v("의료기기법", "291321", "20261020")],
        upcoming=[v("의료기기법", "286715", "20261210"), v("의료기기법", "289781", "20270316")],
        texts={("291321", "20261020"): {"2": "제2조 정의 A", "6": "제6조 허가"},
               ("286715", "20261210"): {"2": "제2조 정의 B", "6": "제6조 허가"},     # 제2조가 바뀐다 · 2일 뒤 시행
               ("289781", "20270316"): {"2": "제2조 정의 B", "6": "제6조 허가"}})    # 앞 판의 개정을 품을 뿐 — 신호 아님


def test_first_run_baseline_and_due():
    snap = laws.snapshot(WATCH, week1_client(), TODAY)
    assert not snap["errors"]
    sig = laws.diff(None, snap, TODAY)
    kinds = sorted((s["kind"], s.get("effective")) for s in sig)
    assert kinds == [("upcoming_due", "20261210"), ("upcoming_new", "20261210")], kinds
    new = next(s for s in sig if s["kind"] == "upcoming_new")
    assert new["baseline"] is True and new["articles"] == ["2"]
    # 감시 조문이 안 바뀌는 판(20270316)은 신호가 없다 · 얼린 파일엔 남는다
    ups = snap["laws"]["의료기기법"]["upcoming"]
    assert [u["effective"] for u in ups] == ["20261210", "20270316"] and ups[1]["changed"] == {}


def test_next_week_current_changed_and_no_repeat():
    prev = laws.snapshot(WATCH, week1_client(), TODAY)
    prev["signals"] = laws.diff(None, prev, TODAY)
    # 1주 뒤: 12/10 판이 시행돼 지금 판이 됐다
    later = dt.date(2026, 12, 15)
    c2 = FakeClient(
        current=[v("의료기기법", "286715", "20261210")],
        upcoming=[v("의료기기법", "289781", "20270316")],
        texts={("286715", "20261210"): {"2": "제2조 정의 B", "6": "제6조 허가"},
               ("289781", "20270316"): {"2": "제2조 정의 B", "6": "제6조 허가"}})
    cur = laws.snapshot(WATCH, c2, later)
    sig = laws.diff(prev, cur, later)
    assert [(s["kind"], s.get("article")) for s in sig] == [("current_changed", "2")], sig
    assert sig[0]["from"] == "20261020" and sig[0]["to"] == "20261210"
    # 같은 판을 다시 봐도 upcoming_new를 또 내지 않는다
    sig_again = laws.diff(cur, cur, later)
    assert sig_again == [], sig_again


def test_cumulative_versions_signal_once():
    """뒤 판은 앞 개정을 품는다 — 지금 판과 비교하면 같은 개정이 판마다 다시 나온다(2026-12-08 실제 실행에서 의료기기법 4번).
    같은 시행일 · 다른 공포판도 공포일 순으로 이어 본다."""
    c = FakeClient(
        current=[v("의료기기법", "291321", "20261020")],
        upcoming=[v("의료기기법", "291321", "20271231", "20261020"), v("의료기기법", "281933", "20271231", "20251230"),
                  v("의료기기법", "291321", "20271021", "20261020"), v("의료기기법", "289781", "20280101", "20270101")],
        texts={("291321", "20261020"): {"2": "A", "6": "x"},
               ("291321", "20271021"): {"2": "A+⑤", "6": "x"},      # 처음 바뀜
               ("281933", "20271231"): {"2": "A+⑤", "6": "x"},
               ("291321", "20271231"): {"2": "A+⑤", "6": "x"},
               ("289781", "20280101"): {"2": "A+⑤", "6": "y"}})     # 다른 조문이 바뀜
    snap = laws.snapshot(WATCH, c, TODAY)
    sig = [(s["kind"], s["effective"], tuple(s["articles"])) for s in laws.diff(None, snap, TODAY)]
    assert sig == [("upcoming_new", "20271021", ("2",)), ("upcoming_new", "20280101", ("6",))], sig


def test_whitespace_only_change_is_not_a_signal():
    prev = laws.snapshot(WATCH, week1_client(), TODAY)
    c2 = week1_client()
    c2._texts[("291321", "20261020")]["2"] = "제2조  정의\nA"
    cur = laws.snapshot(WATCH, c2, TODAY)
    assert not [s for s in laws.diff(prev, cur, TODAY) if s["kind"] == "current_changed"]


def test_missing_article_and_failure_counted():
    watch = {"laws": [{"name": "의료기기법", "articles": ["2", "99"]}, {"name": "없는법", "articles": ["1"]},
                      {"name": "고장법", "articles": ["1"]}]}
    c = week1_client()
    c._fail = {"고장법"}
    snap = laws.snapshot(watch, c, TODAY)
    snap["signals"] = laws.diff(None, snap, TODAY)
    assert {(s["kind"], s.get("article")) for s in snap["signals"] if s["kind"] == "missing_article"} == {("missing_article", "99")}
    reasons = {e["law"]: e["reason"] for e in snap["errors"]}
    assert reasons["없는법"].startswith("not_found") and reasons["고장법"].startswith("http_500"), reasons
    lines = laws.summary_lines(snap)
    assert any(line.startswith("받기 실패 · 고장법") for line in lines)


def test_cli_writes_snapshot_and_exit_codes():
    with tempfile.TemporaryDirectory() as d:
        w = Path(d) / "watch.yaml"
        w.write_text("laws:\n  - name: 의료기기법\n    articles: [2, 6]\n", encoding="utf-8")
        out = Path(d) / "laws.json"
        rc = laws.main(["--watch", str(w), "--out", str(out), "--today", "2026-12-08"], client=week1_client())
        snap = json.loads(out.read_text(encoding="utf-8"))
        assert rc == 0 and len(snap["signals"]) == 2, (rc, snap["signals"])
        # 다음 주: --prev로 지난 파일을 준다 — 같은 판이면 신호 없음(곧 시행은 날짜가 지나 빠진다)
        out2 = Path(d) / "laws2.json"
        rc2 = laws.main(["--watch", str(w), "--out", str(out2), "--prev", str(out), "--today", "2026-12-20"], client=week1_client())
        assert rc2 == 0 and json.loads(out2.read_text(encoding="utf-8"))["signals"] == []
        # 실패가 있으면 1
        bad = FakeClient([], [], {}, fail={"의료기기법"})
        rc3 = laws.main(["--watch", str(w), "--out", str(Path(d) / "bad.json"), "--today", "2026-12-08"], client=bad)
        assert rc3 == 1


def main():
    tests = [(n, f) for n, f in globals().items() if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print("ok  ", name)
        except Exception:
            failed += 1
            print("FAIL", name)
            traceback.print_exc()
    print(f"{len(tests) - failed}/{len(tests)}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
