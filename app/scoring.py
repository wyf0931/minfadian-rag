"""混合检索引擎：有界支持度融合 + 相关性判定（ADR-09 / ADR-10）。

五个通道（全部以**查询自质量**为分母，输出 0–1 的有界支持度，可跨查询比较）：

1. ``word``  —— 语料内 jieba 词的 IDF 加权 TF 饱和度；
2. ``bigram``—— 字级 bigram 的 IDF 加权命中（跨词形召回，"邻"→"相邻"）；
3. ``char``  —— 稀有字的 IDF 加权命中（最后一层兜底）；
4. ``expand``—— 语料统计扩展词（同条共现 / 字→内容词关联）的 IDF 加权饱和度。

四个通道的分母都是**整条查询的 IDF 质量**（语料外单元按 ``oov_idf`` 计入），
因此支持度是可跨查询比较的"查询证据被满足的比例"。

融合：``final = Σ w_k · support_k``，取值仍在 0–1。

导出字段（对外契约不变）：
- ``score``：融合支持度（**有界**，供相关性判定与 UI）；
- ``bm25_score``：FTS5 BM25 原分（诊断用，不再参与阈值判定，见 ADR-09）；
- ``coverage``：词级支持度（不再是"查询词覆盖率硬阈值"）。

相关性判定（ADR-10）：
- ``no_hit``：候选为空，或 ``top < abs_floor``，或 ``top < rel_ratio · 查询在语料上的
  平均支持度``（相对可分性——"这条比随便一条强多少"）；
- ``weak``：过 ``no_hit`` 线但 ``top < confident_floor`` → 低置信作答，不硬拒答。

编/章/节标题已并入正文索引，因此不单设 title 通道；±1 邻条平滑实测为中性
（dev_v2/golden/dev 三集均无变化），已删除以免留下无收益参数（见 ADR-09）。
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from statistics import mean

from app.lexicon import CorpusStats, Expansion, expand
from app.text import build_match, normalize

_POOL = 400
_TF_K = 1.2


@dataclass(frozen=True)
class ScoreConfig:
    """打分/判定参数（默认值来自 dev 集标定，见 ADR-09 §边界）。"""

    w_word: float = 0.35
    w_bigram: float = 0.30
    w_char: float = 0.20
    w_expand: float = 0.30
    abs_floor: float = 0.03  # 绝对下限：无真实字面证据即 no_hit
    confident_floor: float = 0.10  # 低于此值 → weak（低置信作答，不硬拒答）
    rel_ratio: float = 1.35  # 相对可分性：top / 候选均值 的下限
    pool: int = _POOL


@dataclass
class Scored:
    article_no: int
    final_score: float
    word_support: float
    bigram_support: float
    char_support: float
    expand_support: float
    bm25: float
    matched_terms: list[str]


def _sat(tf: int) -> float:
    """TF 饱和（次线性），避免长条靠词频取胜。"""
    return tf / (tf + _TF_K)


def _support(
    units: list[str],
    idf: dict[str, float],
    present: set[str] | frozenset[str] | dict[str, int],
    mass: float,
    tf: dict[str, int] | None = None,
    default_idf: float = 0.0,
) -> float:
    """Σ idf·命中权重 / 整条查询的 idf 质量（含语料外单元）。

    分母 ``mass`` 覆盖**整条查询**（语料外单元按 ``default_idf`` 计入），因此
    "只命中一个泛用词"不会得到 1.0 支持度。
    """
    if mass <= 0:
        return 0.0
    hit = 0.0
    for unit in units:
        weight = idf.get(unit, default_idf)
        if weight <= 0 or unit not in present:
            continue
        hit += weight * (_sat(tf[unit]) if tf is not None and unit in tf else 1.0)
    return min(1.0, hit / mass)


def _expand_support(
    expansions: list[Expansion],
    stats: CorpusStats,
    tf: dict[str, int],
) -> float:
    total = 0.0
    hit = 0.0
    for item in expansions:
        weight = stats.idf_word.get(item.term, 0.0) * item.weight
        if weight <= 0:
            continue
        total += weight
        freq = tf.get(item.term, 0)
        if freq:
            hit += weight * _sat(freq)
    return hit / total if total > 0 else 0.0


def _bm25(conn: sqlite3.Connection, terms: list[str], part_no: int | None) -> dict[int, float]:
    """FTS5 BM25 词级召回（候选池 + 诊断字段）。失败（空索引/语法）时返回空。"""
    if not terms:
        return {}
    sql = (
        "SELECT a.article_no AS no, bm25(articles_fts) AS score "
        "FROM articles_fts JOIN articles a ON a.article_no = articles_fts.article_no "
        "WHERE articles_fts MATCH ?"
    )
    params: list = [build_match(terms, "OR")]
    if part_no is not None:
        sql += " AND a.part_no = ?"
        params.append(part_no)
    sql += " ORDER BY bm25(articles_fts) LIMIT ?"
    params.append(_POOL)
    try:
        rows = conn.execute(sql, params).fetchall()
    except Exception:  # noqa: BLE001 - FTS5 语法/空索引 → 视为无命中
        return {}
    return {int(r["no"]): float(-r["score"]) for r in rows}


def score_query(
    conn: sqlite3.Connection,
    query: str,
    *,
    stats: CorpusStats,
    cfg: ScoreConfig | None = None,
    part_no: int | None = None,
) -> tuple[list[Scored], dict]:
    """返回 (按融合支持度排序的候选, 检索元信息)。"""
    cfg = cfg or ScoreConfig()
    profile = stats.analyze(query)
    expansions = expand(profile, stats)

    bm25 = _bm25(conn, list(profile.words), part_no)
    candidates: set[int] = set(bm25)
    for gram in profile.bigrams:
        candidates.update(stats.bigram_docs.get(gram, ()))
    for ch in profile.chars:
        candidates.update(stats.char_docs.get(ch, ()))
    if part_no is not None:
        allowed = {no for no in candidates if _part_of(stats, no) == part_no}
        candidates = allowed

    if not candidates:
        return [], {
            "query_terms": [*profile.words, *profile.oov],
            "expansions": [e.term for e in expansions],
            "pool_size": 0,
            "top_score": 0.0,
            "mean_score": 0.0,
            "abs_floor": cfg.abs_floor,
            "no_hit": True,
            "weak": False,
            "discriminative": False,
        }

    # 整条查询的质量（分母）：语料内单元用真实 IDF，语料外单元用 OOV_IDF。
    norm_q = normalize(query)
    all_chars = list(dict.fromkeys(norm_q))
    all_bigrams = list(dict.fromkeys(norm_q[i : i + 2] for i in range(len(norm_q) - 1)))
    oov_idf = stats.oov_idf
    word_mass = sum(
        stats.idf_word.get(w, oov_idf) for w in (*profile.words, *profile.oov, *profile.unknown)
    )
    char_mass = sum(stats.idf_char.get(c, oov_idf) for c in all_chars)
    bigram_mass = sum(stats.idf_bigram.get(g, oov_idf) for g in all_bigrams)

    scored: list[Scored] = []
    for no in candidates:
        tf = stats.tf_word.get(no, {})
        word_support = _support(
            list(profile.words),
            stats.idf_word,
            stats.doc_words.get(no, frozenset()),
            word_mass,
            tf,
            oov_idf,
        )
        bigram_support = _support(
            all_bigrams,
            stats.idf_bigram,
            stats.doc_bigrams.get(no, frozenset()),
            bigram_mass,
            default_idf=oov_idf,
        )
        char_support = _support(
            all_chars,
            stats.idf_char,
            stats.doc_chars.get(no, frozenset()),
            char_mass,
            default_idf=oov_idf,
        )
        expand_support = _expand_support(expansions, stats, tf)
        final = (
            cfg.w_word * word_support
            + cfg.w_bigram * bigram_support
            + cfg.w_char * char_support
            + cfg.w_expand * expand_support
        )
        if final <= 0:
            continue
        scored.append(
            Scored(
                article_no=no,
                final_score=round(final, 6),
                word_support=round(word_support, 6),
                bigram_support=round(bigram_support, 6),
                char_support=round(char_support, 6),
                expand_support=round(expand_support, 6),
                bm25=round(bm25.get(no, 0.0), 4),
                matched_terms=_matched_terms(profile, stats, no),
            )
        )

    scored.sort(key=lambda item: (-item.final_score, item.article_no))
    top = scored[0].final_score if scored else 0.0
    avg = mean(item.final_score for item in scored) if scored else 0.0
    # 相对可分性：top 必须显著高于"该查询在语料上的平均支持度"。
    discriminative = avg <= 0 or top >= cfg.rel_ratio * avg
    no_hit = (not scored) or top < cfg.abs_floor or not discriminative
    weak = (not no_hit) and top < cfg.confident_floor
    return scored[: cfg.pool], {
        # 工具结果会进 LLM 上下文，元信息只保留短字段（QD-08 token 预算）。
        "query_terms": [*profile.words, *profile.oov],
        "expansions": [e.term for e in expansions],
        "pool_size": len(scored),
        "top_score": round(top, 6),
        "mean_score": round(avg, 6),
        "abs_floor": cfg.abs_floor,
        "rel_ratio": cfg.rel_ratio,
        "no_hit": no_hit,
        "weak": weak,
        "discriminative": discriminative,
    }


def _matched_terms(profile, stats: CorpusStats, no: int) -> list[str]:
    """用于 snippet 取词的命中项（尽量是查询原词，其次字/bigram）。"""
    words = stats.doc_words.get(no, frozenset())
    out = [w for w in profile.words if w in words]
    if not out:
        grams = stats.doc_bigrams.get(no, frozenset())
        out = [g for g in profile.bigrams if g in grams][:5]
    if not out:
        out = [c for c in profile.chars][:5]
    return out[:8]


_PART_CACHE: dict[int, int | None] = {}


def _part_of(stats: CorpusStats, no: int) -> int | None:
    """条号 → 编号（用于 part_no 过滤；语料 stats 里没有编号，走 corpus 缓存）。"""
    if not _PART_CACHE:
        from app import corpus

        for n, art in corpus.load_articles().items():
            part = art.get("part_no")
            _PART_CACHE[n] = int(part) if isinstance(part, int) else None
    return _PART_CACHE.get(no)
