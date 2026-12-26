"""Grounding 校验层（S5）：G-01/G-02/G-03/G-04 离线单测（≥8 用例）。"""
from app import corpus
from app.grounding import disclaimer_text, is_out_of_scope, validate


def _snippet(no: int, n: int = 30) -> str:
    return corpus.article_text(no)[:n]


def _cite(no: int, snippet: str | None = None) -> dict:
    return {
        "article_no": no,
        "article_label": f"第{no}条",
        "context_header": "",
        "snippet": snippet if snippet is not None else _snippet(no),
        "source_ref": f"articles.jsonl#mf-{no:04d}",
        "granularity": "article",
    }


def test_pass_valid_answer():
    md = "根据第五百一十条，合同约定不明时可以协议补充。"
    v = validate(md, [_cite(510)], {510}, True, 10.0)
    assert v.pass_ and not v.refused
    assert "效力未核验" in v.final_md  # G-03


def test_g04_out_of_range_article():
    md = "根据第9999条，可以。"
    v = validate(md, [], {510}, True, 10.0)
    assert not v.pass_  # 可恢复：待重写，重写不成由 agent 拒答
    assert any(x["gate"] == "G-04" for x in v.violations)


def test_g04_not_retrieved_article():
    md = "根据第五百八十五条，违约金可调整。"
    v = validate(md, [], {510}, True, 10.0)  # 585 未检索
    assert not v.pass_
    assert any(x["gate"] == "G-04" for x in v.violations)


def test_g01_snippet_not_substring():
    bad = _cite(510, "这是一段并不存在于原文中的编造文字内容")
    md = "根据第五百一十条，应当协议补充。"
    v = validate(md, [bad], {510}, True, 10.0)
    assert not v.pass_
    assert any(x["gate"] == "G-01" for x in v.violations)


def test_g01_short_snippet_dropped():
    bad = _cite(510, "太短")
    v = validate("第五百一十条应当协议补充。", [bad], {510}, True, 10.0)
    assert not v.pass_


def test_g02_no_retrieval():
    v = validate("随便回答", [], set(), False, 0.0)
    assert v.refused


def test_g02_low_score():
    v = validate("第五百一十条应当。", [_cite(510)], {510}, True, 0.1, refuse_threshold=0.5)
    assert v.refused
    assert any(x["gate"] == "G-02" for x in v.violations)


def test_g02_out_of_scope():
    v = validate("", [], set(), False, 0.0, query="醉驾判几年")
    assert v.refused
    assert "刑法" in v.final_md or "超出" in v.final_md


def test_no_citation_substantive_claim_refused():
    v = validate("根据规定，你应当赔偿损失。", [], {510}, True, 10.0)
    assert not v.pass_
    assert any(x["gate"] == "G-01" for x in v.violations)


def test_no_citation_no_answer_passes():
    v = validate("民法典未规定该事项，无法回答。", [], {510}, True, 10.0)
    assert v.pass_ and not v.refused


def test_normalize_whitespace_snippet_ok():
    raw = corpus.article_text(510)
    spaced = raw[:20] + "   " + raw[20:30]  # 插入空白，归一化后仍是子串
    v = validate("第五百一十条应当协议补充。", [_cite(510, spaced)], {510}, True, 10.0)
    assert v.pass_


def test_disclaimer_and_scope_helpers():
    assert "不构成法律意见" in disclaimer_text()
    assert is_out_of_scope("醉驾判几年")[0] is True
    assert is_out_of_scope("夫妻共同债务")[0] is False
