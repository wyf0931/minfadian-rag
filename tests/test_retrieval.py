"""检索工具层（S2）：契约、条号直达、空结果、越界、snippet、扩展点。"""
import hashlib
import json

from app import corpus
from app.config import Config
from app.tools.retrieval import (
    BM25Retriever,
    Retriever,
    get_article,
    get_retriever,
    list_structure,
    search_articles,
)


def test_get_article_510_fields_and_sha(cfg):
    res = get_article(510, cfg=cfg)
    assert res["ok"] and res["error"] is None
    art = res["article"]
    assert art["article_label"] == "第五百一十条"
    assert "合同" in art["context_header"] and "第4章" in art["context_header"]
    # 文本 sha256 与语料一致
    src = corpus.load_articles()[510]["text"]
    assert hashlib_sha256(art["text"]) == hashlib_sha256(src)


def hashlib_sha256(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def test_get_article_out_of_range_and_bad_args(cfg):
    for arg, code in [(0, "OUT_OF_RANGE"), (1261, "OUT_OF_RANGE"), ("abc", "BAD_ARGS")]:
        res = get_article(arg, cfg=cfg)
        assert res["ok"] is False
        assert res["error"]["code"] == code


def test_search_empty_is_ok(cfg):
    """无**任何**字面依据的查询 → 空结果是合法结果（空 ≠ 错误）。

    Round-3 起检索含字/ bigram 通道，口语查询常与法条共享个别汉字
    （"火星上如何养猫" 与"收养"共享"养"字），因此这里用与语料零字面交集的
    查询验证"空结果"路径；"有零星重合但不足以判定相关"的情况由 ADR-10 的
    相关性判定（no_hit / weak）处理，见 tests/test_scoring.py。
    """
    res = search_articles("Москва онлайн", k=5, cfg=cfg)
    assert res["ok"] is True
    assert res["results"] == []
    assert res["error"] is None


def test_search_out_of_domain_terms_ok_not_error(cfg):
    # 注："专利" 在民法典技术合同编确有出现（19 条），检索返回结果是正确的；
    # 是否拒答由 S5 域外信号判定，工具层不做价值判断（AC-2.4）。
    res = search_articles("如何申请专利", k=5, cfg=cfg)
    assert res["ok"] is True  # 不抛错
    from app.grounding import is_out_of_scope
    assert is_out_of_scope("如何申请专利")[0] is True


def test_search_direct_article_top1(cfg):
    res = search_articles("第五百一十条说了什么", k=5, cfg=cfg)
    assert res["ok"]
    assert res["results"][0]["article_no"] == 510


def test_search_snippet_contract(cfg):
    res = search_articles("夫妻共同债务", k=5, cfg=cfg)
    assert res["ok"] and res["results"]
    for r in res["results"]:
        assert len(r["snippet"]) <= 200
        assert r["snippet"] in corpus.article_text(r["article_no"])
        assert r["source_ref"].startswith("articles.jsonl#")


def test_search_bad_args(cfg):
    assert search_articles("", cfg=cfg)["error"]["code"] == "BAD_ARGS"


def test_retriever_backend_not_implemented():
    cfg = Config(api_key="", db_path=corpus.STRUCTURED_DIR, retriever_backend="vector")
    try:
        get_retriever(cfg)
        assert False, "应抛 NOT_IMPLEMENTED"
    except Exception as exc:  # ToolError
        assert "NOT_IMPLEMENTED" in str(exc) or getattr(exc, "code", "") == "NOT_IMPLEMENTED"


def test_bm25_implements_protocol(cfg):
    r = BM25Retriever(cfg.db_path)
    assert isinstance(r, Retriever)
    assert r.get(510)["article_no"] == 510


def test_list_structure(cfg):
    res = list_structure()
    assert res["ok"] and res["nodes"]
    assert any(n["level"] == "part" for n in res["nodes"])
