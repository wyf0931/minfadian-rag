# P0 / P1 变更备忘（2026-12-26）

> 来源决策：`GRAPH_DECISION.md §6`（P0 = `top_final→top_score` 键名缺陷；P1 = 结构化 `cited_ids`）。
>
> **✅ 2026-12-26 更新（Hub 加注）：本变更集已首跑验证 = PASS，见 `P0P1_VERIFY.md`。**
> 首跑实测：pytest collected **139** / 138 passed + 1 xfailed、ruff 全绿、留出集四项指标与基线逐位一致（`recall@5=0.2778` / `hit@5=0.3333` / `MRR=0.2037` / 误拒 0/9）、**V-2 已验证为真**（live 真吐 ```citations，`[declared] ids=[1064,1060,1065,1089] status=answered`，`[answer]` 无裸 JSON）。
> 两处 Minor 已由验证报告更正：① §2 第 ③ 步「醉驾」期望 `ids=[] status=abstained` **写错**（G-02 短路在 LLM final 之前，实际为 `ids=None status=None`，行为本身正确）；② 新增用例实测 **13 项**（非 11 项）。
> 另首跑暴露 1 项**既有 Major**（`_enforce_budget` 孤儿 tool 消息 → live 约半数 400 降级），已修复并复核，见 `BUDGET_PAIRING_FIX.md`。
>
> ~~状态：代码与测试已落盘，但本轮未执行任何验证命令~~（历史记录，保留原貌）——QA 委派因团队 token 预算耗尽被拒（`2,343,910 / 2,000,000`）。
> 因此本文件所有"已完成"仅指**代码已写入磁盘**，不代表**已验证通过**。证据分级见文末。

---

## 1. 变更清单

### P0 — `retrieval_meta` 取"最后一次"而非"最优一次"

| 文件 | 位置 | 改动 |
|---|---|---|
| `app/agent.py` | `:415-425` | 读键 `meta.get("top_final", 0.0)` → `meta.get("top_score")`（与 `app/scoring.py:243` 输出键一致），并显式转 `float(... or 0.0)` 防 `None` |

**影响**：多步检索时 `retrieval_meta` 不再被后续更差的 search 覆盖 → `no_hit`/`weak` 三态（`agent.py:377-379` 旧行号）取自**最高分那次**检索。修复前该比较恒为 `0.0 >= 0.0` 恒真。

> 注：`grep -rn "top_final" app/` 仍会命中 **1 处注释**（`agent.py:419` 说明历史缺陷），非功能性引用。

### P1 — 模型结构化 `cited_ids`（`ARCHITECTURE.md ADR-13`）

| 文件 | 位置 | 改动 |
|---|---|---|
| `app/agent.py` | `:26-40` | `SYSTEM_PROMPT` 新增第 7 条：正文末尾必须附 ```citations``` 围栏块 `{"cited_ids": [...], "status": "answered"｜"abstained"}` |
| `app/agent.py` | `:44-135` | 新增 `_CITATION_FENCE_RE` / `_coerce_article_no` / `_parse_citation_block` / `parse_declared_citations`：容错解析（坏 JSON、类型错、缺块 → `(None, None, 原文不变)`，**从不抛异常**），支持 int 与中文条号字符串（复用 `app.numeral`） |
| `app/agent.py` | `:227-268` | `_build_citations(..., declared_ids)`：有声明且 ≥1 条落在本轮 evidence 时按**声明序**生成；否则回落原正则路径（等价） |
| `app/agent.py` | `:270-295` | Answer 契约新增两个**只读**字段 `declared_ids` / `declared_status`（供评测统计） |
| `app/agent.py` | `:145-147`, `:491-493`, `:548-552` | `TurnTrace.declared_ids/status`；主回答与重写分支都先剥围栏、再建引用（用户可见文本不含裸 JSON） |
| `app/grounding.py` | `:430`, `:444-446`, `:524-540` | `validate(..., declared_ids=None)`：**唯一新增失败路径**——声明了白名单外/未检索/越界条号 → 追加一条 `G-04`（与正则命中同条号去重）；声明全合法时**不改变任何既有判定** |
| `tests/test_declared_citations.py` | 新增 11 项 | 解析 4 情形、G-04 三条（越界/未检索/去重）、合法声明不改判定、端到端剥块、无块等价、Mock 路径不变、声明序、**P0 回归（取最大 top_score）** |
| `scripts/smoke_cli.py` | `:47-50` | 输出新增 `[declared] ids=... status=...`，便于一条命令看结构化成败 |
| `ARCHITECTURE.md` | `:257-266` | 新增 **ADR-13**：结构化 `cited_ids` 为附加证据通道、`grounding.validate` 仍为主判据、`status` 暂不作门禁 |

### 明确未动（守边界）

- `app/scoring.py` 阈值/权重（`REL_RATIO=1.35`、`ABS_FLOOR=0.03`、`confident_floor=0.10`）**零改动**
- `app/tools/retrieval.py` 排序/BM25 后端（DEC-02）、`scripts/eval.py` 默认集、冻结留出集（DEC-08）
- 未做 graph / 1-hop / 向量 / GEPA / LangGraph（`GRAPH_DECISION.md §5` 判定：不抄）
- `PROGRESS.md` **未由 Hub 写入**（单写入属于 TPM，且当前无验证证据可入账）

---

## 2. 60 秒验证（用户可自跑，按顺序）

```bash
# ① 工程健康（最关键：本轮从未跑过）
.venv/bin/python -m pytest -q                          # 期望 exit 0，且含 test_declared_citations.py 的用例
.venv/bin/python -m ruff check app scripts tests       # 期望 All checks passed

# ② P0 是否真修（功能层面：无裸键名残留，仅注释命中）
grep -rn "top_final" app/ | grep -v "^.*#"              # 期望无输出
grep -n "top_score" app/agent.py app/scoring.py        # 期望两侧键名一致

# ③ P1 端到端（mock 先跑通，再验 live 是否真的吐围栏块）
.venv/bin/python scripts/smoke_cli.py "夫妻共同债务怎么认定？"   # 期望 [mode] LIVE 且 [declared] ids=[...] status=answered
.venv/bin/python scripts/smoke_cli.py "醉驾判几年"              # 期望 [refused] True 且 [declared] ids=[] status=abstained
# 看 [answer] 段落：不得出现 ```citations 或裸 {"cited_ids": ...}

# ④ 回归：留出集 recall@5 不得因本次改动变化（排序未动，应仍为 0.2778）
.venv/bin/python scripts/qa_holdout.py
```

---

## 3. 风险与未验证项（必读）

| # | 状态 | 说明 |
|---|---|---|
| V-1 | `[未验证]` **测试从未执行** | 新增 11 项测试与既有 112/126 项基线均未跑；实现缺陷可能直接暴露在 ① 步 |
| V-2 | `[未验证]` **live 模型是否真吐围栏块** | 这是 P1 成败的**唯一真正未知量**：若 `deepseek-flash` 不遵从格式 → `declared_ids=None` → 行为**静默等价于改动前**（不崩、但 P1 白做）。需 ③ 步实测。约束手段仅靠 prompt，无 JSON mode/function-call 强约束 |
| V-3 | `[未验证]` **G-04 新增路径可能提高误拒率** | 若模型声明了工具确实没返回、但在正文里未出现的条号，现在会判 G-04 → 走一次重写 → 仍失败则拒答。域内误拒风险需留出集/反向集复跑确认（④） |
| V-4 | `[未验证]` **Answer 契约新增 2 字段** | `declared_ids` / `declared_status` 进入 `run_turn` 返回 dict；`ui.py` 未遍历未知键（已 grep 确认无 `answer[...]` 全量渲染），但外部消费者若做严格 schema 校验会受影响 |
| V-5 | `[已知限制]` **P0 修复不改变排序质量** | recall@5 仍为 0.2778（R-08 未解决）。P0/P1 修的是"判定口径正确"与"反幻觉可机器判定"，**不抬指标** |
| V-6 | `[已知限制]` **`status` 字段仅记账** | prompt 写了"缺块视为格式不合规"，但代码**不强制**（缺块只是回到旧路径）。这是刻意的：新增硬门禁需统计功效，n=9 时不可设（DEC-10） |

---

## 4. 回滚

改动集中于 6 个文件（`app/agent.py`、`app/grounding.py`、`scripts/smoke_cli.py`、`tests/test_declared_citations.py`（新增）、`ARCHITECTURE.md` ADR-13、本文件）。P0 与 P1 可独立回滚：

- **只回滚 P1**：`_build_citations` 第三参数与 `parse_declared_citations` 调用返回 `None` 即可（或在 `run_turn` 里跳过解析），`grounding.validate` 的 `declared_ids` 默认 `None` 天然关闭。
- **回滚 P0 不可取**（原代码为真缺陷）。

---

## 5. 下一步

1. 跑 §2 的 ①②③④，把输出贴回；任一步 FAIL 即按行号定位（预计最小修复面：解析器正则、prompt 措辞、G-04 去重条件）。
2. ④ 若 recall 变化或误拒上升 → 说明 G-04 声明通道过严，改为"仅越界条号判违规、未检索但范围内的条号只告警不拒绝"。
3. 验证通过后由 TPM 在 `PROGRESS.md` 入账（建议编号 **W-08 / D-19**，并更新 `I-03` 相邻的文档口径），本轮 Hub 未代写。
