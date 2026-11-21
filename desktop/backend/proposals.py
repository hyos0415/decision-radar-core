"""Decisions 「제안」 정리 (HYO-247) — 제안(proposed) ADR마다 지난 실험 · 남은 일 · 추천 status를 **코드 규칙으로** 보이고,
사람이 고른 status를 ADR repo의 PR 하나로 묶는다. 이 모듈은 순수 규칙·글 고치기만 안다 (IO는 service.py).

추천은 표시일 뿐이다 — status는 사람만 바꾼다 (R8). 모델은 쓰지 않는다. 규칙은 이 순서이고 처음 맞는 것 하나만 낸다:
  1. affected repo가 감시 대상(radar-targets.json)에 하나도 없다                     → rejected 후보
  2. 의존성 릴리스 대응 결정 + 대상 repo manifest에 고정 줄이 없다(의존성을 뺐다)   → superseded 후보 (대체한 결정 번호는 사람이 고른다)
  3. 의존성 릴리스 대응 결정 + 실험 통과 + 고정 버전이 이미 그 버전                 → adopted
  4. 모델 후보(임베딩 레시피) + 실험 결과 「안 바꿈」(구분 안 됨 · 못함)             → hold
  5. 그 밖                                                                          → 추천 없음 (제안 유지)
스텁 실험(실제로 돌리지 않은 흉내)은 근거로 세지 않는다.

PR 쪽 규칙 (adr #43 · #49 · #50이 손으로 해 온 것 그대로): frontmatter의 status만 바꾸고, 제목 아래에 `> 날짜 채택 — 사용자 결정. 이유` 한 줄을 넣는다.
대체됨이면 `N(제목)이 대체한다`를 적고 재검토 조건의 `watch: always`를 뗀다 (주간 revisit이 확인하지 않게).
"""
import datetime as dt
import re

import yaml

from pipeline import experiment, tryout

STATUSES = ("adopted", "rejected", "hold", "superseded")
LABEL = {"adopted": "채택", "rejected": "기각", "hold": "보류", "superseded": "대체됨"}
NOT_CHANGED = ("indistinguishable", "worse")  # 임베딩 비교 판정 중 「안 바꿈」 (arena.compare_embed.VERDICTS)
MAX_REASON = 600
_FM = re.compile(r"\A---\s*\n(.*?)\n---[ \t]*\n", re.S)
_H1 = re.compile(r"^# .+$", re.M)
_WATCH = re.compile(r"^[ \t]*watch:[ \t]*always[ \t]*\r?\n", re.M)


class ProposalError(ValueError):
    """입력이 틀렸다 · 그 결정에 적용할 수 없다 (서비스가 400 · 409로 바꾼다)."""


# ── 추천 ────────────────────────────────────────────────────────

def pin_state(adr, root):
    """의존성 릴리스 결정의 대상 repo에서 그 패키지의 고정 상태 (읽기만) — 올려 보기 레시피가 읽는 것과 같은 manifest.
    {"state": "pinned", "from": 버전, "where": 파일} · {"state": "no_pin", "where": 파일들} · {"state": "unknown", "reason": 이유}"""
    try:
        targets, checks = experiment._configs(root)
    except (OSError, ValueError) as e:
        return {"state": "unknown", "reason": f"설정을 못 읽었다: {e}"}
    if checks is None:
        return {"state": "unknown", "reason": "검사 설정(radar-checks.json)이 없어 고정 줄을 어디서 찾을지 모른다"}
    try:
        repo, _comp, check = tryout.choose_target(adr, targets, checks)
    except ValueError as e:
        return {"state": "unknown", "reason": str(e)}
    dep = tryout.npm_dep(targets[repo], check.get("npm"), adr["technology"])
    if dep:
        if not dep["from"]:
            return {"state": "unknown", "reason": f"{dep['lock']}에 {dep['name']} 항목이 없어 설치 버전을 모른다"}
        return {"state": "pinned", "from": dep["from"], "where": dep["manifest"], "repo": repo}
    manifests = check.get("manifests") or []
    if not manifests and not check.get("npm"):
        return {"state": "unknown", "reason": f"{repo}의 검사 설정에 manifest가 없다"}
    _, pins = tryout.bump_all(targets[repo], manifests, [(adr["technology"], "0")])
    if pins:
        return {"state": "pinned", "from": pins[0]["from"], "where": pins[0]["manifest"], "repo": repo}
    return {"state": "no_pin", "where": ", ".join(manifests) or "package.json", "repo": repo}


def _real(exps):
    """실제로 돌린 실험만 (스텁 흉내 제외), 최근 것 먼저."""
    return [e for e in exps if not e.get("stub")]


def recommend(adr, *, target_repos, recipe, pin, exps):
    """추천 {status, reason} | None. adr = tryout.read_adr 모양, target_repos = 감시 대상 repo 이름들, recipe = 실험 레시피 id | None,
    pin = `pin_state` 결과 | None (의존성 릴리스가 아니면), exps = 그 결정의 지난 실험 (최근 먼저)."""
    repos = [a.get("repo") for a in adr.get("affected") or [] if a.get("repo")]
    if target_repos and repos and not any(r in target_repos for r in repos):
        return {"status": "rejected", "reason": f"affected repo({', '.join(repos)})가 감시 대상(radar-targets.json)에 없다 — 레이더가 볼 수 없는 결정이다"}
    real = _real(exps)
    last = real[0] if real else None
    if recipe == "dependency" and pin:
        if pin["state"] == "no_pin":
            return {"status": "superseded", "reason": f"{pin['repo']}의 {pin['where']}에 {adr['technology']} 고정 줄이 없다 — 의존성을 뺐다. 대체한 결정 번호를 골라야 해요"}
        version = tryout.release_version(adr)
        if pin["state"] == "pinned" and version and pin["from"] == version and last and last.get("recipe") == "dependency" and last.get("ok"):
            return {"status": "adopted", "reason": f"실험 통과({str(last.get('at'))[:10]}) · {pin['where']}의 고정 버전이 이미 {version}이다"}
    if recipe == "embedding" and last and last.get("verdict") in NOT_CHANGED:
        return {"status": "hold", "reason": f"모델 후보 · 실험 결과 「안 바꿈」({last.get('verdict_text') or last.get('verdict')})"}
    return None


def remaining(adr, *, plan, pin, exps):
    """남은 일 한 줄 | None — 코드로 읽히는 것만 (실험 안 해 봄 · 깨짐 · 통과했는데 아직 안 올림)."""
    real = _real(exps)
    last = real[0] if real else None
    if plan.get("recipe") is None:
        return "맞는 실험 레시피가 없어요 — 직접 보고 정해야 해요"
    if last is None:
        return "실험 안 해 봄" if plan.get("ready") else f"실험을 아직 못 돌려요 — {plan.get('reason') or '이유 불명'}"
    if not last.get("ok") and plan.get("recipe") == "dependency":
        return f"실험이 통과하지 못했어요 — {last.get('verdict_text') or last.get('verdict')}"
    if plan.get("recipe") == "dependency" and last.get("ok") and pin and pin["state"] == "pinned":
        version = tryout.release_version(adr)
        if version and pin["from"] != version:
            return f"실험은 통과했는데 고정 버전이 아직 {pin['from']}이에요 — 올리는 PR이 남았어요"
    return None


def age_days(date):
    """ADR 날짜(YYYY-MM-DD) → 며칠 됐나. 못 읽으면 None."""
    try:
        return max(0, (dt.date.today() - dt.date.fromisoformat(str(date)[:10])).days)
    except (TypeError, ValueError):
        return None


# ── 글 고치기 ────────────────────────────────────────────────────

def front_matter(text):
    m = _FM.match(text)
    if not m:
        return {}
    try:
        d = yaml.safe_load(m.group(1))
    except yaml.YAMLError:
        return {}
    return d if isinstance(d, dict) else {}


def title_of(text):
    m = _H1.search(text)
    return m.group(0)[2:].strip() if m else ""


def clean_reason(reason):
    """이유는 한 줄 — 앞뒤 공백을 떼고, 비었거나 줄이 여럿이거나 너무 길면 거부."""
    r = (reason or "").strip()
    if not r:
        raise ProposalError("이유를 한 줄 적어 주세요")
    if "\n" in r or "\r" in r:
        raise ProposalError("이유는 한 줄로 적어 주세요")
    if len(r) > MAX_REASON:
        raise ProposalError(f"이유는 {MAX_REASON}자 안으로 적어 주세요")
    return r


def apply_status(text, status, reason, *, today, replaced_by=None, replaced_title=None):
    """ADR 글 → status를 바꾼 글. proposed가 아니면 거부. 대체됨이면 watch: always를 뗀다 (떼지 못하면 거부)."""
    if status not in STATUSES:
        raise ProposalError(f"status는 {list(STATUSES)} 중 하나")
    m = _FM.match(text)
    if not m:
        raise ProposalError("frontmatter가 없다")
    fm = m.group(1)
    cur = re.search(r"^status:[ \t]*(\S+)[ \t]*$", fm, re.M)
    if not cur:
        raise ProposalError("frontmatter에 status 줄이 없다")
    if cur.group(1) != "proposed":
        raise ProposalError(f"이미 {cur.group(1)}이다 — 제안(proposed)만 정리한다")
    reason = clean_reason(reason)
    if status == "superseded":
        if not replaced_by:
            raise ProposalError("대체됨은 대체한 결정 번호가 필요해요")
        note = f"> {today} 대체됨 — {replaced_by}({replaced_title or '?'})이 대체한다. 사용자 결정. {reason}"
        fm2 = _WATCH.sub("", fm + "\n")[:-1]
        left = [c for c in (yaml.safe_load(fm2) or {}).get("revisit_when") or [] if isinstance(c, dict) and c.get("watch")]
        if left:
            raise ProposalError("재검토 조건의 watch를 떼지 못했다 (한 줄 형식이 아니다) — ADR 파일에서 직접 고쳐 주세요")
        fm = fm2
    else:
        if replaced_by:
            raise ProposalError("대체한 결정 번호는 대체됨일 때만 받는다")
        note = f"> {today} {LABEL[status]} — 사용자 결정. {reason}"
    fm = re.sub(r"^status:[ \t]*\S+[ \t]*$", f"status: {status}", fm, count=1, flags=re.M)
    body = text[m.end():]
    h1 = _H1.search(body)
    if not h1:
        raise ProposalError("제목(# …) 줄이 없다")
    eol = body.find("\n", h1.end())
    head, rest = (body, "") if eol < 0 else (body[:eol + 1], body[eol + 1:])
    if not head.endswith("\n"):
        head += "\n"
    return f"---\n{fm}\n---\n{head}\n{note}\n{rest}"


def pr_text(changes, *, today, branch_note=None):
    """(제목, 본문) — 제목은 adr 저장소의 status 커밋 모양(`status: 0024 채택 — …`), 본문 머리는 메모 한 줄."""
    pieces = [f"{c['adr']} {LABEL[c['status']]}" for c in changes]
    if len(changes) == 1:
        title = f"status: {pieces[0]} — {changes[0]['reason'][:60]} (사용자 결정 {today})"
    else:
        title = f"status: 제안 {len(changes)}건 정리 — {' · '.join(pieces)} (사용자 결정 {today})"
    lines = ["Decision Radar 앱에서 사람이 고른 status — merge가 곧 결정이다 (R8, 앱은 ADR 파일을 직접 고치지 않고 이 PR까지만 낸다).", ""]
    for c in changes:
        extra = f" · {c['replaced_by']}이 대체" if c.get("replaced_by") else ""
        lines.append(f"- **{c['adr']}** {c['title']}: proposed → **{c['status']}**{extra} — {c['reason']}")
    lines += ["", "- close하면 아무것도 바뀌지 않는다 (제안 유지)"]
    if any(c["status"] == "superseded" for c in changes):
        lines.append("- 대체됨은 재검토 조건의 `watch: always`를 뗐다 (adr #43과 같다)")
    return title, "\n".join(lines) + "\n"


def branch_name(changes, today):
    ids = "-".join(sorted(c["adr"] for c in changes))
    return f"status/{today.replace('-', '')}-{ids}"[:80]

