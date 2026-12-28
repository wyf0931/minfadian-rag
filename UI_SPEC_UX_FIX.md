# UI_SPEC_UX_FIX.md — 体验修复设计规范（Chainlit 2.12 内可实现）

| 项 | 值 |
|---|---|
| 性质 | UI/UX Designer 出品，供 coder 直接实现；不含生产代码，不改 `app/` `public/` `.chainlit/` |
| 上游 | `UX_AUDIT.md` §5 / §6 / §8（DEC-U01~U04）；DOM 事实以 `.probe_qa/ui_audit/EVIDENCE.md` ② 与 `_deep_outline.txt` 为准 |
| 标注 | `[DOM]` = 实测过的选择器/结构；`[API]` = 在 chainlit 2.12 包源码中核实；`[待核验]` = 未实测、coder 实现时须先打点确认 |
| 范围 | 仅 Chainlit 能做的：CSS 变量、`custom_css`、`custom_js`、翻译、`@cl.set_starters`、`cl.Action`、config |

---

## 0. 设计原则与范围

### 0.1 三原则（复述 UX_AUDIT §5.1）

1. **答案先行，证据紧随，诊断沉底**：正文 → 依据（原文一跳可达）→ 状态（仅异常时）→ 一句免责 → 操作；诊断默认不可见。
2. **同一件事只说一次**：Mock / 低置信 / 生成失败 合并为一条状态条（互斥优先级：生成失败 > Mock > 低置信）；免责声明每条回答一次。
3. **用户语言，不出现机器内脏**：用户可见文本禁止 `trace`、`.jsonl`、`calibrated`、`basis`、`支持度 0.xx`、工具函数名、英文枚举。

### 0.2 Non-Goals（本规范明确不做）

- ❌ 双栏对照（左回答 / 右原文）——Chainlit 单列范式，留给迁移决策。
- ❌ 行内引用 chip 点击定位到卡片/款项——`[n]` 仅视觉标记（§2.2）。
- ❌ 像素稿之外的动效：只允许 `transition: background-color/border-color/box-shadow ≤150ms`、展开高度过渡 ≤200ms、`prefers-reduced-motion` 下全部关闭。
- ❌ 设置面板形态改造（只能隐藏入口）、多会话/导出/鉴权等新功能。
- ❌ 自建组件库 / 引入 daisyUI：Chainlit 前端是预编译产物，只能用 CSS 变量 + 选择器覆盖，不混入其他组件库。

### 0.3 已核实的实现边界（给 coder 的前提）

| 事实 | 来源 |
|---|---|
| Chainlit 主题变量在编译产物 `frontend/dist/assets/index-*.css` 中**有定义**：`--background --foreground --card --primary --secondary --destructive --muted --accent --border --input --text --ring` | grep 命中 `[API]` |
| **没有定义**：`--surface --main --scaffold --radius --success --warning --error --send` → 语义状态色必须用我们自己的变量（`--ux-*`），不能引用不存在的变量 | grep 无命中 `[API]` |
| 2.12 的 Starter API 是 **`@cl.set_starters`**（不是旧文档的 `set_chat_starters`），`Starter(label, message, command=None, icon=None)` | `chainlit/callbacks.py:254-276`、`types.py:289` `[API]` |
| Action 回调：`@cl.action_callback("name")` | `chainlit/callbacks.py:432` `[API]` |
| `<html lang="en">` 写死在 `frontend/dist/index.html`；主题切换后 `html.class="light"` | `index.html`、EVIDENCE ②a `[DOM]` |
| 主题变量作用域：`[待核验 #1]` 需 coder 在 DevTools 确认 `html.light` / `html.dark` 与默认（无类名）三种状态下 `--background` 的实际来源；本规范同时写 `:root`、`html.light`、`html.dark` 三段以兜底 | — |

---

## 1. 语义令牌

### 1.1 颜色（HSL 三元组，Chainlit 变量为「H S% L%」无 `hsl()` 包裹）

气质：**墨蓝 + 中性灰**（法律/严谨），去掉默认玫红。所有值写进 `public/stylesheet.css` 顶部（custom_css 在主题 CSS 之后加载，可覆盖）。

| 语义 | Chainlit 变量 | 浅色 `html.light` / `:root` | 深色 `html.dark` | 用途（实测绑定） |
|---|---|---|---|---|
| 背景 | `--background` | `220 20% 98%` | `222 20% 9%` | 页面底 `bg-[hsl(var(--background))]` `[DOM]` |
| 正文 | `--foreground` | `222 25% 14%` | `220 15% 92%` | 正文 `.prose` |
| 正文（别名） | `--text` | 同 foreground | 同 foreground | Chainlit 部分文本用 `--text` |
| 表面（卡片） | `--card` | `0 0% 100%` | `222 16% 14%` | 引用卡 `div.bg-card` `[DOM]`；composer `dark:bg-card` |
| 边框 | `--border` | `220 12% 84%` | `220 10% 24%` | 卡片 `border`、`hr bg-border`、Step 行 |
| 输入框边框 | `--input` | 同 border | 同 border | `textarea#chat-input.border-input` `[DOM]` |
| 次级底 | `--muted` | `220 14% 94%` | `220 12% 17%` | 头像占位 `bg-muted`、行内 code |
| 次级文字 | `--muted-foreground` | `220 10% 40%` | `220 8% 64%` | 出处行、免责、debug 文本 |
| 强调（主） | `--primary` | `222 47% 32%` | `217 80% 68%` | 发送按钮、focus 主按钮 `[待核验 #4：发送按钮实际绑定的变量]` |
| 强调前景 | `--primary-foreground` | `0 0% 100%` | `222 30% 10%` | 主按钮文字 |
| 强调（弱） | `--accent` | `220 16% 92%` | `220 10% 18%` | **用户气泡** `div.bg-accent` 与 composer `#message-composer.bg-accent` `[DOM]`；设为中性灰，气泡文字用 foreground |
| 强调前景 | `--accent-foreground` | `222 25% 20%` | `220 15% 92%` | 气泡文字 |
| 次级强调 | `--secondary` | `220 16% 92%` | `220 12% 20%` | 降权卡底（F-12） |
| 次级强调前景 | `--secondary-foreground` | `222 25% 20%` | `220 15% 90%` | 降权卡文字 |
| 危险 | `--destructive` | `0 68% 46%` | `0 72% 64%` | 生成失败状态条 |
| 焦点环 | `--ring` | `222 47% 45%` | `217 80% 68%` | `focus-visible:ring-ring`、`ring-ring` `[DOM]` |

**项目自有语义色**（Chainlit 无对应变量，前缀 `--ux-`，同样 H S% L%）：

| 语义 | 变量 | 浅色 | 深色 | 用途 |
|---|---|---|---|---|
| 成功 | `--ux-success` | `152 60% 32%` | `152 55% 62%` | 可信度「证据充分」色点/文字 |
| 警告 | `--ux-warning` | `32 90% 36%` | `38 90% 62%` | 低置信状态条、「可能找到相关条文」 |
| 危险 | `--ux-danger` | `0 68% 46%` | `0 72% 64%` | 生成失败、「没有找到依据」 |
| 信息（Mock） | `--ux-info` | `218 70% 40%` | `218 70% 66%` | Mock 横幅/状态条 |
| 成功底 | `--ux-success-bg` | `150 45% 94%` | `150 30% 14%` | 状态条底色 |
| 警告底 | `--ux-warning-bg` | `36 80% 94%` | `36 35% 14%` | 同上 |
| 危险底 | `--ux-danger-bg` | `0 60% 95%` | `0 35% 15%` | 同上 |
| 信息底 | `--ux-info-bg` | `218 60% 95%` | `218 40% 14%` | 同上 |
| 焦点环（备用） | `--ux-focus` | `222 47% 45%` | `217 80% 68%` | 自注入元素（复制按钮等）用，与 `--ring` 同值 |

对比度自查（WCAG AA，见 §3.3）。

### 1.2 字号 / 行高（4px 基）

| 阶 | 字号 / 行高 | 用途 |
|---|---|---|
| `text-hero` | 24 / 32（600） | 首屏标题（替代 30px `text-3xl`） |
| `text-body` | 16 / 24（400） | 回答正文（Chainlit 默认，不动） |
| `text-chip` | 14 / 20（600） | 引用 chip 标题、状态条标题 |
| `text-small` | 14 / 22（400） | 卡片正文（替代 13.6px）、状态条正文、可信度 |
| `text-caption` | 13 / 20（400） | 出处行、免责声明、debug 层 |

### 1.3 间距 / 圆角 / 其他

| 令牌 | 值 | 用途 |
|---|---|---|
| `space-1` ~ `space-6` | 4 / 8 / 12 / 16 / 24 / 32 px | 全部内边距取自此阶 |
| `radius-sm` | 8px | chip、状态条、按钮 |
| `radius-md` | 12px | 引用卡（Chainlit `rounded-lg` 实为 8px，覆盖为 12px） |
| `radius-pill` | 999px | 可信度色点、Mock 横幅标签 |
| 边框 | 1px `hsl(var(--border))`；展开态 1px `hsl(var(--ux-focus))` | — |
| 阴影 | 静止 0；展开态 `0 4px 16px hsl(220 20% 20% / 0.12)` | — |
| 动效 | 150ms ease（颜色/边框）；200ms ease-out（高度）；`prefers-reduced-motion: reduce` 时 0ms | — |

---

## 2. 组件规范

每个组件给：状态矩阵 / 文案 / 令牌 / 实现锚点 / 验收断言。状态矩阵默认含 `default / hover / focus-visible / active / disabled`，有数据态的加 `loading / empty / error`。

### 2.0 custom_js 基础设施（所有需要 JS 的组件共用）

写一个 `public/custom.js`（`.chainlit/config.toml` → `custom_js = "/public/custom.js"`），只做三件事，全部 MutationObserver 驱动（观察 `#root`，`childList+subtree`），每次新消息挂载后对**新增节点**执行：

1. `document.documentElement.lang = "zh-CN"`；若 `location.search` 含 `debug=1` 或 `localStorage.ux_debug==="1"` → `document.documentElement.dataset.debug = "1"`。
2. 补 `aria-label`（§3.2 清单）。
3. 标注（tagging）：为卡片、状态条、可信度、Step 行打 `data-*` 属性，**不改文本、不移动节点**；并给引用卡挂 click/keydown 展开逻辑（§2.3）。

原则：JS 只打标与切换 `aria-expanded`，所有视觉由 CSS 按 `data-*` 决定；JS 失效时页面退化为「今天的静态 Card」（可读，只是不可折叠）。

---

### 2.1 首屏（空会话）

**结构（从上到下）**

| 区块 | 文案（定稿） | 实现 |
|---|---|---|
| Mock 细横幅（仅 Mock） | `演示模式 · 未接入生成模型，回答为条文摘要模板` | `on_chat_start` 中 Mock 时发送**首条助手消息**，内容 = 一行 markdown `> 演示模式 · …`；CSS 把 `.ai-message:first-of-type .prose > blockquote:first-child` 渲染为 32px 高细横幅（替代 30px 大标题）。不再出现 `h2`、API Key 说明、配置指纹 |
| 标题 | `民法典条文咨询助手` | 欢迎消息 markdown `# 民法典条文咨询助手` → 渲染为 `h1`（当前不存在 h1 `[DOM]`）；CSS 覆盖为 `text-hero`，去 `border-b` |
| 一行说明 | `基于《民法典》1260 条原文作答，不构成法律意见；条文效力未核验。` | 标题下一段 `text-small`，`--muted-foreground` |
| 4 个示例问题 | 见下 | `@cl.set_starters` `[API]`；Starter 渲染为输入框上方的按钮组 `[待核验 #3：2.12 Starter 的 DOM class，coder 首次运行时记录到 EVIDENCE 补充]` |
| 输入框 placeholder | `描述你的情况，例如「租房期间房东不退押金」` | 自定义翻译（`chainlit make translation` 生成项目 `translations/zh-CN.json`，改键 `chat.input.placeholder`，zh-CN 原值「在此输入您的消息...」`[API]`）`[待核验 #5：2.12 读取项目级翻译目录的路径]`；兜底：custom_js 设 `#chat-input.placeholder` |

**Starter 文案（label = 用户看到的短句；message = 实际发送）**

| label | message |
|---|---|
| 房东不退押金怎么办 | 租房到期后房东不退押金，民法典有什么规定？ |
| 夫妻一方借的钱要一起还吗 | 夫妻一方借的钱，另一方需要一起还吗？ |
| 老人去世后房子怎么分 | 老人去世后没有遗嘱，房子怎么分？ |
| 被邻居的狗咬了能要求赔偿吗 | 被邻居家的狗咬伤了，可以要求赔偿吗？ |

**外壳清理**（同属首屏）：删除 `chainlit.md` → `#readme-button` 消失；`[features.spontaneous_file_upload] enabled=false` → `#upload-button` 消失；隐藏 Chainlit 页脚 `div.watermark`（内容「大语言模型可能会犯错…」与我们免责重叠）。

**状态矩阵**

| 元素 | default | hover | focus-visible | active | 其他 |
|---|---|---|---|---|---|
| Starter 按钮 | 底 `--card`、边框 `--border`、`text-chip` | 底 `--secondary` | 2px `--ux-focus` 外环 + 2px offset | 底 `--secondary`，scale 0.98 | 发送后由 Chainlit 自行隐藏（empty 态不适用） |
| Mock 横幅 | 底 `--ux-info-bg`，左侧 3px `--ux-info` 竖条，`text-caption`，色 `--ux-info` | 无 | 无 | 无 | 非 Mock 时不渲染（不是隐藏） |
| 标题 / 说明 | — | — | — | — | — |

**实现锚点**：`div.ai-message .message-content .prose.lg\:prose-xl > h1`、`> p`；`blockquote:first-child`（规则：欢迎消息中**唯一允许**的 blockquote = Mock 横幅）。

**验收**：见 §5 A-01~A-08。

---

### 2.2 回答正文（结论先行）

**排版规则**（coder 在 `present.py` 生成 markdown 时保证）

1. 第 1 段 = 结论，≤ 3 句，句末带 `[1]` `[2]` 行内引用标记（纯文本，不渲染为链接）。
2. 第 2 段起 = 简要说明，≤ 2 段。
3. 不再在正文出现：「如需完整条文，请查看下方引用卡片」、`**[Mock 模式]**`、`**[低置信度]**` 前缀、任何 `blockquote`（blockquote 仅保留给状态条，见 §2.4）。
4. 正文后依次为：可信度行（§2.5）→ 免责行（§2.6）。Element（卡片）由 Chainlit 渲染在正文之后，因此**实际顺序 = 正文 → 可信度 → 免责 → 引用卡**；与 §5.3 概念图略有差异，属 Chainlit 结构限制，接受。

**视觉**：`.prose` 16/24 保持；`[n]` 标记样式：`text-caption`、色 `--primary`、`font-weight 600`、左右各 1px 间距，不可点击、无 hover、无 cursor 变化。实现：coder 输出 `` `[1]` ``（行内 code，Chainlit 渲染为 `code.relative.rounded.bg-muted…` `[DOM]`）→ CSS 覆盖：`.ai-message .message-content > div > div.prose:not(.inline-text) p code` → 去 `bg-muted` 底色、改色 `--primary`。

**状态矩阵**：静态文本，无交互态；`loading` = Chainlit 流式输出（不动）；`error` = 见 §2.4 生成失败。

**验收**：A-10 ~ A-12。

---

### 2.3 引用卡（F-01，核心）

**实测 DOM**（EVIDENCE ②e，`[DOM]`）：

```
div.flex.flex-col.gap-2                                   ← 卡片组（:has(.inline-text) 命中 3）
 └ div.rounded-lg.border.bg-card.text-card-foreground.shadow-sm   ← 单卡（无 data-state、无 button）
    ├ div.flex.flex-col.space-y-1.5.p-6 > div.text-2xl.font-semibold  ← 标题（24px）
    └ div.p-6.pt-0
       └ div.prose.lg:prose-xl.inline-text                            ← 正文
```

**方案选择**：`cl.Text(display="inline")` 是唯一能把 markdown 放进消息流的 Element，**保留**，不换 `cl.Text` 以外的形态；交互通过「固定标题前缀 + custom_js 打标 + CSS 折叠」实现。理由：标题前缀是我们自己控制的稳定 hook，不依赖 Tailwind 布局类。

**卡片内容约定**（coder，`present.citation_cards`）

| 字段 | 值 |
|---|---|
| `name`（标题） | `依据 · 第一千零六十四条 · 合同编 › 合同的订立`（三段：类型 · 条号 · 编 › 章，节过长时可省） |
| `content`（markdown） | 第 1 行：`第三编 合同 › 第一分编 通则 › 第二章 合同的订立 › 第五百六十三条`（完整出处，`text-caption`）；空行；第 2 段起：条文**全文**（逐字来自语料）；**不含** `来源:`/`支持度`/`召回排名`/`trace` 行 |
| 降权卡（§2.7） | `name` 前缀改为 `可能相关 ·` |

**JS 打标**（custom_js）：对每个 `.inline-text`：`card = el.closest('div.bg-card')`，`title = card.querySelector('.text-2xl')`；按 `title.textContent` 前缀设置 `card.dataset.cite = "source" | "related"`；对 `source`：`card.setAttribute("role","button")`、`tabindex="0"`、`aria-expanded="false"`、`aria-label = "展开依据：" + 条号`；在 `div.p-6.pt-0` 末尾追加 `<button class="ux-copy" aria-label="复制条文">复制</button>`；click / Enter / Space → 切换 `aria-expanded` 与 `data-open`，复制按钮 `navigator.clipboard.writeText(全文)`，成功后文案 1.5s 变「已复制」。

**状态矩阵**

| 状态 | 视觉 | 触发 |
|---|---|---|
| default（收起 chip） | 标题 `text-chip`，色 `--primary`；卡高 = 标题行（内边距 8/12）；正文 `div.p-6.pt-0` `display:none`；`radius-sm`；底 `--card`；边框 `--border`；右侧 `▸` 伪元素 | 默认 |
| hover | 底 `--secondary`；边框 `--secondary-foreground` 40%；`cursor:pointer` | `:hover`（仅 `[data-cite=source]`） |
| focus-visible | 2px `--ux-focus` 环 + 2px offset，边框 `--ux-focus` | `:focus-visible` |
| active | 底 `--secondary`，`transform: scale(0.995)` | `:active` |
| expanded | `aria-expanded="true"` / `[data-open]`：卡 `flex-basis:100%`（横排时独占一行），正文显示（无 max-height，全文可读），边框 `--ux-focus`，阴影 `0 4px 16px …`，`▾`；复制按钮在正文底部右侧 | 点击 / Enter / Space |
| 复制按钮 | default：`text-caption`、边框 `--border`、底透明；hover：底 `--secondary`；focus-visible：环；disabled：不适用 | — |
| loading | 不适用（卡片在 `msg.update()` 时一次渲染） | — |
| disabled | 不适用 | — |
| JS 失效 / 无 `:has()` | 退化为静态卡（全文可见，标题 `text-hero`），仍可读 | `@supports not selector(:has(*))` 时**不要**折叠正文 |

**多卡横排**：卡片组 `div.flex.flex-col.gap-2:has(.inline-text)` → `flex-direction:row; flex-wrap:wrap; gap:8px; width:100%`；收起卡 `flex:0 1 auto; max-width:100%`；展开卡 `flex-basis:100%`。**≤ 640px**：`flex-direction:column`，每卡 `width:100%`。

**键盘可达**：Tab 聚焦顺序 = 正文内无焦点 → 卡 1 → 卡 2 → … → 各卡内复制按钮（复制按钮 `tabindex=-1`，仅展开卡内可 Tab）。Esc 不处理（保持展开）。

**令牌**：标题 `--primary`；正文 `--foreground` 14/22；出处 `--muted-foreground` 13/20；边框 `--border` / `--ux-focus`；底 `--card` / `--secondary`。

**验收**：A-13 ~ A-20。

---

### 2.4 状态条（F-03）

**位置**：回答正文**最顶部**，一条，高 ≥ 36px；作为 markdown 首元素 `> **{标题}** {说明}`，是回答消息中**唯一允许**的 blockquote。

**三态文案与优先级（互斥，取第一条命中）**

| 优先级 | 条件 | `data-status` | 标题 | 说明 | 色 / 底 |
|---|---|---|---|---|---|
| 1 | 生成模型调用失败，降级为检索直出 | `error` | `生成失败` | `已改为直接展示检索到的条文，请人工判断。` | `--ux-danger` / `--ux-danger-bg` |
| 2 | `mode == mock` | `mock` | `演示模式` | `回答为条文摘要模板，仅供演示。` | `--ux-info` / `--ux-info-bg` |
| 3 | `confidence == low` | `low` | `未找到直接依据` | `以下为可能相关的法条，请人工判断。` | `--ux-warning` / `--ux-warning-bg` |
| — | 正常 | （不渲染） | — | — | — |

**实现**：coder 删除 `ui.py` 的 `**[Mock 模式]**` / `**[低置信度]**` 前缀、`_low_confidence_answer` 正文中的重复标题、以及失败时追加的第二条「生成模型暂不可用（code）」消息（改为 `error` 状态条）。JS 读 blockquote 首个 `strong` 文本匹配上表三标题 → 设置 `data-status`。

**选择器**：`.ai-message .message-content .prose:not(.inline-text) > blockquote:first-child`，加 `[data-status=…]` 变体。

**状态矩阵**：静态信息条，无 hover/active；`focus-visible` 不适用；三态互斥即「loading（生成中无状态条）→ 完成」。

**验收**：A-21 ~ A-23。

---

### 2.5 可信度三档标签（F-05，DEC-U01）

| 档位 | 文案 | 色点 | 文字色 |
|---|---|---|---|
| high | `证据充分` | 实心 ● `--ux-success` | `--foreground` |
| weak | `可能有相关条文` | 实心 ● `--ux-warning` | `--foreground` |
| no_hit / refusal | `没有找到依据` | 空心 ○ `--ux-danger` | `--foreground` |

**明确不显示**：分数、`/100`、权重、`high/low` 枚举、任何百分比。分数只进 §2.9 诊断层。

**文案行（markdown，正文最后一段）**：`可信度：● 证据充分`。圆点由 coder 直接输出字符（● / ○），JS 按 `证据充分 | 可能有相关条文 | 没有找到依据` 三串匹配设置 `data-tier`，CSS 给圆点与标签上色：`.prose p[data-tier=high]`…（JS 把 `data-tier` 放到该段落 `div.leading-7` 上）。

**位置**：正文最后一段、免责行之前、引用卡之上（Chainlit 结构，见 §2.2-4）。样式：`text-small`，整行加 4px 圆角浅底（`--ux-*-bg`，padding 4/8）。

**状态矩阵**：静态；无 hover；读屏可读（文字本身即语义，色点仅辅助）。

**验收**：A-24 ~ A-26。

---

### 2.6 单行免责（F-02）

**定稿文案（31 字）**：`AI 依据《民法典》条文生成，不构成法律意见；条文效力未核验。`

- 位置：每条回答 markdown **最后一段**，斜体 `*…*`；样式 `text-caption`、色 `--muted-foreground`、上方 1px `--border` 细线（`border-top`，margin-top 12px）。
- 唯一来源：`grounding.disclaimer_text()`；删除 `ui.py::_DISCLAIMER_BANNER` 在回答中的输出、`present.py::FOOTER_NOTE` 长注、拒答正文内的第二处免责。
- 首屏欢迎消息**不出现**此句（首屏用 §2.1 的一行说明，语义相近但不重复出现在同一条消息里）。
- 选择器：`.ai-message .message-content .prose:not(.inline-text) > div:last-child:has(> em:only-child)`。

**状态矩阵**：静态。

**验收**：A-27。

---

### 2.7 「可能相关的条文」降权卡（F-12）

| 项 | 规定 |
|---|---|
| 何时出现 | 仅 `data-status=low` 或拒答时 |
| 位置 | 状态条之下、引用卡之上（同一卡片组内按 `data-cite` 排在前面：CSS `order:-1`；coder 同时保证 elements 顺序：related 卡先于 source 卡） |
| 标题 | `可能相关 · 第一千零一十八条 · 侵权责任 › 损害赔偿`（**不含「依据」「引用」字样**） |
| 视觉 | 底 `--secondary`、边框透明、标题 `text-chip` 色 `--secondary-foreground`、左侧 3px `--ux-warning` 竖条；正文默认折叠，可展开（同 §2.3 交互），展开后不显示复制按钮 |
| 状态矩阵 | default 如上；hover：边框 `--border`；focus-visible：环 `--ux-focus`；expanded：底 `--card`、边框 `--border` |
| 阈值 | `score < ABS_FLOOR × 3` 的条文不生成卡片（PM `[Hypothesis]`，coder 按基线校准） |

**验收**：A-28 ~ A-29。

---

### 2.8 反馈与追问 Action 组（F-14）

**位置**：消息底部 Chainlit 自带操作行 `div.-ml-1.5.flex.items-center.flex-wrap` `[DOM]`，Action 按钮由 Chainlit 渲染在复制按钮之后。

**顺序与文案**（`cl.Action`，`[API]`；图标用 lucide 名称 `[待核验 #6：2.12 接受的 icon 取值]`，不可用时省略 icon）：

| # | `name` | `label` | icon | 行为 |
|---|---|---|---|---|
| 1 | `feedback_up` | `有帮助` | `thumbs-up` | 回调：记录 `user_session` 计数；按钮变为选中态（`aria-pressed=true`，色 `--ux-success`），`feedback_down` 取消 |
| 2 | `feedback_down` | `没帮助` | `thumbs-down` | 同上，色 `--ux-danger` |
| 3 | `rephrase` | `换个说法` | `refresh-cw` | 以同一问题 + 「请用更通俗的说法重答」重跑一轮 |
| 4… | `followup_{i}` | `追问：{问题}` | `message-circle-question` | `payload={"q": 问题}` → 发送该问题并走正常流程；≤ 2 个 |

**状态矩阵**

| 状态 | 视觉 |
|---|---|
| default | `text-chip`（14/20，500），高 32px，padding 4/12，边框 `--border`，底透明，色 `--foreground`，`radius-sm` |
| hover | 底 `--secondary` |
| focus-visible | 2px `--ux-focus` |
| active / pressed | 选中态：边框与文字同色（成功/危险），底 `--ux-*-bg` |
| disabled | 回答进行中（loading）：整组不渲染（Action 随 `msg.update()` 一起出现） |
| 390px | `flex-wrap` 换行，按钮 `max-width:100%`，文字省略号 |

**令牌**：全部引用 §1 变量。选择器：`div.-ml-1\.5 button`（message-level 行）；Chainlit Action 按钮具体 class `[待核验 #3 同批记录]`。

**验收**：A-30 ~ A-31。

---

### 2.9 诊断层（`?debug=1`）

**开启方式**：URL `?debug=1` → custom_js 设 `html[data-debug="1"]`（§2.0）；同时写入 `localStorage` 供下次直接开启；`?debug=0` 清除。**默认关闭**（DEC-U02）。

**内容与容器**

| 内容 | 默认形态 | 用户态（非 debug） |
|---|---|---|
| 质检分明细（`score/100`、权重、coverage、`basis`、`calibrated`、历史基线） | `cl.Text(name="诊断 · 质检明细", content=…, display="inline")`，卡片，JS 按「诊断 ·」前缀打 `data-cite="debug"`，**默认折叠**（同 §2.3 的 aria 模式，aria-label「展开诊断信息」） | CSS `html:not([data-debug]) [data-cite=debug]{display:none}` |
| Step 行（`cot="full"`，保留 config 不改为 hidden，以便同一 build 可调试） | Chainlit 原生折叠项 `div.border-b[data-state]` `[DOM]` | `html:not([data-debug]) .ai-message:has(div.border-b[data-state]){display:none}` |
| trace id / 文件路径 | 写入诊断卡正文首行 | 同上隐藏 |

**状态矩阵**：诊断卡 = §2.3 的交互态，色统一 `--muted-foreground`，标题前缀加 `⚙`；Step 行沿用 Chainlit 原生。

**验收**：A-32 ~ A-34。

---

### 2.10 头像（F-09）

**方案（双保险）**

1. **配置静态头像**（首选）：`[UI] default_avatar_file_url = "/public/avatar.svg"`（键已存在于 config.toml）；SVG 规格：20×20 viewBox，底 `hsl(222 47% 32%)` 圆，中央白色「法」字或简化的天平线条；`[待核验 #2：设置 URL 后 Chainlit 是否渲染 <img> 并移除 .animate-pulse 占位]`。
2. **CSS 兜底**（两主题都要）：`div.animate-pulse.bg-muted { animation: none !important; background: hsl(var(--primary)); }` → 即使占位仍在，也是静态墨蓝圆点。

**状态矩阵**：静态；loading（回答进行中）也**不**脉冲——进度由 Chainlit 的「思考中」文本/Step 承担。

**验收**：A-35。

---

## 3. 无障碍

### 3.1 `<html lang>`

`custom_js` 首行 `document.documentElement.lang = "zh-CN"`（`index.html` 写死 `en`，无法通过配置改）。验收：`document.documentElement.lang === "zh-CN"`。

### 3.2 图标按钮 aria-label 清单（custom_js MutationObserver 补齐；若元素已有可见文字则不加）

| 选择器 `[DOM]` | aria-label | 出现条件 |
|---|---|---|
| `#new-chat-button` | `新建对话` | 始终 |
| `#theme-toggle` | `切换主题`（保留 sr-only 文本不动） | 始终 |
| `#chat-submit` | `发送` | 始终 |
| `#chat-input` | `描述你的情况` | 始终 |
| 消息级复制按钮：`div.-ml-1\.5.flex > button:has(svg rect)` | `复制回答` | 始终 |
| 引用卡 `[data-cite=source][role=button]` | `展开依据：{条号}` / 展开后 `收起依据：{条号}` | 始终 |
| 引用卡复制按钮 `.ux-copy` | `复制条文` | 展开后 |
| 诊断卡 `[data-cite=debug][role=button]` | `展开诊断信息` | debug |
| `#chat-settings-header-button` | `设置` | 仅 debug |
| `#readme-button`、`#upload-button` | — | **不应存在**（已删除/关闭） |

### 3.3 焦点环与对比度

- 焦点环统一：`outline: 2px solid hsl(var(--ux-focus)); outline-offset: 2px;`（仅 `:focus-visible`）；覆盖 `textarea#chat-input`（Chainlit 用 `ring`，保留）、Starter、Action、引用卡、复制按钮、header 按钮 `#header button`。
- 对比度（按 §1.1 HSL 估算，AA 要求正文 4.5:1、大字/非文本 3:1）：

| 组合 | 浅色 | 深色 | 结论 |
|---|---|---|---|
| 正文 / 背景 | ≈ 14.3:1 | ≈ 16.2:1 | ✅ |
| 次级文字（muted）/ 背景 | ≈ 5.6:1 | ≈ 7.2:1 | ✅ |
| 主按钮文字 / 主色 | ≈ 8.4:1 | ≈ 7.5:1 | ✅ |
| 状态文字 / 状态底 | 警告 ≈ 5.4:1 | 警告 ≈ 7.5:1 | ✅ |
| 焦点环 / 背景 | ≈ 4.1:1 | ≈ 7.5:1 | ✅（非文本 3:1） |
| 引用 chip 标题（primary）/ 卡底 | ≈ 8.4:1 | ≈ 6.9:1 | ✅ |

390px 复核：`.inline-text`、诊断卡、状态条 `scrollWidth <= clientWidth`（F-16）。

---

## 4. 实现顺序建议（第二批：依赖视觉的项）

> 第一批（F-02/03/04/06/08/10/11）由 coder 并行处理，本规范只约束其**文案与结构**（§2.2/2.4/2.5/2.6/2.7），不列顺序。

| 批 | 项 | 内容 | 前置 |
|---|---|---|---|
| 2-A 令牌与外壳 | F-13 / F-09 | `stylesheet.css` 重写：§1 变量（`:root` / `html.light` / `html.dark`）、`.animate-pulse` 兜底、`.watermark` 隐藏、`#chat-settings-header-button` 默认隐藏、debug 门控选择器；配置 `default_avatar_file_url` | 无 |
| 2-B JS 基础 | — | `custom.js`：lang、debug 标记、aria-label、MutationObserver 打标框架 | 2-A |
| 2-C 首屏 | F-07 | `@cl.set_starters`、欢迎消息重写、placeholder 翻译 | 2-B（Starter 样式依赖打标） |
| 2-D 引用卡 | F-01 | `present.citation_cards` 改 name/content 约定；CSS 折叠/展开/横排；JS 交互与复制 | 2-B |
| 2-E 降权卡与诊断 | F-12 / F-04 | `data-cite=related` 样式与阈值；诊断卡 + Step 门控 | 2-D |
| 2-F 反馈与设置 | F-14 / F-15 | `cl.Action` × 3 + 追问 ≤ 2；⚙️ 二次点击关闭（`<aside>` 存在时点击 `#chat-settings-header-button` 触发其返回按钮） | 2-B |
| 2-G 回归 | — | 跑 §5 全部断言 + QA 选择器命中护栏 | 全部 |

---

## 5. 验收断言清单（Playwright / DOM）

前提：Mock 模式、`?debug` 关闭、桌面 1280×900 与移动 390×844 各跑一遍；每条断言标注对应措施。

### 首屏与外壳

| # | 断言 | 措施 |
|---|---|---|
| A-01 | 空会话：`h1` 文本 === `民法典条文咨询助手`，computed font-size === `24px` | F-07 |
| A-02 | 空会话：存在 4 个按钮，文本分别 === §2.1 四个 label | F-07 |
| A-03 | `#chat-input` 的 `placeholder` === `描述你的情况，例如「租房期间房东不退押金」` | F-07 |
| A-04 | `#upload-button` 元素数 = 0 | F-08 |
| A-05 | `#readme-button` 元素数 = 0 | F-07 |
| A-06 | `#chat-settings-header-button` 元素数 = 0（默认）；`?debug=1` 时 = 1 | F-11 |
| A-07 | Mock 模式：页面文本含 `演示模式 · 未接入生成模型`，且**不含** `DEEPSEEK_API_KEY`、`base_url`、`Mock 模式` 大标题（`h2` 数 = 0） | F-07 |
| A-08 | `div.watermark` 的 computed `display` === `none` | F-10 |
| A-09 | `document.documentElement.lang` === `zh-CN` | F-10 |

### 正文 / 免责 / 状态 / 可信度

| # | 断言 | 措施 |
|---|---|---|
| A-10 | 提问「夫妻共同债务怎么认定？」后：回答 `.prose` 首段文本以 `[1]` 或 `[2]` 结尾 | §2.2 |
| A-11 | 回答消息中 `blockquote` 数 ≤ 1（仅状态条） | F-03 |
| A-12 | 用户可见文本正则 `trace:\|\.jsonl\|calibrated\|basis=\|coverage=\|支持度 0\.\|search_articles\|get_article\|/100` 命中数 = 0 | F-04/05 |
| A-21 | 多轮「配偶不签字算吗」：页面文本中 `未找到直接依据` 出现次数 = 1，且 `低置信` / `Mock 模式` 字样 = 0 | F-03 |
| A-22 | Mock 模式回答：`[data-status="mock"]` 数 = 1；Mock + 低置信同时成立时仅 `mock` 存在 | F-03 |
| A-23 | 回答消息内 `blockquote:first-child` 的 `data-status` ∈ {error, mock, low, 不存在} | F-03 |
| A-24 | 每条回答存在 `data-tier` ∈ {high, weak, no_hit}，文本 === 三档之一 | F-05 |
| A-25 | 用户可见文本不含 `95/100`、`20/100` | F-05 |
| A-26 | `data-tier` 行内 `●` 或 `○` 字符存在（色点非颜色唯一载体） | F-05 |
| A-27 | 单条回答内 `不构成法律意见` 计数 = 1；整页计数 = 回答数 | F-02 |

### 引用卡（F-01）

| # | 断言 | 措施 |
|---|---|---|
| A-13 | 回答后 `[data-cite="source"]` 数 ≥ 1；每个都有 `role="button"`、`tabindex="0"`、`aria-expanded="false"` | F-01 |
| A-14 | **选择器护栏**：`stylesheet.css` 中每条规则的选择器在页面 `querySelectorAll` 命中数 > 0（空会话 + 回答后两次取样，任一 > 0 即通过；`@supports not` 块除外） | X-01 回归 |
| A-15 | 点击第一张 `[data-cite="source"]`：`aria-expanded` 变为 `true`，其 `.inline-text` 的 `offsetHeight` 增幅 > 40px | F-01 |
| A-16 | 再次点击：`aria-expanded` 恢复 `false`，`.inline-text` 的 computed `display` === `none` | F-01 |
| A-17 | 键盘：聚焦卡片按 `Enter` 与 `Space` 各触发一次切换（同 A-15/16） | F-01 |
| A-18 | hover：卡片 computed `background-color` 与 hover 前不同 | F-01 |
| A-19 | 两张引用卡：桌面（1280）下两者 `getBoundingClientRect().top` 相等（横排）；390px 下第二张 `top` > 第一张 `bottom`（单列） | F-01 |
| A-20 | 展开后存在 `.ux-copy`，点击后 `aria-live` 区域或按钮文本出现 `已复制` | F-01 |

### 降权卡 / 诊断 / 头像 / Action

| # | 断言 | 措施 |
|---|---|---|
| A-28 | 拒答场景「醉驾判几年」：`[data-cite="related"]` 的标题不含 `依据` 与 `引用`；computed `background-color` === `hsl(var(--secondary))` 对应值，且 ≠ `[data-cite="source"]` 的底色 | F-12 |
| A-29 | 低置信场景：`[data-cite="related"]` 在 DOM 顺序上先于所有 `[data-cite="source"]` | F-12 |
| A-30 | 回答完成后 Action 按钮文本包含 `有帮助`、`没帮助`、`换个说法`，且 DOM 顺序与 §2.8 一致 | F-14 |
| A-31 | 点击 `追问：…` Action 后，用户气泡数 +1 且文本 === 追问问题 | F-14 |
| A-32 | 默认：`[data-cite="debug"]` computed `display` === `none`；Step 行 `.ai-message:has(div.border-b[data-state])` display === `none` | F-04 |
| A-33 | `?debug=1`：`html[data-debug="1"]` 存在；`[data-cite="debug"]` 可见且 `aria-expanded="false"`；Step 行可见 | F-04 |
| A-34 | 诊断卡展开后文本含 `score` 或 `/100`（数值只在此处可见） | DEC-U01 |
| A-35 | 回答完成后 `.animate-pulse` 元素的 computed `animation-name` === `none`（或元素数 = 0） | F-09 |
| A-36 | 桌面点击 `#chat-settings-header-button`（debug）两次：`<aside>` 先出现后消失 | F-15 |
| A-37 | 390px：`document.documentElement.scrollWidth <= clientWidth` | F-16 |

---

## 附：本规范标记 `[待核验]` 的项（6 项）

| # | 项 | 核验方式 |
|---|---|---|
| 1 | 主题变量的作用域（`:root` / `html.light` / `html.dark` 与默认态） | DevTools 查看 `--background` 计算值来源 |
| 2 | `default_avatar_file_url` 是否移除 `.animate-pulse` 占位 | 配置后检查 `.ai-message span.rounded-full` 内是否为 `<img>` |
| 3 | Starter / Action 按钮的 2.12 DOM class | 首次渲染后记录到 `.probe_qa/ui_audit/EVIDENCE.md` 补充段 |
| 4 | 发送按钮 `#chat-submit` 绑定的颜色变量 | computed `background-color` 对照 `--primary` |
| 5 | 项目级翻译目录的读取路径（`chainlit make translation`） | 改 placeholder 后实测 |
| 6 | `cl.Action(icon=…)` 接受的图标名 | 传 `thumbs-up` 渲染检查 |
