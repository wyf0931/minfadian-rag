"""Chainlit 单页聊天界面（S4）。

启动: chainlit run app/ui.py

分层（UX_AUDIT.md §5）：
- **用户层（默认）**：正文 → 法条原文卡片 → 一行免责 + 三档可信度；不含 trace /
  文件名 / 召回排名 / 支持度 / 权重 / coverage / basis / calibrated / 工具名。
- **诊断层（可选）**：会话内 `/debug` 或环境变量 `UI_DEBUG=1` 开启后，才有工具 Steps、
  引用卡溯源信息、质检分明细与 ⚙️ 设置面板（默认不发送设置元素 → 入口不出现）。

其它：
- 首屏交给 Chainlit 原生欢迎屏（`#starters` 示例问题）；`chainlit.md` 置空 → 「说明」按钮消失。
- 输入 /clear 或「清空」重开会话（AC-4.5 多轮 / 不串味）；页面右上角设置（`cl.ChatSettings`）
  仅在诊断模式可用：base_url / api_key / model / max_input_tokens / max_tokens /
  temperature / extra_json。优先级：UI 运行时配置 > 环境变量/.env。
- 免责声明的合规口径唯一来源是 `app.grounding.disclaimer_text()`；用户层只渲染其精简版
  （`app.present.disclaimer_line`），单条回答「不构成法律意见」出现 1 次（F-02）。
- 等待体验（R1/R2）：`run_turn` 仍在 worker 线程跑，通过 `on_progress`（阶段）与
  `on_delta`（token）把事件投递到事件循环里**同一条** assistant 消息：先显示
  「⏳ 正在…（省略号动效）」，进入生成阶段后逐 token 追加；返回后用 `answer_view` 的
  渲染结果统一覆盖（grounding 可能拒答/重写，流式文本只作过程展示）。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import chainlit as cl  # noqa: E402

from app import corpus, grounding, present  # noqa: E402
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


def _mark_frontend_flags(mock: bool, debug: bool = False) -> None:
    """给 `custom_js` 的 script 标签挂前端需要的运行态标记（HTML 属性，不写文件/不泄密钥）。

    Chainlit 2.12 把 `custom_js_attributes` 原样拼进 `<script>`（`server.py:412`），
    因此 `data-ux-mock="1"` / `data-ux-debug="1"` 可作为**唯一**让首屏横幅与诊断卡
    知道「当前运行态」的信使：用消息横幅会让 `#welcome-screen`（连同 4 个 Starter）
    整体卸载（第一批已证实），而 `?debug=1` 在后端拿不到查询串。
    """
    if not mock and not debug:
        return
    try:
        ui = cl.config.config.ui
        attrs = (ui.custom_js_attributes or "").strip()
        if mock and "data-ux-mock" not in attrs:
            attrs = (attrs + ' data-ux-mock="1"').strip()
        if debug and "data-ux-debug" not in attrs:
            attrs = (attrs + ' data-ux-debug="1"').strip()
        ui.custom_js_attributes = attrs
    except Exception:  # noqa: BLE001 - 标记失败只影响首屏/诊断样式，不阻断聊天
        pass


_mark_frontend_flags(cfg.mock, present.debug_from_env(os.getenv("UI_DEBUG")))

_SETTINGS_NOTE = (
    "该配置优先级高于 .env，已持久化到本机 `.omatelier/ui_settings.json`（权限 0600）。"
    "API Key 留空 = 沿用现有配置/文件值；如需彻底清除，删除该文件或调用 "
    "`app.settings.clear_runtime_settings()`。"
)

_DEBUG_OFF_NOTE = (
    "🔧 诊断模式已关闭：后续回答只保留正文、法条原文与三档可信度。"
    "（⚙️ 设置入口需新建对话后才会收起。）"
)

_DEBUG_COMMAND = "/debug"


def _debug_from_env() -> bool:
    """`UI_DEBUG=1` → 默认开启诊断层（面向开发/内部演示的逃生口）。"""
    return present.debug_from_env(os.getenv("UI_DEBUG"))


def _set_debug(enabled: bool) -> None:
    cl.user_session.set("debug", bool(enabled))


def _is_debug() -> bool:
    """当前会话是否处于诊断模式（未初始化时回落到 `UI_DEBUG`）。"""
    current = cl.user_session.get("debug")
    if isinstance(current, bool):
        return current
    default = _debug_from_env()
    _set_debug(default)
    return default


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
            placeholder="留空则不修改（仅写入本机 0600 文件）",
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
    """仅在诊断模式发送：不发送时 Chainlit 前端不渲染 ⚙️ 入口（F-11）。"""
    try:
        await cl.ChatSettings(_settings_inputs(cfg)).send()
    except Exception:  # noqa: BLE001 - 设置面板异常不应阻断聊天
        pass


async def _send_debug_banner(cfg: Config) -> None:
    await cl.Message(
        content=present.debug_banner_md(config_fingerprint=mask_config(cfg), mock=cfg.mock)
    ).send()


@cl.set_starters
async def set_starters(
    user: cl.User | None = None, language: str | None = None
) -> list[cl.Starter]:
    """首屏示例问题（F-07）；文案单一来源 = `present.STARTERS`。"""
    return [cl.Starter(label=label, message=message) for label, message in present.STARTERS]


@cl.on_chat_start
async def on_chat_start() -> None:
    cl.user_session.set("session", Session())
    runtime_cfg = apply_runtime_settings(get_config())
    cl.user_session.set("cfg", runtime_cfg)
    _set_debug(_debug_from_env())
    if _is_debug():
        # 诊断模式：横幅（含配置指纹）+ ⚙️ 设置面板
        await _send_chat_settings(runtime_cfg)
        await _send_debug_banner(runtime_cfg)
    # 用户层不发送任何首屏消息：保留 Chainlit 原生欢迎屏（标题/示例问题由 Starter 渲染），
    # 也避免出现「Mock 大标题 + 免责堆叠」与非调试态的配置指纹（F-02 / F-07）。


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


@cl.on_message
async def on_message(message: cl.Message) -> None:
    text = (message.content or "").strip()
    if text in ("/clear", "清空", "重开"):
        cl.user_session.set("session", Session())
        await cl.Message(content="已清空当前会话上下文，可开始新问题。").send()
        return

    if text == _DEBUG_COMMAND or text.startswith(_DEBUG_COMMAND + " "):
        await _toggle_debug(text)
        return

    await _respond(text)


# 阶段 loading 的省略号节拍（秒）：只驱动**纯文本**动效，不引入新的 DOM/CSS 依赖。
_LOADING_TICK_SECONDS = 0.7


class _TurnUI:
    """把 worker 线程投递的进度/流式事件渲染到同一条 assistant 消息上。

    单写者约定：只有本对象（运行在事件循环里）碰 `msg`；worker 线程只往 `asyncio.Queue`
    投递事件，因此不存在跨线程竞态。
    """

    def __init__(self, msg: cl.Message) -> None:
        self.msg = msg
        self.phase_text = ""
        self._dots = 0
        self.streaming = False  # 正文 token 是否已开始输出
        self._filter = present.CitationFenceFilter()

    def loading_text(self) -> str:
        if not self.phase_text:
            return ""
        return f"{self.phase_text}{'…' * max(1, self._dots)}"

    async def progress(self, event: dict) -> None:
        """阶段切换：更新同一条消息的 loading 文案（正文已开始流式后不再覆盖）。"""
        text = present.progress_text(event)
        if not text:
            return
        self.phase_text = text
        if self.streaming:
            return
        self._dots = 1
        self.msg.content = self.loading_text()
        await self.msg.update()

    async def tick(self) -> None:
        """省略号动效：load 期间让界面始终在动（无 CSS、无新选择器）。"""
        if self.streaming or not self.phase_text:
            return
        self._dots = self._dots % 3 + 1
        self.msg.content = self.loading_text()
        await self.msg.update()

    async def delta(self, chunk: str) -> None:
        """token 流：围栏块（```citations）在到达用户之前就被过滤掉（R4）。"""
        visible = self._filter.feed(chunk)
        if not visible:
            return
        if not self.streaming:
            self.streaming = True
            self.msg.content = ""  # 清掉 loading 文案，正文从空开始
        await self.msg.stream_token(visible)


async def _pump_turn(queue: asyncio.Queue[tuple[str, object]], ui: _TurnUI) -> None:
    """事件循环侧消费者：处理进度/流式事件，空闲时推进省略号动效。"""
    while True:
        try:
            kind, payload = await asyncio.wait_for(queue.get(), timeout=_LOADING_TICK_SECONDS)
        except TimeoutError:
            await ui.tick()
            continue
        if kind == "delta":
            await ui.delta(str(payload))
        else:
            await ui.progress(payload if isinstance(payload, dict) else {})


async def _drain_turn(
    queue: asyncio.Queue[tuple[str, object]], ui: _TurnUI, pump: asyncio.Task[None]
) -> None:
    """`run_turn` 返回后追平最后一小段事件，再停掉消费者（避免丢尾包/重复渲染）。"""
    await asyncio.sleep(0)  # 让 call_soon_threadsafe 排队的回调先跑完
    while not queue.empty():
        kind, payload = queue.get_nowait()
        if kind == "delta":
            await ui.delta(str(payload))
        else:
            await ui.progress(payload if isinstance(payload, dict) else {})
    pump.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await pump


async def _respond(text: str) -> None:
    """执行一轮问答并渲染（`on_message` 与 Action 回调共用同一条链路）。"""
    session: Session = cl.user_session.get("session") or Session()
    cfg = _effective_cfg()
    debug = _is_debug()
    cl.user_session.set("last_question", text)
    msg = cl.Message(content="")
    await msg.send()

    # R3：run_turn 仍跑在 worker 线程（cl.make_async）；回调必须跨线程安全地回到事件循环，
    # 这里用「call_soon_threadsafe 投递 + 事件循环内单写者消费」的方式，避免竞态与阻塞。
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[tuple[str, object]] = asyncio.Queue()
    ui = _TurnUI(msg)

    def on_progress(event: dict) -> None:
        loop.call_soon_threadsafe(queue.put_nowait, ("progress", event))

    def on_delta(chunk: str) -> None:
        if chunk:
            loop.call_soon_threadsafe(queue.put_nowait, ("delta", chunk))

    pump = asyncio.create_task(_pump_turn(queue, ui))
    answer: dict | None = None
    trace = None
    failure: Exception | None = None
    try:
        answer, trace = await cl.make_async(run_turn)(
            text, session=session, cfg=cfg, on_progress=on_progress, on_delta=on_delta
        )
    except Exception as exc:  # noqa: BLE001 - 统一在下方给出用户可读提示
        failure = exc
    finally:
        await _drain_turn(queue, ui, pump)

    if failure is not None or answer is None:
        if isinstance(failure, FileNotFoundError):
            await cl.Message(
                content="索引不存在，请先运行 `python scripts/build_index.py`。"
            ).send()
        else:
            name = type(failure).__name__ if failure is not None else "Unknown"
            await cl.Message(content=f"处理失败：{name}。请点击重试。").send()
        return

    # 展示层：状态条（仅异常）→ 正文 → 三档可信度 → 一行禁忌；
    # 元素顺序固定：降权卡 → 引用卡（→ 诊断明细，仅 debug）。
    view = present.answer_view(
        answer,
        debug=debug,
        full_disclaimer=grounding.disclaimer_text(),
        promulgated_at=corpus.corpus_version().get("promulgated_at"),
        text_lookup=corpus.article_text,
        meta_lookup=corpus.load_articles().get,
        question=text,
    )
    final_md = view["content"]

    # 收尾覆盖（**必需**）：grounding 可能重写、拒答或换成低置信模板，界面一律以
    # answer_view 的最终渲染为准——流式过程中出现的任何文本（含被过滤前的片段）都被覆盖。
    msg.content = final_md
    # UI_SPEC §2.8：反馈 / 换个说法 / 追问（≤ 2）——随 update 一并下发
    msg.actions = _build_actions(view["actions"])
    await msg.update()

    # F-06：元素必须**按列表顺序逐个发送**。
    # 不能用 `msg.elements = [...]` + `update()`：2.12 的 `Message.update()` 会
    # `asyncio.gather(*[el.send(...)])` 并发发送，元素到达顺序（= 前端 append 顺序）
    # 不确定 → 实测同一问题三次得到三种卡片顺序。逐个 `await` 即可固定。
    for item in view["elements"]:
        element = cl.Text(name=item["name"], content=item["content"], display="inline")
        await element.send(for_id=msg.id)

    # 工具调用轨迹：仅诊断模式创建 Step（非诊断态不产生任何工具名/入参可见文本）
    if debug:
        for s in trace.steps:
            async with cl.Step(name=f"step {s['step']} · {s['tool']}", type="tool") as step:
                step.input = json.dumps(s.get("args", {}), ensure_ascii=False)
                step.output = (
                    f"ok={s['ok']}  hits={s.get('hits')}  "
                    f"top_score={s.get('top_score')}  {s.get('elapsed_ms')}ms"
                )

    cl.user_session.set("session", session)


def _build_actions(specs: list[dict]) -> list:
    """present.action_specs 的 dict → `cl.Action`（纯映射，顺序不变）。"""
    out = []
    for spec in specs:
        out.append(
            cl.Action(
                name=str(spec.get("name") or ""),
                payload=dict(spec.get("payload") or {}),
                label=str(spec.get("label") or ""),
                icon=spec.get("icon") or None,
            )
        )
    return out


async def _feedback(action: cl.Action, verdict: str) -> None:
    """反馈 Action：会话内计数 + 一条短确认（A-31 同一模式）。"""
    counts = cl.user_session.get("feedback") or {}
    counts[verdict] = int(counts.get(verdict, 0)) + 1
    cl.user_session.set("feedback", counts)
    try:
        await action.remove()
    except Exception:  # noqa: BLE001 - 前端已回收时不报错
        pass
    note = "已记下：这条「有帮助」" if verdict == "up" else "已记下：这条「没帮助」"
    await cl.Message(content=f"{note}，谢谢反馈。").send()


@cl.action_callback("feedback_up")
async def on_feedback_up(action: cl.Action) -> None:
    await _feedback(action, "up")


@cl.action_callback("feedback_down")
async def on_feedback_down(action: cl.Action) -> None:
    await _feedback(action, "down")


@cl.action_callback("rephrase")
async def on_rephrase(action: cl.Action) -> None:
    """以同一问题 + 「请用更通俗的说法重答」重跑一轮。"""
    base = str((action.payload or {}).get("q") or cl.user_session.get("last_question") or "")
    try:
        await action.remove()
    except Exception:  # noqa: BLE001
        pass
    if not base:
        await cl.Message(content="请直接输入你想换说法的问题。").send()
        return
    await cl.Message(content=f"{base}（请用更通俗的说法重答）", type="user_message").send()
    await _respond(f"{base}（请用更通俗的说法重答）")


async def _followup(action: cl.Action) -> None:
    """追问 Action：把问题作为**用户消息**发出去（A-31），然后走正常流程。"""
    question = str((action.payload or {}).get("q") or "").strip()
    try:
        await action.remove()
    except Exception:  # noqa: BLE001
        pass
    if not question:
        return
    await cl.Message(content=question, type="user_message").send()
    await _respond(question)


@cl.action_callback("followup_1")
async def on_followup_1(action: cl.Action) -> None:
    await _followup(action)


@cl.action_callback("followup_2")
async def on_followup_2(action: cl.Action) -> None:
    await _followup(action)


async def _toggle_debug(text: str) -> None:
    """`/debug` 切换诊断层（`/debug on|off` 可显式指定）。"""
    arg = text[len(_DEBUG_COMMAND) :].strip().lower()
    current = _is_debug()
    if arg in {"on", "1", "开", "开启"}:
        enabled = True
    elif arg in {"off", "0", "关", "关闭"}:
        enabled = False
    else:
        enabled = not current
    _set_debug(enabled)

    if not enabled:
        await cl.Message(content=_DEBUG_OFF_NOTE).send()
        return

    cfg = _effective_cfg()
    await _send_chat_settings(cfg)
    await _send_debug_banner(cfg)
