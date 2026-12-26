"""app/lexicon.py：语料统计与查询扩展的机制测试（ADR-09）。

守的**核心不变量**：检索信号必须能在 1260 条正文里找到原生依据 ——
扩展词一律来自语料词表，代码里没有任何"口语 → 法律术语"的同义词映射表。
"""

from __future__ import annotations

import math

from app.lexicon import (
    CONTENT_MAX_RATIO,
    MATCH_MAX_CHAR_RATIO,
    corpus_median_support,
    expand,
    get_stats,
)


def test_stats_shape_and_cache():
    stats = get_stats()
    assert stats.n == 1260
    assert stats.avg_len > 0
    assert len(stats.texts) == stats.n
    assert get_stats() is stats, "语料统计必须进程内缓存（首次约 1s）"


def test_idf_monotone_by_df():
    stats = get_stats()
    # 出现越少的词 IDF 越高；IDF 恒为正
    rare, common = "抛掷", "合同"
    assert stats.df_word[rare] < stats.df_word[common]
    assert stats.idf_word[rare] > stats.idf_word[common] > 0
    # 语料外单元的默认 IDF 不低于任何语料内单元（"查不到"不应被算作"匹配"）
    assert stats.oov_idf >= max(stats.idf_word.values()) - 1e-9


def test_oov_idf_equals_df_one_bound():
    stats = get_stats()
    assert math.isclose(stats.oov_idf, math.log(stats.n + 2) + 1.0, rel_tol=1e-9)


def test_analyze_splits_words_chars_bigrams():
    stats = get_stats()
    p = stats.analyze("违约金过分高于损失能调整吗")
    assert "违约金" in p.words and "损失" in p.words
    assert p.bigrams and all(g in stats.df_bigram for g in p.bigrams)
    assert all(stats.df_char[c] / stats.n <= MATCH_MAX_CHAR_RATIO for c in p.chars)


def test_analyze_marks_oov_and_unknown():
    stats = get_stats()
    p = stats.analyze("火星上如何养猫")
    assert "火星" in p.unknown, "语料里完全没有该字的 token 应记为 unknown"
    assert not p.words or all(w in stats.df_word for w in p.words)


def test_expansions_are_corpus_grounded():
    """所有扩展词必须是语料里真实出现过的词（零手写词表的核心证据）。"""
    stats = get_stats()
    for query in ("邻居家的大树把我家阳光全挡了", "我的钱包被别人捡走不还", "违约金过分高于损失"):
        profile = stats.analyze(query)
        expansions = expand(profile, stats)
        assert expansions, f"{query} 应至少得到一个语料内扩展词"
        for item in expansions:
            assert item.term in stats.df_word, f"扩展词 {item.term} 不在语料词表中"
            assert item.weight > 0
            assert item.source in {"cooc", "char"}


def test_expansion_weights_normalised():
    stats = get_stats()
    expansions = expand(stats.analyze("房子漏水房东不修"), stats)
    assert expansions
    for item in expansions:
        assert 0 < item.weight <= 1.0


def test_content_window_is_distribution_derived():
    stats = get_stats()
    # 内容词口径来自分布阈值：DF 比例不超过 CONTENT_MAX_RATIO 的词才有资格进共现统计
    assert 0 < CONTENT_MAX_RATIO < 0.5
    for term, df in stats.df_word.items():
        if df / stats.n > CONTENT_MAX_RATIO:
            assert not any(term in counter for counter in stats.cooc.values())


def test_corpus_median_support_bounded():
    stats = get_stats()
    value = corpus_median_support(stats)
    assert 0.0 <= value <= 1.0


def test_no_handwritten_synonym_table():
    """ADR-09 防腐：模块里不得出现"口语词 → 法条词"字典字面量。

    Round-2 的 EXPAND_DICT 就是靠这类表把 QA 已见词逐个写进去的，
    结果留出集 recall@5 从 1.0 掉到 0.1111（QA QD-23）。
    """
    import inspect

    import app.lexicon as lexicon

    source = inspect.getsource(lexicon)
    for banned in ("EXPAND_DICT", "老婆", "押金", "房东", "阳光", "朋友圈"):
        assert banned not in source, f"lexicon.py 出现疑似手写映射/用例词: {banned}"
