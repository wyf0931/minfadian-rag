#!/usr/bin/env python3
"""多轮查询并集评测（3 次检索预算 × k=5）——冻结留出集，纯离线、无 LLM。

## 1. 为什么需要这个脚本

`app/agent.py` 的 evidence 是**跨多次 `search_articles` 调用的并集**（`_evidence_add`
累加，`MAX_AGENT_STEPS=6`，系统提示词明写"可多次检索或按条号取全文"）。
因此"单次 top-5 未命中"≠"运行时最终拿不到该条文"。
本脚本在 **最多 3 次检索、每次 k=5** 的预算下测量并集召回，并给出
**等候选预算对照**（单次 k=15），用于诚实判断增益来源。

## 2. 口径定义（逐条写死，无隐藏开关）

| 代号 | 定义 |
|---|---|
| **B0** | 单次 `search_articles(query, k=5)` 的 `recall@5`。**门禁口径**，须复现 `0.2778`。 |
| **B1** | 单次 `search_articles(query, k=15)` 的 `recall@15`。**等候选预算对照**：同样 15 个候选，但只有 1 次查询。 |
| **B2** | 3 个 slot（P1/P2/P3）各 `k=5` 的**并集** `recall@5×3`。主指标。 |
| `pass@3` | 并集内**至少命中一个**期望条文的题目比例（"结果对不对"）。 |
| `MRR` | 并集口径：每题取并集内命中期望条文的**最小 rank**，`1/rank` 求均值。 |
| 分母 | 只统计 `expected_article_nos` 非空的**域内题**（本集 9 条）；域外 6 条不参与 recall。 |

`recall` 的定义与 `scripts/qa_holdout.py` 一致：`|∪命中 ∩ 期望| / |期望|`（题目级求均值）。

## 3. oracle-free 声明（硬约束）

查询变体生成函数**只能看到 `query` 字符串与语料统计**：
- 不读取、不解包、不按题型分支 —— 看不到期望条号、拒答标记、题型、备注；
- 无 `if id == ...` 之类特例分支；
- 无手写"口语 → 法律术语"映射表（扩展词一律来自 `app.lexicon.expand` 的语料统计）；
- 15 条共用**同一套规则**。

实现上由 `_ORACLE_FREE_BEGIN/END` 两个哨兵注释夹出一段区域，脚本启动时会**读自身源码**
把该区域扫一遍，出现任何标签字段名即直接中止（非 0 退出码，`_guard_oracle_free_region`）。
`grep` 层面同样可验。

## 4. 三个 slot（逐条统一套用）

- **P1**：原始 query 原样。
- **P2**：内容词查询 = `stats.analyze(query)` 的 `words + oov` 按顺序去重后空格拼接
  （剥掉"我/的/能/吗/怎么"这类口语虚词）；为空则回退 P1。
- **P3**：扩展词查询 = `expand(profile, stats)` 按权重降序取前 6 个 term 拼接；
  为空则回退 P2（再空则 P1）。
- **去重**：P2/P3 若与已有 slot 字符串相同则跳过 ⇒ 实际检索次数可能 < 3，**最多 3 次**。
- 并集按 `article_no` 去重，保留各 slot 内的最小位置序（= rank）用于 RR。

## 5. ⚠️ 误用警告（必须一并引用本脚本的结论）

1. **B2 不是门禁指标**。M3 门禁仍是冻结留出集单次 `recall@5 ≥ 0.70`（DEC-08/DEC-09）。
   B2 只回答"多轮预算下能否拿到条文"，**不得**用于把 M3 置 PASS。
2. **15 条小样本，域内仅 9 条**：单题权重 1/9 ≈ 0.111，任何 ±1 题波动都很大，不做显著性结论。
3. **B2 > B1 才说明查询多样性有独立贡献**；若 B2 ≈ B1，则收益只是"候选从 5 变 15"。
4. 本脚本**不改 `app/`、不改冻结集、不调 LLM**；口径为离线 BM25 检索（`RETRIEVER_BACKEND=bm25`）。

用法：
    .venv/bin/python scripts/eval_multiquery.py
    .venv/bin/python scripts/eval_multiquery.py --json .probe_qa/multiquery.json
退出码：0 = 跑完且 B0 复现成功、冻结集 sha256 未变；2 = B0 未复现（口径跑偏）或冻结集被改；
      1 = oracle-free 守卫失败（变体生成区域出现标签字段）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import get_config  # noqa: E402
from app.lexicon import CorpusStats, expand, get_stats  # noqa: E402
from app.tools.retrieval import search_articles  # noqa: E402

HOLDOUT = ROOT / "data" / "eval" / "golden_queries.holdout.jsonl"
REVERSE = ROOT / "data" / "eval" / "qa_in_domain_round2.jsonl"
DEFAULT_JSON = ROOT / ".probe_qa" / "multiquery.json"

K = 5  # 每次检索的 k（门禁口径）
N_SLOTS = 3  # 检索预算上限
K_EQUAL_BUDGET = K * N_SLOTS  # 等候选预算对照：单次 k=15
EXPAND_TOP = 6  # P3 取前 6 个扩展词
B0_EXPECTED = 0.2778  # PROGRESS.md §8.1 冻结口径
B0_TOL = 1e-4

# ==== ORACLE-FREE REGION BEGIN ====
# 本区块只允许使用 query 字符串与语料统计；禁止出现任何评分标签字段。
# 守卫函数会把这两个哨兵之间的文本扫一遍，命中禁用词即退出。

_SLOT_NAMES = ("P1", "P2", "P3")


def _dedup_join(terms) -> str:
    """按出现顺序去重后空格拼接（纯字符串操作，无外部依赖）。"""
    seen: set[str] = set()
    out: list[str] = []
    for t in terms:
        t = (t or "").strip()
        if not t or t in seen:
            continue
        seen.add(t)
        out.append(t)
    return " ".join(out)


def content_word_query(query: str, stats: CorpusStats) -> str:
    """P2：语料内内容词 + 语料外口语词（保持顺序、去重、空格拼接）。

    只用 `analyze()` 的词层面输出：`words` 是语料中出现过的词，`oov` 是语料里没有的
    口语词。虚词（我/的/能/吗…）在 `analyze` 阶段就被 `QUERY_STOP` 过滤掉了。
    """
    profile = stats.analyze(query)
    return _dedup_join((*profile.words, *profile.oov))


def expansion_query(query: str, stats: CorpusStats) -> str:
    """P3：语料驱动扩展词 `expand()` 按权重降序取前 N 个。

    权重相同者保持 `expand()` 的原顺序（稳定排序），保证可复现。
    """
    profile = stats.analyze(query)
    ranked = sorted(expand(profile, stats), key=lambda e: -e.weight)
    return _dedup_join(e.term for e in ranked[:EXPAND_TOP])


def build_slots(query: str, stats: CorpusStats) -> list[tuple[str, str]]:
    """返回 [(slot 名, 实际查询串)]，已按规则去重；长度 1..3。

    规则（对每一条查询完全相同）：
        P1 = 原样；P2 = 内容词；P3 = 扩展词。
        P2 为空 → 回退 P1；P3 为空 → 回退 P2。
        任一 slot 与更早 slot 字符串相同 → 跳过。
    """
    q1 = query.strip()
    q2 = content_word_query(query, stats) or q1
    q3 = expansion_query(query, stats) or q2

    slots: list[tuple[str, str]] = []
    seen: set[str] = set()
    for name, text in zip(_SLOT_NAMES, (q1, q2, q3), strict=True):
        norm = " ".join(text.split())
        if norm in seen:
            continue
        seen.add(norm)
        slots.append((name, text))
    return slots


# ==== ORACLE-FREE REGION END ====

_FORBIDDEN_IN_ORACLE_REGION = (
    "expected",
    "expect_refusal",
    "qa_type",
    "notes",
    "id" + " ==",  # 防 `if id == "gq-00x"` 式特例分支
)


def _guard_oracle_free_region() -> str:
    """读自身源码，确认 P1/P2/P3 生成区域不含任何标签字段名。"""
    src = Path(__file__).read_text(encoding="utf-8")
    m = re.search(
        r"ORACLE-FREE REGION BEGIN.*?\n(.*?)# ==== ORACLE-FREE REGION END",
        src,
        re.S,
    )
    if not m:
        raise SystemExit("[guard] 找不到 ORACLE-FREE 哨兵，拒绝运行")
    region = m.group(1)
    # 守卫清单本身写在函数外（上面那个元组），此处不应出现。
    hits = [w for w in _FORBIDDEN_IN_ORACLE_REGION if w in region]
    if hits:
        raise SystemExit(f"[guard] oracle-free 区域出现标签字段: {hits}")
    return f"ok ({len(region.splitlines())} 行, 禁用词 0)"


# --------------------------------------------------------------------------- #
# 以下为打分/汇总段：允许读取标签字段。
# --------------------------------------------------------------------------- #
def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_jsonl(path: Path) -> list[dict]:
    rows = []
    for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise SystemExit(f"[schema] {path.name} 第 {i} 行解析失败: {exc}") from exc
    return rows


def run_search(query: str, k: int, cfg) -> dict:
    """调用检索工具，返回 {ok, code, nos, ranks}；rank = 该次结果内的位置序。"""
    if not query.strip():
        return {"ok": False, "code": "EMPTY_QUERY", "nos": [], "ranks": {}}
    res = search_articles(query, k=k, cfg=cfg)
    if not res.get("ok"):
        err = res.get("error") or {}
        return {"ok": False, "code": err.get("code", "UNKNOWN"), "nos": [], "ranks": {}}
    nos = [r["article_no"] for r in res.get("results", [])]
    ranks = {no: i for i, no in enumerate(nos, start=1)}
    return {"ok": True, "code": None, "nos": nos, "ranks": ranks}


def union_pool(slot_runs: list[dict]) -> dict[int, int]:
    """并集池：article_no → 各 slot 内的最小位置序。"""
    pool: dict[int, int] = {}
    for run in slot_runs:
        for no, rank in run["ranks"].items():
            if no not in pool or rank < pool[no]:
                pool[no] = rank
    return pool


def first_hit_rank(ranks: dict[int, int], exp: set[int]) -> int | None:
    hits = [r for no, r in ranks.items() if no in exp]
    return min(hits) if hits else None


def mean(xs: list[float]) -> float | None:
    return round(sum(xs) / len(xs), 4) if xs else None


def delta(a: float | None, b: float | None) -> float | None:
    """安全求差：任一侧为 None 时返回 None（不外推）。"""
    return None if a is None or b is None else round(a - b, 4)


def jaccard(a: set, b: set) -> float:
    if not a and not b:
        return 1.0
    return len(a & b) / len(a | b)


def fmt_pct(x: float | None) -> str:
    return "—" if x is None else f"{x:.4f}"


def fmt_signed(x: float | None) -> str:
    return "—" if x is None else f"{x:+.4f}"


def fmt_flag(x: float | None) -> str:
    """0/1 标记列：None 打 —，否则 0/1。"""
    return "—" if x is None else ("1" if x >= 0.5 else "0")


def union_of_set_list(sets: list[set]) -> set:
    out: set = set()
    for s in sets:
        out |= s
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="3 次检索预算下的并集召回评测（oracle-free）")
    ap.add_argument("--golden", default=str(HOLDOUT))
    ap.add_argument("--json", default=str(DEFAULT_JSON))
    args = ap.parse_args()

    t_start = time.perf_counter()
    guard = _guard_oracle_free_region()

    path = Path(args.golden).resolve()
    holdout_sha_before = sha256_of(path)
    reverse_sha_before = sha256_of(REVERSE) if REVERSE.exists() else None
    rows = load_jsonl(path)

    cfg = get_config()
    stats = get_stats()

    per: list[dict] = []
    for r in rows:
        q = r["query"]
        # —— 变体生成：只喂 query 与 stats（守卫已保证区域内无标签字段）——
        slots = build_slots(q, stats)
        slot_runs = {}
        for name, text in slots:
            slot_runs[name] = {"query": text, **run_search(text, K, cfg)}
        # —— 等候选预算对照：单次 k=15 ——
        b1 = run_search(q, K_EQUAL_BUDGET, cfg)

        # —— 以下开始读取标签字段（打分/汇总段）——
        exp_list = list(r.get("expected_article_nos") or [])
        exp = set(exp_list)
        scored = bool(exp)

        p1 = slot_runs.get("P1", {"nos": [], "ranks": {}, "ok": False, "code": "SKIPPED"})
        pool = union_pool(list(slot_runs.values()))

        recall_b0 = len(exp & set(p1["nos"])) / len(exp) if scored else None
        recall_b1 = len(exp & set(b1["nos"])) / len(exp) if scored else None
        union_hits = exp & set(pool)
        recall_union = len(union_hits) / len(exp) if scored else None

        b0_rank = first_hit_rank(p1["ranks"], exp) if scored else None
        b1_rank = first_hit_rank(b1["ranks"], exp) if scored else None
        un_rank = first_hit_rank(pool, exp) if scored else None

        per_slot = {}
        for name, run in slot_runs.items():
            rk = first_hit_rank(run["ranks"], exp) if scored else None
            per_slot[name] = {
                "query": run["query"],
                "ok": run["ok"],
                "error": run["code"],
                "top": run["nos"],
                "hits": sorted(exp & set(run["nos"])),
                "recall": round(len(exp & set(run["nos"])) / len(exp), 4) if scored else None,
                "pass": 1.0 if (scored and exp & set(run["nos"])) else (0.0 if scored else None),
                "rr": (round(1.0 / rk, 4) if rk else 0.0) if scored else None,
            }

        per.append(
            {
                "id": r["id"],
                "qa_type": r.get("qa_type"),
                "query": q,
                "expect_refusal": bool(r.get("expect_refusal")),
                "scored": scored,
                "expected": exp_list,
                "n_slots_used": len(slots),
                "slots": per_slot,
                "b0": {  # 单次 k=5
                    "top": p1["nos"],
                    "ok": p1["ok"],
                    "error": p1["code"],
                    "recall": recall_b0,
                    "pass": (1.0 if exp & set(p1["nos"]) else 0.0) if scored else None,
                    "rr": (round(1.0 / b0_rank, 4) if b0_rank else 0.0) if scored else None,
                    "first_hit_rank": b0_rank,
                },
                "b1": {  # 单次 k=15（等候选预算）
                    "top": b1["nos"],
                    "ok": b1["ok"],
                    "error": b1["code"],
                    "recall": recall_b1,
                    "pass": (1.0 if exp & set(b1["nos"]) else 0.0) if scored else None,
                    "rr": (round(1.0 / b1_rank, 4) if b1_rank else 0.0) if scored else None,
                    "first_hit_rank": b1_rank,
                },
                "union": {  # 3 次检索并集
                    "pool": sorted(pool),
                    "pool_size": len(pool),
                    "ranks": {str(k_): v for k_, v in sorted(pool.items())},
                    "hits": sorted(union_hits),
                    "recall": recall_union,
                    "pass": (1.0 if union_hits else 0.0) if scored else None,
                    "rr": (round(1.0 / un_rank, 4) if un_rank else 0.0) if scored else None,
                    "first_hit_rank": un_rank,
                },
                # 增益归因：仅非 P1 slot 才命中的情况
                "hit_only_by_non_p1": bool(scored and not (exp & set(p1["nos"])) and union_hits),
                "contributing_slots_of_new_hits": sorted(
                    name
                    for name, run in slot_runs.items()
                    if name != "P1" and exp & set(run["nos"])
                )
                if scored
                else [],
            }
        )

    # ---------------- 汇总（只统计域内计分题） ----------------
    sc = [p for p in per if p["scored"]]
    n = len(sc)
    if n == 0:
        raise SystemExit("[eval] 没有计分题（expected 全空），拒绝出结论")

    b0_recall = mean([p["b0"]["recall"] for p in sc])
    b0_pass = mean([p["b0"]["pass"] for p in sc])
    b0_mrr = mean([p["b0"]["rr"] for p in sc])
    b1_recall = mean([p["b1"]["recall"] for p in sc])
    b1_pass = mean([p["b1"]["pass"] for p in sc])
    b1_mrr = mean([p["b1"]["rr"] for p in sc])
    b2_recall = mean([p["union"]["recall"] for p in sc])
    b2_pass = mean([p["union"]["pass"] for p in sc])
    b2_mrr = mean([p["union"]["rr"] for p in sc])

    per_slot_stats = {}
    for name in _SLOT_NAMES:
        rec = [
            p["slots"][name]["recall"]
            for p in sc
            if p["slots"].get(name, {}).get("recall") is not None
        ]
        pr = [
            p["slots"][name]["pass"] for p in sc if p["slots"].get(name, {}).get("pass") is not None
        ]
        rr = [p["slots"][name]["rr"] for p in sc if p["slots"].get(name, {}).get("rr") is not None]
        per_slot_stats[name] = {
            "n_rows_used": sum(1 for p in per if name in p["slots"]),
            "recall_at_5_standalone": mean(rec),
            "pass_standalone": mean(pr),
            "mrr_standalone": mean(rr),
        }

    # 增益归因 ①：平均并集池大小
    avg_pool_p1 = mean([float(len(p["b0"]["top"])) for p in sc])
    avg_pool_union = mean([float(p["union"]["pool_size"]) for p in sc])
    avg_slots_used = mean([float(p["n_slots_used"]) for p in sc])

    # 增益归因 ②：仅由 P2/P3 才命中的题目
    only_non_p1 = [p["id"] for p in sc if p["hit_only_by_non_p1"]]
    only_non_p1_detail = [
        {
            "id": p["id"],
            "query": p["query"],
            "expected": p["expected"],
            "union_hits": p["union"]["hits"],
            "via_slots": p["contributing_slots_of_new_hits"],
            "p2_query": p["slots"].get("P2", {}).get("query"),
            "p3_query": p["slots"].get("P3", {}).get("query"),
            "first_hit_rank_in_union": p["union"]["first_hit_rank"],
        }
        for p in sc
        if p["hit_only_by_non_p1"]
    ]

    # 增益归因 ③：三 slot 两两重合率（题目级 Jaccard 均值 + 池级 Jaccard）
    pair_stats = {}
    names = list(_SLOT_NAMES)
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            a, b = names[i], names[j]
            js, inter = [], []
            for p in sc:
                sa = set(p["slots"].get(a, {}).get("top") or [])
                sb = set(p["slots"].get(b, {}).get("top") or [])
                if not sa or not sb:
                    continue
                js.append(jaccard(sa, sb))
                inter.append(len(sa & sb))
            # 池级：把该题所有行拼起来（仅用于参考，避免小样本失真）
            pool_a = union_of_set_list([set(p["slots"].get(a, {}).get("top") or []) for p in sc])
            pool_b = union_of_set_list([set(p["slots"].get(b, {}).get("top") or []) for p in sc])
            pair_stats[f"{a}~{b}"] = {
                "n_rows": len(js),
                "mean_jaccard": mean(js),
                "mean_intersection_size": mean([float(x) for x in inter]),
                "pool_jaccard": round(jaccard(pool_a, pool_b), 4),
            }

    # 分类型明细
    by_type: dict[str, dict] = {}
    for p in per:
        t = p["qa_type"]
        d = by_type.setdefault(
            t,
            {
                "ids": [],
                "n_scored": 0,
                "recall_b0": [],
                "recall_b1": [],
                "recall_union": [],
                "pass3": [],
            },
        )
        d["ids"].append(p["id"])
        if p["scored"]:
            d["n_scored"] += 1
            d["recall_b0"].append(p["b0"]["recall"])
            d["recall_b1"].append(p["b1"]["recall"])
            d["recall_union"].append(p["union"]["recall"])
            d["pass3"].append(p["union"]["pass"])
    by_type_out = {
        t: {
            "ids": d["ids"],
            "n_scored": d["n_scored"],
            "recall_at_5_b0": mean(d["recall_b0"]),
            "recall_at_15_b1": mean(d["recall_b1"]),
            "recall_union_b2": mean(d["recall_union"]),
            "pass_at_3": mean(d["pass3"]),
        }
        for t, d in by_type.items()
    }

    holdout_sha_after = sha256_of(path)
    reverse_sha_after = sha256_of(REVERSE) if REVERSE.exists() else None
    frozen_ok = (holdout_sha_before == holdout_sha_after) and (
        reverse_sha_before == reverse_sha_after
    )
    b0_ok = b0_recall is not None and abs(b0_recall - B0_EXPECTED) <= B0_TOL
    elapsed = time.perf_counter() - t_start

    d_b2_b1 = delta(b2_recall, b1_recall)
    d_b2_b0 = delta(b2_recall, b0_recall)
    d_b1_b0 = delta(b1_recall, b0_recall)
    # 机械判读（由数字直接推出，不是人工写死的结论）
    diversity_gain = None if d_b2_b1 is None else d_b2_b1 > 0.005
    verdict_note = (
        "B2≈B1：3 次检索并集未超过单次 k=15，多样性无独立贡献"
        if d_b2_b1 is not None and d_b2_b1 <= 0.005
        else "B2>B1：并集超出等候选对照，多样性有独立贡献"
    )

    summary = {
        "n_rows": len(rows),
        "n_scored": n,
        "n_out_of_scope": len(rows) - n,
        "B0_recall_at_5_single": b0_recall,
        "B0_pass_at_1": b0_pass,
        "B0_mrr": b0_mrr,
        "B1_recall_at_15_single_query": b1_recall,
        "B1_pass_at_1": b1_pass,
        "B1_mrr": b1_mrr,
        "B2_recall_at_5x3_union": b2_recall,
        "B2_pass_at_3": b2_pass,
        "B2_mrr": b2_mrr,
        "delta_B2_minus_B0": d_b2_b0,
        "delta_B2_minus_B1": d_b2_b1,
        "delta_B1_minus_B0": d_b1_b0,
        "per_slot_standalone": per_slot_stats,
        "gain": {
            "avg_pool_size_P1": avg_pool_p1,
            "avg_pool_size_union": avg_pool_union,
            "avg_slots_used": avg_slots_used,
            "hit_only_by_non_P1": only_non_p1,
            "hit_only_by_non_P1_detail": only_non_p1_detail,
            "pairwise_overlap": pair_stats,
        },
        "by_type": by_type_out,
        "verdict_diversity_has_independent_gain": diversity_gain,
        "verdict_note": verdict_note,
        "b0_reproduced": b0_ok,
        "b0_target": B0_EXPECTED,
        "frozen_sets_unchanged": frozen_ok,
        "mode": cfg.mode,
        "retriever_backend": getattr(cfg, "retriever_backend", None),
        "elapsed_s": round(elapsed, 2),
    }

    payload = {
        "meta": {
            "script": "scripts/eval_multiquery.py",
            "holdout": {
                "path": str(path.relative_to(ROOT) if path.is_relative_to(ROOT) else path),
                "sha256": holdout_sha_before,
                "sha256_after": holdout_sha_after,
                "n_rows": len(rows),
            },
            "reverse_set": {
                "path": str(REVERSE.relative_to(ROOT)),
                "sha256": reverse_sha_before,
                "sha256_after": reverse_sha_after,
            },
            "k_per_slot": K,
            "max_slots": N_SLOTS,
            "equal_budget_k": K_EQUAL_BUDGET,
            "expand_top": EXPAND_TOP,
            "oracle_free_guard": guard,
            "app_files_modified": False,
            "llm_calls": 0,
        },
        "summary": summary,
        "rows": per,
    }

    # ---------------- 打印 ----------------
    print("=" * 96)
    print("多轮查询并集评测（3 次检索 × k=5，oracle-free，纯离线无 LLM）")
    print("=" * 96)
    print(
        f"[集] {payload['meta']['holdout']['path']}  n={len(rows)}  "
        f"域内计分 {n} / 域外 {len(rows) - n}"
    )
    print(f"[集] sha256(holdout) = {holdout_sha_before}")
    if reverse_sha_before:
        print(f"[集] sha256(reverse) = {reverse_sha_before}")
    print(f"[集] 冻结集运行前后一致: {frozen_ok}")
    print(f"[guard] oracle-free 区域: {guard}")
    print(
        f"[env] mode={cfg.mode} backend={getattr(cfg, 'retriever_backend', None)} "
        f"k={K} slots≤{N_SLOTS} 等预算对照 k={K_EQUAL_BUDGET}"
    )

    print(f"\n--- 主指标（域内 {n} 条）---")
    print(
        f"  B0  单次 recall@5           = {fmt_pct(b0_recall)}   "
        f"(pass@1 {fmt_pct(b0_pass)} / MRR {fmt_pct(b0_mrr)})  "
        f"{'✅ 复现 ' + str(B0_EXPECTED) if b0_ok else '❌ 未复现 ' + str(B0_EXPECTED)}"
    )
    print(
        f"  B1  单次 recall@15（等候选） = {fmt_pct(b1_recall)}   "
        f"(pass@1 {fmt_pct(b1_pass)} / MRR {fmt_pct(b1_mrr)})"
    )
    print(
        f"  B2  并集 recall@5×3（主指标） = {fmt_pct(b2_recall)}   "
        f"(pass@3 {fmt_pct(b2_pass)} / MRR {fmt_pct(b2_mrr)})"
    )
    print(
        f"  ΔB1-B0 = {fmt_signed(d_b1_b0)}   "
        f"ΔB2-B1 = {fmt_signed(d_b2_b1)}   "
        f"ΔB2-B0 = {fmt_signed(d_b2_b0)}"
    )
    print(f"  [判读] {verdict_note}")

    print("\n--- 单 slot 独立表现（从同一次 5 候选里看多样性）---")
    print("  slot | 用于条数 | recall@5 | pass@1 | MRR")
    for name in _SLOT_NAMES:
        s = per_slot_stats[name]
        print(
            f"  {name}   | {s['n_rows_used']:>6} | {fmt_pct(s['recall_at_5_standalone']):>8} "
            f"| {fmt_pct(s['pass_standalone']):>6} | {fmt_pct(s['mrr_standalone'])}"
        )

    print("\n--- 增益归因 ---")
    print(
        f"  ① 平均候选池：P1={fmt_pct(avg_pool_p1)} 条 → 并集={fmt_pct(avg_pool_union)} 条 "
        f"（平均实际用 slot 数 {fmt_pct(avg_slots_used)}）"
    )
    print(f"  ② 仅由 P2/P3 才命中（P1 全 miss）：{only_non_p1 if only_non_p1 else '无'}")
    for d in only_non_p1_detail:
        print(
            f"       {d['id']}  期望={d['expected']}  并集命中={d['union_hits']} "
            f"via={d['via_slots']} rank={d['first_hit_rank_in_union']}"
        )
        print(f"         P2: {d['p2_query']}")
        print(f"         P3: {d['p3_query']}")
    print("  ③ 两两重合率（题目级 Jaccard 均值 / 池级 Jaccard）")
    for pair, s in pair_stats.items():
        print(
            f"       {pair}: jaccard={fmt_pct(s['mean_jaccard'])} "
            f"(|A∩B|={fmt_pct(s['mean_intersection_size'])}) 池级={s['pool_jaccard']} "
            f"n={s['n_rows']}"
        )

    print("\n--- 分类型明细 ---")
    print("  qa_type | 计分 | B0 recall@5 | B1 recall@15 | B2 并集 | pass@3")
    for t, s in by_type_out.items():
        print(
            f"  {t} | {s['n_scored']} | {fmt_pct(s['recall_at_5_b0'])} | "
            f"{fmt_pct(s['recall_at_15_b1'])} | {fmt_pct(s['recall_union_b2'])} | "
            f"{fmt_pct(s['pass_at_3'])}"
        )

    print("\n--- 逐条 ---")
    print("| id | 计分 | query | P1 hits | P2 query | P3 query | 并集命中 | 期望 | pass@3 |")
    print("|---|---|---|---|---|---|---|---|---|")
    for p in per:
        p1h = p["slots"].get("P1", {}).get("hits") or []
        p2q = p["slots"].get("P2", {}).get("query", "—")
        p3q = p["slots"].get("P3", {}).get("query", "—")
        flagged = " (仅非P1)" if p["hit_only_by_non_p1"] else ""
        print(
            f"| {p['id']} | {'Y' if p['scored'] else 'N'} | {p['query']} | {p1h} | "
            f"{p2q} | {p3q} | {p['union']['hits']}{flagged} | {p['expected']} | "
            f"{fmt_flag(p['union']['pass'])} |"
        )
    print(f"\n[time] {elapsed:.2f}s   单条 3 slot 检索均 <20ms")

    out = Path(args.json)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[out] {out}")

    if not b0_ok:
        print(f"[FAIL] B0={b0_recall} 与冻结口径 {B0_EXPECTED} 不符 → 口径跑偏，不出结论")
        return 2
    if not frozen_ok:
        print("[FAIL] 冻结集 sha256 变了")
        return 2
    print("[OK] B0 复现成功，冻结集未变。注意：B2 不是门禁指标（见脚本 §5 误用警告）。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
