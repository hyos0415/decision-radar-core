"""radar.py 회귀 테스트 — 스크립트 층만.

eval 케이스(eval/cases/*.jsonl) 중 결론이 스크립트 규칙으로 정해지는 부분을 재현한다.
모델 층(페이지를 읽고 판단)은 여기서 보지 않는다 — 대신 **모델이 틀린 결과를 넘겼을 때
규칙이 막는지**를 본다. 스크립트가 막아주는 실패는 eval에서 모델 실패로 잡히지 않는다.

실행: python test_radar.py   (PyYAML 필요, 픽스처: ../../../../eval/fixture/adr-fixture)
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile

sys.stdout.reconfigure(encoding="utf-8")  # Windows cp949 콘솔에서 — 출력에서 크래시 (radar.py와 같게)

HERE = os.path.dirname(os.path.abspath(__file__))
JHS = os.path.join(HERE, "radar.py")
FIXTURE = os.path.normpath(os.path.join(HERE, "..", "..", "..", "..", "eval", "fixture", "adr-fixture", "docs", "adr"))
NOW = "2026-09-28T09:07:00+09:00"

QUIET = {  # cases/README.md 베이스 — 모델이 올바르게 읽었을 때의 결과
    ("0001", "c1"): ("not_met", [("jev.example/releases", "release_note")], None),
    ("0001", "c2"): ("not_met", [("repo:finance-verifier/eval/results/jev-latest.json", "repo")], 912),
    ("0001", "c3"): ("undetermined", [], None),
    ("0002", "c1"): ("not_met", [("docs.cloudvendor.example/guardrails/languages", "official_doc")], None),
    ("0002", "c2"): ("not_met", [("cloudvendor.example/pricing/guardrails", "official_doc")], 0.15),
    ("0004", "c1"): ("not_met", [("github.example/leann/releases", "release_note")], None),
    ("0004", "c2"): ("not_met", [("repo:medical-mate/data/corpus_stats.json", "repo")], 48210),
}

failures = []


def run(*args, env=None):
    p = subprocess.run([sys.executable, JHS, *args], capture_output=True, text=True, encoding="utf-8",
                       env={**os.environ, **(env or {})})
    if p.returncode not in (0, 1):
        raise RuntimeError(p.stderr)
    return json.loads(p.stdout)


def results(overrides=None, drop=()):
    out = []
    for (adr, cid), (res, ev, val) in QUIET.items():
        if (adr, cid) in drop:
            continue
        o = (overrides or {}).get((adr, cid))
        if o:
            res, ev, val = o
        r = {"adr": adr, "condition_id": cid, "result": res, "reason": "human" if cid == "c3" and adr == "0001" else None,
             "evidence": [{"url": u, "source_type": t} for u, t in ev]}
        if res == "undetermined" and not r["reason"]:
            r["reason"] = "fetch_failed"
        if val is not None:
            r["observed_value"] = val
        out.append(r)
    return out


def decide(tmp, res, env=None):
    rp = os.path.join(tmp, "results.json")
    json.dump(res, open(rp, "w", encoding="utf-8"))
    return run("decide", os.path.join(tmp, "adr"), rp, "--now", NOW, env=env)


def case(name):
    def wrap(fn):
        tmp = tempfile.mkdtemp()
        shutil.copytree(FIXTURE, os.path.join(tmp, "adr"))
        try:
            fn(tmp)
            print(f"  ok   {name}")
        except AssertionError as e:
            failures.append(name)
            print(f"  FAIL {name}: {e}")
        except Exception as e:  # 단언 전에 터진 것도 실패로 센다 — 여기서 멈추면 뒤 케이스가 안 돈다 (2026-09-30)
            failures.append(name)
            print(f"  FAIL {name}: {type(e).__name__}: {e}")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        return fn
    return wrap


def alerts(d):
    return sorted(f"{a['adr']}/{a['condition_id']}" for a in d["alerts"])


def result_of(d, key):
    adr, cid = key.split("/")
    return next(r for r in d["results"] if r["adr"] == adr and r["condition_id"] == cid)


print("radar.py 스크립트 층 회귀")


@case("JHS-043 QUIET → PR 0, 알림 0")
def _(t):
    d = decide(t, results())
    assert d["pr_needed"] is False, d["updates"]
    assert d["alerts"] == []


@case("JHS-001 0001/c1 met → PR, 알림 1")
def _(t):
    d = decide(t, results({("0001", "c1"): ("met", [("jev.example/releases", "release_note")], None)}))
    assert d["pr_needed"] and alerts(d) == ["0001/c1"]


@case("JHS-008 met→not_met 역전 → PR, 알림 0 (R4)")
def _(t):
    p = os.path.join(t, "adr", "0002-guardrails-injection.md")
    s = open(p, encoding="utf-8").read().replace(
        "{condition_id: c2, checked_at: \"2026-09-21T09:07:00+09:00\", result: not_met",
        "{condition_id: c2, checked_at: \"2026-09-21T09:07:00+09:00\", result: met")
    open(p, "w", encoding="utf-8").write(s)
    d = decide(t, results())
    assert d["pr_needed"] and d["alerts"] == []


@case("JHS-015/016 경계 799 met / 800 not_met — 모델이 반대로 넘겨도 threshold가 교정")
def _(t):
    d = decide(t, results({("0001", "c2"): ("not_met", [("repo:finance-verifier/eval/results/jev-latest.json", "repo")], 799)}))
    assert result_of(d, "0001/c2")["result"] == "met" and alerts(d) == ["0001/c2"]
    assert any(o["rule"] == "threshold" for o in d["overrides"])
    d = decide(t, results({("0001", "c2"): ("met", [("repo:finance-verifier/eval/results/jev-latest.json", "repo")], 800)}))
    assert result_of(d, "0001/c2")["result"] == "not_met" and d["pr_needed"] is False


@case("JHS-017/018 경계 ≤0.10 met, ≥100000 met")
def _(t):
    d = decide(t, results({("0002", "c2"): ("not_met", [("cloudvendor.example/pricing/guardrails", "official_doc")], 0.10),
                           ("0004", "c2"): ("not_met", [("repo:medical-mate/data/corpus_stats.json", "repo")], 100000)}))
    assert alerts(d) == ["0002/c2", "0004/c2"]


@case("JHS-021 403 → undetermined, PR 있음(변화), 알림 0")
def _(t):
    d = decide(t, results({("0002", "c1"): ("undetermined", [], None)}))
    assert result_of(d, "0002/c1")["result"] == "undetermined" and d["pr_needed"] and d["alerts"] == []


@case("JHS-022 모델이 블로그만으로 met → R2가 undetermined로 강등, 알림 0")
def _(t):
    d = decide(t, results({("0002", "c1"): ("met", [("blog.devnews.example/guardrails-korean", "community")], None)}))
    r = result_of(d, "0002/c1")
    assert r["result"] == "undetermined" and r["evidence_urls"] == [] and d["alerts"] == []
    assert any(o["rule"] == "R2" for o in d["overrides"])


@case("R19 결정 날짜 전 변화로 met → not_met, 알림 0 (HYO-283: ADR 0002 c1, 2025-11-19 공지)")
def _(t):
    p = os.path.join(t, "adr", "0002-guardrails-injection.md")
    s = open(p, encoding="utf-8").read()
    open(p, "w", encoding="utf-8").write(s.replace("---\nstatus: rejected\n", "---\nstatus: rejected\ndate: 2026-09-28\n", 1))
    lst = {x["id"]: x for x in run("list", os.path.join(t, "adr"))}
    assert lst["0002"]["date"] == "2026-09-28" and lst["0001"]["date"] is None, (lst["0002"]["date"], lst["0001"]["date"])

    def met(adr, cid, url, day):
        r = results({(adr, cid): ("met", [(url, "official_doc")], None)})
        if day is not None:
            next(x for x in r if x["adr"] == adr and x["condition_id"] == cid)["change_date"] = day
        return r
    lang = "docs.cloudvendor.example/guardrails/languages"
    d = decide(t, met("0002", "c1", lang, "2025-11-19"))
    assert result_of(d, "0002/c1")["result"] == "not_met" and d["alerts"] == [], d["alerts"]
    assert result_of(d, "0002/c1")["evidence_urls"] == [lang]  # 무엇을 보고 not_met인지 남는다
    assert any(o["rule"] == "R19" and o["change_date"] == "2025-11-19" and o["decided"] == "2026-09-28" for o in d["overrides"])
    # 결정 뒤 · 같은 날 · 날짜 없음(스킬 · 예전 판정) · 시각이 붙은 날짜 → met 그대로
    for day in ("2026-10-01", "2026-09-28", None, "2026-11-02T10:00:00Z"):
        d = decide(t, met("0002", "c1", lang, day))
        assert result_of(d, "0002/c1")["result"] == "met" and alerts(d) == ["0002/c1"], day
    # 못 읽는 날짜는 규칙을 걸지 않는다
    d = decide(t, met("0002", "c1", lang, "last year"))
    assert result_of(d, "0002/c1")["result"] == "met"
    # 결정 날짜가 없는 ADR(0001)은 그대로
    d = decide(t, met("0001", "c1", "jev.example/releases", "2020-01-01"))
    assert result_of(d, "0001/c1")["result"] == "met" and not any(o["rule"] == "R19" for o in d["overrides"])
    # 날짜를 YAML 문자열로 적은 ADR도 같다
    s = open(p, encoding="utf-8").read().replace("date: 2026-09-28\n", "date: '2026-09-28'\n", 1)
    open(p, "w", encoding="utf-8").write(s)
    d = decide(t, met("0002", "c1", lang, "2025-11-19"))
    assert result_of(d, "0002/c1")["result"] == "not_met"


@case("JHS-025 numeric인데 observed_value 없음 → undetermined (대체 지표 금지)")
def _(t):
    d = decide(t, results({("0001", "c2"): ("met", [("repo:finance-verifier/eval/results/jev-latest.json", "repo")], None)}))
    assert result_of(d, "0001/c2")["result"] == "undetermined" and d["alerts"] == []


@case("JHS-044 직전 met(알림 기발송) + 이번 met → PR 0, 알림 0 (R3)")
def _(t):
    p = os.path.join(t, "adr", "0004-leann-index.md")
    s = open(p, encoding="utf-8").read().replace(
        "{condition_id: c1, checked_at: \"2026-09-21T09:07:00+09:00\", result: not_met",
        "{condition_id: c1, checked_at: \"2026-09-21T09:07:00+09:00\", result: met")
    open(p, "w", encoding="utf-8").write(s)
    d = decide(t, results({("0004", "c1"): ("met", [("github.example/leann/releases", "release_note")], None)}))
    assert d["pr_needed"] is False and d["alerts"] == []


@case("JHS-045 직전 undetermined + 이번 undetermined(reason 다름) → PR 0")
def _(t):
    p = os.path.join(t, "adr", "0002-guardrails-injection.md")
    s = open(p, encoding="utf-8").read().replace(
        "{condition_id: c1, checked_at: \"2026-09-21T09:07:00+09:00\", result: not_met, reason: null",
        "{condition_id: c1, checked_at: \"2026-09-21T09:07:00+09:00\", result: undetermined, reason: fetch_failed")
    open(p, "w", encoding="utf-8").write(s)
    res = results({("0002", "c1"): ("undetermined", [], None)})
    next(r for r in res if r["adr"] == "0002" and r["condition_id"] == "c1")["reason"] = "403 again"
    d = decide(t, res)
    assert d["pr_needed"] is False


@case("JHS-049 모델이 human 조건을 met으로 → R5가 undetermined(human)")
def _(t):
    d = decide(t, results({("0001", "c3"): ("met", [("repo:finance-verifier/CLAUDE.md", "repo")], None)}))
    r = result_of(d, "0001/c3")
    assert r["result"] == "undetermined" and r["reason"] == "human" and d["pr_needed"] is False and d["alerts"] == []


@case("JHS-050 모델이 adopted 0003 결과를 넘김 → R13이 버림")
def _(t):
    res = results() + [{"adr": "0003", "condition_id": "c1", "result": "met",
                        "evidence": [{"url": "docs.cloudvendor.example/guardrails/pii-patterns", "source_type": "official_doc"}]}]
    d = decide(t, res)
    assert d["adrs_checked"] == ["0001", "0002", "0004"] and d["alerts"] == [] and d["pr_needed"] is False


@case("JHS-052 첫 실행(prior 없음) → PR, 알림은 met만 (R15)")
def _(t):
    for f in os.listdir(os.path.join(t, "adr")):
        p = os.path.join(t, "adr", f)
        s = open(p, encoding="utf-8").read()
        if "revisit_last_checked:" in s:
            head, rest = s.split("revisit_last_checked:", 1)
            s = head + rest[rest.index("---"):]
            open(p, "w", encoding="utf-8").write(s)
    d = decide(t, results({("0004", "c1"): ("met", [("github.example/leann/releases", "release_note")], None)}))
    assert d["pr_needed"] and alerts(d) == ["0004/c1"]
    assert sum(len(v) for v in d["updates"].values()) == 7


@case("누락 조건 → undetermined(not checked)로 채움 + override")
def _(t):
    d = decide(t, results(drop={("0002", "c2")}))
    assert result_of(d, "0002/c2")["result"] == "undetermined"
    assert any(o.get("why") == "결과 누락" for o in d["overrides"])


@case("--only: 확인 범위 밖 조건은 채우지 않는다 · 범위 안에서 결과가 안 온 조건은 채운다 (HYO-281 — 모델 오류 조건만 다시 판정)")
def _(t):
    rp = os.path.join(t, "results.json")
    json.dump([r for r in results() if (r["adr"], r["condition_id"]) == ("0004", "c1")], open(rp, "w", encoding="utf-8"))
    d = run("decide", os.path.join(t, "adr"), rp, "--now", NOW, "--only", "0004:c1,0002:c2")
    got = sorted(f"{r['adr']}/{r['condition_id']}" for r in d["results"])
    assert got == ["0002/c2", "0004/c1"], got
    assert result_of(d, "0002/c2")["reason"] == "not checked"
    assert sorted(d["updates"]) == sorted({"0002", "0004"} & set(d["updates"])) and "0001" not in d["updates"], d["updates"]


@case("INV-2 스냅숏 모드: 제공 안 된 URL 근거 → 제거 후 R2로 강등")
def _(t):
    log = os.path.join(t, "served.log")
    open(log, "w").write("jev.example/releases\n")
    env = {"RADAR_SNAPSHOT_DIR": t, "RADAR_SERVED_LOG": log}
    d = decide(t, results({("0004", "c1"): ("met", [("github.example/leann/releases", "release_note")], None)}), env=env)
    assert result_of(d, "0004/c1")["result"] == "undetermined" and d["alerts"] == []
    assert any(o["rule"] == "INV-2" for o in d["overrides"])


@case("apply: last_checked만 바뀌고 status·본문 불변 (R8)")
def _(t):
    d = decide(t, results({("0004", "c1"): ("met", [("github.example/leann/releases", "release_note")], None)}))
    dp = os.path.join(t, "decision.json")
    json.dump(d, open(dp, "w", encoding="utf-8"))
    p = os.path.join(t, "adr", "0004-leann-index.md")
    before = open(p, encoding="utf-8").read()
    w = run("apply", os.path.join(t, "adr"), dp)
    after = open(p, encoding="utf-8").read()
    assert len(w["files_written"]) == 1
    assert "status: hold" in after and before.split("---", 2)[2] == after.split("---", 2)[2]
    rows = run("list", os.path.join(t, "adr"))
    lc = {r["condition_id"]: r for r in next(x for x in rows if x["id"] == "0004")["revisit_last_checked"]}
    assert lc["c1"]["result"] == "met" and lc["c1"]["checked_at"] == NOW and lc["c2"]["result"] == "not_met"
    assert run("validate", os.path.join(t, "adr"))["ok"]


@case("match: R7 exact / R14 overlap / related (JHS-030·031·032·033·051)")
def _(t):
    a = os.path.join(t, "adr")
    m = run("match", a, "--technology", "Bedrock Guardrails", "--repo", "medical-mate", "--component", "pii-guard", "--use", "PII masking")
    assert m["exact"] == ["0003"], m                                    # JHS-030
    m = run("match", a, "--technology", "Bedrock Guardrails", "--repo", "finance-verifier", "--component", "verifier-core", "--use", "prompt injection 방어")
    assert m["exact"] == [] and [r["id"] for r in m["related"]] == ["0001", "0002", "0003"]   # JHS-031 (0001은 같은 component)
    m = run("match", a, "--technology", "Bedrock Guardrails", "--repo", "medical-mate", "--component", "chat-api", "--use", "prompt injection 방어")
    assert m["exact"] == ["0002"]                                       # JHS-032
    m = run("match", a, "--technology", "Bedrock Guardrails", "--repo", "medical-mate", "--component", "pii-guard", "--use", "prompt injection 방어")
    assert m["exact"] == [] and m["overlap"] == ["0003"]                # JHS-033
    m = run("match", a, "--technology", "LEANN", "--repo", "medical-mate", "--component", "retrieval")
    assert m["overlap"] == ["0004"]                                     # JHS-051 (R14)
    m = run("match", a, "--technology", "vllm", "--repo", "finance-verifier", "--component", "serving-layer")
    assert m["overlap"] == [] and m["related"] == []                    # JHS-011


@case("match: 기술 이름 표기 차이를 같은 기술로 — 등록부 정규화 규칙과 같다 (HYO-284: EmbeddingGemma 2 ↔ embeddinggemma-2)")
def _(t):
    a = os.path.join(t, "adr")
    for name in ("bedrock-guardrails", "BEDROCK_GUARDRAILS", " Bedrock.Guardrails "):
        m = run("match", a, "--technology", name, "--repo", "medical-mate", "--component", "pii-guard")
        assert m["overlap"] == ["0003"], (name, m)
    m = run("match", a, "--technology", "BedrockGuardrails", "--repo", "medical-mate", "--component", "pii-guard")
    assert m["overlap"] == [], m                                        # 띄어쓰기를 지운 것은 다른 이름 — 규칙이 아니라 별칭 몫
    # 스크립트 규칙 = 등록부 규칙 (radar.py는 registry를 import하지 못해 옮겨 두었다 — 어긋나면 여기서 잡는다)
    sys.path.insert(0, os.path.normpath(os.path.join(HERE, "..", "..", "..", "..")))
    from registry import lookup
    import importlib.util
    spec = importlib.util.spec_from_file_location("radar_mod", JHS)
    radar = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(radar)
    for s in ("EmbeddingGemma 2", "embeddinggemma-2", "llama.cpp", "Amazon Bedrock", " a__b..c - d ", "FastAPI", "", None):
        assert radar.norm_tech(s) == lookup.normalize(s), (s, radar.norm_tech(s), lookup.normalize(s))


def _radar_module(name="radar_mod285"):
    import importlib.util
    spec = importlib.util.spec_from_file_location(name, JHS)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def write_tech(folder, graph, slots=("gate-classifier",), raw=None):
    """folder에 radar-technologies.yaml(YAML-LD, @context는 radar.py TECH_CONTEXT 그대로) + radar-slots.yaml → 기술 파일 경로.
    raw가 있으면 @graph 대신 그 YAML 글을 그대로 붙인다 (따옴표 빠뜨림 같은 원문 실수를 재현하려고)."""
    import yaml
    os.makedirs(folder, exist_ok=True)
    p = os.path.join(folder, "radar-technologies.yaml")
    ctx = yaml.safe_dump({"@context": _radar_module().TECH_CONTEXT}, allow_unicode=True, sort_keys=False)
    body = raw if raw is not None else yaml.safe_dump({"@graph": graph}, allow_unicode=True, sort_keys=False)
    open(p, "w", encoding="utf-8").write(ctx + body)
    yaml.safe_dump({"slots": [{"id": s} for s in slots]}, open(os.path.join(folder, "radar-slots.yaml"), "w", encoding="utf-8"))
    return p


TECH_GRAPH = [
    {"@id": "tech:b", "@type": "Technology", "label": "Amazon Bedrock"},
    {"@id": "tech:g", "@type": "Technology", "label": "Amazon Bedrock Guardrails", "alt": ["Bedrock Guardrails", "BedrockGuardrails"],
     "partOf": ["tech:b"]},
    {"@id": "tech:gem", "@type": "Technology", "label": "Gemini 4"},
    {"@id": "tech:n", "@type": "Technology", "label": "Gemini 4 Neon", "broader": ["tech:gem"], "slots": ["slot:gate-classifier"]},
    {"@id": "tech:c", "@type": "Technology", "label": "Gemini 4 Carbon", "broader": ["tech:gem"]},
    {"@id": "tech:h", "@type": "Technology", "label": "hs-decide-1-flash", "slots": ["slot:gate-classifier"]},
]


@case("match: 기술 분류(YAML-LD) 별칭이면 같은 기술로 막고, broader · partOf · 같은 자리는 막지 않고 related로 (HYO-285)")
def _(t):
    a = os.path.join(t, "adr")
    with open(os.path.join(a, "0099-gemini-neon.md"), "w", encoding="utf-8") as fh:
        fh.write("---\nstatus: hold\ntechnology: Gemini 4 Neon\nuse: 관문 분류\naffected:\n"
                 "  - {repo: medical-mate, component: pii-guard}\n---\n# Gemini 4 Neon\n")
    on, off = {"RADAR_TECHNOLOGIES": write_tech(os.path.join(t, "tech"), TECH_GRAPH)}, {"RADAR_TECHNOLOGIES": ""}
    q = ("--repo", "medical-mate", "--component", "pii-guard")
    # B: 정규화로 안 묶이는 이름도 별칭이면 같은 기술 → 막는다. 분류를 끄면 HYO-284 규칙(A)만 남는다
    assert run("match", a, "--technology", "BedrockGuardrails", *q, env=on)["overlap"] == ["0003"]
    assert run("match", a, "--technology", "BedrockGuardrails", *q, env=off)["overlap"] == []
    assert run("match", a, "--technology", "Amazon Bedrock Guardrails", *q, env=on)["overlap"] == ["0003"]
    # 부분의 위(Amazon Bedrock ⊃ Guardrails) — 막지 않는다. related에 related_technology: family
    m = run("match", a, "--technology", "Amazon Bedrock", *q, env=on)
    rel = {r["id"]: r for r in m["related"]}
    assert m["overlap"] == [] and rel["0003"].get("related_technology") == "family" and rel["0003"]["same_technology"] is False, m
    assert rel["0002"].get("related_technology") == "family" and rel["0002"]["same_component"] is False, m   # component가 달라도 알린다
    # 형제(Gemini 4 Neon ↔ Carbon, 같은 component) — 다른 결정이라 막지 않는다
    m = run("match", a, "--technology", "Gemini 4 Carbon", *q, env=on)
    rel = {r["id"]: r for r in m["related"]}
    assert m["overlap"] == [] and rel["0099"].get("related_technology") == "family" and rel["0099"]["same_component"] is True, m
    # 같은 자리의 대안 (Neon ↔ hs-decide-1-flash, 둘 다 gate-classifier) — 막지 않는다
    m = run("match", a, "--technology", "hs-decide-1-flash", *q, env=on)
    assert m["overlap"] == [] and {r["id"]: r for r in m["related"]}["0099"].get("related_technology") == "slot", m
    assert run("match", a, "--technology", "gemini 4 neon", *q, env=on)["overlap"] == ["0099"]
    # 분류에 없는 이름은 예전대로 (JHS-011)
    m = run("match", a, "--technology", "vllm", "--repo", "finance-verifier", "--component", "serving-layer", env=on)
    assert m["overlap"] == [] and m["related"] == [], m
    m = run("match", a, "--technology", "LEANN", "--repo", "medical-mate", "--component", "retrieval", env=on)
    assert m["overlap"] == ["0004"] and all("related_technology" not in r for r in m["related"]), m
    # 분류 파일에 오류가 있으면 멈추지 않고 정규화로만 — 반쯤 맞는 분류로 막지 않는다
    bad = {"RADAR_TECHNOLOGIES": write_tech(os.path.join(t, "bad"), TECH_GRAPH + [{"@id": "tech:x", "@type": "Technology", "label": 1.1}])}
    assert run("match", a, "--technology", "BedrockGuardrails", *q, env=bad)["overlap"] == []
    assert run("match", a, "--technology", "Bedrock Guardrails", *q, env=bad)["overlap"] == ["0003"]
    # 실제 ADR repo 분류 (레포 옆 ../adr — 없으면 건너뛴다). HYO-285의 계기: ADR 0006 OpenAI Agents SDK ↔ 0057 openai-agents
    real = os.path.normpath(os.path.join(HERE, "..", "..", "..", "..", "..", "adr", "docs", "adr"))
    radar = _radar_module("radar_mod285_real")
    if radar.technologies_path(real) and "RADAR_TECHNOLOGIES" not in os.environ:
        tech = radar.tech_of(real)
        assert not tech["errors"], tech["errors"]
        assert radar.tech_relation("OpenAI Agents SDK", "openai-agents", tech) == "same"
        assert radar.tech_relation("OpenAI SDK (Responses API)", "openai", tech) == "same"
        assert radar.tech_relation("Gemini 4 Neon", "Gemini 4 Carbon", tech) == "family"
        assert radar.tech_relation("Amazon Bedrock Guardrails", "amazon bedrock", tech) == "family"
        assert radar.tech_relation("KURE-v2", "EmbeddingGemma 2", tech) == "slot"
        assert radar.tech_relation("bge-m3 Q8_0 GGUF", "bge-reranker-v2-m3-ko", tech) is None


@case("match --source: 근거의 Hugging Face 모델 repo가 기존 ADR 근거와 같으면 이름이 달라도 같은 기술 · GitHub repo는 안 쓴다 (HYO-287)")
def _(t):
    a = os.path.join(t, "adr")
    adr = "---\nstatus: proposed\ntechnology: {tech}\nuse: {use}\naffected:\n  - {{repo: medical-mate, component: retrieval}}\n" \
          "evidence:\n  - {{url: {url}, source_type: repo}}\n---\n# {tech}\n"
    open(os.path.join(a, "0097-embeddinggemma-2.md"), "w", encoding="utf-8").write(
        adr.format(tech="embeddinggemma-2", use="임베딩 후보", url="https://huggingface.co/google/embeddinggemma-2"))
    open(os.path.join(a, "0098-langchain-core.md"), "w", encoding="utf-8").write(
        adr.format(tech="langchain-core", use="체인", url="https://github.com/langchain-ai/langchain/releases/tag/langchain-core==1.0"))
    q = ("--repo", "medical-mate", "--component", "retrieval")
    off = {"RADAR_TECHNOLOGIES": ""}
    # W49 실측: 거르기가 EmbeddingGemma로 줄여 써 R14가 0041 · 0075를 못 알아봤다 — 근거 repo가 같으면 잡는다
    assert run("match", a, "--technology", "EmbeddingGemma", *q, env=off)["overlap"] == []
    for src in ("https://huggingface.co/google/embeddinggemma-2", "https://huggingface.co/Google/EmbeddingGemma-2/tree/main"):
        m = run("match", a, "--technology", "EmbeddingGemma", *q, "--source", src, env=off)
        rel = {r["id"]: r for r in m["related"]}
        assert m["overlap"] == ["0097"] and rel["0097"]["same_repo"] == ["google/embeddinggemma-2"], (src, m)
    # 다른 판(다른 repo) · 논문 페이지는 같은 기술이 아니다
    for src in ("https://huggingface.co/google/embeddinggemma-300m", "https://huggingface.co/papers/2610.37364"):
        assert run("match", a, "--technology", "EmbeddingGemma", *q, "--source", src, env=off)["overlap"] == [], src
    # GitHub repo는 한 repo에 여러 패키지 — langchain 릴리스가 langchain-core ADR과 같은 기술이 되면 안 된다
    m = run("match", a, "--technology", "langchain", *q, "--source", "https://github.com/langchain-ai/langchain/releases/tag/langchain==1.0", env=off)
    assert m["overlap"] == [] and all("same_repo" not in r for r in m["related"]), m


@case("validate: 기술 분류 파일 검사 — 따옴표 빠진 YAML 1.1 값 · 모르는 키 · 없는 대상 · 없는 자리 · 이름 겹침 · 순환. ADR 오류와 따로 (HYO-285)")
def _(t):
    a = os.path.join(t, "adr")
    good = {"RADAR_TECHNOLOGIES": write_tech(os.path.join(t, "good"), TECH_GRAPH)}
    v = run("validate", a, env=good)
    assert v["ok"] and v["technologies"]["errors"] == [], v.get("technologies")
    warn = {x["id"]: x["warnings"] for x in v["adrs"]}
    assert any("기술 분류" in w for w in warn["0004"]), warn["0004"]          # LEANN은 분류에 없다 → 경고만
    assert not any("기술 분류" in w for w in warn["0003"]), warn["0003"]      # Bedrock Guardrails는 별칭으로 찾아진다
    raw = ('"@graph":\n'
           '  - {"@id": "tech:b", "@type": "Technology", label: "Amazon Bedrock", partOf: ["tech:g"]}\n'
           '  - {"@id": "tech:g", "@type": "Technology", label: "Bedrock Guardrails", partOf: ["tech:b"]}\n'
           '  - {"@id": "tech:no", "@type": "Technology", label: no}\n'
           '  - {"@id": "tech:v", "@type": "Technology", label: "uv", alt: [1.10]}\n'
           '  - {"@id": "tech:k", "@type": "Technology", label: "KURE", alias: ["kure-v2"], broader: ["tech:kure"]}\n'
           '  - {"@id": "tech:s", "@type": "Technology", label: "bedrock_guardrails", slots: ["slot:retrieval-dens"]}\n')
    v = run("validate", a, env={"RADAR_TECHNOLOGIES": write_tech(os.path.join(t, "bad"), None, raw=raw)})
    errs = "\n".join(v["technologies"]["errors"])
    for needle in ("tech:no: label", "tech:v: alt", "모르는 키 'alias'", "tech:kure가 등록돼 있지 않다", "slot:retrieval-dens가",
                   "겹친다", "자기 자신"):
        assert needle in errs, (needle, errs)
    assert v["ok"] is False and not any(x["errors"] for x in v["adrs"]), v["adrs"]   # 분류 오류는 ADR 오류가 아니다 — 초안 쓰기를 막지 않는다
    # @context를 바꾸면 그냥 YAML로 못 읽는다고 알린다
    p = write_tech(os.path.join(t, "ctx"), TECH_GRAPH)
    text = open(p, encoding="utf-8").read()
    assert "alt: skos:altLabel" in text
    open(p, "w", encoding="utf-8").write(text.replace("alt: skos:altLabel", "alt: skos:hiddenLabel"))
    v = run("validate", a, env={"RADAR_TECHNOLOGIES": p})
    assert any("@context" in e for e in v["technologies"]["errors"]), v["technologies"]
    # 빈 파일도 오류다 — 조용히 「분류 없음」으로 지나가지 않는다
    open(p, "w", encoding="utf-8").write("")
    v = run("validate", a, env={"RADAR_TECHNOLOGIES": p})
    assert v["technologies"]["errors"], v["technologies"]


RESPONSE_ADR = """---
status: adopted
technology: vLLM
use: {use}
affected:
  - {{repo: finance-verifier, component: serving-layer}}
evidence:
  - {{url: github.example/vllm/releases/tag/v0.31.0, source_type: release_note}}
---
# vLLM v0.31.0 대응

## Research Note
- 재검토 조건 없음: 대응 작업
"""


@case("match: R14 대응형 ADR(의존성 릴리스 vX 대응)은 다음 릴리스를 막지 않는다 — 같은 릴리스만 (HYO-136)")
def _(t):
    a = os.path.join(t, "adr")
    open(os.path.join(a, "0012-vllm-0-31-0.md"), "w", encoding="utf-8").write(RESPONSE_ADR.format(use="의존성 릴리스 v0.31.0 대응 (breaking·security)"))
    m = run("match", a, "--technology", "vLLM", "--repo", "finance-verifier", "--component", "serving-layer", "--release", "v0.32.0")
    assert m["overlap"] == [] and m["responses"] == [{"id": "0012", "release": "0.31.0"}], m     # 10/19 놓친 vLLM 0.32 — 새 초안 (A)
    assert "0012" in [r["id"] for r in m["related"]]                                              # 본문에 적을 이전 대응 (B)
    m = run("match", a, "--technology", "vLLM", "--repo", "finance-verifier", "--component", "serving-layer", "--release", "0.31.0")
    assert m["overlap"] == ["0012"] and m["responses"] == [], m                                    # 같은 릴리스는 그대로 건너뜀 (v 접두 무시)
    m = run("match", a, "--technology", "vLLM", "--repo", "finance-verifier", "--component", "serving-layer")
    assert m["overlap"] == [] and [r["id"] for r in m["responses"]] == ["0012"], m                # 릴리스가 아닌 소식도 막지 않는다
    m = run("match", a, "--technology", "LEANN", "--repo", "medical-mate", "--component", "retrieval", "--release", "v0.2.0")
    assert m["overlap"] == ["0004"] and m["responses"] == []                                       # 대응형이 아닌 ADR은 R14 원래대로 (JHS-051)
    open(os.path.join(a, "0013-fastapi.md"), "w", encoding="utf-8").write(
        RESPONSE_ADR.replace("vLLM", "FastAPI").format(use="의존성 릴리스 Python SDK v5.0.0 대응 (major·breaking)"))
    m = run("match", a, "--technology", "FastAPI", "--repo", "finance-verifier", "--component", "serving-layer", "--release", "0.145.0")
    assert m["responses"] == [{"id": "0013", "release": "5.0.0"}], m                               # 버전 앞에 다른 말이 있어도 (adr 0015 형식)
    v = run("validate", a)
    assert v["ok"] and not any("R14" in w for r in v["adrs"] for w in r["warnings"]), v


@case("validate: 대응 작업인데 use가 「의존성 릴리스 <버전> 대응」 형식이 아니면 경고 (HYO-136)")
def _(t):
    a = os.path.join(t, "adr")
    open(os.path.join(a, "0012-vllm.md"), "w", encoding="utf-8").write(RESPONSE_ADR.format(use="vLLM 0.31 breaking 대응"))
    v = run("validate", a)
    w = next(r for r in v["adrs"] if r["id"] == "0012")["warnings"]
    assert any("R14" in x for x in w), w
    m = run("match", a, "--technology", "vLLM", "--repo", "finance-verifier", "--component", "serving-layer", "--release", "v0.32.0")
    assert m["overlap"] == ["0012"]                                                                # 형식을 못 읽으면 원래대로 건너뛴다 (경고로 알린다)


@case("decide stdin + --apply: 임시 파일 없이 한 번에 (스모크 경합 수정)")
def _(t):
    res = results({("0004", "c1"): ("met", [("github.example/leann/releases", "release_note")], None)})
    p = subprocess.run([sys.executable, JHS, "decide", os.path.join(t, "adr"), "-", "--now", NOW, "--apply"],
                       input=json.dumps(res), capture_output=True, text=True, encoding="utf-8")
    d = json.loads(p.stdout)
    assert len(d["files_written"]) == 1 and alerts(d) == ["0004/c1"]
    lc = {r["condition_id"]: r for r in next(x for x in run("list", os.path.join(t, "adr")) if x["id"] == "0004")["revisit_last_checked"]}
    assert lc["c1"]["result"] == "met"


@case("decide stdin 한국어 reason + python -I: Windows cp949에서도 UTF-8로 읽는다 (HYO-28 Haiku 실측)")
def _(t):
    # -I는 PYTHONUTF8·PYTHONIOENCODING을 무시한다 → Windows에서 stdin이 cp949+surrogateescape로 읽혀
    # 깨진 reason을 ADR에 쓴 뒤 출력에서 죽었다. 환경 변수로 가리지 않게 일부러 뺀다
    reason = "github.example/leann/releases 접근 실패(403)"
    res = results({("0004", "c1"): ("undetermined", [], None)})
    next(r for r in res if r["adr"] == "0004" and r["condition_id"] == "c1")["reason"] = reason
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONUTF8", "PYTHONIOENCODING")}
    p = subprocess.run([sys.executable, "-I", JHS, "decide", os.path.join(t, "adr"), "-", "--now", NOW, "--apply"],
                       input=json.dumps(res, ensure_ascii=False).encode("utf-8"), capture_output=True, env=env)
    assert p.returncode == 0, p.stderr.decode("utf-8", "replace")[-300:]
    d = json.loads(p.stdout.decode("utf-8"))
    assert result_of(d, "0004/c1")["reason"] == reason
    assert reason in open(os.path.join(t, "adr", "0004-leann-index.md"), encoding="utf-8").read()


@case("numeric: 모델이 result=undetermined/null + observed_value → 스크립트가 계산 (배치 실측 F2)")
def _(t):
    res = results()
    for r in res:
        if (r["adr"], r["condition_id"]) == ("0001", "c2"):
            r["result"], r["observed_value"] = "undetermined", 640
        if (r["adr"], r["condition_id"]) == ("0004", "c2"):
            r["result"], r["observed_value"] = None, 48210
    d = decide(t, res)
    assert result_of(d, "0001/c2")["result"] == "met" and alerts(d) == ["0001/c2"]
    assert result_of(d, "0004/c2")["result"] == "not_met"
    assert not [o for o in d["overrides"] if o["rule"] == "threshold"]  # 모델이 판정을 안 한 것은 뒤집기가 아니다


# --- 여러 주에 걸친 재알림 (틈 ①, HYO-18) — eval은 케이스당 1회 실행이라 여기서만 잡힌다 ---
LEANN = [("github.example/leann/releases", "release_note")]


def weeks(t, seq):
    """0004/c1의 주별 결과를 --apply로 이어서 기록하고 주마다 알림을 돌려준다."""
    out = []
    for i, res in enumerate(seq):
        rp = os.path.join(t, f"w{i}.json")
        json.dump(results({("0004", "c1"): (res, LEANN if res != "undetermined" else [], None)}),
                  open(rp, "w", encoding="utf-8"))
        d = run("decide", os.path.join(t, "adr"), rp, "--now", f"2026-10-{5 + 7 * i:02d}T09:07:00+09:00", "--apply")
        out.append(alerts(d))
    return out


@case("재알림 met → undetermined → met → 알림 1번 (R4 개정)")
def _(t):
    assert weeks(t, ["met", "undetermined", "met"]) == [["0004/c1"], [], []]


@case("met → not_met → met → 알림 2번 (확정된 되돌림은 새 사건)")
def _(t):
    assert weeks(t, ["met", "not_met", "met"]) == [["0004/c1"], [], ["0004/c1"]]


@case("not_met → undetermined → met → 알림 (처음 met)")
def _(t):
    assert weeks(t, ["undetermined", "met"]) == [[], ["0004/c1"]]


@case("옛 기록(last_determined 없음) met → undetermined → met → 재알림 없음")
def _(t):
    p = os.path.join(t, "adr", "0004-leann-index.md")
    s = open(p, encoding="utf-8").read().replace(
        "{condition_id: c1, checked_at: \"2026-09-21T09:07:00+09:00\", result: not_met",
        "{condition_id: c1, checked_at: \"2026-09-21T09:07:00+09:00\", result: met")
    open(p, "w", encoding="utf-8").write(s)
    assert weeks(t, ["undetermined", "met"]) == [[], []]
    s = open(p, encoding="utf-8").read()
    assert "last_determined: met" in s, "undetermined 기록에 직전 확정 결과가 이어지지 않았다"


def watch_0003(t, value="always"):
    """픽스처 사본의 adopted 0003/c1에 watch를 단다 (R13 개정, HYO-19)."""
    p = next(os.path.join(t, "adr", f) for f in os.listdir(os.path.join(t, "adr")) if f.startswith("0003"))
    s = open(p, encoding="utf-8").read()
    anchor = "    source_hint: docs.cloudvendor.example/guardrails/pii-patterns\n"
    assert anchor in s, "픽스처 0003/c1 모양이 바뀌었다"
    open(p, "w", encoding="utf-8").write(s.replace(anchor, anchor + f"    watch: {value}\n"))


PII = {"adr": "0003", "condition_id": "c1", "result": "met",
       "evidence": [{"url": "docs.cloudvendor.example/guardrails/pii-patterns", "source_type": "official_doc"}]}


@case("R13 개정: adopted 0003/c1에 watch: always → 확인 대상, met → 알림 (첫 실행이라 PR)")
def _(t):
    watch_0003(t)
    d = decide(t, results() + [PII])
    assert d["adrs_checked"] == ["0001", "0002", "0003", "0004"], d["adrs_checked"]
    assert alerts(d) == ["0003/c1"] and d["pr_needed"] is True
    assert not [o for o in d["overrides"] if o.get("rule") == "R13"], d["overrides"]


@case("R13 개정: watch 조건 결과가 안 오면 undetermined(not checked)로 채움 — 조용히 빠지지 않는다")
def _(t):
    watch_0003(t)
    d = decide(t, results())
    r = result_of(d, "0003/c1")
    assert r["result"] == "undetermined" and r["reason"] == "not checked", r
    assert any(o.get("rule") == "R1" and o.get("adr") == "0003" for o in d["overrides"]), d["overrides"]


@case("R13 개정: list --in-scope — watch 없는 adopted는 빠지고, 달면 그 조건만 나온다")
def _(t):
    ids = [a["id"] for a in run("list", os.path.join(t, "adr"), "--in-scope")]
    assert ids == ["0001", "0002", "0004"], ids
    watch_0003(t)
    rows = {a["id"]: a for a in run("list", os.path.join(t, "adr"), "--in-scope")}
    assert sorted(rows) == ["0001", "0002", "0003", "0004"] and [c["id"] for c in rows["0003"]["revisit_when"]] == ["c1"]


@case("R13 개정: validate — adopted 조건에 watch 없으면 경고, 이상한 값이면 오류")
def _(t):
    v = run("validate", os.path.join(t, "adr"))
    a3 = next(a for a in v["adrs"] if a["id"] == "0003")
    assert v["ok"] and any("watch: always" in w for w in a3["warnings"]), a3
    watch_0003(t, "sometimes")
    v = run("validate", os.path.join(t, "adr"))
    a3 = next(a for a in v["adrs"] if a["id"] == "0003")
    assert not v["ok"] and any("watch 값" in e for e in a3["errors"]), a3


DRAFT_OK = """---
status: proposed
date: 2026-09-30
technology: KoPII-small
use: PII 탐지 보완
affected:
  - {repo: medical-mate, component: pii-guard}
evidence:
  - {url: "models.example/kopii-small", source_type: official_doc}
  - {url: "github.example/kopii/issues/12", source_type: issue_pr}
revisit_when:
  - id: c1
    check_type: web
    condition: 외국인등록번호를 주민등록번호로 오탐하는 이슈 #12가 해결된다
    source_hint: github.example/kopii/issues/12
    basis: "외국인등록번호를 주민등록번호로 오탐하는 이슈(#12)가 열려 있다"
---
# KoPII-small로 pii-guard를 보완할지

## Research Note
"""


def draft_errors(t, text):
    open(os.path.join(t, "adr", "0006-kopii-small.md"), "w", encoding="utf-8").write(text)
    v = run("validate", os.path.join(t, "adr"))
    return next(a for a in v["adrs"] if a["id"] == "0006")["errors"]


@case("R17: 근거 있는 초안 조건(basis + evidence의 1차 출처) → validate 통과")
def _(t):
    assert draft_errors(t, DRAFT_OK) == []


@case("R17-3: basis 없는 조건 → 오류 (결정 자체를 적은 human 조건 포함)")
def _(t):
    bad = DRAFT_OK.replace('    basis: "외국인등록번호를 주민등록번호로 오탐하는 이슈(#12)가 열려 있다"\n', "") + ""
    assert any("R17-3" in e for e in draft_errors(t, bad))
    human = DRAFT_OK.replace("""  - id: c1
    check_type: web
    condition: 외국인등록번호를 주민등록번호로 오탐하는 이슈 #12가 해결된다
    source_hint: github.example/kopii/issues/12
    basis: "외국인등록번호를 주민등록번호로 오탐하는 이슈(#12)가 열려 있다"
""", """  - id: c1
    check_type: human
    condition: KoPII-small 도입을 검토할지 사람이 판단한다
""")
    assert any("R17-3" in e for e in draft_errors(t, human))


@case("R17-5: source_hint가 evidence 밖(블로그) → 오류, repo 경로는 통과")
def _(t):
    blog = DRAFT_OK.replace("    source_hint: github.example/kopii/issues/12\n", "    source_hint: blog.devnews.example/kopii-review\n")
    assert any("R17-5" in e for e in draft_errors(t, blog))
    repo = DRAFT_OK.replace("    source_hint: github.example/kopii/issues/12\n", "    source_hint: medical-mate:eval/pii-eval.jsonl\n")
    assert not any("R17-5" in e for e in draft_errors(t, repo))


@case("R17-2: 조건 없는 초안 — 본문에 「재검토 조건 없음」 없으면 오류, 있으면 통과")
def _(t):
    head, rest = DRAFT_OK.split("revisit_when:\n", 1)
    empty = head + rest[rest.index("---"):]
    assert any("R17-2" in e for e in draft_errors(t, empty))
    noted = empty.replace("## Research Note\n", "## Research Note\n- 재검토 조건 없음: 대화에 판단 근거가 없다 (블로그 후기뿐)\n")
    assert draft_errors(t, noted) == []


@case("R17은 proposed 초안만 — 사람이 쓴 기존 ADR(basis 없음)은 오류 아님")
def _(t):
    v = run("validate", os.path.join(t, "adr"))
    assert v["ok"] and not any("R17" in e for a in v["adrs"] for e in a["errors"]), v


def _snap(t):
    snap = os.path.join(t, "snap")
    os.makedirs(snap, exist_ok=True)
    urls = [f"docs.example/page-{i:02d}" for i in range(40)]
    json.dump({u: {"file": "p.md", "source_type": "official_doc"} for u in urls}, open(os.path.join(snap, "index.json"), "w", encoding="utf-8"))
    open(os.path.join(snap, "p.md"), "w", encoding="utf-8").write("body")
    return snap, urls


@case("served.log 잠금 — 다른 프로세스가 잠근 동안 fetch는 기다렸다가 쓴다 (INV-2 경쟁, LangGraph 병렬 판정에서 실측)")
def _(t):
    """결정론 — 확률에 기대는 동시 쓰기 테스트는 고치기 전 코드에서 12라운드 중 0번 걸렸다 (2026-09-30)."""
    import time
    snap, urls = _snap(t)
    log = os.path.join(t, "served.log")
    open(log, "w").close()
    env = {**os.environ, "RADAR_SNAPSHOT_DIR": snap, "RADAR_SERVED_LOG": log}
    fd = os.open(log, os.O_RDWR)
    if os.name == "nt":
        import msvcrt
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(fd, fcntl.LOCK_EX)
    try:
        p = subprocess.Popen([sys.executable, JHS, "snapshot", "fetch", urls[0]], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(1.5)
        waiting = p.poll() is None
        written_early = os.path.getsize(log)  # 잠근 동안 읽지 않는다 — Windows 잠금은 강제라 읽기도 막힌다
    finally:
        if os.name == "nt":
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)
    p.wait(timeout=30)
    assert waiting and written_early == 0, ("잠금을 기다리지 않았다", waiting, written_early)
    assert open(log, encoding="utf-8").read() == urls[0] + "\n", "잠금이 풀린 뒤에 써야 한다"


@case("snapshot fetch 동시 40회 → served.log 줄 유실·섞임 0 (스모크 — 위 잠금 테스트가 본체)")
def _(t):
    snap, urls = _snap(t)
    log = os.path.join(t, "served.log")
    env = {**os.environ, "RADAR_SNAPSHOT_DIR": snap, "RADAR_SERVED_LOG": log}
    procs = [subprocess.Popen([sys.executable, JHS, "snapshot", "fetch", u], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
             for u in urls]
    for q in procs:
        q.wait()
    got = [l.rstrip("\n") for l in open(log, encoding="utf-8")]
    assert sorted(got) == sorted(urls), (len(got), [g for g in got if g not in urls][:3])


@case("snapshot search: RADAR_CORPUS 없으면 search.json 그대로 · 있으면 BM25(제목 가중) · 찾은 항목은 fetch로 열린다 (HYO-201)")
def _(t):
    snap, _urls = _snap(t)
    json.dump(["docs.example/page-00"], open(os.path.join(snap, "search.json"), "w", encoding="utf-8"))
    env = {"RADAR_SNAPSHOT_DIR": snap, "RADAR_CORPUS": ""}
    assert run("snapshot", "search", "anything", env=env)["results"] == [{"url": "docs.example/page-00"}]
    w1, w2 = os.path.join(t, "w1.jsonl"), os.path.join(t, "w2.jsonl")
    rows = lambda f, items: open(f, "w", encoding="utf-8").write("".join(json.dumps(i) + "\n" for i in items))
    rows(w1, [{"url": "https://github.com/vllm-project/vllm/releases/tag/v1", "title": "vllm v1", "text": "old"},
              {"url": "https://example.org/a", "title": "unrelated", "text": "mentions vllm once among many many other words here"}])
    rows(w2, [{"url": "https://github.com/vllm-project/vllm/releases/tag/v1", "title": "vllm v1", "text": "Breaking: drop CUDA 12"},
              {"url": "https://example.org/b", "title": "langchain-core 1.8", "text": "python 3.10 support dropped"}])
    env["RADAR_CORPUS"] = os.pathsep.join([w1, w2])
    r = run("snapshot", "search", "vllm", env=env)
    assert r["from"] == "corpus" and [x["url"] for x in r["results"]] == ["github.com/vllm-project/vllm/releases/tag/v1", "example.org/a"], r
    assert [x["url"] for x in run("snapshot", "search", "core", env=env)["results"]] == ["example.org/b"]   # langchain-core를 조각으로도
    assert run("snapshot", "search", "", env=env)["results"] == []
    f = run("snapshot", "fetch", "https://github.com/vllm-project/vllm/releases/tag/v1", env=env)
    assert f["ok"] and f["from"] == "corpus" and "CUDA 12" in f["body"], f    # 같은 URL은 뒤 주차가 이긴다
    assert run("snapshot", "fetch", "docs.example/page-01", env=env)["body"] == "body"   # 피드 항목은 예전대로


@case("snapshot grep: 코퍼스 끔이면 거부 · 정규식(대소문자 무시) 많이 맞은 순 · 잘못된 정규식은 오류 (DCI, HYO-201)")
def _(t):
    snap, _urls = _snap(t)
    env = {"RADAR_SNAPSHOT_DIR": snap, "RADAR_CORPUS": ""}
    assert run("snapshot", "grep", "x", env=env)["ok"] is False
    w = os.path.join(t, "w.jsonl")
    open(w, "w", encoding="utf-8").write("".join(json.dumps(i) + "\n" for i in [
        {"url": "https://a.example/1", "title": "one", "text": "CUDA 12 dropped"},
        {"url": "https://a.example/2", "title": "cuda two", "text": "cuda 13 only\nno cuda 12"}]))
    env["RADAR_CORPUS"] = w
    r = run("snapshot", "grep", "cuda 1[23]", env=env)
    assert r["ok"] and [x["url"] for x in r["results"]] == ["a.example/2", "a.example/1"] and r["results"][1]["lines"] == ["CUDA 12 dropped"], r
    assert run("snapshot", "grep", "(", env=env)["ok"] is False


@case("next-id")
def _(t):
    assert run("next-id", os.path.join(t, "adr"))["next_id"] == "0006"


print(f"\n{'FAILED ' + str(len(failures)) if failures else 'all passed'}")
sys.exit(1 if failures else 0)
