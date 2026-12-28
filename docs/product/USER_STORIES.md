# USER_STORIES.md — 民法典咨询助手 Agentic RAG MVP

| 项 | 值 |
|---|---|
| 文档版本 | v0.4（初版 v0.1 → v0.3 改 AC-6.5 → v0.4 加体验修复注记，见 §10；**契约语义未改**） |
| 状态 | **Ready for Architecture & Implementation**（待 coder 认领） |
| 编写 | Technical PM（Backlog 拆解） |
| 日期 | 2026-12-25 |
| 上游输入 | 用户诉求原话（PRD 未单独成文，见 §9 A-01）+ 语料层 `data/court-233181/structured/` |
| 下游交付 | `coder`（Story + AC）、`UI/UX Designer`（仅 S4 需轻量规范，不阻塞）、QA（S6 黄金集） |
| 配套账本 | `PROGRESS.md`（单写入） |

> **文档约定**：本文件只写"要什么、怎么判合格"，不写实现代码、不写视觉稿。所有路径均为相对工作区根的相对路径。**本文件与全项目文档均不得出现任何密钥/API Key/私密绝对路径。**

---

## 1. 范围（Scope）

### 1.1 In Scope（MVP）
- 中国**民法典**条文咨询：口语化提问 → Agentic RAG（工具调用式多步检索）→ 带可溯源条文的回答。
- 语料**只读引用**既有结构化数据集，不重新抓取、不改写条文。
- 检索：SQLite **FTS5 / BM25** 为主，含**条号精确直达**与**术语命中**；向量检索**只预留扩展点，不实现**。
- 生成：**DeepSeek**（OpenAI 兼容协议），key 走 `DEEPSEEK_API_KEY`，缺失时进入**离线 Mock 模式**（不崩、明确提示）。
- 单页 Web 聊天界面（**框架待定**，不影响验收语义）。
- 可量化评测：8–12 条黄金查询 + 指标门禁。

### 1.2 Out of Scope（MVP 明确不做）
| 不做 | 原因 | 后续归属 |
|---|---|---|
| 向量/混合检索实现（embedding、向量库） | 交付要快；只留接口 | S2 预留扩展点，若启用需 TPM 开新 Story |
| 司法解释、立法说明、配套法规、判例 | 语料不含，且无法逐字校验 | 需新语料源 |
| 法条修订沿革/版本对比 | 语料无历史 | 外部数据源 |
| 效力核验（与 flk.npc.gov.cn 逐条比对） | 属法务/内容动作，非工程 | PM + 法务，见 RAID R-01 |
| 多用户/登录/权限/计费/多租户 | 单机演示 MVP | 下一迭代 |
| 正式视觉设计系统、移动 App | 不阻塞验收 | UI/UX |
| 会话持久化跨重启、导出 | 价值低、非核心链路 | S09 [Could] |

### 1.3 语料事实基线（实现必须与之对齐，勿自行臆测）
- `articles.jsonl` 1260 条（条级主表，逐字校验通过）；`chunks_article.jsonl` 1260 块；`chunks_kuan.jsonl` 888 块（仅 396 条多款条拆分）；`refs.jsonl` 65 条交叉引用边；`catalog.json` 7 编/8 分编/84 章/37 节；`meta.json` 版本与统计。
- ⚠️ **README 硬约束**：条级与款级索引**择一入索引，不可混用**（否则同条重复召回、挤占 top-k）。
- `articles.jsonl` 关键字段：`article_id`(`mf-0510`)、`article_no`、`article_label`("第五百一十条")、`part_title`/`fenbian_title`/`chapter_title`/`section_title`、`path`、`context_header`（如 `第3编　合同 > 第1分编　通则 > 第4章　合同的履行`）、`kuan[]`、`text`（逐字）、`refs[]`、`source`。
- `chunks_*.jsonl` 的 `embed_text` 已带 `context_header｜article_label` 前缀（可直接作为 FTS 正文）。
- 版本效力：`meta.json.version.currency_verified = false`（2020-05-28 颁布原文）→ 直接导出 **G-03 免责声明**必须包含效力提示。

---

## 2. 全局质量门禁（横切验收项，各 Story 引用编号即可）

| 门禁 | 要求 | 判定方式（必须确定性可判） |
|---|---|---|
| **G-01 引用可溯源** | 任何含法条实质内容的回答，必须 ≥1 条 citation，且每条 citation 含 `article_no` + `article_label` + `context_header`（编/分编/章/节出处） | 校验 citation 字段完整；`snippet` 必须是对应条 `text` 的**连续子串**（≥10 字） |
| **G-02 无依据拒答** | 检索无结果 / 最高分低于阈值 / 问题超出民法典范围 → **拒答**并说明原因与"可做什么"，不得给出法律结论 | 拒答触发条件三选一必须可枚举；拒答输出含固定模板要素 |
| **G-03 免责声明** | 每条回答必须呈现：非法律意见、不构成律师意见、条文效力未核验 | 文案存在性断言（UI 常驻或消息尾部，二者其一） |
| **G-04 不得编造** | 输出中出现的每个"第 X 条"必须 ∈ [1,1260] **且** ∈ 本轮工具调用实际返回的条号集合（白名单） | 正则抽取条号 → 白名单比对，零容忍 |
| **G-05 多轮上下文** | 追问需保留上文（指代消解如"那违约金呢"、"这个"），会话内已确认引用不丢失 | 双轮用例断言第二轮无需重复背景即命中正确语境 |
| **G-06 无密钥** | 前端/日志/文档/trace 中不出现 `DEEPSEEK_API_KEY` 明文；日志脱敏 | grep 断言 |

---

## 3. Epic 概览

| Epic | 主题 | Story | 交付物价值 |
|---|---|---|---|
| **E1 可检索地基** | 语料 → 索引 → 工具层 | S1, S2 | 检索能力可被程序调用、可单测、可离线验证 |
| **E2 端到端问答闭环** | Agent 编排 → 质量门禁 → Web UI | S3, S5, S4 | 用户能问、能拿到带引用且不幻觉的回答 |
| **E3 验收与加固** | 黄金集评测 + 扩展能力 | S6, S7, S8, S9 | 指标可证、演示可解释、范围可延展 |

---

## 4. Backlog 总览

| ID | 标题 | 优先级 | Size | 依赖 | 里程碑 | 关键路径 |
|---|---|---|---|---|---|---|
| **S1** | 语料装载与 FTS5 索引构建（离线 CLI） | **Must** | M | — | M1 | ✅ 关键 |
| **S2** | 检索工具层（Agent 可调用，BM25 + 条号直达 + 扩展点） | **Must** | M | S1 | M1 | ✅ 关键 |
| **S3** | Agentic 编排（多步工具调用 / Mock 降级 / 多轮） | **Must** | L | S2 | M2 | ✅ 关键 |
| **S5** | Grounding 校验与质量门禁（确定性层） | **Must** | M | S2（可先于 S3 开发，接口约定见 §7.3） | M2 | ✅ 关键 |
| **S4** | 单页 Web 聊天界面（框架待定） | **Must** | M | S3（按 §7 契约可并行） | M2 | — |
| **S6** | 黄金查询集与评测门禁 | **Must** | M | S2, S3, S5 | M3 | ✅ 关键（发布门禁） |
| S7 | 交叉引用一跳扩展（`refs.jsonl`） | Should | S | S2 | M3 | — |
| S8 | 运行追踪与可调试面板 | Should | S | S3 | M3 | — |
| S9 | 会话持久化与 Markdown 导出 | Could | S | S4 | M3+ | — |

**Must = 6 项（≤7 上限）**。Should/Could 不得阻塞 M3 发布门禁。

---

## 5. Story 详情

> 详情按**建议实现顺序**排列（故 S4 位于 S5 之后）：S5 为纯函数校验层，可先于 S3 独立开发与单测，故提前解锁。

### S1 · 语料装载与 FTS5 索引构建 — [Must / M]

**Story 表述**：作为 coder，我需要一条离线命令把结构化语料装进 SQLite FTS5 索引，以便上层检索不依赖运行时解析 JSONL、也不联网。

**上游锚点**：语料层 README 的切块硬约束（条/款择一）+ 用户"SQLite FTS5 为主"技术倾向。

**INVEST**：I ✅（仅依赖语料文件）· N ✅（不做检索语义）· V ✅（S2 直接消费）· E ✅（条数/行数/耗时/幂等可估）· S ✅（单命令脚本）· T ✅（行数、召回样例、失败码）

**范围**：`scripts/build_index.py` + `data/index/minfadian.db`（派生文件，不入库提交亦可）。**不含**检索接口（S2）、不含 LLM。

**Acceptance Criteria**

1. **AC-1.1 构建成功与统计**
   Given 干净环境已安装依赖，When 执行 `uv run python scripts/build_index.py`，Then 生成 `data/index/minfadian.db`，退出码 0，并打印：`articles=1260 fts_rows=1260 refs=65 catalog_nodes=<N>` 与耗时；`articles` 表恰好 1260 行、`article_no` 覆盖 1..1260 无缺无重。
2. **AC-1.2 粒度互斥（硬约束）**
   Given `--granularity article`（默认），When 构建，Then FTS 表行数 = 1260 且 `granularity` 列恒为 `article`；Given `--granularity kuan`，Then 行数 = 888 且同一条的多款块带相同 `article_no` 可聚合；When 同一 db 中已存在另一种粒度，Then 构建**失败并给出明确提示**（禁止混用），除非显式 `--rebuild`。
3. **AC-1.3 条号精确直达**
   Given 索引就绪，When 以 `第510条` / `510` / `五百一十` 三种写法查询条号字段，Then 三者均返回 `article_no=510` 且排在第 1 位（条号路径不走 BM25 排序）。
4. **AC-1.4 术语命中**
   Given 索引就绪，When 查询常见法律术语（如"违约金""定金""买卖合同"），Then top-5 至少命中 1 条语义相关条（以 S6 黄金集中 `colloquial/term` 类查询的 `expected_article_nos` 为准，此处不硬编码法条号）。
5. **AC-1.5 中文分词/召回可用性**
   Given SQLite 版本可能不支持某些 tokenizer，When 启动构建，Then 先探测所选 tokenizer 可用性；不可用则 **fail-fast** 并给出可操作提示（建议改用 trigram 或预分词方案），不得静默退化为"整段中文变一个 token"导致召回为 0。
6. **AC-1.6 幂等与原子性**
   Given 已构建过一次，When 重复执行两次构建，Then 行数与 `chunk_id` 唯一性不变（无重复插入）；When 构建中途异常，Then 不留下半成品 db（写临时文件后原子替换），退出码非 0 并打印失败阶段。
7. **AC-1.7 输入容错**
   Given `articles.jsonl` 缺失或某行 JSON 非法，When 构建，Then 退出码非 0，错误信息含**文件相对路径 + 行号**，不打印 Python 堆栈原文给最终用户。
8. **AC-1.8 非功能**
   Given 本地单机（≤8GB 可用内存），Then 全量构建 ≤ 60s，db 体积 ≤ 50MB；构建过程**零网络请求**。

**验收清单**
- [ ] 一条命令可从零构建；打印统计与耗时
- [ ] articles=1260 / fts=1260 / refs=65 断言成立
- [ ] 条号三种写法均 top-1 = 510
- [ ] 术语类查询 top-5 有相关命中
- [ ] tokenizer 不可用 → fail-fast 且提示可操作
- [ ] 条/款互斥构建，混用被拒绝
- [ ] 重复构建幂等；异常不留半成品
- [ ] 坏输入报错含相对路径+行号，无裸堆栈
- [ ] ≤60s / ≤50MB / 无网络
- [ ] 无密钥写入 db 或日志（G-06）

**依赖/前置**：语料就绪（已满足）。**需 Hub 确认**：条级 vs 款级为默认粒度（当前默认 `article`，理由：1 条 1 块、中位 63 字、避免重复召回；款级仅用于 S4 展示细化）。

---

### S2 · 检索工具层 — [Must / M]

**Story 表述**：作为 Agent 编排层，我需要一组"工具"函数（关键词检索、条号直取、目录导航），返回统一结构化结果，以便多步推理时按需取证据而非一次性塞上下文。

**INVEST**：I ✅（不依赖 S3）· N ✅（无 LLM、无 IO 副作用）· V ✅（可独立 demo：CLI 打印检索结果）· E ✅（纯查询）· S ✅（3 个工具）· T ✅（schema + 精度 + 时延）

**范围**：`app/tools/retrieval.py` 暴露 3 个工具 + 1 个 `Retriever` 协议（向量扩展点）。**不含**交叉引用扩展（→ S7）、不含 prompt。

**工具契约**（§7.1 为准）：
| 工具 | 入参 | 语义 |
|---|---|---|
| `search_articles(query, k=5, part_no=None)` | 自然语言/术语 | BM25 检索，返回 top-k |
| `get_article(article_no)` | 条号 | 精确取条：label、context_header、text、kuan、refs |
| `list_structure(part_no=None, chapter_no=None)` | 编/章 | 返回目录节点与条号区间（用于"民法典怎么分编"类问题与导航） |

**Acceptance Criteria**

1. **AC-2.1 统一返回结构**
   Given 任一工具被调用，Then 返回 `{tool, ok, results|article|structure, error, elapsed_ms}`；`ok=false` 时 `error={code,message}` 且 **code 来自枚举**（`OUT_OF_RANGE | BAD_ARGS | INDEX_MISSING | NOT_IMPLEMENTED`）。
2. **AC-2.2 条号直取正确性**
   Given `get_article(510)`，Then `article_label="第五百一十条"`、`context_header` 含"第3编/合同/第4章"、`text` 的 sha256 与 `articles.jsonl` 中该条 `text` **完全一致**。
3. **AC-2.3 越界与坏参不抛栈**
   Given `get_article(0)` / `get_article(1261)` / `get_article("abc")`，Then 均返回 `ok=false, error.code=OUT_OF_RANGE|BAD_ARGS`，无未捕获异常。
4. **AC-2.4 空结果是合法结果**
   Given 查询明显超出民法典范围（如"如何申请专利"），When `search_articles`，Then `ok=true, results=[]`（空 ≠ 错误）；拒答由 S5/S3 决策，工具层不做价值判断。
5. **AC-2.5 snippet 可校验**
   Given 任一检索结果，Then `snippet` ≤200 字且是其 `text` 的连续子串（供 G-01 校验）；`source_ref` 形如 `articles.jsonl#mf-0510`，可回溯源文件。
6. **AC-2.6 无 LLM 可测**
   Given 未设置 `DEEPSEEK_API_KEY`，When 跑工具层单测，Then 全绿；工具层**不 import 任何 LLM SDK**。
7. **AC-2.7 向量扩展点预留**
   Given `RETRIEVER_BACKEND` 未设置或 = `bm25`，Then 使用 BM25；When = `vector`/`hybrid`，Then **启动即报** `NOT_IMPLEMENTED`，message 含"向量检索未在 MVP 实现，见 USER_STORIES §1.2"，**不得静默降级**；代码中存在 `Retriever` Protocol（`search()/get()`）且 BM25 为其唯一实现，新增实现无需改调用方。
8. **AC-2.8 非功能**
   Then 单次检索 p95 ≤ 200ms（本地 1260 条）；工具层**不写文件、不联网、无全局可变状态**（可并发调用）。

**验收清单**
- [ ] 3 个工具按 §7.1 返回结构
- [ ] get_article(510) 文本 sha256 与语料一致
- [ ] 越界/坏参返回枚举 error，无裸异常
- [ ] 超范围查询返回空结果而非报错
- [ ] snippet 为原文子串、≤200 字、source_ref 可回溯
- [ ] 无 key 下单测全绿；无 LLM import
- [ ] `RETRIEVER_BACKEND=vector` → NOT_IMPLEMENTED 明确报错
- [ ] `Retriever` Protocol 存在，BM25 可替换
- [ ] p95 ≤ 200ms；无副作用

**依赖**：S1。

---

### S3 · Agentic 编排（多步工具调用） — [Must / L]

**Story 表述**：作为咨询者，我希望助手先自己检索、必要时二次查条再作答，以便回答有据可查、且能在多轮追问中保持上下文。

**INVEST**：I ✅（仅依赖 S2 + 契约）· N ✅ · V ✅（端到端可答）· E ✅（max_steps、token 预算可估）· S ⚠️（L：编排+降级+多轮，若 >3 天需拆出"Mock 模式"为独立切片）· T ✅（trace 断言 + 白名单）

**范围**：`app/agent.py`。**Agentic 的判定标准（避免"假 agentic"）**：回答前必须至少发生 1 次真实工具调用，且工具入参由 LLM 决定（非硬编码流水线）；支持二次检索（拿到条号后再 `get_article` 取全文）。

**Acceptance Criteria**

1. **AC-3.1 主路径：口语化提问**
   Given 已配置 key 与索引，When 提问"房东不退押金怎么办"，Then trace 中 `tool_calls ≥ 1`，回答含 ≥1 citation，且 **所有 citation.article_no ⊆ 本轮工具返回条号集合**（G-04 白名单）；回答正文不出现"我猜/大概第…条"类表述。
2. **AC-3.2 多步与早停**
   Given 问题需要展开条文（如先检索命中条号、再取全文/款），Then 至少一次 `step ≥ 2` 的轨迹；Given 首轮检索已足够，Then 允许在 `max_steps` 前提前终止，且 `steps` 值写入 trace 可断言。
3. **AC-3.3 步数上限与超限行为**
   Given `MAX_AGENT_STEPS=4`（可配），When 用尽仍未收敛，Then 返回"已检索到的证据 + 未能确定"的说明，**不得编造**；不进入无限循环（硬上限断言）。
4. **AC-3.4 Mock 模式（无 key 不崩）**
   Given 未设置 `DEEPSEEK_API_KEY`，When 启动并提问，Then 进程正常启动；回答带固定标记（如 `[Mock 模式]`）+ "未接入生成模型，以下为检索结果"；**工具调用仍真实执行**（可演示检索链路）；UI/CLI 有明确降级提示（G-03 不受影响）。
5. **AC-3.5 上游故障降级**
   Given DeepSeek 返回 401/429/超时，When 处理请求，Then 自动重试 1 次；仍失败则降级为"检索结果直出 + 生成失败提示"，会话不中断、不白屏；错误码在 trace 中可读，日志不含 key。
6. **AC-3.6 多轮上下文**
   Given 第一轮已确定语境（如"租房押金"），When 追问"那违约金呢"，Then 第二轮不反问背景、citation 与本轮工具结果一致；Given 用户开新会话，Then 上下文清空（不串味）。
7. **AC-3.7 上下文来源约束**
   Then 传给 LLM 的条文内容**只来自工具返回**，禁止把 1260 条全量或全编条文注入 prompt；单轮输入 ≤ 8k tokens，超限截断并在 trace 记录 `truncated=true`。
8. **AC-3.8 输出结构**
   Then 返回 `{mode: live|mock, refused: bool, answer_md, citations[], trace_id, steps, disclaimer: true}`（§7.2）；`refused` 由 S5 判定结果写入，不得由 LLM 自行决定。

**验收清单**
- [ ] 口语化问题 → ≥1 真实工具调用 + ≥1 合法 citation
- [ ] 存在 step≥2 轨迹；可早停；steps 可断言
- [ ] max_steps 用尽 → 说明"未能确定"，无编造
- [ ] 无 key → Mock 模式可用且工具真实执行
- [ ] 401/429/超时 → 重试+降级，不中断会话
- [ ] 追问沿用上文；新会话不串上下文
- [ ] prompt 仅含工具结果；≤8k tokens；截断有标记
- [ ] 输出契约字段齐全，refused 来自校验层

**依赖**：S2；与 S5 接口对齐（§7.3）。

---

### S5 · Grounding 校验与质量门禁 — [Must / M]

**Story 表述**：作为项目负责人，我需要一个**不依赖模型自觉**的确定性校验层，确保"不编条号、不编原文、没依据就拒答、免责声明必现"这四件事在代码里被强制执行。

**INVEST**：I ✅（可用 fixture 独立开发）· N ✅ · V ✅（门禁可测）· E ✅（纯函数）· S ✅ · T ✅（G-01~G-04 可机械判定）

**范围**：`app/grounding.py`（纯函数，无 IO/无 LLM 调用）。**不含**检索、不含 UI 渲染。

**Acceptance Criteria**

1. **AC-5.1 条号白名单（G-04）**
   Given 回答含 `第9999条`，When 校验，Then 判定违规（越界）并记录 violation；Given 回答含 `第585条` 但本轮工具未返回 585，Then 同样判定违规。
2. **AC-5.2 违规处理闭环**
   Given 校验不通过，When 执行一次带违规提示的重写仍不通过，Then 最终对用户输出**替换为拒答模板 + 已检索条文清单**，违规文本**不得透出**（断言最终 `answer_md` 不含违规条号）。
3. **AC-5.3 引用落地（G-01）**
   Given 某 citation 的 `snippet` 不是对应条 `text` 的子串（或 <10 字），Then 该 citation 被丢弃并记 violation；若丢弃后 citations 为空且回答含实质结论，Then 转拒答。
4. **AC-5.4 零引用实质结论 = 拒答**
   Given 回答含判定性表述（"可以/应当/有权/无效/有效"等）但 citations 为空，Then 判 fail → 拒答模板；Given 回答仅为"民法典未规定/无法回答"，Then 允许无 citation 通过。
5. **AC-5.5 拒答触发条件可枚举（G-02）**
   Then 实现三条明确触发：① `search_articles` 结果为空；② 最高 BM25 分 < `REFUSE_THRESHOLD`（配置项，初值由 S6 校准并记录）；③ 问题被判为超出民法典范围（含"刑法/专利/劳动仲裁"等域外信号）。三者命中任一即 `refused=true`，输出含：原因 + 民法典可覆盖的部分（若有）+ 免责声明。
6. **AC-5.6 免责声明必现（G-03）**
   Then 每条最终输出（含拒答、含 Mock）均携带免责声明要素：非法律意见 / 不构成律师意见 / **条文为 2020-05-28 颁布原文，效力未核验**（来自 `meta.json`）。
7. **AC-5.7 可离线单测**
   Given 无 key 无网络，When 跑 grounding 单测，Then 覆盖上述全部违规/通过分支（≥8 用例），全绿。

**验收清单**
- [ ] 越界条号与未检索条号均被拦截
- [ ] 违规文本不透出，最终输出为拒答/降级
- [ ] snippet 非原文 → 丢弃该引用
- [ ] 无引用的实质结论 → 拒答
- [ ] 三条拒答触发条件可枚举、阈值可配
- [ ] 免责声明含效力未核验提示
- [ ] ≥8 条离线单测全绿

**依赖**：S2（`text` 可比对）；与 S3 约定 §7.3 接口。

---

### S4 · 单页 Web 聊天界面 — [Must / M]

**Story 表述**：作为咨询者，我打开一个网页就能提问，回答下方有可点开的条文卡片，且清楚知道"这不是法律意见"。

**INVEST**：I ✅（按 §7.2 契约可先于 S3 完成，用 mock 数据）· N ⚠️（依赖 S3 的返回结构，已由契约解耦）· V ✅（可演示）· E ✅（首 token/交互）· S ✅ · T ✅（DOM/文本断言）

**范围**：`app/ui.py` + 一条启动命令。**框架待定（Chainlit / Gradio / Streamlit）**——验收语义与框架无关；若框架无法满足某条 AC（如引用卡片），须在 PROGRESS 记录并以等价交互满足。

**Acceptance Criteria**

1. **AC-4.1 可用即开**
   Given 执行启动命令，When 打开首页，Then 无需登录即可对话；**首屏常驻免责声明**（G-03），含"非法律意见"与"条文效力未核验"。
2. **AC-4.2 回答 + 引用卡片（G-01）**
   Given 一次正常问答，Then 回答正文下方渲染 citation 卡片：`article_label` + `context_header`（编/分编/章/节）+ 原文片段；点击卡片展开**完整条文原文**（逐字来自语料，非模型复述）。
   > 注（v0.4，2026-12-28，非规范）：呈现形态按 `UI_SPEC_UX_FIX.md §2.3` 落地为「收起 chip → 点击 / Enter / Space 展开完整条文 + 复制」；**本 AC 契约语义（label + 编章节出处 + 原文可展开）未改**；行内引用标记 `[n]` 属 `UI_SPEC §2.2`，本轮未实现（A-10，见 `PROGRESS.md` I-10）。
3. **AC-4.3 拒答呈现（G-02）**
   Given 超范围提问，Then 显示拒答文案（原因 + 可问什么 + 免责声明），**不显示伪造引用卡片**。
4. **AC-4.4 Mock 模式可见**
   Given 未配置 key，Then 页面顶部（或每条消息）有醒目标识"Mock 模式：未接入生成模型"，且不影响交互。
   > 注（v0.4，2026-12-28，非规范）：呈现形态按 `PROGRESS.md` **DEC-17**（原 DEC-U05）= 单条状态条「演示模式 · 回答为条文摘要模板，仅供演示。」（互斥优先级 `error > low > mock`）；**本 AC 契约语义（Mock 显式可见、不影响交互）未改**。
5. **AC-4.5 多轮与错误态**
   Given 会话内追问，Then 历史消息保留（G-05）；Given 后端 500/超时，Then 显示可读错误 + "重试"入口，页面不白屏。
6. **AC-4.6 安全与渲染**
   Then 前端 bundle/网络响应中**不含任何密钥**（G-06）；LLM 返回的 Markdown 经转义渲染，不得执行内联脚本（XSS 断言）。
7. **AC-4.7 响应式**
   Given 375px 视口，Then 无横向滚动、引用卡片可读。
8. **AC-4.8 无需设计稿**
   Then 默认单栏 + 系统字体 + 1 个强调色即可交付；**不阻塞**等待视觉规范（UI/UX 若提供规范则作为 Should 增强）。

**验收清单**
- [ ] 一条命令启动，免登录
- [ ] 首屏常驻免责声明（含效力提示）
- [ ] 引用卡片含 label + 编章节出处 + 原文片段，可展开全文
- [ ] 拒答无伪造引用
- [ ] Mock 模式显式标识
- [ ] 多轮保留；错误态可重试不白屏
- [ ] 无密钥泄漏；Markdown 安全渲染
- [ ] 375px 可用

**依赖**：S3（或先按 §7.2 契约用 fake backend 开发）。**需 UI/UX**：仅"引用卡片信息层级"轻量建议，非阻塞。

---

### S6 · 黄金查询集与评测门禁 — [Must / M]

**Story 表述**：作为项目负责人，我需要一套可复跑的 8–12 条黄金查询与指标报告，以便用数字而非感觉判断 MVP 是否可以发布。

**INVEST**：I ✅（黄金集可先于实现写完）· N ✅ · V ✅（发布门禁）· E ✅ · S ✅ · T ✅（指标阈值）

**范围**：`data/eval/golden_queries.jsonl`（schema 见 §7.4，**由 QA 填实值**）+ `scripts/eval.py` + 报告。

**Acceptance Criteria**

1. **AC-6.1 Schema 校验**
   Given 黄金集文件，Then 每行通过 §7.4 校验（字段齐备、`id` 唯一、`type` ∈ 枚举、`expected_article_nos` 为 int 数组且 ∈[1,1260]）；不合格则评测脚本**拒绝运行**并指出行号。
2. **AC-6.2 覆盖度**
   Then 条数 8–14（12 行基线集原样合规；上限 13–14 仅留给 `term`/`out_of_range` 行，见 §7.4 规则 8）；`type` 分布：`colloquial` ≥3、`direct_no` ≥2、`cross_part` ≥2、`out_of_scope` ≥2（`term`/`out_of_range` **不冲抵**上述四类配额）；`out_of_scope` 与 `out_of_range` 行 `expected_article_nos=[]`；无重复 `query`。
3. **AC-6.3 检索指标**
   Then 输出 recall@5（总体 + 分 type）与 MRR；`direct_no` 类 recall@1 必须 = 1.0（条号直达）。
4. **AC-6.4 端到端指标**
   Given `--mode live`，Then 额外输出：引用正确率（citation ⊆ expected 的比例）、拒答正确率、**幻觉条号计数**（G-04 违规数）、平均步数与延迟。
5. **AC-6.5 发布门禁（Must 通过线）**
   Then 以下条目逐条判定，**口径一律为留出集**（§7.5；不得用 dev 集或已参与调参的 `golden_queries.jsonl` 代替）：**阻断项 = ①' + ②③④⑤ 共 5 条**；① 为**观测项（不阻断）**。
   ① **L2 观测项（不阻断）**：`recall@5` 及 `recall@5×N`（N≤5，含 agentic 查询改写）仅作**诊断观测记录**，用于定位 ①' 掉分根因（召回不足 vs 生成不足）；原「`recall@5 ≥ 0.70`」的阻断资格**已降级**（依据 `METRIC_DECISION.md §3`、`PROGRESS.md DEC-11`）；
   ①' **L1 端到端答案正确率（主门禁）**：域内行（`expected_article_nos` 非空）当且仅当 `citations ∩ expected ≠ ∅` **且** 每条引用均为语料原文可核验子串 **且** 幻觉条号 = 0 **且** 非空答 → 计 1 分（空答/置 `refused=false` 但 `citations=[]` 计 0 分）；应拒答行仍由 ② 判定、不混入本项分子分母。判据形式：过渡期（n=9）**Wilson 95% 下界 ≥ 0.60**，留出集扩至 **n≥30** 后改用**点估计 ≥ 0.90**——**上述数值一律标记 `[Hypothesis / 待校准]`，待 QA `EVAL_METRIC_V2.md` 实测回填；实测前不得判定通过**（依据 `METRIC_DECISION.md §4`）；
   ② 应拒答集拒答率 = 100%（应拒答集 = `type ∈ {out_of_scope, out_of_range}` 的行，见 §7.4 规则 6）；
   ③ 幻觉条号 = 0（G-04 违规数）；
   ④ 引用正确率 ≥ 0.80；
   ⑤ **域内误拒率 ≤ 0.05**。分子 = 留出集「域内行」中 `refused=true` 的行数 **+** `refused=false` 但 `citations=[]` 的行数（空答等同拒答，防改标志位刷绿）；分母 = 留出集「域内行」总数。「域内行」= `type ∈ {colloquial, direct_no, cross_part, term}` **且** `expected_article_nos` 非空的行；`out_of_scope`/`out_of_range` 行**不进分母**（它们必须被拒答，计入 ② 而非本条）。按 (分子/分母) 保留 4 位小数与 0.05 比较；分母 n ≤ 19 时 1 条误拒即 ≥ 0.05，等价零容忍（现状：留出集域内行 17 条 = holdout 9 + qa_in_domain 8，即本轮为 0 容忍；QA 实测误拒 5 条，见 QD-25）。
   **任一阻断项不达标（含 ①' 与 ⑤）→ 脚本退出码非 0，并输出差距明细（含 ⑤ 与 ①' 的分子/分母原值），不得标记可发布。**
   > 变更：2026-12-26 由 recall@5 单点门禁改为 L1 答案正确率主判据（依据 `METRIC_DECISION.md`，用户授权）。① 降级为 L2 观测；②③④⑤ 数值与口径未改；①' 数值为 `[Hypothesis]`，**M3 判定不变（仍 ⛔，L1 待测）**。
6. **AC-6.6 离线可跑**
   Given 无 key，When `--mode mock`，Then 至少跑通检索指标 + 拒答指标（生成类指标标记 `n/a`），退出码 0。
7. **AC-6.7 报告留痕**
   Then 生成 `data/eval/eval_report_<YYYY-MM-DD>.json` + 控制台摘要表；报告含语料 `content_sha256_16` 与 `currency_verified` 值（防"评测的是旧语料"）。

**验收清单**
- [ ] golden_queries.jsonl 通过 schema 与覆盖度校验
- [ ] eval 输出 recall@5 / MRR / 分 type
- [ ] live 模式输出引用正确率、拒答率、幻觉数
- [ ] 门禁不达标 → 非 0 退出 + 差距明细（含域内误拒率 ≤5% 一条）
- [ ] 无 key 可跑 mock 模式
- [ ] 报告落盘并含语料哈希与效力状态

**依赖**：S2（检索指标）、S3+S5（端到端）。**QA Owner**：填实值并记录核对依据（见 §7.4 填实规则）。

---

### S7 · 交叉引用一跳扩展 — [Should / S]

**Story 表述**：作为咨询者，我希望在得到主条文后还能看到"它引用了哪些条"，以便顺着法律链条理解。

**AC（Given/When/Then）**
1. Given `refs.jsonl` 中 `mf-0327 → 243/245` 的边，When `get_related_articles(327)`，Then 返回 `{out:[243,245], in:[...]}`，每条含 label 与 `raw`（原文引用写法）。
2. Given 无引用的条（`ref_count=0`），Then 返回空数组且 `ok=true`。
3. Given 深度参数 `depth=1`（默认且 MVP 唯一支持），When 请求 `depth=2`，Then 返回 `BAD_ARGS`（不递归，防环）。
4. Then 结果在 S4 中以"相关条文"分区展示，点击同样可溯源。

**验收清单**：[ ] 出/入边正确 [ ] 无引用返回空 [ ] depth 限制 [ ] UI 分区展示

**依赖**：S2。**不阻塞发布**。

---

### S8 · 运行追踪与可调试面板 — [Should / S]

**Story 表述**：作为开发者/演示者，我需要看到每次回答经过了哪些工具调用与耗时，以便排查"为什么没检索到"。

**AC**
1. Given 一次问答，Then 落盘一条 trace（JSONL）：`trace_id, ts, mode, steps[{tool, args, k, top_ids, elapsed_ms}], tokens_in/out, latency_ms, refused, violations`。
2. Given 打开 UI 调试开关，Then 可查看本轮 trace 摘要（工具名 + 命中条号）；默认关闭。
3. Then trace 中**不含** key、不含完整用户隐私文本之外的内容；文件路径为相对目录 `data/traces/`。
4. Given 无 key（mock），Then trace 仍生成（便于演示）。

**验收清单**：[ ] trace 字段齐全 [ ] UI 可开关查看 [ ] 无密钥 [ ] mock 下可用

**依赖**：S3。**不阻塞发布**。

---

### S9 · 会话持久化与导出 — [Could / S]

**AC**
1. Given 关闭页面再打开，Then 可恢复历史会话（SQLite `sessions` 表）。
2. Given 点击"导出"，Then 生成 Markdown：问答 + 引用清单（label + 出处 + 原文）+ 免责声明。
3. Given 导出内容，Then 引用与原文一致（复用 G-01 校验）。

**验收清单**：[ ] 重启恢复 [ ] Markdown 含引用清单与免责 [ ] 引用一致

**依赖**：S4。

---

## 6. 里程碑与关键路径

| 里程碑 | 内容 | 出口条件（Exit Criteria） | 状态 |
|---|---|---|---|
| **M0 Reading & Triage** | 语料盘点、范围收敛、Backlog | 本文件 + PROGRESS.md 落盘 | ✅ 已完成 |
| **M1 可检索地基** | S1 → S2 | 一条命令建索引；3 个工具单测全绿；条号直达 top-1；无 key 可跑 | 待启动 |
| **M2 端到端闭环** | S3 + S5（并行）→ S4 | 口语化提问返回带合法引用回答；无依据必拒答；Mock 模式可演示 | 待启动 |
| **M3 验收门禁** | S6 →（S7/S8 并行） | §AC-6.5 五条门禁全绿（留出集口径）+ 报告落盘 | 待启动 |
| **M4 可选增强** | S9、向量检索（需重新立项） | 由 Hub 决定 | 未排期 |

**关键路径**：`S1 → S2 → S3 → S5 → S6`（S6 是发布门禁，不可后置）。
**可并行**：S4（对 §7.2 契约开发）、S5（对 §7.3 契约开发）、S7/S8。
**建议排期（交付优先，非承诺）**：M1 = 0.5–1 天；M2 = 1.5–2 天；M3 = 0.5–1 天。

---

## 7. 接口与数据契约（实现前先冻结，避免返工）

### 7.1 ToolResult（S2 输出）
```jsonc
{
  "tool": "search_articles",
  "ok": true,
  "elapsed_ms": 12,
  "results": [{
    "rank": 1,
    "article_no": 510,
    "article_label": "第五百一十条",
    "context_header": "第3编　合同 > 第1分编　通则 > 第4章　合同的履行",
    "snippet": "合同生效后，当事人就质量、价款或者报酬、履行地点等内容没有约定或者约定不明确的…",
    "score": 12.34,
    "source_ref": "articles.jsonl#mf-0510"
  }],
  "error": null
}
// error: {"code": "OUT_OF_RANGE|BAD_ARGS|INDEX_MISSING|NOT_IMPLEMENTED", "message": "..."}
```
`get_article` 返回 `article: {article_no, article_label, path[], context_header, text, kuan[], refs[]}`；`list_structure` 返回 `nodes: [{level, title, article_range}]`。

### 7.2 Answer 契约（S3 输出 / S4 消费）
```jsonc
{
  "trace_id": "t-20261225-0001",
  "mode": "live | mock",
  "refused": false,
  "answer_md": "…",
  "citations": [{
    "article_no": 510, "article_label": "第五百一十条",
    "context_header": "第3编　合同 > …",
    "snippet": "（原文连续子串，≥10 字）",
    "source_ref": "articles.jsonl#mf-0510", "granularity": "article"
  }],
  "steps": 2,
  "disclaimer": true,
  "error": null            // {code, message} 当降级/失败
}
```

### 7.3 Grounding 接口（S3 ↔ S5 约定）
```python
validate(answer_md: str, citations: list[dict], allowed_article_nos: set[int],
         retrieved_any: bool, top_score: float) -> Verdict
# Verdict: {pass_: bool, violations: [{"gate": "G-01|G-02|G-04", "detail": str}], final_md: str, refused: bool}
```
S5 可先以固定 fixture 开发；S3 只负责调用与落 `refused`。

### 7.4 黄金查询集 schema（`data/eval/golden_queries.jsonl`，QA 填实值）
```jsonc
{
  "id": "gq-001",              // string, 唯一；格式 gq-NNN
  "query": "房东不退押金怎么办",  // string, 用户原话风格
  "expected_article_nos": [703],// int[], ∈[1,1260]；超范围类为 []
  "type": "colloquial",         // enum: colloquial | direct_no | cross_part | out_of_scope | term | out_of_range（后两值为新增，仅增不删，语义见规则 5–6）
  "notes": "核对依据：第703条为租赁合同定义…（须写明依据）"
}
```
**填实规则（写进 AC-6.1 的判定口径）**
1. 每条 `expected_article_nos` 必须**打开 `articles.jsonl` 逐条核对原文**后填写，禁止凭记忆；`notes` 记录核对依据。
2. `colloquial`：口语化描述场景，不出现法条术语；`direct_no`：直接给条号（如"第五百一十条说了什么"）；`cross_part`：跨编概念（如同时涉及总则与合同编）；`out_of_scope`：民法典不覆盖（如专利、刑事、行政处罚）。
3. 每条 expected 建议 1–3 条，宁少勿滥（多余期望会拉低 recall 并掩盖真实问题）。
4. 文件**不得**包含真实个人信息；不得提交任何密钥。
5. `term`（新增）：查询体为**法条术语或法律概念本身**（如"违约金""高空抛物""好意同乘"），期望命中该术语在民法典中定义/直接规定的那条。与 `colloquial`（生活化叙事，如"房东不退押金"）区分：术语类不得计入 `colloquial` 配额。填实：`expected_article_nos` 为术语对应条（1–2 条），`notes` 写明"术语—条号"对照依据。
6. `out_of_range`（新增）：条号语法合法但**数值越界**（`<1` 或 `>1260`，如"第1261条""第0条"）。`expected_article_nos` 必须 = `[]`；该行属**应当拒答**行，计入 AC-6.5 ② 的分母；**不得**再用 `direct_no` + `expected=[]` 表达（这是 QD-21/QD-06 口径失真的根因）。与 `out_of_scope` 的区别：`out_of_scope` = 题面超出民法典（刑事/专利/行政处罚…），`out_of_range` = 题面在域内但条号不存在。
7. **向后兼容（不失效承诺）**：`colloquial|direct_no|cross_part|out_of_scope` 语义与约束不变；已填实的历史行（`golden_queries.jsonl` 12 行、`holdout` 15 行、`qa_in_domain_round2` 8 行）**无需迁移**即可继续通过 AC-6.1；旁注字段 `qa_type` 仍为 QA 自由标注位，不参与 schema 校验。
8. AC-6.2 配额口径：`colloquial ≥3 / direct_no ≥2 / cross_part ≥2 / out_of_scope ≥2` 只由四个原值计算；`term`/`out_of_range` 行可作额外行把总数抬到 13–14（每新值 ≤2 行），但不得冲抵、也不得用于满足原四类配额。AC-6.2 覆盖度只校验**主集**（`golden_queries.jsonl` 及其留出对应集）；专项留出集（如 `qa_in_domain_round2.jsonl` 全为 `colloquial`）不受四类配额约束。
9. **冻结基线内的遗留空期望行**（`direct_no` + `expected=[]`，现存 `gq-003` 第1261条、`gq-015` 第0条）：因 §7.5 禁止修改冻结集，本轮保持原样；它们既不入 AC-6.5 ② 也不入 ⑤ 的分母，对门禁**零贡献**——不得以"该行已拒答"作为通过依据。下一轮冻结新基线时由 QA 改判为 `out_of_range`，此后自动进入 ②。

### 7.5 留出集协议（防过拟合；Round-2 判 FAIL 的防复发条款）

**集合分类与实现方权限**
| 角色 | 文件 | 现状（2026-12-25 清点） | 实现方权限 |
|---|---|---|---|
| 调参集（dev） | `data/eval/dev_queries.jsonl` | 28 行 | 可读、可改；阈值/词表/分词策略只允许据此类调 |
| 开发基线（seen） | `data/eval/golden_queries.jsonl`、`golden_queries.smoke.jsonl` | 12 / 12 行 | 可读、可调参；**不得作为发布判定口径** |
| 冻结留出集（holdout） | `data/eval/golden_queries.holdout.jsonl`、`data/eval/qa_in_domain_round2.jsonl` | 15 / 8 行 | **只读**：不得增删改行，不得据其逐条加规则/词表/特例 `if` |
| 后续留出集 | QA 新建的 `data/eval/*.holdout.jsonl`、`data/eval/qa_in_domain_*.jsonl` | — | 同上（只读） |

**协议条款**
1. **调参边界**：调参只允许用 dev 集与开发基线。留出集可被 `scripts/eval.py` / `scripts/qa_holdout.py` 读取以算指标，但**不得据留出集单条失败添加特例**（同义词表、停用词、`if query == ...` 分支等）；发现误拒/漏检索，必须回到 dev 集构造**非留出用词**的等价用例复现后再修。
2. **零豁免**：留出集任一文件被改动（增删改行、改 `expected`、改 `type`）→ 本轮**直接判 FAIL**，不因"只是笔误/只是补 expected"豁免。
3. **机械判定方式**：复测时逐文件比对下表冻结基线 `sha256_16`（`shasum -a 256 <file> | cut -c1-16`）；任一不一致即触发条款 2。基线只能由 QA 追加新行并注明原因与日期，**旧行不得删除**。

| 文件 | 行数 | sha256_16（TPM 记录，QA 复核） |
|---|---|---|
| `golden_queries.holdout.jsonl` | 15 | `c38fc619cf47d9f4` |
| `qa_in_domain_round2.jsonl` | 8 | `c6b2a1b02cfbfedb` |

4. **自动查重**：dev 集与留出集之间必须跑 `scripts/qa_holdout.py` 的 `leakage_vs_seen_sets`，结果必须为 **0 条**；非 0（留出 query 已出现在已见集合）→ 该留出集视为污染，本轮指标不得用于发布判定，须 QA 换行后复测。
5. **发布判定口径**：发布 = AC-6.5 五条门禁在**留出集**上全绿；dev 集指标仅供调参。出现"dev 高 / holdout 低"时，**不得**调低门禁阈值或改 `GATES` 默认值来通过（阈值变更须 QA 书面同意并记入本节）。

### 7.6 环境变量（不含密钥值）
| 变量 | 默认 | 说明 |
|---|---|---|
| `DEEPSEEK_API_KEY` | （空） | 空 → **Mock 模式**（不崩、明确提示） |
| `DEEPSEEK_BASE_URL` | OpenAI 兼容官方地址 | 由 coder 在 README 写明，不硬编码到代码 |
| `DEEPSEEK_MODEL` | `deepseek-flash` | 可切换（现行 ID = DeepSeek-V4.1-Flash；`deepseek-chat` 已下线） |
| `RETRIEVER_BACKEND` | `bm25` | 仅 `bm25` 可用；`vector/hybrid` → NOT_IMPLEMENTED |
| `MAX_AGENT_STEPS` | `4` | 防死循环 |
| `TOP_K` | `5` | 检索条数 |
| `REFUSE_THRESHOLD` | 由 S6 校准后写入 | BM25 分数下限 |
| `DB_PATH` | `data/index/minfadian.db` | 相对路径 |

---

## 8. 质量门禁 × Story 矩阵

| Story | G-01 引用 | G-02 拒答 | G-03 免责 | G-04 不编造 | G-05 多轮 | G-06 无密钥 |
|---|---|---|---|---|---|---|
| S1 | — | — | — | — | — | ✅ |
| S2 | ✅ snippet 子串 | ✅ 空结果可判 | — | — | — | ✅ |
| S3 | ✅ | ✅ refused 落位 | ✅ | ✅ 白名单输入 | ✅ | ✅ |
| S5 | ✅ 校验器 | ✅ 三触发 | ✅ | ✅ 拦截 | — | — |
| S4 | ✅ 卡片 | ✅ 呈现 | ✅ 常驻 | ✅ 不透出 | ✅ | ✅ |
| S6 | ✅ 引用正确率 | ✅ 拒答率 | ✅ 报告含效力 | ✅ 幻觉计数 | — | ✅ |

---

## 9. 假设与待确认（Hub 决策项）

**假设（若被推翻需重估 Backlog）**
- **A-01**：PRD 未单独成文，本 Backlog 以用户原话 + 语料 README 为上游；**产品价值判断未经 PM 复核**（本文件不越权改范围）。
- **A-02**：MVP 定位为**单机/内测演示**（单用户、无鉴权、≤5 QPS），不做并发压测与多租户。
- **A-03**：民法典是**唯一知识源**；民法典未覆盖的问题一律拒答并说明，不引入其他法律/司法解释。
- **A-04**：语料为 2020-05-28 颁布原文且 `currency_verified=false`；MVP **对外演示可接受**，前提是免责声明含"效力未核验"且不用于真实法律决策。
- **A-05**：索引粒度默认**条级**（1260）；款级仅用于展示细化，不入检索（遵守 README 择一约束）。

**待 Hub 确认（不阻塞 M1，但阻塞 M2 定稿）**
- **Q-01** UI 框架（Chainlit / Gradio / Streamlit）——**不影响验收语义**，S4 已按框架无关写 AC。
- **Q-02** 是否在 M3 后启用向量检索（当前仅留扩展点，不实现）。
- **Q-03** 是否需法务做效力核验（`currency_verified` 置 true 的动作与责任人）。
- **Q-04** 是否需要对外可访问部署（影响鉴权/限流 Story，当前不在 Backlog）。

---

## 10. 变更记录

| 版本 | 日期 | 变更 | 作者 |
|---|---|---|---|
| v0.1 | 2026-12-25 | 初版：6 Must + 2 Should + 1 Could；冻结 §7 契约；定义 G-01~G-06 门禁与黄金集 schema | Technical PM |
| v0.2 | 2026-12-25 | 修 QD-24：AC-6.5 增第 5 条"域内误拒率 ≤5%（留出集口径，空答计入分子）"并明确 5 条全为留出集口径；修 QD-21：§7.4 `type` 枚举新增 `term`/`out_of_range`（仅增不删，附语义与填实规则 5–9），AC-6.2 上限 8–12 → 8–14 供新值使用；新增 §7.5 留出集协议（防止过拟合），原 §7.5 环境变量顺延为 §7.6 | Technical PM |
| v0.3 | 2026-12-26 | 改 AC-6.5：原 ①`recall@5 ≥ 0.70` **降级为 L2 观测项（不阻断）**；**新增 ①' L1 端到端答案正确率主门禁**（过渡期 Wilson 95% 下界 ≥0.60 / n≥30 后点估计 ≥0.90，均标 `[Hypothesis]`）；②③④⑤ **原样未改**；该 AC 下加变更注记。依据 `METRIC_DECISION.md`（DEC-11，用户授权），未改 §7 契约、未动冻结基线 sha、未新增需求 | Technical PM |
| v0.4 | 2026-12-28 | **仅新增非规范性注记**（AC-4.2 引用卡交互形态、AC-4.4 Mock 标识呈现形态，分别指向 `UI_SPEC_UX_FIX.md §2.3` 与 `PROGRESS.md` DEC-17）；**未改任何 AC 契约语义、未改 §7 冻结契约、未改 AC-6.5 门禁与 `GATES` 默认值** | Technical PM |
