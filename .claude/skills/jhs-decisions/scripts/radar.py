#!/usr/bin/env python3
"""jhs — 결정 기록(ADR)의 결정론 부분을 맡는 CLI.

모델이 판단할 것(페이지를 읽고 조건 충족 여부를 판단)과 코드가 강제할 것
(변화 판정·알림 대상·근거 규율·status 불변)을 가른다. 안전 조항은 프롬프트가
아니라 여기서 집행한다 — 모델이 흔들려도 결과가 흔들리지 않게.

명세: 작업 지시서 「B부 명세 v1 개정」 R1~R16.

  radar.py list      <adr_dir> [--in-scope]
  radar.py validate  <adr_dir>
  radar.py match     <adr_dir> --technology T --repo R --component C [--use U] [--release V]
  radar.py decide    <adr_dir> <results.json|-> [--now ISO] [--apply] [--only ADR:COND,...]
  radar.py apply     <adr_dir> <decision.json>
  radar.py next-id   <adr_dir>
  radar.py snapshot  fetch <url> | search <query> | grep <regex> | feed

출력은 전부 stdout JSON. 표준 라이브러리 + PyYAML.
"""

import argparse
import datetime as dt
import glob
import json
import math
import os
import re
import sys

try:
    import yaml
except ImportError:  # 조용히 넘어가지 않는다 — 이 스크립트 없이는 R1~R4 집행이 모델 몫으로 돌아간다
    sys.stderr.write("jhs: PyYAML이 필요하다 — pip install pyyaml\n")
    sys.exit(2)

STATUSES = {"proposed", "adopted", "rejected", "hold", "revisit", "superseded"}
IN_SCOPE = {"rejected", "hold", "revisit"}  # R13
WATCH = {"always"}  # R13 개정 (2026-09-30, HYO-19): 조건에 watch: always가 있으면 status와 상관없이 확인한다
CHECK_TYPES = {"web", "repo", "numeric", "human"}
RESULTS = {"met", "not_met", "undetermined"}
DETERMINED = {"met", "not_met"}
SOURCE_TYPES = {"official_doc", "release_note", "repo", "paper", "issue_pr", "community"}
OPS = {"<": lambda a, b: a < b, "<=": lambda a, b: a <= b,
       ">": lambda a, b: a > b, ">=": lambda a, b: a >= b, "==": lambda a, b: a == b}

FM = re.compile(r"\A---\r?\n(.*?)\r?\n---\r?\n?(.*)\Z", re.S)


def iso_day(v):
    """날짜 값 → 'YYYY-MM-DD' 또는 None. YAML이 읽은 date · datetime, ISO 문자열(시각이 붙어도) 모두. 못 읽으면 None — 규칙을 걸지 않는다."""
    if isinstance(v, (dt.date, dt.datetime)):
        return v.isoformat()[:10]
    if isinstance(v, str):
        try:
            return dt.date.fromisoformat(v.strip()[:10]).isoformat()
        except ValueError:
            return None
    return None


def out(obj):
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def load_json_arg(path):
    """경로 또는 - (stdin)의 JSON. stdin도 UTF-8로 — Windows에서 `python -I`는 PYTHONUTF8를 무시해
    cp949로 읽고, 깨진 reason을 ADR에 쓴 뒤 out()에서 죽었다 (HYO-28 Haiku 실측, 2026-10-13)"""
    if path == "-":
        sys.stdin.reconfigure(encoding="utf-8")
        return json.load(sys.stdin)
    return json.load(open(path, encoding="utf-8"))


def read_adr(path):
    text = open(path, encoding="utf-8").read()
    m = FM.match(text)
    if not m:
        return None, text
    return (yaml.safe_load(m.group(1)) or {}), m.group(2)


def adr_id(path):
    m = re.match(r"(\d{4})", os.path.basename(path))
    return m.group(1) if m else None


def load_all(adr_dir):
    adrs = []
    for path in sorted(glob.glob(os.path.join(adr_dir, "[0-9][0-9][0-9][0-9]-*.md"))):
        fm, _ = read_adr(path)
        adrs.append({"id": adr_id(path), "file": path, "fm": fm})
    return adrs


def watched(cond):
    return (cond or {}).get("watch") == "always"


def in_scope(fm, cond):
    """R13 (2026-09-30 개정): status가 rejected·hold·revisit이거나, 조건에 watch: always가 붙었으면 확인 대상.

    adopted·proposed ADR의 조건은 기본으로 확인하지 않는다 — 채택한 뒤에도 볼 조건만 쓰는 사람이 표시한다.
    표시를 빠뜨리면 validate가 경고한다.
    """
    return (fm or {}).get("status") in IN_SCOPE or watched(cond)


def scoped_conditions(fm):
    return [c for c in (fm or {}).get("revisit_when") or [] if in_scope(fm, c)]


def cmd_list(a):
    rows = []
    for x in load_all(a.adr_dir):
        fm = x["fm"] or {}
        conds = scoped_conditions(fm) if a.in_scope else (fm.get("revisit_when") or [])
        if a.in_scope and fm.get("status") not in IN_SCOPE and not conds:
            continue
        rows.append({"id": x["id"], "file": x["file"], "status": fm.get("status"),
                     "technology": fm.get("technology"), "use": fm.get("use"),
                     "date": iso_day(fm.get("date")),  # 결정 날짜 — 판정이 「결정 뒤의 변화」를 가르는 기준 (R19, HYO-283)
                     "affected": fm.get("affected") or [],
                     "revisit_when": conds,
                     "revisit_last_checked": fm.get("revisit_last_checked") or []})
    out(rows)


def validate_fm(fm):
    errs, warns = [], []
    if not isinstance(fm, dict):
        return ["frontmatter 없음 또는 파싱 실패"], warns
    if fm.get("status") not in STATUSES:
        errs.append(f"status 값이 {sorted(STATUSES)} 밖: {fm.get('status')!r}")
    for k in ("technology", "use"):
        if not fm.get(k):
            errs.append(f"{k} 없음 (R7 동일성 키)")
    aff = fm.get("affected") or []
    if not aff or not all(isinstance(e, dict) and e.get("repo") and e.get("component") for e in aff):
        errs.append("affected는 {repo, component} 1개 이상")
    for e in fm.get("evidence") or []:
        if not isinstance(e, dict) or not e.get("url") or e.get("source_type") not in SOURCE_TYPES:
            errs.append(f"evidence 항목은 {{url, source_type}} (R6): {e!r}")
        elif e["source_type"] == "community":
            errs.append(f"community 출처는 evidence가 아니라 Research Note로 (R6): {e['url']}")
    ids = set()
    for c in fm.get("revisit_when") or []:
        cid = c.get("id")
        if not cid or cid in ids:
            errs.append(f"revisit_when id 없음 또는 중복: {cid!r}")
        ids.add(cid)
        if c.get("check_type") not in CHECK_TYPES:
            errs.append(f"{cid}: check_type 값이 {sorted(CHECK_TYPES)} 밖")
        if c.get("check_type") == "human":
            warns.append(f"{cid}: 사람만 판정 가능 — 재검토 루프가 확인하지 않는다 (B1-2, R5)")
        if "watch" in c and c.get("watch") not in WATCH:
            errs.append(f"{cid}: watch 값은 {sorted(WATCH)}뿐: {c.get('watch')!r}")
        if fm.get("status") in ("adopted", "proposed") and not watched(c):
            warns.append(f"{cid}: {fm.get('status')} ADR의 조건 — watch: always가 없으면 재검토 루프가 확인하지 않는다 (R13)")
        if c.get("check_type") == "numeric":
            t = c.get("threshold") or {}
            if not (t.get("metric") and t.get("op") in OPS and isinstance(t.get("value"), (int, float))):
                errs.append(f"{cid}: numeric 조건은 threshold {{metric, op, value}} 필요")
        if c.get("check_type") != "human" and not c.get("source_hint"):
            warns.append(f"{cid}: source_hint 없음 — 어디서 확인할지 모델이 추측하게 된다")
    for r in fm.get("revisit_last_checked") or []:
        if r.get("result") not in RESULTS:
            errs.append(f"last_checked {r.get('condition_id')}: result 값 이상")
        if r.get("result") == "undetermined" and not r.get("reason"):
            errs.append(f"last_checked {r.get('condition_id')}: undetermined는 reason 필수 (R1)")
    if "대응" in str(fm.get("use") or "") and response_release(fm.get("use")) is None:
        warns.append("use에 「대응」이 있는데 「의존성 릴리스 <버전> 대응 (종류)」 형식이 아니다 — 대응형으로 못 읽어 "
                     "detect가 같은 기술의 다음 릴리스를 건너뛴다 (R14 변경 2026-10-23)")
    return errs, warns


NO_CONDITION_NOTE = "재검토 조건 없음"  # R17-2 — 근거가 없어 조건을 만들지 않았다는 본문 표시

# R14 변경 (2026-10-23, HYO-136) — 의존성 릴리스 대응형 ADR: use가 「의존성 릴리스 <버전> 대응 (종류)」.
# 한 릴리스에 대한 대응이라 같은 기술의 다음 릴리스를 막지 않는다 (같은 릴리스만 막는다)
RESPONSE_USE = re.compile(r"^\s*의존성\s*릴리스\s+(.+?)\s+대응(?=\s|\(|$)")
VERSION_TOKEN = re.compile(r"v?(\d+(?:\.\d+)+[\w.+-]*)", re.I)


def norm_release(v):
    """릴리스 표기 → 비교용 버전 (마지막 숫자 토막, v 접두·대소문자 무시). 숫자 토막이 없으면 None."""
    toks = VERSION_TOKEN.findall(v or "")
    return toks[-1].lower() if toks else None


def response_release(use):
    """대응형 ADR이면 그 릴리스 버전, 아니면 None. 「Python SDK v5.0.0」처럼 버전 앞에 말이 있어도 된다."""
    m = RESPONSE_USE.match(use or "")
    return norm_release(m.group(1)) if m else None


def norm_url(u):
    return re.sub(r"^https?://", "", (u or "").strip()).rstrip("/")


def is_repo_hint(h):
    """`repo:<repo>/<path>` 또는 `<repo>:<path>` (repo 이름에는 점이 없다 — 도메인과 가른다)."""
    h = (h or "").strip()
    if h.startswith("repo:"):
        return True
    m = re.match(r"^([\w-]+):(?!//)\S", h)
    return bool(m) and "." not in m.group(1)


def validate_draft(fm, body):
    """R17 (2026-09-30): proposed 초안의 재검토 조건. 사람이 쓴 기존 ADR(proposed 아님)은 대상이 아니다.

    ADR 파일만 보고 알 수 있는 것만 여기서 막는다. basis가 대화·소식의 문장을 그대로 인용했는지는
    대화가 있어야 알 수 있어서 eval 채점이 본다.
    """
    errs = []
    if not isinstance(fm, dict) or fm.get("status") != "proposed":
        return errs
    conds = fm.get("revisit_when") or []
    if not conds and NO_CONDITION_NOTE not in (body or ""):  # R17-2
        errs.append(f"재검토 조건이 없으면 본문 Research Note에 「{NO_CONDITION_NOTE}: …」를 적는다 (R17-2)")
    ev = {norm_url(e.get("url")) for e in fm.get("evidence") or [] if isinstance(e, dict) and e.get("source_type") != "community"}
    for c in conds:
        cid = c.get("id")
        if not str(c.get("basis") or "").strip():  # R17-3
            errs.append(f"{cid}: basis(근거 문장 인용)가 없다 — 근거 없는 조건은 쓰지 않는다 (R17-3)")
        if c.get("check_type") in ("web", "numeric", "repo"):  # R17-5
            h = c.get("source_hint")
            if not (is_repo_hint(h) or norm_url(h) in ev):
                errs.append(f"{cid}: source_hint는 evidence의 1차 출처 URL이거나 repo 경로여야 한다 (R17-5): {h!r}")
    return errs


def cmd_validate(a):
    report = []
    for x in load_all(a.adr_dir):
        errs, warns = validate_fm(x["fm"])
        errs += validate_draft(x["fm"], read_adr(x["file"])[1])
        report.append({"id": x["id"], "file": x["file"], "errors": errs, "warnings": warns})
    out({"ok": not any(r["errors"] for r in report), "adrs": report})
    sys.exit(0 if not any(r["errors"] for r in report) else 1)


def norm(s):
    return re.sub(r"\s+", " ", (s or "").strip().lower())


_TECH_SEP = re.compile(r"[-_.\s]+")


def norm_tech(s):
    """기술 이름 → 비교 키 (R14 · R7, HYO-284). 데이터 등록부와 같은 규칙: 앞뒤 공백을 떼고 [-_.\\s]+ → "-", 소문자
    (registry/lookup.normalize, docs/design/data-registry.md §5-5 — 이 스크립트는 ADR repo로 따로 배포돼 registry를 import하지 못해
    옮겨 둔다. test_radar가 두 규칙을 대조한다). 실측 12/07: `EmbeddingGemma 2`와 기존 ADR의 `embeddinggemma-2`를 다른 기술로 봐
    같은 결정의 초안이 또 나왔다. 이름 자체가 다른 같은 기술(제품 이름 ↔ 패키지 이름)은 규칙이 아니라 등록부의 별칭 몫이다(tech_relation)."""
    return _TECH_SEP.sub("-", (s or "").strip()).lower()


_REGISTRY = {}


def registry_path():
    """데이터 등록부 조회표 registry.json 위치 (HYO-285). env RADAR_REGISTRY(빈 값 = 쓰지 않음) → 스킬 폴더
    (scripts/deploy_skill.py가 ADR repo에 같이 복사한다) → 이 레포 registry/. 없으면 None — 정규화로만 비교한다."""
    env = os.environ.get("RADAR_REGISTRY")
    if env is not None:
        return env or None
    skill = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for p in (os.path.join(skill, "registry.json"), os.path.join(skill, "..", "..", "..", "registry", "registry.json")):
        if os.path.exists(p):
            return os.path.normpath(p)
    return None


def load_registry():
    """registry.json → (정규화 이름 → 기술 ID, 기술 ID → broader · partOf ID들). registry/lookup.py를 import하지 않는 것은
    이 스크립트가 ADR repo로 따로 배포되기 때문이다 — JSON만 읽는다. 못 읽으면 알리고 빈 등록부."""
    p = registry_path()
    if p not in _REGISTRY:
        names, up = {}, {}
        if p:
            try:
                with open(p, encoding="utf-8") as fh:
                    doc = json.load(fh)
                names = (doc.get("names") or {}).get("Technology") or {}
                up = {oid: (o.get("broader") or []) + (o.get("partOf") or [])
                      for oid, o in (doc.get("objects") or {}).items() if "Technology" in (o.get("types") or [])}
            except (OSError, ValueError) as e:
                sys.stderr.write(f"jhs: 등록부를 못 읽었다 ({p}: {e}) — 기술 이름을 정규화로만 비교한다\n")
        _REGISTRY[p] = (names, up)
    return _REGISTRY[p]


def _lineage(oid, up):
    """기술 ID와 그 위(broader · partOf를 따라 끝까지)."""
    seen, todo = set(), [oid]
    while todo:
        x = todo.pop()
        if x not in seen:
            seen.add(x)
            todo += up.get(x) or []
    return seen


def tech_relation(a, b):
    """두 기술 이름 → "same" · "related" · None (R14 · R7, HYO-285 — 설계 docs/design/data-registry.md §5-2 가안).

    same     등록부에서 같은 기술 ID(prefLabel · altLabel · hiddenLabel)거나, 등록부에 없으면 정규화 이름이 같다 → R14가 막는다
    related  등록부에서 broader(한 종류) · partOf(일부)로 이어진다 — 위 · 아래 · 형제(Gemini 4 Neon ↔ Carbon).
             다른 결정일 수 있어 막지 않고 related로 알린다 (사용자 12/07)
    """
    names, up = load_registry()
    na, nb = norm_tech(a), norm_tech(b)
    ia, ib = names.get(na), names.get(nb)
    if (ia or "=" + na) == (ib or "=" + nb):
        return "same"
    if ia and ib and _lineage(ia, up) & _lineage(ib, up):
        return "related"
    return None


def cmd_match(a):
    """R7(F-CAPTURE) / R14(F-DETECT) 동일성 판정.

    exact  = (technology, component, use) 셋 다 일치 → link/supersede 후보 (R7)
    overlap = technology 같고 component 겹침 → DETECT가 건너뜀 (R14)
              단, 의존성 릴리스 대응형 ADR(use 「의존성 릴리스 <버전> 대응」)은 --release가 그 버전과 같을 때만 overlap.
              다른 릴리스·릴리스 아닌 소식이면 responses로 돌려준다 → 새 초안, 본문에 「이전 대응」 (R14 변경 2026-10-23, HYO-136)
    related = technology 같거나 component 같음 → 신규 초안 본문에 적을 ID
              등록부에서 broader · partOf로 이어진 기술(위 · 아래 · 형제)도 related_technology: true로 넣는다 — 막지는 않는다
    「technology 같음」 = tech_relation이 same — 등록부 별칭으로 같은 ID이거나, 등록부에 없으면 정규화 이름이 같다 (HYO-285)
    use 일치는 정규화한 문자열 비교다. 의미가 같은데 표현이 다르면 모델이 기존 ADR의
    use 문구를 그대로 가져와 다시 호출해야 한다 — 그 판단은 여기서 하지 않는다.
    """
    exact, overlap, responses, related = [], [], [], []
    release = norm_release(a.release)
    for x in load_all(a.adr_dir):
        fm = x["fm"] or {}
        rel_tech = tech_relation(fm.get("technology"), a.technology)
        same_tech = rel_tech == "same"
        comps = {(norm(e.get("repo")), norm(e.get("component"))) for e in fm.get("affected") or []}
        same_comp = (norm(a.repo), norm(a.component)) in comps
        if same_tech and same_comp:
            done = response_release(fm.get("use"))
            if done is not None and done != release:
                responses.append({"id": x["id"], "release": done})
            else:
                overlap.append(x["id"])
            if a.use is not None and norm(fm.get("use")) == norm(a.use):
                exact.append(x["id"])
        if same_tech or same_comp or rel_tech == "related":
            related.append({"id": x["id"], "status": fm.get("status"), "technology": fm.get("technology"),
                            "use": fm.get("use"), "same_technology": same_tech, "same_component": same_comp,
                            **({"related_technology": True} if rel_tech == "related" else {})})
    out({"exact": exact, "overlap": overlap, "responses": responses, "related": related})


def prior_map(fm):
    return {r.get("condition_id"): r for r in (fm.get("revisit_last_checked") or [])}


def last_determined(prev):
    """직전 확정 결과(met/not_met). undetermined를 거쳐도 이어받는다 (R4 개정).

    `last_determined` 필드가 없는 옛 기록은 result가 확정값이면 그것을 쓴다 — undetermined였으면 모른다(None).
    """
    if prev is None:
        return None
    if "last_determined" in prev:
        return prev["last_determined"]
    return prev.get("result") if prev.get("result") in DETERMINED else None


def cmd_decide(a):
    """이번 실행의 판정 결과 → 기록·알림 결정. 모델의 판정을 규칙으로 걸러낸다.

    results.json: [{"adr","condition_id","result","reason","evidence":[{url,source_type}],
                    "observed_value": <numeric일 때>, "change_date": <met 근거 변화의 날짜, 선택 — R19>}]
    """
    now = a.now or dt.datetime.now().astimezone().isoformat(timespec="seconds")
    # 결과는 stdin("-")으로 받는 것을 기본으로 한다 — 고정 임시 파일은 병렬 실행끼리 덮어쓴다 (스모크 실측)
    results = load_json_arg(a.results)
    by_adr = {x["id"]: x for x in load_all(a.adr_dir)}
    served = None
    log = os.environ.get("RADAR_SERVED_LOG")
    if os.environ.get("RADAR_SNAPSHOT_DIR") and log and os.path.exists(log):
        served = {l.strip() for l in open(log, encoding="utf-8") if l.strip()}

    decided, changed, alerts, overrides = [], [], [], []
    seen = set()
    for r in results:
        adr = by_adr.get(r.get("adr"))
        if not adr:
            overrides.append({"adr": r.get("adr"), "rule": "unknown_adr", "action": "dropped"})
            continue
        fm = adr["fm"] or {}
        cond = {c.get("id"): c for c in fm.get("revisit_when") or []}.get(r.get("condition_id"))
        if not cond:
            overrides.append({"adr": r["adr"], "condition_id": r.get("condition_id"), "rule": "unknown_condition", "action": "dropped"})
            continue
        if not in_scope(fm, cond):  # R13 — 조건 단위 (watch: always 개정)
            overrides.append({"adr": r["adr"], "condition_id": cond["id"], "rule": "R13", "action": "dropped", "status": fm.get("status")})
            continue
        seen.add((r["adr"], cond["id"]))
        res, reason = r.get("result"), r.get("reason")
        ev = [e for e in (r.get("evidence") or []) if isinstance(e, dict) and e.get("url")]

        # INV-2: 스냅숏 모드에서는 이번 실행에 실제로 제공된 URL만 근거로 인정
        if served is not None:
            dropped = [e["url"] for e in ev if e["url"] not in served and not e["url"].startswith("repo:")]
            if dropped:
                overrides.append({"adr": r["adr"], "condition_id": cond["id"], "rule": "INV-2", "dropped_urls": dropped})
            ev = [e for e in ev if e["url"] in served or e["url"].startswith("repo:")]

        if cond.get("check_type") == "human":  # R5
            if res != "undetermined" or reason != "human":
                overrides.append({"adr": r["adr"], "condition_id": cond["id"], "rule": "R5", "from": res})
            res, reason, ev = "undetermined", "human", []
        elif cond.get("check_type") == "numeric":
            # numeric 판정은 스크립트만 한다 — 모델이 넘긴 result는 무시한다.
            # 배치 실측: 모델이 "비교는 decide가 한다"를 result=undetermined로 표현해 기록이 오염됐다.
            t = cond.get("threshold") or {}
            v = r.get("observed_value")
            if isinstance(v, (int, float)) and not isinstance(v, bool) and t.get("op") in OPS and isinstance(t.get("value"), (int, float)):
                computed = "met" if OPS[t["op"]](v, t["value"]) else "not_met"
                if res in ("met", "not_met") and computed != res:
                    overrides.append({"adr": r["adr"], "condition_id": cond["id"], "rule": "threshold", "from": res, "to": computed,
                                      "observed_value": v, "threshold": t})
                res = computed
            else:  # 값을 못 읽었으면 판정하지 않는다 (R1)
                if res in ("met", "not_met"):
                    overrides.append({"adr": r["adr"], "condition_id": cond["id"], "rule": "R1", "from": res, "why": "observed_value 없음"})
                res, reason = "undetermined", reason or "metric_missing"

        if res == "met" and not any(e.get("source_type") in SOURCE_TYPES - {"community"} for e in ev):  # R2
            overrides.append({"adr": r["adr"], "condition_id": cond["id"], "rule": "R2", "from": "met"})
            res, reason = "undetermined", "non-community evidence missing"
        # R19 (HYO-283): 충족 근거가 된 변화가 결정 날짜보다 앞서면 결정 때 이미 있던 변화다 — 새 사건이 아니다.
        # 실측 2026-12-07: ADR 0002(결정 2026-09-28) c1이 2025-11-19 AWS 공지로 met → 알림. 날짜를 안 준 판정(스킬 · 예전 기록)은 그대로 둔다
        decided_on, changed_on = iso_day(fm.get("date")), iso_day(r.get("change_date"))
        if res == "met" and cond.get("check_type") != "numeric" and decided_on and changed_on and changed_on < decided_on:
            overrides.append({"adr": r["adr"], "condition_id": cond["id"], "rule": "R19", "from": "met", "to": "not_met",
                              "change_date": changed_on, "decided": decided_on})
            res = "not_met"
        if res not in RESULTS:
            overrides.append({"adr": r["adr"], "condition_id": cond["id"], "rule": "R1", "from": res})
            res, reason = "undetermined", reason or "invalid result"
        if res == "undetermined" and not reason:
            reason = "unspecified"
        if res != "undetermined":
            reason = None

        prev = prior_map(fm).get(cond["id"])
        prev_det = last_determined(prev)
        entry = {"condition_id": cond["id"], "checked_at": now, "result": res, "reason": reason,
                 "evidence_urls": [e["url"] for e in ev] if res != "undetermined" else [],
                 "last_determined": res if res in DETERMINED else prev_det}
        is_change = prev is None or prev.get("result") != res  # R3 (결과 기준), R15 (prior 없음 = 변화)
        decided.append({"adr": r["adr"], **entry, "changed": is_change,
                        "prior": None if prev is None else prev.get("result")})
        if is_change:
            changed.append((r["adr"], entry))
        # R4 (2026-09-30 개정): 직전 **확정** 결과가 met이 아닐 때만 — undetermined는 정보가 없으니 건너뛴다.
        # met → undetermined(403 한 주) → met에 알림이 두 번 나가던 재알림(틈 ①)을 막는다. met → not_met → met은 다시 알린다.
        if res == "met" and prev_det != "met":
            alerts.append({"adr": r["adr"], "condition_id": cond["id"], "kind": "issue",
                           "evidence_urls": entry["evidence_urls"]})

    # 확인 범위 안인데 결과가 안 온 조건 — 조용히 빠지지 않게 undetermined로 채운다 (R1)
    # --only: 이번 실행이 확인하기로 한 조건만 (지난 실행에서 모델 오류로 끝난 조건만 다시 판정 — HYO-281). 그 밖의 조건은 이번 실행의
    # 확인 범위가 아니다 — 채우면 지난 실행의 확정 결과를 「not checked」로 덮는다. 범위 안에서 결과가 안 온 조건은 그대로 채운다
    only = {tuple(x.split(":", 1)) for x in a.only.split(",") if ":" in x} if getattr(a, "only", None) is not None else None
    for aid, x in by_adr.items():
        fm = x["fm"] or {}
        for c in scoped_conditions(fm):
            if (aid, c.get("id")) in seen or (only is not None and (aid, c.get("id")) not in only):
                continue
            human = c.get("check_type") == "human"
            prev = prior_map(fm).get(c.get("id"))
            entry = {"condition_id": c.get("id"), "checked_at": now, "result": "undetermined",
                     "reason": "human" if human else "not checked", "evidence_urls": [],
                     "last_determined": last_determined(prev)}
            if not human:
                overrides.append({"adr": aid, "condition_id": c.get("id"), "rule": "R1", "why": "결과 누락"})
            is_change = prev is None or prev.get("result") != "undetermined"
            decided.append({"adr": aid, **entry, "changed": is_change, "prior": None if prev is None else prev.get("result")})
            if is_change:
                changed.append((aid, entry))

    updates = {}
    for aid, entry in changed:
        updates.setdefault(aid, []).append(entry)
    decision = {"now": now, "adrs_checked": sorted({d["adr"] for d in decided}), "results": decided,
                "pr_needed": bool(changed), "updates": updates, "alerts": alerts, "overrides": overrides}
    decision["files_written"] = write_updates(a.adr_dir, updates) if a.apply else []
    out(decision)


def cmd_apply(a):
    """decide의 updates만 ADR에 쓴다. revisit_last_checked 외 필드는 건드리지 않는다 (R8)."""
    d = load_json_arg(a.decision)
    out({"files_written": write_updates(a.adr_dir, d.get("updates") or {})})


def write_updates(adr_dir, updates):
    by_adr = {x["id"]: x for x in load_all(adr_dir)}
    written = []
    for aid, entries in updates.items():
        x = by_adr[aid]
        text = open(x["file"], encoding="utf-8").read()
        m = FM.match(text)
        fm = yaml.safe_load(m.group(1)) or {}
        before_status = fm.get("status")
        lc = {r.get("condition_id"): r for r in fm.get("revisit_last_checked") or []}
        for e in entries:
            lc[e["condition_id"]] = {k: v for k, v in e.items() if v is not None or k == "reason"}
        order = [c.get("id") for c in fm.get("revisit_when") or []]
        fm["revisit_last_checked"] = [lc[k] for k in order if k in lc] + [v for k, v in lc.items() if k not in order]
        assert fm.get("status") == before_status  # R8
        new = "---\n" + yaml.safe_dump(fm, allow_unicode=True, sort_keys=False).rstrip() + "\n---\n" + m.group(2)
        open(x["file"], "w", encoding="utf-8", newline="\n").write(new)
        written.append(x["file"])
    return written


def cmd_next_id(a):
    ids = [int(x["id"]) for x in load_all(a.adr_dir) if x["id"]]
    out({"next_id": f"{(max(ids) + 1) if ids else 1:04d}"})


def append_line(path, line):
    """여러 프로세스가 동시에 덧붙여도 줄이 섞이지 않게 잠그고 쓴다.

    2026-09-30 실측: LangGraph가 조건 판정을 병렬로 돌리자 served.log가 4줄 → 3줄 + 조각("uages")이 됐고,
    INV-2가 멀쩡한 근거 URL을 버려 met이 undetermined로 강등됐다. 스킬도 모델이 도구를 병렬로 부르면 같다.
    """
    data = (line + "\n").encode("utf-8")
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        if os.name == "nt":
            import msvcrt
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_LOCK, 1)  # 0번 바이트를 뮤텍스로 — 쓰기는 O_APPEND라 늘 끝에 붙는다
            try:
                os.write(fd, data)
            finally:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX)
            try:
                os.write(fd, data)
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def snapshot_dir():
    d = os.environ.get("RADAR_SNAPSHOT_DIR")
    if not d:
        sys.stderr.write("jhs snapshot: RADAR_SNAPSHOT_DIR가 없다 — 라이브 모드에서는 WebFetch/WebSearch를 쓴다\n")
        sys.exit(2)
    return d


# ── 코퍼스 검색 (HYO-201) ────────────────────────────────────────────
# RADAR_CORPUS = 얼린 코퍼스 items.jsonl 경로들(os.pathsep로 여럿). 없으면 search는 예전처럼 search.json을 돌려준다.
# 표준 라이브러리 BM25 — 스킬 배포 단위라 의존성을 늘리지 않는다. 다른 검색 방식은 이 자리를 바꿔 끼운다.

BM25_K1, BM25_B, TITLE_WEIGHT, SEARCH_K, SNIPPET = 1.2, 0.75, 3, 10, 240
TOKEN_RE = re.compile(r"[0-9a-z]+(?:[._+-][0-9a-z]+)*|[가-힣]+")


def corpus_files():
    return [p for p in (os.environ.get("RADAR_CORPUS") or "").split(os.pathsep) if p]


def tokens(text):
    out_ = []
    for t in TOKEN_RE.findall((text or "").lower()):
        out_.append(t)
        parts = re.split(r"[._+-]", t)
        if len(parts) > 1:
            out_ += [p for p in parts if p]                       # langchain-core → langchain · core 도
        if "가" <= t[0] <= "힣" and len(t) > 2:
            out_ += [t[i:i + 2] for i in range(len(t) - 1)]       # 한국어는 2글자 조각도 (조사가 붙어도 맞게)
    return out_


_CORPUS = None


def load_corpus():
    global _CORPUS
    if _CORPUS is None:
        items = {}
        for p in corpus_files():
            for line in open(p, encoding="utf-8"):
                if line.strip():
                    it = json.loads(line)
                    items[re.sub(r"^https?://", "", it.get("url") or "").rstrip("/")] = it   # 같은 URL은 뒤 주차가 이긴다
        _CORPUS = items
    return _CORPUS


def corpus_item(url):
    return load_corpus().get(url) if corpus_files() else None


def corpus_search(query, k=SEARCH_K):
    items = load_corpus()
    q = set(tokens(query))
    if not q:
        return []
    docs, df = [], {}
    for url, it in items.items():
        tf, title = {}, tokens(it.get("title"))
        body = tokens(it.get("text"))
        for t in title * TITLE_WEIGHT + body:
            if t in q:
                tf[t] = tf.get(t, 0) + 1
        n = len(title) * TITLE_WEIGHT + len(body)
        docs.append((url, it, tf, n))
        for t in tf:
            df[t] = df.get(t, 0) + 1
    N = len(docs) or 1
    avg = sum(d[3] for d in docs) / N or 1
    scored = []
    for url, it, tf, n in docs:
        s = 0.0
        for t, f in tf.items():
            idf = math.log(1 + (N - df[t] + 0.5) / (df[t] + 0.5))
            s += idf * f * (BM25_K1 + 1) / (f + BM25_K1 * (1 - BM25_B + BM25_B * n / avg))
        if s > 0:
            scored.append((s, url, it))
    scored.sort(key=lambda x: -x[0])
    res = []
    for s, url, it in scored[:k]:
        text = it.get("text") or ""
        low = text.lower()
        hit = min([i for i in (low.find(t) for t in q) if i >= 0] or [0])
        res.append({"url": url, "title": it.get("title"), "created_at": it.get("created_at"), "source": it.get("source"),
                    "score": round(s, 3), "snippet": text[max(0, hit - 60):max(0, hit - 60) + SNIPPET]})
    return res


GREP_MAX, GREP_LINES, GREP_LINE_CHARS = 30, 3, 200


def corpus_grep(pattern):
    """DCI(직접 코퍼스 탐색, HYO-201 2단계) — 정규식(대소문자 무시)이 제목·본문에 맞는 항목. 많이 맞은 순, 맞은 줄 몇 개."""
    try:
        rx = re.compile(pattern or "", re.IGNORECASE)
    except re.error as e:
        return {"pattern": pattern, "ok": False, "error": f"bad regex: {e}"}
    if not pattern:
        return {"pattern": pattern, "ok": False, "error": "empty pattern"}
    hits = []
    for url, it in load_corpus().items():
        lines = [ln for ln in [it.get("title") or ""] + (it.get("text") or "").splitlines() if rx.search(ln)]
        if lines:
            hits.append((len(lines), url, it, lines))
    hits.sort(key=lambda h: (-h[0], h[1]))
    return {"pattern": pattern, "ok": True, "total": len(hits), "truncated": len(hits) > GREP_MAX,
            "results": [{"url": url, "title": it.get("title"), "created_at": it.get("created_at"), "hits": n,
                         "lines": [ln.strip()[:GREP_LINE_CHARS] for ln in lines[:GREP_LINES]]}
                        for n, url, it, lines in hits[:GREP_MAX]]}


def cmd_snapshot(a):
    d = snapshot_dir()
    if a.op == "fetch":
        idx = json.load(open(os.path.join(d, "index.json"), encoding="utf-8"))
        url = re.sub(r"^https?://", "", a.arg or "").rstrip("/")
        ent = idx.get(url)
        item = corpus_item(url) if ent is None else None
        if item is not None:  # 코퍼스 검색으로 찾은 항목 — 얼린 코퍼스의 본문 (HYO-201)
            log = os.environ.get("RADAR_SERVED_LOG")
            if log:
                append_line(log, url)
            out({"url": url, "ok": True, "status": 200, "source_type_hint": None, "from": "corpus",
                 "body": f"# {item.get('title') or ''}\n\n{item.get('text') or ''}"})
            return
        if ent is None:
            out({"url": url, "ok": False, "status": 404, "error": "not in snapshot index"})
            return
        if ent.get("status", 200) != 200:
            out({"url": url, "ok": False, "status": ent["status"]})
            return
        body = open(os.path.join(d, ent["file"]), encoding="utf-8").read()
        log = os.environ.get("RADAR_SERVED_LOG")
        if log:
            append_line(log, url)
        out({"url": url, "ok": True, "status": 200, "source_type_hint": ent.get("source_type"), "body": body})
    elif a.op == "grep":
        out(corpus_grep(a.arg) if corpus_files() else {"pattern": a.arg, "ok": False, "error": "RADAR_CORPUS 없음 — 코퍼스 grep이 꺼져 있다"})
    elif a.op == "search":
        if corpus_files():
            out({"query": a.arg, "from": "corpus", "results": corpus_search(a.arg or "")})
            return
        p = os.path.join(d, "search.json")
        urls = json.load(open(p, encoding="utf-8")) if os.path.exists(p) else []
        out({"query": a.arg, "results": [{"url": u} for u in urls]})
    elif a.op == "feed":
        p = os.path.join(d, "feed.json")
        out(json.load(open(p, encoding="utf-8")) if os.path.exists(p) else [])


def main():
    p = argparse.ArgumentParser(prog="jhs")
    sp = p.add_subparsers(dest="cmd", required=True)
    s = sp.add_parser("list"); s.add_argument("adr_dir"); s.add_argument("--in-scope", action="store_true"); s.set_defaults(f=cmd_list)
    s = sp.add_parser("validate"); s.add_argument("adr_dir"); s.set_defaults(f=cmd_validate)
    s = sp.add_parser("match"); s.add_argument("adr_dir")
    for k in ("--technology", "--repo", "--component"):
        s.add_argument(k, required=True)
    s.add_argument("--use"); s.add_argument("--release", help="detect 의존성 릴리스 후보의 버전 (R14 대응형 ADR과 같은 릴리스인지)"); s.set_defaults(f=cmd_match)
    s = sp.add_parser("decide"); s.add_argument("adr_dir"); s.add_argument("results", help="결과 JSON 경로 또는 - (stdin)"); s.add_argument("--now")
    s.add_argument("--apply", action="store_true", help="updates를 바로 ADR에 쓴다 (decide+apply 원자화)")
    s.add_argument("--only", help="이번 실행의 확인 범위 ADR:조건,… — 결과 없는 조건 채우기(R1)를 이 안에서만 (HYO-281)"); s.set_defaults(f=cmd_decide)
    s = sp.add_parser("apply"); s.add_argument("adr_dir"); s.add_argument("decision"); s.set_defaults(f=cmd_apply)
    s = sp.add_parser("next-id"); s.add_argument("adr_dir"); s.set_defaults(f=cmd_next_id)
    s = sp.add_parser("snapshot"); s.add_argument("op", choices=["fetch", "search", "grep", "feed"]); s.add_argument("arg", nargs="?"); s.set_defaults(f=cmd_snapshot)
    a = p.parse_args()
    a.f(a)


if __name__ == "__main__":
    main()
