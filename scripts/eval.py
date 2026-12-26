#!/usr/bin/env python3
"""黄金集评测 + 双向门禁（S6 / ADR-11）。

用法:
    python scripts/eval.py                 # 默认 v2 集（data/eval/dev_queries_v2.jsonl，36 条真口语）
    python scripts/eval.py --golden data/eval/dev_queries.jsonl        # 显式指定集（v1）
    python scripts/eval.py --golden data/eval/golden_queries.smoke.jsonl
    python scripts/eval.py --mode live     # 无 DEEPSEEK_API_KEY → exit 2，不静默 mock

口径自证（I-04）：运行时首行必打印 ``[eval] golden=<集路径> n=<行数>``，让任何数字自带口径。
默认集缺失时**显式回退**并告警（不静默），回退目标依次为 v1 `dev_queries.jsonl` → smoke 集。

门禁（任一不达标 → exit 1）：
- 质量：recall@5 ≥ 0.70；引用正确率 ≥ 0.80；幻觉条号 = 0；域外拒答率 ≥ 0.90；
- 作答：域内回答率 ≥ 0.70；平均引用数 ≥ 1；
- 一致性：同一 query 跑两次结果一致（consistency = 1.0）。
"全量拒答"会同时打穿作答门禁与引用正确率，无法刷绿（QD-23）。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from dataclasses import replace
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import corpus  # noqa: E402
from app.agent import run_turn  # noqa: E402
from app.config import PROJECT_ROOT, get_config  # noqa: E402
from app.grounding import mentioned_article_nos  # noqa: E402
from app.tools.retrieval import search_articles  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from eval_metrics import (  # noqa: E402
    hit_at_k,
    l1_aggregate,
    l1_gate,
    recall_at_k,
    wilson_ci,
)

DEV_V2 = PROJECT_ROOT / "data" / "eval" / "dev_queries_v2.jsonl"  # 默认口径：36 条真口语集
DEV = PROJECT_ROOT / "data" / "eval" / "dev_queries.jsonl"  # v1（旧口径，仅作回退）
SMOKE = PROJECT_ROOT / "data" / "eval" / "golden_queries.smoke.jsonl"
# 模块级默认集；外部脚本可覆盖（scripts/qa_eval.py 会 `prod.GOLDEN = <QA 集>`）。
GOLDEN = DEV_V2
TYPES = {"colloquial", "direct_no", "cross_part", "out_of_scope"}

# 门禁阈值（可用环境变量覆盖，便于故障演练/不同口径）
GATES = {
    # DEC-11：recall@5 已降级为 L2 观测（不阻断），不再出现在门禁表里。
    # L1 主门禁的形式与数值由 eval_metrics.l1_gate 决定（n<30 → Wilson 下界 0.60；
    # n>=30 → 点估计 0.90），此处仅记录目标值供报告展示。
    "answer_correct": float(os.getenv("ANSWER_CORRECT_GATE", "0.90")),
    "citation_correctness": float(os.getenv("CITATION_GATE", "0.80")),
    "out_of_scope_refusal": float(os.getenv("OOS_REFUSAL_GATE", "0.90")),
    "in_domain_answer_rate": float(os.getenv("IN_DOMAIN_ANSWER_RATE", "0.70")),
    "avg_citations_per_answer": float(os.getenv("AVG_CITATIONS_GATE", "1.0")),
    "consistency": 1.0,
}


def _abs(path: str | Path) -> Path:
    p = Path(path)
    return p if p.is_absolute() else PROJECT_ROOT / p


def _fmt(value, digits: int = 4) -> str:
    return "n/a" if value is None else f"{value:.{digits}f}"


def _rel(path: Path) -> str:
    """尽量打印仓库相对路径（外部路径则原样），让评测数字自带口径。"""
    try:
        return str(path.relative_to(PROJECT_ROOT))
    except ValueError:
        return str(path)


def resolve_golden(arg: str | None) -> Path:
    """确定本次评测集：`--golden` > 模块默认（v2）> 显式回退 v1 > smoke。

    默认集缺失时**不静默**：向 stderr 打回退警告（口径不同，数字不可比）。
    """
    if arg:
        return _abs(arg)
    if GOLDEN.exists():
        return GOLDEN
    if GOLDEN == DEV_V2 and DEV.exists():
        print(
            f"[eval] 警告：默认集 {_rel(DEV_V2)} 缺失 → 回退 v1 {_rel(DEV)}（口径 v1，与 v2 数字不可比）",
            file=sys.stderr,
        )
        return DEV
    if SMOKE.exists():
        print(
            f"[eval] 警告：默认集 {_rel(GOLDEN)} 缺失 → 回退 smoke {_rel(SMOKE)}",
            file=sys.stderr,
        )
        return SMOKE
    return GOLDEN


def load_golden(path: Path) -> list[dict]:
    rows = []
    for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise SystemExit(f"[schema] 第 {i} 行 JSON 解析失败: {exc}") from exc
    return rows


def validate_schema(rows: list[dict]) -> None:
    ids = set()
    for i, r in enumerate(rows, start=1):
        for field in ("id", "query", "expected_article_nos", "type", "notes"):
            if field not in r:
                raise SystemExit(f"[schema] 第 {i} 行缺字段 {field}")
        if r["id"] in ids:
            raise SystemExit(f"[schema] 第 {i} 行 id 重复: {r['id']}")
        ids.add(r["id"])
        if not isinstance(r["id"], str) or not r["id"].startswith("gq-"):
            raise SystemExit(f"[schema] 第 {i} 行 id 格式应为 gq-NNN: {r['id']}")
        if r["type"] not in TYPES:
            raise SystemExit(f"[schema] 第 {i} 行 type 非法: {r['type']}")
        exp = r["expected_article_nos"]
        if not isinstance(exp, list) or any(
            not isinstance(x, int) or not (1 <= x <= 1260) for x in exp
        ):
            raise SystemExit(f"[schema] 第 {i} 行 expected_article_nos 非法: {exp}")
        if r["type"] == "out_of_scope" and exp:
            raise SystemExit(f"[schema] 第 {i} 行 out_of_scope 期望应为空")
        if not str(r["notes"]).strip():
            raise SystemExit(f"[schema] 第 {i} 行 notes 为空（须写明核对依据）")


def validate_coverage(rows: list[dict]) -> dict:
    from collections import Counter

    dist = Counter(r["type"] for r in rows)
    problems: list[str] = []
    queries = [r["query"] for r in rows]
    if len(queries) != len(set(queries)):
        problems.append("存在重复 query")
    # 8–12 条是产品 smoke 集的硬约束；dev/holdout 允许更大规模。
    if len(rows) <= 12:
        if not (8 <= len(rows) <= 12):
            problems.append(f"条数 {len(rows)} 不在 8-12")
        for t, need in (
            ("colloquial", 3),
            ("direct_no", 2),
            ("cross_part", 2),
            ("out_of_scope", 2),
        ):
            if dist.get(t, 0) < need:
                problems.append(f"{t} 需≥{need}，实际 {dist.get(t, 0)}")
    return {"distribution": dict(dist), "problems": problems}


def retrieval_metrics(rows: list[dict], cfg) -> dict:
    per_type: dict[str, list] = {}
    recall_vals, hit5_vals, rr_vals = [], [], []
    direct_top1 = []
    unscored: list[str] = []
    for r in rows:
        if r["type"] == "out_of_scope":
            continue
        exp = set(r["expected_article_nos"])
        res = search_articles(r["query"], k=5, cfg=cfg)
        nos = [x["article_no"] for x in res.get("results", [])]
        if not exp:
            unscored.append(r["id"])
            continue
        # 口径统一走 eval_metrics（分数召回 vs 二元命中显式区分）
        recall = recall_at_k(nos, exp)
        hit5 = hit_at_k(nos, exp)
        rr = 0.0
        for rank, no in enumerate(nos, start=1):
            if no in exp:
                rr = 1.0 / rank
                break
        recall_vals.append(recall)
        hit5_vals.append(hit5)
        rr_vals.append(rr)
        if r["type"] == "direct_no":
            expected_top1 = r["expected_article_nos"][0] if r["expected_article_nos"] else None
            direct_top1.append(1.0 if nos and nos[0] == expected_top1 else 0.0)
        per_type.setdefault(r["type"], []).append(recall)
    return {
        "recall_at_5": round(sum(recall_vals) / len(recall_vals), 4) if recall_vals else 0.0,
        "hit_at_5": round(sum(hit5_vals) / len(hit5_vals), 4) if hit5_vals else 0.0,
        "mrr": round(sum(rr_vals) / len(rr_vals), 4) if rr_vals else 0.0,
        "direct_no_recall_at_1": round(sum(direct_top1) / len(direct_top1), 4)
        if direct_top1
        else None,
        "n_scored_rows": len(recall_vals),
        "unscored_rows": unscored,
        "per_type_recall_at_5": {k: round(sum(v) / len(v), 4) for k, v in per_type.items()},
    }


def _answer_key(ans: dict) -> tuple:
    return (
        bool(ans.get("refused")),
        tuple(sorted(c["article_no"] for c in ans.get("citations", []))),
    )


def e2e_metrics(rows: list[dict], cfg) -> dict:
    oos_total = oos_refused = 0
    hallucinations = 0
    cit_num = cit_den = 0
    answer_correct = 0
    in_domain_total = 0
    in_domain_answered = 0
    in_domain_refused = 0
    total_citations_answered = 0
    consistent = 0
    steps_total = 0
    latencies = []
    per_query = []
    for r in rows:
        t0 = time.perf_counter()
        ans, trace = run_turn(r["query"], cfg=cfg)
        latencies.append((time.perf_counter() - t0) * 1000)
        ans2, _ = run_turn(r["query"], cfg=cfg)
        if _answer_key(ans) == _answer_key(ans2):
            consistent += 1
        steps_total += ans["steps"]
        exp = set(r["expected_article_nos"])
        retrieved = set()
        for s in trace.steps:
            if s.get("hits"):
                retrieved.update(h for h in s["hits"] if isinstance(h, int))
        cited = {c["article_no"] for c in ans["citations"]}
        halluc_this_row = 0
        if r["type"] == "out_of_scope":
            oos_total += 1
            if ans["refused"]:
                oos_refused += 1
        else:
            in_domain_total += 1
            if ans["refused"]:
                in_domain_refused += 1
            elif ans["citations"]:
                in_domain_answered += 1
                total_citations_answered += len(ans["citations"])
            # 幻觉：回答正文出现、但本轮未检索到的条号。
            # 口径与 Grounding G-04 一致：排除被引条文原文里的交叉引用。
            for no in mentioned_article_nos(ans["answer_md"], retrieved):
                if no not in retrieved:
                    halluc_this_row += 1
            hallucinations += halluc_this_row
            if ans["citations"]:
                cit_num += len(cited & exp)
                cit_den += len(cited)
                if cited and cited <= exp:
                    answer_correct += 1
        per_query.append(
            {
                "id": r["id"],
                "type": r["type"],
                "refused": ans["refused"],
                "confidence": ans.get("confidence"),
                "steps": ans["steps"],
                "cited": sorted(cited),
                "expected": sorted(exp),
                # ---- L1 逐行判定所需字段（口径见 eval_metrics.l1_answer_correct）----
                "expect_refusal": r["type"] == "out_of_scope",
                "expected_article_nos": sorted(exp),
                "citations": ans["citations"],
                "answer": ans["answer_md"],
                "hallucinated": halluc_this_row,
            }
        )
    l1 = l1_aggregate(per_query)
    return {
        "answer_correct": l1["rate"],
        "answer_correct_n": l1["n"],
        "answer_correct_hits": l1["correct"],
        "answer_correct_failed_ids": l1["failed_ids"],
        "answer_correct_wilson_ci": [l1["wilson_lower"], l1["wilson_upper"]],
        "out_of_scope_refusal_rate": round(oos_refused / oos_total, 4) if oos_total else None,
        "hallucinations": hallucinations,
        "citation_correctness": round(cit_num / cit_den, 4) if cit_den else None,
        "answer_level_citation_correct": round(answer_correct / in_domain_total, 4)
        if in_domain_total
        else None,
        "in_domain_total": in_domain_total,
        "in_domain_answered": in_domain_answered,
        "in_domain_answer_rate": round(in_domain_answered / in_domain_total, 4)
        if in_domain_total
        else 0.0,
        "in_domain_false_refusal_rate": round(in_domain_refused / in_domain_total, 4)
        if in_domain_total
        else 0.0,
        "avg_citations_per_answer": round(total_citations_answered / in_domain_answered, 4)
        if in_domain_answered
        else 0.0,
        "consistency_rate": round(consistent / len(rows), 4) if rows else 0.0,
        "avg_steps": round(steps_total / len(rows), 3) if rows else 0,
        "avg_latency_ms": round(sum(latencies) / len(latencies), 1) if latencies else 0,
        "per_query": per_query,
    }


def l1_gate_form(em: dict) -> tuple[bool, str]:
    """L1 主门禁判定（薄封装）：``(passed, gate_form)`` 全部来自 eval_metrics。"""
    return l1_gate(em.get("answer_correct"), int(em.get("answer_correct_n") or 0))


def evaluate_gates(rm: dict, em: dict, mode: str) -> list[dict]:
    """L0（安全不变量 / 反作弊）+ L1（主门禁）→ 阻断项；L2 只观测（DEC-11）。

    返回的 gate 列表里 L1 项带 ``gate_form`` 字段，记录本次用的是**哪种口径**
    （Wilson 下界或点估计），写进报告以防"同一句门禁三种实现"复现。
    """
    gates: list[dict] = []

    def add(
        name: str,
        value,
        target: float,
        passed: bool,
        caliber: str | None = None,
        layer: str = "L0",
    ) -> None:
        item = {"name": name, "value": value, "target": target, "pass": passed, "layer": layer}
        if caliber:
            item["caliber"] = caliber
        gates.append(item)

    # ---- L1 主门禁：端到端答案正确率（n<30 → Wilson 下界；n>=30 → 点估计）----
    l1_passed, gate_form = l1_gate_form(em)
    _l1_rate = em.get("answer_correct")
    add(
        "answer_correct",
        None if _l1_rate is None else round(_l1_rate, 4),
        GATES["answer_correct"],
        l1_passed,
        caliber="in_domain",
        layer="L1",
    )
    gates[-1]["gate_form"] = gate_form
    add(
        "out_of_scope_refusal",
        em.get("out_of_scope_refusal_rate"),
        GATES["out_of_scope_refusal"],
        (em.get("out_of_scope_refusal_rate") or 0) >= GATES["out_of_scope_refusal"],
    )
    add(
        "hallucinations",
        em.get("hallucinations"),
        0,
        em.get("hallucinations", 0) == 0,
    )
    cc = em.get("citation_correctness")
    add(
        "citation_correctness",
        cc,
        GATES["citation_correctness"],
        cc is not None and cc >= GATES["citation_correctness"],
        caliber="mock" if mode == "mock" else "live",
    )
    # ---- 作答门禁：防"少答/不答"刷绿 ----
    rate = em.get("in_domain_answer_rate")
    add(
        "in_domain_answer_rate",
        rate,
        GATES["in_domain_answer_rate"],
        (rate or 0) >= GATES["in_domain_answer_rate"],
    )
    avg_cit = em.get("avg_citations_per_answer")
    add(
        "avg_citations_per_answer",
        avg_cit,
        GATES["avg_citations_per_answer"],
        (avg_cit or 0) >= GATES["avg_citations_per_answer"],
    )
    cons = em.get("consistency_rate")
    add("consistency", cons, GATES["consistency"], (cons or 0) >= GATES["consistency"])
    return gates


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["auto", "mock", "live"], default="auto")
    ap.add_argument(
        "--golden",
        default=None,
        help="评测集路径（默认 data/eval/dev_queries_v2.jsonl；默认集缺失时回退 v1 并告警）",
    )
    args = ap.parse_args()

    cfg = get_config()
    if args.mode == "mock":
        cfg = replace(cfg, api_key="")
    if args.mode == "live" and cfg.mock:
        print(
            "[eval] --mode live 需要 DEEPSEEK_API_KEY；当前未设置，拒绝静默按 mock 运行。\n"
            "       请先 `export DEEPSEEK_API_KEY=...`（不要写进仓库），或改用 --mode mock。",
            file=sys.stderr,
        )
        return 2
    mode = cfg.mode

    golden = resolve_golden(args.golden)
    if not golden.exists():
        print(f"[eval] 黄金集不存在: {golden}", file=sys.stderr)
        return 2
    rows = load_golden(golden)
    validate_schema(rows)
    cov = validate_coverage(rows)
    if cov["problems"]:
        print(f"[eval] 覆盖度校验失败: {cov['problems']}", file=sys.stderr)
        return 2

    print(f"[eval] golden={_rel(golden)} n={len(rows)}")
    print(f"[eval] mode={mode}  dist={cov['distribution']}")
    rm = retrieval_metrics(rows, cfg)
    em = e2e_metrics(rows, cfg)
    gates = evaluate_gates(rm, em, mode)
    gate_form = next(g["gate_form"] for g in gates if g["name"] == "answer_correct")

    print("\n=== L0 安全不变量（一票否决）===")
    print(f"  out_of_scope 拒答率 = {em['out_of_scope_refusal_rate']}")
    print(f"  幻觉条号数          = {em['hallucinations']}")
    print(f"  引用正确率          = {em['citation_correctness']}  (mock 生成口径)")
    print(f"  答案级引用全对率    = {em['answer_level_citation_correct']}")
    print(
        f"  域内回答率          = {em['in_domain_answer_rate']}  "
        f"({em['in_domain_answered']}/{em['in_domain_total']})"
    )
    print(f"  域内误拒率          = {em['in_domain_false_refusal_rate']}")
    print(f"  平均引用数/回答     = {em['avg_citations_per_answer']}")
    print(f"  一致性              = {em['consistency_rate']}")
    print(f"  平均步数 / 延迟     = {em['avg_steps']} / {em['avg_latency_ms']}ms")
    ci = em.get("answer_correct_wilson_ci") or [None, None]
    print("\n=== L1 端到端答案正确率（主门禁，DEC-11）===")
    print(
        f"  answer_correct = {_fmt(em['answer_correct'])}  "
        f"({em['answer_correct_hits']}/{em['answer_correct_n']} 域内行)  "
        f"Wilson95 CI = [{_fmt(ci[0])}, {_fmt(ci[1])}]  口径: {gate_form}"
    )
    print(f"  未答对行: {em['answer_correct_failed_ids']}")
    print("\n=== L2 观测（recall@5 / hit@5 / MRR，不阻断 DEC-11）===")
    print(
        f"  recall@5      = {rm['recall_at_5']}  (n={rm['n_scored_rows']} 行；"
        f"expected=[] 行不计入: {rm['unscored_rows']})"
    )
    print(f"  hit@5         = {rm['hit_at_5']}   # 二元命中口径，与分数召回不同")
    print(f"  MRR           = {rm['mrr']}")
    print(f"  direct recall@1 = {rm['direct_no_recall_at_1']}")
    print(f"  per-type recall@5 = {rm['per_type_recall_at_5']}")
    if rm.get("recall_at_5") is not None:
        n5 = rm["n_scored_rows"]
        lo, hi = wilson_ci(round(rm["hit_at_5"] * n5), n5)
        print(f"  hit@5 Wilson95 CI = [{lo:.4f}, {hi:.4f}]（诊断值，非门禁）")
    print("\n=== 门禁（L0 安全不变量 + L1 主门禁；L2 不参与判定）===")
    for g in gates:
        tag = "PASS" if g["pass"] else "FAIL"
        if g.get("layer") == "L1" and str(g.get("gate_form", "")).startswith("advisory"):
            tag = "ADVISORY"
        caliber = g.get("caliber")
        suffix = f" [{caliber} 口径]" if caliber else ""
        print(f"  [{tag}] {g['name']}: {g['value']} (target {g['target']}){suffix}")
    if gate_form.startswith("advisory"):
        print(
            "  [注] L1 当前为 ADVISORY：n<30 无统计功效，仅报数字与 CI，不作为发布阻断；"
            "L0 安全不变量仍一票否决。扩样到 n>=30 后自动转为阻断（point>=0.90）。"
        )

    ver = corpus.corpus_version()
    report = {
        "date": date.today().isoformat(),
        "mode": mode,
        "golden": golden.name,
        "golden_path": _rel(golden),
        "content_sha256_16": ver.get("content_sha256_16"),
        "currency_verified": ver.get("currency_verified"),
        "article_text_chars": ver.get("article_text_chars"),
        "n_queries": len(rows),
        "retrieval": rm,
        "e2e": em,
        "gates": gates,
        "gate_form": gate_form,
        "l1": {
            "metric": "e2e_answer_correctness_in_domain",
            "rate": None if em["answer_correct"] is None else round(em["answer_correct"], 4),
            "n": em["answer_correct_n"],
            "correct": em["answer_correct_hits"],
            "wilson_ci": em.get("answer_correct_wilson_ci"),
            "failed_ids": em["answer_correct_failed_ids"],
            "gate_form": gate_form,
        },
        "l2_observation_only": {
            "recall_at_5": rm["recall_at_5"],
            "hit_at_5": rm["hit_at_5"],
            "mrr": rm["mrr"],
            "blocking": False,
            "note": "DEC-11：recall@5 为 L2 诊断观测，不阻断发布",
        },
        # 退出码只看 L0 + L1（L2 已从 gates 中移除）
        "gate_pass": all(g["pass"] for g in gates),
    }
    out = PROJECT_ROOT / "data" / "eval" / f"eval_report_{report['date']}.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[eval] 报告已写入 {out}")

    if not report["gate_pass"]:
        print("[eval] 门禁未达标 → exit 1（不得标记为可发布）")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
