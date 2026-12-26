"""上游错误分类与可观测性回归（ADR-12，修 QD-31）。

背景：UI 曾对一次 HTTP 400 显示“生成模型暂不可用（UNKNOWN）”，因为
`_classify_error` 把 400 归入 UNKNOWN，且 `LLMError.message` 只保留异常类名，
上游返回的 body 被丢弃 —— 定位时只能盲重启服务。
"""

from __future__ import annotations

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
