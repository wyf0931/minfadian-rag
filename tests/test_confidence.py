"""内部质检置信度（app/confidence.py）单测：边界 / 单调性 / 拒答低分 / 权重可复算。"""

from __future__ import annotations

import pytest

from app.confidence import (
    ABS_FLOOR,
    BASIS,
    CALIBRATED,
    EVIDENCE_FULL,
    WEIGHTS,
    estimate,
    verify_citations,
)


def _lookup(table: dict[int, str]):
    return lambda no: table.get(no)


def _citations(*snippets: str) -> list[dict]:
    return [
        {"article_no": 100 + i, "article_label": f"第{100 + i}条", "snippet": s}
        for i, s in enumerate(snippets)
    ]


def test_constants_are_documented_ones() -> None:
    assert EVIDENCE_FULL == 0.15
    assert ABS_FLOOR == 0.03
    assert WEIGHTS == {"status": 0.45, "evidence": 0.35, "verifiability": 0.20}
    assert BASIS == "heuristic_v1"
    assert CALIBRATED is False


def test_weights_are_recomputable() -> None:
    """满分链式：直达命中 + 可核验引用 → 状态/证据/可核验三项全 1.0 → 100 分。"""
    out = estimate(
        direct_hit=True,
        top_score=0.0,
        citations=_citations("甲乙"),
        text_lookup=_lookup({100: "甲乙丙"}),
    )
    assert out["components"]["status"] == 1.0
    assert out["components"]["evidence"] == 1.0
    assert out["components"]["verifiability"] == 1.0
    assert out["score"] == round(100 * (0.45 * 1.0 + 0.35 * 1.0 + 0.20 * 1.0))
    assert out["band"] == "high" and out["label"] == "高"


def test_weights_are_recomputable_without_citations() -> None:
    """零引用（QA_SMOKE_R4 O-2）：证据项归零，即使 direct_hit 也不得进 high。"""
    out = estimate(direct_hit=True, top_score=0.0, citations=[])
    assert out["components"]["status"] == 1.0
    assert out["components"]["evidence"] == 0.0
    assert out["components"]["evidence_raw"] == 1.0
    assert out["components"]["verifiability"] == 0.0
    assert out["score"] == 39  # 原始 45 → 按 no_citation 上限 39（<40 必落 low）
    assert out["band"] == "low"


def test_refused_is_low_and_capped() -> None:
    """拒答不得出现「高置信的拒答」。"""
    out = estimate(
        refused=True,
        top_score=1.0,
        direct_hit=True,
        citations=_citations("x"),
        text_lookup=_lookup({100: "x"}),
    )
    assert out["refused"] is True
    assert out["score"] <= 25
    assert out["band"] == "low"
    assert out["label"] == "低"
    assert any("上限 25" in n for n in out["notes"])


@pytest.mark.parametrize("flag", ["weak", "no_hit"])
def test_weak_or_no_hit_capped_at_60(flag: str) -> None:
    out = estimate(
        weak=flag == "weak",
        no_hit=flag == "no_hit",
        direct_hit=True,
        top_score=1.0,
        citations=_citations("x"),
        text_lookup=_lookup({100: "x"}),
    )
    assert out["score"] == 60
    assert out["band"] != "high"
    assert out["components"]["status"] == 0.4


def test_evidence_monotonic_in_top_score() -> None:
    """证据项随 top_score 单调不减（零引用时看 evidence_raw，总分被 39 上限压平）。"""
    raws = [
        estimate(top_score=t, citations=[])["components"]["evidence_raw"]
        for t in (0.0, 0.03, 0.075, 0.15, 0.30, 1.0)
    ]
    assert raws == sorted(raws), raws
    assert raws[0] < raws[-1]
    scores = [
        estimate(top_score=t, citations=[])["score"]
        for t in (0.0, 0.03, 0.075, 0.15, 0.30, 1.0)
    ]
    assert scores == sorted(scores), scores
    assert max(scores) <= 40  # 零引用一律 ≤40


def test_evidence_normalization_saturates() -> None:
    low = estimate(top_score=0.075, citations=[])["components"]["evidence_raw"]
    high = estimate(top_score=EVIDENCE_FULL, citations=[])["components"]["evidence_raw"]
    sat = estimate(top_score=1.0, citations=[])["components"]["evidence_raw"]
    assert low == pytest.approx(0.5)
    assert high == pytest.approx(1.0)
    assert sat == 1.0


def test_coverage_enters_evidence_with_documented_weight() -> None:
    no_cov = estimate(top_score=0.15, coverage=None, citations=[])["components"]["evidence_raw"]
    zero_cov = estimate(top_score=0.15, coverage=0.0, citations=[])["components"]["evidence_raw"]
    full_cov = estimate(top_score=0.15, coverage=1.0, citations=[])["components"]["evidence_raw"]
    assert no_cov == 1.0
    assert zero_cov == pytest.approx(0.8)
    assert full_cov == pytest.approx(1.0)


def test_verifiability_counts_locatable_snippets() -> None:
    # ``_citations`` 依次给 article_no 100/101/102；lookup 只有 100/101 的原文，
    # 因此仅第 1 条（"甲乙" ∈ #100 原文）可核验，#102 取不到原文 → 不可核验。
    lookup = _lookup({100: "甲乙丙丁", 101: "戊己庚辛"})
    verified, total = verify_citations(_citations("甲乙", "不存在", "戊己"), lookup)
    assert (verified, total) == (1, 3)

    # 串条号的 snippet 不算可核验（"甲乙" 并不在 #101 原文里）
    cross = verify_citations([{"article_no": 101, "snippet": "甲乙"}], lookup)
    assert cross == (0, 1)

    # 多条都能命中时逐条累加
    both = verify_citations(
        [{"article_no": 100, "snippet": "甲乙"}, {"article_no": 101, "snippet": "戊己"}],
        lookup,
    )
    assert both == (2, 2)


def test_unverifiable_citations_lower_score() -> None:
    good = estimate(
        top_score=0.2, citations=_citations("甲乙"), text_lookup=_lookup({100: "甲乙丙"})
    )
    bad = estimate(top_score=0.2, citations=_citations("甲乙"), text_lookup=_lookup({}))
    assert good["components"]["verifiability"] == 1.0
    assert bad["components"]["verifiability"] == 0.0
    assert good["score"] > bad["score"]


def test_missing_lookup_is_not_fabricated() -> None:
    """语料缺失时不得假装「可核验」。"""
    out = estimate(
        top_score=0.2, citations=_citations("甲乙"), text_lookup=lambda _no: None
    )
    assert out["components"]["verifiability"] == 0.0
    assert out["components"]["citations_verified"] == 0


def test_answer_without_citations_scores_zero_verifiability() -> None:
    out = estimate(top_score=0.3, citations=[])
    assert out["components"]["citations_total"] == 0
    assert out["components"]["verifiability"] == 0.0


def test_deterministic_and_json_shaped() -> None:
    locations = {100: "甲"}

    def run() -> dict:
        return estimate(
            top_score=0.12,
            coverage=0.5,
            citations=_citations("甲"),
            evidence_count=3,
            text_lookup=_lookup(locations),
        )

    a = run()
    b = run()
    assert a == b
    assert 0 <= a["score"] <= 100
    assert set(a) >= {
        "score",
        "band",
        "label",
        "components",
        "basis",
        "calibrated",
        "notes",
    }
    assert a["basis"] == "heuristic_v1" and a["calibrated"] is False


def test_band_boundaries() -> None:
    # 通过构造组件值命中 40 / 70 两个边界附近
    med = estimate(weak=True, direct_hit=True, citations=_citations("x"), text_lookup=_lookup({100: "x"}))
    assert med["score"] == 60 and med["band"] == "medium" and med["label"] == "中"
    high = estimate(direct_hit=True, citations=_citations("x"), text_lookup=_lookup({100: "x"}))
    assert high["score"] == 100 and high["band"] == "high"


def test_declared_ids_are_echoed_in_components() -> None:
    out = estimate(declared_ids=[510, 1064], citations=[])
    assert out["components"]["declared_ids"] == [510, 1064]
