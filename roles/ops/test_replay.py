"""운영 진단의 시점 재현 · 채점(HYO-306, role-ops.md §11) 오프라인 테스트 — 임시 git repo · 가짜 claude(fake_diag_cli.py). 실제 모델 · 웹 · 실사용 폴더 · 이 레포의 git 상태를 건드리지 않는다.

  python roles/ops/test_replay.py

규율 3: 통과는 증거가 아니다 — 누출 검사(as-of 뒤에 바뀐 내용이 증거에 들어가면 걸린다)가 무력하지 않은지 먼저 본다: 뒤 커밋에만 있는 표지 글이 증거에 **없어야** 하고, 앞 커밋의 표지 글은 **있어야** 한다
(둘 다 확인하지 않으면 「아무것도 안 읽어서 누출이 없다」도 통과한다).
"""
import contextlib
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

import yaml  # noqa: E402

from roles import policy as rp  # noqa: E402
from roles.ops import lookup, replay, score_replay  # noqa: E402

FAKE = str(Path(__file__).resolve().parent / "fake_diag_cli.py")
WEEK = "2026-W50"
AT = "2026-12-08T10:00:00+09:00"       # 재현 시각 (detect 실행 시작)
BEFORE = "2026-12-01T10:00:00+09:00"
DRAFT_AT = "2026-12-08T10:03:00+09:00"  # as-of 직후 초안 커밋
AFTER = "2026-12-09T10:00:00+09:00"
LATER = "2026-12-09T11:00:00+09:00"


def sh(cwd, *args, date=None):
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
    if date:
        env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = date
    p = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, env=env)
    assert p.returncode == 0, (args, p.stderr)
    return p.stdout


def write(path, text):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(text, encoding="utf-8")


def commit(cwd, msg, date):
    sh(cwd, "add", "-A")
    sh(cwd, "commit", "-q", "-m", msg, date=date)


def adr_md(title, tag):
    return f"---\nstatus: proposed\n---\n# {title}\n\n{tag}\n"


class World:
    """임시 이 레포 · ADR repo · 감시 대상 미러 · 앱 데이터 폴더 · 코퍼스. 앞 커밋(OLD)과 as-of 뒤 커밋(LATER)에 서로 다른 표지 글을 둔다."""

    def __init__(self, cli_runs=True):
        self.tmp = Path(tempfile.mkdtemp(prefix="rtest-"))
        t = self.tmp
        self.ops, self.adr, self.mm = t / "ops", t / "adr", t / "mm"
        self.data, self.snaps, self.out = t / "data", t / "snaps", t / "data" / "ops" / "replay"
        for r in (self.ops, self.adr, self.mm):
            r.mkdir()
            sh(r, "init", "-q", "-b", "main")
        # 이 레포
        write(self.ops / "requirements.txt", "PyYAML\nanthropic==1.9.0  # OPS-OLD-MARK\n")
        write(self.ops / "product/requirements.txt", "anthropic==1.9.0\n")
        write(self.ops / "CLAUDE.md", "# x\n\n작업 기기는 **M1 Mac 하나**다 (CUDA 없음) OPS-OLD-MARK.\n\n## 스택 · 평가셋 · 알려진 병목\n본문 STACK-OLD-MARK\n\n### 평가셋\n평가셋 줄\n\n### 알려진 병목\n정답 베끼기 줄 BOTTLENECK-MARK\n")
        commit(self.ops, "old", BEFORE)
        write(self.ops / "requirements.txt", "PyYAML\nanthropic==2.18.0  # OPS-LATER-MARK\n")
        write(self.ops / "CLAUDE.md", "# x\n\n작업 기기는 OPS-LATER-MARK.\n\n## 스택 · 평가셋 · 알려진 병목\nSTACK-LATER-MARK\n\n### 평가셋\n")
        commit(self.ops, "later", AFTER)
        # 감시 대상 미러 (D2)
        write(self.mm / "pyproject.toml", "[project]\ndependencies = ['boto3']  # MM-OLD-MARK\n")
        write(self.mm / "CLAUDE.md", "# mm\n\n## 스택 · 의존성\nMM-STACK-OLD-MARK\n\n## 다른 절\nMM-SECRET-SOURCE-NOTE\n")
        write(self.mm / "LICENSE", "MIT License MM-LICENSE-OLD-MARK\n")
        write(self.mm / "src/app.py", "print('MM-SOURCE-CODE-MARK')\n")
        commit(self.mm, "old", BEFORE)
        write(self.mm / "pyproject.toml", "[project]\ndependencies = ['boto3', 'newdep']  # MM-LATER-MARK\n")
        write(self.mm / "LICENSE", "Apache License MM-LICENSE-LATER-MARK\n")
        commit(self.mm, "later", AFTER)
        # ADR repo
        write(self.adr / "radar-slots.yaml", "prefer: [SLOTS-OLD-MARK]\n")
        write(self.adr / "radar-targets.json", json.dumps([{"repo": "mm-repo", "path": "../mm"}, {"repo": "decision-radar", "path": "../ops"}]))
        commit(self.adr, "old", BEFORE)
        write(self.adr / "docs/adr/0080-t0.md", adr_md("초안 0", "DRAFT0-FIRST-MARK"))
        write(self.adr / "docs/adr/0081-t1.md", adr_md("초안 1", "DRAFT1-FIRST-MARK"))
        commit(self.adr, "radar detect: ADR 0080 · 0081", DRAFT_AT)
        write(self.adr / "radar-slots.yaml", "prefer: [SLOTS-LATER-MARK]\n")
        write(self.adr / "radar-technologies.yaml", "technologies: []  # TECH-LATER-MARK\n")
        write(self.adr / "radar-facts.yaml", "# FACTS-LATER-MARK\n")
        write(self.adr / "radar-targets.json", json.dumps([{"repo": "mm-repo", "path": "../mm"}, {"repo": "later-target", "path": "../nope"}]))
        commit(self.adr, "later", AFTER)
        write(self.adr / "docs/adr/0080-t0.md", adr_md("초안 0", "DRAFT0-EDITED-LATER-MARK"))
        commit(self.adr, "human edit", LATER)
        # 항목 yaml (작업 트리 — 사람이 닫은 뒤의 상태)
        for i, (life, human) in enumerate([("CLOSED", True), ("DONE", True), ("USER_REVIEW", False)]):
            hist = [{"at": AT, "by": "graph", "to": "USER_REVIEW", "decision": "approve"}, {"at": DRAFT_AT, "by": "graph", "event": "pr_opened", "pr": 100 + i}]
            if human:
                hist.append({"at": LATER, "by": "human", "to": life, "reason": "reject" if life == "CLOSED" else None, "note": "HUMAN-NOTE-MARK"})
            write(self.adr / f".radar/items/2026-12-08-detect-t{i}.yaml", yaml.safe_dump({
                "id": f"2026-12-08-detect-t{i}", "kind": "detect", "lifecycle": life, "adr": f"008{i}", "created": AT, "updated": LATER, "fingerprint": {"files": {"x": "FINGERPRINT-MARK"}},
                "stack": {"decision-radar": {"deps": ["STACK-FIELD-MARK"]}}, "export": {"state": "closed", "reason": "EXPORT-MARK"}, "sources": [f"hf-model:org/m{i}"],
                "scope": {"technology": f"tech{i}", "affected": [{"repo": "mm-repo", "component": "x"}]}, "history": hist}, allow_unicode=True))
        # 앱 데이터 · 코퍼스
        self.data.mkdir(exist_ok=True)
        drafts = [{"adr": f"008{i}", "title": f"초안 {i}", "technology": f"tech{i}", "validate_errors": []} for i in range(3)]
        runs = [{"id": "r1", "flow": "detect", "at": AT, "ok": True, "input": WEEK, "drafts": drafts, "summary": ["소식 3건"], "excluded": [], "usage": {"model": "claude-sonnet-5-5"}},
                {"id": "r0", "flow": "detect", "at": "2026-12-01T10:00:00+09:00", "ok": True, "input": "2026-W49", "drafts": drafts[:1], "summary": [], "excluded": []},
                {"id": "r2", "flow": "revisit", "at": AFTER, "ok": True, "input": WEEK, "drafts": [], "summary": [], "excluded": []}]
        write(self.data / "runs.jsonl", "\n".join(json.dumps(r, ensure_ascii=False) for r in runs) + "\n")
        if cli_runs:
            cr = self.data / "cli-runs" / "20261208-100030-detect-draft-1"
            write(cr / "result.json", json.dumps({"agent": "detect-draft", "started": "2026-12-08T10:00:30+0900", "ok": True, "subtype": "success",
                                                  "structured_output": {"title": "초안 1", "context": "CLIRUN-DRAFT1-MARK"}}, ensure_ascii=False))
            write(cr / "seen.txt", "후보 1\n")
        write(self.snaps / WEEK / "items.jsonl", "\n".join(json.dumps({"id": f"hf-model:org/m{i}", "title": f"org/m{i}", "url": "u", "created_at": "2026-12-01", "text": f"카드 CARD-{i}", "meta": {}}) for i in range(3)) + "\n")
        # 정기 실행 폴더 (건드리지 않아야 한다)
        self.regular = self.data / "ops" / WEEK
        write(self.regular / "attempts.jsonl", '{"status": "passed"}\n')
        self.log = t / "cli.log"

    def args(self, *extra, tag="t1"):
        return ["--week", WEEK, "--tag", tag, "--snapshots", str(self.snaps), "--data-dir", str(self.data), "--adr", str(self.adr), "--ops-repo", str(self.ops),
                "--out-root", str(self.out), "--no-gh"] + list(extra)

    def go(self, *extra, tag="t1", env=None):
        os.environ["RADAR_FAKE_DIAG_MODE"], os.environ["RADAR_FAKE_DIAG_LOG"] = "good", str(self.log)
        os.environ.update(env or {})
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                rc = replay.main(self.args(*extra, tag=tag), bin=FAKE)
        finally:
            for k in ["RADAR_FAKE_DIAG_MODE", "RADAR_FAKE_DIAG_LOG"] + list(env or {}):
                os.environ.pop(k, None)
        return rc, buf.getvalue()

    def calls(self):
        return [json.loads(x) for x in self.log.read_text(encoding="utf-8").splitlines()] if self.log.exists() else []

    def rdir(self, tag="t1"):
        return self.out / f"{WEEK}-{tag}"

    def tree_hash(self, root):
        h = hashlib.sha256()
        for p in sorted(Path(root).rglob("*")):
            h.update(str(p.relative_to(root)).encode())
            if p.is_file():
                h.update(p.read_bytes())
        return h.hexdigest()


def read(p):
    return Path(p).read_text(encoding="utf-8")


def evidence_only(w, tag="t1"):
    """모델이 읽는 증거(evidence/ · evidence-d2/ · facts.json · evidence.json)만 이어 붙인다 — run/ · proposals는 뺀다."""
    d = w.rdir(tag) / "diagnose"
    parts = []
    for sub in ("evidence", "evidence-d2"):
        for p in sorted((d / sub).rglob("*")):
            if p.is_file():
                parts.append(f"## {p.relative_to(d)}\n" + p.read_text(encoding="utf-8"))
    parts += [read(d / "facts.json"), read(d / "evidence.json")]
    return "\n".join(parts)


# ── 시점 재현 ───────────────────────────────────────────────────────

def test_asof_reads_old_commits_and_leaks_nothing_from_later():
    w = World()
    rc, out = w.go()
    assert rc == 0, out
    ev = evidence_only(w)
    for mark in ("OPS-OLD-MARK", "STACK-OLD-MARK", "SLOTS-OLD-MARK", "MM-OLD-MARK", "MM-STACK-OLD-MARK", "MM-LICENSE-OLD-MARK"):     # 앞 커밋 내용은 있어야 한다 (읽지 않아서 누출이 없는 것이 아니다)
        assert mark in ev, f"as-of 시점의 내용이 증거에 없다: {mark}"
    for mark in ("OPS-LATER-MARK", "STACK-LATER-MARK", "SLOTS-LATER-MARK", "TECH-LATER-MARK", "FACTS-LATER-MARK", "MM-LATER-MARK", "MM-LICENSE-LATER-MARK",
                 "DRAFT0-EDITED-LATER-MARK", "later-target", "newdep"):
        assert mark not in ev, f"as-of 뒤에 바뀐 내용이 증거에 들어갔다: {mark}"
    assert "2.18.0" not in ev and "anthropic==1.9.0" in ev                            # 지금 판의 버전이 아니라 그때 판
    assert "BOTTLENECK-MARK" not in ev                                                # 알려진 병목 절은 뺀다(기존 규칙)
    assert "MM-SECRET-SOURCE-NOTE" not in ev and "MM-SOURCE-CODE-MARK" not in ev      # D2는 좁게 — 다른 절 · 소스는 안 들어간다
    e = json.loads(read(w.rdir() / "diagnose" / "evidence.json"))
    assert "evidence/known-facts.json" not in e["files"], "그 시점에 없던 radar-facts.yaml이 known-facts로 들어갔다"
    d2 = sorted(f for f, m in e["files"].items() if m["grade"] == "D2")
    assert d2 and all(f.startswith("evidence-d2/mm-repo/") for f in d2), d2
    assert not any("later-target" in f for f in e["files"])
    info = e["replay"]["runs"][0]
    assert info["as_of"] == AT and info["ops"]["commit"] and info["adr"]["commit"] and "adr:radar-facts.yaml" in info["missing"] and "adr:radar-technologies.yaml" in info["missing"]
    sha_old = sh(w.ops, "rev-list", "-1", f"--before={AT}", "main").strip()
    assert info["ops"]["commit"] == sha_old and sh(w.ops, "rev-list", "-1", "main").strip() != sha_old
    assert any(m["source"].startswith(f"git:ops@{sha_old[:10]}:") for m in e["files"].values()), "출처가 임시 폴더 경로로 남았다"
    assert not any("ops-replay-" in m["source"] for m in e["files"].values())


def test_leak_check_is_not_vacuous_when_asof_moves_later():
    """시각을 뒤로 밀면(as-of를 AFTER 뒤로) 뒤 커밋의 표지가 들어와야 한다 — 위 시험이 무력하지 않다는 증거."""
    w = World()
    runs = [json.loads(x) for x in read(w.data / "runs.jsonl").splitlines()]
    runs[0]["at"] = "2026-12-10T10:00:00+09:00"
    # 항목 yaml의 created도 같이 옮긴다
    for p in (w.adr / ".radar/items").glob("*.yaml"):
        write(p, read(p).replace(AT, "2026-12-10T10:00:00+09:00"))
    write(w.data / "runs.jsonl", "\n".join(json.dumps(r, ensure_ascii=False) for r in runs) + "\n")
    rc, out = w.go()
    assert rc == 0, out
    ev = evidence_only(w)
    assert "OPS-LATER-MARK" in ev and "SLOTS-LATER-MARK" in ev and "OPS-OLD-MARK" not in ev


def test_draft_body_sources_and_recorded():
    w = World()
    rc, _ = w.go()
    assert rc == 0
    e = json.loads(read(w.rdir() / "diagnose" / "evidence.json"))
    its = e["items"]
    assert its["2026-12-08-detect-t1"]["draft_source"] == "cli-runs" and its["2026-12-08-detect-t0"]["draft_source"] == "adr-first-commit" and its["2026-12-08-detect-t2"]["draft_source"] is None
    d1 = read(w.rdir() / "diagnose" / "evidence/triage/2026-12-08-detect-t1/draft.json")
    assert "CLIRUN-DRAFT1-MARK" in d1
    d0 = read(w.rdir() / "diagnose" / "evidence/triage/2026-12-08-detect-t0/draft.md")
    assert "DRAFT0-FIRST-MARK" in d0 and "EDITED-LATER" not in d0                    # 사람이 고치기 전 첫 판
    assert any("2026-12-08-detect-t2" in n for n in e["flags"]["detect:1:drafts"].get("notes", [])), "초안 본문이 없는 항목은 notes에 남는다"
    # cli-runs가 없으면 ADR 첫 판으로 (t1도)
    w2 = World(cli_runs=False)
    rc, _ = w2.go()
    assert rc == 0
    e2 = json.loads(read(w2.rdir() / "diagnose" / "evidence.json"))
    assert e2["items"]["2026-12-08-detect-t1"]["draft_source"] == "adr-first-commit"
    assert "DRAFT1-FIRST-MARK" in read(w2.rdir() / "diagnose" / "evidence/triage/2026-12-08-detect-t1/draft.md")


def test_human_decision_fields_are_not_in_evidence():
    w = World()
    rc, _ = w.go()
    assert rc == 0
    ev = evidence_only(w)
    for mark in ("HUMAN-NOTE-MARK", "EXPORT-MARK", "FINGERPRINT-MARK", "STACK-FIELD-MARK"):
        assert mark not in ev, mark
    for n in range(3):
        item = json.loads(read(w.rdir() / "diagnose" / f"evidence/triage/2026-12-08-detect-t{n}/item.json"))
        assert "lifecycle" not in item and "export" not in item and "updated" not in item and all(h.get("by") != "human" for h in item["history"]), item
    # 비교용 — 진짜 파일에는 그 칸이 있었다 (표지가 증거에서 빠진 것이 원래 없어서가 아니다)
    assert "HUMAN-NOTE-MARK" in read(w.adr / ".radar/items/2026-12-08-detect-t0.yaml")


def test_outputs_only_in_replay_folder_and_regular_week_untouched():
    w = World()
    before = w.tree_hash(w.regular)
    ops_before = w.tree_hash(w.ops / ".git" / "refs")
    rc, _ = w.go()
    assert rc == 0
    assert w.tree_hash(w.regular) == before and sorted(p.name for p in w.regular.iterdir()) == ["attempts.jsonl"]
    assert read(w.regular / "attempts.jsonl") == '{"status": "passed"}\n'
    d = w.rdir()
    assert (d / "diagnose" / "proposals.json").is_file() and (d / "diagnose" / "proposals.md").is_file() and (d / "replay.json").is_file() and (d / "sessions.jsonl").is_file()
    assert [p.name for p in w.out.iterdir()] == [f"{WEEK}-t1"] and not (w.data / "ops" / WEEK / "diagnose").exists()
    assert w.tree_hash(w.ops / ".git" / "refs") == ops_before                          # 읽기만 — git 상태를 안 바꿨다
    facts = json.loads(read(d / "diagnose" / "facts.json"))
    assert facts["replay"]["as_of"] == {"1": AT} and facts["flags"] and all(f["level"] == "note" for f in facts["flags"]), "재현에는 fault · gap 깃발이 없다"
    prop = json.loads(read(d / "diagnose" / "proposals.json"))
    assert prop["diagnoses"] == [] and len(prop["triage"]) == 3                       # 진단 검사(check_proposals)가 사슬 깃발 없이 통과했다
    assert json.loads(read(d / "replay.json"))["limits"]


def test_replay_policy_is_the_regular_diagnose_policy_and_session_has_only_evidence():
    w = World()
    rc, _ = w.go()
    assert rc == 0
    call = w.calls()[0]
    assert call["api_key"] is False
    files = call["files"]
    assert "facts.json" in files and "evidence.json" in files and any(f.startswith("evidence-d2/") for f in files)
    assert not any(f in files for f in ("replay.json", "sessions.jsonl", "score.json"))
    assert replay.DEFAULT_POLICY == rp.ROLES / "ops-diagnose.yaml"


def test_dry_run_writes_nothing_and_calls_no_model():
    w = World()
    rc, out = w.go("--dry-run")
    assert rc == 0 and not w.out.exists() and w.calls() == []
    assert f"as-of {AT}" in out and "초안 3건" in out and "정답 기각 1 · 남김 1 · 없음 1" in out and "'cli-runs': 1" in out and "adr-first-commit" in out
    assert "evidence-d2/mm-repo/" in out


def test_session_cap_counts_separately_and_blocks_extra_runs():
    w = World()
    rc, _ = w.go("--max-sessions", "1")
    assert rc == 0 and len(w.calls()) == 1
    rc, out = w.go("--max-sessions", "1")                                             # 같은 폴더 — 상한 1을 넘었다
    assert rc == 2 and len(w.calls()) == 1 and "넘어" in out
    assert read(w.regular / "attempts.jsonl") == '{"status": "passed"}\n'              # 정기 실행의 시도 기록은 안 센다
    rc, _ = w.go(tag="t2")                                                              # 다른 태그는 따로 센다
    assert rc == 0 and len(w.calls()) == 2


def test_lookup_stage_is_in_replay_folder_and_counts_toward_cap():
    w = World()
    seen = []
    orig = lookup.main
    lookup.main = lambda argv, bin=None, web_env=None: (seen.append(argv), 0)[1]
    try:
        lk = json.dumps([{"id": "L1", "question": "지원 플랫폼은?", "why": "증거에 없다", "item_id": "2026-12-08-detect-t0"}], ensure_ascii=False)
        rc, _ = w.go("--max-sessions", "2", env={"RADAR_FAKE_DIAG_LOOKUPS": lk})
        assert rc == 0 and len(seen) == 1
        argv = seen[0]
        assert argv[argv.index("--diag") + 1] == str(w.rdir() / "diagnose") and argv[argv.index("--out") + 1] == str(w.rdir() / "lookup")
        assert len(read(w.rdir() / "sessions.jsonl").splitlines()) == 2
        rc, _ = w.go("--max-sessions", "2", tag="t3", env={"RADAR_FAKE_DIAG_LOOKUPS": lk})       # 진단 + 찾기 = 2
        assert rc == 0 and len(seen) == 2
        rc, _ = w.go("--max-sessions", "1", tag="t4", env={"RADAR_FAKE_DIAG_LOOKUPS": lk})       # 진단 1개로 상한 — 찾기는 못 연다
        assert rc == 2 and len(seen) == 2
        rc, _ = w.go("--no-lookup", "--max-sessions", "2", tag="t5", env={"RADAR_FAKE_DIAG_LOOKUPS": lk})
        assert rc == 0 and len(seen) == 2
    finally:
        lookup.main = orig


def test_no_runs_for_week_is_a_clean_failure():
    w = World()
    os.environ["RADAR_FAKE_DIAG_LOG"] = str(w.log)
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            rc = replay.main(["--week", "2026-W01", "--data-dir", str(w.data), "--adr", str(w.adr), "--ops-repo", str(w.ops), "--out-root", str(w.out), "--no-gh"], bin=FAKE)
    finally:
        os.environ.pop("RADAR_FAKE_DIAG_LOG", None)
    assert rc == 1 and not w.out.exists()


def test_w50_case_names_are_gone_from_prompts_and_rule_text():
    banned = ("electron-builder", "Fable", "Nemotron", "Yuanbao", "MPS", "MedGemma")
    for name in ("ops-diagnose.prompt.md", "ops-lookup.prompt.md", "ops-diagnose.schema.json", "ops-lookup.schema.json"):
        t = read(rp.ROLES / name)
        for b in banned:
            assert b not in t, f"{name}에 W50 사건 이름이 예시로 남았다: {b}"
    from roles.ops import actions
    assert not any(b in str(actions.TRIAGE_RULES) for b in banned)
    assert "Pro 구독으로 쓸 수 있나" not in read(rp.ROLES / "ops-lookup.prompt.md")
    # 변경 (2026-12-11, 연습 주 W47 · W48 사람 사유 — W48 판단 20건 중 8건이 other): paid_api · runtime_fit · slot_mismatch · unclear_use · not_used를 더했다.
    # 12/14 얼리기 뒤에는 다시 고정한다 (사전 등록 — role-ops §11)
    assert sorted(actions.TRIAGE_RULES) == sorted(["none", "prerelease", "gpu_only", "not_on_subscription", "duplicate", "same_family_bigger", "wrong_fact",
                                                   "paid_api", "runtime_fit", "slot_mismatch", "unclear_use", "not_used", "other"]), "이유 종류는 등록 없이 바꾸지 않는다"
    # 연습 주(W48) 사건 이름도 예시로 넣지 않는다 — 규칙은 일반 기준만
    for name in ("ops-diagnose.prompt.md", "ops-lookup.prompt.md"):
        t = read(rp.ROLES / name)
        for b in ("jina", "pplx", "lookatmyquant", "Repo-Premium", "GPT-6.2", "zerank", "Haru", "DNA-VL", "GLiNER", "Opus 4.5"):
            assert b not in t, f"{name}에 W48 사건 이름이 예시로 남았다: {b}"


# ── 채점 ───────────────────────────────────────────────────────────

def score_world():
    """고정 fixture — 사람 기각 4(후보 2 · 불확실 1 · 남김 1) · 사람 남김 4(잘못 잡음 1 · 불확실 1 · 남김 2) · 정답 없음 2."""
    tmp = Path(tempfile.mkdtemp(prefix="ops-score-test-"))
    adr = tmp / "adr"
    root = tmp / "replay"
    spec = [  # (이름, lifecycle, 사람 기각?, ADR status, 에이전트 분류, rule)
        ("r1", "CLOSED", True, None, "reject_candidate", "prerelease"),
        ("r2", "CLOSED", True, "adopted", "reject_candidate", "other"),            # ADR status가 adopted여도 사람 기각이 먼저다
        ("r3", "CLOSED", True, None, "unsure", "none"),
        ("r4", "CLOSED", True, None, "keep", "none"),
        ("k1", "DONE", False, "rejected", "keep", "none"),                         # DONE이면 남김 (ADR status가 rejected여도 규칙대로)
        ("k2", "DONE", False, "adopted", "reject_candidate", "gpu_only"),          # 잘못 잡음
        ("k3", "PR_OPEN", False, "adopted", "unsure", "none"),                     # ADR status adopted → 남김
        ("k4", "DONE", False, None, "keep", "none"),
        ("u1", "USER_REVIEW", False, "adopted", "reject_candidate", "other"),     # 정답 없음 (아직 사람이 안 정했다)
        ("u2", "CLOSED", False, None, "keep", "none"),                             # 사람이 닫지 않은 닫힘 — 정답 없음
    ]
    for name, life, hrej, st, sug, rule in spec:
        hist = [{"at": "2026-12-08T10:00:00+09:00", "by": "graph", "to": "USER_REVIEW"}]
        if hrej:
            hist.append({"at": "2026-12-09T10:00:00+09:00", "by": "human", "to": "CLOSED", "reason": "reject", **({"note": "이유 글 NOTE-r1"} if name == "r1" else {})})
        write(adr / f".radar/items/2026-12-08-detect-{name}.yaml", yaml.safe_dump({"id": f"2026-12-08-detect-{name}", "lifecycle": life, "adr": f"09{spec.index((name, life, hrej, st, sug, rule)):02d}", "history": hist}))
        if st:
            write(adr / f"docs/adr/09{spec.index((name, life, hrej, st, sug, rule)):02d}-{name}.md", f"---\nstatus: {st}\n---\n# x\n")
    items = {f"2026-12-08-detect-{n}": {"adr": "x", "run_seq": 1, "draft_source": "cli-runs", "files": []} for n, *_ in spec}
    tri = [{"item": f"2026-12-08-detect-{n}", "suggestion": sug, "rule": rule,
            "reasons": [{"quote": "q" * 8, "file": f"evidence/triage/2026-12-08-detect-{n}/item.json"}] if sug == "reject_candidate" else []} for n, _, _, _, sug, rule in spec]
    d = root / f"{WEEK}-t1"
    write(d / "diagnose" / "evidence.json", json.dumps({"week": WEEK, "items": items}))
    write(d / "diagnose" / "proposals.json", json.dumps({"week": WEEK, "diagnoses": [], "triage": tri, "unknown": [], "lookups": []}))
    write(d / "replay.json", json.dumps({"week": WEEK, "tag": "t1"}))
    return tmp, adr, root


def test_score_metrics_match_fixture():
    tmp, adr, root = score_world()
    s = score_replay.score_dir(root / f"{WEEK}-t1", adr)
    assert (s["human_reject_n"], s["human_reject_reject_candidate"], s["human_reject_unsure"], s["human_reject_keep"]) == (4, 2, 1, 1), s
    assert (s["human_keep_n"], s["human_keep_reject_candidate"], s["human_keep_unsure"], s["human_keep_keep"]) == (4, 1, 1, 2), s
    assert s["excluded_no_truth_n"] == 2 and s["excluded_manual_n"] == 0 and s["missing_triage_n"] == 0 and s["scored_n"] == 8
    assert s["reason_kind_counts"] == {"gpu_only": 1, "none": 5, "other": 1, "prerelease": 1} and s["other_n"] == 1
    assert s["reason_kind_counts_reject_candidate"] == {"gpu_only": 1, "other": 1, "prerelease": 1}
    rows = {r["item"].split("-detect-")[1]: r for r in s["items"]}
    assert rows["u1"]["human"] == "정답 없음" and rows["u1"]["scored"] is False and rows["u2"]["scored"] is False                   # USER_REVIEW 제외
    assert rows["r2"]["human"] == "기각" and rows["k1"]["human"] == "남김" and rows["k1"]["adr_status"] == "rejected"
    assert rows["r1"]["human_reason"] == "이유 글 NOTE-r1" and rows["r4"]["human_reason"] == ""                                      # 이유 글이 있으면 보이고 없으면 빈 칸
    assert rows["r1"]["cited"] == ["evidence/triage/2026-12-08-detect-r1/item.json"]
    shutil.rmtree(tmp)


def test_score_exclude_and_cli_files_and_combined_table():
    tmp, adr, root = score_world()
    rc = score_replay.main(["--week", WEEK, "--tag", "t1", "--adr", str(adr), "--root", str(root), "--exclude", "r2,2026-12-08-detect-k2"])
    assert rc == 0
    s = json.loads(read(root / f"{WEEK}-t1" / "score.json"))
    assert s["excluded_manual_n"] == 2 and s["human_reject_n"] == 3 and s["human_keep_n"] == 3 and s["human_reject_reject_candidate"] == 1 and s["human_keep_reject_candidate"] == 0 and s["other_n"] == 0
    md = read(root / f"{WEEK}-t1" / "score.md")
    for needle in ("human_reject", "잘못 잡음", "이유 글 NOTE-r1", "item.json", "--exclude", "정답 없음"):
        assert needle in md or needle in ("human_reject",), needle
    # 두 주 합치기 — 같은 fixture를 W49 이름으로 복사
    shutil.copytree(root / f"{WEEK}-t1", root / "2026-W49-t1")
    rc = score_replay.main(["--weeks", f"2026-W49,{WEEK}", "--tag", "t1", "--adr", str(adr), "--root", str(root)])
    assert rc == 0
    c = json.loads(read(root / "_combined" / f"2026-W49+{WEEK}-t1" / "score.json"))
    assert c["human_reject_n"] == 8 and c["human_keep_n"] == 8 and c["human_reject_reject_candidate"] == 4 and c["reason_kind_counts"]["none"] == 10 and len(c["items"]) == 20
    assert (root / "_combined" / f"2026-W49+{WEEK}-t1" / "score.md").is_file()
    shutil.rmtree(tmp)


def test_score_metric_names_are_fixed():
    tmp, adr, root = score_world()
    s = score_replay.score_dir(root / f"{WEEK}-t1", adr)
    names = {"week", "tag", "replay_dir", "scored_n", "human_reject_n", "human_reject_reject_candidate", "human_reject_unsure", "human_reject_keep", "human_keep_n", "human_keep_reject_candidate",
             "human_keep_unsure", "human_keep_keep", "reason_kind_counts", "reason_kind_counts_reject_candidate", "other_n", "excluded_no_truth_n", "excluded_manual_n", "missing_triage_n", "items",
             "check_failed_n", "excluded_manual"}   # 뒤 둘은 #518에서 더했다 — 기존 이름은 그대로
    assert set(s) == names, set(s) ^ names
    shutil.rmtree(tmp)


def test_score_check_failed_counts_as_unsure_and_is_reported():
    """#518: 코드가 내린 항목(rule check_failed)은 unsure로 센다 — 예전 모양(suggestion이 그대로 남은 출력)이어도. check_failed_n에 센다."""
    tmp, adr, root = score_world()
    pj = root / f"{WEEK}-t1" / "diagnose" / "proposals.json"
    p = json.loads(read(pj))
    for t in p["triage"]:
        if t["item"].endswith("-detect-r1"):          # 사람 기각 · 원래 reject_candidate — 코드가 내렸다(새 모양)
            t.update(original_suggestion="reject_candidate", suggestion="unsure", rule="check_failed", reasons=[], check_errors=["triage[0].reasons[0]: 인용이 너무 짧다"])
        if t["item"].endswith("-detect-k2"):          # 사람 남김 · 잘못 잡음이었던 것 — suggestion이 그대로여도 check_failed면 unsure
            t.update(rule="check_failed")
    write(pj, json.dumps(p))
    s = score_replay.score_dir(root / f"{WEEK}-t1", adr)
    assert s["check_failed_n"] == 2
    assert (s["human_reject_n"], s["human_reject_reject_candidate"], s["human_reject_unsure"], s["human_reject_keep"]) == (4, 1, 2, 1), s          # r1이 후보에서 불확실로
    assert (s["human_keep_n"], s["human_keep_reject_candidate"], s["human_keep_unsure"], s["human_keep_keep"]) == (4, 0, 2, 2), s                  # k2가 잘못 잡음에서 불확실로
    assert s["reason_kind_counts"]["check_failed"] == 2
    shutil.rmtree(tmp)


def test_score_exclude_file_keeps_reasons_and_is_shown():
    """#518: --exclude-file {exclude: [{item, why}]} — 사유와 함께 빼고 score.json · score.md에 보인다. --exclude id,id와 함께 쓰면 합쳐 센다."""
    tmp, adr, root = score_world()
    ex = tmp / "exclude.yaml"
    write(ex, yaml.safe_dump({"exclude": [{"item": "2026-12-08-detect-r1", "why": "WHY-R1 그 시점 증거로 볼 수 없던 결정"}, {"item": "k2", "why": "WHY-K2 감시 대상에서 뺌"}]}, allow_unicode=True))
    rc = score_replay.main(["--week", WEEK, "--tag", "t1", "--adr", str(adr), "--root", str(root), "--exclude-file", str(ex), "--exclude", "r4"])
    assert rc == 0
    s = json.loads(read(root / f"{WEEK}-t1" / "score.json"))
    assert s["excluded_manual_n"] == 3 and s["human_reject_n"] == 2 and s["human_keep_n"] == 3, s                  # r1 · r4(기각) · k2(남김)이 빠졌다
    why = {r["item"].split("-detect-")[1]: r["why"] for r in s["excluded_manual"]}
    assert why["r1"].startswith("WHY-R1") and why["k2"].startswith("WHY-K2") and why["r4"] == "", why
    md = read(root / f"{WEEK}-t1" / "score.md")
    assert "제외 — 그 시점 증거로 볼 수 없던 결정" in md and "WHY-R1" in md and "WHY-K2" in md and "check_failed_n" in md
    # 모양이 틀린 파일은 조용히 넘어가지 않는다
    for bad in ({"exclude": [{"item": "r1"}]}, {"exclude": []}, {"nope": 1}, {"exclude": [{"item": "r1", "why": " "}]}):
        write(ex, yaml.safe_dump(bad))
        try:
            score_replay.load_exclude_file(ex)
        except SystemExit:
            continue
        raise AssertionError(f"모양이 틀린 --exclude-file이 통과했다: {bad}")
    # 합친 표에도 제외 표가 이어진다
    shutil.copytree(root / f"{WEEK}-t1", root / "2026-W49-t1")
    write(ex, yaml.safe_dump({"exclude": [{"item": "k2", "why": "WHY-K2"}]}))
    rc = score_replay.main(["--weeks", f"2026-W49,{WEEK}", "--tag", "t1", "--adr", str(adr), "--root", str(root), "--exclude-file", str(ex)])
    c = json.loads(read(root / "_combined" / f"2026-W49+{WEEK}-t1" / "score.json"))
    assert rc == 0 and c["excluded_manual_n"] == 2 and len(c["excluded_manual"]) == 2 and "제외 — 그 시점" in read(root / "_combined" / f"2026-W49+{WEEK}-t1" / "score.md")
    shutil.rmtree(tmp)


def test_score_with_real_replay_output_roundtrip():
    """재현 → 채점이 끝까지 이어진다 (가짜 claude는 전부 keep): 사람 기각 t0는 놓침, 사람 남김 t1은 keep, USER_REVIEW t2는 제외."""
    w = World()
    rc, _ = w.go()
    assert rc == 0
    s = score_replay.score_dir(w.rdir(), w.adr)
    assert (s["human_reject_n"], s["human_reject_keep"], s["human_keep_n"], s["human_keep_keep"], s["excluded_no_truth_n"]) == (1, 1, 1, 1, 1), s
    assert {r["item"]: r["draft_source"] for r in s["items"]}["2026-12-08-detect-t0"] == "adr-first-commit"


TESTS = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]


def main():
    bad = 0
    for t in TESTS:
        try:
            t()
            print(f"  ok   {t.__name__}")
        except Exception:  # noqa: BLE001
            bad += 1
            print(f"  FAIL {t.__name__}")
            traceback.print_exc()
    print(f"{len(TESTS) - bad}/{len(TESTS)} 통과")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
