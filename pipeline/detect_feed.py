"""관문 결과 → detect 입력 (HYO-84, 데모 ②). 수집 스냅숏에서 관문이 남긴 항목만 `radar.py snapshot` 폴더 모양으로 바꾼다.

  python -m pipeline.profile_filter run --snapshot ../radar-snapshots/2026-W41 --gate gpt-6.1-sol --tiers tiers.json --real-api --out pipeline/out/w41
  python -m pipeline.detect_feed --run pipeline/out/w41 --out pipeline/out/w41/detect-snapshot
  .venv/Scripts/python product/radar/run_detect.py --snapshot pipeline/out/w41/detect-snapshot --adr ../adr --out pipeline/out/w41/detect

출력 폴더 (RADAR_SNAPSHOT_DIR로 쓴다 — radar.py `snapshot feed|fetch|search`가 읽는 모양):
  feed.json    소식 목록 (id · title · kind · package · version · summary · url · source_type)
  index.json   url(scheme·끝 / 뺀 것) → {source_type, file} — snapshot_fetch가 전문을 준다
  items/F01.md 항목 전문 (릴리스 노트 · 벤더 소식 본문 · 페이지 변경의 더해진/빠진 줄)
  items/F01-L1.md  커뮤니티 항목(자리 질의 · 경보 그물)이 가리키는 1차 출처 — 그 주에 받아 얼린 것 (HYO-174). 못 받은 링크는 index에 상태만
  search.json  빈 목록 (snapshot search는 질의를 무시한다 — 알려진 병목)
  funnel.json  건수 (수집 → 레인 A → 관문 남김 → 표시). 실행 요약 한 줄의 재료
  gate.json    url → 왜 남았나(관문 kept_by · 자리 질의가 고른 자리 slots). 화면(HYO-85)이 읽는다. feed.json에는 넣지 않는다.
               변경 (2026-11-20, HYO-205): 제품 detect가 여기서 두 가지만 읽는다 — security 표시와 자리 질의가 고른 자리(repo · 역할 · 이유).
               처음(10/8)엔 「모델 판단을 흔들지 않게」 아무것도 안 넘겼는데, W47을 아홉 번 돌리니 detect가 「어디에 쓰나」를 처음부터
               다시 판단해 모델 후보가 실행마다 갈렸다 (임베딩 3건 · Kimi). 관문의 등급 × 변화 이유는 지금도 넘기지 않는다
  basis.json   관문의 판정 기준 — 대상 레포별 커밋·우리 버전 (pipeline.basis, HYO-162). run 폴더에 있으면 그대로 옮긴다.
               detect가 지금 기준과 대조해 이미 반영된 릴리스를 뺀다 (모델에는 안 보인다)
  list.json    이번 주 목록 — 「항상」 · 기술 질의 top-k · 자리 질의 top-k (HYO-168, docs/design/query-topk.md). 화면이 읽는다
  trace.jsonl  탈락 추적 — 항목마다 지나간 단계와 빠진 곳 · 이유 (pipeline.trace, HYO-171). `python -m pipeline.trace <검색어> --week <주>`가 읽는다
  check.json   자리 질의 「확인 필요」 (HYO-245) — slots.json의 check(최고 적합도 1, detect로는 안 보낸다)가 있을 때만.
               {week, made_at, items: [{id, title, url, source, model, slots: [{id, name, repo, role}], reason, switch, also?, item}]}.
               item = 그 소식을 나중에 detect 한 건으로 돌릴 때 필요한 칸(id · title · url · source · text · meta · created_at · links,
               커뮤니티 글이면 1차 출처를 그 주에 받아 얼린 primary). 데스크톱 Inbox가 주당 한 항목으로 보이고, 사람이 「초안 만들기」를 고른
               줄만 `check_input`으로 한 건짜리 detect 입력을 만들어 돌린다 (자리를 gate.json에 적어 거르기가 다시 빼지 못한다). feed.json에는 넣지 않는다

무엇을 넣나: 관문이 남기고(keep) detect로 고른 것(shown — 「항상」을 (패키지 × 줄)마다 1건으로 접은 것 + 기술마다 top-k, 2026-11-04 전에는 5/N 상한 안)
+ run 폴더에 slots.json(pipeline.slots)이 있으면 자리마다 top-k 전부 (kind model_release)
+ interest.json(pipeline.interest, HYO-187)이 있으면 관심사 질의 주 10건 (kind new_technology). `--all-kept`면 관문이 남긴 것 전부.
버린 이유(결정표의 행)는 여기 옮기지 않는다 — `lane_a.json`·`gate-calls.jsonl`에 이미 있다 (깔때기 화면은 만들지 않는다, 10/8).
프리릴리스(알파 · 베타 · rc …)는 어느 길로 왔든 detect에 넣지 않는다 (HYO-298, 사용자 12/08 「확실히 검증된 라인업만」) — 이번 주 목록에는 남고
깔때기 줄에 「프리릴리스 뺌 N」, 탈락 추적에 이유가 남는다. 판정은 `policy.is_prerelease_item` (GitHub `prerelease` 표시 또는 태그가 관문의 프리릴리스 모양 — 제목은 안 본다. llama.cpp 빌드 번호 `b12859`는 표시를 안 본다 — 거의 모든 빌드에 표시가 달린다, 2026-12-11).

1차 출처 링크 (HYO-174, doc-pipeline.md ④ 「글의 링크」): HN · Reddit 글은 근거가 아니라서(R2) detect가 1차 출처를 찾아야 하는데, 모델은
스냅숏만 연다. W45 Terra 글이 가리킨 공식 모델 문서가 `404 not in snapshot index`였다. 그래서 글의 링크 중 1차 출처
(GitHub 릴리스 · `collector/vendors.yaml` 벤더 페이지와 같은 도메인)만 여기서 받아 얼린다 — 그 밖의 링크는 받지 않는다(커뮤니티가 공식 근거로
둔갑하지 않게). 모델은 여전히 웹에 나가지 않는다 (revisit_feed HYO-159와 같은 원칙). `--no-fetch`면 받지 않는다.

모델 카드 (HYO-259, doc-pipeline.md §4-4): Hugging Face 모델 항목은 수집 본문이 비어 있어 detect 입력이 제목뿐이었다 (W48 초안 11건이 「모델
페이지에 본문이 없다」고 적었는데 카드는 있었다). 요약에는 수집한 표시값 한 줄(종류 · 라이선스 · 언어 · 기반 모델)을, 항목 본문에는 그것과
`README.md` 앞 CARD_CHARS자를 담는다. 못 받으면 못 받았다고 적는다 — 비어 있는 것과 가린다. `--no-fetch`면 받지 않는다 (표시값 줄은 남는다).
카드 밖의 사실 (HYO-297): HF API 표시값(받기 조건 gated · safetensors 파라미터 합계 · 라이선스 이름 · 약관 링크)은 카드가 401이어도 연다
(W50 MedGemma 2 E4B — 초안에 확인된 사실이 0이었다. API로는 8.00B · gated auto). 라이선스가 other · 표시 없음이면 LICENSE 파일로 흔한 원문인지 ·
제한 문구가 있는지 판별해 라이선스 줄에 붙인다(W50 Tencent Yuanbao — 표시값 other, 본문은 Apache-2.0).
"""
import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

import yaml

from . import alarm, trace
from .basis import BASIS
from .importance import policy
from .profile_filter import read_items, write_json
from .slots import derive_fields

SUMMARY_CHARS = 1500    # triage 프롬프트에 그대로 들어간다. 전문은 snapshot_fetch로
SLOTS = "slots.json"    # 자리 질의 결과 (pipeline.slots, HYO-168) — run 폴더에 있으면 자리마다 top-k를 detect에 더한다
INTEREST = "interest.json"   # 관심사 질의 결과 (pipeline.interest, HYO-187) — run 폴더에 있으면 주 10건(to_detect)을 detect에 더한다
LIST = "list.json"      # 이번 주 목록 — 「항상」 · 기술 질의 · 자리 질의 (query-topk.md) + 경보 · 우리 스택 아님 (HYO-170). 화면이 읽는다
ALARM = "alarm.json"    # 경보 그물 · 「우리 스택 아님」 (pipeline.alarm, profile_filter가 쓴다)
CHECK = "check.json"    # 자리 질의 「확인 필요」 (HYO-245) — 사람이 고른 줄만 detect 한 건으로 (데스크톱 Inbox)
CHECK_ITEM_FIELDS = ("id", "title", "url", "source", "channels", "text", "meta", "created_at", "links")
VENDORS = Path(__file__).resolve().parents[1] / "collector" / "vendors.yaml"   # 1차 출처 도메인의 기준 (HYO-174)
LINKS_PER_ITEM = 3      # 커뮤니티 글 하나에서 받을 1차 출처 링크 수
_GH_RELEASES = re.compile(r"^github\.com/[^/]+/[^/]+/releases(/|$)", re.I)

# 모델 카드 (HYO-259)
CARD_URL = "https://huggingface.co/{model}/raw/main/README.md"
# 카드 밖의 사실 (HYO-297) — 카드가 401(동의가 필요한 모델)이어도 API 표시값은 열린다: gated · 파라미터 수 · 라이선스 이름 · 약관 링크.
# 라이선스가 other · 표시 없음이면 LICENSE 파일을 받아 흔한 원문인지 · 제한 문구가 있는지만 본다 (Tencent Yuanbao 0.4B/2B는 other였지만 본문은 Apache-2.0)
HF_API_URL = "https://huggingface.co/api/models/{model}"
LICENSE_URL = "https://huggingface.co/{model}/raw/main/LICENSE"
LICENSE_BYTES = 65536
_LICENSE_KINDS = (("Apache-2.0", re.compile(r"Apache License[,\s]+Version 2\.0|licensed under (?:the )?Apache[- ](?:License[,\s]*)?(?:Version )?2\.0", re.I)),
                  ("MIT", re.compile(r"\bMIT License\b|Permission is hereby granted, free of charge", re.I)),
                  ("BSD", re.compile(r"Redistribution and use in source and binary forms", re.I)),
                  ("Creative Commons", re.compile(r"Creative Commons", re.I)))
# 「you may not use this file except in compliance with the License」는 Apache 원문 부록 문장이라 넣지 않는다 (실제 Tencent LICENSE에서 오탐)
_LICENSE_LIMITS = re.compile(r"acceptable use|prohibited use|monthly active users|non-?commercial|research (?:purposes? )?only|"
                             r"you (?:will|shall) not use|use restrictions?|territor(?:y|ies)", re.I)
CARD_CHARS = 8000       # 항목 본문에 담는 카드 길이 — detect가 snapshot_fetch로 열 때만 읽는다 (요약에는 안 넣는다)
LANGS_SHOWN = 15
_HF_MODEL_ID = re.compile(r"^hf-model:([A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._-]*)$")   # 이 모양만 URL에 넣는다
_FRONT_MATTER = re.compile(r"\A\s*---[ \t]*\n(.*?)\n---[ \t]*(?:\n|\Z)", re.S)
_HTML_COMMENT = re.compile(r"<!--.*?-->", re.S)
_IMAGE_LINE = re.compile(r"^\s*(?:(?:\[!\[[^\]]*\]\([^)]*\)\]\([^)]*\)|!\[[^\]]*\]\([^)]*\))\s*)+$")   # 그림 · 배지만 있는 줄
_TAG_LINE = re.compile(r"^\s*(?:<[^<>]+>\s*)+$")                                                          # HTML 태그만 있는 줄


is_prerelease = policy.is_prerelease_item   # HYO-298 — 관문 몫은 policy.apply_topk가 이미 뺐다. 여기서는 자리 · 관심사 · 경보로 온 것까지 막는다


def url_key(url):
    """radar.py cmd_snapshot의 fetch와 같은 정규화 — 다르면 모델이 연 url이 404가 된다."""
    return re.sub(r"^https?://", "", url or "").rstrip("/")


def _lines(v):
    if not v:
        return []
    return v.splitlines() if isinstance(v, str) else [str(x) for x in v]


def body_of(item, snapshot_dir=None):
    """항목 전문. 페이지 변경은 더해진 줄(text)과 빠진 줄(meta.removed)을 나눠 적는다."""
    meta = item.get("meta") or {}
    if meta.get("kind") == "page-diff":
        added, removed = _lines(item.get("text")), _lines(meta.get("removed"))
        return "\n".join([f"# {item.get('title', '')}", "", "## 더해진 줄", *(added or ["(없음)"]), "", "## 빠진 줄", *(removed or ["(없음)"])])
    text = item.get("text") or ""
    if not text and meta.get("text_file") and snapshot_dir:
        p = Path(snapshot_dir) / meta["text_file"]
        text = p.read_text(encoding="utf-8") if p.exists() else ""
    return f"# {item.get('title', '')}\n\n{text}".rstrip() + "\n"


def hf_model_id(item):
    """Hugging Face 모델 항목이면 `조직/이름`, 아니면 None."""
    m = _HF_MODEL_ID.match(str(item.get("id") or ""))
    return m.group(1) if m and item.get("source") == "huggingface" else None


_BASE_REL = ("quantized", "finetune", "adapter", "merge")


def model_ids(item):
    """Hugging Face 모델 항목 → 판을 가르는 값 (HYO-287) {repo, base_model?, base_relation?, arxiv?, created?} — 수집 meta.tags · created_at에서 결정론으로.
    base_relation: quantized(변환판 — 같은 모델) · finetune · adapter · merge(파생 — 다른 모델) · plain(관계 표시 없음). 모델이 아니면 None.
    detect 코드가 이름을 원본 모델 repo로 맞추고(detect_ops.fix_model_names), 분류 단계가 판을 가르는 데 쓴다."""
    rid = hf_model_id(item)
    if not rid:
        return None
    tags = [t for t in (item.get("meta") or {}).get("tags") or [] if isinstance(t, str)]
    out = {"repo": rid}
    qual = [t.split(":", 2) for t in tags if t.startswith("base_model:") and t.count(":") >= 2 and t.split(":", 2)[1] in _BASE_REL]
    plain = [t.split(":", 1)[1] for t in tags if t.startswith("base_model:") and t.count(":") == 1]
    if qual:
        out.update(base_model=qual[0][2], base_relation=qual[0][1])
    elif plain:
        out.update(base_model=plain[0], base_relation="plain")
    arxiv = [t.split(":", 1)[1] for t in tags if t.startswith("arxiv:")]
    if arxiv:
        out["arxiv"] = arxiv
    if str(item.get("created_at") or "")[:10]:
        out["created"] = str(item["created_at"])[:10]   # HF repo를 만든 날 — 출시 시기 (2판 2026-09-14 ↔ 300m 2025-07-17)
    return out


def parse_card(raw):
    """README.md → (머리(YAML front matter) dict, 본문). 그림 · 배지 · HTML 태그뿐인 줄과 주석은 뺀다. 머리를 못 읽으면 {}."""
    raw = raw.replace("\r\n", "\n").lstrip("﻿")
    head = {}
    m = _FRONT_MATTER.match(raw)
    if m:
        raw = raw[m.end():]
        try:
            head = yaml.safe_load(m.group(1))
        except (yaml.YAMLError, ValueError, RecursionError):
            head = {}
    lines = [ln.rstrip() for ln in _HTML_COMMENT.sub("", raw).split("\n") if not (_IMAGE_LINE.match(ln) or _TAG_LINE.match(ln))]
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    return (head if isinstance(head, dict) else {}), text


def hf_card(item, fetcher):
    """모델 카드를 받는다 → {status, head?, text?, truncated?, api?, license_text?}. status: "ok" · "empty"(README는 있는데 본문 없음) ·
    "not_fetched"(받지 않음) · HTTP 코드 · "fetch_error". Hugging Face 모델 항목이 아니면 None. 예외는 삼킨다 — 카드 하나 때문에 detect 입력이 멈추지 않게.
    카드를 못 받아도 api(HF API 표시값)와 license_text(라이선스가 other · 표시 없음일 때 LICENSE 판별)는 따로 본다 (HYO-297)."""
    model = hf_model_id(item)
    if not model:
        return None
    if fetcher is None:
        return {"status": "not_fetched"}
    card = _readme(model, fetcher)
    api = hf_api(model, fetcher)
    if api:
        card["api"] = api
    if _license_unclear(item, card):
        card["license_text"] = license_text(model, fetcher)
    return card


def _readme(model, fetcher):
    try:
        code, body = fetcher.get(CARD_URL.format(model=model))
        if code != 200:
            return {"status": code if isinstance(code, int) else "fetch_error"}
        raw = body.decode("utf-8", errors="replace")
        if raw.lstrip()[:9].lower().startswith("<!doctype") or raw.lstrip()[:5].lower() == "<html":   # README가 아니라 웹 페이지가 왔다
            return {"status": "fetch_error"}
        head, text = parse_card(raw)
    except Exception:  # noqa: BLE001
        return {"status": "fetch_error"}
    keep = {k: head[k] for k in ("license", "license_name", "license_link", "language") if k in head}
    if not text:
        return {"status": "empty", "head": keep}
    return {"status": "ok", "head": keep, "text": text[:CARD_CHARS], "truncated": len(text) > CARD_CHARS}


def hf_api(model, fetcher):
    """HF API 표시값 (HYO-297) → {gated?, params?, license_name?, license_link?} | None. 동의가 필요한 모델도 열린다(MedGemma 2 E4B: 카드 401 · API 200)."""
    try:
        code, body = fetcher.get(HF_API_URL.format(model=model))
        if code != 200:
            return None
        d = json.loads(body.decode("utf-8", errors="replace"))
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(d, dict):
        return None
    cd = d.get("cardData") if isinstance(d.get("cardData"), dict) else {}
    out = {}
    if d.get("gated"):
        out["gated"] = str(d["gated"])          # auto(동의 뒤 바로) · manual(심사)
    total = (d.get("safetensors") or {}).get("total") if isinstance(d.get("safetensors"), dict) else None
    if isinstance(total, (int, float)) and total > 0:
        out["params"] = int(total)
    for k in ("license_name", "license_link"):
        if _words(cd.get(k)):
            out[k] = _words(cd.get(k))[0]
    return out


def _license_unclear(item, card):
    """표시값 라이선스가 other · 표시 없음인가 — 그때만 LICENSE 파일을 본다."""
    tags = [t for t in (item.get("meta") or {}).get("tags") or [] if isinstance(t, str)]
    lic = [t.split(":", 1)[1] for t in tags if t.startswith("license:")] or _words((card.get("head") or {}).get("license"))
    return not lic or lic[0].lower() in ("other", "unknown")


def license_text(model, fetcher):
    """LICENSE 파일 → {status, kind?, limits?}. kind = 흔한 원문(Apache-2.0 · MIT · BSD · Creative Commons) | None, limits = 제한 문구(사용 정책 ·
    상업 금지 · 사용자 수 …). 판별만 한다 — 법적 판단은 사람 몫. 못 받으면 status에 HTTP 코드 · fetch_error."""
    try:
        code, body = fetcher.get(LICENSE_URL.format(model=model))
        if code != 200:
            return {"status": code if isinstance(code, int) else "fetch_error"}
        text = body[:LICENSE_BYTES].decode("utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        return {"status": "fetch_error"}
    if text.lstrip()[:9].lower().startswith("<!doctype") or not text.strip():
        return {"status": "fetch_error"}
    kind = next((name for name, rx in _LICENSE_KINDS if rx.search(text)), None)
    limits = sorted({m.group(0).lower() for m in _LICENSE_LIMITS.finditer(text)})
    return {"status": "ok", "kind": kind, "limits": limits}


def license_note(lt):
    """LICENSE 판별 → 라이선스 줄 꼬리. 본문을 못 봤으면 못 봤다고 — 「자체 라이선스 · 제한」으로 단정하지 않게 (HYO-297)."""
    if not lt:
        return ""
    if lt["status"] != "ok":
        return f" — LICENSE 파일 못 받음({lt['status']}), 본문 미확인"
    head = f"LICENSE 본문: {lt['kind']} 원문" if lt.get("kind") else "LICENSE 본문: 흔한 원문 아님"
    return f" — {head}" + (f" · 제한 문구 있음({', '.join(lt['limits'])})" if lt.get("limits") else " · 제한 문구 없음")


def _words(v):
    """YAML 값(문자열 | 목록) → 문자열 목록. 그 밖의 모양은 버린다."""
    return [str(x) for x in (v if isinstance(v, list) else [v]) if isinstance(x, (str, int, float)) and str(x).strip()]


def model_facts(item, card):
    """Hugging Face 표시값 → [(이름, 값)]. 수집한 meta가 기준이고, 라이선스 · 언어는 카드 머리로 보탠다 (수집 tags는 30개에서 잘린다)."""
    meta, head, api = item.get("meta") or {}, (card or {}).get("head") or {}, (card or {}).get("api") or {}
    tags = [t for t in meta.get("tags") or [] if isinstance(t, str)]
    d = derive_fields(item)
    lic = [t.split(":", 1)[1] for t in tags if t.startswith("license:")] or _words(head.get("license"))
    lname = (_words(head.get("license_name")) or [api.get("license_name")])[0]
    if lic and lic[0] == "other" and lname:
        lic = [f"other ({lname})"]
    link = (_words(head.get("license_link")) or [api.get("license_link")])[0]
    lic_line = (lic[0] if lic else "표시 없음") + (f" · 약관 {link}" if link and str(link).startswith("http") else "") + license_note((card or {}).get("license_text"))
    langs = list(dict.fromkeys(d["langs"] + [x.strip().lower() for x in _words(head.get("language"))]))
    if "ko" in langs:       # 한국어 표시는 잘리지 않게 앞에
        langs.insert(0, langs.pop(langs.index("ko")))
    shown = ", ".join(langs[:LANGS_SHOWN]) + (f" 외 {len(langs) - LANGS_SHOWN}개" if len(langs) > LANGS_SHOWN else "")
    extra = []
    if api.get("params"):       # 이름의 크기(E4B · 1B)와 다를 수 있다 — 실제 가중치 합 (HYO-297)
        extra.append(("파라미터(safetensors 합계)", f"{api['params'] / 1e9:.2f}B"))
    if api.get("gated"):
        extra.append(("받기", f"동의가 필요한 모델 (gated: {api['gated']}) — 카드 · 파일은 로그인 · 동의 뒤에 열린다"))
    return [("종류(pipeline_tag)", meta.get("pipeline_tag") or "표시 없음"), ("라이브러리", meta.get("library") or "표시 없음"),
            ("라이선스", lic_line), ("언어", shown or "표시 없음"),
            *([("기반 모델", d["base_model"])] if d["base_model"] else []), *extra]


def card_status(card):
    s = card["status"]
    if s == "ok":
        return "모델 카드 받음" + (f" (앞 {CARD_CHARS}자만)" if card.get("truncated") else "")
    if s == "empty":
        return "README는 받았지만 본문이 없다"
    why = "이번 실행은 받지 않았다" if s == "not_fetched" else f"받지 못했다: {s}"
    return f"모델 카드 {why} — 카드가 비어 있다는 뜻이 아니다. 카드 내용은 확인하지 못한 것으로 적는다"


def card_summary(item, card):
    """요약(triage 프롬프트)에 붙는 한 줄."""
    facts = " · ".join(f"{k} {v}" for k, v in model_facts(item, card))
    tail = card_status(card) + (" (전문은 snapshot_fetch)" if card["status"] == "ok" else "")
    return f"모델 정보 (Hugging Face 표시값): {facts}\n{tail}"


def card_body(item, card):
    """항목 전문에 붙는 절 — 표시값과 모델 카드."""
    lines = ["## 모델 정보 (Hugging Face 표시값)", *[f"- {k}: {v}" for k, v in model_facts(item, card)], "", "## 모델 카드 (README.md)", card_status(card)]
    if card.get("text"):
        lines += ["아래는 모델을 올린 쪽이 쓴 글이다 (수치는 자체 주장).", "", card["text"]]
    return "\n".join(lines) + "\n"


def feed_entry(item):
    meta = item.get("meta") or {}
    if meta.get("kind") == "page-diff":
        kind, source_type, text = "page_change", "official_doc", "더해진 줄: " + " / ".join(_lines(item.get("text")))
    elif meta.get("kind") == "advisory":       # 공식 보안 채널 (collector/sources/security.py, HYO-170 다)
        kind, source_type, text = "security_advisory", "official_doc", item.get("text") or ""
    elif meta.get("dependency"):
        kind, source_type, text = "dependency_release", "release_note", item.get("text") or ""
    elif meta.get("tag"):
        kind, source_type, text = "vendor_release", "release_note", item.get("text") or ""
    else:
        kind, source_type, text = "vendor_news", "official_doc", item.get("text") or ""
    summary = text if len(text) <= SUMMARY_CHARS else text[:SUMMARY_CHARS].rstrip() + " …(전문은 snapshot_fetch)"
    e = {"id": item["id"], "title": item.get("title", ""), "kind": kind}
    if meta.get("dependency"):
        e["package"] = meta["dependency"]
    if meta.get("tag"):
        e["version"] = meta["tag"]
    e.update({"summary": summary, "url": item["url"], "source_type": source_type})
    return e


def select(lane_a, all_kept=False):
    """관문이 남긴 것 중 detect에 넣을 것 — 기본은 상한 안(shown)."""
    return [e for e in lane_a if (e.get("gate") or {}).get("keep") and (all_kept or e.get("shown"))]


def slot_picks(slots):
    """자리 질의 결과(slots.json) → {항목 id: (자리, 기록)} — 자리마다 top-k 전부 detect로 (query-topk.md §2 변경 2026-11-04:
    처음엔 1위만이었는데 Haiku 5.5(W42)는 2 · 3위, Terra(W44)는 2위라 목록에만 떴다). 같은 항목이 여러 자리에 들면 처음 자리 · 높은 순위."""
    out = {}
    for slot, xs in ((slots or {}).get("per_slot") or {}).items():
        for x in xs:
            if x["id"] not in out or x["rank"] < out[x["id"]][1]["rank"]:
                out[x["id"]] = (slot, x)
    return out


SLOT_SOURCE_TYPE = {"vendor": "official_doc", "huggingface": "repo", "hn": "community", "reddit": "community"}


def slot_entry(item):
    """자리 질의로 온 항목의 feed 칸 — kind는 model_release. HN · Reddit은 community(근거가 아니다 — detect가 1차 출처를 찾는다, R2)."""
    e = feed_entry(item)
    e["kind"] = "model_release"
    # 합집합 스킬 항목(HYO-167)은 원문을 받은 근거의 유형 그대로 — 1차 출처만 받는다 (pipeline.union.primary_evidence)
    e["source_type"] = SLOT_SOURCE_TYPE.get(item.get("source")) or (item.get("meta") or {}).get("source_type") or "community"
    return e


INTEREST_SOURCE_TYPE = {**SLOT_SOURCE_TYPE, "huggingface": "repo", "github": "repo"}


def interest_entry(item):
    """관심사 질의로 온 항목의 feed 칸 (HYO-187) — kind는 new_technology. HN · Reddit은 community(근거가 아니다 — detect가 1차 출처를 찾는다, R2)."""
    e = feed_entry(item)
    e["kind"] = "new_technology"
    e["source_type"] = INTEREST_SOURCE_TYPE.get(item.get("source"), "community")
    return e


def alarm_entry(item):
    """경보 그물로 온 글의 feed 칸 (HYO-170) — kind는 security_alert. HN · Reddit은 community(근거가 아니다 — detect가 공식 공지를 찾는다, R2)."""
    e = feed_entry(item)
    e["kind"] = "security_alert"
    e["source_type"] = SLOT_SOURCE_TYPE.get(item.get("source"), "community")
    return e


def alarm_unknown(lane_a):
    """경보 그물에 걸렸는데 관문이 판정 못 한 것(등급 파일에 없는 런타임 — Claude Code · Node.js …) → 버리지 않고 목록 · detect로.
    같은 이름 묶음은 가장 인기 있는 글(alarm.popularity) 하나만 detect (나머지는 folded_into). → [(항목, 대표 id)] (레인 순서)"""
    hits = [e for e in lane_a if e.get("alarm") and (e.get("gate") or {}).get("status") == "unclassified"]
    key = lambda e: tuple(sorted(t.lower() for t in e["alarm"]))  # noqa: E731
    reps = {}
    for e in hits:
        if key(e) not in reps or alarm.popularity(e) < alarm.popularity(reps[key(e)]):
            reps[key(e)] = e
    return [(e, reps[key(e)]["id"]) for e in hits]


def alarm_kin(lane_a):
    """경보 대표 id → 접힌 같은 기술 경보 id들 (관문이 남긴 「항상」 접기 folded_into + 관문이 모르는 기술 묶음)."""
    kin = {}
    for e in lane_a:
        if e.get("alarm") and e.get("folded_into"):
            kin.setdefault(e["folded_into"], []).append(e["id"])
    for e, rep in alarm_unknown(lane_a):
        if rep != e["id"]:
            kin.setdefault(rep, []).append(e["id"])
    return kin


def kin_note(items):
    """접힌 경보 글들을 대표의 detect 입력에 붙이는 문단 (2026-11-04) — 대표 하나만 detect로 가도 같은 기술의 다른 사고 · 출처를 보게."""
    if not items:
        return ""
    lines = []
    for it in items:
        links = [u for u in (it.get("links") or []) if u != it.get("url")][:3]
        lines.append(f"- {it.get('title', '')} — {it.get('url', '')}" + (" (링크: " + ", ".join(links) + ")" if links else ""))
    return "## 같은 기술의 다른 경보 (이 글로 접혔다 — 다른 사고면 따로 다룬다)\n\n" + "\n".join(lines) + "\n"


def advisory_kin(lane_a):
    """OSV 공지 대표 id → 같은 패키지로 접힌 공지 id들 (관문 「항상」 접기 folded_into, HYO-170 다)."""
    kin = {}
    for e in lane_a:
        if (e.get("gate") or {}).get("advisory") and e.get("folded_into"):
            kin.setdefault(e["folded_into"], []).append(e["id"])
    return kin


def folded_note(items, heading):
    """접힌 항목들을 대표의 detect 입력에 붙이는 문단 — 대표 하나만 detect로 가도 나머지 제목 · 링크를 보게."""
    if not items:
        return ""
    lines = [f"- {it.get('title', '')} — {it.get('url', '')}" for it in items]
    return f"## {heading}\n\n" + "\n".join(lines) + "\n"


def week_list(lane_a, slots, detect_ids, alarm_info=None):
    """이번 주 목록 (query-topk.md §2) — 「항상」 · 기술 질의(top-k) · 자리 질의(top-k) + 경보(관문이 모르는 기술) · 우리 스택 아님 (HYO-170).
    화면이 읽는다. detect로 간 것은 to_detect."""
    def brief(e):
        g = e.get("gate") or {}
        best = min(g.get("kept_by") or [{}], key=lambda r: (policy.tier_rank(r["tier"]), policy.severity(r["change"])) if r else (99, 99))
        quiet = policy.quiet_advisory({"advisory": g.get("advisory")})
        return {"id": e["id"], "title": e.get("title"), "url": e.get("url"), "tier": best.get("tier"), "change": best.get("change"),
                "reason": (g.get("reason") or "") + (" · 우리 버전 해당 없음 → 목록만" if quiet else ""), "rank": e.get("rank"), "to_detect": e["id"] in detect_ids,
                "folded_into": e.get("folded_into"),     # 「항상」에서 같은 패키지 · 줄의 더 새 버전으로 접혔으면 그 대표 id (화면이 「외 N건」으로 묶는다)
                "alarm": e.get("alarm")}                 # 경보 그물로 온 글이면 걸린 이름들 (HYO-170)
    listed = [e for e in lane_a if e.get("listed")]
    always = [brief(e) for e in listed if e.get("always")]
    tech = {}
    for e in listed:
        if not e.get("always"):
            tech.setdefault(e.get("query") or "?", []).append(brief(e))
    slot_groups = []
    for slot, xs in ((slots or {}).get("per_slot") or {}).items():
        slot_groups.append({"slot": slot, "name": slots["slot_names"].get(slot), "current": slots.get("slot_current", {}).get(slot) or [],
                            "items": [dict({k: x[k] for k in ("id", "title", "url", "source", "fit", "reason", "rank")}, to_detect=x["id"] in detect_ids)
                                      for x in xs]})
    unknown = [dict(brief(e), reason="경보 그물 · 관문이 모르는 기술 (" + ", ".join(e["alarm"]) + ")", folded_into=rep if rep != e["id"] else None)
               for e, rep in alarm_unknown(lane_a)]
    not_ours = list((alarm_info or {}).get("not_ours") or [])
    return {"always": always, "tech": [{"query": q, "items": v} for q, v in tech.items()], "slots": slot_groups,
            "alarm": unknown, "not_ours": not_ours,
            "counts": {"always": len(always), "tech": sum(len(v) for v in tech.values()),
                       "slots": sum(len(g["items"]) for g in slot_groups), "alarm": len(unknown), "not_ours": len(not_ours),
                       "to_detect": len(detect_ids)}}


def funnel(manifest, lane_a, chosen, slots=None, alarm_info=None, interest=None):
    c = manifest.get("counts") or {}
    g = manifest.get("lane_a_gate") or {}
    own = [e for e in lane_a if not e.get("alarm")]        # 레인 A 건수 · 판정 못 한 비율은 레인 A만 (경보 그물 글은 따로 센다)
    statuses = {}
    for e in own:
        s = (e.get("gate") or {}).get("status") or "none"
        statuses[s] = statuses.get(s, 0) + 1
    f = {"snapshot": manifest.get("snapshot"), "gate_model": g.get("model"), "items": c.get("items"), "lane_a": c.get("lane_a"),
         "gate_status": statuses, "gate_counts": policy.gate_counts(own), "kept": g.get("total_kept"), "cap": g.get("label"),
         "to_detect": len(chosen)}
    if manifest.get("stale_entries"):  # 관문 전에 뺀 한 달 넘은 changelog 블록 (HYO-254)
        f["stale"] = len(manifest["stale_entries"])
    net = [e for e in lane_a if e.get("alarm")]
    if net or alarm_info:
        f["alarm"] = {"net": len(net), "kept": sum(1 for e in net if (e.get("gate") or {}).get("keep")),
                      "unknown": len(alarm_unknown(lane_a)), "not_ours": len((alarm_info or {}).get("not_ours") or [])}
    if g.get("mode") == "topk":
        f["listed"] = len(g.get("listed") or [])
    if slots:
        f["slots"] = {"candidates": slots.get("candidates"), "releases": slots.get("releases"),
                      "listed": sum(len(v) for v in slots["per_slot"].values()), "to_detect": len(slots.get("to_detect") or [])}
        if slots.get("check"):  # 「확인 필요」 (HYO-245) — detect로는 안 가고 화면 Inbox로
            f["slots"]["check"] = len(slots["check"])
    if interest:
        c = interest.get("counts") or {}
        f["interest"] = {"new": c.get("picks"), "topical": c.get("topical"), "to_detect": len(interest.get("to_detect") or []),
                         "pick": (interest.get("pick") or {}).get("engine"), "failed": len(interest.get("failed") or {})}
    return f


def funnel_line(f):
    """실행 요약 한 줄 — 데스크톱 `_summarize_detect`와 run_detect가 같이 쓴다.
    관문이 판정 못 한 건수(모르는 기술 · 분류 불가 · 팀원 스택)를 같은 줄에 보이고, 비율이 기준을 넘으면 경고를 붙인다 (HYO-122 ⑤ — 조용히 빠지지 않게).
    gate_counts가 없는 예전 funnel.json은 예전 줄 그대로."""
    cap = f" ({f['cap']})" if f.get("cap") else ""
    kept = f"관문 남김 {f.get('kept')}"
    gc = f.get("gate_counts")
    if gc:
        kept += (f" (모르는 기술 {gc['unknown']} · 분류 불가 {gc['unresolved']} · 팀원 스택 {gc['other_stack']}"
                 + (f" · 스택에서 뺌 {gc['retired']}" if gc.get("retired") else "") + (f" · 오류 {gc['error']}" if gc.get("error") else "") + ")")
    stale = f" (한 달 넘은 changelog 블록 뺌 {f['stale']})" if f.get("stale") else ""
    pre = f" · 프리릴리스 뺌 {f['prerelease']}" if f.get("prerelease") else ""   # 알파 · 베타 · rc — 목록에만 (HYO-298)
    line = f"수집 {f.get('items')}{stale} → 레인 A {f.get('lane_a')} → {kept}{pre} → detect 입력 {f.get('to_detect')}{cap}"
    if f.get("slots"):
        s = f["slots"]
        line += (f" · 자리 질의 후보 {s['candidates']} → 출시 {s['releases']} → 목록 {s['listed']} (detect {s['to_detect']}"
                 + (f" · 확인 필요 {s['check']}" if s.get("check") else "") + ")")
    if f.get("interest"):
        n = f["interest"]
        line += f" · 관심사 질의 새것 {n['new']} (detect {n['to_detect']}" + (f", 실패 {n['failed']}" if n.get("failed") else "") + ")"
    if f.get("alarm"):
        a = f["alarm"]
        line += f" · 경보 그물 {a['net']} (관문 남김 {a['kept']} · 관문이 모르는 기술 {a['unknown']}) · 우리 스택 아님 {a['not_ours']}"
    if f.get("links"):
        line += f" · 1차 출처 링크 {f['links']['fetched']}/{f['links']['total']} 받음"
    if f.get("cards"):
        line += f" · 모델 카드 {f['cards']['fetched']}/{f['cards']['total']} 받음"
    if f.get("union"):
        u = f["union"]
        line += f" · 스킬 줄 {u['found']} (겹침 {u['both']} · 스킬만 {u['skill_only']} → 관문 남김 {u['kept']} · detect {u['to_detect']})"
    if gc and gc.get("warn"):
        line += (f" — 경고: 관문이 판정 못 한 소식 {gc['ratio']:.0%} (모르는 기술+분류 불가 / 팀원 스택 뺀 레인 A — 기준 {gc['warn_ratio']:.0%}, 잠정)")
    return line


def _domain(host):
    return ".".join(host.lower().split(".")[-2:])


def official_domains(path=VENDORS):
    """벤더 페이지 주소의 등록 도메인(끝 두 마디) — 커뮤니티 글의 링크가 1차 출처인지 가르는 기준 (HYO-174)."""
    import yaml
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    return {_domain(url_key(f["url"]).split("/")[0]) for v in (data.get("vendors") or {}).values()
            for f in v.get("feeds") or [] if f.get("url")}


def link_type(url, domains):
    """링크 → release_note · official_doc · None(받지 않는다 — R2)."""
    key = url_key(url)
    if _GH_RELEASES.match(key):
        return "release_note"
    host = key.split("/")[0]
    return "official_doc" if host and _domain(host) in domains else None


def primary_links(item, domains):
    """커뮤니티 항목이 가리키는 1차 출처 → [(url_key, source_type)] 최대 LINKS_PER_ITEM개. HN 글은 url이 곧 바깥 링크라 url도 본다."""
    seen, out = set(), []
    for u in [item.get("url"), *(item.get("links") or [])]:
        key, st = url_key(u), link_type(u or "", domains)
        if key and key not in seen and st:
            seen.add(key)
            out.append((key, st))
    return out[:LINKS_PER_ITEM]


def fetch_primary(item, fetcher, domains):
    """커뮤니티 항목이 가리키는 1차 출처를 받는다 → [{url, source_type, status, text?}] (받은 것만 text). 쓰지는 않는다 — `freeze_links`가 쓴다."""
    from .revisit_feed import page_text
    docs = []
    for key, st in primary_links(item, domains):
        code, body = fetcher.get("https://" + key)
        text = page_text(body) if code == 200 else ""
        status = 200 if text else (code if isinstance(code, int) and code != 200 else "fetch_error")
        docs.append({"url": key, "source_type": st, "status": status, **({"text": text} if text else {})})
    return docs


def freeze_links(docs, n, out, index):
    """받은 1차 출처를 items/F{n}-L{k}.md로 얼린다 → [{url, source_type, status}]. 같은 url이면 받은 문서가 이긴다(HN 글 본문보다) ·
    못 받으면 index에 실제 상태만 — 이미 있는 항목은 덮지 않는다 (revisit_feed와 같다)."""
    rows = []
    for k, d in enumerate(docs, 1):
        key, st = d["url"], d["source_type"]
        if d.get("text"):
            name = f"items/F{n:02d}-L{k}.md"
            (out / name).write_text(f"# {key}\n\n{d['text']}\n", encoding="utf-8", newline="\n")
            index[key] = {"source_type": st, "file": name}
        else:
            index.setdefault(key, {"source_type": st, "status": d["status"]})
        rows.append({"url": key, "source_type": st, "status": d["status"]})
    return rows


def fetch_links(item, n, out, index, fetcher, domains):
    """1차 출처를 받아 얼린다 (HYO-174) → [{url, source_type, status}]."""
    return freeze_links(fetch_primary(item, fetcher, domains), n, out, index)


def links_note(rows):
    if not rows:
        return ""
    lines = ["1차 출처 링크 (이 글이 가리킨 곳 — snapshot_fetch로 연다):"]
    lines += [f"- https://{r['url']} ({r['source_type']}" + (")" if r["status"] == 200 else f", 받지 못함 {r['status']})") for r in rows]
    return "\n".join(lines)


def slot_hits(slots, item_id):
    """항목이 든 자리 전부 → [{slot, name, repo, role, component, fit, reason, model}] (자리 순). slot_picks는 처음 자리 하나만 남긴다 — detect에는 전부 넘긴다 (HYO-205).
    model = 자리 질의가 그 출시에 붙인 모델 이름 (HYO-206 — detect가 실행마다 다른 이름을 붙였다: EmbeddingGemma / EmbeddingGemma 2 / embeddinggemma-2.
    이름은 앞 단계가 한 번 정한 것을 쓴다). 예전 slots.json에는 없다 — None. component = 자리 설정의 component 칸 (HYO-219) — 없으면 []."""
    out = []
    for slot, xs in ((slots or {}).get("per_slot") or {}).items():
        for x in xs:
            if x["id"] == item_id:
                out.append({"slot": slot, "name": (slots.get("slot_names") or {}).get(slot), "repo": (slots.get("slot_repos") or {}).get(slot),
                            "role": (slots.get("slot_roles") or {}).get(slot), "component": list((slots.get("slot_components") or {}).get(slot) or []),
                            "fit": x["fit"], "reason": x["reason"], "model": x.get("model")})
    return out


def check_item(item, snap_dir=None):
    """「확인 필요」 한 줄이 나중에 detect 한 건이 될 때 필요한 소식 칸 (HYO-245). 전문은 지금 풀어 둔다(meta.text_file → text) —
    화면이 고를 때는 그 주 스냅숏이 없을 수 있다."""
    out = {k: item[k] for k in CHECK_ITEM_FIELDS if item.get(k) is not None}
    meta = item.get("meta") or {}
    if not out.get("text") and meta.get("text_file") and snap_dir:
        p = Path(snap_dir) / meta["text_file"]
        if p.exists():
            out["text"] = p.read_text(encoding="utf-8")
    return out


def check_rows(slots, by_id, snap_dir=None, fetcher=None, domains=()):
    """slots.json의 check → check.json의 items (HYO-245). 자리 id에 이름 · repo · 역할을 붙이고 소식 칸(check_item)을 담는다.
    커뮤니티 글은 fetcher가 있으면 1차 출처를 지금 받아 item.primary에 얼린다 (HYO-174와 같은 규칙 — 화면에서 고를 때는 받지 않는다).
    스냅숏에 없는 id는 뺀다 → (줄, 빠진 id)."""
    names, repos, roles, comps = ((slots or {}).get(k) or {} for k in ("slot_names", "slot_repos", "slot_roles", "slot_components"))
    rows, missing = [], []
    for x in (slots or {}).get("check") or []:
        item = by_id.get(x["id"])
        if item is None:
            missing.append(x["id"])
            continue
        rec = {k: x.get(k) or "" for k in ("id", "title", "url", "source", "model", "reason", "switch")}
        rec["slots"] = [{"id": s, "name": names.get(s), "repo": repos.get(s), "role": roles.get(s), "component": list(comps.get(s) or [])}
                        for s in x.get("slots") or []]
        if x.get("also"):  # 같은 모델로 접힌 다른 글 — 기각하면 같이 기억한다
            rec["also"] = list(x["also"])
        rec["item"] = check_item(item, snap_dir)
        if fetcher and slot_entry(item)["source_type"] == "community":
            rec["item"]["primary"] = fetch_primary(item, fetcher, domains)
        if fetcher and hf_model_id(item):       # 모델 카드도 지금 받아 얼린다 (HYO-259)
            rec["item"]["card"] = hf_card(item, fetcher)
        rows.append(rec)
    return rows, missing


def check_input(rec, out_dir):
    """「확인 필요」 한 줄(check.json의 items 하나) → detect 한 건짜리 입력 폴더 (HYO-245 — 데스크톱 「초안 만들기」). 모양은 build와 같다
    (feed.json · index.json · items/ · search.json · gate.json). gate.json에 그 줄의 자리(repo · 역할 · 모델 이름)를 적는다 — 제품 detect가
    candidate_for로 받아 거르기가 다시 빼지 못한다 (HYO-205). 얼려 둔 1차 출처는 F01-L{k}로. → feed 칸 하나"""
    out = Path(out_dir)
    (out / "items").mkdir(parents=True, exist_ok=True)
    item = rec["item"]
    entry, body = slot_entry(item), body_of(item)
    card = item.get("card") or hf_card(item, None)   # 얼려 둔 카드 — 없으면(예전 check.json) 「받지 않았다」와 표시값
    if card and hf_model_id(item):
        entry["summary"] = (entry["summary"] + "\n\n" + card_summary(item, card)).strip()
        body += "\n" + card_body(item, card)
    if model_ids(item):
        entry["model"] = model_ids(item)   # 판을 가르는 값 (HYO-287)
    index = {url_key(item["url"]): {"source_type": entry["source_type"], "file": "items/F01.md"}}
    rows = freeze_links(item.get("primary") or [], 1, out, index)
    if rows:
        entry["summary"] = (entry["summary"] + "\n\n" + links_note(rows)).strip()
        body += "\n" + links_note(rows) + "\n"
    (out / "items" / "F01.md").write_text(body, encoding="utf-8", newline="\n")
    hits = [{"slot": s["id"], "name": s.get("name"), "repo": s.get("repo"), "role": s.get("role"), "component": list(s.get("component") or []), "fit": 1,
             "reason": rec.get("reason") or "", "model": rec.get("model") or None} for s in rec.get("slots") or []]
    why = {item["url"]: {"id": item["id"], "reason": "자리 질의 확인 필요 → 사람이 초안을 골랐다: " + (rec.get("reason") or ""),
                         "kept_by": [], "shown": True, "check": True, "slots": hits}}
    write_json(out / "feed.json", [entry])
    write_json(out / "index.json", index)
    write_json(out / "search.json", [])
    write_json(out / "gate.json", why)
    return entry


def choose(lane_a, slots, all_kept=False, interest=None, by_id=None):
    """detect로 갈 항목 — 관문 몫(select) + 자리 질의 top-k + 관심사 질의 주 10건 + 경보 그물의 관문이 모르는 기술.
    by_id(항목 id → 수집 항목)가 있으면 프리릴리스를 뺀다 (HYO-298). 탈락 추적의 재생(pipeline.trace --now)도 이 함수를 쓴다."""
    chosen = _choose(lane_a, slots, all_kept, interest)
    if by_id is None:
        return chosen
    return [e for e in chosen if not is_prerelease(by_id.get(e["id"]))]


def prerelease_ids(lane_a, slots, by_id, all_kept=False, interest=None):
    """프리릴리스라 detect에 안 넣은 항목 id (HYO-298) — 관문이 남긴 것(목록에만 남김) + 다른 길로 detect에 갈 뻔한 것. 깔때기가 센다."""
    kept = [e["id"] for e in lane_a if e.get("prerelease") and (e.get("gate") or {}).get("keep")]
    picked = [e["id"] for e in _choose(lane_a, slots, all_kept, interest) if is_prerelease(by_id.get(e["id"]))]
    return list(dict.fromkeys(kept + picked))


def _choose(lane_a, slots, all_kept=False, interest=None):
    chosen = select(lane_a, all_kept)
    taken = {e["id"] for e in chosen}
    for sid, (slot, x) in slot_picks(slots).items():   # 자리 질의 top-k (HYO-168) — 관문이 이미 넣은 항목이면 한 번만
        if sid not in taken:
            chosen.append({"id": sid, "slot": slot, "slot_hit": x})
            taken.add(sid)
    for p in (interest or {}).get("to_detect") or []:  # 관심사 질의 주 10건 (HYO-187) — 앞에서 이미 넣은 항목이면 한 번만
        if p["id"] not in taken:
            chosen.append({"id": p["id"], "interest": p["interest"], "interest_hit": p})
            taken.add(p["id"])
    for e, rep in alarm_unknown(lane_a):               # 경보 그물 · 관문이 모르는 기술 (HYO-170) — 이름 묶음마다 하나
        if e["id"] == rep and e["id"] not in taken:
            chosen.append({**e, "alarm_unknown": True})
            taken.add(e["id"])
    return chosen


def build(run_dir, out_dir, snapshot=None, all_kept=False, fetcher=None):
    """fetcher가 있으면 커뮤니티 항목의 1차 출처 링크를 받는다 (HYO-174) — 없으면(테스트 · --no-fetch) 받지 않는다."""
    run_dir, out = Path(run_dir), Path(out_dir)
    manifest = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    if not isinstance(manifest.get("lane_a_gate"), dict):
        raise SystemExit(f"{run_dir}는 관문 없이 돌린 결과다 — profile_filter run에 --gate·--tiers를 준다")
    lane_a = json.loads((run_dir / "lane_a.json").read_text(encoding="utf-8"))
    slots = json.loads((run_dir / SLOTS).read_text(encoding="utf-8")) if (run_dir / SLOTS).exists() else None
    interest = json.loads((run_dir / INTEREST).read_text(encoding="utf-8")) if (run_dir / INTEREST).exists() else None
    snap = Path(snapshot or manifest["snapshot"])
    from . import union  # 합집합(HYO-167 D6) — 관문 · 자리 질의가 읽은 스킬만 항목. 꺼져 있으면 빈 목록
    by_id = {it["id"]: it for it in read_items(snap) + union.extra_items(run_dir)}
    chosen = choose(lane_a, slots, all_kept, interest, by_id)
    pre = prerelease_ids(lane_a, slots, by_id, all_kept, interest)
    alarm_info = json.loads((run_dir / ALARM).read_text(encoding="utf-8")) if (run_dir / ALARM).exists() else None
    missing = [e["id"] for e in chosen if e["id"] not in by_id]
    if missing:
        raise SystemExit(f"스냅숏 {snap}에 없는 항목 {len(missing)}개 (다른 주의 run인가?): {missing[:3]}")
    snap_dir = snap if snap.is_dir() else snap.parent
    (out / "items").mkdir(parents=True, exist_ok=True)
    feed, index, why = [], {}, {}
    kin, adv_kin = alarm_kin(lane_a), advisory_kin(lane_a)
    domains = official_domains() if fetcher else set()
    links, cards = [], []
    for i, e in enumerate(chosen, 1):
        item = by_id[e["id"]]
        entry = (slot_entry(item) if e.get("slot") else interest_entry(item) if e.get("interest") else
                 alarm_entry(item) if e.get("alarm") else feed_entry(item))
        body = body_of(item, snap_dir)
        card = hf_card(item, fetcher)
        if card:        # Hugging Face 모델 — 제목만 넘기지 않는다 (HYO-259)
            entry["summary"] = (entry["summary"] + "\n\n" + card_summary(item, card)).strip()
            body += "\n" + card_body(item, card)
            cards.append(card)
        if model_ids(item):
            entry["model"] = model_ids(item)   # 판을 가르는 값 (HYO-287)
        index[url_key(item["url"])] = {"source_type": entry["source_type"], "file": f"items/F{i:02d}.md"}
        if fetcher and entry["source_type"] == "community":
            rows = fetch_links(item, i, out, index, fetcher, domains)
            links += rows
            if rows:
                entry["summary"] = (entry["summary"] + "\n\n" + links_note(rows)).strip()
                body += "\n" + links_note(rows) + "\n"
        if e.get("alarm"):      # 경보 글 (HYO-170 나 리뷰) · OSV 공지 (HYO-170 다) — 접힌 것을 대표 입력에
            note = kin_note([by_id[k] for k in kin.get(e["id"], []) if k in by_id])
        else:
            note = folded_note([by_id[k] for k in adv_kin.get(e["id"], []) if k in by_id], "같은 패키지의 다른 보안 공지 (이 공지로 접혔다 — 우리 버전 해당분)")
        if note:
            entry["summary"] = (entry["summary"] + "\n\n" + note).strip()
            body += "\n" + note
        name = f"items/F{i:02d}.md"
        (out / name).write_text(body, encoding="utf-8", newline="\n")
        feed.append(entry)
        if e.get("slot"):
            x = e["slot_hit"]
            why[item["url"]] = {"id": e["id"], "reason": f"자리 {slots['slot_names'].get(e['slot']) or e['slot']} · 적합도 {x['fit']}: {x['reason']}",
                                "kept_by": [], "shown": True, "slot": e["slot"], "fit": x["fit"]}
        elif e.get("interest"):
            x = e["interest_hit"]
            why[item["url"]] = {"id": e["id"], "reason": f"관심사 {x.get('topic') or e['interest']} · 새것 {x.get('order')}번: {x.get('reason')}",
                                "kept_by": [], "shown": True, "interest": e["interest"]}
        elif e.get("alarm_unknown"):
            why[item["url"]] = {"id": e["id"], "reason": "경보 그물 · 관문이 모르는 기술 (" + ", ".join(e["alarm"]) + ")", "kept_by": [],
                                "shown": True, "alarm": e["alarm"]}
        else:
            g = e["gate"]
            why[item["url"]] = {"id": e["id"], "reason": g.get("reason"), "kept_by": g.get("kept_by") or [], "shown": e.get("shown")}
        hits = slot_hits(slots, e["id"])
        if hits:  # 이 소식을 후보로 고른 자리 전부 (관문으로 온 소식이 자리에도 들었으면 같이) — detect가 읽는다 (HYO-205)
            why[item["url"]]["slots"] = hits
    f = funnel(manifest, lane_a, chosen, slots, alarm_info, interest)
    if pre:
        f["prerelease"] = len(pre)
    if links:
        f["links"] = {"total": len(links), "fetched": sum(1 for r in links if r["status"] == 200)}
    if cards and fetcher:
        f["cards"] = {"total": len(cards), "fetched": sum(1 for c in cards if c["status"] == "ok")}
    u = union.funnel_info(run_dir, lane_a, [e["id"] for e in chosen])
    if u:
        f["union"] = u
    write_json(out / "feed.json", feed)
    write_json(out / "index.json", index)
    write_json(out / "search.json", [])
    write_json(out / "funnel.json", f)
    write_json(out / "gate.json", why)
    wl = week_list(lane_a, slots, {e["id"] for e in chosen}, alarm_info)
    write_json(out / LIST, wl)
    if (slots or {}).get("check"):  # 「확인 필요」 (HYO-245) — 화면 Inbox가 읽는다. 없으면 지난 실행이 남긴 파일도 지운다
        rows, missing = check_rows(slots, by_id, snap_dir, fetcher, domains)
        write_json(out / CHECK, {"week": snap_dir.name, "made_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
                                 "items": rows, **({"missing": missing} if missing else {})})
    else:
        (out / CHECK).unlink(missing_ok=True)
    try:   # 탈락 추적 (HYO-171) — 보조 기록이다. 실패해도 detect 입력 · 게시는 그대로 (리뷰 11/4: 사슬을 멈추지 않게)
        lane_b = {p.name[len("lane_b."):-len(".json")]: json.loads(p.read_text(encoding="utf-8")) for p in sorted(run_dir.glob("lane_b.*.json"))}
        slots_raw = json.loads((run_dir / "slots-raw.json").read_text(encoding="utf-8")) if (run_dir / "slots-raw.json").exists() else None
        trace.write(out / trace.TRACE, trace.build(list(by_id.values()), lane_a=lane_a, lane_b=lane_b, manifest=manifest, alarm_info=alarm_info,
                                                   slots=slots, slots_raw=slots_raw, feed=feed, week_list=wl))
    except Exception as e:  # noqa: BLE001
        f["trace_error"] = f"{type(e).__name__}: {str(e)[:200]}"
        write_json(out / "funnel.json", f)
        print(f"  주의: 탈락 추적 파일을 못 썼다 — detect 입력은 그대로 ({f['trace_error']})", file=sys.stderr)
    if (run_dir / BASIS).exists():
        (out / BASIS).write_bytes((run_dir / BASIS).read_bytes())
    return f


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="pipeline.detect_feed", description=__doc__.split("\n")[0])
    ap.add_argument("--run", required=True, help="profile_filter run --gate의 결과 폴더 (run.json · lane_a.json)")
    ap.add_argument("--out", required=True, help="detect가 읽을 스냅숏 폴더 (RADAR_SNAPSHOT_DIR)")
    ap.add_argument("--snapshot", help="주차 폴더 (기본: run.json에 적힌 것)")
    ap.add_argument("--all-kept", action="store_true", help="주당 상한에 잘린 것까지 넣는다")
    ap.add_argument("--no-fetch", action="store_true", help="커뮤니티 항목의 1차 출처 링크(HYO-174)와 모델 카드(HYO-259)를 받지 않는다")
    a = ap.parse_args(argv)
    fetcher = None
    if not a.no_fetch:
        from collector.fetch import Fetcher
        fetcher = Fetcher()
    f = build(a.run, a.out, a.snapshot, a.all_kept, fetcher)
    print(funnel_line(f))
    print(f"-> {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
