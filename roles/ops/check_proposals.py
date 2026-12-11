"""진단 · 제안 검사 (HYO-306 2단계, docs/design/role-ops.md §7). 코드 — 프롬프트가 아니다.

  python -m roles.ops.check_proposals <실행 루트>   — 실행 루트의 proposals.json을 facts.json · evidence.json · evidence/와 대 본다. 0 = 통과, 1 = 실패(사유 출력)

주 검사는 **인용 대조**다(법무 check_memo 방식): 모든 `quote`가 그 `file`(증거 파일 또는 facts.json)에 글자 그대로 있어야 한다. 공백 · 줄바꿈 차이만 무시한다.
  1. 형식 — 칸 · 형 · 열거값(confidence · suggestion · rule · kind) · `week`가 facts와 같다
  2. 인용 — 모든 observed · reasons의 quote가 그 file에 있다(file은 evidence.json에 적힌 증거 또는 facts.json) · 너무 짧은 인용(6글자 미만)은 안 된다
  3. 깃발 — facts의 fault · gap 깃발마다 진단이 정확히 하나 · 없는 flag_id 금지 · 진단마다 observed 하나 이상
  4. 행동 — proposed의 kind가 행동 표(roles/ops/actions.py)에 있다 · target이 facts · 증거 어디엔가 나오는 이름이다
  5. 초안 — triage의 item이 evidence.json의 items에 있고 빠짐 · 겹침이 없다 · reject_candidate는 rule이 none이 아니고 reasons가 하나 이상 · keep은 rule이 none
  6. 단정 — hypothesis · detail에 단정 어휘(ASSERT)가 있으면 실패. 「원인은 ~이다」는 한 문장에 헤지(HEDGE)가 없을 때만
  7. 숫자 — hypothesis · detail의 두 자리 이상 숫자는 facts · 증거 어디엔가 있다
  8. 찾기 질문(lookups, HYO-306 2단계 보강) — 최대 5개 · 질문 120자 이하 · id 유일 · flag_id 또는 item_id 하나가 있는 깃발 · 초안을 가리킨다 · 키 모양 글자 없음 ·
     **D2에만 있는 낱말 금지**: 질문 · 이유에 있는 낱말(4자 이상 영숫자 · `._-`)이 D2 증거 파일(evidence-d2/)에 있고 D1 입력(facts.json · evidence/ 아래)에는 어디에도 없으면 실패한다.
     찾기 세션은 네트워크가 있으니 D2에서 온 말이 질문으로 밖에 나가면 안 된다 — 이유(오류 문구)에는 그 낱말을 쓰지 않는다(「D2에만 있는 낱말」이라고만)
  9. 모델이 쓰면 안 되는 것 — `d2` 칸(코드가 인용이 D2 파일에서 왔는지 보고 붙인다 · 3단계가 그 제안의 인용을 이슈 · PR에 싣지 않게) · `record_fact` 행동(찾기 세션의 통과한 사실에서 코드가 만든다)
  10. 이미 아는 사실(HYO-306 순서 2) — 인용이 `evidence/known-facts.json`의 **만료된 사실(expired)에서만** 맞으면 실패한다(유효한 사실은 근거로 쓸 수 있다). 유효 · 만료는 코드가 오늘 날짜로 나눈 것이다

넣지 않은 것(알고 둔다): 1단계의 영문 낱말 검사 — 첫 실제 실행 전에 멀쩡한 출력을 버릴 위험이 가장 큰 검사라, 진단은 인용 대조에 맡긴다.
검사하지 않는 것: 인용이 가설을 **뒷받침하는지**(의미) · 한 자리 숫자 · 가설의 어조(단정 어휘 밖).
"""
import json
import re
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from roles.ops import actions as act  # noqa: E402
from roles.ops import evidence as evmod  # noqa: E402   (키 모양 글자 검사 redact만)
from roles.ops.items import ItemErr, split as split_errs  # noqa: E402   (항목 오류 · 구조 오류 가르기 — HYO-306 #518)

MUST = ("fault", "gap")
KNOWN_FACTS = evmod.KNOWN_FACTS
MIN_QUOTE = 6
MAX_LOOKUPS = 5
MAX_QUESTION = 120
MAX_WHY = 300
TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._\-]*")
LOOKUP_ID = re.compile(r"^[A-Za-z0-9_\-]{1,20}$")
NUM = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?")
# 단정 어휘 — 가설을 사실처럼 쓴 것. 짧은 정규식 목록이고, 걸려도 시도 한 번을 잃을 뿐(sessions_per_week 2)이라 보수적으로 둔다.
# 「반드시」 「~해야 한다」는 제안 문장에 흔해 넣지 않았다. 「원인」은 「원인 후보」 「원인일 수 있다」처럼 가설로는 쓸 수 있으니 「원인은 ~이다」 모양만 막는다
ASSERT = [re.compile(p) for p in (r"원인이다", r"때문이다", r"때문입니다", r"때문에\s*(?:실패했|죽었|고장났|멈췄)다",
                                   r"확실히", r"틀림없", r"분명히", r"명백히", r"의심의 여지가 없")]
CAUSE_IS = re.compile(r"원인은[^.。\n]{0,40}(?:이다|입니다|이었다|였다)")        # 「원인은 ~이다」 — 한 문장 안에서, 아래 HEDGE가 없을 때만 단정이다
HEDGE = re.compile(r"수\s*있|것으로\s*보|보인다|듯하|가설|후보|가능성|추정|짐작|알 수 없|모른다|불명|않을까")


def norm(s):
    return re.sub(r"\s+", "", s)


def tokens(text):
    """4자 이상 영숫자 · `._-` 낱말(소문자, 끝의 `._-`는 뗀다) — D2에만 있는 낱말 검사용."""
    out = set()
    for t in TOKEN.findall(text or ""):
        t = t.rstrip("._-").lower()
        if len(t) >= 4:
            out.add(t)
    return out


def _read(p):
    try:
        return Path(p).read_text(encoding="utf-8")
    except OSError:
        return None


def _is_str(x):
    return isinstance(x, str) and bool(x.strip())


def known_split(text):
    """evidence/known-facts.json의 글 → (유효 부분 글, 만료 부분 글) — 줄 `"expired": [`를 경계로 자른다(파일 모양은 evidence.known_facts: 만료가 끝).
    줄 단위라 잘린 파일이어도 가른다. 경계가 없으면 전부 유효 부분으로 본다(만료 칸이 없다)."""
    lines = (text or "").splitlines()
    i = next((k for k, ln in enumerate(lines) if ln.startswith(' "expired": ')), None)
    return ("\n".join(lines) if i is None else "\n".join(lines[:i]), "" if i is None else "\n".join(lines[i:]))


def _quotes(items, where, files, texts, errs, split=None, key=None):
    """인용 목록 검사. key가 있으면 **인용 대조 오류**(너무 짧다 · 파일이 증거에 없다 · 그 파일에 없다 · 만료된 사실에서만 맞는다)를 그 항목의 항목 오류로 적는다 — 모양 오류는 늘 구조 오류."""
    E = (lambda m: ItemErr(m, key)) if key else str
    # D2 파일에서 온 인용은 오류 문장에 글자를 싣지 않는다 — 항목을 내릴 때 오류 문장이 proposals.json · .md에 들어간다(D2 원문이 밖으로 나가지 않게)
    shown = lambda t: "(D2 인용 — 글자를 적지 않는다)" if (files.get(q.get("file")) or {}).get("grade") == "D2" else repr(t)  # noqa: E731
    if not isinstance(items, list):
        errs.append(f"{where}: 목록이어야 한다")
        return
    for i, q in enumerate(items):
        w = f"{where}[{i}]"
        if not isinstance(q, dict) or set(q) != {"quote", "file"} or not _is_str(q.get("quote")) or not _is_str(q.get("file")):
            errs.append(f"{w}: {{quote, file}} 모양이어야 한다")
            continue
        f, quote = q["file"], q["quote"]
        if f != "facts.json" and f not in files:
            errs.append(E(f"{w}: file {f!r}가 증거에 없다 (evidence.json의 files · facts.json 중 하나여야 한다)"))
            continue
        if len(norm(quote)) < MIN_QUOTE:
            errs.append(E(f"{w}: 인용이 너무 짧다({MIN_QUOTE}글자 미만) — {shown(quote)}"))
            continue
        if norm(quote) not in texts[f]:
            errs.append(E(f"{w}: 인용이 {f}에 없다 — {shown(quote[:60])}"))
        elif split and f in split and norm(quote) not in split[f][0]:
            errs.append(E(f"{w}: 인용이 {f}의 만료된 사실(expired)에서만 맞는다 — 만료된 사실은 근거가 아니다(필요하면 lookups로 다시 찾는다)"))


def check(root, post=False):
    """실행 루트 → 오류 목록 (빈 목록이면 통과). 항목 오류(`ItemErr`)와 구조 · 안전 오류가 섞여 있다 — 엄격 보기: 하나라도 있으면 실패.
    post=True는 `apply_items`가 항목을 내린 **뒤**의 출력을 다시 볼 때다 — 코드가 붙인 `rule: check_failed` 항목(+ original_suggestion · check_errors 칸)만 더 허락한다."""
    root = Path(root)
    prop_text, facts_text, ev_text = _read(root / "proposals.json"), _read(root / "facts.json"), _read(root / "evidence.json")
    if prop_text is None:
        return ["proposals.json이 없다"]
    if facts_text is None or ev_text is None:
        return ["facts.json · evidence.json이 없다 — 대 볼 것이 없다"]
    try:
        p, facts, ev = json.loads(prop_text), json.loads(facts_text), json.loads(ev_text)
    except ValueError as e:
        return [f"JSON이 아니다: {e}"]
    errs = []
    if isinstance(p, dict) and "d2" in p:
        return ["형식: d2 칸은 코드가 붙인다 — 모델이 쓰면 실패한다"]
    if not isinstance(p, dict) or set(p) != {"week", "diagnoses", "triage", "unknown", "lookups"}:
        return [f"형식: 칸이 week · diagnoses · triage · unknown · lookups여야 한다 (지금 {sorted(p) if isinstance(p, dict) else type(p).__name__})"]
    if p["week"] != facts.get("week"):
        errs.append(f"형식: week {p['week']!r} ≠ facts의 {facts.get('week')!r}")
    if not isinstance(p["unknown"], list) or any(not isinstance(x, str) for x in p["unknown"]):
        errs.append("형식: unknown은 글 목록이어야 한다")

    files = ev.get("files") or {}
    texts = {"facts.json": norm(facts_text)}
    for f in files:
        t = _read(root / f)
        if t is None:
            errs.append(f"증거 파일 {f}가 실행 루트에 없다 — evidence.json과 어긋난다")
        else:
            texts[f] = norm(t)
    split = {}
    for f in files:
        if f.endswith("/" + KNOWN_FACTS) and f in texts:
            v, x = known_split(_read(root / f))
            split[f] = (norm(v), norm(x))
    corpus = "\n".join(texts.values())
    raw_corpus = facts_text + ev_text + "\n".join(_read(root / f) or "" for f in files)
    nums = {float(t.replace(",", "")) for t in NUM.findall(raw_corpus)}

    def prose(s, where, key=None):
        E = (lambda m: ItemErr(m, key)) if key else str
        hit = next((m for rx in ASSERT for m in [rx.search(s)] if m), None)
        if hit is None:
            for sent in re.split(r"(?<=[.。!?])\s+|\n", s):
                m = CAUSE_IS.search(sent)
                if m and not HEDGE.search(sent):
                    hit = m
                    break
        if hit:
            errs.append(E(f"단정: {where}에 단정 어휘 — 「{hit.group(0)[:30]}」 (가설은 「~일 수 있다」로)"))
        for t in NUM.findall(s):
            v = float(t.replace(",", ""))
            if v >= 10 and v not in nums:
                errs.append(E(f"숫자: {where}의 {t}가 facts · 증거에 없다"))

    # 깃발 ↔ 진단
    flag_ids = {x["id"]: x for x in facts.get("flags") or []}
    must = [i for i, x in flag_ids.items() if x["level"] in MUST]
    seen = {}
    diags = p["diagnoses"] if isinstance(p["diagnoses"], list) else None
    if diags is None:
        errs.append("형식: diagnoses는 목록이어야 한다")
        diags = []
    for i, d in enumerate(diags):
        w = f"diagnoses[{i}]"
        need = {"flag_id", "observed", "hypothesis", "confidence", "proposed", "unknown"}
        if isinstance(d, dict) and "d2" in d:
            errs.append(f"{w}: d2 칸은 코드가 붙인다 — 모델이 쓰면 실패한다")
            continue
        if not isinstance(d, dict) or set(d) != need:
            errs.append(f"{w}: 칸이 {sorted(need)}이어야 한다")
            continue
        fid = d["flag_id"]
        if fid not in flag_ids:
            errs.append(f"{w}: 없는 flag_id {fid!r}")
        elif fid in seen:
            errs.append(f"{w}: flag_id {fid!r} 진단이 둘이다")
        seen[fid] = d
        if not _is_str(d["hypothesis"]):
            errs.append(f"{w}: hypothesis가 비었다")
        else:
            prose(d["hypothesis"], f"{w}.hypothesis")
        if d["confidence"] not in act.CONFIDENCE:
            errs.append(f"{w}: confidence {d['confidence']!r} ∉ {act.CONFIDENCE}")
        if not isinstance(d["observed"], list) or not d["observed"]:
            errs.append(f"{w}: observed가 비었다 — 인용 없는 진단은 없다")
        else:
            _quotes(d["observed"], f"{w}.observed", files, texts, errs, split)
        if not isinstance(d["unknown"], list) or any(not isinstance(x, str) for x in d["unknown"]):
            errs.append(f"{w}: unknown은 글 목록이어야 한다")
        if not isinstance(d["proposed"], list):
            errs.append(f"{w}: proposed는 목록이어야 한다")
            continue
        for j, a in enumerate(d["proposed"]):
            wa = f"{w}.proposed[{j}]"
            if not isinstance(a, dict) or set(a) != {"kind", "target", "detail"} or not all(isinstance(a.get(k), str) for k in a):
                errs.append(f"{wa}: {{kind, target, detail}} 모양이어야 한다")
                continue
            if a["kind"] not in act.ACTIONS:
                errs.append(f"{wa}: kind {a['kind']!r}가 행동 표에 없다 (roles/ops/actions.py)")
            elif a["kind"] in act.FACT_KINDS:
                errs.append(f"{wa}: kind {a['kind']!r}는 찾기 세션의 통과한 사실에서 코드가 만든다 — 진단이 고르는 행동이 아니다")
            if not a["target"].strip() or norm(a["target"]) not in corpus:
                errs.append(ItemErr(f"{wa}: target {a['target']!r}가 facts · 증거에 나오지 않는다", ("action", i, j)))
            prose(a["detail"], f"{wa}.detail", ("action", i, j))
    for fid in must:
        if fid not in seen:
            errs.append(f"깃발 누락: {fid} ({flag_ids[fid]['level']}) — 진단이 없다")

    # 초안 사전 분류
    items = set((ev.get("items") or {}))
    tri = p["triage"] if isinstance(p["triage"], list) else None
    if tri is None:
        errs.append("형식: triage는 목록이어야 한다")
        tri = []
    got = {}
    for i, t in enumerate(tri):
        w = f"triage[{i}]"
        if isinstance(t, dict) and "d2" in t:
            errs.append(f"{w}: d2 칸은 코드가 붙인다 — 모델이 쓰면 실패한다")
            continue
        downgraded = post and isinstance(t, dict) and t.get("rule") == act.CHECK_FAILED   # 코드가 내린 항목 — 아래에서 따로 본다
        want = {"item", "suggestion", "rule", "reasons"} | ({"original_suggestion", "check_errors"} if downgraded else set())
        if not isinstance(t, dict) or set(t) != want:
            errs.append(f"{w}: 칸이 {' · '.join(sorted(want))}이어야 한다")
            continue
        if t["item"] not in items:
            errs.append(f"{w}: item {t['item']!r}가 증거의 초안 목록에 없다")
        elif t["item"] in got:
            errs.append(f"{w}: item {t['item']!r} 분류가 둘이다")
        got[t["item"]] = t
        if downgraded:
            if t["suggestion"] != "unsure" or t["reasons"] != [] or t["original_suggestion"] not in act.SUGGESTIONS \
                    or not isinstance(t["check_errors"], list) or not t["check_errors"] or any(not isinstance(x, str) for x in t["check_errors"]):
                errs.append(f"{w}: 내린 항목 모양이 아니다 (unsure · reasons 빔 · original_suggestion · check_errors)")
            continue
        if t["rule"] == act.CHECK_FAILED:
            errs.append(f"{w}: rule check_failed는 코드가 붙인다 — 모델이 낼 수 없다")
        elif t["rule"] not in act.TRIAGE_RULES:
            errs.append(f"{w}: rule {t['rule']!r}가 목록에 없다 (roles/ops/actions.py)")
        if t["suggestion"] not in act.SUGGESTIONS:
            errs.append(f"{w}: suggestion {t['suggestion']!r} ∉ {act.SUGGESTIONS}")
        if t["suggestion"] == "keep" and t["rule"] != "none":
            errs.append(f"{w}: keep인데 rule이 {t['rule']!r} — none이어야 한다")
        if t["suggestion"] == "reject_candidate":
            if t["rule"] == "none":
                errs.append(f"{w}: reject_candidate인데 rule이 none")
            if not isinstance(t["reasons"], list) or not t["reasons"]:
                errs.append(f"{w}: reject_candidate는 reasons(인용)가 하나 이상이어야 한다 — 근거 없는 기각 후보는 없다")
        _quotes(t["reasons"], f"{w}.reasons", files, texts, errs, split, key=("triage", i))
    for it in sorted(items - set(got)):
        errs.append(f"초안 누락: {it} — 분류가 없다")

    # 찾기 질문
    _lookups(p["lookups"], flag_ids, items, files, root, facts_text, errs)
    return errs


def check_items(root):
    """실행 루트 → (구조 · 안전 오류 [글], 항목 오류 {key: [글]}). 구조 · 안전 오류가 하나라도 있으면 출력 전체를 버린다(예전과 같다).
    항목 오류만 있으면 `apply_items`가 그 항목만 내린다(HYO-306 #518).
    항목 오류 = 한 초안(triage)의 근거 인용 대조 실패(너무 짧다 · 파일이 증거에 없다 · 그 파일에 없다 · 만료된 사실에서만 맞는다) ·
                한 행동 제안(diagnoses[].proposed[])의 target · detail 오류(증거에 없는 target · 단정 어휘 · 증거에 없는 숫자).
    그 밖은 전부 구조 · 안전이다 — 형식 · 칸 · 열거값 · `check_failed`를 모델이 냄 · 증거에 없는 초안 id · 깃발 · 진단의 observed 인용(진단은 깃발마다 필수라 하나를 빼면 깃발 누락이 된다) ·
    가설 단정 · 행동 표 밖 kind · lookups 전부(D2에만 있는 낱말 포함) · 초안 분류의 일관성(keep인데 rule 있음 · 근거 없는 reject_candidate)."""
    return split_errs(check(root))


def apply_items(output, items):
    """통과한 출력(구조 오류 없음) + 항목 오류 → (내린 뒤 출력, 정보). 출력은 새 dict다(원본은 건드리지 않는다).
    triage 항목: suggestion → unsure · rule → check_failed · reasons 비움 · original_suggestion · check_errors를 붙인다.
    행동 제안: proposed에서 뺀다. 정보 {"downgraded": [{index, item, original_suggestion, errors}], "dropped": [{index, error}]}."""
    out = json.loads(json.dumps(output))
    info = {"downgraded": [], "dropped": []}
    for key, msgs in sorted(items.items()):
        if key[0] == "triage":
            t = out["triage"][key[1]]
            info["downgraded"].append({"index": f"triage[{key[1]}]", "item": t["item"], "original_suggestion": t["suggestion"], "errors": list(msgs)})
            t.update(original_suggestion=t["suggestion"], suggestion="unsure", rule=act.CHECK_FAILED, reasons=[], check_errors=list(msgs))
    gone = {}
    for key, msgs in sorted(items.items()):
        if key[0] == "action":
            gone.setdefault(key[1], set()).add(key[2])
            info["dropped"].append({"index": f"diagnoses[{key[1]}].proposed[{key[2]}]", "error": " / ".join(msgs)})
    for i, js in gone.items():
        out["diagnoses"][i]["proposed"] = [a for j, a in enumerate(out["diagnoses"][i]["proposed"]) if j not in js]
    return out, info


def _lookups(lookups, flag_ids, items, files, root, facts_text, errs):
    if not isinstance(lookups, list):
        errs.append("형식: lookups는 목록이어야 한다")
        return
    if len(lookups) > MAX_LOOKUPS:
        errs.append(f"lookups: {len(lookups)}개 > 최대 {MAX_LOOKUPS}개")
    d1 = tokens(facts_text)
    d2 = set()
    for f, meta in files.items():
        t = _read(root / f) or ""
        if meta.get("grade") == "D2":
            d2 |= tokens(t)
        else:
            d1 |= tokens(t)
    d2_only = d2 - d1
    ids = set()
    for i, lk in enumerate(lookups):
        w = f"lookups[{i}]"
        if isinstance(lk, dict) and "d2" in lk:
            errs.append(f"{w}: d2 칸은 코드가 붙인다 — 모델이 쓰면 실패한다")
            continue
        ok_keys = isinstance(lk, dict) and {"id", "question", "why"} <= set(lk) and set(lk) - {"id", "question", "why"} in ({"flag_id"}, {"item_id"})
        if not ok_keys:
            errs.append(f"{w}: 칸이 id · question · why + (flag_id 또는 item_id 하나)여야 한다")
            continue
        if not isinstance(lk["id"], str) or not LOOKUP_ID.match(lk["id"]):
            errs.append(f"{w}: id가 글자 · 숫자 · _ - 20자 이하여야 한다")
        elif lk["id"] in ids:
            errs.append(f"{w}: id {lk['id']!r}가 겹친다")
        else:
            ids.add(lk["id"])
        if not _is_str(lk["question"]) or not _is_str(lk["why"]):
            errs.append(f"{w}: question · why가 비었다")
            continue
        if len(lk["question"]) > MAX_QUESTION:
            errs.append(f"{w}: 질문이 {len(lk['question'])}자 > {MAX_QUESTION}자")
        if len(lk["why"]) > MAX_WHY:
            errs.append(f"{w}: 이유가 {len(lk['why'])}자 > {MAX_WHY}자")
        if "flag_id" in lk and lk["flag_id"] not in flag_ids:
            errs.append(f"{w}: 없는 flag_id {lk['flag_id']!r}")
        if "item_id" in lk and lk["item_id"] not in items:
            errs.append(f"{w}: item_id {lk['item_id']!r}가 증거의 초안 목록에 없다")
        if evmod.redact(lk["question"] + "\n" + lk["why"])[1]:
            errs.append(f"{w}: 질문 · 이유에 키 모양 글자가 있다 — 찾기 세션은 네트워크가 있다")
        if tokens(lk["question"] + "\n" + lk["why"]) & d2_only:
            errs.append(f"{w}: 질문 · 이유에 D2에만 있는 낱말이 있다 (낱말은 여기 적지 않는다) — 찾기 세션은 네트워크가 있어 D2에서 온 말을 내보낼 수 없다")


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
