"""LLM 接入层（DEC-03）：DeepSeek（OpenAI 兼容）+ Mock 降级。

- 有 key → 真实 DeepSeek（``DEEPSEEK_BASE_URL`` 默认官方兼容地址，``deepseek-flash``）。
  注：``deepseek-chat`` 已下线；即便显式指定，网关也会静默改由 ``deepseek-flash`` 应答（ADR-11）。
- 无 key → ``MockLLM``：仍真实执行工具调用（可演示检索链路），但生成内容为模板化摘要。
- 401/429/超时 → 重试 1 次，仍失败抛 ``LLMError``，由 agent 降级为"检索结果直出"。
- 日志**不含** key。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, cast

from app.config import Config, get_config

if TYPE_CHECKING:  # 仅类型检查期需要，运行时不导入（避免无 SDK 时崩溃）
    from openai.types.chat import (
        ChatCompletionMessageParam,
        ChatCompletionToolParam,
    )

try:  # 仅在 live 模式需要
    from openai import OpenAI
except Exception:  # pragma: no cover
    OpenAI = None  # type: ignore


class LLMError(Exception):
    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(message)


@dataclass
class LLMResponse:
    kind: str  # "tool" | "final"
    content: str = ""
    tool_calls: list[dict] = field(default_factory=list)  # [{id,name,args}]


class BaseLLM:
    mode = "live"

    def step(self, messages: list[dict]) -> LLMResponse:  # pragma: no cover - 接口
        raise NotImplementedError


class DeepSeekLLM(BaseLLM):
    mode = "live"

    def __init__(self, cfg: Config):
        if OpenAI is None:
            raise LLMError("SDK_MISSING", "openai SDK 未安装")
        self.cfg = cfg
        self._client = OpenAI(api_key=cfg.api_key, base_url=cfg.base_url, timeout=30.0)

    def step(self, messages: list[dict]) -> LLMResponse:
        from app.tools.retrieval import TOOL_SCHEMAS

        # 生成参数：temperature 跟随配置（默认 0.2 = 旧硬编码值）；max_tokens=0 时不发送。
        base_kwargs: dict[str, Any] = {
            "model": self.cfg.model,
            # 工具 schema 与消息在运行时均为 OpenAI 兼容 dict，
            # 与 SDK 的 TypedDict 结构等价，这里显式 cast 掉静态差异。
            "messages": cast("list[ChatCompletionMessageParam]", messages),
            "tools": cast("list[ChatCompletionToolParam]", TOOL_SCHEMAS),
            "tool_choice": "auto",
            "temperature": self.cfg.temperature,
        }
        if int(self.cfg.max_tokens or 0) > 0:
            base_kwargs["max_tokens"] = int(self.cfg.max_tokens)
        # extra：仅标量（OpenAI 兼容附加参数，如 top_p/presence_penalty）。
        # 保留键（由本函数/客户端独占）先剔除，防止用户用 extra 覆盖 model/messages 等。
        # 上游不认的键 → 去掉全部 extra 重试 1 次（见下方 except 分支），不直接失败。
        extras: dict[str, Any] = {
            k: v
            for k, v in (self.cfg.extra or {}).items()
            if isinstance(v, (bool, int, float, str)) and k not in _RESERVED_KWARGS
        }

        last_err: Exception | None = None
        for attempt in range(2):  # 首次 + 重试 1 次
            try:
                resp = self._client.chat.completions.create(**base_kwargs, **extras)
                msg = resp.choices[0].message
                tool_calls: list[Any] = getattr(msg, "tool_calls", None) or []
                calls = []
                for tc in tool_calls:
                    fn = getattr(tc, "function", None)
                    if fn is None:  # custom tool call 无 function 子对象
                        continue
                    calls.append(
                        {
                            "id": tc.id,
                            "name": fn.name,
                            "args": _safe_json(fn.arguments),
                        }
                    )
                if calls:
                    return LLMResponse(kind="tool", tool_calls=calls)
                return LLMResponse(kind="final", content=msg.content or "")
            except Exception as exc:  # noqa: BLE001 - 统一降级
                last_err = exc
                code = _classify_error(exc)
                # 带 extra 的调用失败（多见于上游不认 top_p 等键）：去掉全部 extra
                # 重试 1 次，而不是让整轮直接失败；仍失败才按 code 分类抛错。
                if extras and attempt == 0:
                    extras = {}
                    continue
                if code in ("AUTH", "RATE_LIMIT", "TIMEOUT", "UPSTREAM", "UNKNOWN") and (
                    attempt == 0
                ):
                    continue
                raise LLMError(code, _error_detail(code, exc)) from exc
        raise LLMError("UNKNOWN", _error_detail("UNKNOWN", last_err) if last_err else "unknown")


# extra 中禁止透传的键：由本模块/客户端独占（覆盖会导致请求结构错误或凭据泄漏）
_RESERVED_KWARGS = frozenset(
    {
        "api_key",
        "model",
        "messages",
        "tools",
        "tool_choice",
        "stream",
        "timeout",
        "base_url",
    }
)

_ANAPHORA_RE = re.compile(r"^(?:那|它|其|该|此|这)|(?:它的|那个|上述|前面|刚才)")


def _is_followup(query: str) -> bool:
    """判断是否为指代型追问（仅 Mock 侧做上下文拼接）。"""
    q = (query or "").strip()
    if not q or len(q) > 30:
        return False
    if _ANAPHORA_RE.search(q):
        return True
    return any(h in q for h in ("例外", "上述", "前面", "刚才"))


class MockLLM(BaseLLM):
    """无 key 降级：脚本化地真实调用工具，返回模板化摘要。

    额外做一层**轻量指代消解**（QD-15，仅 Mock）：若本轮是「那它的例外呢？」这类
    追问，则把上一轮用户问题拼到检索词前，避免 mock 因无 LLM 改写而必然拒答。
    """

    mode = "mock"

    def step(self, messages: list[dict]) -> LLMResponse:
        user_msgs = [m for m in messages if m.get("role") == "user"]
        last_user_idx = max(
            (i for i, m in enumerate(messages) if m.get("role") == "user"), default=-1
        )
        user_query = messages[last_user_idx]["content"] if last_user_idx >= 0 else ""
        search_query = user_query
        if len(user_msgs) >= 2 and _is_followup(user_query):
            prev = user_msgs[-2].get("content") or ""
            search_query = f"{prev} {user_query}".strip()
        turn = messages[last_user_idx:]

        tool_msgs = [m for m in turn if m.get("role") == "tool"]
        search_results: list[dict] | None = None
        got_article: dict | None = None
        for m in tool_msgs:
            data = _safe_json(m.get("content", ""))
            if data.get("tool") == "search_articles":
                search_results = data.get("results", [])
            elif data.get("tool") == "get_article" and data.get("ok"):
                got_article = data.get("article")

        # 第 1 步：检索
        if not tool_msgs:
            return LLMResponse(
                kind="tool",
                tool_calls=[
                    {
                        "id": "mock-search-1",
                        "name": "search_articles",
                        "args": {"query": search_query, "k": 5},
                    }
                ],
            )
        # 第 2 步：取首条全文
        if search_results and not got_article:
            top_no = search_results[0]["article_no"]
            return LLMResponse(
                kind="tool",
                tool_calls=[
                    {"id": "mock-get-2", "name": "get_article", "args": {"article_no": top_no}}
                ],
            )
        # 第 3 步：生成模板化摘要
        return LLMResponse(kind="final", content=_mock_answer(search_results, got_article))


def _mock_answer(search_results: list[dict] | None, got_article: dict | None) -> str:
    art: dict | None = got_article
    if art is None and search_results:
        art = search_results[0]
    if art is None:
        return "未在《民法典》中检索到与该问题直接相关的条文，无法给出有依据的回答。"
    label = art.get("article_label", "")
    ctx = art.get("context_header", "")
    snip = (art.get("snippet") or art.get("text", "")).strip()
    # 注：`（Mock 模式：…）` 这一行是 CLI/评测侧「本回答非生成式」的标记（AC-4.4），
    # 由 app/present.py 在用户界面层隐去（界面用状态条表达一次，避免重复）；
    # 「如需完整条文，请查看下方引用卡片」属于界面指引，已按 UI 规范从正文移除。
    return (
        "（Mock 模式：未接入生成模型，以下为检索到的最相关条文，非生成式作答。）\n\n"
        f"**{label}**（{ctx}）：{snip}"
    )


def _safe_json(s: str) -> dict:
    try:
        v = json.loads(s)
        return v if isinstance(v, dict) else {}
    except (json.JSONDecodeError, TypeError):
        return {}


def _classify_error(exc: Exception) -> str:
    status = getattr(exc, "status_code", None)
    name = type(exc).__name__.lower()
    text = str(exc).lower()
    if status == 401 or "auth" in text or "invalid api key" in text:
        return "AUTH"
    if status == 402 or "insufficient balance" in text or "quota" in text:
        return "BALANCE"
    if status == 429 or "rate" in text:
        return "RATE_LIMIT"
    if "timeout" in name or "timeout" in text:
        return "TIMEOUT"
    # 400/404/422 属确定性错误：重试无意义，且必须把上游原文暴露出来供定位。
    if status in (400, 404, 405, 422):
        return "BAD_REQUEST"
    if isinstance(status, int) and 500 <= status < 600:
        return "UPSTREAM"
    return "UNKNOWN"


def _error_detail(code: str, exc: Exception) -> str:
    """把上游真实原因带进错误信息（截断，不含凭据）。

    旧版只吐 ``type(exc).__name__``，400 等确定性错误在 UI 上退化为“UNKNOWN”，
    看不到上游返回的 body，导致只能盲重启。
    """
    status = getattr(exc, "status_code", None)
    body = getattr(exc, "body", None)
    if body is None:
        body = getattr(exc, "message", None) or str(exc)
    if isinstance(body, (dict, list)):
        body = json.dumps(body, ensure_ascii=False)
    detail = str(body).strip().replace("\n", " ")
    if len(detail) > 300:
        detail = detail[:300] + "…"
    prefix = f"HTTP {status} " if status else ""
    return f"DeepSeek 调用失败（{code}）: {prefix}{detail}"


def get_llm(cfg: Config | None = None) -> BaseLLM:
    cfg = cfg or get_config()
    if cfg.mock:
        return MockLLM()
    return DeepSeekLLM(cfg)
