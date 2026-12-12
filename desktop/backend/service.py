"""데스크톱 앱 백엔드의 본체 — product/radar의 HITL 함수를 감싸기만 한다 (설계 docs/design/desktop-app.md §2, D1).

코어(`product/radar`)의 동작은 바꾸지 않는다. 여기서 하는 일:
  Inbox 목록  대기 중인 capture thread(checkpoint) + 검토 대기 별도 파일(`hitl.review_queue`)
  상세       대기 초안 · 저장될 ADR 미리보기(`ops.render`) · 「바뀐 점」(멈출 때의 지문과 지금의 지문 비교 — 읽기만)
  답         `capture_turn2`(approve·edit·reject + stale 답)를 그대로 부른다
  행동 로그   `<data>/events.jsonl` (실사용 지표, 비교 프로토콜 §7)
  지난 알림   행동 로그의 `notification_shown` + 클릭·항목의 지금 상태 — 읽기만, 따로 저장하지 않는다 (HYO-110)
  capture    대화 → `capture_turn1` → 승인 대기 (R9: ADR repo 쓰기 0)
  Decisions  `radar.py list` + ADR 파일 제목 — 읽기만 (R8: status는 화면에서 바꾸지 않는다)
  실행       `detect`·`revisit` 그래프를 그대로 한 번 돌리고 보고서를 요약한다 (`<data>/runs.jsonl`)
  확인 필요   자리 질의 「확인 필요」(detect 입력 폴더의 check.json, HYO-245) — 주당 Inbox 항목 하나. 후보마다 초안 만들기(그 한 건만 detect) ·
             기각(`hitl.reject_sources` — detect 거부와 같은 기억), 나머지 전부 기각. 줄 상태는 `<data>/check-rows.json`

안전 (작업 지시서 §5):
  - 모델은 스텁이 기본이다. 실제 모델은 **데모 모드**(`RADAR_APP_MODEL=anthropic` + `RADAR_APP_DEMO=1`, HYO-85)에서만 — 하나만 있으면 거부한다
  - 데모 모드는 ADR repo **사본**(`<data>/adr`, 원본 `RADAR_DEMO_ADR` 기본 `../adr`)에만 쓰고, detect는 `RADAR_DEMO_SNAPSHOT`(pipeline.detect_feed 출력)을 읽는다
  - 내보내기는 늘 로컬(`RADAR_EXPORT=local` — git을 부르지 않고 승인 기록만, `export.LocalExporter`). 물려받은 `RADAR_EXPORT`는 지우고
    `RADAR_DRY_RUN=1`을 강제한다 — git push가 켜질 길이 없다 (`hitl.exporter_for`)
  - 키(.env)는 이 프로세스만 읽는다 (스텁 모드에서는 읽지도 않는다)

실사용 모드 (`RADAR_APP_MODE=real`, HYO-99 3단계 — 레포 주인 결정 10/26): 실제 ADR repo(`RADAR_REAL_ADR`, 기본 `../adr`)에 쓰고 main에 push한다.
  - 시작 검사: ADR repo가 git 작업 사본의 맨 위 · main 브랜치 · origin 있음 · docs/adr와 radar-targets.json 있음 · 데이터 폴더와 안 겹침.
    엔진이 claude-cli · codex-cli면 CLI 바이너리도. 하나라도 틀리면 시작을 거부한다 (데모·RADAR_APP_MODEL과 같이 주면 거부)
  - 엔진: detect·revisit = `RADAR_APP_ENGINE`(기본 claude-cli — 구독 `claude -p`, engines.ClaudeCliRunner) · codex-cli(구독 `codex exec`,
    engines.CodexCliRunner, HYO-275 — `RADAR_APP_ENGINE`이 없고 `RADAR_AGENT=codex`면 이쪽이 기본) · api. capture는 늘 API(.env 키)
  - ctx 둘: 그래프 실행(detect·revisit)은 dry-run + 로컬 내보내기 — 초안은 작업 사본에만 쓰고 검토 대기로 둔다 (check_scope).
    답·capture는 `RADAR_EXPORT=git`(dry-run 아님) — 승인 = 커밋 1개를 main에 push (hitl-state 결정 8)
  - revisit 직후 `revisit_last_checked`만 바뀐 파일은 승인 없이 커밋·push한다 (`hitl.export_record` — 기록용 칸 밖이 바뀌었으면 거부)
  - 실행 전: radar-snapshots(`RADAR_SNAPSHOT_REPO`, 기본 `../radar-snapshots`)를 pull만 하고 가장 새 `detect/<주차>/`(pipeline.detect_feed 출력)를
    detect 입력으로 쓴다 — 만드는 쪽은 수집 PC(Windows)의 주간 작업이다. ADR repo는 원격을 따라잡는다(ff)

읽기(Inbox·상세·Decisions)는 쓰기 잠금을 기다리지 않는다 — 실제 모델 실행(분 단위) 동안에도 화면이 멈추지 않게. 쓰기는 lock 하나로 줄 세운다.
"""

import asyncio
import copy
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(REPO, "product"))
sys.path.insert(1, REPO)  # pipeline.detect_feed — 실행 요약의 건수 한 줄 (HYO-84)

import proposals  # noqa: E402  — 제안 정리 규칙 · 글 고치기 (HYO-247)
import engine_status  # noqa: E402
import scheduling  # noqa: E402  — 칸 계산 · 다시 돌기 상한 (HYO-281)
import usage_status  # noqa: E402
from radar import corpus, detect_ops, engines, hitl  # noqa: E402  — radar/__init__이 spike/common을 경로에 올린다 · corpus = revisit 코퍼스 검색 (HYO-263)
from radar.adr_copy import copy_adr  # noqa: E402
from radar.export import ExportRefused, GhPr  # noqa: E402
from radar import script as stub_scripts  # noqa: E402
from radar.capture import capture_turn1, capture_turn2, pending_items  # noqa: E402
from radar.detect import detect  # noqa: E402
from radar.revisit import revisit  # noqa: E402
from radar.stub_model import StubChat  # noqa: E402
from common import ops  # noqa: E402
from pipeline.detect_feed import check_input, check_item, funnel_line, slot_entry, url_key  # noqa: E402
from pipeline import basis  # noqa: E402
from db.app_state import FileStore  # noqa: E402  — 실행 기록 · 행동 로그 · 작업 저장소 (HYO-310)
from pipeline.importance.signals import norm, read_runtime_versions  # noqa: E402  — repo 보기: 기술 이름 정규화 · 언어 런타임 (HYO-302)
from pipeline import experiment  # noqa: E402  — 실험해 보기 (HYO-116)
from pipeline import tryout  # noqa: E402  — 제안의 고정 버전 읽기 (HYO-247)
from pipeline import topic_hier  # noqa: E402
from pipeline import skill_line  # noqa: E402
from collector import health as source_health  # noqa: E402  — 은퇴한 출처 줄 빼기 (HYO-253)
from pipeline.importance.card_action import card_action  # noqa: E402
from common.core import SKILL_RADAR, Ctx, RadarError, radar  # noqa: E402
from common.env import MODEL as REAL_MODEL, load_dotenv  # noqa: E402
from common.schemas import AdrDraft, RevisitCondition  # noqa: E402
import yaml  # noqa: E402
from classification import classification  # noqa: E402

STATE_FILE = "capture-checkpoint.sqlite"
META_FILE = "app-meta.json"
EVENTS_FILE = "events.jsonl"
RUNS_FILE = "runs.jsonl"
EXPERIMENTS_FILE = "experiments.jsonl"  # 실험해 보기 결과 한 줄씩 (HYO-116)
REAL_DEFAULTS_FILE = "real-defaults.json"  # 실사용 첫 시작의 기본값 선택 (HYO-271) — 이력 없는 새 폴더에서만 만든다
SHADOW_FILE = "shadow.jsonl"  # API 그림자 기록 (HYO-99 3단계) — 화면에 안 띄운다
SKILL_SHADOW_DIR = "shadow-skill"  # 스킬 그림자 (HYO-166, 비교 프로토콜 §7 「같은 순간 짝」) — <data>/shadow-skill/<주>/. 11/22까지 봉인
SKILL_SHADOW_INDEX = "index.jsonl"  # 주마다 한 줄 — 성공 · 실패 · 이유만 (내용은 주 폴더에)
SKILL_SHADOW_UNTIL = "2026-11-22"  # 등록한 짝은 W46 · W47 — 실사용 기간 끝(Max 지원 종료)까지만 돈다. RADAR_SKILL_SHADOW_UNTIL로 옮긴다
TOPICS_SAVED_FILE = "topics-saved.json"  # 저장한 화제 {"items": [...]} — 주차 파일과 따로 둔 복사본
TOPIC_HIER_FEEDBACK_FILE = "topic-hier-feedback.jsonl"  # 화제 부모 제안 응답 (HYO-152) — 추가만 하는 JSONL, 마지막 응답이 센다
BRANCH_ORDER = ("P1-prefix", "P1-shared", "P2")  # 갈래 동률이면 이 순서
WEEK_NAME = re.compile(r"^\d{4}-W\d{2}$")  # 화제 주차 파일 이름 (pipeline.topics의 `<주차>.json`)
CAPTURE_SEED_POSTS = 5  # capture 창에 미리 채우는 글 수
LISTS_DIR = "lists"     # 스텁 · 데모의 이번 주 목록 `<data>/lists/<주차>/list.json` (실사용은 radar-snapshots/detect/<주차>/list.json, HYO-168)
LIST_FILE = "list.json"
SOURCE_HEALTH_FILE = "source-health.json"  # 출처 건강 검사 (HYO-172)
LIST_KEYS = ("always", "tech", "slots", "alarm", "not_ours")
TOPICS_MORE_MAX = 120  # 화제 탭 「더 보기」 상한 (HYO-154) — 부모 제안 규칙을 오프라인에서 잰 범위 (gold-w42·w43 상위 120)
ANSWERS_FILE = "answers.json"  # 접수했지만 아직 ADR repo에 반영 못 한 답 (HYO-217) — 앱 데이터에만
ALERTS_FILE = "alerts.json"  # revisit 충족 알림 — Inbox 항목 (화면 설계 ③). 앱 데이터에만, ADR repo에는 안 쓴다
CHECK_FILE = "check.json"  # 자리 질의 「확인 필요」 (pipeline.detect_feed, HYO-245) — 목록 주차 폴더(list.json 옆)
CHECK_STATE_FILE = "check-rows.json"  # 「확인 필요」 줄마다 답한 상태 {주차: {줄 id: {state, at, …}}} — 앱 데이터에만 (거부 기억은 ADR repo)
CHECK_PREFIX = "check-"  # Inbox 항목 id = check-<주차>
DEFAULT_STUB = "JHS-014"  # 2턴 스텁 대본 — 2턴에서는 도구 결과 순서만 보고 끝내므로 항목마다 달라도 같다 (stub_policy.capture_step)
SAMPLE_MARK = "sample-set.json"  # 스텁 앱 샘플 세트 표시 (devdata.seed_sample) — 있으면 코어 대본 대신 sample/stub_script.json을 쓴다
SAMPLE_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sample", "stub_script.json")
UI_EVENTS = ("app_opened", "item_opened", "notification_shown", "notification_clicked", "capture_opened", "decision_opened",
             "topics_opened", "topic_opened")
FLOWS = ("detect", "revisit")
MAX_CONVERSATION = 200_000
OK_OUTCOMES = ("written", "rejected", "discarded", "rejudge", "recovered")
NUMBER_NOTE = "번호는 저장할 때 정해짐"
DEMO_ADR_DEFAULT = os.path.join(os.path.dirname(REPO), "adr")
APP_MODES = ("stub", "real")
ENGINES = ("claude-cli", "codex-cli", "api")
SNAPSHOT_REPO_DEFAULT = os.path.join(os.path.dirname(REPO), "radar-snapshots")
DETECT_FEEDS = "detect"  # radar-snapshots/detect/<주차>/ — 수집 PC가 관문 → detect 입력까지 만들어 push한다
TOPICS_DIR_REAL = "topics"  # radar-snapshots/topics/<주차>.json — 수집 PC의 주간 사슬 topics 단계 (collector/weekly.py TOPICS_DIR, #399)
REVISIT_FEEDS = "revisit"  # radar-snapshots/revisit/<주차>/ — 같은 주 ADR source_hint 문서 + detect 입력 (HYO-159)
LOGIN_REQUIRED_ERROR = "login_required: claude에 로그인되어 있지 않다"
LOGIN_REQUIRED_SUMMARY = ("실행하지 못했다 — claude에 로그인되어 있지 않다. 터미널에서 `claude auth login --claudeai`로 로그인하거나 "
                          "RADAR_APP_ENGINE=api(.env 키)로 바꾼 뒤 다시 돌린다. 「새 소식 없음」이 아니다")
CODEX_LOGIN_REQUIRED_ERROR = "login_required: codex에 로그인되어 있지 않다"   # HYO-275 — 엔진이 codex-cli일 때
CODEX_LOGIN_REQUIRED_SUMMARY = ("실행하지 못했다 — codex에 로그인되어 있지 않다. 터미널에서 `codex login`으로 ChatGPT에 로그인한 뒤 다시 돌린다. "
                                "「새 소식 없음」이 아니다")


class _NotRun(Exception):
    """모델을 부르기 전에 멈춘 실행 — run()이 칸을 쓰지 않는 실패 기록(error · 요약 한 줄 · hold)으로 바꾼다 (HYO-281, scheduling 머리말).
    hold: engine = 실행 앞 엔진 검사(로그아웃 · API 키 로그인) · missed = 앱이 꺼져 있어 detect 입력이 낡음."""

    def __init__(self, error, summary, hold):
        super().__init__(error)
        self.error, self.summary, self.hold = error, summary, hold


FEED_MAX_AGE_H = 72  # 정기 detect가 따라 돌 입력의 나이 상한 — 화 16:00 판정 → 금 오후까지. 넘으면 다음 주 입력을 기다린다 (HYO-162)


class ServiceError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def now_iso():
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def week_range(week):
    """ISO 주(`2026-W48`) → 「2026.11.24 ~ 2026.12.01」 — 화면에 보이는 주 표기 (2026-11-25 사용자: 날짜는 YYYY.mm.dd).
    주간 수집이 화요일에 돌아 한 주를 화요일 ~ 다음 화요일로 본다. 프론트 `weekLabel`(lib/format.ts)과 같은 식이다.
    형식이 다르면 그대로 돌려준다. 항목 id · 파일 이름은 그대로 `2026-W48`이다 — 이 표기는 제목에만 쓴다."""
    m = re.fullmatch(r"(\d{4})-W(\d{2})", week or "")
    if not m:
        return week
    try:
        tue = dt.date.fromisocalendar(int(m[1]), int(m[2]), 2)
    except ValueError:
        return week
    return f"{tue:%Y.%m.%d} ~ {tue + dt.timedelta(days=7):%Y.%m.%d}"


def _days(since):
    try:
        t = dt.datetime.fromisoformat(since)
    except (TypeError, ValueError):
        return 0
    if t.tzinfo is None:
        t = t.astimezone()
    return max(0, (dt.datetime.now().astimezone() - t).days)


_TITLE = re.compile(r"^#\s+(.+)$", re.M)


class RadarService:
    """한 프로세스에 하나. 쓰는 일은 전부 lock 하나로 줄 세운다 (Inbox 답 · capture · 시드)."""

    def __init__(self, data_dir, *, adr_dir=None, targets=None, model=None, radar_py=SKILL_RADAR,
                 demo=None, demo_adr=None, demo_snapshot=None, chat_factory=None, app_mode=None, real_adr=None, snapshot_repo=None,
                 engine=None, async_answers=None, store=None):
        self.data_dir = os.path.abspath(data_dir)
        # 실행 기록 · 행동 로그 · 작업 (HYO-310) — 파일(기본) | DB(server.main이 실사용 모드에 넘긴다, db/app_state.py)
        self.store = store or FileStore(self.data_dir)
        self.default_stub = DEFAULT_STUB
        # 스텁 앱 샘플 세트 (누구나 알아볼 예시) — 데이터 폴더의 표시가 있을 때만. 코어 대본 · eval 픽스처는 건드리지 않는다
        self.sample = None
        if os.path.exists(os.path.join(self.data_dir, SAMPLE_MARK)):
            self.sample = json.load(open(SAMPLE_SCRIPT, encoding="utf-8"))
            self.default_stub = self.sample["default"]
        self.adr_dir = os.path.abspath(adr_dir or os.path.join(self.data_dir, "adr-fixture", "docs", "adr"))
        self.targets = os.path.abspath(targets or os.path.join(self.adr_dir, "..", "..", "radar-targets.json"))
        self.state_path = os.path.join(self.data_dir, STATE_FILE)
        self.meta_path = os.path.join(self.data_dir, META_FILE)
        self.events_path = os.path.join(self.data_dir, EVENTS_FILE)
        self.runs_path = os.path.join(self.data_dir, RUNS_FILE)
        self.alerts_path = os.path.join(self.data_dir, ALERTS_FILE)
        self.answers_path = os.path.join(self.data_dir, ANSWERS_FILE)
        self._answers_lock = threading.Lock()  # 쓰기 잠금(self.lock)과 따로 — git 일이 길어도 새 답 접수는 안 기다린다
        self.check_path = os.path.join(self.data_dir, CHECK_STATE_FILE)
        # 레인 C 화제 (HYO-127) — `python -m pipeline.topics run --out <폴더>`가 쓴 `<주차>.json`을 읽기만 한다. 저장한 화제는 따로 (복사본)
        self.topics_dir = os.path.abspath(os.environ.get("RADAR_TOPICS_DIR") or os.path.join(self.data_dir, "topics"))
        self.topics_saved_path = os.path.join(self.data_dir, TOPICS_SAVED_FILE)
        self.topic_feedback_path = os.path.join(self.data_dir, TOPIC_HIER_FEEDBACK_FILE)
        self._hier_cache = {}  # {주차: (파일 mtime, 인덱스, {토픽 id: 제안 계산})} — 주차 파일이 바뀌면 버린다
        self.jobs = None  # jobs.Jobs가 붙는다 (접수된 capture를 Inbox에)
        self.snapshot_dir = os.path.join(self.data_dir, "snapshots")
        self.tmp = os.path.join(self.data_dir, "tmp")
        self.radar_py = radar_py
        want_model = model or os.environ.get("RADAR_APP_MODEL") or "stub"
        demo = (os.environ.get("RADAR_APP_DEMO") == "1") if demo is None else demo
        app_mode = app_mode or os.environ.get("RADAR_APP_MODE") or "stub"
        if app_mode not in APP_MODES:
            raise ServiceError(500, f"RADAR_APP_MODE {app_mode!r} — {list(APP_MODES)}")
        if app_mode == "real" and (demo or model or os.environ.get("RADAR_APP_MODEL")):
            raise ServiceError(500, "실사용 모드는 데모(RADAR_APP_DEMO)·RADAR_APP_MODEL과 같이 쓰지 않는다 — 엔진은 RADAR_APP_ENGINE")
        # 실제 모델은 과금이다 — 데모 플래그와 모델 이름을 둘 다 명시해야 연다. 하나만 있으면 실수로 보고 거부한다 (HYO-85)
        if (want_model != "stub" or demo) and not (want_model == "anthropic" and demo):
            raise ServiceError(500, f"모델 {want_model!r} · 데모 {demo}: 실제 모델은 데모 모드에서만 — RADAR_APP_MODEL=anthropic과 RADAR_APP_DEMO=1을 "
                                    "같이 준다 (아니면 둘 다 비워 스텁)")
        self.mode = "real" if app_mode == "real" else "demo" if demo else "stub"
        self.model_name = "stub" if self.mode == "stub" else REAL_MODEL
        self.flows = ("detect",) if demo else FLOWS  # 데모는 detect만 실제 모델로 — revisit은 데모 입력에 출처가 없어 의미가 없다
        self.chat_factory = chat_factory  # 테스트가 실제 모델 자리에 대역을 꽂는다 (API 호출 없이 데모·실사용 모드 배관 검사)
        self.demo_info = self.real_info = None
        self.shadow = False  # 실사용 + claude-cli면 켜진다 (_setup_real)
        self.review_pr = False  # 실사용이면 켜진다 (_setup_real, HYO-158)
        self._blocked_said = {}  # 항목 → 마지막으로 알린 막힘 이유 — 같은 막힘은 정기 확인마다 다시 찍지 않는다 (HYO-225)
        self._gh_client = None
        self.revisit_dir = None  # 실사용 revisit이 볼 revisit/<주>/ (_prepare_real, HYO-159)
        self.shadow_factory = None  # 테스트가 그림자 모델 자리에 대역을 꽂는다
        self.shadow_async = True  # 테스트는 False — 실행 끝에 바로 돈다
        self.shadow_threads = []
        self._shadow_lock = threading.Lock()
        # 스킬 그림자 (HYO-166) — API 그림자(self.shadow, 엔진 비교)와 다른 것: 정기 detect 뒤 skill@v1을 라이브로 한 번 (_setup_real)
        self.skill_shadow = False
        self.skill_shadow_ref = skill_line.SKILL_REF  # 테스트는 HEAD — CI checkout에는 tag가 없다
        self.skill_shadow_until = os.environ.get("RADAR_SKILL_SHADOW_UNTIL") or SKILL_SHADOW_UNTIL
        self.skill_shadow_async = True
        self.skill_shadow_threads = []
        self.login_launcher = subprocess.Popen  # 테스트는 바꿔 끼운다 — 실제 터미널을 열지 않게
        self._engine_cache = None  # (시각, 상태) — 화면이 자주 불러도 claude를 매번 띄우지 않게
        self.engine = None if self.mode == "stub" else "api"
        if demo:
            self._setup_demo(demo_adr or os.environ.get("RADAR_DEMO_ADR") or DEMO_ADR_DEFAULT,
                             demo_snapshot or os.environ.get("RADAR_DEMO_SNAPSHOT"))
        if self.mode == "real":
            self._setup_real(real_adr or os.environ.get("RADAR_REAL_ADR") or DEMO_ADR_DEFAULT,
                             snapshot_repo or os.environ.get("RADAR_SNAPSHOT_REPO") or SNAPSHOT_REPO_DEFAULT,
                             engine or os.environ.get("RADAR_APP_ENGINE") or self._default_engine())
        os.makedirs(self.tmp, exist_ok=True)
        self.usage = usage_status.UsageMonitor(self)  # 구독 사용량 (HYO-271) — 자동 갱신은 serve()가 start()할 때부터
        self.lock = threading.RLock()
        # 답 접수(HYO-217): 실사용은 답을 적어 두고 바로 돌려준 뒤 git·PR 일을 export 작업이 한다. 스텁·데모는 내보내기가 로컬이라 그대로 동기
        if async_answers is None:
            async_answers = {"1": True, "0": False}.get(os.environ.get("RADAR_APP_ANSWER_ASYNC"), self.mode == "real")
        self.async_answers = async_answers

    @staticmethod
    def _agent():
        """주간 사슬 스위치(`RADAR_AGENT`, HYO-275) — claude(기본) · codex. 못 읽는 값이면 claude로 두고 알아서 멈추지 않는다 (엔진 이름은 따로 검사한다)."""
        try:
            from pipeline import agent
            return agent.current()
        except (SystemExit, ImportError):
            return "claude"

    def _default_engine(self):
        """`RADAR_APP_ENGINE`이 없을 때의 실사용 엔진 — 스위치가 codex면 codex-cli, 아니면 예전과 같은 claude-cli."""
        return "codex-cli" if self._agent() == "codex" else "claude-cli"

    def _cli_kind(self):
        """`GET /engine`이 읽을 CLI — codex-cli 엔진이면 codex. 스텁(엔진 없음)은 스위치가 codex일 때만 codex를 읽는다. 그 밖에는 예전과 같은 claude."""
        return "codex" if self.engine == "codex-cli" or (self.engine is None and self._agent() == "codex") else "claude"

    def _setup_demo(self, adr_src, snapshot):
        """데모 모드 — ADR 사본(처음 한 번 복사, 있으면 이어 쓴다)과 detect 입력 폴더. 원본 ADR repo는 읽기만 한다."""
        adr_src = os.path.abspath(adr_src)
        if not snapshot or not os.path.exists(os.path.join(snapshot, "feed.json")):
            raise ServiceError(500, f"데모 모드: RADAR_DEMO_SNAPSHOT에 feed.json이 없다 ({snapshot!r}) — python -m pipeline.detect_feed로 만든다")
        if _overlaps(adr_src, self.data_dir):
            raise ServiceError(500, f"데모 모드: 데이터 폴더 {self.data_dir}와 원본 ADR repo {adr_src}가 겹친다 — 사본이 원본을 덮을 수 있다")
        copy_root = os.path.join(self.data_dir, "adr")
        if not os.path.isdir(os.path.join(copy_root, "docs", "adr")):
            if not os.path.isdir(os.path.join(adr_src, "docs", "adr")):
                raise ServiceError(500, f"데모 모드: 원본 ADR repo에 docs/adr가 없다 ({adr_src})")
            os.makedirs(self.data_dir, exist_ok=True)
            copy_adr(adr_src, copy_root)
        self.adr_dir = os.path.join(copy_root, "docs", "adr")
        self.targets = os.path.join(copy_root, "radar-targets.json")
        self.snapshot_dir = os.path.abspath(snapshot)
        self.demo_info = {"adr_source": adr_src, "adr_copy": copy_root, "snapshot": self.snapshot_dir}

    def _setup_real(self, adr_root, snapshot_repo, engine):
        """실사용 모드 — 실제 ADR repo가 맞는지 보고 아니면 시작을 거부한다 (머리말). detect 입력은 실행 때마다 고른다 (`_prepare_real`)."""
        adr_root, snapshot_repo = os.path.abspath(adr_root), os.path.abspath(snapshot_repo)
        errs = []
        if engine not in ENGINES:
            errs.append(f"RADAR_APP_ENGINE {engine!r} — {list(ENGINES)}")
        for rel in (os.path.join("docs", "adr"), "radar-targets.json"):
            if not os.path.exists(os.path.join(adr_root, rel)):
                errs.append(f"ADR repo에 {rel}가 없다")
        top = _git(adr_root, "rev-parse", "--show-toplevel")
        if top is None or not _same_dir(top, adr_root):
            errs.append(f"git 작업 사본의 맨 위가 아니다 (git 맨 위: {top})")
        else:
            branch = _git(adr_root, "rev-parse", "--abbrev-ref", "HEAD")
            if branch != "main":
                errs.append(f"브랜치가 main이 아니다 ({branch}) — 승인은 main에 push한다")
            if not _git(adr_root, "remote", "get-url", "origin"):
                errs.append("origin 원격이 없다")
        if _overlaps(adr_root, self.data_dir):
            errs.append(f"데이터 폴더 {self.data_dir}와 ADR repo가 겹친다")
        claude_bin = None
        if engine == "claude-cli":
            claude_bin = os.environ.get("RADAR_CLAUDE_BIN") or shutil.which("claude")
            if not claude_bin or not (os.path.exists(claude_bin) or shutil.which(claude_bin)):
                errs.append(f"claude CLI를 못 찾았다 ({claude_bin}) — 설치하거나 RADAR_CLAUDE_BIN, 아니면 RADAR_APP_ENGINE=api")
        codex_bin = None
        if engine == "codex-cli":
            codex_bin = os.environ.get("RADAR_CODEX_BIN") or shutil.which("codex")
            if not codex_bin or not (os.path.exists(codex_bin) or shutil.which(codex_bin)):
                errs.append(f"codex CLI를 못 찾았다 ({codex_bin}) — 설치하거나 RADAR_CODEX_BIN, 아니면 RADAR_APP_ENGINE=claude-cli · api")
        if errs:
            raise ServiceError(500, f"실사용 모드를 열지 않았다 — ADR repo {adr_root}: " + " · ".join(errs))
        self.engine, self.snapshot_repo = engine, snapshot_repo
        if engine == "codex-cli":
            from pipeline import agent
            self.model_name = f"codex-cli/{agent.codex_model()}"   # 실행 기록 · health가 Claude 모델 이름을 말하지 않게
        self.adr_dir = os.path.join(adr_root, "docs", "adr")
        self.targets = os.path.join(adr_root, "radar-targets.json")
        self.snapshot_dir = _latest_feed(snapshot_repo) or os.path.join(snapshot_repo, DETECT_FEEDS)
        # 화제 (HYO-127, #399): 수집 PC의 주간 사슬이 radar-snapshots/topics/<주차>.json을 push한다 — <data>/topics는 아무도 안 쓴다
        if not os.environ.get("RADAR_TOPICS_DIR"):
            self.topics_dir = os.path.join(snapshot_repo, TOPICS_DIR_REAL)
        # API 그림자 (사용자 10/26): 주 엔진이 구독 CLI면 같은 입력을 API로도 돌려 기록만 — 4주 뒤 엔진 비교. RADAR_SHADOW=off로 끈다
        # 첫 실사용 시작(이력 없는 새 데이터 폴더)이면 기본이 꺼짐이다 (HYO-271) — 환경 변수를 직접 준 칸은 그 값이 이긴다
        self.real_defaults = self._real_defaults()
        shadow_on = os.environ.get("RADAR_SHADOW", "on" if self.real_defaults["shadow"] else "off") != "off"
        self.shadow = engine == "claude-cli" and shadow_on
        # 스킬 그림자 (HYO-166, 사용자 11/3): 정기 detect 뒤 같은 기기에서 스킬 detect를 구독 CLI로 — 기록만, 봉인. RADAR_SKILL_SHADOW=off로 끈다
        # API 그림자와 같은 기본값을 따른다 (둘 다 사용량을 쓴다)
        skill_on = os.environ.get("RADAR_SKILL_SHADOW", "on" if self.real_defaults["shadow"] else "off") != "off"
        self.skill_shadow = engine == "claude-cli" and skill_on
        # 검토 PR (HYO-158, 사용자 11/2): detect 초안을 ADR repo PR로 — merge = 채택 · close = 기각. RADAR_REVIEW=app이면 앱 Inbox에서만
        self.review_pr = os.environ.get("RADAR_REVIEW", "pr") != "app"
        # codex-cli(HYO-275)는 API 그림자 · 스킬 그림자를 쓰지 않는다 — 둘 다 Claude(API 키 · `claude -p`)로 도는 비교 장치라서 (켜 달라고 해도 꺼진 채)
        self.real_info = {"adr_repo": adr_root, "snapshot_repo": snapshot_repo, "claude_bin": claude_bin, "codex_bin": codex_bin, "shadow": self.shadow,
                          "skill_shadow": self.skill_shadow, "review": "pr" if self.review_pr else "app"}

    def _real_defaults(self):
        """실사용 첫 시작의 기본값 (HYO-271). 정기 실행 · API 그림자는 사용량을 쓰므로, 이력이 없는 새 데이터 폴더의 첫 시작은 꺼진 채 연다.
        - `<data>/real-defaults.json`이 있으면 그 값 (한 번 정한 선택은 재시작해도 같다 — 지우면 다시 정한다)
        - 없고 `runs.jsonl`이 있으면 이력이 있는 폴더 — 예전 기본(켜짐), 파일은 만들지 않는다
        - 둘 다 없으면 첫 시작 — 꺼짐으로 정하고 파일에 남긴다
        환경 변수(RADAR_SCHEDULE · RADAR_SHADOW)를 직접 준 칸은 이 값보다 항상 우선한다 (소비하는 쪽에서)."""
        path = os.path.join(self.data_dir, REAL_DEFAULTS_FILE)
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
            return {"schedule": bool(d.get("schedule")), "shadow": bool(d.get("shadow")), "first_start": bool(d.get("first_start", True))}
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            return {"schedule": False, "shadow": False, "first_start": True}  # 읽을 수 없는 파일 — 안전한 쪽(꺼짐)
        if self.store.has_runs():
            return {"schedule": True, "shadow": True, "first_start": False}
        rec = {"schedule": False, "shadow": False, "first_start": True, "decided": dt.date.today().isoformat(),
               "note": "새 데이터 폴더의 첫 실사용 시작 — 정기 실행 · API 그림자를 꺼 둔다. 켜려면 RADAR_SCHEDULE=on · RADAR_SHADOW=on, 또는 이 파일의 값을 true로 고친다"}
        try:
            os.makedirs(self.data_dir, exist_ok=True)
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                json.dump(rec, f, ensure_ascii=False, indent=1)
        except OSError:
            pass
        return {"schedule": False, "shadow": False, "first_start": True}

    def schedule_default_on(self):
        """정기 실행을 켤지 — RADAR_SCHEDULE이 있으면 그 값, 없으면 실사용은 첫 시작 기본값 (이력 있는 폴더는 켜짐), 그 밖의 모드는 꺼짐."""
        env = os.environ.get("RADAR_SCHEDULE")
        if env is not None:
            return env == "on"
        return self.mode == "real" and bool(self.real_defaults["schedule"])

    def real_defaults_notice(self):
        """첫 시작이라 기본을 꺼 둔 칸이 있으면 알림 한 줄 (없으면 None) — 서버 시작 로그가 찍는다."""
        if self.mode != "real" or not self.real_defaults["first_start"]:
            return None
        off, how = [], []
        if os.environ.get("RADAR_SCHEDULE") is None and not self.real_defaults["schedule"]:
            off.append("정기 실행")
            how.append("RADAR_SCHEDULE=on")
        claude_only = self.engine != "codex-cli"   # 그림자 둘은 Claude 엔진의 비교 장치 — codex-cli에서는 애초에 안 켜진다 (HYO-275)
        if claude_only and os.environ.get("RADAR_SHADOW") is None and not self.real_defaults["shadow"]:
            off.append("API 그림자")
            how.append("RADAR_SHADOW=on")
        if claude_only and os.environ.get("RADAR_SKILL_SHADOW") is None and not self.real_defaults["shadow"]:
            off.append("스킬 그림자")
            how.append("RADAR_SKILL_SHADOW=on")
        if not off:
            return None
        last = off[-1][-1]
        obj = "을" if "가" <= last <= "힣" and (ord(last) - 0xAC00) % 28 else "를"   # 받침이 있으면 을 (예: 정기 실행 + 을)
        return (f"첫 실사용 시작이라 구독 사용량을 아끼려고 {', '.join(off)}{obj} 꺼 둔 채 연다. "
                f"켜려면 {' '.join(how)}로 다시 시작하거나 {os.path.join(self.data_dir, REAL_DEFAULTS_FILE)}의 값을 true로 고친다")

    def _api_key(self):
        return bool(load_dotenv().get("ANTHROPIC_API_KEY"))

    def chat(self, flow, script=None):
        """흐름 하나의 모델. 스텁이면 대본, 데모면 실제 Claude, 실사용이면 detect·revisit은 엔진(claude-cli · api), capture는 API.
        테스트는 chat_factory로 대역을 꽂는다."""
        if self.mode == "stub":
            return StubChat(script=script, flow=flow)
        if self.chat_factory is not None:
            return self.chat_factory(flow)
        if self.mode == "real" and flow != "capture" and self.engine == "claude-cli":
            from radar.engines import ClaudeCliRunner
            return ClaudeCliRunner(model=REAL_MODEL, bin=self.real_info["claude_bin"])
        if self.mode == "real" and flow != "capture" and self.engine == "codex-cli":
            from radar.engines import CodexCliRunner
            return CodexCliRunner(bin=self.real_info["codex_bin"])   # 모델은 RADAR_CODEX_MODEL (없으면 codex 기본)
        if not self._api_key():  # anthropic_key()는 SystemExit — 작업 일꾼을 죽이지 않게 먼저 본다
            raise ServiceError(409, f".env에 ANTHROPIC_API_KEY가 없다 — {flow}는 API로 돈다")
        from radar import models
        return models.make_anthropic()

    def health(self):
        h = {"ok": True, "mode": self.mode, "data_dir": self.data_dir, "adr_dir": self.adr_dir,
             "model": self.model_name, "flows": list(self.flows), "engine": self.engine,
             "repos": sorted(self._target_paths())}
        if self.demo_info:
            h["demo"] = {**self.demo_info, "funnel": self._funnel_line()}
        if self.real_info:
            feed = self.snapshot_dir if os.path.exists(os.path.join(self.snapshot_dir, "feed.json")) else None
            h["real"] = {**self.real_info, "snapshot": feed, "week": os.path.basename(feed) if feed else None,
                         "api_key": self._api_key(), "funnel": self._funnel_line()}
        return h

    ENGINE_TTL = 15

    def engine_info(self, refresh=False):
        """엔진 상태 (`GET /engine`) — 지금 detect·revisit을 돌릴 수 있나 · CLI 설치·버전·로그인. 스텁에서도 CLI는 읽는다(읽기만, 사용량 0).
        CLI 상태는 ENGINE_TTL초 동안 다시 쓴다 — refresh면 새로 읽는다 (로그인 창을 닫고 난 뒤)."""
        now, kind = time.time(), self._cli_kind()
        if refresh or self._engine_cache is None or now - self._engine_cache[0] > self.ENGINE_TTL or self._engine_cache[2] != kind:
            status = engine_status.codex_status(self._codex_bin()) if kind == "codex" else engine_status.cli_status(self._claude_bin())
            self._engine_cache = (now, status, kind)
        cli = self._engine_cache[1]
        api_key = self.mode != "stub" and self._api_key()
        ready, reason = engine_status.readiness(self.engine, cli, api_key)
        return {"mode": self.mode, "engine": self.engine, "ready": ready, "reason": reason, "cli": cli,
                "api_key": api_key, "capture_ready": self.mode == "stub" or api_key,
                "login_command": engine_status.login_command(cli["path"], kind)}

    def _engine_gate(self):
        """실사용 · 구독 CLI 엔진의 실행 앞 검사 → (막음, 요약에 남길 줄). 막음 = (error, 요약 한 줄) 또는 None.
        엔진 상태는 화면에만 보이고 실행을 막지 않았다 — API 키로 로그인된 CLI는 env의 키를 지워도 API로 과금된다 (HYO-275).
        상태를 끝까지 읽은 확실한 경우(로그아웃 · 구독이 아닌 로그인)만 막는다. 못 읽었으면(없음 · --version 실패 · 시간 초과 · 모르는 출력)
        막지 않고 한 줄만 남긴다 — 확실하지 않은 걸로 막으면 정기 실행이 5분마다 막힌 채 그 주를 보낸다. 로그인 문제면 실행 뒤 HYO-278 검사가 잡는다.
        막힌 기록은 칸을 쓰지 않는다(hold engine, HYO-281). CLI 상태는 engine_info의 캐시(ENGINE_TTL)를 쓴다 — 사이드바가 늘 새로 읽어 둔다"""
        if self.mode != "real" or self.engine not in ("claude-cli", "codex-cli"):
            return None, None
        info = self.engine_info()
        if info["ready"]:
            return None, None
        cli, codex = info["cli"], self.engine == "codex-cli"
        if cli.get("error") or not cli.get("installed"):
            return None, f"엔진 상태를 못 읽었다 — 그대로 돈다 ({(cli.get('error') or '?')[:120]})"
        if not cli.get("logged_in"):
            return ((CODEX_LOGIN_REQUIRED_ERROR, CODEX_LOGIN_REQUIRED_SUMMARY) if codex else (LOGIN_REQUIRED_ERROR, LOGIN_REQUIRED_SUMMARY)), None
        return (f"engine_not_ready: {info['reason']}", f"실행하지 못했다 — {info['reason']}. 「새 소식 없음」이 아니다"), None

    def engine_login(self):
        """OS 터미널에 `claude auth login --claudeai`(codex-cli면 `codex login`)를 연다 (`POST /engine/login`). 로그인은 사람이 터미널에서 마친다 — 앱은 코드를 받지 않는다."""
        self._engine_cache = None
        kind = self._cli_kind()
        res = engine_status.open_login(self._codex_bin() if kind == "codex" else self._claude_bin(), launcher=self.login_launcher, kind=kind)
        self.log("engine_login", None, opened=res["opened"])
        return res

    def _claude_bin(self):
        return (self.real_info or {}).get("claude_bin") or engine_status.find_bin()

    def _codex_bin(self):
        return (self.real_info or {}).get("codex_bin") or engine_status.find_codex_bin()

    def _funnel_line(self):
        try:
            return funnel_line(json.load(open(os.path.join(self.snapshot_dir, "funnel.json"), encoding="utf-8")))
        except (OSError, ValueError):
            return None

    def _gate_why(self):
        """detect 입력을 만든 관문의 「왜 남았나」 (pipeline.detect_feed의 gate.json: url → reason·kept_by). 없으면 {}."""
        return self._snapshot_json("gate.json", {})

    _JSON_CACHE = {}  # 경로 → ((mtime_ns, size, inode), 값) — 스냅숏 폴더의 큰 JSON을 Inbox가 5초마다 다시 파싱하지 않게 (HYO-311)
    _JSON_CACHE_LOCK = threading.Lock()

    def _snapshot_json(self, name, default):
        """스냅숏 폴더의 JSON 하나 — 파일이 안 바뀌었으면(mtime_ns · 크기 · inode) 캐시의 같은 객체. **읽기만 한다 — 돌려받은 값을 고치지 않는다**
        (고치면 다음 읽기에 샌다). 없거나 못 읽으면 default."""
        p = os.path.join(self.snapshot_dir, name)
        try:
            st = os.stat(p)
            key = (st.st_mtime_ns, st.st_size, st.st_ino)
            with RadarService._JSON_CACHE_LOCK:
                hit = RadarService._JSON_CACHE.get(p)
            if hit and hit[0] == key:
                return hit[1]
            with open(p, encoding="utf-8") as f:
                val = json.load(f)
            with RadarService._JSON_CACHE_LOCK:
                if len(RadarService._JSON_CACHE) >= 64:
                    RadarService._JSON_CACHE.clear()
                RadarService._JSON_CACHE[p] = (key, val)
            return val
        except (OSError, ValueError):
            return default

    # ── 환경 ─────────────────────────────────────────────────────

    def env(self, export=None):
        """실사용 모드의 기본(export=None)은 git 내보내기 — 답·capture. 그래프 실행은 export=False (머리말 「ctx 둘」). 스텁·데모는 늘 로컬."""
        git_export = self.mode == "real" and export is not False
        env = {k: v for k, v in os.environ.items() if k not in ("RADAR_EXPORT", "RADAR_DRY_RUN")}  # 내보내기 스위치는 물려받지 않는다
        env.update({
            "RADAR_ADR_DIR": self.adr_dir, "RADAR_TARGETS": self.targets,
            # 로컬: 승인 기록만 — git을 부르지 않는다. detect 초안을 Inbox에서 답할 수 있게 (HYO-85)
            # dry-run이면 git 내보내기가 no-op — RADAR_EXPORT=git이 어디서 들어와도 git을 안 부른다
            "RADAR_EXPORT": "git" if git_export else "local", "RADAR_DRY_RUN": "0" if git_export else "1",
            "RADAR_SNAPSHOT_DIR": self.snapshot_dir,  # detect·revisit는 스냅숏 모드만 (check_scope) — 웹에 나가지 않는다
            "RADAR_SERVED_LOG": os.path.join(self.data_dir, "served.log"),
            # 구독 CLI 판정 폴더(도구 호출 기록) — 실행 기록 옆에 두고 14일만 남긴다 (HYO-264, engines.prune_runs)
            "RADAR_CLI_RUNS": os.path.join(self.data_dir, "cli-runs"),
            "LANGSMITH_TRACING": "false", "LANGCHAIN_TRACING_V2": "false",
            "PYTHONIOENCODING": "utf-8", "TEMP": self.tmp, "TMP": self.tmp, "TMPDIR": self.tmp,
        })
        if getattr(self, "basis_now", None):  # detect 직전에 만든 지금 기준 (HYO-162) — product detect가 입력의 관문 기준과 대조한다
            env["RADAR_BASIS_NOW"] = self.basis_now
        # 거부한 소식을 detect가 다시 올리나 (HYO-142) — 실사용은 늘 안 올린다. 스텁·데모는 같은 초안을 다시 띄워 알림을 시험하려고 올린다(바꿀 수 있다)
        if self.mode == "real":
            env["RADAR_DETECT_RESURFACE"] = "0"
        else:
            env.setdefault("RADAR_DETECT_RESURFACE", "1")
        return env

    def ctx(self, export=None):
        c = Ctx.from_env(self.env(export), radar_py=self.radar_py)
        c.now = now_iso()
        return c

    def _usage(self, ctx):
        """이 작업의 모델 사용량 (HYO-98) — ctx.events의 llm_call 줄(product/radar/llm_log)을 모은다. ctx는 작업마다 새로 만든다.
        비용은 모델별 단가표(common.env.PRICES)로 — 모르는 모델이 섞이면 None(0이 아니다). 스텁은 추정 토큰·비용 0. 부른 적 없으면 None."""
        calls = [e for e in ctx.events if e.get("type") == "llm_call"]
        if not calls:
            return None
        costs = [c.get("cost_usd") for c in calls]
        billing = {"stub" if self.mode == "stub" else c.get("billing") or "api" for c in calls}  # 구독 CLI는 subscription (engines.ClaudeCliRunner)
        equiv = [c["cost_usd_equiv"] for c in calls if c.get("cost_usd_equiv") is not None]
        return {"model": ", ".join(sorted({c.get("model") or self.model_name for c in calls})), "model_calls": len(calls),
                "input_tokens": sum(c.get("input_tokens") or 0 for c in calls), "output_tokens": sum(c.get("output_tokens") or 0 for c in calls),
                "cost_usd": None if any(x is None for x in costs) else round(sum(costs), 5), "estimated": self.mode == "stub",
                "billing": billing.pop() if len(billing) == 1 else "mixed", "cost_usd_equiv": round(sum(equiv), 5) if equiv else None}

    def model(self, item_id=None):
        sid = (self._meta().get("items", {}).get(item_id) or {}).get("stub") if item_id else None
        return self.chat("capture", self.capture_script(sid or self.default_stub))

    def capture_script(self, sid):
        """capture 스텁 대본 — 코어 대본 (product/radar/stub_script.json). 샘플 세트면 sample/stub_script.json의 것."""
        if self.sample and sid in self.sample["capture"]:
            return {**self.sample["capture"][sid], "force_propose": False}
        return stub_scripts.capture_script(sid)

    def detect_script(self):
        """detect 스텁 판단표 — 샘플 세트면 샘플 소식의 판단을 코어 표 위에 얹는다 (소식 url이 열쇠라서 서로 안 겹친다)."""
        return stub_scripts.detect_script({"detect": self.sample["detect"]} if self.sample else None)

    def revisit_script(self):
        """revisit 스텁 대본 — 코어는 JHS-001(스냅숏 S02에서 0001 c1 충족), 샘플 세트는 샘플 스냅숏에서 0005 c1 충족."""
        return stub_scripts.revisit_script(self.sample["revisit"] if self.sample else stub_scripts.SCRIPT["cases"]["JHS-001"])

    # ── 앱 메타 (대기 시작 시각 · 원래 대화) — 코어 상태가 아니라 화면용 곁다리. 없어도 목록은 나온다 ─────

    def _meta(self):
        try:
            return json.load(open(self.meta_path, encoding="utf-8"))
        except (OSError, ValueError):
            return {"items": {}}

    def _put_meta(self, item_id, **kw):
        m = self._meta()
        m.setdefault("items", {}).setdefault(item_id, {}).update(kw)
        tmp = self.meta_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(m, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.meta_path)

    # ── 행동 로그 ────────────────────────────────────────────────

    def log(self, event, item=None, source="backend", at=None, **detail):
        rec = {"at": at or now_iso(), "event": event, "item": item, "source": source, "mode": self.mode}
        if detail:
            rec["detail"] = detail
        with self.lock:
            self.store.append_event(rec)

    def ui_event(self, event, item=None, detail=None):
        if event not in UI_EVENTS:
            raise ServiceError(400, f"모르는 이벤트 {event!r} — {list(UI_EVENTS)}")
        self.log(event, item, source="app", **(detail or {}))

    def _events(self):
        """행동 로그 → [(순번, 기록)] 쓴 순서. 깨진 줄은 건너뛴다 (쓰는 중에 읽힌 마지막 줄 등). 순번은 비교 · 짝짓기에만 쓴다."""
        return self.store.events()

    # ── 지난 알림 (HYO-110) — notification_shown을 읽기만 한다. 따로 저장하지 않는다 ─────

    ANSWERS = ("approve", "edit", "reject", "ack", "reject_rest")  # reject_rest = 「확인 필요」 나머지 전부 기각 (HYO-245) — 줄마다 답은 check_draft · check_reject
    ADR_KEPT = ("written", "acked")  # 답한 뒤에도 ADR 파일이 남는 결과 — 승인으로 씀 · revisit 확인함

    def notifications(self, limit=100):
        """지난 OS 알림 — notification_shown 한 줄이 한 통. 클릭(notification_clicked) · 항목 열어 봄(item_opened) · 항목의 지금 상태를 붙인다.
        클릭 짝: detail.nid가 있으면 같은 nid, 없으면 같은 (item, kind)의 바로 앞 알림. 최근 것 먼저."""
        evs = self._events()
        shown, clicks, opened, answers = [], {}, {}, {}
        for i, e in evs:
            ev, item, d = e.get("event"), e.get("item"), e.get("detail") or {}
            if ev == "notification_shown":
                shown.append((i, e))
            elif ev == "notification_clicked":
                key = ("nid", d["nid"]) if d.get("nid") else ("ik", item, d.get("kind"))
                for j, s in reversed(shown):  # 이 클릭보다 앞선 알림 중 가장 가까운 것
                    sd = s.get("detail") or {}
                    skey = ("nid", sd.get("nid")) if d.get("nid") else ("ik", s.get("item"), sd.get("kind"))
                    if skey == key:
                        clicks.setdefault(j, e.get("at"))
                        break
            elif ev == "item_opened" and item:
                opened.setdefault(item, []).append(i)
            elif ev in self.ANSWERS and item:
                answers[item] = e  # 마지막 답이 이긴다
        picked = list(reversed(shown[-limit:] if limit else shown))
        rows_ids = []  # 보일 알림마다 가리키는 항목 id — 하나도 없으면 Inbox를 만들지 않는다 (HYO-311)
        for i, e in picked:
            d = e.get("detail") or {}
            rows_ids.append([x for x in d.get("items") or [] if isinstance(x, str)] or ([e["item"]] if e.get("item") else []))
        inbox = {r["id"]: r for r in self.inbox()} if any(rows_ids) else {}
        out = []
        for (i, e), ids in zip(picked, rows_ids):
            d = e.get("detail") or {}
            out.append({"id": f"n{i}", "at": e.get("at"), "kind": d.get("kind"), "title": d.get("title"), "body": d.get("body"),
                        "clicked": i in clicks, "clicked_at": clicks.get(i),
                        "items": [self._notification_item(x, inbox, answers, any(k > i for k in opened.get(x, []))) for x in ids]})
        return out

    def _notification_item(self, item_id, inbox, answers, was_opened):
        row, ans = inbox.get(item_id), answers.get(item_id)
        it = {"id": item_id, "status": "gone", "kind": None, "title": None, "state": None, "answer": None, "outcome": None,
              "answered_at": None, "adr": None, "new_item": None, "opened": was_opened}
        if row is not None:  # 답했어도 stale·edit_errors 등으로 아직 남아 있으면 Inbox가 이긴다
            it.update(status="inbox", kind=row["kind"], title=row["title"], state=row["state"], adr=row.get("adr"))
        elif ans is not None:
            ad = ans.get("detail") or {}
            outcome = ad.get("outcome") or ("acked" if ans["event"] == "ack" else None)
            # 남아 있는 ADR만 — 거부·버림·다시 판정은 초안을 지웠으니 번호를 넘기지 않는다 (화면이 없는 ADR로 보내지 않게)
            it.update(status="answered", answer=ans["event"], outcome=outcome, answered_at=ans.get("at"),
                      adr=ad.get("adr") if outcome in self.ADR_KEPT else None, new_item=ad.get("new_item"))
        return it

    # ── Inbox ────────────────────────────────────────────────────

    def _captures(self, ctx):
        """대기 중인 capture thread → (id, 초안, 대기 시작, 멈출 때 지문, 범위). 멈춘 대화만 읽는다 — 모델을 부르지 않는다."""
        if not os.path.exists(self.state_path):
            return []
        store, meta, out = hitl.StateStore(self.state_path), self._meta().get("items", {}), []
        waiting = set(store.threads())
        for p in pending_items(self.state_path):
            if p["id"] not in waiting:
                continue
            fp, scope = store.get(p["id"])
            since = (meta.get(p["id"]) or {}).get("since") or p["since"]
            out.append({"id": p["id"], "draft": p["draft"], "since": since, "fp": fp, "scope": scope or hitl.scope_of(p["draft"])})
        return out

    def _changes(self, ctx, fp, scope):
        """재개 때 「바뀐 점」 미리보기 — 멈출 때의 지문과 지금을 비교만 한다 (check_resume과 같은 비교, 회복·쓰기 없음)."""
        if fp is None:
            return ["멈출 때의 지문이 없다 — 무엇이 바뀌었는지 비교할 수 없다"]
        impl = hitl.fingerprint_for(ctx, fp.get("impl"))
        new = impl.compute(ctx, scope)
        return [] if impl.same(fp, new) else impl.diff(fp, new)

    def _capture_row(self, ctx, c):
        d = c["draft"]
        changes = self._changes(ctx, c["fp"], c["scope"])
        row = {"id": c["id"], "kind": "capture", "title": d.get("title"), "technology": d.get("technology"),
               "affected": d.get("affected") or [], "since": c["since"], "waiting_days": _days(c["since"]),
               "state": "stale" if changes else "awaiting_approval", "actions": ["approve", "edit", "reject"], "why": None, "action": None}
        return row, changes

    def _item_usage(self, item_id):
        """capture 항목을 만드는 데 든 사용량 (1턴, 앱 메타) — 메타가 없으면 None."""
        return (self._meta().get("items", {}).get(item_id) or {}).get("usage")

    def _review_row(self, ctx, q):
        """검토 대기 별도 파일(detect 초안 · 내보내기 보류). 로컬 내보내기라 승인·수정·거부를 받는다 (HYO-85).
        why = 이 소식이 왜 왔나 — detect 입력을 만든 관문의 판정(gate.json, 예 `anthropic L5 × deprecation`). 근거 url로 잇는다."""
        item = hitl.read_item(ctx, q["item"], readonly=True) or {}  # 읽기만 — 캐시 객체라 고치지 않는다 (행에 넣는 목록은 아래서 복사)
        wi = item.get("write_intent") or {}
        path = os.path.join(hitl.repo_root(ctx), wi["path"]) if wi.get("path") else None
        text = open(path, encoding="utf-8").read() if path and os.path.exists(path) else ""
        m = _TITLE.search(text)
        scope = item.get("scope") or {}
        since = q["created"]  # 처음 도착 시각 — export.since는 상태가 바뀔 때마다 새로 쓰여(review → stale) 대기 일수로 쓰지 않는다 (HYO-144)
        row = {"id": q["item"], "kind": q["kind"], "title": m.group(1).strip() if m else q["item"],
               "technology": scope.get("technology"), "affected": list(scope.get("affected") or []), "since": since,
               "waiting_days": _days(since), "state": q["export"].get("state"),
               "actions": ["approve", "edit", "reject"] if hitl.exporter_for(ctx).active else [], "why": self._why(text), "action": self._card_action(text)}
        pr = _review_pr(item.get("export"))
        if pr:  # 검토 PR (HYO-158) — 승인·거부는 PR merge·close로 간다. 고치기는 PR 브랜치에서
            row.update(actions=["approve", "reject"], message=f"PR #{pr['number']}에서 검토 — merge = 채택 · close = 기각 ({pr['url']})")
        elif (item.get("export") or {}).get("pr"):  # PR 반영이 막혔다 — 어느 PR인지와 이유를 보인다
            ex = item["export"]
            row["message"] = f"PR #{ex['pr']['number']} 반영이 막혔어요 ({(item.get('attention') or {}).get('reason')}) — {ex['pr']['url']}"
        return row, text

    def _why(self, text):
        gate = self._gate_why()
        reasons = []
        for e in _front_matter(text).get("evidence") or []:
            g = gate.get(e.get("url")) if isinstance(e, dict) else None
            if g and g.get("reason") and g["reason"] not in reasons:
                reasons.append(g["reason"])
        return "; ".join(reasons) or None

    def _item_body(self, url):
        """스냅숏에서 항목 전문 (index.json: url_key → file). 없으면 빈 문자열."""
        try:
            idx = self._snapshot_json("index.json", None)
            f = (idx.get(url_key(url)) or {}).get("file")
            return open(os.path.join(self.snapshot_dir, f), encoding="utf-8").read() if f else ""
        except (OSError, ValueError, AttributeError):
            return ""

    def _card_action(self, text):
        """남김 카드 표시 (HYO-132) — 관문 kept_by의 변화 종류로 코드가 정한다 (pipeline.importance.card_action). 근거 url마다 구해
        강제 이전 > 선택 실험, 강제끼리는 마감일 있는 것(가장 이른 것) 먼저. 관문 항목이 없으면 None."""
        gate, today = self._gate_why(), dt.datetime.fromisoformat(now_iso()).date()
        acts = []
        for e in _front_matter(text).get("evidence") or []:
            url = e.get("url") if isinstance(e, dict) else None
            g = gate.get(url) if url else None
            if not isinstance(g, dict):
                continue
            a = card_action(g.get("kept_by") or [], self._item_body(url), today)
            if a:
                acts.append(a)
        forced = [a for a in acts if a["kind"] == "forced_migration"]
        if forced:
            return min(forced, key=lambda a: (a["deadline"] is None, a["deadline"] or ""))
        return acts[0] if acts else None

    def inbox(self):
        ctx = self.ctx()  # 읽기 — 쓰기 잠금을 기다리지 않는다 (머리말). 자리 질의 「확인 필요」(HYO-245)는 주당 한 항목
        rows = [self._capture_row(ctx, c)[0] for c in self._captures(ctx)]
        rows += [self._review_row(ctx, q)[0] for q in hitl.review_queue(ctx)]
        rows += [self._pending_row(j) for j in (self.jobs.pending() if self.jobs else [])]
        rows += [self._alert_row(a) for a in self._alerts() if not a.get("acked")]
        rows += self._check_items(ctx)
        return sorted(self._overlay_answers(rows), key=lambda r: str(r["since"]))

    # ── 접수된 capture (화면 설계 ①) · revisit 충족 알림 (화면 설계 ③) — 답은 「확인함」뿐 ──────

    PENDING_MSG = {"queued": "접수했어요 — 차례를 기다리고 있어요", "running": "처리하고 있어요", "error": None, "linked": None, "no_draft": None}

    def _pending_row(self, j):
        st = j["pending_state"]
        done = st in ("error", "linked", "no_draft")
        return {"id": j["id"], "kind": "pending", "title": j.get("preview") or "capture", "technology": None, "affected": [],
                "since": j["created"], "waiting_days": _days(j["created"]), "state": st, "actions": ["ack"] if done else [],
                "why": None, "action": None, "adr": None, "message": self.PENDING_MSG.get(st) or j.get("error") or j.get("message")}

    def _alerts(self):
        try:
            return json.load(open(self.alerts_path, encoding="utf-8"))
        except (OSError, ValueError):
            return []

    def _save_alerts(self, alerts):
        tmp = self.alerts_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(alerts, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.alerts_path)

    def _record_alerts(self, alerts, at):
        """revisit 실행의 충족 알림 → Inbox 항목. 같은 (ADR, 조건)이 아직 안 치운 채 있으면 새로 만들지 않고 시각만 갱신한다."""
        if not alerts:
            return []
        rows = {d["id"]: d for d in self._safe_decisions()}
        cur, new_ids = self._alerts(), []
        for a in alerts:
            open_one = next((x for x in cur if not x.get("acked") and x["adr"] == a["adr"] and x["condition"] == a["condition"]), None)
            if open_one:
                open_one["last_seen"] = at
                continue
            d = rows.get(a["adr"]) or {}
            aid = f"revisit-{a['adr']}-{a['condition']}-{re.sub(r'[^0-9]', '', at)[:14]}"
            cur.append({"id": aid, "adr": a["adr"], "condition": a["condition"], "result": a.get("result") or "met", "message": a.get("message") or "",
                        "title": d.get("title") or f"ADR {a['adr']}", "technology": d.get("technology"), "affected": d.get("affected") or [],
                        "since": at, "last_seen": at, "acked": False})
            new_ids.append(aid)
            self.log("item_created", aid, kind="revisit", adr=a["adr"], condition=a["condition"])
        self._save_alerts(cur)
        return new_ids

    def _safe_decisions(self):
        try:
            return self.decisions()
        except ServiceError:
            return []

    def _alert_row(self, a):
        return {"id": a["id"], "kind": "revisit", "title": f"재검토 조건 충족 — {a['title']}", "technology": a.get("technology"),
                "affected": a.get("affected") or [], "since": a["since"], "waiting_days": _days(a["since"]),
                "state": a["result"] if a["result"] in ("met", "not_met", "undetermined") else "met", "actions": ["ack"],
                "why": None, "action": None, "adr": a["adr"], "message": f"{a['condition']}: {a['message']}" if a.get("message") else a["condition"]}

    def ack(self, item_id):
        """「확인함」 — Inbox에서 치운다. ADR 파일·status는 건드리지 않는다 (R8). 승인·거부할 초안(capture·detect)에는 쓰지 않는다."""
        with self.lock:
            alerts = self._alerts()
            a = next((x for x in alerts if x["id"] == item_id and not x.get("acked")), None)
            if a is not None:
                a.update(acked=True, acked_at=now_iso())
                self._save_alerts(alerts)
                res = {"outcome": "acked", "message": f"확인했어요 — ADR {a['adr']}은 그대로예요 (status는 ADR 파일에서 사람이 바꿔요)", "adr": a["adr"]}
            elif self.jobs and any(j["id"] == item_id for j in self.jobs.pending()):
                self.jobs.ack(item_id)
                res = {"outcome": "acked", "message": "확인했어요 — 접수 기록을 치웠어요"}
            elif item_id.startswith(CHECK_PREFIX) and any(r["id"] == item_id for r in self.inbox()):
                raise ServiceError(409, f"{item_id}: 자리 질의 확인 필요는 후보마다 초안 만들기 · 기각, 또는 나머지 전부 기각으로 답한다")
            elif any(r["id"] == item_id for r in self.inbox()):
                raise ServiceError(409, f"{item_id}: 초안은 승인·수정·거부로 답한다 — 확인함은 접수·재검토 알림만")
            else:
                raise ServiceError(404, f"{item_id}: 대기 항목이 아니다")
            self.log("ack", item_id, **({"adr": res["adr"]} if res.get("adr") else {}))
            return res

    def detail(self, item_id):
        rec = self._answers().get(item_id)
        if rec and rec["state"] == "queued":  # 답을 접수했고 반영 중이다 — Inbox에서도 숨겨져 있다 (HYO-217)
            raise ServiceError(404, f"{item_id}: 답을 반영하고 있어요")
        d = self._detail(item_id)
        d["classification"] = classification(self.ctx(), d.get("technology"))
        return {**d, "answer_error": rec.get("error")} if rec and rec["state"] == "error" else d

    def _detail(self, item_id):
        ctx = self.ctx()  # 읽기 — 쓰기 잠금을 기다리지 않는다
        if item_id.startswith(CHECK_PREFIX):
            week = item_id[len(CHECK_PREFIX):]
            v = self._check_view(ctx, week)
            if v is None or not v["open"]:
                raise ServiceError(404, f"{item_id}: 대기 항목이 아니다")
            return {**self._check_item_row(week, v), "draft": None, "markdown": "", "changes": [], "number_note": "",
                    "check": self._check_detail(week, v)}
        for c in self._captures(ctx):
            if c["id"] == item_id:
                row, changes = self._capture_row(ctx, c)
                md = ops.render(AdrDraft.model_validate(c["draft"]), ctx.now)
                return {**row, "draft": c["draft"], "markdown": md, "changes": changes, "number_note": NUMBER_NOTE,
                        "usage": self._item_usage(item_id), "affected_errors": hitl.affected_errors(ctx, c["draft"])}
        for q in hitl.review_queue(ctx):
            if q["item"] == item_id:
                row, text = self._review_row(ctx, q)
                d = _parse_adr(text)
                out = {**row, "draft": d, "markdown": text, "changes": (q["export"].get("changes") or []),
                       "number_note": f"ADR {q.get('adr')} (로컬 초안)", "affected_errors": hitl.affected_errors(ctx, d) if d else []}
                if not row["actions"]:
                    out["note"] = "내보내기가 꺼져 있어서 답할 수 없어요"
                return out
        for r in self.inbox():
            if r["id"] == item_id and r["kind"] in ("pending", "revisit"):
                md = ""
                if r["kind"] == "revisit":
                    try:
                        md = self.decision(r["adr"])["markdown"]
                    except ServiceError:
                        md = ""
                return {**r, "draft": None, "markdown": md, "changes": [], "number_note": f"ADR {r['adr']}" if r["adr"] else ""}
        raise ServiceError(404, f"{item_id}: 대기 항목이 아니다")

    # ── 답 ───────────────────────────────────────────────────────

    # 답 접수 (HYO-217) — 실사용 모드의 답은 git·PR 일(6~12초)이 붙는다. 그래서 답은 `<data>/answers.json`에 먼저 적고(write-ahead) 바로 돌려준 뒤,
    # 같은 일을 main 줄의 export 작업이 한다 (`run_export` → 예전 동기 경로 `_answer_now` 그대로). 코어가 이미 멱등이다 — 다시 돌려도 ADR이 둘이 되지 않고
    # (`write_adr` 회복 · `export_item` already_exported), 항목이 이미 대기열에 없으면(ADR 파일이 이겼다) 반영된 것으로 닫는다.
    # 답 상태: queued(접수 ~ 반영 중 — Inbox에서 숨김) · error(반영 못 함 — Inbox에 다시 보이고 answer_error에 이유. 같은 답을 다시 하면 재시도).
    # 한 항목에 여러 답을 한 PR로 묶지 않는다 — 항목마다 작업 하나.

    def _answers(self):
        try:
            return json.load(open(self.answers_path, encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _put_answer(self, item_id, rec):
        """rec=None이면 지운다."""
        with self._answers_lock:
            a = self._answers()
            if rec is None:
                a.pop(item_id, None)
            else:
                a[item_id] = rec
            tmp = self.answers_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(a, f, ensure_ascii=False, indent=1)
            os.replace(tmp, self.answers_path)

    def _overlay_answers(self, rows):
        """Inbox 줄에 접수한 답을 덮는다 — 반영 중이면 숨기고(화면은 다음 항목으로), 반영 못 했으면 이유를 보인다."""
        a = self._answers()
        out = []
        for r in rows:
            rec = a.get(r["id"])
            if rec and rec["state"] == "queued":
                continue
            if rec and rec["state"] == "error":
                r = {**r, "answer_error": rec.get("error")}
            out.append(r)
        return out

    def close_stale_answers(self):
        """백엔드가 다시 뜰 때 — 반영 중이던 답은 일꾼이 사라졌다. error로 돌려 Inbox에 다시 보인다 (같은 답을 다시 하면 재시도, 코어가 멱등)."""
        for item_id, rec in self._answers().items():
            if rec["state"] == "queued":
                self._put_answer(item_id, {**rec, "state": "error", "error": "백엔드가 다시 시작돼 ADR repo에 반영하지 못했어요 — 같은 답을 다시 하면 이어서 반영해요"})

    def check_export(self, item_id):
        """export 작업 접수 검사 — 접수한 답(queued)이 있어야 한다. 답 없이 내보내기만 시킬 길은 없다."""
        rec = self._answers().get(item_id)
        if not rec or rec["state"] != "queued":
            raise ServiceError(409, f"{item_id}: 반영할 답이 없다")

    def answer(self, item_id, decision, *, stale_answer=None, draft=None):
        if decision not in ("approve", "edit", "reject"):
            raise ServiceError(400, f"모르는 답 {decision!r}")
        if decision == "edit" and not isinstance(draft, dict):
            raise ServiceError(400, "edit에는 draft가 필요하다")
        if self.async_answers and self.jobs is not None:
            return self._answer_queued(item_id, decision, stale_answer, draft)
        return self._answer_now(item_id, decision, stale_answer=stale_answer, draft=draft)

    def _answer_queued(self, item_id, decision, stale_answer, draft):
        ctx = self.ctx()  # 읽기 — 앞 답의 git 일이 쓰기 잠금을 쥐고 있어도 기다리지 않는다
        if item_id in {c["id"] for c in self._captures(ctx)}:
            pr = None
        else:
            q = next((q for q in hitl.review_queue(ctx) if q["item"] == item_id), None)
            if q is None:  # 대기 항목이 아니다 — 거절 이유(404·409)는 동기 경로가 낸다. 쓰는 일은 없다
                return self._answer_now(item_id, decision, stale_answer=stale_answer, draft=draft)
            pr = _review_pr(q.get("export"))
        if pr and decision == "edit":
            raise ServiceError(409, f"PR #{pr['number']} 브랜치에서 고친 뒤 merge해 주세요 — 앱에서 고치면 PR과 갈라진다 ({pr['url']})")
        if (self._answers().get(item_id) or {}).get("state") == "queued":
            raise ServiceError(409, f"{item_id}: 앞의 답을 반영하고 있어요")
        if decision == "edit":  # 로컬 검사라 빠르다 — 틀린 초안은 접수하지 않고 바로 돌려준다 (동기 경로와 같은 모양)
            _, errs = hitl.check_edit(ctx, draft)
            if errs:
                return {"outcome": "edit_errors", "message": "고친 초안이 검사를 통과하지 못했어요 — 아무것도 쓰지 않았어요", "errors": errs}
        self._put_answer(item_id, {"decision": decision, "stale_answer": stale_answer, "draft": draft, "state": "queued", "at": now_iso(), "error": None})
        try:
            job = self.jobs.submit("export", {"item": item_id})
        except Exception:
            self._put_answer(item_id, None)
            raise
        self.log("answer_queued", item_id, decision=decision, job=job["id"])
        verb = {"approve": "승인", "edit": "고쳐서 승인", "reject": "거부"}[decision]
        return {"outcome": "queued", "message": f"{verb}했어요 — ADR repo에는 뒤에서 반영해요. 못 하면 이 항목이 Inbox에 다시 나와요"}

    def run_export(self, item_id):
        """export 작업의 몸 — 접수한 답을 예전 동기 경로로 반영한다 (멱등). 반영 못 하면 error로 두고 예외를 던진다 (작업이 error로 보인다)."""
        rec = self._answers().get(item_id)
        if not rec:
            return {"outcome": "recovered", "message": f"{item_id}: 반영할 답이 없어요 (이미 처리됐어요)"}
        try:
            res = self._answer_now(item_id, rec["decision"], stale_answer=rec.get("stale_answer"), draft=rec.get("draft"))
        except ServiceError as e:
            if e.status == 404:  # 이미 대기열에 없다 — ADR 파일(별도 파일)이 이겼다. 같은 일을 또 하지 않는다
                self._put_answer(item_id, None)
                return {"outcome": "recovered", "message": f"{item_id}: 이미 반영돼 있어요"}
            self._put_answer(item_id, {**rec, "state": "error", "error": e.message})
            raise
        except Exception as e:  # noqa: BLE001
            self._put_answer(item_id, {**rec, "state": "error", "error": f"{type(e).__name__}: {str(e)[:300]}"})
            raise
        if res["outcome"] in ("blocked", "error", "edit_errors"):
            msg = res.get("message") or res["outcome"]
            if res.get("errors"):
                msg += " — " + "; ".join(str(x) for x in res["errors"][:3])
            self._put_answer(item_id, {**rec, "state": "error", "error": msg})
            raise ServiceError(409, msg)
        self._put_answer(item_id, None)  # written · rejected · discarded · rejudge · recovered · stale(항목이 stale로 다시 보인다) · edit_errors
        return res

    def _answer_now(self, item_id, decision, *, stale_answer=None, draft=None):
        with self.lock:
            ctx = self.ctx()
            ids = {c["id"] for c in self._captures(ctx)}
            if item_id not in ids:
                q = next((q for q in hitl.review_queue(ctx) if q["item"] == item_id), None)
                if q is None:
                    if item_id.startswith(CHECK_PREFIX) and any(r["id"] == item_id for r in self.inbox()):
                        raise ServiceError(409, f"{item_id}: 자리 질의 확인 필요는 후보마다 초안 만들기 · 기각, 또는 나머지 전부 기각으로 답한다")
                    if any(r["id"] == item_id for r in self.inbox()):
                        raise ServiceError(409, f"{item_id}: 접수·재검토 알림은 「확인함」(ack)으로 답한다")
                    raise ServiceError(404, f"{item_id}: 대기 항목이 아니다")
                pr = _review_pr(q.get("export"))
                if pr:
                    return self._pr_answer(item_id, pr, decision)
                return self._done(item_id, decision, stale_answer, self._review_answer(ctx, q, decision, stale_answer, draft))
            try:
                rep, _ = capture_turn2(ctx, self.model(item_id), self.state_path, decision, ctx.now, self.model_name,
                                       item_id=item_id, edited=draft, stale_answer=stale_answer)
            except hitl.HitlError as e:
                return self._done(item_id, decision, stale_answer, {"outcome": "error", "message": str(e)})
            res = {**self._outcome(ctx, item_id, decision, rep), "usage": self._usage(ctx)}
            if res["outcome"] == "rejudge":
                res = self._rejudge(item_id, res)
            return self._done(item_id, decision, stale_answer, res)

    def _review_answer(self, ctx, q, decision, stale_answer, draft):
        """detect 초안(검토 대기)에 답한다 — 코어 `hitl.review_item` 그대로. 로컬 내보내기라 승인은 사본에 남고 git은 안 부른다.
        edit = 쓰기 전 검사(`check_edit`) → 같은 번호로 다시 쓰기(`rewrite_adr`, 사람이 고친 파일이면 덮지 않음) → 승인."""
        item_id, adr = q["item"], q.get("adr")
        try:
            if decision == "edit":
                d, errs = hitl.check_edit(ctx, draft)
                if errs:
                    return {"outcome": "edit_errors", "message": "고친 초안이 검사를 통과하지 못했어요 — 아무것도 쓰지 않았어요", "errors": errs}
                werrs = hitl.rewrite_adr(ctx, item_id, adr, d)
                if werrs and str(werrs[0]).startswith("blocked"):
                    return {"outcome": "blocked", "message": werrs[0]}
                decision = "approve"
            r = hitl.review_item(ctx, item_id, decision, stale_answer=stale_answer)
        except hitl.HitlError as e:
            return {"outcome": "error", "message": str(e)}
        st, oc = r.get("state"), r.get("outcome")
        if oc == "reject":
            return {"outcome": "rejected", "message": f"거부했어요 — ADR {adr} 초안을 지웠어요", "adr": adr}
        if oc == "discard":
            return {"outcome": "discarded", "message": f"버렸어요 — ADR {adr} 초안을 지웠어요", "adr": adr}
        if oc == "rejudge":
            return {"outcome": "rejudge", "message": f"ADR {adr} 초안을 지웠어요 — 다시 판정하려면 detect를 다시 돌려 주세요", "adr": adr}
        if st == "stale":
            return {"outcome": "stale", "message": "검토하는 동안 ADR repo가 바뀌었어요 — 계속·다시 판정·버림 중에 골라 주세요",
                    "changes": r.get("changes") or [], "answers": list(hitl.STALE_ANSWERS)}
        if st == "exported":
            wi = (hitl.read_item(ctx, item_id) or {}).get("write_intent") or {}
            errs = wi.get("validate_errors") or []
            return {"outcome": "written", "message": f"ADR {adr} 승인했어요 (proposed로 사본에 남았어요)" + (f" — validate 오류 {len(errs)}개" if errs else ""),
                    "adr": adr, "path": wi.get("path"), "validate_errors": errs}
        return {"outcome": "blocked", "message": f"막혔어요: {r.get('reason') or st}", "blocked": r}

    def _done(self, item_id, decision, stale_answer, res):
        detail = {"outcome": res["outcome"]}
        if stale_answer:
            detail["stale_answer"] = stale_answer
        for k in ("adr", "errors", "changes", "new_item", "usage"):
            if res.get(k):
                detail[k] = res[k]
        self.log(decision, item_id, **detail)
        return res

    def _outcome(self, ctx, item_id, decision, rep):
        h = rep.get("hitl") or {}
        if h.get("edit_errors"):
            return {"outcome": "edit_errors", "message": rep.get("note") or "고친 초안이 검사를 통과하지 못했어요", "errors": h["edit_errors"]}
        if h.get("stale"):
            return {"outcome": "stale", "message": rep.get("note"), "changes": h["stale"]["changes"], "answers": h["stale"]["answers"]}
        if h.get("outcome") == "discard":
            return {"outcome": "discarded", "message": rep.get("note")}
        if h.get("outcome") == "rejudge":
            return {"outcome": "rejudge", "message": rep.get("note")}
        if h.get("blocked"):
            return {"outcome": "blocked", "message": rep.get("note"), "blocked": h["blocked"]}
        if h.get("recovery"):
            return {"outcome": "recovered", "message": rep.get("note"), "validate_errors": h.get("validate_errors") or []}
        if decision == "reject":
            return {"outcome": "rejected", "message": "거부했어요 — 아무것도 쓰지 않았어요"}
        wi = (hitl.read_item(ctx, item_id) or {}).get("write_intent") or {}
        if wi.get("state") == "done":
            errs = wi.get("validate_errors") or []
            msg = f"ADR {wi['adr']} 저장했어요" + (f" — validate 오류 {len(errs)}개 (파일은 남았어요)" if errs else "")
            return {"outcome": "written", "message": msg, "adr": wi["adr"], "path": wi["path"], "validate_errors": errs}
        return {"outcome": "error", "message": f"예상하지 못한 결과예요: {rep.get('note')}"}

    def _rejudge(self, item_id, res):
        """「다시 판정」 — 코어는 항목을 닫고 호출자에게 capture_turn1을 다시 부르라고 한다. 원래 대화가 있으면 그렇게 한다."""
        m = self._meta().get("items", {}).get(item_id) or {}
        if not m.get("conversation"):
            return {**res, "message": "다시 판정하려면 대화를 다시 넣어 주세요 (원래 대화가 앱에 없어요)"}
        new_id, _ = self.capture(m["conversation"], stub=m.get("stub"), repo=m.get("repo"))
        return {**res, "message": f"바뀐 ADR repo로 다시 판정했어요 → {new_id}", "new_item": new_id}

    # ── 자리 질의 「확인 필요」 (HYO-245, 사용자 11/21) ─────────────────────────────
    # 자리 질의가 적합도 1로 본 출시(정보가 모자라거나 역할 조건 일부를 못 지킴)는 detect로 안 간다 — detect_feed가 check.json으로 남긴다.
    # 주당 Inbox 항목 하나(check-<주차>), 열면 자리마다 모델 목록. 줄마다 [초안 만들기](그 한 건만 detect — 모델을 부르는 유일한 답) · [기각],
    # 그리고 [나머지 전부 기각]. 기각은 detect 거부와 같은 기억(hitl.reject_sources → rejected_sources)이라 같은 소식이 관문 · 자리 질의로
    # 다시 와도 detect가 뺀다. 열린 줄이 하나라도 있는 동안만 보인다. 다른 데서 이미 거부한 소식은 줄에서 뺀다.

    def _check_weeks(self):
        """check.json이 있는 목록 주차 — 실사용은 radar-snapshots/detect/<주차>/ (수집 PC가 push), 그 밖은 <data>/lists/<주차>/ (개발 예시)."""
        root = self._list_root()
        try:
            names = os.listdir(root)
        except OSError:
            return []
        return sorted(n for n in names if _WEEK_DIR.match(n) and os.path.exists(os.path.join(root, n, CHECK_FILE)))

    def _check_file(self, week):
        try:
            f = json.load(open(os.path.join(self._list_root(), week, CHECK_FILE), encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return f if isinstance(f, dict) and isinstance(f.get("items"), list) else None

    def _check_states(self):
        try:
            s = json.load(open(self.check_path, encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return s if isinstance(s, dict) else {}

    def _put_check_states(self, week, rows):
        """줄 상태를 고친다 — rows = {줄 id: {칸: 값}}. 호출자가 self.lock을 잡고 있어야 한다."""
        s = self._check_states()
        for rid, kw in rows.items():
            s.setdefault(week, {}).setdefault(rid, {}).update(kw)
        tmp = self.check_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(s, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.check_path)

    def _check_view(self, ctx, week, rejected=None):
        """그 주의 「확인 필요」 → {file, rows: [(줄, 저장된 상태, open · drafted · rejected)], open} 또는 None (파일 없음).
        아직 안 답한 줄 중 소식(id · 같은 모델로 접힌 also)을 이미 거부한 것(HYO-142 기억)은 뺀다 — 이 화면에서 기각한 줄은 rejected로 남는다."""
        if not _WEEK_DIR.match(week or "") or week not in self._check_weeks():
            return None
        f = self._check_file(week)
        if f is None:
            return None
        states = self._check_states().get(week) or {}
        rejected = hitl.rejected_sources(ctx) if rejected is None else rejected
        rows = []
        for rec in f["items"]:
            if not isinstance(rec, dict) or not rec.get("id") or not isinstance(rec.get("item"), dict):
                continue
            st = states.get(rec["id"]) or {}
            state = st.get("state") or "open"
            if state == "open" and any(s in rejected for s in [rec["id"], *(rec.get("also") or [])]):
                continue
            rows.append((rec, st, state))
        return {"file": f, "rows": rows, "open": sum(1 for _, _, s in rows if s == "open")}

    def _check_since(self, week, f):
        made = f.get("made_at")
        if made:
            return made
        try:
            t = os.path.getmtime(os.path.join(self._list_root(), week, CHECK_FILE))
        except OSError:
            return now_iso()
        return dt.datetime.fromtimestamp(t).astimezone().isoformat(timespec="seconds")

    def _check_item_row(self, week, v):
        since = self._check_since(week, v["file"])
        slots = {(rec.get("slots") or [{}])[0].get("id") for rec, _, s in v["rows"] if s == "open"}
        return {"id": CHECK_PREFIX + week, "kind": "check", "title": f"자리 질의 확인 필요 — {week_range(week)} · {v['open']}건", "technology": None, "affected": [],
                "since": since, "waiting_days": _days(since), "state": "check", "actions": ["reject_rest"], "why": None, "action": None, "adr": None,
                "message": f"후보 {v['open']}건 · 자리 {len(slots)}곳 — 초안으로 만들 것만 고르고 나머지는 기각해요"}

    def _check_items(self, ctx):
        weeks = self._check_weeks()
        if not weeks:
            return []
        rejected = hitl.rejected_sources(ctx)
        out = []
        for w in weeks:
            v = self._check_view(ctx, w, rejected)
            if v and v["open"]:
                out.append(self._check_item_row(w, v))
        return out

    @staticmethod
    def _check_detail(week, v):
        """자리마다 묶은 목록 — 줄은 처음 자리(자리 질의가 이유를 적은 자리) 아래 한 번만. 다른 자리는 other_slots로."""
        groups = {}
        for rec, st, state in v["rows"]:
            slots = rec.get("slots") or [{"id": "?", "name": None, "repo": None}]
            s0 = slots[0]
            g = groups.setdefault(s0.get("id") or "?", {"slot": s0.get("id") or "?", "name": s0.get("name"), "repo": s0.get("repo"), "rows": []})
            g["rows"].append({"id": rec["id"], "title": rec.get("title") or "", "url": rec.get("url") or "", "source": rec.get("source") or "",
                              "model": rec.get("model") or "", "reason": rec.get("reason") or "", "switch": rec.get("switch") or "",
                              "other_slots": [s.get("name") or s.get("id") or "" for s in slots[1:]], "state": state,
                              "actions": ["draft", "reject"] if state == "open" else [], "answered_at": st.get("at"),
                              "new_item": st.get("new_item"), "adr": st.get("adr"), "message": st.get("message")})
        return {"week": week, "open": v["open"], "total": len(v["rows"]), "groups": list(groups.values())}

    def _check_detail_now(self, week):
        """답한 뒤의 목록 — 열린 줄이 없으면(항목이 Inbox에서 빠진다) None."""
        v = self._check_view(self.ctx(), week)
        return self._check_detail(week, v) if v and v["open"] else None

    def _check_row(self, item_id, row_id):
        """(주차, 줄) — 열린 항목의 열린 줄만. 없으면 404, 이미 답한 줄이면 409."""
        week = item_id[len(CHECK_PREFIX):] if item_id.startswith(CHECK_PREFIX) else None
        v = self._check_view(self.ctx(), week) if week else None
        if v is None or not v["open"]:
            raise ServiceError(404, f"{item_id}: 대기 항목이 아니다")
        hit = next(((rec, s) for rec, _, s in v["rows"] if rec["id"] == row_id), None)
        if hit is None:
            raise ServiceError(404, f"{item_id}: 후보 {row_id!r}가 없다")
        if hit[1] != "open":
            raise ServiceError(409, f"{row_id}: 이미 답했다 ({hit[1]})")
        return week, hit[0]

    def _reject_check(self, week, recs):
        """줄들을 기각한다 — 기록 하나(hitl.reject_sources, 실사용은 커밋 1개를 main에)와 줄 상태. 호출자가 self.lock을 잡고 있어야 한다."""
        ctx = self.ctx()  # 답 — 실사용은 git 내보내기 (거부 기록을 main에 — 다른 기기도 안다)
        sources = list(dict.fromkeys(s for rec in recs for s in [rec["id"], *(rec.get("also") or [])]))
        label = (recs[0].get("model") or recs[0]["id"]) if len(recs) == 1 else f"{week}-rest"
        rid = hitl.new_item_id(ctx, "detect", f"check-{label}")
        detail = {"week": week, "rows": [{"id": rec["id"], "model": rec.get("model") or "", "url": rec.get("url") or "",
                                          "slots": [s.get("id") for s in rec.get("slots") or []]} for rec in recs]}
        r = hitl.reject_sources(ctx, rid, sources, via="check", detail=detail)
        at = now_iso()
        self._put_check_states(week, {rec["id"]: {"state": "rejected", "at": at, "record": rid} for rec in recs})
        note = ""
        if r.get("state") == "blocked":
            note = f" — 기록 커밋이 막혔어요 ({r.get('reason')}: {str(r.get('detail') or '')[:120]}). 이 기기는 기억해요"
        return {"record": rid, "sources": sources, "export": r.get("state"), "note": note}

    def check_reject(self, item_id, row_id):
        """「확인 필요」 한 줄 기각 — 그 소식(같은 모델로 접힌 글까지)을 거부로 기억한다. 모델을 부르지 않는다."""
        with self.lock:
            week, rec = self._check_row(item_id, row_id)
            r = self._reject_check(week, [rec])
            self.log("check_reject", item_id, row=row_id, week=week, outcome="rejected", sources=r["sources"], record=r["record"], export=r["export"])
            return {"outcome": "rejected", "message": f"{rec.get('model') or rec['id']} 기각했어요 — 다시 올라오지 않아요" + r["note"],
                    "check": self._check_detail_now(week)}

    def check_reject_rest(self, item_id):
        """「나머지 전부 기각」 — 아직 안 답한 줄 전부를 기록 하나로 기각한다. 항목이 Inbox에서 빠진다."""
        with self.lock:
            week = item_id[len(CHECK_PREFIX):] if item_id.startswith(CHECK_PREFIX) else None
            v = self._check_view(self.ctx(), week) if week else None
            if v is None or not v["open"]:
                raise ServiceError(404, f"{item_id}: 대기 항목이 아니다")
            recs = [rec for rec, _, s in v["rows"] if s == "open"]
            r = self._reject_check(week, recs)
            self.log("reject_rest", item_id, week=week, outcome="rejected", rows=[rec["id"] for rec in recs], sources=r["sources"],
                     record=r["record"], export=r["export"])
            return {"outcome": "rejected", "message": f"나머지 {len(recs)}건을 기각했어요 — 다시 올라오지 않아요" + r["note"], "check": None}

    def check_draft(self, item_id, row_id):
        """「초안 만들기」 — 그 줄 하나로 detect 입력(한 건)을 만들어 detect를 그대로 돌린다 (pipeline.detect_feed.check_input). 자리를 gate.json에
        적어 거르기가 빼지 못한다(candidate_for, HYO-205). 초안은 보통 detect 항목으로 Inbox에 온다(실사용 + 검토 PR이면 PR도). 모델을 부르는
        유일한 답이다 — 실사용은 거르기 + 초안 세션 둘. runs.jsonl에는 남기지 않는다(정기 detect의 「이번 주 돌았나」를 흔들지 않게) — 사용량은 행동 로그에."""
        with self.lock:
            week, rec = self._check_row(item_id, row_id)
            r = self._draft_one(rec, via="check", ref={"check": item_id, "row": row_id})
            if r["new"]:
                first = r["new"][0]
                self._put_check_states(week, {row_id: {"state": "drafted", "at": r["now"], "new_item": first["item"], "adr": first["adr"], "message": None}})
            else:
                self._put_check_states(week, {row_id: {"message": r["message"], "tried_at": r["now"]}})
            res = {k: r[k] for k in ("outcome", "message", "new_item", "adr", "usage") if k in r}
            self.log("check_draft", item_id, row=row_id, week=week, outcome=res["outcome"], new_item=res.get("new_item"), adr=res.get("adr"),
                     usage=r["usage"], **({"error": r["err"]} if r["err"] else {}))
            res["check"] = self._check_detail_now(week)
            return res

    def _draft_one(self, rec, *, via, ref):
        """후보 한 줄(check.json 줄 모양)로 detect 한 건을 돌려 초안을 만든다 — 「초안 만들기」 · 「기각 취소 · 다시 초안」(HYO-314)이 같이 쓴다.
        호출자가 self.lock을 잡고 있어야 한다. → {outcome: drafted | no_draft, message, new, new_item, adr, usage, err, now}"""
        ctx = self.ctx(export=False)  # 그래프 실행은 dry-run + 로컬 내보내기 — 초안은 작업 사본에, 검토 대기로 (run과 같다)
        notes = []
        if self.mode == "real":  # 새 번호를 원격 기준으로 (run의 _prepare_real 중 ADR repo 따라잡기만 — 입력은 이미 있다)
            b = hitl.sync_exporter(self.ctx())
            if b:
                notes.append(f"ADR repo를 원격에 못 맞췄다 ({b.get('reason')}) — 로컬 상태로 돈다")
        d = os.path.join(self.tmp, f"check-draft-{uuid.uuid4().hex[:8]}")
        queued = {q["item"] for q in hitl.review_queue(ctx)}
        rep, diag, err = {}, {}, None
        try:
            check_input(rec, d)
            ctx.env["RADAR_SNAPSHOT_DIR"] = d
            ctx.env.pop("RADAR_BASIS_NOW", None)  # 한 건 입력에는 관문 기준(basis.json)이 없다 — 대조할 것이 없다
            script = self._check_stub_script(rec, ctx) if self.mode == "stub" else None
            rep, diag = asyncio.run(detect(ctx, self.chat("detect", script), ctx.now, self.model_name))
        except Exception as e:  # 실행이 죽어도 앱은 산다 — 줄은 열린 채로 두고 이유를 보인다
            err = f"{type(e).__name__}: {str(e)[:300]}"
        finally:
            shutil.rmtree(d, ignore_errors=True)
        new = [q for q in hitl.review_queue(ctx) if q["item"] not in queued and q["kind"] == "detect"]
        for q in new:
            self.log("item_created", q["item"], kind="detect", adr=q["adr"], via=via, **ref)
        usage = self._usage(ctx)
        if new:
            if self.review_pr:
                notes += self._open_prs()
            first = new[0]
            return {"outcome": "drafted", "new": new, "new_item": first["item"], "adr": first["adr"], "usage": usage, "err": err, "now": ctx.now,
                    "message": f"초안을 만들었어요 — ADR {first['adr']} (Inbox의 detect 항목에서 승인 · 거부해요)" + "".join(" · " + n for n in notes)}
        why = f"실행 오류 — {err}" if err else _no_draft_reason(rep, diag)
        return {"outcome": "no_draft", "new": [], "usage": usage, "err": err, "now": ctx.now,
                "message": f"초안이 나오지 않았어요 — {why}" + "".join(" · " + n for n in notes)}

    # ── 기각 취소 (HYO-314) ──────────────────────────────────────
    # 기각한 detect 초안 · 「확인 필요」 후보를 되살린다 — hitl.withdraw_reject로 기각 기억을 풀고(기록은 남는다), 그 소식 하나로 detect 한 건을 돌린다.
    # 순서: 기각 취소 기록 → 초안 실행. 실행이 실패해도 취소는 남고, 같은 줄에서 「다시 초안」만 다시 할 수 있다 (이미 취소한 소식은 취소를 건너뛴다).

    def _snapshot_week_dirs(self):
        """소식 원문(items.jsonl) · 목록(feed.json · check.json)이 있을 수 있는 주차 폴더 — 새 주차 먼저. 실사용은 radar-snapshots/detect/<주차> + radar-snapshots/<주차>, 그 밖은 <data>/lists/<주차>."""
        bases = [self._list_root()] + ([self.snapshot_repo] if self.mode == "real" else [])
        out = []
        for base in bases:
            try:
                names = os.listdir(base)
            except OSError:
                continue
            out += [(n, os.path.join(base, n)) for n in names if _WEEK_DIR.match(n)]
        return sorted(out, key=lambda x: x[0], reverse=True)

    def _raw_item(self, source_id):
        for _week, d in self._snapshot_week_dirs():
            try:
                with open(os.path.join(d, "items.jsonl"), encoding="utf-8") as fh:
                    for line in fh:
                        if line.strip() and source_id in line:
                            it = json.loads(line)
                            if it.get("id") == source_id:
                                return it, d
            except (OSError, ValueError):
                continue
        return None, None

    def _find_candidate(self, source_id):
        """소식 id → 「확인 필요」 줄 모양(rec: id · model · url · reason · slots · item · also) 또는 None. 새 주차부터 거꾸로 찾는다.
        1. check.json의 줄 (자리 · 원문이 다 들어 있다) 2. 그 주 목록의 feed.json + gate.json(자리) + 스냅숏 items.jsonl(원문).
        자리가 없으면 slots는 빈 채다 — 거르기가 뺄 수 있다."""
        dirs = self._snapshot_week_dirs()
        for _week, d in dirs:
            try:
                f = json.load(open(os.path.join(d, CHECK_FILE), encoding="utf-8"))
            except (OSError, ValueError):
                continue
            for rec in (f or {}).get("items") or []:
                if isinstance(rec, dict) and isinstance(rec.get("item"), dict) and source_id in [rec.get("id"), *(rec.get("also") or [])]:
                    return rec
        for _week, d in dirs:
            try:
                feed = json.load(open(os.path.join(d, "feed.json"), encoding="utf-8"))
            except (OSError, ValueError):
                continue
            entry = next((e for e in feed if isinstance(e, dict) and e.get("id") == source_id), None)
            if entry is None:
                continue
            raw, raw_dir = self._raw_item(source_id)
            if raw is None:
                continue
            try:
                gate = (json.load(open(os.path.join(d, "gate.json"), encoding="utf-8")) or {}).get(entry.get("url")) or {}
            except (OSError, ValueError):
                gate = {}
            hits = gate.get("slots") or []
            return {"id": source_id, "title": entry.get("title") or "", "url": entry.get("url") or raw.get("url") or "", "source": raw.get("source") or "",
                    "model": next((h.get("model") for h in hits if h.get("model")), "") or "", "reason": gate.get("reason") or "",
                    "slots": [{"id": h.get("slot"), "name": h.get("name"), "repo": h.get("repo"), "role": h.get("role"), "component": list(h.get("component") or [])}
                              for h in hits if h.get("slot")],
                    "item": check_item(raw, raw_dir)}
        return None

    def rejected_drafts(self):
        """기각한 detect 초안 · 후보 목록 (최근 순) — 줄은 (항목, 소식) 하나. 취소했으면 그 뒤에 만든 새 초안(같은 소식을 담은 다른 detect 항목)을 붙인다."""
        ctx = self.ctx()
        recs = hitl.rejected_items(ctx)
        if not recs:
            return {"items": []}
        d = hitl.items_dir(ctx)
        items = {}
        for name in sorted(os.listdir(d)) if os.path.isdir(d) else []:
            if name.endswith(".yaml"):
                try:
                    it = hitl.read_item(ctx, name[:-5], readonly=True) or {}
                except (hitl.ItemInvalid, hitl.HitlError):
                    continue
                if it.get("kind") == "detect" and it.get("sources"):
                    items[it["id"]] = it
        out = []
        for r in recs:
            labels = {x.get("id"): x.get("model") or x.get("id") for x in r["rows"]}
            for src in r["sources"]:
                cancelled = src in r["withdrawn"]
                later = None
                if cancelled and r["withdrawn_at"]:
                    later = next((i for i, it in items.items() if i != r["id"] and src in (it.get("sources") or [])
                                  and str(it.get("created") or "") >= str(r["withdrawn_at"])), None)
                out.append({"item": r["id"], "source": src, "title": labels.get(src) or (r["title"] if len(r["sources"]) == 1 else src), "via": r["via"],
                            "week": r["week"], "rejected_at": r["rejected_at"], "cancelled": cancelled,
                            "cancelled_at": r["withdrawn_at"] if cancelled else None, "cancel_why": r["withdraw_why"] if cancelled else None, "new_item": later})
        return {"items": out}

    def redraft(self, item_id, source, why):
        """기각 취소 + 그 소식 하나로 초안 한 건 (HYO-314). 소식을 고르지 않으면 항목의 첫 소식. 소식이 여럿이어도(「나머지 전부 기각」 기록) 고른 하나만 되살린다 —
        나머지 기각은 그대로다. 이미 취소한 소식이면 취소는 건너뛰고 초안만 다시 돌린다 (실행이 실패한 뒤 재시도)."""
        with self.lock:
            ctx = self.ctx()
            item = hitl.read_item(ctx, item_id, readonly=True) if hitl.ITEM_ID.match(item_id or "") else None
            if item is None or item.get("kind") != "detect":
                raise ServiceError(404, f"{item_id}: 기각한 detect 항목이 아니다")
            ex = item.get("export") or {}
            if ex.get("state") != "closed" or ex.get("reason") not in ("reject", "reject_withdrawn"):
                raise ServiceError(409, f"{item_id}: 기각한 항목이 아니다 (export={ex.get('state')}/{ex.get('reason')}) — 승인한 초안은 ADR 상태 변경으로 바꾼다")
            sources = list(item.get("sources") or [])
            source = source or (sources[0] if sources else None)
            if source not in sources:
                raise ServiceError(404, f"{item_id}: 소식 {source!r}가 없다")
            done = source in (item.get("withdrawn_sources") or [])
            if not done:
                if not (why or "").strip():
                    raise ServiceError(400, "기각 취소 사유가 비었다")
                try:
                    r = hitl.withdraw_reject(ctx, item_id, why, sources=[source])
                except hitl.HitlError as e:
                    raise ServiceError(409, str(e))
                self.log("reject_withdrawn", item_id, news=source, why=why.strip(), export=r.get("state"))
            rec = self._find_candidate(source)
            if rec is None:
                self.log("redraft", item_id, news=source, outcome="no_source")
                return {"outcome": "no_draft", "message": ("기각은 취소했지만 " if not done else "") + f"소식 원문을 못 찾았어요 ({source}) — radar-snapshots 주차 폴더에 없어요. 다음 detect가 다시 올릴 수 있어요"}
            res = self._draft_one(rec, via="redraft", ref={"rejected": item_id, "source": source})
            note = "" if rec.get("slots") else " · 이 소식의 자리 정보가 없어요 — 거르기가 다시 뺄 수 있어요"
            out = {k: res[k] for k in ("outcome", "message", "new_item", "adr", "usage") if k in res}
            out["message"] = ("기각을 취소했고 " if not done else "") + res["message"] + note
            self.log("redraft", item_id, news=source, outcome=out["outcome"], new_item=out.get("new_item"), adr=out.get("adr"), usage=res["usage"],
                     **({"error": res["err"]} if res["err"] else {}))
            return out

    def _check_stub_script(self, rec, ctx):
        """스텁 모드의 「초안 만들기」 — 판단표에 없는 소식이면 그 줄로 후보 한 칸 · 초안 한 벌을 덧붙인다. 배관 확인용이다 (판단이 아니다).
        affected는 대상 repo인 첫 자리의 repo · 자리 id, 근거는 그 소식 (커뮤니티 글이면 validate가 거부한다 — 실제 모델은 1차 출처를 쓴다)."""
        base = self.detect_script()
        out = copy.deepcopy(base)
        out["detect"].setdefault("repairs", {})
        url = rec["item"]["url"]
        if url in (out["detect"].get("items") or {}):
            return out
        slots = rec.get("slots") or []
        s = next((x for x in slots if x.get("repo") in ctx.targets), slots[0] if slots else {})
        place = s.get("name") or s.get("id") or "자리"
        tech = rec.get("model") or rec.get("title") or rec["id"]
        out["detect"].setdefault("items", {})[url] = {"verdict": "candidate", "technology": tech, "dependency": False,
                                                      "affected": [{"repo": s.get("repo") or "", "component": s.get("id") or "model"}]}
        out["detect"].setdefault("drafts", {})[url] = {
            "title": f"[스텁] {tech} — {place} 후보 검토", "use": f"{place} 자리 후보",
            "evidence": [{"url": url, "source_type": slot_entry(rec["item"])["source_type"]}],
            "context": rec.get("reason") or "자리 질의 「확인 필요」에서 사람이 고른 후보",
            "decision": "제안 — 이 역할의 후보로 시험해 볼지 정한다. 채택 여부는 사람이 정한다.",
            "research_note": ["스텁 초안 — 배관 확인용이고 모델 판단이 아니다", "재검토 조건 없음: 스텁 초안"], "revisit_when": []}
        return out

    # ── capture (1턴) ────────────────────────────────────────────

    def capture(self, conversation, *, stub=None, since=None, repo=None):
        """대화 → capture 1턴 → 승인 대기에서 멈춘다 (R9: ADR repo 쓰기 0). (item_id 또는 None, 보고서)."""
        with self.lock:
            ctx = self.ctx()
            model = self.chat("capture", self.capture_script(stub or self.default_stub))
            rep, _ = asyncio.run(capture_turn1(ctx, model, conversation, ctx.now, self.state_path, self.model_name, repo=repo))
            usage = self._usage(ctx)
            item_id = rep.get("item_id") if rep.get("awaiting_approval") else None
            if item_id:
                self._put_meta(item_id, since=since or ctx.now, conversation=conversation, stub=stub or self.default_stub, usage=usage, repo=repo)
                self.log("item_created", item_id, kind="capture")
            return item_id, {**rep, "usage": usage}

    @staticmethod
    def check_conversation(conversation):
        if not isinstance(conversation, str) or not conversation.strip():
            raise ServiceError(400, "대화가 비었다")
        if len(conversation) > MAX_CONVERSATION:
            raise ServiceError(413, f"대화가 너무 길다 ({len(conversation)}자 > {MAX_CONVERSATION})")

    def target_repos(self):
        """레이더 대상 repo (radar-targets.json) — 빠른 capture의 repo 드롭다운 (HYO-95)."""
        return sorted(self.ctx().targets)

    def check_repo(self, repo):
        """빈 값은 「자동」(None). 대상 밖이면 400 — 화면은 GET /targets에서만 고른다."""
        if repo is None or not str(repo).strip():
            return None
        if repo not in self.target_repos():
            raise ServiceError(400, f"레이더 대상이 아닌 repo {repo!r} — {self.target_repos()}")
        return repo

    def submit_capture(self, conversation, repo=None, topic=None):
        """화면의 빠른 capture 창 — 대화 → 1턴. 스텁 대본은 대화에 나온 기술로 고른다 (`pick_stub`). 데모면 실제 모델이 대화를 읽는다."""
        self.check_conversation(conversation)
        repo = self.check_repo(repo)
        stub, matched = pick_stub(conversation, self.sample["capture"] if self.sample else None, self.default_stub) if self.mode == "stub" else (None, True)
        item_id, rep = self.capture(conversation, stub=stub, repo=repo)
        tech = self.capture_script(self.default_stub)["match"]["technology"]
        note = "" if matched else f" — 스텁: 대화와 맞는 대본이 없어서 기본 대본({tech})으로 만들었어요 (내용은 대화와 상관없어요)"
        if item_id:
            res = {"outcome": "awaiting", "item": item_id, "message": "Inbox에 추가했어요 — 승인을 기다리고 있어요" + note, "link_candidates": []}
        elif rep.get("link_candidates"):
            res = {"outcome": "linked", "item": None, "link_candidates": list(rep["link_candidates"]),
                   "message": "이미 같은 결정이 있어요: " + ", ".join(rep["link_candidates"]) + " — 새 초안을 만들지 않았어요"}
        else:
            res = {"outcome": "no_draft", "item": None, "link_candidates": [], "message": rep.get("note") or "초안이 나오지 않았어요"}
        res["usage"] = rep.get("usage")
        self.log("capture_submitted", res["item"], outcome=res["outcome"], chars=len(conversation), stub=stub, usage=res["usage"], repo=repo,
                 **({"topic": {"id": topic["id"], "week": topic["week"]}} if topic else {}),
                 **({"link_candidates": res["link_candidates"]} if res["link_candidates"] else {}))
        return res

    # ── 화제 (레인 C, HYO-127) ───────────────────────────────────

    def _topic_weeks(self):
        """화제 폴더의 주차 이름 — 새 것 먼저. 주차 이름이 아닌 파일은 무시한다."""
        try:
            names = os.listdir(self.topics_dir)
        except OSError:
            return []
        return sorted((n[:-5] for n in names if n.endswith(".json") and WEEK_NAME.match(n[:-5])), reverse=True)

    def _topic_file(self, week):
        if not WEEK_NAME.match(week or "") or week not in self._topic_weeks():
            raise ServiceError(404, f"화제 주차 {week!r}가 없다 — {self._topic_weeks()}")
        try:
            return json.load(open(os.path.join(self.topics_dir, week + ".json"), encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise ServiceError(500, f"화제 파일 {week}.json을 못 읽었다: {e}")

    def _saved_topics(self):
        try:
            return json.load(open(self.topics_saved_path, encoding="utf-8")).get("items") or []
        except (OSError, ValueError):
            return []

    def _put_saved_topics(self, items):
        tmp = self.topics_saved_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"items": items}, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.topics_saved_path)

    @staticmethod
    def _topic_posts(t):
        return [{"source": it["source"], "title": it.get("title") or "", "url": it.get("url") or "", "signal": it.get("signal") or ""}
                for it in t.get("items") or []]

    @staticmethod
    def _capture_seed(week, title, posts):
        """화제 카드에서 capture 창을 열 때 미리 채우는 글 — 결정 질문과 대화는 사람이 이어 쓴다."""
        lines = [f"화제 ({week}): {title}"]
        lines += [f"- {p['signal'] + ' · ' if p['signal'] else ''}{p['title']} {p['url']}".rstrip() for p in posts[:CAPTURE_SEED_POSTS]]
        return "\n".join(lines) + "\n\n결정 질문: "

    # ── 이번 주 목록 (HYO-168 · HYO-170, docs/design/query-topk.md) ──

    def _list_root(self):
        """목록 주차 폴더들의 부모 — 실사용은 radar-snapshots/detect (수집 PC가 push), 그 밖은 <data>/lists (개발 예시)."""
        return os.path.join(self.snapshot_repo, DETECT_FEEDS) if self.mode == "real" else os.path.join(self.data_dir, LISTS_DIR)

    def _list_weeks(self):
        root = self._list_root()
        try:
            names = os.listdir(root)
        except OSError:
            return []
        return sorted((n for n in names if _WEEK_DIR.match(n) and os.path.exists(os.path.join(root, n, LIST_FILE))), reverse=True)

    def week_list(self, week=None):
        """이번 주 목록 — 파이프라인이 쓴 list.json을 읽기만 한다. 파일이 하나도 없으면 빈 목록(오류 아님) · 없는 주차는 404.
        예전 list.json(경보 · 우리 스택 아님 칸 전, HYO-170)은 빈 칸으로 채운다."""
        weeks = self._list_weeks()
        empty = {k: [] for k in LIST_KEYS}
        if not weeks:
            return {"week": None, "weeks": [], **empty, "counts": {}, "source_health": None}
        week = week or weeks[0]
        if week not in weeks:
            raise ServiceError(404, f"목록 주차 {week!r}가 없다 — {weeks}")
        try:
            f = json.load(open(os.path.join(self._list_root(), week, LIST_FILE), encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise ServiceError(500, f"목록 파일 {week}/{LIST_FILE}을 못 읽었다: {e}")
        out = {"week": week, "weeks": weeks, **empty, **{k: f.get(k) or [] for k in LIST_KEYS}, "counts": f.get("counts") or {}}
        out["source_health"] = self._source_health(week)
        out["detect_run"], verdicts = self._week_detect(week)
        self._attach_repos(out, week)
        rows = out["always"] + out["alarm"] + out["not_ours"] + [x for g in out["tech"] + out["slots"] for x in g.get("items") or []]
        for x in rows:  # 파일은 그대로 두고 읽을 때 붙인다 — list.json은 수집 PC, detect는 이 기기 (나안, 11/5)
            if x.get("to_detect") and out["detect_run"]:
                x["detect"] = verdicts.get(x.get("url")) or {"verdict": "unjudged", "reason": None, "adr": None}
        return out

    # ── repo 보기 (HYO-302) — 목록 줄이 어느 대상 repo 것인지. 파일은 그대로 두고 읽을 때 붙인다 ──

    def _target_paths(self):
        """{repo: 절대 경로} — radar-targets.json (상대 경로는 그 파일 폴더 기준). 못 읽으면 빈 dict."""
        try:
            rows = json.load(open(self.targets, encoding="utf-8"))
            base = os.path.dirname(self.targets)
            return {t["repo"]: os.path.abspath(os.path.join(base, t["path"])) for t in rows}
        except (OSError, ValueError, KeyError, TypeError):
            return {}

    def _repo_sources(self, week):
        """repo마다 기술 이름이 닿는 근거 — basis(관문 기준 versions) · 언어 런타임(`.python-version` · `.nvmrc` · CI의 python/node-version —
        관문과 같은 read_runtime_versions, basis에는 없다) · CLAUDE.md 의존성 표 첫 칸 · 외부 모델·서비스 표 첫 칸.
        어느 근거든 없거나 못 읽으면 그 근거만 건너뛴다 (목록 전체를 막지 않는다)."""
        basis_by = {}
        try:
            b = json.load(open(os.path.join(self._list_root(), week, basis.BASIS), encoding="utf-8"))
            for r in b.get("repos") or []:
                basis_by[r.get("repo")] = {norm(k) for k in (r.get("versions") or {})}
        except (OSError, ValueError, AttributeError, TypeError):
            pass
        out = {}
        for repo, path in self._target_paths().items():
            deps, services = set(), []
            try:
                rows = hitl.stack_rows(open(os.path.join(path, "CLAUDE.md"), encoding="utf-8").read())
            except OSError:
                rows = {"deps": [], "services": []}
            for key in ("deps", "services"):
                for line in rows[key]:
                    if not line.startswith("|"):
                        continue
                    cells = [x.strip() for x in line.strip().strip("|").split("|")]
                    if not cells or not cells[0]:
                        continue
                    if key == "deps":
                        deps |= {detect_ops._key(n) for n in detect_ops.names_of(cells[0])}
                    else:
                        services.append(detect_ops._key(cells[0]))
            try:  # decision-radar는 python을 CI python-version에만 적는다 — basis · CLAUDE.md 표에는 없다
                runtimes = {norm(k) for k in read_runtime_versions(path)}
            except Exception:  # noqa: BLE001 — 근거 하나가 깨져도 목록은 산다
                runtimes = set()
            out[repo] = ((basis_by.get(repo) or set()) | runtimes, deps - {""}, services)
        return out

    def _slot_repos(self):
        """{자리 id: repo} — ADR repo radar-slots.yaml (radar-targets.json 옆). 없거나 못 읽으면 빈 dict."""
        try:
            doc = yaml.safe_load(open(os.path.join(os.path.dirname(self.targets), "radar-slots.yaml"), encoding="utf-8"))
            return {x["id"]: x["repo"] for x in doc.get("slots") or [] if x.get("id") and x.get("repo")}
        except (OSError, yaml.YAMLError, AttributeError, KeyError, TypeError):
            return {}

    def _attach_repos(self, out, week):
        """tech · slots 묶음과 그 줄에 repos를 붙인다 (HYO-302). 「항상」 · 경보 · 우리 스택 아님은 repo에 묶이지 않아 빈 목록.
        실제 대상 repo만 낸다."""
        sources, slot_repo, targets = self._repo_sources(week), self._slot_repos(), set(self._target_paths())
        for g in out["tech"]:
            q, k = norm(g.get("query") or ""), detect_ops._key(g.get("query"))
            g["repos"] = sorted(r for r, (bs, deps, services) in sources.items()
                                if (q and q in bs) or (k and k in deps) or (k and any(k in c for c in services)))
        for g in out["slots"]:
            r = slot_repo.get(g.get("slot"))
            g["repos"] = [r] if r in targets else []
        for g in out["tech"] + out["slots"]:
            for x in g.get("items") or []:
                x["repos"] = list(g["repos"])
        for x in out["always"] + out["alarm"] + out["not_ours"]:
            x["repos"] = []

    def _source_health(self, week):
        """출처 건강 검사 결과 (HYO-172) — 수집 PC가 얼린 `<주차>/source-health.json`. 실사용은 radar-snapshots의 주차 폴더,
        개발 예시는 list.json 옆. 없거나 못 읽으면 None (목록 전체를 막지 않는다).
        은퇴한 출처(pool.yaml retired)의 줄은 뺀다 — 은퇴 전에 얼린 주(W47의 Reddit 12줄)를 다시 고장으로 보이지 않는다 (HYO-253)."""
        base = self.snapshot_repo if self.mode == "real" else self._list_root()
        try:
            f = json.load(open(os.path.join(base, week, SOURCE_HEALTH_FILE), encoding="utf-8"))
            if not isinstance(f, dict) or not isinstance(f.get("problems"), list):
                return None
            f = source_health.drop_retired(f)
            return {"week": f.get("week") or week, "line": f.get("line") or "", "checked": int(f.get("checked") or 0),
                    "problems": [{"key": p["key"], "kind": p["kind"], "name": p["name"], "url": p.get("url"),
                                  "reasons": [{"rule": r["rule"], "detail": r.get("detail") or ""} for r in p.get("reasons") or []],
                                  "streak": int(p.get("streak") or 1), "since": p.get("since")} for p in f["problems"]]}
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def _week_detect(self, week):
        """그 주 입력으로 끝까지 돈 마지막 detect — (실행 요약, {url: 판정}). 없으면 (None, {}).
        url별 판정을 남기기 전(11/5)의 실행은 버린 소식만 안다 — recorded: false로 알린다.
        그 뒤 초안 실패 후보만 다시 돈 실행(trigger retry, HYO-281)은 소식 몇 건만 봤다 — 기준 실행이 아니라 그 소식의 판정만 새것으로 덮는다."""
        newer = {}
        for r in self.runs(limit=500):  # 새 것 먼저
            if r.get("flow") == "detect" and r.get("ok") and r.get("input") == week:
                if r.get("trigger") == "retry":
                    for u, v in (r.get("verdicts") or {}).items():
                        newer.setdefault(u, v)
                    continue
                recorded = "verdicts" in r
                verdicts = r["verdicts"] if recorded else _detect_verdicts({"excluded": r.get("excluded")})
                return {"id": r["id"], "at": r["at"], "trigger": r.get("trigger") or "", "recorded": recorded}, {**verdicts, **newer}
        return None, {}

    def topics(self, week=None, limit=None):
        """주차의 상위 토픽 — 기본 k개 (k는 파일이 정한다). limit은 「더 보기」: k 아래를 파일 순위 그대로 이어 보이고,
        TOPICS_MORE_MAX를 넘지 않는다 (HYO-154). 파일이 하나도 없으면 빈 목록 — 오류가 아니다."""
        weeks = self._topic_weeks()
        if not weeks:
            return {"week": None, "weeks": [], "method": None, "k": 0, "max_limit": 0, "counts": None, "items": []}
        week = week or weeks[0]
        f = self._topic_file(week)
        k = int(f.get("k") or 0)
        all_topics = f.get("topics") or []
        max_limit = min(max(k, TOPICS_MORE_MAX), len(all_topics))
        n = min(max(int(limit or k), k), max_limit)
        saved = {x["id"] for x in self._saved_topics()}
        fb = self._hier_feedback(week)
        by_id = {t["id"]: t for t in all_topics}
        rows = []
        for t in all_topics[:n]:
            posts = self._topic_posts(t)
            rows.append({"id": t["id"], "week": week, "rank": t["rank"], "section": t["section"], "title": t["title"], "url": t["url"],
                         "n_sources": t["n_sources"], "sources": t["sources"], "n_items": t["n_items"],
                         "signal": posts[0]["signal"] if posts else "", "posts": posts, "saved": t["id"] in saved,
                         "capture_seed": self._capture_seed(week, t["title"], posts),
                         "parent_suggestion": self._parent_suggestion_view(week, f, t["id"], fb),
                         "parent_manual": self._parent_manual_view(by_id, fb["manual"].get(t["id"]))})
        return {"week": week, "weeks": weeks, "method": f.get("method"), "k": k, "max_limit": max_limit, "counts": f.get("counts"), "items": rows}

    # ── 화제 계층 제안 모드 + 피드백 루프 (HYO-152, 등록: eval/topics/hier-registration.md v3) ──

    def _hier_feedback(self, week):
        """그 주의 응답 — 마지막 것만. {"answer": {(자식, 부모): accept|reject}, "manual": {자식: 부모 화제 id}}.
        직접 묶기는 자식마다 마지막 manual/manual_clear가 이긴다 (clear면 없음)."""
        answer, manual = {}, {}
        try:
            lines = open(self.topic_feedback_path, encoding="utf-8").read().splitlines()
        except OSError:
            lines = []
        for ln in lines:
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            if r.get("week") != week:
                continue
            c, p, v = r.get("child_topic"), r.get("parent_topic"), r.get("verdict")
            if v in ("accept", "reject"):
                answer[(c, p)] = v
            elif v == "manual":
                manual[c] = p
            elif v == "manual_clear":
                manual.pop(c, None)
        return {"answer": answer, "manual": manual}

    def _append_hier_feedback(self, rec):
        """호출자가 self.lock을 잡고 있어야 한다."""
        with open(self.topic_feedback_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    @staticmethod
    def _hier_flags(it):
        """(부모가 될 수 있나, 자식이 될 수 있나) — 규칙이 발화하려면 부모 쪽엔 모델 이름이, 자식 쪽엔 양자화 표시 또는 「쓴다」 동사가 있어야 한다."""
        nm = topic_hier.model_name(it)
        child = bool((nm and topic_hier.MARKERS & set(topic_hier.tokens(nm))) or topic_hier.USE_VERB.search(it.get("title") or ""))
        return bool(nm), child

    def _hier_cache_entry(self, week, f):
        """주차 파일 mtime으로 캐시 — 화제가 수천 개여도 짝 검사는 발화할 수 있는 글끼리만 한다."""
        try:
            mt = os.path.getmtime(os.path.join(self.topics_dir, week + ".json"))
        except OSError:
            mt = None
        hit = self._hier_cache.get(week)
        if hit and hit[0] == mt:
            return hit
        named, childish = [], []
        for ti, t in enumerate(f.get("topics") or []):
            for it in t.get("items") or []:
                is_named, is_child = self._hier_flags(it)
                if is_named:
                    named.append((ti, it))
                if is_child:
                    childish.append((ti, it))
        hit = (mt, {"named": named, "childish": childish}, {})
        self._hier_cache[week] = hit
        return hit

    def _compute_parent_suggestion(self, week, f, topic_id):
        """topic_id의 부모 후보 계산 — 없으면 None. 응답(verdict)은 섞지 않는다 (캐시되는 값)."""
        _, idx, memo = self._hier_cache_entry(week, f)
        if topic_id in memo:
            return memo[topic_id]
        topics = f.get("topics") or []
        ti = next((i for i, t in enumerate(topics) if t["id"] == topic_id), None)
        res = None
        if ti is not None:
            res = self._suggest(topics, ti, idx)
        memo[topic_id] = res
        return res

    @staticmethod
    def _suggest(topics, ti, idx):
        mine = topics[ti].get("items") or []
        flags = [(it, *RadarService._hier_flags(it)) for it in mine]
        # 후보 짝 (내 글, 다른 화제 글) — 발화할 수 있는 쪽이 짝의 어느 한쪽에 있는 것만
        pairs = {}
        for pj, pit in idx["named"]:
            if pj != ti:
                for it, _, is_child in flags:
                    if is_child:
                        pairs[(it["id"], pit["id"], pj)] = (it, pit)
        for pj, pit in idx["childish"]:
            if pj != ti:
                for it, is_named, _ in flags:
                    if is_named:
                        pairs[(it["id"], pit["id"], pj)] = (it, pit)
        # 내 화제 안에 부모 글과 이름이 같은 글이 있으면 그 화제는 부모 자체를 담고 있다 — 하위가 아니다 (등록 v3 변경 2026-10-28)
        my_names = {topic_hier.squash(n) for n in (topic_hier.model_name(it) for it in mine) if n}
        fires = {}  # 부모 화제 index → {"fwd": [(자식 글, 부모 글, 갈래)], "rev": 거꾸로 발화했거나 부모를 담은 짝 수}
        for (cid, pid, pj), (ci, pit) in pairs.items():
            side, br = topic_hier.parent_branch(ci, pit)
            if side is None:
                continue
            d = fires.setdefault(pj, {"fwd": [], "rev": 0})
            if side == "b" and topic_hier.squash(topic_hier.model_name(pit)) in my_names:
                d["rev"] += 1
            elif side == "b":
                d["fwd"].append((cid, pid, br))
            else:
                d["rev"] += 1
        best = None
        for pj, d in fires.items():
            if d["rev"] or not d["fwd"]:
                continue  # 양방향 발화는 모르는 것으로 두고 후보에서 뺀다
            key = (-len(d["fwd"]), topics[pj]["rank"])
            if best is None or key < best[0]:
                best = (key, pj, d["fwd"])
        if best is None:
            return None
        _, pj, fwd = best
        cnt = {b: sum(1 for x in fwd if x[2] == b) for b in BRANCH_ORDER}
        rule = max(BRANCH_ORDER, key=lambda b: (cnt[b], -BRANCH_ORDER.index(b)))
        pt = topics[pj]
        order = {it["id"]: n for n, it in enumerate(mine)}
        return {"topic_id": pt["id"], "title": pt["title"], "url": pt["url"], "rank": pt["rank"], "rule": rule,
                "pairs": [[c, p] for c, p, _ in sorted(fwd, key=lambda x: (order.get(x[0], 0), x[1]))]}

    def _parent_suggestion_view(self, week, f, topic_id, fb):
        sug = self._compute_parent_suggestion(week, f, topic_id)
        if sug is None:
            return None
        return {**sug, "verdict": fb["answer"].get((topic_id, sug["topic_id"]))}

    @staticmethod
    def _parent_manual_view(by_id, parent_id):
        t = by_id.get(parent_id) if parent_id else None
        return {"topic_id": t["id"], "title": t["title"]} if t else None

    def topic_parent_feedback(self, topic_id, week, parent_id, verdict):
        """부모 제안에 맞음(accept)·아님(reject)로 답한다. 지금 계산되는 제안에만 답할 수 있고, 짝·갈래는 서버가 계산한 것을 적는다."""
        f = self._topic_file(week)
        if not any(x["id"] == topic_id for x in f.get("topics") or []):
            raise ServiceError(404, f"{week}에 화제 {topic_id}가 없다")
        sug = self._compute_parent_suggestion(week, f, topic_id)
        if sug is None or sug["topic_id"] != parent_id:
            raise ServiceError(404, f"화제 {topic_id}에 부모 제안 {parent_id}가 없다 — 지금 제안은 {sug['topic_id'] if sug else '없음'}")
        rec = {"week": week, "child_topic": topic_id, "parent_topic": parent_id, "pairs": sug["pairs"], "rule": sug["rule"],
               "verdict": verdict, "by": "user-feedback", "at": now_iso()}
        with self.lock:
            self._append_hier_feedback(rec)
        self.log("topic_parent_feedback", topic_id, week=week, parent=parent_id, rule=sug["rule"], verdict=verdict)
        return {"ok": True, "verdict": verdict, "message": "맞다고 답했어요" if verdict == "accept" else "아니라고 답했어요"}

    def topic_set_parent(self, topic_id, week, parent_id):
        """직접 묶기 — parent_id의 화제를 부모로. None이면 직접 묶은 부모를 푼다."""
        f = self._topic_file(week)
        by_id = {x["id"]: x for x in f.get("topics") or []}
        if topic_id not in by_id:
            raise ServiceError(404, f"{week}에 화제 {topic_id}가 없다")
        with self.lock:
            if parent_id is None:
                cur = self._hier_feedback(week)["manual"].get(topic_id)
                if cur is None:
                    return {"ok": True, "verdict": None, "message": "직접 묶은 부모가 없어요"}
                rec_parent, verdict, msg = cur, "manual_clear", "직접 묶은 부모를 풀었어요"
            else:
                if parent_id not in by_id:
                    raise ServiceError(404, f"{week}에 부모 화제 {parent_id}가 없다")
                if parent_id == topic_id:
                    raise ServiceError(400, "자기 자신을 부모로 묶을 수 없다")
                rec_parent, verdict, msg = parent_id, "manual", "직접 묶었어요"
            self._append_hier_feedback({"week": week, "child_topic": topic_id, "parent_topic": rec_parent, "pairs": [], "rule": "manual",
                                        "verdict": verdict, "by": "user-feedback", "at": now_iso()})
        self.log("topic_parent_manual", topic_id, week=week, parent=rec_parent, verdict=verdict)
        return {"ok": True, "verdict": verdict, "message": msg}

    def topic_parent_candidates(self, week, q, limit):
        """직접 묶기 선택창 — 그 주 화제 중 제목에 q가 든 것, 순위순."""
        week = week or (self._topic_weeks() or [None])[0]
        if week is None:
            return []
        needle = (q or "").strip().lower()
        out = [{"id": t["id"], "title": t["title"], "rank": t["rank"]} for t in self._topic_file(week).get("topics") or []
               if needle in (t.get("title") or "").lower()]
        return sorted(out, key=lambda x: x["rank"])[:limit]

    def saved_topics(self):
        return list(reversed(self._saved_topics()))  # 저장한 순서대로 쌓이므로 뒤집으면 최근 것 먼저

    def save_topic(self, topic_id, week):
        """화제를 저장한다 — 주차 파일이 다시 만들어져도 남도록 복사본을 둔다. 두 번 눌러도 한 번만 (멱등)."""
        t = next((x for x in self._topic_file(week).get("topics") or [] if x["id"] == topic_id), None)
        if t is None:
            raise ServiceError(404, f"{week}에 화제 {topic_id}가 없다")
        with self.lock:
            items = self._saved_topics()
            if any(x["id"] == topic_id for x in items):
                return {"ok": True, "saved": True, "message": "이미 저장한 화제예요"}
            items.append({"id": topic_id, "week": week, "title": t["title"], "url": t["url"], "n_sources": t["n_sources"],
                          "sources": t["sources"], "n_items": t["n_items"], "posts": self._topic_posts(t), "saved_at": now_iso()})
            self._put_saved_topics(items)
        self.log("topic_saved", topic_id, week=week)
        return {"ok": True, "saved": True, "message": "저장했어요"}

    def unsave_topic(self, topic_id):
        with self.lock:
            items = self._saved_topics()
            if not any(x["id"] == topic_id for x in items):
                raise ServiceError(404, f"저장한 화제 {topic_id}가 없다")
            self._put_saved_topics([x for x in items if x["id"] != topic_id])
        self.log("topic_unsaved", topic_id)
        return {"ok": True, "saved": False, "message": "저장을 뺐어요"}

    # ── Decisions (읽기만 — R8) ──────────────────────────────────

    def decisions(self):
        ctx = self.ctx()  # 읽기 — 쓰기 잠금을 기다리지 않는다
        try:
            rows = radar(ctx, "list", self.adr_dir)
        except RadarError as e:
            raise ServiceError(500, f"radar.py list 실패: {e}")
        return [self._decision_row(r) for r in rows]

    def decision(self, adr_id):
        for row in self.decisions():
            if row["id"] == adr_id:
                return {**row, "markdown": open(os.path.join(self.adr_dir, row["file"]), encoding="utf-8").read(),
                        "classification": classification(self.ctx(), row.get("technology")),
                        "experiment": self.experiment_plan(adr_id), "experiments": self.experiments(adr_id)}
        raise ServiceError(404, f"ADR {adr_id}가 없다")

    # ── 실험해 보기 (HYO-116) — 승인한 결정 하나를 레시피로 (pipeline/experiment.py) ──────────
    # 실사용 모드만 실제로 돈다(대상 repo 사본 · 설치 · 검사, 켜면 브랜치 push + draft PR). 스텁 · 데모는 레시피 고르기만 진짜이고
    # 돌리기는 흉내다(네트워크 · 대상 repo 0). 결과는 `<data>/experiments/<번호>-<시각>/`과 `<data>/experiments.jsonl`. ADR · status는 안 바꾼다.
    # 쓰기 잠금(self.lock)을 잡지 않는다 — 사본에서만 돌고 분 단위라 정기 실행 · 답을 막지 않게

    def _adr_file(self, adr_id):
        adr_id = str(adr_id or "").strip()
        names = sorted(n for n in os.listdir(self.adr_dir) if n.startswith(f"{adr_id}-") and n.endswith(".md")) if adr_id else []
        if not names:
            raise ServiceError(404, f"ADR {adr_id or '(번호 없음)'}가 없다")
        return os.path.join(self.adr_dir, names[0])

    def experiment_plan(self, adr_id):
        pl = experiment.plan(self._adr_file(adr_id), os.path.dirname(os.path.dirname(self.adr_dir)))
        exports = bool(pl.get("exports"))     # 레시피가 내보내기를 하나 — 임베딩 비교는 근거만 낸다 (HYO-240)
        return {**{k: pl.get(k) for k in ("adr", "recipe", "label", "cost", "cost_text", "ready", "reason", "detail", "export_rule")},
                "exports": exports, "export_allowed": self.mode == "real" and exports}

    def check_experiment(self, adr_id, export=False):
        """접수할 때 검사 — 돌릴 수 없으면 작업이 되지 않고 409로 돌아온다."""
        pl = self.experiment_plan(adr_id)
        if not pl["ready"]:
            raise ServiceError(409, f"ADR {pl['adr']}: 실험할 수 없다 — {pl['reason']}")
        if pl["cost"] != "local":   # 구독 · 유료 API 레시피의 확인 단계는 다음 조각 — 그 전까지 앱에서는 local만 (비용 문)
            raise ServiceError(409, f"ADR {pl['adr']}: {pl['cost_text']} — 앱의 확인 단계가 아직 없다")
        if export and not pl["exports"]:
            raise ServiceError(409, f"ADR {pl['adr']}: {pl['label']}는 내보내지 않는다 — {pl['export_rule']}")
        if export and self.mode != "real":
            raise ServiceError(409, "내보내기(브랜치 push · draft PR)는 실사용 모드에서만 — 스텁 · 데모는 대상 repo에 아무것도 내지 않는다")
        return pl

    def run_experiment(self, adr_id, export=False):
        self.check_experiment(adr_id, export)
        path = self._adr_file(adr_id)
        root = os.path.dirname(os.path.dirname(self.adr_dir))
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        out = os.path.join(self.data_dir, "experiments", f"{os.path.basename(path)[:4]}-{stamp}")
        res = experiment.run(path, out, export=export, root=root) if self.mode == "real" else experiment.stub(path, root)
        res = {**res, "out": out if self.mode == "real" else None}
        with open(os.path.join(self.data_dir, EXPERIMENTS_FILE), "a", encoding="utf-8") as f:
            f.write(json.dumps(res, ensure_ascii=False) + "\n")
        self.log("experiment_done", res["adr"], recipe=res.get("recipe"), verdict=res["verdict"], stub=res.get("stub", False),
                 pr=((res.get("export") or {}).get("pr_url")))
        return res

    def experiments(self, adr_id, limit=10):
        """그 결정의 지난 실험, 최근 것 먼저."""
        path = os.path.join(self.data_dir, EXPERIMENTS_FILE)
        if not os.path.exists(path):
            return []
        rows = []
        for line in open(path, encoding="utf-8"):
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("adr") == str(adr_id):
                rows.append(r)
        return list(reversed(rows))[:limit]

    def _decision_row(self, r):
        path = os.path.join(self.adr_dir, os.path.basename(r["file"].replace("\\", "/")))
        text = open(path, encoding="utf-8").read() if os.path.exists(path) else ""
        m = _TITLE.search(text)
        fm = _front_matter(text)
        last = {c.get("condition_id"): c for c in (r.get("revisit_last_checked") or []) if isinstance(c, dict)}
        conds, summary = [], {"met": 0, "not_met": 0, "undetermined": 0, "unchecked": 0}
        for c in r.get("revisit_when") or []:
            lc = last.get(c.get("id"))
            res = (lc or {}).get("result")
            summary[res if res in summary else "unchecked"] += 1
            conds.append({"id": c.get("id"), "check_type": c.get("check_type"), "condition": c.get("condition"),
                          "last": {"result": res, "checked_at": str(lc.get("checked_at")), "reason": lc.get("reason")} if lc else None})
        times = [str(c.get("checked_at")) for c in last.values() if c.get("checked_at")]
        return {"id": r["id"], "title": m.group(1).strip() if m else os.path.basename(path), "file": os.path.basename(path),
                "status": r.get("status"), "technology": r.get("technology"), "use": r.get("use"),
                "date": str(fm.get("date")) if fm.get("date") else None, "affected": r.get("affected") or [],
                "revisit": conds, "revisit_summary": summary, "last_checked": max(times) if times else None}

    # ── 제안 정리 (HYO-247) — proposed ADR마다 추천 status(코드 규칙, proposals.py)를 보이고, 사람이 고른 status를 ADR repo PR 하나로 ──
    # 앱은 ADR 파일을 직접 고치지 않는다 (R8) — 검토 PR(HYO-158)처럼 origin/main 위의 커밋 1개를 브랜치로 push하고 PR을 연다 (작업 사본 무변경).
    # 스텁 · 데모는 PR을 내지 않고 하려던 일만 돌려준다. 쓰기 잠금을 잡지 않는다 — 작업 사본을 안 고치고(fetch만) PR 한 번에 몇 초라 정기 실행을 막지 않게

    def proposals(self):
        root = os.path.dirname(os.path.dirname(self.adr_dir))
        rows = self.decisions()
        repos = self.target_repos()
        out = []
        for r in rows:
            if r["status"] != "proposed":
                continue
            path = os.path.join(self.adr_dir, r["file"])
            try:
                adr = tryout.read_adr(path)
            except (SystemExit, OSError, ValueError):
                continue
            plan = experiment.plan(path, root)
            exps = self.experiments(r["id"])
            pin = proposals.pin_state(adr, root) if plan.get("recipe") == "dependency" else None
            last = exps[0] if exps else None
            out.append({"id": r["id"], "title": r["title"], "file": r["file"], "technology": r["technology"], "use": r["use"], "date": r["date"],
                        "age_days": proposals.age_days(r["date"]), "affected": r["affected"],
                        "last_experiment": {k: last.get(k) for k in ("verdict", "verdict_text", "ok", "at", "label", "stub")} if last else None,
                        "todo": proposals.remaining(adr, plan=plan, pin=pin, exps=exps),
                        "recommendation": proposals.recommend(adr, target_repos=repos, recipe=plan.get("recipe"), pin=pin, exps=exps)})
        out.sort(key=lambda p: (p["age_days"] is None, -(p["age_days"] or 0), p["id"]))  # 오래된 것 먼저
        return {"items": out, "replacements": [{"id": r["id"], "title": r["title"], "status": r["status"]} for r in rows]}

    def status_pr(self, changes):
        """사람이 고른 status들 → ADR repo에 브랜치 1개 + PR 1개. 검사(radar.py validate)가 실패하면 아무것도 push하지 않는다."""
        today = dt.date.today().isoformat()
        norm, seen = [], set()
        for c in changes:
            adr = str(c.get("adr") or "").strip()
            if adr in seen:
                raise ServiceError(400, f"ADR {adr}가 두 번 들어 있다")
            seen.add(adr)
            try:
                reason = proposals.clean_reason(c.get("reason"))
            except proposals.ProposalError as e:
                raise ServiceError(400, f"ADR {adr}: {e}")
            rb = str(c.get("replaced_by") or "").strip() or None
            if c["status"] == "superseded":
                if not rb:
                    raise ServiceError(400, f"ADR {adr}: 대체됨은 대체한 결정 번호가 필요해요")
                if rb == adr:
                    raise ServiceError(400, f"ADR {adr}: 자기 자신이 대체할 수는 없어요")
            elif rb:
                raise ServiceError(400, f"ADR {adr}: 대체한 결정 번호는 대체됨일 때만 받는다")
            norm.append({"adr": adr, "status": c["status"], "reason": reason, "replaced_by": rb})
        real = self.mode == "real"
        ex = None
        if real:
            ex = hitl.exporter_for(self.ctx())
            if not hasattr(ex, "push_edits") or self._gh() is None:
                raise ServiceError(409, "status PR을 낼 수 없다 — ADR repo가 git · github 원격이 아니다")
        rels = {}
        for c in norm:
            for x in (c["adr"], c["replaced_by"]):
                if x:
                    rels[x] = f"docs/adr/{os.path.basename(self._adr_file(x))}"  # 없는 번호는 404
        try:
            if real:  # 실사용은 원격 main의 글이 바탕이다 — 작업 사본이 뒤처졌어도 PR은 지금 main 위에
                texts = ex.remote_texts(sorted(set(rels.values())))
            else:
                texts = {rel: open(os.path.join(self.adr_dir, os.path.basename(rel)), encoding="utf-8").read() for rel in set(rels.values())}
        except (ExportRefused, OSError) as e:
            raise ServiceError(409, f"ADR 글을 읽지 못했어요 — {e}")
        edits, shown = {}, []
        for c in norm:
            rel = rels[c["adr"]]
            old = texts.get(rel)
            if old is None:
                raise ServiceError(409, f"ADR {c['adr']}가 원격 main에 없어요 — 먼저 merge돼야 해요")
            rb_title = None
            if c["replaced_by"]:
                rb_text = texts.get(rels[c["replaced_by"]])
                if rb_text is None:
                    raise ServiceError(409, f"ADR {c['replaced_by']}가 원격 main에 없어요")
                rb_title = proposals.title_of(rb_text)
            try:
                new = proposals.apply_status(old, c["status"], c["reason"], today=today, replaced_by=c["replaced_by"], replaced_title=rb_title)
            except proposals.ProposalError as e:
                raise ServiceError(409 if "이미" in str(e) else 400, f"ADR {c['adr']}: {e}")
            edits[rel] = new
            shown.append({**c, "title": proposals.title_of(old), "from_status": "proposed",
                          "watch_removed": c["status"] == "superseded" and "watch: always" in old})
        errs = self._validate_edits(edits)
        if errs:
            raise ServiceError(409, "radar.py validate 실패 — 아무것도 push하지 않았어요: " + " / ".join(errs)[:600])
        title, body = proposals.pr_text(shown, today=today)
        statuses = {c["adr"]: c["status"] for c in norm}
        if not real:
            self.log("status_pr", None, stub=True, statuses=statuses)
            return {"stub": True, "title": title, "changes": shown, "branch": None, "commit": None, "pr_number": None, "pr_url": None,
                    "message": "스텁 모드 — PR을 내지 않았어요. 실사용 모드에서는 아래 변경으로 브랜치 하나와 PR 하나를 만들어요"}
        msg = f"{title}\n\n" + "\n".join(f"{c['adr']}: proposed → {c['status']} — {c['reason']}" for c in shown) + "\n"
        name, r = proposals.branch_name(shown, today), None
        for suffix in ("", dt.datetime.now().strftime("-%H%M%S")):   # 같은 이름이 이미 원격에 있으면(같은 날 다시) 시각을 붙여 한 번 더
            r = ex.push_edits(edits, name + suffix, msg)
            if r.get("reason") != "branch_exists":
                name += suffix
                break
        if r["state"] != "pushed":
            raise ServiceError(409, f"브랜치를 push하지 못했어요 ({r.get('reason')}): {str(r.get('detail') or '')[:200]}")
        try:
            pr = self._gh().create(name, ex.branch, title, body)
        except ExportRefused as e:
            raise ServiceError(409, f"브랜치 {name}는 push했지만 PR을 못 열었어요 — 그 브랜치로 직접 PR을 열어 주세요: {e}")
        self.log("status_pr", None, pr=pr["number"], url=pr["url"], branch=name, statuses=statuses)
        return {"stub": False, "title": title, "changes": shown, "branch": name, "commit": r.get("commit"), "pr_number": pr["number"],
                "pr_url": pr["url"], "message": f"PR #{pr['number']}을 열었어요 — merge하면 결정이 돼요"}

    def _validate_edits(self, edits):
        """고친 글들을 임시 폴더(docs/adr)에 놓고 radar.py validate — 고친 파일의 오류 줄만 돌려준다 (이 PR이 안 건드린 ADR의 옛 오류는 탓하지 않는다)."""
        tmp = tempfile.mkdtemp(prefix="status-pr-", dir=self.tmp)
        try:
            d = os.path.join(tmp, "docs", "adr")
            os.makedirs(d)
            for rel, text in edits.items():
                with open(os.path.join(d, os.path.basename(rel)), "w", encoding="utf-8", newline="\n") as f:
                    f.write(text)
            try:
                rep = radar(self.ctx(), "validate", d, ok_codes=(0, 1))
            except (RadarError, ValueError) as e:
                return [f"validate를 못 돌렸다: {e}"]
            return [f"{os.path.basename(a['file'])}: {e}" for a in rep.get("adrs") or [] for e in a.get("errors") or []]
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    # ── 실행 (detect · revisit) ──────────────────────────────────

    def check_flow(self, flow):
        if flow not in FLOWS:
            raise ServiceError(404, f"모르는 흐름 {flow!r} — {list(FLOWS)}")
        if flow not in self.flows:
            raise ServiceError(409, f"{self.mode} 모드에서는 {flow}를 돌리지 않는다 — {list(self.flows)}만")

    def _prepare_real(self, flow):
        """실사용 실행 전 — radar-snapshots를 당기고(pull만) 가장 새 detect 입력을 고르고, ADR repo를 원격에 맞춘다(ff). 요약 줄."""
        notes = []
        if _git(self.snapshot_repo, "pull", "--ff-only", "-q") is None:
            notes.append(f"radar-snapshots를 못 당겼다 — 가진 것으로 돈다 ({self.snapshot_repo})")
        feed = _latest_feed(self.snapshot_repo)
        if feed:
            self.snapshot_dir = feed
        elif flow == "detect":
            raise RuntimeError(f"detect 입력이 없다 — {os.path.join(self.snapshot_repo, DETECT_FEEDS)}/<주차>/feed.json (수집 PC의 주간 작업이 만든다)")
        # revisit은 조건의 source_hint 문서가 든 revisit/<주>/를 본다 (HYO-159) — 없으면 detect 입력으로 돌고 출처 문서는 판정 불가로 남는다
        self.revisit_dir = _latest_week_dir(self.snapshot_repo, REVISIT_FEEDS, "index.json") if flow == "revisit" else None
        if flow == "detect":
            notes.append(f"입력 {os.path.basename(feed)}")
        elif self.revisit_dir:
            notes.append(f"재검토 출처 {os.path.basename(self.revisit_dir)}")
        else:
            notes.append(f"재검토 출처({REVISIT_FEEDS}/<주차>/)가 없어 " + ("detect 입력으로 돈다" if feed else "출처를 못 연다")
                         + " — source_hint 문서를 열 수 없어 조건은 판정 불가로 남는다")
        notes += self._flush_records()  # 원격에 맞추기 전에 — 남은 기록 칸이 fast-forward를 막지 않게 (HYO-281)
        b = hitl.sync_exporter(self.ctx())
        if b:
            notes.append(f"ADR repo를 원격에 못 맞췄다 ({b.get('reason')}) — 로컬 상태로 돈다")
        return notes

    # ── 검토 PR (HYO-158, 사용자 11/2) — detect 초안을 ADR repo PR로. merge = 채택 · close = 기각 ─────

    def _gh(self):
        if self._gh_client is None:
            self._gh_client = GhPr.for_root(os.path.dirname(os.path.dirname(self.adr_dir)))
        return self._gh_client

    def _open_prs(self):
        """검토 대기 detect 초안 중 PR이 없는 것을 PR로 올린다 → 요약 줄. 실패한 것은 다음 확인(`sync_prs`)에 다시 올린다."""
        ctx, gh, lines = self.ctx(), self._gh(), []
        if gh is None:
            return ["검토 PR을 못 올렸다 — ADR repo 원격이 github가 아니다"]
        for q in hitl.review_queue(ctx):
            if q["kind"] != "detect" or q["export"].get("state") != "review" or q["export"].get("pr"):
                continue
            r = hitl.open_review_pr(ctx, q["item"], hitl.exporter_for(ctx), gh)
            if r["state"] == "opened":
                self.log("pr_opened", q["item"], adr=q["adr"], pr=r["number"], url=r["url"])
                lines.append(f"ADR {q['adr']} 초안 → PR #{r['number']}")
            elif r["state"] != "already_open":
                lines.append(f"ADR {q['adr']} 초안 PR 못 올림 ({r.get('reason')}: {str(r.get('detail') or '')[:120]})")
        return lines

    def sync_prs(self):
        """정기 확인(5분)마다 — 올리지 못한 초안을 PR로 올리고, 열린 PR의 merge·close를 항목에 반영한다. 행동 로그의 답은 PR의 시각으로 남긴다."""
        if not self.review_pr:
            return []
        out = []
        with self.lock:
            out += self._open_prs()
            ctx = self.ctx()
            for q in hitl.review_queue(ctx):
                if _review_pr(q["export"]):
                    r = self._settle_pr(ctx, q["item"])
                    line = r.get("line")
                    # 같은 항목이 같은 이유로 막혀 있으면 한 번만 알린다 (HYO-225 — 11/16~19 5분마다 15줄씩 쌓여 이유가 묻혔다). 풀리면 풀렸다고 한 줄
                    if r["state"] == "blocked":
                        if self._blocked_said.get(q["item"]) == r.get("reason"):
                            continue
                        self._blocked_said[q["item"]] = r.get("reason")
                    elif self._blocked_said.pop(q["item"], None) is not None and not line:
                        line = f"{q['item']}: PR 반영 다시 됨 (PR #{r.get('pr')} 아직 열림)"
                    out += [line] if line else []
        return out

    def _settle_pr(self, ctx, item_id):
        """PR 상태 → 항목. 결과 dict에 요약 한 줄(line)을 붙인다 — 아직 열려 있으면 line 없음."""
        r = hitl.settle_review_pr(ctx, item_id, hitl.exporter_for(ctx), self._gh())
        at = _local_iso(r.get("at"))
        if r["state"] == "merged":
            self.log("edit" if r["edited"] else "approve", item_id, at=at, outcome="written", adr=r["adr"], via="pr", pr=r["pr"])
            r["line"] = f"PR #{r['pr']} merge → ADR {r['adr']} 채택" + (" (PR에서 고침)" if r["edited"] else "")
        elif r["state"] == "closed":
            self.log("reject", item_id, at=at, outcome="rejected", adr=r.get("adr"), via="pr", pr=r["pr"])
            r["line"] = f"PR #{r['pr']} close → ADR {r.get('adr')} 기각"
        elif r["state"] == "blocked":  # gh가 왜 실패했는지까지 (HYO-225 — 이유 없이 「pr_view_failed」만 남아 원인을 못 봤다)
            r["line"] = f"{item_id}: PR 반영 막힘 ({r.get('reason')})" + (f" — {str(r['detail'])[:240]}" if r.get("detail") else "")
        return r

    def _pr_answer(self, item_id, pr, decision):
        """앱 Inbox의 답을 PR로 — 승인 = merge, 거부 = close. 그 뒤 바로 항목에 반영한다 (`_settle_pr`가 행동 로그를 남긴다)."""
        if decision == "edit":
            raise ServiceError(409, f"PR #{pr['number']} 브랜치에서 고친 뒤 merge해 주세요 — 앱에서 고치면 PR과 갈라진다 ({pr['url']})")
        gh = self._gh()
        try:
            if decision == "approve":
                gh.merge(pr["number"])
            else:
                gh.close(pr["number"], "앱 Inbox에서 기각")
        except ExportRefused as e:
            return {"outcome": "blocked", "message": f"PR #{pr['number']}을 {'merge' if decision == 'approve' else 'close'}하지 못했어요: {e}"}
        r = self._settle_pr(self.ctx(), item_id)
        oc = {"merged": "written", "closed": "rejected"}.get(r["state"], "blocked")  # open = merge가 아직 안 보인다 — 다음 확인(5분)에 반영
        return {"outcome": oc, "message": r.get("line") or f"PR #{pr['number']} 반영을 기다려요", "adr": r.get("adr")}

    def _export_record(self, rep):
        """revisit 직후 — 기록용 칸만 바뀐 ADR을 커밋 1개로 main에 (사용자 10/26). 요약 한 줄 (쓴 파일이 없으면 None)."""
        files = rep.get("files_written") or []
        if not files:
            return None
        ids = sorted(os.path.basename(f)[:4] for f in files)
        r = hitl.export_record(self.ctx(), files, f"radar revisit {str(rep.get('now') or '')[:10]}: revisit_last_checked — ADR {', '.join(ids)}")
        self.log("revisit_record", None, state=r["state"], adrs=ids, commit=r.get("commit"), reason=r.get("reason"), detail=r.get("detail"))
        if r["state"] == "exported":
            return f"재검토 기록 커밋 {r['commit'][:7]} (ADR {len(ids)}개)"
        why = r.get("reason") + (f": {r['detail']}" if r.get("detail") else "")
        return f"재검토 기록 커밋 막힘 ({why}) — 파일은 ADR repo 작업 사본에 남았다"

    def run(self, flow, trigger="manual", retry_of=None):
        """흐름 하나를 한 번 돌린다 (스텁 대본, 데모·실사용이면 실제 모델). 코어 그래프를 그대로 부르고 보고서만 요약한다.
        스냅숏 모드 + dry-run (check_scope) — 실사용 모드도 그래프는 dry-run ctx로 돌고, 내보내기는 답과 기록 커밋만 한다.
        trigger: manual · job · schedule · retry(detect 초안 실패 후보만 다시 — retry_of = 그 후보를 남긴 실행 기록, HYO-281).
        실패를 다루는 규칙(HYO-281): 모델을 부르기 전에 멈춘 실행(엔진 검사 · 낡은 입력)과 로그인 오류로 끝난 실행은 칸을 쓰지 않는 기록(hold)이고,
        로그인 오류로 끝나면 알림 · 기록 커밋보다 먼저 판정해 쓴 기록을 되돌린다. 정기 · 다시 돌기 실행이 사람에게 알릴 일이 있으면 notify 한 줄."""
        self.check_flow(flow)
        with self.lock:
            ctx = self.ctx(export=False)
            if flow == "detect":
                fn, script = detect, self.detect_script()
            else:  # JHS-001 대본 — 스냅숏 S02(Jev v0.9.0 릴리스)에서 0001 c1이 충족된다 (샘플 세트는 0005 c1)
                fn, script = revisit, self.revisit_script()
            res = {"id": f"{ctx.now}-{flow}", "flow": flow, "at": ctx.now, "mode": self.mode, "engine": self.engine,  # 엔진 — 지난 실행이 어디서 돌았나 (HYO-280)
                   "trigger": trigger, "ok": True, "error": None,
                   "summary": [], "drafts": [], "alerts": [], "excluded": []}
            if retry_of is not None:
                res.update(retry_of=retry_of["id"], attempt=(retry_of.get("attempt") or 0) + 1)
            shadow = main_view = skill_sh = retry_dir = why = None  # why = 칸을 쓰지 않는 실패의 이유 한 줄 (알림)
            try:
                block, gate_note = self._engine_gate()
                if block:
                    raise _NotRun(block[0], [block[1]], "engine")
                notes = [gate_note] if gate_note else []
                if self.mode == "real":
                    notes += self._prepare_real(flow)
                    ctx.env["RADAR_SNAPSHOT_DIR"] = self._input_dir(flow)  # 방금 고른 입력 — detect 입력 · revisit 출처
                    if flow == "revisit":
                        # 어느 주 출처로 돌았나 — 정기 실행이 같은 출처를 다시 돌지 않게 (HYO-296). revisit/<주>/가 없으면(detect 입력으로 돎) 없음
                        res["input"] = os.path.basename(self.revisit_dir) if self.revisit_dir else None
                        if trigger == "schedule" and res["input"] and self._ran_input(res["input"], "revisit"):
                            wait_h = scheduling.INPUT_WAIT["revisit"].total_seconds() / 3600
                            if scheduling.waiting("revisit", dt.datetime.now().astimezone()):
                                # 화 16:00 사슬이 아직 새 출처를 게시하지 않았다 — 기록 없이 돌아가 다음 확인(5분)에 다시 본다
                                return {**res, "skipped": "same_input",
                                        "summary": notes + [f"재검토 출처 {res['input']}로 이미 돌렸다 — 새 주 출처를 기다린다 (칸 뒤 {wait_h:.0f}시간까지)"]}
                            notes.append(f"새 재검토 출처가 칸 뒤 {wait_h:.0f}시간 안에 오지 않아 {res['input']}로 다시 돈다 — 날짜 조건은 매주 본다")
                        notes.append(self._revisit_corpus(ctx.env))
                    if flow == "detect":
                        res["input"] = os.path.basename(self.snapshot_dir)
                        if retry_of is not None and res["input"] != retry_of.get("input"):
                            # 새 주 입력이 왔다 — 지난 입력의 실패 후보는 버린다 (그 주는 새 입력으로 돈다). 기록하지 않는다
                            return {**res, "skipped": "retry_stale", "summary": notes + [f"입력이 {retry_of.get('input')} → {res['input']}로 바뀌어 지난 실패 후보는 다시 돌지 않는다"]}
                        if trigger == "schedule" and self._ran_input(res["input"]):
                            # 수집 PC의 주간 사슬이 늦거나 실패했다 — 지난 입력을 다시 돌리지 않는다 (HYO-142). 실행 기록에 안 남겨서
                            # 정기 실행이 다음 확인(5분)에 다시 본다 — 새 입력이 push되면 그때 돈다. 손 실행은 막지 않는다
                            return {**res, "skipped": "same_input",
                                    "summary": notes + [f"입력 {res['input']}은 이미 돌렸다 — 새 주 입력을 기다린다"]}
                        age = self._input_age_hours()
                        if trigger == "schedule" and age is not None and age > FEED_MAX_AGE_H:
                            # 놓친 칸을 늦게 따라 돌 때 — 관문이 판정한 지 오래된 입력이다 (11/2: 6일 묵은 W44, HYO-162). 정기 실행은 돌지 않고
                            # 새 주 입력을 기다린다. 손 실행은 막지 않는다. 그 주가 조용히 사라지지 않게 입력마다 한 번 「놓침」으로 남기고 알린다 —
                            # 칸은 쓰지 않는다(hold missed): 같은 주에 새 입력이 늦게 와도 그 칸에 돈다 (HYO-281)
                            line = (f"입력 {res['input']}은 만든 지 {age:.0f}시간 — {FEED_MAX_AGE_H}시간이 넘어 정기 실행은 건너뛴다(앱이 꺼져 있었다). "
                                    f"손으로 돌리면 이 입력으로 돈다 · 새 주 입력은 다음 칸에 돈다")
                            if self._missed_logged(res["input"]):
                                return {**res, "skipped": "stale_input", "summary": notes + [line]}
                            raise _NotRun(f"missed: 입력 {res['input']}을 정기 실행으로 돌리지 못했다 ({age:.0f}시간)", notes + [line], "missed")
                        notes += self._basis_now()
                        if self.basis_now:  # ctx는 실행 앞머리에 떴다 — 방금 만든 지금 기준을 넣는다
                            ctx.env["RADAR_BASIS_NOW"] = self.basis_now
                    if self.shadow and retry_of is None:  # 주 실행이 ADR을 바꾸기 전에 떠 둔다 — 그림자도 같은 입력(코퍼스 포함)을 본다
                        shadow = self._shadow_prepare(res["id"], ctx.env["RADAR_SNAPSHOT_DIR"], ctx.env.get("RADAR_CORPUS") if flow == "revisit" else None)
                    if flow == "detect" and trigger == "schedule" and self._skill_shadow_on():  # 정기 실행만 (§7) — 같은 ADR 사본을 먼저 떠 둔다
                        skill_sh = self._skill_shadow_prepare(res["input"])
                kw = {}
                if retry_of is not None and flow == "detect":  # 실패한 소식만 남긴 입력 사본 — 거르기 · 겹침(R14) · 초안은 보통 detect 그대로
                    retry_dir = self._retry_input(ctx.env.get("RADAR_SNAPSHOT_DIR") or self.snapshot_dir, retry_of.get("failed_urls") or [])
                    ctx.env["RADAR_SNAPSHOT_DIR"] = retry_dir
                    notes.append(f"못 다룬 소식만 다시 돈다 ({res['attempt']}/{scheduling.RETRY_MAX}) — 소식 {len(retry_of.get('failed_urls') or [])}건 · {retry_of['id']}")
                if retry_of is not None and flow == "revisit":  # 모델 오류로 끝난 조건만 다시 판정 — decide도 그 범위만 채운다(radar.py --only)
                    kw["only"] = {tuple(x.split(":", 1)) for x in retry_of.get("failed_conds") or []}
                    notes.append(f"모델 오류로 끝난 조건만 다시 판정한다 ({res['attempt']}/{scheduling.RETRY_MAX}) — 조건 {len(kw['only'])}개 · {retry_of['id']}")
                if flow == "revisit":
                    kw["before_apply"] = lambda d, p3: self._before_apply(d, p3, ctx.now)
                queued = {q["item"] for q in hitl.review_queue(ctx)} if flow == "detect" else None
                rep, diag = asyncio.run(fn(ctx, self.chat(flow, script), ctx.now, self.model_name, **kw))
                # 모델 호출 실패의 원문(type · message · adr · condition_id 등)을 runs.jsonl에 남긴다 — 요약 줄에는 종류만 있다 (HYO-262).
                # API 응답(RunResult)에 없는 칸이라 계약 · 화면은 그대로다
                failed = [e for e in diag.get("p3_errors") or [] if e.get("kind") == "model_error"]
                if failed:
                    res["model_errors"] = failed
                # 로그인이 안 된 CLI — 판정이 전부 model_error로 끝나 「후보 0건 · 새 초안 없음」처럼 보인다. 새 소식이 없었던 게 아니라 돌지 못한 것이다 (HYO-278).
                # revisit은 ADR에 쓰기 전에 판정해 쓰지 않는다(_before_apply) — 실패로 바꾸기 전에 「확인함」을 커밋 · push하던 반쯤 커밋이 없다 (HYO-281)
                login_fail = any(engines.is_login_error(e.get("message")) for e in failed)
                if queued is not None:  # 새 detect 초안 = 실행 뒤 검토 대기에 새로 생긴 항목 — 후보 대비 검토율의 분모 (HYO-56, 비교 프로토콜 §7)
                    for q in hitl.review_queue(ctx):
                        if q["item"] not in queued and q["kind"] == "detect":
                            self.log("item_created", q["item"], kind="detect", adr=q["adr"], run=res["id"])
                res.update(self._summarize_detect(rep, feed_dir=retry_dir) if flow == "detect" else self._summarize_revisit(rep))
                if not login_fail:  # 못 다룬 항목 — 정기 실행이 RETRY_AFTER 뒤 그것만 다시 돈다 (scheduling.retry_due)
                    if flow == "detect":  # 거르기 · 되살리기 · 초안이 모델 오류로 끝난 소식
                        furls = sorted({u for f in (rep.get("draft_failed") or []) + (rep.get("stage_failed") or []) for u in f.get("source_urls") or []})
                        if furls:
                            res["failed_urls"] = furls
                    else:  # 판정이 모델 오류로 끝난 조건 (R1대로 undetermined로 기록됐다 — 다시 판정하면 덮는다)
                        fconds = sorted({f"{e['adr']}:{e['condition_id']}" for e in failed if e.get("adr") and e.get("condition_id")})
                        if fconds:
                            res["failed_conds"] = fconds
                if flow == "detect" and self.review_pr:
                    res["summary"] += self._open_prs()
                main_view = self._compare_view(flow, rep, res)
                res["summary"] = notes + res["summary"]
                if login_fail:
                    why = CODEX_LOGIN_REQUIRED_SUMMARY if self.engine == "codex-cli" else LOGIN_REQUIRED_SUMMARY
                    res.update(ok=False, error=CODEX_LOGIN_REQUIRED_ERROR if self.engine == "codex-cli" else LOGIN_REQUIRED_ERROR, hold="login", alerts=[],
                               summary=notes + [why] + (["재검토 기록 칸은 쓰지 않았다 — 커밋 · 알림 없음"] if flow == "revisit" else []))
                else:
                    if flow == "revisit" and self.mode == "real":  # 충족 알림은 ADR에 쓰기 전에 이미 Inbox로 갔다 (_before_apply)
                        res["summary"] += [x for x in [self._export_record(rep)] if x]
                    if diag.get("p3_errors"):
                        res["summary"].append(f"오류 {len(diag['p3_errors'])}건: " + "; ".join(e.get("kind", "?") for e in diag["p3_errors"]))
                    if rep.get("stage_failed"):
                        res["summary"].append("거르기 · 되살리기가 모델 오류로 끝났다 — 판정하지 못한 소식이 있다. 「버림 · 새 소식 없음」이 아니다")
                    n = len(res.get("failed_urls") or res.get("failed_conds") or [])
                    if n:
                        what = f"못 다룬 소식 {n}건" if flow == "detect" else f"모델 오류로 판정 못 한 조건 {n}개"
                        res["summary"].append(f"{what} — 다시 돌기를 다 썼다. 손으로 {flow}를 다시 돌린다" if (res.get("attempt") or 0) >= scheduling.RETRY_MAX
                                              else f"{what} — 정기 실행이 {scheduling.RETRY_AFTER.seconds // 3600}시간 뒤 그것만 다시 돈다")
            except _NotRun as e:  # 모델을 한 번도 부르지 않았다 — 엔진 검사면 입력 pull · 그림자 준비도 하지 않았다
                res.update(ok=False, error=e.error, summary=e.summary, hold=e.hold)
                why = e.summary[-1]
                if e.hold == "engine" and (trigger == "retry" or (trigger == "schedule" and self._held_this_slot(flow))):
                    return {**res, "skipped": "engine_hold"}  # 칸마다 한 번만 남기고 알린다 — 다음 확인(5분)에 다시 본다
            except Exception as e:  # 실행이 죽어도 앱은 산다 — 기록에 남기고 보인다
                res.update(ok=False, error=f"{type(e).__name__}: {str(e)[:300]}")
            finally:
                if retry_dir:
                    shutil.rmtree(retry_dir, ignore_errors=True)
            if trigger in ("schedule", "retry"):
                note = self._notify_line(res, why)
                if note:
                    res["notify"] = note
            res["usage"] = self._usage(ctx)  # 죽은 실행도 그때까지 부른 만큼 (HYO-98)
            self.store.append_run(res)
            self.log("run", res["id"], flow=flow, trigger=trigger, ok=res["ok"], drafts=len(res["drafts"]), alerts=len(res["alerts"]), excluded=len(res["excluded"]),
                     usage=res["usage"])
        if shadow is not None:  # 잠금 밖에서 — 그림자가 분 단위로 돌아도 화면·다음 실행을 막지 않는다
            args = (flow, shadow, res, main_view)
            if self.shadow_async:
                t = threading.Thread(target=self._shadow_run, args=args, name=f"radar-shadow-{flow}", daemon=True)
                self.shadow_threads.append(t)
                t.start()
            else:
                self._shadow_run(*args)
        if skill_sh is not None:  # 제품 실행이 끝난 뒤 — 결과(ok든 아니든)와 무관하게 한 번
            if self.skill_shadow_async:
                t = threading.Thread(target=self._skill_shadow_run, args=(skill_sh, res), name="radar-skill-shadow", daemon=True)
                self.skill_shadow_threads.append(t)
                t.start()
            else:
                self._skill_shadow_run(skill_sh, res)
        return res

    # ── API 그림자 (HYO-99 3단계) ───────────────────────────────────
    # 같은 입력(실행 직전 ADR 사본 + 같은 detect 입력)을 API 엔진으로 한 번 더 — Inbox·알림·실행 기록·ADR repo에는 아무것도 안 쓴다.
    # 두 엔진의 결과를 나란히 <data>/shadow.jsonl에 한 줄. 실패해도 주 실행에는 영향이 없다.

    def _input_dir(self, flow):
        return (self.revisit_dir if flow == "revisit" else None) or self.snapshot_dir

    def _revisit_corpus(self, env):
        """revisit에 코퍼스 검색(radar.py snapshot search · grep, HYO-201)을 잇는다 (HYO-263) — env의 RADAR_CORPUS를 정하고 실행 요약 한 줄을 돌려준다.
        기본은 입력 주까지의 얼린 주 전부, RADAR_REVISIT_CORPUS_WEEKS로 끄거나(0) 줄인다(N). 꺼지거나 못 찾아도 실행은 그대로 돌고 이유가 요약에 남는다."""
        env.pop("RADAR_CORPUS", None)  # 밖에서 물려받은 값은 쓰지 않는다 — 이 실행의 입력 주에 맞춘 것만
        try:
            paths, line = corpus.select(env.get("RADAR_SNAPSHOT_DIR"), os.environ.get(corpus.WEEKS_ENV))
        except Exception as e:  # noqa: BLE001 — 검색이 안 켜졌다고 재검토가 죽으면 안 된다
            paths, line = [], f"코퍼스 검색 꺼짐 — 고르다 실패 ({type(e).__name__})"
        if paths:
            env["RADAR_CORPUS"] = os.pathsep.join(paths)
        return line

    def _shadow_prepare(self, run_id, snapshot, corpus_paths=None):
        d = os.path.join(self.data_dir, "shadow", re.sub(r"[^0-9A-Za-z-]", "", run_id))
        try:
            shutil.rmtree(d, ignore_errors=True)
            adr_dir, targets = copy_adr(self.real_info["adr_repo"], os.path.join(d, "adr"))
        except (OSError, ValueError) as e:
            return {"dir": d, "error": f"ADR 사본을 못 떴다: {type(e).__name__}: {e}"}
        return {"dir": d, "adr_dir": adr_dir, "targets": targets, "snapshot": snapshot, "corpus": corpus_paths}

    def _shadow_chat(self, flow):
        if self.shadow_factory is not None:
            return self.shadow_factory(flow)
        if not self._api_key():
            return None
        from radar import models
        return models.make_anthropic()

    def _compare_view(self, flow, rep, summ):
        """엔진 비교에 쓸 모양 — 같은 칸을 두 엔진에서 뽑는다."""
        if flow == "detect":
            return {"candidates": sorted(c.get("technology") or "" for c in rep.get("candidates") or []),
                    "drafts": [{"technology": d["technology"], "title": d["title"], "validate_errors": len(d["validate_errors"])} for d in summ["drafts"]],
                    "excluded": [{"url": e["url"], "reason": e["reason"]} for e in summ["excluded"]]}
        return {"results": [{"adr": r.get("adr"), "condition": r.get("condition_id"), "result": r.get("result"), "changed": bool(r.get("changed"))}
                            for r in rep.get("results") or []],
                "alerts": [{"adr": a["adr"], "condition": a["condition"]} for a in summ["alerts"]]}

    def _shadow_run(self, flow, sh, main, main_view):
        rec = {"id": main["id"], "flow": flow, "at": main["at"], "trigger": main["trigger"], "input": os.path.basename(sh.get("snapshot") or "") or None,
               "main": {"engine": self.engine, "ok": main["ok"], "error": main["error"], "usage": main.get("usage"), **(main_view or {})}}
        c = None
        try:
            if sh.get("error"):
                raise RuntimeError(sh["error"])
            chat = self._shadow_chat(flow)
            if chat is None:
                rec["shadow"] = {"engine": "api", "ok": False, "skipped": "no_key", "error": ".env에 ANTHROPIC_API_KEY가 없다"}
            else:
                env = self.env(export=False)
                env.update(RADAR_ADR_DIR=sh["adr_dir"], RADAR_TARGETS=sh["targets"], RADAR_SNAPSHOT_DIR=sh["snapshot"],
                           RADAR_SERVED_LOG=os.path.join(sh["dir"], "served.log"))
                if flow == "revisit":  # 주 실행과 같은 코퍼스를 본다 (꺼졌으면 그림자도 꺼진 채) — 물려받은 값은 쓰지 않는다
                    env.pop("RADAR_CORPUS", None)
                    if sh.get("corpus"):
                        env["RADAR_CORPUS"] = sh["corpus"]
                c = Ctx.from_env(env, radar_py=self.radar_py)
                c.now = main["at"]
                rep, _diag = asyncio.run((detect if flow == "detect" else revisit)(c, chat, c.now, REAL_MODEL))
                summ = self._summarize_detect(rep, adr_dir=sh["adr_dir"]) if flow == "detect" else self._summarize_revisit(rep)
                rec["shadow"] = {"engine": "api", "model": REAL_MODEL, "ok": True, "error": None, "usage": self._usage(c),
                                 **self._compare_view(flow, rep, summ)}
        except Exception as e:  # 그림자가 죽어도 주 실행·앱은 산다
            rec["shadow"] = {"engine": "api", "ok": False, "error": f"{type(e).__name__}: {str(e)[:300]}", "usage": self._usage(c) if c else None}
        finally:
            shutil.rmtree(sh["dir"], ignore_errors=True)
        with self._shadow_lock, open(os.path.join(self.data_dir, SHADOW_FILE), "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return rec

    # ── 스킬 그림자 (HYO-166, 비교 프로토콜 §7 「같은 순간 짝」) ─────────────────────
    # 정기 detect 직후 같은 기기에서 skill@v1 detect를 라이브 모드(웹 검색) · 구독 claude -p로 한 번 (pipeline.skill_line — 합집합 스킬 줄과 같은 실행기).
    # PR · issue · 알림 · Inbox · events.jsonl · runs.jsonl에 아무것도 쓰지 않는다. 출력은 <data>/shadow-skill/<주>/에만, 11/22까지 봉인 —
    # 화면 · API에 내지 않는다. 주마다 한 번(k=1). 실패해도 제품 실행은 그대로 — 이유만 index.jsonl에.

    def _skill_shadow_on(self):
        return self.skill_shadow and dt.date.today().isoformat() <= self.skill_shadow_until

    def _skill_shadow_prepare(self, week):
        """주 폴더를 만들고 제품이 읽을 ADR을 먼저 떠 둔다. 그 주에 이미 돌았으면 None (k=1)."""
        if not week or not WEEK_NAME.match(week):
            return None
        d = os.path.join(self.data_dir, SKILL_SHADOW_DIR, week)
        if os.path.exists(d):
            self._skill_shadow_note_unfinished(week, d)
            return None
        try:
            os.makedirs(d)
            adr_dir, targets = copy_adr(self.real_info["adr_repo"], os.path.join(d, "adr"))
        except (OSError, ValueError) as e:
            return {"week": week, "dir": d, "error": f"ADR 사본을 못 떴다: {type(e).__name__}: {e}"}
        return {"week": week, "dir": d, "adr_dir": adr_dir, "targets": targets}

    def _skill_shadow_index(self):
        p = os.path.join(self.data_dir, SKILL_SHADOW_DIR, SKILL_SHADOW_INDEX)
        try:
            return [json.loads(x) for x in open(p, encoding="utf-8") if x.strip()]
        except (OSError, ValueError):
            return []

    def _skill_shadow_note_unfinished(self, week, d):
        """주 폴더는 있는데 끝 기록(meta.json · index 줄)이 없다 = 지난 실행이 도중에 끊겼다(앱 종료 — 데몬 스레드). k=1이라 다시 돌리지 않고,
        그 주 짝이 조용히 사라지지 않게 실패로 한 번 남긴다 (리뷰 11/4)."""
        if any(t.is_alive() for t in self.skill_shadow_threads) or os.path.exists(os.path.join(d, "meta.json")):
            return
        if any(r.get("week") == week for r in self._skill_shadow_index()):
            return
        rec = {"week": week, "run": None, "main_ok": None, "at": now_iso(), "ok": False,
               "error": "지난 그림자 실행이 끝나지 못했다 (앱 종료 등) — 이 주는 다시 돌리지 않는다 (k=1)"}
        try:
            with self._shadow_lock, open(os.path.join(self.data_dir, SKILL_SHADOW_DIR, SKILL_SHADOW_INDEX), "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def _skill_shadow_run(self, sh, main):
        rec = {"week": sh["week"], "run": main["id"], "main_ok": main["ok"], "at": now_iso()}
        try:
            bin_ = self._claude_bin()
            if sh.get("error"):
                meta = {"ok": False, "error": sh["error"]}
            elif not bin_:
                meta = {"ok": False, "error": "claude CLI를 못 찾았다"}
            else:
                meta = skill_line.run_detect(sh["dir"], adr_dir=sh["adr_dir"], targets=sh["targets"], now=now_iso(), claude_bin=bin_,
                                             ref=self.skill_shadow_ref)
            rec.update(ok=meta["ok"], error=meta.get("error"), wall_s=meta.get("wall_s"), skill_commit=meta.get("skill_commit"))
        except Exception as e:  # 그림자가 죽어도 주 실행 · 앱은 산다
            rec.update(ok=False, error=f"{type(e).__name__}: {str(e)[:300]}")
        try:
            with self._shadow_lock, open(os.path.join(self.data_dir, SKILL_SHADOW_DIR, SKILL_SHADOW_INDEX), "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except OSError:
            pass
        return rec

    def _input_age_hours(self):
        """detect 입력을 만든 지 몇 시간 — 관문 판정 기준(basis.json)의 made_at, 없으면(예전 입력) radar-snapshots에 커밋된 시각. 모르면 None."""
        made = (basis.load(os.path.join(self.snapshot_dir, basis.BASIS)) or {}).get("made_at")
        if not made:
            made = _git(self.snapshot_repo, "log", "-1", "--format=%cI", "--", os.path.join(self.snapshot_dir, "feed.json"))
        try:
            return (dt.datetime.now().astimezone() - dt.datetime.fromisoformat(made)).total_seconds() / 3600
        except (TypeError, ValueError):
            return None

    def _basis_now(self):
        """detect 직전 — 대상 레포를 원격 HEAD로 맞춰 지금 기준을 만든다 (HYO-162). product detect가 입력의 관문 기준과 대조한다 → 요약 줄."""
        self.basis_now = None
        try:
            _derived, b = basis.materialize(self.targets, os.path.join(self.data_dir, "targets"))
        except Exception as e:  # 기준을 못 만들어도 detect는 돈다 — 대조만 빠진다
            return [f"지금 기준을 못 만들었다 ({type(e).__name__}: {str(e)[:120]}) — 이미 반영된 릴리스를 거르지 않는다"]
        path = os.path.join(self.data_dir, "targets", "basis-now.json")
        basis.write(b, path)
        self.basis_now = path
        if not os.path.exists(os.path.join(self.snapshot_dir, basis.BASIS)):
            return [basis.summary_line(b) + " · 입력에 관문 기준이 없어(예전 입력) 대조하지 않는다"]
        return [basis.summary_line(b)]

    # ── 실패 처리 (HYO-281) — 칸을 쓰지 않는 기록 · 반쯤 커밋 되돌리기 · 초안 실패 다시 돌기 · 알림 한 줄 ──────────

    def retry_failed(self, rec):
        """정기 실행(scheduling.retry_due)이 부른다 — rec이 못 다룬 항목만 다시 돈다 (detect: 소식 failed_urls · revisit: 조건 failed_conds)."""
        return self.run(rec["flow"], trigger="retry", retry_of=rec)

    def _before_apply(self, d, p3, at):
        """revisit이 ADR에 쓰기 직전 (write-ahead, HYO-281) — 충족 알림을 Inbox에 먼저 남긴다. 그 뒤 앱이 멈춰도 ADR만 「충족을 알았다
        (last_determined: met)」로 바뀌고 알림이 사라지는 일이 없다(다음 실행은 R4로 다시 알리지 않는다). 같은 (ADR, 조건)의 열린 알림은 하나로 묶인다.
        판정이 로그인 오류로 끝났으면(HYO-278) 쓰지 않는다(False) — 실패로 기록할 실행이 「확인함」을 남기지 않게."""
        if any(e.get("kind") == "model_error" and engines.is_login_error(e.get("message")) for e in p3 or []):
            return False
        self._record_alerts(self._summarize_revisit(d)["alerts"], at)  # 충족 알림은 Inbox로 (화면 설계 ③)
        return True

    def _flush_records(self):
        """실사용 실행 전 — 지난 revisit이 쓰고 커밋하지 못한 기록 칸을 정리한다 (HYO-281) → 요약 줄.
        커밋 전에 앱이 꺼졌거나 기록 커밋이 막혔으면(오프라인 · push 거부) 작업 사본에 남는다. 그대로 두면 원격이 같은 파일을 바꿨을 때
        fast-forward가 막혀 승인 내보내기까지 멈춘다. 기록 칸만 바뀐 파일이면 커밋을 다시 해 보고, 그래도 막히면 버린다 — 기계가 쓴 칸이라
        다음 revisit이 다시 쓰고, 충족 알림은 쓰기 전에 이미 남겼다(_before_apply). 기록 칸 밖이 바뀐 파일(사람의 수정)은 건드리지 않는다."""
        root = self.real_info["adr_repo"]
        names = _git(root, "diff", "--name-only", "--diff-filter=M", "HEAD", "--", "docs/adr")
        rec = []
        for rel in (names or "").splitlines():
            if not rel.endswith(".md"):
                continue
            head = subprocess.run(["git", "show", f"HEAD:{rel}"], cwd=root, capture_output=True, text=True, encoding="utf-8")
            try:
                work = open(os.path.join(root, *rel.split("/")), encoding="utf-8").read()
            except OSError:
                continue
            if head.returncode == 0 and not hitl.record_only_errors(head.stdout, work):
                rec.append(rel)
        if not rec:
            return []
        ids = sorted(os.path.basename(x)[:4] for x in rec)
        r = hitl.export_record(self.ctx(), [os.path.join(root, *x.split("/")) for x in rec], f"radar revisit: 지난 실행이 남긴 revisit_last_checked — ADR {', '.join(ids)}")
        self.log("revisit_record", None, state=r["state"], adrs=ids, commit=r.get("commit"), reason=r.get("reason"), detail=r.get("detail"), leftover=True)
        if r["state"] == "exported":
            return [f"지난 실행이 남긴 재검토 기록 커밋 {r['commit'][:7]} (ADR {len(ids)}개)"]
        _git(root, "checkout", "--", *rec)
        return [f"지난 실행이 남긴 재검토 기록(ADR {len(ids)}개)을 커밋하지 못해 버렸다 ({r.get('reason')}) — 다음 revisit이 다시 쓴다"]

    def _held_this_slot(self, flow):
        """이번 칸에 이미 엔진 검사로 막힌 기록을 남겼나 — 5분마다 같은 실패 기록 · 알림을 쌓지 않는다."""
        since = scheduling.last_slot(flow, dt.datetime.now().astimezone())
        for r in self.runs(limit=200):
            at = scheduling.run_at(r)
            if r.get("flow") == flow and r.get("hold") == "engine" and at is not None and at >= since:
                return True
        return False

    def _missed_logged(self, week):
        return any(r.get("flow") == "detect" and r.get("hold") == "missed" and r.get("input") == week for r in self.runs(limit=500))

    def _retry_input(self, src, urls):
        """detect 입력 폴더 사본 — feed.json에 실패 후보의 소식만 남긴다 (관문 기준 · gate.json 등 나머지는 그대로)."""
        d = os.path.join(self.tmp, f"retry-{uuid.uuid4().hex[:8]}")
        shutil.copytree(src, d)
        p = os.path.join(d, "feed.json")
        keep = set(urls)
        feed = json.load(open(p, encoding="utf-8"))
        with open(p, "w", encoding="utf-8") as f:
            json.dump([x for x in feed if isinstance(x, dict) and x.get("url") in keep], f, ensure_ascii=False, indent=1)
        return d

    def _notify_line(self, res, why=None):
        """정기 · 다시 돌기 실행이 사람에게 알릴 한 줄 (앱이 OS 알림으로 띄운다) — 없으면 None. why = 칸을 쓰지 않는 실패의 이유 줄.
        실패 · 막힘 · 놓침은 늘, 못 다룬 항목은 다시 돌기를 다 쓴 뒤에만(그 전에는 앱이 알아서 다시 돈다)."""
        if not res["ok"]:
            return (why or f"실행이 멈췄다 — {str(res.get('error') or '?')[:240]}")[:300]
        if (res.get("attempt") or 0) >= scheduling.RETRY_MAX:
            if res.get("failed_urls"):
                return f"끝내 못 다룬 소식 {len(res['failed_urls'])}건(거르기 · 초안 실패) — 실행 기록에서 보고 손으로 detect를 다시 돌린다"
            if res.get("failed_conds"):
                return f"끝내 판정 못 한 조건 {len(res['failed_conds'])}개(모델 오류) — 실행 기록에서 보고 손으로 revisit을 다시 돌린다"
        return None

    def _ran_input(self, week, flow="detect"):
        """이 입력(주차)으로 끝까지 돈 실행이 있나 — detect는 detect 입력, revisit은 재검토 출처 revisit/<주> (HYO-296).
        예전 기록(input 칸 없음)은 요약 줄의 「입력 <주차>」 · 「재검토 출처 <주차>」로 본다."""
        mark = "입력" if flow == "detect" else "재검토 출처"
        return any(r.get("flow") == flow and r.get("ok") and (r.get("input") == week or f"{mark} {week}" in (r.get("summary") or []))
                   for r in self.runs(limit=500))

    def runs(self, limit=50):
        return self.store.runs(limit)

    def _summarize_detect(self, rep, adr_dir=None, feed_dir=None):
        """feed_dir: 이번 실행이 본 입력이 따로 있으면(초안 실패 다시 돌기 — 소식 몇 건만 남긴 사본) 그 건수로 센다 · 깔때기 줄은 뺀다."""
        try:
            feed = json.load(open(os.path.join(feed_dir or self.snapshot_dir, "feed.json"), encoding="utf-8"))
            n_feed = len(feed)
        except (OSError, ValueError):
            feed, n_feed = [], None
        titles = {f.get("url"): f.get("title") for f in feed if isinstance(f, dict)}
        gate = self._gate_why()
        # 버린 소식과 이유 (HYO-97) — 초안 0건이어도 무엇을 보고 왜 버렸는지 남는다. why = 관문이 남긴 이유(수집 스냅숏 입력일 때)
        excluded = [{"url": e.get("url") or "", "title": titles.get(e.get("url")), "reason": e.get("reason") or "",
                     "why": (gate.get(e.get("url")) or {}).get("reason")} for e in rep.get("excluded") or []]
        cands, skipped = rep.get("candidates") or [], rep.get("skipped_existing") or []
        drafts = []
        for c in cands:
            if not c.get("adr"):
                continue
            d = adr_dir or self.adr_dir  # 그림자는 ADR 사본
            f = next(iter(sorted(p for p in os.listdir(d) if p.startswith(c["adr"] + "-"))), None)
            m = _TITLE.search(open(os.path.join(d, f), encoding="utf-8").read()) if f else None
            drafts.append({"adr": c["adr"], "title": m.group(1).strip() if m else c["technology"], "technology": c["technology"],
                           "validate_errors": c.get("validate_errors") or []})
        head = f"소식 {n_feed}건 → " if n_feed is not None else ""
        summary = [x for x in [None if feed_dir else self._funnel_line()] if x]  # 수집 스냅숏에서 만든 입력이면(pipeline.detect_feed) 깔때기 건수 한 줄 (HYO-84)
        summary += [f"{head}후보 {len(cands)}건 · 이미 있는 결정이라 건너뜀 {len(skipped)}건 · 제외 {len(excluded)}건"]
        summary += detect_ops.affected_lines(rep.get("triage"))  # 코드가 고친 affected(자리 설정 · R16 매핑) · 폴더가 없는 대상 repo (HYO-219 · HYO-246) — 숨기지 않는다
        if drafts:
            bad = sum(1 for d in drafts if d["validate_errors"])
            summary.append(f"초안 {len(drafts)}건 작성 (proposed)" + (f" — validate 실패 {bad}건" if bad else ""))
            summary += [x for x in [detect_ops.classify_skipped_line(rep)] if x]  # 분류 파일이 없어 기술 분류 제안을 건너뜀 (HYO-288)
        else:
            summary.append("새 초안 없음")
        return {"summary": summary, "drafts": drafts, "excluded": excluded, "verdicts": _detect_verdicts(rep)}

    def _summarize_revisit(self, rep):
        results = rep.get("results") or []
        by = {(r["adr"], r["condition_id"]): r for r in results}
        conds = {(row["id"], c["id"]): c["condition"] for row in self.decisions() for c in row["revisit"]}
        alerts = [{"adr": a["adr"], "condition": a["condition_id"],
                   "result": (by.get((a["adr"], a["condition_id"])) or {}).get("result", "met"),
                   "message": conds.get((a["adr"], a["condition_id"])) or ""} for a in rep.get("alerts") or []]
        met = sum(1 for r in results if r.get("result") == "met")
        changed = sum(1 for r in results if r.get("changed"))
        summary = [f"ADR {len(rep.get('adrs_checked') or [])}개 · 조건 {len(results)}개 확인",
                   f"조건 충족 {met}건 · 지난번과 달라짐 {changed}건 · 알림 {len(alerts)}건"]
        return {"summary": summary, "alerts": alerts}


_SECTION = re.compile(r"^## (.+)$", re.M)
_WEEK_DIR = re.compile(r"^\d{4}-W\d{2}$")


def _review_pr(export):
    """검토 대기(review)인 항목의 PR — 막힌(blocked) 항목은 PR이 적혀 있어도 None: 앱이 PR로 답하거나 다시 반영하지 않고 사람이 푼다 (HYO-158)."""
    export = export or {}
    return export.get("pr") if export.get("state") == "review" else None


def _local_iso(ts):
    """GitHub 시각(UTC `…Z`) → 이 기기 시간대 ISO — 행동 로그의 다른 줄과 같은 모양. 없으면 None (지금 시각이 들어간다)."""
    if not ts:
        return None
    return dt.datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone().isoformat(timespec="seconds")


def _git(cwd, *args):
    """git 한 번 → 출력(앞뒤 공백 뺌), 실패면 None. 묻지 않는다(GIT_TERMINAL_PROMPT=0) — 인증이 필요하면 실패로 끝난다."""
    try:
        p = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8", timeout=120,
                           env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"})
    except (OSError, subprocess.TimeoutExpired):
        return None
    return p.stdout.strip() if p.returncode == 0 else None


def _same_dir(a, b):
    """같은 폴더인가 — 문자열로 비교하지 않는다. macOS 임시 폴더는 /var → /private/var 링크, Windows는 8.3 짧은 이름(RUNNER~1)이 섞인다."""
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def _overlaps(a, b):
    """한 폴더가 다른 폴더 안(또는 같은 폴더)인가. 링크·짧은 이름을 풀고 비교하고, Windows에서 드라이브가 다르면 안 겹친다."""
    a, b = (os.path.normcase(os.path.realpath(p)) for p in (a, b))
    try:
        return os.path.commonpath([a, b]) in (a, b)
    except ValueError:  # 다른 드라이브 (C: / D:)
        return False


def _detect_verdicts(rep):
    """detect 보고서 → {소식 url: 판정} (HYO-171 — 목록 줄에 되돌려 붙인다). 한 url이 여러 칸에 있으면 앞 칸이 이긴다:
    초안 > 이미 있는 결정 > R10 버림 > 초안 실패 > 거르기 버림(모델 · 이미 반영됨 · 이전에 거부한 소식)."""
    out = {}

    def put(urls, verdict, reason=None, adr=None):
        for u in urls or []:
            if u:
                out.setdefault(u, {"verdict": verdict, "reason": reason, "adr": adr})

    for c in rep.get("candidates") or []:
        if c.get("adr"):
            put(c.get("source_urls"), "draft", adr=c["adr"])
    for s in rep.get("skipped_existing") or []:
        put(s.get("source_urls"), "existing", adr=s.get("adr"))
    for d in rep.get("dropped") or []:
        put(d.get("source_urls"), "dropped", reason=d.get("reason"))
    for f in rep.get("draft_failed") or []:
        put(f.get("source_urls"), "failed", reason=f"{f.get('type')}: {f.get('message')}")
    for f in rep.get("stage_failed") or []:  # 거르기 · 되살리기 모델 오류 — excluded에도 남지만 「버림」이 아니라 「판정 못 함」 (HYO-281)
        put(f.get("source_urls"), "failed", reason=f"{f.get('stage')} {f.get('type')}: {f.get('message')}")
    for e in rep.get("excluded") or []:
        put([e.get("url")], "excluded", reason=e.get("reason") or "")
    return out


def _no_draft_reason(rep, diag):
    """한 건 detect(「확인 필요」 초안 만들기)가 초안을 안 냈을 때 사람에게 보일 이유 한 줄 — 겹침 > R10 > 초안 실패 > 거르기 > 모델 오류."""
    for s in rep.get("skipped_existing") or []:
        return f"이미 있는 결정 ADR {s.get('adr')}과 겹쳐요 (R14)"
    for d in rep.get("dropped") or []:
        return d.get("reason") or "R10"
    for f in rep.get("draft_failed") or []:
        return f"초안 쓰기 실패 — {f.get('type')}: {str(f.get('message') or '')[:200]}"
    for f in rep.get("stage_failed") or []:
        return f"{'거르기' if f.get('stage') == 'triage' else '되살리기'} 실패 — {f.get('type')}: {str(f.get('message') or '')[:200]}"
    for e in rep.get("excluded") or []:
        return f"거르기에서 빠졌어요 — {e.get('reason') or ''}"
    errs = (diag or {}).get("p3_errors") or []
    if errs:
        return "모델 오류 — " + "; ".join(f"{e.get('stage') or e.get('kind')}: {e.get('type') or ''}" for e in errs)
    return "후보가 나오지 않았어요"


def _latest_feed(snapshot_repo):
    """radar-snapshots/detect/<주차>/ 중 feed.json이 있는 가장 새 주차. 없으면 None."""
    return _latest_week_dir(snapshot_repo, DETECT_FEEDS, "feed.json")


def _latest_week_dir(snapshot_repo, sub, mark):
    """radar-snapshots/<sub>/<주차>/ 중 mark 파일이 있는 가장 새 주차. 없으면 None."""
    root = os.path.join(snapshot_repo, sub)
    try:
        weeks = sorted((n for n in os.listdir(root) if _WEEK_DIR.match(n) and os.path.exists(os.path.join(root, n, mark))), reverse=True)
    except OSError:
        return None
    return os.path.join(root, weeks[0]) if weeks else None


def _parse_adr(text):
    """detect 초안 파일 → 편집용 초안(AdrDraft 모양). `ops.render`의 거꾸로 — 못 읽으면 None (화면은 마크다운만 보인다)."""
    fm = _front_matter(text)
    body = re.sub(r"\A---\s*\n.*?\n---\s*\n", "", text, count=1, flags=re.S)
    m = _TITLE.search(body)
    parts = _SECTION.split(body)
    sec = {parts[i].strip(): parts[i + 1].strip("\n") for i in range(1, len(parts) - 1, 2)}
    decision, related = [], []
    for line in (sec.get("Decision Outcome") or "").splitlines():
        if line.startswith("관련 결정: "):
            related = [x.strip() for x in line[len("관련 결정: "):].split(",") if x.strip()]
        else:
            decision.append(line)
    notes = [line[2:] for line in (sec.get("Research Note") or "").splitlines() if line.startswith("- ")]
    rw = [{**{k: None for k in RevisitCondition.model_fields}, **c} if isinstance(c, dict) else c for c in fm.get("revisit_when") or []]  # render가 뺀 null 칸
    d = {"title": m.group(1).strip() if m else "", "technology": fm.get("technology"), "use": fm.get("use"),
         "affected": fm.get("affected") or [], "evidence": fm.get("evidence") or [], "context": (sec.get("Context and Problem Statement") or "").strip(),
         "decision": "\n".join(decision).strip(), "related": related, "research_note": notes, "revisit_when": rw}
    try:
        return AdrDraft.model_validate(d).model_dump(mode="json")
    except Exception:  # noqa: BLE001 — 사람이 손으로 고친 파일 등
        return None


def _front_matter(text):
    m = re.match(r"\A---\s*\n(.*?)\n---\s*\n", text, re.S)
    if not m:
        return {}
    try:
        d = hitl.yaml_load(m.group(1))
    except yaml.YAMLError:
        return {}
    return d if isinstance(d, dict) else {}


def _capture_stubs(scripts=None):
    """대화에서 고를 수 있는 capture 스텁 대본 — 초안이 있는 것 + 같은 결정이 이미 있는 것(Jev, JHS-013: link로 끝난다).
    프로필 대본은 `"link": true`로 같은 결정이 있는 쪽을 표시한다."""
    out = {}
    for cid, sc in (scripts if scripts is not None else stub_scripts.SCRIPT["capture"]).items():
        if cid.startswith("_") or not isinstance(sc, dict):
            continue
        if sc.get("draft") is not None or cid == "JHS-013" or sc.get("link"):
            out[cid] = sc
    return out


def pick_stub(conversation, scripts=None, default=DEFAULT_STUB):
    """스텁 모드에서만 — 대화에 나온 기술·repo·component·용도로 대본을 고른다 → (대본 ID, 기술이 맞았나).
    실제 모델은 대화를 읽고 초안을 쓴다. 스텁은 미리 적은 초안 중 가장 가까운 것을 낼 뿐이다.
    scripts는 프로필의 capture 대본 (없으면 코어 대본)."""
    text = conversation.lower()
    best, score = None, 0
    for cid, sc in sorted(_capture_stubs(scripts).items()):
        m = sc["match"]
        if (m.get("technology") or "").lower() not in text:
            continue
        s = 4 + sum(1 for k in ("repo", "component", "use") if (m.get(k) or "").lower() in text)
        if s > score:
            best, score = cid, s
    return (best, True) if best else (default, False)
