"""展示层纯函数（app/present.py）单测：卡片不编造分数 / 元信息可回溯 / 截断 / 脚注诚实。"""

from __future__ import annotations

from app.present import (
    CARD_MAX_CHARS,
    FOOTER_NOTE,
    citation_cards,
    confidence_footer,
)

TRACE = "trace-abc123"


def _citation(article_no: int | None = 510, label: str = "第五百一十条", **kw) -> dict:
    base = {
        "article_no": article_no,
        "article_label": label,
        "context_header": "第三编 合同 第一分编 通则",
        "snippet": "合同生效后，当事人就质量、价款或者报酬等内容没有约定或者约定不明确的……",
        "source_ref": f"articles.jsonl#{article_no}",
    }
    base.update(kw)
    return base


# --------------------------------------------------------------------------- #
# citation_cards
# --------------------------------------------------------------------------- #
def test_card_name_has_label_and_score() -> None:
    cards = citation_cards([_citation()], TRACE, {510: 0.42})
    assert len(cards) == 1
    card = cards[0]
    assert "第五百一十条" in card["name"]
    assert "0.42" in card["name"]
    assert card["rank"] == 1
    assert card["score"] == 0.42
    assert card["article_no"] == 510
    assert card["trace_id"] == TRACE


def test_no_score_shows_rank_and_never_invents_score() -> None:
    """无 score → 显示「召回 #n」，且**不出现**任何伪造的支持度数字。"""
    cards = citation_cards([_citation(), _citation(article_no=511, label="第五百一十一条")], TRACE)
    first = cards[0]
    assert "召回 #1" in first["name"]
    assert "支持度" not in first["name"]
    assert first["score"] is None
    assert "检索支持度" not in first["content"]
    # 内容里不得出现看起来像分数的「支持度 0.xx」
    assert "支持度 0." not in first["content"]
    assert "召回排名 1" in first["content"]
    assert cards[1]["rank"] == 2


def test_score_lookup_tolerates_string_keys_and_garbage() -> None:
    cards = citation_cards([_citation()], TRACE, {"510": "0.5"})
    assert cards[0]["score"] == 0.5
    cards2 = citation_cards([_citation()], TRACE, "not-a-dict")
    assert cards2[0]["score"] is None


def test_content_has_source_rank_and_trace() -> None:
    content = citation_cards([_citation()], TRACE, {510: 0.42})[0]["content"]
    assert "来源:" in content
    assert "articles.jsonl#510" in content
    assert "召回排名 1" in content
    assert f"trace: {TRACE}" in content
    assert "检索支持度 0.42" in content


def test_source_ref_falls_back_to_articles_jsonl() -> None:
    c = _citation(source_ref="")
    content = citation_cards([c], TRACE)[0]["content"]
    assert "来源: articles.jsonl#510" in content


def test_text_lookup_full_text_preferred_over_snippet() -> None:
    full = "第五百一十条 【合同内容没有约定时的补充】" + "原文" * 10
    cards = citation_cards(
        [_citation()], TRACE, {510: 0.3}, text_lookup=lambda no: full if no == 510 else None
    )
    assert "原文原文" in cards[0]["content"]
    assert "没有约定或者约定不明确" not in cards[0]["content"]


def test_text_lookup_failure_falls_back_to_snippet() -> None:
    def boom(_: int) -> str:
        raise RuntimeError("corpus down")

    cards = citation_cards([_citation()], TRACE, text_lookup=boom)
    assert "没有约定或者约定不明确" in cards[0]["content"]


def test_truncation() -> None:
    long_text = "甲" * (CARD_MAX_CHARS + 500)
    card = citation_cards([_citation()], TRACE, text_lookup=lambda _: long_text)[0]
    body = card["content"].split("\n\n---")[0]
    assert len(body) <= CARD_MAX_CHARS + len("…（已截断）")
    assert "已截断" in body


def test_custom_max_chars_and_max_cards() -> None:
    cards = citation_cards(
        [_citation(article_no=i, label=f"第{i}条") for i in (1, 2, 3)],
        TRACE,
        max_chars=10,
        max_cards=2,
    )
    assert len(cards) == 2
    assert "已截断" in cards[0]["content"]


def test_empty_and_garbage_inputs() -> None:
    assert citation_cards(None, TRACE) == []
    assert citation_cards([], TRACE) == []
    assert citation_cards(["not-a-dict", None], TRACE) == []  # type: ignore[list-item]


def test_missing_article_no_label() -> None:
    cards = citation_cards([{"snippet": "x"}], TRACE)
    assert cards[0]["name"].startswith("未知条文")
    assert "召回 #1" in cards[0]["name"]
    assert "来源: articles.jsonl" in cards[0]["content"]


# --------------------------------------------------------------------------- #
# confidence_footer
# --------------------------------------------------------------------------- #
def _qa(**kw) -> dict:
    qa = {
        "score": 78,
        "band": "high",
        "label": "高",
        "components": {"citations_total": 4, "citations_verified": 3, "top_score": 0.21},
        "refused": False,
    }
    qa.update(kw)
    return qa


def test_footer_renders_score_and_verification() -> None:
    out = confidence_footer({"qa_confidence": _qa()})
    assert "78/100" in out
    assert "高" in out
    assert "引用可核验 75%" in out
    assert "证据支持 0.21" in out
    assert FOOTER_NOTE in out
    assert "非校准概率" in out


def test_footer_accepts_bare_qa_confidence() -> None:
    assert "78/100" in confidence_footer(_qa())


def test_footer_refused_does_not_fabricate_verification() -> None:
    qa = _qa(score=12, band="low", label="低", components={"citations_total": 0}, refused=True)
    out = confidence_footer({"qa_confidence": qa})
    assert "12/100" in out
    assert "无引用" in out
    assert "100%" not in out


def test_footer_no_citations_not_refused_is_zero_percent() -> None:
    qa = _qa(components={"citations_total": 0}, refused=False)
    assert "引用可核验 0%" in confidence_footer(qa)


def test_footer_missing_returns_empty() -> None:
    """缺失/异常时不编造分数，返回空串（调用方据此不渲染脚注）。"""
    assert confidence_footer(None) == ""
    assert confidence_footer({}) == ""
    assert confidence_footer({"mode": "live"}) == ""
    assert confidence_footer({"qa_confidence": None}) == ""
    assert confidence_footer({"qa_confidence": {"band": "high"}}) == ""  # 无 score
    assert confidence_footer("nonsense") == ""  # type: ignore[arg-type]


def test_footer_bad_types_do_not_crash() -> None:
    qa = {"score": "not-int", "band": "high", "components": {"citations_total": "x"}}
    assert confidence_footer(qa) == ""
    qa2 = {"score": 50, "band": "weird", "components": {"citations_total": "x", "top_score": "y"}}
    out = confidence_footer(qa2)
    assert "50/100" in out
    assert "0%" in out
