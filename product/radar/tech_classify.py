"""기술 분류 제안 (HYO-286) — detect 초안이 가진 정보로 모델이 기술 분류(ADR repo `radar-technologies.yaml`)를 제안하고,
사람이 그 초안을 승인할 때 앱이 분류 파일에 반영한다.

  detect의 classify 단계   초안 전부를 묶어 모델 한 번 → judge_all → 초안마다 제안(proposal) — 코드가 대상 @id · 자리를 검사한다
  write                    제안을 별도 파일(item["tech_proposal"])에 남기고, 초안 Research Note에 한 줄로 보인다
  승인(내보내기 · PR merge) apply_file — 그 커밋에 radar-technologies.yaml 변경을 같이 넣는다(hitl). 거부하면 버린다

판단 근거는 이름이 아니라 초안의 정보(제목 · use · affected · 근거 URL · 본문)다 — 측정 eval/tech-classify/README.md
(Claude · Codex 모두 같은 기술 판정 거짓 0). 같은 기술 판정도 초안을 막지 않는다: 승인되어 분류에 들어간 뒤부터 R14(radar.py match)가 막는다.

분류 파일은 사람이 읽는 YAML-LD다 — 다시 덤프하지 않고 줄 단위로 고친다(주석 · 모양 유지). 고친 결과를 radar.py load_technologies로
검사해 오류가 있으면 반영하지 않는다(state failed — 사람이 본다).
"""
import importlib.util
import json
import os
import re

import yaml
from pydantic import BaseModel, Field

TECH_FILE = "radar-technologies.yaml"
SLOT_FILE = "radar-slots.yaml"
BODY_CHARS = 1500
CLASSIFY_MAX_TURNS = 3

SYSTEM = """너는 기술 결정 기록(ADR)의 「기술 분류」를 관리한다. 새로 들어온 ADR 초안마다, 그 초안의 기술이 기존 분류의 어느 기술과 어떤 관계인지 정한다.

판단 근거는 이름이 아니라 초안이 가진 정보다 — 어디에 닿나(affected) · 무슨 역할(use) · 제목 · 근거 URL · 본문. 회사마다 이름 짓는 법이 달라서
이름이 비슷해도 다른 기술일 수 있고, 이름이 달라도 같은 기술일 수 있다.

관계:
- same_as: 기존 분류(또는 이 목록에서 앞서 나온 초안)의 기술과 **같은 기술**이다 — 패키지 이름 · 제품 이름 · 표기만 다르다. 같은 회사의 다른 모델 · 다른 판은 same이 아니다
- broader: 그 기술이 「~의 한 종류」인 상위 기술 (예: Gemini 4 Neon → Gemini 4 계열). 형제 모델끼리는 같은 상위를 가리킨다
- part_of: 그 기술이 「~의 일부」인 기술 (예: 어떤 서비스의 한 기능 → 그 서비스)
- slots: 이 기술이 맡으려는 자리(아래 자리 프로필의 id). use에 역할이 분명할 때만. 모르면 빈 목록

규칙:
- 대상으로 쓸 수 있는 id는 기존 분류의 id, 또는 이 목록에서 **앞서 나온** 초안의 새 기술 id(`new:<초안 키>`)뿐이다
- 기존 분류에 없는 상위 계열이 필요하면 새로 만들지 말고, 같은 계열의 앞선 초안을 broader로 가리킨다 (형제 관계가 같은 상위로 이어지게)
- same_as를 고르면 broader · part_of는 비운다 (같은 기술이면 그 기술의 관계를 따른다). slots는 이 초안이 맡으려는 자리를 적는다
- **판 단서**(초안의 ids · 기존 ADR의 repos)를 먼저 본다. Hugging Face 모델 repo(hf:)가 같으면 같은 기술이다. base_relation이 quantized(GGUF 등 변환판)면
  그 base_model과 같은 기술이고, finetune · adapter · merge면 다른 기술이다(파생 — 원본을 broader로). 같은 계열이라도 세대 · 크기가 다르거나
  arxiv 번호의 연월(앞 네 자리)이나 created(repo를 만든 날 — 출시 시기)가 크게 다르면 다른 판이다 — same이 아니다.
  GitHub repo(gh:)는 한 repo에 여러 패키지가 들 수 있어 그것만으로 same이 아니다
- 확신이 없으면 same_as가 아니라 새 기술로 둔다 — same은 중복 초안을 막는 데 쓰여서, 틀리면 소식이 사라진다
- reason에 무엇을 보고 정했는지 한두 문장 (어느 필드의 어떤 말)
"""


class TechJudgment(BaseModel):
    adr: str = Field(description="초안 키 — 입력의 adr 그대로")
    same_as: str | None = Field(description="같은 기술의 id (기존 tech:… 또는 앞선 초안 new:<키>) · 새 기술이면 null")
    broader: list[str]
    part_of: list[str]
    slots: list[str]
    reason: str


class TechClassify(BaseModel):
    drafts: list[TechJudgment]


class TechApplyError(Exception):
    pass


# ── radar.py (안전 규칙층 — 같은 정규화 · 같은 검사) ──

_RADAR = {}


def radar_module(radar_py):
    """radar.py를 모듈로 (정규화 norm_tech · load_technologies · TECH_CONTEXT를 같은 것으로 쓰려고). 경로마다 한 번."""
    if radar_py not in _RADAR:
        spec = importlib.util.spec_from_file_location(f"radar_for_tech_{len(_RADAR)}", radar_py)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _RADAR[radar_py] = mod
    return _RADAR[radar_py]


def tech_path(adr_dir, env=None):
    """기술 분류 파일 — env RADAR_TECHNOLOGIES(빈 값 = 끔) → ADR repo 루트(<root>/docs/adr의 두 단계 위). 없으면 None."""
    env = os.environ if env is None else env
    if "RADAR_TECHNOLOGIES" in env:
        return env["RADAR_TECHNOLOGIES"] or None
    p = os.path.normpath(os.path.join(adr_dir, "..", "..", TECH_FILE))
    return p if os.path.exists(p) else None


def tech_skipped(adr_dir, env=None):
    """tech_path가 None일 때 classify를 건너뛴 이유 (HYO-288) — ADR repo 루트에 분류 파일이 없으면 {reason, path},
    RADAR_TECHNOLOGIES=""로 일부러 껐으면 None. run_report의 classify_skipped로 남아 실행 요약에 보인다 — 원본에서 파일이 사라져도 조용히 분류만 빠지지 않게."""
    env = os.environ if env is None else env
    if env.get("RADAR_TECHNOLOGIES") == "":
        return None
    p = os.path.normpath(os.path.join(adr_dir, "..", "..", TECH_FILE))
    return None if os.path.exists(p) else {"reason": "no_file", "path": p}


def load_inputs(path):
    """분류 파일 → (@graph 항목들, 자리 프로필). 자리 파일은 같은 폴더."""
    graph = (yaml.safe_load(open(path, encoding="utf-8")) or {}).get("@graph") or []
    sp = os.path.join(os.path.dirname(path), SLOT_FILE)
    slots = ((yaml.safe_load(open(sp, encoding="utf-8")) or {}).get("slots") or []) if os.path.exists(sp) else []
    return graph, slots


# ── 프롬프트 ──

def prompt(norm, existing, adr_rows, drafts, slots):
    """existing = 분류 항목(@graph), adr_rows = 기존 ADR {technology, adr, use, affected}, drafts = {adr(키), technology, title, use,
    affected, evidence, body}. norm = radar.norm_tech. 측정(eval/tech-classify/measure.py)과 같은 모양."""
    used = {}
    for r in adr_rows:
        used.setdefault(norm(r.get("technology")), []).append({"adr": r["adr"], "use": r.get("use"), "affected": r.get("affected") or [],
                                                               **({"repos": r["repos"]} if r.get("repos") else {})})
    ex = []
    for e in existing:
        names = {norm(x) for x in [e.get("label"), *e.get("alt", []), *e.get("hidden", [])]}
        ex.append({"id": e["@id"], "label": e.get("label"), **{k: e[k] for k in ("alt", "broader", "partOf", "slots") if e.get(k)},
                   "adrs": [a for n in sorted(names) for a in used.get(n, [])]})
    sl = [{k: s.get(k) for k in ("id", "name", "repo", "component", "role", "kinds") if s.get(k)} for s in slots]
    dr = [{k: d.get(k) for k in ("adr", "technology", "title", "use", "affected", "evidence", "ids", "body") if k != "ids" or d.get("ids")}
          for d in drafts]
    return ("## 자리 프로필\n" + yaml.safe_dump(sl, allow_unicode=True, sort_keys=False) +
            "\n## 기존 분류\n" + yaml.safe_dump(ex, allow_unicode=True, sort_keys=False) +
            f"\n## 새로 들어온 초안 ({len(dr)}건, 순서대로 — 앞선 초안의 새 기술은 new:<키>로 가리킨다)\n" +
            "\n".join(json.dumps(d, ensure_ascii=False) for d in dr) + "\n")


_HF = re.compile(r"^https?://huggingface\.co/(?!papers/|datasets/|spaces/|docs/|blog/|collections/|models\b)([^/\s?#]+)/([^/\s?#]+)", re.I)
_GH = re.compile(r"^https?://github\.com/([^/\s?#]+)/([^/\s?#]+)", re.I)


def repo_id(url):
    """URL → `hf:조직/이름` · `gh:조직/repo` (소문자), 아니면 None — 판 단서 (HYO-287)."""
    for kind, rx in (("hf", _HF), ("gh", _GH)):
        m = rx.match((url or "").strip())
        if m:
            return f"{kind}:{m.group(1).lower()}/{re.sub(r'[.]git$', '', m.group(2).lower())}"
    return None


def ids_for(urls, feed_by_url=None):
    """근거 URL들 → 판 단서 목록 [{repo, base_model?, base_relation?, arxiv?}] — 피드 항목의 model 칸(pipeline/detect_feed.model_ids)을 붙인다."""
    out = []
    for u in urls:
        rid = repo_id(u)
        if rid:
            m = ((feed_by_url or {}).get(u) or {}).get("model") or {}
            out.append({"repo": rid, **{k: m[k] for k in ("base_model", "base_relation", "arxiv", "created") if m.get(k)}})
    return out


def draft_input(key, technology, body, affected, ids=None):
    """detect 초안(DraftBody dict) → 프롬프트의 초안 한 줄. ids = 근거의 판 단서(ids_for)."""
    text = "\n".join([body.get("context") or "", body.get("decision") or "", *(body.get("research_note") or [])]).strip()
    return {"adr": key, "technology": technology, "title": body.get("title"), "use": body.get("use"), "affected": affected,
            "evidence": [e.get("url") for e in body.get("evidence") or [] if isinstance(e, dict)], "ids": ids or [], "body": text[:BODY_CHARS]}


# ── 모델 답 → 제안 (코드 검사) ──

def _new_id(norm, technology, taken):
    base = "tech:" + re.sub(r"[^a-z0-9-]+", "-", norm(technology)).strip("-") or "tech:x"
    nid, i = base, 2
    while nid in taken:
        nid, i = f"{base}-{i}", i + 1
    return nid


def proposals(radar, tech, graph, slots, drafts, judged):
    """모델 판정 → 초안 키마다 제안. 대상 @id · 자리가 실재하지 않으면 버리고(dropped에 적는다), same_as가 틀리면 새 기술로 둔다.
    분류에 이미 있는 이름이면 모델 답과 상관없이 그 기술이다(정규화 — R14와 같다).

    제안 모양: {relation: same|new, id, label, alt: [...], broader, partOf, slots, reason, dropped}
      same — 기존(또는 앞선 초안) 기술 id에 alt(이 초안의 technology)와 slots를 더한다
      new  — 새 항목 하나 (id = tech:<정규화 이름>)"""
    norm = radar.norm_tech
    known = {e["@id"] for e in graph}
    slot_ids = {s.get("id") for s in slots}
    by = {j["adr"]: j for j in judged}
    out, keymap, run_names = {}, {}, {}  # keymap: new:<키> → 그 초안의 기술 id · run_names: 이 실행 초안의 정규화 이름 → 기술 id
    for d in drafts:
        j = by.get(d["adr"]) or {"same_as": None, "broader": [], "part_of": [], "slots": [], "reason": "판정 없음"}
        dropped = []

        def resolve(t):
            if t in known:
                return t
            if t in keymap:
                return keymap[t]
            dropped.append(t)
            return None

        sl = []
        for s in j.get("slots") or []:
            s = s.removeprefix("slot:")
            (sl.append(f"slot:{s}") if s in slot_ids else dropped.append(f"slot:{s}"))
        name = norm(d["technology"])
        target = tech["names"].get(name) or run_names.get(name) or (resolve(j["same_as"]) if j.get("same_as") else None)
        # HF 모델 repo 경로는 숨은 이름으로 남긴다 (HYO-287) — 다음에 그 repo의 이름으로 오면 같은 기술로 찾아진다. 다른 기술의 이름과 겹치면 뺀다
        repos = [i["repo"][3:] for i in d.get("ids") or [] if str(i.get("repo", "")).startswith("hf:")]
        hidden = [h for h in dict.fromkeys(repos) if norm(h) != name and tech["names"].get(norm(h)) in (None, target)]
        if target:
            p = {"relation": "same", "id": target, "label": d["technology"],
                 "alt": [] if name in tech["names"] or name in run_names else [d["technology"]],
                 "hidden": hidden, "broader": [], "partOf": [], "slots": sl, "run_target": target not in known}
        else:
            nid = _new_id(norm, d["technology"], known | set(keymap.values()))
            ups = {k: [x for x in (resolve(t) for t in j.get(src) or []) if x] for k, src in (("broader", "broader"), ("partOf", "part_of"))}
            p = {"relation": "new", "id": nid, "label": d["technology"], "alt": [], "hidden": hidden, **ups, "slots": sl}
        keymap[f"new:{d['adr']}"] = p["id"]
        run_names.setdefault(name, p["id"])
        out[d["adr"]] = {**p, "reason": j.get("reason") or "", "dropped": dropped}
    return out


def note_line(p):
    """초안 Research Note 한 줄 — 사람이 초안을 볼 때 분류 제안도 본다."""
    rel = (f"기존 기술 {p['id']}와 같은 기술" if p["relation"] == "same" else
           f"새 기술 {p['id']}" + "".join(f" · {k} {', '.join(p[k])}" for k in ("broader", "partOf") if p.get(k)))
    slots = f" · 자리 {', '.join(s.removeprefix('slot:') for s in p['slots'])}" if p.get("slots") else ""
    return f"기술 분류 제안(HYO-286): {rel}{slots} — {p.get('reason') or ''} 승인하면 앱이 {TECH_FILE}에 반영한다".strip()


# ── 분류 파일에 반영 (줄 단위 — 주석 · 모양 유지) ──

KEY_ORDER = ("@id", "@type", "label", "alt", "hidden", "broader", "partOf", "slots", "note")


def _q(s):
    return json.dumps(s, ensure_ascii=False)


def flow_line(e, indent="  "):
    """항목 dict → 한 줄 흐름 매핑 (`  - {"@id": …, label: …}`). 글자는 전부 따옴표 (YAML 1.1 함정)."""
    parts = []
    for k in KEY_ORDER:
        if k not in e or e[k] in (None, []):
            continue
        key = _q(k) if k.startswith("@") else k
        v = e[k]
        parts.append(f"{key}: " + ("[" + ", ".join(_q(x) for x in v) + "]" if isinstance(v, list) else _q(v)))
    return f"{indent}- {{{', '.join(parts)}}}"


_ID_LINE = re.compile(r'^(\s*)- (\{)?\s*"@id":\s*"([^"]+)"')


def _find(lines, oid):
    """oid 항목의 (시작 줄, 끝 줄 다음, 흐름 한 줄인가). 없으면 None."""
    for i, ln in enumerate(lines):
        m = _ID_LINE.match(ln)
        if m and m.group(3) == oid:
            if m.group(2):
                return i, i + 1, True
            ind = len(m.group(1))
            j = i + 1   # 블록 항목은 들여쓴 줄이 이어지고 빈 줄이나 같은 들여쓰기에서 끝난다
            while j < len(lines) and lines[j].strip() and len(lines[j]) - len(lines[j].lstrip()) > ind:
                j += 1
            return i, j, False
    return None


def _merge(e, p):
    """기존 항목에 같은 기술 제안의 alt · slots를 더한다 (있는 것은 두고)."""
    e = dict(e)
    for k, add in (("alt", p.get("alt") or []), ("hidden", p.get("hidden") or []), ("slots", p.get("slots") or [])):
        cur = list(e.get(k) or [])
        cur += [x for x in add if x not in cur]
        if cur:
            e[k] = cur
    return e


def apply_text(text, p, adr, date):
    """분류 파일 글 + 제안 → 새 글 (바뀔 것이 없으면 그대로). 모양을 못 알아보면 TechApplyError.
    같은 실행의 다른 초안을 가리킨 제안은 그 초안이 먼저 승인되지 않았으면(거부 포함) 대상이 파일에 없다 —
    same이면 이 초안의 이름으로 그 id를 새로 만들고(run_target), broader · partOf는 없는 대상을 빼고 넣는다."""
    lines = text.split("\n")
    ids = {e.get("@id") for e in (yaml.safe_load(text) or {}).get("@graph") or [] if isinstance(e, dict)}
    if p["relation"] == "same" and p["id"] not in ids and p.get("run_target"):
        p = {**p, "relation": "new", "broader": [], "partOf": []}
    if p["relation"] == "new":
        p = {**p, "broader": [x for x in p.get("broader") or [] if x in ids], "partOf": [x for x in p.get("partOf") or [] if x in ids]}
        if _find(lines, p["id"]):
            return text  # 이미 들어갔다 (다시 돈 내보내기)
        e = {"@id": p["id"], "@type": "Technology", "label": p["label"], "hidden": p.get("hidden"), "broader": p.get("broader"),
             "partOf": p.get("partOf"), "slots": p.get("slots"), "note": f"ADR {adr} — detect 제안 {date} (HYO-286)"}
        body = text.rstrip("\n")
        return body + "\n" + flow_line(e) + "\n"
    f = _find(lines, p["id"])
    if f is None:
        raise TechApplyError(f"분류 파일에 {p['id']} 항목이 없다")
    i, j, flow = f
    if flow:
        ln = lines[i]
        ind = ln[:len(ln) - len(ln.lstrip())]
        cur = yaml.safe_load(ln.strip()[2:])
        new = _merge(cur, p)
        if new == cur:
            return text
        extra = [k for k in new if k not in KEY_ORDER]
        if extra:
            raise TechApplyError(f"{p['id']}: 모르는 키 {extra}")
        lines[i] = flow_line(new, ind)
        return "\n".join(lines)
    block = lines[i:j]
    ind = " " * (len(block[0]) - len(block[0].lstrip()) + 2)
    for k, add in (("alt", p.get("alt") or []), ("hidden", p.get("hidden") or []), ("slots", p.get("slots") or [])):
        if not add:
            continue
        at = next((n for n, ln in enumerate(block) if ln.startswith(f"{ind}{k}:")), None)
        cur = list(yaml.safe_load(block[at].split(":", 1)[1]) or []) if at is not None else []
        merged = cur + [x for x in add if x not in cur]
        if merged == cur:
            continue
        new_ln = f"{ind}{k}: [" + ", ".join(_q(x) for x in merged) + "]"
        if at is not None:
            block[at] = new_ln
        else:  # note 앞에(없으면 끝에) 넣는다
            note = next((n for n, ln in enumerate(block) if ln.startswith(f"{ind}note:")), len(block))
            block.insert(note, new_ln)
    lines[i:j] = block
    return "\n".join(lines)


def apply_file(radar_py, path, p, adr, date):
    """분류 파일에 제안을 반영한다 → {"state": applied | unchanged | failed, "reason"?}. 고친 글을 radar.py load_technologies로 검사해
    오류가 있거나 제안한 이름이 그 기술로 찾아지지 않으면 파일을 건드리지 않는다."""
    radar = radar_module(radar_py)
    try:
        old = open(path, encoding="utf-8").read()
        new = apply_text(old, p, adr, date)
    except (OSError, TechApplyError, yaml.YAMLError) as e:
        return {"state": "failed", "reason": str(e)[:300]}
    if new == old:
        return {"state": "unchanged"}
    check = os.path.join(os.path.dirname(path), f".{TECH_FILE}.check")
    try:
        with open(check, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(new)
        t = radar.load_technologies(check)
    finally:
        radar._TECH.pop(check, None)
        if os.path.exists(check):
            os.remove(check)
    if t["errors"]:
        return {"state": "failed", "reason": "; ".join(t["errors"])[:300]}
    if t["names"].get(radar.norm_tech(p["label"])) != p["id"]:
        return {"state": "failed", "reason": f"반영한 뒤 {p['label']!r}이 {p['id']}로 찾아지지 않는다"}
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(new)
    return {"state": "applied"}
