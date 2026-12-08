"""주간 사슬 한 줄 — 수집 → 얼림 → 출처 건강 알림 → 등급 → 관문 → detect 입력 → revisit 출처 → 규제 감지 → 법무 메모 → 게시 (HYO-99 3단계 · HYO-159 · HYO-294 · HYO-305). Windows·macOS 같은 코드다.

  python -m collector.weekly [--from {collect,freeze,health,tiers,skill,gate,slots,interest,feed,revisit,regulation,legal,publish}] [--week YYYY-Www] [--gate 백엔드] [--no-push] [--dry-run]

실패 규칙: 수집 실패 → 그래도 얼린다(죽은 출처도 manifest에 남는다) · 얼림 실패 → 멈춤 · 등급 실패 → 계속 (키 없음은 weekly-tiers가 이미 건너뜀)
          · 출처 건강(HYO-172 — 검사는 얼릴 때 <주>/source-health.json, 이 단계는 Linear 알림) 실패 · LINEAR_API_KEY 없음 → 계속
          · 관문 실패(예: OPENAI_API_KEY 없음) → 멈춤, feed·게시 없음 · feed 실패 → 멈춤
          · 자리 질의 실패(구독 claude -p · HYO-168) → 계속 — detect 입력은 관문 몫만. 자리 프로필(ADR repo radar-slots.yaml)이 없으면 건너뜀
          · 관심사 질의 실패(구독 claude -p · HYO-187) → 계속 — interest.json만 없다. 관심사 프로필(radar-profile.yaml)이 없으면 건너뜀
          · 스킬 줄(합집합 HYO-167 — 기본 꺼짐, RADAR_UNION=on) → 관문 앞에서 skill@v1 라이브 detect → 원문 받기 → 합치기.
            실패하면 계속 — 관문 · 자리 질의 · detect 입력은 수집 항목만 (union-pipeline.md D6)
          · revisit 출처 실패(네트워크) → 계속 — detect 입력은 게시한다. 데스크톱 revisit은 가장 새 revisit/<주>/를 본다
          · 법무 메모(HYO-305 — 규제 신호 → 법무 역할 구독 claude -p → check_memo → Linear, 주 3건) 실패 → 계속. 규제 결과가 없으면 건너뜀.
            검사에 걸린 메모는 실패가 아니다(사람에게 안 보내고 버린 것). legal/<주>/를 같이 게시한다
          · 게시: radar-snapshots에 detect/<주>/가 이미 커밋돼 있으면 「이미 만듦」 — 덮어쓰지 않는다 (얼린 주를 고치지 않는 것과 같다).
            관문(유료 API)도 그 경우엔 돌리지 않는다. revisit/<주>/도 같다 — 이미 커밋돼 있으면 다시 받지 않고, detect만 커밋된 주에는 revisit만 더한다.
게시 경로 radar-snapshots/detect/<YYYY-Www>/feed.json 은 데스크톱 앱(desktop/backend/service.py _latest_feed)과의 고정 계약이다.
대상 레포 (HYO-162): 등급·관문은 작업 사본 대신 각 레포의 원격 기본 브랜치 HEAD를 읽는다(pipeline.basis — collector/out/targets/에 얕은 clone).
          관문의 판정 기준(레포별 커밋·우리 버전)은 run 폴더의 basis.json → detect/<주>/basis.json으로 같이 게시된다. 원격을 못 읽은 레포는 작업 사본으로 읽고 요약에 남긴다.
출력: collector/out/last-weekly-steps.log (단계 출력, 이어 쓰기) · last-weekly.json (요약). 종료 코드 0 = 멈춘 실패 없음.
예약 작업의 콘솔 출력(last-weekly.log)과 파일을 나눈다 — Windows는 PowerShell이 `*>`로 잡고 있는 파일에 자식이 쓰면 PermissionError다.
"""
import argparse
import datetime as dt
import json
import os
import subprocess
import sys
import time
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from collector import health, snapshot  # noqa: E402
from pipeline import agent, basis, slots_drift, union  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
STEP_LOG = "last-weekly-steps.log"  # 예약 작업 콘솔 로그(last-weekly.log)와 달라야 한다 — 위 머리말
STEPS = ["collect", "freeze", "health", "tiers", "skill", "gate", "slots", "interest", "feed", "topics", "revisit", "regulation", "legal",
         "publish"]
PUBLISHED = {"detect": "feed.json", "revisit": "index.json", "regulation": "index.json",
             "legal": "index.json"}  # 게시하는 폴더 → 다 만들어졌다는 표시 파일
TOPICS_DIR = "topics"  # radar-snapshots/topics/<주차>.json — 레인 C 화제 (HYO-127). 실사용 앱이 읽는다 (#399)
DEFAULT_GATE = "claude-cli/claude-haiku-5-5"  # W48(11/24)부터 구독 claude -p, 묶음 10 (HYO-169 — 11/22 뒤 Claude Pro만). W47까지 gpt-6.1-sol API


def default_gate(env=None):
    """관문 기본 백엔드 — RADAR_AGENT=codex면 codex-cli/<모델>, 아니면 DEFAULT_GATE (HYO-275). RADAR_GATE · --gate가 먼저다."""
    return DEFAULT_GATE if agent.current(env) == "claude" else agent.gate_default(env)


def gate_hint(gate):
    """관문 실패 때 볼 곳 — 엔진마다 다르다."""
    if gate.startswith("claude-cli/"):
        return "claude 로그인(`claude auth status`) · 경로(RADAR_CLAUDE_BIN — 맥은 `python -m collector.schedule_mac --check`) · 구독 한도"
    if gate.startswith("codex-cli/"):
        return "codex 로그인(`codex login status`) · 경로(RADAR_CODEX_BIN — 맥은 `python -m collector.schedule_mac --check`) · 구독 한도"
    return "OPENAI_API_KEY(.env) · 모델 이름"


def codex_exec_line(model, env=None):
    """RADAR_AGENT=codex일 때 모델 단계가 실제로 돌릴 `codex exec` 명령줄 (--dry-run 표시용 — 스키마 · 답 파일은 실행마다 임시 폴더). 프롬프트는 stdin."""
    from pipeline.importance import codex_backend
    env = os.environ if env is None else env
    b = env.get("RADAR_CODEX_BIN") or "codex"
    m = model[len(codex_backend.PREFIX):] if model.startswith(codex_backend.PREFIX) else model
    return " ".join(codex_backend.build_cmd(codex_backend.resolve_bin(b), m, "medium", "<schema.json>", "<last.json>")) + "   # stdin = 프롬프트"


def run_step(module, args, log, cwd=REPO):
    """모듈을 자식 프로세스로 돌려 종료 코드를 돌려준다 — 테스트는 이 함수를 바꿔 끼운다."""
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    with open(log, "ab") as f:
        f.write(f"\n=== {dt.datetime.now().isoformat(timespec='seconds')} python -m {module} {' '.join(args)}\n".encode("utf-8"))
        f.flush()
        return subprocess.run([sys.executable, "-m", module, *args], cwd=str(cwd), env=env, stdout=f, stderr=subprocess.STDOUT).returncode


def paths(env=None, root=REPO):
    """경로 해석은 pipeline/importance/cli.py와 같다: env > <이 레포 부모>/..."""
    env = os.environ if env is None else env
    parent = Path(root).parent
    return {
        "snapshots": Path(env.get("RADAR_SNAPSHOT_REPO") or parent / "radar-snapshots"),
        "profile": Path(env.get("RADAR_PROFILE") or parent / "adr" / "radar-profile.yaml"),
        "targets": Path(env.get("RADAR_TARGETS") or parent / "adr" / "radar-targets.json"),
        "adr_dir": Path(env.get("RADAR_ADR_DIR") or parent / "adr" / "docs" / "adr"),
        "tiers": Path(env.get("RADAR_TIERS") or parent / "radar-snapshots" / "tiers.json"),
        "slots": Path(env.get("RADAR_SLOTS") or parent / "adr" / "radar-slots.yaml"),
        "regulation": Path(env.get("RADAR_REGULATION") or parent / "adr" / "regulation"),   # 감시 대상별 watch.yaml (HYO-294)
    }


def gate_args(snap, gate, p, out):
    return ["run", "--snapshot", str(snap), "--gate", gate, "--tiers", str(p["tiers"]), "--real-api",
            "--profile", str(p["profile"]), "--targets", str(p["targets"]), "--adr-dir", str(p["adr_dir"]), "--out", str(out)]


def gate_errors(run_out):
    """관문이 오류로 버린 소식 수 (HYO-243) — `lane_a.json` 항목의 `gate.status == "error"`. 파일이 없거나 못 읽으면 0 (이 검사가 사슬을 막지 않는다)."""
    try:
        lane_a = json.loads((Path(run_out) / "lane_a.json").read_text(encoding="utf-8"))
        return sum(1 for e in lane_a if (e.get("gate") or {}).get("status") == "error")
    except (OSError, ValueError, AttributeError, TypeError):
        return 0


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8")


def committed(repo, week, kind="detect"):
    p = _git(repo, "ls-tree", "-r", "--name-only", "HEAD", "--", f"{kind}/{week}")
    return p.returncode == 0 and bool(p.stdout.strip())


def topics_rel(week):
    return f"{TOPICS_DIR}/{week}.json"


def topics_pending(repo, week):
    """화제 파일이 있는데 HEAD에 없거나 내용이 다르다 — 화제는 이미 게시한 주에도 다시 만들 수 있다 (#399)."""
    rel = topics_rel(week)
    if not (Path(repo) / rel).exists():
        return False
    return _git(repo, "ls-tree", "--name-only", "HEAD", "--", rel).stdout.strip() != rel or \
        _git(repo, "diff", "--quiet", "HEAD", "--", rel).returncode != 0


def unpublished(repo, week):
    """다 만들어졌는데 아직 커밋 안 된 게시 폴더 — ["detect", "revisit", "topics"] 중."""
    kinds = [k for k, mark in PUBLISHED.items() if (Path(repo) / k / week / mark).exists() and not committed(repo, week, k)]
    return kinds + ([TOPICS_DIR] if topics_pending(repo, week) else [])


def _prefix(kind, week):
    return topics_rel(week) if kind == TOPICS_DIR else f"{kind}/{week}/"


def publish(repo, week, no_push):
    """detect/<주>/ · revisit/<주>/ · topics/<주>.json만 커밋·push한다. (ok, detail)"""
    if not committed(repo, week) and not (Path(repo) / "detect" / week / "feed.json").exists():
        return False, f"detect/{week}/feed.json 이 없다"
    kinds = unpublished(repo, week)
    prefixes = tuple(_prefix(k, week) for k in kinds)
    if not no_push:
        p = _git(repo, "pull", "--ff-only", "-q")
        if p.returncode != 0:
            return False, f"git pull --ff-only 실패: {p.stderr.strip()}"
    p = _git(repo, "add", "--", *(x.rstrip("/") for x in prefixes)) if prefixes else None
    if p is not None and p.returncode != 0:
        return False, f"git add 실패: {p.stderr.strip()}"
    # -z: 한글 경로(legal/<주>/<대상>/01-개인정보보호법/ 등)를 git이 따옴표 · 8진수로 감싸 「밖의 경로」로 오인하지 않게 (HYO-305)
    staged = [x for x in _git(repo, "diff", "--cached", "--name-only", "-z").stdout.split("\0") if x]
    stray = [x for x in staged if not x.startswith(prefixes)] if prefixes else staged
    if stray:
        _git(repo, "reset", "-q")
        return False, f"{' · '.join(prefixes) or '게시 폴더'} 밖의 경로가 스테이징돼 있어 거부했다: {stray[:5]}"
    if not staged:
        return True, "바뀐 것 없음"
    msg = (f"detect 입력 {week} (corpus@{week} → 관문 → detect_feed)" if "detect" in kinds
           else f"revisit 출처 {week} (ADR source_hint → revisit_feed)" if "revisit" in kinds
           else f"화제 {week} (레인 C, pipeline.topics)" if TOPICS_DIR in kinds
           else f"규제 감지 {week} (감시 목록 → 법령 · 게시판)" if "regulation" in kinds
           else f"법무 메모 {week} (규제 신호 → 법무 역할 → check_memo)")
    first = next(k for k in ("detect", "revisit", TOPICS_DIR, "regulation", "legal") if k in kinds)
    extra = [f"revisit/{week}/ — 재검토 출처 (HYO-159)" if "detect" in kinds and "revisit" in kinds else None,
             f"{topics_rel(week)} — 화제 (HYO-127)" if TOPICS_DIR in kinds and ("detect" in kinds or "revisit" in kinds) else None,
             f"regulation/{week}/ — 규제 감지 (HYO-294)" if "regulation" in kinds and first != "regulation" else None,
             f"legal/{week}/ — 법무 메모 (HYO-305)" if "legal" in kinds and first != "legal" else None]
    body = "\n".join(x for x in extra if x) or None
    p = _git(repo, "commit", "-q", "-m", msg, *(["-m", body] if body else []))
    if p.returncode != 0:
        return False, f"git commit 실패: {p.stderr.strip() or p.stdout.strip()}"
    if no_push:
        return True, f"커밋만 함 (--no-push): {msg}"
    p = _git(repo, "push", "-q", "origin", "HEAD")
    if p.returncode != 0:
        return False, f"git push 실패: {p.stderr.strip()}"
    return True, msg


def slots_drift_note(slots_path, week, env, runner, log, out_dir):
    """자리 데이터 ↔ 코드 대조 (HYO-297, pipeline.slots_drift) → 단계 줄 꼬리 (어긋남 없으면 ""). 대조는 여기서(모델 · 네트워크 없음),
    어긋나면 Linear 알림은 단계로(runner — 주마다 한 번, LINEAR_API_KEY 없으면 건너뜀). 대조가 죽어도 자리 질의는 돈다."""
    try:
        rows = slots_drift.check(slots_path, env)
    except Exception as e:  # noqa: BLE001
        return f" · 자리 데이터 대조 못 함 ({type(e).__name__}: {str(e)[:120]})"
    if not rows:
        return ""
    rc = runner("pipeline.slots_drift", ["--slots", str(slots_path), "--alert-week", week, "--state", str(Path(out_dir) / "slots-drift-state.json")], log)
    return slots_drift.line(rows) + (" — Linear 알림" if rc == 0 else f" — Linear 알림 실패, 종료 코드 {rc} ({log})")


def run(a, runner=run_step, env=None, root=REPO, out_dir=None, pipeline_out=None, materialize=basis.materialize):
    p = paths(env, root)
    out_dir = Path(out_dir or Path(root) / "collector" / "out")
    out_dir.mkdir(parents=True, exist_ok=True)
    log = out_dir / STEP_LOG
    gate = a.gate or (os.environ if env is None else env).get("RADAR_GATE") or default_gate(env)
    start = STEPS.index(a.start)
    summary = {"week": a.week, "started": dt.datetime.now().astimezone().isoformat(timespec="seconds"), "finished": None, "steps": [],
               "targets": None}  # 판정 기준 한 줄 — 등급·관문을 안 돌렸으면 None
    state = {"stopped": False, "done": False}

    def targets():
        """등급·관문이 읽을 대상 목록 — 처음 부를 때 한 번 원격 HEAD로 맞춘다. 못 맞추면 원래 targets (요약 targets에 이유)."""
        if "targets" not in state:
            try:
                derived, b = materialize(p["targets"], out_dir / "targets")
            except Exception as e:  # 판정 기준을 못 만들어도 사슬은 돈다 — 예전처럼 작업 사본으로
                derived, b = None, {"repos": [], "error": f"{type(e).__name__}: {str(e)[:200]}"}
            state["targets"], state["basis"] = derived, b
            summary["targets"] = basis.summary_line(b)
            print(f"[targets] {summary['targets']}")
        return state["targets"] or p["targets"]

    def record(name, ok, detail="", skipped=False, t0=None, warn=False):
        step = {"name": name, "ok": ok, "skipped": skipped, "seconds": round(time.time() - t0, 1) if t0 else 0, "detail": detail}
        if warn:   # ok는 그대로 두고(사슬은 계속) 사람이 볼 경고만 남긴다 (HYO-243) — 평소엔 키 자체가 없다
            step["warn"] = True
        summary["steps"].append(step)
        print(f"[{name}] {'건너뜀' if skipped else ('ok' if ok else '실패')}{' (경고)' if warn else ''} {detail}".rstrip())

    def stop(why):
        state["stopped"] = True
        print(f"멈춤: {why}", file=sys.stderr)

    for i, name in enumerate(STEPS):
        if state["stopped"]:
            break
        if i < start:
            record(name, True, "건너뜀 (--from)", skipped=True)
            continue
        t0 = time.time()
        if name == "collect":
            rc = runner("collector.run", ["--label", "weekly"], log)
            record(name, rc == 0, f"종료 코드 {rc}" + (" — 그래도 얼린다" if rc else ""), t0=t0)
        elif name == "freeze":
            rc = runner("collector.snapshot", ["--repo", str(p["snapshots"]), "freeze", "--push"], log)
            record(name, rc == 0, f"종료 코드 {rc}", t0=t0)
            if rc != 0:
                stop("얼림 실패 — 이후 단계를 하지 않는다")
        elif name == "tiers":
            rc = runner("pipeline.importance", ["weekly-tiers", "--report", str(out_dir / "last-tiers.json"),
                                                "--tiers", str(p["tiers"]), "--targets", str(targets())], log)
            record(name, rc == 0, f"종료 코드 {rc}" + (" — 계속" if rc else ""), t0=t0)
        else:
            if not summary["week"]:
                weeks = snapshot.frozen_weeks(p["snapshots"])
                if not weeks:
                    record(name, False, f"얼린 주가 없다: {p['snapshots']}", t0=t0)
                    stop("주를 정할 수 없다")
                    continue
                summary["week"] = weeks[-1]
            week = summary["week"]
            run_out = Path(pipeline_out or Path(root) / "pipeline" / "out") / week
            feed_out = p["snapshots"] / "detect" / week
            revisit_out = p["snapshots"] / "revisit" / week
            if name == "health":
                f = p["snapshots"] / week / health.FILE
                if not f.exists():
                    record(name, True, f"{health.FILE} 없음 — 얼릴 때 검사가 안 돌았다 ({log})", skipped=True)
                    continue
                rc = runner("collector.health", ["--snapshots", str(p["snapshots"]), "alert", "--week", week], log)
                line = json.loads(f.read_text(encoding="utf-8")).get("line") or ""
                record(name, rc == 0, line if rc == 0 else f"{line} — Linear 알림 실패, 종료 코드 {rc} — 계속 ({log})", t0=t0)
            elif name == "skill":
                if not union.enabled(os.environ if env is None else env):
                    record(name, True, f"꺼짐 ({union.FLAG}=on으로 켠다 — 실사용 기간에는 안 켠다)", skipped=True)
                    continue
                if not a.no_push:
                    _git(p["snapshots"], "pull", "--ff-only", "-q")
                if committed(p["snapshots"], week):  # 관문이 「이미 만듦」으로 건너뛸 주 — 구독 세션을 쓰지 않는다
                    record(name, True, f"이미 만듦: detect/{week}/", skipped=True)
                    continue
                rc = runner("pipeline.union", ["run", "--week", week, "--snapshots", str(p["snapshots"]), "--adr", str(p["adr_dir"].parent.parent),
                                               "--out", str(run_out / union.RUN_DIR)], log)
                record(name, rc == 0, "스킬 줄 (구독 claude -p) → 원문 받기 → 합치기" if rc == 0
                       else f"종료 코드 {rc} — 계속 (관문 · detect 입력은 수집 항목만, {log})", t0=t0)
            elif name == "gate":
                if not a.no_push:  # 다른 기기가 이미 게시했는지는 받아 봐야 안다 — 모르고 돌리면 유료 관문을 또 부르고 게시에서 엇갈린다
                    pr = _git(p["snapshots"], "pull", "--ff-only", "-q")
                    if pr.returncode != 0:
                        record(name, False, f"git pull --ff-only 실패: {pr.stderr.strip()}", t0=t0)
                        stop("radar-snapshots를 받지 못했다 — 이미 만들었는지 모른 채 유료 관문을 돌리지 않는다")
                        continue
                if committed(p["snapshots"], week):
                    state["done"] = True
                    record(name, True, f"이미 만듦: detect/{week}/ 가 커밋돼 있다 (유료 관문을 다시 돌리지 않는다)", skipped=True)
                    continue
                if not (p["snapshots"] / week).exists():
                    record(name, False, f"얼린 주 폴더가 없다: {p['snapshots'] / week}", t0=t0)
                    stop("관문 입력이 없다")
                    continue
                rc = runner("pipeline.profile_filter", gate_args(p["snapshots"] / week, gate, {**p, "targets": targets()}, run_out), log)
                n_err = gate_errors(run_out) if rc == 0 else 0     # 일부만 오류면 rc 0 — 그 소식은 detect 입력에서 조용히 빠진다 (HYO-243)
                if rc == 0:
                    detail = f"백엔드 {gate}" + (f" · 관문 오류 {n_err}건 버림 (구독 한도일 수 있다 — {run_out / 'gate-calls.jsonl'} 의 error를 본다)" if n_err else "")
                else:
                    detail = f"관문({gate}) 실패, 종료 코드 {rc}" + (" (모델에 물은 소식 전부 오류)" if rc == 3 else "") + f" — {gate_hint(gate)} · {log} 를 본다"
                record(name, rc == 0, detail, t0=t0, warn=bool(n_err))
                if rc != 0:
                    stop("관문 실패 — feed·게시를 하지 않는다")
                elif state["targets"]:  # 관문이 읽은 기준 — detect_feed가 detect/<주>/로 옮긴다
                    basis.write(state["basis"], run_out / basis.BASIS)
            elif name == "slots":
                if not p["slots"].exists():
                    record(name, True, f"자리 프로필이 없다: {p['slots']} — 자리 질의 없이 간다", skipped=True)
                    continue
                drift = slots_drift_note(p["slots"], week, env, runner, log, out_dir)   # 자리 데이터 ↔ 코드 (HYO-297) — 「이미 만듦」이어도 본다
                if state["done"]:
                    record(name, True, "이미 만듦" + drift, skipped=True, warn=bool(drift))
                    continue
                rc = runner("pipeline.slots", ["run", "--snapshot", str(p["snapshots"] / week), "--slots", str(p["slots"]), "--out", str(run_out)], log)
                record(name, rc == 0, ("자리 질의 (구독 claude -p)" if rc == 0 else f"종료 코드 {rc} — 계속 (detect 입력은 관문 몫만, {log})") + drift,
                       t0=t0, warn=bool(drift))
            elif name == "interest":         # 관심사 질의 (HYO-187) — BM25 상위 60 → 구독 claude -p 관심사마다 한 세션. 실패해도 계속
                if state["done"]:
                    record(name, True, "이미 만듦", skipped=True)
                    continue
                if not p["profile"].exists():
                    record(name, True, f"관심사 프로필이 없다: {p['profile']} — 관심사 질의 없이 간다", skipped=True)
                    continue
                rc = runner("pipeline.interest", ["run", "--snapshot", str(p["snapshots"] / week), "--profile", str(p["profile"]),
                                                  "--out", str(run_out)], log)
                record(name, rc == 0, "관심사 질의 (구독 claude -p)" if rc == 0 else f"종료 코드 {rc} — 계속 (interest.json 없음, {log})", t0=t0)
            elif name == "feed":
                if state["done"]:
                    record(name, True, "이미 만듦", skipped=True)
                    continue
                rc = runner("pipeline.detect_feed", ["--run", str(run_out), "--out", str(feed_out)], log)
                ok = rc == 0 and (feed_out / "feed.json").exists()
                record(name, ok, str(feed_out) if ok else f"종료 코드 {rc}" + ("" if rc else " — feed.json 이 없다"), t0=t0)
                if not ok:
                    stop("feed 실패 — 게시를 하지 않는다")
            elif name == "topics":           # 레인 C 화제 (HYO-127, #399) — 모델 없음. 게시한 주라도 화제가 없으면 만든다(지난 주 채우기). 실패해도 계속
                if _git(p["snapshots"], "ls-tree", "--name-only", "HEAD", "--", topics_rel(week)).stdout.strip() == topics_rel(week):
                    record(name, True, f"이미 만듦: {topics_rel(week)}", skipped=True)
                    continue
                if not (p["snapshots"] / week).exists():
                    record(name, True, f"얼린 주 폴더가 없다: {p['snapshots'] / week}", skipped=True)
                    continue
                rc = runner("pipeline.topics", ["run", "--snapshot", str(p["snapshots"] / week), "--week", week,
                                                "--out", str(p["snapshots"] / TOPICS_DIR)], log)
                f = p["snapshots"] / topics_rel(week)
                ok = rc == 0 and f.exists()
                record(name, ok, str(f) if ok else f"종료 코드 {rc} — 계속 (화제 탭만 비고 detect는 게시한다, {log})", t0=t0)
            elif name == "revisit":
                if committed(p["snapshots"], week, "revisit"):
                    record(name, True, f"이미 만듦: revisit/{week}/", skipped=True)
                    continue
                rc = runner("pipeline.revisit_feed", ["--adr-dir", str(p["adr_dir"]), "--snapshots", str(p["snapshots"]), "--week", week,
                                                      "--out", str(revisit_out)], log)
                ok = rc == 0 and (revisit_out / "index.json").exists()
                record(name, ok, str(revisit_out) if ok else f"종료 코드 {rc} — 계속 (detect 입력은 게시한다, 데스크톱 revisit은 지난 주 출처를 본다)", t0=t0)
            elif name == "regulation":
                # 감시 목록(ADR repo regulation/<대상>/watch.yaml)이 없으면 건너뜀 · 실패해도 계속 — 받기 실패도 index.json에 남겨 게시한다
                reg_out = p["snapshots"] / "regulation" / week
                if not any(p["regulation"].glob("*/watch.yaml")):
                    record(name, True, f"감시 목록 없음: {p['regulation']}", skipped=True)
                    continue
                if committed(p["snapshots"], week, "regulation"):
                    record(name, True, f"이미 만듦: regulation/{week}/", skipped=True)
                    continue
                rc = runner("collector.regulation.run", ["--watch-root", str(p["regulation"]), "--snapshots", str(p["snapshots"]),
                                                         "--week", week], log)
                made = (reg_out / "index.json").exists()
                record(name, rc == 0 and made, str(reg_out) if rc == 0 and made else
                       f"종료 코드 {rc} — 계속 ({'받기 실패도 index.json에 남겨 게시한다' if made else 'index.json 없음'}, {log})", t0=t0)
            elif name == "legal":
                # 법무 메모 (HYO-305) — 규제 신호 → 법무 역할(roles/legal.yaml, 구독 claude -p) → check_memo → Linear. 규제 결과가 없으면 건너뜀 · 실패해도 계속.
                # 이미 게시한 주는 다시 돌리지 않는다. 게시 전에 다시 돌리면 memo가 index.json으로 한 일을 건너뛴다(실행 실패만 다시 시도)
                if not (p["snapshots"] / "regulation" / week / "index.json").exists():
                    record(name, True, f"규제 결과 없음: regulation/{week}/", skipped=True)
                    continue
                if committed(p["snapshots"], week, "legal"):
                    record(name, True, f"이미 만듦: legal/{week}/", skipped=True)
                    continue
                rc = runner("collector.regulation.memo", ["--watch-root", str(p["regulation"]), "--snapshots", str(p["snapshots"]),
                                                          "--week", week], log)
                made = (p["snapshots"] / "legal" / week / "index.json").exists()
                record(name, rc == 0, (f"legal/{week}/" if made else "신호 없음 — 쓴 것 없음") if rc == 0 else
                       f"종료 코드 {rc} — 계속 (메모 실행 · Linear 실패 — legal/{week}/index.json, {log})", t0=t0)
            else:
                if committed(p["snapshots"], week) and not unpublished(p["snapshots"], week):
                    record(name, True, f"이미 만듦: detect/{week}/" + (f" · revisit/{week}/" if committed(p["snapshots"], week, "revisit") else ""), skipped=True)
                    continue
                ok, detail = publish(p["snapshots"], week, a.no_push)
                record(name, ok, detail, t0=t0)
                if not ok:
                    stop(detail)
    summary["finished"] = dt.datetime.now().astimezone().isoformat(timespec="seconds")
    (out_dir / "last-weekly.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    for s in summary["steps"]:   # 예약 작업 콘솔(last-weekly.log)의 맨 끝 — 성공으로 끝나도 사람이 마지막에 보는 자리 (HYO-243)
        if s.get("warn"):
            print(f"주의 [{s['name']}]: {s['detail']}", file=sys.stderr)
    return 1 if state["stopped"] else 0


def dry_run(a, env=None, root=REPO):
    p = paths(env, root)
    gate = a.gate or (os.environ if env is None else env).get("RADAR_GATE") or default_gate(env)
    wk = a.week or "<주: 얼린 뒤 최신>"
    run_out = Path(root) / "pipeline" / "out" / wk
    py = sys.executable
    cmds = {
        "collect": f"{py} -m collector.run --label weekly",
        "freeze": f"{py} -m collector.snapshot --repo {p['snapshots']} freeze --push",
        "health": f"{py} -m collector.health --snapshots {p['snapshots']} alert --week {wk}",
        "tiers": f"{py} -m pipeline.importance weekly-tiers --report {Path(root) / 'collector' / 'out' / 'last-tiers.json'} --tiers {p['tiers']} --targets {p['targets']}",
        "skill": (f"{py} -m pipeline.union run --week {wk} --snapshots {p['snapshots']} --adr {p['adr_dir'].parent.parent} --out {run_out / union.RUN_DIR}"
                  if union.enabled(os.environ if env is None else env) else f"(꺼짐 — {union.FLAG}=on)"),
        "gate": f"{py} -m pipeline.profile_filter " + " ".join(gate_args(p["snapshots"] / wk, gate, p, run_out)),
        "slots": f"{py} -m pipeline.slots run --snapshot {p['snapshots'] / wk} --slots {p['slots']} --out {run_out}",
        "interest": f"{py} -m pipeline.interest run --snapshot {p['snapshots'] / wk} --profile {p['profile']} --out {run_out}",
        "feed": f"{py} -m pipeline.detect_feed --run {run_out} --out {p['snapshots'] / 'detect' / wk}",
        "topics": f"{py} -m pipeline.topics run --snapshot {p['snapshots'] / wk} --week {wk} --out {p['snapshots'] / TOPICS_DIR}",
        "revisit": f"{py} -m pipeline.revisit_feed --adr-dir {p['adr_dir']} --snapshots {p['snapshots']} --week {wk} --out {p['snapshots'] / 'revisit' / wk}",
        "regulation": f"{py} -m collector.regulation.run --watch-root {p['regulation']} --snapshots {p['snapshots']} --week {wk}",
        "legal": f"{py} -m collector.regulation.memo --watch-root {p['regulation']} --snapshots {p['snapshots']} --week {wk}",
        "publish": f"git -C {p['snapshots']} pull --ff-only; add detect/{wk} revisit/{wk} regulation/{wk} legal/{wk} {topics_rel(wk)}; commit; "
                   + ("(push 없음)" if a.no_push else "push"),
    }
    codex = agent.current(env) == "codex"
    if codex:
        print(f"에이전트: codex ({agent.ENV}=codex — 관문 · 등급 · 자리 · 관심사 질의가 구독 `codex exec`, 모델 {agent.codex_model(env)})")
        tiers_model = agent.tiers_default(env)
        steps_model = {"tiers": tiers_model, "gate": gate if gate.startswith("codex-cli/") else None,
                       "slots": "codex-cli/" + agent.codex_model(env) if agent.engine_default("RADAR_SLOTS_ENGINE", env) == "codex" else None,
                       "interest": "codex-cli/" + agent.codex_model(env) if agent.engine_default("RADAR_INTEREST_ENGINE", env) == "codex" else None}
    for name in STEPS[STEPS.index(a.start):]:
        print(f"{name}: {cmds[name]}")
        if codex and steps_model.get(name):
            print(f"    -> {codex_exec_line(steps_model[name], env)}")
    print("(--dry-run: 실행하지 않았다)")
    return 0


def main(argv=None, **kw):
    ap = argparse.ArgumentParser(prog="collector.weekly", description=__doc__.split("\n")[0])
    ap.add_argument("--from", dest="start", choices=STEPS, default="collect", help="이 단계부터 (앞 단계는 건너뜀)")
    ap.add_argument("--week", help="YYYY-Www (기본: 얼린 뒤 가장 최신 주)")
    ap.add_argument("--gate", help=f"관문 백엔드 (기본: env RADAR_GATE 또는 {DEFAULT_GATE})")
    ap.add_argument("--no-push", action="store_true", help="게시를 커밋까지만 (원격에 올리지 않는다)")
    ap.add_argument("--dry-run", action="store_true", help="계획한 명령만 출력하고 끝낸다")
    a = ap.parse_args(argv)
    if a.dry_run:
        return dry_run(a, kw.get("env"), kw.get("root", REPO))
    return run(a, **kw)


if __name__ == "__main__":
    sys.exit(main())
