"""语料驱动检索统计与查询扩展（ADR-09）。

设计目标（Round-3）：检索信号**全部从 1260 条正文统计出来**，不维护任何
"口语 → 法律术语"映射表，也不在代码里按查询字符串写特例分支。

统计口径（全部由 ``_build_stats`` 一次性算出，进程内缓存）：

1. **词级 DF/IDF**：jieba 分词后的词在 1260 条中的 document frequency。
   高频虚词靠 IDF 自然降权，不设手写"泛用词表"。
2. **字级 DF/IDF**：单字与字 bigram 的 DF。中文口语与法条术语常共用字
   （"邻"↔相邻、"光"↔采光/日照），字级通道在零词表条件下提供跨词形召回。
3. **同条共现**：内容词之间的同条共现计数，用于把查询里的法律术语扩展到
   语料内高条件概率的关联术语。
4. **字 → 内容词关联**：某字出现过的条文里的内容词计数，用于把语料中不存在
   的口语词（OOV）按字拆开落到语料自身词汇上。

"内容词"定义为 2–4 字、DF ≥ 2、DF 比例 ≤ ``CONTENT_MAX_RATIO`` 的语料词；
阈值来自语料分布，不是手写词表。
"""

from __future__ import annotations

import math
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import lru_cache

from app import corpus
from app.text import QUERY_STOP, normalize, query_terms, segment

# 内容词口径（分布阈值，见模块 docstring）。
CONTENT_MIN_DF = 2
CONTENT_MAX_RATIO = 0.15
# 参与字级匹配的字的 DF 上限比例：太常见的字（的不我你）对区分度无贡献。
MATCH_MAX_CHAR_RATIO = 0.20
# 查询侧取前 N 个 OOV 字做字级扩展，控制候选集大小。
MAX_OOV_CHARS = 6


@dataclass(frozen=True)
class QueryProfile:
    """查询的语料视角画像（纯数据，无副作用）。"""

    query: str
    words: tuple[str, ...]  # 语料中出现过的 jieba 内容词（可命中）
    oov: tuple[str, ...]  # 语料中不存在的词（只能做字级桥接）
    chars: tuple[str, ...]  # 可命中的稀有字（分母另算，见 scoring）
    bigrams: tuple[str, ...]  # 可命中的 bigram
    unknown: tuple[str, ...]  # 语料里完全找不到任何字/词依据的 token

    @property
    def empty(self) -> bool:
        return not (self.words or self.chars or self.bigrams)

    def as_dict(self) -> dict:
        return {
            "words": list(self.words),
            "oov": list(self.oov),
            "chars": list(self.chars),
            "bigrams": list(self.bigrams),
            "unknown": list(self.unknown),
        }


@dataclass(frozen=True)
class CorpusStats:
    """语料统计快照（构建一次，之后只读）。"""

    n: int
    texts: dict[int, str]
    docs: dict[int, str]
    norm: dict[int, str]
    tf_word: dict[int, Counter]
    doc_words: dict[int, frozenset[str]]
    doc_chars: dict[int, frozenset[str]]
    doc_bigrams: dict[int, frozenset[str]]
    title_words: dict[int, frozenset[str]]
    avg_len: float
    df_word: dict[str, int]
    idf_word: dict[str, float]
    df_char: dict[str, int]
    idf_char: dict[str, float]
    df_bigram: dict[str, int]
    idf_bigram: dict[str, float]
    char_docs: dict[str, tuple[int, ...]]
    bigram_docs: dict[str, tuple[int, ...]]
    cooc: dict[str, Counter]
    char_words: dict[str, Counter]

    @property
    def oov_idf(self) -> float:
        """语料外单元的默认 IDF（等价于 DF=0）：用于让"查不到"也进分母。"""
        return math.log(self.n + 2.0) + 1.0

    # ---- 查询画像 ----
    def analyze(self, query: str) -> QueryProfile:
        """把查询映射到语料词汇空间（词 / 字 / bigram 三视角）。"""
        norm_q = normalize(query)
        tokens = query_terms(query)

        words: list[str] = []
        oov: list[str] = []
        unknown: list[str] = []
        for token in tokens:
            if token in self.df_word:
                if token not in words:
                    words.append(token)
                continue
            if any(ch in self.df_char for ch in token):
                oov.append(token)
            else:
                unknown.append(token)

        # 字/bigram 通道：这里只收集**语料内可命中**的单元（用于候选召回与分子）；
        # 分母由 ``app.scoring`` 覆盖整条查询（含语料外单元），否则"只有 1 个
        # 泛用词命中"会被算成 100% 支持（Round-3：gv2-018 『自己』曾让 6 条无关
        # 条文并列 top-1）。
        chars: list[str] = []
        for ch in dict.fromkeys(norm_q):
            df = self.df_char.get(ch, 0)
            if df == 0 or df / self.n > MATCH_MAX_CHAR_RATIO:
                continue
            chars.append(ch)

        bigrams: list[str] = []
        for i in range(len(norm_q) - 1):
            gram = norm_q[i : i + 2]
            if gram in self.df_bigram and gram not in bigrams:
                bigrams.append(gram)

        return QueryProfile(
            query=query,
            words=tuple(words),
            oov=tuple(oov[:8]),
            chars=tuple(chars),
            bigrams=tuple(bigrams),
            unknown=tuple(unknown),
        )


@dataclass(frozen=True)
class Expansion:
    """一个扩展词及其权重（权重只影响打分，不改写用户查询）。"""

    term: str
    weight: float
    source: str  # "cooc" | "char"


def _build_stats() -> CorpusStats:
    articles = corpus.load_articles()
    n = len(articles)
    texts = {no: art["text"] for no, art in articles.items()}
    docs = {no: f"{art.get('context_header', '')} {art['text']}" for no, art in articles.items()}
    norm = {no: normalize(docs[no]) for no in articles}
    title_words = {
        no: frozenset(segment(art.get("context_header", ""))) for no, art in articles.items()
    }
    doc_words = {no: frozenset(segment(docs[no])) for no in articles}
    doc_chars = {no: frozenset(norm[no]) for no in articles}
    doc_bigrams = {
        no: frozenset(norm[no][i : i + 2] for i in range(len(norm[no]) - 1)) for no in articles
    }
    tf_word = {no: Counter(segment(docs[no])) for no in articles}
    avg_len = sum(sum(tf.values()) for tf in tf_word.values()) / max(1, n)

    df_word: Counter = Counter()
    for terms in doc_words.values():
        df_word.update(terms)
    df_char: Counter = Counter()
    for chars in doc_chars.values():
        df_char.update(chars)
    df_bigram: Counter = Counter()
    for grams in doc_bigrams.values():
        df_bigram.update(grams)

    def _idf(df: dict[str, int]) -> dict[str, float]:
        return {k: math.log((n + 1) / (v + 1)) + 1.0 for k, v in df.items()}

    idf_word, idf_char, idf_bigram = _idf(df_word), _idf(df_char), _idf(df_bigram)

    content = frozenset(
        w
        for w, d in df_word.items()
        if CONTENT_MIN_DF <= d <= CONTENT_MAX_RATIO * n and 2 <= len(w) <= 4
    )

    # 同条共现（只统计内容词，控制规模）。
    cooc: dict[str, Counter] = defaultdict(Counter)
    for no in articles:
        terms = [w for w in doc_words[no] if w in content]
        for a in terms:
            for b in terms:
                if a != b:
                    cooc[a][b] += 1

    # 字 → 该字出现过条文里的内容词。
    char_words: dict[str, Counter] = defaultdict(Counter)
    for no in articles:
        terms = [w for w in doc_words[no] if w in content]
        for ch in doc_chars[no]:
            for w in terms:
                char_words[ch][w] += 1

    # 倒排（查询时避免 1260 次全扫）。
    bigram_docs: dict[str, list[int]] = defaultdict(list)
    for no, grams in doc_bigrams.items():
        for gram in grams:
            bigram_docs[gram].append(no)
    char_docs: dict[str, list[int]] = defaultdict(list)
    for no, chars in doc_chars.items():
        for ch in chars:
            char_docs[ch].append(no)

    return CorpusStats(
        n=n,
        texts=texts,
        docs=docs,
        norm=norm,
        tf_word=tf_word,
        doc_words=doc_words,
        doc_chars=doc_chars,
        doc_bigrams=doc_bigrams,
        title_words=title_words,
        avg_len=avg_len,
        df_word=dict(df_word),
        idf_word=idf_word,
        df_char=dict(df_char),
        idf_char=idf_char,
        df_bigram=dict(df_bigram),
        idf_bigram=idf_bigram,
        char_docs={k: tuple(v) for k, v in char_docs.items()},
        bigram_docs={k: tuple(v) for k, v in bigram_docs.items()},
        cooc={k: v for k, v in cooc.items()},
        char_words={k: v for k, v in char_words.items()},
    )


@lru_cache(maxsize=1)
def get_stats() -> CorpusStats:
    """进程内缓存的语料统计（约 1.2s，只在首次调用/建库时付出）。"""
    return _build_stats()


# --------------------------------------------------------------------------- #
# 查询扩展：只用语料统计，不用任何手写同义词表。
# --------------------------------------------------------------------------- #
_COOC_MAX_TERMS = 8
_COOC_MIN_CP = 0.05
_COOC_MIN_DF = 3
_CHAR_MAX_TERMS = 4
_CHAR_MIN_PMI = 0.5


def expand(profile: QueryProfile, stats: CorpusStats) -> list[Expansion]:
    """语料驱动的加权扩展词。

    - ``cooc``：查询里的语料内词 → 同条高条件概率共现词（术语关联）；
    - ``char``：语料外口语词 → 按其稀有字落到语料自身内容词（字级桥接）。

    扩展只影响打分通道，不改变原始查询，也不产生用户可见的"改写后查询"。
    """
    out: list[Expansion] = []
    seen: set[str] = set(profile.words)

    def add(term: str, weight: float, source: str) -> None:
        if term in seen or term in QUERY_STOP:
            return
        seen.add(term)
        out.append(Expansion(term, weight, source))

    for term in profile.words:
        df = stats.df_word.get(term, 0)
        if df < _COOC_MIN_DF:
            continue
        items = _rank_conditional(stats.cooc.get(term, Counter()), df, stats)
        for cand, weight in items[:_COOC_MAX_TERMS]:
            add(cand, weight * 0.5, "cooc")

    for term in profile.oov:
        for ch in term:
            if ch in QUERY_STOP:
                continue
            df = stats.df_char.get(ch, 0)
            if df == 0 or df / stats.n > MATCH_MAX_CHAR_RATIO:
                continue
            items = _rank_char_words(stats.char_words.get(ch, Counter()), df, stats)
            for cand, weight in items[:_CHAR_MAX_TERMS]:
                add(cand, weight * 0.8, "char")

    return out


def _rank_conditional(
    counter: Counter,
    base_df: int,
    stats: CorpusStats,
) -> list[tuple[str, float]]:
    """按 条件概率 × PMI 排序共现词，返回 (词, 归一化权重)。"""
    scored: list[tuple[float, str]] = []
    for term, count in counter.items():
        df = stats.df_word.get(term, 0)
        if df < CONTENT_MIN_DF:
            continue
        cp = count / base_df
        if cp < _COOC_MIN_CP:
            continue
        pmi = math.log((count / stats.n) / ((base_df / stats.n) * (df / stats.n)) + 1e-9)
        if pmi <= 0:
            continue
        scored.append((cp * min(pmi, 3.0), term))
    scored.sort(key=lambda item: (-item[0], item[1]))
    if not scored:
        return []
    top = scored[0][0]
    return [(term, value / top) for value, term in scored[: _COOC_MAX_TERMS * 2]]


def _rank_char_words(
    counter: Counter,
    char_df: int,
    stats: CorpusStats,
) -> list[tuple[str, float]]:
    """按 PMI 排序「含该字的语料内容词」，返回 (词, 归一化权重)。"""
    scored: list[tuple[float, str]] = []
    for term, count in counter.items():
        df = stats.df_word.get(term, 0)
        if df < CONTENT_MIN_DF:
            continue
        pmi = math.log((count / stats.n) / ((char_df / stats.n) * (df / stats.n)) + 1e-9)
        if pmi < _CHAR_MIN_PMI:
            continue
        scored.append((pmi, term))
    scored.sort(key=lambda item: (-item[0], item[1]))
    if not scored:
        return []
    top = scored[0][0]
    return [(term, value / top) for value, term in scored[: _CHAR_MAX_TERMS * 2]]


def corpus_median_support(stats: CorpusStats, probes: int = 40) -> float:
    """语料自身的相关性基线（不依赖任何查询集）。

    取每第 ``step`` 条正文的前 12 个归一化字符当探针，返回其字级/词级复合
    支持度的中位数，用于相关性判定的"相对"参照。
    """
    step = max(1, stats.n // probes)
    values: list[float] = []
    for no in range(1, stats.n + 1, step):
        norm_text = stats.norm.get(no, "")
        if len(norm_text) < 8:
            continue
        profile = stats.analyze(norm_text[:12])
        support = query_support(no, profile, stats)
        if support > 0:
            values.append(support)
    if not values:
        return 0.0
    return float(statistics.median(values))


def query_support(no: int, profile: QueryProfile, stats: CorpusStats) -> float:
    """单条条文对查询的**未融合**支持度（0–1，字级 + bigram 级）。

    仅用于语料自校准，不参与生产排序（排序见 ``app.scoring``）。
    """
    total = 0.0
    hit = 0.0
    for gram in profile.bigrams:
        total += stats.idf_bigram.get(gram, 0.0)
        if gram in stats.doc_bigrams.get(no, frozenset()):
            hit += stats.idf_bigram.get(gram, 0.0)
    if total <= 0:
        return 0.0
    return hit / total
