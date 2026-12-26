"""SQLite FTS5 索引构建与读取（条粒度 1260，DEC-01）。

索引方案（ADR-01）：jieba 预分词写入 ``text_seg``，FTS5 用 ``unicode61``。
- 条粒度：源 ``chunks_article.jsonl``（1 条 1 块）。
- 构建幂等：先 DROP 再 CREATE，重复运行产出同一 DB。
- 构建后断言语料基线数字（1260/65/96726），不符即 fail-fast。
"""
from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

from app import corpus
from app.text import segment

_SCHEMA = """
DROP TABLE IF EXISTS articles;
DROP TABLE IF EXISTS articles_fts;
DROP TABLE IF EXISTS refs;
DROP TABLE IF EXISTS meta;

CREATE TABLE articles (
    article_no     INTEGER PRIMARY KEY,
    article_id     TEXT NOT NULL,
    article_label  TEXT NOT NULL,
    context_header TEXT NOT NULL,
    text           TEXT NOT NULL,
    text_seg       TEXT NOT NULL,
    path_json      TEXT NOT NULL,
    part_no        INTEGER,
    chapter_no     INTEGER,
    kuan_json      TEXT NOT NULL,
    refs_json      TEXT NOT NULL
);

CREATE VIRTUAL TABLE articles_fts USING fts5(
    article_no UNINDEXED,
    text_seg,
    tokenize = 'unicode61'
);

CREATE TABLE refs (
    from_no INTEGER NOT NULL,
    to_no   INTEGER NOT NULL,
    raw     TEXT NOT NULL
);

CREATE TABLE meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def db_exists(db_path: Path) -> bool:
    return db_path.exists() and db_path.stat().st_size > 0


def build(db_path: Path, *, verbose: bool = True) -> dict:
    """重建索引。返回摘要 dict（含断言结果）。

    **原子构建**（QD-13）：先写入同目录临时文件 ``<db>.tmp``，断言全部通过后再
    ``os.replace`` 原子替换；中途失败会删除临时文件，旧索引保持可用（不留半成品）。
    """
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = db_path.with_name(db_path.name + ".tmp")

    chunks = corpus.load_chunks()
    articles = corpus.load_articles()
    refs = corpus.load_refs()
    meta = corpus.load_meta()

    if tmp_path.exists():
        tmp_path.unlink()
    conn = sqlite3.connect(str(tmp_path))
    conn.row_factory = sqlite3.Row
    committed = False
    try:
        conn.executescript(_SCHEMA)
        art_rows = []
        fts_rows = []
        total_chars = 0
        for ch in sorted(chunks, key=lambda c: c["article_no"]):
            no = ch["article_no"]
            art = articles[no]
            text = art["text"]
            total_chars += len(text)
            # Round-3：把条文的编/章/节出处一并写入检索文本，使"继承/租赁/
            # 物业服务"这类语料自身结构词可用于召回（ADR-09）。
            header = art.get("context_header", "")
            text_seg = " ".join(segment(f"{header} {text}"))
            art_rows.append(
                (
                    no,
                    art["article_id"],
                    art["article_label"],
                    art["context_header"],
                    text,
                    text_seg,
                    json.dumps(art.get("path", []), ensure_ascii=False),
                    art.get("part_no"),
                    art.get("chapter_no"),
                    json.dumps(art.get("kuan", []), ensure_ascii=False),
                    json.dumps(art.get("refs", []), ensure_ascii=False),
                )
            )
            fts_rows.append((no, text_seg))

        conn.executemany(
            "INSERT INTO articles VALUES (?,?,?,?,?,?,?,?,?,?,?)", art_rows
        )
        conn.executemany(
            "INSERT INTO articles_fts (article_no, text_seg) VALUES (?,?)", fts_rows
        )
        conn.executemany(
            "INSERT INTO refs (from_no, to_no, raw) VALUES (?,?,?)",
            [(r["from_no"], r["to_no"], r["raw"]) for r in refs],
        )

        # ---- 基线断言 ----
        version = meta.get("version", {})
        meta_kv = {
            "article_count": str(len(art_rows)),
            "ref_edges": str(len(refs)),
            "article_text_chars": str(total_chars),
            "expected_article_count": str(corpus.BASELINE["article_count"]),
            "expected_ref_edges": str(corpus.BASELINE["ref_edges"]),
            "expected_article_text_chars": str(corpus.BASELINE["article_text_chars"]),
            "content_sha256_16": corpus.articles_sha256_16(),
            "currency_verified": str(version.get("currency_verified", False)).lower(),
            "promulgated_at": str(version.get("promulgated_at", "")),
            "tokenizer": "jieba+unicode61",
            "granularity": "article",
            # ADR-10：相关性判定用"绝对下限 + 相对可分性"，两者均为查询自归一化，
            # 不写死语料校准分（旧的 rel_median_score 已移除）。
            "rel_ratio": "1.35",
            "abs_floor": "0.03",
        }
        conn.executemany(
            "INSERT INTO meta (key, value) VALUES (?,?)", list(meta_kv.items())
        )
        conn.commit()

        summary = {
            "db_path": str(db_path),
            "article_count": len(art_rows),
            "ref_edges": len(refs),
            "article_text_chars": total_chars,
        }

        # fail-fast 断言
        assert len(art_rows) == corpus.BASELINE["article_count"], (
            f"条数不符: {len(art_rows)} != {corpus.BASELINE['article_count']}"
        )
        assert len(refs) == corpus.BASELINE["ref_edges"], (
            f"引用边不符: {len(refs)} != {corpus.BASELINE['ref_edges']}"
        )
        assert total_chars == corpus.BASELINE["article_text_chars"], (
            f"正文字数不符: {total_chars} != {corpus.BASELINE['article_text_chars']}"
        )

        if verbose:
            print(
                f"[build_index] OK  articles={len(art_rows)} refs={len(refs)} "
                f"chars={total_chars} tokenizer=jieba+unicode61 db={db_path}"
            )
        conn.close()
        os.replace(tmp_path, db_path)  # 原子替换：失败不污染旧索引
        committed = True
        return summary
    finally:
        conn.close()
        if not committed and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:  # pragma: no cover
                pass


def open_db(db_path: Path) -> sqlite3.Connection:
    """只读连接（用于查询）。"""
    db_path = Path(db_path)
    if not db_exists(db_path):
        raise FileNotFoundError(f"索引不存在: {db_path}（请先运行 scripts/build_index.py）")
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    return conn


def read_meta(db_path: Path) -> dict:
    conn = open_db(db_path)
    try:
        return {row["key"]: row["value"] for row in conn.execute("SELECT key, value FROM meta")}
    finally:
        conn.close()
