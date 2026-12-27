"""回答底部的「内部质检置信度」启发式估算（可解释、可复现）。

⚠️ **诚实标注**：这是**启发式打分**，不是校准概率（``calibrated=False``，
``basis="heuristic_v1"``）。项目历史 L1 端到端答案正确率抽样为 0.7778
（n=9，Wilson95 [0.4526,0.9368]，n<30 → ADVISORY），只能作为**整体参考基线**，
不能解释为「本条答案正确的概率」。

输入信号全部来自既有链路（不新增模型调用、不改任何门禁判定）：

``refused`` / ``weak`` / ``no_hit`` / ``direct_hit`` / ``top_score``(0–1) /
``coverage``(0–1 或 None) / ``citations`` / ``evidence_count`` / ``declared_ids``。

**权重公式（写死，便于复算）**::

    status        = 0.0  if refused
                  = 0.4  if weak or no_hit
                  = 1.0  otherwise
    evidence_norm = 1.0                        if direct_hit (条号直达 = 明确证据)
                  = min(1, top_score / 0.15)   otherwise
                    # 0.15 是「满分支持度」参考点（≈ABS_FLOOR 0.03 的 5 倍）；
                    # top_score 有界 0–1，故该项单调不减且恒在 [0,1]
    evidence_raw  = evidence_norm                                    if coverage is None
                  = 0.8 * evidence_norm + 0.2 * clamp(coverage,0,1)  otherwise
    evidence      = 0.0    if「作答且零引用」（见下）
                  = evidence_raw  otherwise
    verifiability = 1.0                       if refused（无引用可核，status 已归零，不二次扣分）
                  = verified_citations / citations_total   （作答且有引用）
                  = 0.0                       （作答但无引用 —— 不可核验）

    score = round(100 * (0.45*status + 0.35*evidence + 0.20*verifiability))

    # 「作答且零引用」（citations 为空且非拒答，QA_SMOKE_R4 O-2）：
    # 证据不可核验 ⇒ 证据项按缺失处理（evidence 归零），且总分上限 39，
    # 保证落在 low 档（<40），不会出现「零引用却显示中/高信心」。

    # 上限（单调性/语义保护）
    refused → score = min(score, 25)      # 不给「高置信的拒答」
    weak/no_hit → score = min(score, 60)  # 弱证据不得进入 high 档
    作答且零引用 → score = min(score, 39)  # 无引用可核验，不得进入 medium/high

    band: score >= 70 → high；40–69 → medium；< 40 → low

``verified`` 的判定：citations 每条取 ``article_no``，用 ``text_lookup``
（默认 ``app.corpus.article_text``）取语料原文，检查该条 citation 的
``snippet`` 是否为原文子串；取不到原文/空 snippet 一律计为不可核验。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

BASIS = "heuristic_v1"
CALIBRATED = False

# 与 app/config.py 的 ABS_FLOOR 同源（0.03），此处只作为「证据下限」的说明锚点
ABS_FLOOR = 0.03
# 支持度满分参考点：min(1, top_score / EVIDENCE_FULL)
EVIDENCE_FULL = 0.15

WEIGHTS = {"status": 0.45, "evidence": 0.35, "verifiability": 0.20}
# 「作答且零引用」的上限取 39 而非 40：40 落在 medium 档下沿，
# 只有 <40 才能保证 band=low（QA_SMOKE_R4 O-2：零引用不得显示中/高信心）。
CAPS = {"refused": 25, "weak": 60, "no_citation": 39}
BANDS: tuple[tuple[int, str, str], ...] = (
    (70, "high", "高"),
    (40, "medium", "中"),
    (0, "low", "低"),
)

TextLookup = Callable[[Any], str | None]


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, value))


def _to_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _default_lookup() -> TextLookup | None:
    """延迟导入语料（保持本模块可离线单测；导入失败则退回「不可核验」）。"""
    try:
        from app.corpus import article_text
    except Exception:  # noqa: BLE001 - 语料缺失不应影响打分链路
        return None
    return article_text


def verify_citations(
    citations: list[dict] | None, text_lookup: TextLookup | None
) -> tuple[int, int]:
    """返回 ``(verified, total)``：snippet 能否在语料原文中定位。"""
    items = [c for c in (citations or []) if isinstance(c, dict)]
    total = len(items)
    if total == 0:
        return 0, 0
    if text_lookup is None:
        return 0, total
    verified = 0
    for c in items:
        snippet = str(c.get("snippet") or "").strip()
        article_no = c.get("article_no")
        if not snippet or not isinstance(article_no, int):
            continue
        try:
            text = text_lookup(article_no)
        except Exception:  # noqa: BLE001 - 单条语料异常不拖垮整体
            text = None
        if text and snippet in str(text):
            verified += 1
    return verified, total


def _band(score: int) -> tuple[str, str]:
    for floor, band, label in BANDS:
        if score >= floor:
            return band, label
    return "low", "低"


def estimate(
    *,
    refused: bool = False,
    weak: bool = False,
    no_hit: bool = False,
    direct_hit: bool = False,
    top_score: float = 0.0,
    coverage: float | None = None,
    citations: list[dict] | None = None,
    evidence_count: int = 0,
    declared_ids: list[int] | None = None,
    text_lookup: TextLookup | None = None,
) -> dict:
    """启发式质检分（见模块 docstring 的权重公式）。返回 JSON 可序列化 dict。"""
    if text_lookup is None:
        text_lookup = _default_lookup()

    notes: list[str] = []

    # ① 回答状态
    if refused:
        status = 0.0
        notes.append("拒答：状态分记 0（不给『高置信的拒答』），且总分上限 25")
    elif weak or no_hit:
        status = 0.4
        reason = "weak（弱证据）" if weak else "no_hit（无合格证据）"
        notes.append(f"{reason}：状态分 0.4，总分上限 60")
    else:
        status = 1.0

    # ② 证据强度（相对 ABS_FLOOR/EVIDENCE_FULL 归一，单调不减）
    top = _clamp01(_to_float(top_score))
    if direct_hit:
        evidence_norm = 1.0
        notes.append("条号直达（direct_hit）：证据分按 1.0 计（不参与阈值判定，仅此处展示）")
    else:
        evidence_norm = _clamp01(top / EVIDENCE_FULL)
        notes.append(
            f"证据支持 top_score={top:.2f} → 归一 {evidence_norm:.2f}"
            f"（满分参考 {EVIDENCE_FULL}，绝对下限 {ABS_FLOOR}）"
        )
    if coverage is None:
        evidence = evidence_norm
    else:
        cov = _clamp01(_to_float(coverage))
        evidence = _clamp01(0.8 * evidence_norm + 0.2 * cov)
        notes.append(f"查询词覆盖率 {cov:.2f} 以 0.2 权重并入证据分 → {evidence:.2f}")

    # ③ 引用可核验率
    verified, total = verify_citations(citations, text_lookup)
    no_citation_answer = (not refused) and total == 0
    if refused:
        verifiability = 1.0
        notes.append("拒答无引用：可核验项不额外扣分（状态分已归零）")
    elif total == 0:
        verifiability = 0.0
        notes.append("作答但无引用：可核验率记 0")
    else:
        verifiability = verified / total
        notes.append(f"引用可核验 {verified}/{total}（snippet 可在语料原文定位）")

    # ④ 作答但零引用：证据项按缺失处理（QA_SMOKE_R4 O-2）
    evidence_used = evidence
    if no_citation_answer:
        evidence_used = 0.0
        notes.append(
            "作答但零引用（citations 为空）：证据项按缺失处理记 0，"
            f"总分上限 {CAPS['no_citation']}（<40 必落 low 档）"
        )

    raw = (
        WEIGHTS["status"] * status
        + WEIGHTS["evidence"] * evidence_used
        + WEIGHTS["verifiability"] * verifiability
    )
    score = int(round(100 * _clamp01(raw)))

    cap = None
    if refused:
        cap = CAPS["refused"]
    elif weak or no_hit:
        cap = CAPS["weak"]
    elif no_citation_answer:
        cap = CAPS["no_citation"]
    if cap is not None and score > cap:
        notes.append(f"总分按上限夹取到 {cap}")
        score = cap
    score = max(0, min(100, score))

    band, label = _band(score)

    return {
        "score": score,
        "band": band,
        "label": label,
        "components": {
            "status": round(status, 4),
            "evidence": round(evidence_used, 4),
            # 原始证据项（未因「零引用」归零，便于复算/排查）
            "evidence_raw": round(evidence, 4),
            "verifiability": round(verifiability, 4),
            "top_score": round(top, 4),
            "coverage": (None if coverage is None else round(_clamp01(_to_float(coverage)), 4)),
            "citations_total": total,
            "citations_verified": verified,
            "no_citation_answer": bool(no_citation_answer),
            "evidence_count": int(evidence_count or 0),
            "declared_ids": list(declared_ids or []),
        },
        "weights": dict(WEIGHTS),
        "basis": BASIS,
        "calibrated": CALIBRATED,
        "refused": bool(refused),
        "weak": bool(weak),
        "no_hit": bool(no_hit),
        "direct_hit": bool(direct_hit),
        "notes": notes,
    }
