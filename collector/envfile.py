"""`.env` 한 줄 읽기 — 수집기 안에서 같이 쓴다 (출처 건강 알림의 LINEAR_API_KEY · GitHub 토큰, HYO-278).

os.environ → `.env`(RADAR_ENV_FILE · 이 체크아웃 · worktree면 메인 체크아웃) 순. 값을 os.environ에 넣지 않고 찍지도 않는다.
관문 백엔드의 `pipeline/importance/keys.py`와 같은 찾는 순서다 (그쪽은 따로 둔다 — collector가 pipeline을 부르지 않게).
"""
import os
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def env_value(key):
    """os.environ → .env 한 줄. 없거나 비었으면 None. os.environ에 넣지 않는다."""
    if os.environ.get(key):
        return os.environ[key]
    cands = [os.environ.get("RADAR_ENV_FILE"), REPO / ".env"]
    try:
        common = subprocess.run(["git", "rev-parse", "--git-common-dir"], cwd=REPO, capture_output=True, text=True, timeout=10).stdout.strip()
        if common:
            cands.append((REPO / common).resolve().parent / ".env")
    except (OSError, subprocess.SubprocessError):
        pass
    for c in cands:
        if c and Path(c).exists():
            for line in Path(c).read_text(encoding="utf-8").splitlines():
                s = line.strip()
                if s.startswith("export "):
                    s = s[len("export "):].lstrip()
                if s.startswith(key + "="):
                    v = s.split("=", 1)[1].strip().strip('"').strip("'")
                    if v:
                        return v
    return None
