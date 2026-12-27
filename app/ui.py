"""Chainlit 单页聊天界面（S4）。

启动: chainlit run app/ui.py
- 流式输出；工具调用以 cl.Step 展示轨迹（query/命中条号/分数）。
- 引用在回答底部以小卡片（cl.Text, display="inline"）横向堆叠展示，可展开看全文与来源。
- 首屏与每条回答均含免责声明（G-03）；Mock 模式醒目标识（AC-4.4）。
- 输入 /clear 或「清空」重开会话（AC-4.5 多轮 / 不串味）。
- 页面右上角 settings（cl.ChatSettings）：base_url / api_key / model /
  max_input_tokens / max_tokens / temperature / extra_json。
  优先级：UI 运行时配置 > 环境变量/.env（落盘 .omatelier/ui_settings.json，0600）。
- 回答底部追加「内部质检分」脚注 + 明细元素（启发式，非校准概率）。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import chainlit as cl  # noqa: E402

from app import corpus, present  # noqa: E402
from app.agent import Session, run_turn  # noqa: E402
from app.config import Config, get_config, validate_backend  # noqa: E402
from app.settings import (  # noqa: E402
    apply_runtime_settings,
    mask_config,
    parse_settings_update,
    save_runtime_settings,
)

cfg = get_config()
validate_backend(cfg)  # QD-09：不支持的检索后端在**启动时**即报错，不静默降级

_DISCLAIMER_BANNER = (
    "⚠️ **免责声明**：本助手仅依据《中华人民共和国民法典》条文作答，"
    "**不构成法律意见或律师意见**；条文为 2020-05-28 颁布原文，**效力未核验**。"
)

_SETTINGS_NOTE = (
    "该配置优先级高于 .env，已持久化到本机 `.omatelier/ui_settings.json`（权限 0600）。"
    "API Key 留空 = 沿用现有配置/文件值；如需彻底清除，删除该文件或调用 "
    "`app.settings.clear_runtime_settings()`。"
)


def _effective_cfg() -> Config:
    """当前会话的有效配置：UI 运行时配置 > 环境变量/.env。"""
    current = cl.user_session.get("cfg")
    if isinstance(current, Config):
        return current
    runtime = apply_runtime_settings(get_config())
    cl.user_session.set("cfg", runtime)
    return runtime


def _settings_inputs(cfg: Config) -> list:
    """构建设置面板字段（api_key 永远不回填明文）。"""
    extra_initial = ""
    if cfg.extra:
        try:
            extra_initial = json.dumps(cfg.extra, ensure_ascii=False)
        except (TypeError, ValueError):
            extra_initial = ""
    widgets = cl.input_widget
    return [
        widgets.TextInput(
            id="base_url",
            label="API base_url",
            initial=cfg.base_url,
            placeholder="https://api.deepseek.com/v1",
        ),
        widgets.TextInput(
            id="api_key",
            label="API Key（留空 = 沿用现有配置/文件值）",
            initial="",
            placeholder="留空则不修改；仅写入本机 .omatelier/ui_settings.json（0600）",
        ),
        widgets.TextInput(
            id="model",
            label="模型",
            initial=cfg.model,
            placeholder="deepseek-flash",
        ),
        widgets.Slider(
            id="max_input_tokens",
            label="上下文 / prompt 预算（token）",
            initial=float(cfg.max_input_tokens),
            min=2000,
            max=32000,
            step=500,
            description="超出预算会从最早的消息起裁剪。",
        ),
        widgets.Slider(
            id="max_tokens",
            label="补全上限 max_tokens（0 = 不发送该参数）",
            initial=float(cfg.max_tokens),
            min=0,
            max=8192,
            step=128,
        ),
        widgets.Slider(
            id="temperature",
            label="temperature",
            initial=float(cfg.temperature),
            min=0,
            max=1,
            step=0.1,
        ),
        widgets.TextInput(
            id="extra_json",
            label="附加参数 JSON（可选，仅标量值）",
            initial=extra_initial,
            placeholder='{"top_p": 0.9, "presence_penalty": 0.1}',
            multiline=True,
        ),
    ]


async def _send_chat_settings(cfg: Config) -> None:
    try:
        await cl.ChatSettings(_settings_inputs(cfg)).send()
    except Exception:  # noqa: BLE001 - 设置面板异常不应阻断聊天
        pass


async def _send_banner(cfg: Config) -> None:
    if cfg.mock:
        await cl.Message(
            content=(
                "## 🧪 Mock 模式\n"
                "未检测到 `DEEPSEEK_API_KEY`（或未在设置里填写 API Key），**未接入生成模型**；"
                "检索链路真实运行，回答为条文摘要模板，仅供演示。\n"
                "可在右上角 ⚙️ 设置中填写 base_url / api_key / model 后继续使用。\n\n"
                + _DISCLAIMER_BANNER
            )
        ).send()
    else:
        await cl.Message(
            content=(
                "## 民法典条文咨询助手\n"
                + _DISCLAIMER_BANNER
                + f"\n\n当前配置：`{mask_config(cfg)}`"
            )
        ).send()


@cl.on_chat_start
async def on_chat_start() -> None:
    cl.user_session.set("session", Session())
    runtime_cfg = apply_runtime_settings(get_config())
    cl.user_session.set("cfg", runtime_cfg)
    await _send_chat_settings(runtime_cfg)
    await _send_banner(runtime_cfg)


@cl.on_settings_update
async def on_settings_update(settings: dict) -> None:
    """校验 → 落盘（0600）→ 生效（写入会话 cfg）→ 脱敏确认。"""
    parsed, errors, warnings = parse_settings_update(settings or {})
    if errors:
        await cl.Message(
            content="⚠️ **设置未保存**（本次会话配置保持不变）：\n- " + "\n- ".join(errors)
        ).send()
        return

    saved = save_runtime_settings(parsed)
    new_cfg = apply_runtime_settings(get_config(), parsed)
    try:
        validate_backend(new_cfg)
    except RuntimeError as exc:
        await cl.Message(content=f"⚠️ **设置未生效**：{exc}").send()
        return

    cl.user_session.set("cfg", new_cfg)

    lines = ["⚙️ **设置已更新**", f"`{mask_config(new_cfg)}`"]
    if warnings:
        lines.append("\n" + "\n".join(f"- ⚠️ {w}" for w in warnings))
    lines.append(
        "\n"
        + (
            _SETTINGS_NOTE
            if saved
            else "⚠️ 未能写入本机配置文件（目录不可写），本次会话仍使用内存中的配置。"
        )
    )
    if new_cfg.mock:
        lines.append("\n🧪 当前为 **Mock 模式**（无 API Key）：检索真实执行，回答为模板化摘要。")
    await cl.Message(content="\n".join(lines)).send()


def _confidence_detail(qc: dict) -> str:
    """质检分明细（components + 权重 + 标注）。"""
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
    lines.append(
        "\n> 启发式估算，非校准概率；历史 L1 端到端正确率抽样 0.7778（n=9，ADVISORY）"
        "仅作整体参考基线，不代表单条答案的校准概率。"
    )
    return "\n".join(lines)


@cl.on_message
async def on_message(message: cl.Message) -> None:
    text = (message.content or "").strip()
    if text in ("/clear", "清空", "重开"):
        cl.user_session.set("session", Session())
        await cl.Message(content="已清空当前会话上下文，可开始新问题。").send()
        return

    session: Session = cl.user_session.get("session") or Session()
    cfg = _effective_cfg()
    msg = cl.Message(content="")
    await msg.send()

    try:
        answer, trace = await cl.make_async(run_turn)(text, session=session, cfg=cfg)
    except FileNotFoundError:
        await cl.Message(
            content="索引不存在，请先运行 `python scripts/build_index.py`。"
        ).send()
        return
    except Exception as exc:  # noqa: BLE001
        await cl.Message(
            content=f"处理失败：{type(exc).__name__}。请点击重试。"
        ).send()
        return

    # 流式输出
    body = answer["answer_md"]
    for i in range(0, len(body), 8):
        await msg.stream_token(body[i : i + 8])

    # 底部标注（保持既有 Mock / 低置信前缀语义）+ 内部质检脚注
    final_md = body
    if answer.get("mode") == "mock":
        final_md = "**[Mock 模式]** " + final_md
    if answer.get("confidence") == "low":
        final_md = "**[低置信度]** " + final_md
    footer = present.confidence_footer(answer)
    if footer:
        final_md = final_md + "\n\n" + footer

    # 引用小卡片：横向堆叠、可展开全文、可回溯（trace/来源/召回排名）
    scores = {
        meta.get("article_no"): meta.get("score")
        for meta in (answer.get("citation_meta") or [])
        if isinstance(meta, dict) and meta.get("score") is not None
    }
    cards = present.citation_cards(
        answer.get("citations"),
        answer.get("trace_id", ""),
        scores,
        text_lookup=corpus.article_text,
    )
    elements: list[cl.Element] = [
        cl.Text(name=card["name"], content=card["content"], display="inline")
        for card in cards
    ]
    qc = answer.get("qa_confidence")
    if isinstance(qc, dict) and qc:
        elements.append(
            cl.Text(name="质检分明细", content=_confidence_detail(qc), display="inline")
        )

    msg.content = final_md
    msg.elements = elements
    await msg.update()

    # 工具调用轨迹
    for s in trace.steps:
        async with cl.Step(name=f"step {s['step']} · {s['tool']}", type="tool") as step:
            step.input = json.dumps(s.get("args", {}), ensure_ascii=False)
            step.output = (
                f"ok={s['ok']}  hits={s.get('hits')}  "
                f"top_score={s.get('top_score')}  {s.get('elapsed_ms')}ms"
            )

    if answer.get("error"):
        await cl.Message(
            content=f"生成模型暂不可用（{answer['error'].get('code')}），已降级为检索结果直出。"
        ).send()

    cl.user_session.set("session", session)
