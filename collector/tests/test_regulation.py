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


def test_article_not_yet_in_force_is_not_missing():
    """시행 예정 판에서 새로 생기는 조문은 missing_article이 아니라 upcoming_new (2027-03-09 개인정보 보호법 제28조의12)."""
    watch = {"laws": [{"name": "의료기기법", "articles": ["2", "6의2", "99"]}]}
    c = FakeClient(
        current=[v("의료기기법", "291321", "20261020")],
        upcoming=[v("의료기기법", "289781", "20270316")],
        texts={("291321", "20261020"): {"2": "A"},
               ("289781", "20270316"): {"2": "A", "6의2": "신설"}})
    snap = laws.snapshot(watch, c, TODAY)
    sig = [(s["kind"], s.get("article") or tuple(s.get("articles", []))) for s in laws.diff(None, snap, TODAY)]
    assert sig == [("missing_article", "99"), ("upcoming_new", ("6의2",))], sig
    snap["signals"] = laws.diff(None, snap, TODAY)
    assert any("감시 조문 제6조의2 바뀜" in line for line in laws.summary_lines(snap)), laws.summary_lines(snap)


def test_newly_watched_article_in_known_version_signals_once():
    """감시 목록에 조문을 더하면, 지난 주에 본 판이어도 새 조문의 예정 변경을 한 번 알린다 (2026-12-08 개인정보 보호법 제37조의2)."""
    prev = laws.snapshot(WATCH, week1_client(), TODAY)          # 2 · 6 감시 — 12/10 판에서 제2조만 바뀜
    prev["signals"] = laws.diff(None, prev, TODAY)
    watch2 = {"laws": [{"name": "의료기기법", "articles": ["2", "6", "7"]}]}
    c2 = week1_client()
    c2._texts[("291321", "20261020")]["7"] = "제7조 옛"
    c2._texts[("286715", "20261210")]["7"] = "제7조 새"           # 같은 12/10 판에서 제7조도 바뀐다
    c2._texts[("289781", "20270316")]["7"] = "제7조 새"
    cur = laws.snapshot(watch2, c2, TODAY)
    new = [s for s in laws.diff(prev, cur, TODAY) if s["kind"] == "upcoming_new"]
    assert [(s["effective"], s["articles"], s["baseline"]) for s in new] == [("20261210", ["7"], True)], new
    # 그다음 주엔 다시 알리지 않는다
    assert not [s for s in laws.diff(cur, cur, TODAY) if s["kind"] == "upcoming_new"]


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


# --- boards.py (HYO-292) ---

from collector.regulation import boards  # noqa: E402


def privacy_row(pid, title, date):
    return (f'<tr><td class="ac oneMobileHide">1</td><td class="al oneColTitle "><a href="#" onclick="$bbs.view(\'{pid}\','
            f'\'/front/bbs/bbsView.do?bbsNo=BBSMSTR_000000000049\', \'listForm\');return false;" class="" >'
            f'<span class="qmaText ellipsis">{title}</span></a></td><td class="ac">관리자</td><td class="ac oneMobileHide">{date}</td></tr>')


def privacy_view(*names):
    return "".join(f'<li><a href="/cmm/fms/FileDown.do?token={i:064x}" target="down_hidden_frame"><i class="icon-clip"></i> {n}</a></li>'
                   for i, n in enumerate(names, 1))


def mfds_row(seq, title, date):
    return (f'<li><div class="center_column"><a href="./view.do?seq={seq}&amp;page=1" class="title" title="{title} 자세히보기"> {title}\n</a>'
            f'</div><div class="right_column">{date}</div></li>')


def mfds_view(seq, *names):
    return "".join(f'<li><div class="bbs_file_cont">\n<strong>{n}</strong>\n<a href="./down.do?brd_id=data0011&amp;seq={seq}&amp;data_tp=A&amp;file_seq={i}" class="bbs_icon_filedown">다운받기</a>'
                   for i, n in enumerate(names, 1))


class FakeWeb:
    def __init__(self, routes):
        self.routes = dict(routes)
        self.calls = []

    def get(self, url):
        self.calls.append(url)
        r = self.routes.get(url)
        if r is None:
            return 404, b""
        st, body = r if isinstance(r, tuple) else (200, r)
        return st, body.encode() if isinstance(body, str) else body


P = "https://www.privacy.go.kr/front/bbs/"
PL = P + "bbsList.do?bbsNo=BBSMSTR_000000000049"
PV = P + "bbsView.do?bbsNo=BBSMSTR_000000000049&bbscttNo="
M = "https://www.mfds.go.kr/brd/m_1060/"
BW = {"boards": ["privacy.go.kr/guide"], "keywords": ["처리방침", "AI"]}


def privacy_web(title2="2026 개인정보 처리방침 작성지침", files2=("지침.pdf",), body2=b"%PDF-1"):
    rows = privacy_row("20919", "과징금 투자감경제도 안내서", "2026-09-14") + privacy_row("20885", title2, "2026-04-24")
    w = FakeWeb({PL: rows, PV + "20885": privacy_view(*files2)})
    for i, _ in enumerate(files2, 1):
        w.routes[f"https://www.privacy.go.kr/cmm/fms/FileDown.do?token={i:064x}"] = body2
    return w


def test_board_parsers():
    a = boards.BOARDS["privacy.go.kr/guide"]
    rows = a.parse_list(privacy_row("20885", "2026 개인정보 처리방침 작성지침", "2026-04-24"))
    assert rows == [{"id": "20885", "title": "2026 개인정보 처리방침 작성지침", "date": "2026-04-24"}], rows
    f = a.parse_files(privacy_view("2026 개인정보 처리방침 작성지침.pdf"))
    assert f[0]["name"] == "2026 개인정보 처리방침 작성지침.pdf" and f[0]["url"].startswith("https://www.privacy.go.kr/cmm/fms/FileDown.do?token=")
    m = boards.BOARDS["mfds.go.kr/m_1060"]
    # 고정 공지가 일반 글과 같은 번호로 다시 나와도 한 번만
    rows = m.parse_list(mfds_row("16019", "집속형 가이드라인", "2026-11-30") + mfds_row("16039", "GMO 가이드라인", "2026-12-04")
                        + mfds_row("16019", "집속형 가이드라인", "2026-11-30"))
    assert [r["id"] for r in rows] == ["16019", "16039"], rows
    f = m.parse_files(mfds_view("15879", "거대언어모델(LLM) 기반 가이드라인.pdf"))
    assert f == [{"name": "거대언어모델(LLM) 기반 가이드라인.pdf", "url": M + "down.do?brd_id=data0011&seq=15879&data_tp=A&file_seq=1"}], f


def test_board_first_run_hits_only_and_no_view_for_misses():
    w = privacy_web()
    with tempfile.TemporaryDirectory() as d:
        snap = boards.snapshot(BW, w.get, TODAY, files_dir=d)
        sig = boards.diff(None, snap)
        assert [(s["kind"], s["id"], s["baseline"]) for s in sig] == [("board_new", "20885", True)], sig
        # 걸리지 않은 글(20919)은 상세를 받지 않는다
        assert PV + "20919" not in w.calls and PV + "20885" in w.calls
        f = snap["boards"]["privacy.go.kr/guide"]["posts"]["20885"]["files"][0]
        assert f["sha256"] and Path(f["path"]).read_bytes() == b"%PDF-1"


def test_board_changes_title_names_content():
    prev = boards.snapshot(BW, privacy_web().get, TODAY)
    # 받은 해시를 흉내 — 첫 주에 첨부를 받았다
    prev["boards"]["privacy.go.kr/guide"]["posts"]["20885"]["files"][0]["sha256"] = "aaa"
    later = TODAY + dt.timedelta(days=7)
    # 첨부만 갈아 끼우고 제목에 「_파일수정게시」 — privacy.go.kr의 방식
    w = privacy_web(title2="2026 개인정보 처리방침 작성지침_파일수정게시", body2=b"%PDF-2")
    with tempfile.TemporaryDirectory() as d:
        cur = boards.snapshot(BW, w.get, later, prev=prev, files_dir=d)
    s = boards.diff(prev, cur)
    assert [(x["kind"], x["what"]) for x in s] == [("board_changed", ["title", "file_content"])], s
    # 첨부 이름이 바뀜
    cur2 = boards.snapshot(BW, privacy_web(files2=("지침(수정).pdf",)).get, later, prev=prev)
    assert [x["what"] for x in boards.diff(prev, cur2)] == [["file_names"]]
    # 그대로면 신호 없음 · 지난 해시를 이어 둔다
    cur3 = boards.snapshot(BW, privacy_web().get, later, prev=prev)
    assert boards.diff(prev, cur3) == []
    assert cur3["boards"]["privacy.go.kr/guide"]["posts"]["20885"]["files"][0]["sha256"] == "aaa"


def test_board_paging_stops_when_covered():
    rows1 = mfds_row("16019", "고정 공지", "2026-06-01") + mfds_row("16039", "AI 가이드라인", "2026-12-04") + mfds_row("16030", "식품 표시", "2026-12-02")
    rows2 = mfds_row("16019", "고정 공지", "2026-06-01") + mfds_row("16029", "사례집", "2026-11-30") + mfds_row("16020", "옛 글", "2026-11-25")
    w = FakeWeb({M + "list.do": rows1, M + "list.do?page=2": rows2, M + "list.do?page=3": mfds_row("1", "x", "2026-11-01"),
                 M + "view.do?seq=16039": mfds_view("16039", "a.pdf")})
    snap = boards.snapshot({"boards": ["mfds.go.kr/m_1060"], "keywords": ["AI"]}, w.get, TODAY)
    posts = snap["boards"]["mfds.go.kr/m_1060"]["posts"]
    # 1쪽의 마지막 글(12-02)은 since(11-30)보다 뒤 → 2쪽까지. 2쪽 마지막(11-25)이 앞이라 멈춘다. 고정 공지는 한 번
    assert sorted(posts) == ["16019", "16020", "16029", "16030", "16039"], sorted(posts)
    assert M + "list.do?page=3" not in w.calls


def test_board_failures_are_counted():
    w = FakeWeb({PL: (503, "")})
    snap = boards.snapshot(BW, w.get, TODAY)
    assert snap["errors"] == [{"board": "privacy.go.kr/guide", "reason": "list_http_503 (page 1)"}]
    w = FakeWeb({PL: "<html>화면이 바뀜</html>"})
    assert boards.snapshot(BW, w.get, TODAY)["errors"][0]["reason"].startswith("list_parse_zero")
    snap = boards.snapshot({"boards": ["pipc.go.kr/x"]}, FakeWeb({}).get, TODAY)
    assert snap["errors"][0]["reason"].startswith("unknown_board")
    # 2쪽에서 실패하면 1쪽 글은 남기고 실패도 적는다
    rows1 = mfds_row("16039", "AI", "2026-12-04")
    w = FakeWeb({M + "list.do": rows1, M + "list.do?page=2": (500, ""), M + "view.do?seq=16039": mfds_view("16039", "a.pdf")})
    snap = boards.snapshot({"boards": ["mfds.go.kr/m_1060"], "keywords": ["AI"]}, w.get, TODAY)
    assert "16039" in snap["boards"]["mfds.go.kr/m_1060"]["posts"] and "앞 쪽까지만" in snap["errors"][0]["reason"]


# --- run.py (주간 사슬 규제 단계, HYO-294) ---

from collector.regulation import run as reg_run  # noqa: E402


def test_run_targets_prev_and_index():
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        watch = d / "adr" / "regulation"
        for t in ("mm", "other"):
            (watch / t).mkdir(parents=True)
            (watch / t / "watch.yaml").write_text("laws: []\n", encoding="utf-8")
        (watch / "notes").mkdir()                                  # watch.yaml 없는 폴더는 대상이 아니다
        snaps = d / "radar-snapshots"
        for w in ("2026-W48", "2026-W49", "2026-W51"):
            (snaps / "regulation" / w / "mm").mkdir(parents=True)
        (snaps / "regulation" / "2026-W48" / "mm" / "laws.json").write_text("{}", encoding="utf-8")
        (snaps / "regulation" / "2026-W49" / "mm" / "boards.json").write_text("{}", encoding="utf-8")
        seen = []

        def fake(kind, rc):
            def main(argv):
                seen.append((kind, argv))
                Path(argv[argv.index("--out") + 1]).write_text("{}", encoding="utf-8")
                print(f"{kind} 한 줄")
                if rc == "boom":
                    raise RuntimeError("죽음")
                return rc
            return main

        rc, index = reg_run.run(watch, snaps, "2026-W50", mains={"laws": fake("laws", 0), "boards": fake("boards", "boom")})
        assert rc == 1 and sorted(index["targets"]) == ["mm", "other"], index
        mm = index["targets"]["mm"]
        # 앞 주는 종류마다 따로 · 이 주보다 앞선 것만(W51은 무시)
        assert mm["laws"]["prev"] == "2026-W48/mm/laws.json" and mm["boards"]["prev"] == "2026-W49/mm/boards.json", mm
        assert index["targets"]["other"]["laws"]["prev"] is None
        assert mm["laws"]["lines"] == ["laws 한 줄"] and mm["boards"]["rc"] == 1 and "죽음" in mm["boards"]["lines"][-1], mm
        assert (snaps / "regulation" / "2026-W50" / "index.json").exists()
        assert (snaps / "regulation" / "2026-W50" / "mm" / "laws.json").exists()
        assert len(seen) == 4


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
