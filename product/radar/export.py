"""git 내보내기 — 승인 = ADR repo main에 바로 커밋·push (설계 docs/design/hitl-state.md 결정 8, §5-2, HYO-44).
예외 하나: revisit의 기록용 칸(`revisit_last_checked`)은 승인 없이 커밋한다 (`publish_record`, 사용자 10/26 — 데스크톱 실사용 모드).
검토 PR (HYO-158, 사용자 11/2): detect 초안은 main이 아닌 검토 브랜치로도 낸다(`push_branch` — 새 ADR만, 작업 사본 무변경). PR은 `GhPr`.

이 모듈은 git 기계장치만 안다 (ADR repo의 어느 항목이 무엇인지는 hitl.py의 몫). 안전장치 넷:

  1. **경로 허용 목록** — 새 ADR 파일(`docs/adr/NNNN-*.md`)과 `.radar/items/` 아래만 커밋한다. 허용 목록 밖의 경로를 넘기거나,
     이미 git이 추적하는 ADR 파일이거나(= 기존 ADR 수정), 스테이징에 허용 목록 밖의 변경이 끼어 있으면 **거부**한다
  2. **fast-forward push만** — `--force`·`+refspec`은 `_git`이 아예 실행하지 않는다
  3. **승인 하나 = 커밋 하나** — 한 번의 publish가 커밋 하나. push가 경합으로 거부되면 그 커밋을 취소(`reset --soft` + 언스테이지)하고
     파일은 작업 트리에 그대로 둔 채 같은 경로(동기화 → 재검사 → 커밋 → push)를 다시 돈다
  4. **eval·dry-run에서는 git을 부르지 않는다** — `dry_run`이면 publish가 건너뛰고, `_git`을 직접 불러도 실패한다 (이중 잠금)

원격이 앞서 있으면(사람이 그 사이 push) publish가 fetch → fast-forward한 뒤 호출자가 준 `check()`(재개 검사 = 지문 비교)를 다시 돈다.
check가 차이를 돌려주면 커밋하지 않고 그 결과를 그대로 돌려준다 — 호출자가 다시 interrupt한다 (§4).
"""

import json
import os
import re
import subprocess

# 새 ADR 파일 · 항목 별도 파일 — 이 밖은 커밋하지 않는다 (결정 8)
ALLOW_ADR = re.compile(r"^docs/adr/\d{4}-[^/\\]+\.md$")
ALLOW_ITEM = re.compile(r"^\.radar/items/[^/\\][^\\]*$")
RACE_MARKERS = ("non-fast-forward", "fetch first", "rejected", "stale info")  # push가 「앞서 있어서」 거부된 것으로 본다


ALLOW_TECH = re.compile(r"^radar-technologies\.yaml$")   # 기술 분류 — 승인 커밋에 제안을 반영할 때만 (HYO-286)


def path_allowed(rel):
    return bool(ALLOW_ADR.match(rel) or ALLOW_ITEM.match(rel) or ALLOW_TECH.match(rel))


class ExportRefused(Exception):
    """허용되지 않는 일 — 하지 않았다 (eval·dry-run에서 git 호출, 허용 목록 밖 경로, force push …)."""


class Exporter:
    """내보내기 자리. 기본은 아무것도 안 한다 — eval·dry-run·스텁은 늘 이것이다."""
    active = False

    def sync(self):
        return {"state": "skipped", "reason": "no_exporter"}

    def publish(self, paths, message, **kw):
        return {"state": "skipped", "reason": "no_exporter"}

    def is_tracked(self, rel):
        return False


class LocalExporter(Exporter):
    """승인 기록만 남기고 git은 부르지 않는다 (HYO-85 — 데스크톱 앱의 ADR 사본). `RADAR_EXPORT=local`.

    detect 초안을 Inbox에서 승인·거부할 수 있게 하는 자리다: 「내보냄」= 별도 파일에 승인이 적히고 파일이 사본에 남는 것.
    밖으로 나가는 것이 없으므로 dry-run과 같이 켜진다. 재개 검사(check — 지문 비교)와 경로 허용 목록은 git 쪽과 똑같이 돈다."""
    active = True

    def __init__(self, root):
        self.root = os.path.abspath(root)

    def sync(self):
        return {"state": "ok", "advanced": 0}

    def publish(self, paths, message, *, check=None, before=None, undo=None):
        paths = list(paths)
        bad = [p for p in paths if not path_allowed(p)]
        if bad:  # MUT:local_allowlist
            return {"state": "blocked", "reason": "refused", "detail": f"허용 목록 밖의 경로: {bad}"}
        if check is not None:  # MUT:local_recheck — 대기 중 세상이 바뀌었으면 git 쪽과 같이 멈추고 사람에게 묻는다
            r = check()
            if r:
                return r
        if before is not None:
            before()
        return {"state": "exported", "commit": None, "local": True, "attempts": 1, "paths": paths}


class GhPr:
    """검토 PR — `gh` CLI (로그인은 사람이 해 둔다). repo는 `owner/name`. 테스트는 같은 메서드를 가진 가짜를 넘긴다."""

    def __init__(self, repo, gh="gh"):
        self.repo, self.gh = repo, gh

    @classmethod
    def for_root(cls, root, remote="origin", gh="gh"):
        """작업 사본의 원격 url에서 github repo를 읽는다. github가 아니면 None."""
        p = subprocess.run(["git", "remote", "get-url", remote], cwd=root, capture_output=True, text=True)
        m = re.search(r"github\.com[:/]([^/]+/[^/]+?)(?:\.git)?/?$", p.stdout.strip())
        return cls(m.group(1), gh) if p.returncode == 0 and m else None

    def _run(self, *args):
        p = subprocess.run([self.gh, *args, "--repo", self.repo], capture_output=True, text=True, encoding="utf-8",
                           env={**os.environ, "GH_PROMPT_DISABLED": "1", "NO_COLOR": "1"})
        if p.returncode:
            raise ExportRefused(f"gh {args[0]} {args[1]} exit {p.returncode}: {(p.stderr or p.stdout).strip()[:300]}")
        return p.stdout.strip()

    def create(self, branch, base, title, body):
        url = self._run("pr", "create", "--head", branch, "--base", base, "--title", title, "--body", body).splitlines()[-1]
        return {"number": int(url.rstrip("/").rsplit("/", 1)[-1]), "url": url, "branch": branch}

    def view(self, number):
        """{state: OPEN|MERGED|CLOSED, mergedAt, closedAt, mergeCommit: {oid}, url}"""
        return json.loads(self._run("pr", "view", str(number), "--json", "state,mergedAt,closedAt,mergeCommit,url"))

    def merge(self, number):
        self._run("pr", "merge", str(number), "--merge", "--delete-branch")

    def close(self, number, comment):
        self._run("pr", "close", str(number), "--comment", comment, "--delete-branch")


class GitExporter(Exporter):
    """ADR repo 작업 사본(root)에서 main으로 내보낸다. 경로는 root 기준 상대 경로(/)다."""
    active = True

    def __init__(self, root, *, dry_run=False, remote="origin", branch="main", max_attempts=3, identity=None, hook=None, git="git"):
        self.root, self.dry_run, self.remote, self.branch = os.path.abspath(root), dry_run, remote, branch
        self.max_attempts, self.identity, self.hook, self.git = max_attempts, identity or {}, hook, git

    # ── git 호출 한 곳 ───────────────────────────────────────────────
    def _git(self, *args, ok=(0,), env=None):
        if self.dry_run:  # MUT:dry_run_git — eval·dry-run에서는 git을 부르지 않는다
            raise ExportRefused(f"dry-run·eval에서는 git을 부르지 않는다: git {' '.join(args[:2])}")
        for a in args:  # MUT:force_guard
            if a in ("-f", "--force", "--force-with-lease", "--mirror", "--delete") or a.startswith("+") or a.startswith("--force"):
                raise ExportRefused(f"force·삭제 push는 하지 않는다: {a}")
        cfg = []
        if self.identity.get("name"):
            cfg += ["-c", f"user.name={self.identity['name']}"]
        if self.identity.get("email"):
            cfg += ["-c", f"user.email={self.identity['email']}"]
        p = subprocess.run([self.git, "-c", "core.quotepath=off", *cfg, *args], cwd=self.root, capture_output=True, text=True,
                           encoding="utf-8", env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C", **(env or {})})
        if ok is not None and p.returncode not in ok:
            raise ExportRefused(f"git {' '.join(args[:2])} exit {p.returncode}: {(p.stderr or p.stdout).strip()[:300]}")
        return p

    def _out(self, *args):
        return self._git(*args).stdout.strip()

    def _hook(self, name):
        if self.hook:
            self.hook(name)  # 테스트가 단계 사이에서 사람의 push를 끼워 넣는 자리

    def is_tracked(self, rel):
        return self._git("ls-files", "--error-unmatch", "--", rel, ok=None).returncode == 0

    # ── 동기화 ───────────────────────────────────────────────────────
    def sync(self):
        """fetch → 뒤처졌으면 fast-forward. {"state": "ok", "advanced": 앞선 커밋 수} 또는 {"state": "blocked", "reason", …}.
        로컬에 푸시 안 된 커밋이 있거나 갈라졌으면 막는다 — 낯선 커밋을 같이 밀지 않는다."""
        if self.dry_run:  # MUT:dry_run_sync
            return {"state": "skipped", "reason": "dry_run"}
        try:
            branch = self._out("rev-parse", "--abbrev-ref", "HEAD")
            if branch != self.branch:
                return {"state": "blocked", "reason": "wrong_branch", "branch": branch}
            f = self._git("fetch", self.remote, ok=None)
            if f.returncode:
                return {"state": "blocked", "reason": "fetch_failed", "detail": f.stderr.strip()[:200]}
            ahead, behind = (int(x) for x in self._out("rev-list", "--left-right", "--count", f"HEAD...{self.remote}/{self.branch}").split())
            if ahead:
                return {"state": "blocked", "reason": "local_ahead_or_diverged", "ahead": ahead, "behind": behind}
            if behind:
                m = self._git("merge", "--ff-only", f"{self.remote}/{self.branch}", ok=None)
                if m.returncode:
                    return {"state": "blocked", "reason": "ff_failed", "detail": (m.stderr or m.stdout).strip()[:300]}
            return {"state": "ok", "advanced": behind}
        except ExportRefused as e:
            return {"state": "blocked", "reason": "git_error", "detail": str(e)}

    # ── 스테이징 검사 ────────────────────────────────────────────────
    def _staged(self):
        out = self._out("diff", "--cached", "--name-status")
        res = {}
        for line in out.splitlines():
            parts = line.split("\t")
            res[parts[-1]] = parts[0][:1]
        return res

    def _check_paths(self, paths):
        """커밋하려는 경로 검사 — 허용 목록 · 새 ADR만 (이미 추적 중인 ADR은 기존 ADR 수정이다)."""
        for rel in paths:
            if not path_allowed(rel):  # MUT:allowlist
                raise ExportRefused(f"허용 목록 밖의 경로: {rel}")
            if ALLOW_ADR.match(rel) and self.is_tracked(rel):  # MUT:existing_adr
                raise ExportRefused(f"기존 ADR 파일은 고치지 않는다: {rel}")

    def _verify_staged(self, paths):
        staged = self._staged()
        extra = sorted(set(staged) - set(paths))
        if extra:  # MUT:staged_scope
            raise ExportRefused(f"허용 목록 밖의 변경이 스테이징에 있다: {extra}")
        for rel, st in staged.items():
            if ALLOW_ADR.match(rel) and st != "A":  # MUT:adr_added_only
                raise ExportRefused(f"ADR 파일은 새로 추가만 한다 ({st}): {rel}")

    # ── 내보내기 ─────────────────────────────────────────────────────
    def publish(self, paths, message, *, check=None, before=None, undo=None):
        """paths를 커밋 1개로 main에 fast-forward push한다.

        check()  동기화 뒤마다 부른다 — None이면 진행, dict면 그대로 돌려주고 커밋하지 않는다 (재개 검사에서 달라짐)
        before() 커밋 직전, 커밋에 들어갈 파일을 최종 상태로 쓴다
        undo()   push가 경합으로 거부돼 커밋을 취소한 뒤, 파일을 직전 상태로 돌린다
        돌려주는 state: exported · skipped · blocked · (check가 준 것: stale 등)"""
        if self.dry_run:  # MUT:dry_run_publish
            return {"state": "skipped", "reason": "dry_run"}
        paths = list(paths)
        try:
            self._check_paths(paths)
            attempts = 0
            while attempts < self.max_attempts:
                attempts += 1
                s = self.sync()
                if s["state"] != "ok":
                    return {**s, "state": "blocked"}
                self._hook("synced")
                if check is not None:  # MUT:recheck — 원격이 앞섰으면(advanced) 세상이 바뀌었다: 재개 검사를 다시 돈다
                    r = check()
                    if r:
                        return r
                if self._staged():  # MUT:prestaged — 다른 것이 이미 스테이징돼 있다 — 섞어 커밋하지 않는다
                    raise ExportRefused(f"스테이징에 이미 변경이 있다: {sorted(self._staged())}")
                if before is not None:
                    before()
                self._git("add", "--", *paths)
                self._verify_staged(paths)
                r = self._commit_push(paths, message, attempts, undo)
                if r is not None:
                    return r
            return {"state": "blocked", "reason": "push_rejected", "attempts": attempts}
        except ExportRefused as e:
            return {"state": "blocked", "reason": "refused", "detail": str(e)}

    def _commit_push(self, paths, message, attempts, undo=None):
        """스테이징 검사가 끝난 paths를 커밋 1개로 push한다. 결과 dict, 또는 None = 경합으로 거부돼 되돌렸다 (호출자가 다시 돈다)."""
        parent = self._out("rev-parse", "HEAD")
        self._git("commit", "-q", "-m", message)
        sha = self._out("rev-parse", "HEAD")
        self._hook("committed")
        p = self._git("push", self.remote, f"HEAD:{self.branch}", ok=None)
        if p.returncode == 0:
            return {"state": "exported", "commit": sha, "attempts": attempts, "paths": paths}
        err = (p.stderr or p.stdout).strip()
        if self._out("rev-parse", "HEAD") == sha:  # MUT:undo — 되돌린다: 로컬 커밋 취소, 파일은 작업 트리에 그대로
            self._git("reset", "-q", "--soft", parent)
            self._git("reset", "-q", "--", *paths)
        if undo is not None:
            undo()
        if not any(m in err for m in RACE_MARKERS):  # 경합이 아니라 다른 실패(인증·네트워크) — 다시 돌지 않는다
            return {"state": "blocked", "reason": "push_failed", "detail": err[:300]}
        return None

    # ── 검토 브랜치 (HYO-158, 사용자 11/2) ───────────────────────────
    def push_branch(self, paths, branch, message):
        """새 ADR 파일들을 origin/main 위의 커밋 1개로 만들어 `branch`에 push한다 — 검토 PR용. 작업 사본·HEAD·스테이징은 건드리지 않는다
        (임시 index로 트리를 만든다). main으로는 내지 않고, 이미 원격에 있는 브랜치는 덮지 않는다. {"state": "pushed", "commit", "branch"} 또는 blocked."""
        if self.dry_run:  # MUT:dry_run_branch
            return {"state": "skipped", "reason": "dry_run"}
        paths = list(paths)
        try:
            if not branch or branch in (self.branch, "HEAD") or branch.startswith(("-", "refs/")):  # MUT:branch_not_main
                raise ExportRefused(f"검토 브랜치 이름이 아니다: {branch!r}")
            f = self._git("fetch", self.remote, ok=None)
            if f.returncode:
                return {"state": "blocked", "reason": "fetch_failed", "detail": f.stderr.strip()[:200]}
            base = self._out("rev-parse", f"{self.remote}/{self.branch}")
            for rel in paths:
                if not ALLOW_ADR.match(rel):  # MUT:branch_allowlist
                    raise ExportRefused(f"검토 브랜치에는 새 ADR 파일만: {rel}")
                if self._git("cat-file", "-e", f"{base}:{rel}", ok=None).returncode == 0:  # MUT:branch_new_only
                    raise ExportRefused(f"원격 main에 이미 있는 ADR 파일이다: {rel}")
            blobs = {rel: self._out("hash-object", "-w", "--", rel) for rel in paths}
            return self._push_commit(base, blobs, branch, message)
        except ExportRefused as e:
            return {"state": "blocked", "reason": "refused", "detail": str(e)}

    def remote_texts(self, rels):
        """origin/main에 있는 파일들의 글({상대 경로: 글 | None(없음)}) — fetch한 뒤 object에서 바로 읽는다 (작업 사본 무변경, status 정리 PR의 바탕, HYO-247)."""
        if self.dry_run:  # MUT:dry_run_remote_texts
            raise ExportRefused("dry-run·eval에서는 git을 부르지 않는다: git fetch")
        f = self._git("fetch", self.remote, ok=None)
        if f.returncode:
            raise ExportRefused(f"fetch 실패: {f.stderr.strip()[:200]}")
        base = f"{self.remote}/{self.branch}"
        out = {}
        for rel in rels:
            p = self._git("show", f"{base}:{rel}", ok=None)
            out[rel] = p.stdout if p.returncode == 0 else None
        return out

    def push_edits(self, texts, branch, message):
        """이미 origin/main에 있는 ADR 파일들의 **고친 글**({상대 경로: 글})을 origin/main 위의 커밋 1개로 만들어 `branch`에 push한다 —
        status 정리 PR용 (HYO-247). `push_branch`와 같이 작업 사본·HEAD·스테이징은 건드리지 않고(글은 object로 바로 쓴다) main으로는 내지 않는다.
        새 파일은 안 된다(수정만) · 허용 목록은 ADR 파일뿐. {"state": "pushed", "commit", "branch"} 또는 blocked."""
        if self.dry_run:  # MUT:dry_run_edits
            return {"state": "skipped", "reason": "dry_run"}
        try:
            if not branch or branch in (self.branch, "HEAD") or branch.startswith(("-", "refs/")):  # MUT:edits_branch_not_main
                raise ExportRefused(f"브랜치 이름이 아니다: {branch!r}")
            if not texts:
                raise ExportRefused("고칠 파일이 없다")
            f = self._git("fetch", self.remote, ok=None)
            if f.returncode:
                return {"state": "blocked", "reason": "fetch_failed", "detail": f.stderr.strip()[:200]}
            base = self._out("rev-parse", f"{self.remote}/{self.branch}")
            blobs = {}
            for rel, text in texts.items():
                if not ALLOW_ADR.match(rel):  # MUT:edits_allowlist
                    raise ExportRefused(f"ADR 파일만: {rel}")
                if self._git("cat-file", "-e", f"{base}:{rel}", ok=None).returncode:  # MUT:edits_existing_only
                    raise ExportRefused(f"원격 main에 없는 ADR 파일이다 (수정만 한다): {rel}")
                tmp = os.path.join(self._out("rev-parse", "--absolute-git-dir"), f"radar-edit-{os.getpid()}.txt")
                try:
                    with open(tmp, "w", encoding="utf-8", newline="") as fh:
                        fh.write(text)
                    blobs[rel] = self._out("hash-object", "-w", "--no-filters", "--", tmp)
                finally:
                    if os.path.exists(tmp):
                        os.remove(tmp)
            return self._push_commit(base, blobs, branch, message)
        except ExportRefused as e:
            return {"state": "blocked", "reason": "refused", "detail": str(e)}

    def _push_commit(self, base, blobs, branch, message):
        """base 트리에 blobs({경로: object})를 얹은 커밋 1개를 `branch`로 push한다 (임시 index — 작업 사본 무변경). 이미 있는 브랜치는 덮지 않는다."""
        if self._git("ls-remote", "--exit-code", "--heads", self.remote, branch, ok=None).returncode == 0:
            return {"state": "blocked", "reason": "branch_exists", "branch": branch}
        idx = os.path.join(self._out("rev-parse", "--absolute-git-dir"), f"radar-branch-{os.getpid()}.index")
        env = {"GIT_INDEX_FILE": idx}
        try:
            self._git("read-tree", base, env=env)
            for rel, blob in blobs.items():
                self._git("update-index", "--add", "--cacheinfo", f"100644,{blob},{rel}", env=env)
            tree = self._git("write-tree", env=env).stdout.strip()
        finally:
            if os.path.exists(idx):
                os.remove(idx)
        sha = self._out("commit-tree", tree, "-p", base, "-m", message)
        p = self._git("push", self.remote, f"{sha}:refs/heads/{branch}", ok=None)
        if p.returncode:
            return {"state": "blocked", "reason": "push_failed", "detail": (p.stderr or p.stdout).strip()[:300]}
        return {"state": "pushed", "commit": sha, "branch": branch, "base": base, "paths": list(blobs)}

    # ── 기록 커밋 (사용자 10/26) ─────────────────────────────────────
    def publish_record(self, paths, message, *, only_record):
        """이미 있는 ADR의 기록용 칸만 바뀐 파일들을 커밋 1개로 main에 push한다 — revisit 직후 `revisit_last_checked` (radar.py decide --apply).
        사람 승인 없이 나가는 유일한 길이라 좁게 연다: 추적 중인 ADR 파일만 · 수정(M)만 · 내용은 only_record가 통과시킨 것만.
        only_record(rel, head_text, work_text) → 오류 문자열 | None — 무엇이 기록용 칸인지는 hitl이 안다.
        원격이 앞서 있으면 sync(ff)가 먼저다. 사람이 같은 파일을 고쳐 push했으면 ff가 막히고 커밋하지 않는다 — 기록은 작업 트리에 남는다."""
        if self.dry_run:  # MUT:dry_run_record
            return {"state": "skipped", "reason": "dry_run"}
        paths = list(paths)
        if not paths:
            return {"state": "skipped", "reason": "nothing"}
        try:
            for rel in paths:
                if not (ALLOW_ADR.match(rel) and self.is_tracked(rel)):  # MUT:record_tracked
                    raise ExportRefused(f"기록 커밋은 이미 있는 ADR 파일만: {rel}")
            attempts = 0
            while attempts < self.max_attempts:
                attempts += 1
                s = self.sync()
                if s["state"] != "ok":
                    return {**s, "state": "blocked"}
                self._hook("synced")
                if self._staged():  # MUT:record_prestaged
                    raise ExportRefused(f"스테이징에 이미 변경이 있다: {sorted(self._staged())}")
                for rel in paths:  # sync 뒤의 HEAD와 비교한다 — 그 사이 원격이 바꾼 칸이 기록 커밋에 실려 나가지 않게
                    head = self._git("show", f"HEAD:{rel}").stdout
                    try:
                        with open(os.path.join(self.root, *rel.split("/")), encoding="utf-8") as f:
                            err = only_record(rel, head, f.read())
                    except OSError as e:
                        raise ExportRefused(f"기록 파일을 못 읽었다: {rel} — {e}")
                    if err:  # MUT:record_only
                        raise ExportRefused(f"기록용 칸 밖의 변경: {rel} — {err}")
                self._git("add", "--", *paths)
                staged = self._staged()
                bad = sorted(rel for rel, st in staged.items() if rel not in paths or st != "M")
                if bad:  # MUT:record_staged
                    raise ExportRefused(f"기록 커밋에 수정 말고 다른 변경이 섞였다: {bad}")
                r = self._commit_push(paths, message, attempts)
                if r is not None:
                    return r
            return {"state": "blocked", "reason": "push_rejected", "attempts": attempts}
        except ExportRefused as e:
            return {"state": "blocked", "reason": "refused", "detail": str(e)}
