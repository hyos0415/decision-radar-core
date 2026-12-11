"""가짜 `claude` — 운영 진단 · 제안(roles/ops 2단계) 배관을 구독 없이 검증한다 (HYO-306). `bin=`으로 꽂는다.

실행 루트의 facts.json · evidence.json · evidence/에서 proposals를 만든다(모델 대신 코드). 본 것을 env RADAR_FAKE_DIAG_LOG(JSON 줄)에 남긴다: argv · 실행 루트 파일 목록 · API 키가 env에 있었나.
env RADAR_FAKE_DIAG_MODE:
  good(기본)    증거 원문을 그대로 인용한 진단 · 분류 — 검사를 통과해야 한다. 초안은 모두 keep (RADAR_FAKE_DIAG_REJECT=<항목>이면 그 항목은 증거 첫 줄을 인용한 reject_candidate)
  fake_quote    지어낸 인용 · other_file  다른 증거 파일에 있는 인용을 이 파일 것으로 · no_file  증거에 없는 file · short  너무 짧은 인용
  drop_flag     fault · gap 진단 하나 빼기 · bad_flag  없는 flag_id · dup_flag  같은 깃발 진단 둘 · no_observed  observed 비움
  bad_kind      행동 표에 없는 kind · bad_target  어디에도 없는 target · risk  모델이 위험도 칸을 씀(형식)
  assert        단정 어휘 · number  증거에 없는 숫자
  no_reasons    reject_candidate인데 reasons 없음 · bad_rule  없는 rule · keep_rule  keep인데 rule 있음 · bad_item  없는 항목 · drop_item  초안 분류 빠짐 · dup_item  같은 초안 둘
  format        필수 칸 빠짐 · week  다른 주
  (항목 단위 검사, #518 — 항목 오류: tri_fake_quote · tri_short · tri_no_file  첫 초안을 인용이 틀린 reject_candidate로 · act_assert · act_number · bad_target  첫 행동 제안 하나의 흠.
   구조 · 안전: model_check_failed  모델이 rule check_failed를 씀 · tri_and_format  항목 오류 + 형식 오류가 같이)
  env RADAR_FAKE_DIAG_D2=<항목>  그 항목은 evidence-d2/ 파일을 인용한 reject_candidate
  env RADAR_FAKE_DIAG_LOOKUPS=<JSON 목록>  이면 그것을 lookups로 낸다(기본 빈 목록) — 찾기 세션 시험용
  turns         턴 999 · error  is_error · notjson  JSON 아닌 출력
"""
import json
import os
import sys
from pathlib import Path


def first_line(text, n=12):
    for ln in text.splitlines():
        s = ln.strip()
        if len(s) >= n and not set(s) <= set("{}[]\",:"):
            return s
    return text.strip()[:60]


def build(root):
    facts = json.loads((root / "facts.json").read_text(encoding="utf-8"))
    ev = json.loads((root / "evidence.json").read_text(encoding="utf-8"))
    musts = [x for x in facts["flags"] if x["level"] in ("fault", "gap")]
    diags = []
    for fl in musts:
        files = ev["flags"].get(fl["id"], {}).get("files") or []
        if files:
            f = files[0]
            quote = first_line((root / f).read_text(encoding="utf-8"))
        else:
            f, quote = "facts.json", fl["text"]
        diags.append({"flag_id": fl["id"], "observed": [{"quote": quote, "file": f}], "hypothesis": "원문으로는 이 기록 하나만 확인된다. 원인은 더 읽어야 가릴 수 있다 — 가설이다.",
                      "confidence": "낮음", "proposed": [{"kind": "check_manually", "target": fl["id"], "detail": "증거 파일을 열어 본다"}],
                      "unknown": [] if files else ["증거 파일이 없다"]})
    reject = os.environ.get("RADAR_FAKE_DIAG_REJECT")
    d2item = os.environ.get("RADAR_FAKE_DIAG_D2")      # 이 항목은 evidence-d2/ 파일을 인용한 reject_candidate (코드가 d2: true를 붙이는지 시험)
    tri = []
    for it, meta in ev["items"].items():
        if d2item and it == d2item:
            f = next(x for x in meta["files"] if x.startswith("evidence-d2/"))
            tri.append({"item": it, "suggestion": "reject_candidate", "rule": "other", "reasons": [{"quote": first_line((root / f).read_text(encoding="utf-8")), "file": f}]})
        elif reject and it == reject:
            f = meta["files"][0]
            tri.append({"item": it, "suggestion": "reject_candidate", "rule": "other", "reasons": [{"quote": first_line((root / f).read_text(encoding="utf-8")), "file": f}]})
        else:
            tri.append({"item": it, "suggestion": "keep", "rule": "none", "reasons": []})
    return {"week": facts["week"], "diagnoses": diags, "triage": tri, "unknown": [], "lookups": json.loads(os.environ.get("RADAR_FAKE_DIAG_LOOKUPS") or "[]")}, facts, ev


def mutate(r, mode, root, facts, ev):
    d0 = r["diagnoses"][0] if r["diagnoses"] else None
    if mode == "fake_quote":
        d0["observed"][0]["quote"] = "존재하지 않는 지어낸 문장이다 zzz-qqq"
    elif mode == "other_file":
        others = [f for f in ev["files"] if f != d0["observed"][0]["file"]]
        d0["observed"][0] = {"quote": first_line((root / others[0]).read_text(encoding="utf-8"), 30), "file": d0["observed"][0]["file"]}
        # 다른 파일에만 있는 줄이어야 한다 — 같은 줄이 둘 다 있으면 시험이 무력하다 (테스트가 확인)
    elif mode == "no_file":
        d0["observed"][0]["file"] = "evidence/없는/파일.txt"
    elif mode == "short":
        d0["observed"][0]["quote"] = "ab"
    elif mode == "drop_flag":
        r["diagnoses"].pop(0)
    elif mode == "bad_flag":
        r["diagnoses"].append({**d0, "flag_id": "nope:nope"})
    elif mode == "dup_flag":
        r["diagnoses"].append(dict(d0))
    elif mode == "no_observed":
        d0["observed"] = []
    elif mode == "bad_kind":
        d0["proposed"][0]["kind"] = "format_disk"
    elif mode == "bad_target":
        d0["proposed"][0]["target"] = "no-such-thing-anywhere"
    elif mode == "risk":
        d0["proposed"][0]["risk"] = "A0"
    elif mode == "assert":
        d0["hypothesis"] = "원인은 네트워크 단절이다."
    elif mode == "number":
        d0["hypothesis"] = "대기 987654초 동안 응답이 없었을 수 있다."
    elif mode in ("no_reasons", "bad_rule", "keep_rule", "bad_item", "drop_item", "dup_item") and r["triage"]:
        t0 = r["triage"][0]
        if mode == "no_reasons":
            t0.update(suggestion="reject_candidate", rule="prerelease", reasons=[])
        elif mode == "bad_rule":
            t0.update(suggestion="unsure", rule="vibes")
        elif mode == "keep_rule":
            t0.update(suggestion="keep", rule="prerelease")
        elif mode == "bad_item":
            t0["item"] = "2099-01-01-detect-nothing"
        elif mode == "drop_item":
            r["triage"].pop(0)
        elif mode == "dup_item":
            r["triage"].append(dict(t0))
    elif mode in ("tri_fake_quote", "tri_short", "tri_no_file", "model_check_failed", "tri_and_format") and r["triage"]:
        t0 = r["triage"][0]
        f = ev["items"][t0["item"]]["files"][0]
        q = {"tri_fake_quote": "존재하지 않는 지어낸 문장이다 zzz-qqq", "tri_short": "ab"}.get(mode, first_line((root / f).read_text(encoding="utf-8")))
        t0.update(suggestion="reject_candidate", rule="other", reasons=[{"quote": q, "file": "evidence/없는/파일.txt" if mode == "tri_no_file" else f}])
        if mode == "model_check_failed":
            t0.update(suggestion="unsure", rule="check_failed", reasons=[])
        elif mode == "tri_and_format":
            t0["reasons"][0]["quote"] = "존재하지 않는 지어낸 문장이다 zzz-qqq"
            r.pop("unknown")
    elif mode == "act_assert":
        d0["proposed"][0]["detail"] = "원인은 네트워크 단절이다."
    elif mode == "act_number":
        d0["proposed"][0]["detail"] = "대기 987654초를 기다린다."
    elif mode == "format":
        r.pop("unknown")
    elif mode == "week":
        r["week"] = "2026-W01"
    return r


def main():
    argv = sys.argv[1:]
    if argv == ["--version"]:
        print("9.9.9 (fake ops-diagnose cli)")
        return 0
    mode = os.environ.get("RADAR_FAKE_DIAG_MODE", "good")
    log = os.environ.get("RADAR_FAKE_DIAG_LOG")
    root = Path.cwd()
    if log:
        files = sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())
        with open(log, "a", encoding="utf-8") as f:
            f.write(json.dumps({"argv": argv, "files": files, "api_key": "ANTHROPIC_API_KEY" in os.environ, "stdin": sys.stdin.read()[:200]}, ensure_ascii=False) + "\n")
    if mode == "notjson":
        print("not json")
        return 0
    r, facts, ev = build(root)
    res = {"type": "result", "subtype": "success", "is_error": mode == "error", "num_turns": 999 if mode == "turns" else 12,
           "total_cost_usd": 0.4, "modelUsage": {"claude-sonnet-5-5": {}}, "permission_denials": [],
           "structured_output": None if mode == "error" else mutate(r, mode, root, facts, ev)}
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
