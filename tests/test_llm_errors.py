"""上游错误分类与可观测性回归（ADR-12，修 QD-31）。

背景：UI 曾对一次 HTTP 400 显示“生成模型暂不可用（UNKNOWN）”，因为
`_classify_error` 把 400 归入 UNKNOWN，且 `LLMError.message` 只保留异常类名，
上游返回的 body 被丢弃 —— 定位时只能盲重启服务。
"""

from __future__ import annotations

from typing import Any

import pytest

from app.llm import _classify_error, _error_detail


class FakeAPIError(Exception):
    """模拟 openai SDK 的 APIStatusError 形状（status_code + body）。"""

    def __init__(self, status_code: int | None, body=None, message: str = ""):
        self.status_code = status_code
        self.body = body
        self.message = message
        super().__init__(message or str(body) or type(self).__name__)


class FakeTimeout(Exception):
    pass


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (FakeAPIError(401, "invalid api key"), "AUTH"),
        (FakeAPIError(402, "Insufficient Balance"), "BALANCE"),
        (FakeAPIError(429, "rate limit"), "RATE_LIMIT"),
        (FakeAPIError(400, {"error": "Content Exists Risk"}), "BAD_REQUEST"),
        (FakeAPIError(404, "model not found"), "BAD_REQUEST"),
        (FakeAPIError(422, "unprocessable"), "BAD_REQUEST"),
        (FakeAPIError(500, "internal"), "UPSTREAM"),
        (FakeAPIError(503, "overloaded"), "UPSTREAM"),
        (FakeTimeout("Request timed out"), "TIMEOUT"),
        (RuntimeError("boom"), "UNKNOWN"),
        (FakeAPIError(None, "no status"), "UNKNOWN"),
    ],
)
def test_classify_error(exc: Exception, expected: str) -> None:
    assert _classify_error(exc) == expected


def test_classify_error_ignores_non_int_status() -> None:
    """旧实现 `int(status)` 会对非数字 status 抛 ValueError（掩盖真实错误）。"""

    class WeirdStatus(Exception):
        status_code = "400"

    assert _classify_error(WeirdStatus()) == "UNKNOWN"


def test_error_detail_keeps_upstream_body() -> None:
    exc = FakeAPIError(400, {"error": {"message": "Content Exists Risk", "code": "1301"}})
    detail = _error_detail("BAD_REQUEST", exc)

    assert "BAD_REQUEST" in detail
    assert "HTTP 400" in detail
    assert "Content Exists Risk" in detail
    assert "1301" in detail


def test_error_detail_truncates_and_flattens() -> None:
    exc = FakeAPIError(400, "line1\nline2 " + "x" * 500)
    detail = _error_detail("BAD_REQUEST", exc)

    assert "\n" not in detail
    assert detail.endswith("…")
    assert len(detail) < 400  # 300 字正文 + 前缀


# --------------------------------------------------------------------------- #
# 生成参数接线（temperature / max_tokens / extra 保留键）
# --------------------------------------------------------------------------- #
class _StubCompletions:
    """记录每次 create() 的 kwargs；可按需让前 n 次调用失败。"""

    def __init__(self, fail_times: int = 0, exc: Exception | None = None):
        self.calls: list[dict] = []
        self.fail_times = fail_times
        self.exc = exc or FakeAPIError(400, {"error": "unknown field top_p"})

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if len(self.calls) <= self.fail_times:
            raise self.exc

        class _Msg:
            content = "ok"
            tool_calls: list = []

        class _Choice:
            message = _Msg()

        class _Resp:
            choices = [_Choice()]

        return _Resp()


def _make_llm(monkeypatch, completions: _StubCompletions, **cfg_kw):
    from app.config import Config
    from app.llm import DeepSeekLLM

    class _StubClient:
        def __init__(self, *a, **kw):
            self.chat = type("Chat", (), {"completions": completions})()

    monkeypatch.setattr("app.llm.OpenAI", _StubClient)
    fields: dict[str, Any] = {"api_key": "test-key", "model": "deepseek-flash"}
    fields.update(cfg_kw)
    return DeepSeekLLM(Config(**fields))


def test_generation_params_follow_config(monkeypatch) -> None:
    comp = _StubCompletions()
    llm = _make_llm(monkeypatch, comp, max_tokens=256, temperature=0.0)
    llm.step([{"role": "user", "content": "hi"}])
    kw = comp.calls[0]
    assert kw["temperature"] == 0.0
    assert kw["max_tokens"] == 256


def test_zero_max_tokens_is_not_sent(monkeypatch) -> None:
    comp = _StubCompletions()
    llm = _make_llm(monkeypatch, comp, max_tokens=0)
    llm.step([{"role": "user", "content": "hi"}])
    assert "max_tokens" not in comp.calls[0]
    assert comp.calls[0]["temperature"] == 0.2  # 默认 = 旧硬编码值


def test_extra_reserved_keys_are_stripped(monkeypatch) -> None:
    comp = _StubCompletions()
    llm = _make_llm(
        monkeypatch,
        comp,
        extra={
            "top_p": 0.9,
            "model": "evil",
            "messages": [],
            "tools": [],
            "tool_choice": "none",
            "stream": True,
            "timeout": 1,
            "base_url": "http://evil",
            "api_key": "leak",
        },
    )
    llm.step([{"role": "user", "content": "hi"}])
    kw = comp.calls[0]
    assert kw["top_p"] == 0.9
    assert kw["model"] == "deepseek-flash"
    assert kw["tool_choice"] == "auto"
    assert kw["messages"] == [{"role": "user", "content": "hi"}]
    assert "stream" not in kw and "base_url" not in kw


def test_extra_rejected_by_upstream_retries_without_extra(monkeypatch) -> None:
    comp = _StubCompletions(fail_times=1)
    llm = _make_llm(monkeypatch, comp, extra={"top_p": 0.9})
    resp = llm.step([{"role": "user", "content": "hi"}])
    assert resp.kind == "final"
    assert len(comp.calls) == 2
    assert comp.calls[0]["top_p"] == 0.9
    assert "top_p" not in comp.calls[1]


def test_extra_retry_exhausted_raises_classified_error(monkeypatch) -> None:
    from app.llm import LLMError

    comp = _StubCompletions(fail_times=2)
    llm = _make_llm(monkeypatch, comp, extra={"top_p": 0.9})
    with pytest.raises(LLMError) as ei:
        llm.step([{"role": "user", "content": "hi"}])
    assert ei.value.code == "BAD_REQUEST"
    assert len(comp.calls) == 2  # 去掉 extra 后只重试 1 次，不做无界重试
