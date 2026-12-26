"""Chainlit 单页聊天界面（S4）。

启动: chainlit run app/ui.py
- 流式输出；工具调用以 cl.Step 展示轨迹（query/命中条号/分数）。
- 引用以可展开卡片（cl.Text）展示 article_label + context_header + 原文。
- 首屏与每条回答均含免责声明（G-03）；Mock 模式醒目标识（AC-4.4）。
- 输入 /clear 或「清空」重开会话（AC-4.5 多轮 / 不串味）。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import chainlit as cl  # noqa: E402

from app import corpus  # noqa: E402
from app.agent import Session, run_turn  # noqa: E402
from app.config import get_config, validate_backend  # noqa: E402

cfg = get_config()
validate_backend(cfg)  # QD-09：不支持的检索后端在**启动时**即报错，不静默降级

_DISCLAIMER_BANNER = (
    "⚠️ **免责声明**：本助手仅依据《中华人民共和国民法典》条文作答，"
    "**不构成法律意见或律师意见**；条文为 2020-05-28 颁布原文，**效力未核验**。"
)


@cl.on_chat_start
async def on_chat_start() -> None:
    cl.user_session.set("session", Session())
    if cfg.mock:
        await cl.Message(
            content=(
                "## 🧪 Mock 模式\n"
                "未检测到 `DEEPSEEK_API_KEY`，**未接入生成模型**；"
                "检索链路真实运行，回答为条文摘要模板，仅供演示。\n\n"
                + _DISCLAIMER_BANNER
            )
        ).send()
    else:
        await cl.Message(content="## 民法典条文咨询助手\n" + _DISCLAIMER_BANNER).send()


@cl.on_message
async def on_message(message: cl.Message) -> None:
    text = (message.content or "").strip()
    if text in ("/clear", "清空", "重开"):
        cl.user_session.set("session", Session())
        await cl.Message(content="已清空当前会话上下文，可开始新问题。").send()
        return

    session: Session = cl.user_session.get("session") or Session()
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

    # 引用卡片（可展开全文）
    elements = []
    for c in answer["citations"]:
        full = corpus.article_text(c["article_no"]) or c["snippet"]
        elements.append(
            cl.Text(
                name=f"{c['article_label']}　{c['context_header']}",
                content=full,
                display="side",
            )
        )
    msg.elements = elements
    if answer.get("mode") == "mock":
        msg.content = "**[Mock 模式]** " + body
    if answer.get("confidence") == "low":
        msg.content = "**[低置信度]** " + (msg.content or body)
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
