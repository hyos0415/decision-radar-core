"""운영 진단 · 제안(HYO-306 2단계) 오프라인 테스트 — 가짜 claude(fake_diag_cli.py) · 임시 폴더. 실제 모델 · 앱 DB · 실사용 폴더를 건드리지 않는다.

  python roles/ops/test_ops_diagnose.py [--real-w50]     (--real-w50: 실제 W50 데이터로 기각 4건의 증거 범위를 표로 본다 — 모델 없음, 출력은 임시 폴더)

규율 3: 통과는 증거가 아니다 — 검사가 **잡아야 할 것을 잡는지**를 먼저 본다. 좋은 출력이 통과하는 것과 일부러 망가뜨린 출력이 전부 걸리는 것을 같이 확인한다.
마지막 시험은 실제 W50 데이터(없으면 건너뜀)로 증거 묶음에 기각 사유의 원문이 들어 있는지 본다 — 2단계가 쓸모 있을지의 첫 증거다.
"""
import contextlib
import copy
import io
import json
import os
import re
import shutil
import sys
import tempfile
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

import yaml  # noqa: E402

from roles import policy as rp  # noqa: E402
from roles.ops import actions as act, check_proposals, diagnose, evidence as evmod, facts as factsmod, run as ops_run  # noqa: E402
from roles.ops.test_ops import PREV, WEEK, World, run_doc  # noqa: E402

FAKE = str(Path(__file__).resolve().parent / "fake_diag_cli.py")
POLICY = rp.ROLES / "ops-diagnose.yaml"
DET_AT = "2026-12-09T10:00:00+09:00"
REV_AT = "2026-12-09T11:00:00+09:00"


def jl(path, rows):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")


def put(path, text):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(text, encoding="utf-8")


class DWorld(World):
    """1단계 세계에 운영 레포 · ADR repo · cli-runs · 코퍼스 · 감시 대상 repo를 더한다."""

    def __init__(self, **kw):
        runs = [run_doc("2026-12-09", "detect", at=DET_AT, drafts=[{"adr": f"008{i}", "title": f"초안 {i}", "technology": f"tech{i}", "validate_errors": []} for i in range(3)],
                        summary=["소식 38건 → 후보 3건"], excluded=[{"url": "u", "title": "이미 거부", "reason": "이전에 거부한 소식 — 2026-12-07-detect-x"}]),
                run_doc("2026-12-09", "revisit", at=REV_AT, ok=False, error="claude 로그인이 필요하다"),
                run_doc("2026-12-02", "detect", drafts=[], input=PREV), run_doc("2026-12-02", "revisit", input=PREV)]
        super().__init__(runs=runs, **kw)
        # 운영 레포 (collector/out · pipeline/out · 코드 · manifest)
        self.ops = self.tmp / "opsrepo"
        if self.last.exists():
            put(self.ops / "collector/out/last-weekly.json", self.last.read_text(encoding="utf-8"))
        self.last = self.ops / "collector/out/last-weekly.json"
        put(self.ops / "collector/out/last-weekly-steps.log",
            "\n=== 2026-12-01T16:00:05 python -m collector.run --label weekly\n지난 주 줄 PREVWEEK-LINE\n"
            "\n=== 2026-12-08T16:00:03 python -m collector.run --label weekly\nvendor 수집기가 죽었다: RemoteDisconnected\nkey sk-ant-" + "api03-ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789\n"
            "\n=== 2026-12-08T16:27:51 python -m pipeline.slots run --snapshot s --slots t\nTraceback: 자리 질의 실패 CODE-SLOTS-FAIL\n"
            "\n=== 2026-12-08T16:29:44 python -m pipeline.interest run\n관심사 질의 줄\n")
        put(self.ops / "collector/sources/vendor.py", "def collect():\n    raise RemoteDisconnected('vendor')\n")
        put(self.ops / "collector/vendors.yaml", "# 피드 목록\n" +"\n".join(f"filler{i}: 1" for i in range(40)) + "\nvendor:\n  url: https://example.com/feed\n")
        put(self.ops / "collector/pool.yaml", "pool: []\n")
        put(self.ops / "requirements.txt", "PyYAML\nanthropic\n")
        put(self.ops / "CLAUDE.md", "# x\n\n작업 기기는 **M1 Mac 하나**다 (CUDA 없음).\n\n## 스택 · 평가셋 · 알려진 병목\n본문 STACK-LINE\n\n### 평가셋\n평가셋 줄\n\n### 알려진 병목\n정답 베끼기 줄 LEAK-LINE\n")
        put(self.ops / ".env", "ANTHROPIC_API_KEY=sk-ant-" + "api03-SECRETSECRETSECRETSECRET\n")
        # 감시 대상 repo(D2) · ADR repo
        self.mm = self.tmp / "mm-radar"
        put(self.mm / "requirements.txt", "boto3\n")
        self.adr = self.tmp / "adr"
        put(self.adr / "radar-targets.json", json.dumps([{"repo": "medical-mate-ai", "path": "../mm-radar", "mirror": True}, {"repo": "decision-radar", "path": "../opsrepo"}]))
        self.adr_targets_fix()
        put(self.adr / "radar-slots.yaml", "prefer: [Claude Pro 구독 안에서 부를 수 있음]\n")
        put(self.adr / "radar-technologies.yaml", "technologies: []\n")
        titles = {"0080": "초안 0", "0081": "초안 1", "0082": "초안 2"}
        for i, (adr, t) in enumerate(titles.items()):
            put(self.adr / f".radar/items/2026-12-09-detect-t{i}.yaml", yaml.safe_dump({
                "id": f"2026-12-09-detect-t{i}", "kind": "detect", "lifecycle": "CLOSED", "adr": adr, "created": DET_AT, "fingerprint": {"files": {"x": "HASH-LEAK"}},
                "stack": {"decision-radar": {"deps": ["STACK-LEAK"]}}, "sources": [f"hf-model:org/m{i}"], "export": {"state": "closed", "reason": "reject"},
                "tech_proposal": {"id": f"tech:t{i}", "broader": [], "reason": "새 기술"}, "scope": {"technology": f"tech{i}", "affected": [{"repo": "medical-mate-ai" if i == 1 else "decision-radar", "component": "x"}]},
                "history": [{"at": DET_AT, "to": "USER_REVIEW", "by": "graph"}, {"at": DET_AT, "to": "CLOSED", "reason": "reject", "by": "human"}]}, allow_unicode=True))
            cr = self.data / "cli-runs" / f"20261209-100030-detect-draft-{i}"
            put(cr / "result.json", json.dumps({"agent": "detect-draft", "started": "2026-12-09T10:00:30+0900", "ok": True, "subtype": "success",
                                                "structured_output": {"title": t, "context": f"초안 {i}의 맥락 CTX-{i} CUDA GPU를 요구한다"}}, ensure_ascii=False))
            put(cr / "seen.txt", f"후보 {i}\n")
        put(self.data / "cli-runs/20261209-110100-revisit-judge-x/result.json", json.dumps({"agent": "revisit-judge", "started": "2026-12-09T11:01:00+0900", "ok": False,
                                                                                              "is_error": True, "subtype": "error", "result": "Not logged in"}))
        put(self.data / "cli-runs/20261209-090000-old-draft/result.json", json.dumps({"agent": "x", "started": "2026-12-09T09:00:00+0900", "ok": False}))
        jl(self.snaps / WEEK / "items.jsonl", [{"id": f"hf-model:org/m{i}", "title": f"org/m{i}", "url": f"https://huggingface.co/org/m{i}", "created_at": "2026-12-01", "text": f"모델 카드 CARD-{i}\n" * 3,
                                                "meta": {"tags": ["x"]}} for i in range(3)])

    def adr_targets_fix(self):
        pass

    def env(self):
        return evmod.Env(WEEK, self.snaps, self.last, self.data, self.adr)

    def build(self, out=None):
        out = out or self.tmp / f"ev-{len(list(self.tmp.glob('ev-*')))}"
        return out, evmod.build(WEEK, out, self.env())

    def args(self, out=None, *extra):
        return super().args(out, "--adr", str(self.adr), *extra)

    def go2(self, mode="good", out=None, *extra, reject=None):
        out = out or self.tmp / f"d-{mode}-{len(list(self.tmp.glob('d-*')))}"
        os.environ["RADAR_FAKE_DIAG_MODE"], os.environ["RADAR_FAKE_DIAG_LOG"] = mode, str(self.log)
        if reject:
            os.environ["RADAR_FAKE_DIAG_REJECT"] = reject
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                rc = diagnose.main(self.args(out, *extra), bin=FAKE)
        finally:
            for k in ("RADAR_FAKE_DIAG_MODE", "RADAR_FAKE_DIAG_LOG", "RADAR_FAKE_DIAG_REJECT"):
                os.environ.pop(k, None)
        return rc, out


def read(p):
    return Path(p).read_text(encoding="utf-8")


def check_root(out):
    """검사 입력(facts.json · evidence.json · evidence/)만 새 폴더로 — 거기에 proposals.json을 바꿔 가며 놓고 check를 직접 부른다. → (임시 부모, 실행 루트)"""
    parent = Path(tempfile.mkdtemp(prefix="ops-root-"))
    r = parent / "r"
    r.mkdir()
    for n in ("facts.json", "evidence.json"):
        shutil.copy2(Path(out) / n, r / n)
    shutil.copytree(Path(out) / "evidence", r / "evidence")
    if (Path(out) / "evidence-d2").is_dir():
        shutil.copytree(Path(out) / "evidence-d2", r / "evidence-d2")
    return parent, r


def result(out):
    return json.loads(read(Path(out) / "result.json"))


# ── 정책 · 행동 표 ──────────────────────────────────────────────────

def test_diagnose_policy_loads_read_only_and_bounded():
    p = rp.load(POLICY)
    assert p["role"] == "ops-diagnose" and p["tools"] == ["Read", "Grep", "Glob"] and p["data"]["grades"] == ["D1", "D2"] and "web" not in p
    assert p["data"]["inputs"] == [{"path": "facts.json", "grade": "D1"}, {"path": "evidence.json", "grade": "D1"}, {"path": "evidence/**", "grade": "D1"},
                                   {"path": "evidence-d2/**", "grade": "D2"}]
    assert p["max_action"] == "A1" and p["actions"] == {"proposals": "A1"} and p["checks"] == ["check_proposals"] and "check_proposals" in rp.CHECKS
    assert p["limits"]["max_turns"] > rp.load(rp.ROLES / "ops.yaml")["limits"]["max_turns"] and p["engine"]["model"] == "claude-sonnet-5-5"
    cmd = rp.claude_cmd(p, FAKE)
    assert cmd[cmd.index("--tools") + 1] == "Read,Grep,Glob" and "--restricted" in cmd and "--strict-mcp-config" in cmd
    assert not any(t in " ".join(cmd) for t in ("Bash", "Write", "Edit", "WebFetch", "--mcp-config"))


def test_diagnose_policy_validation_rejects_widening():
    good = yaml.safe_load(read(POLICY))
    assert rp.validate(good) == []
    bad = {
        "행동 A2": lambda p: p["actions"].update(fix="A2"),
        "쓰기 도구": lambda p: p.update(tools=["Read", "Write"]),
        "D2 자리(grades에 D2가 없을 때)": lambda p: (p["data"].update(grades=["D1"]), p["data"]["inputs"].append({"path": "target/**", "grade": "D2"})),
        "D3 자리": lambda p: p["data"]["inputs"].append({"path": "keys/**", "grade": "D3"}),
        "맨 앞 **": lambda p: p["data"]["inputs"].append({"path": "**/x.txt", "grade": "D1"}),
        "가운데 **": lambda p: p["data"]["inputs"].append({"path": "a/**/x.txt", "grade": "D1"}),
        "** 하나": lambda p: p["data"]["inputs"].append({"path": "**", "grade": "D1"}),
        "**가 낱말 일부": lambda p: p["data"]["inputs"].append({"path": "a/**x", "grade": "D1"}),
        "A3": lambda p: p["actions"].update(push="A3"),
        "검사 없음": lambda p: p.update(checks=[]),
    }
    for name, fn in bad.items():
        p = copy.deepcopy(good)
        fn(p)
        assert rp.validate(p), f"거부해야 한다: {name}"
    assert rp._matches("evidence/a/b/c.txt", "evidence/**") and rp._matches("evidence/a.txt", "evidence/**")
    assert not rp._matches("evidence", "evidence/**") and not rp._matches("other/a.txt", "evidence/**") and not rp._matches("evidence.json", "evidence/**")


def test_action_table_and_schema_agree():
    """모델이 고르는 열거와 코드 표가 어긋나지 않는다 · 위험도 · 누가는 표에만 있다."""
    sch = json.loads(read(rp.ROLES / "ops-diagnose.schema.json"))
    kinds = sch["properties"]["diagnoses"]["items"]["properties"]["proposed"]["items"]["properties"]["kind"]["enum"]
    assert sorted(kinds) == sorted(k for k in act.ACTIONS if k not in act.FACT_KINDS), (kinds, list(act.ACTIONS))     # record_fact는 찾기 세션의 사실에서 코드가 만든다 — 진단이 고르는 열거에 없다
    assert "record_fact" in act.ACTIONS and act.risk_of("record_fact") == "A2" and act.ACTIONS["record_fact"]["who"] == "agent_stage3"
    assert sorted(sch["properties"]["triage"]["items"]["properties"]["rule"]["enum"]) == sorted(act.TRIAGE_RULES)
    assert tuple(sch["properties"]["triage"]["items"]["properties"]["suggestion"]["enum"]) == act.SUGGESTIONS
    assert tuple(sch["properties"]["diagnoses"]["items"]["properties"]["confidence"]["enum"]) == act.CONFIDENCE
    assert "risk" not in json.dumps(sch["properties"]["diagnoses"]) and "who" not in json.dumps(sch["properties"]["diagnoses"]["items"]["properties"]["proposed"])
    for k, v in act.ACTIONS.items():
        assert v["risk"] in rp.RISKS and v["who"] in act.WHO_LABEL, k
        if v["risk"] == "A3":
            assert v["who"] == "human", f"{k}: A3는 사람의 일"
    for k in ("merge", "delete", "rotate_key", "reject_draft", "retire_source"):
        assert act.ACTIONS[k]["who"] == "human", k
    assert act.risk_of("rerun_step") == "A2" and act.who_label("rerun_step") == "에이전트(3단계)" and act.risk_of("reinstall_app") == "A1"


# ── 증거 묶음 ───────────────────────────────────────────────────────

def test_evidence_by_flag_kind():
    w = DWorld()
    out, ev = w.build()
    fl = ev["flags"]
    # 사슬 단계 실패 — 그 단계 구간만, 그 주 것만
    f = fl["chain:slots"]["files"]
    assert f == ["evidence/chain/slots-step-log.txt"], f
    t = read(out / f[0])
    assert "CODE-SLOTS-FAIL" in t and "PREVWEEK-LINE" not in t and "관심사 질의 줄" not in t and "pipeline.slots" in t
    # 출처 고장 — 항목 전체 · 앞 주 · 수집 코드 · 설정 줄 부근 · 수집 단계 로그
    f = fl["source:source:vendor"]["files"]
    names = {x.split("/")[-1] for x in f}
    assert {"source_vendor-health.json", "source_vendor-history.json", "vendor-collector.py", "vendor-vendors.yaml", "vendor-collect-log.txt"} <= names, names
    assert "RemoteDisconnected" in read(out / "evidence/source/source_vendor-health.json")
    assert "vendor:" in read(out / "evidence/source/vendor-vendors.yaml") and "filler0" not in read(out / "evidence/source/vendor-vendors.yaml")   # 줄 부근만
    hist = json.loads(read(out / "evidence/source/source_vendor-history.json"))
    assert [x["week"] for x in hist["weeks"]][:2] == [PREV, "2026-W48"] and hist["weeks"][0]["problem"] is False
    # 앱 실행 실패 — 그 doc 전체 + 그 시간대의 실패한 cli 호출만
    key = next(k for k in fl if k.endswith(":failed"))
    f = fl[key]["files"]
    assert any(x.endswith("-run.json") for x in f) and any("cli-" in x for x in f), f
    cli = [x for x in f if "cli-" in x]
    assert len(cli) == 1 and "Not logged in" in read(out / cli[0]) and "claude 로그인이 필요하다" in read(out / [x for x in f if x.endswith("-run.json")][0])
    # detect 초안 — 항목 yaml · 초안 본문 · 코퍼스 소식 · 우리 쪽 사실
    assert sorted(ev["items"]) == ["2026-12-09-detect-t0", "2026-12-09-detect-t1", "2026-12-09-detect-t2"]
    it = ev["items"]["2026-12-09-detect-t0"]["files"]
    assert {x.split("/")[-1] for x in it} >= {"item.json", "draft.json", "draft-prompt.txt"} and any("source-hf-model" in x for x in it), it
    item = json.loads(read(out / "evidence/triage/2026-12-09-detect-t0/item.json"))
    assert "fingerprint" not in item and "stack" not in item and "lifecycle" not in item and "export" not in item           # 곁가지 · 닫힘 상태는 뺀다
    assert all(h.get("by") != "human" for h in item["history"]) and "HASH-LEAK" not in read(out / "evidence/triage/2026-12-09-detect-t0/item.json")   # 사람의 결정은 뺀다
    assert "CTX-0" in read(out / "evidence/triage/2026-12-09-detect-t0/draft.json") and "CARD-0" in read(out / [x for x in it if "source-hf" in x][0])
    for n in ("manifest/requirements.txt", "manifest/radar-slots.yaml", "manifest/radar-technologies.yaml", "manifest/CLAUDE-md-stack.md"):
        assert f"evidence/{n}" in ev["files"], n
    stack = read(out / "evidence/manifest/CLAUDE-md-stack.md")
    assert "M1 Mac" in stack and "STACK-LINE" in stack and "LEAK-LINE" not in stack       # 「알려진 병목」(기각 이유의 사람 말)은 안 넣는다
    # 법무 실패 — 그 메모 항목 (이 세계는 성공한 메모 하나뿐이라 깃발이 없다. 실패는 아래 별도 시험)
    # 모든 파일 · 항목은 evidence.json에 적혔고 파일이 실제로 있다
    for rel, m in ev["files"].items():
        assert (out / rel).is_file() and len(m["sha256"]) == 64 and m["flags"], rel
        assert (m["grade"] == "D2") == rel.startswith("evidence-d2/"), rel       # D2는 별도 루트 아래에만
    assert sorted(p.relative_to(out).as_posix() for d in ("evidence", "evidence-d2") if (out / d).is_dir() for p in (out / d).rglob("*") if p.is_file()) == sorted(ev["files"])


def test_evidence_legal_failure_and_gap_flags():
    w = DWorld()
    w.put(f"legal/{WEEK}/index.json", {"week": WEEK, "linear": "ok", "memos": [
        {"key": "k", "target": "mm", "law": "개인정보 보호법", "kind": "upcoming_new", "status": "run_failed", "errors": ["claude 시간 초과 LEGAL-ERR"], "linear": None},
        {"key": "k2", "target": "mm", "law": "의료법", "kind": "x", "status": "passed", "errors": [], "linear": "HYO-1"}], "listed": []})
    w.put(f"regulation/{WEEK}/index.json", {"week": WEEK, "targets": {"mm": {"laws": {"rc": 3, "lines": ["법령 받기 REG-ERR"]}}}})
    out, ev = w.build()
    lf = ev["flags"]["legal:mm:개인정보 보호법:run_failed"]["files"]
    assert len(lf) == 1 and "LEGAL-ERR" in read(out / lf[0]) and "의료법" not in read(out / lf[0])      # 그 메모 항목만
    rf = ev["flags"]["legal:mm:laws:rc"]["files"]
    assert len(rf) == 1 and "REG-ERR" in read(out / rf[0])
    # gap 깃발(법무 결과 없음 · 사슬 요약 없음)은 빈 증거로 남고, 진단은 facts.json의 인용으로 한다
    w2 = DWorld(legal=False, chain="none")
    out2, ev2 = w2.build()
    assert ev2["flags"]["chain:missing"]["files"] == []
    rc, o = w2.go2("good")
    assert rc == 0, result(o)
    d = {x["flag_id"]: x for x in json.loads(read(o / "proposals.json"))["diagnoses"]}
    assert d["chain:missing"]["observed"][0]["file"] == "facts.json" and d["chain:missing"]["unknown"]


def test_evidence_d2_is_narrow_and_separate():
    """D2(감시 대상 repo)는 manifest · 스택 절 · LICENSE만 `evidence-d2/<repo>/` 아래 — 소스는 여전히 withheld. D2 바이트 상한은 따로."""
    w = DWorld()
    put(w.mm / "package.json", '{"dependencies": {"left-pad": "1.3.0"}}\n')
    put(w.mm / "infra/compose.yaml", "services:\n  db:\n    image: postgres:16\n")
    put(w.mm / "CLAUDE.md", "# mm\n\n## 소개\n소개 INTRO-LINE\n\n## 스택 · 의존성\n표 STACK-D2-LINE\n\n### 하위\n하위 SUB-D2-LINE\n\n## 운영\n운영 OPS-D2-LINE\n")
    put(w.mm / "LICENSE", "MIT License\n\nCopyright (c) mm\n")
    put(w.mm / "src/app.py", "SECRET_SOURCE_CODE = 1\n")
    put(w.mm / ".env", "ANTHROPIC_API_KEY=sk-ant-" + "api03-SECRETSECRETSECRETSECRET\n")
    put(w.mm / "README.md", "README-LEAK\n")
    out, ev = w.build()
    d2 = {k: v for k, v in ev["files"].items() if v["grade"] == "D2"}
    assert sorted(d2) == sorted(["evidence-d2/medical-mate-ai/requirements.txt", "evidence-d2/medical-mate-ai/package.json", "evidence-d2/medical-mate-ai/infra_compose.yaml",
                                 "evidence-d2/medical-mate-ai/CLAUDE-md-stack.md", "evidence-d2/medical-mate-ai/LICENSE"]), sorted(d2)
    text = {k: read(out / k) for k in d2}
    assert "boto3" in text["evidence-d2/medical-mate-ai/requirements.txt"] and "left-pad" in text["evidence-d2/medical-mate-ai/package.json"] and "postgres:16" in text["evidence-d2/medical-mate-ai/infra_compose.yaml"]
    stack = text["evidence-d2/medical-mate-ai/CLAUDE-md-stack.md"]
    assert "STACK-D2-LINE" in stack and "SUB-D2-LINE" in stack and "INTRO-LINE" not in stack and "OPS-D2-LINE" not in stack      # 스택 절만 (하위 절은 같이, 다음 같은 단계 제목 앞까지)
    assert "MIT License" in text["evidence-d2/medical-mate-ai/LICENSE"]
    blob = "\n".join(read(p) for p in (out / "evidence").rglob("*") if p.is_file()) + "\n".join(text.values())
    for leak in ("SECRET_SOURCE_CODE", "README-LEAK", "sk-ant-" + "api03-SECRET", "SECRETSECRETSECRET"):
        assert leak not in blob, leak                                      # 소스 · README · .env는 어디에도 없다
    assert ev["totals"]["d2_bytes"] == sum(v["bytes"] for v in d2.values()) and ev["totals"]["bytes"] == ev["totals"]["d1_bytes"] + ev["totals"]["d2_bytes"]
    w2 = [x for x in ev["withheld"] if x["grade"] == "D2"]
    assert len(w2) == 1 and "t1" in w2[0]["what"] and "소스 코드" in w2[0]["what"] and "좁게" in w2[0]["reason"], w2           # 나머지는 이유와 함께 withheld
    assert all(set(m["flags"]) == {"detect:1:drafts"} for m in d2.values())
    # 감시 대상이 아닌 항목(t0 · t2는 이 레포 자신 = D1)에는 D2가 안 붙는다
    assert not any(f.startswith("evidence-d2/") for it in ("2026-12-09-detect-t0", "2026-12-09-detect-t2") for f in ev["items"][it]["files"])
    assert all(f.startswith("evidence-d2/") or f.startswith("evidence/") for f in ev["items"]["2026-12-09-detect-t1"]["files"]) and any(f.startswith("evidence-d2/") for f in ev["items"]["2026-12-09-detect-t1"]["files"])
    # D2 상한은 따로 — 낮추면 D2만 budget으로 못 들어가고 D1은 그대로
    old = evmod.MAX_D2_TOTAL
    evmod.MAX_D2_TOTAL = 40
    try:
        out2, ev2 = w.build()
    finally:
        evmod.MAX_D2_TOTAL = old
    assert ev2["totals"]["d2_bytes"] <= 40 and any(x["grade"] == "D2" and x["reason"].startswith("budget") for x in ev2["withheld"]) and ev2["totals"]["d1_bytes"] == ev["totals"]["d1_bytes"]


def test_evidence_withholds_other_d2_paths_and_never_d3_and_redacts():
    w = DWorld()
    out, ev = w.build()
    # D3(.env)는 직접 시켜도 거부
    b = evmod.Builder(w.tmp / "ev-direct", w.env())
    assert b.add_file("x", "leak/env.txt", w.ops / ".env") is None and b.withheld[-1]["grade"] == "D3" and not b.files
    assert b.add_file("x", "leak/auth.txt", w.ops / "auth.json") is None and b.withheld[-1]["grade"] == "D3"
    assert b.add_file("x", "leak/t.txt", w.mm / "requirements.txt") is None and b.withheld[-1]["grade"] == "D2"
    b.add_text("x", "d3.txt", "p", "src", "D3")
    assert b.withheld[-1]["grade"] == "D3" and not b.files
    # 키 모양 글자는 가린다 — 사슬 로그에 있던 키
    log = read(out / "evidence/source/vendor-collect-log.txt")
    assert "sk-ant-" + "api03-ABCDEFGHIJ" not in log and evmod.REDACT in log and out.joinpath("evidence.json").read_text(encoding="utf-8").count("sk-ant") == 0
    assert ev["files"]["evidence/source/vendor-collect-log.txt"]["redacted"] >= 1
    for s in ("sk-ant-" + "api03-ABCDEFGHIJKLMNOPQRSTUVWXYZ", "ghp_" + "a" * 30, "AKIA" + "A" * 16, "api_key = '" + "abcdefgh12345678'", "Authorization: Bearer abcdefghijklmnopqrstuvwxyz0123"):
        t, n = evmod.redact(f"앞 {s} 뒤")
        assert n >= 1 and s.split()[-1] not in t.split("뒤")[0] or "[가림]" in t, s
    assert evmod.redact("평범한 글 token 없음")[1] == 0


def test_evidence_size_caps_and_cut_is_recorded():
    w = DWorld()
    put(w.ops / "collector/out/last-weekly-steps.log", "\n=== 2026-12-08T16:27:51 python -m pipeline.slots run\n" + "\n".join(f"줄 {i} " + "가" * 800 for i in range(500)) + "\n")
    out, ev = w.build()
    m = ev["files"]["evidence/chain/slots-step-log.txt"]
    assert m["truncated"] == {"lines_total": 501, "lines_kept": evmod.MAX_LINES}, m["truncated"]
    assert max(len(x) for x in read(out / "evidence/chain/slots-step-log.txt").splitlines()) <= evmod.MAX_LINE_CHARS
    # 전체 상한 — 넘으면 못 넣고 withheld(budget)
    old = evmod.MAX_TOTAL
    evmod.MAX_TOTAL = 3000
    try:
        out2, ev2 = w.build()
    finally:
        evmod.MAX_TOTAL = old
    assert ev2["totals"]["bytes"] <= 3000 and any(x["reason"].startswith("budget") for x in ev2["withheld"]), ev2["totals"]
    assert ev2["flags"]["chain:slots"]["files"] or any(x["flag"] == "chain:slots" for x in ev2["withheld"])   # fault 깃발이 먼저 채운다 — 못 넣었으면 적혀 있다


def test_evidence_missing_sources_are_facts_not_silence():
    w = DWorld()
    (w.ops / "collector/out/last-weekly-steps.log").unlink()
    shutil.rmtree(w.data / "cli-runs")
    out, ev = w.build()
    assert ev["flags"]["chain:slots"]["files"] == [] and ev["flags"]["chain:slots"].get("missing"), ev["flags"]["chain:slots"]
    key = next(k for k in ev["flags"] if k.endswith(":failed"))
    assert any("cli-runs" in n for n in ev["flags"][key].get("notes", [])), ev["flags"][key]
    assert any("초안 본문" in n for n in ev["flags"]["detect:1:drafts"].get("notes", []))


# ── 검사 (규율 3: 좋은 출력은 통과 · 망가뜨린 출력은 전부 걸린다) ──────

def test_check_proposals_good_passes_and_every_mutation_is_caught():
    w = DWorld()
    rc, out = w.go2("good", reject="2026-12-09-detect-t1")
    assert rc == 0, result(out)
    assert (out / "proposals.json").is_file() and (out / "proposals.md").is_file()
    caught = {
        "fake_quote": "인용이", "no_file": "증거에 없다", "short": "너무 짧", "drop_flag": "깃발 누락", "bad_flag": "없는 flag_id", "dup_flag": "진단이 둘",
        "no_observed": "observed가 비었다", "bad_kind": "행동 표에 없다", "risk": "모양이어야", "assert": "단정", "number": "숫자",
        "no_reasons": "reasons", "bad_rule": "목록에 없다", "keep_rule": "keep인데", "bad_item": "초안 목록에 없다", "drop_item": "초안 누락", "dup_item": "분류가 둘",
        "format": "칸이", "week": "week",
    }
    for mode, needle in caught.items():
        rc, o = w.go2(mode)
        assert rc == 1 and result(o)["status"] == "check_failed", (mode, rc, result(o))
        assert any(needle in e for e in result(o)["errors"]), (mode, needle, result(o)["errors"])
        assert not (o / "proposals.json").exists() and not (o / "proposals.md").exists(), mode      # 걸린 것은 사람에게 안 간다
    # 다른 증거 파일에 있는 인용을 이 파일 것으로 — 파일을 짚는 것도 검사한다
    root, r = check_root(out)
    prop = json.loads(read(out / "proposals.json"))
    fa, fb = [f for f in sorted(json.loads(read(r / "evidence.json"))["files"]) if f.startswith("evidence/chain/") or f.startswith("evidence/source/")][:2]
    line = next(x for x in read(r / fb).splitlines() if len(x.strip()) > 20 and x.strip() not in read(r / fa))
    prop["diagnoses"][0]["observed"] = [{"quote": line.strip(), "file": fa}]
    put(r / "proposals.json", json.dumps(prop, ensure_ascii=False))
    errs = check_proposals.check(r)
    assert any("인용이" in e and fa in e for e in errs), errs
    prop["diagnoses"][0]["observed"] = [{"quote": line.strip(), "file": fb}]
    put(r / "proposals.json", json.dumps(prop, ensure_ascii=False))
    assert check_proposals.check(r) == [], check_proposals.check(r)       # 같은 인용을 맞는 파일로 대면 통과 — 위 실패는 파일 때문이었다
    # 공백 · 줄바꿈 차이만 무시 · 다른 글자는 안 된다
    prop["diagnoses"][0]["observed"] = [{"quote": " ".join(line.split()) + "\n", "file": fb}]
    put(r / "proposals.json", json.dumps(prop, ensure_ascii=False))
    assert check_proposals.check(r) == []
    prop["diagnoses"][0]["observed"] = [{"quote": line.strip()[:-3] + "XYZ", "file": fb}]
    put(r / "proposals.json", json.dumps(prop, ensure_ascii=False))
    assert check_proposals.check(r)
    shutil.rmtree(root)


def test_item_errors_drop_only_that_item_and_structure_errors_still_fail_everything():
    """#518: 항목 오류(한 초안의 인용 · 한 행동 제안)는 그 항목만 내리고 나머지는 그대로 통과 · 구조 · 안전 오류는 지금처럼 전체 실패. 변이가 그냥 통과하면 안 된다."""
    w = DWorld()
    rc, base_out = w.go2("good")
    assert rc == 0 and result(base_out).get("item_errors") is None
    base = json.loads(read(base_out / "proposals.json"))
    assert base["triage"] and base["diagnoses"] and base["diagnoses"][0]["proposed"]
    # 1. 초안 하나의 인용 오류 — 그 초안만 unsure · check_failed로 내려가고 나머지 초안 · 진단은 한 글자도 안 바뀐다
    for mode, needle in (("tri_fake_quote", "에 없다"), ("tri_short", "너무 짧다"), ("tri_no_file", "증거에 없다")):
        rc, o = w.go2(mode)
        res = result(o)
        assert rc == 0 and res["status"] == "passed" and res["errors"] == [], (mode, rc, res["errors"])
        assert res["item_errors"]["n"] == 1 and len(res["item_errors"]["downgraded"]) == 1 and res["item_errors"]["dropped"] == [], (mode, res["item_errors"])
        p = json.loads(read(o / "proposals.json"))
        t0 = p["triage"][0]
        assert (t0["suggestion"], t0["rule"], t0["reasons"], t0["original_suggestion"]) == ("unsure", "check_failed", [], "reject_candidate"), (mode, t0)
        assert t0["item"] == base["triage"][0]["item"] and any(needle in e for e in t0["check_errors"]), (mode, t0)
        assert p["triage"][1:] == base["triage"][1:] and p["diagnoses"] == base["diagnoses"] and p["lookups"] == base["lookups"], mode       # 나머지는 그대로
        assert "존재하지 않는 지어낸 문장" not in json.dumps(t0["reasons"], ensure_ascii=False)                                                  # 흠 있는 인용이 근거로 남지 않는다
        md = read(o / "proposals.md")
        assert "검사 실패로 내림" in md and "check_failed" in md, mode
        assert (o / "run" / "proposals.json.raw").is_file() and json.loads(read(o / "run" / "proposals.json.raw"))["triage"][0]["suggestion"] == "reject_candidate"   # 원출력은 남는다
        assert check_proposals.check(o, post=True) == [] and check_proposals.check(o), mode        # 내린 뒤 출력은 (post) 통과 · 모델이 낸 출력으로는(엄격) 통과 못 한다
    # 2. 행동 제안 하나의 오류 — 그 제안만 빠진다 (진단 · 깃발 · 초안은 그대로)
    for mode, needle in (("act_assert", "단정"), ("act_number", "숫자"), ("bad_target", "나오지 않는다")):
        rc, o = w.go2(mode)
        res = result(o)
        assert rc == 0 and res["status"] == "passed", (mode, res["errors"])
        assert res["item_errors"]["n"] == 1 and res["item_errors"]["downgraded"] == [] and len(res["item_errors"]["dropped"]) == 1, (mode, res["item_errors"])
        assert res["item_errors"]["dropped"][0]["index"] == "diagnoses[0].proposed[0]" and needle in res["item_errors"]["dropped"][0]["error"], (mode, res["item_errors"])
        p = json.loads(read(o / "proposals.json"))
        assert p["diagnoses"][0]["proposed"] == [] and p["diagnoses"][1:] == base["diagnoses"][1:] and p["triage"] == base["triage"], mode
        assert all(k in p["diagnoses"][0] for k in ("flag_id", "observed", "hypothesis")) and p["diagnoses"][0]["observed"] == base["diagnoses"][0]["observed"], mode
        assert check_proposals.check(o, post=True) == [], mode
    # 3. 구조 · 안전 오류는 여전히 전체 실패 — 항목 오류가 같이 있어도
    for mode, needle in (("model_check_failed", "코드가 붙인다"), ("tri_and_format", "칸이")):
        rc, o = w.go2(mode)
        assert rc == 1 and result(o)["status"] == "check_failed" and any(needle in e for e in result(o)["errors"]), (mode, result(o))
        assert not (o / "proposals.json").exists() and not (o / "proposals.md").exists(), mode
    # 4. 분류 · 가르기 단위 — 어느 오류가 항목이고 어느 것이 안전인지 (코드에서 D2 · lookups는 전부 안전)
    root, r = check_root(base_out)
    p = copy.deepcopy(base)
    p["triage"][0].update(suggestion="reject_candidate", rule="other", reasons=[{"quote": "ab", "file": "facts.json"}])
    put(r / "proposals.json", json.dumps(p, ensure_ascii=False))
    fatal, items = check_proposals.check_items(r)
    assert fatal == [] and list(items) == [("triage", 0)], (fatal, items)
    p["triage"][0].update(suggestion="keep", rule="prerelease")                                     # 초안 분류의 일관성(keep인데 rule) — 판단이 애매해 안전 쪽
    put(r / "proposals.json", json.dumps(p, ensure_ascii=False))
    fatal, items = check_proposals.check_items(r)
    assert any("keep인데" in e for e in fatal), fatal
    p = copy.deepcopy(base)
    p["diagnoses"][0]["observed"] = [{"quote": "존재하지 않는 지어낸 문장 zzz-qqq", "file": "facts.json"}]   # 진단의 인용은 깃발마다 필수라 안전 쪽
    put(r / "proposals.json", json.dumps(p, ensure_ascii=False))
    fatal, items = check_proposals.check_items(r)
    assert any("인용이" in e for e in fatal) and items == {}, (fatal, items)
    p = copy.deepcopy(base)
    p["lookups"] = [{"id": "L1", "question": "x" * 130, "why": "이유", "flag_id": "nope:nope"}]       # lookups는 전부 안전
    put(r / "proposals.json", json.dumps(p, ensure_ascii=False))
    fatal, items = check_proposals.check_items(r)
    assert fatal and items == {}, (fatal, items)
    shutil.rmtree(root)


def test_item_error_message_does_not_carry_d2_quote_text():
    """D2 파일을 인용한 초안이 항목 오류로 내려가도 오류 문장에 D2 원문 글자가 실리지 않는다 (내린 항목의 오류 문장은 proposals.json · .md에 들어간다)."""
    w = DWorld()
    rc, out = w.go2("good")
    assert rc == 0
    root, r = check_root(out)
    ev = json.loads(read(r / "evidence.json"))
    d2 = next(f for f, m in ev["files"].items() if m["grade"] == "D2")
    base = json.loads(read(out / "proposals.json"))
    p = copy.deepcopy(base)
    p["triage"][0].update(suggestion="reject_candidate", rule="other", reasons=[{"quote": "D2-ONLY-SECRET-QUOTE-TEXT 가짜", "file": d2}, {"quote": "ab", "file": d2}])
    put(r / "proposals.json", json.dumps(p, ensure_ascii=False))
    fatal, items = check_proposals.check_items(r)
    assert fatal == [] and list(items) == [("triage", 0)], (fatal, items)
    assert len(items[("triage", 0)]) == 2 and not any("D2-ONLY-SECRET" in e or "'ab'" in e for e in items[("triage", 0)]), items
    assert all("D2 인용" in e for e in items[("triage", 0)])
    shutil.rmtree(root)


def test_check_assertion_vocabulary_and_numbers_are_narrow():
    """단정 어휘는 좁게 — 멀쩡한 가설 문장이 걸리면 첫 실행에서 출력을 버린다. 단정은 걸리고 가설은 통과한다."""
    w = DWorld()
    rc, out = w.go2("good")
    assert rc == 0
    root, r = check_root(out)
    base = json.loads(read(out / "proposals.json"))

    def errs_for(hyp):
        p = copy.deepcopy(base)
        p["diagnoses"][0]["hypothesis"] = hyp
        put(r / "proposals.json", json.dumps(p, ensure_ascii=False))
        return check_proposals.check(r)
    ok = ["원인 후보는 연결 끊김일 수 있다.", "원인은 알 수 없다. 로그가 잘렸다.", "네트워크가 불안정했던 것으로 보인다.", "몇 번 더 지켜봐야 한다. 반드시 같은 문제라는 뜻은 아니다.",
          "원인은 모른다", "연속 1주째 같은 오류가 났다."]
    for h in ok:
        assert errs_for(h) == [], (h, errs_for(h))
    for h in ("원인은 네트워크 단절이다.", "수집기 변경 때문이다.", "확실히 서버 문제다.", "분명히 키가 만료됐다.", "틀림없이 그렇다.", "원인이다."):
        assert any("단정" in e for e in errs_for(h)), h
    assert any("숫자" in e for e in errs_for("대기 987654초였을 수 있다."))
    assert errs_for("5번 시도했을 수 있다.") == []        # 한 자리 숫자는 우연 일치라 보지 않는다 (알고 둔다)
    shutil.rmtree(root)


# ── 실행 · 경계 ─────────────────────────────────────────────────────

def test_run_root_has_only_policy_inputs_and_no_outside_tools():
    w = DWorld()
    rc, out = w.go2("good")
    assert rc == 0, result(out)
    calls = w.calls()
    assert len(calls) == 1
    files = calls[0]["files"]
    assert "facts.json" in files and "evidence.json" in files
    p = rp.load(POLICY)
    assert all(rp.slot(p, f) is not None for f in files), [f for f in files if rp.slot(p, f) is None]    # 실행 루트의 모든 파일이 정책 자리 안이다
    assert not any(".env" in f or "auth" in f or "mm-radar" in f for f in files)
    assert not calls[0]["api_key"] and not any(t in " ".join(calls[0]["argv"]) for t in ("Bash", "Write", "Edit", "WebFetch", "--mcp-config"))
    for rel, grade in (("notes.md", "D1"), ("evidence.json.bak", "D1"), ("evidence/a.txt", "D2"), ("evidence/a.txt", "D3"), ("sources/a.txt", "D0")):
        with tempfile.TemporaryDirectory() as d:
            try:
                rp.stage(p, d, {"facts.json": {"text": "{}", "grade": "D1"}, rel: {"text": "x", "grade": grade}})
            except rp.PolicyError:
                continue
            raise AssertionError(f"받으면 안 되는데 받았다: {rel} {grade}")
    with tempfile.TemporaryDirectory() as d:     # 깊은 증거 파일은 받는다
        assert len(rp.stage(p, d, {"facts.json": {"text": "{}", "grade": "D1"}, "evidence/a/b/c.txt": {"text": "x", "grade": "D1"}})) == 2


def test_end_to_end_markdown_attaches_risk_from_code_table():
    w = DWorld()
    rc, out = w.go2("good", reject="2026-12-09-detect-t1")
    assert rc == 0
    prop = json.loads(read(out / "proposals.json"))
    assert "risk" not in json.dumps(prop)                                 # 모델 출력에는 위험도가 없다
    prop["diagnoses"][0]["proposed"] = [{"kind": "rerun_step", "target": "chain:slots", "detail": "slots 단계를 다시 돌린다"}, {"kind": "merge", "target": "chain:slots", "detail": "x"}]
    facts, ev = json.loads(read(out / "facts.json")), json.loads(read(out / "evidence.json"))
    md = diagnose.render_md(prop, facts, ev)
    assert "| `rerun_step` | chain:slots | slots 단계를 다시 돌린다 | A2 | 에이전트(3단계) |" in md
    assert "| `merge` | chain:slots | x | A3 | 사람 |" in md
    t1 = read(out / "proposals.md")
    assert "reject_candidate" in t1 and "2026-12-09-detect-t1" in t1 and "기각은 사람이 정한다" in t1 and "고치지 않았다" in t1
    assert "못 넣음 [D2]" in t1 and "mm-radar" in t1 and "## 깃발별 진단" in t1
    assert sorted(x["flag_id"] for x in prop["diagnoses"]) == sorted(x["id"] for x in facts["flags"] if x["level"] in ("fault", "gap"))


def test_attempt_cap_and_rerun_clears_old_pass():
    w = DWorld()
    out = w.tmp / "d-cap"
    assert w.go2("good", out)[0] == 0 and (out / "proposals.json").exists()
    assert w.go2("fake_quote", out)[0] == 1 and not (out / "proposals.json").exists()     # 다시 돌린 것이 걸리면 지난번 통과본도 지운다
    n = len(w.calls())
    assert w.go2("good", out)[0] == 2 and len(w.calls()) == n and len(diagnose.attempts(out)) == 2     # 정책 상한 2 — 세 번째는 모델을 부르지 않는다


def test_run_failures_are_not_reports():
    w = DWorld()
    for mode, needle in (("turns", "턴"), ("error", "실행 오류"), ("notjson", "JSON")):
        rc, out = w.go2(mode)
        assert rc == 1 and result(out)["status"] == "run_failed" and any(needle in e for e in result(out)["errors"]), (mode, result(out))
        assert not (out / "proposals.json").exists()


def test_stage_flag_dispatches_and_dry_run_writes_nothing():
    w = DWorld()
    out = w.tmp / "via-run"
    os.environ["RADAR_FAKE_DIAG_LOG"] = str(w.log)
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            rc = ops_run.main(["--stage", "2"] + w.args(out), bin=FAKE)
    finally:
        os.environ.pop("RADAR_FAKE_DIAG_LOG", None)
    assert rc == 0 and (out / "proposals.json").is_file() and (out / "evidence.json").is_file()
    out2 = w.tmp / "dry"
    with contextlib.redirect_stdout(io.StringIO()):
        assert diagnose.main(w.args(out2, "--dry-run"), bin=FAKE) == 0
    assert not out2.exists()
    try:
        ops_run.main(["--stage", "9", "--week", WEEK])
    except SystemExit:
        pass
    else:
        raise AssertionError("모르는 단계는 거부")


def test_no_writes_outside_out():
    """읽기만 한다 — 출력 폴더 밖(ADR repo · 스냅숏 · 운영 레포 · 앱 데이터)이 그대로다."""
    w = DWorld()

    def snap():
        return {str(p): (p.stat().st_size, p.stat().st_mtime_ns) for root in (w.adr, w.snaps, w.ops, w.mm, w.data) for p in root.rglob("*") if p.is_file()}
    before = snap()
    rc, out = w.go2("good")
    assert rc == 0 and snap() == before


# ── 실제 W50 데이터 — 기각 4건의 증거 범위 ──────────────────────────

REAL = {"snaps": Path("<workspace>/radar-snapshots"), "adr": Path("<workspace>/adr"),
        "ops": Path("<workspace>/jhs-decisions"), "data": Path.home() / ".decision-radar"}


def real_available():
    return all(p.is_dir() for p in REAL.values()) and (REAL["snaps"] / "2026-W50" / "items.jsonl").is_file() and (REAL["data"] / "cli-runs").is_dir() \
        and (REAL["ops"] / "collector/out/last-weekly.json").is_file()


# 사람이 기각한 W50 초안 4건 — 사유 · 그 사유를 뒷받침할 원문 줄(정규식 · 어느 증거 종류에서)
CASES = [
    ("adr PR #111 Fable 5.2", "2026-12-08-detect-claude-fable-5-2", "not_on_subscription",
     [("Fable의 이용 범위 원문(어디서 쓸 수 있나)", r"Claude Fable 5\.2", ("draft.json", "source-")),
      ("우리 쪽 사실: Pro 구독 안에서 부를 수 있어야 좋다(slots prefer)", r"Claude Pro 구독 안에서 부를 수 있음", ("radar-slots.yaml",)),
      ("직접 근거: Fable이 Pro 구독에 안 든다는 문장", r"(?im)^(?=.*\bFable\b)(?=.*\bPro\b)(?=.*(구독|plan|subscription|Max)).*$", ("draft.json", "source-", "radar-slots.yaml", "radar-technologies.yaml"))]),
    ("adr PR #112 electron-builder 알파", "2026-12-08-detect-electron-builder", "prerelease",
     [("버전 문자열 27.0.0-alpha.16", r"27\.0\.0-alpha\.16", ("item.json", "source-", "draft.json")),
      ("프리릴리스라는 말", r"(프리릴리스|prerelease|알파)", ("draft.json", "source-"))]),
    ("adr PR #117 Nemotron CUDA 전용", "2026-12-08-detect-nemotron-3-5-rerank-1b-bf16", "gpu_only",
     [("모델 쪽: CUDA GPU를 요구한다는 문장", r"CUDA", ("draft.json", "source-")),
      ("모델 카드 원문에서의 CUDA (초안 요약이 아니라)", r"CUDA", ("source-",)),
      ("우리 쪽 사실: 실행 기기는 M1 Mac", r"M1 Mac", ("CLAUDE-md-stack.md",))]),
    ("adr PR #119 Yuanbao 2B 같은 계열 큰 모델", "2026-12-08-detect-tencent-yuanbao-reranker-v1-5-2b", "same_family_bigger",
     [("같은 계열 더 작은 형제 항목(0.4B)이 이미 올라옴", r"Yuanbao-Reranker-v1\.5-0\.4B", ("run-18-drafts.json", "item.json")),
      ("자신이 2B라는 크기", r"2B", ("item.json", "draft.json", "source-")),
      ("계열 관계(broader)", r"tencent-yuanbao-reranker-v1-5-0-4b", ("item.json",))]),
]


def real_w50_report(keep=None):
    """실제 W50으로 증거 묶음을 만들고(모델 없음) 기각 4건의 증거 범위 표를 낸다 → (표 줄 목록, evidence dict)."""
    import re
    td = Path(keep or tempfile.mkdtemp(prefix="ops-w50-"))
    env = evmod.Env("2026-W50", REAL["snaps"], REAL["ops"] / "collector/out/last-weekly.json", REAL["data"], REAL["adr"])
    ev = evmod.build("2026-W50", td, env)
    rows = []
    for title, item, rule, needs in CASES:
        files = ev["items"].get(item, {}).get("files") or []
        shared = [f for f in ev["files"] if "/manifest/" in f or f.endswith("run-18-drafts.json") or f.endswith("run-18-context.json")]
        pool = {f: read(td / f) for f in files + shared}
        rows.append((title, item, rule, "항목 증거 있음" if files else "항목 증거 없음", len(files)))
        for what, rx, kinds in needs:
            hit = next((f"{f.split('/')[-1]}: {m.group(0)[:50]}" for f, t in pool.items() if any(k in f for k in kinds) for m in [re.search(rx, t, re.M)] if m), None)
            rows.append(("   ", what, "있음" if hit else "빠짐", hit or "", 0))
    return rows, ev


def test_real_w50_evidence_range():
    if not real_available():
        print("     (실제 W50 데이터가 없어 건너뜀)")
        return
    rows, ev = real_w50_report()
    by = {r[1]: r[2] for r in rows if r[0] == "   "}
    # 최소한 들어 있어야 하는 것 — 항목이 증거에 있고 사유의 일부는 원문 줄로 있다. (없는 것은 보고서에 적는다 — 아래가 깨지면 증거 모으기가 퇴보한 것)
    for title, item, rule, needs in CASES:
        assert ev["items"].get(item, {}).get("files"), f"{title}: 항목 증거가 없다"
    assert by["버전 문자열 27.0.0-alpha.16"] == "있음" and by["프리릴리스라는 말"] == "있음"
    assert by["모델 쪽: CUDA GPU를 요구한다는 문장"] == "있음" and by["우리 쪽 사실: 실행 기기는 M1 Mac"] == "있음"
    assert by["같은 계열 더 작은 형제 항목(0.4B)이 이미 올라옴"] == "있음" and by["계열 관계(broader)"] == "있음"
    for r in rows:
        print("    ", *r[:4])


REPLAY_ROOT = Path.home() / ".decision-radar" / "ops" / "replay"


def test_real_w48_original_output_now_passes_with_only_zerank_downgraded():
    """#518 회귀(규율 3): 12/11 연습의 W48 진단 원출력(전체 실패였다 — triage[17].reasons[1] 인용이 `"en",` 6글자 미만) → 이제 통과하고 그 한 건만 내려간다.
    ~/.decision-radar/ops/replay/2026-W48-t1/diagnose/ 가 없으면 건너뜀. 내린 뒤 출력을 임시 태그 폴더에 넣어 score_replay로 채점한 숫자를 보인다."""
    src = REPLAY_ROOT / "2026-W48-t1" / "diagnose"
    if not (src / "run" / "proposals.json").is_file() or not (src / "evidence.json").is_file():
        print("     (실제 W48 재현 원출력이 없어 건너뜀)")
        return
    from roles.ops import score_replay
    td = Path(tempfile.mkdtemp(prefix="ops-w48-"))
    r = td / "root"
    r.mkdir()
    for n in ("facts.json", "evidence.json"):
        shutil.copy2(src / n, r / n)
    for d in ("evidence", "evidence-d2"):
        if (src / d).is_dir():
            shutil.copytree(src / d, r / d)
    shutil.copy2(src / "run" / "proposals.json", r / "proposals.json")
    orig = json.loads(read(r / "proposals.json"))
    assert check_proposals.check(r), "원출력은 엄격 검사로는 여전히 실패(이전 동작 확인)"
    fatal, items = check_proposals.check_items(r)
    assert fatal == [] and list(items) == [("triage", 17)], (fatal, items)
    out, info = check_proposals.apply_items(orig, items)
    assert len(info["downgraded"]) == 1 and info["dropped"] == []
    zerank = "2026-11-24-detect-zerank-2-reranker"
    assert out["triage"][17]["item"] == zerank and (out["triage"][17]["suggestion"], out["triage"][17]["rule"], out["triage"][17]["reasons"]) == ("unsure", "check_failed", [])
    assert out["triage"][17]["original_suggestion"] == "reject_candidate"
    for i, (a, b) in enumerate(zip(orig["triage"], out["triage"])):
        if i != 17:
            assert a == b, i                                                       # 나머지 19건은 원래 분류 그대로
    assert out["diagnoses"] == orig["diagnoses"] and out["lookups"] == orig["lookups"] and len(out["triage"]) == 20
    put(r / "proposals.json", json.dumps(out, ensure_ascii=False))
    assert check_proposals.check(r, post=True) == []
    # 채점 — 내린 뒤 출력을 임시 태그 폴더에 넣는다 (진짜 재현 폴더는 건드리지 않는다)
    rd = td / "replay" / "2026-W48-t9"
    (rd / "diagnose").mkdir(parents=True)
    put(rd / "diagnose" / "proposals.json", json.dumps(out, ensure_ascii=False))
    shutil.copy2(src / "evidence.json", rd / "diagnose" / "evidence.json")
    adr = score_replay.default_adr()
    if not (adr / ".radar" / "items").is_dir():
        print("     (ADR repo가 없어 채점은 건너뜀)")
    else:
        s = score_replay.score_dir(rd, adr)
        assert s["check_failed_n"] <= 1 and s["scored_n"] + s["excluded_no_truth_n"] + s["excluded_manual_n"] + s["missing_triage_n"] == 20, s
        print("     W48 재채점(내린 뒤 출력): scored", s["scored_n"], "· check_failed_n", s["check_failed_n"],
              "· 기각 %d중 후보 %d 불확실 %d 놓침 %d" % (s["human_reject_n"], s["human_reject_reject_candidate"], s["human_reject_unsure"], s["human_reject_keep"]),
              "· 남김 %d중 잘못 잡음 %d 불확실 %d 남김 %d" % (s["human_keep_n"], s["human_keep_reject_candidate"], s["human_keep_unsure"], s["human_keep_keep"]))
    shutil.rmtree(td)


def test_code_rule_prerelease_overrides_model_and_spares_llama_builds():
    """2026-12-11 (연습 W47 · W48): 프리릴리스는 코드가 정한다(규율 1). 판정은 관문 · detect와 같은 함수 — llama.cpp 빌드 번호는
    GitHub 표시가 있어도 프리릴리스가 아니다(HYO-298 #521). 통과한 출력을 코드가 덮어쓰고 모델 답은 model_* 칸에 남긴다."""
    alpha = {"id": "github-release:openai/openai-agents-python@v0.24.0-alpha.7", "meta": {"tag": "v0.24.0-alpha.7", "prerelease": True}}
    llama = {"id": "github-release:ggml-org/llama.cpp@b12591", "meta": {"tag": "b12591", "prerelease": True}}
    tagonly = {"id": "github-release:acme/x@v2.0.0-rc.1", "meta": {"tag": "v2.0.0-rc.1"}}
    from pipeline.importance import policy as gp
    assert gp.is_prerelease_item(alpha) and not gp.is_prerelease_item(llama) and gp.is_prerelease_item(tagonly)
    r = evmod.prerelease_rule(alpha, "evidence/triage/i1/source-a.txt")
    assert r["rule"] == "prerelease" and r["reasons"] == [{"quote": '"prerelease": true', "file": "evidence/triage/i1/source-a.txt"}]
    assert evmod.prerelease_rule(tagonly, "f")["reasons"][0]["quote"] == '"tag": "v2.0.0-rc.1"'
    # 인용은 증거 파일에 실제로 있는 글자다 — triage_evidence가 쓰는 것과 같은 json.dumps(indent=1) 모양
    for it, rr in ((alpha, r), (tagonly, evmod.prerelease_rule(tagonly, "f"))):
        body = json.dumps({k: it.get(k) for k in ("id", "title", "url", "created_at", "meta")}, ensure_ascii=False, indent=1)
        assert rr["reasons"][0]["quote"] in body, (rr, body)
    ev = {"items": {"i1": {"code_rule": r}, "i2": {}}}
    out = {"triage": [{"item": "i1", "suggestion": "keep", "rule": "none", "reasons": []},
                      {"item": "i2", "suggestion": "keep", "rule": "none", "reasons": []}]}
    assert diagnose.apply_code_rules(out, ev) == 1
    t = out["triage"][0]
    assert (t["suggestion"], t["rule"], t["set_by"], t["model_suggestion"], t["model_rule"]) == ("reject_candidate", "prerelease", "code", "keep", "none"), t
    assert t["reasons"] == r["reasons"] and out["triage"][1] == {"item": "i2", "suggestion": "keep", "rule": "none", "reasons": []}
    same = {"triage": [{"item": "i1", "suggestion": "reject_candidate", "rule": "prerelease", "reasons": [{"quote": "x" * 8, "file": "f"}]}]}
    diagnose.apply_code_rules(same, ev)
    assert "model_suggestion" not in same["triage"][0] and same["triage"][0]["set_by"] == "code"   # 같은 답이면 모델 칸 없음
    # 반대 방향 — 코드가 아니라고 본 항목(code_rule 없음)에 모델이 prerelease를 고르면 unsure로 내린다 (W48 llama.cpp b12591)
    rev = {"triage": [{"item": "i2", "suggestion": "reject_candidate", "rule": "prerelease", "reasons": [{"quote": '"prerelease": true', "file": "f"}]}]}
    assert diagnose.apply_code_rules(rev, ev) == 1
    r2 = rev["triage"][0]
    assert (r2["suggestion"], r2["rule"], r2["reasons"], r2["model_suggestion"], r2["model_rule"], r2["set_by"]) == ("unsure", "other", [], "reject_candidate", "prerelease", "code"), r2
    assert "prerelease를 골랐지만" in r2["code_note"], r2
    # paid_api는 기각 이유가 아니라 알림 (12/11 사용자) — keep으로 올려 두고 비용 근거 인용은 남긴다
    paid = {"triage": [{"item": "i2", "suggestion": "reject_candidate", "rule": "paid_api", "reasons": [{"quote": "x" * 8, "file": "f"}]}]}
    assert diagnose.apply_code_rules(paid, ev) == 1
    p2 = paid["triage"][0]
    assert (p2["suggestion"], p2["rule"], p2["model_suggestion"], p2["set_by"], len(p2["reasons"])) == ("unsure", "paid_api", "reject_candidate", "code", 1), p2
    keep_paid = {"triage": [{"item": "i2", "suggestion": "unsure", "rule": "paid_api", "reasons": []}]}
    assert diagnose.apply_code_rules(keep_paid, ev) == 1 and "model_suggestion" not in keep_paid["triage"][0]   # 이미 unsure면 모델 칸 없이 알림만
    assert p2["code_note"] == act.NOTICE_RULES["paid_api"]
    other = {"triage": [{"item": "i2", "suggestion": "reject_candidate", "rule": "slot_mismatch", "reasons": [{"quote": "x" * 8, "file": "f"}]}]}
    assert diagnose.apply_code_rules(other, ev) == 0 and "set_by" not in other["triage"][0]    # 코드 몫이 아닌 이유는 그대로
    out["triage"].append(p2)
    md = diagnose.render_md({"week": WEEK, "diagnoses": [], "triage": out["triage"], "unknown": [], "lookups": []},
                            {"week": WEEK, "flags": [], "app_runs": {"window": {"from": "2026-12-08T00:00", "to": "2026-12-15T00:00"}}},
                            {"files": {}, "items": {}, "withheld": [], "missing": [], "notes": [], "totals": {"files": 0, "bytes": 0}})
    assert "코드가 정함 — 모델은 keep · none" in md and "prerelease" in md
    assert "결제 판단 필요" in md and "코드가 정함 — 모델은 reject_candidate · paid_api" in md and "「xxxxxxxx」" in md   # 알림 + 비용 근거 인용이 같이 보인다
    # 실제 W47 재현 증거가 있으면 — openai-agents alpha 초안에 code_rule이 붙는다 (llama.cpp 초안에는 안 붙는다)
    src = REPLAY_ROOT / "2026-W47-t1" / "diagnose" / "evidence" / "triage"
    if src.is_dir():
        for d in src.iterdir():
            for f in d.glob("source-*.txt"):
                txt = read(f).split("\n--- 본문 ---\n", 1)[0]      # 긴 줄은 잘려 있어 json으로 못 읽는다 — 판정에 쓰는 칸만 다시 만든다
                sid = re.search(r'"id": "([^"]+)"', txt)
                tag = re.search(r'"tag": "([^"]+)"', txt)
                head = {"id": sid.group(1) if sid else "", "meta": {"tag": tag.group(1) if tag else None, "prerelease": '"prerelease": true' in txt}}
                if "openai-agents" in d.name:
                    assert gp.is_prerelease_item(head), head
                if "llama-cpp" in d.name:
                    assert not gp.is_prerelease_item(head), head


def main():
    if "--real-w50" in sys.argv:
        rows, ev = real_w50_report()
        print(f"증거 {ev['totals']['files']}개 · {ev['totals']['bytes']}바이트 · withheld {len(ev['withheld'])}")
        for r in rows:
            print(*r[:4])
        return
    tests = [(n, f) for n, f in globals().items() if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print("ok  ", name)
        except Exception:
            failed += 1
            print("FAIL", name)
            traceback.print_exc()
    print(f"{len(tests) - failed}/{len(tests)}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
