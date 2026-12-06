"""키워드 규칙 기준선 (HYO-273, 모델 호출 0) — 「낱말 찾기만으로 어디까지 가나」를 같은 test 정답지 · 같은 관문 · 같은 지표로 잰다.

규칙(결정적 — 모델 없음). 분류기가 읽는 글(제목 + `prompts.window_text`가 옮긴 본문 창)에서:
  security     `security|CVE-\\d|GHSA-|vulnerab|advisory` 또는 이름 붙은 취약점 종류(SSRF · XSS · CSRF · 인젝션 · RCE · path traversal · 역직렬화)
  breaking     낱말 `breaking`
  deprecation  `deprecat`
  그 밖        minor_patch (빈 목록 — 결정표가 minor·patch로 친다)
그 뒤는 모델 답과 같은 길이다: `StubBackend`로 `evaluate.run_once`를 돌려 관문(`Gate`) — 정리 코드(`policy.normalize_changes`) · 결정표 · 고정 등급 —
을 그대로 지나고 `evaluate.score_run` · `evaluate.judge`로 C1 · C2 · C3 · R을 낸다. 채점 코드를 새로 쓰지 않는다.

**참고용 기준선이다 — 채택 규칙에 안 쓴다** (importance-policy §8 변경 2026-12-06). 결과는 실행마다 같아 k=1이다.

  python eval/importance/keyword_baseline.py --tiers eval/runs/hyo131/tiers-fixed.json
"""
import argparse
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from pipeline.importance import evaluate  # noqa: E402
from pipeline.importance.backends import StubBackend  # noqa: E402
from pipeline.importance.prompts import window_text  # noqa: E402

HERE = Path(__file__).resolve().parent
GOLDS = (("v3", HERE / "gold-hyo169-test-v3.json"), ("v2", HERE / "gold-hyo169-test.json"))

SECURITY_WORDS = re.compile(r"security|CVE-\d|GHSA-|vulnerab|advisory", re.I)
VULN_CLASSES = re.compile(r"\bSSRF\b|\bXSS\b|\bCSRF\b|sql\s+injection|command\s+injection|\bRCE\b|remote\s+code\s+execution|path\s+traversal|"
                          r"unsafe\s+deserializ\w*|insecure\s+deserializ\w*", re.I)
BREAKING = re.compile(r"\bbreaking\b", re.I)
DEPRECATION = re.compile(r"deprecat", re.I)


def classify(title, text):
    """제목 + 창 → 변화 종류 목록 (policy.MODEL_CHANGES 중). 없으면 [] — 결정표가 minor·patch로 친다."""
    seen = f"{title or ''}\n{window_text(text or '')}"
    out = []
    if BREAKING.search(seen):
        out.append("breaking")
    if DEPRECATION.search(seen):
        out.append("deprecation")
    if SECURITY_WORDS.search(seen) or VULN_CLASSES.search(seen):
        out.append("security")
    return out


def run(gold_path, tiers_path):
    gold = evaluate.load_gold(str(gold_path))
    fixed, _ = evaluate.fixed_store(str(tiers_path), gold)
    backend = StubBackend(changes=lambda q: classify(q.title, q.text))
    preds, _ = evaluate.run_once(backend, gold, fixed)
    run1 = evaluate.score_run(preds, gold["items"])
    return gold, preds, run1


def main(argv=None):
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--tiers", required=True, help="고정 등급 파일 (eval/runs/hyo131/tiers-fixed.json)")
    a = ap.parse_args(argv)
    print("| 정답지 | 건수 (남김 · 안전 · 안전 밖) | C1 놓침 (안전 남김 중) | C2 소음 | C3 일치 | R 안전 밖 남김 재현율 |")
    print("|---|---|---|---|---|---|")
    for name, path in GOLDS:
        gold, preds, r = run(path, a.tiers)
        keep = sum(1 for it in gold["items"] if it["gold_keep"])
        safe = len(evaluate.safety_items(gold["items"]))
        print(f"| test {name} | {r['n']} ({keep} · {safe} · {keep - safe}) | {r['c1_miss_count']} / {safe} | {r['c2_noise']:.1%} ({r['kept_but_gold_drop']}/{r['kept']}) | "
              f"{r['c3_agree']:.1%} | {r['r_kept']}/{r['r_n']} = {r['r_recall']:.1%} |")
        if name == "v3":
            print(f"\n(v3) C1 놓친 항목: {r['c1_misses']}\n(v3) R 놓친 항목: {r['r_misses']}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
