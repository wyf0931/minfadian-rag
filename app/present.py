"""回答底部的展示层纯函数（**不 import chainlit**，便于单测）。

两个职责：
1. ``citation_cards``：把 Answer.citations 映射成「小卡片」描述
   （``ui.py`` 只负责 dict → ``cl.Text(display="inline")``）。
2. ``confidence_footer``：把 ``answer["qa_confidence"]`` 渲染成一行内部质检脚注。

诚实性约定：
- 卡片**不编造分数**：没有 score 就只显示召回排名。
- ``trace_id`` 写进卡片正文，可回溯到本轮 trace。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

TextLookup = Callable[[int], str | None]

# 卡片正文上限（条文全文通常 < 1000 字；超长截断以防元素体积失控）
CARD_MAX_CHARS = 2000

_BAND_ICON = {"high": "🟢", "medium": "🟡", "low": "🔴"}

# 诚实标注：启发式估算，非校准概率；历史 L1 抽样仅作参考基线
FOOTER_NOTE = (
    "启发式估算，非校准概率（basis=heuristic_v1 / calibrated=False）；"
    "项目历史 L1 端到端正确率抽样 0.7778（n=9，ADVISORY）仅作参考基线。"
)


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


def citation_cards(
    citations: list[dict] | None,
    trace_id: str,
    scores: Any = None,
    *,
    text_lookup: TextLookup | None = None,
    max_chars: int = CARD_MAX_CHARS,
    max_cards: int = 8,
) -> list[dict]:
    """citations → 卡片描述列表。

    每张卡片：``{name, content, article_no, rank, score, trace_id}``
    - ``name``：``第五百一十条 · 支持度 0.42``（无分数时 → ``第五百一十条 · 召回 #1``）
    - ``content``：条文全文（``text_lookup`` 可取到原文时）或 citations 里的 snippet，
      其后 ``---`` 分隔一行来源/支持度/召回排名/trace，供回溯。
    """
    out: list[dict] = []
    for rank, citation in enumerate((citations or [])[: max(0, max_cards)], start=1):
        if not isinstance(citation, dict):
            continue
        article_no = citation.get("article_no")
        label = citation.get("article_label") or (
            f"第{article_no}条" if article_no is not None else "未知条文"
        )
        score = _score_for(scores, article_no)

        title_meta = f"支持度 {score:.2f}" if score is not None else f"召回 #{rank}"
        name = f"{label} · {title_meta}"

        full = ""
        if text_lookup is not None and isinstance(article_no, int):
            try:
                full = (text_lookup(article_no) or "").strip()
            except Exception:  # noqa: BLE001 - 展示层不得因语料问题崩
                full = ""
        if not full:
            full = (citation.get("snippet") or "").strip()
        body = _truncate(full, max_chars)

        source = citation.get("source_ref") or (
            f"articles.jsonl#{article_no}" if article_no is not None else "articles.jsonl"
        )
        meta = [f"来源: {source}"]
        if score is not None:
            meta.append(f"检索支持度 {score:.2f}")
        meta.append(f"召回排名 {rank}")
        meta.append(f"trace: {trace_id}")

        out.append(
            {
                "name": name,
                "content": f"{body}\n\n---\n" + " · ".join(meta),
                "article_no": article_no,
                "rank": rank,
                "score": score,
                "trace_id": trace_id,
            }
        )
    return out


def confidence_footer(qa: dict | None) -> str:
    """内部质检分脚注（一行 + 诚实标注）。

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
