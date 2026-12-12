---
status: adopted
date: 2026-10-20
technology: GPT Astra 6.2
use: 챗봇 답변 모델
affected:
  - {repo: my-chatbot, component: answer-model}
evidence:
  - {url: "astra.example/docs/models", source_type: official_doc}
revisit_when: []
---
# 챗봇 답변 모델은 GPT Astra 6.2를 쓴다

## Context and Problem Statement
my-chatbot의 답변을 만들 모델을 골라야 했다. 몇 가지를 같은 질문 20개로 돌려 보니 GPT Astra 6.2가 답이 가장 안정적이고 값도 감당할 만했다.

## Decision Outcome
채택. `answer-model`은 GPT Astra 6.2를 쓴다. 새 버전이 나오면 같은 질문으로 다시 비교해 본다.

> 예시 데이터 — 스텁 앱 둘러보기용이다. 실제 결정이 아니다.
