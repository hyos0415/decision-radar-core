"""모델에게 주는 도구 — common/ops 본체를 loop.Tool로 감싸기만 한다 (처음엔 LangChain @tool이었다 — ADR 0030, HYO-220).

도구는 ToolEnv로 실행 정보(ctx · 지금까지의 대화 · capture 재개의 config)를 받는다.
모델에게 주는 도구에 status를 바꾸는 것은 없다 (R8): 쓰기는 propose_adr(승인 뒤 proposed 초안) 하나뿐이고,
detect는 이 도구도 모델에게 주지 않는다 — 초안 파일은 흐름의 write 단계(코드)가 쓴다.

revisit 판정·capture의 열기·검색은 가드를 씌운 판(guarded)을 준다 (HYO-137): 이 에이전트가 본 글(조건·대화·도구 결과)에 나온 URL만 열고,
열기·검색을 합쳐 LOOKUP_BUDGET회를 넘기면 도구가 거절한다. 403·없음에서 질의만 바꿔 다시 찾거나 URL을 지어내다
턴 상한에 걸리던 것(P3)을 프롬프트가 아니라 도구에서 끊는다 (규율 1). 판정마다 상태를 따로 두지 않고 대화(conv)에서 센다.
HYO-263: 열기는 긴 본문을 나눠 준다(pages.py) — 이미 연 URL에 offset · find를 주는 이어 읽기는 열기·검색과 따로 PAGE_BUDGET회. 코퍼스가 켜진
revisit에는 corpus_grep도 준다(열기·검색 예산에 든다, revisit_tools).

revisit 판정의 파일 읽기(read_repo_file — 파일 · 폴더 목록)도 READ_BUDGET회를 넘기면 도구가 거절한다 (HYO-262): 모델이 모르는 턴 상한에
걸려 답이 통째로 버려지던 것(파일 이름을 추측하며 14~17번)을 실행 중에 알린다. 예산 둘 + 거절 여유가 ops.REVISIT_MAX_TURNS 안이어야 한다.

입력 스키마는 LangChain이 보내던 것과 같은 모양이다(속성 · required · type, 제목 없음). propose_adr만 중첩 안의 제목 몇 개가 빠졌다.
"""

import copy
import json
import re

from common import ops
from common.schemas import AdrDraft

from . import hitl, pages, repofile
from .loop import Tool


def params(*names):
    """문자열 입력 칸들 → 입력 JSON 스키마 (모두 필수)."""
    return {"properties": {n: {"type": "string"} for n in names}, "required": list(names), "type": "object"}


def model_params(**fields):
    """pydantic 모델 입력 칸 → $ref를 풀어 넣고 제목(title 키워드)을 뺀 입력 스키마. 속성 이름이 title인 칸은 그대로 둔다."""
    props, defs = {}, {}
    for name, model in fields.items():
        s = model.model_json_schema()
        defs.update(s.pop("$defs", {}))
        props[name] = s

    def walk(x, in_props=False):
        if isinstance(x, dict):
            if "$ref" in x:
                return walk(copy.deepcopy(defs[x["$ref"].split("/")[-1]]))
            return {k: walk(v, k == "properties") for k, v in x.items()
                    if in_props or not (k == "title" and isinstance(v, str))}
        if isinstance(x, list):
            return [walk(v) for v in x]
        return x
    return {"properties": walk(props, True), "required": list(fields), "type": "object"}


# 긴 본문은 나눠 준다 (HYO-263, pages.py) — 구독 CLI가 큰 결과를 파일로만 남겨 모델이 못 읽던 것(11/30 ADR 0006 · 0029)
FETCH_PARAMS = {"properties": {"url": {"type": "string"}, "offset": {"type": "integer"}, "find": {"type": "string"}}, "required": ["url"], "type": "object"}
PAGE_DOC = (" 긴 본문은 나눠서 준다 — 결과에 next_offset이 있으면 offset에 그 값을 줘 이어 읽고, find에 글을 주면 그 글(글자 그대로 · 대소문자 무시)이 처음 나오는 곳부터 준다."
            " 일부만 읽고 '없다'고 판단하지 않는다.")
DOCS = {**ops.DOCS, "snapshot_fetch": ops.DOCS["snapshot_fetch"] + PAGE_DOC}   # 도구 설명 — 두 엔진이 같은 글자로 보인다

snapshot_fetch = Tool("snapshot_fetch", DOCS["snapshot_fetch"], FETCH_PARAMS,
                      lambda env, url, offset=0, find="": pages.fetch(env.ctx, url, offset, find))
snapshot_search = Tool("snapshot_search", DOCS["snapshot_search"], params("query"), lambda env, query: pages.search(env.ctx, query))
corpus_grep = Tool("corpus_grep", DOCS["corpus_grep"], params("pattern"), lambda env, pattern: pages.grep(env.ctx, pattern))
repo_grep = Tool("repo_grep", DOCS["repo_grep"], params("pattern"), lambda env, pattern: ops.repo_grep(env.ctx, pattern))


LOOKUP_BUDGET = 4 # source_hint 열기 1 + 검색 1 + 검색 결과 열기 2. 스킬은 403 케이스 실행 전체가 도구 6~7회다
PAGE_BUDGET = 3   # 이어 읽기 — 이미 연 URL의 다른 부분(offset · find)을 읽는 것. 열기·검색 수에 안 든다 (HYO-263). 도구 턴 상한도 이만큼 늘린다 (revisit.py)
LOOKUPS = ("snapshot_fetch", "snapshot_search", "corpus_grep")   # corpus_grep은 코퍼스가 켜진 revisit에만 간다 (revisit_tools)
_SCHEME = re.compile(r"https?://")


def _url_key(url):
    """radar.py snapshot fetch와 같은 정규화 (pipeline.detect_feed.url_key) — scheme·끝 / 뺀 것."""
    return _SCHEME.sub("", url or "", count=1).rstrip("/")


def _seen(conv):
    """이 에이전트가 지금까지 본 글 — 호출자가 준 글(조건·대화)과 도구 결과. 모델이 스스로 쓴 글은 넣지 않는다. scheme은 뺀다."""
    if conv is None:
        return ""
    return _SCHEME.sub("", "\n".join(conv.prompts() + [text for _, text in conv.results()]))


def _fields(text):
    try:
        d = json.loads(text)
    except (TypeError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def is_continuation(text):
    """도구 결과 글 하나가 이어 읽기였나 — 가드가 결과에 표시한다 (mark_continuation). 거절된 이어 읽기도 표시가 붙는다."""
    return _fields(text).get("continuation") is True


def opened_key(text):
    """snapshot_fetch 결과 글 하나 → 열린 URL(정규화) · 못 열었으면 None."""
    d = _fields(text)
    return _url_key(d["url"]) if d.get("ok") is True and isinstance(d.get("url"), str) else None


def mark_continuation(out):
    return json.dumps({"continuation": True, **_fields(out)}, ensure_ascii=False)


def continues(opened, url, offset=0, find=""):
    """이 열기가 이어 읽기인가 — 이미 연 URL에 offset이나 find를 줬다. 처음 여는 URL이면(offset을 줘도) 그냥 열기다."""
    return bool(pages.as_int(offset) or str(find or "").strip()) and _url_key(url) in opened


def _lookups(conv):
    return 0 if conv is None else sum(1 for name, text in conv.results() if name in LOOKUPS and not is_continuation(text))


def check_lookup(seen, lookups, url=None):
    """가드 본체 — seen: 지금까지 본 글(scheme 뺀 것) · lookups: 지금까지의 열기·검색 수(거절 포함, 이어 읽기는 뺀다).
    API 루프의 도구(아래 lookup_guard — 대화에서 센다)와 구독 CLI 엔진의 MCP 서버(mcp_tools — 서버가 센다)가 같이 쓴다."""
    if lookups >= LOOKUP_BUDGET:
        return {"ok": False, "status": "lookup_budget_exhausted",
                "error": f"열기·검색 {LOOKUP_BUDGET}회를 다 썼다. 확인하지 못했으면 result=undetermined로 답하고 reason에 무엇이 실패했는지 적는다"}
    if url is not None and (not _url_key(url) or _url_key(url) not in seen):
        return {"ok": False, "status": "not_offered",
                "error": "보인 적 없는 URL이다 — 조건의 source_hint·대화·snapshot_search 결과에 나온 URL만 연다. URL을 지어내지 않는다"}
    return None


def check_page(pages_used):
    """이어 읽기 예산 — 열기·검색과 따로다. pages_used = 지금까지의 이어 읽기 수(거절 포함)."""
    if pages_used >= PAGE_BUDGET:
        return {"ok": False, "status": "page_budget_exhausted", "continuation": True,
                "error": f"이어 읽기 {PAGE_BUDGET}회를 다 썼다. 읽은 부분만으로 확인하지 못했으면 result=undetermined로 답하고 reason에 어디까지 읽었는지 적는다"}
    return None


def lookup_guard(conv, url=None):
    """거절 사유 dict · 통과면 None. 거절도 도구 결과로 남으니 다음 호출의 예산에 들어간다."""
    return check_lookup(_seen(conv), _lookups(conv), url)


READ_BUDGET = 6  # revisit 판정 하나의 read_repo_file 호출(파일 · 폴더 목록 · 실패한 것 포함). 루트 목록 → 하위 목록 → 파일 몇 개 (HYO-262)


def check_read(reads):
    """파일 읽기 상한 — reads: 지금까지의 read_repo_file 호출 수(거절 포함). check_lookup처럼 두 엔진이 같이 쓴다."""
    if reads >= READ_BUDGET:
        return {"ok": False, "status": "read_budget_exhausted",
                "error": f"파일 읽기·폴더 목록 {READ_BUDGET}회를 다 썼다. 더 읽지 말고 지금까지 본 것으로 답하라. "
                         "확인하지 못했으면 result=undetermined로 답하고 reason에 무엇을 확인하지 못했는지 적는다"}
    return None


GUARDED_DOCS = {  # 가드 판 설명 — 두 엔진이 같은 글자로 보인다
    "snapshot_fetch": DOCS["snapshot_fetch"] + f" 조건·대화·검색 결과에 나온 URL만 열 수 있다. 열기·검색은 합쳐 {LOOKUP_BUDGET}회까지"
                      f" — 이미 연 URL의 이어 읽기(offset · find)는 따로 {PAGE_BUDGET}회까지.",
    "snapshot_search": DOCS["snapshot_search"] + f" 열기·검색은 합쳐 {LOOKUP_BUDGET}회까지.",
    "corpus_grep": DOCS["corpus_grep"] + f" 열기·검색은 합쳐 {LOOKUP_BUDGET}회까지.",
    "read_repo_file": DOCS["read_repo_file"] + f" 파일 읽기·폴더 목록은 합쳐 {READ_BUDGET}회까지 — 다 쓰면 지금까지 본 것으로 답한다.",
}


def _guarded_fetch(env, url, offset=0, find=""):
    fetched = [text for name, text in ([] if env.conv is None else env.conv.results()) if name == "snapshot_fetch"]
    cont = continues({opened_key(t) for t in fetched}, url, offset, find)
    refused = check_page(sum(1 for t in fetched if is_continuation(t))) if cont else lookup_guard(env.conv, url)
    if refused:
        return json.dumps(refused, ensure_ascii=False)
    out = pages.fetch(env.ctx, url, offset, find)
    return mark_continuation(out) if cont else out


def _guarded_search(env, query):
    refused = lookup_guard(env.conv)
    return json.dumps(refused, ensure_ascii=False) if refused else pages.search(env.ctx, query)


def _guarded_grep(env, pattern):
    refused = lookup_guard(env.conv)
    return json.dumps(refused, ensure_ascii=False) if refused else pages.grep(env.ctx, pattern)


def _guarded_read(env, repo, path, find="", lines=""):
    before = 0 if env.conv is None else sum(1 for name, _ in env.conv.results() if name == "read_repo_file")
    # 같은 턴에 앞서 부른 것 — 결과가 아직 대화에 안 붙었다. env는 턴마다 새로 만든다. CLI 엔진의 MCP 서버는 호출마다 세므로 같게 센다
    this_turn = env.config.get("radar_turn_reads", 0)
    env.config["radar_turn_reads"] = this_turn + 1
    refused = check_read(before + this_turn)
    # 큰 파일은 목차 · 찾기 · 줄 범위로 (repofile) — 목차 · 찾기 · 줄 범위 읽기도 이 예산 하나에 든다
    return json.dumps(refused, ensure_ascii=False) if refused else repofile.read(env.ctx, repo, path, find, lines)


READ_PARAMS = {"properties": {"repo": {"type": "string"}, "path": {"type": "string"}, "find": {"type": "string"}, "lines": {"type": "string"}},
               "required": ["repo", "path"], "type": "object"}


guarded_fetch = Tool("snapshot_fetch", GUARDED_DOCS["snapshot_fetch"], FETCH_PARAMS, _guarded_fetch)
guarded_search = Tool("snapshot_search", GUARDED_DOCS["snapshot_search"], params("query"), _guarded_search)
guarded_grep = Tool("corpus_grep", GUARDED_DOCS["corpus_grep"], params("pattern"), _guarded_grep)
guarded_read = Tool("read_repo_file", GUARDED_DOCS["read_repo_file"], READ_PARAMS, _guarded_read)
match_adr = Tool("match_adr", ops.DOCS["match_adr"], params("technology", "repo", "component", "use"),
                 lambda env, technology, repo, component, use: ops.match_adr(env.ctx, technology, repo, component, use))


def _propose_adr(env, draft):
    """승인(approve·edit) 뒤에만 실행된다 — 번호 → 별도 파일 의도 → ADR 파일 + validate → 완료 (write-ahead, hitl.write_adr).
    thread_id가 item-id다. 승인 정보(결정·지문·edit 전 초안 해시)는 재개 호출이 config로 넘긴다."""
    d = draft if isinstance(draft, AdrDraft) else AdrDraft.model_validate(draft)
    c = env.ctx
    c.calls += 1
    res = hitl.write_adr(c, env.config["thread_id"], "capture", d, approval=env.config.get("radar_approval"))
    return json.dumps(res, ensure_ascii=False)


propose_adr = Tool("propose_adr", ops.DOCS["propose_adr"], model_params(draft=AdrDraft), _propose_adr)


REVISIT_TOOLS = [guarded_fetch, guarded_search, guarded_read]


def revisit_tools(ctx):
    """코퍼스(RADAR_CORPUS)가 켜져 있으면 정규식 검색(corpus_grep)을 더 준다 (HYO-263) — 열기·검색 예산에 든다. 꺼져 있으면 예전 셋 그대로.
    검색(snapshot_search)은 같은 도구가 RADAR_CORPUS를 보고 BM25로 찾는다 (radar.py). 새 검색 방식은 없다."""
    return REVISIT_TOOLS + [guarded_grep] if ctx.env.get("RADAR_CORPUS") else REVISIT_TOOLS


CAPTURE_TOOLS = [guarded_fetch, match_adr, propose_adr]  # 대화에 인용된 1차 출처를 열어 R17 basis를 확인한다 — 스킬과 같은 조건 (HYO-137, JHS-033)
DETECT_TOOLS = [snapshot_fetch, snapshot_search, repo_grep]  # 읽기만. repo_grep = 우리 코드가 그것을 쓰는지 (HYO-205)


DRAFT_TOOLS = [guarded_fetch, guarded_search]  # 초안 단계 — 열 수 있는 URL은 초안 프롬프트(소식 · 후보)와 도구 결과에 나온 것


def detect_tools(ctx, stage="triage"):
    """코퍼스(RADAR_CORPUS)가 켜져 있으면 grep을 더 준다 (DCI, HYO-201) — 꺼져 있으면 예전 그대로.
    repo_grep은 거르기(triage · rescue)에만 준다 — 초안 단계(draft · repair)는 거르기가 찾아본 결과(code_search)를 받는다.
    W47에서 초안 에이전트가 초안마다 같은 것을 다시 찾아 초안 단계 도구가 9~10회 → 22~36회였다 (HYO-205)."""
    if stage == "triage":
        return DETECT_TOOLS + [corpus_grep] if ctx.env.get("RADAR_CORPUS") else DETECT_TOOLS
    # 초안 단계(draft · repair)는 가드판 — 열기·검색 LOOKUP_BUDGET회 · 이어 읽기 PAGE_BUDGET회 · 본 URL만 (HYO-268).
    # HYO-263이 이어 읽기(offset · find)를 붙인 뒤 W49에서 초안 2건이 턴 상한(8)을 넘어 버려졌다. 거르기 쪽은 소식 전체를 봐서 그대로 둔다
    return DRAFT_TOOLS + [guarded_grep] if ctx.env.get("RADAR_CORPUS") else DRAFT_TOOLS
