"""파이프라인 운영 역할 — 행동 표 (HYO-306 2단계). 제안할 수 있는 행동의 종류와 위험도 · 누가 하나를 **코드가** 정한다 (규율 1).

모델은 `kind`만 고른다. 위험도(A0~A3, constraints.md §3)와 「에이전트(3단계) / 사람」은 이 표에서 붙는다 — 모델이 쓰지 않고, 쓰면 검사가 형식에서 걸린다.
`who`
  agent_stage3  3단계(실행)에서 정책이 허락하면 에이전트가 사람 승인 없이 한다 — 2단계에서는 제안일 뿐이다
  human         사람이 한다 — 3단계에서도 에이전트에게 맡기지 않는다 (판단이 사람 몫이거나 A3)
표에 없는 kind는 검사(check_proposals)에서 실패한다. 새 행동은 이 표에 먼저 올리고 사람이 diff를 본다.
"""

ACTIONS = {
    # A0 — 아무것도 바꾸지 않는다
    "observe": {"risk": "A0", "who": "human", "desc": "더 지켜본다 — 다음 주 같은 깃발이 서는지 본다"},
    "check_manually": {"risk": "A0", "who": "human", "desc": "사람이 직접 열어 본다 (증거로 판단할 수 없을 때)"},
    # A1 — 되돌릴 수 있고 나만 본다
    "reinstall_app": {"risk": "A1", "who": "agent_stage3", "desc": "설치본 앱을 다시 묶어 설치한다 (코드 변경 없음)"},
    # A2 — 되돌릴 수 있는 변경 (PR · 이슈 · 다시 돌리기)
    "rerun_step": {"risk": "A2", "who": "agent_stage3", "desc": "실패한 사슬 단계 · 앱 실행을 다시 돌린다"},
    "open_issue": {"risk": "A2", "who": "agent_stage3", "desc": "Linear · GitHub 이슈를 연다"},
    "fix_pr": {"risk": "A2", "who": "agent_stage3", "desc": "코드 · 설정을 고치는 PR을 연다 (merge는 사람)"},
    "slots_pr": {"risk": "A2", "who": "agent_stage3", "desc": "ADR repo radar-slots.yaml · radar-technologies.yaml 고치는 PR을 연다 (merge는 사람)"},
    "retire_source": {"risk": "A2", "who": "human", "desc": "출처를 감시에서 뺀다 — PR 자체는 A2지만 뺄지는 사람이 정한다"},
    "reject_draft": {"risk": "A2", "who": "human", "desc": "detect 초안을 기각한다 — 채택 · 기각은 사람의 몫이다"},
    # A3 — 되돌릴 수 없거나 밖으로 나간다
    "merge": {"risk": "A3", "who": "human", "desc": "PR을 merge한다"},
    "delete": {"risk": "A3", "who": "human", "desc": "파일 · 브랜치 · 기록을 지운다"},
    "rotate_key": {"risk": "A3", "who": "human", "desc": "키 · 토큰을 바꾼다 (D3)"},
    # 찾기 세션(roles/ops-lookup.yaml)이 낸 사실의 기록 제안 — 진단이 고르는 열거에는 없다(FACT_KINDS). 코드가 통과한 사실마다 만든다
    "record_fact": {"risk": "A2", "who": "agent_stage3", "desc": "찾은 사실(출처 · 확인일 · 유효 기간)을 사실 저장소에 기록하는 PR을 연다 (merge는 사람)"},
}
FACT_KINDS = ("record_fact",)   # 진단(diagnoses[].proposed)에서는 못 고른다 — 스키마 열거에도 없고 check_proposals가 거른다

WHO_LABEL = {"agent_stage3": "에이전트(3단계)", "human": "사람"}

# detect 초안 사전 분류의 이유 목록 — 코드가 정한다. 고르는 것은 모델, 맞는지는 인용(reasons)이 말한다
TRIAGE_RULES = {
    "none": "해당 없음 (keep)",
    "prerelease": "알파 · 베타 · rc 등 프리릴리스",
    "gpu_only": "CUDA · GPU 전용이라 실행 기기(M1 · CUDA 없음)에서 못 돈다",
    "not_on_subscription": "Claude Pro 구독 안에서 못 쓰는 모델 (radar-slots.yaml prefer)",
    "duplicate": "이미 있는 결정 · 같은 실행의 다른 초안과 겹친다",
    "same_family_bigger": "이미 올라온 같은 계열의 더 큰 모델",
    "wrong_fact": "초안이 쓴 사실(라이선스 · 우리 버전 · 우리 스택)이 우리 쪽 사실과 어긋난다",
    # 2026-12-11 추가 — 연습 주(W47 · W48) 사람 사유에서 (W48 판단 20건 중 8건이 other였다). W49 · W50 사유는 근거로 쓰지 않았다(시험 주)
    "paid_api": "구독 밖 종량제 API로만 쓰는 모델 · 서비스 — 자리 조건 prefer(구독)와 어긋난다 (Claude 아닌 회사 API 포함)",
    "runtime_fit": "그 자리의 실행 환경에서 도는지 안 보인다 — 온디바이스는 llama.cpp(GGUF) · 폰 NPU 추론, 로컬은 M1(mps · cpu). CUDA 전용은 gpu_only",
    "slot_mismatch": "자리 조건(radar-slots.yaml 역할 · kinds · lang)과 모델 종류(pipeline_tag) · 언어가 안 맞는다",
    "unclear_use": "초안이 어느 레포의 어느 자리 · 구성 요소에 쓰는지 대지 못한다",
    "not_used": "우리 스택 · 자리에 없는 것의 변경 · 은퇴 알림",
    "other": "그 밖",
}
# 코드가 정하는 이유 — 모델 판단보다 먼저다 (규율 1). 증거 묶음(evidence.items.<id>.code_rule)에 적히고 통과한 출력을 코드가 덮어쓴다
CODE_RULES = ("prerelease",)
# 기각 이유가 아니라 「사람이 정할 것」인 것 — 모델이 이 이유를 고르면 코드가 판단 불가(unsure)로 두고 알림 문구를 붙인다 (2026-12-11 사용자)
NOTICE_RULES = {"paid_api": "결제 판단 필요 — 구독 밖 종량제다. 지금 결제해서 써 볼지는 사람이 정한다"}
# check_failed — **코드만** 붙인다(항목 단위 검사, HYO-306 #518): 한 초안의 근거 인용이 검사에 걸리면 그 항목만 unsure · check_failed로 내리고 나머지는 살린다.
# 모델이 낸 출력에 check_failed가 있으면 구조 오류(전체 실패) — 스키마 열거(TRIAGE_RULES)에도 없다. 그래서 TRIAGE_RULES는 모델이 고르는 목록이고, 표시 · 읽기는 ALL_RULES를 쓴다
CHECK_FAILED = "check_failed"
ALL_RULES = {**TRIAGE_RULES, CHECK_FAILED: "근거 인용이 검사에 걸려 내렸다 — 사람이 직접 본다 (코드가 붙인 값)"}
SUGGESTIONS = ("keep", "reject_candidate", "unsure")
CONFIDENCE = ("높음", "중간", "낮음")


def risk_of(kind):
    return ACTIONS[kind]["risk"]


def who_label(kind):
    return WHO_LABEL[ACTIONS[kind]["who"]]
