"""처음 설정(scripts/init_radar.py) · 스택 추가분 해석 회귀 (HYO-274) — 오프라인, 모델 · 네트워크 · push 없음.

  .venv/bin/python scripts/test_init_radar.py       # PyYAML · fastapi 필요 (데스크톱 백엔드 시작 검사를 그대로 부른다)

보는 것:
- 만든 ADR repo가 앱 실사용 모드 시작 검사(RadarService app_mode="real")를 통과한다 — 임시 bare를 origin으로 붙인 뒤
  (원격은 스크립트가 안 만든다: 붙이기 전에는 「origin 원격이 없다」로 거부되는 것도 확인)
- 만든 프로필이 프로필 검사(interest_profile)를 통과하고, 대상 목록을 주간 사슬 로더(load_targets)가 읽는다
- 다시 돌려도 덮어쓰지 않는다 (사람이 고친 파일 유지) · 원격을 만들지 않는다
- 공개 파일에 주인의 이름이 없다
- 스택 추가분 해석 순서: env > ADR repo 파일 > 레포 기본값, 쓴 파일이 보고서에 남는다
"""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "desktop" / "backend"))
sys.path.insert(0, str(REPO / "product"))
sys.path.insert(0, str(REPO / "product" / "radar"))

import init_radar  # noqa: E402

OWNER_WORDS = ("jang" + "hyoseong", "hyos" + "0415", "medical-mate", "gpt-6-luna", "LangSmith", "Amazon Bedrock", "decision-radar")


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True).stdout.strip()


def run_init(*args):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = init_radar.main(list(args))
    return rc, buf.getvalue()


def main():
    ok, names = 0, []

    def check(name, cond, info=""):
        nonlocal ok
        names.append(name)
        print(f"  {'ok  ' if cond else 'FAIL'} {name}" + ("" if cond else f" — {info}"))
        ok += bool(cond)

    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        proj = d / "my-project"
        proj.mkdir()
        adr, snap = d / "adr", d / "radar-snapshots"
        try:
            rc, out = run_init("--adr", str(adr), "--snapshots", str(snap), "--target", str(proj), "--today", "2026-12-06")
            made = sorted(str(p.relative_to(adr)).replace("\\", "/") for p in adr.rglob("*") if p.is_file() and ".git" not in p.relative_to(adr).parts)
            check("ADR repo 뼈대", rc == 0 and made == ["README.md", "docs/adr/README.md", "radar-profile.yaml", "radar-stack-extra.json", "radar-targets.json"], made)
            made_s = sorted(p.name for p in snap.iterdir() if p.name != ".git")
            check("data repo 뼈대", made_s == ["README.md", "first_seen.jsonl", "tiers.json"], made_s)
            check("main 브랜치 + 첫 커밋 (둘 다)", git(adr, "rev-parse", "--abbrev-ref", "HEAD") == git(snap, "rev-parse", "--abbrev-ref", "HEAD") == "main"
                  and bool(git(adr, "log", "--format=%H")) and bool(git(snap, "log", "--format=%H")))
            check("원격을 만들지 않는다", git(adr, "remote") == "" and git(snap, "remote") == "" and "원격은 만들지도 push하지도 않았다" in out)
            targets = json.loads((adr / "radar-targets.json").read_text(encoding="utf-8"))
            check("대상 목록이 코드가 읽는 모양 (repo · path 상대 · added)", targets == [{"repo": "my-project", "path": "../my-project", "added": "2026-12-06"}], targets)
            check("tiers.json이 빈 유효 값", json.loads((snap / "tiers.json").read_text(encoding="utf-8")) == {"version": 1, "technologies": {}, "overrides": {}})

            from pipeline import interest_profile
            prof, errs, _ = interest_profile.parse_profile(__import__("yaml").safe_load((adr / "radar-profile.yaml").read_text(encoding="utf-8")))
            check("프로필 예시가 프로필 검사를 통과한다", not errs and len(prof["interests"]) >= 2, errs)
            ptxt = (adr / "radar-profile.yaml").read_text(encoding="utf-8")
            check("프로필 예시는 일반적인 것이다 (HYO-278: 에이전트 런타임 · 검색 예시가 아니다)",
                  not any(w in ptxt for w in ("LangGraph", "Agents SDK", "agent-runtime", "RAG", "임베딩", "retrieval")) and "FastAPI" in ptxt, ptxt[:200])
            if sys.platform == "darwin":
                check("macOS 안내: 예약 작업 둘(주간 · AWS)을 말한다", "작업 둘" in out and "AWS What's New" in out, out)
            from pipeline.importance import cli as imp
            found, missing, _ = imp.load_targets(adr / "radar-targets.json")
            check("주간 사슬 대상 로더가 읽는다", [(n, str(r)) for n, r, _ in found] == [("my-project", str(proj.resolve()))] and not missing, (found, missing))

            # 앱 실사용 모드 시작 검사 — 백엔드의 것을 그대로 부른다
            from service import RadarService, ServiceError
            data = d / "app-data"
            kw = dict(app_mode="real", real_adr=str(adr), snapshot_repo=str(snap), engine="api", chat_factory=lambda flow: None)
            try:
                RadarService(str(data), **kw)
                before = None
            except ServiceError as e:
                before = str(e)
            check("원격 붙이기 전에는 시작을 거부한다 (origin 원격이 없다)", before is not None and "origin 원격이 없다" in before and "radar-targets.json" not in before, before)
            bare = d / "remote" / "adr.git"
            subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
            git(adr, "remote", "add", "origin", str(bare))
            try:
                svc = RadarService(str(data), **kw)
                after = None
            except ServiceError as e:
                svc, after = None, str(e)
            check("원격을 붙이면 실사용 모드 시작 검사를 통과한다", svc is not None and os.path.samefile(svc.real_info["adr_repo"], adr) and os.path.samefile(svc.targets, adr / "radar-targets.json"), after or svc.real_info)

            # 다시 돌려도 덮어쓰지 않는다
            (adr / "radar-profile.yaml").write_text("version: 7\n# 사람이 고쳤다\n", encoding="utf-8")
            (snap / "tiers.json").write_text('{"version": 1, "technologies": {}, "overrides": {"x": {"technology": "X"}}}\n', encoding="utf-8")
            head_a, head_s = git(adr, "rev-parse", "HEAD"), git(snap, "rev-parse", "HEAD")
            rc, out = run_init("--adr", str(adr), "--snapshots", str(snap), "--target", str(proj))
            check("다시 돌려도 사람이 고친 파일을 덮지 않는다", rc == 0 and (adr / "radar-profile.yaml").read_text(encoding="utf-8").startswith("version: 7")
                  and '"overrides": {"x"' in (snap / "tiers.json").read_text(encoding="utf-8") and out.count("있음, 건너뜀") >= 10 and "만듦" not in out, out)
            check("다시 돌려도 새 커밋 · 원격 변화가 없다", git(adr, "rev-parse", "HEAD") == head_a and git(snap, "rev-parse", "HEAD") == head_s and git(adr, "remote") == "origin")

            blob = "".join(p.read_text(encoding="utf-8") for base in (adr, snap) for p in base.rglob("*")
                           if p.is_file() and ".git" not in p.relative_to(base).parts and p.name != "radar-profile.yaml")
            blob += init_radar.PROFILE
            hit = [w for w in OWNER_WORDS if w in blob]
            check("만든 파일에 주인의 이름 · 개인 스택이 없다", not hit, hit)

            # 스택 추가분 해석 — env > ADR repo 파일 > 레포 기본값
            tp = adr / "radar-targets.json"
            (adr / "radar-stack-extra.json").unlink()
            p0, s0 = imp.resolve_stack_extra(tp, env={})
            (adr / "radar-stack-extra.json").write_text("[]\n", encoding="utf-8")
            p1, s1 = imp.resolve_stack_extra(tp, env={})
            envf = d / "mine.json"
            envf.write_text("[]\n", encoding="utf-8")
            p2, s2 = imp.resolve_stack_extra(tp, env={"RADAR_STACK_EXTRA": str(envf)})
            check("순서: 파일이 없으면 레포 기본값", (p0, s0) == (imp.STACK_EXTRA, "default"), (p0, s0))
            check("순서: ADR repo의 radar-stack-extra.json이 기본값보다 먼저", (p1, s1) == (adr / "radar-stack-extra.json", "adr"), (p1, s1))
            check("순서: env RADAR_STACK_EXTRA가 가장 먼저", (p2, s2) == (envf, "env"), (p2, s2))
            try:
                imp.resolve_stack_extra(tp, env={"RADAR_STACK_EXTRA": str(d / "typo.json")})
                typo = None
            except SystemExit as e:
                typo = str(e)
            check("env가 없는 파일을 가리키면 조용히 기본값으로 가지 않고 멈춘다", typo is not None and "typo.json" in typo, typo)

            # weekly-tiers 보고서에 쓴 파일이 남는다 (--plan: 모델 호출 없음)
            (adr / "radar-stack-extra.json").write_text(json.dumps([{"name": "my-svc", "usage": "시험용 서비스", "source": "test"}]), encoding="utf-8")
            (proj / "requirements.txt").write_text("PyYAML>=6\n", encoding="utf-8")
            saved = {k: os.environ.get(k) for k in ("RADAR_TARGETS", "RADAR_TIERS", "RADAR_STACK_EXTRA")}
            os.environ.update(RADAR_TARGETS=str(tp), RADAR_TIERS=str(snap / "plan-tiers.json"))
            os.environ.pop("RADAR_STACK_EXTRA", None)
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    rc = imp.main(["weekly-tiers", "--plan", "--report", str(d / "rep.json")])
            finally:
                for k, v in saved.items():
                    os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
            rep = json.loads((d / "rep.json").read_text(encoding="utf-8"))
            check("weekly-tiers 보고서가 쓴 추가분 파일을 남기고 그 내용이 질의에 들어간다",
                  rc == 0 and rep["stack_extra"] == {"file": str(adr / "radar-stack-extra.json"), "source": "adr", "entries": 1} and rep["technologies"] >= 2,
                  (rc, rep.get("stack_extra"), rep.get("technologies")))
        except Exception:  # noqa: BLE001
            traceback.print_exc()
    print(f"{ok}/{len(names)} 통과")
    return 0 if ok == len(names) and names else 1


if __name__ == "__main__":
    sys.exit(main())
