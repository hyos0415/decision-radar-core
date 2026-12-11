"""수집기 오프라인 테스트 — 네트워크 없이 파서·합치기·간격·규칙을 확인한다.

  python collector/tests/test_collector.py
"""
import json
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from collector import fetch  # noqa: E402
from collector.item import Item, extract_links, html_to_text, merge, text_hash  # noqa: E402
from collector.sources import github, hn, huggingface, reddit, vendor  # noqa: E402

REDDIT_ATOM = b"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
 <entry>
  <author><name>/u/someone</name></author>
  <category term="LocalLLaMA" label="r/LocalLLaMA"/>
  <content type="html">&lt;div&gt;New 4B model &lt;a href="https://huggingface.co/acme/Swift-4B"&gt;HF&lt;/a&gt;&lt;/div&gt;
   submitted by &lt;a href="https://www.reddit.com/user/someone"&gt;/u/someone&lt;/a&gt;
   &lt;a href="https://github.com/acme/swift"&gt;[link]&lt;/a&gt;
   &lt;a href="https://www.reddit.com/r/LocalLLaMA/comments/abc123/swift/"&gt;[comments]&lt;/a&gt;</content>
  <id>t3_abc123</id>
  <link href="https://www.reddit.com/r/LocalLLaMA/comments/abc123/swift/"/>
  <published>2026-09-30T10:00:00+00:00</published>
  <title>Swift 4B released</title>
 </entry>
</feed>"""

FINEPRINT_STACK = """## 스택
### 의존성 → component

| 의존성 (`requirements.txt`) | component |
|---|---|
| fastapi · pydantic · jinja2 · uvicorn | web |
| pdfplumber | ingest |
| vLLM (docker `vllm/vllm-openai:latest`, `scripts/run_vllm.sh`) | pilot |
| llama.cpp `llama-server` | analysis |
| k6 (외부 도구) | tools |

### 외부 모델·서비스

| 모델·서비스 | component |
|---|---|
| Anthropic `claude-haiku-4-5-20251001` (조건 추출) | analysis |
| NVIDIA API `nvidia/nemotron-3-ultra-550b-a55b` · `google/gemma-4-31b-it` (비교) | eval |
| 금융감독원 Finlife API (예금·적금·회사) | ingest |
| Langfuse Cloud (US) — 프롬프트 | verifier |

### 평가셋
"""

VENDORS = {"vendors": {"anthropic": {"match": ["anthropic", "claude"], "feeds": []},
                       "langfuse": {"match": ["langfuse"], "feeds": []},
                       "aws-bedrock": {"match": ["bedrock"], "feeds": []}},
           "excluded": [{"match": ["nvidia"], "why": "js"}, {"match": ["금융감독원", "finlife"], "why": "data"}]}


def test_reddit_parse_links_and_id():
    items = reddit.parse(REDDIT_ATOM, "r/LocalLLaMA:top-week", "LocalLLaMA", None)
    assert len(items) == 1
    it = items[0]
    assert it.id == "reddit:t3_abc123"
    assert it.links == ["https://huggingface.co/acme/Swift-4B", "https://github.com/acme/swift"], it.links
    assert it.signals == {"rank:r/LocalLLaMA:top-week": 1}
    assert it.meta["subreddit"] == "LocalLLaMA"


def test_reddit_urls_cover_flairs():
    cfg = {"limit": 100, "subreddits": [{"name": "LocalLLaMA", "flairs": ["New Model"]}, {"name": "Rag"}]}
    got = list(reddit.urls(cfg))
    assert [g[0] for g in got] == ["r/LocalLLaMA:top-week", "r/LocalLLaMA:flair:New Model", "r/Rag:top-week"]
    assert "flair%3A%22New%20Model%22" in got[1][1] and "t=week" in got[1][1]


def test_retired_source_skipped_by_default_but_runs_when_named():
    """은퇴한 출처(pool.yaml `retired`)는 기본 실행에서 빠지고 이유가 남는다 — 직접 이름을 주면 돈다 (HYO-189, Reddit RSS 종료)."""
    from collector import run
    pool = {"reddit": {"retired": {"since": "2026-11-17", "why": "RSS 종료"}}, "hn": {}}
    wanted, retired = run.pick_sources(",".join(run.SOURCES), pool)
    assert "reddit" not in wanted and "hn" in wanted and retired == {"reddit": pool["reddit"]["retired"]}, (wanted, retired)
    wanted, retired = run.pick_sources("reddit", pool)
    assert wanted == ["reddit"] and retired == {}, (wanted, retired)                    # 직접 부르면 돈다 (시험 · 다시 켤 때)
    wanted, _ = run.pick_sources(",".join(run.SOURCES), {"reddit": {}, "hn": {}})
    assert wanted == list(run.SOURCES), wanted                                           # 은퇴 표시가 없으면 그대로
    real = run.load_yaml(Path(run.HERE) / "pool.yaml")
    assert "reddit" not in run.pick_sources(",".join(run.SOURCES), real)[0], real.get("reddit")   # 지금 설정: reddit은 은퇴


def test_merge_combines_channels():
    a = reddit.parse(REDDIT_ATOM, "r/LocalLLaMA:top-week", "LocalLLaMA", None)[0]
    b = reddit.parse(REDDIT_ATOM, "r/LocalLLaMA:flair:New Model", "LocalLLaMA", "New Model")[0]
    m = merge([a, b])
    assert len(m) == 1
    assert m[0].channels == ["r/LocalLLaMA:top-week", "r/LocalLLaMA:flair:New Model"]
    assert m[0].meta["flair_query"] == "New Model"
    assert len(m[0].signals) == 2      # 통로마다 순위가 따로 남는다


def test_hn_windows_lag_and_span():
    now = 1_800_000_000
    ws = list(hn.windows({"lag_days": 2, "window_days": 7}, now))
    assert len(ws) == 7
    assert ws[0][0] == now - 9 * 86400 and ws[-1][1] == now - 2 * 86400
    assert all(b - a == 86400 for a, b in ws)


def test_hn_parse_self_post_url():
    items = hn.parse([{"objectID": "42", "title": "Ask HN: x", "points": 30, "num_comments": 5, "url": None,
                       "story_text": 'see <a href="https://example.com/a">a</a>', "created_at": "2026-09-28T00:00:00Z"}])
    it = items[0]
    assert it.url == "https://news.ycombinator.com/item?id=42"
    assert it.links == ["https://example.com/a"]
    assert it.signals == {"points": 30, "comments": 5}


def test_github_dependencies_from_claude_md():
    names = github.dependencies_from_claude_md(FINEPRINT_STACK)
    assert names == ["fastapi", "pydantic", "jinja2", "uvicorn", "pdfplumber", "vLLM", "llama.cpp", "k6"], names


def test_github_queries():
    now = time.mktime((2026, 10, 2, 12, 0, 0, 0, 0, 0)) - time.timezone
    cfg = {"new_repos": {"created_within_days": 7, "min_stars": 100},
           "slow_growers": {"created_from_days": 30, "created_to_days": 7, "min_stars": 500}}
    q = dict(github.queries(cfg, now))
    assert q["new-repos"] == "created:>2026-09-25 stars:>=100", q
    assert q["slow-growers"] == "created:2026-09-02..2026-09-25 stars:>=500", q


# mvanhorn/last30days-skill stargazers/history?per_page=6 실측 (2026-11-24) — 8주 코퍼스에 한 번도 없던 repo (HYO-47)
L30_HISTORY = [
    {"week": 1795305600, "total": 1570, "days": [793, 703, 74, 0, 0, 0, 0]},      # 11/22 주 (오늘 11/24는 덜 참)
    {"week": 1794700800, "total": 4603, "days": [117, 597, 1026, 926, 722, 585, 630]},
    {"week": 1794096000, "total": 786, "days": [97, 121, 105, 112, 113, 119, 119]},
    {"week": 1793491200, "total": 846, "days": [150, 117, 135, 130, 124, 105, 85]},
    {"week": 1792886400, "total": 834, "days": [149, 125, 110, 96, 120, 117, 117]},
    {"week": 1792281600, "total": 791, "days": [89, 125, 110, 132, 120, 96, 119]},
]
SURGE_CFG = {"topics": ["agent-skills", "claude-code"], "min_stars": 500, "older_than_days": 30, "pushed_within_days": 23,
             "history_interval_s": 0.8, "surge_ratio": 3, "surge_min_week": 300, "steady_min_30d": 3000}
NOW_1124 = time.mktime((2026, 11, 24, 12, 0, 0, 0, 0, 0)) - time.timezone


def test_github_surge_stats_last30days():
    s = github.surge_stats(L30_HISTORY, NOW_1124)
    # 어제(11/23)까지 7일 = 11/17~11/23 · 기준선 = 10/20~11/16 4주
    assert s["stars_7d"] == 1026 + 926 + 722 + 585 + 630 + 793 + 703 == 5385, s
    assert s["base_week"] == round((117 + 597 + 786 + 846 + 834 + 110 + 132 + 120 + 96 + 119) / 4, 1), s
    assert s["surge_ratio"] == round(5385 / 939.25, 2), s
    assert github.surge_kind(s, SURGE_CFG) == "surge"


def test_github_surge_kind_steady_and_none():
    flat = [{"week": 1795305600 - 7 * 86400 * i, "total": 700, "days": [100] * 7} for i in range(6)]
    s = github.surge_stats(flat, NOW_1124)
    assert s["stars_30d"] == 3000 and s["surge_ratio"] == 1.0, s
    assert github.surge_kind(s, SURGE_CFG) == "steady"                 # 급증은 아니지만 30일 3,000
    small = [{"week": w["week"], "total": 70, "days": [10] * 7} for w in flat]
    assert github.surge_kind(github.surge_stats(small, NOW_1124), SURGE_CFG) is None
    assert github.surge_stats([], NOW_1124)["surge_ratio"] is None       # 기준선 0 → 새로 뜬 것은 ①·②의 몫


def test_github_star_surge_query():
    q = github.star_surge_query(SURGE_CFG, NOW_1124, "agent-skills")
    assert q == "topic:agent-skills stars:>=500 created:<2026-10-25 pushed:>2026-11-01", q


def test_github_star_surge_channel():
    repo = {"full_name": "mvanhorn/last30days-skill", "html_url": "https://github.com/mvanhorn/last30days-skill",
            "created_at": "2026-01-23T20:37:37Z", "description": "research skill", "stargazers_count": 73749,
            "forks_count": 1, "homepage": None, "language": "Python", "topics": ["agent-skills"], "license": None}
    quiet = {**repo, "full_name": "o/quiet", "html_url": "https://github.com/o/quiet"}

    class F:
        def __init__(self):
            self.min_interval = {"api.github.com": 2.1}
            self.calls, self.gaps = [], []
        def get_json(self, url, headers=None):
            self.calls.append(url)
            self.gaps.append(self.min_interval["api.github.com"])
            if "/search/" in url:
                return {"items": [repo, quiet]}                       # 두 topic이 같은 repo를 준다 → 한 번만
            if "o/quiet" in url:
                raise RuntimeError("404 not found")
            return L30_HISTORY
    f = F()
    rep = {"requests": 0, "failed": []}
    items = github.star_surge(SURGE_CFG, f, NOW_1124, rep, {})
    assert [i.id for i in items] == ["github:mvanhorn/last30days-skill"], items
    it = items[0]
    assert it.channels == ["star-surge"] and it.meta["surge"] == "surge" and it.signals["stars_7d"] == 5385, it
    assert sum("/stargazers/history" in c for c in f.calls) == 2           # 중복 후보는 한 번만 조회
    assert f.gaps[:2] == [2.1, 2.1] and f.gaps[2:] == [0.8, 0.8], f.gaps    # 검색은 검색 간격, history는 core 간격
    assert f.min_interval["api.github.com"] == 2.1                          # 끝나면 되돌린다
    sr = rep["star_surge"]
    assert {k: sr[k] for k in ("candidates", "kept", "history_failed", "surge", "skipped_by_delta", "delta_base_week")} == \
        {"candidates": 2, "kept": 1, "history_failed": 1, "surge": 1, "skipped_by_delta": 0, "delta_base_week": None}, rep
    assert sr["counts"] == {"mvanhorn/last30days-skill": 73749, "o/quiet": 73749}, sr     # 후보 전부의 스타 수 저장 (소문자 키)
    assert rep["failed"][0]["repo"] == "o/quiet"


def _prefilter_fixture():
    def mk(name, stars):
        return {"full_name": name, "html_url": f"https://github.com/{name}", "created_at": "2026-01-23T20:37:37Z",
                "description": "d", "stargazers_count": stars, "forks_count": 1, "homepage": None, "language": "Python",
                "topics": [], "license": None}
    repos = [mk("o/slow", 10100), mk("o/hot", 10400), mk("o/new", 9000), mk("O/Edge", 10300)]

    class F:
        def __init__(self):
            self.min_interval = {"api.github.com": 2.1}
            self.hist = []
        def get_json(self, url, headers=None):
            if "/search/" in url:
                return {"items": repos if "agent-skills" in url else []}
            self.hist.append(url.split("/repos/")[1].split("/stargazers")[0])
            return L30_HISTORY
    return F()


def test_github_star_surge_prefilter_by_delta():
    f = _prefilter_fixture()
    rep = {"requests": 0, "failed": []}
    # 지난주 저장값: slow +100(건너뜀) · hot +400(조회) · Edge +300 = 경계(조회) · new는 없음(조회)
    prev = {"week": "2026-W48", "counts": {"o/slow": 10000, "o/hot": 10000, "o/edge": 10000}}
    items = github.star_surge(SURGE_CFG, f, NOW_1124, rep, {}, prev)
    assert f.hist == ["o/hot", "o/new", "O/Edge"], f.hist
    assert len(items) == 3
    sr = rep["star_surge"]
    assert sr["skipped_by_delta"] == 1 and sr["delta_base_week"] == "2026-W48" and sr["candidates"] == 4, sr
    assert rep["requests"] == 2 + 3, rep                       # 검색 topic 2번 + history 3번 (건너뛴 것은 요청 안 셈)
    assert sr["counts"]["o/slow"] == 10100 and len(sr["counts"]) == 4


def test_github_star_surge_no_prev_fetches_all():
    for prev in (None, {"week": None, "counts": {}}):
        f = _prefilter_fixture()
        rep = {"requests": 0, "failed": []}
        github.star_surge(SURGE_CFG, f, NOW_1124, rep, {}, prev)
        assert len(f.hist) == 4 and rep["star_surge"]["skipped_by_delta"] == 0, f.hist


def test_github_load_prev_counts_and_collect():
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        repo = Path(td) / "snaps"
        assert github.load_prev_counts(repo)[2] == "snapshot_repo_missing"
        repo.mkdir()
        assert github.load_prev_counts(repo)[2] == "no_frozen_week"

        def put(week, name, started, counts):
            d = repo / week / "runs"
            d.mkdir(parents=True, exist_ok=True)
            run = {"started": started, "sources": {"github": {"star_surge": {"counts": counts}}}}
            (d / f"{name}.json").write_text(json.dumps(run), encoding="utf-8")
        (repo / "2026-W47" / "runs").mkdir(parents=True)
        (repo / "2026-W47" / "runs" / "broken.json").write_text("{not json", encoding="utf-8")
        assert github.load_prev_counts(repo)[2] == "no_prev_counts"
        put("2026-W47", "a-weekly", "2026-11-17T22:00:00Z", {"o/old": 1})
        put("2026-W48", "b-weekly", "2026-11-24T22:00:00Z", {"o/slow": 10000})
        put("2026-W48", "c-aws", "2026-11-25T22:00:00Z", {})          # 빈 counts는 건너뛴다
        assert github.load_prev_counts(repo) == ({"o/slow": 10000}, "2026-W48", None)
        # collect: 켜져 있으면 지난주 값으로 거르고, 꺼 두거나 못 읽으면 전부 조회한다
        cases = ((None, repo, 3, "on"), ({"prefilter_by_delta": False}, repo, 4, "off:disabled"),
                 (None, Path(td) / "none", 4, "off:snapshot_repo_missing"))
        for sc, snap, base, mode in cases:
            f = _prefilter_fixture()
            cfg = {"new_repos": {"created_within_days": 7, "min_stars": 100},
                   "slow_growers": {"created_from_days": 30, "created_to_days": 7, "min_stars": 500},
                   "star_surge": {**SURGE_CFG, "topics": ["agent-skills"], **(sc or {})}}
            _, rep = github.collect(cfg, f, NOW_1124, snapshot_repo=snap)
            assert len(f.hist) == base and rep["star_surge"]["delta_prefilter"] == mode, (f.hist, rep["star_surge"])


def test_github_resolve_override_before_pypi():
    class NoNet:
        def get(self, url):
            raise AssertionError("override가 있으면 PyPI를 부르지 않는다")
    assert github.resolve_repo("vLLM", {"vllm": "vllm-project/vllm"}, NoNet(), {}) == "vllm-project/vllm"


def test_github_repo_from_pypi_skips_sponsors():
    # 실측 (2026-10-02): pydantic의 project_urls 첫 GitHub 링크가 후원 페이지였다
    info = {"project_urls": {"Funding": "https://github.com/sponsors/samuelcolvin",
                             "Source": "https://github.com/pydantic/pydantic",
                             "Documentation": "https://docs.pydantic.dev"}}
    assert github.repo_from_pypi_info(info) == "pydantic/pydantic"
    only_sponsor = {"project_urls": {"Funding": "https://github.com/sponsors/Kludex"}, "home_page": ""}
    assert github.repo_from_pypi_info(only_sponsor) is None


def _rel(tag, iso):
    return {"tag_name": tag, "name": tag, "html_url": f"https://github.com/o/r/releases/tag/{tag}",
            "published_at": iso, "body": "fix <https://example.com/x>", "prerelease": False, "draft": False}


def test_github_releases_paginate_until_window():
    # releases.atom은 10건뿐 — llama.cpp는 하루치도 안 됐다 (2026-10-02). API는 창을 벗어날 때까지 넘긴다
    since = time.mktime((2026, 9, 25, 0, 0, 0, 0, 0, 0)) - time.timezone
    page1 = [_rel(f"b{i}", "2026-10-01T00:00:00Z") for i in range(100)]          # 전부 창 안
    page2 = [_rel("b100", "2026-09-30T00:00:00Z"), _rel("old", "2026-09-01T00:00:00Z")]

    class F:
        calls = []
        def get_json(self, url, headers=None):
            self.calls.append(url)
            return page1 if url.endswith("&page=1") else page2   # "page=1" in url은 per_page=100에도 걸린다
    f = F()
    rep = {"requests": 0, "failed": []}
    items = github.fetch_releases("o/r", f, {}, since, rep, "dependency-releases")
    assert len(f.calls) == 2, f.calls                       # 100건이 다 창 안이라 2쪽까지
    assert len(items) == 101 and all(i.id.startswith("github-release:o/r@") for i in items)
    assert "old" not in {i.meta["tag"] for i in items}       # 창 밖은 버린다
    assert items[0].links == ["https://example.com/x"]


DESKTOP_STACK = """### 의존성 → component

| 의존성 | component |
|---|---|
| PyYAML | skill |
| Electron 39 · electron-vite 5 · React 19 · Geist 글꼴 (npm, `desktop/package.json`) | desktop |
| litellm (별도 venv) | product |
"""


def _write_pkg(d, obj):
    d.mkdir(parents=True, exist_ok=True)
    (d / "package.json").write_text(json.dumps(obj), encoding="utf-8")


def test_collect_only_targets_are_separate_from_my_stack():
    import os
    import tempfile
    from collector import run
    with tempfile.TemporaryDirectory() as t:
        t = Path(t)
        app = t / "teammate-app"
        _write_pkg(app, {"dependencies": {"next": "15"}})
        (app / "CLAUDE.md").write_text("### 의존성 → component\n", encoding="utf-8")
        f = t / "collect-only.json"
        f.write_text(json.dumps({"targets": [{"repo": "teammate-app", "path": str(app)},          # 절대 경로도 받는다
                                             {"repo": "not-cloned", "path": str(t / "nope")}]}), encoding="utf-8")
        mine = t / "radar-targets.json"
        mine.write_text(json.dumps([]), encoding="utf-8")
        old = {k: os.environ.get(k) for k in ("RADAR_COLLECT_ONLY", "RADAR_TARGETS")}
        os.environ["RADAR_COLLECT_ONLY"], os.environ["RADAR_TARGETS"] = str(f), str(mine)
        try:
            texts, roots, info = run.collect_only_targets()
            assert set(roots) == {"teammate-app"} and set(texts) == {"teammate-app"}
            assert info["repos"] == ["teammate-app"] and [m["repo"] for m in info["missing"]] == ["not-cloned"]   # 조용히 빼지 않는다
            assert run.targets()[0] == {} and run.target_roots() == {}           # 내 스택(pipeline·스킬이 읽는 쪽)에는 섞이지 않는다
            assert github.dependencies_from_package_json(roots["teammate-app"]) == ["next"]
            try:
                run.merge_targets({"teammate-app": "x"}, roots, "repo 루트")
                raise AssertionError("이름이 겹치는데 합쳤다")
            except SystemExit:
                pass
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
    shipped = json.loads(run.COLLECT_ONLY.read_text(encoding="utf-8"))["targets"]           # 저장소의 목록: 형식만 본다 (항목은 사람이 늘린다)
    assert all(t.get("repo") and t.get("path") for t in shipped)
    assert len({t["repo"] for t in shipped}) == len(shipped)


def test_collect_only_refresh_pulls_ff_and_reports_failures():
    import os
    import subprocess
    import tempfile
    from collector import run

    def git(cwd, *a):
        subprocess.run(["git", "-C", str(cwd), *a], check=True, capture_output=True)
    with tempfile.TemporaryDirectory() as t:
        t = Path(t)
        up = t / "upstream"
        up.mkdir()
        git(up, "init", "-q", "-b", "main")
        git(up, "config", "user.email", "t@example.invalid")
        git(up, "config", "user.name", "t")
        _write_pkg(up, {"dependencies": {"react": "19"}})
        git(up, "add", ".")
        git(up, "commit", "-q", "-m", "1")
        subprocess.run(["git", "clone", "-q", str(up), str(t / "mirror")], check=True, capture_output=True)
        _write_pkg(up, {"dependencies": {"react": "19", "vite": "7"}})                           # 상류가 바뀐다
        git(up, "commit", "-q", "-am", "2")
        (t / "plain").mkdir()
        rep = run.refresh_collect_only({"mirror": t / "mirror", "plain": t / "plain"})
        assert rep["pulled"] == ["mirror"] and [f["repo"] for f in rep["failed"]] == ["plain"]
        assert github.dependencies_from_package_json(t / "mirror") == ["react", "vite"]        # 당긴 뒤의 스택을 읽는다
        mine = t / "radar-targets.json"
        mine.write_text(json.dumps([{"repo": "gone", "path": "gone", "mirror": True}, {"repo": "here", "path": "mirror", "mirror": True},
                                    {"repo": "working", "path": "plain"}]), encoding="utf-8")
        old = os.environ.get("RADAR_TARGETS")
        os.environ["RADAR_TARGETS"] = str(mine)
        try:
            assert [m["repo"] for m in run.my_targets_missing()] == ["gone"]                   # 내 스택도 조용히 빠지지 않는다
            assert list(run.my_mirror_roots()) == ["here"]                                    # mirror 표시가 있고 폴더가 있는 것만 당긴다 (작업 사본 제외)
        finally:
            if old is None:
                os.environ.pop("RADAR_TARGETS", None)
            else:
                os.environ["RADAR_TARGETS"] = old


def test_github_dependencies_from_package_json():
    import tempfile
    with tempfile.TemporaryDirectory() as t:
        root = Path(t)
        _write_pkg(root / "desktop", {"dependencies": {"react": "^19", "@radix-ui/react-dialog": "^1"},
                                      "devDependencies": {"electron": "^39", "react": "^19"}})
        _write_pkg(root / "desktop" / "node_modules" / "left-pad", {"dependencies": {"left-pad": "1"}})
        _write_pkg(root / "web" / "dist", {"dependencies": {"built": "1"}})
        _write_pkg(root / "tools", {"dependencies": {"zod": "3"}})
        _write_pkg(root / ".claude" / "worktrees" / "agent-x" / "desktop", {"dependencies": {"other-branch-only": "1"}})  # 다른 브랜치 사본
        names = github.dependencies_from_package_json(root)
        assert sorted(names) == ["@radix-ui/react-dialog", "electron", "react", "zod"], names
        assert names == github.dependencies_from_package_json(root)          # 순서가 안정적
        assert github.dependencies_from_package_json(root / "none") == []


def test_github_claude_md_skips_npm_rows():
    skipped = []
    names = github.dependencies_from_claude_md(DESKTOP_STACK, skipped)
    assert names == ["PyYAML", "litellm"], names
    assert len(skipped) == 1 and "Electron" in skipped[0], skipped
    assert github.dependencies_from_claude_md(DESKTOP_STACK) == ["PyYAML", "litellm"]   # skipped 없이도 동작


def test_github_repo_from_npm_repository_forms():
    f = github.repo_from_npm_repository
    for u in ["git+https://github.com/o/r.git", "https://github.com/o/r", "git://github.com/o/r.git",
              "git+ssh://git@github.com/o/r.git", "git@github.com:o/r.git", "github:o/r", "o/r",
              {"type": "git", "url": "git+https://github.com/o/r.git", "directory": "packages/x"},
              "https://github.com/o/r/tree/main/packages/x"]:
        assert f(u) == "o/r", u
    for u in [None, "", "https://gitlab.com/o/r.git", "git+https://bitbucket.org/o/r.git", {"type": "git"},
              "https://github.com/sponsors/o", 42]:
        assert f(u) is None, u


def test_github_npm_url_encoding_and_cache_key():
    assert github.npm_latest_url("react") == "https://registry.npmjs.org/react/latest"
    assert github.npm_latest_url("@radix-ui/react-dialog") == "https://registry.npmjs.org/@radix-ui%2Freact-dialog/latest"

    class F:
        def __init__(self):
            self.urls = []
        def get(self, url):
            self.urls.append(url)
            if "npmjs" in url:
                return 200, json.dumps({"repository": "facebook/react"}).encode()
            return 200, json.dumps({"info": {"project_urls": {"Source": "https://github.com/markfinger/python-react"}}}).encode()
    f, cache = F(), {}
    assert github.resolve_repo("react", {}, f, cache, "npm") == "facebook/react"
    assert github.resolve_repo("react", {}, f, cache) == "markfinger/python-react"      # npm:react != pypi:react
    assert github.resolve_repo("react", {}, f, cache, "npm") == "facebook/react"        # 캐시
    assert len(f.urls) == 2 and set(cache) == {"npm:react", "pypi:react"}, (f.urls, cache)


def test_github_resolve_override_before_npm():
    class NoNet:
        def get(self, url):
            raise AssertionError("override가 있으면 registry를 부르지 않는다")
    assert github.resolve_repo("Electron", {"electron": "electron/electron"}, NoNet(), {}, "npm") == "electron/electron"


def test_github_releases_mixes_pypi_and_npm_with_dedupe():
    import tempfile
    with tempfile.TemporaryDirectory() as t:
        root = Path(t)
        _write_pkg(root, {"dependencies": {"@radix-ui/react-dialog": "1", "@radix-ui/react-label": "2",
                                           "react": "19", "no-repo-pkg": "1"}})
        npm = {"@radix-ui%2Freact-dialog": "git+https://github.com/radix-ui/primitives.git",
               "@radix-ui%2Freact-label": {"url": "https://github.com/radix-ui/primitives", "directory": "x"},
               "react": "git+https://github.com/facebook/react.git"}

        class F:
            def __init__(self):
                self.rel = []
            def get(self, url):
                if "registry.npmjs.org/" in url:
                    key = url.split("registry.npmjs.org/")[1].removesuffix("/latest")
                    if key in npm:
                        return 200, json.dumps({"repository": npm[key]}).encode()
                    return 200, b"{}"
                return 200, json.dumps({"info": {"project_urls": {"Source": "https://github.com/pydantic/pydantic"}}}).encode()
            def get_json(self, url, headers=None):
                self.rel.append(url)
                return [_rel("v1", "2026-10-07T00:00:00Z")]
        f = F()
        rep = {"requests": 0, "failed": []}
        since = time.mktime((2026, 10, 1, 0, 0, 0, 0, 0, 0)) - time.timezone
        items = github.releases({"dependency_repos": {}}, f, {"me/app": DESKTOP_STACK.replace("litellm", "pydantic")},
                                rep, since, {}, {"me/app": root})
        repos = sorted(u.split("/repos/")[1].split("/releases")[0] for u in f.rel)
        assert repos == ["facebook/react", "pydantic/pydantic", "radix-ui/primitives"], repos   # 모노레포는 1번
        d = rep["dependencies"]
        assert d["by_ecosystem"] == {"pypi": 2, "npm": 4} and d["total"] == 6, d
        assert d["repos"] == 3 and d["skipped_npm_rows"] == 1, d
        assert {"target": "me/app", "dependency": "no-repo-pkg", "ecosystem": "npm"} in d["unresolved"], d
        assert {i.meta["ecosystem"] for i in items} == {"pypi", "npm"}
        assert all("dependency" in i.meta for i in items)


def test_github_releases_package_json_without_claude_md():
    import tempfile
    with tempfile.TemporaryDirectory() as t:
        root = Path(t)
        _write_pkg(root, {"dependencies": {"react": "19"}})

        class F:
            def get(self, url):
                return 200, json.dumps({"repository": "github:facebook/react"}).encode()
            def get_json(self, url, headers=None):
                return []
        rep = {"requests": 0, "failed": []}
        github.releases({}, F(), {}, rep, 0, {}, {"mate/front": root})
        assert rep["dependencies"]["repos"] == 1 and rep["dependencies"]["by_ecosystem"] == {"npm": 1}, rep


def _git_repo(root, tracked, untracked=None):
    """임시 폴더에 진짜 git init + add (커밋은 필요 없다 — ls-files는 인덱스를 본다). tracked/untracked: {package.json 상대 경로: 내용}."""
    import subprocess
    root = Path(root)
    for rel, obj in {**tracked, **(untracked or {})}.items():
        _write_pkg(root / Path(rel).parent, obj)
    subprocess.run(["git", "-C", str(root), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(root), "add", "--"] + list(tracked), check=True)


def test_stack_git_mode_ignores_untracked_manifests():
    import tempfile
    from collector import stack
    with tempfile.TemporaryDirectory() as t:
        _git_repo(t, {"package.json": {"dependencies": {"react": "19"}}},
                  {"desktop/.dev-data-x/package.json": {"dependencies": {"next": "15"}}})
        paths, info = stack.manifest_files(t)
        assert info["mode"] == "git" and info["why"] is None, info
        assert [p.relative_to(t).as_posix() for p in paths] == ["package.json"], paths
        assert github.dependencies_from_package_json(t) == ["react"]


def test_stack_exclude_drops_tracked_files_and_reports_them():
    import tempfile
    from collector import stack
    tracked = {"app/package.json": {"dependencies": {"react": "19"}},
               "demo/profiles/a/package.json": {"dependencies": {"next": "15"}},
               "demo/other/package.json": {"dependencies": {"vue": "3"}}}
    with tempfile.TemporaryDirectory() as t:
        _git_repo(t, tracked)
        assert github.dependencies_from_package_json(t) == ["react", "vue", "next"]
        for ex in (["demo/profiles"], ["demo/profiles/"], ["demo/profiles/a/package.json"], ["demo/profiles/*/package.json"]):
            paths, info = stack.manifest_files(t, ex)
            assert info["excluded"] == ["demo/profiles/a/package.json"], (ex, info)
            assert github.dependencies_from_package_json(t, ex) == ["react", "vue"], ex
        assert stack.manifest_files(t, ["demo/prof"])[1]["excluded"] == []          # 접두 문자열이 아니라 폴더 경계로 맞춘다
        e = stack.package_json_entries(t, ["demo/profiles"])
        assert [(x["name"], x["file"], x["section"]) for x in e] == [
            ("react", "app/package.json", "dependencies"), ("vue", "demo/other/package.json", "dependencies")], e


def test_stack_non_git_folder_walks_with_reason():
    import tempfile
    from collector import stack
    with tempfile.TemporaryDirectory() as t:
        _write_pkg(Path(t) / "a", {"dependencies": {"react": "19"}, "devDependencies": {"vite": "7"}})
        paths, info = stack.manifest_files(t)
        assert info["mode"] == "walk" and info["why"], info
        assert [x["section"] for x in stack.package_json_entries(t)] == ["dependencies", "devDependencies"]
        assert github.dependencies_from_package_json(t) == ["react", "vite"]
        paths, info = stack.manifest_files(Path(t) / "nope")
        assert paths == [] and info["why"], info


def test_stack_skips_claude_dir_in_both_modes():
    import tempfile
    from collector import stack
    with tempfile.TemporaryDirectory() as t:                # walk
        _write_pkg(Path(t), {"dependencies": {"react": "19"}})
        _write_pkg(Path(t) / ".claude" / "worktrees" / "x", {"dependencies": {"next": "15"}})
        assert stack.manifest_files(t)[1]["mode"] == "walk"
        assert github.dependencies_from_package_json(t) == ["react"]
    with tempfile.TemporaryDirectory() as t:                # git — 추적돼 있어도 .claude는 보지 않는다
        _git_repo(t, {"package.json": {"dependencies": {"react": "19"}}, ".claude/worktrees/x/package.json": {"dependencies": {"next": "15"}}})
        paths, info = stack.manifest_files(t)
        assert info["mode"] == "git" and [p.relative_to(t).as_posix() for p in paths] == ["package.json"], (paths, info)


def test_github_releases_honors_excludes_end_to_end():
    import tempfile
    tracked = {"package.json": {"dependencies": {"react": "19"}}, "demo/package.json": {"dependencies": {"next": "15"}}}
    with tempfile.TemporaryDirectory() as t:
        _git_repo(t, tracked, {"scratch/package.json": {"dependencies": {"vue": "3"}}})

        class F:
            def get(self, url):
                return 200, json.dumps({"repository": "github:acme/x"}).encode()
            def get_json(self, url, headers=None):
                return []
        rep = {"requests": 0, "failed": []}
        github.releases({}, F(), {}, rep, 0, {}, {"mate/front": Path(t)}, {"mate/front": ["demo"]})
        d = rep["dependencies"]
        assert d["total"] == 1 and d["by_ecosystem"] == {"npm": 1}, d             # react만 — next(제외)·vue(untracked)는 안 읽는다
        m = d["manifests"]["mate/front"]
        assert m["mode"] == "git" and m["excluded"] == ["demo/package.json"], m


def test_hf_parsers():
    ms = huggingface.parse_models([{"id": "fastino/GLiNER2.5-Decide", "trendingScore": 207, "likes": 10,
                                    "pipeline_tag": "token-classification", "createdAt": "2026-09-24T00:00:00Z"}],
                                   "task:token-classification")
    assert ms[0].id == "hf-model:fastino/GLiNER2.5-Decide" and ms[0].meta["pipeline_tag"] == "token-classification"
    assert ms[0].signals["rank:task:token-classification"] == 1
    ps = huggingface.parse_papers([{"title": "Raven", "paper": {"id": "2609.00001", "upvotes": 501, "summary": "abs"}}],
                                  "2026-09-30")
    assert ps[0].id == "hf-paper:2609.00001" and ps[0].text == "abs" and ps[0].signals["upvotes"] == 501


def test_vendor_rule_select():
    names = vendor.services_from_claude_md(FINEPRINT_STACK) + ["Amazon Bedrock Guardrails", "TypeSafe Jev"]
    picked, missing, excluded = vendor.select(names, VENDORS)
    assert set(picked) == {"anthropic", "langfuse", "aws-bedrock"}, picked
    assert missing == ["TypeSafe Jev"], missing                     # 매핑이 없으면 「경로 없음」
    assert {e["why"] for e in excluded} == {"js", "data"}, excluded  # 일부러 뺀 것은 「제외」


def test_vendor_rule_not_vendor_and_dedupe():
    # 실측 (2026-10-02): 로컬 서빙 모델과 이 프로젝트 자신이 「경로 없음」으로 섞여 나왔고, 같은 줄이 두 repo에서 두 번 나왔다
    cfg = {**VENDORS, "not_vendor": [{"match": ["localhost", "로컬 전용"], "why": "local"},
                                     {"match": ["decision radar"], "why": "self"}]}
    names = ["`Intel/Qwen3.5-4B` — vLLM localhost:8000", "`qwen3.5-4b` — llama-server, 로컬 전용",
             "Decision Radar 제품", "TypeSafe Jev", "TypeSafe Jev"]
    picked, missing, excluded = vendor.select(names, cfg)
    assert missing == ["TypeSafe Jev"], missing
    assert [e["why"] for e in excluded] == ["local", "local", "self"], excluded
    assert all(e["kind"] == "not_vendor" for e in excluded)


def test_page_hash_ignores_build_ids():
    # 같은 본문인데 빌드 ID만 다른 두 페이지 — 원본 해시는 다르고 텍스트 해시는 같아야 한다 (probe 2026-10-02)
    a = b'<html><script>window.__BUILD__="a1"</script><h2>Sep 30</h2><p>Sonnet 5.5 released</p></html>'
    b = b'<html><script>window.__BUILD__="b2"</script><h2>Sep 30</h2><p>Sonnet 5.5 released</p></html>'
    assert a != b
    pa = vendor.parse_page(a, "anthropic", "https://x", 0)
    pb = vendor.parse_page(b, "anthropic", "https://x", 0)
    assert pa.meta["text_hash"] == pb.meta["text_hash"]
    assert pa.text == "Sep 30\nSonnet 5.5 released"     # 블록마다 한 줄 — 페이지는 줄 단위로 비교한다 (HYO-72)


def test_page_text_lines_and_untruncated():
    body = ("<ul><li>Added <b>batch</b>&nbsp;API</li>\n  <li>Deprecated  x</li></ul><p>" + "z" * 9000 + "</p>").encode()
    it = vendor.parse_page(body, "anthropic", "https://x", 0)
    assert it.text.split("\n")[:2] == ["Added batch API", "Deprecated x"], it.text[:60]
    assert len(it.to_dict()["text"]) == it.meta["text_chars"] > 9000      # 페이지는 TEXT_MAX에서 자르지 않는다
    assert html_to_text("<p>a</p><p>b</p>") == "a b"                       # 피드 본문은 지금처럼 한 줄


def test_vendor_markdown_page_kept_verbatim():
    md = b"# Changelog\n\n<h2 id=\"v072\">v0.7.2 (2026-09-26)</h2>\n\n* add `http2` extra\n"
    it = vendor.parse_page(md, "typesafe", "https://docs.typesafe.ai/sdk/python/changelog.md", 0, "markdown")
    assert "v0.7.2 (2026-09-26)" in it.text and it.text.startswith("# Changelog")   # 태그를 지우지 않는다
    assert it.meta["format"] == "markdown"


def test_vendor_rss_include_filter():
    rss = b"""<rss><channel>
      <item><title>Amazon Bedrock adds X</title><link>https://aws/1</link><guid>1</guid><description>d</description></item>
      <item><title>DynamoDB export</title><link>https://aws/2</link><guid>2</guid><description>d</description></item>
    </channel></rss>"""
    got = vendor.parse_feed(rss, "aws-bedrock", "https://feed", include="(?i)bedrock")
    assert [g.title for g in got] == ["Amazon Bedrock adds X"]


AWS_NOW = 1_800_000_000          # 목록 시험의 「지금」 (epoch)
AWS_FEED = {"kind": "aws_listing", "url": "https://aws.amazon.com/api/dirs/items/search?x=1",
            "fallback": "https://aws.amazon.com/rss/", "days": 15, "include": "(?i)bedrock"}


def aws_row(days_ago, slug, title="Amazon Bedrock adds X", body="<p>body <a href='https://docs.aws/x'>d</a></p>"):
    posted = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(AWS_NOW - days_ago * 86400))
    return {"item": {"additionalFields": {"headline": title, "headlineUrl": f"/about-aws/whats-new/2026/11/{slug}/",
                                          "postDateTime": posted, "postBody": body}}}


class PageFetcher:
    """주소 → (상태, 본문). 목록은 page 번호로, 그 밖은 주소 그대로 찾는다."""
    def __init__(self, pages, rss=None):
        self.pages, self.rss, self.urls, self.min_interval = pages, rss, [], {}

    def get(self, url, headers=None):
        self.urls.append(url)
        if "&page=" in url:
            p = self.pages(int(url.rsplit("=", 1)[1])) if callable(self.pages) else self.pages[int(url.rsplit("=", 1)[1])]
            return (200, json.dumps({"items": p}).encode()) if isinstance(p, list) else p
        return self.rss or (404, b"")


def aws_rss(*slugs):
    rows = "".join(f"<item><title>Amazon Bedrock {s}</title><link>https://aws.amazon.com/about-aws/whats-new/2026/11/{s}/</link>"
                   f"<guid>g-{s}</guid><description>d</description><pubDate>Tue, 24 Nov 2026 20:00:00 GMT</pubDate></item>" for s in slugs)
    return 200, f"<rss><channel>{rows}</channel></rss>".encode()


def run_listing(fetcher, feed=AWS_FEED):
    report = {"requests": 0, "failed": []}
    return vendor.fetch_listing(feed, "aws-bedrock", fetcher, AWS_NOW, report), report


def slugs(items):
    return [i.url.rstrip("/").rsplit("/", 1)[1] for i in items]


def test_aws_listing_pages_until_days():
    f = PageFetcher([[aws_row(1, "a"), aws_row(2, "db", title="DynamoDB export", body="d")],
                     [aws_row(2, "a2"), aws_row(14, "b"), aws_row(14, "b")],          # 장이 밀려 같은 주소가 두 번
                     [aws_row(14.5, "c"), aws_row(16, "old")],
                     [aws_row(17, "never")]])
    items, report = run_listing(f)
    assert slugs(items) == ["a", "a2", "b", "c"], slugs(items)                        # 15일 안 · include · 중복 없이
    assert report == {"requests": 3, "failed": []} and len(f.urls) == 3, (report, f.urls)   # 15일 전에 닿으면 멈추고 RSS는 안 부른다
    a = items[0]
    assert a.url == "https://aws.amazon.com/about-aws/whats-new/2026/11/a/" and a.id == f"vendor:aws-bedrock:{a.url}", a
    assert a.channels == ["vendor:aws-bedrock"] and a.meta == {"vendor": "aws-bedrock", "feed": AWS_FEED["url"]}, a
    assert a.text == "body d" and a.links == ["https://docs.aws/x"], a
    assert a.created_at == time.strftime("%a, %d %b %Y %H:%M:%S GMT", time.gmtime(AWS_NOW - 86400)), a.created_at   # RSS와 같은 모양


def test_aws_listing_end_of_list_is_complete():
    items, report = run_listing(PageFetcher([[aws_row(1, "a")], []]))
    assert slugs(items) == ["a"] and report["failed"] == [], report


def test_aws_listing_failure_falls_back_to_rss():
    bad_shape = (200, json.dumps({"items": [{"item": {}}]}).encode())
    cases = {"HTTP 오류": [[aws_row(1, "a")], (500, b"")], "JSON 아님": [[aws_row(1, "a")], (200, b"<html>")],
             "칸이 바뀜": [[aws_row(1, "a")], bad_shape], "최신순 아님": [[aws_row(1, "a")], [aws_row(9, "x"), aws_row(3, "y")]],
             "연결 실패": [[aws_row(1, "a")], (None, b"")]}                             # Fetcher는 연결이 끊기면 상태 None
    for name, pages in cases.items():
        items, report = run_listing(PageFetcher(pages, rss=aws_rss("a", "r")))
        assert slugs(items) == ["a", "r"], (name, slugs(items))                       # 목록에서 받은 것 + RSS에만 있는 것
        assert items[1].id == "vendor:aws-bedrock:g-r" and items[1].meta["feed"] == AWS_FEED["url"], (name, items[1])
        assert [x["url"] for x in report["failed"]] == [AWS_FEED["url"]] and report["requests"] == 3, (name, report)
    items, report = run_listing(PageFetcher([[]], rss=aws_rss("r")))                  # 첫 장부터 빔 = 고장
    assert slugs(items) == ["r"] and report["failed"][0]["status"] == "빈 목록", report
    for rss in ((503, b""), (200, b"not xml")):                                       # 둘 다 실패 — 둘 다 적고 죽지 않는다
        items, report = run_listing(PageFetcher([(500, b"")], rss=rss))
        assert items == [] and [x["url"] for x in report["failed"]] == [AWS_FEED["url"], AWS_FEED["fallback"]], report


def test_aws_listing_page_limit_is_a_failure():
    items, report = run_listing(PageFetcher(lambda n: [aws_row(1, f"p{n}")], rss=aws_rss("p0", "r")))
    assert len(items) == vendor.LISTING_PAGES + 1 and "닿지 않음" in report["failed"][0]["status"], report


def test_collect_reads_aws_listing_from_vendors_yaml():
    import yaml
    cfg = yaml.safe_load((Path(__file__).resolve().parents[1] / "vendors.yaml").read_text(encoding="utf-8"))
    feed = cfg["vendors"]["aws-bedrock"]["feeds"][0]
    assert feed["kind"] == "aws_listing" and feed["days"] >= 15 and feed["fallback"].endswith("/recent/feed/"), feed
    f = PageFetcher([[aws_row(1, "a"), aws_row(16, "old")]])
    items, report = vendor.collect(cfg, f, AWS_NOW, ["Amazon Bedrock"], {"aws-bedrock"})
    assert slugs(items) == ["a"] and f.urls == [feed["url"] + "&page=0"] and report["failed"] == [], (slugs(items), report)


def test_fetcher_min_interval():
    clock = [100.0]
    slept = []
    f = fetch.Fetcher(min_interval={"www.reddit.com": 61}, sleep=lambda s: (slept.append(s), clock.__setitem__(0, clock[0] + s)),
                      now=lambda: clock[0])
    f._wait("www.reddit.com")
    clock[0] += 5
    f._wait("www.reddit.com")
    assert slept and abs(slept[0] - 56) < 1e-6, slept


def test_fetcher_retries_429(monkeypatch=None):
    import io
    import urllib.error
    import urllib.request
    calls = []

    class Resp(io.BytesIO):
        status = 200
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def fake_urlopen(req, timeout=60):
        calls.append(req.full_url)
        if len(calls) == 1:
            raise urllib.error.HTTPError(req.full_url, 429, "Too Many", {"Retry-After": "1"}, io.BytesIO(b""))
        return Resp(b"ok")

    orig = urllib.request.urlopen
    urllib.request.urlopen = fake_urlopen
    try:
        f = fetch.Fetcher(sleep=lambda s: None)
        st, body = f.get("https://www.reddit.com/r/x/top.rss")
    finally:
        urllib.request.urlopen = orig
    assert st == 200 and body == b"ok" and len(calls) == 2
    assert f.log[-1][2] == 2          # 두 번째 시도에 성공했다고 기록


def test_fetcher_retries_dropped_connection():
    """HYO-313 — RemoteDisconnected · IncompleteRead는 urllib이 URLError로 감싸지 않는다. 2026-12-03 AWS 수집이
    재시도 없이 수집기째 죽었다(0건). 이제 다른 연결 오류처럼 재시도하고, 끝까지 실패하면 죽지 않고 (None, b"")."""
    import http.client
    import io
    import urllib.request

    class Resp(io.BytesIO):
        status = 200
        def __enter__(self): return self
        def __exit__(self, *a): return False

    class Short(Resp):
        def read(self, *a):
            raise http.client.IncompleteRead(b"par", 10)

    for first in (http.client.RemoteDisconnected("Remote end closed connection without response"), "short"):
        calls = []

        def fake_urlopen(req, timeout=60):
            calls.append(req.full_url)
            if len(calls) == 1:
                if first == "short":
                    return Short(b"")
                raise first
            return Resp(b"ok")

        orig = urllib.request.urlopen
        urllib.request.urlopen = fake_urlopen
        try:
            f = fetch.Fetcher(sleep=lambda s: None)
            st, body = f.get("https://aws.amazon.com/api/dirs/items/search")
        finally:
            urllib.request.urlopen = orig
        assert st == 200 and body == b"ok" and len(calls) == 2, (first, calls)

    def always_drop(req, timeout=60):
        raise http.client.RemoteDisconnected("gone")

    orig = urllib.request.urlopen
    urllib.request.urlopen = always_drop
    try:
        f = fetch.Fetcher(sleep=lambda s: None, retries=2)
        st, body = f.get("https://aws.amazon.com/x")
    finally:
        urllib.request.urlopen = orig
    assert st is None and body == b"" and f.log[-1] == ("https://aws.amazon.com/x", "error: RemoteDisconnected", 3), f.log


def test_extract_links_skips_source_pages():
    got = extract_links('<a href="https://news.ycombinator.com/item?id=1">c</a> https://arxiv.org/abs/2609.1.')
    assert got == ["https://arxiv.org/abs/2609.1"], got


def test_item_text_truncated():
    it = Item(id="x", source="hn", channels=[], title="t", url="u", text="a" * 9000)
    assert len(it.to_dict()["text"]) == 8000


# ---- 공식 보안 채널 (HYO-170 다) ---------------------------------------------

# W45 수집(2026-11-03 16:00 KST) 기준 — 창 8일 = 10/26 07:00Z 이후
SEC_NOW = time.mktime((2026, 11, 3, 7, 0, 0, 0, 0, 0)) - time.timezone
W44_NOW = time.mktime((2026, 10, 27, 7, 0, 0, 0, 0, 0)) - time.timezone     # Node.js 10/21 보안 릴리스가 든 주
SEC_CFG = {"window_days": 8, "runtimes": [
    {"name": "python", "label": "Python", "feed": "https://py.example/feed/", "strip_title": ["[Security-announce]"],
     "dependency": "python", "dependency_when": r"CPython|github\.com/python/cpython"},
    {"name": "nodejs", "label": "Node.js", "feed": "https://node.example/vulnerability.xml", "fetch_page": True, "dependency": "electron"}]}

# OSV 실제 응답 모양 (2026-11-04 api.osv.dev에서 확인 — 본문은 줄였다)
OSV_VULNS = {
    # LiteLLM 1.107.0 백도어: 3/24 발행(1.82.7 건) 기록에 10/29 1.107.0이 덧붙었다 — 발행일만 보면 놓친다
    "MAL-2026-2144": {"id": "MAL-2026-2144", "summary": "Malicious code in litellm (PyPI)", "aliases": ["PYSEC-2026-2"],
                      "details": "litellm 1.107.0, uploaded to PyPI on 2026-10-21, contains a credential stealer and a remote code execution backdoor.",
                      "published": "2026-03-24T11:15:14Z", "modified": "2026-10-29T14:30:33.719516315Z",
                      "affected": [{"package": {"name": "litellm", "ecosystem": "PyPI"}, "versions": ["1.82.7", "1.82.8", "1.107.0"]}],
                      "references": [{"type": "REPORT", "url": "https://github.com/BerriAI/litellm/issues/99999"}]},
    # 창 안 발행 GHSA + 같은 취약점의 PYSEC 별칭 → 하나로
    "GHSA-hhww-mrg2-969h": {"id": "GHSA-hhww-mrg2-969h", "summary": "LiteLLM vulnerable to reflected XSS in /sso/debug/callback",
                            "aliases": ["CVE-2026-1"], "details": "XSS", "published": "2026-10-27T15:31:56Z", "modified": "2026-10-27T15:47:24Z",
                            "affected": [{"package": {"name": "litellm", "ecosystem": "PyPI"},
                                          "ranges": [{"type": "ECOSYSTEM", "events": [{"introduced": "0"}, {"fixed": "1.107.1"}]}]}]},
    "PYSEC-2026-77": {"id": "PYSEC-2026-77", "summary": "", "aliases": ["CVE-2026-1", "GHSA-hhww-mrg2-969h"], "details": "XSS",
                      "published": "2026-10-28T00:00:00Z", "modified": "2026-10-28T00:00:00Z", "affected": []},
    # 옛 GHSA가 창 안에 다시 고쳐졌다 — 내용은 그대로라 뺀다
    "GHSA-8h5w-f6q9-wg35": {"id": "GHSA-8h5w-f6q9-wg35", "summary": "Langchain SQL Injection vulnerability", "aliases": [],
                            "published": "2023-10-21T00:00:00Z", "modified": "2026-10-27T00:00:00Z", "affected": []},
    "GHSA-8g5g-mxqh-grgj": {"id": "GHSA-8g5g-mxqh-grgj", "summary": "Vite: `server.fs.deny` bypassed with queries", "aliases": [],
                            "published": "2026-10-29T00:00:00Z", "modified": "2026-10-29T00:00:00Z", "affected": []},
}


class SecFetcher:
    """OSV querybatch(POST) · vulns(GET) · 런타임 피드 · 글 페이지. fail에 든 URL 조각은 실패로."""

    def __init__(self, fail=()):
        self.min_interval, self.posts, self.gets, self.fail = {}, [], [], set(fail)

    def post_json(self, url, payload, headers=None):
        self.posts.append(payload)
        versioned = any("version" in q for q in payload["queries"])
        if any(f in url for f in self.fail) or (versioned and "versioned" in self.fail):
            raise fetch.FetchError(url, 503, b"down")
        index = {("litellm", "PyPI"): ["MAL-2026-2144", "GHSA-hhww-mrg2-969h", "PYSEC-2026-77", "GHSA-old-outside"],
                 ("langchain", "PyPI"): ["GHSA-8h5w-f6q9-wg35"], ("vite", "npm"): ["GHSA-8g5g-mxqh-grgj"]}
        # 우리 버전으로 물으면 (OSV가 범위를 판정): litellm 1.80은 XSS(<1.107.1)에 해당 · 악성 1.107.0엔 아님 · vite 7.1.0은 6.x 공지에 아님
        affects = {("litellm", "PyPI", "1.80"): ["GHSA-hhww-mrg2-969h", "PYSEC-2026-77"]}
        res = []
        for q in payload["queries"]:
            if "version" in q:
                res.append({"vulns": [{"id": i, "modified": "x"} for i in affects.get((q["package"]["name"], q["package"]["ecosystem"], q["version"]), [])]})
                continue
            ids = index.get((q["package"]["name"], q["package"]["ecosystem"]), [])
            res.append({"vulns": [{"id": i, "modified": (OSV_VULNS.get(i) or {"modified": "2025-01-01T00:00:00Z"})["modified"]} for i in ids]})
        return {"results": res}

    def get_json(self, url, headers=None):
        self.gets.append(url)
        return OSV_VULNS[url.rsplit("/", 1)[1]]

    def get(self, url, headers=None):
        self.gets.append(url)
        if any(f in url for f in self.fail):
            return 503, b""
        if url == "https://py.example/feed/":
            return 200, PY_SEC_RSS
        if url == "https://node.example/vulnerability.xml":
            return 200, NODE_VULN_RSS
        if url.startswith("https://nodejs.org/en/blog/vulnerability/october-2026"):
            return 200, ("<html><body><h1>Security Releases</h1><p>Node.js Brotli decoder out-of-bounds write permits remote code "
                         "execution (CVE-2026-111497) - (high)</p></body></html>").encode()
        raise AssertionError(f"모르는 URL: {url}")


PY_SEC_RSS = b"""<?xml version="1.0" encoding="utf-8"?><rss version="2.0"><channel><title>security-announce</title>
<item><title>[Security-announce][CVE-2026-116566] socket.getaddrinfo() accepts embedded null bytes</title>
 <link>https://mail.python.org/archives/list/security-announce@python.org/message/HCHE62VYTPYI6WO/</link>
 <description>There is a MEDIUM severity vulnerability affecting CPython.</description>
 <pubDate>Thu, 29 Oct 2026 17:46:30 +0000</pubDate></item>
<item><title>[Security-announce][GHSA-6q48-6c7w-9gw2] CRITICAL security update for certifi</title>
 <link>https://mail.python.org/archives/list/security-announce@python.org/message/LSEJ6DOJPIHHNNR/</link>
 <description>certifi removes compromised intermediate certificates.</description>
 <pubDate>Tue, 27 Oct 2026 14:03:26 +0000</pubDate></item>
<item><title>[Security-announce][CVE-2026-115557] Distrust compromised intermediate certificates in ssl module</title>
 <link>https://mail.python.org/archives/list/security-announce@python.org/message/FNAJMZV6XQYLVPA/</link>
 <description>&lt;p&gt;Python has added a denylist for known compromised certificates to the "ssl" module.
 &lt;a href="https://github.com/python/cpython/issues/150001"&gt;issue&lt;/a&gt;&lt;/p&gt;</description>
 <pubDate>Sat, 24 Oct 2026 14:20:01 +0000</pubDate></item>
<item><title>[Security-announce][CVE-2026-19445] Use-after-free of a server-side SSLContext</title>
 <link>https://mail.python.org/archives/list/security-announce@python.org/message/QMQIUQB6WGGC3MI/</link>
 <description>affecting CPython</description><pubDate>Wed, 30 Sep 2026 16:10:08 +0000</pubDate></item>
</channel></rss>"""

NODE_VULN_RSS = b"""<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>Node.js Blog: Vulnerability Reports</title>
<item><title>Wednesday, October 21, 2026 Security Releases</title>
 <link>https://nodejs.org/en/blog/vulnerability/october-2026-security-releases</link><description></description>
 <pubDate>Wed, 21 Oct 2026 22:00:00 GMT</pubDate></item>
<item><title>Wednesday, July 29, 2026 Security Releases</title>
 <link>https://nodejs.org/en/blog/vulnerability/july-2026-security-releases</link>
 <pubDate>Wed, 29 Jul 2026 00:00:00 GMT</pubDate></item>
</channel></rss>"""


def _sec_stack(t, retired=()):
    root = Path(t) / "app"
    root.mkdir()
    (root / "requirements.txt").write_text("litellm>=1.80\nlangchain>=1.4\nmcp==2.2.0\n", encoding="utf-8")
    _write_pkg(root / "desktop", {"dependencies": {"electron": "45.0.0"}, "devDependencies": {"vite": "^7.1.0"}})
    tiers = Path(t) / "tiers.json"
    tiers.write_text(json.dumps({"version": 1, "technologies": {}, "overrides": {
        n: {"technology": n, "retired": "2026-11-04 기각"} for n in retired}}), encoding="utf-8")
    return {"app": root}, tiers


def test_security_osv_catches_litellm_backdoor_update():
    # 회귀 정답 (HYO-170): LiteLLM 1.107.0 백도어가 OSV에서 「악성 기록 수정」으로 잡힌다 — 발행일은 3/24라 발행일만 보면 놓친다
    import tempfile
    from collector.sources import security
    from pipeline import lanes
    with tempfile.TemporaryDirectory() as t:
        roots, tiers = _sec_stack(t)
        f = SecFetcher()
        items, rep = security.collect(SEC_CFG, f, SEC_NOW, roots, None, tiers)
    osv = {i.id: i for i in items if i.source == "osv"}
    assert set(osv) == {"osv:MAL-2026-2144@2026-10-29", "osv:GHSA-hhww-mrg2-969h", "osv:GHSA-8g5g-mxqh-grgj"}, sorted(osv)
    mal = osv["osv:MAL-2026-2144@2026-10-29"]
    assert mal.meta["dependency"] == "litellm" and mal.meta["ecosystem"] == "PyPI" and mal.meta["updated"] is True
    assert "1.107.0" in mal.text and mal.text.startswith("Updated 2026-10-29") and "security advisory MAL-2026-2144" in mal.title
    assert mal.url == "https://osv.dev/vulnerability/MAL-2026-2144" and mal.created_at.startswith("2026-10-29")
    assert osv["osv:GHSA-hhww-mrg2-969h"].meta["fixed"] == ["1.107.1"]
    assert osv["osv:GHSA-8g5g-mxqh-grgj"].meta["ecosystem"] == "npm"
    c = rep["osv"]
    assert (c["published"], c["malicious_updated"], c["old_modified_skipped"], c["alias_merged"]) == (2, 1, 1, 1), c
    assert not any("GHSA-old-outside" in u for u in f.gets)          # 창 밖에 수정된 것은 본문을 받지 않는다
    assert rep["packages"]["by_ecosystem"] == {"PyPI": 3, "npm": 2} and not rep["failed"], rep
    lane, why = lanes.classify(mal.to_dict())
    assert lane == "A" and why == ["security-advisory:litellm"], (lane, why)
    # 관문은 그 의존성 하나로만 본다 — 제목의 「Python SDK」 같은 낱말에 python이 붙지 않게 (gate.resolve_technologies)
    from pipeline.importance.gate import resolve_technologies
    assert resolve_technologies(mal.to_dict(), ["python", "litellm"]) == ["litellm"]
    # 우리 버전 해당 여부 (리뷰 2026-11-04, 사용자 나안) — 범위 하한(litellm>=1.80 → 1.80 · ^7.1.0 → 7.1.0)으로 다시 묻는다
    assert {i: x.meta["affects_ours"] for i, x in osv.items()} == {
        "osv:MAL-2026-2144@2026-10-29": False, "osv:GHSA-hhww-mrg2-969h": True, "osv:GHSA-8g5g-mxqh-grgj": False}
    assert osv["osv:GHSA-hhww-mrg2-969h"].meta["our_versions"] == ["1.80"] and "affected (1.80)" in osv["osv:GHSA-hhww-mrg2-969h"].text
    assert osv["osv:GHSA-8g5g-mxqh-grgj"].text.endswith("Our vite versions: 7.1.0 — not affected")
    assert c["affects_ours"] == {"yes": 1, "no": 2, "unknown": 0}, c


def test_security_affects_ours_unknown_when_versioned_query_fails():
    # 우리 버전으로 묻기가 죽으면 「모름」(None) — 관문은 detect로 보낸다 (안전 쪽). 「해당 없음」으로 지어내지 않는다
    import tempfile
    from collector.sources import security
    with tempfile.TemporaryDirectory() as t:
        roots, tiers = _sec_stack(t)
        items, rep = security.collect(SEC_CFG, SecFetcher(fail=("versioned",)), SEC_NOW, roots, None, tiers)
    osv = [i for i in items if i.source == "osv"]
    assert len(osv) == 3 and all(i.meta["affects_ours"] is None for i in osv), [i.meta.get("affects_ours") for i in osv]
    assert rep["osv"]["affects_ours"] == {"yes": 0, "no": 0, "unknown": 3} and rep["failed"], rep


def test_security_retired_technology_not_queried():
    import tempfile
    from collector.sources import security
    with tempfile.TemporaryDirectory() as t:
        roots, tiers = _sec_stack(t, retired=["LiteLLM"])
        f = SecFetcher()
        items, rep = security.collect(SEC_CFG, f, SEC_NOW, roots, None, tiers)
    asked = {q["package"]["name"] for p in f.posts for q in p["queries"]}
    assert "litellm" not in asked and rep["packages"]["retired_skipped"] == ["litellm"], (asked, rep["packages"])
    assert not any(i.meta.get("dependency") == "litellm" for i in items)
    # 등급 파일이 없으면 거르지 않고 묻고, 이유를 남긴다
    with tempfile.TemporaryDirectory() as t:
        roots, _ = _sec_stack(t)
        _, rep = security.collect(SEC_CFG, SecFetcher(), SEC_NOW, roots, None, Path(t) / "no-tiers.json")
    assert "tiers_note" in rep["packages"] and rep["packages"]["total"] == 5


def test_security_runtime_notices():
    # 회귀 정답 (HYO-170): Node.js 10월 보안 릴리스(Brotli RCE) · Python CPython 공지 — 레인 A 런타임 통로로
    import tempfile
    from collector.sources import security
    from pipeline import lanes
    with tempfile.TemporaryDirectory() as t:
        roots, tiers = _sec_stack(t)
        items, rep = security.collect(SEC_CFG, SecFetcher(), W44_NOW, roots, None, tiers)
    rt = {i.id: i for i in items if i.channels[0].startswith("runtime-security:")}
    node = rt["runtime-security:nodejs:october-2026-security-releases"]
    assert node.meta == {"kind": "advisory", "runtime": "nodejs", "dependency": "electron"}, node.meta
    assert "Brotli" in node.text and node.title == "Node.js security: Wednesday, October 21, 2026 Security Releases"
    assert node.created_at == "2026-10-21T22:00:00Z"
    py = rt["runtime-security:python:HCHE62VYTPYI6WO"]
    assert py.meta.get("dependency") == "python" and py.title.startswith("Python security: [CVE-2026-116566]")
    cert = rt["runtime-security:python:LSEJ6DOJPIHHNNR"]
    assert "dependency" not in cert.meta              # CPython이 아니다 — 관문이 제목 이름(certifi)으로 찾는다
    ssl = rt["runtime-security:python:FNAJMZV6XQYLVPA"]   # 「CPython」 낱말 없이 python/cpython 링크만 있는 CPython 공지 (리뷰 11/4)
    assert ssl.meta.get("dependency") == "python" and ssl.title.startswith("Python security: "), (ssl.meta, ssl.title)
    from pipeline.importance.gate import resolve_technologies
    assert resolve_technologies(cert.to_dict(), ["python", "certifi"]) == ["certifi"]
    assert resolve_technologies(py.to_dict(), ["python", "certifi"]) == ["python"]
    assert resolve_technologies(node.to_dict(), ["python", "electron", "node.js"]) == ["electron"]
    assert len(rt) == 4 and rep["runtimes"] == {"python": {"entries": 4, "in_window": 3}, "nodejs": {"entries": 2, "in_window": 1}}
    assert lanes.classify(node.to_dict()) == ("A", ["runtime-security:nodejs"]), lanes.classify(node.to_dict())


def test_security_dead_sources_recorded_and_others_continue():
    import tempfile
    from collector.sources import security
    with tempfile.TemporaryDirectory() as t:
        roots, tiers = _sec_stack(t)
        items, rep = security.collect(SEC_CFG, SecFetcher(fail=("querybatch", "py.example")), W44_NOW, roots, None, tiers)
    chans = {x["channel"] for x in rep["failed"]}
    assert chans == {"security-advisories", "runtime-security:python"}, rep["failed"]
    assert [i.source for i in items] == ["nodejs"]        # 죽은 출처는 기록만 하고 Node.js 공지는 그대로 받는다


def test_fetcher_post_json():
    import io
    import urllib.request
    seen = []

    class Resp(io.BytesIO):
        status = 200
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def fake_urlopen(req, timeout=60):
        seen.append((req.get_method(), req.data, req.headers.get("Content-type")))
        return Resp(b'{"results": []}')

    orig = urllib.request.urlopen
    urllib.request.urlopen = fake_urlopen
    try:
        f = fetch.Fetcher(sleep=lambda s: None)
        assert f.post_json("https://api.osv.dev/v1/querybatch", {"queries": []}) == {"results": []}
    finally:
        urllib.request.urlopen = orig
    assert seen == [("POST", b'{"queries": []}', "application/json")], seen
    assert f.log == [("https://api.osv.dev/v1/querybatch", 200, 1)]


class _EnvPatch:
    """환경 변수 몇 칸을 바꿨다가 되돌린다 (None = 지움)."""
    def __init__(self, **kv):
        self.kv = kv
        self.saved = {}

    def __enter__(self):
        import os
        for k, v in self.kv.items():
            self.saved[k] = os.environ.get(k)
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        return self

    def __exit__(self, *a):
        import os
        for k, v in self.saved.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)


def _fake_gh(token, calls):
    """subprocess.run 대역 — `gh auth token`이면 token을 돌려주고 호출을 센다."""
    import subprocess

    def run(cmd, **kw):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0 if token else 1, stdout=(token + "\n") if token else "", stderr="")
    return run


def _auth_with(env, gh_token, dotenv=None):
    """토큰 정하기를 한 번 돌린다 → (토큰, 출처, gh 호출 수, stderr 글). dotenv = 레포 `.env`의 GITHUB_TOKEN 대역 (기본 없음 — 개발 기기의 진짜 .env를 안 본다)."""
    import contextlib
    import io
    calls, err = [], io.StringIO()
    orig, orig_env = github.subprocess.run, github.envfile.env_value
    github.subprocess.run = _fake_gh(gh_token, calls)
    github.envfile.env_value = lambda key: dotenv if key == "GITHUB_TOKEN" else None
    github._AUTH["source"] = None
    try:
        with _EnvPatch(**env), contextlib.redirect_stderr(err):
            tok, src = github.token_with_source()
    finally:
        github.subprocess.run, github.envfile.env_value = orig, orig_env
    return tok, src, len(calls), err.getvalue()


def test_github_auth_env_wins_without_calling_gh():
    tok, src, n, err = _auth_with({"GITHUB_TOKEN": "env-tok", "RADAR_GH_TOKEN_FALLBACK": None}, "gh-tok")
    assert (tok, src, n, err) == ("env-tok", "env", 0, ""), (tok, src, n, err)
    assert github.auth_source() == "env"


def test_github_auth_gh_fallback_is_announced_and_recorded():
    # 예약 수집(맥 launchd)이 지금 쓰는 길 — GITHUB_TOKEN 없이 gh 로그인으로 동작해야 한다
    tok, src, n, err = _auth_with({"GITHUB_TOKEN": None, "RADAR_GH_TOKEN_FALLBACK": None}, "gh-tok")
    assert (tok, src, n) == ("gh-tok", "gh", 1), (tok, src, n)
    assert "gh auth token" in err and "RADAR_GH_TOKEN_FALLBACK=0" in err and "gh-tok" not in err   # 알리되 토큰은 찍지 않는다
    assert github.auth_source() == "gh"


def test_github_auth_optout_never_calls_gh():
    for val in ("0", "off", "false"):
        tok, src, n, err = _auth_with({"GITHUB_TOKEN": None, "RADAR_GH_TOKEN_FALLBACK": val}, "gh-tok")
        assert (tok, src, n) == (None, "none", 0) and "GitHub 토큰이 없다" in err, (val, tok, src, n, err)
    tok, src, _, _ = _auth_with({"GITHUB_TOKEN": "env-tok", "RADAR_GH_TOKEN_FALLBACK": "0"}, "gh-tok")
    assert (tok, src) == ("env-tok", "env")                 # 끄는 것은 gh 대체 경로뿐 — 환경 변수 토큰은 그대로


def test_github_auth_none_when_gh_missing_or_logged_out():
    assert _auth_with({"GITHUB_TOKEN": None, "RADAR_GH_TOKEN_FALLBACK": None}, "")[:2] == (None, "none")


def test_github_api_headers_follow_auth_source():
    orig, orig_env = github.subprocess.run, github.envfile.env_value
    github.subprocess.run = _fake_gh("gh-tok", [])
    github.envfile.env_value = lambda key: None
    try:
        with _EnvPatch(GITHUB_TOKEN=None, RADAR_GH_TOKEN_FALLBACK=None):
            headers, auth = github.api_headers_with_auth()
        assert auth == "gh" and headers["Authorization"] == "Bearer gh-tok"
        with _EnvPatch(GITHUB_TOKEN=None, RADAR_GH_TOKEN_FALLBACK="0"):
            headers, auth = github.api_headers_with_auth()
        assert auth == "none" and "Authorization" not in headers
    finally:
        github.subprocess.run, github.envfile.env_value = orig, orig_env


def test_github_auth_order_environ_then_dotenv_then_gh():
    # HYO-278: README가 말하는 `.env`의 GITHUB_TOKEN을 읽는다. 순서는 os.environ > .env > gh > 없음
    tok, src, n, err = _auth_with({"GITHUB_TOKEN": "env-tok", "RADAR_GH_TOKEN_FALLBACK": None}, "gh-tok", dotenv="file-tok")
    assert (tok, src, n, err) == ("env-tok", "env", 0, ""), (tok, src, n, err)
    tok, src, n, err = _auth_with({"GITHUB_TOKEN": None, "RADAR_GH_TOKEN_FALLBACK": None}, "gh-tok", dotenv="file-tok")
    assert (tok, src, n, err) == ("file-tok", "dotenv", 0, ""), (tok, src, n, err)     # .env가 gh보다 앞 — gh를 부르지도 않는다
    assert github.auth_source() == "dotenv"
    tok, src, n, err = _auth_with({"GITHUB_TOKEN": None, "RADAR_GH_TOKEN_FALLBACK": None}, "gh-tok", dotenv=None)
    assert (tok, src, n) == ("gh-tok", "gh", 1)                                         # .env에 없으면 예전 그대로 gh (맥 예약의 현재 경로)
    tok, src, n, err = _auth_with({"GITHUB_TOKEN": None, "RADAR_GH_TOKEN_FALLBACK": "0"}, "gh-tok", dotenv="file-tok")
    assert (tok, src, n) == ("file-tok", "dotenv", 0)                                   # gh 금지여도 .env 토큰은 쓴다 (내 gh 로그인이 아니다)


def test_github_auth_never_prints_token_values():
    for kw in ({"env": {"GITHUB_TOKEN": "SECRET-ENV"}, "gh": "SECRET-GH", "dotenv": "SECRET-FILE"},
               {"env": {"GITHUB_TOKEN": None}, "gh": "SECRET-GH", "dotenv": "SECRET-FILE"},
               {"env": {"GITHUB_TOKEN": None}, "gh": "SECRET-GH", "dotenv": None},
               {"env": {"GITHUB_TOKEN": None, "RADAR_GH_TOKEN_FALLBACK": "0"}, "gh": "SECRET-GH", "dotenv": None}):
        _, _, _, err = _auth_with(kw["env"], kw["gh"], kw["dotenv"])
        assert "SECRET" not in err, err


def test_github_auth_none_prints_one_clear_notice_once():
    import contextlib
    import io
    tok, src, n, err = _auth_with({"GITHUB_TOKEN": None, "RADAR_GH_TOKEN_FALLBACK": None}, "")
    assert (tok, src, n) == (None, "none", 1)
    assert err.count("\n") == 1 and "GitHub 토큰이 없다" in err and "분당 약 10회" in err and "GITHUB_TOKEN" in err, err
    # 같은 실행 안에서 또 물어도 다시 알리지 않는다 (_AUTH가 이미 none)
    orig, orig_env, buf = github.subprocess.run, github.envfile.env_value, io.StringIO()
    github.subprocess.run, github.envfile.env_value = _fake_gh("", []), (lambda key: None)
    try:
        with _EnvPatch(GITHUB_TOKEN=None, RADAR_GH_TOKEN_FALLBACK=None), contextlib.redirect_stderr(buf):
            github.token_with_source()
    finally:
        github.subprocess.run, github.envfile.env_value = orig, orig_env
    assert buf.getvalue() == "", buf.getvalue()
    # 토큰이 있으면 이 알림은 없다
    assert "GitHub 토큰이 없다" not in _auth_with({"GITHUB_TOKEN": "t"}, "")[3]


def test_envfile_reads_dotenv_and_health_shares_it():
    import os
    import tempfile
    from collector import envfile, health
    with tempfile.TemporaryDirectory() as t:
        f = Path(t) / "dot.env"
        f.write_text("# 주석\nOTHER=1\nGITHUB_TOKEN=\"quoted-tok\"\nexport LINEAR_API_KEY='lin-key'\n", encoding="utf-8")
        with _EnvPatch(RADAR_ENV_FILE=str(f), GITHUB_TOKEN=None, LINEAR_API_KEY=None):
            assert envfile.env_value("GITHUB_TOKEN") == "quoted-tok"
            assert envfile.env_value("LINEAR_API_KEY") == "lin-key"           # export 접두어도 읽는다
            assert health.env_value("GITHUB_TOKEN") == "quoted-tok"            # 건강 알림이 쓰던 것과 같은 구현
            assert "GITHUB_TOKEN" not in os.environ                            # os.environ에 넣지 않는다
        with _EnvPatch(RADAR_ENV_FILE=str(f), GITHUB_TOKEN="from-environ"):
            assert envfile.env_value("GITHUB_TOKEN") == "from-environ"         # os.environ이 먼저


def test_github_releases_without_claude_md_table_read_pypi_deps_from_manifests():
    # HYO-278: 표가 없는 대상(처음 쓰는 사람)은 requirements · pyproject에서 PyPI 의존성을 읽는다
    import tempfile
    for md in ({}, {"me/app": "# 내 프로젝트\n\n표가 없다\n"}):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            (root / "requirements.txt").write_text("fastapi==0.110\nrequests>=2  # http\n-r other.txt\n", encoding="utf-8")
            (root / "requirements-dev.txt").write_text("pytest\n", encoding="utf-8")
            (root / "pyproject.toml").write_text('[project]\nname="x"\ndependencies=["pydantic>=2"]\n', encoding="utf-8")
            queried = []

            class F:
                def get(self, url):
                    queried.append(url.rsplit("/", 2)[-2])
                    return 200, json.dumps({"info": {"project_urls": {"Source": "https://github.com/acme/" + queried[-1]}}}).encode()
                def get_json(self, url, headers=None):
                    return []
            rep = {"requests": 0, "failed": []}
            github.releases({}, F(), md, rep, 0, {}, {"me/app": root})
            d = rep["dependencies"]
            assert sorted(queried) == ["fastapi", "pydantic", "pytest", "requests"], queried
            assert d["by_ecosystem"] == {"pypi": 4} and d["pypi_from_manifests"] == ["me/app"], d


def test_github_releases_with_claude_md_table_ignore_manifests_exactly_as_before():
    # 표가 있는 대상은 예전 그대로 — requirements에 더 있어도 조회 목록이 표에서만 나온다 (주인의 수집 입력이 안 바뀐다)
    import tempfile
    with tempfile.TemporaryDirectory() as t:
        root = Path(t)
        (root / "requirements.txt").write_text("fastapi==0.110\nuvicorn\nPyYAML\n", encoding="utf-8")
        _write_pkg(root, {"dependencies": {"react": "19"}})
        seen = []

        class F:
            def get(self, url):
                seen.append(url)
                return 200, json.dumps({"repository": "github:acme/x", "info": {}}).encode()
            def get_json(self, url, headers=None):
                return []
        rep = {"requests": 0, "failed": []}
        github.releases({}, F(), {"me/app": DESKTOP_STACK}, rep, 0, {}, {"me/app": root})
        pypi = [u.rsplit("/", 2)[-2] for u in seen if "pypi.org" in u]
        assert pypi == github.dependencies_from_claude_md(DESKTOP_STACK) == ["PyYAML", "litellm"], pypi
        d = rep["dependencies"]
        assert d["pypi_from_manifests"] == [] and d["by_ecosystem"] == {"pypi": 2, "npm": 1}, d
        # 표에 npm 행만 있어도 「표가 있다」 — 그 대상의 requirements는 읽지 않는다 (감시 범위를 표가 정한다)
        only_npm = "### 의존성 → component\n\n| 의존성 | component |\n|---|---|\n| React 19 (npm, `package.json`) | web |\n"
        assert github.has_dependency_table(only_npm) and not github.has_dependency_table("# 표 없음") and not github.has_dependency_table(None)


def test_user_agent_is_generic_and_overridable():
    with _EnvPatch(RADAR_USER_AGENT=None):
        assert fetch.user_agent() == "decision-radar-collector/0.1"
        assert "hyos0415" not in fetch.user_agent() and "github.com" not in fetch.user_agent()
    with _EnvPatch(RADAR_USER_AGENT="my-radar/2 (me@example.org)"):
        assert fetch.user_agent() == "my-radar/2 (me@example.org)"
    with _EnvPatch(RADAR_USER_AGENT="  "):
        assert fetch.user_agent() == fetch.DEFAULT_UA          # 빈 값은 기본으로


def test_user_agent_goes_out_on_the_request():
    import io
    import urllib.request
    seen = []

    class Resp(io.BytesIO):
        status = 200
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def fake_urlopen(req, timeout=60):
        seen.append(req.get_header("User-agent"))
        return Resp(b"ok")

    orig = urllib.request.urlopen
    urllib.request.urlopen = fake_urlopen
    try:
        f = fetch.Fetcher(sleep=lambda s: None)
        with _EnvPatch(RADAR_USER_AGENT=None):
            f.get("https://example.org/a")
        with _EnvPatch(RADAR_USER_AGENT="x/1 (a@b.c)"):
            f.get("https://example.org/b")
    finally:
        urllib.request.urlopen = orig
    assert seen == ["decision-radar-collector/0.1", "x/1 (a@b.c)"], seen


def main():
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"PASS {name}")
        except Exception:  # noqa: BLE001 — 예외는 전부 실패로 센다
            failed += 1
            print(f"FAIL {name}\n{traceback.format_exc()}")
    print(f"\n{len(tests) - failed}/{len(tests)} 통과")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
