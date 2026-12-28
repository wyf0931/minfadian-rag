"""回答的展示层纯函数（**不 import chainlit**，便于单测）。

分层原则（UX_AUDIT.md §5.1）：**答案先行、证据紧随、诊断沉底**。

- 用户层（``debug=False``，默认）：正文 + 引用卡 + 一句免责；不含 trace / 文件名 /
  召回排名 / 支持度 / 权重 / coverage / basis / calibrated / 工具名。
- 诊断层（``debug=True``）：额外输出数值质检分、权重明细、卡片溯源信息（trace 等），
  仅由 ``UI_DEBUG=1`` 或会话内 ``/debug`` 开启。

对外函数：
1. ``answer_view``：Answer dict → ``{content, elements, actions}``
   （元素顺序固定：降权卡 → 引用卡 → 诊断明细；正文顺序：状态条 → 正文 → 可信度 → 免责）。
2. ``status_line``：生成失败 / 低置信 / Mock 合并成**唯一一条**状态条（UI_SPEC §2.4 +
   DEC-U05：内容状态优先于系统状态，Mock 与低置信同时成立时追加「 · 演示模式」后缀）。
3. ``trust_line``：三档可信度文案行（UI_SPEC §2.5）。
4. ``citation_cards``：引用卡 / 降权卡描述（UI_SPEC §2.3 / §2.7）。
5. ``qa_detail`` / ``confidence_footer``：诊断层明细（默认不渲染）。
6. ``action_specs`` / ``followups``：反馈与追问 Action（UI_SPEC §2.8）。
7. ``find_internal_symbols``：回归护栏用的「内部符号」正则（单一事实源）。
8. ``STARTERS`` / ``debug_banner_md`` / ``disclaimer_line``：首屏与免责文案（纯函数，可单测）。

诚实性约定：
- 卡片**不编造分数**：没有 score 就只显示召回排名（且仅在诊断层显示）。
- ``FOOTER_NOTE`` 的长注**只进诊断层**，用户层不出现（F-02）。
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

TextLookup = Callable[[int], str | None]
MetaLookup = Callable[[int], dict | None]

# 卡片正文上限（条文全文通常 < 1000 字；超长截断以防元素体积失控）
CARD_MAX_CHARS = 2000

_BAND_ICON = {"high": "🟢", "medium": "🟡", "low": "🔴"}

# 三档可信度（DEC-U01 / UI_SPEC §2.5）：只给文字档位，不给分数
TRUST_LABELS = {
    "high": "证据充分",
    "medium": "可能有相关条文",
    "low": "没有找到依据",
}
# 色点字符本身就是语义载体（不只靠颜色）：high / medium 实心 ●，low 空心 ○
TRUST_ICONS = {"high": "●", "medium": "●", "low": "○"}
# 三档 → 前端 `data-tier` 取值（custom.js 按文案匹配，取值由本表定义）
TRUST_TIERS = {"high": "high", "medium": "weak", "low": "no_hit"}
TRUST_PREFIX = "可信度："

# 状态条（UI_SPEC §2.4 定稿文案）：互斥优先级 error > low > mock
# DEC-U05：内容状态（低置信）优先于系统状态（演示模式），避免「Mock 环境永远只说演示模式」
# 导致低置信提示在演示环境不可见。两者同时成立时仍只渲染**一条**（见 ``status_line``）。
STATUS_TEXTS: dict[str, tuple[str, str]] = {
    "error": ("生成失败", "已改为直接展示检索到的条文，请人工判断。"),
    "mock": ("演示模式", "回答为条文摘要模板，仅供演示。"),
    "low": ("未找到直接依据", "以下为可能相关的法条，请人工判断。"),
}
# 标题与说明的统一分隔符（UI_SPEC §2.4 + 首屏演示横幅同节奏）
STATUS_SEP = " · "
# Mock 后缀（低置信 + Mock 同条状态条的尾部标记；文字取 STATUS_TEXTS 单一来源）
MOCK_SUFFIX = STATUS_TEXTS["mock"][0]

# 引用卡标题前缀（UI_SPEC §2.3 / §2.7 —— custom.js 的稳定打标 hook）
CARD_PREFIX_SOURCE = "依据 · "
CARD_PREFIX_RELATED = "可能相关 · "
DEBUG_CARD_NAME = "⚙ 诊断 · 质检明细"

# 诚实标注：启发式估算，非校准概率；历史 L1 抽样仅作参考基线
# ⚠️ 仅诊断层输出（用户层不出现任何数值/口径说明）
FOOTER_NOTE = (
    "启发式估算，非校准概率（basis=heuristic_v1 / calibrated=False）；"
    "项目历史 L1 端到端正确率抽样 0.7778（n=9，ADVISORY）仅作参考基线。"
)

# 单条回答唯一的免责声明（F-02 / UI_SPEC §2.6 定稿 31 字）。
# 与 ``grounding.disclaimer_text()`` 同源同事实（不构成法律意见 / 效力未核验）；
# 用户层只渲染这一行斜体，长文版仅作判定/留档口径。
DISCLAIMER_TEMPLATE = "AI 依据《民法典》条文生成，不构成法律意见；条文效力未核验。"
DEFAULT_PROMULGATED_AT = "2020-05-28"

# 首屏示例问题（F-07 / UI_SPEC §2.1 定稿文案）：(label, message)。
# Chainlit Starter 用它们渲染 `#starters`。
STARTERS: tuple[tuple[str, str], ...] = (
    ("房东不退押金怎么办", "租房到期后房东不退押金，民法典有什么规定？"),
    ("夫妻一方借的钱要一起还吗", "夫妻一方借的钱，另一方需要一起还吗？"),
    ("老人去世后房子怎么分", "老人去世后没有遗嘱，房子怎么分？"),
    ("被邻居的狗咬了能要求赔偿吗", "被邻居家的狗咬伤了，可以要求赔偿吗？"),
)

# R1：RAG 阶段 loading 文案（单一事实源）。
# 约束（与用户层同口径）：**不含**工具名 / 文件名 / 分数 / 支持度 / 步数 / 内部符号；
# 末尾省略号由 UI 逐拍追加（纯文本动效，不新增 DOM/CSS 依赖）。
PROGRESS_TEXTS: dict[str, str] = {
    "start": "⏳ 正在理解你的问题",
    "thinking": "⏳ 正在组织回答",
    "search": "⏳ 正在检索《民法典》相关条文",
    "search_more": "⏳ 正在继续检索、比对相关条文",
    "article": "⏳ 正在核对条文原文",
    "structure": "⏳ 正在查阅《民法典》目录",
    "validate": "⏳ 正在核对条文原文与引用",
    "rewrite": "⏳ 正在重新组织回答",
    "retry": "⏳ 正在重新组织回答",
    "degraded": "⏳ 生成模型暂不可用，正在改用检索结果",
}

# 引用围栏块关键字（与 app.agent 的 ```citations 同口径）
CITATION_FENCE_WORD = "citations"

# 内部符号护栏（UX_AUDIT.md §7.3-2，非 debug 输出必须命中 0）
INTERNAL_SYMBOL_PATTERN = r"trace:|\.jsonl|calibrated|basis=|coverage=|支持度 \d|search_articles|get_article|\d+\s*/\s*100"
_INTERNAL_SYMBOL_RE = re.compile(INTERNAL_SYMBOL_PATTERN)

# 用户层需要隐去的「机器对机器」标记（CLI / 评测口径不动，只在界面层去噪）
# 1) MockLLM 正文首行的非生成式标记（AC-4.4）——界面改用状态条表达一次；
# 2) 旧的卡片指引句（UI_SPEC §2.2-3 明确不在正文出现）。
_UI_NOISE_LINE_RE = re.compile(r"^（Mock 模式：[^）]*）\s*", re.MULTILINE)
_UI_NOISE_TEXT = ("如需完整条文，请查看下方引用卡片。",)


# --------------------------------------------------------------------------- #
# 小工具
# --------------------------------------------------------------------------- #
def _score_for(scores: Any, article_no: Any) -> float | None:
    """从 ``{article_no: score}`` 映射里取支持度；取不到就是 ``None``（不编造）。"""
    if not isinstance(scores, dict):
        return None
    if article_no in scores:
        val = scores[article_no]
    elif str(article_no) in scores:
        val = scores[str(article_no)]
    else:
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _truncate(text: str, limit: int) -> str:
    text = (text or "").strip()
    if limit > 0 and len(text) > limit:
        return text[:limit].rstrip() + "…（已截断）"
    return text


def progress_text(event: dict | None) -> str:
    """进度事件 → 用户可见阶段文案；未知事件返回空串（UI 据此忽略）。

    ``search`` 事件带 ``count``（第几次检索）：首次「正在检索…」，之后「正在继续检索…」，
    只表达节奏，不暴露检索次数等内部口径。
    """
    if not isinstance(event, dict):
        return ""
    phase = str(event.get("phase") or "")
    if phase == "search":
        try:
            count = int(event.get("count") or 1)
        except (TypeError, ValueError):
            count = 1
        return PROGRESS_TEXTS["search"] if count <= 1 else PROGRESS_TEXTS["search_more"]
    return PROGRESS_TEXTS.get(phase, "")


def find_internal_symbols(text: str) -> list[str]:
    """返回命中的内部符号列表（空列表 = 干净）。测试与 QA 共用同一口径。"""
    if not text:
        return []
    return sorted({m.group(0) for m in _INTERNAL_SYMBOL_RE.finditer(text)})


def disclaimer_line(promulgated_at: str | None = None) -> str:
    """单条回答用户可见的唯一免责句（≤ 一行）。"""
    year = (promulgated_at or DEFAULT_PROMULGATED_AT)[:4]
    return DISCLAIMER_TEMPLATE.format(year=year)


def debug_from_env(raw: str | None) -> bool:
    """``UI_DEBUG`` 解析（默认关闭）：1/true/yes/on 才算开启。"""
    return str(raw or "").strip().lower() in {"1", "true", "yes", "on"}


# --------------------------------------------------------------------------- #
# 三档可信度 + 单条状态
# --------------------------------------------------------------------------- #
def _qa_of(answer: Any) -> dict:
    if not isinstance(answer, dict):
        return {}
    qc = answer.get("qa_confidence")
    if isinstance(qc, dict):
        return qc
    return answer if "band" in answer else {}


def trust_band(qa: Any = None, *, refused: bool = False, has_citations: bool = False) -> str:
    """``qa_confidence.band`` + ``refused`` → 三档之一（high / medium / low）。

    - 拒答 → ``low``（不给「高置信的拒答」）
    - low 但有引用（弱证据作答）→ 按「可能有相关条文」呈现 = ``medium`` 档文案
    """
    if refused:
        return "low"
    qc = _qa_of(qa)
    band = str(qc.get("band") or "")
    if band == "high":
        return "high"
    if band == "medium":
        return "medium"
    if band == "low":
        return "medium" if has_citations else "low"
    return "low"


def trust_label(qa: Any = None, *, refused: bool = False, has_citations: bool = False) -> str:
    """三档文案：证据充分 / 可能有相关条文 / 没有找到依据。"""
    return TRUST_LABELS[trust_band(qa, refused=refused, has_citations=has_citations)]


def _is_mock(answer: Any) -> bool:
    """系统性状态：本轮回答来自 Mock（无生成模型）。"""
    return isinstance(answer, dict) and answer.get("mode") == "mock"


def status_key(answer: dict | None, *, debug: bool = False) -> str:
    """状态条三种互斥状态：``error`` > ``low`` > ``mock``；正常返回空串。

    DEC-U05（内容状态优先于系统状态）：低置信排在 Mock 之前，因此 Mock 环境下低置信提示
    依然可见；此时 ``data-status`` 取 ``low``，Mock 只作为末尾后缀出现（见 ``status_line``）。
    """
    if not isinstance(answer, dict):
        return ""
    if answer.get("error"):
        return "error"
    qc = _qa_of(answer)
    if qc or answer.get("refused"):
        band = trust_band(
            qc,
            refused=bool(answer.get("refused")),
            has_citations=bool(answer.get("citations")),
        )
        if band == "low":
            return "low"
    if _is_mock(answer):
        return "mock"
    return ""  # 无任何信号：不编造状态条


def status_line(answer: dict | None, *, debug: bool = False) -> str:
    """唯一一条状态条（UI_SPEC §2.4 + DEC-U05）：md blockquote，三态互斥 error > low > mock。

    形态（标题与说明统一用 `` · `` 分隔）：
    ``> **未找到直接依据** · 以下为可能相关的法条，请人工判断。 · 演示模式``

    Mock 与低置信**同时成立时不另起一条**：标题/说明取低置信（``data-status=low``），
    末尾追加「 · 演示模式」后缀说明这是演示环境的回答。
    这是回答消息内**唯一允许**的 blockquote（A-11）。
    """
    key = status_key(answer, debug=debug)
    if not key:
        return ""
    title, desc = STATUS_TEXTS[key]
    if key == "error" and debug and isinstance(answer, dict):
        err = answer.get("error")
        if isinstance(err, dict) and err.get("code"):
            desc = f"{desc}（{err.get('code')}）"
    line = f"> **{title}**{STATUS_SEP}{desc}"
    # 仅「低置信 + Mock」追加后缀；error 与纯 mock 各自已说明清楚，不叠后缀
    if key == "low" and _is_mock(answer):
        line = f"{line}{STATUS_SEP}{MOCK_SUFFIX}"
    return line


def trust_line(answer: dict | None) -> str:
    """三档可信度文案行（UI_SPEC §2.5）：``可信度：● 证据充分``。

    不出现分数 / 百分比 / 枚举；无任何可信度信息时返回空串（不编造档位）。
    """
    if not isinstance(answer, dict):
        return ""
    qc = _qa_of(answer)
    refused = bool(answer.get("refused"))
    if not qc and not refused:
        return ""
    band = trust_band(qc, refused=refused, has_citations=bool(answer.get("citations")))
    return f"{TRUST_PREFIX}{TRUST_ICONS[band]} {TRUST_LABELS[band]}"


# --------------------------------------------------------------------------- #
# 引用卡片 / 诊断明细
# --------------------------------------------------------------------------- #
def citation_cards(
    citations: list[dict] | None,
    trace_id: str = "",
    scores: Any = None,
    *,
    text_lookup: TextLookup | None = None,
    meta_lookup: MetaLookup | None = None,
    max_chars: int = CARD_MAX_CHARS,
    max_cards: int = 8,
    debug: bool = False,
    related: bool = False,
) -> list[dict]:
    """citations → 卡片描述列表（顺序 = citations 顺序，恒定）。

    每张卡片：``{name, content, kind, article_no, rank, score, trace_id}``
    - ``name``（UI_SPEC §2.3 约定）：``依据 · 第一千零六十四条 · 婚姻家庭 › 家庭关系``；
      降权卡（``related=True``，§2.7）：``可能相关 · 第一千零一十八条 · 人格权 › 肖像权``。
    - ``content``：第 1 行 = 完整出处（``编 › 分编 › 章 › 条``），空行，然后是条文**全文**；
      诊断层在末尾追加一行来源 / 支持度 / 召回排名 / trace（默认不可见）。
    """
    out: list[dict] = []
    prefix = CARD_PREFIX_RELATED if related else CARD_PREFIX_SOURCE
    for rank, citation in enumerate((citations or [])[: max(0, max_cards)], start=1):
        if not isinstance(citation, dict):
            continue
        article_no = citation.get("article_no")
        label = citation.get("article_label") or (
            f"第{article_no}条" if article_no is not None else "未知条文"
        )
        score = _score_for(scores, article_no)
        article_meta = _article_meta(meta_lookup, article_no, citation)

        breadcrumb = _breadcrumb(citation, article_meta)
        name = f"{prefix}{label}" + (f" · {breadcrumb}" if breadcrumb else "")

        full = ""
        if text_lookup is not None and isinstance(article_no, int):
            try:
                full = (text_lookup(article_no) or "").strip()
            except Exception:  # noqa: BLE001 - 展示层不得因语料问题崩
                full = ""
        if not full:
            full = (citation.get("snippet") or "").strip()
        text = _truncate(full, max_chars)
        body = (
            f"{_provenance(citation, article_meta, label)}\n\n{text}"
            if text
            else _provenance(citation, article_meta, label)
        )

        if debug:
            source = citation.get("source_ref") or (
                f"articles.jsonl#{article_no}" if article_no is not None else "articles.jsonl"
            )
            meta = [f"来源: {source}"]
            if score is not None:
                meta.append(f"检索支持度 {score:.2f}")
            meta.append(f"召回排名 {rank}")
            meta.append(f"trace: {trace_id}")
            body = f"{body}\n\n---\n" + " · ".join(meta)

        out.append(
            {
                "name": name,
                "content": body,
                "kind": "citation_related" if related else "citation_source",
                "article_no": article_no,
                "rank": rank,
                "score": score,
                "trace_id": trace_id,
            }
        )
    return out


def _article_meta(meta_lookup: MetaLookup | None, article_no: Any, citation: dict) -> dict:
    """取条文元信息（编/章标题）；无 lookup 时用 citation 自带字段兑底。"""
    if meta_lookup is not None and isinstance(article_no, int):
        try:
            meta = meta_lookup(article_no)
        except Exception:  # noqa: BLE001 - 展示层不得因语料问题崩
            meta = None
        if isinstance(meta, dict):
            return meta
    return citation


def _split_path(raw: str) -> list[str]:
    """``第2编　物权 > 第1章　通则`` → ``["第2编 物权", "第1章 通则"]``。"""
    segs = [seg.replace("\u3000", " ").strip() for seg in (raw or "").split(">")]
    return [seg for seg in segs if seg]


def _breadcrumb(citation: dict, article_meta: dict) -> str:
    """卡片标题里的范围信息：``编 › 章``（UI_SPEC §2.3，节过长时省）。"""
    part = str(article_meta.get("part_title") or "").strip()
    chapter = str(article_meta.get("chapter_title") or "").strip()
    if part and chapter:
        return f"{part} › {chapter}"
    if part:
        return part
    segs = _split_path(str(citation.get("context_header") or ""))
    return " › ".join(segs[:2])


def _provenance(citation: dict, article_meta: dict, label: str) -> str:
    """卡片正文第 1 行：完整出处（编 › 分编 › 章 › 节 › 条）。"""
    ctx = str(article_meta.get("context_header") or citation.get("context_header") or "")
    segs = _split_path(ctx)
    segs.append(label)
    return " › ".join(segs)


def qa_detail(qc: dict | None) -> str:
    """「质检分明细」（诊断层专用：数值 + 权重 + 口径说明）。"""
    if not isinstance(qc, dict) or "score" not in qc:
        return ""
    comp = qc.get("components") or {}
    weights = qc.get("weights") or {}
    lines = [
        "**内部质检分明细**（启发式估算，非校准概率）",
        f"- 总分：**{qc.get('score', 0)}/100** · 档位 `{qc.get('band')}`（{qc.get('label')}）",
        f"- 回答状态分：{comp.get('status')}（权重 {weights.get('status')}）",
        f"- 证据强度：{comp.get('evidence')}（权重 {weights.get('evidence')}；"
        f"top_score={comp.get('top_score')}，coverage={comp.get('coverage')}）",
        f"- 引用可核验：{comp.get('verifiability')}（权重 {weights.get('verifiability')}；"
        f"{comp.get('citations_verified')}/{comp.get('citations_total')} 可定位）",
        f"- basis=`{qc.get('basis')}` · calibrated=`{qc.get('calibrated')}`",
    ]
    for note in qc.get("notes") or []:
        lines.append(f"- · {note}")
    lines.append("\n> " + FOOTER_NOTE)
    return "\n".join(lines)


def confidence_footer(qa: dict | None) -> str:
    """内部质检分脚注（一行 + 诚实标注）。**仅诊断层渲染**。

    ``qa`` 可以是整份 Answer dict（读 ``qa_confidence``），也可以直接是
    ``qa_confidence`` 本体。缺失时不编造分数，返回空串。
    """
    if not isinstance(qa, dict):
        return ""
    qc = qa.get("qa_confidence") if "qa_confidence" in qa else qa
    if not isinstance(qc, dict) or "score" not in qc:
        return ""

    try:
        score = int(qc.get("score") or 0)
    except (TypeError, ValueError):
        return ""
    band = str(qc.get("band") or "low")
    label = str(qc.get("label") or {"high": "高", "medium": "中", "low": "低"}.get(band, "低"))
    icon = _BAND_ICON.get(band, "⚪")

    components = qc.get("components") or {}
    try:
        total = int(components.get("citations_total") or 0)
        verified = int(components.get("citations_verified") or 0)
    except (TypeError, ValueError):
        total, verified = 0, 0
    if total > 0:
        verify = f"引用可核验 {int(round(100 * verified / total))}%"
    elif qc.get("refused"):
        verify = "引用可核验 —（无引用）"
    else:
        verify = "引用可核验 0%"

    try:
        top = float(components.get("top_score") or 0.0)
    except (TypeError, ValueError):
        top = 0.0

    headline = f"{icon} 内部质检分 **{score}/100**（{label}）· {verify} · 证据支持 {top:.2f}"
    return f"{headline}\n\n> {FOOTER_NOTE}"


# --------------------------------------------------------------------------- #
# 正文组装（顺序固定，F-06）
# --------------------------------------------------------------------------- #
def _strip_full_disclaimer(body: str, full_disclaimer: str) -> str:
    """把 agent 内嵌的长免责块（``grounding.disclaimer_text()``）从用户层正文移除。"""
    if full_disclaimer:
        body = body.replace(full_disclaimer, "")
    return body.rstrip()


def scrub_internal_markers(body: str) -> str:
    """隐去仅面向机器/命令行阅读的标记（界面层去噪，不改 agent 输出口径）。"""
    if not body:
        return ""
    body = _UI_NOISE_LINE_RE.sub("", body)
    for noise in _UI_NOISE_TEXT:
        body = body.replace(noise, "")
    # 去掉因删除行而多出的空行（保留段落分隔）
    body = re.sub(r"\n{3,}", "\n\n", body)
    return body.strip()


def _backtick_tail(text: str) -> str:
    """返回 text 末尾「可能属于未收完的围栏标记」的反引号（最多 2 个）。"""
    tail = ""
    for ch in reversed(text[-2:]):
        if ch != "`":
            break
        tail = ch + tail
    return tail


def _fence_kind(rest: str) -> str:
    """判断 ``` 之后的信息串：``citations`` / ``other``（照常显示）/ ``unknown``（需更多字符）。"""
    if not rest:
        return "unknown"
    line_end = rest.find("\n")
    line = (rest if line_end < 0 else rest[:line_end]).strip().lower()
    if line == CITATION_FENCE_WORD:
        return "citations"
    if line_end < 0 and CITATION_FENCE_WORD.startswith(line):
        return "unknown"  # 信息串还在路上（如 ```cit）
    return "other"


class CitationFenceFilter:
    """流式文本过滤器：把末尾 ```citations 围栏块挡在用户可见文本之外（R4）。

    与 ``app.agent.parse_declared_citations`` 同口径（同一个围栏标记）：围栏块及其内部
    JSON 一律不输出给用户；其它代码围栏（如 ```python）原样输出；`` ``` `` 被拆在多个
    delta 里也能正确识别（末尾 1–2 个反引号先缓存）。纯对象，不 import chainlit，可单测。
    """

    def __init__(self) -> None:
        self._buf = ""
        self._in_fence = False

    def feed(self, delta: str) -> str:
        """吃进一段 delta，返回**此刻可以安全显示**的文本（追加语义）。"""
        if not delta:
            return ""
        self._buf += delta
        out: list[str] = []
        while True:
            if self._in_fence:
                idx = self._buf.find("```")
                if idx < 0:
                    self._buf = _backtick_tail(self._buf)
                    return "".join(out)
                self._buf = self._buf[idx + 3 :]
                self._in_fence = False
                if self._buf.startswith("\n"):
                    self._buf = self._buf[1:]
                continue
            idx = self._buf.find("```")
            if idx < 0:
                keep = _backtick_tail(self._buf)
                if keep:
                    out.append(self._buf[: len(self._buf) - len(keep)])
                    self._buf = keep
                else:
                    out.append(self._buf)
                    self._buf = ""
                return "".join(out)
            head, rest = self._buf[:idx], self._buf[idx + 3 :]
            kind = _fence_kind(rest)
            if kind == "unknown":
                out.append(head)
                self._buf = self._buf[idx:]
                return "".join(out)
            if kind == "other":
                out.append(head + "```")
                self._buf = rest
                continue
            # citations：丢弃围栏行，进入吞掉状态
            out.append(head)
            nl = rest.find("\n")
            self._in_fence = True
            self._buf = "" if nl < 0 else rest[nl + 1 :]

    def flush(self) -> str:
        """收尾：未闭合的围栏块整体丢弃，其余余量返回。"""
        if self._in_fence:
            self._buf = ""
            return ""
        out, self._buf = self._buf, ""
        return out


def _with_single_disclaimer(body: str, promulgated_at: str | None = None) -> str:
    """保证「不构成法律意见」在单条回答里只出现一次（UI_SPEC §2.6：斜体末段）。"""
    if "不构成法律意见" in body:
        return body
    return f"{body}\n\n*{disclaimer_line(promulgated_at)}*"


def followups(answer: dict | None, *, limit: int = 2) -> list[str]:
    """追问建议（≤ 2）：只基于本轮**已引用**条文，不引入新事实。

    没有引用（拒答 / 无命中）时不给追问，避免引导用户离题。
    """
    if not isinstance(answer, dict):
        return []
    labels = [
        str(c.get("article_label") or "").strip()
        for c in (answer.get("citations") or [])
        if isinstance(c, dict) and c.get("article_label")
    ]
    if not labels:
        return []
    head = labels[0]
    questions = [f"{head}在实务中怎么适用？", "这类情况需要准备哪些证据？"]
    return questions[: max(0, limit)]


def action_specs(answer: dict | None, question: str = "") -> list[dict]:
    """反馈 / 换个说法 / 追问 Action 列表（UI_SPEC §2.8，纯 dict 供单测）。

    顺序固定：``有帮助`` → ``没帮助`` → ``换个说法`` → ``追问：…``（≤ 2）。
    ``icon`` 用 lucide 名称（``[待核验#6]``：不可用时忽略图标，不影响文案）。
    """
    q = str(question or "")
    out: list[dict] = [
        {"name": "feedback_up", "label": "有帮助", "icon": "thumbs-up", "payload": {"q": q}},
        {
            "name": "feedback_down",
            "label": "没帮助",
            "icon": "thumbs-down",
            "payload": {"q": q},
        },
        {"name": "rephrase", "label": "换个说法", "icon": "refresh-cw", "payload": {"q": q}},
    ]
    for i, item in enumerate(followups(answer), start=1):
        out.append(
            {
                "name": f"followup_{i}",
                "label": f"追问：{item}",
                "icon": "message-circle-question",
                "payload": {"q": item},
            }
        )
    return out


def answer_view(
    answer: dict | None,
    *,
    debug: bool = False,
    full_disclaimer: str = "",
    promulgated_at: str | None = None,
    text_lookup: TextLookup | None = None,
    meta_lookup: MetaLookup | None = None,
    scores: Any = None,
    question: str = "",
) -> dict:
    """Answer dict → ``{content, elements, actions}``。

    正文顺序（UI_SPEC §2.2/2.4/2.5/2.6）：状态条（仅异常）→ 正文 → 可信度 → 斜体免责。
    ``elements`` 顺序（§2.3/2.7）：降权卡（related）→ 引用卡（source）→ 诊断明细（debug）。
    ``elements`` 是纯 dict 列表（``name`` / ``content`` / ``kind``）；``ui.py`` 只负责
    映射成 ``cl.Text``，因此本函数可在无 chainlit 环境下单测。
    """
    if not isinstance(answer, dict):
        return {"content": "", "elements": [], "actions": []}

    body = _strip_full_disclaimer(str(answer.get("answer_md") or ""), full_disclaimer)
    if not debug:
        body = scrub_internal_markers(body)

    parts: list[str] = []
    state = status_line(answer, debug=debug)
    if state:
        parts.append(state)
    if body:
        parts.append(body)
    tier = trust_line(answer)
    if tier:
        parts.append(tier)
    content = "\n\n".join(parts)
    content = _with_single_disclaimer(content, promulgated_at)

    if debug:
        footer = confidence_footer(answer)
        if footer:
            content = f"{content}\n\n---\n{footer}"

    elements: list[dict] = []
    if scores is None:
        scores = {
            meta.get("article_no"): meta.get("score")
            for meta in (answer.get("citation_meta") or [])
            if isinstance(meta, dict) and meta.get("score") is not None
        }
    cards = citation_cards(
        answer.get("citations"),
        str(answer.get("trace_id") or ""),
        scores,
        text_lookup=text_lookup,
        meta_lookup=meta_lookup,
        debug=debug,
        related=_cards_are_related(answer),
    )
    for card in cards:
        elements.append({"name": card["name"], "content": card["content"], "kind": card["kind"]})

    if debug:
        detail = qa_detail(answer.get("qa_confidence"))
        if detail:
            elements.append({"name": DEBUG_CARD_NAME, "content": detail, "kind": "debug"})

    return {
        "content": content,
        "elements": elements,
        "actions": action_specs(answer, question),
    }


def _cards_are_related(answer: dict) -> bool:
    """卡片是否应降权（UI_SPEC §2.7：仅低置信 / 拒答时标「可能相关」）。"""
    qc = _qa_of(answer)
    band = trust_band(
        qc,
        refused=bool(answer.get("refused")),
        has_citations=bool(answer.get("citations")),
    )
    return band != "high"


# --------------------------------------------------------------------------- #
# 首屏（诊断模式横幅）
# --------------------------------------------------------------------------- #
FIRST_SCREEN_TITLE = "民法典条文咨询助手"
FIRST_SCREEN_TAGLINE = "基于《民法典》1260 条原文作答，不构成法律意见；条文效力未核验。"


def debug_banner_md(*, config_fingerprint: str = "", mock: bool = False) -> str:
    """诊断模式横幅（仅 debug 会话发送）：配置指纹 + 可见内容清单。"""
    lines = ["## 🔧 诊断模式已开启（仅本会话）"]
    if config_fingerprint:
        lines.append(f"当前配置：`{config_fingerprint}`")
    if mock:
        lines.append("🧪 Mock 模式：未接入生成模型，检索链路真实运行，回答为条文摘要模板。")
    lines.append(
        "本会话可见：工具 Steps · 引用卡溯源（trace / 来源 / 召回排名）· 质检分明细 · ⚙️ 设置面板。"
    )
    lines.append("输入 `/debug` 可随时关闭（关闭需新建对话才彻底收起 ⚙️ 入口）。")
    return "\n\n".join(lines)
