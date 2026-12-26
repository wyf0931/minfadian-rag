# 中华人民共和国民法典（court.gov.cn 正文 dump）

- 来源：<https://www.court.gov.cn/zixun/xiangqing/233181.html>（最高人民法院网 / 法院资讯 · 要闻，转载自新华网）
- 采集时间：2026-12-24T15:55:22Z
- 交付物：`processed/中华人民共和国民法典.md`（YAML frontmatter + 正文）

## 选择器说明
页面中不存在 `class="container"`；正文容器是 `id="container"`，其内部 `div.detail` 才是文章块：

```
div#container
└── div.detail
    ├── div.title            → frontmatter.title + 正文 H1
    ├── div.detail_mes       → frontmatter.source / published_at
    ├── div.txt > #zoom      → 正文
    └── div.txt_etr          → frontmatter.editor
```

## 处理要点
- 正文存在**未包裹在 `<p>` 中的游离文本**（如“第五编 婚姻家庭”之后的大段条文），若只按 `<p>` 遍历会漏掉第1040–1118条；脚本改为「`<br/>`/块级标签切段」策略。
- 段首全角缩进（`　　`）已去除；整行 `<strong>`（七个“编”标题）保留为 `**加粗**`。
- 未做条文重排、未生成 `##` 标题，保持与源页面一致。

## 校验
- 与源 `#zoom` 去空白文本逐字符比对一致（106,991 字）。
- 条号覆盖 `第一条`–`第一千二百六十条`，无缺失、无重复。
- 无 HTML 残留、无表格/代码块误转。

## 复现
```bash
cd data/court-233181
UV_CACHE_DIR=$PWD/.uvcache uv run --with beautifulsoup4 python scripts/build_md.py
UV_CACHE_DIR=$PWD/.uvcache uv run --with beautifulsoup4 python scripts/verify.py
```

## 结构化层（RAG 语料）

`processed/*.md` 是**人读**的正文 dump；`structured/` 是**机器消费**的结构化层，由 `scripts/build_structured.py` 生成、`scripts/verify_structured.py` 独立复核。

```bash
cd data/court-233181
python3 scripts/build_structured.py    # 生成 structured/*
python3 scripts/verify_structured.py   # 校验（非 0 退出即失败）
python3 scripts/demo_retrieval.py      # 零依赖召回自测
```

覆盖：7 编 / 8 分编 / 84 章 / 37 节 / 1260 条 / 1752 款 / 374 项；正文 96,726 字逐字等同源 md。
产出：`articles.jsonl`（条级主表）、`chunks_article.jsonl`（条块）、`chunks_kuan.jsonl`（款块）、`refs.jsonl`（交叉引用）、`catalog.json`（目录树）、`meta.json`（版本效力）、`REPORT.md`。

细节见 `structured/README.md`。**效力状态尚未核验**（`currency_verified=false`），对外法律场景前须完成 `meta.json.version.verification_action`。
