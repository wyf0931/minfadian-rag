"""宽召回（recall@5×5）+ agentic 查询改写的运行时回归测试（全离线，不联网）。

锁定四件事：
T1 首轮 no_hit → 必须发生第 2 次检索且 query 与首轮不同（改写生效，不是模型自觉）；
T2 5 次检索用尽后第 6 次请求被工具层显式拒绝（budget_exhausted），
   且历史消息无孤儿 tool 消息（不静默裁剪，`_repair_tool_pairing` 幂等）；
T3 域外问题改写路径不生效、仍然拒答（改写不得绕过检索前短路）；
T4 多次检索时 retrieval_meta 仍取最优分，不被更差的后续检索覆盖（P0 不回归）。
"""

from __future__ import annotations

from app import agent as agent_mod
from app import corpus
from app.agent import (
    SEARCH_BUDGET,
    SEARCH_BUDGET_EXHAUSTED,
    _repair_tool_pairing,
    run_turn,
)
from app.llm import BaseLLM, LLMResponse


class RecordingLLM(BaseLLM):
    """记录每次 step 收到的 messages，便于断言协议面（孤儿 tool 消息）。"""

    mode = "live"

    def __init__(self, script: list[LLMResponse]):
        self.script = script
        self.i = 0
        self.calls: list[list[dict]] = []

    def step(self, messages: list[dict]) -> LLMResponse:
        self.calls.append([dict(m) for m in messages])
        r = self.script[min(self.i, len(self.script) - 1)]
        self.i += 1
        return r

    @property
    def called(self) -> int:
        return self.i


def _search_call(query: str, call_id: str, k: int = 5) -> LLMResponse:
    return LLMResponse(
        kind="tool",
        tool_calls=[{"id": call_id, "name": "search_articles", "args": {"query": query, "k": k}}],
    )


def _hit(no: int, score: float = 5.0) -> dict:
    arts = corpus.load_articles()
    return {
        "article_no": no,
        "article_label": arts[no]["article_label"],
        "context_header": arts[no].get("context_header", ""),
        "snippet": (corpus.article_text(no) or "")[:200],
        "source_ref": f"articles.jsonl#{no}",
        "score": score,
        "direct_hit": False,
        "coverage": 0.5,
    }


def _ok(results: list[dict], top_score: float, *, no_hit=False, weak=False) -> dict:
    return {
        "tool": "search_articles",
        "ok": True,
        "elapsed_ms": 1,
        "error": None,
        "results": results,
        "retrieval": {"top_score": top_score, "no_hit": no_hit, "weak": weak},
    }


def _searches_in(trace) -> list[str]:
    return [e for e in trace.rewrite_log if e.startswith("search#")]


def _rewrites_in(trace) -> list[str]:
    return [e for e in trace.rewrite_log if e.startswith("rewrite#")]


def _tool_contents(messages: list[dict]) -> list[str]:
    return [m.get("content") or "" for m in messages if m.get("role") == "tool"]


# ---------------------------------------------------------------- T1
def test_t1_no_hit_triggers_rewrite_and_retry(cfg, monkeypatch):
    """首轮 no_hit → 出现第 2 次检索，且 query 与首轮不同（改写生效）。"""
    seen: list[str] = []

    def fake_dispatch(name, args, cfg=None):
        assert name == "search_articles"
        q = str((args or {}).get("query", ""))
        seen.append(q)
        if len(seen) == 1:
            return _ok([], 0.0, no_hit=True)
        return _ok([_hit(1024, 9.0)], 9.0)

    monkeypatch.setattr(agent_mod, "dispatch_tool", fake_dispatch)
    llm = RecordingLLM(
        [
            _search_call("被人发朋友圈造谣", "c1"),
            _search_call("名誉权 诽谤 侵权责任", "c2"),
            LLMResponse(
                kind="final",
                content="根据第一千零二十四条，民事主体享有名誉权，禁止诽谤。",
            ),
        ]
    )
    ans, trace = run_turn("被人发朋友圈造谣", cfg=cfg, llm=llm)

    assert len(seen) == 2, f"改写重试未发生：{seen}"
    assert seen[0] != seen[1], "第二次检索 query 与首轮相同 = 未改写"
    assert ans["refused"] is False
    assert [c["article_no"] for c in ans["citations"]] == [1024]

    # 可观测：search#1 / rewrite#1 / search#2 三段都在 trace 里
    logs = trace.rewrite_log
    assert logs[0].startswith("search#1: hits=0 top_score=0")
    assert any(e.startswith("rewrite#") and "名誉权 诽谤 侵权责任" in e for e in logs)
    assert logs[-1].startswith("search#2: hits=1 top_score=9")
    assert trace.rewrite_count >= 1

    # no_hit 的 tool 消息里必须带着"改写重试"指令（强制动作，不靠模型自觉）
    first_tool_msg = llm.calls[1][-1]
    assert first_tool_msg["role"] == "tool"
    assert "改写" in (first_tool_msg["content"] or "")
    # trace 只记 query 与分数，不记模型推理内容
    assert all("reason" not in e for e in logs)


# ---------------------------------------------------------------- T2
def test_t2_search_budget_hard_refusal_and_no_orphans(cfg, monkeypatch):
    """5 次检索后第 6 次被拒且提示"预算用尽"；历史消息无孤儿 tool 消息。"""
    calls: list[str] = []

    def fake_dispatch(name, args, cfg=None):
        assert name == "search_articles"
        q = str((args or {}).get("query", ""))
        calls.append(q)
        return _ok([_hit(510, 8.0)], 8.0)

    monkeypatch.setattr(agent_mod, "dispatch_tool", fake_dispatch)
    script = [_search_call(f"第五百一十条 协议补充 第{i}", f"c{i}") for i in range(1, 7)]
    script.append(LLMResponse(kind="final", content="根据第五百一十条，约定不明确时可以协议补充。"))
    llm = RecordingLLM(script)
    ans, trace = run_turn("第五百一十条说了什么", cfg=cfg, llm=llm)

    # 真实执行 5 次，第 6 次在工具层被拒（未打到检索后端）
    assert len(calls) == SEARCH_BUDGET == 5
    assert trace.budget_refusals == 1
    refused_steps = [
        s for s in trace.steps if (s.get("error") or {}).get("code") == "search_budget_exhausted"
    ]
    assert len(refused_steps) == 1
    assert "search#6: refused budget_exhausted" in trace.rewrite_log

    # 第 6 次请求收到的工具结果里含"预算已用尽，请基于现有证据作答"
    budget_msg = [c for c in _tool_contents(llm.calls[-1]) if "预算已用尽" in c]
    assert budget_msg, "第 6 次检索请求未被明确拒绝/未给出作答指令"
    assert SEARCH_BUDGET_EXHAUSTED.split("。")[0] in budget_msg[0]

    # 历史消息协议完好：无孤儿 tool、无孤立 tool_calls（不静默裁剪历史）
    final_msgs = llm.calls[-1]
    assert _repair_tool_pairing(final_msgs) == final_msgs
    assistant_ids = {
        tc["id"]
        for m in final_msgs
        if m.get("role") == "assistant"
        for tc in m.get("tool_calls") or []
    }
    tool_ids = [m.get("tool_call_id") for m in final_msgs if m.get("role") == "tool"]
    assert tool_ids and set(tool_ids) <= assistant_ids
    assert len(tool_ids) == len(set(tool_ids))  # 每条 tool 消息只应答一次

    # 预算撞墙不等于故障：不得因预算错误把整轮降级为"工具错误"拒答
    assert ans["error"] is None
    assert ans["steps"] == 6  # 5 次检索 + 1 次被拒，final 不计步


# ---------------------------------------------------------------- T3
def test_t3_out_of_domain_never_rewrites(cfg):
    """域外问题必须在检索前短路：改写路径不生效、仍拒答、LLM 一次都不调用。"""
    queries = ["醉驾撞人判几年", "申请专利要多久", "公司破产清算顺序"]
    for q in queries:
        llm = RecordingLLM(
            [
                _search_call("名誉权 侵权责任", "c1"),
                LLMResponse(kind="final", content="根据第一千零二十四条，享有名誉权。"),
            ]
        )
        ans, trace = run_turn(q, cfg=cfg, llm=llm)
        assert ans["refused"] is True, f"{q} 应拒答"
        assert _rewrites_in(trace) == [], f"{q} 走了改写路径（越权）"
        assert llm.called == 0, f"{q} 不应调用 LLM（应在检索前短路）"
        assert "超出本助手范围" in ans["answer_md"] or "超出" in ans["answer_md"]


# ---------------------------------------------------------------- T4
def test_t4_retrieval_meta_keeps_best_after_rewrite(cfg, monkeypatch):
    """改写后证据并集变大，但 retrieval_meta 仍取最优分（不退回"取最后一次"）。"""
    calls = {"n": 0}

    def fake_dispatch(name, args, cfg=None):
        calls["n"] += 1
        if calls["n"] == 1:
            return _ok([_hit(617, 12.0)], 12.0)
        # 改写后的第二次检索明显更差 → 不得覆盖第一次的判定
        return _ok([_hit(1024, 3.0)], 3.0, weak=True)

    monkeypatch.setattr(agent_mod, "dispatch_tool", fake_dispatch)
    llm = RecordingLLM(
        [
            _search_call("买卖合同 质量瑕疵 违约责任", "c1"),
            _search_call("名誉权 诽谤", "c2"),
            LLMResponse(
                kind="final",
                content="根据第六百一十七条，标的物质量不符合约定的，买受人可以请求违约责任。",
            ),
        ]
    )
    ans, trace = run_turn("被人发了假货", cfg=cfg, llm=llm)

    assert calls["n"] == 2
    assert trace.count == 2
    # 若 retrieval_meta 被第二次（weak）覆盖 → 会走低置信/拒答分支
    assert ans["refused"] is False
    assert ans["confidence"] == "high"
    assert ans["answer_md"].startswith("根据第六百一十七条")
    assert [c["article_no"] for c in ans["citations"]] == [617]
    # 证据并集仍包含第二次检索的新条号（宽召回意图：并集，不是替换）
    assert any(e.startswith("search#2: hits=1 top_score=3") for e in trace.rewrite_log)
