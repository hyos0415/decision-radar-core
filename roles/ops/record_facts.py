"""사실 반영 도구 (HYO-306 순서 2) — 찾기 세션의 `record_fact` 제안을 ADR repo `radar-facts.yaml`에 **로컬로** 덧붙인다. 위험도 A1(로컬 파일 쓰기만). 설계 docs/design/role-ops.md §9.

  python -m roles.ops.record_facts --week 2026-W50 [--ids L1,L2] [--adr ../adr] [--lookup-dir 폴더] [--dry-run]

입력 `~/.decision-radar/ops/<주>/lookup/`의 `fact-proposals.json`(+ lookups.json · web-log.jsonl · web/). 하는 일:
  1. 제안을 **다시 검사**한다 — 그 주 찾기의 web-log · 저장 원문으로 check_facts를 그대로 돌린다(인용이 그 주소의 원문에 글자 그대로 · 허용 도메인 · 유효 기간 ≤ 180일),
     확인일이 web-log에서 나온 값과 같은지도 본다. 사람이 fact-proposals.json을 손으로 고쳤으면 여기서 걸린다. **하나라도 걸리면 아무것도 쓰지 않는다**
  2. 줄 단위로 덧붙인다 — 기존 주석 · 순서 · 따옴표를 건드리지 않는다(YAML 덤프로 파일을 다시 쓰지 않는다. product/radar/tech_classify.py의 반영과 같은 방식).
     파일이 없으면 머리 주석 + @context로 만든다(registry/facts.py). 같은 about + 같은 출처가 이미 있으면 새 개체를 만들지 않고 그 개체의 quote · checked · validUntil · foundBy만 갱신한다(재확인).
     다른 출처면 새 개체. about이 등록부(radar-technologies.yaml)의 라벨 · 별칭과 맞으면 technology를 코드가 붙인다
  3. 쓴 뒤 registry/facts.py 검사를 돌려 실패하면 파일을 **원래대로 되돌리고** 실패를 보고한다
git 커밋 · push · PR은 하지 않는다 — 끝에 「ADR repo에서 확인 후 PR」 안내만 낸다 (자동 PR은 3단계). `--dry-run`은 아무것도 쓰지 않고 임시 폴더에서 검사까지만 본다.
종료 코드 0 = 반영(또는 dry-run 통과), 1 = 검사 실패 · 되돌림 · 입력 오류.
"""
import argparse
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if __package__ in (None, ""):
    sys.path.insert(0, str(REPO))

import yaml  # noqa: E402

from registry import facts as fx  # noqa: E402
from roles.ops import check_facts  # noqa: E402
from roles.ops import facts as factsmod  # noqa: E402

PROPOSAL_KEYS = {"kind", "lookup_id", "subject", "claim", "source_url", "quote", "checked", "valid_until"}
UPDATE_KEYS = ("quote", "checked", "validUntil", "foundBy")


def default_lookup_dir(week):
    return Path.home() / ".decision-radar" / "ops" / week / "lookup"


def default_adr():
    return Path(os.environ.get("RADAR_ADR_REPO") or REPO.parent / "adr")


def q(s):
    """글 → YAML 큰따옴표 값. JSON 글자열은 YAML 큰따옴표와 호환된다 — 줄 끝으로 읽히는 낱글자(U+0085 · U+2028 · U+2029)만 따로 이스케이프한다."""
    out = json.dumps(s, ensure_ascii=False)
    return out.replace("\u0085", "\\u0085").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def read_json(p):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


# ── 1. 제안을 다시 검사 ─────────────────────────────────────────────

def verify(lookup_dir, wanted):
    """고른 제안(목록) → 오류 목록. check_facts를 그 주 찾기의 원문 · 기록에 그대로 돌린다."""
    root = Path(lookup_dir)
    lookups = read_json(root / "lookups.json")
    if not isinstance(lookups, dict) or not isinstance(lookups.get("lookups"), list):
        return [f"{root / 'lookups.json'}이 없다 — 어느 질문의 답인지 대 볼 수 없다"]
    if not (root / "web-log.jsonl").is_file() or not (root / "web").is_dir():
        return [f"{root}에 web-log.jsonl · web/가 없다 — 인용을 원문에 대 볼 수 없다"]
    errs, seen = [], set()
    for i, p in enumerate(wanted):
        w = f"제안[{i}]"
        if not isinstance(p, dict) or set(p) != PROPOSAL_KEYS or not all(isinstance(v, str) for v in p.values()):
            errs.append(f"{w}: 칸이 {sorted(PROPOSAL_KEYS)}(모두 글)이어야 한다")
        elif p["kind"] != "record_fact":
            errs.append(f"{w}: kind가 record_fact가 아니다 ({p['kind']!r})")
        elif p["lookup_id"] in seen:
            errs.append(f"{w}: lookup_id {p['lookup_id']!r}가 둘이다")
        else:
            seen.add(p["lookup_id"])
    if errs:
        return errs
    with tempfile.TemporaryDirectory(prefix="record-facts-") as td:
        tmp = Path(td)
        shutil.copy2(root / "lookups.json", tmp / "lookups.json")
        shutil.copy2(root / "web-log.jsonl", tmp / "web-log.jsonl")
        shutil.copytree(root / "web", tmp / "web")
        found = {"facts": [{"lookup_id": p["lookup_id"], "subject": p["subject"], "claim": p["claim"], "source_url": p["source_url"], "quote": p["quote"],
                            "valid_until": p["valid_until"]} for p in wanted],
                 "unresolved": [{"lookup_id": x["id"], "reason": "이번에 반영하지 않는다"} for x in lookups["lookups"] if isinstance(x, dict) and x.get("id") not in seen]}
        (tmp / "found.json").write_text(json.dumps(found, ensure_ascii=False), encoding="utf-8")
        errs = [f"인용 대조: {e}" for e in check_facts.check(tmp)]
        for p in wanted:
            c = check_facts.checked_date(tmp, p["source_url"])
            if c is not None and p["checked"] != c:
                errs.append(f"인용 대조: {p['lookup_id']}의 확인일 {p['checked']!r}이 web-log의 {c}와 다르다 — 확인일은 코드가 정한다")
    return errs


# ── 2. 줄 단위로 덧붙이기 · 갱신 ────────────────────────────────────

def entry_lines(oid, p, tech, found_by, question):
    out = [f'  - "@id": {q(oid)}', '    "@type": "Fact"', f"    about: {q(p['subject'])}"]
    if tech:
        out.append(f"    technology: {q(tech)}")
    out += [f"    claim: {q(p['claim'])}", f"    source: {q(p['source_url'])}", f"    quote: {q(p['quote'])}",
            f"    checked: {q(p['checked'])}", f"    validUntil: {q(p['valid_until'])}", f"    foundBy: {q(found_by)}"]
    if question:
        out.append(f"    lookup: {q(question)}")
    return out


def find_same(doc, p):
    """같은 about(정규화) + 같은 출처(조각 · 대소문자 host 무시)인 개체 → dict 또는 None."""
    want_u = check_facts.norm_url(p["source_url"])
    for e in fx.entries(doc):
        if isinstance(e.get("about"), str) and isinstance(e.get("source"), str) \
                and fx.normalize(e["about"]) == fx.normalize(p["subject"]) and check_facts.norm_url(e["source"]) == want_u:
            return e
    return None


def update_block(lines, oid, new):
    """oid 개체의 블록에서 quote · checked · validUntil · foundBy 줄만 바꾼다(없는 칸은 블록 끝에 넣는다). → (새 줄들, 바뀐 칸 목록). 블록 모양이 아니면 ValueError."""
    start = next((i for i, ln in enumerate(lines) if re.match(r'^  - "@id": ' + re.escape(q(oid)) + r"\s*$", ln)), None)
    if start is None:
        raise ValueError(f"{oid}: 블록 모양(`  - \"@id\": …` 다음 줄에 칸)이 아니라 줄 단위로 고칠 수 없다 — 사람이 손으로 본다")
    end = start + 1
    while end < len(lines) and lines[end].startswith("    ") and not lines[end].startswith("     "):
        end += 1
    block, changed = lines[start:end], []
    for key in UPDATE_KEYS:
        want = f"    {key}: {q(new[key])}"
        idx = next((i for i, ln in enumerate(block) if ln.startswith(f"    {key}:")), None)
        if idx is None:
            block.append(want)
            changed.append(key)
        elif block[idx] != want:
            block[idx] = want
            changed.append(key)
    return lines[:start] + block + lines[end:], changed


def plan(text, props, tech_doc, week, questions):
    """기존 파일 글(없으면 None) + 제안들 → (새 글, 한 일 목록[(종류, @id, 설명)]). 제안은 순서대로 하나씩 반영한다(같은 실행의 같은 about · 출처는 두 번째가 갱신)."""
    text = fx.new_file_text() if text is None else text
    if not text.endswith("\n"):
        text += "\n"
    done = []
    found_by = f"ops-lookup {week}"
    for p in props:
        doc = yaml.safe_load(text)
        same = find_same(doc, p)
        new = {"quote": p["quote"], "checked": p["checked"], "validUntil": p["valid_until"], "foundBy": found_by}
        if same:
            lines, changed = update_block(text.split("\n"), same["@id"], new)
            text = "\n".join(lines)
            note = f"재확인 — {', '.join(changed)} 갱신" if changed else "이미 같은 값 — 바꿀 것 없음"
            if same.get("claim") != p["claim"]:
                note += " (claim이 다르다 — 건드리지 않았다. 사람이 PR에서 본다)"
            done.append(("update" if changed else "same", same["@id"], note))
            continue
        ids = [e.get("@id") for e in fx.entries(doc)]
        oid = fx.next_id(p["subject"], ids)
        tech = fx.tech_for(p["subject"], tech_doc)
        add = entry_lines(oid, p, tech, found_by, questions.get(p["lookup_id"]))
        text += "\n" + "\n".join(add) + "\n"
        done.append(("add", oid, "새 개체" + (f" · technology {tech}" if tech else "")))
    return text, done


# ── 3. 쓰고 검사하고 되돌리기 ───────────────────────────────────────

def apply(adr, new_text, dry_run=False):
    """새 글을 radar-facts.yaml에 쓴다 → (통과?, 보고). 검사가 실패하면 원래대로 되돌린다(없던 파일이면 지운다). dry_run은 임시 폴더에서 검사만."""
    path = Path(adr) / fx.FACT_FILE
    tech = Path(adr) / fx.TECH_FILE
    if dry_run:
        with tempfile.TemporaryDirectory(prefix="record-facts-dry-") as td:
            (Path(td) / fx.FACT_FILE).write_text(new_text, encoding="utf-8", newline="\n")
            if tech.is_file():
                shutil.copy2(tech, Path(td) / fx.TECH_FILE)
            return fx.check_file(Path(td) / fx.FACT_FILE)
    before = path.read_bytes() if path.exists() else None
    path.write_text(new_text, encoding="utf-8", newline="\n")
    try:
        ok, report = fx.check_file(path)
    except Exception as e:  # noqa: BLE001 — 검사가 죽어도 파일은 되돌린다
        ok, report = False, f"검사가 예외로 끝났다: {type(e).__name__}: {e}"
    if not ok:
        if before is None:
            path.unlink(missing_ok=True)
        else:
            path.write_bytes(before)
    return ok, report


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--week", required=True, help="YYYY-Www")
    ap.add_argument("--ids", help="반영할 lookup_id (쉼표, 기본 전부)")
    ap.add_argument("--adr", help="ADR repo 폴더 (기본 RADAR_ADR_REPO > <이 레포 부모>/adr)")
    ap.add_argument("--lookup-dir", help="찾기 출력 폴더 (기본 ~/.decision-radar/ops/<주>/lookup)")
    ap.add_argument("--dry-run", action="store_true", help="아무것도 쓰지 않는다 — 무엇을 할지와 임시 폴더에서의 검사 결과만")
    a = ap.parse_args(argv)
    if not factsmod.WEEK_RE.match(a.week):
        raise SystemExit(f"주 형식이 아니다: {a.week}")
    adr = Path(a.adr) if a.adr else default_adr()
    lk = Path(a.lookup_dir) if a.lookup_dir else default_lookup_dir(a.week)
    if not adr.is_dir():
        print(f"ADR repo 폴더가 없다: {adr} (--adr 또는 RADAR_ADR_REPO)")
        return 1
    doc = read_json(lk / "fact-proposals.json")
    if not isinstance(doc, dict) or not isinstance(doc.get("proposals"), list):
        print(f"{lk / 'fact-proposals.json'}이 없다 — 찾기가 통과해야 제안이 있다")
        return 1
    if doc.get("week") != a.week:
        print(f"제안의 주 {doc.get('week')!r} ≠ {a.week}")
        return 1
    props = doc["proposals"]
    if a.ids:
        want = [x.strip() for x in a.ids.split(",") if x.strip()]
        have = {p.get("lookup_id") for p in props if isinstance(p, dict)}
        missing = [x for x in want if x not in have]
        if missing:
            print(f"제안에 없는 lookup_id: {', '.join(missing)} (있는 것: {', '.join(sorted(map(str, have)))})")
            return 1
        props = [p for p in props if isinstance(p, dict) and p.get("lookup_id") in want]
    print(f"사실 반영 {a.week}: 제안 {len(props)}건 → {adr / fx.FACT_FILE}" + (" (dry-run)" if a.dry_run else ""))
    if not props:
        print("  반영할 제안이 없다")
        return 0
    errs = verify(lk, props)
    if errs:
        print("  제안이 원문과 맞지 않는다 — 아무것도 쓰지 않았다")
        for e in errs:
            print(f"    {e[:200]}")
        return 1
    questions = {x["id"]: x.get("question") for x in (read_json(lk / "lookups.json") or {}).get("lookups", []) if isinstance(x, dict) and "id" in x}
    path = adr / fx.FACT_FILE
    old = path.read_text(encoding="utf-8") if path.exists() else None
    try:
        new_text, done = plan(old, props, fx.read_tech(adr), a.week, questions)
    except ValueError as e:
        print(f"  {e}")
        return 1
    for kind, oid, note in done:
        print(f"  {'추가' if kind == 'add' else '갱신' if kind == 'update' else '그대로'} {oid} — {note}")
    ok, report = apply(adr, new_text, a.dry_run)
    if not ok:
        print("  radar-facts.yaml 검사 실패 — " + ("(dry-run이라 쓰지 않았다)" if a.dry_run else "파일을 원래대로 되돌렸다"))
        for ln in report.splitlines()[:12]:
            print(f"    {ln[:200]}")
        return 1
    if a.dry_run:
        print("  (dry-run: 검사 통과 — 아무것도 쓰지 않았다)")
        return 0
    if new_text == old:
        print("  바뀐 것이 없다")
        return 0
    print("  검사 통과 — 파일에 썼다. 커밋 · push · PR은 하지 않았다")
    print(f"  다음: ADR repo({adr})에서 `git diff {fx.FACT_FILE}`로 출처 · 인용을 확인한 뒤 브랜치 → PR (merge는 사람)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
