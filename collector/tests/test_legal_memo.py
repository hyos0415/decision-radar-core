"""법무 메모 단계 · 역할 정책 실행기 오프라인 테스트 — 가짜 claude(fake_role_cli.py) · 가짜 Linear (HYO-305).

  python collector/tests/test_legal_memo.py

규율 3: 경계 · 검사가 **잡아야 할 것을 잡는지**를 먼저 본다 — 정책 밖 파일 · 쓰기 도구 · A3 · 지어낸 인용 · 결론 어휘 · 턴 초과.
실제 Linear를 부르지 않도록 main에는 언제나 가짜 linear 또는 --no-linear를 준다(.env에 LINEAR_API_KEY가 있을 수 있다).
"""
import copy
import json
import os
import sys
import tempfile
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from collector.regulation import memo  # noqa: E402
from roles import policy as rp  # noqa: E402

FAKE = str(Path(__file__).resolve().parent / "fake_role_cli.py")
W50, W51, W52 = "2026-W50", "2026-W51", "2026-W52"

PROFILE = """# 사실 프로필 — 시험
## 구현 사실 — 웹 데모
- 받는 건강 정보: 증상 문답 문장
- 국외 이전 — 모델: 아시아 리전
"""


def art(text):
    return {"title": "t", "text": text, "hash": str(hash(text))}


def law(eff, arts, upcoming=()):
    return {"current": {"name": "x", "mst": "100", "effective": eff, "promulgated": "20260101", "status": "현행", "kind": "일부개정",
                        "articles": arts},
            "upcoming": [{"name": "x", "mst": "200", "effective": e, "promulgated": "20260908", "status": "시행예정", "kind": "일부개정",
                          "changed": ch} for e, ch in upcoming]}


PIPA_2_OLD = "제2조(정의) 이 법에서 사용하는 용어의 뜻은 다음과 같다.\n1. \"개인정보\"란 살아 있는 개인에 관한 정보를 말한다."
PIPA_2_NEW = "제2조(정의) 이 법에서 사용하는 용어의 뜻은 다음과 같다.\n1. \"개인정보\"란 살아 있는 개인에 관한 정보로서 알아볼 수 있는 것을 말한다."
PIPA_2_UP = PIPA_2_NEW + "\n9. \"인공지능기술\"이란 학습 · 추론 등을 구현하는 기술을 말한다."
PIPA_23 = "제23조(민감정보의 처리 제한) 개인정보처리자는 건강에 관한 정보를 처리하여서는 아니 된다."


def laws_w51():
    return {"fetched": "2026-12-15", "errors": [], "laws": {
        "개인정보 보호법": law("20261210", {"2": art(PIPA_2_NEW), "23": art(PIPA_23 + " 다만 별도 동의를 받은 경우는 그러하지 아니하다."),
                                         "28의12": {"missing": True}},   # 지금 판에 없는 조문 — 2027-03-09 판에서 신설
                         [("20270309", {"2": art(PIPA_2_UP), "28의12": art("제28조의12(인공지능기술 개발을 위한 개인정보의 처리 특례) 목적 외로 이용할 수 있다.")})]),
        "의료기기법": law("20261020", {"2": art("제2조(정의) 의료기기란 질병을 진단하는 제품을 말한다.")},
                     [("20271021", {"2": art("제2조(정의) 의료기기란 질병을 진단 · 예측하는 제품을 말한다.")})]),
        "디지털의료제품법": law("20261008", {"2": art("제2조(정의) 디지털의료기기란 소프트웨어를 포함한다.")},
                         [("20261220", {"2": art("제2조(정의) 디지털의료기기란 인공지능 소프트웨어를 포함한다.")})]),
        "인공지능 발전과 신뢰 기반 조성 등에 관한 기본법": law("20260721", {"31": art("제31조(투명성 확보 의무) 사업자는 이용자에게 사전에 고지하여야 한다.")},
                                                 [("20270421", {"31": art("제31조(투명성 확보 의무) 사업자는 이용자에게 사전에 알기 쉽게 고지하여야 한다.")})]),
    }, "signals": [
        {"kind": "current_changed", "law": "개인정보 보호법", "article": "2", "from": "20260911", "to": "20261210"},
        {"kind": "current_changed", "law": "개인정보 보호법", "article": "23", "from": "20260911", "to": "20261210"},
        {"kind": "upcoming_new", "law": "개인정보 보호법", "effective": "20270309", "promulgated": "20260908", "articles": ["28의12", "2"],
         "baseline": False},
        {"kind": "upcoming_new", "law": "의료기기법", "effective": "20271021", "promulgated": "20261020", "articles": ["2"], "baseline": True},
        {"kind": "upcoming_due", "law": "디지털의료제품법", "effective": "20261220", "articles": ["2"]},
        {"kind": "upcoming_new", "law": "인공지능 발전과 신뢰 기반 조성 등에 관한 기본법", "effective": "20270421", "promulgated": "20261020",
         "articles": ["31"], "baseline": False},
        {"kind": "missing_article", "law": "의료법", "article": "12"},
    ]}


def laws_w50():
    return {"fetched": "2026-12-08", "errors": [], "signals": [], "laws": {
        "개인정보 보호법": law("20260911", {"2": art(PIPA_2_OLD), "23": art(PIPA_23)})}}


BOARDS_W51 = {"fetched": "2026-12-15", "errors": [], "boards": {}, "signals": [
    {"kind": "board_new", "board": "privacy.go.kr/guide", "id": "1", "title": "생성형 AI 안내서 개정", "date": "2026-12-12", "files": ["a.pdf"],
     "baseline": False},
    {"kind": "board_new", "board": "privacy.go.kr/guide", "id": "2", "title": "옛 글", "date": "2026-01-01", "files": [], "baseline": True}]}


class World:
    def __init__(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="legal-memo-test-"))
        self.snaps, self.watch = self.tmp / "snaps", self.tmp / "adr" / "regulation"
        (self.watch / "mm").mkdir(parents=True)
        (self.watch / "mm" / "watch.yaml").write_text("target: mm\n", encoding="utf-8")
        (self.watch / "mm" / "fact-profile.md").write_text(PROFILE, encoding="utf-8")
        self.put(W50, laws_w50())
        self.put(W51, laws_w51(), BOARDS_W51)
        self.log = self.tmp / "cli.log"
        self.created = []

    def put(self, week, laws_json, boards_json=None):
        d = self.snaps / "regulation" / week / "mm"
        d.mkdir(parents=True, exist_ok=True)
        (d / "laws.json").write_text(json.dumps(laws_json, ensure_ascii=False), encoding="utf-8")
        if boards_json:
            (d / "boards.json").write_text(json.dumps(boards_json, ensure_ascii=False), encoding="utf-8")

    def linear(self):
        world = self

        class L:
            def create(self, title, body):
                world.created.append((title, body))
                return {"id": f"id{len(world.created)}", "identifier": f"HYO-{900 + len(world.created)}"}
        return L()

    def go(self, *extra, week=W51, mode="good", linear=True):
        os.environ["RADAR_FAKE_ROLE_MODE"], os.environ["RADAR_FAKE_ROLE_LOG"] = mode, str(self.log)
        try:
            args = ["--watch-root", str(self.watch), "--snapshots", str(self.snaps), "--week", week, *extra]
            if not linear:
                args.append("--no-linear")
            return memo.main(args, linear=self.linear() if linear else None, bin=FAKE)
        finally:
            os.environ.pop("RADAR_FAKE_ROLE_MODE", None)
            os.environ.pop("RADAR_FAKE_ROLE_LOG", None)

    def index(self, week=W51):
        return json.loads((self.snaps / "legal" / week / "index.json").read_text(encoding="utf-8"))

    def calls(self):
        return [json.loads(x) for x in self.log.read_text(encoding="utf-8").splitlines()] if self.log.exists() else []


# ── 정책 파일 · 검증 ────────────────────────────────────────────────

def test_legal_policy_loads_read_only():
    p = rp.load(memo.DEFAULT_POLICY)
    assert p["role"] == "legal" and set(p["tools"]) <= set(rp.READ_TOOLS), p["tools"]
    assert p["max_action"] == "A2" and all(r in ("A0", "A1", "A2") for r in p["actions"].values())
    assert p["checks"] == ["check_memo"] and p["limits"]["sessions_per_week"] == 3
    assert "결론 대신 질문" in p["_system"] and p["_schema"]["required"] == ["subject", "issues", "not_covered"]


def test_validate_rejects_what_it_should():
    """규율 3 — 하나씩 망가뜨린 정책이 전부 거부되는지."""
    import yaml
    good = yaml.safe_load((rp.ROLES / "legal.yaml").read_text(encoding="utf-8"))
    assert rp.validate(good) == [], rp.validate(good)
    bad = {
        "모르는 칸": lambda p: p.update(network=True),
        "빠진 칸": lambda p: p.pop("checks"),
        "쓰기 도구": lambda p: p.update(tools=["Read", "Write"]),
        "실행 도구": lambda p: p.update(tools=["Bash"]),
        "A3 행동": lambda p: p["actions"].update(send_query="A3"),
        "max_action 넘는 행동": lambda p: p.update(max_action="A1"),
        "max_action A3": lambda p: p.update(max_action="A3"),
        "모르는 검사": lambda p: p.update(checks=["looks_fine"]),
        "검사 없음": lambda p: p.update(checks=[]),
        "실행 루트 밖 glob": lambda p: p["data"].update(inputs=[{"path": "../secrets/*", "grade": "D0"}]),
        "절대 경로 glob": lambda p: p["data"].update(inputs=[{"path": "/etc/*", "grade": "D0"}]),
        "재귀 glob": lambda p: p["data"].update(inputs=[{"path": "**/*.md", "grade": "D0"}]),
        "등급 없는 자리": lambda p: p["data"].update(inputs=["fact-profile.md"]),
        "자리 등급이 역할 밖": lambda p: p["data"]["inputs"][0].update(grade="D2"),
        "자리 등급 모름": lambda p: p["data"]["inputs"][0].update(grade="D7"),
        "모르는 등급": lambda p: p["data"].update(grades=["D9"]),
        "모르는 엔진": lambda p: p["engine"].update(kind="api"),
        "음수 상한": lambda p: p["limits"].update(sessions_per_week=-1),
        "engine 모르는 칸": lambda p: p["engine"].update(temperature=1),
    }
    for name, fn in bad.items():
        p = copy.deepcopy(good)
        fn(p)
        assert rp.validate(p), f"거부해야 한다: {name}"


def f(grade, text="x"):
    return {"text": text, "grade": grade, "origin": "test"}


def test_stage_refuses_files_outside_policy():
    """자리 밖 경로 · 자리 등급과 다른 등급 · 역할이 볼 수 없는 등급 · 등급 없는 파일은 실행 루트에 못 들어간다."""
    p = rp.load(memo.DEFAULT_POLICY)
    ok = {"fact-profile.md": f("D1"), "scope.md": f("D1"), "sources/a.txt": f("D0")}
    bad = {
        "자리 밖": {"notes.txt": f("D0")}, "하위 폴더": {"sources/a/b.txt": f("D0")}, "확장자": {"sources/a.md": f("D0")},
        "위로": {"../escape.txt": f("D0")}, "절대": {"/abs.txt": f("D0")},
        "D2를 원문 자리에": {"sources/code.txt": f("D2")},        # 대상 레포 코드를 원문 이름으로 넣어도 등급에서 걸린다
        "D1을 D0 자리에": {"sources/profile.txt": f("D1")},
        "D0을 D1 자리에": {"fact-profile.md": f("D0")},
        "등급 없음": {"sources/b.txt": {"text": "x"}},
        "글만": {"sources/c.txt": "x"},
    }
    for name, extra in bad.items():
        with tempfile.TemporaryDirectory() as d:
            try:
                rp.stage(p, d, {**ok, **extra})
            except rp.PolicyError:
                continue
            raise AssertionError(f"받으면 안 되는데 받았다: {name}")
    with tempfile.TemporaryDirectory() as d:
        man = rp.stage(p, d, ok)
        assert rp.outside(p, d) == [] and [(m["path"], m["grade"]) for m in man] == [
            ("fact-profile.md", "D1"), ("scope.md", "D1"), ("sources/a.txt", "D0")], man
        assert all(len(m["sha256"]) == 64 and m["origin"] == "test" for m in man)
        # 두 번째 층: stage를 거치지 않고 생긴 파일(다른 코드의 실수 등)도 실행 루트 전체 검사가 찾는다
        (Path(d) / "stray.txt").write_text("x", encoding="utf-8")
        (Path(d) / "sources" / "deep").mkdir()
        (Path(d) / "sources" / "deep" / "x.txt").write_text("x", encoding="utf-8")
        assert rp.outside(p, d) == ["sources/deep/x.txt", "stray.txt"], rp.outside(p, d)


def test_command_is_the_boundary():
    p = rp.load(memo.DEFAULT_POLICY)
    cmd = rp.claude_cmd(p, FAKE)
    i = cmd.index("--tools")
    assert cmd[i + 1] == "Read,Grep,Glob" and cmd[cmd.index("--allowedTools") + 1] == "Read,Grep,Glob"
    for flag in ("--restricted", "--strict-mcp-config", "--no-session-persistence", "--json-schema", "--system-prompt"):
        assert flag in cmd, flag
    assert cmd[cmd.index("--setting-sources") + 1] == "" and cmd[cmd.index("--model") + 1] == "claude-sonnet-5-5"
    assert not any(t in " ".join(cmd[i:]) for t in ("Bash", "Write", "Edit", "WebFetch", "--mcp-config", "bypassPermissions"))
    os.environ["ANTHROPIC_API_KEY"] = "sk-test"
    try:
        assert "ANTHROPIC_API_KEY" not in rp.child_env()
    finally:
        os.environ.pop("ANTHROPIC_API_KEY")


# ── 후보 고르기 ─────────────────────────────────────────────────────

def test_candidates_and_listed():
    w = World()
    cands, listed = memo.candidates(w.snaps / "regulation", W51, w.watch)
    kinds = [(c["kind"], c["law"]) for c in cands]
    assert kinds == [("current_changed", "개인정보 보호법"), ("upcoming_due", "디지털의료제품법"),
                     ("upcoming_new", "개인정보 보호법"), ("upcoming_new", "인공지능 발전과 신뢰 기반 조성 등에 관한 기본법")], kinds
    cur = cands[0]
    assert cur["articles"] == ["2", "23"] and cur["effective"] == "20261210"
    assert sorted(cur["sources"]) == ["sources/개인정보보호법-제23조-이전20260911.txt", "sources/개인정보보호법-제23조-현행.txt",
                                      "sources/개인정보보호법-제2조-이전20260911.txt", "sources/개인정보보호법-제2조-현행.txt"], sorted(cur["sources"])
    assert PIPA_2_OLD in cur["sources"]["sources/개인정보보호법-제2조-이전20260911.txt"]
    up = cands[2]
    assert up["articles"] == ["2", "28의12"]
    assert sorted(up["sources"]) == ["sources/개인정보보호법-제28조의12-시행예정20270309.txt", "sources/개인정보보호법-제2조-시행예정20270309.txt",
                                     "sources/개인정보보호법-제2조-현행.txt"], sorted(up["sources"])
    assert up["sources"]["sources/개인정보보호법-제2조-시행예정20270309.txt"].startswith("# 개인정보 보호법 제2조 — 시행 예정 판 · 시행 20270309")
    # 신설 조문은 스크립트가 검토 범위에 적는다 — 모델이 「현행 판이 없어 대조 못 함」이라고 추측하지 않게
    assert up["notes"] == ["제28조의12은(는) 현행 판에 없다 — 시행 예정 판에서 새로 생기는 조문이다(신설)"], up["notes"]
    assert "제28조의12은(는) 현행 판에 없다" in memo.scope_text(up) and "제2조은(는)" not in memo.scope_text(up)
    assert cur["notes"] == [] and "스크립트가 원문 목록으로 확인한 것" not in memo.scope_text(cur)
    reasons = sorted(r["reason"] for r in listed)
    assert reasons == ["baseline", "baseline", "board", "watchlist"], reasons   # 의료기기법 기준선 · 옛 글 기준선 · 새 글 · 의료법 제12조
    cands_b, _ = memo.candidates(w.snaps / "regulation", W51, w.watch, include_baseline=True)
    assert ("upcoming_new", "의료기기법") in [(c["kind"], c["law"]) for c in cands_b]


def test_no_profile_is_listed_not_run():
    w = World()
    (w.watch / "mm" / "fact-profile.md").unlink()
    cands, listed = memo.candidates(w.snaps / "regulation", W51, w.watch)
    assert cands == [] and sum(r["reason"] == "no_profile" for r in listed) == 4, listed


# ── 끝까지 ──────────────────────────────────────────────────────────

def test_end_to_end_cap_linear_and_rerun():
    w = World()
    rc = w.go()
    assert rc == 0
    ix = w.index()
    assert [m["status"] for m in ix["memos"]] == ["passed"] * 3, ix["memos"]
    assert [r["reason"] for r in ix["listed"]].count("cap") == 1   # 후보 4 · 상한 3 → AI 기본법은 목록만
    calls = w.calls()
    assert len(calls) == 3 and not any(c["api_key"] for c in calls)
    for c in calls:   # 실행 루트에는 정책이 받는 파일만
        assert all(f in ("fact-profile.md", "scope.md") or (f.startswith("sources/") and f.endswith(".txt")) for f in c["files"]), c["files"]
        assert "--restricted" in c["argv"] and c["argv"][c["argv"].index("--tools") + 1] == "Read,Grep,Glob"
    titles = [t for t, _ in w.created]
    assert sum(t.startswith("[규제 메모] mm · ") for t in titles) == 3 and titles[-1].startswith(f"[규제 신호] {W51} — 메모 없이 볼 것 3건"), titles
    body = w.created[0][1]
    assert "결론이 아니라 쟁점과 질문이다" in body and "가르는 질문" in body and f"radar-snapshots/legal/{W51}/mm/01-개인정보보호법/" in body
    assert "옛 글" not in w.created[-1][1] and "의료법 제12조" in w.created[-1][1]   # 요약은 기준선을 뺀다
    kept = w.snaps / "legal" / W51 / "mm" / "01-개인정보보호법"
    # 남기는 것은 출력 · 검토 범위 · 입력 목록뿐 — 사실 프로필(D1) · 원문 사본은 남기지 않는다
    assert sorted(x.name for x in kept.iterdir()) == ["inputs.json", "memo.json", "scope.md"], sorted(x.name for x in kept.iterdir())
    man = json.loads((kept / "inputs.json").read_text(encoding="utf-8"))
    rows = {m["path"]: m for m in man["inputs"]}
    assert rows["fact-profile.md"]["grade"] == "D1" and rows["fact-profile.md"]["origin"].endswith("fact-profile.md")
    assert rows["scope.md"]["grade"] == "D1" and man["policy"]["role"] == "legal"
    assert rows["sources/개인정보보호법-제2조-현행.txt"] == {**rows["sources/개인정보보호법-제2조-현행.txt"], "grade": "D0",
                                                       "origin": f"radar-snapshots:regulation/{W51}/mm/laws.json"}
    assert rows["sources/개인정보보호법-제2조-이전20260911.txt"]["origin"] == f"radar-snapshots:regulation/{W50}/mm/laws.json"
    # 원문은 같은 laws.json에서 똑같이 다시 만들어진다 — sha256이 맞는지
    import hashlib
    again = memo.candidates(w.snaps / "regulation", W51, w.watch)[0][0]["sources"]
    assert all(hashlib.sha256(again[r].encode("utf-8")).hexdigest() == m["sha256"] for r, m in rows.items() if r.startswith("sources/"))
    assert ix["memos"][0]["linear"] == "HYO-901" and ix["summary_issue"] == "HYO-904" and ix["policy"]["role"] == "legal"
    # 다시 돌리면 아무것도 다시 하지 않는다
    rc = w.go()
    assert rc == 0 and len(w.calls()) == 3 and len(w.created) == 4, (len(w.calls()), len(w.created))


def test_fabricated_quote_never_reaches_linear():
    """규율 3 — 지어낸 인용 · 결론 어휘가 든 메모는 사람에게 가지 않는다."""
    for mode in ("fabricate", "conclusion"):
        w = World()
        rc = w.go("--max", "1", mode=mode)
        ix = w.index()
        assert rc == 0 and [m["status"] for m in ix["memos"]] == ["check_failed"], (mode, ix["memos"])
        assert not any(t.startswith("[규제 메모]") for t, _ in w.created), (mode, w.created)
        assert any("check_failed" in b for t, b in w.created if t.startswith("[규제 신호]")), mode


def test_run_failures_and_retry():
    for mode in ("turns", "error", "notjson"):
        w = World()
        rc = w.go("--max", "1", mode=mode)
        ix = w.index()
        assert rc == 1 and ix["memos"][0]["status"] == "run_failed", (mode, ix["memos"])
        assert not any(t.startswith("[규제 메모]") for t, _ in w.created)
        rc = w.go("--max", "1")   # 실행 실패만 다시 시도한다
        assert rc == 0 and [m["status"] for m in w.index()["memos"]] == ["passed"], (mode, w.index()["memos"])


def test_due_after_memo_is_listed():
    w = World()
    assert w.go("--max", "1", linear=False) == 0   # W51: 개인정보 보호법 current_changed 메모
    w.put(W52, {"fetched": "x", "errors": [], "laws": laws_w51()["laws"], "signals": [
        {"kind": "upcoming_due", "law": "디지털의료제품법", "effective": "20261220", "articles": ["2"]}]})
    before = memo.done_before(w.snaps / "legal", W52)
    assert list(before.values()) == [W51]
    # 앞선 주에 같은 판을 메모했으면 곧 시행은 목록만 — 여기서는 W51에 디지털의료제품법을 메모하지 않았으니 후보다
    cands, _ = memo.candidates(w.snaps / "regulation", W52, w.watch, before=before)
    assert [c["law"] for c in cands] == ["디지털의료제품법"]
    before["mm|디지털의료제품법|20261220|2"] = W51
    cands, listed = memo.candidates(w.snaps / "regulation", W52, w.watch, before=before)
    assert cands == [] and listed[0]["reason"] == "memo_before", listed


def test_dry_run_and_no_linear():
    w = World()
    assert w.go("--dry-run") == 0 and not (w.snaps / "legal").exists() and w.calls() == []
    assert w.go("--max", "1", linear=False) == 0
    assert w.index()["linear"] == "off" and w.created == []


def main():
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
