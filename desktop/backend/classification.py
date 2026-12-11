"""상세 화면용 기술 분류. 안전 규칙층은 그대로 쓰고 표시 이름·관계만 보강한다."""

import os
import threading

import yaml

from radar.tech_classify import radar_module

_LOCK = threading.Lock()


def classification(ctx, technology):
    r = radar_module(ctx.radar_py)
    # tech_of의 경로 규칙과 동일하되 ctx 환경을 따른다 (전역 환경 변경 없음).
    path = ctx.env.get("RADAR_TECHNOLOGIES", os.path.join(ctx.adr_dir, "..", "..", r.TECH_FILE))
    if not path or not os.path.isfile(path):
        return None
    try:
        with _LOCK:
            # 앱이 켜진 동안 분류 파일이 바뀌어도 최신 검사 결과를 쓴다.
            r._TECH.pop(path, None)
            tech = r.load_technologies(path)
            if tech["errors"]:
                return None
            with open(path, encoding="utf-8") as f:
                nodes = {n["@id"]: n for n in yaml.safe_load(f)["@graph"]}
        oid = tech["names"].get(r.norm_tech(technology))
        if not oid:
            return {"known": False, "technology_id": None, "label": None,
                    "path": [], "siblings": [], "siblings_more": 0, "slots": []}

        def link(target, relation):
            return {"id": target, "label": nodes[target]["label"], "relation": relation}

        # 너비 우선: 가까운 상위부터, 다중 상위는 각 개체를 한 번만 표시한다.
        ancestors = r._lineage_from(tech["up"], tech["up"][oid])
        path_links, seen, todo = [], {oid}, [oid]
        for current in todo:
            for relation in ("broader", "partOf"):
                for parent in nodes[current].get(relation, []):
                    if parent in ancestors and parent not in seen:
                        seen.add(parent)
                        path_links.append(link(parent, relation))
                        todo.append(parent)

        peers = []
        parents = set(tech["up"][oid])
        for target in sorted(nodes, key=lambda k: (nodes[k]["label"], k)):
            if target == oid:
                continue
            for relation in ("broader", "partOf"):
                targets = set(nodes[target].get(relation, []))
                if oid in targets or parents & targets:
                    peers.append(link(target, relation))
                    break

        slot_path = ctx.env.get("RADAR_SLOTS") or os.path.join(ctx.adr_dir, "..", "..", r.SLOT_FILE)
        slot_names = {}
        if os.path.isfile(slot_path):
            with open(slot_path, encoding="utf-8") as f:
                slot_names = {"slot:" + s["id"]: s["name"] for s in yaml.safe_load(f)["slots"]}
        slots = []
        for slot in sorted(tech["slots"][oid]):
            alternatives = sorted(nodes[k]["label"] for k, ss in tech["slots"].items() if k != oid and slot in ss)
            slots.append({"id": slot, "name": slot_names.get(slot, slot),
                          "alternatives": alternatives[:8], "alternatives_more": max(0, len(alternatives) - 8)})
        return {"known": True, "technology_id": oid, "label": nodes[oid]["label"],
                "path": path_links, "siblings": peers[:8], "siblings_more": max(0, len(peers) - 8), "slots": slots}
    except (OSError, yaml.YAMLError, KeyError, TypeError, ValueError, AttributeError):
        # 분류 표시 실패는 ADR·Inbox 읽기를 막지 않는다.
        return None
