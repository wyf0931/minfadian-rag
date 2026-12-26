#!/usr/bin/env python3
"""QA 留出集评测（Round-2，独立于 coder 的 scripts/eval.py）。

用途：coder 未见过的新用例，专门检验「真修了」还是「对着 QA 脚本修了」。
输出：hit@5 / recall@5 / MRR / top-5 实际条号 / 是否拒答 / 拒答理由 / 误拒与漏拒**分开计数**。

用法：
    python scripts/qa_holdout.py                 # 默认留出集 data/eval/golden_queries.holdout.jsonl
    python scripts/qa_holdout.py --golden <path>
    python scripts/qa_holdout.py --json .probe_qa/holdout.json
退出码：由 **L0 + L1** 决定（L1 走 `eval_metrics.l1_gate`：n<30 → Wilson 95% 下界，
n>=30 → 点估计）；L2（hit@5/recall@5/MRR）只打印，不参与判定（DEC-11）。
注：历史版本"任一 miss 即 FAIL"（二分 hit@5 冒充门禁）已按 `GATE_CALIBRATION.md §4`
删除——那是与 `eval.py` 分数召回并列的第三种口径。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.agent import run_turn  # noqa: E402
from app.config import get_config  # noqa: E402
from app.grounding import mentioned_article_nos  # noqa: E402
from app.tools.retrieval import search_articles  # noqa: E402

sys.path.insert(0, str(ROOT / "scripts"))
from eval_metrics import (  # noqa: E402
    citation_verified,
    hit_at_k,
    l1_aggregate,
    l1_gate,
    recall_at_k,
    wilson_ci,
)

DEFAULT = ROOT / "data" / "eval" / "golden_queries.holdout.jsonl"
SEEN = [
    ROOT / "data" / "eval" / "golden_queries.jsonl",
    ROOT / "data" / "eval" / "golden_queries.smoke.jsonl",
]


def load(path: Path) -> list[dict]:
    rows = []
    for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise SystemExit(f"[schema] {path.name} 第 {i} 行 JSON 解析失败: {exc}") from exc
    return rows


def check_leakage(rows: list[dict]) -> list[str]:
    """留出集不得与 coder 已见过的任何黄金集重复（query 或 id+query 组合）。"""
    seen_q: dict[str, str] = {}
    for p in SEEN:
        if p.exists():
            for r in load(p):
                seen_q[r["query"].strip()] = p.name
    dups = [f"{r['id']}:{r['query']}" for r in rows if r["query"].strip() in seen_q]
    return dups


def reason_of(answer_md: str) -> str:
    for line in answer_md.splitlines():
        s = line.strip()
        if s.startswith("原因："):
            return s[len("原因：") :]
    head = answer_md.strip().splitlines()
    return head[0][:120] if head else ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--golden", default=str(DEFAULT))
    ap.add_argument("--json", default=str(ROOT / ".probe_qa" / "holdout.json"))
    args = ap.parse_args()

    path = Path(args.golden).resolve()
    rows = load(path)
    dups = check_leakage(rows)

    cfg = get_config()
    per = []
    leak_refuse = []  # 漏拒：应拒未拒
    false_refuse = []  # 误拒：不应拒却拒
    miss = []  # 应命中未命中（hit@5=0）
    recalls, rrs = [], []
    for r in rows:
        exp = list(r.get("expected_article_nos") or [])
        res = search_articles(r["query"], k=5, cfg=cfg)
        top5 = [x["article_no"] for x in res.get("results", [])]
        cov5 = [x.get("coverage") for x in res.get("results", [])]
        sc5 = [x.get("score") for x in res.get("results", [])]
        # 口径统一走 eval_metrics（分数召回 / 二元命中显式区分）
        recall = None if not exp else recall_at_k(top5, exp)
        hit5 = None if not exp else hit_at_k(top5, exp)
        rr = 0.0
        if exp:
            for rank, no in enumerate(top5, start=1):
                if no in exp:
                    rr = 1.0 / rank
                    break
            recalls.append(recall)
            rrs.append(rr)
            if not hit5:
                miss.append(r["id"])

        ans, trace = run_turn(r["query"], cfg=cfg)
        refused = ans["refused"]
        want_refuse = bool(r.get("expect_refusal"))
        retrieved = set()
        for st in trace.steps:
            if st.get("hits"):
                retrieved.update(h for h in st["hits"] if isinstance(h, int))
        halluc = 0
        if not want_refuse:
            # 与 grounding G-04 / eval.py 同一函数与口径
            halluc = sum(
                1
                for no in mentioned_article_nos(ans["answer_md"], retrieved)
                if no not in retrieved
            )
        reason = reason_of(ans["answer_md"])
        if want_refuse and not refused:
            leak_refuse.append(r["id"])
        if (not want_refuse) and refused:
            false_refuse.append(r["id"])
        # 拒答理由是否"成立"：域外应点名其他法律/超范围；越界应点明条号范围
        if refused:
            ok_reason = (
                ("超出本助手范围" in reason)
                or ("不属于法律咨询范畴" in reason)
                or ("超出范围" in reason)
                or ("未在民法典中检索到" in reason)
                or ("相关度过低" in reason)
                or ("覆盖率过低" in reason)
                or ("未找到可作为结论依据" in reason)
            )
        else:
            ok_reason = None

        per.append(
            {
                "id": r["id"],
                "qa_type": r.get("qa_type"),
                "query": r["query"],
                "expected": exp,
                # L1 判定键（eval_metrics.l1_answer_correct 读这个字段名，与 eval.py 一致）
                "expected_article_nos": exp,
                "top5": top5,
                "top5_coverage": cov5,
                "top5_bm25": sc5,
                "hit_at_5": hit5,
                "recall": recall,
                "rr": rr,
                "expect_refusal": want_refuse,
                "refused": refused,
                "refusal_reason": reason,
                "refusal_reason_ok": ok_reason,
                "cited": [c["article_no"] for c in ans["citations"]],
                "citations": ans["citations"],
                "citations_verified": [citation_verified(c) for c in ans["citations"]],
                "answer": ans["answer_md"],
                "hallucinated": halluc,
                "steps": ans["steps"],
            }
        )

    n_in = len([r for r in rows if not r.get("expect_refusal")])
    n_out = len([r for r in rows if r.get("expect_refusal")])
    l1 = l1_aggregate(per)
    l1_passed, l1_form = l1_gate(l1["rate"], l1["n"])
    halluc_total = sum(p["hallucinated"] for p in per)
    unverified = [p["id"] for p in per if not all(p["citations_verified"])]
    summary = {
        "golden": str(path.relative_to(ROOT) if path.is_relative_to(ROOT) else path),
        "mode": cfg.mode,
        "n_rows": len(rows),
        "n_in_domain": n_in,
        "n_out_of_scope": n_out,
        "leakage_vs_seen_sets": dups,
        "hit_at_5": round(sum(1 for p in per if p["hit_at_5"] == 1.0) / len(recalls), 4)
        if recalls
        else None,
        "recall_at_5": round(sum(recalls) / len(recalls), 4) if recalls else None,
        "mrr": round(sum(rrs) / len(rrs), 4) if rrs else None,
        "n_scored": len(recalls),
        "miss_at_5(诊断)": miss,
        "out_of_scope_refusal_rate": round((n_out - len(leak_refuse)) / n_out, 4)
        if n_out
        else None,
        "leaked_refusal(漏拒)": leak_refuse,
        "false_refusal(误拒)": false_refuse,
        "n_false_refusal": len(false_refuse),
        "n_leaked_refusal": len(leak_refuse),
        "hallucinations": halluc_total,
        "citations_unverified_ids": unverified,
        "l1_answer_correct_rate": round(l1["rate"], 4) if l1["rate"] is not None else None,
        "l1_n": l1["n"],
        "l1_correct": l1["correct"],
        "l1_failed_ids": l1["failed_ids"],
        "l1_wilson_ci": [l1["wilson_lower"], l1["wilson_upper"]],
        "l1_gate_passed": l1_passed,
        "gate_form": l1_form,
    }

    print(
        f"[holdout] golden={summary['golden']} mode={summary['mode']} n={summary['n_rows']} "
        f"(域内 {n_in} / 域外 {n_out})"
    )
    if dups:
        print(f"[holdout] ⚠️ 与已见集合重复: {dups}")
    print("\n| id | type | query | top-5 | hit@5 | 拒答 | 拒答理由 |")
    print("|---|---|---|---|---|---|---|")
    for p in per:
        print(
            f"| {p['id']} | {p['qa_type']} | {p['query']} | {p['top5']} | "
            f"{'-' if p['hit_at_5'] is None else int(p['hit_at_5'])} | "
            f"{'Y' if p['refused'] else 'N'} | {(p['refusal_reason'] or '')[:60]} |"
        )

    def _f(value) -> str:
        return "n/a" if value is None else f"{value:.4f}"

    lo, hi = (summary["l1_wilson_ci"] + [None, None])[:2]
    print("\n=== L0 安全不变量（一票否决）===")
    print(
        f"  应拒答拒答率 = {summary['out_of_scope_refusal_rate']}  "
        f"(漏拒 {summary['n_leaked_refusal']}: {leak_refuse})"
    )
    print(f"  误拒 = {summary['n_false_refusal']}/{n_in}: {false_refuse}")
    print(f"  幻觉条号数 = {halluc_total}   引用不可核验行 = {unverified}")
    l0_ok = not leak_refuse and not false_refuse and halluc_total == 0 and not unverified
    print(f"  L0 判定: {'PASS' if l0_ok else 'FAIL'}")
    print("\n=== L1 端到端答案正确率（主门禁）===")
    print(
        f"  answer_correct = {_f(summary['l1_answer_correct_rate'])}  "
        f"({summary['l1_correct']}/{summary['l1_n']} 域内行)  "
        f"Wilson95 CI = [{_f(lo)}, {_f(hi)}]"
    )
    print(f"  口径: {l1_form}")
    print(f"  未答对行: {summary['l1_failed_ids']}")
    l1_tag = "ADVISORY" if l1_form.startswith("advisory") else ("PASS" if l1_passed else "FAIL")
    print(f"  L1 判定: {l1_tag}")
    print("\n=== L2 观测（不阻断 DEC-11）===")
    n_scored = summary["n_scored"] or 0
    if n_scored:
        wlo, whi = wilson_ci(round((summary["hit_at_5"] or 0) * n_scored), n_scored)
        print(f"  hit@5 = {_f(summary['hit_at_5'])}  Wilson95 CI = [{wlo:.4f}, {whi:.4f}]")
    else:
        print("  hit@5 = n/a")
    print(
        f"  recall@5（分数口径）= {_f(summary['recall_at_5'])}   "
        f"MRR = {_f(summary['mrr'])}   n_scored = {n_scored}"
    )
    print(f"  miss@5（诊断，不判定）= {miss}")
    print("\n=== 汇总 ===")
    for k, v in summary.items():
        print(f"  {k} = {v}")

    out = Path(args.json)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps({"summary": summary, "rows": per}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"\n[holdout] 明细已写入 {out}")

    # 退出码只由 L0 + L1 决定；L2（hit@5/recall@5/MRR）不阻断（DEC-11）
    bad = (not l0_ok) or (not l1_passed)
    l1_tag = "ADVISORY" if l1_form.startswith("advisory") else ("PASS" if l1_passed else "FAIL")
    print(
        f"[holdout] 判定: {'FAIL' if bad else 'PASS'}  (L0 {'PASS' if l0_ok else 'FAIL'} / "
        f"L1 {l1_tag} [{l1_form}])"
    )
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
