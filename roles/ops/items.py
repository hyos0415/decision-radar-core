"""항목 단위 검사의 공통 부품 (HYO-306 #518, 설계 docs/design/role-ops.md §11.7). 코드 — 모델 없음.

검사 오류를 둘로 나눈다.
  - **항목 오류** (`ItemErr`) — 한 항목에 갇힌 오류(근거 인용이 짧다 · 그 파일에 없다 · 사실의 인용이 저장 원문에 없다 · 유효 기간 밖 …). 그 항목만 내리고 나머지는 살린다
  - **구조 · 안전 오류** (그냥 글) — 형식 · 칸 · 열거값 · 개수 상한 · 증거에 없는 id · D2 · lookups 검사 · 판단이 애매한 것. 지금처럼 출력 전체를 버린다
`ItemErr`는 `str`의 하위 클래스라 기존 코드가 오류 목록을 글로 다루는 데 영향이 없다 — `check()`는 두 종류를 합쳐 돌려주고(엄격 보기), `check_items()`가 둘로 나눈다.
"""


class ItemErr(str):
    """항목 오류 한 건. `key`가 어느 항목인지 가른다 — 예 ("triage", 3) · ("action", 0, 1) · ("fact", 2)."""

    def __new__(cls, msg, key):
        o = super().__new__(cls, msg)
        o.key = tuple(key)
        return o


def split(errs):
    """오류 목록 → (구조 · 안전 오류 [글], 항목 오류 {key: [글]}). 항목 오류가 없으면 두 번째는 빈 dict."""
    fatal, items = [], {}
    for e in errs:
        if isinstance(e, ItemErr):
            items.setdefault(e.key, []).append(str(e))
        else:
            fatal.append(str(e))
    return fatal, items


def header(info):
    """result의 item_errors → 머리 출력 한 줄."""
    d, x = len(info.get("downgraded") or []), len(info.get("dropped") or [])
    return f"항목 오류 {d + x}건 — 그 항목만 내림 (초안 unsure · check_failed로 {d} · 제안 · 사실 뺌 {x})"
