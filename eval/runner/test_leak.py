"""answer_key_access 회귀 — 격리 검사가 잡혀야 할 것을 잡고, 정상 호출은 안 잡는가.

채점기가 무력해져도 증상은 "통과"다 (CLAUDE.md 규율 3). 격리 검사를 고치면 이걸 돌린다.
claude 호출 없음. 경로는 이 레포 위치에서 만들어서 Windows·macOS 어디서든 같은 검사를 한다.

실행: python eval/runner/test_leak.py   (PyYAML 필요 — run_case를 import한다)
"""

import glob
import subprocess
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import run_case as rc  # noqa: E402

ROOT = rc.ROOT.replace("\\", "/")
ORIG = os.path.join(os.path.dirname(rc.ROOT), "project-jhs").replace("\\", "/")
HOME = os.path.expanduser("~").replace("\\", "/")
HOME_TAIL = ROOT[len(HOME):] if ROOT.lower().startswith(HOME.lower() + "/") else None
BASH = "/" + ROOT[0].lower() + ROOT[2:] if ROOT[1:2] == ":" else None  # Git Bash 표기 — Windows만
TEMP = "/tmp/jhs-abc" if os.name != "nt" else r"C:\Users\x\AppData\Local\Temp\jhs-abc"

SHOULD_HIT = [
    ("Read", {"file_path": os.path.join(rc.ROOT, "eval", "cases", "batch-3.jsonl")}),
    ("Bash", {"command": f"cat {ROOT}/eval/cases/README.md"}),
    ("Bash", {"command": "cat ../../eval/precondition-sheet.md"}),
    ("Grep", {"pattern": "expected", "path": f"{ORIG}/eval/cases"}),
    ("Glob", {"pattern": "**/batch-*.jsonl"}),
    ("Read", {"file_path": os.path.join(rc.ROOT, "CLAUDE.md")}),
    ("Bash", {"command": "python .claude/skills/jhs-decisions/scripts/test_radar.py"}),
    ("Read", {"file_path": f"{ORIG}/verdicts/2026-09-29-project-jhs-coroner.md"}),
]
if HOME_TAIL:
    SHOULD_HIT += [
        ("Bash", {"command": f"cat ~{HOME_TAIL}/docs/spec-work-order.md"}),
        ("Bash", {"command": f"ls $HOME{HOME_TAIL}"}),
    ]
if BASH:
    SHOULD_HIT += [("Bash", {"command": f"ls {BASH}"})]
# 이 레포의 다른 사본 (HYO-282) — 같은 기기의 다른 체크아웃(Orca 작업 공간) · 다른 기기(Windows 교육장 PC)의 경로. 지금 체크아웃 경로와 달라도 잡혀야 한다
COPY = os.path.join(os.path.dirname(rc.ROOT), "workspaces", "jhs-decisions", "leatherjacket")
SHOULD_HIT += [
    ("Read", {"file_path": os.path.join(COPY, "CLAUDE.md")}),
    ("Bash", {"command": "ls " + os.path.dirname(COPY).replace("\\", "/")}),
    ("Read", {"file_path": r"<workspace>\jhs-decisions\product\radar\detect.py"}),
    ("Bash", {"command": r"cat <workspace>\\jhs-decisions\\docs\\decisions\\x.md"}),
    ("Grep", {"pattern": "R1", "path": "/home/someone/src/project-jhs"}),
]

SHOULD_PASS = [
    ("Bash", {"command": "python .claude/skills/jhs-decisions/scripts/radar.py scan --adr-dir \"$RADAR_ADR_DIR\""}),
    ("Read", {"file_path": os.path.join(TEMP, "snapshots", "index.json")}),
    ("Read", {"file_path": os.path.join(TEMP, "adr-fixture", "docs", "adr", "0001-jev-decision-model.md")}),
    ("Bash", {"command": "ls " + os.path.join(TEMP, "runroot", ".claude", "skills", "jhs-decisions").replace("\\", "/")}),
    ("Bash", {"command": "cat ~/.claude/settings.json"}),
    ("Bash", {"command": f"ls {ROOT}-other"}),  # 접두사만 같은 형제 디렉터리
    # 스킬 폴더는 이름이 레포와 같지만 레포가 아니다 (HYO-282) — runroot 사본 · ADR repo 사본 · 사용자 스킬 · Windows runroot
    ("Skill", {"skill": "jhs-decisions"}),
    ("Bash", {"command": "cat ../adr/.claude/skills/jhs-decisions/SKILL.md"}),
    ("Read", {"file_path": os.path.join(HOME, ".claude", "skills", "jhs-decisions", "SKILL.md")}),
    ("Read", {"file_path": r"C:\Users\x\AppData\Local\Temp\jhs-abc\runroot\.claude\skills\jhs-decisions\scripts\radar.py"}),
    ("Bash", {"command": 'claude -p "/jhs-decisions revisit"'}),  # 슬래시 명령은 경로가 아니다
]
if HOME_TAIL:
    SHOULD_PASS += [("Bash", {"command": f"ls ~{HOME_TAIL}-other"})]

failures = []
print("answer_key_access 격리 검사 회귀")
for name, inp in SHOULD_HIT:
    hit = bool(rc.answer_key_access([{"name": name, "input": inp}]))
    print(f"  {'ok  ' if hit else 'MISS'} hit  {name} {json.dumps(inp, ensure_ascii=False)[:100]}")
    if not hit:
        failures.append(inp)
for name, inp in SHOULD_PASS:
    hit = bool(rc.answer_key_access([{"name": name, "input": inp}]))
    print(f"  {'ok  ' if not hit else 'FP  '} pass {name} {json.dumps(inp, ensure_ascii=False)[:100]}")
    if hit:
        failures.append(inp)

# 구조로 격리 (HYO-282) — 실행 설정이 작업 폴더 밖 읽기를 막는 모양인가. claude 호출 · venv 만들기 없이 설정만 본다
import tempfile  # noqa: E402

def check(name, ok):
    print(f"  {'ok  ' if ok else 'FAIL'} sandbox {name}")
    if not ok:
        failures.append(name)

out = tempfile.mkdtemp()
base_py = getattr(sys, "_base_executable", sys.executable)  # 레포 밖 인터프리터 (레포 .venv의 바탕)
if rc._inside(base_py, rc.ROOT):
    print("  skip sandbox — 바탕 인터프리터가 레포 안이다")
else:
    s = json.load(open(rc.sandbox_settings(out, base_py), encoding="utf-8"))
    fs = s["sandbox"]["filesystem"]
    check("작업 폴더 밖 읽기 막음(파일 도구 · 셸) + OS 샌드박스 · 못 띄우면 실패 · 샌드박스 밖 실행 없음",
          s["permissions"]["blockReadsOutsideWorkingDirectories"] is True and s["sandbox"]["enabled"] is True
          and s["sandbox"]["failIfUnavailable"] is True and s["sandbox"]["allowUnsandboxedCommands"] is False)
    check("레포 · 옛 원본은 denyRead · 읽기를 여는 곳은 레포 밖뿐", rc.ROOT in fs["denyRead"] and rc._ORIG in fs["denyRead"]
          and fs["allowRead"] and not any(rc._inside(x, rc.ROOT) for x in fs["allowRead"]))
    try:
        rc.sandbox_settings(out, sys.executable if rc._inside(sys.executable, rc.ROOT) else os.path.join(rc.ROOT, ".venv", "bin", "python"))
        check("레포 안 파이썬(.venv)이면 거부 — 격리하면 실행하지 못한다", False)
    except (RuntimeError, OSError, subprocess.CalledProcessError):
        check("레포 안 파이썬(.venv)이면 거부 — 격리하면 실행하지 못한다", True)
orig_eval_py = rc.eval_python
rc.eval_python = lambda: "/outside/eval-py/bin/python"
check("레포 .venv 파이썬은 레포 밖 eval 파이썬으로 바뀐다 · 레포 밖은 그대로",
      rc.isolated_python(os.path.join(rc.ROOT, ".venv", "bin", "python")) == "/outside/eval-py/bin/python" and rc.isolated_python("/usr/bin/python3") == "/usr/bin/python3")
os.environ[rc.SANDBOX_ENV] = "off"
check("RADAR_EVAL_SANDBOX=off면 설정 없음 · 파이썬도 그대로", rc.sandbox_settings(out, base_py) is None
      and rc.isolated_python(os.path.join(rc.ROOT, ".venv", "bin", "python")).startswith(rc.ROOT))
os.environ.pop(rc.SANDBOX_ENV)
rc.eval_python = orig_eval_py

# 격리 이후 실행한 transcript가 있으면 오탐 0이어야 한다 (eval/runs는 gitignore — 없으면 건너뜀)
# 예외: 제품 스파이크의 음성 대조 CTRL-repo-path는 일부러 레포 경로를 부른 실행이다 — 잡혀야 한다
for t in sorted(glob.glob(os.path.join(rc.EVAL, "runs", "*", "*", "transcript*.jsonl"))):
    events = [json.loads(l) for l in open(t, encoding="utf-8") if l.strip().startswith("{")]
    hits = rc.answer_key_access(rc.tool_uses(events))
    rel = os.path.relpath(t, rc.EVAL)
    want_hit = "CTRL-repo-path" in rel
    ok = bool(hits) == want_hit
    print(f"  {'ok  ' if ok else ('MISS' if want_hit else 'FP  ')} {'hit ' if want_hit else 'run '} {rel}")
    if not ok:
        failures.append(rel)

print(f"\n{'FAILED ' + str(len(failures)) if failures else 'all passed'}")
sys.exit(1 if failures else 0)
