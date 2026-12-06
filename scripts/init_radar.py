"""처음 설정 (HYO-274) — 실사용에 필요한 두 레포(결정 기록 ADR repo · 수집 스냅숏 data repo)의 뼈대를 만든다.

  python scripts/init_radar.py --target ../my-project [--target ../other-project] [--adr ../adr] [--snapshots ../radar-snapshots]

만드는 것 (이미 있으면 덮어쓰지 않고 「있음, 건너뜀」):
  ADR repo      docs/adr/README.md · radar-targets.json · radar-profile.yaml · radar-stack-extra.json · README.md
  data repo     README.md(폴더 형식) · tiers.json · first_seen.jsonl
각 폴더가 git 사본이 아니면 `git init -b main`을 하고, 커밋이 하나도 없으면 첫 커밋을 만든다 (앱 실사용 모드는 main 브랜치를 본다).

하지 않는 것: 원격(remote) 만들기 · push. 원격은 GitHub에서 비공개 repo를 직접 만들고 아래 안내대로 붙인다.
표준 라이브러리만 쓴다 — macOS · Windows 같은 코드.
"""
import argparse
import datetime as dt
import json
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

ADR_README = """# 결정 기록 (ADR repo)

Decision Radar가 읽고 쓰는 기술 결정 기록 저장소입니다. 이 폴더가 git 사본의 맨 위여야 하고, 브랜치는 `main`, 원격(origin)이 있어야 데스크톱 앱 실사용 모드가 열립니다.

| 경로 | 무엇 |
|---|---|
| `docs/adr/NNNN-*.md` | 결정 기록 1건 = 파일 1개. 형식은 `docs/adr/README.md` |
| `radar-targets.json` | 스택을 읽을 대상 repo 목록 (이 폴더 기준 상대 경로) |
| `radar-profile.yaml` | 「새로 볼 만한 것」을 고르는 관심사 |
| `radar-stack-extra.json` | 매니페스트에 없는 기술(모델 · 서비스) 추가분 (선택 · 기본은 빈 목록) |

`status`는 사람만 바꿉니다. 도구는 새 초안을 `proposed`로 만들 때 말고는 쓰지 않습니다.
"""

ADR_DOCS_README = """# docs/adr

결정 기록 1건 = 파일 1개. 파일 이름은 `NNNN-kebab-title.md` (4자리 번호, 예: `0001-use-sqlite.md`). 번호는 이어서 붙입니다.

## 형식

머리말(frontmatter, YAML) + 본문. 처음에는 한 건 직접 써 보는 것이 가장 빠릅니다.

```markdown
---
status: adopted            # proposed | adopted | rejected | hold | revisit | superseded
date: 2026-01-15
technology: SQLite
use: 로컬 캐시 저장소        # 이 결정이 다루는 용도 — 같은 용도면 같은 문구를 씁니다
affected:
- repo: my-project
  component: cache
evidence:
- url: sqlite.org/whentouse.html
  source_type: official_doc  # official_doc | release_note | repo | paper | ... (community는 근거가 될 수 없음)
revisit_when:                # 기각 · 보류한 결정은 「언제 다시 볼지」를 적습니다
- id: c1
  check_type: web            # web | repo | numeric | human
  condition: 동시 쓰기를 공식 지원한다고 발표한다
  source_hint: sqlite.org/changes.html
  watch: always              # 채택한 뒤에도 계속 볼 조건이면
---

# 로컬 캐시에 SQLite를 쓴다

## Context and Problem Statement
...

## Decision Outcome
...

## Research Note
링크 없는 주장 · 커뮤니티 출처 · 모델이 한 말. 근거가 아닙니다.
```

- `status`는 사람만 바꿉니다. 도구가 만든 초안은 `proposed`로 시작합니다. 앱에서 초안을 승인하거나 검토 PR을 merge하면 결정 기록이 `status: proposed`로 생길 뿐이고, 승인한 뒤에도 `proposed`로 남는 것이 정상입니다(검토 PR을 close하면 기각으로 기록합니다). 채택 · 기각 · 보류는 별도의 사람 결정입니다. 앱의 Decisions 「제안」에서 status PR로 바꾸거나 이 파일의 `status`를 직접 고칩니다.
- 자세한 필드 규칙은 Decision Radar 레포의 `.claude/skills/jhs-decisions/references/schema.md`.
- 이 폴더가 비어 있어도 앱과 주간 사슬은 돕니다. 결정이 쌓일수록 「이미 정한 것」을 걸러 낼 수 있습니다.
"""

PROFILE = """# Decision Radar 프로필 — 「새로 볼 만한 것」을 고르는 관심사.
#
# - 스택(대상 repo의 의존성) · ADR의 문제 · 살아 있는 재검토 조건은 여기 적지 않습니다 — 실행마다 자동으로 계산합니다
# - 필드: topic · description 필수 / examples · not 권장 / aliases · priority(high · normal · low, 기본 normal) · relates_to · why 선택
#   id · added · review_after(added+28일) · active는 자동으로 채우고 고칠 수 있습니다. 지우지 말고 active: false로 끕니다
# - relates_to는 `repo:<대상 이름>` 또는 `adr:<번호>` 형식
# - 모르는 필드는 오류입니다 (오타가 조용히 무시되지 않게)
# - 바꿀 때마다 version을 올립니다
#
# 아래는 예시입니다. 자기 관심사로 바꾸세요 (처음에는 2~5개면 충분합니다).
version: 1
interests:
  - id: web-framework
    topic: 웹 프레임워크 업데이트
    description: 쓰는 웹 프레임워크(백엔드 · 프런트엔드)의 주요 버전 · 호환 깨짐 · 지원 종료 소식
    examples: [Django, FastAPI, React]
    not: [튜토리얼, 입문 강의]
    aliases: [web framework, breaking change, major release]
    priority: normal
  - id: database-client
    topic: 데이터베이스 클라이언트 · 드라이버
    description: 쓰는 데이터베이스의 클라이언트 라이브러리 · ORM · 마이그레이션 도구의 새 버전과 보안 공지
    examples: [SQLAlchemy, psycopg, Prisma]
    aliases: [ORM, database driver, migration]
    priority: normal
  - id: auth-library
    topic: 인증 · 권한 라이브러리
    description: 로그인 · 토큰 · OAuth를 다루는 라이브러리의 보안 수정과 사용 방식이 바뀌는 릴리스
    examples: [OAuth, JWT 라이브러리]
    aliases: [authentication, authorization, session, security advisory]
    priority: normal
"""

STACK_EXTRA = "[]\n"

DATA_README = """# 수집 스냅숏 (data repo)

Decision Radar의 주간 사슬(`python -m collector.weekly`)이 쓰고, 데스크톱 앱 실사용 모드가 읽는 **기계가 쓰는 저장소**입니다.
손으로 고치는 것은 `tiers.json`의 `overrides`뿐입니다. 나머지는 사슬이 만듭니다.
Reddit · HN 글 본문 같은 남의 글 원자료가 들어가므로 **비공개 repo로 둡니다**.

## 한 주 = 폴더 하나 (`corpus@<ISO 주차>`)

```
2026-W41/
  manifest.json      버전 · 지난 주 · 실행 목록 · 수집기 커밋 · 출처별 건수 · 페이지 상태 · 빠진 주 · items 해시
  items.jsonl        수집 항목 한 줄에 하나 (first_seen · new 포함)
  source-health.json 출처 건강 검사에서 걸린 것만 (이상이 없으면 없을 수 있음)
  pages/<출처>/…     벤더 페이지 전문
  runs/<실행>.json   수집기 실행 기록 원본
first_seen.jsonl     항목 id → 처음 본 주차 (추가만 한다)
```

- 한 주를 얼린 뒤에는 고치지 않습니다. 같은 주를 다시 얼리면 거부합니다.
- `new: false`는 지난 주들에 이미 나온 항목입니다. 지우지 않고 표시만 합니다.

## 사슬이 게시하는 것

```
detect/<주>/         데스크톱 앱이 읽는 detect 입력 (feed.json 등) — 경로는 앱과의 고정 약속
revisit/<주>/        결정 기록의 재검토 조건이 가리키는 출처를 그 주에 받아 둔 것
topics/<주>.json     그 주의 화제
tiers.json           내 스택의 기술별 중요도 등급 (아래)
```

게시는 이 세 폴더와 `tiers.json`만 커밋 · push합니다. 이미 커밋된 주는 다시 만들지 않습니다.

## tiers.json

```json
{"version": 1, "technologies": {}, "overrides": {}}
```

- `technologies`: 주간 사슬의 등급 단계(`weekly-tiers`)가 채웁니다. 대상 repo의 의존성이 바뀐 기술만 다시 분류합니다.
- `overrides`: 사람이 등급을 고칠 때 씁니다. 자동 분류보다 우선합니다.
- 비워 두고 시작해도 됩니다. 첫 실행에서 채워집니다.

## 처음 쓰는 법

이 폴더는 Decision Radar 레포의 `scripts/init_radar.py`가 만들었습니다. 원격을 붙이는 법과 첫 실행은 그 레포 README의 「처음 설정」을 봅니다.
한 기기에서만 주간 사슬을 돌립니다 — 두 기기가 같은 주를 얼리면 두 번째는 거부되고 push가 엇갈립니다.
"""

TIERS = '{"version": 1, "technologies": {}, "overrides": {}}\n'


def say(msg=""):
    print(msg)


def write_new(path, text, rel=None):
    """없을 때만 쓴다. → 만들었으면 True."""
    path = Path(path)
    label = rel or path.name
    if path.exists():
        say(f"  있음, 건너뜀  {label}")
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    say(f"  만듦          {label}")
    return True


def git(repo, *args, env=None):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8",
                          env={**os.environ, **(env or {})})


def ensure_git(repo, label):
    """git 사본이 아니면 `git init -b main`. 이미 사본이면 건드리지 않고 브랜치만 알린다. 원격은 만들지 않는다."""
    top = git(repo, "rev-parse", "--show-toplevel")
    if top.returncode == 0 and os.path.samefile(top.stdout.strip(), repo):
        say("  있음, 건너뜀  git 사본")
        branch = git(repo, "rev-parse", "--abbrev-ref", "HEAD")
        if branch.returncode == 0 and branch.stdout.strip() not in ("main", "HEAD"):
            say(f"  주의          브랜치가 main이 아니다 ({branch.stdout.strip()}) — 실사용 모드는 main을 요구한다")
        return
    if top.returncode == 0:
        say(f"  주의          {repo}는 다른 git 사본({top.stdout.strip()}) 안에 있다 — 맨 위가 이 폴더여야 한다. git init을 하지 않았다")
        return
    r = git(repo, "init", "-q", "-b", "main")
    if r.returncode != 0:
        raise SystemExit(f"git init 실패 ({label}): {r.stderr.strip()}")
    say("  만듦          git 사본 (main)")


def first_commit(repo, message):
    """커밋이 하나도 없을 때만 첫 커밋. git 사용자 설정이 없으면 이 커밋에만 임시 이름을 쓴다."""
    if git(repo, "rev-parse", "--verify", "-q", "HEAD").returncode == 0:
        return
    if git(repo, "rev-parse", "--is-inside-work-tree").returncode != 0:
        return
    git(repo, "add", "-A")
    env = {}
    if not git(repo, "config", "user.name").stdout.strip():
        env.update(GIT_AUTHOR_NAME="Decision Radar", GIT_COMMITTER_NAME="Decision Radar")
    if not git(repo, "config", "user.email").stdout.strip():
        env.update(GIT_AUTHOR_EMAIL="radar@example.invalid", GIT_COMMITTER_EMAIL="radar@example.invalid")
    r = git(repo, "commit", "-q", "-m", message, env=env)
    say("  만듦          첫 커밋" if r.returncode == 0 else f"  주의          첫 커밋 실패: {r.stderr.strip()[:200]}")


def target_entry(spec, adr, today):
    """`--target <폴더>` 또는 `이름=폴더` → radar-targets.json 한 줄. path는 ADR repo 기준 상대(같은 드라이브가 아니면 절대) 경로, 구분자는 /."""
    name, sep, folder = spec.partition("=")
    if not sep:
        name, folder = "", spec
    root = Path(folder).expanduser().resolve()
    name = name or root.name
    try:
        rel = os.path.relpath(root, adr)
    except ValueError:                      # Windows: 다른 드라이브
        rel = str(root)
    return {"repo": name, "path": rel.replace("\\", "/"), "added": today}, root


def init_adr(adr, targets, today):
    say(f"\nADR repo: {adr}")
    adr.mkdir(parents=True, exist_ok=True)
    ensure_git(adr, "ADR repo")
    write_new(adr / "README.md", ADR_README)
    write_new(adr / "docs" / "adr" / "README.md", ADR_DOCS_README, "docs/adr/README.md")
    entries = []
    for spec in targets:
        e, root = target_entry(spec, adr, today)
        entries.append(e)
        if not root.is_dir():
            say(f"  주의          대상 폴더가 아직 없다: {root} — 주간 사슬은 폴더가 없으면 그 repo를 건너뛴다")
    write_new(adr / "radar-targets.json", json.dumps(entries, ensure_ascii=False, indent=1) + "\n")
    if not entries:
        say("  주의          --target이 없어 대상 목록이 비어 있다 — radar-targets.json에 대상 repo를 적는다 "
            "({\"repo\": \"이름\", \"path\": \"../폴더\"})")
    write_new(adr / "radar-profile.yaml", PROFILE)
    write_new(adr / "radar-stack-extra.json", STACK_EXTRA)
    first_commit(adr, "초기 설정: 결정 기록 repo 뼈대 (scripts/init_radar.py)")


def init_snapshots(snap):
    say(f"\n수집 스냅숏 data repo: {snap}")
    snap.mkdir(parents=True, exist_ok=True)
    ensure_git(snap, "data repo")
    write_new(snap / "README.md", DATA_README)
    write_new(snap / "tiers.json", TIERS)
    write_new(snap / "first_seen.jsonl", "")
    first_commit(snap, "초기 설정: 수집 스냅숏 repo 뼈대 (scripts/init_radar.py)")


def next_steps(adr, snap):
    win = os.name == "nt"
    py = ".venv\\Scripts\\python" if win else ".venv/bin/python"
    setv = (lambda k, v: f'$env:{k} = "{v}"') if win else (lambda k, v: f'export {k}="{v}"')
    default_adr = (REPO.parent / "adr").resolve()
    default_snap = (REPO.parent / "radar-snapshots").resolve()
    say("\n다음 순서 (원격은 만들지도 push하지도 않았다 — 아래를 직접 한다)")
    say("1. GitHub에서 **비공개** repo 두 개를 만든다 (빈 repo, README 없이). 이름은 자유")
    say("2. 원격을 붙이고 처음 한 번 올린다")
    say(f"     git -C {adr} remote add origin <ADR repo 주소>")
    say(f"     git -C {adr} push -u origin main")
    say(f"     git -C {snap} remote add origin <data repo 주소>")
    say(f"     git -C {snap} push -u origin main")
    say("3. 폴더를 기본 위치(이 레포 옆 ../adr · ../radar-snapshots)에 두지 않았다면 환경 변수로 알린다")
    shown = False
    for key, val, default in (("RADAR_REAL_ADR", adr, default_adr), ("RADAR_TARGETS", adr / "radar-targets.json", default_adr / "radar-targets.json"),
                              ("RADAR_PROFILE", adr / "radar-profile.yaml", default_adr / "radar-profile.yaml"),
                              ("RADAR_ADR_DIR", adr / "docs" / "adr", default_adr / "docs" / "adr"),
                              ("RADAR_SNAPSHOT_REPO", snap, default_snap), ("RADAR_TIERS", snap / "tiers.json", default_snap / "tiers.json")):
        if Path(val).resolve() != Path(default).resolve():
            say(f"     {setv(key, val)}")
            shown = True
    if not shown:
        say("     (기본 위치라 필요 없다)")
    say("4. 주간 사슬이 부를 명령을 미리 본다 (모델 · 네트워크 없음)")
    say(f"     {py} -m collector.weekly --dry-run")
    say("5. 예약 환경을 확인한다 (등록은 안 함) — 구독 로그인된 claude · git 원격 · 대상 폴더")
    if sys.platform == "darwin":
        say(f"     {py} -m collector.schedule_mac --check")
        say(f"     {py} -m collector.schedule_mac --install      # 확인이 통과하면 작업 둘을 등록: 화 16:00 주간 사슬 · 목 16:00 AWS What's New만")
    elif win:
        say("     powershell -ExecutionPolicy Bypass -File collector\\schedule_windows.ps1 -WeeklyDay Tuesday -WeeklyTime 16:00 -AwsDay Thursday -AwsTime 16:00")
    else:
        say("     (Linux 예약은 없다 — cron 등으로 `python -m collector.weekly`를 한 기기에서만 돌린다)")
    say("6. 앱을 실사용 모드로 연다 (주를 한 번 돌려 detect 입력이 생긴 뒤에 볼 것이 있다)")
    say(f"     {setv('RADAR_APP_MODE', 'real')}")
    say("     cd desktop && npm ci && npm run dev    # 시작 검사: ADR repo가 git 맨 위 · main · origin 있음 · docs/adr · radar-targets.json · claude CLI")
    say("\n매니페스트에 없는 기술(모델 id · 서비스)을 스택에 더하려면 ADR repo의 radar-stack-extra.json에 적는다 (README 「처음 설정」).")


def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="init_radar", description="Decision Radar 실사용 첫 설정 — ADR repo · 수집 스냅숏 repo 뼈대 (원격 · push 없음)")
    ap.add_argument("--adr", default=str(REPO.parent / "adr"), help="결정 기록 repo 폴더 (기본: 이 레포 옆 ../adr)")
    ap.add_argument("--snapshots", default=str(REPO.parent / "radar-snapshots"), help="수집 스냅숏 repo 폴더 (기본: 이 레포 옆 ../radar-snapshots)")
    ap.add_argument("--target", action="append", default=[], metavar="폴더 | 이름=폴더",
                    help="감시할 내 프로젝트 repo (여러 번 줄 수 있다). 이름을 생략하면 폴더 이름")
    ap.add_argument("--today", help="대상 목록에 적을 날짜 (기본: 오늘) — 테스트용")
    a = ap.parse_args(argv)
    adr, snap = Path(a.adr).expanduser().resolve(), Path(a.snapshots).expanduser().resolve()
    if adr == snap or adr in snap.parents or snap in adr.parents:
        raise SystemExit(f"두 폴더가 겹친다: {adr} · {snap}")
    init_adr(adr, a.target, a.today or dt.date.today().isoformat())
    init_snapshots(snap)
    next_steps(adr, snap)
    return 0


if __name__ == "__main__":
    sys.exit(main())
