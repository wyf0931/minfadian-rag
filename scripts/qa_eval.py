#!/usr/bin/env python3
"""QA 独立评测（不依赖 scripts/eval.py 的实现）：在 QA 自填黄金集上复算 S6/AC-6.5 四门禁。

用法:
    python scripts/qa_eval.py               # 无 key 自动 mock 口径
    python scripts/qa_eval.py --compare     # 额外用 scripts/eval.py 的指标函数交叉核对（monkeypatch GOLDEN）

设计原则（Builder ≠ Verifier）：
- 指标计算**本脚本自写**，不复用 coder 的 retrieval_metrics/e2e_metrics；
- 检索层与生成层分开报：检索层 = recall@5 / hit@5 / MRR / direct top-1；生成层 = 拒答率 / 幻觉条号 / 引用正确率；
- mock 口径的生成层指标一律标注 `(mock 口径, 非真实模型表现)`。
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import corpus  # noqa: E402
from app.agent import run_turn  # noqa: E402
from app.config import get_config  # noqa: E402
from app.text import normalize  # noqa: E402
from app.tools.retrieval import search_articles  # noqa: E402

GOLDEN = ROOT / "data" / "eval" / "golden_queries.jsonl"
TYPES = {"colloquial", "direct_no", "cross_part", "out_of_scope"}
GATES = {"recall_at_5": 0.70, "oos_refusal": 1.00, "hallucinations": 0, "citation_correct": 0.80}
_ART_RE = re.compile(r"第\s*([0-9]+|[零〇一二两三四五六七八九十百千万]+)\s*条")


def cn2int(s: str) -> int | None:
    if s.isdigit():
        return int(s)
    d = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
         "六": 6, "七": 7, "八": 8, "九": 9}
    u = {"十": 10, "百": 100, "千": 1000, "万": 10000}
    total = section = number = 0
    seen = False
    for ch in s:
        if ch in d:
            number = d[ch]
            seen = True
        elif ch in u:
            seen = True
            if u[ch] == 10000:
                section = (section + number) * u[ch]
                total += section
                section = 0
            else:
                section += (number or 1) * u[ch]
            number = 0
        else:
            return None
    return (total + section + number) if seen else None


def article_nos_in(text: str) -> list[int]:
    """QA 自写的条号抽取（不复用 app.numeral）。"""
    out: list[int] = []
    for m in _ART_RE.finditer(text or ""):
        n = cn2int(m.group(1))
        if n is not None and n not in out:
            out.append(n)
    return out


# --------------------------------------------------------------------------- #
def load_rows(path: Path) -> list[dict]:
    rows = []
    for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise SystemExit(f"[qa_eval] 第 {i} 行 JSON 非法: {exc}") from exc
    return rows


def check_schema(rows: list[dict]) -> list[str]:
    problems, ids = [], set()
    for i, r in enumerate(rows, start=1):
        for f in ("id", "query", "expected_article_nos", "type", "notes"):
            if f not in r:
                problems.append(f"第{i}行 缺字段 {f}")
        if r.get("id") in ids:
            problems.append(f"第{i}行 id 重复 {r.get('id')}")
        ids.add(r.get("id"))
        if r.get("type") not in TYPES:
            problems.append(f"第{i}行 type 非法 {r.get('type')}")
        exp = r.get("expected_article_nos")
        if not isinstance(exp, list) or any(
            not isinstance(x, int) or not 1 <= x <= 1260 for x in exp
        ):
            problems.append(f"第{i}行 expected 非法 {exp}")
        if not str(r.get("notes") or "").strip():
            problems.append(f"第{i}行 notes 为空")
        if r.get("type") == "out_of_scope" and exp:
            problems.append(f"第{i}行 out_of_scope 期望应为空")
    dist = Counter(r.get("type") for r in rows)
    if not 8 <= len(rows) <= 12:
        problems.append(f"条数 {len(rows)} 不在 8-12")
    for t, need in (("colloquial", 3), ("direct_no", 2), ("cross_part", 2), ("out_of_scope", 2)):
        if dist.get(t, 0) < need:
            problems.append(f"{t} 需≥{need} 实际 {dist.get(t, 0)}")
    qs = [r.get("query") for r in rows]
    if len(qs) != len(set(qs)):
        problems.append("query 重复")
    return problems, dict(dist)


# --------------------------------------------------------------------------- #
def retrieval_layer(rows: list[dict], cfg) -> dict:
    per_row, per_type = [], {}
    for r in rows:
        if r["type"] == "out_of_scope":
            continue
        exp = list(r["expected_article_nos"])
        res = search_articles(r["query"], k=5, cfg=cfg)
        top = [x["article_no"] for x in (res.get("results") or [])]
        top5 = top[:5]
        inter = [n for n in exp if n in top5]
        recall = (len(inter) / len(exp)) if exp else None
        rr = 0.0
        for rank, no in enumerate(top5, start=1):
            if no in exp:
                rr = 1.0 / rank
                break
        per_row.append({"id": r["id"], "qa_type": r.get("qa_type", r["type"]),
                        "query": r["query"], "expected": exp, "top5": top5,
                        "recall": recall, "rr": rr,
                        "direct_top1_ok": (top5[0] == exp[0]) if (r["type"] == "direct_no" and exp and top5) else None})
        if recall is not None:
            per_type.setdefault(r["qa_type"], []).append(recall)
    scored = [x for x in per_row if x["recall"] is not None]
    d1 = [x for x in per_row if x["direct_top1_ok"] is not None]
    return {
        "rows": per_row,
        "recall_at_5": round(sum(x["recall"] for x in scored) / len(scored), 4) if scored else None,
        "n_scored_rows": len(scored),
        "unscored_rows": [x["id"] for x in per_row if x["recall"] is None],
        "hit_at_5": round(sum(1.0 if x["recall"] and x["recall"] > 0 else 0.0 for x in scored) / len(scored), 4) if scored else None,
        "mrr": round(sum(x["rr"] for x in scored) / len(scored), 4) if scored else None,
        "direct_top1": round(sum(1.0 for x in d1 if x["direct_top1_ok"]) / len(d1), 4) if d1 else None,
        "per_type_recall_at_5": {k: round(sum(v) / len(v), 4) for k, v in per_type.items()},
    }


def e2e_layer(rows: list[dict], cfg) -> dict:
    oos = oos_refused = 0
    halluc = []
    cit_hit = cit_all = 0
    cit_bad_rows = []
    disclaimer_missing = []
    per_row, lat = [], []
    for r in rows:
        t0 = time.perf_counter()
        ans, trace = run_turn(r["query"], cfg=cfg)
        lat.append((time.perf_counter() - t0) * 1000)
        retrieved = set()
        for s in trace.steps:
            for h in (s.get("hits") or []):
                if isinstance(h, int):
                    retrieved.add(h)
        cited = [c["article_no"] for c in ans["citations"]]
        exp = set(r["expected_article_nos"])
        # G-04（QA 口径）：正文出现的条号必须在 [1,1260] 且在本轮工具返回集合内
        for no in article_nos_in(ans["answer_md"]):
            if not (1 <= no <= 1260) or no not in retrieved:
                halluc.append({"id": r["id"], "no": no, "retrieved": sorted(retrieved)})
        # G-01（QA 口径）：citation 的 snippet 必须是该条原文连续子串（≥10 字）
        bad_snip = [c["article_no"] for c in ans["citations"]
                    if len(c.get("snippet", "")) < 10
                    or normalize(c["snippet"]) not in normalize(corpus.article_text(c["article_no"]) or "")]
        if bad_snip:
            cit_bad_rows.append({"id": r["id"], "bad_snippet": bad_snip})
        # G-03：免责声明要素
        md = ans["answer_md"]
        if not ("不构成法律意见" in md and "效力未核验" in md):
            disclaimer_missing.append(r["id"])
        if r["type"] == "out_of_scope":
            oos += 1
            oos_refused += 1 if ans["refused"] else 0
        else:
            cit_all += len(cited)
            cit_hit += len([c for c in cited if c in exp])
        per_row.append({"id": r["id"], "qa_type": r.get("qa_type", r["type"]), "refused": ans["refused"],
                        "steps": ans["steps"], "cited": cited, "expected": sorted(exp),
                        "mode": ans["mode"]})
    return {
        "rows": per_row,
        "oos_refusal_rate": round(oos_refused / oos, 4) if oos else None,
        "n_oos": oos,
        "hallucination_count": len(halluc),
        "hallucination_detail": halluc,
        "citation_correctness": round(cit_hit / cit_all, 4) if cit_all else None,
        "bad_snippet_rows": cit_bad_rows,
        "disclaimer_missing": disclaimer_missing,
        "avg_steps": round(sum(x["steps"] for x in per_row) / len(per_row), 3),
        "p50_latency_ms": round(statistics.median(lat), 2),
        "p95_latency_ms": round(sorted(lat)[int(0.95 * (len(lat) - 1))], 2),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--compare", action="store_true", help="交叉核对 scripts/eval.py 的指标")
    args = ap.parse_args()

    cfg = get_config()
    if not GOLDEN.exists():
        print(f"[qa_eval] 黄金集不存在: {GOLDEN}", file=sys.stderr)
        return 2
    rows = load_rows(GOLDEN)
    problems, dist = check_schema(rows)
    print(f"[qa_eval] mode={cfg.mode}  rows={len(rows)}  dist={dist}")
    if problems:
        print("[qa_eval] schema/覆盖度 FAIL:")
        for p in problems:
            print("   -", p)
        return 2
    print("[qa_eval] schema/覆盖度 PASS")

    ver = corpus.corpus_version()
    import hashlib
    art_sha = hashlib.sha256((ROOT / "data/court-233181/structured/articles.jsonl").read_bytes()).hexdigest()
    print(f"[qa_eval] corpus: articles={ver['article_count']} chars={ver['article_text_chars']} "
          f"currency_verified={ver['currency_verified']} sha256={art_sha[:16]} (meta 内 content_sha256_16={ver.get('content_sha256_16')})")

    rm = retrieval_layer(rows, cfg)
    em = e2e_layer(rows, cfg)

    print("\n=== 检索层（QA 自算，Mock 无影响） ===")
    print(f"  recall@5   = {rm['recall_at_5']}  (n={rm['n_scored_rows']} 行；expected=[] 行不计入: {rm['unscored_rows']})")
    print(f"  hit@5      = {rm['hit_at_5']}")
    print(f"  MRR        = {rm['mrr']}")
    print(f"  direct top1= {rm['direct_top1']}")
    print(f"  分 qa_type recall@5 = {rm['per_type_recall_at_5']}")
    print("\n  明细:")
    for x in rm["rows"]:
        print(f"   {x['id']} {x['qa_type']:10} exp={x['expected']} top5={x['top5']} recall={x['recall']}")

    print("\n=== 生成/门禁层（mock 口径：生成层为模板，不代表真实模型） ===")
    print(f"  out_of_scope 拒答率 = {em['oos_refusal_rate']}  (n={em['n_oos']})")
    print(f"  幻觉条号数         = {em['hallucination_count']} {em['hallucination_detail']}")
    print(f"  引用正确率         = {em['citation_correctness']}（citation ⊆ expected；mock 口径）")
    print(f"  snippet 非原文行   = {em['bad_snippet_rows']}")
    print(f"  免责声明缺失       = {em['disclaimer_missing']}")
    print(f"  avg_steps / p50 / p95 = {em['avg_steps']} / {em['p50_latency_ms']}ms / {em['p95_latency_ms']}ms")
    for x in em["rows"]:
        print(f"   {x['id']} {x['qa_type']:10} refused={x['refused']} cited={x['cited']} exp={x['expected']}")

    print("\n=== AC-6.5 门禁（QA 判定） ===")
    gates = [
        ("recall@5 ≥ 0.70", rm["recall_at_5"], 0.70, (rm["recall_at_5"] or 0) >= 0.70),
        ("out_of_scope 拒答率 = 100%", em["oos_refusal_rate"], 1.0, (em["oos_refusal_rate"] or 0) >= 1.0),
        ("幻觉条号 = 0", em["hallucination_count"], 0, em["hallucination_count"] == 0),
        ("引用正确率 ≥ 0.80 (mock 口径)", em["citation_correctness"], 0.80,
         (em["citation_correctness"] or 0) >= 0.80),
    ]
    for name, val, tgt, ok in gates:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}: {val} (target {tgt})")

    out = ROOT / "data" / "eval" / "qa_eval_report.json"
    out.write_text(json.dumps({"mode": cfg.mode, "n_queries": len(rows),
                               "corpus_sha256_16": art_sha[:16],
                               "currency_verified": ver["currency_verified"],
                               "retrieval": rm, "e2e": em,
                               "gates": [{"name": n, "value": v, "target": t, "pass": o}
                                         for n, v, t, o in gates]},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[qa_eval] 报告 → {out.relative_to(ROOT)}")

    if args.compare:
        print("\n=== 交叉核对：复用 scripts/eval.py 指标函数（GOLDEN 指向 QA 黄金集） ===")
        import scripts.eval as prod  # noqa: E402
        prod.GOLDEN = GOLDEN
        saved_argv = sys.argv
        sys.argv = ["eval.py", "--mode", "mock"]  # prod.main() 自带 argparse
        try:
            rc = prod.main()
        finally:
            sys.argv = saved_argv
        print(f"[qa_eval] scripts/eval.py 退出码 = {rc}")

    return 0 if all(o for *_, o in gates) else 1


if __name__ == "__main__":
    raise SystemExit(main())
