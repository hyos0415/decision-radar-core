---
status: hold
date: 2026-11-12
technology: Pebble 3
use: 챗봇 답변을 로컬 모델로
affected:
  - {repo: my-chatbot, component: answer-model}
evidence:
  - {url: "pebble.example/releases", source_type: release_note}
revisit_when:
  - id: c1
    check_type: web
    condition: 4비트 양자화판이 공식 배포된다 (pre-release 제외)
    source_hint: pebble.example/releases
  - id: c2
    check_type: human
    condition: 답변 품질이 지금 쓰는 모델과 비슷하다고 느낀다
revisit_last_checked:
  - {condition_id: c1, checked_at: "2026-11-20T09:00:00+09:00", result: not_met, reason: null, evidence_urls: [pebble.example/releases]}
  - {condition_id: c2, checked_at: "2026-11-20T09:00:00+09:00", result: undetermined, reason: human, evidence_urls: []}
---
# 챗봇 답변을 내 노트북의 Pebble 3 모델로 바꿀지

## Context and Problem Statement
API 요금을 줄이려고 Pebble 3를 내 노트북에서 돌려 답변을 만들 수 있는지 봤다. 지금 배포된 가중치는 너무 커서 노트북 메모리에 들어가지 않는다.

## Decision Outcome
보류. 4비트 양자화판이 나오면 다시 본다.

> 예시 데이터 — 스텁 앱 둘러보기용이다. 실제 결정이 아니다.
