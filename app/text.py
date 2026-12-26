"""中文分词、查询停用词与文本归一化。

索引与查询两侧**必须**使用同一 ``segment()``，否则 FTS5 token 对不上。

Round-3（ADR-09）：**不再手工维护口语→术语同义词表**。查询扩展由
``app.lexicon`` 从 1260 条正文的 DF/共现统计自动生成；本模块只保留分词、
停用词、归一化与 FTS5 表达式拼接。
"""
from __future__ import annotations

import re

import jieba

# 关闭 jieba 启动日志噪音
jieba.setLogLevel(20)


# 查询侧停用词：疑问/意图/泛化词，仅用于查询核心词与覆盖率计算，不参与索引。
# 只收疑问词/代词/泛化动词这类**语言学停用词**，不收任何法律术语或用例词
# （Round-2 曾把「认定」写进来，而它正是 QA 黄金集原句里的词 —— QA QD-23 证据）。
# 泛化法律词（规定/条款…）靠 ADR-09 的 IDF 自然降权，不靠停用词。
# 关键点：把「需要/条件/情况/规定/负责/属于」等泛化词剔除，避免
# "狗咬人谁负责" 仅剩"负责"造成覆盖率虚高（QD-26），也避免
# "离婚需要什么条件"被含"需要/条件"的无关条文压过（QD-05）。
QUERY_STOP = {
    "怎么", "如何", "什么", "怎样", "为何", "为什么", "是否", "能否", "可以",
    "哪些", "多少", "多久", "请问", "一下", "这个", "那个", "的话", "应该",
    "怎么办", "吗", "呢", "啊", "呀", "吧", "了", "的", "我", "你", "他", "她",
    "我们", "你们", "他们", "我要", "我想", "谁能", "谁来", "回来", "需要",
    "条件", "情况", "情形", "问题", "规定", "内容", "要求", "标准", "方式",
    "时间", "能不能", "可不可以", "算不算", "包括", "负责", "属于", "相关",
    "有关", "具体", "一般", "有", "无", "是", "对", "错",
}

_PUNCT_RE = re.compile(r"[\s\u3000，。、；：？！“”‘’（）()\[\]【】《》…—\-·,.;:?!\"']+")


def segment(text: str, *, min_len: int = 2) -> list[str]:
    """jieba 分词并过滤：去空白、去单字（<min_len）噪音 token。保序去重。"""
    out: list[str] = []
    for w in jieba.cut(text):
        w = w.strip()
        if len(w) < min_len:
            continue
        if w not in out:
            out.append(w)
    return out


def query_terms(query: str) -> list[str]:
    """查询核心词：原句分词后去掉停用词（供相关性覆盖率与检索共用）。"""
    return [t for t in segment(query) if t not in QUERY_STOP]


def make_snippet(text: str, terms: list[str], max_len: int = 200) -> str:
    """取一段 ≤max_len 且**是 text 连续子串**的片段，尽量以查询词为中心。"""
    if len(text) <= max_len:
        return text
    pos = -1
    for term in terms:
        p = text.find(term)
        if p != -1 and (pos == -1 or p < pos):
            pos = p
    if pos == -1:
        return text[:max_len]
    start = max(0, pos - 20)
    end = min(len(text), start + max_len)
    start = max(0, end - max_len)
    return text[start:end]


def normalize(text: str) -> str:
    """归一化：去掉全部空白与中英文标点，用于子串/引用校验比对。"""
    return _PUNCT_RE.sub("", text)


def fts_quote(term: str) -> str:
    """把单个 token 包成 FTS5 短语，转义内部双引号。"""
    return '"' + term.replace('"', '""') + '"'


def build_match(terms: list[str], op: str) -> str:
    """把 token 列表拼成 FTS5 MATCH 表达式。op ∈ {"AND","OR"}。"""
    joiner = f" {op} "
    return joiner.join(fts_quote(t) for t in terms)
