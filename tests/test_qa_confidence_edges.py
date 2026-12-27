"""QA_SMOKE_R4 O-2 回归：作答但零引用必须落 low 档，且拒答/weak 上限不变。

对应缺陷：``estimate(top_score=0.0)``（无引用、非拒答、非 weak/no_hit）曾返回
45/medium —— 状态满权 0.45 未被「证据缺失」惩罚，未来若出现绕过 grounding 的
作答路径，就会出现「零引用却显示中档」。修复后：零引用的作答把证据项归零，
总分上限 39（<40 ⇒ low）。
"""

from __future__ import annotations

import pytest

from app.confidence import CAPS, estimate


def _lookup_hit(article_no: int) -> str | None:
    return "甲乙丙" if article_no == 100 else None


def _citations(snippet: str = "甲乙") -> list[dict]:
    return [{"article_no": 100, "article_label": "第100条", "snippet": snippet}]


ANSWERED_NO_CITATION_CASES: list[dict] = [
    {"top_score": 0.0},
    {"top_score": 0.075},
    {"top_score": 0.15, "coverage": 0.5},
    {"top_score": 1.0, "coverage": 1.0},
    {"top_score": 0.0, "direct_hit": True},
    {"top_score": 1.0, "direct_hit": True, "coverage": 1.0},
]


@pytest.mark.parametrize("kwargs", ANSWERED_NO_CITATION_CASES)
def test_answered_without_citations_is_low(kwargs: dict) -> None:
    out = estimate(citations=[], **kwargs)
    assert out["refused"] is False and out["weak"] is False and out["no_hit"] is False
    assert out["components"]["no_citation_answer"] is True
    assert out["components"]["citations_total"] == 0
    assert out["components"]["evidence"] == 0.0  # 证据项按缺失处理
    assert out["components"]["verifiability"] == 0.0
    assert out["score"] <= 40, out["score"]
    assert out["band"] == "low" and out["label"] == "低"
    # calibrated 语义不变
    assert out["calibrated"] is False
    assert any("零引用" in n for n in out["notes"])


def test_reported_case_is_39_low() -> None:
    """QA 报告的最小复现：``estimate(top_score=0.0)`` 45/medium → 39/low。"""
    out = estimate(top_score=0.0, citations=[])
    assert out["score"] == 39
    assert out["band"] == "low"
    # 原始证据项仍可复算（透明性）
    assert out["components"]["evidence_raw"] == 0.0


def test_refused_upper_bound_still_25() -> None:
    out = estimate(
        refused=True,
        direct_hit=True,
        top_score=1.0,
        coverage=1.0,
        citations=_citations(),
        text_lookup=_lookup_hit,
    )
    assert CAPS["refused"] == 25
    assert out["score"] <= 25 and out["band"] == "low"


@pytest.mark.parametrize("weak,no_hit", [(True, False), (False, True)])
def test_weak_upper_bound_still_60(weak: bool, no_hit: bool) -> None:
    out = estimate(
        weak=weak,
        no_hit=no_hit,
        direct_hit=True,
        top_score=1.0,
        citations=_citations(),
        text_lookup=_lookup_hit,
    )
    assert CAPS["weak"] == 60
    assert out["score"] <= 60
    assert out["band"] != "high"


def test_weak_without_citations_stays_below_40_and_under_60() -> None:
    out = estimate(weak=True, direct_hit=True, top_score=1.0, citations=[])
    assert out["score"] <= 60  # weak 上限未被放宽
    assert out["score"] <= 40  # 零引用上限同时生效
    assert out["band"] == "low"


def test_answer_with_verifiable_citation_is_not_capped_by_no_citation_rule() -> None:
    """有可核验引用时口径不变（回归保护：不误伤正常作答）。"""
    out = estimate(top_score=0.15, citations=_citations(), text_lookup=_lookup_hit)
    assert out["components"]["no_citation_answer"] is False
    assert out["components"]["evidence"] == 1.0
    assert out["components"]["verifiability"] == 1.0
    assert out["score"] == 100 and out["band"] == "high"
