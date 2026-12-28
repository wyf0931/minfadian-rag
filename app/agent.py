"""Agentic 编排（S3）：多步工具调用 + Grounding 闭环 + Mock 降级。

Agentic 判定：回答前至少 1 次真实工具调用，且**工具入参由 LLM 决定**（live 模式）；
支持二次取全文；最多 ``MAX_AGENT_STEPS`` 步。返回 §7.2 Answer 契约。

ADR-08 双分数分离：
- ``retrieval_score``（BM25，真实相关度）用于阈值/覆盖率判定；
- ``direct_hit``（条号直达）只表示"用户直接问了某条"，**不参与阈值判定**，也不抬分。
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from app import corpus, grounding
from app.confidence import estimate as estimate_qa_confidence
from app.config import Config, get_config, validate_backend
from app.llm import BaseLLM, LLMError, LLMResponse, get_llm
from app.numeral import cn_to_int, extract_all_article_nos
from app.tools.retrieval import dispatch_tool, search_articles

SYSTEM_PROMPT = (
    "你是《中华人民共和国民法典》条文咨询助手。严格遵守以下规则：\n"
    "1. 只能依据工具返回的条文作答，不得使用任何外部知识或臆测。\n"
    "2. 回答必须引用条文称谓（article_label，如『第五百一十条』），且只能引用工具返回过的条文。\n"
    "3. 严禁编造条号或条文原文；若工具未返回相关条文，必须明确拒答并说明『未在民法典中找到依据』。\n"
    "4. 本助手仅覆盖民法典 1260 条，不含刑法、行政法、程序法、司法解释；遇到此类问题直接说明超出范围。\n"
    "5. 【强制改写前置｜宽召回核心机制】调用 search_articles 前，你**必须**先把用户的口语表达"
    "改写为法律术语再检索：口语词要换成民法典的规范概念组合，禁止把用户原话原样当作 query。"
    "风格示例（仅供参考，不要照抄）：『被人发朋友圈造谣』→『名誉权 诽谤 侵权责任』；"
    "『买东西被人骗了』→『买卖合同 欺诈 撤销 返还价款』。其余口语请自行完成术语化。\n"
    "6. 【强制重试】若检索结果标记 no_hit / weak（或明显不相关），**必须**再次改写 query 并"
    "重新检索：可换同义法律概念，或换争点角度（如从『合同效力』转到『违约责任』）。\n"
    "7. 【检索预算】单轮最多 5 次 search_articles。预算用尽后第 6 次请求会被工具以 "
    "budget_exhausted 拒绝，此时必须立刻基于已有证据作答，不得再检索；需要条文全文用 get_article。\n"
    "8. 回答简洁、分点，不要输出与问题无关的内容。\n"
    "9. 每次最终回答的**末尾**必须附一个机器可读的引用块（正文之外，用如下围栏块；"
    "缺块或不合法视为格式不合规）：\n"
    "```citations\n"
    '{"cited_ids": [510, 1254], "status": "answered"}\n'
    "```\n"
    "其中 cited_ids 只能列出**工具实际返回过**的条号（阿拉伯数字 int，如 510 表示第五百一十条），"
    "status 取 answered；若因无依据而拒答，则写成 "
    '{"cited_ids": [], "status": "abstained"}。不得在围栏块外复述该 JSON。'
)

_MAX_CITATIONS = 8
_TOOL_CONTENT_CAP = 4000  # 单条工具结果字符上限（≈2700 token，仍低于默认 8000 预算一半）

# ---------- 宽召回预算（recall@5×5 + agentic 查询改写）----------
# 产品口径：最多 5 次宽召回（SEARCH_BUDGET）+ 1 次作答，故单轮步数上限抬到 8
# （5 次检索 + 1 次 get_article/兜底 + 1 次作答 + 1 次重写余量）。
# 说明：`app/config.py` 的 MAX_AGENT_STEPS 默认仍为 6，本模块取二者较大值作为下限，
# 便于在不改配置契约的前提下放开预算（配置调大仍然生效）。
SEARCH_BUDGET = 5
MAX_AGENT_STEPS = 8
SEARCH_BUDGET_EXHAUSTED = (
    "检索预算已用尽（单轮最多 5 次 search_articles）。请立即基于已有工具返回的证据作答，"
    "不得再发起检索；若确实缺少条文原文，用 get_article 按条号取全文。"
)

# ---------- ADR-13：结构化 cited_ids 解析（容错，绝不抛异常）----------
# 模型在正文末尾输出：
#   ```citations
#   {"cited_ids": [510, 1254], "status": "answered"}
#   ```
_CITATION_FENCE_RE = re.compile(
    r"```[ \t]*citations[ \t]*\r?\n?(.*?)```", re.DOTALL | re.IGNORECASE
)
# 解析成功后清尾：模型漏写结尾 ``` 时，残余围栏（含裸 JSON）也不能透给用户。
_CITATION_FENCE_TAIL_RE = re.compile(
    r"```[ \t]*citations[ \t]*\r?\n?.*\Z", re.DOTALL | re.IGNORECASE
)


def _coerce_article_no(item: object) -> int | None:
    """cited_ids 的单个元素 → 条号；支持 int 与字符串条号（复用 numeral 口径）。"""
    if isinstance(item, bool):  # bool 是 int 子类，必须显式排除
        return None
    if isinstance(item, int):
        return item if item > 0 else None
    if not isinstance(item, str):
        return None
    s = item.strip()
    if not s:
        return None
    nos = extract_all_article_nos(s)  # “第五百一十条”
    if nos:
        return nos[0]
    stripped = s[1:] if s.startswith("第") else s
    if stripped.endswith("条"):
        stripped = stripped[:-1]
    no = cn_to_int(stripped.strip())  # “五百一十” / “510”
    return no if no and no > 0 else None


def _parse_citation_block(body: str) -> tuple[list[int], str | None] | None:
    """解析围栏块内容；JSON 坏 / 字段类型不对 → None（整块视为无效）。"""
    try:
        data = json.loads((body or "").strip())
    except (json.JSONDecodeError, TypeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    raw = data.get("cited_ids")
    if not isinstance(raw, list):
        return None
    status = data.get("status")
    if status is not None and not isinstance(status, str):
        return None
    ids: list[int] = []
    for item in raw:
        no = _coerce_article_no(item)
        if no is None:
            return None  # 元素类型不对 → 整块作废，回落正则路径
        if no not in ids:
            ids.append(no)
    return ids, (status.strip().lower() if isinstance(status, str) else None)


def parse_declared_citations(text: str) -> tuple[list[int] | None, str | None, str]:
    """剥出模型自声明的引用集合（ADR-13）。

    返回 ``(declared_ids, declared_status, stripped_md)``。
    无围栏块 / JSON 坏 / 字段类型不对 → ``(None, None, 原文不变)``，**从不抛异常**
    （Mock 与历史输出因此逐位不变）。解析成功时把围栏块从用户可见文本里去掉。
    """
    if not text:
        return None, None, text or ""
    matches = list(_CITATION_FENCE_RE.finditer(text))
    if not matches:
        return None, None, text
    ids: list[int] | None = None
    status: str | None = None
    for m in matches:  # 多块时以最后一个可解析块为准（重写场景以最新声明为准）
        parsed = _parse_citation_block(m.group(1))
        if parsed is not None:
            ids, status = parsed
    if ids is None:
        return None, None, text
    stripped = _CITATION_FENCE_TAIL_RE.sub("", _CITATION_FENCE_RE.sub("", text))
    stripped = re.sub(r"\n{3,}", "\n\n", stripped).strip()
    return ids, status, stripped


@dataclass
class Session:
    """会话状态：跨轮保留 user/assistant 文本，工具内部消息不跨轮。"""

    history: list[dict] = field(default_factory=list)

    def reset(self) -> None:
        self.history.clear()


@dataclass
class TurnTrace:
    steps: list[dict] = field(default_factory=list)
    truncated: bool = False
    # ADR-13：模型自声明的结构化引用（未输出围栏块时为 None，不影响任何门禁）
    declared_ids: list[int] | None = None
    declared_status: str | None = None
    # 宽召回可观测：只记改写后的 query 与检索命中/分数，不记模型推理内容
    # 形如 ["search#1: hits=5 top_score=12.3", "rewrite#1: 名誉权 诽谤 侵权责任", ...]
    rewrite_log: list[str] = field(default_factory=list)
    rewrite_count: int = 0
    # 第 6 次及以后的检索请求被预算拒绝的次数（>0 表示模型撞过预算墙）
    budget_refusals: int = 0

    @property
    def count(self) -> int:
        return len(self.steps)


def _new_trace_id() -> str:
    return "t-" + uuid.uuid4().hex[:12]


# R1：阶段进度回调（UI 映射为用户友好中文文案；None = 零行为，CLI/eval/测试逐位不变）
ProgressCallback = Callable[[dict], None]
# R2：真流式增量回调（追加语义；只接收最终回答的 content 片段）
DeltaCallback = Callable[[str], None]


def _emit_progress(on_progress: ProgressCallback | None, phase: str, **fields: Any) -> None:
    """发送一个阶段事件。``on_progress=None`` 时什么都不做；回调异常绝不打断问答。

    事件只带**用户可理解**的语义字段（如 ``count`` = 第几次检索），不放 query / 分数 /
    工具原始入参，避免阶段文案泄漏内部符号。
    """
    if on_progress is None:
        return
    event: dict = {"phase": phase}
    event.update({k: v for k, v in fields.items() if v is not None})
    try:
        on_progress(event)
    except Exception:  # noqa: BLE001 - 进度展示失败不影响回答
        pass


def _llm_step(
    llm: BaseLLM, messages: list[dict], on_delta: DeltaCallback | None
) -> LLMResponse:
    """单步 LLM 调用：``on_delta`` 非空且模型实现 ``step_stream`` 时走真流式。

    既有假模型（测试里的 FakeLLM）只实现 ``step``，因此默认路径与引入流式前逐位一致。
    """
    stream_step = getattr(llm, "step_stream", None)
    if on_delta is not None and callable(stream_step):
        return stream_step(messages, on_delta=on_delta)
    return llm.step(messages)


def _truncate(content: str) -> tuple[str, bool]:
    if len(content) <= _TOOL_CONTENT_CAP:
        return content, False
    return content[:_TOOL_CONTENT_CAP] + "…(已截断)", True


def _estimate_tokens(text: str) -> int:
    """粗略 token 估算：中文约 1 token / 1.5 字，英文/数字按字符近似。"""
    if not text:
        return 0
    return max(1, int(len(text) / 1.5) + 1)


def _tool_call_ids(msg: dict) -> set[str]:
    """assistant 消息声明的 tool_call id 集合（其他角色或未带 tool_calls 时为空）。"""
    ids: set[str] = set()
    for tc in msg.get("tool_calls") or []:
        call_id = tc.get("id")
        if isinstance(call_id, str) and call_id:
            ids.add(call_id)
    return ids


def _repair_tool_pairing(messages: list[dict]) -> list[dict]:
    """裁剪后修复 assistant(tool_calls) ↔ tool 配对，保证满足上游消息协议。

    从尾部裁剪可能把带 tool_calls 的 assistant 消息裁掉、留下孤儿 tool 消息，
    上游会直接 400（`Messages with role 'tool' must be a response to a preceding
    message with 'tool_calls'`）。这里做最小修复：

    - 丢弃找不到前序 assistant 声明其 tool_call_id 的孤儿 tool 消息；
    - 丢弃完全没有 tool 响应的 assistant tool_calls 消息（避免反向孤立）；
    - 同一 assistant 的多个 tool_calls 只保留部分响应时，保留合法前缀。

    messages[0]（system）始终保留在首位；不修改任何消息内容。
    """
    if not messages:
        return messages
    out: list[dict] = [messages[0]]
    n = len(messages)
    i = 1
    while i < n:
        msg = messages[i]
        role = msg.get("role")
        ids = _tool_call_ids(msg) if role == "assistant" else set()
        if ids:
            replies: list[dict] = []
            j = i + 1
            while j < n and messages[j].get("role") == "tool":
                if messages[j].get("tool_call_id") in ids:
                    replies.append(messages[j])
                j += 1
            if replies:
                out.append(msg)
                out.extend(replies)
            i = j
            continue
        if role == "tool":
            # 孤儿：没有前序 assistant 声明该 tool_call_id
            i += 1
            continue
        out.append(msg)
        i += 1
    return out


def _enforce_budget(messages: list[dict], max_tokens: int, trace: TurnTrace) -> list[dict]:
    """单轮 prompt 预算（QD-08 / AC-3.7）：超限则从最旧消息起裁剪并标记 truncated。

    保留 system + 最近消息（优先保留本轮工具结果）；单条仍超限时截断其内容。
    裁剪后按消息协议修复 assistant(tool_calls) ↔ tool 配对，避免上游 400 降级。
    """
    if not max_tokens or max_tokens <= 0:
        return messages
    total = sum(_estimate_tokens(m.get("content") or "") for m in messages)
    if total <= max_tokens:
        return messages
    trace.truncated = True
    head = messages[0]
    used = _estimate_tokens(head.get("content") or "")
    kept: list[dict] = []
    for m in reversed(messages[1:]):
        cost = _estimate_tokens(m.get("content") or "")
        if used + cost <= max_tokens:
            kept.append(m)
            used += cost
            continue
        if not kept:
            allowed_tokens = max(1, max_tokens - used)
            content = m.get("content") or ""
            chars = max(1, int(allowed_tokens * 1.5))
            kept.append({**m, "content": content[:chars] + "…(已截断)"})
        break
    # 裁剪以「整条」为粒度，可能切断 assistant(tool_calls) 与其 tool 响应的配对
    return _repair_tool_pairing([head] + list(reversed(kept)))


def _norm_query(q: str) -> str:
    """query 归一化：只用于判定“是否改写”，不参与检索。"""
    return re.sub(r"[\s，。、；：:！？!?]", "", (q or "").lower())


def _log_search(
    trace: TurnTrace,
    *,
    n: int,
    query: str,
    hits: int,
    top_score: float,
    refused: bool,
    prev_query: str,
) -> str:
    """记录 `search#n` 与 `rewrite#k`，返回新的 prev_query。

    可回放口径：只写 query 与命中/分数，**不写模型推理内容**。
    """
    if refused:
        trace.rewrite_log.append(f"search#{n}: refused budget_exhausted")
        return prev_query
    # 改写发生在检索之前，日志顺序也如此（便于回放时对齐"先改写后检索"）
    if _norm_query(query) != _norm_query(prev_query):
        trace.rewrite_count += 1
        trace.rewrite_log.append(f"rewrite#{trace.rewrite_count}: {query}")
    trace.rewrite_log.append(f"search#{n}: hits={hits} top_score={round(float(top_score), 4)}")
    return query


def _search_hint(
    tool_name: str, result: dict, *, budget_refusal: bool, remaining: int
) -> str | None:
    """给模型的下一步指令（追加在 tool 消息文本后），驱动“改写→重试”闭环。"""
    if tool_name != "search_articles":
        return None
    if budget_refusal:
        return SEARCH_BUDGET_EXHAUSTED
    if not result.get("ok"):
        return None
    meta = result.get("retrieval") or {}
    if remaining <= 0:
        return SEARCH_BUDGET_EXHAUSTED
    if meta.get("no_hit") or meta.get("weak"):
        return (
            "no_hit/weak：证据不足，必须把问题改写为法律术语后重试"
            f"（剩余 {remaining} 次检索预算）。"
        )
    return None


def _evidence_add(evidence: dict, r: dict, source: str) -> None:
    no = r.get("article_no")
    if not isinstance(no, int):
        return
    prev = evidence.get(no)
    score = float(r.get("score", 0.0))
    snippet = r.get("snippet") or r.get("text") or ""
    direct_hit = bool(r.get("direct_hit"))
    coverage = r.get("coverage")
    if prev is None or (direct_hit and not prev.get("direct_hit")) or score > prev.get("score", -1):
        evidence[no] = {
            "article_no": no,
            "article_label": r.get("article_label", f"第{no}条"),
            "context_header": r.get("context_header", ""),
            "snippet": snippet,
            "source_ref": r.get("source_ref", ""),
            "score": score,
            "direct_hit": direct_hit,
            "coverage": coverage,
            "_source": source,
        }


def _build_citations(
    answer_md: str, evidence: dict, declared_ids: list[int] | None = None
) -> list[dict]:
    """引用只来自回答实际提到的条文（∩ 本轮证据），避免堆砌无关检索结果。

    ADR-13：模型显式声明的 ``declared_ids`` 若至少有 1 条落在本轮证据里，则按
    **声明顺序** 生成 citations（去重，上限 ``_MAX_CITATIONS``）；否则完全回落到
    正文正则路径（与引入该参数前逐位等价）。
    """
    refs: list[int] = []
    for no in declared_ids or []:
        if no in evidence and no not in refs:
            refs.append(no)
    if not refs:
        for no in extract_all_article_nos(answer_md):
            if no in evidence and no not in refs:
                refs.append(no)
    if refs:
        items = [evidence[n] for n in refs]
    else:
        items = sorted(
            evidence.values(),
            key=lambda e: (bool(e.get("direct_hit")), e.get("score", 0.0)),
            reverse=True,
        )[:1]
    out = []
    for e in items[:_MAX_CITATIONS]:
        out.append(
            {
                "article_no": e["article_no"],
                "article_label": e["article_label"],
                "context_header": e["context_header"],
                "snippet": e["snippet"][:200],
                "source_ref": e["source_ref"],
                "granularity": "article",
            }
        )
    return out


def _citation_score(scores: dict[int, float] | None, article_no: object) -> float | None:
    """引用卡片用：按条号取本轮检索支持度（取不到就是 None，不编造）。"""
    if not isinstance(scores, dict) or not isinstance(article_no, int):
        return None
    return scores.get(article_no)


def _answer_dict(
    *,
    trace_id: str,
    mode: str,
    refused: bool,
    answer_md: str,
    citations: list[dict],
    steps: int,
    error: dict | None = None,
    confidence: str = "high",
    declared_ids: list[int] | None = None,
    declared_status: str | None = None,
    # 内部质检（启发式，见 app/confidence.py）所需的既有信号；默认值保持旧行为
    weak: bool = False,
    no_hit: bool = False,
    direct_hit: bool = False,
    top_score: float = 0.0,
    coverage: float | None = None,
    evidence_count: int = 0,
    scores: dict[int, float] | None = None,
) -> dict:
    final_citations = citations if not refused else []
    # 仅新增字段，不改 confidence（"high"/"low"）语义与任何门禁判定
    qa_confidence = estimate_qa_confidence(
        refused=refused,
        weak=weak,
        no_hit=no_hit,
        direct_hit=direct_hit,
        top_score=top_score,
        coverage=coverage,
        citations=final_citations,
        evidence_count=evidence_count,
        declared_ids=declared_ids,
        text_lookup=corpus.article_text,
    )
    citation_meta = [
        {
            "article_no": c.get("article_no"),
            "rank": rank,
            "score": _citation_score(scores, c.get("article_no")),
        }
        for rank, c in enumerate(final_citations, start=1)
    ]
    return {
        "trace_id": trace_id,
        "mode": mode,
        "refused": refused,
        "answer_md": answer_md,
        "citations": final_citations,
        "steps": steps,
        "disclaimer": True,
        "confidence": confidence,
        "error": error,
        # ADR-13：模型自声明引用（仅记账/评测统计，不作门禁）
        "declared_ids": declared_ids,
        "declared_status": declared_status,
        # 内部质检分（启发式估算，非校准概率；见 app/confidence.py）
        "qa_confidence": qa_confidence,
        # 引用卡片的召回排名/支持度（与 citations 等长；不改 citations 元素字段）
        "citation_meta": citation_meta,
    }


def run_turn(
    query: str,
    *,
    session: Session | None = None,
    cfg: Config | None = None,
    llm: BaseLLM | None = None,
    on_progress: ProgressCallback | None = None,
    on_delta: DeltaCallback | None = None,
) -> tuple[dict, TurnTrace]:
    """执行一轮问答，返回 (Answer dict, TurnTrace)。

    ``on_progress``：阶段事件回调（可选，默认 None = 零行为）；事件形如
    ``{"phase": "search", "count": 2}``，阶段取值见 ``app.present.PROGRESS_TEXTS``。

    ``on_delta``：最终回答的 token 流式回调（可选，默认 None = 完全不流式）。
    工具调用步骤不会产生任何 delta；流式失败时自动回退非流式，不向调用方抛错。
    """
    cfg = cfg or get_config()
    validate_backend(cfg)  # QD-09：不支持的检索后端在首次调用即显式报错
    session = session or Session()
    llm = llm or get_llm(cfg)
    trace_id = _new_trace_id()
    trace = TurnTrace()
    _emit_progress(on_progress, "start")

    # 无上文时的指代式追问：请用户补充完整问题（ADR-10 §边界）
    if not session.history and grounding.detect_dangling_reference(query):
        answer_md = (
            "**需要更多信息才能回答。**\n\n"
            "原因：这个问题用『它/那/上述』等指代上文，而当前会话没有上文。"
            "请把问题补充完整（例如说明是哪一份合同、哪一条条文、哪一件事），"
            "我再按《民法典》条文回答。"
        ) + grounding.disclaimer_text()
        session.history.append({"role": "user", "content": query})
        session.history.append({"role": "assistant", "content": answer_md})
        return (
            _answer_dict(
                trace_id=trace_id,
                mode=llm.mode,
                refused=True,
                answer_md=answer_md,
                citations=[],
                steps=0,
            ),
            trace,
        )

    # 域外问题：管辖域判定直接拒答（仍记录 steps=0）
    scope = grounding.detect_scope(query)
    if scope.out:
        related: list[dict] = []
        if scope.mixed:
            # QD-27：混合域（民事锚点 + 报警/刑事/行政）先检索民事参考条文，
            # 再以结构化拒答说明"程序/刑事部分超范围"。
            res = search_articles(query, k=3, cfg=cfg)
            related = res.get("results", []) if res.get("ok") else []
            trace.steps.append(
                {
                    "step": 1,
                    "tool": "search_articles",
                    "args": {"query": query, "k": 3},
                    "ok": bool(res.get("ok")),
                    "error": res.get("error"),
                    "elapsed_ms": res.get("elapsed_ms", 0),
                    "hits": [r.get("article_no") for r in related],
                    "top_score": max((r.get("score", 0.0) for r in related), default=0.0),
                    "direct_hit": False,
                }
            )
        if scope.mixed:
            _emit_progress(on_progress, "search", count=1)
        answer_md = grounding.build_refusal(scope.reason, related=related)
        session.history.append({"role": "user", "content": query})
        session.history.append({"role": "assistant", "content": answer_md})
        return (
            _answer_dict(
                trace_id=trace_id,
                mode=llm.mode,
                refused=True,
                answer_md=answer_md,
                citations=[],
                steps=trace.count,
                confidence="high",
            ),
            trace,
        )

    messages: list[dict] = [{"role": "system", "content": SYSTEM_PROMPT}]
    messages.extend(session.history)
    messages.append({"role": "user", "content": query})

    evidence: dict[int, dict] = {}
    # 宽召回状态：已消耗的检索次数、上一次检索 query（用于判定是否发生改写）
    search_calls = 0
    prev_search_query = query
    # 配置里的 MAX_AGENT_STEPS 与本模块预算取较大值（不改 config 契约）
    step_limit = max(int(cfg.max_agent_steps or 0), MAX_AGENT_STEPS)
    structure_nodes: list[dict] = []
    retrieval_score = 0.0  # 融合检索分（ADR-09）
    direct_hit = False
    top_coverage: float | None = None
    retrieval_meta: dict = {}
    tool_error: dict | None = None
    answer_md = ""
    degrade_error: dict | None = None

    for step in range(1, step_limit + 1):
        messages = _enforce_budget(messages, cfg.max_input_tokens, trace)
        _emit_progress(on_progress, "thinking")
        try:
            resp = _llm_step(llm, messages, on_delta)
        except LLMError as exc:
            # 上游故障：降级为检索结果直出
            degrade_error = {"code": exc.code, "message": exc.message}
            _emit_progress(on_progress, "degraded")
            answer_md = _degraded_answer(evidence, exc)
            break
        if resp.stream_fallback:
            # 流式中途失败 → 已回退非流式，界面提示「正在重新组织回答」（不抛错）
            _emit_progress(on_progress, "retry")

        if resp.kind == "tool" and resp.tool_calls:
            assistant_msg: dict = {
                "role": "assistant",
                "content": resp.content or "",
                "tool_calls": [
                    {
                        "id": tc["id"],
                        "type": "function",
                        "function": {
                            "name": tc["name"],
                            "arguments": json.dumps(tc["args"], ensure_ascii=False),
                        },
                    }
                    for tc in resp.tool_calls
                ],
            }
            messages.append(assistant_msg)
            for tc in resp.tool_calls:
                budget_refusal = False
                if tc["name"] == "search_articles" and search_calls >= SEARCH_BUDGET:
                    # 预算硬拒绝：不静默裁剪历史，而是给模型一条显式工具错误 + 作答指令
                    budget_refusal = True
                    trace.budget_refusals += 1
                    result = {
                        "ok": False,
                        "error": {
                            "code": "search_budget_exhausted",
                            "message": SEARCH_BUDGET_EXHAUSTED,
                        },
                        "results": [],
                        "elapsed_ms": 0,
                    }
                else:
                    result = dispatch_tool(tc["name"], tc["args"], cfg=cfg)
                    if tc["name"] == "search_articles":
                        search_calls += 1
                if (
                    not budget_refusal
                    and not result.get("ok")
                    and result.get("error")
                    and tool_error is None
                ):
                    tool_error = result["error"]
                if tc["name"] == "search_articles" and result.get("ok"):
                    results = result.get("results", [])
                    meta = result.get("retrieval") or {}
                    # P0 修复（GRAPH_DECISION §4.3）：键名是 scoring.py 输出的
                    # ``top_score``（旧代码读 ``top_final`` → 恒 0.0 → 条件恒真 →
                    # retrieval_meta 每次被覆盖，“取最优一次检索”退化为“取最后一次”）。
                    if meta and (
                        not retrieval_meta
                        or float(meta.get("top_score") or 0.0)
                        >= float(retrieval_meta.get("top_score") or 0.0)
                    ):
                        retrieval_meta = meta
                    for r in results:
                        _evidence_add(evidence, r, "search")
                        if r.get("direct_hit"):
                            direct_hit = True
                        else:
                            retrieval_score = max(retrieval_score, float(r.get("score", 0.0)))
                    if results:
                        cov = results[0].get("coverage")
                        if cov is not None:
                            top_coverage = max(top_coverage or 0.0, float(cov))
                elif tc["name"] == "get_article" and result.get("ok"):
                    art = result.get("article", {})
                    _evidence_add(
                        evidence,
                        {
                            "article_no": art.get("article_no"),
                            "article_label": art.get("article_label"),
                            "context_header": art.get("context_header"),
                            "snippet": (art.get("text") or "")[:200],
                            "source_ref": f"articles.jsonl#{art.get('article_no')}",
                            # 取全文是显式证据，但不抬 BM25 分、也不算条号直达
                            "score": 0.0,
                            "direct_hit": False,
                        },
                        "get_article",
                    )
                elif tc["name"] == "list_structure" and result.get("ok"):
                    structure_nodes = result.get("nodes", [])

                if tc["name"] == "search_articles":
                    hits = result.get("results") or []
                    prev_search_query = _log_search(
                        trace,
                        n=search_calls + 1 if budget_refusal else search_calls,
                        query=str((tc.get("args") or {}).get("query", "")),
                        hits=len(hits),
                        top_score=max(
                            (float(r.get("score", 0.0) or 0.0) for r in hits), default=0.0
                        ),
                        refused=budget_refusal,
                        prev_query=prev_search_query,
                    )
                payload = json.dumps(result, ensure_ascii=False)
                content, trunc = _truncate(payload)
                hint = _search_hint(
                    tc["name"],
                    result,
                    budget_refusal=budget_refusal,
                    remaining=max(0, SEARCH_BUDGET - search_calls),
                )
                if hint:
                    # 提示追加在截断之后，确保模型总能看到下一步指令（短且固定）
                    content = content + "\n\n" + hint
                trace.truncated = trace.truncated or trunc
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc["id"],
                        "name": tc["name"],
                        "content": content,
                    }
                )
                trace.steps.append(
                    {
                        "step": step,
                        "tool": tc["name"],
                        "args": tc["args"],
                        "ok": bool(result.get("ok")),
                        "error": result.get("error"),
                        "elapsed_ms": result.get("elapsed_ms", 0),
                        "hits": [r.get("article_no") for r in result.get("results", [])]
                        if tc["name"] == "search_articles"
                        else (
                            [result.get("article", {}).get("article_no")]
                            if tc["name"] == "get_article" and result.get("ok")
                            else None
                        ),
                        "top_score": retrieval_score,
                        "direct_hit": direct_hit,
                    }
                )
                if tc["name"] == "search_articles":
                    _emit_progress(on_progress, "search", count=search_calls)
                elif tc["name"] == "get_article":
                    _emit_progress(on_progress, "article")
                elif tc["name"] == "list_structure":
                    _emit_progress(on_progress, "structure")
            continue

        # final
        answer_md = resp.content or ""
        break
    else:
        # 用尽步数仍未收敛：基于已有证据作答，不得编造
        answer_md = _steps_exhausted_answer(evidence)

    # ADR-13：剥出模型自声明的引用集合（无围栏块 → declared_ids=None，逐位不变）
    declared_ids, declared_status, answer_md = parse_declared_citations(answer_md)
    trace.declared_ids = declared_ids
    trace.declared_status = declared_status

    citations = _build_citations(answer_md, evidence, declared_ids)
    allowed = set(evidence.keys())
    retrieved_any = bool(evidence) or bool(structure_nodes)
    no_hit = bool(retrieval_meta.get("no_hit")) and not direct_hit
    weak = bool(retrieval_meta.get("weak")) and not direct_hit
    confidence = "low" if weak else "high"

    # ADR-10 低置信作答：弱证据不硬拒答，输出 top-3 可能相关条文 + 明确提示。
    # F-03：低置信标记由 UI 状态条统一表达（单条一次），正文不再叠加「低置信度」前缀。
    if weak and evidence:
        top3 = _top_evidence_citations(evidence, 3)
        if not citations or _is_refusal_text(answer_md):
            answer_md = _low_confidence_answer(evidence)
            citations = top3
        else:
            seen = {c["article_no"] for c in top3}
            citations = top3 + [c for c in citations if c["article_no"] not in seen]
        citations = citations[:5]

    def _check(md: str, cits: list[dict]):
        return grounding.validate(
            md,
            cits,
            allowed,
            retrieved_any,
            retrieval_score,
            query=query,
            refuse_threshold=cfg.refuse_threshold,
            direct_hit=direct_hit,
            coverage=top_coverage,
            min_coverage=cfg.min_relevance_coverage,
            tool_error=tool_error,
            no_hit=no_hit,
            weak=weak,
            confidence=confidence,
            mixed_note=scope.mixed_note,
            declared_ids=declared_ids,  # ADR-13：新增一路证据，不改主判据
        )

    _emit_progress(on_progress, "validate")
    verdict = _check(answer_md, citations)

    # 一次自动重写（仅当非 G-02 拒答时）
    if not verdict.pass_ and not verdict.refused and verdict.violations:
        try:
            rewrite_msgs = list(messages) + [
                {"role": "user", "content": grounding.rebuild_instruction(verdict.violations)}
            ]
            _emit_progress(on_progress, "rewrite")
            resp2 = _llm_step(llm, rewrite_msgs, on_delta)
            if resp2.stream_fallback:
                _emit_progress(on_progress, "retry")
            if resp2.kind == "final" and resp2.content:
                # 重写输出同样走一次解析（新声明覆盖旧声明）
                declared_ids, declared_status, answer_md = parse_declared_citations(resp2.content)
                trace.declared_ids = declared_ids
                trace.declared_status = declared_status
                citations = _build_citations(answer_md, evidence, declared_ids)
                _emit_progress(on_progress, "validate")
                verdict = _check(answer_md, citations)
        except LLMError:
            pass

    # 记录本轮上下文（仅文本，控 token）
    session.history.append({"role": "user", "content": query})
    session.history.append({"role": "assistant", "content": verdict.final_md})

    # 未经通过（含可恢复但重写未成功）一律视为拒答，final_md 已是安全模板
    final_refused = not verdict.pass_
    error = degrade_error
    if error is None and final_refused and not evidence and tool_error:
        error = tool_error  # QD-12：索引缺失/后端未实现等错误要透出，不伪装成"未检索到"
    return (
        _answer_dict(
            trace_id=trace_id,
            mode=llm.mode,
            refused=final_refused,
            answer_md=verdict.final_md,
            citations=citations,
            steps=trace.count,
            error=error,
            confidence=verdict.confidence if not final_refused else "high",
            declared_ids=declared_ids,
            declared_status=declared_status,
            # 内部质检信号（仅展示，不参与任何门禁）
            weak=weak,
            no_hit=no_hit,
            direct_hit=direct_hit,
            top_score=retrieval_score,
            coverage=top_coverage,
            evidence_count=len(evidence),
            scores={no: float(e.get("score", 0.0)) for no, e in evidence.items()},
        ),
        trace,
    )


def _is_refusal_text(md: str) -> bool:
    return any(
        w in (md or "")
        for w in ("无法依据", "未在民法典", "未找到", "无法回答", "未检索到", "无法确定")
    )


def _top_evidence_citations(evidence: dict, n: int = 3) -> list[dict]:
    items = sorted(evidence.values(), key=lambda e: e.get("score", 0.0), reverse=True)[:n]
    out: list[dict] = []
    for e in items:
        out.append(
            {
                "article_no": e["article_no"],
                "article_label": e["article_label"],
                "context_header": e["context_header"],
                "snippet": (e.get("snippet") or "")[:200],
                "source_ref": e.get("source_ref", ""),
                "granularity": "article",
            }
        )
    return out


def _low_confidence_answer(evidence: dict) -> str:
    """低置信作答模板（F-03：不再重复「低置信度」，状态由 UI 状态条统一给出）。"""
    items = sorted(evidence.values(), key=lambda e: e.get("score", 0.0), reverse=True)[:3]
    lines = [
        "**以下条文可能相关（供参考，未作为结论依据）：**",
    ]
    for e in items:
        lines.append(
            f"- **{e['article_label']}**（{e['context_header']}）："
            f"{(e.get('snippet') or '').strip()[:160]}"
        )
    lines.append("")
    lines.append("请补充更具体的民事纠纷事实（合同、租赁、婚姻、继承、侵权等）以便更准确检索。")
    return "\n".join(lines)


def _degraded_answer(evidence: dict, exc: LLMError) -> str:
    if not evidence:
        return "生成模型暂不可用，且本轮未检索到可依据的条文。请稍后重试。"
    lines = [f"（生成模型暂不可用：{exc.code}。以下为检索结果直出，未经模型整理。）\n"]
    for e in sorted(evidence.values(), key=lambda x: x.get("score", 0), reverse=True)[:3]:
        lines.append(f"**{e['article_label']}**（{e['context_header']}）：{e['snippet'].strip()}")
    return "\n\n".join(lines)


def _steps_exhausted_answer(evidence: dict) -> str:
    if not evidence:
        return "已达最大检索步数仍未找到可靠依据，无法回答该问题。"
    labels = "、".join(e["article_label"] for e in list(evidence.values())[:3])
    return (
        f"已检索到相关条文（{labels} 等），但未能在限定步数内确定完整结论，"
        "以下条文供参考，请结合具体事实判断。"
    )


def answer_query(query: str, *, session: Session | None = None, cfg: Config | None = None) -> dict:
    """便捷入口：返回 Answer dict（丢弃 trace）。"""
    ans, _ = run_turn(query, session=session, cfg=cfg)
    return ans
