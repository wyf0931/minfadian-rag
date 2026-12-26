"""app/scoring.py：有界支持度融合与相关性判定（ADR-09 / ADR-10）。

守的**核心不变量**：
1. 融合分有界 0–1（旧版无界 BM25 让阈值只能在某一批查询上"看着对"）；
2. 支持度的分母覆盖整条查询 —— 只命中一个泛用词不能得到满分支持
   （Round-2 的 coverage 1.0 虚高放行，QA QD-26）；
3. 相关性判定是"绝对下限 + 相对可分性"双条件，两个旋钮都可独立关闭。
"""

from __future__ import annotations

import pytest

from app.config import get_config
from app.index import open_db
from app.scoring import ScoreConfig, score_query
from app.text import normalize


@pytest.fixture(scope="module")
def stats():
    from app.lexicon import get_stats

    return get_stats()


@pytest.fixture(scope="module")
def conn(built_db):
    connection = open_db(built_db)
    yield connection
    connection.close()


def _score(conn, stats, query, cfg=None):
    return score_query(conn, query, stats=stats, cfg=cfg)


def test_scores_are_bounded(conn, stats):
    for query in ("违约金过分高于损失能调整吗", "邻居家的大树把我家阳光全挡了", "被狗咬"):
        results, meta = _score(conn, stats, query)
        for item in results:
            assert 0.0 <= item.final_score <= 1.0
            for value in (
                item.word_support,
                item.bigram_support,
                item.char_support,
                item.expand_support,
            ):
                assert 0.0 <= value <= 1.0
        assert 0.0 <= meta["top_score"] <= 1.0


def test_no_overlap_means_empty_pool_and_no_hit(conn, stats):
    results, meta = _score(conn, stats, "Москва онлайн")
    assert results == []
    assert meta["pool_size"] == 0
    assert meta["no_hit"] is True and meta["weak"] is False


def test_single_generic_word_is_not_relevant(conn, stats):
    """Round-3 回归：只剩一个泛用词的查询，不得被当成"高度相关"。

    支持度衡量的是"查询被满足的比例"（"自己" 确实被满足），所以必须由
    **相对可分性**把它判成不相关：全语料并列命中 → top ≈ mean → no_hit。
    这正是 Round-2 覆盖率 1.0 虚高放行（QD-26）的机制性修复。
    """
    for query in ("自己", "可以", "应当"):
        results, meta = _score(conn, stats, query)
        assert results, f"{query}: 字面确有重合，应给出候选"
        assert meta["discriminative"] is False
        assert meta["no_hit"] is True


def test_query_support_denominator_covers_whole_query(conn, stats):
    """分母覆盖整条查询：加入语料外的口语词会把支持度按比例拉低。"""
    _, meta_only_known = _score(conn, stats, "房屋")
    _, meta_mixed = _score(conn, stats, "房屋漏水房东不管")
    assert meta_mixed["top_score"] < meta_only_known["top_score"]


def test_absolute_floor_knob(conn, stats):
    base_cfg = ScoreConfig()
    _, base = _score(conn, stats, "违约金过分高于损失能调整吗", base_cfg)
    strict = ScoreConfig(abs_floor=0.99)
    _, meta = _score(conn, stats, "违约金过分高于损失能调整吗", strict)
    assert base["no_hit"] is False
    assert meta["no_hit"] is True


def test_relative_discriminative_knob(conn, stats):
    strict = ScoreConfig(rel_ratio=1e9)
    _, meta = _score(conn, stats, "违约金过分高于损失能调整吗", strict)
    assert meta["discriminative"] is False
    assert meta["no_hit"] is True


def test_weak_band_is_between_floors(conn, stats):
    """confident_floor 抬高到 1.0 → 任何非空结果都应是 weak（低置信），而非 no_hit。"""
    cfg = ScoreConfig(confident_floor=1.0)
    results, meta = _score(conn, stats, "违约金过分高于损失能调整吗", cfg)
    assert results
    assert meta["no_hit"] is False
    assert meta["weak"] is True


def test_article_text_is_its_own_query(conn, stats):
    """取任意条文正文前 12 字作查询，该条文必须进入 top-5（自洽性）。"""
    for no in (510, 1064, 293, 942, 1245):
        text = normalize(stats.texts[no])[:12]
        results, meta = _score(conn, stats, text)
        top5 = [item.article_no for item in results[:5]]
        assert no in top5, f"第{no}条正文派生查询未命中自身: {top5}"
        assert meta["no_hit"] is False


def test_deterministic(conn, stats):
    first, meta1 = _score(conn, stats, "物业把我车划了不赔")
    second, meta2 = _score(conn, stats, "物业把我车划了不赔")
    assert [x.article_no for x in first] == [x.article_no for x in second]
    assert [x.final_score for x in first] == [x.final_score for x in second]
    assert meta1["top_score"] == meta2["top_score"]


def test_meta_is_llm_context_friendly(conn, stats):
    """元信息会进 LLM 上下文：只允许短字段，不得塞整份 profile。"""
    _, meta = _score(conn, stats, "租的房子漏水了，房东不修")
    assert "profile" not in meta
    assert set(meta) <= {
        "query_terms",
        "expansions",
        "pool_size",
        "top_score",
        "mean_score",
        "abs_floor",
        "rel_ratio",
        "no_hit",
        "weak",
        "discriminative",
    }
    assert len(str(meta)) < 1200


def test_bm25_kept_as_diagnostic_only(conn, stats):
    from app.lexicon import get_stats

    results, _ = _score(conn, get_stats(), "违约金过分高于损失能调整吗")
    assert any(item.bm25 > 0 for item in results), "FTS5 BM25 仍用于候选召回/诊断"
    assert all(item.final_score <= 1.0 for item in results)


def test_default_config_floor_values():
    cfg = get_config()
    assert 0 < cfg.abs_floor < 1
    assert cfg.rel_ratio > 1
