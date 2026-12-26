"""索引构建：基线断言与幂等性。"""
import sqlite3

from app import corpus
from app.index import build, read_meta


def test_build_baseline(tmp_path):
    db = tmp_path / "m.db"
    summary = build(db, verbose=False)
    assert summary["article_count"] == 1260
    assert summary["ref_edges"] == 65
    assert summary["article_text_chars"] == 96726
    meta = read_meta(db)
    assert meta["currency_verified"] == "false"
    assert meta["tokenizer"] == "jieba+unicode61"


def test_build_idempotent(tmp_path):
    db = tmp_path / "m.db"
    s1 = build(db, verbose=False)
    s2 = build(db, verbose=False)  # 重建
    assert s1 == s2
    conn = sqlite3.connect(str(db))
    try:
        n_art = conn.execute("SELECT COUNT(*) FROM articles").fetchone()[0]
        n_fts = conn.execute("SELECT COUNT(*) FROM articles_fts").fetchone()[0]
        n_ref = conn.execute("SELECT COUNT(*) FROM refs").fetchone()[0]
    finally:
        conn.close()
    assert n_art == n_fts == 1260
    assert n_ref == 65
