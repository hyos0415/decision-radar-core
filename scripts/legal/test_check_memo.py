"""check_memo가 잡아야 할 것을 잡는지 (규율 3) — 정상 1 + 변이 5. 오프라인, 픽스처는 여기서 만든다.

python scripts/legal/test_check_memo.py
"""
import copy
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from check_memo import check  # noqa: E402

# 원문 조각 — 개인정보 보호법 제23조제1항제1호(국가법령정보 DRF, 시행 2026-09-11)에서 그대로
SOURCE = """# 개인정보 보호법 (시행 20260911)
제23조(민감정보의 처리 제한)
1. 정보주체에게 제15조제2항 각 호 또는 제17조제2항 각 호의 사항을 알리고 다른 개인정보의
처리에 대한 동의와 별도로 동의를 받은 경우
"""
PROFILE = """# 사실 프로필 — 시험용
## 구현 사실
- 받는 건강 정보: 증상 문장
- 국외 이전 — 모델: 아시아 리전
"""
GOOD = {
    "subject": "시험",
    "issues": [{
        "id": "I1",
        "title": "건강 정보 처리의 별도 동의",
        # 원문은 「개인정보의」 뒤에서 줄이 바뀐다 — 공백 · 줄바꿈은 무시해야 한다
        "clauses": [{"source": "pipa.txt", "locator": "제23조제1항제1호",
                     "quote": "다른 개인정보의 처리에 대한 동의와 별도로 동의를 받은 경우"}],
        "facts": [{"fact": "증상 문장을 받는다", "from": "받는 건강 정보"}],
        "deciding_questions": ["식별할 수 없는 정보인가"],
        "low_cost_actions": ["별도 동의 문구"],
        "expert_needed_when": ["앱 배포"],
        "official_channel": None,
        "confidence": "중간",
    }],
    "not_covered": [],
}


def run(memo):
    d = tempfile.mkdtemp()
    try:
        os.mkdir(os.path.join(d, "sources"))
        open(os.path.join(d, "sources", "pipa.txt"), "w", encoding="utf-8").write(SOURCE)
        open(os.path.join(d, "fact-profile.md"), "w", encoding="utf-8").write(PROFILE)
        json.dump(memo, open(os.path.join(d, "memo.json"), "w", encoding="utf-8"), ensure_ascii=False)
        return check(d)
    finally:
        shutil.rmtree(d)


def mutate(fn):
    m = copy.deepcopy(GOOD)
    fn(m["issues"][0])
    return m


CASES = {
    "정상": (GOOD, False),
    "지어낸 인용": (mutate(lambda i: i["clauses"][0].update(quote="건강정보는 동의 없이 처리할 수 있다")), True),
    "결론 어휘": (mutate(lambda i: i.update(title="별도 동의가 없어 위법이다")), True),
    "없는 출처": (mutate(lambda i: i["clauses"][0].update(source="gdpr.txt")), True),
    "없는 사실 칸": (mutate(lambda i: i["facts"][0].update(**{"from": "서버 로그"})), True),
    # 부분 일치였을 때는 통과하던 것 — 「국외 이전」은 칸 이름의 일부일 뿐 칸이 아니다
    "칸 이름 일부": (mutate(lambda i: i["facts"][0].update(**{"from": "국외 이전"})), True),
}


def main():
    bad = 0
    for name, (memo, should_fail) in CASES.items():
        errs = run(memo)
        ok = bool(errs) == should_fail
        bad += not ok
        print("ok " if ok else "BAD", name, errs[:1])
    print(f"{len(CASES) - bad}/{len(CASES)}")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
