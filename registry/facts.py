"""사실 저장소 검사 (HYO-306) — ADR repo 루트 radar-facts.yaml(YAML-LD)을 RDF로 읽어 SHACL로 검사하고 코드 검사를 더한다.

  python -m registry.facts ../adr/radar-facts.yaml     # 같은 폴더의 radar-technologies.yaml로 tech 참조도 확인

데이터는 ADR repo에 있다 — 사람이 PR로 merge한 것이 원본이다(원본은 git, docs/design/db.md). 이 레포에는 스키마(ontology.ttl · shapes.ttl)와 검사만 둔다.
실행 경로(진단의 known-facts 증거 · 반영 도구 roles/ops/record_facts.py)는 RDF 도구 없이 같은 파일을 그냥 YAML로 읽는다 — 그래서 "@context"는
이 파일의 FACT_CONTEXT 그대로여야 한다(registry/tests/test_facts.py가 대조한다). rdflib · pySHACL은 이 파일의 검사에서만 쓴다(함수 안에서 불러온다).

검사 두 층 (둘 다 통과해야 한다 — 서로의 안전망이 아니다. 시험은 SHACL만으로 걸리는 것과 코드만으로 걸리는 것을 따로 본다)
  SHACL (shapes.ttl, 추론 없음)  필수 칸 하나씩 · 날짜 형식(xsd:date) · 확인일 < 유효 기간 끝 · https 주소 · 인용 12글자 이상 · tech가 있으면 등록된 기술
  코드 (code_errors)            @context가 정해진 모양 · @id 모양 · 중복 · 모르는 키 · 글자가 아닌 값(따옴표 빠짐) · 출처 host가 허용 도메인 안 · 유효 기간 ≤ 확인일 + 180일
허용 도메인은 찾기 정책 roles/ops-lookup.yaml의 web.allow_domains — 찾기 세션이 열 수 있는 곳만 출처가 된다.
"""
import argparse
import datetime as dt
import json
import re
import sys
import urllib.parse
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
if __package__ in (None, ""):
    sys.path.insert(0, str(REPO))
import yaml  # noqa: E402

from registry import build  # noqa: E402
from registry.lookup import normalize  # noqa: E402

FACT_FILE = "radar-facts.yaml"
TECH_FILE = "radar-technologies.yaml"
POLICY = REPO / "roles" / "ops-lookup.yaml"
MAX_DAYS = 180
MIN_QUOTE = 12

# 파일의 "@context" — 이 모양 그대로여야 한다(코드 검사). radar-technologies.yaml의 TECH_CONTEXT와 같은 방식이다.
# 속성 이름은 technology다 — `tech`는 접두(tech:openai)로 이미 쓰여서, 같은 이름을 속성으로 정의하면 접두가 깨진다(JSON-LD 1.1 §4.1.2).
FACT_CONTEXT = {
    "skos": "http://www.w3.org/2004/02/skos/core#",
    "rdfs": "http://www.w3.org/2000/01/rdf-schema#",
    "xsd": "http://www.w3.org/2001/XMLSchema#",
    "radar": build.NS,
    "tech": build.BASE + "/tech/",
    "fact": build.BASE + "/fact/",
    "Fact": "radar:Fact",
    "about": "radar:about",
    "technology": {"@id": "radar:technology", "@type": "@id"},
    "claim": "radar:claim",
    "source": {"@id": "radar:source", "@type": "@id"},
    "quote": "radar:quote",
    "checked": {"@id": "radar:checked", "@type": "xsd:date"},
    "validUntil": {"@id": "radar:validUntil", "@type": "xsd:date"},
    "foundBy": "radar:foundBy",
    "lookup": "radar:lookup",
}
REQUIRED = ("about", "claim", "source", "quote", "checked", "validUntil")
OPTIONAL = ("technology", "foundBy", "lookup")
FACT_KEYS = {"@id", "@type"} | set(REQUIRED) | set(OPTIONAL)
ID_RE = re.compile(r"^fact:[a-z0-9가-힣]+(?:-[a-z0-9가-힣]+)*-\d+$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

HEADER = """# 찾은 사실 — 공개 웹에서 찾아 출처 · 원문 인용 · 확인일 · 유효 기간을 붙인 사실 (decision-radar HYO-306, 설계 docs/design/role-ops.md §9)
#
# 누가 쓰나: 운영 역할의 찾기 세션이 낸 `record_fact` 제안을 반영 도구(`python -m roles.ops.record_facts`)가 이 파일 끝에 줄 단위로 덧붙이고,
#   사람이 PR로 본 뒤 merge한다. merge된 것이 원본이다 — 다음 진단이 이 파일을 읽어 「유효한 사실」은 근거로, 「만료된 사실」은 다시 찾을 대상으로 본다.
#   대상은 대개 등록부(radar-technologies.yaml)에 없는 새 기술 · 요금제다 — 그래서 about은 공개 이름(글자)이고, 등록된 기술이면 반영 도구가 technology를 붙인다.
#
# 칸: about 무엇에 대한 · claim 사실 한 문장 · source 원문 주소(https, 찾기 정책 허용 도메인) · quote 그 주소의 원문 그대로의 문장(12글자 이상)
#     checked 확인일 · validUntil 이 날까지 믿는다(확인일 + 180일 이하) · foundBy 찾은 곳 · lookup 질문 글(선택)
#
# 쓰는 규칙 (registry/facts.py가 검사한다):
#   - 글자 값은 전부 따옴표로 감싼다. 파이썬 PyYAML은 YAML 1.1이라 따옴표 없는 2026-12-11 · no · on이 글자가 아닌 값이 된다
#   - "@context"는 고치지 않는다. 진단 · 반영 도구가 이 모양 그대로를 그냥 YAML로 읽는다
#   - @id는 한 번 정하면 바꾸지 않는다 (fact:<about의 정규화 이름>-<번호>)
#   - 사실을 손으로 고치지 않는다 — 틀렸거나 만료됐으면 다시 찾기로 갱신한다(같은 about · 같은 출처면 반영 도구가 quote · checked · validUntil · foundBy만 고친다). 못 믿으면 개체를 지우는 PR로
# 검사: decision-radar에서 `python -m registry.facts ../adr/radar-facts.yaml`
"""


def context_lines():
    """FACT_CONTEXT → "@context" 아래 줄들 (radar-technologies.yaml과 같은 모양: 글자 값은 따옴표, 개체 값은 한 줄 흐름 모양)."""
    out = []
    for k, v in FACT_CONTEXT.items():
        if isinstance(v, dict):
            out.append(f"  {k}: " + "{" + ", ".join(f"{json.dumps(a)}: {json.dumps(b)}" for a, b in v.items()) + "}")
        else:
            out.append(f"  {k}: {json.dumps(v, ensure_ascii=False)}")
    return out


def new_file_text():
    """아무것도 없을 때의 새 파일 — 머리 주석 + @context + 빈 @graph(뒤에 개체가 줄 단위로 붙는다)."""
    return HEADER + '\n"@context":\n' + "\n".join(context_lines()) + '\n\n"@graph":\n'


# ── 글자 · 이름 ─────────────────────────────────────────────────────

def slug(about):
    """about → @id에 쓰는 이름. 소문자 · 영숫자 · 한글만 남기고 나머지는 -로."""
    s = re.sub(r"[^a-z0-9가-힣]+", "-", (about or "").strip().lower()).strip("-")
    return s or "fact"


def next_id(about, ids):
    """같은 이름 번호 중 가장 큰 것 + 1."""
    base = slug(about)
    top = 0
    for i in ids:
        m = re.match(rf"^fact:{re.escape(base)}-(\d+)$", i or "")
        if m:
            top = max(top, int(m.group(1)))
    return f"fact:{base}-{top + 1}"


def allow_hosts():
    pol = yaml.safe_load(POLICY.read_text(encoding="utf-8"))
    return tuple(str(h).lower() for h in pol["web"]["allow_domains"])


def source_problem(url, allow=None):
    """출처 주소 → 문제 글(없으면 None). https · userinfo 없음 · 443 · host가 허용 도메인과 정확히 같다."""
    allow = allow if allow is not None else allow_hosts()
    try:
        u = urllib.parse.urlsplit(url)
        port = u.port
    except ValueError:
        return "주소를 읽을 수 없다"
    if u.scheme != "https":
        return "https만"
    if u.username is not None or u.password is not None or "@" in u.netloc:
        return "userinfo가 있다"
    if port not in (None, 443):
        return "443 아닌 포트"
    if (u.hostname or "").lower() not in allow:
        return f"허용 도메인(roles/ops-lookup.yaml web.allow_domains) 밖 — {u.hostname}"
    return None


# ── 그냥 YAML로 읽기 (RDF 없음) ─────────────────────────────────────

def read_doc(path):
    """파일 → (doc, 오류 글). 없으면 (None, None)이 아니라 오류가 아닌 (None, "없다")."""
    p = Path(path)
    if not p.exists():
        return None, "없다"
    try:
        return yaml.safe_load(p.read_text(encoding="utf-8")), None
    except (OSError, yaml.YAMLError) as e:
        return None, f"읽지 못했다: {e}"


def entries(doc):
    """@graph의 매핑 개체들 (모양이 틀리면 빈 목록)."""
    g = doc.get("@graph") if isinstance(doc, dict) else None
    return [e for e in g if isinstance(e, dict)] if isinstance(g, list) else []


def tech_ids(tech_doc):
    """radar-technologies.yaml → @id 집합."""
    return {e["@id"] for e in entries(tech_doc) if isinstance(e.get("@id"), str)}


def tech_names(tech_doc):
    """정규화 라벨(label · alt · hidden) → @id. 같은 이름이 서로 다른 기술이면 그 이름은 뺀다(애매하면 붙이지 않는다)."""
    out, dup = {}, set()
    for e in entries(tech_doc):
        oid = e.get("@id")
        if not isinstance(oid, str):
            continue
        labs = [e.get("label")] + list(e.get("alt") or []) + list(e.get("hidden") or [])
        for lab in labs:
            if isinstance(lab, str) and lab.strip():
                n = normalize(lab)
                if out.get(n, oid) != oid:
                    dup.add(n)
                out[n] = oid
    return {n: i for n, i in out.items() if n not in dup}


def tech_for(about, tech_doc):
    """about이 등록된 기술의 이름(radar.py와 같은 정규화)이면 그 @id, 아니면 None."""
    return tech_names(tech_doc).get(normalize(about)) if tech_doc else None


def read_tech(adr_dir):
    doc, err = read_doc(Path(adr_dir) / TECH_FILE)
    return doc if err is None and isinstance(doc, dict) else None


def split_by_date(doc, today):
    """검사를 통과했다고 보는 문서 → (valid, expired). 유효 = validUntil이 오늘 이후(오늘 포함), 만료 = 그 전. 날짜를 못 읽는 개체는 만료로 본다(근거로 쓰지 않는 쪽)."""
    t = today.isoformat() if isinstance(today, dt.date) else str(today)
    valid, expired = [], []
    for e in entries(doc):
        v = e.get("validUntil")
        (valid if isinstance(v, str) and DATE_RE.match(v) and v >= t else expired).append(e)
    return valid, expired


# ── 코드 검사 ───────────────────────────────────────────────────────

def code_errors(doc, allow=None):
    """SHACL이 못 보는 것 → 오류 목록. 문서가 매핑이 아니거나 @graph가 목록이 아니면 그것만 돌려준다."""
    if not (isinstance(doc, dict) and isinstance(doc.get("@graph"), list)):
        return ["최상위는 \"@context\"와 \"@graph\"(목록)를 가진 매핑이어야 한다"]
    errs = []
    if doc.get("@context") != FACT_CONTEXT:
        errs.append("\"@context\"가 정해진 모양과 다르다 — registry/facts.py FACT_CONTEXT와 같아야 그냥 YAML로 읽을 수 있다")
    allow = allow if allow is not None else allow_hosts()
    seen = set()
    for i, e in enumerate(doc["@graph"]):
        where = f"@graph[{i}]"
        if not isinstance(e, dict):
            errs.append(f"{where}: 매핑이 아니다")
            continue
        oid = e.get("@id")
        where = oid if isinstance(oid, str) else where
        if not (isinstance(oid, str) and ID_RE.match(oid)):
            errs.append(f"{where}: @id는 fact:<이름>-<번호> 모양의 글자")
        elif oid in seen:
            errs.append(f"{oid}: @id가 겹친다")
        else:
            seen.add(oid)
        if e.get("@type") != "Fact":
            errs.append(f"{where}: \"@type\"은 \"Fact\"")
        for k in sorted(set(e) - FACT_KEYS):
            errs.append(f"{where}: 모르는 키 {k!r} (쓸 수 있는 키: {sorted(FACT_KEYS - {'@id', '@type'})})")
        for k in REQUIRED + OPTIONAL:
            if k in e and not isinstance(e[k], str):
                errs.append(f"{where}: {k}가 글자가 아니다 — 따옴표로 감쌌나 (YAML 1.1: 2026-12-11 · no · on은 글자가 아니다): {e[k]!r}")
        src = e.get("source")
        if isinstance(src, str):
            why = source_problem(src, allow)
            if why:
                errs.append(f"{where}: source — {why}")
        for k in ("checked", "validUntil"):      # rdflib은 xsd:date에 「2026-12-11T10:00:00」도 받아들인다 — 날짜 모양은 코드가 따로 본다
            if isinstance(e.get(k), str) and not DATE_RE.match(e[k]):
                errs.append(f"{where}: {k}는 YYYY-MM-DD여야 한다 ({e[k]!r})")
        c, v = e.get("checked"), e.get("validUntil")
        if isinstance(c, str) and isinstance(v, str) and DATE_RE.match(c) and DATE_RE.match(v):
            try:
                days = (dt.date.fromisoformat(v) - dt.date.fromisoformat(c)).days
            except ValueError:
                errs.append(f"{where}: checked · validUntil을 날짜로 읽을 수 없다")
            else:
                if days > MAX_DAYS:
                    errs.append(f"{where}: validUntil이 확인일 + {days}일 — {MAX_DAYS}일을 넘는다")
    return errs


# ── SHACL ───────────────────────────────────────────────────────────

def _json_default(o):
    return str(o)       # 따옴표 빠진 날짜(datetime.date) 같은 것은 글로 바꿔 SHACL이 계속 돈다 — 코드 검사가 따로 걸러낸다


def graph(doc, tech_doc=None):
    """YAML-LD 문서(dict) → rdflib Graph. tech_doc가 있으면 그 기술들을 radar:Technology(+이름)로만 더한다 — 기술 파일 자체를 다시 검사하지 않는다."""
    import logging
    from rdflib import RDF, Graph, Namespace
    from rdflib.namespace import SKOS
    logging.getLogger("rdflib.term").setLevel(logging.ERROR)     # 형식이 틀린 날짜는 SHACL 보고가 말한다 — rdflib의 경고 · 추적 출력은 소음이다
    g = Graph().parse(data=json.dumps(doc, ensure_ascii=False, default=_json_default), format="json-ld")
    if tech_doc:
        R = Namespace(build.NS)
        tg = Graph().parse(data=json.dumps(tech_doc, ensure_ascii=False, default=_json_default), format="json-ld")
        for s in set(tg.subjects(RDF.type, R.Technology)):
            g.add((s, RDF.type, R.Technology))
            for o in tg.objects(s, SKOS.prefLabel):
                g.add((s, SKOS.prefLabel, o))
    return g


def shacl(doc, tech_doc=None):
    """→ (통과?, SHACL 보고). 코드 검사는 하지 않는다."""
    ont, _, shapes = build.load_graphs()
    return build.validate(graph(doc, tech_doc), shapes, ont)


def check_doc(doc, tech_doc=None, allow=None):
    """→ (통과?, 보고). 코드 검사 + SHACL."""
    errs = code_errors(doc, allow)
    ok = True
    report = ""
    if isinstance(doc, dict) and isinstance(doc.get("@graph"), list):
        ok, report = shacl(doc, tech_doc)
    if ok and not errs:
        return True, ""
    return False, "\n".join(errs + ([] if ok else [report]))


def check_file(path, tech_path=None, allow=None):
    path = Path(path)
    doc, err = read_doc(path)
    if err:
        return False, f"{path}: {err}"
    tp = Path(tech_path) if tech_path else path.parent / TECH_FILE
    tdoc, terr = read_doc(tp)
    if terr == "없다":
        tdoc = None
    elif terr:
        return False, f"{tp}: {terr}"
    return check_doc(doc, tdoc, allow)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="registry/facts.py", description=__doc__.split("\n")[0])
    ap.add_argument("path", help="radar-facts.yaml")
    ap.add_argument("--tech", help="radar-technologies.yaml (기본: 같은 폴더)")
    a = ap.parse_args(argv)
    ok, report = check_file(a.path, a.tech)
    print("사실 저장소 검사 통과" if ok else report)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
