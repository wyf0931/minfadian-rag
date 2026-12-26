"""评测口径 SSOT 的回归测试（`scripts/eval_metrics.py`）。

目的：把"同一句门禁三种实现"（`GATE_CALIBRATION.md §4`）钉死在测试里——
分数召回 vs 二元命中、Wilson 边界、L1 四条件、n<30 / n>=30 门禁形式切换，
以及 `eval.py` 与 `qa_holdout.py` 对同一 fixture 的一致判定。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import eval_metrics as m  # noqa: E402


# --------------------------------------------------------------------------- #
# 1) 分数召回 vs 二元命中：多 gold 题会分叉
# --------------------------------------------------------------------------- #
def test_fractional_recall_differs_from_binary_hit():
    hits, expected = [1165, 7, 9], {1165, 238}  # gq-002 形状：命中 1/2
    assert m.recall_at_k(hits, expected) == pytest.approx(0.5)  # 分数口径：部分给分
    assert m.hit_at_k(hits, expected) == 1.0  # 二元口径：命中即 1
    # 反之全中也必须两侧同时为 1
    assert m.recall_at_k([238, 1165], expected) == 1.0
    assert m.hit_at_k([238, 1165], expected) == 1.0
    # 无 expected（域外行）→ nan，调用方不得计入分母
    assert m.recall_at_k(hits, []) != m.recall_at_k(hits, [])  # NaN
    assert m.mean_ignore_nan([float("nan"), 0.5]) == pytest.approx(0.5)


# --------------------------------------------------------------------------- #
# 2) Wilson 边界（已知值 0.1206 / 0.6458）
# --------------------------------------------------------------------------- #
def test_wilson_ci_known_values_and_edges():
    lo, hi = m.wilson_ci(3, 9)
    assert round(lo, 4) == 0.1206
    assert round(hi, 4) == 0.6458
    assert m.wilson_ci(0, 9)[0] == 0.0
    assert m.wilson_ci(9, 9)[1] == 1.0
    assert m.wilson_ci(0, 0) == (0.0, 1.0)  # 零样本 = 完全无信息


# --------------------------------------------------------------------------- #
# 3) l1_answer_correct 四条分支（命中 / 未命中 / 幻觉 / 空答）
# --------------------------------------------------------------------------- #
def _row(**kw) -> dict:
    base = {
        "id": "t-1",
        "expect_refusal": False,
        "expected_article_nos": [617],
        "citations": [{"article_no": 617, "snippet": "出卖人交付的标的物不符合质量要求"}],
        "hallucinated": 0,
        "answer": "依据《民法典》第617条，可以请求承担违约责任。",
    }
    base.update(kw)
    return base


def test_l1_answer_correct_hit_requires_verifiable_quote():
    assert m.l1_answer_correct(_row()) is True
    # 引用条号不在 expected → 未命中
    assert m.l1_answer_correct(_row(citations=[{"article_no": 999, "snippet": "x"}])) is False
    # 幻觉条号 / 空答 → 0 分（空答等同拒答，AC-6.5 ⑤）
    assert m.l1_answer_correct(_row(hallucinated=1)) is False
    assert m.l1_answer_correct(_row(answer="   \n")) is False
    # 域外行归 L0 → None，不进 L1 分子分母
    assert m.l1_answer_correct(_row(expect_refusal=True)) is None
    assert m.l1_answer_correct(_row(expected_article_nos=[])) is None


def test_l1_answer_correct_rejects_unverifiable_citation():
    """snippet 不是语料原文子串 → 该行判错（L0-③ 可核验性透传到 L1）。"""
    bad = _row(citations=[{"article_no": 617, "snippet": "这段文字并不在第六百一十七条原文里"}])
    assert m.l1_answer_correct(bad) is False
    # 无法解析的 article_no 同样不可核验
    assert m.l1_answer_correct(_row(citations=[{"article_no": None, "snippet": "x"}])) is False


# --------------------------------------------------------------------------- #
# 4) l1_gate：n=9（Wilson 下界）vs n=30（点估计）分支切换
# --------------------------------------------------------------------------- #
def test_l1_gate_switches_form_at_n30(monkeypatch):
    monkeypatch.delenv("ANSWER_CORRECT_GATE", raising=False)
    monkeypatch.delenv("ANSWER_CORRECT_GATE_SMALL", raising=False)
    monkeypatch.delenv("L1_SMALL_N_BLOCKING", raising=False)
    # n=9 默认：advisory（不阻断），口径必须自我暴露“n<30 无功效”
    for rate in (9 / 9, 8 / 9, 6 / 9):
        passed_small, form_small = m.l1_gate(rate, 9)
        assert passed_small is True
        assert form_small.startswith("advisory") and "n=9<30" in form_small
    # n=9 显式开启阻断：9/9 → Wilson 下界 0.7008 ≥ 0.60 PASS；8/9 → 0.5651 < 0.60 FAIL
    monkeypatch.setenv("L1_SMALL_N_BLOCKING", "1")
    passed, form = m.l1_gate(9 / 9, 9)
    assert passed is True
    assert "wilson_lower>=0.6" in form and "n=9<30" in form
    passed8, form8 = m.l1_gate(8 / 9, 9)
    assert passed8 is False and "wilson_lower" in form8
    monkeypatch.delenv("L1_SMALL_N_BLOCKING", raising=False)
    # n=30：0.90 点估计 → PASS，口径切换为 point
    passed30, form30 = m.l1_gate(0.90, 30)
    assert passed30 is True and "point>=0.9" in form30
    # n=30：0.85 → FAIL（Wilson 下界口径在 n=30 时会更严，这里确认已切到点估计）
    assert m.l1_gate(0.85, 30)[0] is False
    # 无计分行 → 一律 FAIL（防“没有数据也算通过”）
    assert m.l1_gate(None, 0)[0] is False


def test_l1_gate_env_override(monkeypatch):
    monkeypatch.setenv("L1_SMALL_N_BLOCKING", "1")
    monkeypatch.setenv("ANSWER_CORRECT_GATE_SMALL", "0.55")
    passed, form = m.l1_gate(8 / 9, 9)
    assert passed is True and "0.55" in form


# --------------------------------------------------------------------------- #
# 5) 两个脚本对同一 fixture 的判定一致（防口径再漂移）
# --------------------------------------------------------------------------- #
def _load_script(name: str):
    path = ROOT / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"_qa_{name}", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_eval_and_holdout_share_one_definition():
    """同一份逐行 fixture 必须被两个脚本解释成同一组 L1 数字。

    历史上 `eval.py:169` 用分数召回、`qa_holdout.py:150` 只打印、`:182-184` 任一 miss
    即 FAIL——同一句门禁三种结论。现在两边都只调 `eval_metrics`，本测试用
    "eval 的 per_query 形状" 和 "holdout 的 per 行形状" 喂同一批数据。
    """
    eval_mod = _load_script("eval")
    holdout_mod = _load_script("qa_holdout")

    # eval.py 的 e2e per_query 形状（te 提供的字段）
    eval_rows = [
        {  # 正确
            "id": "gq-001",
            "type": "colloquial",
            "expect_refusal": False,
            "expected_article_nos": [617],
            "citations": [{"article_no": 617, "snippet": "出卖人交付的标的物不符合质量要求"}],
            "answer": "依据《民法典》第617条…",
            "hallucinated": 0,
        },
        {  # 命中但引用不可核验 → 错
            "id": "gq-002",
            "type": "colloquial",
            "expect_refusal": False,
            "expected_article_nos": [1165],
            "citations": [{"article_no": 1165, "snippet": "伪造片段"}],
            "answer": "…",
            "hallucinated": 0,
        },
        {  # 域外行：不进 L1
            "id": "gq-015",
            "type": "out_of_scope",
            "expect_refusal": True,
            "expected_article_nos": [],
            "citations": [],
            "answer": "无法依据民法典条文回答该问题。",
            "hallucinated": 0,
        },
    ]
    # qa_holdout.py 的 per 行形状（额外字段不干扰）
    holdout_rows = [
        {**row, "qa_type": row["type"], "expected": row["expected_article_nos"]}
        for row in eval_rows
    ]

    a = m.l1_aggregate(eval_rows)
    b = m.l1_aggregate(holdout_rows)
    assert a["n"] == b["n"] == 2  # 域外行被排除
    assert a["correct"] == b["correct"] == 1
    assert a["rate"] == b["rate"] == pytest.approx(0.5)
    assert a["failed_ids"] == b["failed_ids"] == ["gq-002"]

    # 两个脚本必须真的 import 了同一个模块对象（而不是各自维护副本）
    assert eval_mod.l1_gate is m.l1_gate and holdout_mod.l1_gate is m.l1_gate
    assert eval_mod.l1_aggregate is m.l1_aggregate
    assert holdout_mod.l1_aggregate is m.l1_aggregate

    # 两侧门禁形式/结论同源（n=2 → Wilson 分支）
    ga, fa = m.l1_gate(a["rate"], a["n"])
    gb, fb = holdout_mod.l1_gate(b["rate"], b["n"])
    assert ga == gb and fa == fb
