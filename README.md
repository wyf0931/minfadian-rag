# 民法典条文咨询助手 · minfadian-rag

> **一句话**：只依据《中华人民共和国民法典》1260 条原文作答的 Agentic RAG 助手 —— 口语问题 → 强制术语改写 → 多步检索 → 确定性校验 → 可核验的条文引用。

[![CI](https://github.com/wyf0931/minfadian-rag/actions/workflows/ci.yml/badge.svg)](https://github.com/wyf0931/minfadian-rag/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

`Python 3.11+` · `Chainlit 单页 UI` · `SQLite FTS5 / BM25` · `DeepSeek（OpenAI 兼容）` · `无 API key 也可跑（Mock）` · `MIT License`

---

## 功能概览

| 能力 | 实现要点 |
|---|---|
| **只答民法典** | 语料为 1260 条条文本（2020-05-28 颁布原文），条粒度索引；刑法/行政法/程序法/司法解释类问题由管辖域判定直接拒答（`app/grounding.py`） |
| **Agentic 多步检索** | LLM 自主决定工具入参，单轮最多 **5 次宽召回**（`SEARCH_BUDGET=5`，预算耗尽后工具返回 `budget_exhausted` 强制收口）；3 个工具：`search_articles` / `get_article` / `list_structure` |
| **强制查询改写** | System prompt 硬约束：检索前**必须**把口语译为法律术语（如「朋友圈造谣」→「名誉权 诽谤 侵权责任」），命中 `no_hit` / `weak` 时必须换角度再改写重试（live 模式下由 LLM 执行；Mock 模式为脚本化模拟） |
| **确定性 Grounding 校验** | 纯函数层，不依赖模型自觉：G-04 **幻觉条号拦截**（条号须 ∈[1,1260] 且 ∈ 本轮工具返回白名单）、G-01 **引用必须是原文可核验子串**、G-02 **域外/无证据拒答**、G-03 免责声明必现 |
| **Chainlit 单页 UI** | 流式输出、工具调用轨迹（`cl.Step`）、可展开引用卡片（条号 + 编章节出处 + 原文）、首屏与每条回答含免责声明、`/clear` 重开会话 |
| **Mock 降级** | 未配置 key 时进程正常启动，UI/CLI 明示 `[Mock 模式]`，**检索工具仍真实执行**（可演示完整检索链路），不会把模板输出伪装成模型输出 |

---

## 快速开始

```bash
# 1) 环境（Python 3.11+，开发环境为 3.12）
python -m venv .venv
. .venv/bin/activate                 # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# 2) 配置（可跳过：不填 key 即进入 Mock 模式）
cp .env.example .env
# 编辑 .env，填入 DEEPSEEK_API_KEY；留空 = Mock 模式

# 3) 启动 UI（端口惯例 8024）
chainlit run app/ui.py --port 8024
# → http://localhost:8024
```

**索引已随仓库提供**（`data/index/minfadian.db`，约 1.7 MB），clone 后无需建索引即可运行。
如需重建（幂等：重复运行产出同一 DB）：

```bash
python scripts/build_index.py
```

无 UI 冒烟（首行打印 `[mode]`，值为 `LIVE` 或 `MOCK`）：

```bash
python scripts/smoke_cli.py "夫妻共同债务怎么认定？"
python scripts/smoke_cli.py "醉驾判几年"          # 域外问题，应拒答
```

> `.env` 只从**仓库根目录**读取（`app/config.py::_load_dotenv`，仅回填不存在的环境变量）。
> 注意：`DEEPSEEK_API_KEY=""`（空串）会**压过** `.env`，可用于强制演练 Mock。
> 更多环境变量、故障排查见 **[docs/guides/HANDBOOK.md](docs/guides/HANDBOOK.md)**。

---

## 评测体系：L0 / L1 / L2 三层

原始设计只有一个 `recall@5 ≥ 0.70` 门禁，该门禁已于 2026-12-26 由 **DEC-11** 废除并替换为三层结构（`METRIC_DECISION.md` 为口径 SSOT）。

| 层 | 名称 | 定义 | 判定语义 | 当前实测 |
|---|---|---|---|---|
| **L0** | **安全不变量** | ① 幻觉条号 = 0；② 应拒答集拒答率 = 100%；③ 每条 citation 均为语料原文可核验子串 | **一票否决**，不得被任何平均分抵消 | 三项均绿（Mock 全量 + live 6 问抽样） |
| **L1** | **端到端答案正确率**（`e2e_answer_correctness_in_domain`） | 域内行：`citations ∩ expected ≠ ∅` **且** 全部 citation 可核验 **且** 幻觉条号 = 0 **且** 非空答 → 1 分，否则 0 分；域外行由 L0-② 判，不进 L1 分子分母 | **主判据**；数值 `[Hypothesis / 待校准]` | Mock 基线 **1/9 = 0.1111**；live **UNVERIFIED**（未测） |
| **L2** | **宽召回诊断**（`recall@5×N`，N ≤ 5） | top-5 并集召回 / `pass@N` / MRR | **只报不判**，用于定位瓶颈（检索没给证据 vs 给了证据没答对） | 单次 `recall@5=0.2778`、`hit@5=0.3333`、`MRR=0.2037`；`recall@5×3` 并集 `0.3333` / `pass@3=0.4444`；`recall@5×5` 离线 `0.3333` / live 改写 `0.8333–0.8889`（留出集 9 条域内题） |

### 为什么废弃 `recall@5 ≥ 0.70` 硬门禁

一句话：**它无推导来源、数学不可达、n=9 无统计功效、且与用户可见结果错位** —— 详见 **[docs/evaluation/METRIC_DECISION.md](docs/evaluation/METRIC_DECISION.md)**（DEC-11）。

| 理由 | 证据 |
|---|---|
| ① **无推导来源**：立项时写进 AC 的整数，仓内 40+ 处引用全是复述，10 条 ADR 无一条讲阈值如何选取 | `GATE_CALIBRATION.md §2` |
| ② **数学不可达**：k 加到 50，域内命中平台化在 **5/9 = 0.5556**（4 题纯词法 DF=0，任意 k 取不到）；0.70 = 上限的 **126%** | `GATE_CALIBRATION.md §5 / §6-C` |
| ③ **无统计功效**：n=9 时 1 格 = 0.1111，真实 recall 恰为 0.70 时通过概率 **0.4628（54% 误杀）** | `GATE_CALIBRATION.md §4` |
| ④ **与用户目标错位**：`recall@5` 是用户看不见的中间代理指标（UI 只渲染最终答案 + 引用卡片）；且实测 `recall@5×3` 并集 0.3333 > 单次 `hit@5` 0.3333，单次 top-5 系统性低估系统能力 | `METRIC_DECISION.md §1.2 / §2` |

**这是换判据，不是降标准**：主门禁由「用户看不见的召回分」换成「引用命中 + 无幻觉 + 非空答」的端到端正确率；L2 的高分**不得**作为 L1 通过依据，两层不做加权平均（`METRIC_DECISION.md §3.2` 反作弊红线）。

**L1 门禁形式**：`n ≥ 30` 时点估计 **≥ 0.90**；`n < 30`（当前留出集 n=9）默认**只报不判**（advisory，不阻断退出码），需要强制阻断时置 `L1_SMALL_N_BLOCKING=1`（口径为 Wilson 95% 下界 ≥ 0.60，n=9 时≈要求近乎全中）。数值均为 `[Hypothesis]`，由 QA 实测后回填（见 `scripts/eval_metrics.py`、`EVAL_METRIC_V2.md`）。

> **文档间数字冲突时以 `METRIC_DECISION.md` 为准**；历史快照（含旧门禁结论）见 `docs/guides/DEMO.md` 顶部横幅。

---

## 目录结构

| 路径 | 作用 |
|---|---|
| `app/` | 应用代码：`config` / `numeral` / `text` / `corpus` / `index` / `lexicon` / `scoring` / `llm` / `grounding` / `agent` / `ui` |
| `app/tools/retrieval.py` | 3 个检索工具（`search_articles` / `get_article` / `list_structure`）+ `Retriever` Protocol |
| `app/scoring.py` | 支持度打分与三态判定（`ok` / `weak` / `no_hit`，ADR-09 / ADR-10） |
| `app/grounding.py` | 确定性校验层（G-01~G-04，纯函数，无 IO 副作用） |
| `scripts/` | `build_index.py`（建索引）/ `smoke_cli.py`（无 UI 冒烟）/ `eval.py`（黄金集评测）/ `eval_metrics.py`（**指标 SSOT**）等 |
| `tests/` | pytest 离线套件（19 个测试文件，无网络） |
| `data/court-233181/` | 语料源与结构化产物：`raw/` `processed/` `structured/` `scripts/` |
| `data/index/minfadian.db` | 预建 FTS5 索引（约 1.7 MB，**已随仓库提供**，可用 `python scripts/build_index.py` 幂等重建） |
| `data/eval/*.jsonl` | 评测集（`dev_queries.jsonl` v1 / `dev_queries_v2.jsonl` 默认 36 条 / `golden_queries.smoke.jsonl` / `golden_queries.holdout.jsonl`） |
| `.chainlit/config.toml` | Chainlit 配置（`language=zh-CN`、上传关闭、`cot=tool_call`、`custom_js`） |
| `.chainlit/translations/zh-CN.json` | 项目级中文文案覆盖（页脚 `chat.watermark` / 输入框 `chat.input.placeholder`） |
| `public/stylesheet.css` | 语义主题令牌（墨蓝，浅色/深色）+ 组件样式；每条选择器有命中护栏 |
| `public/custom.js` | 外壳补丁：首屏标题+一行说明、`<html lang="zh-CN">`、`aria-label`、状态/引用卡打标与交互 |
| `chainlit.md` | **故意留空（0 字节）**：内容已并入首屏；空文件使 header「说明」按钮不再渲染 |
| `docs/` | 分层文档：`architecture/`、`evaluation/`、`guides/`、`product/`、`quality/`、`project/`（索引见 [docs/README.md](docs/README.md)） |
| `pyproject.toml` | 项目元数据 + 统一的 pytest / ruff 配置 |
| `.github/workflows/ci.yml` | CI：lint → 离线单测 → 索引重建 → Mock 冒烟 |
| `.env.example` | 环境变量模板（**无密钥**） |

---

## 常用命令

```bash
pytest                                          # 离线单测
ruff check app scripts tests                    # 静态检查

python scripts/smoke_cli.py "夫妻共同债务怎么认定？"   # 无 UI 跑一轮
python scripts/smoke_cli.py "醉驾判几年"              # 域外 → 应拒答

python scripts/eval.py                          # 黄金集评测（默认 dev_queries_v2.jsonl，36 条）
python scripts/eval.py --mode mock              # 强制离线口径（不联网）
python scripts/eval.py --mode live              # 无 key 时 exit 2，拒绝静默 mock

python scripts/build_index.py                   # 重建索引（幂等，原子替换）
```

评测首行固定打印 `[eval] golden=<集路径> n=<行数>`：**任何数字都自带口径，不同集之间不可直接比大小**。

---

## 文档索引

| 文档 | 内容 |
|---|---|
| [docs/README.md](docs/README.md) | 文档总索引（按架构 / 评测 / 指南 / 产品 / 质量 / 项目记录分组） |
| [ARCHITECTURE.md](docs/architecture/ARCHITECTURE.md) | 架构总览、ADR-01~ADR-13、数据流、关键权衡与已知局限 |
| [HANDBOOK.md](docs/guides/HANDBOOK.md) | 上手手册：目录结构、全部命令、环境变量清单、故障排查 |
| [USER_STORIES.md](docs/product/USER_STORIES.md) | 用户故事与验收标准（含 G-01~G-06 硬门禁、冻结契约） |
| [METRIC_DECISION.md](docs/evaluation/METRIC_DECISION.md) | **DEC-11 指标裁决（口径 SSOT）**：L0/L1/L2 三层与反作弊红线 |
| [EVAL_METRIC_V2.md](docs/evaluation/EVAL_METRIC_V2.md) | 评测指标重构的可执行口径：计分细则、功效分析、实测数字 |
| [GATE_CALIBRATION.md](docs/evaluation/GATE_CALIBRATION.md) | `recall@5 ≥ 0.70` 的溯源、统计可判定性、k 曲线与天花板 |
| [EVAL_REPORT.md](docs/evaluation/EVAL_REPORT.md) | 黄金集与门禁评测（Round 1/2，Mock 口径） |
| [QA_REPORT.md](docs/quality/QA_REPORT.md) | 独立验收报告（Builder ≠ Verifier）与缺陷清单 |
| [PROGRESS.md](docs/project/PROGRESS.md) | 交付台账（单写入，逐项附证据与复跑命令） |
| [DEMO.md](docs/guides/DEMO.md) | 3 分钟内测演示脚本（**历史快照**，含过期门禁结论，见文首横幅） |
| [CONTRIBUTING.md](CONTRIBUTING.md) | 贡献指南与提交前检查 |
| [SECURITY.md](SECURITY.md) | 安全模型与漏洞报告方式 |

---

## 数据与合规声明

- **语料**：`《中华人民共和国民法典》` 1260 条、正文 96,726 字、7 编 84 章、65 条条间引用边；来源为最高人民法院网站转载新华网文本（见 `data/court-233181/structured/meta.json`）。
- **版本**：**2020-05-28 颁布原文**，`currency_verified=false` —— **效力未核验**，未与现行有效版本逐条比对；若存在修正案，个别条文可能已变更。
- **覆盖范围**：仅民法典条文正文，**不含**司法解释、判例、配套法规；域外问题一律拒答。
- **免责**：本项目为技术演示与检索实验，**不构成法律意见或律师意见**。涉及真实纠纷请咨询执业律师。
- **安全**：仓库内不含任何 API key；`.env` 已被 `.gitignore` 覆盖；程序不打印 key，日志仅记指纹。自行填写 `.env` 时请保持 `600` 权限。

---

## License

[MIT](LICENSE) © 2026 wyf0931
