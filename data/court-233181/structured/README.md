# 民法典结构化数据集（RAG 语料层）

由 `../processed/中华人民共和国民法典.md` 机械转换而来，**不改写任何条文文字**，只做切分、编号与关系抽取。

- 生成：`python3 scripts/build_structured.py`
- 校验：`python3 scripts/verify_structured.py`（独立复核，不依赖生成脚本的解析结果）

## 文件

| 文件 | 条数 | 说明 |
|---|---|---|
| `articles.jsonl` | 1260 | 条级主表：层级路径 + 款/项结构 + 行内引用 + 溯源字段 |
| `chunks_article.jsonl` | 1260 | 检索块（粒度=条），`embed_text` 已带层级上下文前缀 |
| `chunks_kuan.jsonl` | 888 | 检索块（粒度=款），仅 396 条多款条拆分 |
| `refs.jsonl` | 65 | 交叉引用边（展开引用区间后的逐目标边） |
| `catalog.json` | 7 编 / 8 分编 / 84 章 / 37 节 | 层级目录树，每节点带条号区间 |
| `meta.json` | — | 版本效力声明、结构统计、校验摘要、切块规则 |
| `REPORT.md` | — | 人读覆盖报告 |

## articles.jsonl 字段

```jsonc
{
  "article_id": "mf-0510",              // 稳定主键，4 位补零
  "article_no": 510,
  "article_label": "第五百一十条",        // 与法条原文一致的称谓
  "law": "中华人民共和国民法典",
  "part_no": 3, "part_title": "合同",     // 编（附则为 null）
  "fenbian_no": 1, "fenbian_title": "通则",
  "chapter_no": 4, "chapter_title": "合同的履行",
  "section_no": null, "section_title": null,
  "path": ["第3编", "合同", "第1分编", "通则", "第4章", "合同的履行"],
  "context_header": "第3编　合同 > 第1分编　通则 > 第4章　合同的履行",
  "kuan_count": 1,
  "kuan": [{"kuan_no": 1, "text": "…", "items": []}],   // 款；items 为项（以「（一）」原文开头）
  "text": "…",                          // 款与项按原文顺序拼接，逐字等于源 md
  "char_count": 74,
  "refs": [{"raw": "本法第二百四十三条", "scope": "本法", "targets": [243],
            "kuan": null, "xiang": null, "offset": 41, "resolved": true}],
  "ref_count": 0,
  "source": {"url": "…", "collected_at": "…", "content_sha256_16": "…"}
}
```

要点：
- `items` 保留「（一）」前缀原文，项的序号需从文本前缀解析，未额外编号（避免与原文称谓不一致）。
- `refs[].targets` 为展开后的条号数组（区间如「第582条至第584条」展开为 3 项）；`scope=本法` 含并列引用继承（「依据本法第243条、第245条」两条均为本法）。
- `scope=structural` 的引用指向编/章/节而非条，落在 `part/chapter/section` 字段，不产生边。

## 切块规则（重要）

- **primary = 条**：1 条 1 块，最长 392 字、中位 63 字，单次嵌入不截断。
- **secondary = 款**：仅 396 条多款条拆分，共 888 块。
- ⚠️ 二者**择一入索引，不要混用**，否则同一条会被重复召回并挤占 top-k。

## 版本与效力

`meta.json.version.currency_verified = false`。本数据是 **2020-05-28 颁布原文**（2021-01-01 施行），**未与现行有效版本核验**。用于任何对外输出的法律场景前，须按 `version.verification_action` 在国家法律法规数据库比对后再置 `true`。这是 `[Assumption]`，不是已知事实。

## 已知局限

1. 只覆盖条文正文，**不含**目录以外的官方释义、司法解释、立法说明与配套法规。
2. 无条文修订历史（如需「条文沿革」需外部数据源）。
3. 款/项划分基于段落与「（一）」前缀启发式；原文本身未显式标款号，极端排版异动可能导致款数偏移（当前 1260 条逐字校验通过，但款边界属推断而非原文标注）。
