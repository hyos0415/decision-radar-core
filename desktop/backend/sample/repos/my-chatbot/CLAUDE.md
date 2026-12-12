# my-chatbot (예시 프로젝트)

고객 질문에 답하는 챗봇 API. 스텁 앱 둘러보기용으로 지어낸 프로젝트다.

## 스택
- `chat-api`: FastAPI, pydantic
- `answer-model`: GPT Astra 6.2 (API로 호출)

## 의존성 → component
- `fastapi`, `pydantic`, `uvicorn` → chat-api
- `httpx` → answer-model
