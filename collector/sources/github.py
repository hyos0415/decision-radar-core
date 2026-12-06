"""GitHub (doc-pipeline §4-3). 신규 repo 두 통로 + 오래됐는데 지금 뜨는 것(통로 ③ 스타 급증) + 스택 의존성의 릴리스(조회).

repo 자체가 1차 출처라 2단계 검증이 거의 공짜다. topic·언어·키워드로 미리 자르지 않는다.
토큰: GITHUB_TOKEN 환경 변수 → 레포 `.env`의 GITHUB_TOKEN(HYO-278) → `gh auth token`(쓰면 한 줄 알리고 run.json에 남긴다 — RADAR_GH_TOKEN_FALLBACK=0으로 금지, HYO-271) → 없음(한 줄 알림).
"""
import json
import os
import re
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

from .. import envfile, feeds, stack
from ..item import Item, extract_links

API = "https://api.github.com"
_GH_REPO = re.compile(r"github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)")


_AUTH = {"source": None}   # 마지막으로 토큰을 정한 방법 — "env" | "dotenv" | "gh" | "none". run.json의 github.auth가 읽는다 (HYO-271)


def gh_fallback_allowed():
    """`gh auth token`(내 gh 로그인)을 빌려 써도 되나 — RADAR_GH_TOKEN_FALLBACK=0 · off · false · no면 금지."""
    return os.environ.get("RADAR_GH_TOKEN_FALLBACK", "1").strip().lower() not in ("0", "off", "false", "no")


def token_with_source():
    """(토큰, 출처). 출처: env(환경 변수 GITHUB_TOKEN) · dotenv(레포 `.env`의 GITHUB_TOKEN) · gh(gh auth token 대체 경로) · none.
    찾는 순서가 이 순서다. gh를 쓰거나 아무 토큰도 없으면 한 줄 알린다 — 조용히 내 로그인을 쓰지도, 한도 작은 채로 돌지도 않는다."""
    t = os.environ.get("GITHUB_TOKEN")
    if t:
        _AUTH["source"] = "env"
        return t, "env"
    t = envfile.env_value("GITHUB_TOKEN")        # 예약(launchd)은 셸 환경 변수를 주지 않는다 — README가 말하는 `.env`를 여기서 읽는다 (HYO-278)
    if t:
        _AUTH["source"] = "dotenv"
        return t, "dotenv"
    if gh_fallback_allowed():
        try:
            p = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=10)
            t = p.stdout.strip()
        except (OSError, subprocess.TimeoutExpired):
            t = ""
        if t:
            if _AUTH["source"] != "gh":
                print("알림: GITHUB_TOKEN이 없어 gh 로그인(`gh auth token`)의 토큰으로 GitHub API를 부른다 — "
                      "막으려면 RADAR_GH_TOKEN_FALLBACK=0, 전용 토큰은 GITHUB_TOKEN", file=sys.stderr, flush=True)
            _AUTH["source"] = "gh"
            return t, "gh"
    if _AUTH["source"] != "none":
        where = "GITHUB_TOKEN · .env · gh 로그인 모두" if gh_fallback_allowed() else "GITHUB_TOKEN · .env 둘 다 — gh 로그인은 RADAR_GH_TOKEN_FALLBACK로 껐다"
        print(f"알림: GitHub 토큰이 없다({where}) — 인증 없는 GitHub API는 한도가 작다(시간당 60회, 검색은 분당 약 10회). "
              "저장소 검색과 릴리스 조회 대부분이 실패해 소식이 거의 안 모인다. `.env`에 GITHUB_TOKEN을 넣는 것을 권한다", file=sys.stderr, flush=True)
    _AUTH["source"] = "none"
    return None, "none"


def token():
    return token_with_source()[0]


def auth_source():
    """이번 실행에서 토큰을 정한 방법 — 아직 아무도 토큰을 찾지 않았으면 "unused"."""
    return _AUTH["source"] or "unused"


def day(now, days_ago):
    return time.strftime("%Y-%m-%d", time.gmtime(now - days_ago * 86400))


def queries(cfg, now):
    n = cfg["new_repos"]
    yield "new-repos", f"created:>{day(now, n['created_within_days'])} stars:>={n['min_stars']}"
    s = cfg["slow_growers"]
    yield ("slow-growers",
           f"created:{day(now, s['created_from_days'])}..{day(now, s['created_to_days'])} stars:>={s['min_stars']}")


def parse_repos(items_json, channel):
    out = []
    for r in items_json:
        out.append(Item(
            id=f"github:{r['full_name'].lower()}", source="github", channels=[channel], title=r["full_name"],
            url=r["html_url"], created_at=r.get("created_at") or "", text=r.get("description") or "",
            signals={"stars": r.get("stargazers_count"), "forks": r.get("forks_count")},
            links=[r["homepage"]] if r.get("homepage") else [],
            meta={"language": r.get("language"), "topics": r.get("topics") or [], "pushed_at": r.get("pushed_at"),
                  "license": (r.get("license") or {}).get("spdx_id")}))
    return out


def search(cfg, fetcher, q, channel, report, headers):
    items, page = [], 1
    while True:
        url = f"{API}/search/repositories?" + urllib.parse.urlencode(
            {"q": q, "sort": "stars", "order": "desc", "per_page": 100, "page": page})
        report["requests"] += 1
        try:
            d = fetcher.get_json(url, headers)
        except Exception as e:  # noqa: BLE001
            report["failed"].append({"channel": channel, "error": str(e)[:200]})
            return items
        items += parse_repos(d.get("items", []), channel)
        if page * 100 >= min(d.get("total_count", 0), 1000):
            report.setdefault("totals", {})[channel] = d.get("total_count")
            return items
        page += 1


# ---- 통로 ③ 스타 급증 (HYO-47) ----------------------------------------------
# stargazers 목록(starred_at)은 2026-06-30부터 admin · collaborator 전용이다 — 남의 repo는 REST 404 · GraphQL 빈 목록.
# 대신 stargazers/history가 주별 묶음(`week` 주 시작 unix · `total` · `days` 일요일부터 7일)을 최신 주부터 준다 (repo당 1콜).

def star_surge_query(cfg, now, topic):
    return (f"topic:{topic} stars:>={cfg['min_stars']} created:<{day(now, cfg['older_than_days'])} "
            f"pushed:>{day(now, cfg['pushed_within_days'])}")


def daily_counts(history):
    """history 응답 → {YYYY-MM-DD(UTC): 그날 스타 수}."""
    out = {}
    for w in history or []:
        for i, n in enumerate(w.get("days") or []):
            out[time.strftime("%Y-%m-%d", time.gmtime(w["week"] + i * 86400))] = n
    return out


def surge_stats(history, now):
    """→ {"stars_7d", "stars_30d", "base_week", "surge_ratio"}. 오늘은 덜 찼으니 어제까지만 센다.
    기준선 = 그 앞 4주(8~35일 전)의 주평균. 기준선이 0이면 ratio는 None (새로 뜬 것은 ①·②의 몫)."""
    d = daily_counts(history)
    ago = lambda a, b: sum(d.get(day(now, k), 0) for k in range(a, b + 1))   # noqa: E731
    s7, s30 = ago(1, 7), ago(1, 30)
    base = ago(8, 35) / 4
    return {"stars_7d": s7, "stars_30d": s30, "base_week": round(base, 1),
            "surge_ratio": round(s7 / base, 2) if base else None}


def surge_kind(stats, cfg):
    """남길지 — "surge"(급증) · "steady"(꾸준히 큼) · None."""
    r = stats.get("surge_ratio")
    if r is not None and r >= cfg["surge_ratio"] and stats["stars_7d"] >= cfg["surge_min_week"]:
        return "surge"
    if stats["stars_30d"] >= cfg["steady_min_30d"]:
        return "steady"
    return None


def snapshot_repo_path(env=None):
    """radar-snapshots 위치 — weekly.py와 같다 (RADAR_SNAPSHOT_REPO 또는 형제 폴더)."""
    env = os.environ if env is None else env
    return Path(env.get("RADAR_SNAPSHOT_REPO") or Path(__file__).resolve().parents[2].parent / "radar-snapshots")


def load_prev_counts(repo):
    """직전에 얼린 주차의 run.json에서 지난 스타 수 → ({full_name(소문자): stargazers_count} | None, 주차 | None, 이유).
    얼린 주 폴더의 `runs/*.json`(수집 보고서 사본, snapshot.write가 얼린다) 중 star_surge.counts가 있는 가장 최근 것.
    못 찾거나 읽을 수 없으면 (None, None, 이유) — 부르는 쪽이 전부 조회로 돌아간다."""
    repo = Path(repo)
    try:
        weeks = sorted(p.name for p in repo.iterdir() if p.is_dir() and re.match(r"^\d{4}-W\d{2}$", p.name))
    except OSError:
        return None, None, "snapshot_repo_missing"
    for week in reversed(weeks):
        best = None
        for f in sorted((repo / week / "runs").glob("*.json")):
            try:
                run = json.loads(f.read_text(encoding="utf-8"))
                counts = run["sources"]["github"]["star_surge"]["counts"]
            except (OSError, ValueError, KeyError, TypeError):
                continue
            if isinstance(counts, dict) and counts and (best is None or run.get("started", "") > best[0]):
                best = (run.get("started", ""), counts)
        if best:
            return best[1], week, None
    return None, None, "no_prev_counts" if weeks else "no_frozen_week"


def star_surge(cfg, fetcher, now, report, headers, prev=None):
    """prev = {"counts": {full_name(소문자): 지난주 stargazers_count}, "week": 주차} | None.
    이번 − 지난주 저장값이 surge_min_week 미만이면 history를 부르지 않는다 (HYO-267). 저장값이 없는 repo는 부른다."""
    cands = {}
    for topic in cfg.get("topics") or []:
        url = f"{API}/search/repositories?" + urllib.parse.urlencode(
            {"q": star_surge_query(cfg, now, topic), "sort": "updated", "order": "desc", "per_page": 100})
        report["requests"] += 1
        try:
            d = fetcher.get_json(url, headers)
        except Exception as e:  # noqa: BLE001
            report["failed"].append({"channel": "star-surge", "topic": topic, "error": str(e)[:200]})
            continue
        for r in d.get("items", []):
            cands.setdefault(r["full_name"].lower(), r)
    prev_counts = (prev or {}).get("counts") or {}
    floor = cfg["surge_min_week"]
    host = "api.github.com"
    search_gap = fetcher.min_interval.get(host)
    fetcher.min_interval[host] = cfg.get("history_interval_s", 0.8)
    kept, failed, skipped = [], 0, 0
    try:
        for key, r in cands.items():
            before = prev_counts.get(key)
            if before is not None and r.get("stargazers_count") is not None and r["stargazers_count"] - before < floor:
                skipped += 1
                continue
            report["requests"] += 1
            try:
                hist = fetcher.get_json(f"{API}/repos/{r['full_name']}/stargazers/history?per_page=6", headers)
            except Exception as e:  # noqa: BLE001
                failed += 1
                if failed <= 5:   # 같은 고장이 1,000줄 쌓이지 않게
                    report["failed"].append({"channel": "star-surge", "repo": r["full_name"], "error": str(e)[:200]})
                continue
            stats = surge_stats(hist, now)
            kind = surge_kind(stats, cfg)
            if not kind:
                continue
            it = parse_repos([r], "star-surge")[0]
            it.signals.update(stats)
            it.meta["surge"] = kind
            kept.append(it)
    finally:
        if search_gap is None:
            fetcher.min_interval.pop(host, None)
        else:
            fetcher.min_interval[host] = search_gap
    report["star_surge"] = {"candidates": len(cands), "kept": len(kept), "history_failed": failed,
                            "surge": sum(i.meta["surge"] == "surge" for i in kept),
                            "skipped_by_delta": skipped, "delta_base_week": (prev or {}).get("week"),
                            # 다음 주가 읽는다 — 후보 전부의 지금 스타 수 (얼린 runs/에 그대로 따라간다)
                            "counts": {k: r["stargazers_count"] for k, r in cands.items() if r.get("stargazers_count") is not None}}
    return kept


# ---- 스택 의존성의 릴리스 ---------------------------------------------------

_DEP_ROW = re.compile(r"^\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*$")


_NPM_NOTE = re.compile(r"\(\s*npm\b", re.I)


def names_from_cell(cell):
    """표 첫 칸 → 이름들. 괄호 설명·백틱 코드를 먼저 지우고(그 안의 `·`로 쪼개지지 않게) `·` `,` ` + `로 나눈 뒤
    조각마다 첫 단어만 — 버전(`Electron 39`)·설명(`Pretendard 글꼴`)을 뗀다 (HYO-122 ⑥)."""
    cell = re.sub(r"\(.*?\)", "", cell)
    cell = re.sub(r"`[^`]*`", "", cell)
    out = []
    for part in re.split(r"[·,]|\s\+\s", cell):
        name = part.strip().split(" ")[0].strip()
        if name and name not in out:
            out.append(name)
    return out


def dependency_rows_from_claude_md(text):
    """대상 repo CLAUDE.md 「의존성 → component」 표의 행 → [{"cell", "component", "names", "npm"}].
    수집기(dependencies_from_claude_md) · 관문(등급 질의, pipeline/importance/cli.py) · 레인 표시(pipeline/lanes.py)가 같이 쓴다 —
    이름 뽑는 규칙이 셋으로 갈라지지 않게. npm: 첫 칸에 `(npm, ...)` 괄호 설명이 있다 — 그 의존성은 package.json에서 직접 읽는다."""
    rows, in_table = [], False
    for line in text.splitlines():
        if line.startswith("### "):
            in_table = "의존성" in line
            continue
        if not in_table:
            continue
        m = _DEP_ROW.match(line.strip())
        if not m or set(m.group(1)) <= set("-: ") or m.group(1).startswith("의존성"):
            continue
        rows.append({"cell": m.group(1), "component": m.group(2), "names": names_from_cell(m.group(1)),
                     "npm": bool(_NPM_NOTE.search(m.group(1)))})   # 괄호를 지우기 전에 판정
    return rows


def dependencies_from_claude_md(text, skipped=None):
    """대상 repo CLAUDE.md의 「의존성 → component」 표에서 의존성 이름을 뽑는다.

    첫 칸에 `(npm, ...)` 괄호 설명이 있는 행은 건너뛴다 — 그 의존성은 package.json에서 직접 읽는다.
    건너뛴 행은 skipped 리스트(주어지면)에 쌓는다.
    """
    names = []
    for row in dependency_rows_from_claude_md(text):
        if row["npm"]:
            if skipped is not None:
                skipped.append(row["cell"])
            continue
        for name in row["names"]:
            if name not in names:
                names.append(name)
    return names


def dependencies_from_package_json(root, exclude=()):
    """root의 package.json들(git 추적 파일 − exclude)의 dependencies + devDependencies 이름 (수집은 넓게 — 거르는 건 뒷 단계)."""
    names = []
    for e in stack.package_json_entries(root, exclude):
        if e["name"] not in names:
            names.append(e["name"])
    return names


def has_dependency_table(text):
    """CLAUDE.md에 「의존성 → component」 표(행이 하나라도)가 있나. 있으면 그 표가 이 대상의 감시 목록이다."""
    return bool(dependency_rows_from_claude_md(text or ""))


def pypi_dependencies_from_manifests(root, exclude=()):
    """root의 requirements*.txt · pyproject.toml(git 추적 파일 − exclude)의 PyPI 의존성 이름 (HYO-278).
    CLAUDE.md 표가 없는 대상(처음 쓰는 사람의 프로젝트)이 PyPI 릴리스 조회를 0건으로 받지 않게 하는 대체 경로다.
    읽는 규칙은 관문의 pipeline/importance/signals.py와 같다 — 파싱을 두 벌 두지 않는다. 읽다 깨지면 그 대상은 빈 목록."""
    from pipeline.importance import signals
    try:
        found = signals.read_python_manifests(root, exclude)
    except (OSError, ValueError):       # tomllib 오류는 ValueError(TOMLDecodeError)
        return []
    return [e["name"] for e in found.values()]


# project_urls에는 후원(github.com/sponsors/…)·문서 링크도 섞여 있다 (2026-10-02 실측: pydantic·uvicorn이 sponsors로 잡힘)
_NOT_OWNER = {"sponsors", "orgs", "features", "apps", "marketplace"}
_PREFERRED_KEYS = ("source", "source code", "repository", "code", "github", "homepage")


def repo_from_pypi_info(info):
    urls = info.get("project_urls") or {}
    ordered = sorted(urls.items(), key=lambda kv: next((i for i, k in enumerate(_PREFERRED_KEYS)
                                                        if kv[0].strip().lower() == k), len(_PREFERRED_KEYS)))
    for _, u in ordered + [("home_page", info.get("home_page") or "")]:
        m = _GH_REPO.search(u or "")
        if m and m.group(1).lower() not in _NOT_OWNER:
            return f"{m.group(1)}/{m.group(2).removesuffix('.git')}"
    return None


_NPM_GH = re.compile(r"^(?:(?:git\+)?(?:https?|ssh|git)://(?:[^@/]+@)?github\.com[/:]|git@github\.com:|github:)"
                    r"([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?(?:[/#?].*)?$")
_NPM_SHORT = re.compile(r"^([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?$")


def repo_from_npm_repository(repository):
    """package.json repository(문자열 또는 {url, directory}) -> 'owner/repo'. GitHub이 아니면 None."""
    url = repository.get("url") if isinstance(repository, dict) else repository
    if not isinstance(url, str):
        return None
    url = url.strip()
    m = _NPM_GH.match(url) or _NPM_SHORT.match(url)
    if not m or m.group(1).lower() in _NOT_OWNER:
        return None
    return f"{m.group(1)}/{m.group(2)}"


def npm_latest_url(name):
    return f"https://registry.npmjs.org/{urllib.parse.quote(name, safe='@')}/latest"   # 스코프 이름의 /는 %2F


def resolve_repo(name, overrides, fetcher, cache, ecosystem="pypi"):
    key = f"{ecosystem}:{name.lower()}"
    if key in cache:
        return cache[key]
    for k, v in overrides.items():
        if k.lower() == name.lower():
            cache[key] = v
            return v
    repo = None
    if ecosystem == "npm":
        st, body = fetcher.get(npm_latest_url(name))
        if st == 200:
            try:
                repo = repo_from_npm_repository(json.loads(body).get("repository"))
            except ValueError:
                repo = None
    else:
        st, body = fetcher.get(f"https://pypi.org/pypi/{urllib.parse.quote(name)}/json")
        if st == 200:
            repo = repo_from_pypi_info(json.loads(body).get("info", {}))
    cache[key] = repo
    return repo


def parse_releases(body, repo, dep):
    out = []
    for e in feeds.parse(body):
        tag = (e["link"] or "").rstrip("/").split("/")[-1]
        out.append(Item(
            id=f"github-release:{repo.lower()}@{tag}", source="github", channels=["dependency-releases"],
            title=f"{repo} {e['title']}", url=e["link"] or "", created_at=e["updated"] or e["published"],
            text=e["content"] or "", links=extract_links(e["content"] or ""),
            meta={"repo": repo, "tag": tag, "dependency": dep}))
    return out


def releases(cfg, fetcher, claude_md_texts, report, since_ts, headers, target_roots=None, target_excludes=None):
    deps, skipped, manifests = [], [], {}
    for repo_name, text in (claude_md_texts or {}).items():
        for d in dependencies_from_claude_md(text, skipped):
            deps.append((repo_name, d, "pypi"))
    table_repos = {r for r, text in (claude_md_texts or {}).items() if has_dependency_table(text)}
    manifest_pypi = []     # CLAUDE.md 표가 없는 대상 — PyPI 의존성을 매니페스트에서 읽은 repo (표가 있으면 예전 그대로, HYO-278)
    for repo_name, root in (target_roots or {}).items():
        exclude = (target_excludes or {}).get(repo_name) or ()
        manifests[repo_name] = stack.manifest_files(root, exclude)[1]     # 어떻게 읽었나 (git/walk · 뺀 파일) — run.json에 남긴다
        for d in dependencies_from_package_json(root, exclude):
            deps.append((repo_name, d, "npm"))
        if repo_name not in table_repos:
            names = pypi_dependencies_from_manifests(root, exclude)
            if names:
                manifest_pypi.append(repo_name)
            deps += [(repo_name, d, "pypi") for d in names]
    cache, items, unresolved = {}, [], []
    seen = set()
    for target, dep, eco in deps:
        repo = resolve_repo(dep, cfg.get("dependency_repos") or {}, fetcher, cache, eco)
        if not repo:
            unresolved.append({"target": target, "dependency": dep, "ecosystem": eco})
            continue
        if repo.lower() in seen:     # 모노레포(radix-ui/primitives 등)는 한 번만 받는다
            continue
        seen.add(repo.lower())
        items += fetch_releases(repo, fetcher, headers, since_ts, report, "dependency-releases",
                                {"dependency": dep, "ecosystem": eco})
    by_eco = {}
    for _, _, eco in deps:
        by_eco[eco] = by_eco.get(eco, 0) + 1
    report["dependencies"] = {"total": len(deps), "by_ecosystem": by_eco, "repos": len(seen),
                              "unresolved": unresolved, "skipped_npm_rows": len(skipped), "manifests": manifests,
                              "pypi_from_manifests": manifest_pypi}
    return items


# releases.atom은 최근 10건뿐이다 — llama.cpp는 하루치도 안 되고 litellm은 4일 (2026-10-02 실측).
# REST API는 100건씩 지난 기간까지 넘겨 받을 수 있고 전체 이력이 있어 놓친 주도 다시 받는다.
def parse_api_releases(rels, repo, channel, meta=None):
    out = []
    for r in rels:
        tag = r.get("tag_name") or ""
        body = r.get("body") or ""
        out.append(Item(
            id=f"github-release:{repo.lower()}@{tag}", source="github", channels=[channel],
            title=f"{repo} {r.get('name') or tag}", url=r.get("html_url") or "",
            created_at=r.get("published_at") or r.get("created_at") or "", text=body, links=extract_links(body),
            meta={"repo": repo, "tag": tag, "prerelease": r.get("prerelease"), "draft": r.get("draft"), **(meta or {})}))
    return out


def fetch_releases(repo, fetcher, headers, since_ts, report, channel, meta=None, max_pages=10):
    items, page = [], 1
    while page <= max_pages:
        report["requests"] += 1
        try:
            rels = fetcher.get_json(f"{API}/repos/{repo}/releases?per_page=100&page={page}", headers)
        except Exception as e:  # noqa: BLE001
            report["failed"].append({"channel": channel, "repo": repo, "error": str(e)[:200]})
            return items
        fresh = [r for r in rels if _ts(r.get("published_at") or r.get("created_at") or "") >= since_ts]
        items += parse_api_releases(fresh, repo, channel, meta)
        # 최신순이라 창보다 오래된 게 하나라도 나오면 끝. 100건이 다 창 안이면 다음 쪽
        if len(rels) < 100 or len(fresh) < len(rels):
            return items
        page += 1
    report["failed"].append({"channel": channel, "repo": repo, "error": f"truncated at {max_pages} pages"})
    return items


def api_headers():
    tok = token()
    return {"Accept": "application/vnd.github+json", **({"Authorization": f"Bearer {tok}"} if tok else {})}, bool(tok)


def api_headers_with_auth():
    tok, src = token_with_source()
    return {"Accept": "application/vnd.github+json", **({"Authorization": f"Bearer {tok}"} if tok else {})}, src


def _ts(iso):
    try:
        return time.mktime(time.strptime(iso[:19], "%Y-%m-%dT%H:%M:%S")) - time.timezone
    except ValueError:
        return 0


def collect(cfg, fetcher, now=None, claude_md_texts=None, target_roots=None, target_excludes=None, snapshot_repo=None):
    now = now or time.time()
    fetcher.min_interval.setdefault("api.github.com", cfg.get("min_interval_s", 2.1))
    fetcher.min_interval.setdefault("registry.npmjs.org", cfg.get("npm_min_interval_s", 0.5))
    headers, auth = api_headers_with_auth()
    items, report = [], {"requests": 0, "failed": [], "authenticated": auth != "none", "auth": auth}
    for channel, q in queries(cfg, now):
        items += search(cfg, fetcher, q, channel, report, headers)
    if cfg.get("star_surge"):
        sc, prev, why = cfg["star_surge"], None, None
        if sc.get("prefilter_by_delta", True):
            counts, week, why = load_prev_counts(snapshot_repo or snapshot_repo_path())
            prev = {"counts": counts, "week": week} if counts else None
        else:
            why = "disabled"
        items += star_surge(sc, fetcher, now, report, headers, prev)
        if "star_surge" in report:
            report["star_surge"]["delta_prefilter"] = "on" if prev else f"off:{why}"
    if claude_md_texts or target_roots:
        # 하루 겹치게 받는다 — 같은 릴리스는 id가 같아 스냅숏 단계에서 합쳐진다
        window = cfg.get("release_window_days", 8)
        items += releases(cfg, fetcher, claude_md_texts, report, now - window * 86400, headers, target_roots, target_excludes)
    return items, report
