---
status: adopted
date: 2026-11-05
technology: SQLite
use: 블로그 글 저장소
affected:
  - {repo: my-blog, component: content}
evidence:
  - {url: "sqlite.example/whentouse", source_type: official_doc}
revisit_when: []
---
# 블로그 글은 SQLite 파일에 저장한다

## Context and Problem Statement
my-blog의 글과 댓글을 어디에 둘지 정해야 했다. 방문자가 적고 서버도 한 대라 별도 데이터베이스 서버는 과하다.

## Decision Outcome
채택. 글은 SQLite 파일 하나에 저장한다. 파일을 복사하면 백업이 끝난다.

> 예시 데이터 — 스텁 앱 둘러보기용이다. 실제 결정이 아니다.
