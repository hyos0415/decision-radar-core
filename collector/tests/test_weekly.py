"""주간 사슬(collector/weekly.py) · launchd plist(schedule_mac.py) 오프라인 테스트 — 가짜 러너 · 임시 git repo + 로컬 bare 원격만 쓴다.

  python collector/tests/test_weekly.py
"""
import argparse
import contextlib
import io
import json
import os
import plistlib
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from collector import schedule_mac, weekly  # noqa: E402

WEEK = "2026-W44"
os.environ["GIT_CONFIG_GLOBAL"] = os.devnull
os.environ["GIT_CONFIG_NOSYSTEM"] = "1"


def git(cwd, *args):
    p = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, encoding="utf-8")
    assert p.returncode == 0, f"git {args}: {p.stderr}"
    return p.stdout


class World:
    """임시 부모 폴더: radar-snapshots(복제본 + bare 원격) · 레포 자리 · 가짜 러너."""

    def __init__(self, fail=(), feed_json=True, revisit_index=True):
        self.tmp = Path(tempfile.mkdtemp())
        self.remote = self.tmp / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.remote)], check=True)
        seed = self.tmp / "seed"
        subprocess.run(["git", "clone", "-q", str(self.remote), str(seed)], check=True, capture_output=True)
        self._cfg(seed)
        (seed / WEEK).mkdir()
        (seed / WEEK / "manifest.json").write_text("{}", encoding="utf-8")
        (seed / "tiers.json").write_text("{}", encoding="utf-8")
        git(seed, "add", "-A")
        git(seed, "commit", "-q", "-m", "seed")
        git(seed, "push", "-q", "origin", "HEAD:main")
        self.snaps = self.tmp / "radar-snapshots"
        subprocess.run(["git", "clone", "-q", str(self.remote), str(self.snaps)], check=True, capture_output=True)
        self._cfg(self.snaps)
        self.root = self.tmp / "repo"
        self.root.mkdir()
        self.out = self.tmp / "out"
        self.pout = self.tmp / "pout"
        self.fail = set(fail)
        self.feed_json = feed_json
        self.revisit_index = revisit_index
        self.calls = []
        self.env = {"RADAR_SNAPSHOT_REPO": str(self.snaps), "RADAR_PROFILE": str(self.tmp / "p.yaml"), "RADAR_TARGETS": str(self.tmp / "t.json"),
                    "RADAR_ADR_DIR": str(self.tmp / "adr"), "RADAR_TIERS": str(self.snaps / "tiers.json")}

    @staticmethod
    def _cfg(d):
        for k, v in (("user.name", "radar-test"), ("user.email", "radar@example.invalid"), ("commit.gpgsign", "false")):
            git(d, "config", k, v)

    def runner(self, module, args, log):
        self.calls.append((module, list(args)))
        if module in self.fail:
            return 1
        if module == "pipeline.detect_feed" and self.feed_json:
            out = Path(args[args.index("--out") + 1])
            out.mkdir(parents=True, exist_ok=True)
            (out / "feed.json").write_text("[]", encoding="utf-8")
            (out / "index.json").write_text("{}", encoding="utf-8")
        if module == "pipeline.topics":
            out = Path(args[args.index("--out") + 1])
            out.mkdir(parents=True, exist_ok=True)
            (out / f"{args[args.index('--week') + 1]}.json").write_text("{}", encoding="utf-8")
        if module == "pipeline.revisit_feed" and self.revisit_index:
            out = Path(args[args.index("--out") + 1])
            out.mkdir(parents=True, exist_ok=True)
            (out / "index.json").write_text("{}", encoding="utf-8")
        return 0

    def go(self, *argv, runner=None):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            rc = weekly.main(list(argv), runner=runner or self.runner, env=self.env, root=self.root, out_dir=self.out, pipeline_out=self.pout)
        return rc, buf.getvalue()

    def mods(self):
        return [m for m, _ in self.calls]

    def summary(self):
        return json.loads((self.out / "last-weekly.json").read_text(encoding="utf-8"))

    def remote_files(self):
        return [x for x in git(self.remote, "ls-tree", "-r", "--name-only", "-z", "main").split("\0") if x]   # -z: 한글 경로를 감싸지 않게


def arg(call, flag):
    return call[1][call[1].index(flag) + 1]


def test_order_and_args():
    w = World()
    rc, _ = w.go("--no-push")
    assert rc == 0, rc
    assert w.mods() == ["collector.run", "collector.snapshot", "pipeline.importance", "pipeline.profile_filter", "pipeline.detect_feed",
                        "pipeline.topics", "pipeline.revisit_feed"], w.mods()
    gate = w.calls[3]
    assert arg(gate, "--snapshot") == str(w.snaps / WEEK)
    assert arg(gate, "--gate") == "claude-cli/claude-haiku-5-5" and "--real-api" in gate[1]   # W48부터 구독 CLI (HYO-169)
    assert arg(gate, "--tiers") == str(w.snaps / "tiers.json")
    assert arg(gate, "--out") == str(w.pout / WEEK)
    assert arg(gate, "--profile") == w.env["RADAR_PROFILE"] and arg(gate, "--targets") == w.env["RADAR_TARGETS"] and arg(gate, "--adr-dir") == w.env["RADAR_ADR_DIR"]
    feed = w.calls[4]
    assert arg(feed, "--run") == str(w.pout / WEEK) and arg(feed, "--out") == str(w.snaps / "detect" / WEEK)
    assert w.calls[1][1][-2:] == ["freeze", "--push"]
    tp = w.calls[5]       # 화제 (#399) — 얼린 주에서 radar-snapshots/topics/로
    assert arg(tp, "--snapshot") == str(w.snaps / WEEK) and arg(tp, "--week") == WEEK and arg(tp, "--out") == str(w.snaps / "topics")
    rv = w.calls[6]
    assert arg(rv, "--adr-dir") == w.env["RADAR_ADR_DIR"] and arg(rv, "--snapshots") == str(w.snaps) and arg(rv, "--week") == WEEK
    assert arg(rv, "--out") == str(w.snaps / "revisit" / WEEK)


def test_slots_step_runs_when_profile_exists_and_failure_continues():
    """HYO-168 — 자리 프로필(ADR repo radar-slots.yaml)이 있으면 관문 다음에 자리 질의를 같은 run 폴더로 돌린다.
    실패해도(구독 claude -p) detect 입력은 관문 몫으로 게시한다. 프로필이 없으면 건너뛴다 (위 test_order_and_args)."""
    w = World()
    (w.tmp / "adr").mkdir()
    (w.tmp / "adr" / "radar-slots.yaml").write_text("version: 1\nslots: []\n", encoding="utf-8")
    rc, _ = w.go("--no-push")
    assert rc == 0 and w.mods()[3:6] == ["pipeline.profile_filter", "pipeline.slots", "pipeline.detect_feed"], w.mods()
    sl = w.calls[4]
    assert sl[1][0] == "run" and arg(sl, "--snapshot") == str(w.snaps / WEEK) and arg(sl, "--out") == str(w.pout / WEEK)
    assert arg(sl, "--slots") == str(w.tmp / "adr" / "radar-slots.yaml")
    w2 = World(fail={"pipeline.slots"})
    (w2.tmp / "adr").mkdir()
    (w2.tmp / "adr" / "radar-slots.yaml").write_text("version: 1\nslots: []\n", encoding="utf-8")
    rc, _ = w2.go()
    assert rc == 0 and f"detect/{WEEK}/feed.json" in w2.remote_files()
    assert [s["ok"] for s in w2.summary()["steps"] if s["name"] == "slots"] == [False]


STALE_SLOTS = ("version: 2\nslots:\n  - id: gate-classifier\n    current: [OpenAI gpt-6.1-sol]\n    now_via: [OpenAI API 종량제]\n"
               "  - id: agent-engine\n    current: [Anthropic claude-sonnet-5-5]\n    now_via: [Claude 구독 claude -p]\n")


def test_slots_step_checks_slot_data_against_code():
    """HYO-297 — 자리 파일의 「지금 맡은 것 · 방식」이 코드와 어긋나면 slots 단계 줄에 적고(경고) Linear 알림 단계를 부른다 (W50: 관문이
    gpt-6.1-sol로 적혀 관문 후보 초안 4건이 틀린 대상과 비교). 맞으면 알림 단계를 안 부른다. 「이미 만듦」 주에도 본다"""
    w = World()
    (w.tmp / "adr").mkdir()
    (w.tmp / "adr" / "radar-slots.yaml").write_text(STALE_SLOTS, encoding="utf-8")
    rc, _ = w.go("--no-push")
    assert rc == 0 and "pipeline.slots_drift" in w.mods(), w.mods()
    dr = next(c for c in w.calls if c[0] == "pipeline.slots_drift")
    assert arg(dr, "--alert-week") == WEEK and arg(dr, "--slots") == str(w.tmp / "adr" / "radar-slots.yaml")
    st = next(s for s in w.summary()["steps"] if s["name"] == "slots")
    assert "자리 데이터 어긋남 gate-classifier current" in st["detail"] and "gate-classifier now_via" in st["detail"] and "agent-engine" not in st["detail"], st
    assert st.get("warn") is True, st
    fresh = STALE_SLOTS.replace("OpenAI gpt-6.1-sol", "Anthropic claude-haiku-5-5").replace("OpenAI API 종량제", "Claude Pro 구독 claude -p")
    w2 = World()
    (w2.tmp / "adr").mkdir()
    (w2.tmp / "adr" / "radar-slots.yaml").write_text(fresh, encoding="utf-8")
    rc, _ = w2.go("--no-push")
    assert rc == 0 and "pipeline.slots_drift" not in w2.mods() and "어긋남" not in next(s for s in w2.summary()["steps"] if s["name"] == "slots")["detail"]


def test_interest_step_runs_when_profile_exists_and_failure_continues():
    """HYO-187 — 관심사 프로필(radar-profile.yaml)이 있으면 자리 질의 다음 · feed 앞에 관심사 질의를 같은 run 폴더로 돌린다.
    실패해도(구독 claude -p) detect 입력은 게시한다. 프로필이 없으면 건너뛴다 (위 test_order_and_args — World 기본은 프로필 없음)."""
    w = World()
    Path(w.env["RADAR_PROFILE"]).write_text("version: 1\ninterests: []\n", encoding="utf-8")
    rc, _ = w.go("--no-push")
    assert rc == 0 and w.mods()[3:6] == ["pipeline.profile_filter", "pipeline.interest", "pipeline.detect_feed"], w.mods()
    it = w.calls[4]
    assert it[1][0] == "run" and arg(it, "--snapshot") == str(w.snaps / WEEK) and arg(it, "--out") == str(w.pout / WEEK)
    assert arg(it, "--profile") == w.env["RADAR_PROFILE"]
    w2 = World(fail={"pipeline.interest"})
    Path(w2.env["RADAR_PROFILE"]).write_text("version: 1\ninterests: []\n", encoding="utf-8")
    rc, _ = w2.go()
    assert rc == 0 and f"detect/{WEEK}/feed.json" in w2.remote_files()
    assert [s["ok"] for s in w2.summary()["steps"] if s["name"] == "interest"] == [False]


def test_health_step_alerts_after_freeze_and_failure_continues():
    """HYO-172 — 얼릴 때 쓴 <주>/source-health.json이 있으면 얼림 다음에 Linear 알림을 부른다. 실패해도 사슬은 간다.
    파일이 없으면(얼릴 때 검사가 죽었다) 건너뛴다 (위 test_order_and_args)."""
    w = World(fail={"collector.health"})
    (w.snaps / WEEK / "source-health.json").write_text(json.dumps({"line": "출처 고장 1 — google-gemini"}, ensure_ascii=False), encoding="utf-8")
    rc, _ = w.go()
    assert rc == 0 and w.mods()[1:3] == ["collector.snapshot", "collector.health"], w.mods()
    assert w.calls[2][1] == ["--snapshots", str(w.snaps), "alert", "--week", WEEK], w.calls[2]
    st = next(s for s in w.summary()["steps"] if s["name"] == "health")
    assert not st["ok"] and st["detail"].startswith("출처 고장 1 — google-gemini") and f"detect/{WEEK}/feed.json" in w.remote_files(), st
    w2 = World()
    rc, _ = w2.go("--no-push")
    st = next(s for s in w2.summary()["steps"] if s["name"] == "health")
    assert rc == 0 and st["skipped"] and "collector.health" not in w2.mods(), st


def test_skill_step_off_by_default_and_before_gate_when_on():
    """HYO-167 합집합 — 스킬 단계는 기본 꺼짐(구독 세션 0). RADAR_UNION=on이면 관문 앞(D6)에서 같은 run 폴더의 union/으로 돌고,
    실패해도 관문 · detect 입력은 수집 항목만으로 간다. 이미 게시된 주에는 세션을 쓰지 않는다."""
    w = World()
    rc, _ = w.go("--no-push")
    assert rc == 0 and "pipeline.union" not in w.mods()
    assert [s["skipped"] for s in w.summary()["steps"] if s["name"] == "skill"] == [True]
    w = World()
    w.env["RADAR_UNION"] = "on"
    rc, _ = w.go("--no-push")
    assert rc == 0 and w.mods()[3:5] == ["pipeline.union", "pipeline.profile_filter"], w.mods()
    un = w.calls[3]
    assert un[1][0] == "run" and arg(un, "--week") == WEEK and arg(un, "--snapshots") == str(w.snaps)
    assert arg(un, "--out") == str(w.pout / WEEK / "union") and arg(un, "--adr") == str(Path(w.env["RADAR_ADR_DIR"]).parent.parent)  # <ADR repo>/docs/adr → repo
    w2 = World(fail={"pipeline.union"})
    w2.env["RADAR_UNION"] = "on"
    rc, _ = w2.go()
    assert rc == 0 and f"detect/{WEEK}/feed.json" in w2.remote_files()
    assert [s["ok"] for s in w2.summary()["steps"] if s["name"] == "skill"] == [False]
    w3 = World()
    w3.env["RADAR_UNION"] = "on"
    w3.go()                                    # 게시까지
    w3.calls.clear()
    w3.go()
    assert "pipeline.union" not in w3.mods(), w3.mods()


def test_targets_remote_head_and_basis():
    """HYO-162 — 등급·관문은 원격 HEAD 사본을 가리키는 대상 목록을 받고, 관문 뒤 run 폴더에 판정 기준이 남는다."""
    w = World()
    bare, app = w.tmp / "app.git", w.tmp / "app"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
    subprocess.run(["git", "clone", "-q", str(bare), str(app)], check=True, capture_output=True)
    World._cfg(app)
    (app / "package.json").write_text(json.dumps({"dependencies": {"electron": "^45.0.0"}}), encoding="utf-8")
    git(app, "add", "-A")
    git(app, "commit", "-q", "-m", "app")
    git(app, "push", "-q", "origin", "HEAD:main")
    Path(w.env["RADAR_TARGETS"]).write_text(json.dumps([{"repo": "app", "path": "app"}]), encoding="utf-8")
    rc, _ = w.go("--no-push")
    assert rc == 0, rc
    derived = str(w.out / "targets" / "radar-targets.json")
    assert arg(w.calls[2], "--targets") == derived and arg(w.calls[3], "--targets") == derived, w.calls[2:4]
    b = json.loads((w.pout / WEEK / "basis.json").read_text(encoding="utf-8"))
    assert b["repos"][0]["source"] == "remote" and b["repos"][0]["commit"] == git(bare, "rev-parse", "main").strip(), b
    assert b["repos"][0]["versions"] == {"electron": ["45.0.0"]}
    assert w.summary()["targets"].startswith("판정 기준: 원격 HEAD 1개"), w.summary()


def test_targets_unreadable_keeps_original():
    w = World()  # RADAR_TARGETS 파일이 없다 — 예전처럼 원래 경로로 돌고 그렇다고 남긴다
    rc, out = w.go("--no-push")
    assert rc == 0 and arg(w.calls[3], "--targets") == w.env["RADAR_TARGETS"]
    assert "대상 목록을 못 읽었다" in w.summary()["targets"] and "[targets]" in out
    assert not (w.pout / WEEK / "basis.json").exists()


def test_gate_override():
    w = World()
    w.go("--no-push", "--gate", "stub")
    assert arg(w.calls[3], "--gate") == "stub"
    w2 = World()
    w2.env["RADAR_GATE"] = "gpt-6-luna"
    w2.go("--no-push")
    assert arg(w2.calls[3], "--gate") == "gpt-6-luna"


def test_collect_fail_still_freezes():
    w = World(fail={"collector.run"})
    rc, _ = w.go("--no-push")
    assert rc == 0 and "collector.snapshot" in w.mods()
    assert w.summary()["steps"][0]["ok"] is False


def test_freeze_fail_stops():
    w = World(fail={"collector.snapshot"})
    rc, _ = w.go()
    assert rc == 1 and w.mods() == ["collector.run", "collector.snapshot"], w.mods()


def test_tiers_fail_continues():
    w = World(fail={"pipeline.importance"})
    rc, _ = w.go("--no-push")
    assert rc == 0 and "pipeline.detect_feed" in w.mods()
    assert [s["ok"] for s in w.summary()["steps"] if s["name"] == "tiers"] == [False]


def test_gate_fail_stops():
    w = World(fail={"pipeline.profile_filter"})
    rc, out = w.go()
    assert rc == 1 and "pipeline.detect_feed" not in w.mods(), w.mods()
    names = [s["name"] for s in w.summary()["steps"]]
    assert "feed" not in names and "publish" not in names, names
    assert "관문" in out
    assert not (w.snaps / "detect").exists() and w.remote_files() == [f"{WEEK}/manifest.json", "tiers.json"]
    gate = next(s for s in w.summary()["steps"] if s["name"] == "gate")
    assert "claude 로그인" in gate["detail"] and "OPENAI_API_KEY" not in gate["detail"], gate["detail"]   # 기본 관문은 구독 CLI (HYO-169)
    assert "전부 오류" not in gate["detail"]


def test_gate_judged_nothing_stops_with_hint():
    """관문이 모델에 물은 소식 전부 오류(종료 코드 3 — profile_filter.judged_nothing) → 멈추고 그 사실과 엔진별 볼 곳을 남긴다 (HYO-169)."""
    w = World()
    rc, _ = w.go("--no-push", runner=lambda m, a, log: (w.calls.append((m, list(a))) or 3) if m == "pipeline.profile_filter" else w.runner(m, a, log))
    gate = next(s for s in w.summary()["steps"] if s["name"] == "gate")
    assert rc == 1 and not gate["ok"] and "전부 오류" in gate["detail"] and "RADAR_CLAUDE_BIN" in gate["detail"], gate["detail"]
    w2 = World(fail={"pipeline.profile_filter"})
    w2.env["RADAR_GATE"] = "gpt-6.1-sol"
    w2.go("--no-push")
    g2 = next(s for s in w2.summary()["steps"] if s["name"] == "gate")
    assert "OPENAI_API_KEY" in g2["detail"] and "claude" not in g2["detail"], g2["detail"]


def _gate_with_lane_a(w, statuses, rc=0):
    """가짜 관문: --out 에 lane_a.json 을 쓰고 종료 코드 rc 를 낸다 (statuses 의 None 은 관문 안 거친 항목)."""
    def runner(m, a, log):
        if m == "pipeline.profile_filter":
            w.calls.append((m, list(a)))
            out = Path(a[a.index("--out") + 1])
            out.mkdir(parents=True, exist_ok=True)
            lane_a = [{"id": i, "gate": ({"status": s} if s else None)} for i, s in enumerate(statuses)]
            (out / "lane_a.json").write_text(json.dumps(lane_a), encoding="utf-8")
            return rc
        return w.runner(m, a, log)
    return runner


def test_gate_partial_errors_warn_and_continue():
    """일부 소식만 오류로 버려지면(종료 코드 0) 오류 수를 단계 detail · warn · 콘솔 끝줄에 남기고 사슬은 계속 간다 (HYO-243)."""
    w = World()
    rc, out = w.go("--no-push", runner=_gate_with_lane_a(w, ["ok", "error", "unclassified", "error", None]))
    gate = next(s for s in w.summary()["steps"] if s["name"] == "gate")
    assert rc == 0 and gate["ok"] and gate["warn"] is True, gate
    assert "관문 오류 2건 버림" in gate["detail"] and "구독 한도" in gate["detail"] and "gate-calls.jsonl" in gate["detail"], gate["detail"]
    assert "pipeline.detect_feed" in w.mods()
    assert out.rstrip().splitlines()[-1].startswith("주의 [gate]") and "2건" in out.rstrip().splitlines()[-1], out


def test_gate_no_errors_no_warn():
    w = World()
    rc, out = w.go("--no-push", runner=_gate_with_lane_a(w, ["ok", "unclassified", None]))
    gate = next(s for s in w.summary()["steps"] if s["name"] == "gate")
    assert rc == 0 and "warn" not in gate and gate["detail"] == f"백엔드 {weekly.DEFAULT_GATE}", gate
    assert "주의" not in out and not any("warn" in s for s in w.summary()["steps"])
    w2 = World()                                    # lane_a.json 자체가 없어도 0건으로 본다
    w2.go("--no-push")
    assert "warn" not in next(s for s in w2.summary()["steps"] if s["name"] == "gate")


def test_gate_all_error_rc3_unchanged():
    w = World()
    rc, out = w.go("--no-push", runner=_gate_with_lane_a(w, ["error", "error"], rc=3))
    gate = next(s for s in w.summary()["steps"] if s["name"] == "gate")
    assert rc == 1 and not gate["ok"] and "warn" not in gate and "전부 오류" in gate["detail"] and "버림" not in gate["detail"], gate
    assert "pipeline.detect_feed" not in w.mods() and "주의" not in out


def test_feed_fail_stops():
    w = World(fail={"pipeline.detect_feed"})
    rc, _ = w.go()
    assert rc == 1 and "publish" not in [s["name"] for s in w.summary()["steps"]]
    w2 = World(feed_json=False)                     # 종료 코드는 0이어도 feed.json이 없으면 실패
    rc, _ = w2.go()
    assert rc == 1 and "publish" not in [s["name"] for s in w2.summary()["steps"]]


def test_publish_pushes_only_detect():
    w = World()
    (w.snaps / "stray.txt").write_text("x", encoding="utf-8")        # 추적 안 되는 다른 파일 — 올라가면 안 된다
    rc, _ = w.go()
    assert rc == 0
    files = w.remote_files()
    assert f"detect/{WEEK}/feed.json" in files and f"revisit/{WEEK}/index.json" in files and "stray.txt" not in files, files
    assert f"topics/{WEEK}.json" in files, files                          # 화제도 같은 커밋으로 (#399)
    assert git(w.remote, "log", "-1", "--format=%s", "main").strip() == f"detect 입력 {WEEK} (corpus@{WEEK} → 관문 → detect_feed)"


def test_publish_refuses_stray_staged():
    w = World()
    (w.snaps / "other.txt").write_text("x", encoding="utf-8")
    git(w.snaps, "add", "other.txt")
    rc, out = w.go()
    assert rc == 1, out
    assert w.remote_files() == [f"{WEEK}/manifest.json", "tiers.json"]
    assert git(w.snaps, "diff", "--cached", "--name-only").strip() == ""      # 스테이징을 풀었다
    assert w.summary()["steps"][-1]["name"] == "publish" and w.summary()["steps"][-1]["ok"] is False


def test_second_run_skips():
    w = World()
    assert w.go()[0] == 0
    before = git(w.remote, "rev-parse", "main")
    w.calls.clear()
    rc, out = w.go("--from", "gate", "--week", WEEK)
    assert rc == 0 and w.mods() == [], w.mods()                       # 유료 관문도 안 돈다
    assert "이미 만듦" in out
    assert git(w.remote, "rev-parse", "main") == before
    assert all(s["skipped"] for s in w.summary()["steps"])


def test_other_machine_published():
    """다른 기기가 같은 주를 이미 게시했다 — 받아 보고 건너뛴다 (유료 관문 0, 게시 충돌 없음)."""
    w = World()
    other = w.tmp / "other"
    subprocess.run(["git", "clone", "-q", str(w.remote), str(other)], check=True, capture_output=True)
    w._cfg(other)
    (other / "detect" / WEEK).mkdir(parents=True)
    (other / "detect" / WEEK / "feed.json").write_text("[]", encoding="utf-8")
    (other / "revisit" / WEEK).mkdir(parents=True)
    (other / "revisit" / WEEK / "index.json").write_text("{}", encoding="utf-8")
    (other / "topics").mkdir()
    (other / "topics" / f"{WEEK}.json").write_text("{}", encoding="utf-8")
    git(other, "add", "-A")
    git(other, "commit", "-q", "-m", "other machine")
    git(other, "push", "-q", "origin", "HEAD:main")
    before = git(w.remote, "rev-parse", "main")
    rc, out = w.go("--from", "gate", "--week", WEEK)
    assert rc == 0 and w.mods() == [], (w.mods(), out)
    assert "이미 만듦" in out and git(w.remote, "rev-parse", "main") == before


def test_topics_added_to_published_week():
    """화제 단계 전에 게시한 주(W41~W48) — 다시 돌리면 모델 없이 화제만 만들어 따로 커밋한다 (#399)."""
    w = World()
    assert w.go()[0] == 0
    git(w.snaps, "rm", "-q", f"topics/{WEEK}.json")
    git(w.snaps, "commit", "-q", "-m", "화제 없던 때")
    git(w.snaps, "push", "-q", "origin", "HEAD:main")
    w.calls.clear()
    rc, out = w.go("--from", "gate", "--week", WEEK)
    assert rc == 0 and w.mods() == ["pipeline.topics"], (w.mods(), out)
    assert git(w.remote, "log", "-1", "--format=%s", "main").strip() == f"화제 {WEEK} (레인 C, pipeline.topics)"
    assert git(w.remote, "diff-tree", "--no-commit-id", "--name-only", "-r", "main").split() == [f"topics/{WEEK}.json"]


def test_topics_fail_still_publishes_detect():
    w = World(fail={"pipeline.topics"})
    rc, _ = w.go()
    assert rc == 0, rc
    files = w.remote_files()
    assert f"detect/{WEEK}/feed.json" in files and not any(f.startswith("topics/") for f in files), files
    assert [s["ok"] for s in w.summary()["steps"] if s["name"] == "topics"] == [False]


def test_revisit_fail_still_publishes_detect():
    """revisit 출처(네트워크)가 실패해도 detect 입력은 게시한다 — 종료 코드 0, revisit 단계만 실패로 남는다 (HYO-159)."""
    for w in (World(fail={"pipeline.revisit_feed"}), World(revisit_index=False)):
        rc, _ = w.go()
        assert rc == 0, rc
        files = w.remote_files()
        assert f"detect/{WEEK}/feed.json" in files and not any(f.startswith("revisit/") for f in files), files
        assert [s["ok"] for s in w.summary()["steps"] if s["name"] == "revisit"] == [False]


def _with_watch(w, reg_rc=0, make_index=True, legal_rc=0, make_legal=False):
    """ADR repo 자리에 감시 목록 하나 · 가짜 규제 러너 (HYO-294) · 가짜 법무 메모 러너 (HYO-305)."""
    d = w.tmp / "adr" / "regulation" / "medical-mate-ai"
    d.mkdir(parents=True, exist_ok=True)
    (d / "watch.yaml").write_text("target: medical-mate-ai\n", encoding="utf-8")
    base = w.runner

    def runner(module, args, log):
        rc = base(module, args, log)
        if module == "collector.regulation.run":
            if make_index:
                out = Path(args[args.index("--snapshots") + 1]) / "regulation" / args[args.index("--week") + 1]
                (out / "medical-mate-ai").mkdir(parents=True, exist_ok=True)
                (out / "medical-mate-ai" / "laws.json").write_text("{}", encoding="utf-8")
                (out / "index.json").write_text("{}", encoding="utf-8")
            return reg_rc
        if module == "collector.regulation.memo":
            if make_legal:
                out = Path(args[args.index("--snapshots") + 1]) / "legal" / args[args.index("--week") + 1]
                (out / "medical-mate-ai" / "01-개인정보보호법").mkdir(parents=True, exist_ok=True)
                (out / "medical-mate-ai" / "01-개인정보보호법" / "memo.json").write_text("{}", encoding="utf-8")
                (out / "index.json").write_text("{}", encoding="utf-8")
            return legal_rc
        return rc
    return runner


def test_regulation_step_runs_after_revisit_and_publishes():
    """HYO-294 — 감시 목록이 있으면 revisit 다음에 규제 감지를 돌리고 detect와 한 커밋으로 게시한다. 그 뒤 법무 메모(HYO-305)."""
    w = World()
    rc, out = w.go(runner=_with_watch(w))
    assert rc == 0, out
    assert w.mods()[-3:] == ["pipeline.revisit_feed", "collector.regulation.run", "collector.regulation.memo"], w.mods()
    reg = w.calls[-2]
    assert arg(reg, "--watch-root") == str(w.tmp / "adr" / "regulation") and arg(reg, "--snapshots") == str(w.snaps) and arg(reg, "--week") == WEEK
    files = w.remote_files()
    assert f"regulation/{WEEK}/index.json" in files and f"detect/{WEEK}/feed.json" in files, files
    assert f"regulation/{WEEK}/ — 규제 감지 (HYO-294)" in git(w.remote, "log", "-1", "--format=%b", "main")
    # 다시 돌리면 이미 만듦
    w.calls.clear()
    rc, _ = w.go("--from", "gate", "--week", WEEK)
    assert rc == 0 and "collector.regulation.run" not in w.mods(), w.mods()


def test_regulation_fail_continues_and_publishes_what_it_made():
    """받기 실패(종료 코드 1)여도 사슬은 계속 · 만든 index.json은 게시한다. index도 없으면 detect만."""
    w = World()
    rc, _ = w.go(runner=_with_watch(w, reg_rc=1))
    assert rc == 0 and f"regulation/{WEEK}/index.json" in w.remote_files()
    assert [s["ok"] for s in w.summary()["steps"] if s["name"] == "regulation"] == [False]
    w2 = World()
    rc, _ = w2.go(runner=_with_watch(w2, reg_rc=1, make_index=False))
    files = w2.remote_files()
    assert rc == 0 and f"detect/{WEEK}/feed.json" in files and not any(f.startswith("regulation/") for f in files), files


def test_regulation_only_week_commit_message():
    """detect가 이미 게시된 주에 규제만 더하면 커밋 제목이 규제 감지다."""
    w = World()
    assert w.go()[0] == 0
    w.calls.clear()
    rc, out = w.go("--from", "regulation", "--week", WEEK, runner=_with_watch(w))
    assert rc == 0 and w.mods() == ["collector.regulation.run", "collector.regulation.memo"], (w.mods(), out)
    assert git(w.remote, "log", "-1", "--format=%s", "main").strip() == f"규제 감지 {WEEK} (감시 목록 → 법령 · 게시판)"


def test_legal_step_publishes_memos_with_regulation():
    """HYO-305 — 규제 다음에 법무 메모를 돌리고 legal/<주>/를 같은 커밋에 게시한다. 다시 돌리면 이미 만듦."""
    w = World()
    rc, out = w.go(runner=_with_watch(w, make_legal=True))
    assert rc == 0, out
    memo = w.calls[-1]
    assert memo[0] == "collector.regulation.memo" and arg(memo, "--watch-root") == str(w.tmp / "adr" / "regulation")
    assert arg(memo, "--snapshots") == str(w.snaps) and arg(memo, "--week") == WEEK
    files = w.remote_files()
    assert f"legal/{WEEK}/index.json" in files and f"legal/{WEEK}/medical-mate-ai/01-개인정보보호법/memo.json" in files, files
    assert f"legal/{WEEK}/ — 법무 메모 (HYO-305)" in git(w.remote, "log", "-1", "--format=%b", "main")
    w.calls.clear()
    rc, _ = w.go("--from", "legal", "--week", WEEK, runner=_with_watch(w, make_legal=True))
    assert rc == 0 and "collector.regulation.memo" not in w.mods(), w.mods()
    assert [s["detail"] for s in w.summary()["steps"] if s["name"] == "legal"] == [f"이미 만듦: legal/{WEEK}/"]


def test_legal_step_skips_without_regulation_and_failure_continues():
    """규제 결과가 없으면 법무 메모는 건너뜀 · 메모 실패(종료 코드 1)여도 사슬은 계속하고 만든 것은 게시한다."""
    w = World()
    rc, _ = w.go(runner=_with_watch(w, make_index=False))
    assert rc == 0 and "collector.regulation.memo" not in w.mods(), w.mods()
    assert [s["skipped"] for s in w.summary()["steps"] if s["name"] == "legal"] == [True]
    w2 = World()
    rc, _ = w2.go(runner=_with_watch(w2, legal_rc=1, make_legal=True))
    assert rc == 0 and f"legal/{WEEK}/index.json" in w2.remote_files()
    assert [s["ok"] for s in w2.summary()["steps"] if s["name"] == "legal"] == [False]


def test_legal_only_week_commit_message():
    """규제까지 게시된 주에 법무 메모만 더하면 커밋 제목이 법무 메모다 (사슬 뒤 손으로 다시 돌린 경우)."""
    w = World()
    assert w.go(runner=_with_watch(w))[0] == 0
    w.calls.clear()
    rc, out = w.go("--from", "legal", "--week", WEEK, runner=_with_watch(w, make_legal=True))
    assert rc == 0 and w.mods() == ["collector.regulation.memo"], (w.mods(), out)
    assert git(w.remote, "log", "-1", "--format=%s", "main").strip() == f"법무 메모 {WEEK} (규제 신호 → 법무 역할 → check_memo)"


def test_revisit_added_to_published_week():
    """detect만 게시된 주 — 다시 돌리면 유료 관문 없이 revisit 출처만 받아 따로 커밋한다 (HYO-159 도입 주, 또는 지난번 revisit 실패)."""
    w = World(revisit_index=False)
    assert w.go()[0] == 0
    w.revisit_index = True
    w.calls.clear()
    rc, out = w.go("--from", "gate", "--week", WEEK)
    assert rc == 0 and w.mods() == ["pipeline.revisit_feed"], (w.mods(), out)
    assert f"revisit/{WEEK}/index.json" in w.remote_files()
    assert git(w.remote, "log", "-1", "--format=%s", "main").strip() == f"revisit 출처 {WEEK} (ADR source_hint → revisit_feed)"
    assert git(w.remote, "diff-tree", "--no-commit-id", "--name-only", "-r", "main").split() == [f"revisit/{WEEK}/index.json"]


def test_step_log_not_scheduler_log():
    """단계 로그는 예약 작업 콘솔 로그와 다른 파일이어야 한다 — 예약이 잡은 콘솔 파일에 단계 로그까지 쓰면 엉킨다
    (처음 발견은 10/26 Windows 작업 스케줄러: PowerShell `*>`가 잡은 파일에 쓰자 PermissionError. Windows 예약은 12/08에 뺐다, HYO-300)."""
    pl = schedule_mac.build(Path("/r"), "weekly", "Tuesday", "16:00")
    console = {Path(pl["StandardOutPath"]).name}
    assert console == {"last-weekly.log"}, console
    assert weekly.STEP_LOG not in console, weekly.STEP_LOG


def test_from_gate_week():
    w = World()
    rc, _ = w.go("--from", "gate", "--week", WEEK, "--no-push")
    assert rc == 0 and w.mods() == ["pipeline.profile_filter", "pipeline.detect_feed", "pipeline.topics", "pipeline.revisit_feed"], w.mods()
    s = w.summary()
    assert s["week"] == WEEK and [x["skipped"] for x in s["steps"][:3]] == [True, True, True]


def test_no_push_leaves_remote():
    w = World()
    before = git(w.remote, "rev-parse", "main")
    rc, _ = w.go("--no-push")
    assert rc == 0 and git(w.remote, "rev-parse", "main") == before
    assert git(w.snaps, "log", "-1", "--format=%s").startswith("detect 입력")      # 로컬 커밋은 있다


def test_summary_shape():
    w = World()
    w.go("--no-push")
    s = w.summary()
    assert set(s) == {"week", "started", "finished", "steps", "targets"} and s["week"] == WEEK
    assert [x["name"] for x in s["steps"]] == weekly.STEPS
    assert all(set(x) == {"name", "ok", "skipped", "seconds", "detail"} for x in s["steps"])


def test_dry_run():
    w = World()
    rc, out = w.go("--dry-run")
    assert rc == 0 and w.calls == [] and not (w.out / "last-weekly.json").exists()
    assert "collector.weekly" not in out and "profile_filter" in out and "detect_feed" in out and "--real-api" in out and "revisit_feed" in out


def test_real_runner_subprocess():
    """실제 run_step이 모듈을 -m으로 돌리고 로그에 이어 쓴다 (가짜 모듈 — 네트워크 없음)."""
    d = Path(tempfile.mkdtemp())
    (d / "fakemod.py").write_text("import sys; print('hi', sys.argv[1:]); sys.exit(3)", encoding="utf-8")
    log = d / "l.log"
    rc = weekly.run_step("fakemod", ["a"], log, cwd=d)
    assert rc == 3 and "hi ['a']" in log.read_text(encoding="utf-8")
    weekly.run_step("fakemod", ["b"], log, cwd=d)
    assert log.read_text(encoding="utf-8").count("hi") == 2


def _ns(**kw):
    d = dict(weekly_day="Tuesday", weekly_time="16:00", aws_day="Thursday", aws_time="16:00")
    d.update(kw)
    return argparse.Namespace(**d)


def test_plists():
    repo = Path("/r/jhs-decisions")
    pl = schedule_mac.plists(_ns(), repo)
    w, a = pl["weekly"], pl["aws"]
    assert set(pl) == {"weekly", "aws", "ops"}
    o = pl["ops"]
    assert o["Label"] == "com.decision-radar.ops-weekly"
    assert o["ProgramArguments"] == [str(repo / ".venv/bin/python"), "-m", "roles.ops.weekly"]
    assert o["StartCalendarInterval"] == {"Weekday": 2, "Hour": 19, "Minute": 30}
    assert o["EnvironmentVariables"] == w["EnvironmentVariables"]
    assert o["WorkingDirectory"] == str(repo)
    assert o["StandardOutPath"] == o["StandardErrorPath"] == str(repo / "collector/out/last-ops.log")
    assert schedule_mac.plists(_ns(ops_day="Monday", ops_time="20:05"), repo)["ops"]["StartCalendarInterval"] == {"Weekday": 1, "Hour": 20, "Minute": 5}
    # 기존 두 plist의 전체 직렬화가 그대로인지 확인한다(필드 추가도 검출).
    for kind, day, module_args in (("weekly", 2, ["collector.weekly"]), ("aws", 4, ["collector.run", "--label", "aws", "--sources", "vendor", "--only", "aws-bedrock"])):
        expected = {"Label": f"com.decision-radar.collector-{kind}",
                    "ProgramArguments": [str(repo / ".venv/bin/python"), "-m"] + module_args,
                    "WorkingDirectory": str(repo),
                    "EnvironmentVariables": {"PYTHONIOENCODING": "utf-8", "PATH": ":".join(schedule_mac.BASE_PATH)},
                    "StartCalendarInterval": {"Weekday": day, "Hour": 16, "Minute": 0},
                    "StandardOutPath": str(repo / f"collector/out/last-{kind}.log"),
                    "StandardErrorPath": str(repo / f"collector/out/last-{kind}.log")}
        assert plistlib.dumps(pl[kind]) == plistlib.dumps(expected)
    assert w["StartCalendarInterval"] == {"Weekday": 2, "Hour": 16, "Minute": 0}, w["StartCalendarInterval"]
    assert a["StartCalendarInterval"] == {"Weekday": 4, "Hour": 16, "Minute": 0}
    assert w["ProgramArguments"] == [str(repo / ".venv" / "bin" / "python"), "-m", "collector.weekly"]
    assert a["ProgramArguments"][1:] == ["-m", "collector.run", "--label", "aws", "--sources", "vendor", "--only", "aws-bedrock"]
    assert w["Label"] == "com.decision-radar.collector-weekly" and a["Label"] == "com.decision-radar.collector-aws"
    assert w["WorkingDirectory"] == str(repo)
    assert w["StandardOutPath"] == str(repo / "collector" / "out" / "last-weekly.log") == w["StandardErrorPath"]
    assert a["StandardOutPath"].endswith("last-aws.log")
    assert plistlib.loads(plistlib.dumps(w)) == w
    m = schedule_mac.plists(_ns(weekly_day="sunday", weekly_time="07:05"), repo)["weekly"]["StartCalendarInterval"]
    assert m == {"Weekday": 0, "Hour": 7, "Minute": 5}
    assert w["EnvironmentVariables"] == {"PYTHONIOENCODING": "utf-8", "PATH": ":".join(schedule_mac.BASE_PATH)}, w["EnvironmentVariables"]


def test_plist_claude_path():
    """launchd는 셸 PATH를 안 읽는다 — 설치 때 찾은 claude를 RADAR_CLAUDE_BIN과 PATH 맨 앞에 넣는다 (HYO-182)."""
    repo = Path("/r/jhs-decisions")
    pl = schedule_mac.plists(_ns(), repo, "/Users/u/.local/bin/claude")
    for kind in ("weekly", "aws", "ops"):
        env = pl[kind]["EnvironmentVariables"]
        assert env["RADAR_CLAUDE_BIN"] == "/Users/u/.local/bin/claude", env
        dirs = env["PATH"].split(":")
        assert dirs[0] == "/Users/u/.local/bin" and "/opt/homebrew/bin" in dirs and "/usr/bin" in dirs, dirs
        assert plistlib.loads(plistlib.dumps(pl[kind])) == pl[kind]
    same = schedule_mac.launch_env("/opt/homebrew/bin/claude")["PATH"]
    assert same == ":".join(schedule_mac.BASE_PATH), same          # 겹치는 폴더는 한 번만


def test_ops_claude_with_codex_leaves_existing_plists_unchanged():
    repo = Path("/r")
    before = schedule_mac.plists(_ns(), repo, codex="/x/codex", codex_model="test-model")
    after = schedule_mac.plists(_ns(), repo, codex="/x/codex", codex_model="test-model", ops_claude="/c/claude")
    for kind in ("weekly", "aws"):
        assert plistlib.dumps(before[kind]) == plistlib.dumps(after[kind])
    env = after["ops"]["EnvironmentVariables"]
    assert env["RADAR_CLAUDE_BIN"] == "/c/claude" and env["RADAR_AGENT"] == "codex"
    assert "/c" in env["PATH"].split(":")


def test_require_claude():
    empty = tempfile.mkdtemp()
    try:
        schedule_mac.require_claude({"PATH": empty})
    except SystemExit as e:
        assert "RADAR_CLAUDE_BIN" in str(e), e
    else:
        raise AssertionError("claude가 없는데 통과했다")
    assert schedule_mac.require_claude({"PATH": empty, "RADAR_CLAUDE_BIN": "/x/claude"}) == "/x/claude"


def test_check_env_is_minimal():
    """미리 확인은 예약 실행과 같은 환경으로 — 셸의 API 키 · RADAR_* 가 남으면 터미널에선 되고 예약에선 안 되는 것을 못 잡는다."""
    base = {"HOME": "/Users/u", "USER": "u", "PATH": "/somewhere", "ANTHROPIC_API_KEY": "k", "RADAR_GATE": "g"}
    env = schedule_mac.check_env("/x/bin/claude", base)
    assert env["HOME"] == "/Users/u" and env["USER"] == "u", env
    assert "ANTHROPIC_API_KEY" not in env and "RADAR_GATE" not in env, env
    assert env["PATH"].split(":")[0] == "/x/bin" and "/somewhere" not in env["PATH"], env


class _Done:
    def __init__(self, rc, out):
        self.returncode, self.stdout, self.stderr = rc, out, ""


def _fake_runner(auth_method, calls):
    def run(argv, env=None, **kw):
        calls.append((list(argv), dict(env or {})))
        if argv[0] == "git":
            return _Done(0, "")
        if argv[1:] == ["--version"]:
            return _Done(0, "9.9.9 (Claude Code)")
        if argv[1:3] == ["auth", "status"]:
            return _Done(0, json.dumps({"authMethod": auth_method}))
        if argv[1] == "-p":
            return _Done(0, "ok")
        return _Done(1, "")
    return run


def test_check_rows():
    base = {"HOME": "/Users/u", "PATH": tempfile.mkdtemp(), "RADAR_CLAUDE_BIN": "/x/bin/claude", "ANTHROPIC_API_KEY": "k"}
    repo = Path(tempfile.mkdtemp()) / "jhs-decisions"
    calls = []
    rows = {n: (ok, d) for n, ok, d in schedule_mac.check(repo, call=True, runner=_fake_runner("claude.ai", calls), base=base)}
    for name in ("claude 경로", "claude --version", "구독 로그인", f"{schedule_mac.CHECK_MODEL} 호출 (구독 세션 1)"):
        assert rows[name][0], (name, rows[name])
    assert rows["git 원격: radar-snapshots"] == (False, f"폴더 없음 {repo.parent / 'radar-snapshots'}"), rows
    claude_calls = [env for argv, env in calls if argv[0] == "/x/bin/claude"]
    assert len(claude_calls) == 3 and all("ANTHROPIC_API_KEY" not in e and e["RADAR_CLAUDE_BIN"] == "/x/bin/claude" for e in claude_calls)
    rows = {n: ok for n, ok, _ in schedule_mac.check(repo, runner=_fake_runner("console", []), base=base)}
    assert rows["구독 로그인"] is False, rows                     # API 로그인이면 구독이 아니다 — 그대로 돌리면 과금
    assert not any("호출" in n for n in rows), rows               # --call 없이는 claude -p를 부르지 않는다
    rows = schedule_mac.check(repo, runner=_fake_runner("claude.ai", []), base={"PATH": tempfile.mkdtemp()})
    assert rows[0][:2] == ("claude 경로", False) and not any(n.startswith("claude --") for n, _, _ in rows), rows


def test_install_refused_off_darwin():
    if sys.platform == "darwin":
        return
    try:
        schedule_mac.main(["--install"])
    except SystemExit as e:
        assert "macOS" in str(e)
    else:
        raise AssertionError("darwin이 아닌데 설치가 진행됐다")


def main():
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    bad = 0
    for n, f in tests:
        try:
            f()
            print(f"PASS {n}")
        except Exception:
            bad += 1
            print(f"FAIL {n}\n{traceback.format_exc()}")
    print(f"{len(tests) - bad}/{len(tests)}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
