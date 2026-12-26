"""语料加载：直接读 ``data/court-233181/structured/*.jsonl``，只读、缓存于进程内。"""
from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path

from app.config import PROJECT_ROOT, STRUCTURED_DIR

TOTAL_ARTICLES = 1260
ARTICLE_NO_MIN = 1
ARTICLE_NO_MAX = 1260

# 语料基线数字（来自 meta.json.checks），供建库断言
BASELINE = {
    "article_count": 1260,
    "ref_edges": 65,
    "article_text_chars": 96726,
    "kuan_count": 1752,
}


def _read_jsonl(path: Path) -> list[dict]:
    rows: list[dict] = []
    try:
        rel = path.relative_to(PROJECT_ROOT)
    except ValueError:
        rel = path
    with path.open(encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as exc:
                # QD-13：报错必须带「文件相对路径:行号」，而不是 JSON 内部偏移
                raise ValueError(
                    f"{rel}:第{lineno}行 JSON 解析失败: {exc.msg}（列 {exc.colno}）"
                ) from exc
    return rows


@lru_cache(maxsize=1)
def load_articles() -> dict[int, dict]:
    """article_no -> 完整 article dict（含 text/kuan/refs/path/context_header）。"""
    path = STRUCTURED_DIR / "articles.jsonl"
    return {row["article_no"]: row for row in _read_jsonl(path)}


@lru_cache(maxsize=1)
def load_chunks() -> list[dict]:
    """条粒度检索块（chunks_article.jsonl，1260 行）。"""
    return _read_jsonl(STRUCTURED_DIR / "chunks_article.jsonl")


@lru_cache(maxsize=1)
def load_refs() -> list[dict]:
    """交叉引用边（refs.jsonl，65 行）。"""
    return _read_jsonl(STRUCTURED_DIR / "refs.jsonl")


@lru_cache(maxsize=1)
def load_catalog() -> dict:
    path = STRUCTURED_DIR / "catalog.json"
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)


@lru_cache(maxsize=1)
def load_meta() -> dict:
    path = STRUCTURED_DIR / "meta.json"
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)


def corpus_version() -> dict:
    """版本与效力声明（供免责声明与评测报告使用）。

    ``content_sha256_16``：优先取语料 meta（若上游已填），否则**实时计算**
    ``articles.jsonl`` 的 sha256 前 16 位（QD-07，避免评测的是旧语料）。
    """
    meta = load_meta()
    version = meta.get("version", {})
    checks = meta.get("checks", {})
    structure = meta.get("structure", {})
    source = meta.get("source", {}) if isinstance(meta.get("source"), dict) else {}
    sha = source.get("content_sha256_16") or checks.get("content_sha256_16")
    if not sha:
        sha = articles_sha256_16()
    return {
        "promulgated_at": version.get("promulgated_at"),
        "effective_from": version.get("effective_from"),
        "currency_verified": bool(version.get("currency_verified", False)),
        "currency_note": version.get("currency_note", ""),
        "content_sha256_16": sha,
        "article_text_chars": checks.get("article_text_chars"),
        "article_count": structure.get("article_count") or checks.get("article_count"),
    }


@lru_cache(maxsize=1)
def articles_sha256_16() -> str:
    """``articles.jsonl`` 的 sha256 前 16 位（进程内缓存）。"""
    path = STRUCTURED_DIR / "articles.jsonl"
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def article_text(article_no: int) -> str | None:
    art = load_articles().get(article_no)
    return art["text"] if art else None


def in_range(article_no: int) -> bool:
    return isinstance(article_no, int) and ARTICLE_NO_MIN <= article_no <= ARTICLE_NO_MAX
