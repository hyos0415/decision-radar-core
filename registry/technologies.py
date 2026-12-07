"""기술 분류 검사 (HYO-285) — ADR repo 루트 radar-technologies.yaml(YAML-LD)을 RDF로 읽어 SHACL로 검사한다.

  python -m registry.technologies ../adr/radar-technologies.yaml     # 같은 폴더의 radar-slots.yaml로 자리도 확인

데이터는 ADR repo에 있다 — 내 결정에 대한 데이터라서(사용자 2026-12-07). 이 레포에는 스키마(ontology.ttl · shapes.ttl)와 검사만 둔다.
실행 경로(radar.py match · validate)는 RDF 도구 없이 같은 파일을 그냥 YAML로 읽는다 — 그래서 "@context"는 radar.py TECH_CONTEXT
그대로여야 한다(registry/tests가 대조한다). 여기는 빌드 · 테스트용이라 rdflib · pySHACL을 쓴다 (registry/requirements.txt).

읽는 법: YAML-LD = JSON-LD를 YAML로 적은 것. YAML을 읽어 JSON으로 바꾼 뒤 rdflib의 JSON-LD 파서에 넣는다(YAML-LD 전용 파서가 필요 없다).
SHACL은 추론 없이 돈다 (registry/build.py와 같은 이유 — 설계 §3).
"""
import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if __package__ in (None, ""):
    sys.path.insert(0, str(HERE.parent))
from registry import build  # noqa: E402

SLOT_NS = build.BASE + "/slot/"


def graph(doc, slot_ids=()):
    """YAML-LD 문서(dict) → rdflib Graph. slot_ids가 있으면 그 자리들을 radar:Slot 개체로 더한다 (자리 원본은 radar-slots.yaml)."""
    from rdflib import RDF, Graph, Namespace, URIRef
    g = Graph().parse(data=json.dumps(doc, ensure_ascii=False), format="json-ld")
    R = Namespace(build.NS)
    for s in slot_ids:
        g.add((URIRef(SLOT_NS + s), RDF.type, R.Slot))
    return g


def slot_ids(slots_path):
    import yaml
    p = Path(slots_path)
    if not p.exists():
        return None
    return [s["id"] for s in (yaml.safe_load(p.read_text(encoding="utf-8")) or {}).get("slots") or [] if isinstance(s, dict)]


def check_doc(doc, slots=()):
    """→ (통과?, SHACL 보고). 자리를 주지 않으면 slots 값은 모두 「없는 자리」로 걸린다."""
    ont, _, shapes = build.load_graphs()
    return build.validate(graph(doc, slots), shapes, ont)


def check_file(path, slots_path=None):
    import yaml
    path = Path(path)
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    sp = Path(slots_path) if slots_path else path.parent / "radar-slots.yaml"
    slots = slot_ids(sp)
    if slots is None:
        raise FileNotFoundError(f"자리 파일이 없다: {sp}")
    return check_doc(doc, slots)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="registry/technologies.py", description=__doc__.split("\n")[0])
    ap.add_argument("path", help="radar-technologies.yaml")
    ap.add_argument("--slots", help="radar-slots.yaml (기본: 같은 폴더)")
    a = ap.parse_args(argv)
    ok, report = check_file(a.path, a.slots)
    print("기술 분류 SHACL 검사 통과" if ok else report)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
