"""찾은 사실 검사 (HYO-306 2단계 보강, docs/design/role-ops.md §8). 코드 — 프롬프트가 아니다.

  python -m roles.ops.check_facts <실행 루트>   — 실행 루트의 found.json을 lookups.json · web-log.jsonl · web/와 대 본다. 0 = 통과, 1 = 실패(사유 출력)

실행 루트: found.json(모델 출력) · lookups.json(입력 질문) · web-log.jsonl · web/<n>.txt(서버 `web_fetch_mcp.py`가 쓴 것 — 모델이 쓰지 않는다).
주 검사는 **인용 대조**다(check_proposals · 법무 check_memo와 같은 방식, 공백만 무시):
  1. 형식 — 칸 · 형 · `valid_until`이 YYYY-MM-DD
  2. lookup — 모든 lookup이 `facts` · `unresolved` 둘 중 **정확히 한 곳에 한 번** · 없는 lookup_id 금지 · 겹침 금지
  3. 출처 — `source_url`이 허용 도메인(정책 `roles/ops-lookup.yaml`의 web.allow_domains, https) 안이고, web-log에 **성공**으로 있다(url 또는 final_url). 열어 보지 않은 주소는 사실이 못 된다
  4. 인용 — `quote`(공백만 무시, 12자 이상)가 **그 주소의 저장 원문**(web/<n>.txt)에 글자 그대로 있다. 다른 주소의 원문에만 있으면 실패
  5. 유효 기간 — `valid_until`이 확인일 + 1일 ~ + 180일. 확인일 = 그 주소를 처음 성공으로 연 날(web-log의 at) — 모델이 쓰지 않는다
  6. 빈 칸 — subject · claim · reason이 비지 않았다 · claim 240자 이하
넣지 않은 것(알고 둔다): claim에는 헤지 없는 단정 규칙을 걸지 않는다 — 사실 문장이라서다. 인용이 claim을 **뒷받침하는지**(의미)는 검사하지 않는다 — 사람이 PR에서 본다.
"""
import datetime as dt
import json
import re
import sys
import urllib.parse
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import yaml  # noqa: E402

from roles.ops import web_fetch_mcp as web  # noqa: E402
from roles.ops.items import ItemErr, split as split_errs  # noqa: E402   (항목 오류 · 구조 오류 가르기 — HYO-306 #518)

POLICY = Path(__file__).resolve().parents[1] / "ops-lookup.yaml"
MIN_QUOTE = 12
MAX_DAYS = 180
MAX_CLAIM = 240
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def norm(s):
    return re.sub(r"\s+", "", s)


def norm_url(u):
    """비교용 — 소문자 host · 조각(#) 없음."""
    try:
        x = urllib.parse.urlsplit(u)
    except ValueError:
        return u
    return urllib.parse.urlunsplit((x.scheme.lower(), (x.hostname or "").lower() + (f":{x.port}" if x.port else ""), x.path or "/", x.query, ""))


def allow_domains():
    return web.parse_allow(",".join(yaml.safe_load(POLICY.read_text(encoding="utf-8"))["web"]["allow_domains"]))


def _read(p):
    try:
        return Path(p).read_text(encoding="utf-8")
    except OSError:
        return None


def web_log(root):
    """web-log.jsonl → 성공한 기록 [{n, url, final_url, at, ...}] (거절 · 실패는 뺀다)."""
    text = _read(Path(root) / "web-log.jsonl") or ""
    out = []
    for ln in text.splitlines():
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if isinstance(r, dict) and r.get("ok") is True and not r.get("refused") and isinstance(r.get("n"), int):
            out.append(r)
    return out


def opened(root, url):
    """그 주소를 성공으로 연 기록들(url 또는 final_url이 같은 것), 먼저 연 순."""
    u = norm_url(url)
    return [r for r in web_log(root) if u in (norm_url(r.get("url") or ""), norm_url(r.get("final_url") or "")) and not r.get("source_n")]


def checked_date(root, url):
    """확인일 = 그 주소를 처음 성공으로 연 날(YYYY-MM-DD). 코드가 정한다 — 모델이 쓰지 않는다. 없으면 None."""
    rs = opened(root, url)
    return str(rs[0]["at"])[:10] if rs else None


def check(root, allow=None, post=False):   # post: 항목을 내린 뒤 다시 볼 때 — 사실 쪽은 내린 뒤 출력도 같은 모양이라 다른 점이 없다
    """실행 루트 → 오류 목록 (빈 목록이면 통과)."""
    root = Path(root)
    allow = tuple(allow) if allow is not None else allow_domains()
    found_t, lk_t = _read(root / "found.json"), _read(root / "lookups.json")
    if found_t is None:
        return ["found.json이 없다"]
    if lk_t is None:
        return ["lookups.json이 없다 — 대 볼 질문이 없다"]
    try:
        found, lk = json.loads(found_t), json.loads(lk_t)
    except ValueError as e:
        return [f"JSON이 아니다: {e}"]
    if not isinstance(found, dict) or set(found) != {"facts", "unresolved"} or not isinstance(found["facts"], list) or not isinstance(found["unresolved"], list):
        return [f"형식: 칸이 facts · unresolved(목록)여야 한다 (지금 {sorted(found) if isinstance(found, dict) else type(found).__name__})"]
    want = {x["id"] for x in lk.get("lookups") or [] if isinstance(x, dict) and "id" in x}
    errs, seen = [], {}

    def take(lid, where):
        if lid not in want:
            errs.append(f"{where}: 없는 lookup_id {lid!r}")
        elif lid in seen:
            errs.append(f"{where}: lookup_id {lid!r}가 {seen[lid]}에도 있다 — 질문마다 정확히 한 곳이다")
        else:
            seen[lid] = where

    for i, f in enumerate(found["facts"]):
        w = f"facts[{i}]"
        E = lambda m, i=i: ItemErr(m, ("fact", i))   # noqa: E731   (사실 하나에 갇힌 오류 — 그 사실만 내린다)
        need = {"lookup_id", "subject", "claim", "source_url", "quote", "valid_until"}
        if not isinstance(f, dict) or set(f) != need or not all(isinstance(f[k], str) for k in need):
            errs.append(f"{w}: 칸이 {sorted(need)}(모두 글)이어야 한다")
            continue
        take(f["lookup_id"], w)
        if not f["subject"].strip() or not f["claim"].strip():
            errs.append(E(f"{w}: subject · claim이 비었다"))
        if len(f["claim"]) > MAX_CLAIM:
            errs.append(E(f"{w}: claim이 {len(f['claim'])}자 > {MAX_CLAIM}자 — 한 문장으로"))
        why, _ = web.check_url(f["source_url"], allow)
        if why:
            errs.append(E(f"{w}: source_url — {why}"))
        rs = opened(root, f["source_url"])
        if not rs:
            errs.append(E(f"{w}: source_url이 web-log에 성공으로 없다 — 열어 보지 않은 주소는 사실의 출처가 못 된다 ({f['source_url'][:80]})"))
        else:
            q = norm(f["quote"])
            if len(q) < MIN_QUOTE:
                errs.append(E(f"{w}: 인용이 너무 짧다({MIN_QUOTE}글자 미만)"))
            elif not any(q in norm(_read(root / "web" / f"{r['n']}.txt") or "") for r in rs):
                errs.append(E(f"{w}: 인용이 그 주소의 저장 원문에 없다 — {f['quote'][:60]!r}"))
            vu = f["valid_until"]
            if not DATE.match(vu):
                errs.append(E(f"{w}: valid_until이 YYYY-MM-DD가 아니다 ({vu!r})"))
            else:
                try:
                    d, c = dt.date.fromisoformat(vu), dt.date.fromisoformat(str(rs[0]["at"])[:10])
                except ValueError:
                    errs.append(E(f"{w}: valid_until · 확인일을 읽을 수 없다"))
                else:
                    if not (c + dt.timedelta(days=1) <= d <= c + dt.timedelta(days=MAX_DAYS)):
                        errs.append(E(f"{w}: valid_until {vu}이 확인일 {c} + 1일 ~ + {MAX_DAYS}일 밖이다"))
    for i, u in enumerate(found["unresolved"]):
        w = f"unresolved[{i}]"
        if not isinstance(u, dict) or set(u) != {"lookup_id", "reason"} or not all(isinstance(v, str) for v in u.values()):
            errs.append(f"{w}: 칸이 lookup_id · reason(글)이어야 한다")
            continue
        take(u["lookup_id"], w)
        if not u["reason"].strip():
            errs.append(f"{w}: reason이 비었다")
    for lid in sorted(want - set(seen)):
        errs.append(f"lookup 누락: {lid} — facts · unresolved 어디에도 없다")
    return errs


def check_items(root):
    """실행 루트 → (구조 · 안전 오류 [글], 항목 오류 {key: [글]}). 구조 · 안전 오류가 있으면 출력 전체를 버린다(예전과 같다). 항목 오류만 있으면 `apply_items`가 그 사실만 내린다(HYO-306 #518).
    항목 오류 = 사실 하나에 갇힌 오류 — 허용 안 된 주소 · web-log에 성공으로 없는 주소 · 인용이 짧다 · 인용이 저장 원문에 없다 · 유효 기간 모양 · 범위 밖 · claim 길이 · 빈 subject · claim.
    그 밖은 전부 구조다 — 형식 · 칸 · lookup_id 오류(없는 id · 겹침 · 누락) · unresolved 오류."""
    return split_errs(check(root))


def apply_items(output, items):
    """통과한 출력(구조 오류 없음) + 항목 오류 → (내린 뒤 출력, 정보). 흠 있는 사실은 facts에서 빼고 **unresolved로 옮긴다**(질문마다 정확히 한 곳 — 그래야 다시 검사가 통과한다).
    정보 {"downgraded": [], "dropped": [{index, error}]} (index는 원래 facts[] 번호)."""
    out = json.loads(json.dumps(output))
    bad = {k[1] for k in items if k[0] == "fact"}
    info = {"downgraded": [], "dropped": []}
    keep = []
    for i, f in enumerate(out["facts"]):
        if i in bad:
            err = " / ".join(items[("fact", i)])
            info["dropped"].append({"index": f"facts[{i}]", "error": err})
            out["unresolved"].append({"lookup_id": f["lookup_id"], "reason": f"검사 실패로 내림 — {err}"[:400]})
        else:
            keep.append(f)
    out["facts"] = keep
    return out, info


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print(__doc__.splitlines()[0])
        return 2
    errs = check(argv[0])
    for e in errs:
        print(e)
    print("통과" if not errs else f"실패 {len(errs)}건")
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
