# HANDBOOK.md — 民法典条文咨询助手（最小上手手册）

## 1. 目录结构

```
app/                    # 应用代码
  config.py  numeral.py  text.py  corpus.py  index.py
  lexicon.py            # 民事法律词表/意图信号（拒答域外、口语归一）
  scoring.py            # 支持度打分：rel_ratio/abs_floor → ok/weak/no_hit 三态（ADR-10）
  confidence.py         # 内部质检分（启发式 heuristic_v1，非校准概率；不改任何门禁）
  present.py            # 展示层纯函数：三档可信度/状态行/引用卡/诊断明细（不 import chainlit，可单测）
  settings.py           # UI 运行时配置：校验/0600 落盘/覆盖 Config（优先级 > .env）
  llm.py  grounding.py  agent.py  ui.py
  tools/retrieval.py    # 3 个检索工具 + Retriever Protocol
scripts/
  build_index.py        # 一条命令建 FTS5 索引（幂等）
  smoke_cli.py          # 无 UI 跑一轮问答（QA/CI；首行打印 [mode] LIVE/Mock）
  eval.py               # 黄金集评测 + 门禁（--mode auto/mock/live，--golden 指定集；默认 dev_queries_v2.jsonl）
  qa_holdout.py         # 留出集 recall@5 门禁复跑
  qa_ui.py              # 真浏览器 UI 断言（390px 无溢出/状态条/免责唯一/引用卡展开）
  qa_ui_css_guard.py    # stylesheet.css 选择器命中护栏：每条规则至少在某个取样态命中 > 0（A-14）
tests/                  # pytest（离线、无网络）
docs/                   # 分层文档（索引 docs/README.md）
  architecture/         # ARCHITECTURE.md + GRAPH_AUDIT / DECISION / PROBE
  evaluation/           # METRIC_DECISION / EVAL_METRIC_V2 / GATE_CALIBRATION / EVAL_REPORT
  guides/               # HANDBOOK.md / DEMO.md
  product/              # USER_STORIES / UX_AUDIT / UI_SPEC_UX_FIX
  quality/              # QA_REPORT / QA_SMOKE_R4 / P0P1_* / BUDGET_PAIRING_FIX
  project/              # PROGRESS / PM_BRIEFING / FINOPS_REPORT（过程记录）
data/
  court-233181/structured/   # 语料源（articles/chunks/refs/catalog/meta）
  index/minfadian.db         # 生成的索引；已随仓库提供以便开箱即跑，可用 python scripts/build_index.py 幂等重建
  eval/dev_queries_v2.jsonl      # 默认评测集（36 条真口语）；dev_queries.jsonl 为 v1
  eval/golden_queries.smoke.jsonl
  eval/eval_report_<date>.json
.chainlit/config.toml   # Chainlit 配置（language=zh-CN / 上传关闭 / cot=tool_call / custom_js）
.chainlit/translations/zh-CN.json  # 项目级中文文案覆盖（页脚 chat.watermark + 输入框 chat.input.placeholder）
                                # 同名文件会**整体替换**内置 zh-CN（2.12 config.load_translation）
public/stylesheet.css   # 语义令牌（墨蓝，:root=浅色 / html.dark=深色）+ 组件样式；每条选择器都有命中护栏
public/custom.js        # 外壳补丁 + 打标：首屏标题/横幅、lang=zh-CN、aria-label、data-status/data-tier/data-cite、卡展开与复制
public/avatar.svg       # 静态头像（墨蓝圆 + 「法」），替代 Chainlit 的 .animate-pulse 灰圆占位
chainlit.md             # **故意留空**（0 字节）：Chainlit 只在不存时重建默认欢迎文；空文件 → header 的「说明」按钮不渲染
.omatelier/ui_settings.json  # UI 运行时配置（0600，已 gitignore；见 §2.2）
.env.example            # 环境变量模板（无密钥）
.env                    # 本机真实凭据（600 权限、已被 .gitignore 覆盖；**勿提交**）
pyproject.toml          # 项目元数据 + pytest / ruff 统一配置
.github/workflows/ci.yml # CI：lint → 离线单测 → 索引重建 → Mock 冒烟
```

## 2. 一条命令：建索引 / 跑 UI / 跑评测 / 跑测试

```bash
# 0) 准备环境（Python 3.11+）
python -m venv .venv && . .venv/bin/activate
pip install chainlit openai jieba pytest ruff

# 1) 建索引（幂等，原子替换；重复运行产出同一 DB；内含 1260/65/96726 基线断言）
python scripts/build_index.py
# 款级粒度（888 块）**未实现**：--granularity kuan 会明确拒绝（exit 2），不假装支持

# 2) 跑 Web UI（chainlit 默认 8000；演示固定用 8024，live 常驻方式见 §2.1）
chainlit run app/ui.py --port 8024

# 3) 无 UI 冒烟（真实执行检索工具）
python scripts/smoke_cli.py "夫妻共同债务怎么认定？"
python scripts/smoke_cli.py "醉驾判几年"        # 应拒答

# 4) 黄金集评测（auto 会按当前配置走 live；想离线固定用 mock）
python scripts/eval.py                 # --mode auto：读 .env → 有 key 即 live；默认集 = dev_queries_v2.jsonl（36 条）
python scripts/eval.py --mode mock     # 强制 mock 口径（不联网）
python scripts/eval.py --mode live     # 无 key 时 exit 2，拒绝静默 mock
python scripts/eval.py --golden data/eval/dev_queries.jsonl   # 显式换集（v1 / smoke / holdout 均可）
# 首行输出 `[eval] golden=<集路径> n=<行数>`：任何数字都自带口径，不同集之间不可直接比大小

# 5) 测试与静态检查
pytest
ruff check app scripts tests
python -m compileall app scripts tests
```

> Windows 下把 `. .venv/bin/activate` 换成 `.venv\Scripts\activate`。

### 2.1 live 模式（真实 DeepSeek）

```bash
# 1) 凭据：仓库根 .env（与 app/config.py 同级，唯一会被读取的位置）
#    DEEPSEEK_API_KEY=...            # 必填；空串 = 无 key = Mock
#    DEEPSEEK_BASE_URL=https://api.deepseek.com/v1
#    DEEPSEEK_MODEL=deepseek-flash
chmod 600 .env                      # 必须 600；且 .env 已在 .gitignore

# 2) 自检（首行应为 [mode] LIVE）
.venv/bin/python scripts/smoke_cli.py "夫妻共同债务怎么认定？"

# 3) 常驻启动（演示端口 8024，脱离终端）
nohup .venv/bin/chainlit run app/ui.py --port 8024 \
  > .probe_qa/live_ui.log 2>&1 &
echo $! > .probe_qa/live_ui.pid

# 4) 存活与停止
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8024/    # 期望 200
kill $(cat .probe_qa/live_ui.pid)
# PID 文件失效时（进程被手动杀过）：只按端口精确收，别碰其他实例
pkill -f 'chainlit run app/ui.py.*8024'
```

- `.env` 的加载逻辑在 `app/config.py::_load_dotenv`：**只在环境变量不存在时回填**，因此 `DEEPSEEK_API_KEY=""`（空串）会**压过** `.env`。
- **⚠️ I-08：`DEEPSEEK_API_KEY=""` 不能保证 Mock。** UI 实例每条消息都会 `apply_runtime_settings(get_config())`
  （`app/ui.py`），而 `.omatelier/ui_settings.json` 的优先级**高于**环境变量/`.env`（§2.2）：
  只要该文件里有 `base_url`/`api_key`/`model`，清空 `DEEPSEEK_API_KEY` 后仍然走**真实上游**（`[mode] LIVE`），
  「强制 Mock 演练」会静默失效。
- **强制 Mock 的可靠做法 = 隔离 root**：把代码复制到干净目录（**不含** `.env`、**不含** `.omatelier/`），
  或临时改名这两个路径后再启动。CLI 侧（`scripts/smoke_cli.py` / `eval.py --mode mock`）不读 `.omatelier`，
  只有 UI 路径会被运行时配置覆盖，验证 Mock 行为优先用 CLI 或隔离 root 的实例。
- **重启后必看**：页面必须是**新版 UI** —— `html.lang=zh-CN`、**无**回形针（`#upload-button`）、**无** ⚙️
  （`#chat-settings-header-button`）、首屏有 **4 个示例问题**（`#starters button`）。看不到示例问题/仍有回形针对应
  「访问的是旧进程」，按上面 4 步先停干净再起。
- **上游余额要单独确认**：`[mode] LIVE` 只说明**没走 Mock**，不代表上游可用。DeepSeek 返回 HTTP 402
  （`Insufficient Balance`）时 CLI 会退化为无工具调用 → 命中「未在民法典中检索到相关条文」；
  排查顺序：`[mode] LIVE` → 是否有 `[error] {'code': 'BALANCE'…}` → 再看检索/生成质量。

### 2.2 UI 运行时配置（**诊断模式专用**，优先级高于 `.env`）

⚠️ 面向对外演示/内测用户时，⚙️ 设置入口**默认不出现**：`app/ui.py` 只在**诊断模式**下发
送 `cl.ChatSettings(...)`，未发送时 Chainlit 前端（2.12）不渲染 `#chat-settings-header-button`
（比 CSS 隐藏更干净，也不依赖选择器）。诊断模式见 §2.3。

开启诊断模式后，页面右上角 ⚙️ **settings** 可在**不重启进程**的前提下改配置
（`chat_settings_location = "sidebar"`）：

| 字段 | 作用 | 说明 |
|---|---|---|
| `base_url` / `api_key` / `model` | 切换 provider/模型 | `api_key` 留空 = 沿用现有配置或文件值（**永不回填明文**） |
| `max_input_tokens` | 单轮 prompt 预算 | 2000–32000，超出夹取并告警 |
| `max_tokens` | 补全上限 | 0–8192；**0 = 不发送该参数**（保持旧行为） |
| `temperature` | 采样温度 | 0–1，默认 `0.2`（= 旧硬编码值） |
| `extra_json` | 附加参数（`{"top_p": 0.9}`） | **仅标量值**；保留键被剔除；上游拒绝时自动去掉 extra 重试 1 次 |

- **优先级**：UI 运行时配置 > 环境变量/`.env`。空字段**不覆盖**（所以留空 = 不改），`0`/`0.0` 是有效值（会覆盖）。
- **落盘**：`<repo>/.omatelier/ui_settings.json`，目录 `0700`、文件 `0600`，写入为「tmp → `os.replace`」原子替换；`.omatelier/` 已 gitignore。
- **清除**：删除该文件，或在 Python 里 `from app.settings import clear_runtime_settings; clear_runtime_settings()`；每次「新建对话」都会重新从磁盘叠加。
- **校验**：非法 `base_url` / 非法 JSON / 非标量 extra 一律**拒绝保存**并提示原因（不崩、不改当前会话配置）；区间外的数值夹取并告警。
- **安全红线**：界面/日志/摘要只允许 `mask_key()` 的 `len=N tail ****` 形式，**不打印 key 明文，也不打印任何前缀**；文件内明文 key 只存在于本机 0600 文件，不进入任何被跟踪文件。
- 实现：`app/settings.py`（纯函数、无 chainlit 依赖，见 `tests/test_runtime_settings.py`）；`app/llm.py` 读取 `cfg.max_tokens` / `cfg.temperature` / `cfg.extra`。
- 有效性问题：key 轮换/失效表现为 `401 / invalid api key`（见 §4）。
- 演示用凭据可为开发态借用凭据（非项目配额）；正式发布前须换为项目可控 key 并做用量监控。
- `api_key` 输入框：2.12 的 `cl.input_widget.TextInput` **没有 password 参数**（源码核实），
  由 `public/custom.js` 把 `#api_key` 的 `type` 改为 `password` 并关掉 autocomplete（仅改 DOM 属性）。

### 2.3 诊断模式（`/debug` 或 `UI_DEBUG=1`）

对外演示/内测**默认关闭**（DEC-U02）。两种开启方式：

| 方式 | 作用域 | 用法 |
|---|---|---|
| 会话内指令 | 当前会话 | 输入 `/debug` 切换；`/debug on` / `/debug off` 显式指定；`/clear` 不清除该状态 |
| 环境变量 | 进程默认值 | `UI_DEBUG=1 .venv/bin/chainlit run app/ui.py --port 8024`（每次新会话都默认开启） |

> `?debug=1` URL 参数**未接入**后端：Chainlit 2.12 的 Python 回调拿不到请求查询串，
> 真实开关以 `/debug` 与 `UI_DEBUG` 为准（前端无法单独决定后端发不发 Steps/元素）。

开启后可见（关闭时这些内容**根本不会发送**，不只是 CSS 隐藏）：

| 内容 | 关闭（默认） | 开启 |
|---|---|---|
| 工具 Steps（`step 1 · search_articles`） | 不创建、不可见 | 每条回答下方列出 Step |
| 引用卡标题 | `依据 · 第一千零六十四条 · 婚姻家庭 › 家庭关系` | 同左（数值不进标题） |
| 引用卡正文 | 首行完整出处 + 条文全文（默认折叠，点击/回车展开） | 末尾追加 `来源: articles.jsonl#mf-1064 · 检索支持度 0.39 · 召回排名 1 · trace: t-…` |
| 诊断卡 | 不发送 → 元素数 0 | `⚙ 诊断 · 质检明细`（收起），展开可见 `95/100` / `basis` / `calibrated` |
| 正文脚注 | 无 | 内部质检分脚注（数值只在诊断态可见） |
| ⚙️ 设置面板 | 不发送 → 入口不存在 | 存在且可用 |
| 首屏横幅 | 无（标题/一行说明由 `public/custom.js` 注入欢迎屏） | 横幅含脱敏配置摘要（`base_url` / `model` / 预算；**无 key 明文**） |

关闭注意：⚙️ 入口靠「不发送设置元素」实现，一旦发过就不会自己消失——
`/debug off` 后需**新建对话/刷新页面**才会彻底收起（已在 `/debug off` 的提示文案里写明）。

回归护栏（`tests/test_present.py` + `.probe_qa/ui_fix_phase1/EVIDENCE.md`）：非诊断态用户可见文本
命中 `trace:|\.jsonl|calibrated|basis=|coverage=|支持度 0\.[0-9]|search_articles|get_article|N/100` = **0**；
单条回答「不构成法律意见」= **1**。

### 2.4 界面外壳：配置键、`data-*` 契约与样式护栏（第二批）

**配置键（`.chainlit/config.toml`）**

| 键 | 值 | 作用 |
|---|---|---|
| `[UI].custom_css` | `/public/stylesheet.css` | 语义令牌 + 组件样式（主题色由玫红改为墨蓝） |
| `[UI].custom_js` | `/public/custom.js` | 打标与交互（见下表） |
| `[UI].custom_js_attributes` | 默认 `defer` | **运行态会追加** `data-ux-mock="1"` / `data-ux-debug="1"`（见 `app/ui.py::_mark_frontend_flags`） |
| `[UI].default_avatar_file_url` | `/public/avatar.svg` | 静态头像 → 不再渲染 `.animate-pulse` 占位（实测元素数 = 0） |
| `[UI].cot` | `tool_call` | Steps 只在诊断会话创建（后端门控，不靠 CSS 隐藏） |

> 为什么用 `<script>` 的 `data-*` 传运行态：Chainlit 2.12 的欢迎屏（含 4 个 Starter）会在
> 收到第一条消息时整体卸载，所以「演示模式横幅」不能靠发消息实现；而 `?debug=1` 后端拿不到
> 查询串。把 mock/debug 写进 `custom_js` 的 script 标签属性是唯一不牺牲 Starter 的信道。

**`data-*` 契约（`public/custom.js` 打标，`public/stylesheet.css` 只按它上样式）**

| 属性 | 取值 | 谁写 | 用途 |
|---|---|---|---|
| `html[data-debug]` | `"1"` | JS（`?debug=1` / `localStorage.ux_debug` / 后端标记 / 发现诊断卡） | 诊断内容可见性（防御分支：`html:not([data-debug])` 隐藏诊断卡） |
| `blockquote[data-status]` | `error` / `mock` / `low` | JS 读首个粗体标题 | 状态条配色（默认危险色 = 生成失败；mock/low 各自覆盖） |
| `[data-tier]` | `high` / `weak` / `no_hit` | JS 读「可信度：● …」文案 | 三档可信度色点与底色 |
| `[data-cite]` | `source` / `related` / `debug` | JS 读卡片标题前缀（`依据 · ` / `可能相关 · ` / 含「诊断」） | 卡片折叠/展开/降权/诊断样式 |
| `[data-open]` | `"1"` | JS（点击/Enter/Space） | 展开态（正文可见、`flex-basis:100%`） |
| `[data-ux-actions]` / `[data-ux-action]` | — / `feedback_up` / `feedback_down` / `rephrase` / `followup` | JS 按 Action 文案 | Action 行与按钮样式 |
| `.ux-copy[data-done]` | `"1"` | JS（复制成功 1.5s） | 「已复制」态 |

**样式护栏（改 CSS 必跑）**

```bash
# 每条规则的选择器都必须在某个取样态命中 > 0（@supports not 块与交互伪类另计，
# 见脚本头部口径；Mock 下不可达的 1 条在 UNREACHABLE 里写明理由）
.venv/bin/python scripts/qa_ui_css_guard.py --url http://127.0.0.1:8025 --phase normal
.venv/bin/python scripts/qa_ui_css_guard.py --url http://127.0.0.1:8025 --phase debug   # UI_DEBUG=1 实例
```

**视觉/交互证据重放**

```bash
.venv/bin/python .probe_qa/ui_fix_phase2/capture.py --phase normal   # A-01~A-37（默认态）
.venv/bin/python .probe_qa/ui_fix_phase2/capture.py --phase debug    # A-32/A-33/A-34/A-36（UI_DEBUG=1）
.venv/bin/python scripts/qa_ui.py --url http://127.0.0.1:8025        # 390px 端到端
```

## 3. 环境变量清单（均可不设）

| 变量 | 默认 | 说明 |
|---|---|---|
| `DEEPSEEK_API_KEY` | （空） | 空 → **Mock 模式**（不崩、UI 明示、工具仍真实执行） |
| `DEEPSEEK_BASE_URL` | `https://api.deepseek.com/v1` | OpenAI 兼容地址 |
| `DEEPSEEK_MODEL` | `deepseek-flash` | 生成模型（现行 ID = DeepSeek-V4.1-Flash；`deepseek-chat` 已下线） |
| `RETRIEVER_BACKEND` | `bm25` | 仅 `bm25`；`vector/hybrid` → **启动/首次调用即报错**（exit 3），不静默降级 |
| `MAX_AGENT_STEPS` | `6` | 工具调用轮数上限（防死循环） |
| `TOP_K` | `5` | 检索条数（工具层再夹取到 1–20） |
| `REL_RATIO` | `1.35` | **实际驱动三态的阈值之一**：top 候选支持度须 ≥ 该查询候选集平均支持度的 1.35 倍，否则判 `weak`（低置信）；见 ADR-10 |
| `ABS_FLOOR` | `0.03` | **实际驱动三态的阈值之二**：支持度有界 [0,1]，低于此值判 `no_hit`（无合格证据 → 拒答/明说没找到）；见 ADR-10 |
| `REFUSE_THRESHOLD` | `0.0` | 旧的 BM25 绝对下限。⚠️ **仅作故障演练入口，不参与判定**：默认 0 = 关闭，已不驱动拒答（QD-02 演练仍用它，故保留而非删除） |
| `REFUSE_MIN_COVERAGE` | `0.0` | 旧的查询词覆盖率下限。⚠️ **仅作故障演练入口，不参与判定**：默认 0 = 关闭，现仅作展示/重排字段 |
| `MAX_INPUT_TOKENS` | `8000` | 单轮 prompt 预算（超出从旧消息起裁剪，并在 trace 记 `truncated=true`） |
| `MAX_TOKENS` | `0` | 补全上限；`0` = **不发送** `max_tokens`（与旧行为逐位一致）。UI 设置里可覆盖（0–8192） |
| `TEMPERATURE` | `0.2` | 采样温度（旧版硬编码 0.2，提为配置后默认值不变）；UI 设置里可覆盖（0–1） |
| `LLM_STREAM` | `1` | 真流式开关（`1/true/yes/on` 开，`0/false/no/off` 关）；流式失败自动回退非流式。仅影响呈现，不参与门禁/评测口径 |
| `DB_PATH` | `data/index/minfadian.db` | 索引路径（相对仓库根目录） |
| `UI_DEBUG` | （空 = 关） | `1/true/yes/on` → **新会话默认开启诊断层**（Steps / 质检明细 / ⚙️ 设置面板）；会话内 `/debug` 可覆盖。见 §2.3 |

> 复制 `.env.example` 为 `.env` 后填写（放在**仓库根**，权限 `600`）。**切勿把真实 key 提交到版本库**；程序不打印 key。
>
> ⚠️ **口径警告**：调 `REFUSE_THRESHOLD` / `REFUSE_MIN_COVERAGE` **不会**改变拒答行为——二者只是故障演练/回归入口（`tests/test_regressions.py::test_qd24_high_threshold_makes_eval_fail` 用拉高阈值来演练"必须失败"）。真正的相关性判定在 **`app/scoring.py::score_query`（`app/scoring.py:235-237`）**：`no_hit = 候选为空 or top < ABS_FLOOR(0.03) or top < REL_RATIO(1.35) × 候选集平均支持度`。另有代码常量 `confident_floor = 0.10`（`app/scoring.py:51`）判 `weak`（低置信作答、不硬拒答），**无对应环境变量**，要改只能改代码。
>
> **口径自证（I-03 收口，2026-12-25）**：上表各项默认值已逐项对照代码——`app/config.py::Config.from_env`（`DEEPSEEK_API_KEY` L96、`DEEPSEEK_BASE_URL` L97、`DEEPSEEK_MODEL` L99、`RETRIEVER_BACKEND` L100、`MAX_AGENT_STEPS` L101、`TOP_K` L102、`REL_RATIO` L103、`ABS_FLOOR` L104、`REFUSE_THRESHOLD` L105、`REFUSE_MIN_COVERAGE` L106、`MAX_INPUT_TOKENS` L111、`MAX_TOKENS` L112、`TEMPERATURE` L113；`DB_PATH` 解析见 L91–L94，默认值 `config.py::DEFAULT_DB_PATH`）。新增的 `MAX_TOKENS`/`TEMPERATURE` 仅影响生成参数，**不参与任何门禁判定**；UI 运行时配置（§2.2）可覆盖二者。

## 4. 常见故障

| 现象 | 原因 | 处理 |
|---|---|---|
| `sqlite3.OperationalError: no such module: fts5` | Python 自带 SQLite 未编译 FTS5 | 换用官方 CPython（含 FTS5）或重建带 FTS5 的 SQLite；`python -c "import sqlite3;print(sqlite3.sqlite_version)"` 应为 ≥3.34 |
| 检索命中很差 / 中文召回低 | 索引用了错误分词或旧 DB | 重新 `python scripts/build_index.py`（本方案用 jieba+unicode61，非 trigram） |
| `401 / invalid api key`（`[eval] 生成失败` 或回答报"生成模型暂不可用"） | key 失效、被轮换，或 `.env` 里 key 写错/带了空格 | 换有效 key 后**重启服务**（进程启动时即固化 `Config` 快照，热改 `.env` 不生效） |
| 页面仍显示 `[Mock 模式]`（明明配了 key） | `.env` **没被读到**：不位于仓库根、权限不可读，或 `DEEPSEEK_API_KEY` 是**空串**（空串会压过 `.env`，见 §2.1） | ① 确认文件是 `<repo>/.env`；② `ls -l .env` 应为 600 且当前用户可读；③ `grep -c '^DEEPSEEK_API_KEY=.' .env` 应为 1（等号后非空）；④ 重启后跑 `smoke_cli.py` 看首行是否 `[mode] LIVE` |
| 页面回答带"[Mock 模式]" | 确实未设 `DEEPSEEK_API_KEY`（或设为空串） | 正常降级，检索工具仍真实执行；配好 `.env` 后重启即 live |
| `ValueError: config file is outdated` | Chainlit 版本升级后配置不兼容 | 删除 `.chainlit/config.toml` 让其自动重建，再按需改 `name`/`custom_css` |
| 右上角没有 ⚙️ / 没有工具 Steps / 引用卡没有支持度 | **属于预期**：诊断层默认关闭（§2.3） | 输入 `/debug` 或设 `UI_DEBUG=1` 重启即开启 |
| `/debug off` 后 ⚙️ 仍在 | 设置元素发过就不会回收（Chainlit 前端状态） | 新建对话或刷新页面；不需要诊断层时不要发 `UI_DEBUG=1` |
| 首屏没标题 / 没有示例问题 | `public/custom.js` 未加载（`custom_js` 被注释）或 `@cl.set_starters` 报错 | 看浏览器控制台与 chainlit 日志；首屏标题由 JS 注入（§2.3），Starter 缺失会一并看不到 |
| header 「说明」按钮又出现了 | `chainlit.md` 被写成非空（`chainlit run` 只在文件**不存在**时重建默认文） | 把它清回 0 字节：`: > chainlit.md` |
| 引用卡顺序每次不一样 | 2.12 `Message.update()` 用 `asyncio.gather` **并发**发送 elements（`chainlit/message.py:286-302`），到达顺序抖动 | 已修：`app/ui.py` 改成 `msg.update()` 后逐个 `await element.send(for_id=msg.id)`；不要改回 `msg.elements = [...]` |
| `IndexError`/`FileNotFoundError: 索引不存在` | 未建索引 | 先跑 `python scripts/build_index.py`（缺失索引时拒答会直接提示这句） |
| `RETRIEVER_BACKEND=... 未实现` | 设了 vector/hybrid | 改回 `bm25`；当前仅 BM25，向量只是扩展点（ADR-03） |
| 建索引报 `articles.jsonl:第N行 JSON 解析失败` | 语料损坏 | 按提示的文件相对路径与行号修复源 JSONL |
| `--granularity kuan 未实现` | 款级粒度未排期 | 用默认条粒度（ADR-02 / DEC-01） |
| `ModuleNotFoundError: app`（chainlit 启动） | 工作目录不对 | 在仓库根目录执行 `chainlit run app/ui.py` |
| 端口占用 | 旧进程残留 | 先 `lsof -iTCP:8024 -sTCP:LISTEN` 看是谁；演示服务用 `kill $(cat .probe_qa/live_ui.pid)` 停，或换 `--port 8011` |

## 5. 安全须知

- 不写入、不提交任何密钥；`.env` 应被 `.gitignore` 忽略，权限 `600`（`chmod 600 .env`）。
- 日志与 UI 均不打印 key；日志、报告、工单里**只允许记指纹**（长度 + 后 4 位，如 `len=35 / tail ****`）。公开仓库的文档中**一律不记指纹**。
- **禁止**在文档、提交信息、聊天记录、截图中出现 key 明文；怀疑泄漏时立刻轮换 key 并检查 `.probe_qa/`、`.env` 的对外副本。
- 输出**不构成法律意见**；条文为 2020-05-28 颁布原文，**效力未核验**。
