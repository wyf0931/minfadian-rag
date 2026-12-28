# GRAPH_AUDIT — 只读代码事实核验 + 评分链路耦合分析

范围：`app/` + `scripts/` 当前工作区快照（未改任何既有文件）。方法：逐文件读码 + `grep` + 只读 SQLite 查询（`?mode=ro`）+ 用 `app` 内部函数在内存里复刻 `score_query` 做数值推演（**未改代码**，复刻值与 `score_query` 输出逐位一致）。
未执行：`pytest`、`chainlit`、任何 LLM/联网调用。

---

## 1. 检索后端事实

- **支持值**：仅 `bm25`。`SUPPORTED_BACKENDS = ("bm25",)`（`app/config.py:117`）；默认读 `RETRIEVER_BACKEND`（`app/config.py:100`，空串回落 `bm25`）。
- **vector/hybrid 报错点（两处，启动路径先触发）**
  1. `app/config.py:120-127` `validate_backend()` → `RuntimeError`（`app/config.py:124-126`）。调用点：`app/ui.py:24`（模块导入期，启动即炸）、`app/agent.py:193`（`run_turn` 内，先于任何工具调用）。
  2. `app/tools/retrieval.py:158-167` `get_retriever()` → `ToolError(ERR_NOT_IMPLEMENTED)`（错误码见 `app/tools/retrieval.py:26`）。因 `app/agent.py:193` 先执行，**该分支在 agent 生产路径不可达**，只在直连工具/单测时命中（`tests/test_regressions.py:293` 测的是前者）。
- **退出码**：仅 CLI 有确定退出码——`scripts/smoke_cli.py:30-35` 捕 `RuntimeError` → `return 3`，`raise SystemExit(main(...))`（`scripts/smoke_cli.py:62-63`）⇒ 进程退出码 **3**（`HANDBOOK.md:96` 与此一致）。`RETRIEVER_BACKEND=vector` 下 `chainlit run app/ui.py` 的退出码 **UNVERIFIED**（未运行）。
- **`Retriever` Protocol 完整签名**（`app/tools/retrieval.py:44-51`，`@runtime_checkable`）：
  - `search(self, query: str, k: int = 5, *, part_no: int | None = None) -> list[dict]`
  - `get(self, article_no: int) -> dict | None`
- **接新后端的真实工作面 ≠ Protocol**：调用方 `search_articles` 实际用的是 `search_with_meta()`（`app/tools/retrieval.py:222`），该方法**不在 Protocol 里**；且 `app/tools/retrieval.py:191` 有硬门槛 `if not isinstance(retriever, BM25Retriever): raise NOT_IMPLEMENTED("非 BM25 实现暂不支持 expand_refs")`。⇒ 新后端必须额外实现 `search_with_meta`（返回 `(results, meta)`）并去掉该 `isinstance` 门槛。
- **`search_with_meta` 结果字段**（`app/tools/retrieval.py:129-147`，BM25 路径 14 个）：`rank, article_no, article_label, context_header, snippet, score, bm25_score, bigram_score, char_score, expand_score, coverage, matched_terms, direct_hit, confidence, source_ref`。
- **三个工具的返回字段**

| 工具 | 返回字段（证据行） | 带 score？ | 带条号？ |
|---|---|---|---|
| `search_articles` | 外壳 `tool/ok/elapsed_ms/error/results/retrieval`（`retrieval.py:53-73`）；row 见上 14 字段（`:129-147`） | 是（`score`=有界融合支持度，`:136`；另有 `bm25_score` 诊断字段 `:138`） | 是（`article_no`, `:131`） |
| 〃 条号直达分支 | `rank, article_no, article_label, context_header, snippet, score(=0.0), bm25_score, bigram_score, char_score, coverage(=1.0), matched_terms, direct_hit=True, confidence`（`:201-217`） | 是（恒 0.0，`direct_hit` 标记） | 是 |
| 〃 `expand_refs` 追加行 | `rank, article_no, article_label, context_header, snippet, score(=base×0.5), confidence, source_ref, via_ref`（`:256-268`） | 是（派生分） | 是 + `via_ref` |
| `get_article` | `article: {article_no, article_label, path, context_header, text, kuan, refs}`（`:287-295`） | **否** | 是 |
| `list_structure` | `nodes: [{level, title, article_range}]`（`:319-352`） | **否** | 否（只有区间） |

---

## 2. 评分链路精确公式（`app/scoring.py::score_query`）

- **输入**：`score_query(conn, query, *, stats: CorpusStats, cfg: ScoreConfig | None, part_no: int | None)`（`scoring.py:137-144`）。
- **输出**：`(list[Scored], dict)`；`Scored` = `article_no, final_score, word_support, bigram_support, char_support, expand_support, bm25, matched_terms`（`scoring.py:56-65`）。meta 键：`query_terms, expansions, pool_size, top_score, mean_score, abs_floor, rel_ratio, no_hit, weak, discriminative`（`scoring.py:238-250`；空候选分支 `:161-171` **缺 `rel_ratio` 键**）。
- **4 通道 + 权重**（`ScoreConfig`，`scoring.py:46-49`）：`word 0.35`（`:187-194`）／`bigram 0.30`（`:195-201`）／`char 0.20`（`:202-208`）／`expand 0.30`（`:209`，实现 `_expand_support` `:97-112`）。
- **有界方式**：每通道 `Σ idf·命中权重 / 整条查询 idf 质量`，再 `min(1.0, ·)`（`_support`，`scoring.py:86-94`）；分母 **含语料外单元**（按 `oov_idf`）：`word_mass :178-180`、`char_mass :181`、`bigram_mass :182`；`oov_idf = ln(n+2)+1`（`lexicon.py:91-94`，实测 8.1405，n=1260）。
- **融合**：`final = 0.35w + 0.30b + 0.20c + 0.30e`（`scoring.py:210-215`），**最终没有 clip**。权重和 = **1.15** ⇒ 文档中"取值仍在 0–1"（`scoring.py:13`）与 `HANDBOOK.md:100` 的"支持度有界 [0,1]"严格说不成立（理论上限 1.15；实测最高样本 0.7198，未触顶）。
- **三态判定（确切行 + 比较方向）**：`avg = mean(...)`（`:233`）→ `discriminative = avg <= 0 or top >= cfg.rel_ratio * avg`（`:235`）→ `no_hit = (not scored) or top < cfg.abs_floor or not discriminative`（`:236`）→ `weak = (not no_hit) and top < cfg.confident_floor`（`:237`）。阈值常量：`abs_floor=0.03`（`:50`）、`confident_floor=0.10`（`:51`）、`rel_ratio=1.35`（`:52`），后两者可被 env 覆盖 `abs_floor/rel_ratio`（`config.py:103-104` → `retrieval.py:115-118`），`confident_floor` **无 env**。
- **"候选集平均支持度"在哪个集合上求平均**：`scored` 全集 = 候选集里 `final > 0` 的所有条（`scoring.py:216-217` 丢弃 0 分项），**不是 top-k，也不受 pool 截断影响**——`scored[: cfg.pool]` 截断发生在 `return`（`:238`），晚于 `:233` 的均值。候选来源 = `_bm25` 的 OR 召回（pool 400，`:115-134`）+ `bigram_docs`+`char_docs` 倒排（`:151-155`）+ 可选 `part_no` 过滤（`:156-158`）。实测分母规模：61／151／174／203／277／294／445／572／658／799。
- **长度归一化**：**没有**按文档长度的归一（无 BM25 的 `b·|d|/avgdl`）。只有 word 通道的 TF 饱和 `_sat(tf)=tf/(tf+1.2)`（`scoring.py:68-70`，仅 `:186-194` 传 `tf`）；bigram/char 通道传 `tf=None` ⇒ **纯 presence、满权重 1.0**（`:195-208`）。`CorpusStats.avg_len` 被算出（`lexicon.py:79,166,226`）但**全仓无其它引用**（评分不使用）。实测长条偏置：top-20 平均条长 vs 其余 —— 104/95、62/97、126/92 ⇒ 轻度存在、非主导（语料 `char_count` mean 77 / max 392）。
- **两处口径偏差（文档 vs 代码）**：`HANDBOOK.md:99` 写"`REL_RATIO` 不足 → 判 `weak`"，与 `scoring.py:236`（实为 `no_hit`）相反（`HANDBOOK.md:108` 是正确的）；`ARCHITECTURE.md:105` 仍写 `REFUSE_THRESHOLD` 默认 0.5、且 `ADR-08` 的"`bm25×(1+2×coverage)` 重排"（`ARCHITECTURE.md:101-104`）已不存在（`retrieval.py:31-32` 的 `_POOL`/`_COVERAGE_BOOST` 为死常量，全仓仅定义处出现）。
- **时隐风险（与图扩展同域）**：`score_query` 输出的键是 `top_score`，但 `agent.py:309` 读的是 `meta.get("top_final", 0.0)` ⇒ 恒 `0.0`，条件 `0.0 >= 0.0` 恒真 ⇒ `retrieval_meta` 被**每次都覆盖**，"取最优一次检索"退化为"取最后一次检索"，三态（`agent.py:377-379`）随之取自最后一次 search。

---

## 3. 现有"图"资产盘点

- **`refs` 表确实建了，但只有骨架**：`CREATE TABLE refs(from_no, to_no, raw)`（`app/index.py:44-48`），每次建库 `DROP` 重建（`app/index.py:21`）；写入 `app/index.py:118-121`；断言 65 边 `app/index.py:158-160`。实测（只读 open）：表存 **65 行**，**无任何索引/主键**（`sqlite_master` 中 `idx on refs = []`），列为 `from_no/to_no/raw` ⇒ `scope/kuan/xiang` **在建库时被丢弃**（5 条 `kuan` 非空边降级为普通边）。
- **有没有查询接口被 app 调用**：**没有**。`grep "FROM refs"` 在 `app/`、`scripts/` 零命中；唯一 SQL 消费者是 `tests/test_index.py:28`（只 `COUNT(*)`）。运行时唯一读取路径是 `corpus.load_refs()`（`app/corpus.py:58-61`，直读 `refs.jsonl`）→ `app/tools/retrieval.py:246`。
- **那条读取路径是死代码**：`_append_refs`（`retrieval.py:242-269`）只在 `expand_refs=True` 时执行（`retrieval.py:225-226`），而 `dispatch_tool` **不传该参数**（`retrieval.py:445-451`）、工具 schema 也没有该字段（`retrieval.py:391-395`）⇒ 生产路径永不触发（全仓 `.py` 中 `expand_refs` 仅出现在 `retrieval.py:177,192,225`）。
- **`catalog.json` 是否进检索层**：否。只被 `list_structure` 用（`retrieval.py:309-352`）；`app/scoring.py`、`app/lexicon.py`、`app/grounding.py` 均不读（`grep load_catalog` 仅 `corpus.py:65` + `retrieval.py:309`）。`chunks_kuan.jsonl`（888 块）与 `articles.refs_json`（`index.py:35,107`）**写入后无人读**。
- **交叉引用当前可见范围**：`get_article` 返回 `refs`（`retrieval.py:294`，形如 `{raw, scope, targets, kuan, xiang, offset, resolved}`），但 `agent.py:324-339` 只挑 `text/article_label/context_header` ⇒ **refs 从不进 LLM 上下文**；`SYSTEM_PROMPT`（`agent.py:22-30`）也未提"被引条文"。即当前图对**用户可见输出**的贡献 = 0。
- **图规模实测**（`refs.jsonl`）：65 边 / **49 个 from** / **28 个 to** / 并集 **72 条（5.7% of 1260）**；出度 ≤ 4（1099/1103/1176 各 4；327 为 2）；入度最高 **第510条 = 26**（582,602,603,616,619,626,627,628,637,674,675,709,721,730,757,782,831,833,858,861,875,889,902,955,963,976）；`scope` 全部 `本法`，`resolved` 全为 true。

---

## 4. 1-hop 扩展冲击面清单（假设邻居进候选集）

① **候选集平均支持度分母变化 → `rel_ratio` 判定漂移**：分母为 `scored` 全集（`scoring.py:233`），注入邻居即 `N↑`，`avg' = (S+Σs_n)/(C+N)`；`discriminative` 判据 `top ≥ 1.35·avg`（`:235`）。实测（复刻 `score_query` 数学）：`合同内容约定不明确怎么处理` top5 的 1-hop 并集 **4 条全部已在候选集**（新增 0）；`房东不退押金怎么办` 并集 1 条已在内；`质量要求不明确怎么办` 因第510条在 top5，并集 **31 条**，其中**仅 2 条是新条**（583/584，score 0.0255 < avg 0.0609）⇒ `avg 0.06090→0.06078`（Δ−0.00012），门槛 `1.35·avg 0.08222→0.08205`，方向是**更宽松（no_hit 略减）**。结论：现有 65 边下漂移量级 <0.2%，可忽略；若邻居分数普遍**高于** avg（长邻居虚高 / 图为稠密图），则 avg↑ 会**收紧** `rel_ratio`，使 borderline 查询从 `weak` 掉进 `no_hit`。
② **top-k 被邻居挤占 → `no_hit` 触发率**：**方向≈0**。`no_hit/weak` 只依赖 `top` 与全候选 `avg`（`scoring.py:232-237`），与返回条数无关；截断在 `scoring.py:238` 与 `retrieval.py:126`。top-k 组成只影响进 LLM 的证据与引用（`agent.py:305-323`）。真正的放大器是 `agent.py:309` 的 `top_final` 键名 bug：一旦图扩展改变"最后一次 search"的候选集，三态跟着最后一次漂。
③ **长度归一化在"父条高分 + 长邻居"下是否失效**：本项目**本来就没有** per-doc 长度归一（`scoring.py:68-70` 只有 TF 饱和；`:195-208` 无 `tf`）。故不存在"失效"，风险是反向的——长邻居在 char/bigram 通道**纯 presence 计 1.0**（`:195-208` + `:94` 封顶）⇒ 天然拿满，抬高 avg。若要真正的分离度，需新增长度惩罚（当前无任何 `b/|d|` 参数，属新机制而非调参）。
④ **`grounding.py` 是否天然支持"扩展进来的条"**：**支持，但会同时放松闸门**。白名单 `allowed = set(evidence.keys())`（`agent.py:375`），与分数**无关**：邻居只要作为工具结果返回，`_article_whitelist_ok`（`grounding.py:348-349`）即通过，**不会被判幻觉**；`snippet` 取 `text[:200]` 前缀是原文连续子串，能过 G-01 的 `normalize(snippet) in normalize(text)`（`grounding.py:534-539`）。反向情形更危险：若 1-hop 只在 `scoring` 内部参与打分、**不回报**给 agent，则模型引用它 → G-04 违规（`grounding.py:512-516`）。副作用：白名单变宽会**削弱**两处"未检索内容"检测——`_allowed_texts` 探针（`grounding.py:304-307, 310-329`）与 `_find_unallowed_verbatim` 的 `allowed_text` 拼接（`grounding.py:384-386`）⇒ 原文透出漏检率上升。

---

## 5. 与伪代码节点的对应关系

- **`verify_citations_node` ↔ `app/grounding.py::validate`**（`grounding.py:413-574`）。其子判定：`mentioned_article_nos`（`:332-345`）、`_inside_allowed_quote`（`:310-329`）、`_article_whitelist_ok`（`:348-349`）、`_find_unallowed_verbatim`（`:379-393`）、snippet 子串/长度（`:534-539`）、"无有效引用但含结论"（`:546-549`）；重写提示 `rebuild_instruction`（`:577-584`），外层一次性重写 `agent.py:418-429`。
- **`status: answered | abstained` ↔ `Verdict.pass_ / refused`**（`grounding.py:173-188`）+ Answer 契约 `refused`（`agent.py:171-181`）+ `confidence`（`:179`）。三态的落点：`no_hit/weak/discriminative` 在 retrieval meta（`scoring.py:247-249`）→ `agent.py:377-379` → `grounding.py:480-494`（`no_hit` 硬拒答，附 related 条）／`:495-505`（旧 `REFUSE_THRESHOLD` 通道，默认 0 不触发）／`:573`（`weak → confidence=low`）；低置信作答模板在 `agent.py:382-394, 481-497`。
- **"1-hop 展开在 retrieve 节点内做"的候选插入点（不实现，只定位）**
  - **P1** `app/scoring.py:158` 之后 / `:185` 之前——候选集刚定型，邻居可**进均值**（口径会变）。
  - **P2** `app/scoring.py:231-237` 之间——排序后、判定前追加邻居且**不进均值**（三态口径零漂移，推荐）。
  - **P3** `app/tools/retrieval.py:120-126`——`score_query` 返回后、组装结果前；但打分池已被 `scored[:cfg.pool]` 截断（`scoring.py:238`），此处只能做 k 内扩展。
  - **P4** `app/tools/retrieval.py:225-226`——现成钩子（`_append_refs` "后置追加"），只差 `dispatch_tool:445-451` 与 schema `:391-395` 暴露开关。

---

## 6. 结论

**接 graph 的最小改动面（文件 → 一句话）**
- `app/scoring.py`：在 **P2**（`:231-237` 之间）加"邻居追加"，并显式决定邻居**不进** `mean`（`scoring.py:233`），以保住现有三态口径。
- `app/tools/retrieval.py`：暴露开关（`dispatch_tool:445-451`、`TOOL_SCHEMAS:391-395`）；`_append_refs:256-268` 补齐缺失字段（`bm25_score/coverage/matched_terms`，保留 `via_ref`）；处理 `:191` 的 `isinstance` 硬门槛或把 `search_with_meta` 写进 Protocol（`:44-51`）。
- `app/agent.py`：`_evidence_add:104-128` 保留 `via_ref`/边信息；修 `:307-311` 的 `top_final→top_score` 键名；`SYSTEM_PROMPT:22-30` 允许"说明本条援引了哪一条"。
- `app/grounding.py`：代码可**不改**（白名单来自证据，`:348-349`）；但需评估 `_allowed_texts:304-307` 与 `_find_unallowed_verbatim:384-386` 的检测面收窄，必要时给扩展条加"不得作为结论依据"标记。
- `app/index.py`：仅当图查询下沉到 SQL 才需给 `refs` 加索引并补 `scope/kuan/xiang`（`:44-48, 118-121`）；否则继续用 `corpus.load_refs()`（`corpus.py:58-61`）。
- `app/config.py`：新增 `GRAPH_EXPAND`/`GRAPH_HOPS` 开关（仿 `:95-109`），默认关闭。
- `scripts/eval*.py`：若评测 recall 口径包含扩展条，必须同步到共享指标函数（三脚本是否含 refs：**UNVERIFIED**，仅 `grep refs` 零命中）。

**"不改检索、只做重排/后置追加"是否可行：可行（推荐先行）。** 依据：三态判定完全在 `score_query` 内部（`scoring.py:232-237`），后置追加（`retrieval.py:242-269`）不改 `top`/`avg` ⇒ `abs_floor`/`rel_ratio`/`confident_floor` **零漂移**；实测 1-hop 新增候选仅 0–2 条且分数低于均值（Δavg −0.00012）。代价两条：① 白名单变宽 → grounding 两处检测面收窄（§4④）；② 追加行缺 `coverage/expand_score` 等字段，`agent.py:321-323` 的 `top_coverage` 仍取 `results[0]` 不受影响，但任何按 `score` 排序的下游（`agent.py:462-465`）会把派生分当真实分用。

**最不确定的 2 处**
1. 图规模太小（72 条 / 5.7%），"邻居是否已在候选集"的结论只覆盖 3 个查询样本；稠密图或不同查询族下 Δavg 的符号可能反转（我给出的"更宽松"仅在实测样本内成立）。
2. `chainlit run app/ui.py` 在 `RETRIEVER_BACKEND=vector` 下的**进程退出码**未实测（`ui.py:24` 在导入期抛 `RuntimeError`），`HANDBOOK.md:96` 的 "exit 3" 只对 `scripts/smoke_cli.py` 有代码证据。
