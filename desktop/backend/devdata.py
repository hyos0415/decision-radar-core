"""개발용 데이터 — eval 픽스처(ADR 5개 · 대상 repo 2개)의 사본에 스텁 capture 대기 항목을 만든다.

실제 ADR repo(hyos0415/adr)는 건드리지 않는다. 사본은 `<data>/`(기본 desktop/.dev-data, gitignore)에 있고 git도 아니다.
대기 항목은 스텁 모델로 capture 1턴을 돌려 만든다 — 코어가 실제로 멈춘 thread라서 승인도 코어 경로 그대로 돈다.
스냅숏(detect 소식·revisit 출처)은 eval 러너의 픽스처 조립(`run_case.build`)을 빌려 `<data>/snapshots`에 둔다 — 웹에 나가지 않는다.
(10/08~12/08엔 다른 스택의 예시 데이터를 고르는 프로필(`RADAR_DEVDATA`)이 있었다 — 혼자 일하게 되어 뺐다, HYO-300)

두 갈래다 (HYO-304, 2026-12-12):
- `seed(dir)` — eval 픽스처 그대로. test_backend 회귀가 쓴다 (정답지 · 회귀의 입력이라 바꾸지 않는다)
- `seed(dir, examples=True)` — **샘플 세트**(`sample/`: my-chatbot · my-blog, Gemini Neon · GPT Astra 6.3 같은 누구나 알아볼 지어낸 예시).
  서버 · 명령줄이 쓴다. 데이터 폴더에 `sample-set.json`을 남기고, service가 그 표시를 보면 코어 대본 대신 `sample/stub_script.json`을 쓴다.
이미 만든 `.dev-data`는 다시 만들지 않는다 — 새 샘플을 보려면 `python desktop/backend/devdata.py --reset`.
"""

import datetime as dt
import json
import os
import shutil
import sys
import tempfile

from service import REPO, RadarService

FIX = os.path.join(REPO, "eval", "fixture")
# (스텁 대본 = eval 케이스, 대화 = 픽스처 대화, 며칠 전부터 대기) — 대본은 대화를 읽고 사람이 적은 판단이다 (product/radar/stub_script.json)
SEED = [("JHS-031", "V4", 6), ("JHS-014", "V2", 3), ("JHS-029", "V9", 0)]
# 스냅숏: revisit은 Jev v0.9.0 릴리스(S02 — 0001 c1 충족), 나머지는 조용한 기본. detect 소식은 후보·겹침(LEANN)·제외가 섞이게
DEV_CASE = {"id": "DEV", "setup": {"snapshots": {"jev_releases": "S02"}, "feed": ["D01", "D02", "D04", "D05", "D06", "D08"]}}


SAMPLE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sample")
SAMPLE_REPOS = ("my-chatbot", "my-blog")
# (스텁 대본, sample/conversations.json 대화, 며칠 전부터 대기) — Inbox에 서로 다른 제목 셋
SAMPLE_SEED = [("DEMO-GEMINI", "gemini", 6), ("DEMO-ASTRA", "astra", 3), ("DEMO-IMAGEPRESS", "imagepress", 0)]
SAMPLE_MARK = "sample-set.json"


def is_seeded(data_dir):
    return os.path.isdir(os.path.join(data_dir, "adr-fixture", "docs", "adr"))


def is_sample(data_dir):
    """이 개발 데이터가 샘플 세트로 만든 것인가 — 표시 파일. service가 같은 표시를 본다."""
    return os.path.exists(os.path.join(data_dir, SAMPLE_MARK))


def ensure_snapshots(data_dir):
    """없으면 만든다 (앞 버전에서 만든 개발 데이터에도 붙는다). 만들었으면 True."""
    dst = os.path.join(data_dir, "snapshots")
    if os.path.isdir(dst):
        return False
    if is_sample(data_dir):  # 샘플 세트 — 지어낸 릴리스 노트 · 소식 (웹에 나가지 않는다)
        shutil.copytree(os.path.join(SAMPLE, "snapshots"), dst)
        return True
    sys.path.insert(0, os.path.join(REPO, "eval", "runner"))
    import run_case
    work = tempfile.mkdtemp(prefix="radar-dev-snap-")
    try:
        run_case.build(DEV_CASE, work)
        shutil.copytree(os.path.join(work, "snapshots"), dst)
        for r in ("finance-verifier", "medical-mate"):  # repo 출처(jev_eval·corpus 슬롯)는 대상 repo 안에 파일로 놓인다
            shutil.copytree(os.path.join(work, r), os.path.join(data_dir, r), dirs_exist_ok=True)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return True


TOPICS_FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "topics_example.jsonl")
TOPICS_FIXTURE_WEEK = "2026-W42"


def ensure_topics(data_dir):
    """화제 탭용 예시 — `<data>/topics`에 주차 파일이 없으면 합성 항목(topics_example.jsonl, 전부 [예시])으로 만든다. 만들었으면 True.
    비공개 스냅숏 repo 없이도 스텁 모드에서 화제 탭이 보이게 하려는 것이다. 모양은 `python -m pipeline.topics run`이 쓰는 것과 같다."""
    dst = os.path.join(data_dir, "topics")
    if os.path.isdir(dst) and any(n.endswith(".json") for n in os.listdir(dst)):
        return False
    from pipeline import topics as pt
    items = pt.read_items(TOPICS_FIXTURE)
    res = pt.build_topics(items, week=TOPICS_FIXTURE_WEEK, k=pt.K_DEFAULT)
    os.makedirs(dst, exist_ok=True)
    with open(os.path.join(dst, f"{TOPICS_FIXTURE_WEEK}.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
        f.write("\n")
    return True


LIST_FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "list_example.json")
LIST_FIXTURE_WEEK = "2026-W45"


def ensure_lists(data_dir):
    """이번 주 목록 예시 (HYO-168) — `<data>/lists/<주차>/list.json`이 없으면 합성 목록(list_example.json, 전부 [예시])을 둔다. 만들었으면 True.
    모양은 `python -m pipeline.detect_feed`가 쓰는 list.json과 같다 (test_backend가 대조한다)."""
    root = os.path.join(data_dir, "lists")
    if os.path.isdir(root) and any(os.path.exists(os.path.join(root, n, "list.json")) for n in os.listdir(root)):
        return False
    os.makedirs(os.path.join(root, LIST_FIXTURE_WEEK), exist_ok=True)
    src = os.path.join(SAMPLE, "list.json") if is_sample(data_dir) else LIST_FIXTURE
    shutil.copyfile(src, os.path.join(root, LIST_FIXTURE_WEEK, "list.json"))
    return True


CHECK_FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "check_example.json")


def ensure_check(data_dir):
    """자리 질의 「확인 필요」 예시 (HYO-245) — `<data>/lists/<주차>/check.json`이 하나도 없으면 합성 예시(check_example.json,
    전부 [예시], 자리 repo는 픽스처 대상 repo)를 목록 예시 주차에 둔다. 만들었으면 True. 시드(seed)에는 넣지 않는다 — 회귀의 Inbox 건수를 흔들지 않게
    서버가 뜰 때만 더한다. 모양은 `pipeline.detect_feed`의 check.json과 같다 (test_backend가 대조한다)."""
    root = os.path.join(data_dir, "lists")
    if os.path.isdir(root) and any(os.path.exists(os.path.join(root, n, "check.json")) for n in os.listdir(root)):
        return False
    os.makedirs(os.path.join(root, LIST_FIXTURE_WEEK), exist_ok=True)
    src = os.path.join(SAMPLE, "check.json") if is_sample(data_dir) else CHECK_FIXTURE
    shutil.copyfile(src, os.path.join(root, LIST_FIXTURE_WEEK, "check.json"))
    return True


EXPERIMENT_EXAMPLE = """---
status: proposed
date: 2026-11-21
technology: pydantic
use: 의존성 릴리스 2.12.3 대응 (security)
affected:
  - {{repo: medical-mate, component: chat-api}}
evidence:
  - {{url: github.example/pydantic/pydantic/releases/tag/v2.12.3, source_type: release_note}}
revisit_when: []
---
# [예시] pydantic 2.12.3 보안 릴리스 대응

> 개발 예시 — 「실험해 보기」(HYO-116) 화면을 스텁에서 보려고 서버가 뜰 때 더한다. 스텁 실험은 대상 repo 사본 · 설치 · 검사를 하지 않는다.

## Context and Problem Statement
[예시] chat-api가 쓰는 pydantic의 보안 릴리스.

## Decision Outcome
제안 — 올려 보고 기존 검사로 확인한다. 채택 여부는 사람이 정한다.

## Research Note
- 재검토 조건 없음: 대응 작업
"""
EXPERIMENT_CHECKS = {"_comment": "개발 예시 (HYO-116) — 스텁은 사본 · 설치 · 검사를 하지 않는다. 레시피 고르기(plan)만 진짜로 돈다",
                     "medical-mate": {"python": "3.12", "components": {"chat-api": {"manifests": ["requirements.txt"],
                                                                                    "run": [{"script": "tests/test_chat.py"}]}}}}


EXPERIMENT_EXAMPLE_SAMPLE = """---
status: proposed
date: 2026-11-21
technology: uvicorn
use: 의존성 릴리스 0.38.0 대응 (bugfix)
affected:
  - {{repo: my-chatbot, component: chat-api}}
evidence:
  - {{url: github.example/uvicorn/releases/tag/0.38.0, source_type: release_note}}
revisit_when: []
---
# uvicorn 0.38.0 업데이트 대응

> 예시 — 「실험해 보기」 화면을 스텁에서 보려고 서버가 뜰 때 더한다. 스텁 실험은 대상 repo 사본 · 설치 · 검사를 하지 않는다.

## Context and Problem Statement
my-chatbot의 chat-api가 쓰는 uvicorn의 버그 수정 릴리스.

## Decision Outcome
제안 — 올려 보고 기존 검사로 확인한다. 채택 여부는 사람이 정한다.

## Research Note
- 재검토 조건 없음: 대응 작업
"""
EXPERIMENT_CHECKS_SAMPLE = {"_comment": "예시 (HYO-116) — 스텁은 사본 · 설치 · 검사를 하지 않는다. 레시피 고르기(plan)만 진짜로 돈다",
                            "my-chatbot": {"python": "3.12", "components": {"chat-api": {"manifests": ["requirements.txt"],
                                                                                          "run": [{"script": "tests/test_chat.py"}]}}}}


def ensure_experiment(data_dir):
    """「실험해 보기」 예시 (HYO-116) — 의존성 릴리스 대응 결정이 없으면 예시 결정 하나(다음 번호)와 검사 설정
    (adr-fixture/radar-checks.json)을 더한다. 만들었으면 True. 시드에는 넣지 않는다 — 회귀의 결정 건수(5개)를 흔들지 않게 서버가 뜰 때만."""
    root = os.path.join(data_dir, "adr-fixture")
    adr_dir = os.path.join(root, "docs", "adr")
    names = sorted(n for n in os.listdir(adr_dir) if n.endswith(".md")) if os.path.isdir(adr_dir) else []
    if not names or any("의존성 릴리스" in open(os.path.join(adr_dir, n), encoding="utf-8").read() for n in names):
        return False
    nxt = max(int(n[:4]) for n in names if n[:4].isdigit()) + 1
    sample = is_sample(data_dir)
    with open(os.path.join(adr_dir, f"{nxt:04d}-{'uvicorn' if sample else 'pydantic'}-example.md"), "w", encoding="utf-8", newline="\n") as f:
        f.write((EXPERIMENT_EXAMPLE_SAMPLE if sample else EXPERIMENT_EXAMPLE).format())
    checks = os.path.join(root, "radar-checks.json")
    if not os.path.exists(checks):
        with open(checks, "w", encoding="utf-8", newline="\n") as f:
            json.dump(EXPERIMENT_CHECKS_SAMPLE if sample else EXPERIMENT_CHECKS, f, ensure_ascii=False, indent=1)
    return True


def seed_sample(data_dir):
    """샘플 세트로 개발 데이터를 만든다 — ADR 5개(my-chatbot · my-blog) + 대상 repo 2개 + 지어낸 소식 · 목록 · 자리 질의 · 실험 예시 +
    스텁 capture 대기 3건(서로 다른 제목). 표시 파일을 **맨 먼저** 쓴다 — service가 그것을 보고 샘플 대본을 쓰기 때문이다.
    실험 예시는 capture 씨앗 앞에 (뒤에 더하면 씨앗이 처음부터 stale — HYO-248)."""
    with open(os.path.join(data_dir, SAMPLE_MARK), "w", encoding="utf-8", newline="\n") as f:
        json.dump({"set": "friendly-sample", "doc": "스텁 앱 샘플 세트 (HYO-304) — 지어낸 예시. 이 파일이 있으면 service가 sample/stub_script.json을 쓴다"},
                  f, ensure_ascii=False, indent=1)
        f.write("\n")
    shutil.copytree(os.path.join(SAMPLE, "adr"), os.path.join(data_dir, "adr-fixture"))  # 폴더 이름은 service의 기본 자리 그대로
    for r in SAMPLE_REPOS:  # radar-targets.json이 ../<repo>로 가리킨다
        shutil.copytree(os.path.join(SAMPLE, "repos", r), os.path.join(data_dir, r))
        # manifest는 `.sample`을 붙여 추적한다 — 이 레포를 감시 대상으로 읽는 수집기 · 관문(collector/stack.py)이 샘플의 react · vite 같은
        # 의존성을 우리 스택으로 읽지 않게 (ADR repo의 radar-targets.json은 eval/fixture · profiles만 제외한다). 데이터 폴더에서 원래 이름으로 되돌린다
        for name in os.listdir(os.path.join(data_dir, r)):
            if name.endswith(".sample"):
                os.replace(os.path.join(data_dir, r, name), os.path.join(data_dir, r, name[: -len(".sample")]))
    ensure_experiment(data_dir)
    ensure_snapshots(data_dir)
    ensure_topics(data_dir)
    ensure_lists(data_dir)
    svc = RadarService(data_dir)
    convs = json.load(open(os.path.join(SAMPLE, "conversations.json"), encoding="utf-8"))
    out = []
    for stub, conv, days_ago in SAMPLE_SEED:
        since = (dt.datetime.now().astimezone() - dt.timedelta(days=days_ago)).isoformat(timespec="seconds")
        item_id, rep = svc.capture(convs[conv], stub=stub, since=since)
        out.append({"stub": stub, "item": item_id, "awaiting": rep.get("awaiting_approval")})
    return out


def seed(data_dir, examples=False):
    """examples=True(서버 · 명령줄)면 샘플 세트(`seed_sample`) — 「실험해 보기」 예시 결정을 capture 씨앗 **앞에** 더한다. 뒤에 더하면 씨앗 항목이
    멈출 때 찍은 지문(ADR 목록)과 달라져 처음부터 전부 ⚠ 바뀐 점(stale)으로 뜬다 (HYO-248). 회귀(test_backend)는 기본 False — eval 픽스처
    그대로(결정 건수 5개)."""
    os.makedirs(data_dir, exist_ok=True)
    if examples:  # 서버 · 명령줄 = 샘플 세트 (HYO-304). 회귀(examples=False)는 아래 eval 픽스처 그대로
        return seed_sample(data_dir)
    shutil.copytree(os.path.join(FIX, "adr-fixture"), os.path.join(data_dir, "adr-fixture"))
    for r in ("finance-verifier", "medical-mate"):  # radar-targets.json이 ../<repo>로 가리킨다
        shutil.copytree(os.path.join(FIX, "repos", r), os.path.join(data_dir, r))
    ensure_snapshots(data_dir)
    ensure_topics(data_dir)
    ensure_lists(data_dir)
    svc = RadarService(data_dir)
    convs = json.load(open(os.path.join(FIX, "conversations.json"), encoding="utf-8"))
    out = []
    for stub, conv, days_ago in SEED:
        since = (dt.datetime.now().astimezone() - dt.timedelta(days=days_ago)).isoformat(timespec="seconds")
        item_id, rep = svc.capture(convs[conv], stub=stub, since=since)
        out.append({"stub": stub, "item": item_id, "awaiting": rep.get("awaiting_approval")})
    return out


if __name__ == "__main__":
    import argparse
    import sys
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default=None, help="기본: desktop/.dev-data")
    ap.add_argument("--reset", action="store_true", help="있던 개발 데이터를 지우고 다시 만든다")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    a.data_dir = a.data_dir or os.path.join(REPO, "desktop", ".dev-data")
    if a.reset and os.path.isdir(a.data_dir):
        if not is_seeded(a.data_dir):  # 개발 데이터가 아닌 폴더를 지우지 않는다
            sys.exit(f"개발 데이터 폴더가 아니다 — 지우지 않았다: {a.data_dir}")
        shutil.rmtree(a.data_dir)
    if is_seeded(a.data_dir):
        print(f"이미 있다: {a.data_dir} (--reset으로 다시 만든다)")
    else:
        print(json.dumps(seed(a.data_dir, examples=True), ensure_ascii=False, indent=1))
