# QA_SMOKE_R4 — 三项新需求独立 Smoke 核验

- **mode**: `smoke`（离线，无浏览器；总耗时 ≈ 3s：pytest 2.3s + 断言脚本 1.1s + CLI 1.1s）
- **核验对象**: commit `cfe4015` feat(ui): 运行时配置 + 引用小卡片 + 内部质检分
- **执行人**: QA & Eval Engineer（独立核验，Builder ≠ Verifier；未修改 `app/` 源码，临时脚本仅在 `.qa_tmp/`）
- **时间**: 2026-12-27
- **Verdict**: **PASS（3/3 需求离线可验部分全绿）**，浏览器交互项 `UNVERIFIED`

## 1. 结论表

| 需求 | 结论 | 一句证据 |
|---|---|---|
| 需求1 右上角 Settings（Provider/Key/上下文长度/max token，UI > env） | **PASS**（离线可验部分） | 落盘 `0o600`/目录 `0o700`/无残留 tmp；UI 值覆盖 env；`mask_config` 仅 `len=23 tail ****`；非法值给可读 errors/warnings |
| 需求2 召回法条底部横向小卡片（hover/点击详情、可回溯） | **PASS**（渲染层静态 + 纯函数） / 视觉 `UNVERIFIED` | 0/1/3 条 → 0/1/3 卡片；无 score 显示「召回 #1」不编造；有 score 显示「支持度 0.42」；正文含 `articles.jsonl#1064 · 召回排名 1 · trace: trace-3`；CSS 6 项规则齐备 |
| 需求3 底部内部质检置信度 | **PASS** | 手算 82 == `estimate` 82；拒答 25/25、weak·no_hit 60/60 封顶；档位边界 39/40/69/70 全对；answer 双字段并存；脚注缺失返回 `""` |
| 门禁未被触碰 | **PASS** | `git diff cfe4015^ cfe4015 -- app/config.py app/agent.py app/grounding.py app/scoring.py`：仅新增 `max_tokens`/`temperature` 与 citations 写法，**无任何阈值数字变更** |

回归基线未退化：`pytest -q -k "settings or present or confidence or citation or ui"` → **85 passed, 1 xfailed**（2.3s）；`ruff check app` → **All checks passed!**

## 2. 可复跑命令 + 关键输出摘录

### 2.0 回归子集 + 静态检查
```bash
.venv/bin/python -m pytest -q -k "settings or present or confidence or citation or ui" > .qa_tmp/pytest-k.log 2>&1
tail -3 .qa_tmp/pytest-k.log          # EXIT=0
# 85 passed, 1 xfailed in ~2.3s
.venv/bin/ruff check app               # All checks passed!
```

### 2.1 需求 1
```bash
.venv/bin/python .qa_tmp/qa_smoke_r4.py   # 27 项断言，EXIT=0
grep -n "chat_settings_location\|default_chat_settings_open" -A2 .chainlit/config.toml
```
关键输出：
```
[PASS] R1.1a 越界值给可读提示（不崩）
  warns=['max_input_tokens 已夹取到 32000（合法区间 2000–32000）', 'temperature 已夹取到 1.0（合法区间 0.0–1.0）']
  errors=['extra_json 不是合法 JSON（必须是 JSON 对象，如 {"top_p": 0.9}）']
[PASS] R1.1b extra_json 非标量 → 报错且剔除   errors=['...非法键：nested'] extra={'top_p': 0.9}
[PASS] R1.1c base_url 协议/非数字 max_tokens → 报错（2 条）
[PASS] R1.2a 落盘成功 + 文件 0600 + 目录 0700 + 无残留 tmp   file=0o600 dir=0o700 tmp_left=[]
[PASS] R1.2b 合并写保留既有字段
[PASS] R1.3a UI 配置覆盖 env（api_key/model 均为 UI 值，原 cfg 不变）
[PASS] R1.3b settings=None 时从磁盘读取并生效   model=deepseek-chat max_tokens=512
[PASS] R1.4 mask_config 不含完整 key（仅 len=N tail ****）
[PASS] R1.4b 空 key 显示（未设置）
[PASS] R1.5 .omatelier/ 已 gitignore
```
`.chainlit/config.toml:132 chat_settings_location = "sidebar"`、`:135 default_chat_settings_open = false`（Chainlit 语义：`sidebar` = header 右上角 settings 图标 + 侧边面板）。
凭据不落日志：`.omatelier/` 在 `.gitignore`（第 "团队内部过程产物" 段）；`grep -rn "sk-\|api_key=" .qa_tmp/*.log` 无命中；`.omatelier/` 下仅有 chainlit 自身 `project-usage.json`，**无 `ui_settings.json` 落盘**（测试全程用临时目录）。

### 2.2 需求 2
```bash
.venv/bin/python .qa_tmp/qa_smoke_r4.py
grep -n "display=\"inline\"\|citation_cards(\|confidence_footer(" app/ui.py
grep -n "flex-wrap\|max-width\|hover\|focus-within\|@supports not selector(:has(\*))\|max-width: 640px" public/stylesheet.css
```
关键输出：
```
[PASS] R2.1 0/1/3 条 → 卡片条数一致  lens=0,1,3
[PASS] R2.2 无 score → 「召回 #1」且不出现「支持度」  name=第1064条 · 召回 #1
[PASS] R2.3 有 score → 卡片名含「支持度」  name=第1064条 · 支持度 0.42
[PASS] R2.4 正文可回溯  '夫妻双方共同签名\n\n---\n来源: articles.jsonl#1064 · 检索支持度 0.42 · 召回排名 1 · trace: trace-3'
[PASS] R2.5 非 dict / 超 max_cards 输入不崩
[PASS] R2.6 ui.py: cl.Text(display="inline") + citation_cards + confidence_footer
[PASS] R2.7 CSS: {flex-wrap:True, 单卡max-width:True, hover:True, focus-within:True, 移动端单列:True, 无:has兜底:True}
```

### 2.3 需求 3
```
[PASS] R3.1 公式可复算  expect=82 got=82 band=high  （top=0.075, cov=0.5 → evidence=0.8*0.5+0.2*0.5=0.5）
[PASS] R3.2 拒答分数上限 ≤25   score=25 band=low（即便 direct_hit+全覆盖+引用全可核验）
[PASS] R3.3 weak/no_hit 上限 ≤60 且非 high   weak=60/medium no_hit=60/medium
[PASS] R3.4 档位阈值 高≥70/中40–69/低<40   边界 39/40/69/70/100 全对
[PASS] R3.5 作答无引用 → verifiability=0 且不进 high 档  score=45 band=medium
[PASS] R3.6 answer 同时含 confidence + qa_confidence   confidence=high qa.score=95 band=high mode=mock
[PASS] R3.6b calibrated=False；refused/citations 语义未改
[PASS] R3.6c 域外问题真实链路拒答且 qa ≤25   refused=True score=20 band=low
[PASS] R3.7 confidence_footer(None/{}/缺 score) → 空串
[PASS] R3.8 脚注含分数 + 诚实标注（非校准概率 / calibrated=False）
```
（R3.6 系列用 `dataclasses.replace(get_config(), api_key="")` **强制 mock**，离线；另跑 `DEEPSEEK_API_KEY= .venv/bin/python scripts/smoke_cli.py "夫妻共同债务怎么认定？"` → `[mode] MOCK`、`[refused] False [steps] 2 [citations] 1`，EXIT=0，1.1s。）

门禁未改：
```bash
git diff cfe4015^ cfe4015 -- app/config.py app/agent.py app/grounding.py app/scoring.py | grep -E "^[-+]" | grep -E "[0-9]"
# 仅：+ max_tokens / + temperature=0.2 / + MAX_TOKENS·TEMPERATURE 环境变量默认值
git diff cfe4015^ cfe4015 -- app/agent.py | grep "^-"   # 仅 import 行与 citations 表达式重构
```

## 3. 缺陷 / 风险清单

| # | 级别 | 描述 | 最小复现 |
|---|---|---|---|
| O-1 | **P2（流程风险）** | `scripts/smoke_cli.py` 的「无 key → Mock」假设在本机不成立：仓库存在真实 `.env`（`DEEPSEEK_API_KEY`），`get_config()` 直接进 `live` 模式。QA 首轮断言脚本因此**真实发起过 1 次 API 调用**（已改用强制 mock 复跑，结论不变）。建议 smoke 脚本提供 `--mock`/`QA_MODE=mock`，或 QA 一律 `api_key=""`。 | `.venv/bin/python -c "from app.config import get_config;print(get_config().mode)"` → `live` |
| O-2 | **P2（指标语义，非门禁）** | `estimate()` 中「作答 + 无引用 + 未标 weak/refused」时 `status=1.0`，得 45 分（medium）。当前真实链路未观察到该组合（grounding 会拒答，mock 实测 refused=True/score=20），但若未来新增绕过 grounding 的作答路径，会出现「零引用却显示中档」。建议：无引用且非拒答时 status 上限 0.4，或补 1 条断言。 | `estimate(top_score=0.0)["score"]` → `45` |
| O-3 | P3（提示） | `.omatelier/project-usage.json`（chainlit 自产）权限 0644；与 settings 的 0600 无关，且不含密钥。仅记录。 | `ls -l .omatelier/` |

未发现 P0/P1 缺陷；无密钥泄漏、无越权路径。

## 4. 未验证条件（UNVERIFIED，需人工浏览器点一遍）

1. **设置面板位置与交互**：`chat_settings_location="sidebar"` 在 Chainlit 前端是否呈现为右上角 ⚙️、面板字段（Provider/API Key/上下文长度/max token）可提交、回执脱敏文案实际显示 —— 仅验证了配置键与 `on_settings_update` 代码路径。
2. **卡片视觉**：hover 抬升 / 点击展开全文 / 键盘 focus-within / 移动端单列；`:has()` 依赖的 DOM 结构（`.inline-text` 是否为卡片祖先的直接子项）需真实渲染确认，CSS 仅做了静态规则检查（沙箱 Chrome 无法创建 ProcessSingleton，未尝试 Playwright）。
3. **真实 key 的 UI 优先级实机验证**：本次为「造 env 值 + UI 值」的单元级断言（UI 胜出），未在真实 Chainlit 会话中填 key 后调用上游确认。
4. **`llm.py` live 行为**（max_tokens 仅在 >0 时发送、上游不认 extra 时去 extra 重试 1 次）未在本次 Smoke 打真实上游；仅由既有 `tests/test_llm_errors.py` 覆盖。
5. 全量 `pytest -q`（154 passed 基线）未重跑 —— 按 Smoke 纪律只跑受影响子集。

## 5. 附：产物

- `.qa_tmp/qa_smoke_r4.py`（27 项断言脚本）、`.qa_tmp/smoke_r4.log`、`.qa_tmp/pytest-k.log`、`.qa_tmp/smoke_cli.log`（均已被 `.gitignore` 的 `.qa_tmp/` 忽略）
- 未修改 `app/`、未修改 `PROGRESS.md`（PM 单写入）。
