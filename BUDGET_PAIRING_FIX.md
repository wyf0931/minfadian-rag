# BUDGET_PAIRING_FIX — `_enforce_budget` 裁断 assistant↔tool 配对导致 live HTTP 400 静默降级

状态：已修复（单点小修）｜日期：2026-12-26｜范围：`app/agent.py`（`_enforce_budget` + 2 个私有辅助函数）、`tests/test_regressions.py`（新增 5 条）

## 1. 缺陷一句话

预算裁剪以「整条消息」为粒度从尾部保留，会**只裁掉 assistant(tool_calls) 而留下它的 tool 响应**，导致发给 DeepSeek 的消息序列出现孤儿 `tool` 消息；上游回 `HTTP 400 Messages with role 'tool' must be a response to a preceding message with 'tool_calls'`，`_classify_error` 判 `BAD_REQUEST`（不重试）→ `_degraded_answer` 直出检索结果 → 用户拿到裸条文而非模型回答。

## 2. 根因

- 位置：`app/agent.py:222-252`（修复前 169-197）`_enforce_budget()`，调用点 `app/agent.py:441`（每轮 step 前，修复前 386）。
- 机制：`for m in reversed(messages[1:])` 逐条逼近预算，装不下即 `break`；该函数只做 **token 记账**，不含任何**消息协议约束**。assistant(`tool_calls`) 与其后紧邻的 `tool` 响应在协议上是不可分割单元，裁剪按「条」切就会切在配对中间。
- 复现（与上游 live 日志同形）：旧实现对 `[system, a(a), t(a), b(b), t(b)]`（总 87 token）取预算 66 → 输出 roles `['system','tool','assistant','tool']`、孤儿 id `['a']`；这正是 `P0P1_VERIFY.md §3.3` 记录的 `orphan tool msg idx=[1] roles=['system','tool','assistant','tool','tool']`。
- 放大条件：多步检索轮次（本轮工具结果累积）越过 `max_input_tokens` 时才会触发，故表现为「约半数多步请求静默降级」。

## 3. 修复方案（最小 diff）

在 `_enforce_budget` 返回前做一次**配对修复**，不改裁剪策略、不改预算口径、不改消息内容：

1. `_tool_call_ids(msg)`（`app/agent.py:169`）：取 assistant 消息声明的 `tool_call_id` 集合。
2. `_repair_tool_pairing(messages)`（`app/agent.py:179-220`）：单次前向扫描，以「assistant(tool_calls) + 其后连续 tool 响应」为一组：
   - 组内有至少一条 `tool_call_id` 命中的响应 → 保留 assistant + 命中的响应（**部分响应 = 合法前缀**，满足要求 3）；
   - 组内无任何命中响应 → assistant 与响应一并丢弃（防反向孤立）；
   - 单独出现的 `tool` 消息（无前序声明）→ 丢弃（**这正是 400 的直接成因**）；
   - `messages[0]`（system）始终原样置首。
3. `_enforce_budget`（`app/agent.py:252`）：`return _repair_tool_pairing([head] + list(reversed(kept)))`。

保持不变的行为：
- **无损路径**：`total <= max_tokens` / `max_tokens <= 0` 时仍 `return messages`（原对象，内容零改动）；
- `trace.truncated = True` 仍只在真正裁剪时置位；
- 单条超限的内容截断兜底（`allowed_tokens` 分支）原样保留；
- 裁剪仍「保留 system + 最近消息」，`run_turn` 控制流、`scoring/retrieval/grounding`、prompt 文案、API/Answer 契约均未改；无新依赖。

## 4. 新增回归测试（`tests/test_regressions.py:538-631`，既有用例零改动）

| 用例 | 断言要点 |
| --- | --- |
| `test_qd08_budget_pairing_no_orphan_tool_after_truncation`（T1） | 预算 66 < 87 触发裁剪；`out[0]` 为 system；`_orphan_tool_ids(out) == []`；roles 恰为 `['system','assistant','tool']` 且配对 id 为 `b` |
| `test_qd08_budget_pairing_lossless_when_under_budget`（T2） | 预算 10000 → `out == messages` 逐位等值、`trace.truncated is False` |
| `test_qd08_budget_pairing_extreme_budget_keeps_system_only`（T3） | 预算 3（仅够 system）→ roles `['system']`、`truncated is True`、不抛异常、无孤儿 |
| `test_qd08_pairing_repair_partial_replies_keep_legal_prefix`（T4） | 2 个 tool_calls 只 1 条响应 → 序列原样保留（合法前缀） |
| `test_qd08_pairing_repair_drops_orphan_and_unanswered`（T5） | 直接喂上游真实故障序列 `system,tool,assistant,tool,user,assistant(无响应)` → 输出 `system,assistant,tool,user` |

修复前失效证据（用旧实现复跑 T1 同一断言）：`OLD roles = ['system','tool','assistant','tool'] orphans = ['a']` → T1 会失败；修复后通过。

## 5. 自验命令与真实输出

| 命令 | 结果 |
| --- | --- |
| `.venv/bin/python -m pytest` | `exit=0`；**143 passed, 1 xfailed in 79.24s**（基线 139 collected / 138 passed / 1 xfailed → +5 新用例，无既有用例翻转） |
| `.venv/bin/python -m ruff check app scripts tests` | `All checks passed!` |
| `.venv/bin/python scripts/smoke_cli.py "被人发朋友圈造谣"` | `[mode] LIVE`、**4 步工具链路全 200**、无 `[error]`、无降级标记（正文非裸检索 JSON）；首次跑 `refused=True` 且原因文案为「生成内容未通过引用/条号校验」（grounding 门禁，非 400 降级）；复核单跑 `truncated=True steps=4 refused=False error=None declared_status=answered ids=[995,996,1179,1182,1183]` → 裁剪确实发生且请求成功，回答为模型撰写 |
| `.venv/bin/python scripts/smoke_cli.py "夫妻共同债务怎么认定？"` | `[mode] LIVE`；`[refused] False [steps] 2 [citations] 4`；`[declared] ids=[1064, 1060, 1065, 1089] status=answered`；`[answer]` 为结构化法条分析（无裸 JSON），P1 未回归 |
| `.venv/bin/python scripts/qa_holdout.py` | `hit_at_5 = 0.3333`、`recall_at_5 = 0.2778`、`mrr = 0.2037`、`n_false_refusal = 0`（误拒 0/9）、`out_of_scope_refusal_rate = 1.0` → **排序与门禁口径与基线完全一致**（脚本自身 `判定: FAIL` 属既有 recall 门禁未达标，非本次变更引起；`miss_at_5` 与基线同集） |

探针证据（`.qa_tmp/probe_gq006_roles.log`，monkeypatch 记录每步 `_enforce_budget` 前后 roles）：

```
call2 truncated=True pre=['system','user','assistant','tool','tool'] -> post=['system','user','assistant','tool','tool']
call3 truncated=True pre=['system','user','assistant','tool','tool','assistant','tool','tool'] -> post=['system','assistant','tool','tool']
```

即修复后裁剪点落在**组合法边界**（不再产出孤儿），且该轮 `refused=False steps=4`。

## 6. 仍未知 / 后续建议（本次未改，遵守约束）

1. **裁剪可能丢掉当前轮 `user` 提问**（见上 probe call3：`user` 被裁掉，模型只看到 system + 工具结果）。live 证据：`qa_holdout` 的 `gq-006「物业把我车划了不赔」` 模型回「抱歉，我这次没有收到您的具体问题内容」，`refused=False`。这是**独立缺陷**（协议合法但语义退化），修复需在 `_enforce_budget` 里 pin 住最后一条 `user` 消息 —— 会改变裁剪语义与 live 答案分布，超出本次「只修配对」的范围，建议单独立项。
2. **I-07 的 2×400 是否被本次解释** → **不能断言 yes**。已证：`orphan tool` 是当前代码中唯一**可稳定复现**的 400 生成机制，与 I-07 现象（`live_ui.log.prev.155402` 行 10/11、18/19 时段：200,200 后紧跟 2×400）**同类**；但 I-07 的响应 body 从未被捕获（当时无 body 日志），且两次 400 同秒连发与「单轮一次降级即 break」不完全吻合（可能是两轮对话或两个并发会话）。**判断：同机制、高度可疑，证据不足未闭环** → 建议把 4xx 的 response body 落日志（脱敏）后复核。
3. `_repair_tool_pairing` 仅在裁剪路径执行；若未来有调用方传入本就畸形的序列，无损路径会原样透传（按「无损路径不得改内容」的约束刻意如此）。
4. 修复未覆盖「工具调用组超过预算本身」的情形（单组过大时整组被裁 → 只留 system），行为与修复前一致，未新增回归。
