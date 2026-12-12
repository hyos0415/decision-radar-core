---
status: rejected
technology: WordPress
use: 블로그 호스팅
affected:
  - {repo: my-blog, component: site}
evidence:
  - {url: "wordpress.example/docs/hosting", source_type: official_doc}
revisit_when:
  - id: c1
    check_type: human
    condition: 글이 100편을 넘어 직접 관리하기 어려워진다
revisit_last_checked:
  - {condition_id: c1, checked_at: "2026-11-20T09:00:00+09:00", result: undetermined, reason: human, evidence_urls: []}
---
# 블로그를 WordPress로 옮기지 않는다

## Context and Problem Statement
my-blog를 직접 만든 사이트 대신 WordPress로 옮길지 따져 봤다. 글이 30편 안팎이라 지금은 관리가 어렵지 않고, 옮기는 수고가 더 크다.

## Decision Outcome
기각. 지금 사이트를 그대로 쓴다. 글이 많아지면 다시 본다.

> 예시 데이터 — 스텁 앱 둘러보기용이다. 실제 결정이 아니다.
