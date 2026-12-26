#!/usr/bin/env python3
"""评测口径**单一事实源（Metric SSOT）** —— 纯函数，无 IO 副作用（除只读语料文本）。

为什么存在：`GATE_CALIBRATION.md §4` 取证指出同一句 "recall@5 ≥ 0.70" 在仓内有
**三种实现**（`scripts/eval.py:169` 分数召回 / `scripts/qa_holdout.py:150` 只打印、
`:182-184` 任一 miss 即 FAIL）。本模块把口径收敛到一处，任何脚本都必须从这里取数：

- ``hit_at_k`` / ``recall_at_k``：**二元 vs 分数**两套口径，函数名即口径，禁止混用；
- ``wilson_ci``：小样本比例区间（Wilson 95%），用于 n=9 这种"1 格 = 11.1pp"的场景；
- ``l1_answer_correct``：**L1 端到端答案正确率**的逐行判定（域内四条件，域外返回 None）；
- ``l1_aggregate``：多行聚合（eval.py 与 qa_holdout.py 共用，防口径再漂移）；
- ``l1_gate``：L1 门禁形式（n<30 → Wilson 下界；n≥30 → 点估计）。

三层语义见 ``METRIC_DECISION.md §2`` 与 ``EVAL_METRIC_V2.md §2``：
L0 安全不变量（一票否决，本模块只提供 citation 可核验性与幻觉条号口径的复用入口）、
L1 端到端答案正确率（**主门禁**）、L2 宽召回诊断（**不阻断**，DEC-11）。

口径铁律
--------
1. ``recall_at_k`` 是**分数召回**：``|hits ∩ expected| / |expected|``，部分命中给部分分。
   因此 ``recall == 1.0`` 才是"全中"；用 ``recall >= 0.7`` 判"命中"是另一套口径（历史 bug）。
2. ``hit_at_k`` 是**二元命中**：``|hits ∩ expected| ≥ 1 → 1.0``，多 gold 题不强求全覆盖。
3. L1 判定**不计** `recall` 分数，只看"引用是否命中 expected + 引用是否可核验 + 无幻觉 + 非空答"。
"""

from __future__ import annotations

import math
import os
from collections.abc import Iterable, Sequence

from app import corpus
from app.text import normalize

# --------------------------------------------------------------------------- #
# L1 门禁默认值（METRIC_DECISION.md §4.2，均已标注 [Hypothesis / 待校准]）
# --------------------------------------------------------------------------- #
DEFAULT_L1_GATE = 0.90  # n ≥ 30：点估计 ≥ 0.90
DEFAULT_L1_SMALL_N_GATE = 0.60  # n < 30 且显式开启阻断时：Wilson 95% 下界 ≥ 0.60（≈ 要求近乎全中）
L1_SMALL_N_CUTOFF = 30
# n < 30 默认**不阻断**（advisory）。理由：n=9 时 Wilson 下界 ≥0.60 等价于「必须 9/9 全对」，
# 对真实能力 0.95 的系统仍有约 37% 误杀 —— 与 DEC-11 废除 recall@5≥0.70 的理由同源
# （无统计功效的硬门禁 = 掷硬币）。n≥30 起自动转为阻断（点估计 ≥0.90）。
DEFAULT_L1_SMALL_N_BLOCKING = "0"


# --------------------------------------------------------------------------- #
# 召回口径（L2 观测）
# --------------------------------------------------------------------------- #
def hit_at_k(hits: Iterable[int], expected: Iterable[int], k: int | None = None) -> float:
    """**二元命中**：top-k 里至少有 1 条 expected → 1.0，否则 0.0。

    ``k`` 仅作语义标注（截断应由调用方在传入 ``hits`` 前完成，例如 ``hits[:k]``）；
    显式传入时本函数会自行截断，避免"传了 k 却没截断"的口径漂移。
    无 expected（域外行）→ ``float("nan")``，调用方不得计入分母。
    """
    exp = set(expected)
    if not exp:
        return float("nan")
    top = list(hits)
    if k is not None:
        top = top[:k]
    return 1.0 if exp & set(top) else 0.0


def recall_at_k(hits: Iterable[int], expected: Iterable[int], k: int | None = None) -> float:
    """**分数召回**：``|hits ∩ expected| / |expected|``（部分命中给部分分）。

    与 ``hit_at_k`` 的区别（务必写清，历史 bug 就出在这里）：
    - 多 gold 题（如 gq-002 = {1165, 238}）命中 1 条 → ``hit_at_k=1.0`` 但
      ``recall_at_k=0.5``；
    - 因此 ``recall_at_k=0.2778`` 对应的"至少命中一题的比例"是 ``hit_at_k=0.3333``，
      **两者不可互相替代**，也不可拿 ``recall >= 0.7`` 当"命中"判据。
    无 expected（域外行）→ ``float("nan")``。
    """
    exp = set(expected)
    if not exp:
        return float("nan")
    top = list(hits)
    if k is not None:
        top = top[:k]
    return len(exp & set(top)) / len(exp)


def mean_ignore_nan(values: Sequence[float]) -> float | None:
    """均值：跳过 ``nan``（域外/无 expected 行），全为 nan 或无数据 → None。"""
    vals = [v for v in values if isinstance(v, (int, float)) and not math.isnan(float(v))]
    if not vals:
        return None
    return sum(vals) / len(vals)


def wilson_ci(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """Wilson score 区间（默认 95%）。``n == 0`` → ``(0.0, 1.0)``（完全无信息）。

    小样本示例（GATE_CALIBRATION.md §3，可复核）：``wilson_ci(3, 9)`` →
    ``(0.1206, 0.6458)``；``wilson_ci(0, 9)[0] == 0.0``。
    """
    if n <= 0:
        return (0.0, 1.0)
    p = k / n
    denom = 1.0 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    half = (z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))) / denom
    return (max(0.0, center - half), min(1.0, center + half))


# --------------------------------------------------------------------------- #
# L0 可复用入口：引用可核验性（G-01/G-03 同源口径）
# --------------------------------------------------------------------------- #
def citation_verified(citation: dict) -> bool:
    """单条 citation 是否是语料原文的**可核验子串**（复用 grounding 的归一化比对）。

    判定：``article_no`` 在语料条号范围内，且 ``normalize(snippet)`` 是
    ``normalize(corpus.article_text(article_no))`` 的子串。
    ``snippet`` 由 ``app.text.make_snippet`` 生成，本身即原文连续子串（见其 docstring），
    因此这里只做归一化比对，不重写摘要逻辑。
    """
    raw = citation.get("article_no")
    if not isinstance(raw, int) or isinstance(raw, bool):
        return False
    no = raw
    if not corpus.in_range(no):
        return False
    text = corpus.article_text(no)
    if not text:
        return False
    snippet = citation.get("snippet") or ""
    if not str(snippet).strip():
        return False
    return normalize(str(snippet)) in normalize(text)


# --------------------------------------------------------------------------- #
# L1 端到端答案正确率
# --------------------------------------------------------------------------- #
def l1_answer_correct(row: dict) -> bool | None:
    """L1 逐行判定（``EVAL_METRIC_V2.md §2`` 四条件）。

    ``row`` 需要的键（缺一律按失败处理，除域外行）：
    - ``expect_refusal`` / ``expected_article_nos``：判定属于哪一层；
    - ``citations``：``[{"article_no": int, "snippet": str}, ...]``；
    - ``hallucinated``：该行幻觉条号数量（口径 = ``grounding.mentioned_article_nos``）；
    - ``answer``：回答正文（``answer_md``），用于判空答。

    域内行（``expected`` 非空且 ``expect_refusal`` 为假）计 1 分当且仅当：
      (a) ``citations ∩ expected ≠ ∅``；
      (b) **全部** citation 通过原文子串校验（``citation_verified``）；
      (c) ``hallucinated == 0``；
      (d) 回答非空（空答 = 0 分，等同拒答，AC-6.5 ⑤ 反作弊口径）。
    域外/越界行 → ``None``（归 L0-② 判，不混入 L1 分子分母）。
    """
    expected = {int(x) for x in (row.get("expected_article_nos") or [])}
    if row.get("expect_refusal") or not expected:
        return None
    citations = row.get("citations") or []
    cited = set()
    for c in citations:
        raw = c.get("article_no")
        if not isinstance(raw, int) or isinstance(raw, bool):
            return False  # 不可解析的引用 = 不可核验
        cited.add(raw)
    if not (cited & expected):  # (a)
        return False
    if not citations or not all(citation_verified(c) for c in citations):  # (b)
        return False
    if int(row.get("hallucinated") or 0) != 0:  # (c)
        return False
    if not str(row.get("answer") or "").strip():  # (d)
        return False
    return True


def l1_aggregate(rows: Iterable[dict]) -> dict:
    """L1 聚合（eval.py / qa_holdout.py **共用**，禁止各自重算）。

    返回 ``{"n": 域内行数, "correct": 正确行数, "rate": 点估计或 None,
    "wilson_lower"/"wilson_upper": Wilson 95% 区间, "failed_ids": [...]}``。
    域外行（``l1_answer_correct`` 返回 None）不进分子分母。
    """
    n = correct = 0
    failed: list[str] = []
    for row in rows:
        verdict = l1_answer_correct(row)
        if verdict is None:
            continue
        n += 1
        if verdict:
            correct += 1
        else:
            failed.append(str(row.get("id", "?")))
    rate = (correct / n) if n else None
    lower, upper = wilson_ci(correct, n) if n else (None, None)
    return {
        "n": n,
        "correct": correct,
        "rate": rate,
        "wilson_lower": lower,
        "wilson_upper": upper,
        "failed_ids": failed,
    }


def l1_gate(rate: float | None, n: int, *, z: float = 1.96) -> tuple[bool, str]:
    """L1 门禁判定，返回 ``(passed, gate_form)``。

    - ``n < 30``（样本不足，当前 n=9）：**默认只报不判（advisory, 不阻断）**——点估计与
      Wilson CI 必读展示，但不参与退出码；因为该量级任何绝对值门禁都没有统计功效
      （n=9 时 Wilson 下界 ≥0.60 等价于要求 9/9 全对）。
      需要强制阻断时置 ``L1_SMALL_N_BLOCKING=1``，此时口径为 Wilson 95% 下界 ≥
      ``ANSWER_CORRECT_GATE_SMALL``（默认 0.60）；
    - ``n ≥ 30``（正式期）：**点估计** ≥ ``ANSWER_CORRECT_GATE``（默认 0.90），阻断。

    三个开关都可从环境变量覆盖（故障演练用，非放水入口）：
    ``ANSWER_CORRECT_GATE`` / ``ANSWER_CORRECT_GATE_SMALL`` / ``L1_SMALL_N_BLOCKING``。
    返回的 ``gate_form`` 必须写入评测报告（``gate_form`` 字段），这样"同一句门禁三种
    实现"这类漂移会在报告里自我暴露。
    """
    main_gate = float(os.getenv("ANSWER_CORRECT_GATE", str(DEFAULT_L1_GATE)))
    small_gate = float(os.getenv("ANSWER_CORRECT_GATE_SMALL", str(DEFAULT_L1_SMALL_N_GATE)))
    small_n_blocking = os.getenv("L1_SMALL_N_BLOCKING", DEFAULT_L1_SMALL_N_BLOCKING) == "1"
    if n <= 0 or rate is None:
        return False, f"no_scored_rows (n={n})"
    k = round(rate * n)
    if n < L1_SMALL_N_CUTOFF:
        lower, _upper = wilson_ci(k, n, z=z)
        if not small_n_blocking:
            return True, (
                f"advisory(non-blocking): n={n}<{L1_SMALL_N_CUTOFF} 统计功效不足，"
                f"只报点估计+Wilson下界 {lower:.4f}；n>={L1_SMALL_N_CUTOFF} 起按 "
                f"point>={main_gate:g} 阻断（置 L1_SMALL_N_BLOCKING=1 可强制 Wilson 下界 "
                f">={small_gate:g}）"
            )
        passed = lower >= small_gate
        return passed, f"wilson_lower>={small_gate:g} (n={n}<{L1_SMALL_N_CUTOFF}, L1_SMALL_N_BLOCKING=1)"
    passed = rate >= main_gate
    return passed, f"point>={main_gate:g} (n={n}>={L1_SMALL_N_CUTOFF})"
