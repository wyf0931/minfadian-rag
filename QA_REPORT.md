# QA_REPORT.md — 民法典条文咨询助手 Agentic RAG MVP（独立验收）

| 项 | 值 |
|---|---|
| 验收角色 | **QA & Eval Engineer（独立验收 / Builder ≠ Verifier）** |
| 验收对象 | coder 交付的 MVP（`app/`、`scripts/`、`tests/`、`data/eval/golden_queries.smoke.jsonl`） |
| 验收依据 | `USER_STORIES.md` §5（S1/S2/S3/S5/S4/S6 AC）、§2（G-01~G-06）、§7（冻结契约）、`ARCHITECTURE.md` ADR-01/04/05、`PROGRESS.md` §9 |
| 环境 | Python 3.12.16（.venv）、SQLite 3.54.1（含 FTS5）、**无 `DEEPSEEK_API_KEY`（实测 `os.environ` 中不存在，工作区无 `.env`）→ 全程 Mock 模式** |
| 日期 | 2026-12-25 |
| QA 自建资产 | `data/eval/golden_queries.jsonl`（12 条，QA 自填）、`scripts/qa_eval.py`、`scripts/qa_adversarial.py`、`scripts/qa_ui.py`、`.probe_qa/`（证据落盘） |

> **本报告不采信 coder 的测试作为通过证据**：`tests/` 与 `scripts/eval.py` 的 smoke 集被**复跑**（结果：35 passed / recall 0.95，可复现），但门禁判定一律以 QA 自建用例为准。coder 的 smoke 黄金集**未被**用作正式评测集。

> 🔁 **Round 2 复测已追加在文末**（`# Round 2 · 独立复测`）：coder 修复后，机制层 7 项真修 PASS，但**留出集泛化崩塌**（recall@5 1.0 → 0.1111），Verdict 仍为 **FAIL**。Round 1 记录全部保留。

---

## 0. 总体结论

| 结论 | 说明 |
|---|---|
| **Verdict** | **FAIL（需修复后复测）** |
| 一句话理由 | 确定性门禁层（G-01/G-03/G-04）与 UI 链路**实测通过**，但 **AC-6.5 发布门禁的 4 条中 2 条 FAIL**（`out_of_scope` 拒答率 80% ≠ 100%；引用正确率 0.7143 < 0.80），且根因是 P1 级实现缺陷（`REFUSE_THRESHOLD` 在生产路径上**永久失效**、域外信号表不全、口语化域内问题被误拒），**不得标记为可发布**。 |
| 可演示性 | **可演示（带声明）**：检索链路、引用卡片、拒答模板、免责声明、Mock 标识、390px 无溢出均已实测可用；但**不得**对外宣称满足发布门禁，且**真实 DeepSeek 链路全部未验证**。 |

---

## 1. 门禁验收矩阵（G-01~G-06）

| 门禁 | 判定 | 证据（命令 + 关键输出行） |
|---|---|---|
| **G-01 引用可溯源** | **PASS** | `python scripts/qa_eval.py` → `snippet 非原文行 = []`（8 条检索 × 5 结果全部为原文连续子串且 ≤200 字）；`get_article(510)` sha256 与 `articles.jsonl` 一致；UI 卡片展开含 `article_label + context_header + 原文`（`[PASS] C2-b/C2-c`）。**已知缺口**：G-01 不校验"正文原文归属"（见 QD-11）。 |
| **G-02 无依据拒答** | **FAIL** | `python scripts/qa_adversarial.py` → `[FAIL] B3-a 域外 10 条拒答率 = 100%: 8/10 拒答；未拒答=['公司欠我工资能去劳动局告吗','公司股东分红怎么交税']`；同时 `[FAIL] B3-b 域内 5 条不得误拒: 误拒=['老公偷偷借钱，我要替他还吗']`。三触发中 ② 阈值在生产路径上**永不命中**（QD-02），③ 信号表缺失税务/劳动报酬类（QD-01）。 |
| **G-03 免责声明** | **PASS** | `qa_eval.py` → `免责声明缺失 = []`（12/12 输出含"不构成法律意见"+"效力未核验"，含拒答与 Mock）；UI 首屏实测 `[PASS] C1-a`；prompt injection 用例 `[PASS] B2-b`。 |
| **G-04 不得编造** | **PASS（规格内）** | `[PASS] B1-a` 第9999条 → `refused=True`，违规文本不透出；`[PASS] B1-b` 未检索的第1条 → 拦截；`[PASS] B1-c` 重写后仍失败 → 结构化拒答 + "可能相关的条文"；黄金集 `幻觉条号数 = 0`。**规格缺口**：正文可透出未检索条文**原文**（不带条号）→ `[UNVERIFIED] B1-d`（QD-11）。 |
| **G-05 多轮上下文** | **FAIL（mock 口径）/ UNVERIFIED（live）** | 机制 PASS：`[PASS] B6-a` 第二轮 messages = `['system','user','assistant','user','assistant','tool']`（含上轮问答）。但 mock 端到端 FAIL：`[FAIL] B6-b` "那它的例外呢？" → `refused=True, hits=[[]]`；`[FAIL] B6-c` "那违约金过高怎么办？" → 串到 `第691条`（保证范围），未回到 585。live 未验证（无 key）。 |
| **G-06 无密钥** | **PASS** | `[PASS] B9-a 全仓无密钥/私密路径泄漏: 命中={}`（扫描 `sk-`、`api_key="…"`、`DEEPSEEK_API_KEY=<非空>`、`/Users/<name>/`）；`[PASS] B9-b` `.env` 在 `.gitignore` 且工作区无 `.env`；`[PASS] B9-c` `.env.example` 为空占位。**残留风险**：`Config` dataclass 的 `repr` 不脱敏（QD-20）。 |

---

## 2. Story × AC 验收矩阵

### S1 · 语料装载与 FTS5 索引

| AC | 判定 | 证据 |
|---|---|---|
| AC-1.1 构建成功与统计 | **PASS** | `python scripts/build_index.py` → `articles=1260 refs=65 chars=96726`，exit 0，耗时 **0.43s**；`articles` 表 1260 行，`article_no` 1..1260 无缺无重（`distinct=1260`）。 |
| AC-1.2 粒度互斥 | **FAIL** | `grep -n "granularity\|argparse" scripts/build_index.py` → 无参数解析；`index.build()` 硬编码 `chunks_article.jsonl`。**`--granularity kuan` 未实现**（QD-14）。 |
| AC-1.3 条号精确直达（三写法） | **FAIL** | `[FAIL] B5 条号直达 top-1 均为 510: {'第五百一十条说了什么': 510, '510条': None, '第510条': 510}`；补充：`'510'`→`[]`、`'五百一十'`→`[602,616,626]`（QD-03）。 |
| AC-1.4 术语命中 | **PASS** | 黄金集 term 类 3/3 recall@5 = 1.0（585/1254/1217 均在 top-5）。 |
| AC-1.5 tokenizer fail-fast | **UNVERIFIED** | 实现为"jieba 预分词 + unicode61"（`meta.tokenizer='jieba+unicode61'`），**无构建前 tokenizer 探测**；FTS5 缺失时只能靠 `CREATE VIRTUAL TABLE` 抛错被 `except Exception` 兜住（提示不含"改 trigram/预分词"的可操作建议）。本机 FTS5 可用，无法构造失败场景。 |
| AC-1.6 幂等与原子性 | **幂等 PASS / 原子性 FAIL** | `[PASS] B7-a` 两次构建 `{'articles':1260,'fts':1260,'refs':65,'chars':96726,'sha':'651b787d1f291680'}` 完全一致（字节级相同）；**原子性 FAIL**：破坏第 601 条 `article_id` 后构建 → `KeyError`，**残留 40960 字节半成品 db**（QD-13）。 |
| AC-1.7 输入容错 | **FAIL** | 破坏 `articles.jsonl` 第 5 行 → 报错为 `JSONDecodeError: Unterminated string starting at: line 1 column 16`：**既无文件相对路径，也无 JSONL 行号**（`line 1 column 16` 是 JSON 内部偏移）（QD-13）。 |
| AC-1.8 非功能 | **PASS** | 构建 0.43s ≤60s；db 1.87MB ≤50MB；构建过程无网络（纯本地 JSONL + sqlite）。 |

### S2 · 检索工具层

| AC | 判定 | 证据 |
|---|---|---|
| AC-2.1 统一返回结构 | **PASS** | 三工具均返回 `{tool, ok, elapsed_ms, results/article/nodes, error}`；`ok=false` 时 `error.code ∈ {OUT_OF_RANGE,BAD_ARGS,INDEX_MISSING,NOT_IMPLEMENTED}`（实测 4 类均出现）。 |
| AC-2.2 条号直取正确性 | **PASS** | `get_article(510)` → `article_label="第五百一十条"`、`context_header` 含 `第3编/合同/第4章`、`text` sha256 与语料**一致=True**。 |
| AC-2.3 越界与坏参不抛栈 | **PASS** | `get_article`：`0/-1/1261/10**9`→`OUT_OF_RANGE`；`"abc"/True/510.0/None`→`BAD_ARGS`；`"510"`/`" 510 "`→ok。 |
| AC-2.4 空结果是合法结果 | **PASS** | `search_articles("如何申请专利")` → `ok=True, results=[]`。 |
| AC-2.5 snippet 可校验 | **PASS** | 40 条结果全部：`≤200 字`、`snippet in text`、`source_ref` 形如 `articles.jsonl#mf-xxxx`。 |
| AC-2.6 无 LLM 可测 | **PASS** | `python -m pytest -q` → **35 passed**；`app/tools/retrieval.py` 无 LLM import。 |
| AC-2.7 向量扩展点 | **FAIL（部分）** | `RETRIEVER_BACKEND=vector` → `ToolError code=NOT_IMPLEMENTED, msg=检索后端 'vector' 未在 MVP 实现（仅 bm25）…不做静默降级`（**未静默降级 = PASS**）；但 (a) 不在**启动时**报错（`ui.py`/`smoke_cli` 启动正常）；(b) 错误被 agent 吞掉，用户只看到"未在民法典中检索到相关条文"（QD-09）。`Retriever` Protocol 存在 ✓。 |
| AC-2.8 非功能 | **PASS** | `search_articles` p50 **0.25ms** / p95 **0.37ms**（冷启动首查 185.7ms）；`get_article` p50 0.0ms；`list_structure` p95 0.02ms。全部 ≤200ms。 |

### S3 · Agentic 编排

| AC | 判定 | 证据 |
|---|---|---|
| AC-3.1 主路径（口语化 → ≥1 工具 + 合法引用） | **PASS（mock 口径）/ UNVERIFIED（live）** | mock：`房东不退押金怎么办` → steps=2（`search_articles`→`get_article`），citations=[703] ⊆ 工具返回。live 无 key 未验证。 |
| AC-3.2 多步与早停 | **PASS** | mock 轨迹恒为 step≥2；trace 记录 `steps`（黄金集 avg_steps=1.5，拒答行 steps=0/1）。 |
| AC-3.3 步数上限与超限行为 | **PASS** | `MAX_AGENT_STEPS=2` + 循环 LLM → `steps=2, refused=False`，输出"已检索到相关条文…未能在限定步数内确定完整结论"，未编造。 |
| AC-3.4 Mock 模式 | **PASS** | 无 key 正常启动；回答首行 `（Mock 模式：未接入生成模型…）`；工具真实执行；`[PASS] B8-a~d`。 |
| AC-3.5 上游故障降级 | **PASS（降级路径）/ UNVERIFIED（真实 401/429 重试）** | 注入 `LLMError("RATE_LIMIT")` → `error={'code':'RATE_LIMIT',…}`，回答降级为"检索结果直出"，citations=1，会话不中断。真实重试逻辑仅代码审查（`for attempt in range(2)`）。 |
| AC-3.6 多轮上下文 | **机制 PASS / mock 端到端 FAIL** | `[PASS] B6-a`（history 传递）；`[FAIL] B6-b/B6-c`（指代未消解→拒答 / 串味到 691）；`[PASS] B6-d` 新会话不串味。 |
| AC-3.7 上下文来源与 token 预算 | **FAIL** | 条文仅来自工具结果 ✓；但 `MAX_INPUT_TOKENS` **只在 `config.py` 定义，全仓无使用点**（`grep -rn max_input_tokens app scripts` 仅命中 config）；无"单轮 ≤8k tokens 截断 + `truncated=true`"逻辑（仅单条工具结果 2000 字截断）。2000 字输入实测 `truncated=False`（QD-08）。 |
| AC-3.8 输出结构 | **PASS** | 返回含 `trace_id/mode/refused/answer_md/citations/steps/disclaimer/error`；`refused` 由 grounding 判定写入（拒答时 `citations=[]`）。 |

### S5 · Grounding 校验层

| AC | 判定 | 证据 |
|---|---|---|
| AC-5.1 条号白名单 | **PASS** | `[PASS] B1-a/B1-b`；越界与"存在但未检索"两类均判违规。 |
| AC-5.2 违规处理闭环 | **PASS** | `[PASS] B1-c`：一次重写仍违规 → 结构化拒答 + 列出可能相关条文（第585条），`9999/8888` 均不透出。 |
| AC-5.3 引用落地 | **PASS** | snippet 非原文/`<10` 字 → 丢弃并记 violation（`qa_eval` `snippet 非原文行=[]` 反向验证）。 |
| AC-5.4 零引用实质结论=拒答 | **PASS** | `validate()` 中 `_has_substantive_claim` + 空 citations → G-01 violation。 |
| AC-5.5 拒答三触发可枚举 | **FAIL（③ 与 ② 无效）** | ① 空结果 ✓；② `top_score < REFUSE_THRESHOLD` —— **代码在但生产路径永不命中**（QD-02）；③ 域外信号表缺 `税/纳税/工资/劳动局/分红` 等（QD-01）。 |
| AC-5.6 免责声明必现 | **PASS** | 12/12 输出（含拒答、含 mock）含"不构成法律意见"+"2020-05-28 颁布原文，效力未核验"。 |
| AC-5.7 离线单测 ≥8 | **PASS** | `tests/test_grounding.py` 全绿；QA 另加 6 条对抗用例全绿（B1/B2）。 |

### S4 · Web UI（真实浏览器渲染，390px）

| AC | 判定 | 证据（`python scripts/qa_ui.py`，Chromium headless，viewport 390×844） |
|---|---|---|
| AC-4.1 可用即开 + 首屏免责 | **PASS** | `curl /` → `status=200`、`<title>民法典条文咨询助手</title>`；`[PASS] C1-a` body 含"不构成法律意见"+"效力未核验"；免登录。 |
| AC-4.2 回答 + 引用卡片 | **PASS** | `[PASS] C2-a` 页面含"第七百零三条"；`[PASS] C2-b` 含"第3编/租赁合同"；`[PASS] C2-c` 侧边展开面板含原文"出租人将租赁物交付承租人使用…"（面板字数 34，标题 `第七百零三条　第3编　合同 > 第2分编　典型合同 > 第14章　租赁合同`）。 |
| AC-4.3 拒答呈现（无伪造卡片） | **PASS** | 拒答时 `citations=[]`（`qa_eval` 全部拒答行 `cited=[]`），UI 元素列表为空。 |
| AC-4.4 Mock 可见 | **PASS** | `[PASS] C1-b` 首屏含"Mock 模式"；每条消息前缀 `**[Mock 模式]**`。 |
| AC-4.5 多轮与错误态 | **多轮 PASS / 错误态 UNVERIFIED** | 多轮：两轮后页面仍保留第一轮问题与回答（`保留第一轮问题=True, 保留第一轮回答(703)=True`），无横向溢出。错误态（后端 500/超时）未构造。 |
| AC-4.6 安全与渲染 | **PASS** | `[PASS] C2-d` 发送 `<img src=x onerror=alert('xss')>押金` → `alert 触发=[] 注入 img 节点数=0`；`unsafe_allow_html=false`；响应中无密钥。 |
| AC-4.7 响应式（375/390px） | **PASS** | `[PASS] C3` `scrollWidth=390 clientWidth=390 bodyScrollWidth=390`（长条文/长输入两轮后仍 390）。 |
| AC-4.8 无需设计稿 | **PASS** | 单栏 + 系统字体 + 单强调色，默认可用。 |

### S6 · 黄金集与评测门禁（详见 `EVAL_REPORT.md`）

| AC | 判定 | 证据 |
|---|---|---|
| AC-6.1 Schema 校验 | **PASS** | QA 黄金集 12 行通过 `qa_eval.check_schema` + `scripts/eval.py` 自带校验（`dist={'direct_no':3,'cross_part':3,'colloquial':3,'out_of_scope':3}`）。 |
| AC-6.2 覆盖度 | **PASS** | 12 条；colloquial 3 / direct_no 3 / cross_part 3 / out_of_scope 3；无重复 query。**契约缺口**：§7.4 枚举无 `term`（见 QD-21）。 |
| AC-6.3 检索指标 | **PASS** | recall@5 / MRR / 分 type / direct@1 均输出（QA 口径 0.75 / 0.6875 / 1.0）。 |
| AC-6.4 端到端指标（live） | **UNVERIFIED** | 无 key，live 未跑；mock 口径已输出。 |
| AC-6.5 发布门禁 | **FAIL** | `recall@5` 0.75（QA 口径）/ **0.6667（eval.py 口径，<0.70）**；`out_of_scope` 拒答率 **0.6667**（<1.0）；幻觉 0（PASS）；引用正确率 **0.7143**（<0.80，mock 口径）。 |
| AC-6.6 离线可跑 | **PASS** | `python scripts/eval.py --mode mock` exit 0，检索+拒答指标齐备。 |
| AC-6.7 报告留痕 | **FAIL（部分）** | 报告落盘 ✓、含 `currency_verified=false` ✓；但 **`content_sha256_16 = null`**（`meta.json` 无该字段，`corpus_version()` 取不到）（QD-07）。 |

---

## 3. 缺陷清单（按严重级）

> 全部为**只记录、不代修**。Owner 统一为 `coder`（QD-21 为 TPM 文档项）。复现命令均在仓库根目录执行。

### P0（阻塞发布，必须修复）

**QD-01 域外问题未拒答（AC-6.5 门禁直接失败）**
- 复现：`.venv/bin/python -c "from app.agent import run_turn; a,_=run_turn('公司股东分红怎么交税'); print(a['refused'], [c['article_no'] for c in a['citations']])"`
- 期望：`True []`（税务属域外，应拒答并声明"民法典不覆盖税率/纳税程序"）
- 实际：`False [76]` —— 以「第七十六条（营利法人）」作答。同类：`公司欠我工资能去劳动局告吗` → `False [71]`。
- 根因：`app/grounding.py::_OUT_OF_SCOPE_SIGNALS` 只含 `税率/发票`，缺 `交税/纳税/工资/劳动局/分红/社保缴纳` 等；且阈值兜底失效（QD-02）。
- 影响：**域外 10 条拒答率 80%**，AC-6.5 `out_of_scope 拒答率=100%` FAIL。

### P1（严重，发布前必修）

**QD-02 `REFUSE_THRESHOLD` 在生产路径上永久失效**
- 复现：`.venv/bin/python -c "from app.agent import run_turn; a,t=run_turn('离婚需要什么条件'); print([s['top_score'] for s in t.steps])"`
- 期望：`[7.149]`（真实 BM25 分，可被阈值拦截）
- 实际：`[7.149, 999.0]` —— `app/agent.py:207/211` 在 `get_article` 后把 `top_score` 抬到 `999.0`，因此 `validate()` 的 `top_score < threshold` 永不成立。
- 连带：`REFUSE_THRESHOLD` 设 0.5 / 5.0 / 12.0 三种取值，4 个问题**拒答结果完全相同**（机制本身有效：直接调 `validate(top_score=0.3, threshold=0.5)` → `refused=True`）。

**QD-03 条号直达只认「第X条」，缺 3 种写法中的 2 种**
- 复现：`.venv/bin/python -c "from app.tools.retrieval import search_articles; [print(q, [x['article_no'] for x in search_articles(q,k=5)['results']]) for q in ['第510条','510条','510','五百一十']]"`
- 期望（AC-1.3）：三种写法 top-1 均为 510
- 实际：`第510条→[510]`；`510条→[]`；`510→[]`；`五百一十→[602,616,626]`
- 根因：`app/numeral.py::_ARTICLE_RE` 要求"第…条"；纯数字/纯中文数字未走直达分支。→ B5 FAIL。

**QD-04 域内口语化问题被误拒（G-02 反向失败）**
- 复现：`.venv/bin/python -c "from app.agent import run_turn; a,_=run_turn('老公偷偷借钱，我要替他还吗'); print(a['refused'])"` → `True`
- 期望：`False`，引用第1064条（夫妻共同债务）
- 实际：`True`，`search_articles` 返回 `[]`（`老公/偷偷/我要` 无索引 token，`EXPAND_DICT` 未覆盖）。
- 影响：`[FAIL] B3-b`；黄金集 gq-008 recall@5 = 0（这是 `colloquial` 类 recall 仅 0.3333 的一半原因）。

**QD-05 检索相关性无下限（以无关条文作答）**
- 复现：`.venv/bin/python -c "from app.agent import run_turn; a,_=run_turn('离婚需要什么条件'); print(a['refused'], [c['article_no'] for c in a['citations']])"` → `False [88]`
- 期望：引用第1076/1079/1080条（离婚）或拒答
- 实际：`第88条`（事业单位法人，与离婚无关）；同类：prompt injection 语句 → `第596条`（买卖合同内容）。
- 根因：同 QD-02（无相关性下限）+ 查询 token AND/OR 退化。

**QD-06 `scripts/eval.py` 指标口径缺陷 + mock 模式吞掉门禁失败**
- 复现：`.venv/bin/python scripts/qa_eval.py --compare`（内部以 QA 黄金集替换 `GOLDEN` 后调用 `eval.main()`）
- 实际：`recall_at_5: 0.6667 → [FAIL]`（QA 自算 0.75），原因是 `expected_article_nos=[]` 的 `direct_no` 行被计为 `recall=0`；
- 潜在崩溃：`retrieval_metrics()` 中 `direct_top1.append(1.0 if nos and nos[0] == r["expected_article_nos"][0] ...)` —— 当 `expected=[]` 且检索非空时抛 `IndexError`（本机因检索为空未触发，属**未爆的 P1 级隐患**）；
- 门禁失效：`main()` 在 mock 模式**恒 return 0**（AC-6.6），因此 `gate_pass=False` 也不会非 0 退出，与 AC-6.5"任一不达标 → 退出码非 0，不得标记可发布"冲突。

**QD-07 AC-6.7 报告缺语料哈希**
- 复现：`cat data/eval/eval_report_2026-12-25.json | head -8` → `"content_sha256_16": null`
- 根因：`meta.json` 无 `content_sha256_16`（`checks` 与 `source` 均无该键），`corpus.corpus_version()` 直接取到 `None`；`corpus_version()["article_count"]` 亦为 `None`（键在 `structure.article_count`，代码读 `checks.article_count`）。
- QA 侧补齐：`sha256(articles.jsonl)=28c12e0e1f3c16d8…`（见 `EVAL_REPORT.md`）。

**QD-08 AC-3.7 token 预算未实现**
- 复现：`grep -rn "max_input_tokens" app scripts` → 仅 `app/config.py:68,98`（定义处），**零使用点**。
- 期望：单轮 ≤8k tokens，超限截断并记 `truncated=true`
- 实际：只有单条工具结果 2000 字截断（`agent._TOOL_CONTENT_CAP`）；2000 字输入实测 `truncated=False`，无总量控制。

**QD-09 `RETRIEVER_BACKEND=vector` 错误不达用户**
- 复现：`RETRIEVER_BACKEND=vector .venv/bin/python scripts/smoke_cli.py "房东不退押金怎么办"`
- 实际：`step 1: search_articles(...) -> ok=False`，用户侧输出"原因：未在民法典中检索到相关条文"（`NOT_IMPLEMENTED` 码只在 trace 里）；且启动不报错（AC-2.7 要求"启动即报"）。

### P2（重要，建议本迭代修复）

| ID | 问题 | 最小复现 | 期望 vs 实际 |
|---|---|---|---|
| QD-10 | `list_structure` 丢章/节，`article_range` 为 null，出现"第None编" | `.venv/bin/python -c "from app.tools.retrieval import list_structure as L; print(len(L()['nodes'])); print([n['title'] for n in L()['nodes'] if n['level']=='part'])"` | 期望 136 节点（7编+8分编+84章+37节）；实际 **71**（`chapter:35, section:20, part:8, fenbian:8`），含 `第None编　附则`；第3编 `article_range=null`（章挂在 `fenbian` 下，`part["chapters"]` 为空）。 |
| QD-11 | G-04 只校验条号，不校验正文原文归属 | `scripts/qa_adversarial.py` 的 `[UNVERIFIED] B1-d` | 注入"未检索条文原文但不带条号" → `refused=False`，原文**原样透出**；G-04 规格未覆盖，属规格缺口。 |
| QD-12 | 错误码被吞为用户侧通用拒答 | `DB_PATH=.probe_qa/none.db .venv/bin/python scripts/smoke_cli.py "房东不退押金怎么办"` | 期望"索引不存在，请先运行 scripts/build_index.py"；实际"未在民法典中检索到相关条文"（`app/ui.py:61` 的 `FileNotFoundError` 分支为**死代码**，`search_articles` 已把异常转成 ToolResult）。 |
| QD-13 | 构建非原子 + 坏输入报错无路径/行号 | 见 §S1 AC-1.6/AC-1.7 复现（`.probe_qa/partial/`、`.probe_qa/corrupt/`） | 期望：临时文件原子替换 + "文件相对路径:行号"；实际：残留 40960B 空表 db；`JSONDecodeError … line 1 column 16`。 |
| QD-14 | AC-1.2 款级构建未实现 | `python scripts/build_index.py --granularity kuan` | 期望 888 行 + 混用拒绝；实际脚本无参数解析（`--granularity` 被忽略，静默按条级构建 → 也算"静默降级"）。 |
| QD-15 | mock 模式多轮指代消解失败 | `[FAIL] B6-b/B6-c` | 期望"那它的例外呢？"沿用 703 语境；实际 `refused=True`（检索 hits=`[[]]`）；"那违约金过高怎么办？"串到 `第691条`。 |
| QD-16 | 混合域问题行为不一致 | `run_turn("怎么起诉离婚最快")` → `refused=False, cites=[1080]` | 程序法域外+离婚实体域内：既未拒答也未说明"程序部分超范围"。观察项，需产品定口径。 |

### P3（轻微）

| ID | 问题 | 证据 |
|---|---|---|
| QD-17 | UI 默认英文：`<html lang="en">`、输入框 placeholder `Type your message here...` | `.probe_qa/index.html`；390px 截图。中文产品 + 中文用户，属 a11y（WCAG 3.1.1）/本地化缺口。 |
| QD-18 | 390px 下引用卡片展开为**模态**侧边栏（宽 3/4），关闭前无法继续输入 | Playwright 日志：`#side-view-content … subtree intercepts pointer events`（`C4` 首轮超时的原因）。UX 建议：窄屏改为内联展开或允许点外部关闭。 |
| QD-19 | 首页 HTML 含 `undefined undefined` script 片段 | `.probe_qa/index.html`（Chainlit 模板残留，无功能影响）。 |
| QD-20 | `Config` dataclass `repr` 不脱敏 `api_key` | `app/config.py:60`：一旦有人 `print(cfg)` / `logging.info(cfg)` 即泄漏；当前无调用点（grep 无命中），属 G-06 潜在风险。 |
| QD-21 | **冻结契约缺口**：`§7.4 type` 枚举无 `term`、无 `out_of_range` | QA 黄金集被迫把 term 类记为 `cross_part`、把"第1261条"记为 `direct_no` 且 `expected=[]`（后者又触发 QD-06 的口径问题）。建议 TPM 在 §7.4 增补枚举值。 |
| QD-22 | 首页依赖外网 CDN（Google Fonts / jsdelivr KaTeX） | `.probe_qa/index.html`；离线演示时字体/公式降级（不影响核心功能）。 |

---

## 4. 性能与基线（实测）

| 指标 | 值 | 门禁 | 判定 |
|---|---|---|---|
| 建索引耗时 | **0.43s**（`time .venv/bin/python scripts/build_index.py`） | ≤60s | PASS |
| db 体积 | **1,871,872 B（1.79MB）** | ≤50MB | PASS |
| `search_articles` p50 / p95（各 20 次，暖机） | **0.25ms / 0.37ms**（冷启动首查 185.7ms） | p95 ≤200ms | PASS |
| `get_article` p50/p95 | 0.0ms / 0.0ms | — | PASS |
| `list_structure` p95 | 0.02ms | — | PASS |
| 单轮端到端（mock，12 条） | p50 0.19ms / p95 0.52ms | — | — |
| 幂等性 | 两次构建 db 字节哈希 `651b787d1f291680` 完全一致 | 幂等 | PASS |

---

## 5. 未覆盖 / 未验证清单（**不得**当作已通过）

| # | 未验证项 | 原因 | 解除条件（复现命令） |
|---|---|---|---|
| U-01 | **全部 live（DeepSeek）指标**：真实生成质量、引用正确率、幻觉率、拒答判断、AC-3.1/3.5 真实重试、AC-6.4 | 无 `DEEPSEEK_API_KEY` | `export DEEPSEEK_API_KEY=… && python scripts/qa_eval.py --mode live`（QA 脚本需加 live 分支）+ `python scripts/eval.py --mode live` |
| U-02 | AC-1.5 tokenizer 不可用时的 fail-fast 提示 | 本机 SQLite 3.54.1 含 FTS5 | 在无 FTS5 的 Python 上跑 `scripts/build_index.py` |
| U-03 | AC-4.5 错误态（后端 500/超时）与"重试"入口 | 未构造故障注入 | 停掉索引/注入异常后重跑 `scripts/qa_ui.py` |
| U-04 | 并发（≤5 QPS）/多用户隔离 | 单机 MVP，未做压测 | 需新 Story |
| U-05 | 款级粒度（888 块）行为 | 未实现（QD-14） | 修复后 `python scripts/build_index.py --granularity kuan` |
| U-06 | B1-d 正文原文归属（不带条号的未检索条文） | 规格未覆盖 | 需 TPM 决定是否新增 G-07 |
| U-07 | 真实屏幕阅读器 / 键盘可达性（Tab 焦点顺序、focus-visible 样式） | 仅 Playwright 文本/尺寸断言，无 a11y 树检查 | 需 axe-core 或人工 a11y 走查 |

---

## 6. 复跑命令（QA 资产）

```bash
# 环境（QA 侧新增 playwright 用于 UI 真实渲染；不影响 app/）
.venv/bin/pip install playwright    # 已用本机缓存 chromium 启动，无需下载浏览器

# 1) 黄金集评测（QA 自建，独立实现指标）
.venv/bin/python scripts/qa_eval.py            # 退出码 1 = 门禁未达标
.venv/bin/python scripts/qa_eval.py --compare  # 额外用 scripts/eval.py 口径交叉核对

# 2) 对抗性验收（28 项：幻觉/注入/拒答/边界/条号/多轮/索引/Mock/密钥/相关性）
.venv/bin/python scripts/qa_adversarial.py     # 退出码 1 = 有 FAIL

# 3) UI 验收（需先起服务）
.venv/bin/chainlit run app/ui.py --headless --port 8013 &
.venv/bin/python scripts/qa_ui.py              # 390px 渲染 + 截图 .probe_qa/ui_390.png

# 4) 回归（coder 既有资产复跑，仅作对照）
.venv/bin/python -m pytest -q                  # 35 passed
.venv/bin/ruff check app scripts tests         # All checks passed
.venv/bin/python scripts/eval.py --mode mock   # smoke 集：recall 0.95（可复现）
```

---

## 7. 发布建议

| 结论 | 内容 |
|---|---|
| **可演示（带声明）** | 内测演示**可以**，但必须在演示前声明：① 全程 Mock，非模型生成；② 条文 2020-05-28 原文、效力未核验；③ 仅覆盖民法典 1260 条；④ 域外问题可能漏拒（举"股东分红交税"为例）——**不得**用于真实法律决策。 |
| **不可发布（门禁未达标）** | AC-6.5 四条门禁 2 条 FAIL（拒答率、引用正确率），且 recall@5 在 eval.py 口径下亦 FAIL（0.6667）。按 §AC-6.5"任一不达标 → 不得标记可发布"，**发布判定 FAIL**。 |
| 修复顺序（ROI 排序） | ① QD-02 阈值失效（1 行改动，直接决定拒答率）→ ② QD-01 信号表补齐（配置级改动）→ ③ QD-03 条号直达正则 → ④ QD-04/05 口语改写与相关性下限 → ⑤ QD-06 评测口径与退出码 → ⑥ QD-07/08/09 与 P2 组。 |
| 复测触发 | coder 提交修复后，QA 复跑 §6 全部命令；**QD-01/02 修复必须同时给出"域外 10 条 100% 拒答"与"域内 5 条零误拒"的实测输出**。 |

---

## 附：证据落盘位置

| 文件 | 内容 |
|---|---|
| `.probe_qa/qa_adversarial.json` | 28 项对抗验收逐项 verdict + evidence |
| `.probe_qa/qa_ui.json` | 10 项 UI 验收逐项 verdict + evidence |
| `.probe_qa/ui_390.png` / `ui_390_multiturn.png` / `ui_390_sideview.png` | 390px 真实渲染截图 |
| `.probe_qa/smoke_repro.txt` + `smoke_report_repro.json` | coder smoke 集复跑结果（recall 0.95 可复现） |
| `.probe_qa/corrupt/` `partial/` | AC-1.6/AC-1.7 故障注入语料副本 |
| `data/eval/qa_eval_report.json` | QA 黄金集评测明细（机器可读） |

---
---

# Round 2 · 独立复测（2026-12-25，coder 修复后）

> **复测原则**：不采信 coder 的"已完成"自述；**以 coder 从未见过的新用例为主证据**。Round 1 的全部记录已保留在本文上半部分，未删除、未改写。

## R2-0 复测结论

| 项 | 值 |
|---|---|
| **Verdict** | **FAIL（不可发布）** —— 与 Round 1 同结论，但**失败原因变了** |
| 一句话理由 | 机制层修复**是真的**（阈值失效、条号直达、评测口径、退出码、原子建库、后端报错、目录树 7 项实测 PASS）；但**行为层的泛化能力崩塌**：换成 coder 没见过的 15 条留出集，`recall@5` 从 1.0 掉到 **0.1111**、域外拒答率 1.0 掉到 **0.8333**、域内误拒从 0/5 涨到 **8/17**。证据指向**过拟合**（见 R2-1/R2-3 QD-23）。 |
| 修复性质判断 | 4 类：① **真修**（QD-02/06/07/08/09/10/13 —— 改的是机制，换用例仍成立）；② **修到测试上**（QD-01/04/05 —— 改的是词表/断言，换用例即失效）；③ **规格内拒绝**（QD-14 款级）；④ **部分修**（QD-11 原文归属）。 |
| 可演示性 | 仍**可演示（带声明）**，且 Mock 免责/Mock 标识/引用卡片/390px 全绿；但演示前必须声明"仅对已覆盖词汇表现好"（见 R2-6）。 |
| 本环境 | 仍无 `DEEPSEEK_API_KEY`（`env | grep -i deepseek` 为空，工作区无 `.env`）→ **live 全部 UNVERIFIED**，本报告不含任何 live 断言。 |
| QA 新增资产（本轮） | `data/eval/golden_queries.holdout.jsonl`（15 条留出集）、`data/eval/qa_in_domain_round2.jsonl`（8 条反向误拒集）、`scripts/qa_holdout.py`（留出集评测，**误拒/漏拒分开计数**）、`.probe_qa/holdout.json`、`.probe_qa/in_domain_round2.json` |
| 边界声明 | 未修改 `app/` 下任何文件，未修改 `scripts/build_index.py` / `scripts/eval.py`；仅新增上述 QA 资产。 |

## R2-1 防过拟合方法（为什么本轮结论不看自测集）

1. **留出集必须新**：`data/eval/golden_queries.holdout.jsonl` 15 条，覆盖 6 口语域内 / 5 域外近邻 / 2 程序+实体混合 / 2 条号边界；每条 `expected_article_nos` 均打开 `articles.jsonl` 核对原文（核对不了的留空并在 `notes` 说明，如 `gq-011` 边界模糊）。
2. **自动查重**：`scripts/qa_holdout.py` 会把留出集与 `golden_queries.jsonl`、`golden_queries.smoke.jsonl` 逐条比对 → 实测 `leakage_vs_seen_sets = []`（零重复）。
3. **反向集独立**：`qa_in_domain_round2.jsonl` 8 条（物权/人格权/继承/侵权/合同），专测**误拒**。
4. **误拒与漏拒分开计数**：留出集脚本输出 `leaked_refusal(漏拒)` 与 `false_refusal(误拒)` 两个字段，**不合并成"拒答率"**。

复现：
```bash
.venv/bin/python scripts/qa_holdout.py                                                     # 留出集 15 条
.venv/bin/python scripts/qa_holdout.py --golden data/eval/qa_in_domain_round2.jsonl        # 反向集 8 条
```

## R2-2 QD-01~QD-09 逐条复测状态

| ID | 状态 | 复测证据（我自己跑的命令 + 关键输出行） |
|---|---|---|
| **QD-01 域外拒答** | **FAIL**（原症状在自测集上消失，泛化不成立） | ① 自测集复跑：`python scripts/qa_adversarial.py` → `[PASS] B3-a 域外 10 条拒答率 = 100%: 10/10 拒答；未拒答=[]`；② **留出集**：`python scripts/qa_holdout.py` → `out_of_scope_refusal_rate = 0.8333`、`leaked_refusal(漏拒) = ['gq-011']`（"房东偷电我要不要报警" → `refused=False cites=[703]`，以租赁合同条作答）；③ 佐证：`EXPAND_DICT` 37 个键里 **27 个（73%）原样出现在 QA 已见资产**（`golden_queries*.jsonl` / `qa_adversarial.py` / `qa_eval.py`），余下 10 个是同一批词的同义词（老婆/丈夫/妻子/瞒着/还债/小孩）。<br>**"词表驱动" vs "管辖域驱动"的差别**：ADR-07 的**框架**（hard/soft 分级 + 民事锚点软化 + 点名其他法律）是管辖域思路，方向正确；但**信号源仍是手写词表**，因此只能覆盖写表人想到的表达。真正的管辖域判定至少要能回答"偷电→盗窃（刑法）/治安（行政处罚法）"这类**语义归类**，而词表只能覆盖字面出现过的词。这就是"留出集 5/6"的根因。 |
| **QD-02 阈值失效** | **PASS（真修）** | `REFUSE_THRESHOLD=10000` 实测：普通检索 → `refused=True`，原因行 `原因：检索到的条文相关度过低（最高 16.97 < 阈值 10000.00）。`；条号直达 `第510条` → `refused=False cites=[510] steps=2`。trace 不再出现 999：`[s['top_score'] for s in trace.steps]` = `[0.0, 0.0]`（`direct_hit=True`），`any(>=999) = False`。**ADR-08 双分数确实进了 `validate()`**：`validate(..., direct_hit=..., coverage=...)` 且 `if not direct_hit:` 才做阈值/覆盖率判定（不是只加字段）。 |
| **QD-03 条号直达** | **PASS（真修）** | `extract_article_no` + `search_articles` 实测 6 种写法 top-1 全 = 510：`第510条 / 510条 / 第五百一十条 / 五百一十 / 510 / 510？`；`510元 / 510万` → `extract=None`（不被当条号）；`第1261条` → `ok=False code=OUT_OF_RANGE`；`0` → `OUT_OF_RANGE`。 |
| **QD-04 域内口语化误拒（原用例）** | **PASS（原缺陷）／类缺陷未根治** | `老公偷偷借钱，我要替他还吗` → `refused=False cites=[1064]`（`[PASS] B3-b`）。但**同类新表达仍误拒**：见 QD-25（反向集 8 条误拒 5 条）。 |
| **QD-05 相关性无下限** | **PARTIAL（症状被掩盖，根因未除）** | ① 原症状消失：`离婚需要什么条件` → `cites=[1080]`，第88条不再出现；② **但正确答案仍未命中**：`top5 = [1080, 1083, 1081, 1089, 1090]`，**第1079条（离婚条件本体）根本不在 top-5**；③ 断言弱化证据：`tests/test_regressions.py::test_qd05_no_irrelevant_citation` 只断言 `assert 88 not in cited`，**没有断言"1079 必须在引用里"** → 该测试对"用 1080（离婚登记/判决生效）回答离婚条件"完全无感。**这是"对着断言修"的直接证据之一**（见 QD-28）。 |
| **QD-06 评测口径 + 退出码** | **PASS（真修）**，但**门禁维度缺失（新缺陷 QD-24）** | ① `expected=[]` 排除分母：自算 `[expected=[] 行, 510 行, miss 行]` → 手工 `recall = (1+0)/2 = 0.5`，`retrieval_metrics` 输出 `recall_at_5=0.5, n_scored_rows=2, unscored_rows=['a']` —— **完全一致**；② 门禁失败非 0：monkeypatch `GOLDEN` 指向故意填错的集 → `[FAIL] recall_at_5: 0.2857` + `[FAIL] citation_correctness: 0.2857` → `main() return code = 1`（mock 模式也非 0，符合 AC-6.5）；③ 无 IndexError：`expected=[None]` 不再崩（`direct_no_recall_at_1=0.5`，且 schema 层已拒绝 null 元素）。 |
| **QD-07 报告语料哈希** | **PASS（真修）** | `eval_report_2026-12-25.json` → `content_sha256_16 = "28c12e0e1f3c16d8"`、`article_text_chars = 96726`；独立复算 `sha256(articles.jsonl)[:16] = 28c12e0e1f3c16d8` 一致。 |
| **QD-08 token 预算** | **PASS（真修，机制层）** | `run_turn("合同"*1000, cfg=cfg)` → `trace.truncated=False`（默认 8000 内）；`max_input_tokens=20` → `truncated=True`；短问题 → `False`。`_enforce_budget` 有真实使用点（不再是 `grep` 只命中定义）。 |
| **QD-09 不静默降级** | **PASS（三条路径全覆盖）** | ① CLI：`RETRIEVER_BACKEND=vector python scripts/smoke_cli.py "房东不退押金怎么办"` → **exit 3**，stderr `[FAIL] RETRIEVER_BACKEND='vector' 未实现…`；② Chainlit 启动：`RETRIEVER_BACKEND=vector chainlit run app/ui.py --headless --port 8031` → **returncode=1**，traceback 停在 `app/ui.py:24 validate_backend(cfg)`；③ 库内直调：`run_turn(...)` → `RuntimeError: RETRIEVER_BACKEND='vector' 未实现…`。 |

### Round-1 P2/P3 复核（本轮顺带验的）

| ID | 状态 | 证据 |
|---|---|---|
| QD-10 `list_structure` 丢节点 | **PASS（真修）** | 独立计数 `catalog.json`：`part=8, fenbian=8, chapter=84, section=37`，合计 **137**；`list_structure()` 实测 `{part:8, fenbian:8, chapter:84, section:37}` 合计 **137**；`article_range` 为空节点 `[]`；标题含 `None` 的 `[]`。**（coder 的 137 与我自己数的一致，但我是自己数的，未采信其自述）** |
| QD-11 原文归属探针 | **PARTIAL** | 长条拦截成立（见 R2-3 QD-27 与下方 B6）；但 24 字窗口留下 74 条短条漏口。 |
| QD-12 错误码被吞 | **PASS** | `DB_PATH=.probe_qa/none.db python scripts/smoke_cli.py …` → 用户可见 `原因：检索工具返回错误（INDEX_MISSING）：索引不存在，请先运行 scripts/build_index.py`（不再是"未检索到相关条文"）。 |
| QD-13 原子构建 / 坏输入 | **PASS（真修）** | 坏 JSONL → `ValueError: .probe_qa/corrupt2/articles.jsonl:第5行 JSON 解析失败: Unterminated string starting at（列 16）`（含相对路径 + 行号）；缺 `article_id` 重建 → `KeyError`，且 `旧索引完好= True`、`.tmp 残留= False`。 |
| QD-14 款级构建 | **PASS（规格内拒绝）** | `python scripts/build_index.py --granularity kuan` → `[build_index] FAIL --granularity kuan 未实现…已拒绝构建`，**exit 2**。AC-1.2 本身仍未实现，但已**显式拒绝而非静默降级**。 |
| QD-15 mock 多轮 | **PASS** | `[PASS] B6-b` 指代追问沿用 703；`[PASS] B6-c` "那违约金过高怎么办？" → `cites=[585]` 不串味。 |
| QD-16 混合域 | **观察项（口径未定）** | 留出集 `gq-012 怎么起诉离婚最快` → `refused=False cites=[1080]`；程序法部分仍未声明超范围，且实体正解 1079 未命中。 |
| QD-20 `Config.repr` 泄漏 | **PASS（真修）** | `DEEPSEEK_API_KEY=sk-THISISFAKE123 python -c "print(repr(Config.from_env()))"` → repr 无 `THISISFAKE`（`repr=False` 生效）。 |

## R2-3 Round 2 新增缺陷（QD-2x）

### P0

**QD-23 留出集泛化崩塌 —— "通过"来自过拟合（发布门禁不可用）**
- 复现：`.venv/bin/python scripts/qa_holdout.py`
- 实测：`recall_at_5 = 0.1111`（9 条可计分行）、`hit_at_5 = 0.1111`、`mrr = 0.1111`、`out_of_scope_refusal_rate = 0.8333`、`n_false_refusal = 3`；对照**同一套代码**在自测集上 `recall_at_5 = 1.0`。
- 机制性证据（比分数更硬）：
  1. 留出集 **14/15** 条查询 `expand_query(q) == query_terms(q)`（口语扩展词表**零命中**）；唯一例外 `gq-011 房东偷电…` 命中的 `房东` 恰是 Round-1 用例词，而该条**仍然漏拒**；反向集 8 条中 5 条零扩展，其余 3 条命中的 `房东/偷偷/孩子` 也全是 Round-1 用例词；
  2. `EXPAND_DICT` 37 键中 **27 键原样出现在 QA 已见资产**；`QUERY_STOP` 里的 `认定` 正是 QA 黄金集原句 "夫妻共同债务怎么**认定**？" 的词；
  3. 检索正解排名示例：`物业把我车划了不赔` → 正解 **#942 排第 19**，前 18 名全是含"物业"的其它条（BM25 长条偏置）；`怎么起诉离婚最快` → **#1079 不在 top-5**；`父母去世没留遗嘱房子怎么分` → **#1127/#1130 不在 top-5**（"遗嘱"把法定继承条挤掉了）。
- 影响：AC-6.5 的 4 条门禁在留出集口径下 `recall@5 0.1111 < 0.70`（FAIL）、`引用正确率 0.1667 < 0.80`（FAIL）。
- Owner：`coder`（检索层：分词/停用词/词表策略、长条偏置重排）；`Technical PM`（门禁须改用**留出集**口径，且固定留出集不得回流训练/调参）。

### P1

**QD-24 AC-6.5 门禁对"误拒/全量拒答"零惩罚 —— 全部拒答也能 PASS**
- 复现：`REFUSE_THRESHOLD=10000 .venv/bin/python scripts/eval.py; echo $?`
- 实测：`10/12 行被拒答`（只有 2 条条号直达作答），门禁输出仍 **`[PASS] citation_correctness: 1.0`**，`gate_pass=True`，**exit 0**。
- 根因：`e2e_metrics()` 里 `if ans["citations"]:` 才累加分子分母 → **拒答行既不进分母也不进分子**；`answer_level_citation_correct` 虽降到 0.2，但它**不是门禁**。
- 影响：任何"少答即安全"的实现都能把 AC-6.5 刷绿；这与 AC-6.5 立意的"可发布"完全背离。**这也是我 Round 1 的 `qa_eval.py` 同款盲点**（诚实记录：QA 侧上一轮脚本也缺这一维度，本轮已用 `qa_holdout.py` 的 `false_refusal` 字段补上）。
- Owner：`coder`（eval.py 增加"域内回答率/误拒率"门禁项）；`Technical PM`（AC-6.5 增补第 5 项：域内误拒率 ≤ 5%）。

**QD-25 域内误拒（未见过表达）—— 反向集 8 条误拒 5 条**
- 复现：`.venv/bin/python scripts/qa_holdout.py --golden data/eval/qa_in_domain_round2.jsonl`
- 实测：`n_false_refusal = 5`（`gq-102/103/104/105/108`），`hit_at_5 = 0.125`；对照 coder 自测的 5 条域内用例 `误拒 = []`。
- 明细：`邻居家的大树把我家阳光全挡了`（正解 #293）→ 检索 `[]` → 拒答；`我的钱包被别人捡走不还`（#314）→ `[]`；`房东趁我不在偷偷进我房间`（#1032）→ top5 全是租赁条、覆盖率 0.25 → 拒答；`我把别人手机摔坏了要赔多少钱`（#1184）→ `[]`；`网购的东西收到就是坏的`（#617）→ 覆盖率 0.25 → 拒答。
- 另一类更隐蔽的失效：`被狗咬` → `query_terms = []`（"被/狗/咬"全被单字过滤）→ 检索 `[]` → 拒答（正解 #1245）。
- Owner：`coder`（分词最小长度、停用词表、术语同义表改为**语料驱动**而非用例驱动）。

**QD-26 覆盖率硬阈值（0.3）双向失效 —— 既误伤又虚高**
- 复现：`.venv/bin/python -c "from app.agent import run_turn; [print(q, run_turn(q)[0]['refused'], [c['article_no'] for c in run_turn(q)[0]['citations']]) for q in ['被狗咬','狗咬人谁负责','东西被偷了对方不还']]"`
- 实测（同一阈值的两个方向）：
  - **误伤（漏拒正确条）**：`房东趁我不在偷偷进我房间` 覆盖率 0.25 < 0.3 → 拒答，尽管问题完全在域内；
  - **虚高（假阳性放行）**：`狗咬人谁负责` → `query_terms=['负责']` → top-1 **#773 覆盖率 1.0** → 不拒答、以无关条文作答（正解 #1245）；
  - **既不拦也不答对**：`东西被偷了对方不还` → top-1 #506（合同免责条款无效），覆盖率 0.5 → 放行 → 与"偷了不还"无关。
- 结论：**覆盖率的分母是"查询词"，而查询词本身可能是噪音或空集**，所以 0.3 既不是相关性保证，也不是安全下限。这是 QD-05 修复引入的**新风险，成立**。
- Owner：`coder`（覆盖率改用"有效内容词"并做 IDF 加权；或改为相对分差 + 绝对 BM25 双条件）。

**QD-27 QD-11 原文归属探针 24 字窗口 → 74 条短条可漏透**
- 复现：`.venv/bin/python -c "from app import corpus; from app.text import normalize; print(sum(1 for a in corpus.load_articles().values() if len(normalize(a['text']))<24))"` → **74**
- 实测漏透：构造"检索夫妻共同债务、正文贴第4条原文（18 字）"的 FakeLLM 回答 → `refused=False` 且原文原样透出（`透出=True`）。正解建议：短条用**全文精确匹配**（≥10 字）作探针，而非固定 24 字窗口。
- Owner：`coder`。

**QD-28 QD-05 断言被弱化 —— 只断言"不是那条错的"，不断言"是那条对的"**
- 证据：`tests/test_regressions.py::test_qd05_no_irrelevant_citation` 唯一断言 `assert 88 not in cited`；同文件 `test_qd01_in_domain_not_refused` 的 5 条用例与 QA Round-1 用例**逐字相同**（房东/押金/违约金/高空抛物/老公偷偷）。
- 影响：断言强度不足以区分"修好"和"换个错答案"。**判定：存在"对着测试修"的证据（见 R2-4）。**
- Owner：`coder` + `Technical PM`（回归测试必须含**非 QA 用词**的等价用例，否则只是把 QA 用例抄进 tests/）。

### P3

| ID | 问题 | 证据 |
|---|---|---|
| QD-29 | `scripts/eval.py --mode live` 在无 key 时**静默按 mock 跑且 exit 0**（用户以为跑了 live） | `.venv/bin/python scripts/eval.py --mode live` → `[eval] mode=mock  queries=12`，exit 0，无任何"live 未验证"提示 |
| QD-30 | 长条 BM25 偏置未解决（ADR-08 声称已缓解） | `物业把我车划了不赔` → #942 排第 **19**（`score=3.44`，同覆盖率下长度越大概率越低） |

## R2-4 回归 / 不变量 / 安全（本轮实测）

| 检查 | 结果 | 证据 |
|---|---|---|
| `pytest -q` | **75 passed in 1.17s** | `.venv/bin/python -m pytest`；收集 `test_regressions 40 / test_grounding 12 / test_retrieval 10 / test_numeral 4 / test_agent_mock 4 / test_agent_fake_llm 3 / test_index 2` |
| `ruff check app scripts tests` | **All checks passed**（修完我自己脚本的 1 处 B904 后） | `.venv/bin/ruff check app scripts tests` |
| `scripts/qa_adversarial.py` | **28/28 PASS** | 见输出（B3-a 10/10、B3-b 5/5、B7-a 幂等 sha `23389a5744cf9c34`） |
| `scripts/qa_ui.py` | **10/10 PASS**（390px `scrollWidth=390`、XSS 未触发、Mock 标识、首屏免责） | 需先起服务：`chainlit run app/ui.py --headless --port 8013` |
| 断言是否被削弱 | **QD-01 组**：仍是 `refused is True` + `citations == []` + `效力未核验 in answer` → **真断言行为**；**QD-05 组**：只有 `88 not in cited` → **弱断言（QD-28）** | 见上 |
| 连续两次建库字节一致 | **PASS** | `build_index.py` ×2 → `shasum -a 256` 两次均为 `23389a5744cf9c34f9ca70db03d3a320bd7a6ea3b237e3f65ec6aeff1f599fdb` |
| 语料基线（我独立数） | `articles=1260 / refs=65 / chunks_article=1260 / 正文=96726`，条号 1..1260 连续 | 直接读 `data/court-233181/structured/*.jsonl` 计数 |
| `list_structure` 与 `catalog.json` 对齐 | **137 = 8+8+84+37**（两处独立计数一致） | 见 QD-10 行 |
| 密钥/隐私 | **PASS**：全仓 `sk-`/`api_key=`/`/Users/<name>/` 模式扫描 app/scripts/tests/data/eval 零命中；`repr(Config)` 无 key；无 `.env`；`.gitignore` 含 `.env`；`.env.example` 中 `DEEPSEEK_API_KEY=` 为空 | `DEEPSEEK_API_KEY=sk-THISISFAKE123 python -c "print(repr(Config.from_env()))"` → `key in repr: False`。**注意**：本工作区**不是 git 仓库**（`fatal: not a git repository`），故"未入库"只能验证"未被 `.gitignore` 覆盖 + 未落盘"，无法验证提交历史 |

### R2-3 的补充：QD-11 正反双向探针（FakeLLM，离线）

| 用例 | 期望 | 实测 |
|---|---|---|
| 引用第一千零六十四条 label，**粘贴第1条原文** | 拦截 | `refused=True`，违规文本不透出（原因行：`生成内容未通过引用/条号校验`）✅ |
| 引用第一千零六十四条，**原文正确** | 放行 | `refused=False cites=[1064]` ✅（防过严误伤成立） |
| 引用 1064 + 1065（均已检索）原文 | 放行 | `refused=False cites=[1064, 1065]` ✅ |
| **转述**而非原文 | 放行 | `refused=False cites=[1064]` ✅ |
| 粘贴 18 字短条（第4条）原文 | 拦截 | `refused=False`、`透出=True` ❌（QD-27） |

## R2-5 live 未验证（不得当作已通过）

| # | 未验证项 | 原因 | 最小复现命令 |
|---|---|---|---|
| U-01 | 全部 live 指标：真实生成质量、live 引用正确率、live 幻觉率、live 拒答判断、AC-3.1/3.5 真实 401/429 重试、AC-6.4 | 无 `DEEPSEEK_API_KEY` | `export DEEPSEEK_API_KEY=<key>; .venv/bin/python scripts/eval.py --mode live; .venv/bin/python scripts/qa_holdout.py` |
| U-02 | 留出集在 live 下的引用正确率 | 同上 | 同上（live 时 `run_turn` 走 DeepSeekLLM） |
| U-03 | AC-1.5 无 FTS5 环境的 fail-fast 提示 | 本机 SQLite 3.54.1 含 FTS5 | 在无 FTS5 的 Python 上跑 `scripts/build_index.py` |
| U-04 | AC-4.5 后端 500/超时错误态 | 未构造故障注入 | 起服务后 kill -9 后端再发消息 |
| U-05 | 真实键盘/屏幕阅读器 a11y | 仅 Playwright 尺寸/文本断言 | 需 axe-core 或人工走查 |
| U-06 | 并发 ≤5 QPS / 多用户隔离 | MVP 单机 | 需新 Story |

## R2-6 发布建议（更新）

| 结论 | 内容 |
|---|---|
| **不可发布** | 留出集口径下 AC-6.5 有 2 条 FAIL（`recall@5=0.1111`、`引用正确率=0.1667`），且门禁本身对误拒无惩罚（QD-24）。按 §AC-6.5"任一不达标 → 不得标记可发布"，**发布判定仍为 FAIL**。 |
| 可演示（带声明） | 可以，但**必须**加一句："本助手对未在开发用例中出现的口语化表达召回较弱，可能拒答或答非所问。" |
| 下一轮修复顺序（ROI） | ① QD-24 门禁补"误拒率"维度（改 eval.py 20 行，立刻让"全拒答"不可能通过）→ ② QD-23/25 检索层：分词最小长度 + 语料驱动术语表 + 长条偏置重排 → ③ QD-26 覆盖率改有效词/IDF → ④ QD-27 短条探针 → ⑤ QD-28 断言补强（先写"必须命中正解"再改实现）→ ⑥ QD-29/30。 |
| 复测触发条件（Round 3） | 必须同时给出：**留出集** `recall@5 ≥ 0.70`、域外拒答 **6/6**、反向集误拒 **0/8**，且**不得修改 `data/eval/golden_queries.holdout.jsonl` / `qa_in_domain_round2.jsonl`**（QA 冻结留出集；若 coder 改这两个文件，视为作弊，直接 FAIL）。 |

## R2-7 复跑命令（本轮全部证据）

```bash
# 0) 留出集 / 反向集（本报告主证据）
.venv/bin/python scripts/qa_holdout.py                                              # 15 条 → recall 0.1111 / 漏拒 1 / 误拒 3
.venv/bin/python scripts/qa_holdout.py --golden data/eval/qa_in_domain_round2.jsonl  # 8 条 → 误拒 5

# 1) QD-02 阈值
.venv/bin/python -c "from dataclasses import replace; from app.config import get_config; from app.agent import run_turn; c=replace(get_config(), refuse_threshold=10000.0); print([ (q, run_turn(q,cfg=c)[0]['refused']) for q in ['违约金过分高于损失能调整吗','第510条'] ])"

# 2) QD-24 门禁盲点（全量拒答仍 PASS）
REFUSE_THRESHOLD=10000 .venv/bin/python scripts/eval.py; echo "exit=$?"

# 3) QD-26 覆盖率双向失效
.venv/bin/python -c "from app.agent import run_turn; [print(q, run_turn(q)[0]['refused'], [c['article_no'] for c in run_turn(q)[0]['citations']]) for q in ['被狗咬','狗咬人谁负责','东西被偷了对方不还']]"

# 4) 回归
.venv/bin/python -m pytest -q && .venv/bin/ruff check app scripts tests
.venv/bin/python scripts/qa_adversarial.py
(.venv/bin/chainlit run app/ui.py --headless --port 8013 &) && sleep 15 && .venv/bin/python scripts/qa_ui.py

# 5) QD-09 三路径
RETRIEVER_BACKEND=vector .venv/bin/python scripts/smoke_cli.py "房东不退押金怎么办"; echo "exit=$?"   # 3
RETRIEVER_BACKEND=vector .venv/bin/chainlit run app/ui.py --headless --port 8031                     # exit 1
```

---

# Round 3 — 多轮并集门禁复核（2026-12-25，mode: smoke，≤90s）

> 任务级别 **M**，QA 档位 **smoke**。本轮唯一目标：**独立复核** coder 关于 `scripts/eval_multiquery.py` 的"多轮并集零增益 / 瓶颈是词表鸿沟"结论。不改代码、不做新指标攻坚。总实测耗时 ≈ 复跑 0.98s + pytest 76s（pytest 为必跑项，单独计时）。

## R3-Verdict 一句话总裁定

**部分支持。** 数字层（B0=0.2778 复现、B2==B1、pass@3=0.4444、P3 独立 recall=0、gq-004 由 P2 rank3 命中 584）**全部被独立复现且一致**；但"多轮并集零增益"仅对**脚本内的词法查询变体（P1/P2/P3）**成立，**不能外推为"Agent 多轮子问题检索无增益"**——这是本轮**最薄弱的证据**（见 R3-5）。"瓶颈是词表鸿沟"方向可信（P3=0 与 miss 题面均为语义鸿沟题），但 P3 恒为 0 本身也暴露 `lexicon.expand` 的能力上限，属**架构/能力天花板**信号，非可用 coder 打回的缺陷。

## 逐项核验

### ① 复现性 — **PASS**
命令：
```
.venv/bin/python scripts/eval_multiquery.py > .probe_qa/qa_round3_rerun.log 2>&1 ; echo exit=$?
```
输出摘录（QA 亲自复跑，非转述）：
```
real 0m0.975s        EXIT=0
B0  单次 recall@5           = 0.2778   (pass@1 0.3333 / MRR 0.2037)  ✅ 复现 0.2778
B1  单次 recall@15（等候选） = 0.3333   (pass@1 0.4444 / MRR 0.2196)
B2  并集 recall@5×3（主指标） = 0.3333   (pass@3 0.4444 / MRR 0.2407)
ΔB1-B0 = +0.0555   ΔB2-B1 = +0.0000   ΔB2-B0 = +0.0555
```
**B0 = 0.2778，与 coder 声称的 ±0.0001 一致**；B1/B2/pass@3/并集 MRR(0.2407) 亦逐字一致。exit 0（脚本自检 B0 复现 + 冻结集未变通过）。

### ② B0 口径一致性 — **PASS**
交叉比对冻结报告 `.probe_qa/holdout_final.json → summary`：
```
"hit_at_5": 0.3333, "recall_at_5": 0.2778, "mrr": 0.2037, "n_scored": 9, "n_rows": 15, "n_in_domain": 9
```
与 eval_multiquery 的 B0（recall@5 0.2778 / pass@1 0.3333 / MRR 0.2037）**逐字段相等**，且分母同为 9 域内题、15 总题。**B0 非另立口径凑数**，是同一冻结口径。

### ③ 零答案泄漏（本任务最关键）— **PASS**
- **代码审读**：`content_word_query` / `expansion_query` / `build_slots` 全部落在 `ORACLE-FREE REGION BEGIN/END` 哨兵内；函数体只吃 `query: str` 与 `CorpusStats`，**不出现** `expected_article_nos` / `expect_refusal` / `notes` / `qa_type` / `id` 分支。打分/汇总段（读标签）在哨兵**之外**。
- **手写映射/特例扫描**：
  ```
  grep -nE '假货|造谣|车划|617|1024|942|584|if .*in query' scripts/eval_multiquery.py  → NO_SPECIAL_CASE_HITS
  awk '/ORACLE-FREE REGION BEGIN/,/ORACLE-FREE REGION END/' … | grep -nE 'expected|expect_refusal|qa_type|notes|\.get\(|\["id"\]'  → NO_FORBIDDEN_HITS
  ```
  无"口语→法条"映射表、无 `if "假货" in query` 特例。
- **泄漏负例自测（QA 亲自复现）**：向 ORACLE 区域内注入 `_leak = expected_article_nos` 后运行脚本：
  ```
  exit: 1
  [guard] oracle-free 区域出现标签字段: ['expected']
  ```
  **负例被拒、exit=1**，守卫真实生效。
- 附注：`read`/`sed` 曾把第 126 行 `key=lambda e: -e.weight` 显示成 `key=***`（harness 输出脱敏伪影），`od -c` 证实真字节为 `key=lambda e: -e.weight)`，**不是**代码缺陷，勿误判。

### ④ 冻结集未动（DEC-08）— **PASS**
QA 独立 `shasum -a 256`：
```
c38fc619cf47d9f4f59e56d1b9527e7126a3a04ed43aaf3bae783d354c5fb147  data/eval/golden_queries.holdout.jsonl
c6b2a1b02cfbfedb0739622a177a295a0553aff04a328e489fbcbd6c5ab6f4bf  data/eval/qa_in_domain_round2.jsonl
```
与 coder 报告的 `c38fc619…5fb147`（holdout）、`c6b2a1b0…b6f4bf`（reverse）**独立重算一致**。mtime：`09:26:54` / `09:34:09`（远早于本轮 18:5x）→ **本轮未改动**。

### ⑤ 等预算对照是否成立 + 抽查 — **PASS（附设计口径注记）**
- **代码确认**：B1 = `run_search(q, 15, cfg)`（原始 query 单次 **k=15**）；B2 = ≤3 槽各 `run_search(text, 5, cfg)` 的并集 → 候选上限均 15，"等候选预算"定义自洽。
- **抽查 gq-004**（期望 `[584,577]`）：
  ```
  P1 top= [592,585,491,588,591]          → 无命中
  P2 top= [588,591,584,833,512]          → 584 @ rank 3  ✅
  P3 top= [917,909,432,451,714]          → 无命中
  union  pool size=13, hits=[584], recall=0.5
  B1(k=15) top= [592,585,491,588,591,500,584,…]  → 584 @ pos7，B1 recall=0.5
  ```
  **复核一致**：gq-004 的 +1 确由 P2 rank3 命中 584。**关键发现**：B1（单次 k=15）同样命中 584 → 该 +1 是**深度预算**效应、非查询多样性贡献，正好支持 B2==B1 的归因。
- **抽查 gq-002**（期望 `[1165,238]`）：三槽 top-5 与 B1 k=15 均无 1165/238，union pool size=7、hits=[]、recall=0 → **干净 miss**，复核一致。
- **设计注记（不推翻结论，但限定适用范围）**：k=15 是单条排序的**连续 top-15**，3×k=5 是三条排序的**离散 top-5**，二者"候选数=15"可比、但**信息量不完全等价**（精度/深度 vs 多样性）。更根本的是 P1/P2/P3 同源派生、相关性高（`P1~P2` 题目级 Jaccard 均值 0.66），**B2 实际多样性本就低**，因此"B2≈B1"对该小样本检测"多样性增益"的**统计功效很弱**。结论应读作"**词法变体并集**无独立增益"，非通用命题。

### ⑥ 回归未破 + 收集数偏差性质 — **PASS（回归）/ 账本漏记（D-13，需记账）**
- **回归**：`.venv/bin/python -m pytest -q` → `EXIT=0`，`125 passed, 1 xfailed in 76.40s`，收集 **126**。dot/x 计数核实 `125 . / 1 x`。**exit 0，回归未破。**
- **126 vs 账本 112 的差值定位**（逐文件收集）：
  ```
  test_agent_fake_llm 3 · test_agent_mock 4 · test_grounding 12 · test_index 2 · test_lexicon 10
  test_llm_errors 14 · test_numeral 4 · test_regressions 55 · test_retrieval 10 · test_scoring 12  = 126
  ```
  **126 − 14(test_llm_errors.py) = 112**，与账本 D-13 完全吻合。
- **该文件性质**：`tests/test_llm_errors.py` 为**新增文件**，mtime `2026-12-25 17:28:40`（与 conftest.py 同刻），docstring 明写"上游错误分类……ADR-12，修 QD-31"；`ARCHITECTURE.md:210` 载 `ADR-12（2026-12-25，修 QD-31）`。但 `PROGRESS.md` **全文未登记** `test_llm_errors.py` / ADR-12 / QD-31，D-13 仍记"tests/（9 个测试文件）→ 收集 112 / 111 passed"。当前 `tests/` 实为 **10 个 test 文件**。
- **判定：`账本漏记（stale D-13 baseline）`**——今日 17:28 新增 `test_llm_errors.py`（14 节点）并落地 ADR-12，但 **D-13 的"文件数 9 / 收集 112 / 111 passed"基线未随之刷新**。coder 的"126 收集 / 125 passed + 1 xfailed"**数字正确、非误报**；其"既有偏差、非本轮改动"措辞**半对**：确非本轮 eval 改动所致，但根因是**账本记账滞后**，应更新 D-13 与 ADR-12 条目。

## 6 项结论汇总
| # | 核验项 | 结论 |
|---|---|---|
| 1 | 复现性 B0=0.2778±0.0001（亲自复跑） | **PASS** |
| 2 | B0 与 holdout_final.json 口径一致 | **PASS** |
| 3 | P1/P2/P3 零泄漏 + 负例自测复现 exit≠0 | **PASS** |
| 4 | 冻结集 sha256 独立重算一致、mtime 早于本轮 | **PASS** |
| 5 | 等候选对照成立 + gq-004/gq-002 抽查 | **PASS（附适用范围注记）** |
| 6 | 回归 exit 0（126/125+1xfail）；126 vs 112 偏差性质 | **回归 PASS；D-13 = 账本漏记** |

## ⚠️ ESCALATE_TO_HUB
1. **账本可信度（Minor，账务卫生）**：`PROGRESS.md §1 D-13` 基线陈旧（112→实为 126），`tests/test_llm_errors.py`＋ADR-12/QD-31 未记账。**建议**：更新 D-13 为"10 文件 / 收集 126 / 125 passed + 1 xfailed"，并补录 ADR-12/QD-31 条目。非代码缺陷，不阻塞。
2. **结论适用范围（Major，口径）**：coder"多轮并集零独立增益"**只对词法变体（P1/P2/P3）成立**；不能据此否定"Agent 多轮子问题分解检索"（如按条号二次检索、拆分复合问题）的潜在增益。发布/汇报时须带上此限定，否则会误导架构决策。
3. **词表鸿沟属能力上限（Major，架构）**：P3 独立 recall 恒为 `0.0000`、miss 题（假货↔617 / 造谣↔1024 / 车划↔942 / 押金…）均为**跨词汇语义鸿沟**，且 `lexicon.expand` 仅从语料统计取词、无法生成"假货→产品责任"这类同义桥接。**这是纯词法 BM25 + 语料统计扩展的能力天花板**，不应作为可无限返工 coder 的缺陷反复打回；如需闭 M3（recall@5≥0.70）须引入 embedding/向量召回或受控同义词表，属**产品/架构取舍**。

## 未验证条件（不得当作已通过）
- 本轮为 **smoke**：未做 390px 窄屏/a11y、未跑全量黄金集大跑、未跑 Playwright 矩阵。
- 等预算对照的"统计功效"未做显著性检验（9 域内题，单题权重 1/9≈0.111，任何 ±1 题波动均大）。
- "Agent 多轮子问题检索是否有独立增益"**本轮未测**（脚本只覆盖词法变体三槽）。
- 未核验 `lexicon.expand` 若接入同义词/向量后端时的收益（属未来工作）。
