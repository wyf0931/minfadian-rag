"""P0（top_score 键名）+ P1/ADR-13（结构化 cited_ids）回归测试。

覆盖：
(a) 合法围栏块被解析、并从用户可见文本剥离；
(b) 幻条号（越界 9999 / 未检索条号）触发 G-04；
(c) 无围栏块 → citations/verdict 与改动前等价（Mock 路径逐位不变）；
(d) declared_ids ⊆ evidence 时 citations 顺序按声明序；
(0) retrieval_meta 取「最优一次检索」而非「最后一次」（P0 缺陷）。
"""
from __future__ import annotations

from app import agent as agent_mod
from app import corpus
from app.agent import _build_citations, parse_declared_citations, run_turn
from app.grounding import validate
from app.llm import BaseLLM, LLMResponse, MockLLM


# ---------------------------------------------------------------- 解析器
def test_parse_valid_fence_and_strip():
    raw = (
        "根据第五百一十条，约定不明时可以协议补充。\n\n"
        "```citations\n"
        '{"cited_ids": [510, 1254], "status": "answered"}\n'
        "```\n"
    )
    ids, status, md = parse_declared_citations(raw)
    assert ids == [510, 1254]
    assert status == "answered"
    assert "citations" not in md and '"cited_ids"' not in md  # 无裸 JSON
    assert md.startswith("根据第五百一十条")
    assert md.endswith("协议补充。")


def test_parse_no_fence_is_identity():
    raw = "根据第五百一十条，约定不明时可以协议补充。"
    assert parse_declared_citations(raw) == (None, None, raw)


def test_parse_broken_json_and_bad_types_never_raise():
    broken = "正文。\n```citations\n{oops}\n```"
    assert parse_declared_citations(broken) == (None, None, broken)
    bad_type = '正文。\n```citations\n{"cited_ids": {"a": 1}}\n```'
    assert parse_declared_citations(bad_type) == (None, None, bad_type)
    bad_elem = '正文。\n```citations\n{"cited_ids": [510, null]}\n```'
    assert parse_declared_citations(bad_elem) == (None, None, bad_elem)
    assert parse_declared_citations("") == (None, None, "")


def test_parse_chinese_string_ids_and_abstain():
    raw = '无依据。\n```citations\n{"cited_ids": ["第五百一十条"], "status": "abstained"}\n```'
    ids, status, md = parse_declared_citations(raw)
    assert ids == [510] and status == "abstained" and md == "无依据。"


# ---------------------------------------------------------------- (b) G-04
def test_g04_declared_out_of_range():
    v = validate(
        "根据第五百一十条，可以协议补充。", [], {510}, True, 10.0, declared_ids=[510, 9999]
    )
    assert not v.pass_
    details = [x["detail"] for x in v.violations if x["gate"] == "G-04"]
    assert any("模型自声明引用未检索条号: 第9999条" in d for d in details)


def test_g04_declared_not_retrieved():
    v = validate("根据第五百一十条，可以协议补充。", [], {510}, True, 10.0, declared_ids=[585])
    assert not v.pass_
    assert any(
        x["gate"] == "G-04" and "第585条" in x["detail"] for x in v.violations
    )


def test_g04_declared_dedup_with_regex():
    """同一条号被正则与声明同时命中时只记一条 G-04。"""
    md = "根据第九千九百九十九条，应当赔偿。"
    v = validate(md, [], {510}, True, 10.0, declared_ids=[9999])
    g04 = [x for x in v.violations if x["gate"] == "G-04"]
    assert len([x for x in g04 if "9999" in x["detail"]]) == 1


def test_declared_all_legal_keeps_verdict():
    """声明的条号全合法时，不改变既有判定（仅新增一路证据）。"""
    md = "根据第五百一十条，可以协议补充。"
    cits = [
        {
            "article_no": 510,
            "article_label": "第五百一十条",
            "context_header": "",
            "snippet": (corpus.article_text(510) or "")[:60],
            "source_ref": "articles.jsonl#mf-0510",
            "granularity": "article",
        }
    ]
    base = validate(md, cits, {510}, True, 10.0)
    with_declared = validate(md, cits, {510}, True, 10.0, declared_ids=[510])
    assert base.pass_ == with_declared.pass_ is True
    assert base.violations == with_declared.violations == []


# ---------------------------------------------------------------- FakeLLM
class FakeLLM(BaseLLM):
    mode = "live"

    def __init__(self, script: list[LLMResponse]):
        self.script = script
        self.i = 0

    def step(self, messages):
        r = self.script[min(self.i, len(self.script) - 1)]
        self.i += 1
        return r


def _search_call(query: str) -> LLMResponse:
    return LLMResponse(
        kind="tool",
        tool_calls=[{"id": "c1", "name": "search_articles", "args": {"query": query, "k": 5}}],
    )


def _hit(no: int, score: float = 5.0) -> dict:
    return {
        "article_no": no,
        "article_label": corpus.load_articles()[no]["article_label"],
        "context_header": corpus.load_articles()[no].get("context_header", ""),
        "snippet": (corpus.article_text(no) or "")[:200],
        "source_ref": f"articles.jsonl#{no}",
        "score": score,
        "direct_hit": False,
    }


# ---------------------------------------------------------------- (a) 端到端
def test_agent_strips_fence_and_uses_declared(cfg):
    llm = FakeLLM([
        _search_call("第五百一十条"),
        LLMResponse(
            kind="final",
            content=(
                "根据第五百一十条，约定不明确时可以协议补充。\n\n"
                '```citations\n{"cited_ids": [510], "status": "answered"}\n```'
            ),
        ),
    ])
    ans, trace = run_turn("第五百一十条说了什么", cfg=cfg, llm=llm)
    assert ans["refused"] is False
    assert [c["article_no"] for c in ans["citations"]] == [510]
    assert trace.declared_ids == [510] and trace.declared_status == "answered"
    assert ans["declared_ids"] == [510] and ans["declared_status"] == "answered"
    assert '"cited_ids"' not in ans["answer_md"] and "```" not in ans["answer_md"]


# ---------------------------------------------------------------- (c) 无围栏等价
def test_agent_no_fence_matches_regex_path(cfg):
    body = "根据第五百一十条，约定不明确时可以协议补充。"
    llm = FakeLLM([_search_call("第五百一十条"), LLMResponse(kind="final", content=body)])
    ans, trace = run_turn("第五百一十条说了什么", cfg=cfg, llm=llm)
    assert ans["refused"] is False
    assert [c["article_no"] for c in ans["citations"]] == [510]
    assert trace.declared_ids is None and trace.declared_status is None
    assert ans["declared_ids"] is None and ans["declared_status"] is None


def test_mock_path_unchanged_by_declared_citations(cfg):
    ans, trace = run_turn("夫妻共同债务怎么认定？", cfg=cfg, llm=MockLLM())
    assert trace.declared_ids is None
    assert '"cited_ids"' not in ans["answer_md"]
    # 与「显式 declared_ids=None」的正则路径逐位一致
    assert ans["citations"] == _build_citations(ans["answer_md"], {
        c["article_no"]: {
            **c, "score": 0.0, "direct_hit": False, "_source": "search", "coverage": None
        }
        for c in ans["citations"]
    })


# ---------------------------------------------------------------- (d) 声明序
def test_citations_follow_declared_order(cfg, monkeypatch):
    def fake_dispatch(name, args, cfg=None):
        if name == "search_articles":
            return {
                "tool": name,
                "ok": True,
                "elapsed_ms": 1,
                "error": None,
                "results": [_hit(510, 9.0), _hit(1254, 8.0)],
                "retrieval": {"top_score": 9.0, "no_hit": False, "weak": False},
            }
        return {"tool": name, "ok": False, "elapsed_ms": 0,
                "error": {"code": "UNEXPECTED", "message": name}}

    monkeypatch.setattr(agent_mod, "dispatch_tool", fake_dispatch)
    llm = FakeLLM([
        _search_call("高空抛物与合同补充"),
        LLMResponse(
            kind="final",
            content=(
                "第五百一十条与第一千二百五十四条均可参考。\n\n"
                '```citations\n{"cited_ids": [1254, 510], "status": "answered"}\n```'
            ),
        ),
    ])
    ans, _ = run_turn("高空抛物与合同补充", cfg=cfg, llm=llm)
    assert ans["refused"] is False
    assert [c["article_no"] for c in ans["citations"]] == [1254, 510]


# ---------------------------------------------------------------- P0 回归
def test_retrieval_meta_keeps_best_not_last(cfg, monkeypatch):
    """P0：retrieval_meta 应保留最高 top_score 的一次检索，不被随后的 no_hit 覆盖。"""
    calls = {"n": 0}

    def fake_dispatch(name, args, cfg=None):
        if name != "search_articles":
            return {"tool": name, "ok": False, "elapsed_ms": 0,
                    "error": {"code": "UNEXPECTED", "message": name}}
        calls["n"] += 1
        if calls["n"] == 1:
            return {
                "tool": name, "ok": True, "elapsed_ms": 1, "error": None,
                "results": [_hit(510, 8.0)],
                "retrieval": {"top_score": 8.0, "no_hit": False, "weak": False},
            }
        # 第二次检索（同轮补充检索）明显更差 → 不得覆盖第一次的判定
        return {
            "tool": name, "ok": True, "elapsed_ms": 1, "error": None,
            "results": [],
            "retrieval": {"top_score": 0.01, "no_hit": True, "weak": False},
        }

    monkeypatch.setattr(agent_mod, "dispatch_tool", fake_dispatch)
    llm = FakeLLM([
        _search_call("第五百一十条"),
        _search_call("协议补充约定不明"),
        LLMResponse(kind="final", content="根据第五百一十条，约定不明确时可以协议补充。"),
    ])
    ans, trace = run_turn("第五百一十条说了什么", cfg=cfg, llm=llm)
    assert trace.count == 2
    assert ans["refused"] is False  # 修复前：retrieval_meta 被第二次覆盖 → no_hit → 拒答
    assert [c["article_no"] for c in ans["citations"]] == [510]
