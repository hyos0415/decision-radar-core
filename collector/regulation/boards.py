"""규제 게시판 — 목록 첫 쪽의 새 글 · 제목 바뀜 · 첨부 교체를 지난 주와 비교한다 (HYO-292, 설계 docs/design/regulation.md §5).

  python -m collector.regulation.boards --watch watch.yaml --out boards.json [--prev 지난주.json] [--files 첨부폴더]

- 게시판마다 어댑터(목록 주소 · 목록 파싱 · 글 주소 · 첨부 파싱). 같은 글은 **글 번호**로, 첨부는 **이름**으로 알아본다(주소의 token에 기대지 않는다)
- 신호는 제목이 감시 낱말(`keywords`)에 걸린 글만: `board_new`(새 글) · `board_changed`(제목 · 첨부 이름 · 첨부 내용이 바뀜 —
  privacy.go.kr은 첨부만 갈아 끼우고 제목 끝에 「_파일수정게시」를 붙인다)
- `--files`를 주면 걸린 글 중 새 글 · 바뀐 글의 첨부를 받아 sha256과 함께 둔다(메모 원문). 나머지는 이름만
- 목록을 못 받거나 0건으로 읽히면 0건이 아니라 **실패**(errors, 종료 코드 1). 봇 차단은 우회하지 않는다 — pipc.go.kr은 기본 요청을 막아 쓰지 않는다
"""
import argparse
import datetime as dt
import hashlib
import html
import json
import re
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class PrivacyGuide:
    """개인정보보호 포털(개인정보위 · KISA) 안내서 게시판."""
    base = "https://www.privacy.go.kr"
    bbs = "BBSMSTR_000000000049"
    max_pages = 1   # 쪽 넘기기는 폼 POST라 GET으로 안 된다. 첫 쪽 10건이 1년 넘게 덮는다(2026-12-08 기준 2025-07 \~ 2026-09)

    def list_url(self, page=1):
        return f"{self.base}/front/bbs/bbsList.do?bbsNo={self.bbs}"

    def view_url(self, pid):
        return f"{self.base}/front/bbs/bbsView.do?bbsNo={self.bbs}&bbscttNo={pid}"

    def parse_list(self, text):
        rows = re.findall(r"\$bbs\.view\('(\d+)'.*?qmaText ellipsis\">([^<]+)</span>.*?(20\d\d-\d\d-\d\d)", text, re.S)
        return [{"id": pid, "title": html.unescape(t).strip(), "date": d} for pid, t, d in rows]

    def parse_files(self, text):
        out = []
        for href, name in re.findall(r'href="(/cmm/fms/FileDown\.do\?token=[0-9a-f]+)"[^>]*>(?:\s*<[^>]+>)*\s*([^<]+?)\s*</a>', text):
            out.append({"name": html.unescape(name).strip(), "url": self.base + html.unescape(href)})
        return out


class MfdsBoard:
    """식약처 공무원지침서(m_1059) · 민원인안내서(m_1060). 한글 문서는 게시판이 숨기고 PDF만 보인다."""
    base = "https://www.mfds.go.kr"
    max_pages = 3   # 식품 · 의약품 글이 섞여 한 쪽(약 10건)이 닷새치뿐인 주가 있다(2026-11-30 \~ 12-04)

    def __init__(self, board):
        self.board = board

    def list_url(self, page=1):
        return f"{self.base}/brd/{self.board}/list.do" + (f"?page={page}" if page > 1 else "")

    def view_url(self, pid):
        return f"{self.base}/brd/{self.board}/view.do?seq={pid}"

    def parse_list(self, text):
        out, seen = [], set()
        # 공지(고정) 글과 일반 글이 같은 모양 — 글 번호로 겹침을 뺀다
        for pid, t, d in re.findall(r'href="\./view\.do\?seq=(\d+)[^"]*"[^>]*class="title"[^>]*>\s*([^<]+?)\s*</a>.*?class="right_column">\s*(20\d\d-\d\d-\d\d)', text, re.S):
            if pid not in seen:
                seen.add(pid)
                out.append({"id": pid, "title": html.unescape(t).strip(), "date": d})
        return out

    def parse_files(self, text):
        out = []
        for name, href in re.findall(r'class="bbs_file_cont">\s*<strong>([^<]+)</strong>\s*<a href="(\./down\.do\?[^"]+)"', text):
            out.append({"name": html.unescape(name).strip(), "url": f"{self.base}/brd/{self.board}/" + html.unescape(href)[2:]})
        return out


BOARDS = {
    "privacy.go.kr/guide": PrivacyGuide(),
    "mfds.go.kr/m_1059": MfdsBoard("m_1059"),
    "mfds.go.kr/m_1060": MfdsBoard("m_1060"),
}


def _hit(title, keywords):
    t = title.lower()
    return any(k.lower() in t for k in keywords)


def _safe(name):
    return re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name)[:150]


def snapshot(watch, get, today, prev=None, files_dir=None):
    """watch = {"boards": [...], "keywords": [...]} · get(url) -> (status, bytes)."""
    keywords = [str(k) for k in watch.get("keywords") or []]
    out = {"fetched": today.isoformat(), "boards": {}, "errors": []}
    for bid in watch.get("boards") or []:
        a = BOARDS.get(bid)
        if a is None:
            out["errors"].append({"board": bid, "reason": f"unknown_board: 어댑터 없음 ({', '.join(BOARDS)})"})
            continue
        # 지난 수집 이후(없으면 8일)가 다 덮일 때까지 쪽을 넘긴다 — 쪽의 마지막(가장 오래된) 글이 그보다 앞이면 멈춘다
        since = (prev or {}).get("fetched") or (today - dt.timedelta(days=8)).isoformat()
        posts, seen, fail = [], set(), None
        for page in range(1, a.max_pages + 1):
            st, body = get(a.list_url(page))
            if st != 200:
                fail = f"list_http_{st} (page {page})"
                break
            rows = a.parse_list(body.decode("utf-8", "replace"))
            if not rows:
                fail = f"list_parse_zero (page {page}): 목록을 0건으로 읽었다(화면이 바뀌었나)"
                break
            posts += [r for r in rows if r["id"] not in seen]   # 고정 공지는 쪽마다 다시 나온다
            seen.update(r["id"] for r in rows)
            if rows[-1]["date"] < since:
                break
        if fail and not posts:
            out["errors"].append({"board": bid, "reason": fail})
            continue
        if fail:
            out["errors"].append({"board": bid, "reason": fail + " — 앞 쪽까지만 봤다"})
        before = ((prev or {}).get("boards") or {}).get(bid, {}).get("posts", {})
        got = {}
        for p in posts:
            p["hit"] = _hit(p["title"], keywords)
            if not p["hit"]:
                # 낱말에 안 걸린 글은 신호가 없다 — 상세 · 첨부를 받지 않는다(사이트 부담)
                p["files"] = []
                got[p["id"]] = p
                continue
            vs, vb = get(a.view_url(p["id"]))
            if vs != 200:
                p["files"], p["files_error"] = before.get(p["id"], {}).get("files", []), f"view_http_{vs}"
            else:
                p["files"] = [{"name": f["name"]} for f in a.parse_files(vb.decode("utf-8", "replace"))]
                old = before.get(p["id"])
                is_new_or_changed = old is None or old.get("title") != p["title"] or \
                    sorted(f["name"] for f in old.get("files", [])) != sorted(f["name"] for f in p["files"])
                if files_dir and p["hit"] and is_new_or_changed:
                    for f, src in zip(p["files"], a.parse_files(vb.decode("utf-8", "replace"))):
                        fs, fb = get(src["url"])
                        if fs == 200 and fb:
                            dest = Path(files_dir) / _safe(bid) / p["id"] / _safe(f["name"])
                            dest.parent.mkdir(parents=True, exist_ok=True)
                            dest.write_bytes(fb)
                            f["sha256"], f["bytes"], f["path"] = hashlib.sha256(fb).hexdigest(), len(fb), str(dest)
                        else:
                            f["download_error"] = f"http_{fs}"
                elif old:
                    # 바뀌지 않은 글은 지난 주에 받은 해시를 이어 둔다(다음 주 비교용)
                    oldf = {x["name"]: x for x in old.get("files", [])}
                    for f in p["files"]:
                        for k in ("sha256", "bytes"):
                            if k in oldf.get(f["name"], {}):
                                f[k] = oldf[f["name"]][k]
            got[p["id"]] = p
        out["boards"][bid] = {"list_url": a.list_url(), "since": since, "posts": got}
    return out


def diff(prev, cur):
    sig = []
    for bid, b in cur["boards"].items():
        pb = ((prev or {}).get("boards") or {}).get(bid)
        baseline = pb is None
        before = (pb or {}).get("posts", {})
        for pid, p in b["posts"].items():
            if not p.get("hit"):
                continue
            old = before.get(pid)
            base = {"board": bid, "id": pid, "title": p["title"], "date": p["date"], "files": [f["name"] for f in p["files"]]}
            if old is None:
                sig.append({"kind": "board_new", **base, "baseline": baseline})
                continue
            what = []
            if old.get("title") != p["title"]:
                what.append("title")
            on = {f["name"]: f.get("sha256") for f in old.get("files", [])}
            nn = {f["name"]: f.get("sha256") for f in p["files"]}
            if sorted(on) != sorted(nn):
                what.append("file_names")
            elif any(on[k] and nn[k] and on[k] != nn[k] for k in nn):
                what.append("file_content")
            if what:
                sig.append({"kind": "board_changed", **base, "what": what, "old_title": old.get("title")})
    return sig


def summary_lines(snap):
    lines = []
    for s in snap["signals"]:
        tag = " (첫 실행 — 기준선)" if s.get("baseline") else ""
        if s["kind"] == "board_new":
            lines.append(f"새 글 · {s['board']} {s['date']} 「{s['title']}」{tag}")
        else:
            lines.append(f"바뀜({', '.join(s['what'])}) · {s['board']} 「{s['title']}」")
    for e in snap["errors"]:
        lines.append(f"받기 실패 · {e['board']}: {e['reason']}")
    return lines


def main(argv=None, get=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--watch", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--prev")
    ap.add_argument("--files", help="걸린 새 글 · 바뀐 글의 첨부를 받을 폴더")
    ap.add_argument("--today", help="YYYY-MM-DD (시험용)")
    a = ap.parse_args(argv)
    import yaml
    watch = yaml.safe_load(Path(a.watch).read_text(encoding="utf-8")) or {}
    today = dt.date.fromisoformat(a.today) if a.today else dt.date.today()
    prev = json.loads(Path(a.prev).read_text(encoding="utf-8")) if a.prev and Path(a.prev).exists() else None
    if get is None:
        from collector.fetch import Fetcher
        fetcher = Fetcher(min_interval={"www.privacy.go.kr": 1.5, "www.mfds.go.kr": 1.5})
        get = fetcher.get
    snap = snapshot(watch, get, today, prev=prev, files_dir=a.files)
    snap["signals"] = diff(prev, snap)
    Path(a.out).write_text(json.dumps(snap, ensure_ascii=False, indent=1), encoding="utf-8")
    n = sum(len(b["posts"]) for b in snap["boards"].values())
    hits = sum(1 for b in snap["boards"].values() for p in b["posts"].values() if p["hit"])
    print(f"게시판 {len(snap['boards'])} · 글 {n} · 낱말에 걸림 {hits} · 신호 {len(snap['signals'])} · 실패 {len(snap['errors'])}")
    for line in summary_lines(snap):
        print("  " + line)
    return 1 if snap["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
