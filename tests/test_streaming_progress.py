"""R1 阶段进度 + R2 真流式 + R4 围栏块过滤（新增体验层单测，全程离线）。

覆盖：
- ``run_turn(on_progress=...)`` 事件顺序；``None`` 时行为逐位不变；回调抛错不打断问答；
- ``run_turn(on_delta=...)`` 真流式：delta 在返回**之前**多次到达，工具调用步骤零文本；
- ``DeepSeekLLM`` 流式：content 与 tool_call 分片累加、首包压拍、失败回退非流式、
  ``extra`` 被拒重试路径同样回退、``LLM_STREAM=0`` 关闭流式；
- ``present.CitationFenceFilter``：围栏块（含跨 delta 拆分/未闭合）不外泄，其它代码围栏照常；
- 阶段文案不含内部符号（沿用 ``find_internal_symbols`` 单一口径）；
- 端到端：流式 + 围栏块 → ``answer_view`` 覆盖后无围栏、免责 1 次、无内部符号。
"""

from __future__ import annotations

from typing import Any

import pytest

from app.agent import run_turn
from app.config import Config
from app.grounding import disclaimer_text
from app.llm import BaseLLM, LLMResponse
from app.present import (
    PROGRESS_TEXTS,
    CitationFenceFilter,
    answer_view,
    find_internal_symbols,
    progress_text,
)

QUERY = "第五百一十条说了什么"
ANSWER = "根据第五百一十条，约定不明确时可以协议补充。"
FENCED_ANSWER = ANSWER + '\n\n```citations\n{"cited_ids": [510], "status": "answered"}\n```\n'


# --------------------------------------------------------------------------- #
# 假 LLM：只实现 step（旧口径，无流式）
# --------------------------------------------------------------------------- #
class _ScriptedLLM(BaseLLM):
    mode = "live"

    def __init__(self, script: list[LLMResponse]):
        self.script = script
        self.i = 0

    def step(self, messages, *, on_delta=None):
        resp = self.script[min(self.i, len(self.script) - 1)]
        self.i += 1
        return resp


def _search_call(query: str = "第五百一十条") -> LLMResponse:
    return LLMResponse(
        kind="tool",
        tool_calls=[{"id": "c1", "name": "search_articles", "args": {"query": query, "k": 5}}],
    )


def _article_call(article_no: int = 510) -> LLMResponse:
    return LLMResponse(
        kind="tool",
        tool_calls=[
            {"id": "c2", "name": "get_article", "args": {"article_no": article_no}}
        ],
    )


# --------------------------------------------------------------------------- #
# 假 LLM：实现 step_stream（分多次吐出 final 的 delta）
# --------------------------------------------------------------------------- #
class _StreamingLLM(BaseLLM):
    mode = "live"
    supports_stream = True

    def __init__(self, script: list[LLMResponse], pieces: int = 4):
        self.script = script
        self.i = 0
        self.pieces = pieces
        self.tool_steps = 0

    def step(self, messages, *, on_delta=None):  # pragma: no cover - 流式模型不应走这里
        raise AssertionError("有 on_delta 时应走 step_stream")

    def step_stream(self, messages, *, on_delta=None):
        resp = self.script[min(self.i, len(self.script) - 1)]
        self.i += 1
        if resp.kind != "final":
            self.tool_steps += 1
            return resp
        text = resp.content
        size = max(1, len(text) // self.pieces + 1)
        for start in range(0, len(text), size):
            if on_delta is not None:
                on_delta(text[start : start + size])
        return resp


# --------------------------------------------------------------------------- #
# R1：阶段事件顺序 / 默认行为不变 / 回调异常隔离
# --------------------------------------------------------------------------- #
def test_progress_event_order(cfg):
    events: list[dict] = []
    llm = _ScriptedLLM(
        [_search_call(), _article_call(), LLMResponse(kind="final", content=ANSWER)]
    )
    ans, _ = run_turn(QUERY, cfg=cfg, llm=llm, on_progress=events.append)

    assert [e["phase"] for e in events] == [
        "start",
        "thinking",
        "search",
        "thinking",
        "article",
        "thinking",
        "validate",
    ]
    assert events[2]["count"] == 1  # 第 1 次检索
    assert ans["refused"] is False


def test_progress_none_keeps_behaviour_identical(cfg):
    def _run(**kw):
        llm = _ScriptedLLM([_search_call(), LLMResponse(kind="final", content=ANSWER)])
        ans, trace = run_turn(QUERY, cfg=cfg, llm=llm, **kw)
        return (
            ans["refused"],
            ans["answer_md"],
            ans["citations"],
            ans["steps"],
            ans["confidence"],
            trace.count,
        )

    assert _run() == _run(on_progress=None)


def test_progress_callback_exception_is_swallowed(cfg):
    def boom(event: dict) -> None:
        raise RuntimeError("UI 挂了")

    llm = _ScriptedLLM([_search_call(), LLMResponse(kind="final", content=ANSWER)])
    ans, _ = run_turn(QUERY, cfg=cfg, llm=llm, on_progress=boom)
    assert ans["refused"] is False
    assert ANSWER in ans["answer_md"]


def test_progress_events_do_not_leak_internal_symbols(cfg):
    events: list[dict] = []
    llm = _ScriptedLLM([_search_call(), LLMResponse(kind="final", content=ANSWER)])
    run_turn(QUERY, cfg=cfg, llm=llm, on_progress=events.append)
    for event in events:
        text = progress_text(event)
        assert text, event
        assert find_internal_symbols(text) == []


# --------------------------------------------------------------------------- #
# R2：真流式在 run_turn 返回前多次回调，工具调用步骤不产用户文本
# --------------------------------------------------------------------------- #
def test_deltas_arrive_before_return_and_tool_steps_are_silent(cfg):
    state: dict[str, Any] = {"inside": False, "deltas": []}

    def on_delta(chunk: str) -> None:
        assert state["inside"], "delta 必须在 run_turn 返回前到达"
        state["deltas"].append(chunk)

    llm = _StreamingLLM([_search_call(), LLMResponse(kind="final", content=ANSWER)])
    state["inside"] = True
    try:
        ans, _ = run_turn(QUERY, cfg=cfg, llm=llm, on_delta=on_delta)
    finally:
        state["inside"] = False

    assert llm.tool_steps == 1
    assert len(state["deltas"]) >= 2
    assert "".join(state["deltas"]) == ANSWER
    assert ans["answer_md"].startswith(ANSWER[:10])


# --------------------------------------------------------------------------- #
# DeepSeekLLM 流式：分片累加 / 首包压拍 / 回退
# --------------------------------------------------------------------------- #
class _FakeAPIError(Exception):
    def __init__(self, status_code: int, body: str = ""):
        self.status_code = status_code
        self.body = body
        super().__init__(body)


class _Fn:
    def __init__(self, name: str | None = None, arguments: str | None = None):
        self.name = name
        self.arguments = arguments


class _ToolCallDelta:
    def __init__(self, index: int, id: str | None = None, **fn: str):
        self.index = index
        self.id = id
        self.function = _Fn(**fn) if fn else None


class _Delta:
    def __init__(self, content: str | None = None, tool_calls: list | None = None):
        self.content = content
        self.tool_calls = tool_calls or []


class _Choice:
    def __init__(self, delta: _Delta):
        self.delta = delta


class _Chunk:
    def __init__(self, delta: _Delta):
        self.choices = [_Choice(delta)]


def _text_chunks(text: str, size: int = 4) -> list[_Chunk]:
    return [_Chunk(_Delta(content=text[i : i + size])) for i in range(0, len(text), size)]


class _StubCompletions:
    """按 ``stream`` 分支：流式返回分片，非流式返回整段；支持中途抛错与拒绝 extra。"""

    def __init__(
        self,
        chunks: list[_Chunk] | None = None,
        *,
        fail_at: int | None = None,
        reject_extra: bool = False,
        final_content: str = "ok",
    ):
        self.chunks = chunks or []
        self.fail_at = fail_at
        self.reject_extra = reject_extra
        self.final_content = final_content
        self.calls: list[dict] = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.reject_extra and "top_p" in kwargs:
            raise _FakeAPIError(400, "unknown field top_p")
        if kwargs.get("stream"):
            return self._iterate()
        return self._response()

    def _iterate(self):
        for i, chunk in enumerate(self.chunks):
            if self.fail_at is not None and i == self.fail_at:
                raise _FakeAPIError(500, "stream broke")
            yield chunk

    def _response(self):
        msg = type("_Msg", (), {"content": self.final_content, "tool_calls": []})()

        class _Choice2:
            message = msg

        class _Resp:
            choices = [_Choice2()]

        return _Resp()


def _make_llm(monkeypatch, completions: _StubCompletions, **cfg_kw):
    from app.llm import DeepSeekLLM

    class _StubClient:
        def __init__(self, *a, **kw):
            self.chat = type("Chat", (), {"completions": completions})()

    monkeypatch.setattr("app.llm.OpenAI", _StubClient)
    fields: dict[str, Any] = {"api_key": "test-key", "model": "deepseek-flash"}
    fields.update(cfg_kw)
    return DeepSeekLLM(Config(**fields))


def test_stream_final_forwards_content(monkeypatch):
    deltas: list[str] = []
    comp = _StubCompletions(_text_chunks(ANSWER))
    llm = _make_llm(monkeypatch, comp)

    resp = llm.step([{"role": "user", "content": "hi"}], on_delta=deltas.append)

    assert resp.kind == "final"
    assert resp.content == ANSWER
    assert resp.stream_fallback is False
    assert "".join(deltas) == ANSWER
    assert len(deltas) >= 2  # 真的分段流出，而非一次性
    assert comp.calls[0]["stream"] is True


def test_stream_short_answer_flushed_once(monkeypatch):
    deltas: list[str] = []
    comp = _StubCompletions([_Chunk(_Delta(content="可以。"))])
    llm = _make_llm(monkeypatch, comp)

    resp = llm.step([{"role": "user", "content": "hi"}], on_delta=deltas.append)

    assert resp.content == "可以。"
    assert deltas == ["可以。"]  # 只有 1 个片段时收尾一次性给出


def test_stream_tool_call_produces_no_user_text(monkeypatch):
    deltas: list[str] = []
    comp = _StubCompletions(
        [
            _Chunk(_Delta(content="我先查一下。")),
            _Chunk(_Delta(tool_calls=[_ToolCallDelta(0, id="call_1", name="search_art")])),
            _Chunk(_Delta(tool_calls=[_ToolCallDelta(0, name="icles", arguments='{"query":')])),
            _Chunk(_Delta(tool_calls=[_ToolCallDelta(0, arguments=' "第五百一十条", "k": 5}')])),
        ]
    )
    llm = _make_llm(monkeypatch, comp)

    resp = llm.step([{"role": "user", "content": "hi"}], on_delta=deltas.append)

    assert resp.kind == "tool"
    assert deltas == []  # 工具调用步骤零用户文本
    assert resp.tool_calls == [
        {"id": "call_1", "name": "search_articles", "args": {"query": "第五百一十条", "k": 5}}
    ]


def test_stream_failure_falls_back_to_non_stream(monkeypatch):
    deltas: list[str] = []
    comp = _StubCompletions(_text_chunks(ANSWER), fail_at=1, final_content="完整回答")
    llm = _make_llm(monkeypatch, comp)

    resp = llm.step([{"role": "user", "content": "hi"}], on_delta=deltas.append)

    assert resp.kind == "final"
    assert resp.content == "完整回答"
    assert resp.stream_fallback is True  # 调用方据此提示「正在重新组织回答」
    assert len(comp.calls) == 2
    assert comp.calls[0]["stream"] is True
    assert "stream" not in comp.calls[1]


def test_stream_extra_rejected_then_falls_back_without_extra(monkeypatch):
    deltas: list[str] = []
    comp = _StubCompletions(_text_chunks(ANSWER), fail_at=0, reject_extra=True)
    llm = _make_llm(monkeypatch, comp, extra={"top_p": 0.9})

    resp = llm.step([{"role": "user", "content": "hi"}], on_delta=deltas.append)

    assert resp.kind == "final" and resp.content != ""
    assert resp.stream_fallback is True
    assert deltas == []  # 没有把失败尝试的文本留出去
    # 第 1 次流式（带 extra，被拒）→ 非流式带 extra（被拒）→ 非流式去掉 extra 成功
    assert [call.get("top_p") for call in comp.calls] == [0.9, 0.9, None]
    assert comp.calls[-1].get("stream") is None


def test_llm_stream_switch_disables_streaming(monkeypatch):
    deltas: list[str] = []
    comp = _StubCompletions(_text_chunks(ANSWER), final_content="非流式回答")
    llm = _make_llm(monkeypatch, comp, llm_stream=False)

    resp = llm.step([{"role": "user", "content": "hi"}], on_delta=deltas.append)

    assert resp.content == "非流式回答"
    assert deltas == []
    assert "stream" not in comp.calls[0]


def test_non_stream_path_unchanged_without_callback(monkeypatch):
    comp = _StubCompletions(final_content="普通回答")
    llm = _make_llm(monkeypatch, comp)

    resp = llm.step([{"role": "user", "content": "hi"}])

    assert resp.kind == "final" and resp.content == "普通回答"
    assert "stream" not in comp.calls[0]
    assert len(comp.calls) == 1


# --------------------------------------------------------------------------- #
# R4：围栏块过滤器（跨 delta 拆分 / 未闭合 / 其它围栏照常）
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("size", [1, 2, 3, 7, 1000])
def test_fence_filter_strips_citations_block(size: int) -> None:
    flt = CitationFenceFilter()
    shown = "".join(flt.feed(FENCED_ANSWER[i : i + size]) for i in range(0, len(FENCED_ANSWER), size))
    shown += flt.flush()

    assert "citations" not in shown
    assert "```" not in shown
    assert "cited_ids" not in shown
    assert shown.strip() == ANSWER


def test_fence_filter_drops_unclosed_fence() -> None:
    flt = CitationFenceFilter()
    shown = flt.feed(ANSWER + '\n\n```citations\n{"cited_ids": [510], "stat')
    shown += flt.flush()

    assert shown.strip() == ANSWER
    assert "cited_ids" not in shown


def test_fence_filter_keeps_other_code_fences() -> None:
    flt = CitationFenceFilter()
    text = "示例：\n```python\nprint(1)\n```\n结束。"
    shown = "".join(flt.feed(text[i : i + 2]) for i in range(0, len(text), 2)) + flt.flush()

    assert shown == text


def test_fence_filter_passes_plain_text_through() -> None:
    flt = CitationFenceFilter()
    assert flt.feed(ANSWER) == ANSWER
    assert flt.flush() == ""


# --------------------------------------------------------------------------- #
# 阶段文案：全文案可用、无内部符号、未知事件返回空串
# --------------------------------------------------------------------------- #
def test_progress_texts_are_user_facing() -> None:
    for phase, text in PROGRESS_TEXTS.items():
        assert text and progress_text({"phase": phase}) == text
        assert find_internal_symbols(text) == []
        assert not any(word in text for word in ("search_articles", "get_article", "步"))
    assert progress_text({"phase": "unknown-phase"}) == ""
    assert progress_text(None) == ""


# --------------------------------------------------------------------------- #
# 端到端：流式 + 围栏块 → answer_view 覆盖后的用户可见文本
# --------------------------------------------------------------------------- #
def test_end_to_end_streamed_answer_view(cfg):
    deltas: list[str] = []
    llm = _StreamingLLM([_search_call(), LLMResponse(kind="final", content=FENCED_ANSWER)])
    ans, _ = run_turn(QUERY, cfg=cfg, llm=llm, on_delta=deltas.append)

    streamed = "".join(deltas)
    assert "citations" in streamed  # 模型确实输出过围栏块

    flt = CitationFenceFilter()
    visible = ""
    for chunk in deltas:
        visible += flt.feed(chunk)
    visible += flt.flush()
    assert "```" not in visible and "citations" not in visible

    content = answer_view(ans, full_disclaimer=disclaimer_text())["content"]
    assert "```" not in content
    assert "cited_ids" not in content
    assert content.count("不构成法律意见") == 1
    assert find_internal_symbols(content) == []
    assert [c["article_no"] for c in ans["citations"]] == [510]
