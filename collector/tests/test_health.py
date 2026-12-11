"""출처 건강 검사(collector/health.py, HYO-172) 오프라인 테스트 — 규칙마다 · N주째 · 알려진 예외 · Linear 알림(가짜) · 실제 W45 재검사.

  python collector/tests/test_health.py

규율 3: 2026-W45 Gemini changelog(본문 45자, run.json failed 한 줄)는 잡혀야 하고, 매주 오는 `pypi python` 404는 예외로 빠져야 한다.
실제 radar-snapshots가 옆에 있으면 W42~W45를 다시 검사해 같은 결과인지 본다 (CI에는 없어서 건너뛴다).
"""
import json
import os
import sys
import tempfile
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from collector import health  # noqa: E402

GEM = "https://ai.google.dev/gemini-api/docs/changelog"
AWS = "https://aws.amazon.com/about-aws/whats-new/recent/feed/"
PYPI = "https://pypi.org/pypi/python/json"


def prow(url, chars, status="changed", vendor="google-gemini"):
    return {"id": f"vendor-page:{vendor}:{url}", "vendor": vendor, "url": url, "file": "x.txt", "text_chars": chars, "status": status}


def wk(week, pages=(), by_source=None, failed=(), non_200=(), redirects=(), feeds=None, picked=("google-gemini",), crash=None):
    sources = {"hn": {"failed": []}, "vendor": {"failed": list(failed), "picked": {p: [] for p in picked}}}
    if crash:
        sources["hn"] = {"crash": crash}
    manifest = {"week": week, "pages": list(pages), "counts": {"by_source": by_source or {"hn": {"items": 600}, "vendor": {"items": 40}}},
                "runs": [{"crashed": ["hn"] if crash else []}]}
    return {"week": week, "manifest": manifest, "runs": [{"sources": sources, "http": {"non_200": list(non_200), "redirects": list(redirects)}}],
            "feeds": feeds or {}, "texts": {}}


def healthy(n=4, start=42):
    return [wk(f"2026-W{start + i}", [prow(GEM, 47000 + i * 100)], non_200=[{"url": PYPI, "status": 404}]) for i in range(n)]


KNOWN = {f"url:{PYPI}": "python은 PyPI 패키지가 아니다"}


def test_w45_gemini_shape_caught_and_pypi_known():
    hist = healthy(3, 42)
    cur = wk("2026-W45", [prow(GEM, 45)], failed=[{"vendor": "google-gemini", "url": GEM, "status": "page text too short"}],
             non_200=[{"url": PYPI, "status": 404}])
    doc = health.check(hist, cur, {}, KNOWN)
    assert [p["key"] for p in doc["problems"]] == [f"page:{GEM}"], doc
    p = doc["problems"][0]
    assert {r["rule"] for r in p["reasons"]} == {"half", "failed"} and p["name"] == "google-gemini" and p["streak"] == 1, p
    assert p["evidence"]["chars"] == 45 and p["evidence"]["baseline_chars"] > 40000
    assert doc["line"] == "출처 고장 1 — google-gemini" and doc["known"] == [{"key": f"url:{PYPI}", "why": KNOWN[f"url:{PYPI}"]}], doc
    # 예외를 안 주면 pypi 404도 문제다 — 예외 목록이 실제로 빼고 있다는 확인
    assert f"url:{PYPI}" in {p["key"] for p in health.check(hist, cur, {}, {})["problems"]}


def test_streak_counts_consecutive_broken_weeks():
    hist = healthy(3, 41) + [wk("2026-W44", [prow(GEM, 45)])]
    doc = health.check(hist, wk("2026-W45", [prow(GEM, 45)]), {}, KNOWN)
    p = doc["problems"][0]
    assert p["streak"] == 2 and p["since"] == "2026-W44" and doc["line"] == "출처 고장 1 — google-gemini (2주째)", doc


def test_healthy_weeks_are_quiet():
    hist = healthy(4, 41)
    doc = health.check(hist, wk("2026-W45", [prow(GEM, 48000)], non_200=[{"url": PYPI, "status": 404}]), {}, KNOWN)
    assert doc["problems"] == [] and doc["line"].startswith("출처 이상 없음"), doc


def test_moved_only_across_hosts():
    cur = wk("2026-W46", [prow(GEM, 47000)], redirects=[{"url": GEM, "final": "https://aistudio.google.com/docs/changelog"},
                                                        {"url": "https://langfuse.com/changelog", "final": "https://langfuse.com/changelog/"}])
    ps = health.evaluate(healthy(), cur, {})
    assert list(ps) == [f"page:{GEM}"] and ps[f"page:{GEM}"]["reasons"][0]["rule"] == "moved", ps
    assert ps[f"page:{GEM}"]["evidence"]["final_url"] == "https://aistudio.google.com/docs/changelog"


def test_stale_page_after_three_unchanged_weeks():
    two = healthy(2, 42) + [wk("2026-W44", [prow(GEM, 47000, "unchanged")])]
    assert health.evaluate(two, wk("2026-W45", [prow(GEM, 47000, "unchanged")]), {}) == {}       # 2주째 — 아직
    three = healthy(2, 41) + [wk("2026-W43", [prow(GEM, 47000, "unchanged")]), wk("2026-W44", [prow(GEM, 47000, "unchanged")])]
    ps = health.evaluate(three, wk("2026-W45", [prow(GEM, 47000, "unchanged")]), {})
    assert [r["rule"] for r in ps[f"page:{GEM}"]["reasons"]] == ["stale"], ps


def test_rss_stale_only_when_vendor_picked():
    cfg = {AWS: "aws-bedrock"}
    zero = {AWS: {"items": 10, "new": 0}}
    hist = [wk(f"2026-W{w}", feeds=zero, picked=("aws-bedrock",)) for w in (42, 43, 44)]
    ps = health.evaluate(hist, wk("2026-W45", feeds=zero, picked=("aws-bedrock",)), cfg)
    assert [r["rule"] for r in ps[f"feed:{AWS}"]["reasons"]] == ["stale"], ps
    assert health.evaluate(hist, wk("2026-W45", feeds=zero, picked=()), cfg) == {}               # 규칙이 안 고른 벤더 — 받지도 않았다
    some = [wk("2026-W44", feeds={AWS: {"items": 12, "new": 3}}, picked=("aws-bedrock",))]
    assert health.evaluate(hist[:2] + some, wk("2026-W45", feeds=zero, picked=("aws-bedrock",)), cfg) == {}


def test_rss_feeds_from_vendors_yaml_skip_github_releases():
    import yaml
    feeds = health.rss_feeds(yaml.safe_load((REPO / "collector" / "vendors.yaml").read_text(encoding="utf-8")))
    assert [v for u, v in feeds.items() if "aws.amazon.com/api/" in u] == ["aws-bedrock"], feeds   # AWS 공개 목록도 3주 규칙 (HYO-260)
    assert not any("github.com" in u for u in feeds), feeds   # GitHub releases는 조용한 게 정상 (사용자 11/5)


def test_source_zero_half_crash():
    hist = [wk(f"2026-W{w}", by_source={"hn": {"items": 600}, "reddit": {"items": 470}}) for w in (42, 43, 44)]
    cur = wk("2026-W45", by_source={"hn": {"items": 0}, "reddit": {"items": 200}}, crash="ConnectionError: x")
    cur["runs"][0]["sources"]["reddit"] = {"failed": []}
    ps = health.evaluate(hist, cur, {})
    assert {r["rule"] for r in ps["source:hn"]["reasons"]} == {"failed", "zero"}, ps
    assert [r["rule"] for r in ps["source:reddit"]["reasons"]] == ["half"], ps


def test_security_zero_is_quiet_but_crash_is_caught():
    """HYO-179 — 보안 채널은 0건이 정상이다(§4-7). W46: 항목 4건이 `python` · `nodejs`로 세어져 `security`는 0건 → 거짓 경보였다."""
    cur = wk("2026-W46", by_source={"hn": {"items": 600}, "vendor": {"items": 40}, "python": {"items": 3}, "nodejs": {"items": 1}})
    cur["runs"][0]["sources"]["security"] = {"failed": [], "runtimes": {"python": {}, "nodejs": {}}}
    assert "source:security" not in health.evaluate(healthy(), cur, {})
    cur["manifest"]["runs"][0]["crashed"] = ["security"]
    cur["runs"][0]["sources"]["security"]["crash"] = "URLError: osv"
    ps = health.evaluate(healthy(), cur, {})
    assert [r["rule"] for r in ps["source:security"]["reasons"]] == ["failed"], ps
    assert ps["source:security"]["evidence"]["count"] == 4, ps   # HYO-180: python 3 · nodejs 1을 등록부로 묶어 센다 (전에는 0)


def test_sources_grouped_by_registry():
    """HYO-180 — 항목 source를 등록부의 수집 단위로 묶는다. security = osv + python + nodejs, checked에도 security가 든다."""
    base = {"hn": {"items": 600}, "vendor": {"items": 40}}     # wk()의 실행 기록은 hn · vendor가 돈 주다
    hist = [wk(f"2026-W{w}", by_source={**base, "python": {"items": 2}, "osv": {"items": 4}}) for w in (42, 43, 44, 45)]
    cur = wk("2026-W46", by_source={**base, "python": {"items": 3}, "nodejs": {"items": 1}, "osv": {"items": 0}})
    reg = health._registry()
    units, unknown = health.unit_counts(cur["manifest"]["counts"]["by_source"], reg)
    assert units["security"] == {"items": 4, "new": 0} and units["hn"]["items"] == 600 and unknown == {}, (units, unknown)
    doc = health.check(hist, cur, {}, {})
    assert doc["checked"] == 3 and doc["problems"] == [], doc        # 수집 단위 hn · vendor · security (페이지 · 피드 없음)


def test_unregistered_source_and_channel_alert():
    """HYO-180 (사용자 11/11) — 등록부에 없는 항목 source · 통로는 어느 수집 단위에도 안 세어지니 알린다. 등록된 통로는 조용하다."""
    cur = wk("2026-W46", by_source={"hn": {"items": 600}, "vendor": {"items": 40}, "go": {"items": 2}})
    cur["channels"] = {"stories": 600, "r/LocalLLaMA": 10, "vendor:anthropic": 5, "task:text-generation": 20,
                       "runtime-security:go": 2, "podcast:latent-space": 3, "podcast:other": 1}
    ps = health.evaluate(healthy(), cur, {})
    assert sorted(k for k in ps if ps[k]["reasons"][0]["rule"] == "unregistered") == ["channel:podcast:", "source:go"], ps
    assert ps["source:go"]["evidence"]["count"] == 2 and ps["channel:podcast:"]["evidence"]["count"] == 4, ps
    title, body = health.issue_text({"week": "2026-W46"}, {**ps["source:go"], "streak": 1, "since": "2026-W46"})
    assert "등록부에 없음" in title and "registry/sources.ttl" in body, (title, body)


def test_unregistered_streak():
    def week(w):
        x = wk(w, by_source={"hn": {"items": 600}, "vendor": {"items": 40}, "go": {"items": 2}})
        x["channels"] = {"stories": 600}
        return x
    doc = health.check([week("2026-W44"), week("2026-W45")], week("2026-W46"), {}, {})
    assert [(p["key"], p["streak"], p["since"]) for p in doc["problems"]] == [("source:go", 3, "2026-W44")], doc


def test_missing_page_failed_replaced_skipped_other_failures_keyed():
    cur = wk("2026-W46", [prow(GEM, 47000, "replaced"), prow("https://docs.typesafe.ai/models.md", 8000, "missing", "typesafe")],
             failed=[{"channel": "vendor:langchain", "repo": "langchain-ai/langgraph", "error": "404"}])
    cur["runs"][0]["sources"]["reddit"] = {"failed": [{"channel": "r/LocalLLaMA", "status": 403}]}
    ps = health.evaluate(healthy(), cur, {})
    assert f"page:{GEM}" not in ps and ps["page:https://docs.typesafe.ai/models.md"]["reasons"][0]["rule"] == "failed", ps
    assert "url:vendor:langchain-ai/langgraph" in ps and "url:reddit:r/LocalLLaMA" in ps, list(ps)


class FakeLinear:
    def __init__(self, opened=()):
        self.calls, self.opened = [], list(opened)

    def __call__(self, payload):
        q = payload["query"]
        self.calls.append((q.split("(")[0].split()[0] + ":" + q.split("{")[1].split("(")[0].strip(), payload["variables"]))
        if "issues(" in q:
            return {"data": {"issues": {"nodes": self.opened}}}
        if "issueCreate" in q:
            return {"data": {"issueCreate": {"success": True, "issue": {"id": "new-id", "identifier": "HYO-900"}}}}
        return {"data": {"commentCreate": {"success": True}}}


def test_alert_create_comment_recover_once():
    doc = health.check(healthy(3, 42), wk("2026-W45", [prow(GEM, 45)]), {}, KNOWN)
    fake = FakeLinear()
    state = {}
    done = health.alert(doc, health.Linear("k", post=fake), state)
    creates = [v for k, v in fake.calls if "issueCreate" in k]
    assert len(creates) == 1 and done == ["google-gemini → 이슈 HYO-900"], (fake.calls, done)
    body = creates[0]["input"]["description"]
    assert creates[0]["input"]["title"].startswith(health.TITLE_PREFIX) and f"{health.KEY_LINE}page:{GEM}" in body and "45자" in body, body
    assert creates[0]["input"]["projectId"] == health.LINEAR_PROJECT and creates[0]["input"]["teamId"] == health.LINEAR_TEAM
    again = FakeLinear()
    assert health.alert(doc, health.Linear("k", post=again), state) == [] and not [k for k, _ in again.calls if "Create" in k]   # 같은 주 다시 — 안 쓴다
    # 다음 주: 열린 이슈가 있으면 새로 만들지 않고 N주째 댓글
    opened = [{"id": "iss-1", "identifier": "HYO-900", "description": f"…\n`{health.KEY_LINE}page:{GEM}`"}]
    doc2 = health.check(healthy(3, 42) + [wk("2026-W45", [prow(GEM, 45)])], wk("2026-W46", [prow(GEM, 45)]), {}, KNOWN)
    f2 = FakeLinear(opened)
    done = health.alert(doc2, health.Linear("k", post=f2), state)
    comments = [v for k, v in f2.calls if "commentCreate" in k]
    assert done == ["google-gemini → 댓글 HYO-900"] and comments[0]["input"]["issueId"] == "iss-1" and "2주째" in comments[0]["input"]["body"], f2.calls
    # 고친 주: 문제가 없으면 열린 이슈에 「정상으로 돌아왔다」 한 번
    doc3 = health.check(healthy(4, 43), wk("2026-W47", [prow(GEM, 47000)]), {}, KNOWN)
    f3 = FakeLinear(opened)
    done = health.alert(doc3, health.Linear("k", post=f3), state)
    assert len(done) == 1 and "정상" in [v for k, v in f3.calls if "commentCreate" in k][0]["input"]["body"], f3.calls
    assert health.alert(doc3, health.Linear("k", post=FakeLinear(opened)), state) == []


def test_alert_cli_without_key_skips(tmp=None):
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "2026-W45").mkdir()
        doc = health.check(healthy(3, 42), wk("2026-W45", [prow(GEM, 45)]), {}, KNOWN)
        (Path(d) / "2026-W45" / health.FILE).write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        orig = health.env_value
        health.env_value = lambda k: None
        try:
            assert health.main(["--snapshots", d, "alert", "--week", "2026-W45", "--state", str(Path(d) / "s.json")]) == 0
            assert not (Path(d) / "s.json").exists()
            assert health.main(["--snapshots", d, "alert", "--week", "2026-W99"]) == 0       # 파일 없음 — 알림 없이 0
        finally:
            health.env_value = orig


def test_retired_source_lines_dropped():
    """HYO-253: 은퇴한 출처(pool.yaml retired)의 줄은 고장으로 알리지 않는다 — 이름 · 실패 키 · retired.hosts 주소로 알아본다.
    W47을 얼릴 때(Reddit 은퇴 전) Reddit 실패 12줄이 남아 앱에 「출처 고장 12」가 떴다."""
    rss = "https://www.reddit.com/r/LocalLLaMA/search.rss?q=flair%3A%22News%22"
    doc = {"week": "2026-W47", "checked": 14, "line": "출처 고장 3 — www.reddit.com, reddit, google-gemini", "problems": [
        {"key": f"url:{rss}", "kind": "url", "name": "www.reddit.com", "url": rss, "reasons": [{"rule": "failed"}], "streak": 1},
        {"key": "url:reddit:r/LocalLLaMA:flair:News", "kind": "url", "name": "reddit", "url": "reddit:r/LocalLLaMA:flair:News",
         "reasons": [{"rule": "failed"}], "streak": 1},
        {"key": f"page:{GEM}", "kind": "page", "name": "google-gemini", "url": GEM, "reasons": [{"rule": "half"}], "streak": 1}]}
    retired = {"reddit": {"since": "2026-11-17", "hosts": ["www.reddit.com"]}}
    out = health.drop_retired(doc, retired)
    assert [p["name"] for p in out["problems"]] == ["google-gemini"] and out["retired_hidden"] == 2, out
    assert out["line"] == "출처 고장 1 — google-gemini" and doc["problems"][0]["name"] == "www.reddit.com", out   # 원본은 그대로
    only = {**doc, "problems": doc["problems"][:2]}
    assert health.drop_retired(only, retired)["line"] == "출처 이상 없음 (14곳)"
    assert health.drop_retired(doc, {}) is doc   # 은퇴한 출처가 없으면 손대지 않는다
    # 실제 pool.yaml — reddit이 은퇴했고 주소가 적혀 있다
    assert health.retired_sources()["reddit"]["hosts"] == ["www.reddit.com"]
    # 검사(check)도 같은 규칙 — 은퇴한 출처를 직접 돌린 주에도 실패로 알리지 않는다
    cur = wk("2026-W47", [prow(GEM, 47400)], non_200=[{"url": PYPI, "status": 404}, {"url": rss, "status": 404}])
    got = health.check(healthy(), cur, {}, {f"url:{PYPI}": "매주 404"})
    assert got["problems"] == [] and got["retired_hidden"] == 1, got
    snaps = Path(os.environ.get("RADAR_SNAPSHOT_REPO") or REPO.parent / "radar-snapshots")
    w47 = snaps / "2026-W47" / "source-health.json"
    if w47.exists():   # 실제로 얼린 W47 — Reddit 12줄뿐이었다
        frozen = json.loads(w47.read_text(encoding="utf-8"))
        assert health.drop_retired(frozen)["problems"] == [], frozen["line"]


def test_real_frozen_weeks_regression():
    """옆에 radar-snapshots가 있으면 — W42~W44는 조용하고 W45는 Gemini 한 건(pypi python은 예외).
    W46은 문서 주소 이동 4건(HYO-175~178)만 — security 0건(HYO-179)은 빠져야 한다.
    HYO-180: 등록부로 묶으면 W46 security는 4건 · checked 13 → 14, 어느 주에도 「등록부에 없음」이 없다."""
    snaps = Path(os.environ.get("RADAR_SNAPSHOT_REPO") or REPO.parent / "radar-snapshots")
    if not (snaps / "2026-W45" / "manifest.json").exists():
        print("  (radar-snapshots 없음 — 건너뜀)")
        return
    import yaml
    cfg = health.rss_feeds(yaml.safe_load((REPO / "collector" / "vendors.yaml").read_text(encoding="utf-8")))
    cfg = {(AWS if v == "aws-bedrock" else u): v for u, v in cfg.items()}   # 이 주들은 AWS를 RSS로 받았다 (HYO-260 전)
    for w in ("2026-W42", "2026-W43", "2026-W44"):
        assert health.check(health.history(snaps, w), health.load_week(snaps, w), cfg, health.load_known())["problems"] == [], w
    doc = health.check(health.history(snaps, "2026-W45"), health.load_week(snaps, "2026-W45", texts=True), cfg, health.load_known())
    assert [p["key"] for p in doc["problems"]] == [f"page:{GEM}"] and doc["problems"][0]["evidence"]["head"].startswith("Release notes"), doc
    if not (snaps / "2026-W46" / "manifest.json").exists():
        return
    doc = health.check(health.history(snaps, "2026-W46"), health.load_week(snaps, "2026-W46"), cfg, health.load_known())
    moved = ["https://docs.claude.com/en/docs/about-claude/model-deprecations", "https://docs.claude.com/en/release-notes/api",
             "https://platform.openai.com/docs/changelog", "https://platform.openai.com/docs/deprecations"]
    assert sorted(p["key"] for p in doc["problems"]) == [f"page:{u}" for u in moved], doc
    assert all([r["rule"] for r in p["reasons"]] == ["moved"] for p in doc["problems"]), doc
    w46 = health.load_week(snaps, "2026-W46")
    assert health.unit_counts(health._by_source(w46), health._registry())[0]["security"]["items"] == 4 and doc["checked"] == 14, doc
    if not (snaps / "2026-W50" / "manifest.json").exists():
        return
    # HYO-313: W50은 목요일 AWS 수집(12/03) 한 번이 끊겼고 화요일 정기 수집 vendor는 정상 66건 — 머리 줄에 회차가 보여야 한다
    doc = health.check(health.history(snaps, "2026-W50"), health.load_week(snaps, "2026-W50"), cfg, health.load_known())
    v = next(p for p in doc["problems"] if p["key"] == "source:vendor")
    assert v["note"] == "aws 수집 2026.12.03 실패 · 다른 수집 정상" and "같은 주 다른 수집은 정상 (66건)" in v["reasons"][0]["detail"], v
    assert "vendor (aws 수집 2026.12.03 실패 · 다른 수집 정상)" in doc["line"], doc["line"]


def test_crash_names_the_run_and_says_others_were_fine():
    """HYO-313 — 수집 회차 둘(화 weekly · 목 aws) 중 aws만 죽었으면 머리 줄에 그 회차와 「다른 수집 정상」이 붙는다.
    둘 다 죽었거나 라벨을 모르면(옛 매니페스트) 예전 모양 그대로."""
    hist = [wk(f"2026-W{w}") for w in (46, 47, 48)]
    cur = wk("2026-W50")
    cur["manifest"]["runs"] = [{"label": "weekly", "started": "2026-12-08T07:00:03Z", "crashed": []},
                               {"label": "aws", "started": "2026-12-03T07:04:07Z", "crashed": ["vendor"]}]
    cur["runs"] = [{"started": "2026-12-08T07:00:03Z", "sources": {"hn": {"failed": []}, "vendor": {"failed": [], "picked": {}}}, "http": {}},
                   {"started": "2026-12-03T07:04:07Z", "sources": {"vendor": {"crash": "RemoteDisconnected: Remote end closed connection"}}, "http": {}}]
    ps = health.evaluate(hist, cur, {})
    p = ps["source:vendor"]
    assert p["note"] == "aws 수집 2026.12.03 실패 · 다른 수집 정상", p
    assert p["reasons"][0]["detail"].startswith("수집기가 죽었다 (aws 수집 2026.12.03): RemoteDisconnected"), p
    assert health.line([{**p, "streak": 1}], 10) == "출처 고장 1 — vendor (aws 수집 2026.12.03 실패 · 다른 수집 정상)"
    # 정기 수집도 죽었으면 「다른 수집 정상」은 없다
    cur["runs"][0]["sources"]["vendor"] = {"crash": "URLError: x"}
    p2 = health.evaluate(hist, cur, {})["source:vendor"]
    assert p2["note"] == "weekly 수집 2026.12.08, aws 수집 2026.12.03 실패" and "다른 수집은 정상" not in p2["reasons"][0]["detail"], p2
    # 라벨 없는 옛 모양(test_source_zero_half_crash와 같은 wk) — note 없음
    old = health.evaluate(hist, wk("2026-W50", crash="ConnectionError: x"), {})
    assert "note" not in old["source:hn"], old


def main():
    tests = [(n, f) for n, f in globals().items() if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"PASS {name}")
        except Exception:  # noqa: BLE001
            failed += 1
            print(f"FAIL {name}\n{traceback.format_exc()}")
    print(f"\n{len(tests) - failed}/{len(tests)} 통과")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
