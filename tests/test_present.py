"""展示层纯函数（app/present.py）单测。

覆盖 UI_SPEC_UX_FIX.md 第二阶段的展示契约：
- §2.3/§2.7 卡片：``依据 · 条号 · 编 › 章`` / ``可能相关 · …``、正文首行完整出处、诊断层溯源；
- §2.4 状态条：生成失败 > 未找到直接依据 > 演示模式（DEC-U05：内容状态优先），唯一一条 blockquote；
- §2.5 三档可信度：证据充分 / 可能有相关条文 / 没有找到依据（不出现分数）；
- §2.6 单行免责：单条回答「不构成法律意见」= 1，且为斜体末段（非 blockquote）；
- §2.8 反馈 / 换个说法 / 追问 Action（≤ 2）；
- F-04 内部符号：非 debug 输出命中内部符号正则 = 0；元素顺序固定（降权卡 → 引用卡 → 诊断）。
"""

from __future__ import annotations

from pathlib import Path

from app.grounding import disclaimer_text
from app.present import (
    CARD_MAX_CHARS,
    CARD_PREFIX_RELATED,
    CARD_PREFIX_SOURCE,
    DEBUG_CARD_NAME,
    DISCLAIMER_TEMPLATE,
    FIRST_SCREEN_TAGLINE,
    FIRST_SCREEN_TITLE,
    FOOTER_NOTE,
    STARTERS,
    TRUST_LABELS,
    action_specs,
    answer_view,
    citation_cards,
    confidence_footer,
    debug_banner_md,
    debug_from_env,
    disclaimer_line,
    find_internal_symbols,
    followups,
    qa_detail,
    scrub_internal_markers,
    status_key,
    status_line,
    trust_band,
    trust_label,
    trust_line,
)

TRACE = "trace-abc123"


def _citation(article_no: int | None = 510, label: str = "第五百一十条", **kw) -> dict:
    base = {
        "article_no": article_no,
        "article_label": label,
        "context_header": "第三编　合同 > 第一分编　通则 > 第二章　合同的订立",
        "snippet": "合同生效后，当事人就质量、价款或者报酬等内容没有约定或者约定不明确的……",
        "source_ref": f"articles.jsonl#{article_no}",
    }
    base.update(kw)
    return base


def _meta(article_no: int = 510) -> dict:
    return {
        "article_no": article_no,
        "article_label": "第五百一十条",
        "part_title": "合同",
        "chapter_title": "合同的订立",
        "context_header": "第三编　合同 > 第一分编　通则 > 第二章　合同的订立 > 第一节　订立",
    }


def _qa(**kw) -> dict:
    qa = {
        "score": 78,
        "band": "high",
        "label": "高",
        "components": {"citations_total": 4, "citations_verified": 3, "top_score": 0.21},
        "refused": False,
        "basis": "heuristic_v1",
        "calibrated": False,
        "weights": {"status": 0.45, "evidence": 0.35, "verifiability": 0.2},
    }
    qa.update(kw)
    return qa


def _answer(**kw) -> dict:
    ans = {
        "trace_id": TRACE,
        "mode": "live",
        "refused": False,
        "answer_md": "结论：属于夫妻共同债务。\n\n简要说明见下。",
        "citations": [_citation(article_no=1064, label="第一千零六十四条")],
        "qa_confidence": _qa(band="high", score=78),
        "citation_meta": [{"article_no": 1064, "rank": 1, "score": 0.39}],
        "confidence": "high",
        "error": None,
    }
    ans.update(kw)
    return ans


# --------------------------------------------------------------------------- #
# F-04 内部符号护栏
# --------------------------------------------------------------------------- #
def test_internal_symbols_clean_on_user_text() -> None:
    assert find_internal_symbols("可信度：● 证据充分，条文为 2020 年颁布版") == []
    assert find_internal_symbols("") == []


def test_internal_symbols_detects_all_forbidden_markers() -> None:
    dirty = (
        "trace: t-1 · 来源: articles.jsonl#mf-1064 · 支持度 0.39 · basis=heuristic_v1 · "
        "calibrated=False · coverage=0.2 · 内部质检分 78/100 · search_articles · get_article"
    )
    hits = find_internal_symbols(dirty)
    for marker in (
        "trace:",
        ".jsonl",
        "calibrated",
        "basis=",
        "coverage=",
        "支持度 0",
        "search_articles",
        "get_article",
        "78/100",
    ):
        assert any(marker in hit for hit in hits), marker


# --------------------------------------------------------------------------- #
# §2.3 / §2.7 citation_cards
# --------------------------------------------------------------------------- #
def test_card_user_mode_title_and_provenance() -> None:
    card = citation_cards([_citation()], TRACE, {510: 0.42}, meta_lookup=_meta)[0]
    assert card["name"] == "依据 · 第五百一十条 · 合同 › 合同的订立"
    assert card["kind"] == "citation_source"
    # 正文第 1 行 = 完整出处，随后空行 + 条文全文
    first, _, rest = card["content"].partition("\n\n")
    assert first == "第三编 合同 › 第一分编 通则 › 第二章 合同的订立 › 第一节 订立 › 第五百一十条"
    assert "没有约定或者约定不明确" in rest
    assert "trace" not in card["content"]
    assert "来源" not in card["content"]
    assert "支持度" not in card["name"] and "召回" not in card["name"]
    assert find_internal_symbols(card["name"] + card["content"]) == []


def test_card_related_uses_other_prefix() -> None:
    card = citation_cards([_citation()], TRACE, meta_lookup=_meta, related=True)[0]
    assert card["name"].startswith(CARD_PREFIX_RELATED)
    assert "依据" not in card["name"] and "引用" not in card["name"]
    assert card["kind"] == "citation_related"


def test_card_breadcrumb_falls_back_to_context_header() -> None:
    """没有 meta_lookup（或语料异常）时，编 › 章 从 citation.context_header 取。"""
    card = citation_cards([_citation()], TRACE)[0]
    assert card["name"] == "依据 · 第五百一十条 · 第三编 合同 › 第一分编 通则"

    def boom(_: int) -> dict:
        raise RuntimeError("corpus down")

    fallback = citation_cards([_citation()], TRACE, meta_lookup=boom)[0]
    assert fallback["name"] == card["name"]


def test_card_debug_mode_has_provenance() -> None:
    card = citation_cards([_citation()], TRACE, {510: 0.42}, debug=True)[0]
    assert "articles.jsonl#510" in card["content"]
    assert "召回排名 1" in card["content"]
    assert f"trace: {TRACE}" in card["content"]
    assert "检索支持度 0.42" in card["content"]
    # 标题保持用户口径（数值只在诊断内容里）
    assert card["name"].startswith(CARD_PREFIX_SOURCE)


def test_no_score_never_invents_a_number() -> None:
    cards = citation_cards([_citation(), _citation(article_no=511, label="第五百一十一条")], TRACE)
    assert cards[0]["score"] is None
    assert "支持度" not in cards[0]["content"]
    assert "召回" not in cards[0]["content"]


def test_score_lookup_tolerates_string_keys_and_garbage() -> None:
    assert citation_cards([_citation()], TRACE, {"510": "0.5"})[0]["score"] == 0.5
    assert citation_cards([_citation()], TRACE, "not-a-dict")[0]["score"] is None


def test_source_ref_falls_back_to_articles_jsonl_in_debug() -> None:
    content = citation_cards([_citation(source_ref="")], TRACE, debug=True)[0]["content"]
    assert "来源: articles.jsonl#510" in content


def test_text_lookup_full_text_preferred_over_snippet() -> None:
    full = "第五百一十条 【合同内容没有约定时的补充】" + "原文" * 10
    cards = citation_cards(
        [_citation()], TRACE, {510: 0.3}, text_lookup=lambda no: full if no == 510 else None
    )
    assert "原文原文" in cards[0]["content"]
    assert "没有约定或者约定不明确" not in cards[0]["content"]


def test_text_lookup_failure_falls_back_to_snippet() -> None:
    def boom(_: int) -> str:
        raise RuntimeError("corpus down")

    cards = citation_cards([_citation()], TRACE, text_lookup=boom)
    assert "没有约定或者约定不明确" in cards[0]["content"]


def test_truncation() -> None:
    long_text = "甲" * (CARD_MAX_CHARS + 500)
    card = citation_cards([_citation()], TRACE, text_lookup=lambda _: long_text)[0]
    assert "已截断" in card["content"]
    assert len(card["content"]) <= CARD_MAX_CHARS + len("…（已截断）") + 200


def test_custom_max_chars_and_max_cards() -> None:
    cards = citation_cards(
        [_citation(article_no=i, label=f"第{i}条") for i in (1, 2, 3)],
        TRACE,
        max_chars=10,
        max_cards=2,
    )
    assert len(cards) == 2
    assert "已截断" in cards[0]["content"]


def test_empty_and_garbage_inputs() -> None:
    assert citation_cards(None, TRACE) == []
    assert citation_cards([], TRACE) == []
    assert citation_cards(["not-a-dict", None], TRACE) == []  # type: ignore[list-item]


def test_missing_article_no_label() -> None:
    card = citation_cards([{"snippet": "x"}], TRACE)[0]
    assert "未知条文" in card["name"]
    assert find_internal_symbols(card["name"] + card["content"]) == []


# --------------------------------------------------------------------------- #
# §2.5 三档可信度
# --------------------------------------------------------------------------- #
def test_trust_band_mapping() -> None:
    assert trust_band(_qa(band="high")) == "high"
    assert trust_band(_qa(band="medium")) == "medium"
    assert trust_band(_qa(band="low")) == "low"
    # low + 有引用（弱证据作答）→ 按「可能有相关条文」呈现
    assert trust_band(_qa(band="low"), has_citations=True) == "medium"
    # 拒答永远不是高置信
    assert trust_band(_qa(band="high"), refused=True) == "low"
    assert trust_band({}) == "low"


def test_trust_labels_are_three_tiers() -> None:
    assert TRUST_LABELS == {
        "high": "证据充分",
        "medium": "可能有相关条文",
        "low": "没有找到依据",
    }
    assert trust_label(_qa(band="high")) == "证据充分"
    assert trust_label(_qa(band="medium")) == "可能有相关条文"
    assert trust_label(_qa(band="low")) == "没有找到依据"
    assert trust_label(_qa(band="high"), refused=True) == "没有找到依据"


def test_trust_line_has_dot_and_no_numbers() -> None:
    line = trust_line(_answer())
    assert line == "可信度：● 证据充分"
    assert "●" in line
    assert "/100" not in line and "78" not in line
    assert find_internal_symbols(line) == []


def test_trust_line_low_uses_hollow_dot() -> None:
    line = trust_line(_answer(refused=True, citations=[], qa_confidence=_qa(band="low")))
    assert line == "可信度：○ 没有找到依据"


def test_trust_line_empty_when_no_signal() -> None:
    assert trust_line({}) == ""
    assert trust_line(None) == ""


# --------------------------------------------------------------------------- #
# §2.4 状态条（唯一，互斥）
# --------------------------------------------------------------------------- #
def test_status_line_empty_when_normal() -> None:
    """正常回答不出状态条（可信度另起一行）。"""
    assert status_line(_answer()) == ""
    assert status_key(_answer()) == ""
    assert status_line(None) == ""
    assert status_line({}) == ""


def test_status_line_mock_only_shows_demo_mode() -> None:
    """仅 Mock（高置信）时：状态条 =「演示模式」，标题与说明用「 · 」分隔。"""
    answer = _answer(mode="mock")
    assert status_key(answer) == "mock"
    line = status_line(answer)
    assert line == "> **演示模式** · 回答为条文摘要模板，仅供演示。"
    assert "未找到直接依据" not in line
    assert line.count("演示模式") == 1


def test_status_line_low_beats_mock_same_line_suffix() -> None:
    """DEC-U05：Mock + 低置信 → 同一条状态条，标题取低置信，末尾「 · 演示模式」后缀。"""
    answer = _answer(mode="mock", qa_confidence=_qa(band="low"), citations=[])
    assert status_key(answer) == "low"  # data-status 取 low（内容状态优先）
    line = status_line(answer)
    assert line == (
        "> **未找到直接依据** · 以下为可能相关的法条，请人工判断。 · 演示模式"
    )
    assert line.count("未找到直接依据") == 1
    assert line.count("演示模式") == 1
    assert line.count(">") == 1  # 不另起一条 blockquote


def test_status_line_low_without_mock_has_no_suffix() -> None:
    """非 Mock 的低置信：不出现「演示模式」后缀。"""
    answer = _answer(mode="live", refused=True, citations=[], qa_confidence=_qa(band="low"))
    assert status_key(answer) == "low"
    assert status_line(answer) == "> **未找到直接依据** · 以下为可能相关的法条，请人工判断。"


def test_status_line_error_beats_mock_and_low() -> None:
    answer = _answer(
        mode="mock",
        error={"code": "LLM_TIMEOUT"},
        qa_confidence=_qa(band="low"),
        citations=[],
    )
    assert status_key(answer) == "error"
    line = status_line(answer)
    assert line.startswith("> **生成失败** · ")
    assert "演示模式" not in line
    # 错误码只在诊断层可见
    assert "LLM_TIMEOUT" not in line
    assert "LLM_TIMEOUT" in status_line(answer, debug=True)


def test_status_line_refused_is_low() -> None:
    answer = _answer(refused=True, citations=[], qa_confidence=_qa(band="low"))
    assert status_line(answer) == "> **未找到直接依据** · 以下为可能相关的法条，请人工判断。"
    assert status_line(answer).count("未找到直接依据") == 1


def test_status_line_is_blockquote_for_single_blockquote_rule() -> None:
    """§2.4：状态条是回答里唯一允许的 blockquote（A-11）。"""
    assert status_line(_answer(mode="mock")).startswith("> ")


# --------------------------------------------------------------------------- #
# §2.6 / F-06 answer_view：正文顺序 + 免责唯一
# --------------------------------------------------------------------------- #
def test_answer_view_user_mode_disclaimer_once() -> None:
    view = answer_view(_answer(), full_disclaimer=disclaimer_text())
    content = view["content"]
    assert content.count("不构成法律意见") == 1
    # 长文免责块（grounding 唯一来源）不落到用户层
    assert "也不构成律师意见" not in content
    assert "效力未核验" in content
    assert "仅供参考" not in content


def test_disclaimer_is_italic_last_paragraph_not_blockquote() -> None:
    view = answer_view(_answer(), full_disclaimer=disclaimer_text())
    content = view["content"]
    last = content.strip().split("\n\n")[-1]
    assert last == f"*{DISCLAIMER_TEMPLATE}*"
    assert not last.startswith(">")


def test_disclaimer_line_content() -> None:
    assert disclaimer_line() == DISCLAIMER_TEMPLATE
    assert len(DISCLAIMER_TEMPLATE) <= 48
    assert "不构成法律意见" in DISCLAIMER_TEMPLATE
    assert "效力未核验" in DISCLAIMER_TEMPLATE


def test_answer_view_keeps_existing_disclaimer_single() -> None:
    """正文里已有免责表述时不再追加第二条。"""
    ans = _answer(answer_md="结论：属于夫妻共同债务。\n\n> 不构成法律意见。")
    view = answer_view(ans)
    assert view["content"].count("不构成法律意见") == 1


def test_answer_view_order_status_body_trust_disclaimer() -> None:
    view = answer_view(_answer(mode="mock"), full_disclaimer=disclaimer_text())
    content = view["content"]
    i_status = content.index("演示模式")
    i_body = content.index("结论：属于夫妻共同债务")
    i_trust = content.index("可信度：● 证据充分")
    i_disc = content.index("不构成法律意见")
    assert i_status < i_body < i_trust < i_disc


def test_answer_view_element_order_fixed() -> None:
    """F-06：引用卡在前，诊断明细只在 debug 且永远排最后。"""
    user_view = answer_view(_answer(), full_disclaimer=disclaimer_text())
    assert [e["kind"] for e in user_view["elements"]] == ["citation_source"]

    debug_view = answer_view(_answer(), debug=True, full_disclaimer=disclaimer_text())
    assert [e["kind"] for e in debug_view["elements"]] == ["citation_source", "debug"]
    assert debug_view["elements"][-1]["name"] == DEBUG_CARD_NAME

    again = answer_view(_answer(), debug=True, full_disclaimer=disclaimer_text())
    assert [e["name"] for e in again["elements"]] == [e["name"] for e in debug_view["elements"]]


def test_answer_view_weak_answer_downgrades_cards() -> None:
    """§2.7：非高置信（弱证据 / 拒答）时卡片降权为「可能相关」。"""
    weak = _answer(qa_confidence=_qa(band="low", score=39))
    kinds = [e["kind"] for e in answer_view(weak)["elements"]]
    assert kinds and all(k == "citation_related" for k in kinds)
    assert answer_view(weak)["elements"][0]["name"].startswith(CARD_PREFIX_RELATED)

    refused = _answer(refused=True, qa_confidence=_qa(band="low"))
    assert all(e["kind"] == "citation_related" for e in answer_view(refused)["elements"])


def test_answer_view_user_mode_has_no_internal_symbols() -> None:
    ans = _answer(mode="mock", qa_confidence=_qa(band="low", score=39))
    view = answer_view(ans, full_disclaimer=disclaimer_text())
    text = view["content"] + "\n".join(e["name"] + e["content"] for e in view["elements"])
    assert find_internal_symbols(text) == []
    assert "质检明细" not in text


def test_answer_view_debug_mode_has_diagnostics() -> None:
    view = answer_view(_answer(), debug=True, full_disclaimer=disclaimer_text())
    text = view["content"] + "\n".join(e["name"] + e["content"] for e in view["elements"])
    assert "78/100" in text
    assert "calibrated" in text
    assert "trace:" in text
    assert FOOTER_NOTE in text


def test_answer_view_empty_and_garbage() -> None:
    assert answer_view(None) == {"content": "", "elements": [], "actions": []}
    view = answer_view({"answer_md": "只有正文", "mode": "mock"})
    assert "只有正文" in view["content"]
    assert view["content"].count("不构成法律意见") == 1


def test_answer_view_uses_citation_meta_for_scores() -> None:
    """scores 缺省时从 citation_meta 取支持度（诊断层可见）。"""
    view = answer_view(_answer(), debug=True)
    assert "检索支持度 0.39" in view["elements"][0]["content"]


# --------------------------------------------------------------------------- #
# §2.8 反馈 / 换个说法 / 追问
# --------------------------------------------------------------------------- #
def test_followups_only_from_citations() -> None:
    items = followups(_answer())
    assert 0 < len(items) <= 2
    assert "第一千零六十四条" in items[0]
    assert followups({"citations": []}) == []
    assert followups(None) == []


def test_action_specs_order_and_labels() -> None:
    specs = action_specs(_answer(), "夫妻共同债务怎么认定？")
    names = [s["name"] for s in specs]
    labels = [s["label"] for s in specs]
    assert names[:3] == ["feedback_up", "feedback_down", "rephrase"]
    assert labels[:3] == ["有帮助", "没帮助", "换个说法"]
    assert all(n.startswith("followup_") for n in names[3:])
    assert len(names[3:]) <= 2
    assert all(lbl.startswith("追问：") for lbl in labels[3:])
    assert all(s["icon"] for s in specs)
    assert specs[0]["payload"]["q"] == "夫妻共同债务怎么认定？"
    assert find_internal_symbols(" ".join(labels)) == []


# --------------------------------------------------------------------------- #
# 诊断层明细 / 脚注
# --------------------------------------------------------------------------- #
def test_footer_renders_score_and_verification() -> None:
    out = confidence_footer({"qa_confidence": _qa()})
    assert "78/100" in out
    assert "引用可核验 75%" in out
    assert "证据支持 0.21" in out
    assert FOOTER_NOTE in out


def test_footer_accepts_bare_qa_confidence() -> None:
    assert "78/100" in confidence_footer(_qa())


def test_footer_refused_does_not_fabricate_verification() -> None:
    qa = _qa(score=12, band="low", components={"citations_total": 0}, refused=True)
    out = confidence_footer({"qa_confidence": qa})
    assert "12/100" in out
    assert "无引用" in out
    assert "100%" not in out


def test_footer_missing_returns_empty() -> None:
    assert confidence_footer(None) == ""
    assert confidence_footer({}) == ""
    assert confidence_footer({"mode": "live"}) == ""
    assert confidence_footer({"qa_confidence": None}) == ""
    assert confidence_footer({"qa_confidence": {"band": "high"}}) == ""
    assert confidence_footer("nonsense") == ""  # type: ignore[arg-type]


def test_footer_bad_types_do_not_crash() -> None:
    assert confidence_footer({"score": "not-int", "band": "high"}) == ""
    out = confidence_footer({"score": 50, "band": "weird", "components": {}})
    assert "50/100" in out


def test_qa_detail_lists_weights_and_basis() -> None:
    out = qa_detail(_qa())
    assert "78/100" in out
    assert "coverage" in out
    assert "calibrated" in out
    assert qa_detail(None) == ""


# --------------------------------------------------------------------------- #
# 调试开关 / 首屏
# --------------------------------------------------------------------------- #
def test_debug_from_env_defaults_off() -> None:
    assert debug_from_env(None) is False
    assert debug_from_env("") is False
    assert debug_from_env("0") is False
    assert debug_from_env("true") is True
    assert debug_from_env("1") is True
    assert debug_from_env("ON") is True


def test_debug_banner_keeps_fingerprint_only_in_debug() -> None:
    banner = debug_banner_md(config_fingerprint="len=23 tail ****", mock=True)
    assert "诊断模式" in banner
    assert "Mock 模式" in banner
    assert "/debug" in banner


def test_starters_are_four_distinct_questions() -> None:
    assert len(STARTERS) == 4
    labels = [label for label, _ in STARTERS]
    assert len(set(labels)) == 4
    for label, message in STARTERS:
        assert label.strip() and message.strip()
        assert len(label) <= 16
        assert find_internal_symbols(label) == []


def test_first_screen_copy_matches_custom_js() -> None:
    """首屏标题/一行说明/演示横幅只应该有一份文案：常量与 public/custom.js 必须一致。"""
    js = (Path(__file__).resolve().parent.parent / "public" / "custom.js").read_text(
        encoding="utf-8"
    )
    assert FIRST_SCREEN_TITLE in js
    assert FIRST_SCREEN_TAGLINE in js
    assert "演示模式 · 未接入生成模型" in js
    assert "不构成法律意见" in FIRST_SCREEN_TAGLINE
    assert "效力未核验" in FIRST_SCREEN_TAGLINE


# --------------------------------------------------------------------------- #
# 免责文案一致性（grounding 唯一来源 vs 用户层精简版）
# --------------------------------------------------------------------------- #
def test_disclaimer_line_and_grounding_text_agree() -> None:
    """两处文案必须同时声明「不构成法律意见」与「效力未核验」，避免口径漂移。"""
    full = disclaimer_text()
    short = disclaimer_line()
    for text in (full, short):
        assert "不构成法律意见" in text
        assert "效力未核验" in text
    assert len(short) <= 48


# --------------------------------------------------------------------------- #
# 界面去噪（CLI/评测口径不动）
# --------------------------------------------------------------------------- #
def test_scrub_internal_markers_drops_mock_and_card_hint() -> None:
    body = (
        "（Mock 模式：未接入生成模型，以下为检索到的最相关条文，非生成式作答。）\n\n"
        "**第一千零六十四条**（第5编）：正文\n\n如需完整条文，请查看下方引用卡片。"
    )
    out = scrub_internal_markers(body)
    assert "Mock 模式" not in out
    assert "如需完整条文" not in out
    assert "第一千零六十四条" in out
    assert "\n\n\n" not in out
    assert scrub_internal_markers("") == ""


def test_answer_view_hides_mock_marker_from_body() -> None:
    ans = _answer(
        mode="mock",
        answer_md="（Mock 模式：未接入生成模型，以下为检索到的最相关条文，非生成式作答。）\n\n结论正文。",
    )
    content = answer_view(ans, full_disclaimer=disclaimer_text())["content"]
    # 正文里的机器标记被隐去；状态条用的是「演示模式」，全页不再出现「Mock 模式」
    assert "Mock 模式" not in content
    assert "演示模式" in content
    assert "结论正文" in content
