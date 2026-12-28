# P0/P1 变更独立验证报告（首跑）

- 验证人：QA & Eval Engineer（独立 Verifier，Builder ≠ Verifier）
- 时间：2026-12-26（本机 `.venv`，`.env` 真实 DeepSeek，未读取 `.env` 内容）
- `mode: smoke`（按委派单 4 组检查执行；未跑全量 live 评测）
- 变更面：`app/agent.py`（P0 `top_score`；P1 ```citations 围栏块 + `declared_ids/declared_status`）、`app/grounding.py`（G-04 声明路径）、`tests/test_declared_citations.py`（新增）、`scripts/smoke_cli.py`（`[declared]`）
- 环境备注：沙箱**禁止写 `/tmp`**（`Operation not permitted`）且**无 `timeout` 命令**，所有日志改写工作区 `.qa_tmp/`，超时改由调用层控制；不影响结论。

---

## 1. 一句话结论

**PASS（可放行）**：P0 真修已静态 + 功能层面双证；P1 的**唯一真未知量 V-2 已实测为真**（live 模型稳定吐 ```citations 围栏块、`[answer]` 无裸 JSON）；139 项测试全绿、ruff 全绿、留出集四项指标与基线**逐位一致**。仅 2 项 Minor（§2 中「醉驾」期望值写错、变更清单用例数 11 vs 实测 13），另有 1 项**与本次变更无关的既有 Major 缺陷**被首次观测到（`_enforce_budget` 裁断 tool/assistant 配对 → live 约半数请求 400 降级），建议另开 P0'，不影响本次放行判定。

---

## 2. 逐项结果表

| # | 检查项 | 命令 | exit | 关键输出摘要 | 判定 |
|---|---|---|---|---|---|
| ① | 工程健康 | `.venv/bin/python -m pytest -q` | **0** | **collected=139**，138 passed + 1 xfailed + 0 failed（`.qa_tmp/pytest.log`；`-qq` 抑制了 summary 行，计数由 collect-only 分文件求和与日志 `.`/`x` 计数互证） | **PASS** |
| ①b | 新增用例确实被执行 | `.venv/bin/python -m pytest tests/test_declared_citations.py --collect-only -q` | 0 | `tests/test_declared_citations.py: 13`（变更清单写「11 项」，**实测 13**；13 项逐条通过，无 skip/xfail） | **PASS**（用例数文档偏差 Minor） |
| ② | 静态检查 | `.venv/bin/python -m ruff check app scripts tests` | **0** | `All checks passed!` | **PASS** |
| ③a | P0 无裸 `top_final` 残留 | `grep -rn "top_final" app/ scripts/ tests/` | 1(无匹配以外的例外) | 唯一命中 `app/agent.py:420` 的**注释**（说明历史缺陷），无功能性引用 | **PASS** |
| ③b | P0 两侧键名一致 | `grep -n "top_score" app/agent.py app/scoring.py` | 0 | 生产方 `app/scoring.py:243 "top_score": round(top, 6)`；消费方 `app/agent.py:424-425 float(meta.get("top_score") or 0.0)`；`retrieval_meta` 由 `tools/retrieval.py:222 → :230` 直接透传 scoring 的 meta | **PASS** |
| ③c | P0 行为级验证 | `pytest tests/test_declared_citations.py::test_retrieval_meta_keeps_best_not_last` | 0 | 首检 `top_score=8.0`、次检 `no_hit/top_score=0.01` → 断言 `refused is False` 且 citations=[510]，即「取最优一次」而非「最后一次」 | **PASS** |
| ④a | P1 live-域内 | `scripts/smoke_cli.py "夫妻共同债务怎么认定？"`（120s 内完成） | 0 | `[mode] LIVE`、`[refused] False`、`[declared] ids=[1064, 1060, 1065, 1089] status=answered`、`[citations] 4` 且条号/顺序与声明一致；`grep ```citations|cited_ids` 对 `[answer]` **零命中** | **PASS** |
| ④b | P1 live-域外拒答 | `scripts/smoke_cli.py "醉驾判几年"`（120s 内完成） | 0 | `[refused] True`（正确）、`[answer]` 无围栏/裸 JSON（正确）；但 `[declared] ids=None status=None`，与委派单期望 `ids=[] status=abstained` 不符 | **PARTIAL**（行为正确、期望写错，见 §3.1） |
| ④c | 无围栏回落（Mock/无 LLM 路径不崩） | 由 ① 中 `tests/test_agent_mock.py: 4`、`test_agent_fake_llm.py: 3`、`test_declared_citations.py::test_mock_path_unchanged_by_declared_citations` 覆盖 | 0 | 全绿；`trace.declared_ids is None` 且 citations 与显式 `declared_ids=None` 路径逐位一致 | **PASS** |
| ⑤ | 留出集回归 | `scripts/qa_holdout.py`（<300s） | **1**（脚本定义：留出集存在 miss 即 1，属**既有**状态） | `n=15（域内9/域外6）`、**hit@5=0.3333**、**recall@5=0.2778**、**MRR=0.2037**、域外拒答率 **1.0**、**误拒 0/9（n_false_refusal=0）**、漏拒 0、`leakage_vs_seen_sets=[]`；与历史基线**四项完全一致** | **PASS**（无回归；exit 1 为既有 miss_at_5 常态） |
| ⑥ | Answer 契约新增字段不外溢 | `grep -rn "answer\[" app/ui.py` | 0 | UI 仅按键取 `answer_md/citations/error`，未做严格 schema 遍历，新增 `declared_ids/declared_status` 无破坏 | **PASS** |
| ⑦ | 密钥泄漏扫描 | `grep -l "sk-[A-Za-z0-9]" .qa_tmp/*.log` | 1（无匹配） | 全部日志无 API key / `.env` 内容 | **PASS** |

---

## 3. 失败/异常详情（只给建议，未改任何业务代码）

### 3.1 [Minor·文档期望错误] 「醉驾判几年」的 `[declared] ids=[] status=abstained` 无法达成

- 证据：`.qa_tmp/smoke2.log` —— `steps=1`、`[refused] True`、`[declared] ids=None status=None`，回答文本是**代码生成**的越界拒答模板（`grounding.build_refusal` / 越界分支），本就有 4 条「可能相关的条文（供参考）」。
- 根因（读码确认）：域外/越界走 **G-02 短路**，`run_turn` 根本没拿到 LLM 的 `final` 消息，`parse_declared_citations` 无从解析 → `declared_ids=None`。围栏块只能由**模型自己**在 final 里吐，代码模板不会生成。
- 影响面：`status=abstained` 仅在「模型自主弃权（弱证据/无命中但仍在域内）」时才可能观测到，本机 1 次弱证据探针（`彩礼要不要返还`）因 400 降级未观测到 → 该通道 **UNVERIFIED**。
- 建议（不实施）：把 `P0P1_CHANGESET.md §2` 第 2 条期望改为 `[declared] ids=None status=None`（或注明「abstained 仅模型自主弃权时出现」）；若产品确需「拒答也带结构化状态」，只能由代码侧在 G-02 拒答时补写 `declared_status="abstained"`，那是**新功能**需另行评审。

### 3.2 [Minor·文档偏差] `tests/test_declared_citations.py` 实测 13 项，清单写 11 项

- 证据：`--collect-only` = 13；逐条为「解析 4 + G-04 3 + 合法不改判 1 + 端到端剥块 1 + 无块等价 1 + Mock 不变 1 + 声明序 1 + P0 回归 1」。
- 建议：把变更清单与 ADR-13 的「11 项」更正为 13（用例更多是好事，属记账偏差）。

### 3.3 [Major·**既有缺陷，非本次变更**] `_enforce_budget` 裁断 assistant↔tool 配对 → live 约半数请求 HTTP 400

- 复现：`.venv/bin/python .qa_tmp/probe_live_err.py`（或 `scripts/smoke_cli.py "被人发朋友圈造谣"`）
- 上游原文（无凭据）：`HTTP 400 {"message": "Messages with role 'tool' must be a response to a preceding message with 'tool_calls'"}` → `_classify_error` 归类 `BAD_REQUEST`（不重试）→ `_degraded_answer` 直出检索结果。
- 定位证据：`.qa_tmp/probe_pairing.log` →

  ```
  [PAIRING-BROKEN] orphan tool msg idx=[1] len=5 roles=['system','tool','assistant','tool','tool']
  [q] 被人发朋友圈造谣 truncated=True steps=4 err=BAD_REQUEST
  ```
- 机制（`app/agent.py:169-197`）：`_enforce_budget` 从**最新往回**保留消息，超预算即 `break`，**不校验 assistant(tool_calls) 与其 tool 响应成对**；被裁掉的 assistant 消息留下孤儿 `tool` 消息。
- 触发条件量化：`.qa_tmp/probe_budget.log` → `total=9139 max=8000 over=+1139`（system prompt 仅 381 tok）。
- **与本次变更的归因**：`_enforce_budget` 代码本次未改动；溢出量 +1139 tok 远大于 P1 prompt 净增（约 +150–200 tok），故 P1 **不是根因**（可能仅是边缘概率放大器，未证）。**结论：既有缺陷**。
- 频率（本机实测，小样本）：`qa_holdout` 9 条域内中 **5 条**降级为「检索结果直出」；另一轮 5 条探针中 **3 条**400。**这是本轮最值得优先修的问题**，因为它让 P1 在一半以上的 live 请求里「静默不生效」（V-2 的正面结论只在未降级的 run 中成立）。
- 最小修复建议（只建议）：在 `_enforce_budget` 裁剪后做一次**配对修复**——若保留序列首个 `tool` 消息之前缺少携带其 `tool_call_id` 的 assistant 消息，则一并丢弃这些孤儿 `tool` 消息（或反向：裁剪时以「assistant+其全部 tool 响应」为不可分割单元）；并补一条 `test_enforce_budget_keeps_tool_pairing` 单测。**不要**改成放大 `MAX_INPUT_TOKENS`（只推迟复发）。

---

## 4. V-1 ~ V-6 状态更新

| # | 原状态 | 现状态 | 依据 |
|---|---|---|---|
| **V-1** 测试从未执行 | 未验证 | **已验证（PASS）** | 139 collected / 138 passed / 1 xfailed / exit 0；新增 13 项全通过；ruff 全绿。**同时修正基线口径**：历史「112」「126」均陈旧，实测 **139**（分文件：regressions 55、llm_errors 14、declared 13、grounding 12、scoring 12、lexicon 10、retrieval 10、agent_mock 4、numeral 4、agent_fake_llm 3、index 2）→ `PROGRESS.md §10 D-13` 的「账本 vs 实测」偏差**依旧存在且已扩大**，建议以 139 重记账。 |
| **V-2** live 是否真吐围栏块 | 未验证（**唯一真未知量**） | **已验证（PASS，限未降级 run）** | 4 次成功 final 的 live 调用全部解析出 `cited_ids`（如 `[1064,1060,1065,1089]`、`[1121…1153]`、`[148,149,179,1207]`），`status=answered`，且 `[answer]` 中 ```citations / `{"cited_ids"` 零命中（剥块有效）。限制：约半数 live 请求因 §3.3 的 400 在 final 之前降级，**这些 run 里 P1 不生效**。 |
| **V-3** G-04 新增路径提高误拒率 | 未验证 | **已验证（未观察到新增误拒，但存在既有抖动）** | 留出集 `n_false_refusal=0`、域内 9 条全部 `拒答=N`，反向/域外 6 条全部拒答（拒答率 1.0）。另观察到：域内问「网购买到假货能要三倍赔偿吗」**5 次 live 中 1 次被拒**（`.qa_tmp/smoke3.log`，`declared=[148,149,179,582,617,1185,1207]` **全部都在本轮检索命中里** → 不可能是新声明白名单路径触发，更可能是正文正则/G-01 抖动），4 次通过。定性：**不是 G-04 声明通道导致的系统性问题**；`n=5` 不足以量化抖动率，标 `[Hypothesis / 待校准]`，硬门禁需 n≥30。 |
| **V-4** Answer 契约新增 2 字段 | 未验证 | **已验证（PASS，低风险）** | `app/ui.py` 仅按键取值、无严格 schema 遍历（grep `answer[` 三处均为具名键）；`test_agent_*`/`test_regressions` 全绿，无契约断言被打破。外部消费者风险仅存于「严格 schema 校验」的仓库外代码（本仓无）。 |
| **V-5** P0 不改善排序质量 | 已知限制 | **确认（与预期一致）** | 留出集 recall@5 **0.2778**、hit@5 **0.3333**、MRR **0.2037** 与基线逐位相同（排序代码未动，符合预期）。属**相对回归门禁通过**；`n=15/域内9` 小样本，**不据此设任何绝对值门禁**。 |
| **V-6** `status` 仅记账不设门禁 | 已知限制 | **确认为设计事实** | 代码无 `declared_status` 分支（grep 仅 trace/Answer 写入），缺块即回落旧路径；且 §3.1 表明 `abstained` 在主拒答路径上不可达 → 该字段当前是**低价值观测位**，符合 ADR-13 边界。 |

---

## 5. 未验证清单与原因

1. **`status=abstained` 端到端可达性** — 唯一尝试（`彩礼要不要返还`）撞上 §3.3 的 400 降级，未拿到模型 final；需在修复 3.3 后补测（建议 mock 侧补一条「弱证据 → 模型输出 abstained 围栏块」的 FakeLLM 用例，可零成本覆盖）。
2. **误拒/降级抖动率的统计功效** — 本机 live 观测为 `n≈14` 次域内请求、5–8 次降级、1 次域内误拒；`n<30`，**只报趋势，不当门禁**（Wilson 95% CI 在 n=9 时宽度 ≈ ±0.28，无判别力）。
3. **V-2 的「长期遵从率」** — 只覆盖 4 次成功 final，无法排除 prompt 遵从在长上下文/改写分支（`resp2`）下的退化；改写分支的围栏解析仅静态读码（`agent.py:548`）。
4. **§3.3 是否在本次变更前即存在** — 无 git 仓库、无法回滚对照；由「溢出 +1139 tok ≫ P1 净增 ~200 tok」推断为既有，**未做 A/B**，标 `[Hypothesis / 待校准]`。
5. **`.env` 凭据健康度** — 按要求未读取；本轮无 401/402，仅 400（上游消息格式）与正常 200，凭据可用但不做评估。
6. **Playwright/UI 窄屏与 a11y 矩阵** — 委派单未要求（smoke 模式），未跑。

---

## 附：证据文件（工作区 `.qa_tmp/`，可删）

`pytest.log`、`ruff.log`、`smoke1.log`（域内 live 阳性）、`smoke2.log`（域外拒答）、`smoke3.log`（域内偶发误拒）、`smoke4/5.log`、`holdout.log`（+`.probe_qa/holdout.json`）、`probe_g04.log`、`probe_live_err.log`（400 上游原文）、`probe_pairing.log`（配对破裂直证）、`probe_budget.log`（预算溢出量化）。
