"""주간 운영 보고서 검사 (HYO-306 1단계, docs/design/role-ops.md §3). 코드 — 프롬프트가 아니다.

  python -m roles.ops.check_report <실행 루트>   — 실행 루트의 report.json · facts.json을 대 본다. 0 = 통과, 1 = 실패(사유 출력)

보고서가 facts.json에 없는 것을 말하지 못하게 한다. 하나라도 걸리면 보고서는 사람에게 가지 않는다.
  1. 형식 — 칸 · 형 · 열거값 · 다섯 항목(chain · source · detect · revisit · legal)이 한 번씩
  2. 출처 — 모든 줄의 `src`가 facts.sources에 있다 · 「사람이 볼 것」마다 출처 하나 이상
  3. 숫자 — 글 안의 모든 숫자가 **그 줄이 인용한 출처의** 사실에 있다(머리 한 줄 · 못 본 것은 사실 전체). 모델은 계산하지 않는다 — 차이는 facts.compare에 있다
  4. 이름 — 영문 낱말(단계 · 흐름 · 모델 이름 따위)은 facts에 나온 것만 · 경로(`/`가 든 말)는 facts에 그대로 있는 것만 · `seq N` · `run:N`은 facts의 실행 기록 번호만
  5. 누락 금지 — facts.flags 중 fault · gap은 「사람이 볼 것」의 flag_ids에 모두 있다 · 없는 flag_id를 쓰지 않는다 · fault · gap이 있으면 status가 「정상」이 아니다
"""
import json
import os
import re
import sys

SECTIONS = ("chain", "source", "detect", "revisit", "legal")
STATUS = ("정상", "볼 것 있음", "확인 못 함")
MUST = ("fault", "gap")
NUM = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?")
WORD = re.compile(r"[A-Za-z]{3,}")
PATHISH = re.compile(r"[~\w.\-가-힣]+(?:/[\w.\-가-힣]+)+")
SEQ = re.compile(r"(?:seq\s*#?\s*|run:)(\d+)", re.I)
EXTRA_WORDS = {"adr", "json", "seq", "url", "urls", "ops", "ok", "facts"}   # 보고서가 쓸 수 있는 일반 낱말 (facts에 없어도)


def num_values(text):
    return {float(t.replace(",", "")) for t in NUM.findall(text)}


def _walk(node, scope, buckets, words):
    """facts를 걸으며 (출처 집합, 숫자 집합)을 쌓는다. `src`가 있는 칸은 그 아래 전체가 그 출처의 사실이다."""
    if isinstance(node, dict):
        if "src" in node:
            s = node["src"]
            scope = {s} if isinstance(s, str) else set(s)
        for k, v in node.items():
            words.update(w.lower() for w in WORD.findall(str(k)))
            if k != "src":
                _walk(v, scope, buckets, words)
    elif isinstance(node, list):
        for v in node:
            _walk(v, scope, buckets, words)
    elif isinstance(node, bool) or node is None:
        pass
    elif isinstance(node, (int, float)):
        buckets.append((scope, {abs(float(node))}))   # 차이 -3은 글에서 「3」으로 나온다 (숫자 토큰은 부호가 없다)
    elif isinstance(node, str):
        words.update(w.lower() for w in WORD.findall(node))
        buckets.append((scope, num_values(node)))


def facts_index(facts):
    buckets, words = [], set()
    body = {k: v for k, v in facts.items() if k != "sources"}
    _walk(body, None, buckets, words)
    for k, v in (facts.get("sources") or {}).items():       # 출처 목록은 낱말 · 경로만 준다 — 숫자는 그 출처 칸의 사실에서만
        words.update(w.lower() for w in WORD.findall(k + " " + json.dumps(v, ensure_ascii=False)))
    free = set()   # 어느 줄이든 쓸 수 있는 숫자 — 주 이름 · 기간
    for key in ("week", "prev_week"):
        free |= num_values(str(facts.get(key) or ""))
    allnums = {x for _, n in buckets for x in n}
    blob = json.dumps(facts, ensure_ascii=False)
    seqs = {int(m) for k in (facts.get("sources") or {}) for m in re.findall(r"^run:(\d+)$", k)}
    return {"buckets": buckets, "words": words | EXTRA_WORDS, "free": free, "all": allnums, "blob": blob, "seqs": seqs}


def _nums_for(ix, cited):
    out = set(ix["free"])
    for scope, n in ix["buckets"]:
        if scope and scope & cited:
            out |= n
    return out


def _check_text(label, text, cited, ix, errs):
    """글 하나 — 숫자 · 낱말 · 경로 · seq. cited가 None이면 사실 전체를 범위로 본다."""
    allowed = ix["all"] | ix["free"] if cited is None else _nums_for(ix, cited)
    for t in NUM.findall(text):
        if float(t.replace(",", "")) not in allowed:
            errs.append(f"{label}: 숫자 {t}가 " + ("facts에 없다" if cited is None else f"인용한 출처 {sorted(cited)}의 사실에 없다") + f" — {text[:60]!r}")
    for w in sorted({w.lower() for w in WORD.findall(text)} - ix["words"]):
        errs.append(f"{label}: 낱말 {w!r}가 facts에 없다 — {text[:60]!r}")
    for p in PATHISH.findall(text):
        p = p.strip(".")
        p = re.sub(r"(\.[A-Za-z0-9]{1,5})[가-힣]+$", r"\1", p)
        if (p.count("/") >= 2 or re.search(r"\.\w{1,5}$", p)) and p not in ix["blob"]:
            errs.append(f"{label}: 경로 {p!r}가 facts에 없다")
    for m in SEQ.findall(text):
        if int(m) not in ix["seqs"]:
            errs.append(f"{label}: 실행 기록 번호 {m}가 facts에 없다")


def _srcs(label, v, facts, errs, required=True):
    if not isinstance(v, list) or any(not isinstance(x, str) for x in v) or (required and not v):
        errs.append(f"{label}: src는 출처 id 목록(하나 이상)이어야 한다")
        return None
    bad = [x for x in v if x not in (facts.get("sources") or {})]
    if bad:
        errs.append(f"{label}: facts에 없는 출처 {bad}")
        return None
    return set(v)


def _str(label, v, errs):
    if not isinstance(v, str) or not v.strip():
        errs.append(f"{label}: 빈 글자")
        return None
    return v


def check_data(report, facts):
    errs = []
    if not isinstance(report, dict):
        return ["report.json이 매핑이 아니다"]
    ix = facts_index(facts)
    extra = set(report) - {"week", "status", "headline", "sections", "watch", "vs_prev", "unknown"}
    if extra:
        errs.append(f"모르는 칸: {sorted(extra)}")
    for k in ("week", "status", "headline", "sections", "watch", "vs_prev", "unknown"):
        if k not in report:
            errs.append(f"빠진 칸: {k}")
    if errs:
        return errs
    if report["week"] != facts.get("week"):
        errs.append(f"week {report['week']!r} ≠ facts {facts.get('week')!r}")
    if report["status"] not in STATUS:
        errs.append(f"status {report['status']!r}는 {STATUS} 중 하나여야 한다")
    h = _str("headline", report["headline"], errs)
    if h:
        if "\n" in h or len(h) > 200:
            errs.append("headline: 한 줄(200자 이하)이어야 한다")
        _check_text("headline", h, None, ix, errs)

    sections = report["sections"]
    if not isinstance(sections, list) or [s.get("key") if isinstance(s, dict) else None for s in sections] != list(SECTIONS):
        errs.append(f"sections: {list(SECTIONS)} 다섯 항목이 이 순서로 한 번씩")
        sections = []
    for s in sections:
        lines = s.get("lines")
        if set(s) != {"key", "lines"} or not isinstance(lines, list) or not lines:
            errs.append(f"sections.{s.get('key')}: {{key, lines(하나 이상)}} 모양이어야 한다")
            continue
        for i, ln in enumerate(lines):
            lab = f"sections.{s['key']}[{i}]"
            if not isinstance(ln, dict) or set(ln) != {"text", "src"}:
                errs.append(f"{lab}: {{text, src}} 모양이어야 한다")
                continue
            cited, t = _srcs(lab, ln["src"], facts, errs), _str(lab, ln["text"], errs)
            if cited is not None and t:
                _check_text(lab, t, cited, ix, errs)

    covered = set()
    flags = {x["id"]: x for x in facts.get("flags") or []}
    watch = report["watch"]
    if not isinstance(watch, list):
        errs.append("watch: 목록이어야 한다")
        watch = []
    for i, w in enumerate(watch):
        lab = f"watch[{i}]"
        if not isinstance(w, dict) or set(w) != {"what", "why", "src", "flag_ids"}:
            errs.append(f"{lab}: {{what, why, src, flag_ids}} 모양이어야 한다")
            continue
        cited = _srcs(lab, w["src"], facts, errs)
        for key in ("what", "why"):
            t = _str(f"{lab}.{key}", w[key], errs)
            if t and cited is not None:
                _check_text(f"{lab}.{key}", t, cited, ix, errs)
        if not isinstance(w["flag_ids"], list) or any(not isinstance(x, str) for x in w["flag_ids"]):
            errs.append(f"{lab}: flag_ids는 글자 목록")
            continue
        for fid in w["flag_ids"]:
            if fid not in flags:
                errs.append(f"{lab}: facts.flags에 없는 flag_id {fid!r}")
            else:
                covered.add(fid)
    for fid, fl in flags.items():
        if fl["level"] in MUST and fid not in covered:
            errs.append(f"「사람이 볼 것」에서 빠졌다: {fid} ({fl['level']}) — {fl['text'][:70]}")
    if report["status"] == "정상" and any(x["level"] in MUST for x in flags.values()):
        errs.append("status 「정상」인데 fault · gap 깃발이 있다")

    vs = report["vs_prev"]
    if not isinstance(vs, list):
        errs.append("vs_prev: 목록이어야 한다")
        vs = []
    for i, ln in enumerate(vs):
        lab = f"vs_prev[{i}]"
        if not isinstance(ln, dict) or set(ln) != {"text", "src"}:
            errs.append(f"{lab}: {{text, src}} 모양이어야 한다")
            continue
        cited, t = _srcs(lab, ln["src"], facts, errs), _str(lab, ln["text"], errs)
        if cited is not None and t:
            _check_text(lab, t, cited, ix, errs)
    unk = report["unknown"]
    if not isinstance(unk, list) or any(not isinstance(x, str) for x in unk):
        errs.append("unknown: 글자 목록이어야 한다")
    else:
        for i, t in enumerate(unk):
            _check_text(f"unknown[{i}]", t, None, ix, errs)
    return errs


def check(root):
    """실행 루트(report.json · facts.json) → 오류 목록 — roles/policy.py의 검사 자리."""
    try:
        facts = json.load(open(os.path.join(root, "facts.json"), encoding="utf-8"))
        report = json.load(open(os.path.join(root, "report.json"), encoding="utf-8"))
    except (OSError, ValueError) as e:
        return [f"report.json · facts.json 읽기 실패: {e}"]
    return check_data(report, facts)


if __name__ == "__main__":
    e = check(sys.argv[1])
    for x in e:
        print("FAIL", x)
    print("통과" if not e else f"실패 {len(e)}건")
    sys.exit(1 if e else 0)
