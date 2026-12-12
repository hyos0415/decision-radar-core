---
status: adopted
date: 2026-10-02
technology: FastAPI
use: 챗봇 API 서버
affected:
  - {repo: my-chatbot, component: chat-api}
evidence:
  - {url: "fastapi.example/docs", source_type: official_doc}
revisit_when: []
---
# 챗봇 API 서버는 FastAPI로 만든다

## Context and Problem Statement
my-chatbot이 사용자 질문을 받아 답을 돌려주는 API 서버가 필요했다. 직접 만들어 본 경험이 있고, 입력 검증을 타입으로 적을 수 있는 쪽이 낫다고 봤다.

## Decision Outcome
채택. FastAPI로 `chat-api`를 만든다.

> 예시 데이터 — 스텁 앱 둘러보기용이다. 실제 결정이 아니다.
