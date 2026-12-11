"""파이프라인 운영 · 진단의 **시점 재현** (HYO-306, 설계 docs/design/role-ops.md §11). 초안 사전 분류만 다시 해 본다.

  python -m roles.ops.replay --week 2026-W48 [--tag t1] [--dry-run] [--no-lookup] [--max-sessions 2]
         [--snapshots ..] [--data-dir ..] [--adr ..] [--ops-repo ..] [--branch main] [--runs 7] [--out-root ~/.decision-radar/ops/replay] [--policy roles/ops-diagnose.yaml]

왜: 지금의 manifest · 자리 데이터를 증거로 쓰면 그 뒤 결정이 섞인다(W50 재현에서 이미 채택한 anthropic 초안이 「초안이 낡았다」로 보였다). 그 주 detect 실행의 **시작 시각 시점의 git 상태**로 증거를 만든다.
  - 그 주(`input`이 그 주인) detect 실행을 앱 실행 기록에서 찾는다 — 실행마다 as-of 시각 = 그 실행의 `at`. 한 주에 실행이 여럿이면(예: W49) 실행마다 따로 시점을 잡는다
  - 증거: `git rev-list -1 --before=<as-of> <기본 브랜치>`로 고른 커밋의 `git show <커밋>:<경로>`
      이 레포 manifest · CLAUDE.md · ADR repo radar-slots.yaml · radar-technologies.yaml · radar-facts.yaml(그때 없으면 없음) · radar-targets.json · 감시 대상 repo의 manifest · 스택 절 · LICENSE(좁은 D2, 기존 규칙 그대로)
  - 초안 본문: `~/.decision-radar/cli-runs`의 그 실행 detect-draft structured_output이 있으면 그것, 없으면 as-of 직후 ADR repo에 처음 커밋된 그 ADR 파일(detect가 쓴 초안, 사람이 고치기 전 판). 어느 쪽인지 evidence.json의 items[].draft_source에 적는다
  - 항목 yaml: ADR repo `.radar/items/`는 사람이 닫은 뒤에야 커밋됐다 — 작업 트리의 것을 쓰되 사람 결정 칸(lifecycle · export · history의 by human · updated)과 fingerprint · stack은 뺀 사본을 쓴다
  - 코퍼스 · seen 같은 주 단위 자료는 그 주 것 그대로
  - 사슬 · 출처 · 앱 실행 깃발은 만들지 않는다(지난주 사슬 요약이 없다) — facts.json에 `replay`로 적고 fault · gap 깃발은 없다. 진단 검사(check_proposals)는 그대로 돈다
출력: `~/.decision-radar/ops/replay/<주>-<태그>/{diagnose,lookup}/` + `replay.json` + `sessions.jsonl`. 정기 실행 폴더 `~/.decision-radar/ops/<주>/`와 그 attempts.jsonl은 건드리지 않는다.
재현 세션 수는 따로 센다(--max-sessions, 기본 2 = 진단 하나 + 찾기 하나). 찾기 세션의 웹은 **지금** 웹이다(그때가 아니다 — 한계).
`--dry-run`은 모델 · 웹 없이 증거를 임시 폴더에 만들어 요약만 보인다(as-of · 초안 수 · 정답 있는 수 · 초안 본문 출처 · 증거 · D2).
"""
import argparse
import datetime as dt
import fnmatch
import json
import os
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import yaml  # noqa: E402

from registry import facts as factstore  # noqa: E402
from roles import policy as rp  # noqa: E402
from roles.ops import diagnose, evidence as evmod, facts as factsmod, items as itemchk, score_replay  # noqa: E402

DEFAULT_POLICY = rp.ROLES / "ops-diagnose.yaml"
DEFAULT_ROOT = Path.home() / ".decision-radar" / "ops" / "replay"
DRAFT_WINDOW_BEFORE = dt.timedelta(minutes=5)       # ADR 초안 커밋이 as-of보다 조금 앞서 보일 수 있는 여유 (시계 차이)
DRAFT_WINDOW_AFTER = dt.timedelta(days=1)
LIMITS = ["찾기 세션의 웹은 지금 웹이다 — 그때의 웹이 아니다",
          "초안 본문은 12/07 이전 실행에는 cli-runs가 없어 ADR repo에 처음 커밋된 판(detect가 쓴 초안)을 쓴다 — 초안 작성 호출이 받은 seen.txt는 없다",
          "기각된 초안은 PR 브랜치가 지워져 로컬 git에 커밋이 없다 — GitHub PR이 추가한 ADR 파일(gh api, draft_source github-pr)로 대신한다. PR 머리 판이라 사람이 닫기 전 판이지만 그 사이 고쳐졌는지는 알 수 없다",
          "항목 yaml(.radar/items)은 사람이 닫은 뒤에 커밋돼 작업 트리의 것을 쓴다 — 사람 결정 칸은 뺐지만 detect가 쓴 칸(scope · tech_proposal · sources)이 그 뒤 고쳐졌다면 그것이 보인다",
          "git의 커밋 시각 기준이다 — 감시 대상 미러는 수집 직전에 당겨 와서 미러에 들어온 시각이 아니라 원래 커밋 시각이다",
          "사슬 · 출처 · 앱 실행 깃발은 재현하지 않았다 — 초안 사전 분류만"]


def git(repo, *args):
    """`git -C repo …` → 표준출력 글 · 실패하면 None. 읽기 명령만 쓴다."""
    p = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
    return p.stdout if p.returncode == 0 else None


def main_root(repo):
    """git 공통 폴더의 부모 — worktree에서도 메인 체크아웃이다 (radar-targets.json의 상대 경로가 그 기준이다)."""
    out = git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
    return Path(out.strip()).parent if out else Path(repo)


def common_dir(repo):
    out = git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
    return Path(out.strip()).resolve() if out else None


def pick_branch(repo, *prefer):
    for b in prefer:
        if b and git(repo, "rev-parse", "--verify", "-q", f"refs/heads/{b}") is not None:
            return b
    return "HEAD"


def asof_commit(repo, branch, when):
    """그 시각 이전의 가장 최근 커밋 (없으면 None)."""
    out = git(repo, "rev-list", "-1", f"--before={when}", branch)
    return out.strip() or None if out is not None else None


def show(repo, sha, path):
    p = subprocess.run(["git", "-C", str(repo), "show", f"{sha}:{path}"], capture_output=True)
    return p.stdout.decode("utf-8", errors="replace") if p.returncode == 0 else None


def put(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def d2_select(names):
    """감시 대상 repo의 파일 이름들 → 넣을 manifest · CLAUDE.md · LICENSE (evidence.d2_manifests와 같은 규칙: 루트와 한 단계 아래, 개수 상한)."""
    dirs = sorted({n.split("/")[0] for n in names if "/" in n and n.split("/")[0] not in evmod.D2_SKIP_DIRS and not n.split("/")[0].startswith(".")})
    out = []
    for base in [""] + dirs:
        for g in evmod.D2_GLOBS:
            for n in sorted(names):
                d = posixpath.dirname(n)
                if d == base and fnmatch.fnmatch(posixpath.basename(n), g) and n not in out:
                    out.append(n)
    out = out[:evmod.D2_MAX_FILES]
    out += [n for n in ("CLAUDE.md",) if n in names]
    lic = next((n for n in evmod.D2_LICENSE if n in names), None)
    return out + ([lic] if lic else [])


def first_commit_draft(adr_repo, number, as_of):
    """as-of 직후 ADR repo에 처음 커밋된 `docs/adr/<번호>-*.md` → (글, 출처) | None. 모든 브랜치를 본다(초안은 PR 브랜치에 먼저 올라간다)."""
    out = git(adr_repo, "log", "--all", "--diff-filter=A", "--name-only", "--format=@@%H\t%aI", "--", f"docs/adr/{number}-*")
    if not out:
        return None
    cands, cur = [], None
    for ln in out.splitlines():
        if ln.startswith("@@"):
            sha, t = ln[2:].split("\t")
            cur = (sha, dt.datetime.fromisoformat(t))
        elif ln.strip() and cur:
            cands.append((cur[1], cur[0], ln.strip()))
    cands = sorted(c for c in cands if as_of - DRAFT_WINDOW_BEFORE <= c[0] <= as_of + DRAFT_WINDOW_AFTER)
    for t, sha, path in cands:
        text = show(adr_repo, sha, path)
        if text is not None:
            return text, f"git:{Path(adr_repo).name}@{sha[:10]}:{path} (ADR repo에 처음 커밋된 판 {t.isoformat(timespec='seconds')})", "adr-first-commit"
    return None


def github_slug(repo):
    """ADR repo의 origin 주소 → `<소유자>/<이름>` (없으면 None)."""
    url = (git(repo, "remote", "get-url", "origin") or "").strip()
    m = re.search(r"github\.com[:/]([^/]+)/([^/]+?)(?:\.git)?$", url)
    return f"{m.group(1)}/{m.group(2)}" if m else None


def pr_draft(adr_repo, number, pr):
    """기각된 초안의 PR 브랜치는 지워져 로컬 git에 커밋이 없다 — GitHub가 PR에 남긴 파일 목록(`gh api …/pulls/<n>/files`)에서 그 ADR 파일의 추가 내용을 읽는다 → (글, 출처, 종류) | None.
    읽기만 한다. gh가 없거나 못 읽으면 None. PR 머리는 사람이 닫기 전 판이다(기각은 PR을 닫을 뿐 고치지 않는다 — 고쳤다면 `edited`가 항목에 남는다)."""
    slug = github_slug(adr_repo)
    if not slug or not pr:
        return None
    try:
        p = subprocess.run(["gh", "api", f"repos/{slug}/pulls/{pr}/files", "--paginate"], capture_output=True, text=True, encoding="utf-8", timeout=60)
        files = json.loads(p.stdout) if p.returncode == 0 else []
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    for f in files if isinstance(files, list) else []:
        if f.get("status") == "added" and re.match(rf"docs/adr/{re.escape(str(number))}-.*\.md$", f.get("filename") or "") and f.get("patch"):
            lines = [ln[1:] for ln in f["patch"].splitlines() if ln.startswith("+") and not ln.startswith("+++")]
            return "\n".join(lines) + "\n", f"github:{slug}#PR{pr}:{f['filename']} (PR이 추가한 ADR 파일)", "github-pr"
    return None


class ReplayEnv(evmod.Env):
    """as-of 시점의 파일을 임시 폴더에 꺼내 놓고 그 폴더를 가리키는 증거 환경 — 기존 증거 코드(evidence.py)를 그대로 쓴다."""

    def __init__(self, week, snapshots, data_dir, ops_dir, adr_dir, d2, today, seq, fallback):
        super().__init__(week, snapshots, Path(ops_dir) / "collector" / "out" / "last-weekly.json", data_dir, adr_dir, repo=ops_dir, today=today)
        self._d2 = d2
        self.manifest_dir = f"manifest/run-{seq}"
        self.d2_prefix = f"run-{seq}-"
        self.draft_fallback = fallback

    def d2_roots(self):
        return self._d2


def live_items(adr, at):
    """그 실행(created == at)이 만든 항목 yaml → [(id, 사람 결정 칸을 뺀 dict)] — 작업 트리의 것."""
    out = []
    for p in sorted((Path(adr) / ".radar" / "items").glob("*.yaml")):
        try:
            y = yaml.safe_load(p.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError):
            continue
        if isinstance(y, dict) and y.get("created") == at:
            out.append((p.stem, evmod.item_view(y)))
    return out


def materialize(tmp, seq, doc, o):
    """실행 하나의 as-of 시점 상태를 tmp/run-<seq>/ 아래에 꺼낸다 → (ReplayEnv, 기록 dict, 출처 표시 목록 [(폴더, 라벨)])."""
    at = doc["at"]
    when = dt.datetime.fromisoformat(at)
    base = Path(tmp) / f"run-{seq}"
    ops_dir, adr_dir, d2_base = base / "ops", base / "adr", base / "d2"
    info = {"seq": seq, "as_of": at, "ops": {"repo": str(o["ops_repo"]), "branch": o["branch"]}, "adr": {"repo": str(o["adr"]), "branch": o["adr_branch"]}, "targets": [], "missing": []}
    labels = []
    ops_sha = asof_commit(o["ops_repo"], o["branch"], at)
    info["ops"]["commit"] = ops_sha
    ops_dir.mkdir(parents=True, exist_ok=True)
    got = []
    for rel in evmod.OPS_MANIFESTS + ("CLAUDE.md",):
        text = show(o["ops_repo"], ops_sha, rel) if ops_sha else None
        if text is None:
            info["missing"].append(f"ops:{rel}")
        else:
            put(ops_dir / rel, text)
            got.append(rel)
    info["ops"]["files"] = got
    labels.append((ops_dir, f"git:{main_root(o['ops_repo']).name}@{(ops_sha or 'none')[:10]}"))
    adr_sha = asof_commit(o["adr"], o["adr_branch"], at)
    info["adr"]["commit"] = adr_sha
    adr_dir.mkdir(parents=True, exist_ok=True)
    got = []
    for rel in evmod.ADR_STATE_FILES + (factstore.FACT_FILE, "radar-targets.json"):
        text = show(o["adr"], adr_sha, rel) if adr_sha else None
        if text is None:
            info["missing"].append(f"adr:{rel}")
        else:
            put(adr_dir / rel, text)
            got.append(rel)
    info["adr"]["files"] = got
    items = live_items(o["adr"], at)
    for iid, y in items:
        put(adr_dir / ".radar" / "items" / f"{iid}.yaml", yaml.safe_dump(y, allow_unicode=True, sort_keys=True))
    info["adr"]["items"] = [i for i, _ in items]
    labels.append((adr_dir / ".radar" / "items", "adr-작업트리:.radar/items (사람 결정 칸 · fingerprint · stack을 뺀 사본)"))
    labels.append((adr_dir, f"git:{Path(o['adr']).name}@{(adr_sha or 'none')[:10]}"))
    d2 = []
    try:
        targets = json.loads((adr_dir / "radar-targets.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        targets = []
    mine = common_dir(o["ops_repo"])
    base_root = main_root(o["ops_repo"])
    for t in targets if isinstance(targets, list) else []:
        p = (base_root / t.get("path", "")).resolve()
        rec = {"repo": t.get("repo"), "path": str(p)}
        if not p.is_dir() or common_dir(p) is None:
            rec["note"] = "대상 폴더가 없다(target_missing)"
        elif common_dir(p) == mine:
            continue        # 이 레포 자신은 D1이다
        else:
            sha = asof_commit(p, pick_branch(p, o["branch"], "main", "master"), at)
            rec["commit"] = sha
            names = [n for n in (git(p, "ls-tree", "-r", "--name-only", sha) or "").splitlines() if n] if sha else []
            root = d2_base / p.name
            root.mkdir(parents=True, exist_ok=True)
            rec["files"] = []
            for n in d2_select(names):
                text = show(p, sha, n)
                if text is not None:
                    put(root / n, text)
                    rec["files"].append(n)
            d2.append((t.get("repo"), root))
            labels.append((root, f"git:{p.name}@{(sha or 'none')[:10]}"))
        info["targets"].append(rec)
    prs = {}
    for iid, y in items:
        for h in y.get("history") or []:
            if isinstance(h, dict) and h.get("event") == "pr_opened" and h.get("pr"):
                prs[str(y.get("adr"))] = h["pr"]

    def fallback(adr_no, dr):
        return first_commit_draft(o["adr"], adr_no, when) or (pr_draft(o["adr"], adr_no, prs.get(str(adr_no))) if o.get("gh", True) else None)

    env = ReplayEnv(doc["input"], o["snapshots"], o["data_dir"], ops_dir, adr_dir, d2, when.date(), seq, fallback)
    return env, info, labels


def relabel(files, labels):
    """evidence.json files[].source의 임시 폴더 경로를 `git:<repo>@<커밋>:<경로>` 꼴로 바꾼다 (임시 폴더는 사라진다)."""
    for meta in files.values():
        s = meta.get("source") or ""
        for root, label in labels:
            try:
                rel = Path(s).relative_to(root)
            except ValueError:
                continue
            meta["source"] = f"{label}:{rel.as_posix()}" if not label.startswith("adr-작업트리") else f"{label} — {rel.as_posix()}"
            break


def select_runs(loaded, week, only=None):
    out = []
    for seq, doc in loaded["rows"]:
        if doc.get("flow") != "detect" or doc.get("input") != week or doc.get("ok") is False:
            continue
        if only is not None and seq not in only:
            continue
        if [x for x in doc.get("drafts") or [] if isinstance(x, dict)]:
            out.append((seq, doc))
    return out


def replay_facts(week, tag, runs):
    start, end = factsmod.week_bounds(week)
    flags = [{"id": f"detect:{seq}:drafts", "level": "note", "section": "detect", "text": f"detect seq {seq} 초안 {len([x for x in doc.get('drafts') or [] if isinstance(x, dict)])}건 (재현)",
              "src": [f"run:{seq}"]} for seq, doc in runs]
    return {"version": 1, "week": week, "prev_week": factsmod.prev_week(week),
            "replay": {"tag": tag, "as_of": {str(seq): doc["at"] for seq, doc in runs},
                       "note": "과거 시점의 재현이다 — 증거는 그 시각의 git 상태에서 만들었다. 사슬 · 출처 · 앱 실행 깃발은 만들지 않았다(fault · gap 없음). 초안 사전 분류만 낸다",
                       "limits": LIMITS},
            "app_runs": {"src": "runs", "state": "replay", "where": None, "note": None, "runs": [],
                         "window": {"from": start.isoformat(timespec="minutes"), "to": end.isoformat(timespec="minutes"), "in_progress": False}},
            "sources": {f"run:{seq}": {"kind": "앱 실행 한 건", "where": f"radar.runs seq {seq}", "present": True} for seq, _ in runs},
            "flags": flags}


def build_evidence(week, out, runs, loaded, tag, o):
    """실행마다 as-of 환경을 만들어 같은 증거 묶음에 모은다 → (evidence dict, 실행별 기록, 임시 폴더 정리 함수 없음 — 호출한 쪽이 tmp를 지운다)."""
    out = Path(out)
    for d in ("evidence", evmod.D2_DIR):
        if (out / d).exists():
            shutil.rmtree(out / d)
    out.mkdir(parents=True, exist_ok=True)
    facts = replay_facts(week, tag, runs)
    (out / "facts.json").write_text(json.dumps(facts, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    b = None
    infos, labels = [], []
    for seq, doc in runs:
        env, info, lb = materialize(o["tmp"], seq, doc, o)
        if b is None:
            b = evmod.Builder(out, env)
        b.env = env
        fl = next(x for x in facts["flags"] if x["id"] == f"detect:{seq}:drafts")
        b.flag(fl["id"])
        evmod.triage_evidence(b, fl, facts, loaded)
        infos.append(info)
        labels += lb
    relabel(b.files, labels)
    ev = evmod.write_evidence(b, week, out, {"replay": {"tag": tag, "runs": infos, "limits": LIMITS}})
    return ev, infos, facts


def summary(ev, infos, adr):
    """--dry-run · 기록용 요약 — 정답 있는 수 · 초안 본문 출처 · 증거 · D2."""
    rows = []
    for info in infos:
        ids = [i for i, m in ev["items"].items() if m["run_seq"] == info["seq"]]
        t = {"reject": 0, "keep": 0, "none": 0}
        src = {}
        for i in ids:
            lab = score_replay.truth(score_replay.load_item(adr, i), adr)["label"]
            t[lab or "none"] += 1
            s = ev["items"][i].get("draft_source") or "없음"
            src[s] = src.get(s, 0) + 1
        rows.append({"seq": info["seq"], "as_of": info["as_of"], "ops_commit": (info["ops"]["commit"] or "")[:10], "adr_commit": (info["adr"]["commit"] or "")[:10],
                     "drafts": len(ids), "truth": t, "draft_source": src, "missing": info["missing"], "targets": info["targets"]})
    d2 = sorted(f for f, m in ev["files"].items() if m["grade"] == "D2")
    return {"runs": rows, "files": ev["totals"]["files"], "bytes": ev["totals"]["bytes"], "d1_bytes": ev["totals"]["d1_bytes"], "d2_bytes": ev["totals"]["d2_bytes"], "d2_files": d2,
            "withheld": len(ev["withheld"])}


def print_summary(week, s):
    print(f"재현 {week}: 실행 {len(s['runs'])}개")
    for r in s["runs"]:
        t = r["truth"]
        print(f"  seq {r['seq']} as-of {r['as_of']} · 이 레포 {r['ops_commit']} · ADR {r['adr_commit']} · 초안 {r['drafts']}건 · 정답 기각 {t['reject']} · 남김 {t['keep']} · 없음 {t['none']} · 초안 본문 {r['draft_source']}")
        if r["missing"]:
            print(f"    그 시점에 없던 파일: {', '.join(r['missing'])}")
        for tg in r["targets"]:
            print(f"    D2 대상 {tg['repo']}: 커밋 {(tg.get('commit') or '')[:10] or '—'} · 파일 {len(tg.get('files') or [])}개 {tg.get('note') or ''}")
    print(f"  증거 {s['files']}개 · {s['bytes']}바이트(D1 {s['d1_bytes']} · D2 {s['d2_bytes']}) · 못 넣은 것 {s['withheld']}건 · D2 파일 {len(s['d2_files'])}개")
    for f in s["d2_files"]:
        print(f"    {f}")


def sessions(rdir):
    p = Path(rdir) / "sessions.jsonl"
    return [x for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.is_file() else []


def log_session(rdir, kind, status):
    with open(Path(rdir) / "sessions.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"at": dt.datetime.now().astimezone().isoformat(timespec="seconds"), "kind": kind, "status": status}, ensure_ascii=False) + "\n")


def main(argv=None, bin=None, web_env=None, loaded=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--week", required=True, help="YYYY-Www (실행 기록의 input 주)")
    ap.add_argument("--tag", default="t1")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-lookup", action="store_true")
    ap.add_argument("--no-gh", action="store_true", help="로컬 git에 초안 본문이 없을 때 GitHub PR 파일 목록(gh api)을 읽지 않는다")
    ap.add_argument("--max-sessions", type=int, default=2, help="이 재현 폴더에서 열 수 있는 모델 세션 수(진단 + 찾기). 정기 실행의 상한과 따로 센다")
    ap.add_argument("--runs", help="쉼표로 구분한 실행 seq (기본: 그 주의 초안이 있는 detect 실행 전부)")
    ap.add_argument("--snapshots")
    ap.add_argument("--data-dir")
    ap.add_argument("--adr", help="ADR repo 폴더 (기본 RADAR_ADR_REPO > <메인 체크아웃 부모>/adr)")
    ap.add_argument("--ops-repo", help="이 레포 폴더 (기본: 이 코드가 있는 레포)")
    ap.add_argument("--branch", default="main", help="기본 브랜치 이름 (이 레포 · 감시 대상 · ADR repo 모두)")
    ap.add_argument("--out-root", help="재현 폴더들의 부모 (기본 ~/.decision-radar/ops/replay)")
    ap.add_argument("--policy", default=str(DEFAULT_POLICY))
    a = ap.parse_args(argv)
    if not factsmod.WEEK_RE.match(a.week):
        raise SystemExit(f"주 형식이 아니다: {a.week}")
    pol = rp.load(a.policy)
    ops_repo = Path(a.ops_repo) if a.ops_repo else factsmod.REPO
    mroot = main_root(ops_repo)
    data_dir = Path(a.data_dir or os.environ.get("RADAR_APP_DATA") or Path.home() / ".decision-radar")
    adr = Path(a.adr or os.environ.get("RADAR_ADR_REPO") or mroot.parent / "adr")
    snaps = Path(a.snapshots or os.environ.get("RADAR_SNAPSHOT_REPO") or mroot.parent / "radar-snapshots")
    loaded = loaded or factsmod.load_runs(data_dir)
    if loaded["state"] not in ("ok", "file"):
        print(f"실행 기록을 못 읽었다: {loaded['state']} — {loaded['note']}")
        return 1
    only = {int(x) for x in a.runs.split(",")} if a.runs else None
    runs = select_runs(loaded, a.week, only)
    if not runs:
        print(f"재현 {a.week}: 그 주(input) 초안이 있는 detect 실행이 없다")
        return 1
    rdir = Path(a.out_root or DEFAULT_ROOT) / f"{a.week}-{a.tag}"
    tmp = Path(tempfile.mkdtemp(prefix="ops-replay-"))
    o = {"tmp": tmp, "ops_repo": ops_repo, "branch": pick_branch(ops_repo, a.branch, "main", "master"), "adr": adr, "adr_branch": pick_branch(adr, a.branch, "main", "master"),
         "snapshots": snaps, "data_dir": data_dir, "gh": not a.no_gh}
    try:
        if a.dry_run:
            with tempfile.TemporaryDirectory(prefix="ops-replay-evidence-") as td:
                ev, infos, _ = build_evidence(a.week, td, runs, loaded, a.tag, o)
            print_summary(a.week, summary(ev, infos, adr))
            coded = sorted(i for i, x in (ev.get("items") or {}).items() if x.get("code_rule"))
            print(f"  코드가 정하는 이유 {len(coded)}건" + (f": {', '.join(coded)}" if coded else ""))
            print("(--dry-run: 돌리지 않았다 — 모델 · 웹 없음, 출력 폴더 없음)")
            return 0
        if len(sessions(rdir)) >= a.max_sessions:
            print(f"재현 세션 {len(sessions(rdir))}개 — --max-sessions {a.max_sessions}를 넘어 실행하지 않는다 ({rdir / 'sessions.jsonl'})")
            return 2
        out = rdir / "diagnose"
        rdir.mkdir(parents=True, exist_ok=True)
        ev, infos, facts = build_evidence(a.week, out, runs, loaded, a.tag, o)
        s = summary(ev, infos, adr)
        print_summary(a.week, s)
        (rdir / "replay.json").write_text(json.dumps({"week": a.week, "tag": a.tag, "created": dt.datetime.now().astimezone().isoformat(timespec="seconds"), "runs": infos,
                                                      "summary": s, "limits": LIMITS, "policy": {"role": pol["role"], "sha256": pol["_sha256"]}}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    try:
        res = rp.run(pol, diagnose.staged_files(out, ev), diagnose.PROMPT, keep=out / "run", bin=bin)
    except rp.PolicyError as e:
        res = {"status": "run_failed", "errors": [f"정책: {e}"], "meta": {}, "output": None}
    log_session(rdir, "diagnose", res["status"])
    with open(out / "attempts.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"at": dt.datetime.now().astimezone().isoformat(timespec="seconds"), "status": res["status"]}, ensure_ascii=False) + "\n")
    (out / "result.json").write_text(json.dumps({"week": a.week, "status": res["status"], "errors": res["errors"][:30], "item_errors": res.get("item_errors"), "meta": res["meta"], "replay": True,
                                                 "policy": {"role": pol["role"], "sha256": pol["_sha256"]}, "cli_version": rp.cli_version(bin)}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    for name in ("proposals.json", "proposals.md"):
        (out / name).unlink(missing_ok=True)
    if res["status"] != "passed":
        print(f"  {res['status']} — 제안을 사람에게 보내지 않는다 ({out / 'result.json'})")
        for e in res["errors"][:8]:
            print(f"    {e[:160]}")
        return 1
    ncode = diagnose.apply_code_rules(res["output"], ev)
    if ncode:
        print(f"  코드가 정한 이유로 덮어씀 {ncode}건 (프리릴리스)")
    nd2 = diagnose.mark_d2(res["output"], ev)
    (out / "proposals.json").write_text(json.dumps(res["output"], ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    (out / "proposals.md").write_text(diagnose.render_md(res["output"], facts, ev), encoding="utf-8")
    if res.get("item_errors"):
        print("  " + itemchk.header(res["item_errors"]))
    print(f"  통과 → {out / 'proposals.md'}" + (f" · D2 인용이 든 제안 {nd2}건(d2 표시)" if nd2 else "") + (f" · 찾을 것 {len(res['output']['lookups'])}건" if res["output"]["lookups"] else ""))
    if a.no_lookup or not res["output"]["lookups"]:
        return 0
    if len(sessions(rdir)) >= a.max_sessions:
        print(f"재현 세션 {len(sessions(rdir))}개 — --max-sessions {a.max_sessions}를 넘어 찾기는 열지 않는다")
        return 2
    from roles.ops import lookup
    rc = lookup.main(["--week", a.week, "--diag", str(out), "--out", str(rdir / "lookup")], bin=bin, web_env=web_env)
    log_session(rdir, "lookup", f"rc {rc}")
    return rc


if __name__ == "__main__":
    sys.exit(main())
