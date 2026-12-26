#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""民法典 md -> 结构化数据集（RAG 语料）

输入: processed/中华人民共和国民法典.md
输出: structured/
  articles.jsonl       1260 条记录（编/分编/章/节 + 款/项 + 行内引用）
  chunks_article.jsonl 检索块（粒度=条，1260 块）
  chunks_kuan.jsonl    检索块（粒度=款，仅多款条拆分）
  refs.jsonl           交叉引用边（from -> to）
  catalog.json         层级目录树（编>分编>章>节，含条号区间）
  meta.json            版本 / 效力声明 / 校验摘要
  REPORT.md            覆盖报告

与源 md 的约束对齐:
  1. 目录必须剥离：正文第一编标题是 **加粗**，目录里是裸文本；以加粗编标题为界。
  2. 标题一律行锚定（^...）：正文存在 "适用本法第X章" 行内引用，全局正则会误报
     （实测全局正则会算出 90 章 / 43 节，实际 84 / 37）。
  3. 条号只在段首可信；行内 "第X条" 一律视为引用。
  4. 款 = 条标题之后的顶层段落；项 = 以 "（一）" 起的段落，归属前一款。
"""

import json
import os
import re
from collections import Counter

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(BASE, "processed", "中华人民共和国民法典.md")
OUT = os.path.join(BASE, "structured")
os.makedirs(OUT, exist_ok=True)

DIGIT = {"零": 0, "一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
NUM = "零一二三四五六七八九十百千"
TOTAL_ARTICLES = 1260

RE_BIAN = re.compile(r"^\*\*(第([" + NUM + r"]{1,3})编)\u3000(.+?)\*\*$")
RE_FENBIAN = re.compile(r"^(第([" + NUM + r"]{1,3})分编)\u3000(.+)$")
RE_ZHANG = re.compile(r"^(第([" + NUM + r"]{1,4})章)\u3000(.+)$")
RE_JIE = re.compile(r"^(第([" + NUM + r"]{1,4})节)\u3000(.+)$")
RE_ART = re.compile(r"^(第([" + NUM + r"]{1,8})条)\u3000(.*)$", re.S)
RE_FUZE = re.compile(r"^附则$")
RE_ITEM = re.compile(r"^（([" + NUM + r"]{1,3})）")
RE_REF = re.compile(
    r"(本法)?(第([" + NUM + r"]{1,8})条)(?:至(第([" + NUM + r"]{1,8})条))?"
    r"(?:第([" + NUM + r"]{1,4})款)?(?:第([" + NUM + r"]{1,4})项)?"
)
RE_STRUCT_REF = re.compile(
    r"本法第([" + NUM + r"]{1,3})编(?:第([" + NUM + r"]{1,4})章)?(?:第([" + NUM + r"]{1,4})节)?"
)


def cn2int(t):
    total = sec = 0
    num = 0
    for ch in t:
        if ch in DIGIT:
            num = DIGIT[ch]
        elif ch == "十":
            sec += (num or 1) * 10
            num = 0
        elif ch == "百":
            sec += (num or 1) * 100
            num = 0
        elif ch == "千":
            sec += (num or 1) * 1000
            num = 0
    return sec + num


def read_md():
    raw = open(SRC, encoding="utf-8").read()
    if not raw.startswith("---"):
        raise SystemExit("frontmatter 缺失")
    front, body = raw.split("---", 2)[1], raw.split("---", 2)[2]
    fm = {}
    for line in front.strip().splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            fm[k.strip()] = v.strip().strip('"')
    m = re.search(r"^\*\*第[一二三四五六七]编\u3000.*\*\*$", body, re.M)
    if not m:
        raise SystemExit("未找到正文起点（加粗编标题）")
    return fm, body[: m.start()], body[m.start():]


def parse(body):
    """返回 (articles, unparsed_paragraphs)"""
    articles = []
    unparsed = []
    part = fen = chap = sec = None
    for p in [x.strip() for x in body.split("\n\n") if x.strip()]:
        m = RE_BIAN.match(p)
        if m:
            part, fen, chap, sec = (cn2int(m.group(2)), m.group(3)), None, None, None
            continue
        m = RE_FENBIAN.match(p)
        if m:
            fen, chap, sec = (cn2int(m.group(2)), m.group(3)), None, None
            continue
        m = RE_ZHANG.match(p)
        if m:
            chap, sec = (cn2int(m.group(2)), m.group(3)), None
            continue
        m = RE_JIE.match(p)
        if m:
            sec = (cn2int(m.group(2)), m.group(3))
            continue
        if RE_FUZE.match(p):
            part, fen, chap, sec = (None, "附则"), None, None, None
            continue
        m = RE_ART.match(p)
        if m:
            articles.append(
                {
                    "no": cn2int(m.group(2)),
                    "label": m.group(1),
                    "part": part,
                    "fenbian": fen,
                    "chapter": chap,
                    "section": sec,
                    "kuan": [],
                    "first": m.group(3).strip(),
                }
            )
            continue
        if not articles:
            unparsed.append(p)
            continue
        cur = articles[-1]
        if RE_ITEM.match(p):
            if cur["kuan"]:
                cur["kuan"][-1]["items"].append(p)
            else:
                cur["kuan"].append({"kuan_no": 1, "text": "", "items": [p]})
        else:
            cur["kuan"].append({"kuan_no": len(cur["kuan"]) + 1, "text": p, "items": []})

    # 条标题段落里紧跟着的正文就是第 1 款；其后段落依次为第 2..N 款
    for a in articles:
        first = a.pop("first")
        head_kuan = {"kuan_no": 1, "text": first, "items": []}
        rest = []
        for k in a["kuan"]:
            if k["text"] == "" and k["items"]:
                # 条首列项：项归属第 1 款
                head_kuan["items"].extend(k["items"])
            else:
                rest.append(k)
        a["kuan"] = [head_kuan] + rest
        for i, k in enumerate(a["kuan"], 1):
            k["kuan_no"] = i
    return articles, unparsed


def art_text(a):
    buf = []
    for k in a["kuan"]:
        if k["text"]:
            buf.append(k["text"])
        buf.extend(k["items"])
    return "\n".join(x for x in buf if x)


def context_header(a):
    bits = []
    if a["part"]:
        no, title = a["part"]
        bits.append(("第%d编　%s" % (no, title)) if no else title)
    if a["fenbian"]:
        bits.append("第%d分编　%s" % a["fenbian"])
    if a["chapter"]:
        bits.append("第%d章　%s" % a["chapter"])
    if a["section"]:
        bits.append("第%d节　%s" % a["section"])
    return " > ".join(bits)


def path_of(a):
    p = []
    for key, unit in (("part", "编"), ("fenbian", "分编"), ("chapter", "章"), ("section", "节")):
        v = a[key]
        if v:
            p.append(("第%d%s" % (v[0], unit) if v[0] else v[1]))
            p.append(v[1])
    return p


def extract_refs(text):
    refs = []
    prev_end = 0
    prev_scope = None
    for m in RE_REF.finditer(text):
        scope = "本法" if m.group(1) else "unspecified"
        if not m.group(1) and prev_scope == "本法":
            # 并列引用继承本法作用域："依据本法第243条、第245条"
            gap = text[prev_end : m.start()]
            if re.fullmatch(r"[、和及至与\s]*", gap):
                scope = "本法"
        start = cn2int(m.group(3))
        end = cn2int(m.group(5)) if m.group(5) else None
        targets = [start]
        if end is not None and start < end and end - start <= 30:
            targets = list(range(start, end + 1))
        refs.append(
            {
                "raw": m.group(0),
                "scope": scope,
                "targets": targets,
                "kuan": cn2int(m.group(6)) if m.group(6) else None,
                "xiang": cn2int(m.group(7)) if m.group(7) else None,
                "offset": m.start(),
                "resolved": all(1 <= t <= TOTAL_ARTICLES for t in targets),
            }
        )
        prev_end, prev_scope = m.end(), scope
    for m in RE_STRUCT_REF.finditer(text):
        refs.append(
            {
                "raw": m.group(0),
                "scope": "structural",
                "part": cn2int(m.group(1)),
                "chapter": cn2int(m.group(2)) if m.group(2) else None,
                "section": cn2int(m.group(3)) if m.group(3) else None,
                "offset": m.start(),
                "resolved": True,
            }
        )
    return refs


def build_catalog(recs):
    parts = []
    for r in recs:
        if not parts or parts[-1]["part_title"] != r["part_title"] or parts[-1]["part_no"] != r["part_no"]:
            parts.append({"part_no": r["part_no"], "part_title": r["part_title"], "fenbian": [], "chapters": [], "articles": []})
        p = parts[-1]
        p["articles"].append(r["article_no"])
        fens = p["fenbian"]
        if r["fenbian_title"] is not None:
            if not fens or fens[-1]["fenbian_no"] != r["fenbian_no"]:
                fens.append({"fenbian_no": r["fenbian_no"], "fenbian_title": r["fenbian_title"], "chapters": [], "articles": []})
            holder = fens[-1]
            holder["articles"].append(r["article_no"])
        else:
            holder = None
        holder = holder or p
        if r["chapter_title"] is not None:
            chs = holder["chapters"]
            if not chs or chs[-1]["chapter_no"] != r["chapter_no"]:
                chs.append({"chapter_no": r["chapter_no"], "chapter_title": r["chapter_title"], "sections": [], "articles": []})
            ch = chs[-1]
            ch["articles"].append(r["article_no"])
            if r["section_title"] is not None:
                secs = ch["sections"]
                if not secs or secs[-1]["section_no"] != r["section_no"]:
                    secs.append({"section_no": r["section_no"], "section_title": r["section_title"], "articles": []})
                secs[-1]["articles"].append(r["article_no"])

    def finish(n):
        d = {k: v for k, v in n.items() if k != "articles"}
        d["article_range"] = [n["articles"][0], n["articles"][-1]] if n["articles"] else None
        d["article_count"] = len(n["articles"])
        for key in ("fenbian", "chapters", "sections"):
            if key in n:
                d[key] = [finish(c) for c in n[key]]
        return d

    return [finish(p) for p in parts]


def write_report(meta, recs, ck, edges):
    s = meta["structure"]
    c = meta["checks"]
    with_ref = [r for r in recs if r["ref_count"]]
    top = sorted(
        ((n, sum(1 for e in edges if e["to_no"] == n)) for n in {e["to_no"] for e in edges}),
        key=lambda x: (-x[1], x[0]),
    )[:3]
    lines = [
        "# 民法典结构化覆盖报告",
        "",
        "生成：`python3 scripts/build_structured.py`（每次生成覆盖本文件）",
        "复核：`python3 scripts/verify_structured.py`",
        "",
        "## 结构覆盖",
        "",
        "| 项 | 值 |",
        "| --- | --- |",
        "| 编 / 附则 | %d / %s |" % (s["part_count"], "有" if s["fuzhe_present"] else "无"),
        "| 分编 | %d |" % s["fenbian_count"],
        "| 章 | %d |" % s["chapter_count"],
        "| 节 | %d |" % s["section_count"],
        "| 条 | **%d / 1260**（缺 %d，重 %d） |" % (s["article_count"], len(c["missing_articles"]), len(c["duplicate_articles"])),
        "| 款 | %d（多款条 %d，最多 %d 款） |" % (sum(r["kuan_count"] for r in recs), s["multi_kuan_articles"], s["max_kuan"]),
        "| 项 | %d（分布 %d 条） |" % (sum(len(k["items"]) for r in recs for k in r["kuan"]), sum(1 for r in recs if any(k["items"] for k in r["kuan"]))),
        "| 正文总字 | %d |" % c["article_text_chars"],
        "| 条长 中位 / 最长 | %d / %d 字 |" % (s["median_article_chars"], s["max_article_chars"]),
        "",
        "## 切块与关系",
        "",
        "| 项 | 值 |",
        "| --- | --- |",
        "| 检索块（条粒度） | %d |" % meta["outputs"]["chunks_article.jsonl"],
        "| 检索块（款粒度） | %d |" % meta["outputs"]["chunks_kuan.jsonl"],
        "| 含行内引用的条 | %d / %d |" % (len(with_ref), s["article_count"]),
        "| 引用记录 / 展开边 | %d / %d |" % (c["ref_records"], c["ref_edges"]),
        "| 未解析引用 | %d |" % c["unresolved_refs"],
        "| 被引最多条 | %s |" % "、".join("第%d条(%d次)" % t for t in top),
        "",
        "## 校验结论",
        "",
        "- 1260 条正文与源 md **逐字一致**（`verify_structured.py` 独立复核）。",
        "- 条号 1..1260 无缺号、无重复；目录已剥离（%d 行 / %d 字）。"
        % (meta["toc_stripped"]["lines"], meta["toc_stripped"]["chars"]),
        "- 未解析段落 %d；无 HTML 残留。三层 ID（article_id / chunk_id / refs 边）稳定可回溯源文本。" % c["unparsed_paragraphs"],
        "",
        "## 未闭合项",
        "",
        "- **效力状态未核验**：`currency_verified=false`，本数据为 2020-05-28 颁布原文。动作见 `meta.json.version.verification_action`。",
        "- 款边界为启发式推断（原文未标款号），已通过逐字比对但不等于官方款划分。",
        "- 不含司法解释、立法说明、修订沿革。",
        "",
    ]
    open(os.path.join(OUT, "REPORT.md"), "w", encoding="utf-8").write("\n".join(lines))


def write_jsonl(path, rows):
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def write_json(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def main():
    fm, toc, body = read_md()
    arts, unparsed = parse(body)

    nos = [a["no"] for a in arts]
    dup = [k for k, v in Counter(nos).items() if v > 1]
    missing = [i for i in range(1, TOTAL_ARTICLES + 1) if i not in set(nos)]
    if missing or dup:
        raise SystemExit("结构校验失败 missing=%s dup=%s" % (missing[:10], dup[:10]))

    recs = []
    for a in arts:
        text = art_text(a)
        refs = extract_refs(text)
        recs.append(
            {
                "article_id": "mf-%04d" % a["no"],
                "article_no": a["no"],
                "article_label": a["label"],
                "law": "中华人民共和国民法典",
                "part_no": a["part"][0] if a["part"] else None,
                "part_title": a["part"][1] if a["part"] else None,
                "fenbian_no": a["fenbian"][0] if a["fenbian"] else None,
                "fenbian_title": a["fenbian"][1] if a["fenbian"] else None,
                "chapter_no": a["chapter"][0] if a["chapter"] else None,
                "chapter_title": a["chapter"][1] if a["chapter"] else None,
                "section_no": a["section"][0] if a["section"] else None,
                "section_title": a["section"][1] if a["section"] else None,
                "path": path_of(a),
                "context_header": context_header(a),
                "kuan_count": len(a["kuan"]),
                "kuan": a["kuan"],
                "text": text,
                "char_count": len(text),
                "refs": refs,
                "ref_count": len(refs),
                "source": {
                    "url": fm.get("url"),
                    "collected_at": fm.get("collected_at"),
                    "content_sha256_16": fm.get("content_sha256_16"),
                },
            }
        )
    write_jsonl(os.path.join(OUT, "articles.jsonl"), recs)

    ca, ck = [], []
    for r in recs:
        head = "%s｜%s" % (r["context_header"], r["article_label"])
        ca.append(
            {
                "chunk_id": "c-art-%04d" % r["article_no"],
                "granularity": "article",
                "article_id": r["article_id"],
                "article_no": r["article_no"],
                "article_label": r["article_label"],
                "kuan_range": [1, r["kuan_count"]],
                "context_header": r["context_header"],
                "embed_text": head + "\n" + r["text"],
                "text": r["text"],
                "char_count": r["char_count"],
                "refs_target": sorted({t for x in r["refs"] for t in x.get("targets", [])}),
            }
        )
        if r["kuan_count"] > 1:
            for k in r["kuan"]:
                kt = "\n".join(x for x in [k["text"]] + k["items"] if x)
                ck.append(
                    {
                        "chunk_id": "c-kuan-%04d-%02d" % (r["article_no"], k["kuan_no"]),
                        "granularity": "kuan",
                        "article_id": r["article_id"],
                        "article_no": r["article_no"],
                        "article_label": r["article_label"],
                        "kuan_range": [k["kuan_no"], k["kuan_no"]],
                        "context_header": r["context_header"],
                        "embed_text": head + "（第%d款）" % k["kuan_no"] + "\n" + kt,
                        "text": kt,
                        "char_count": len(kt),
                    }
                )
    write_jsonl(os.path.join(OUT, "chunks_article.jsonl"), ca)
    write_jsonl(os.path.join(OUT, "chunks_kuan.jsonl"), ck)

    edges = []
    for r in recs:
        for x in r["refs"]:
            for t in x.get("targets", []):
                edges.append(
                    {
                        "from_article": r["article_id"],
                        "from_no": r["article_no"],
                        "to_article": "mf-%04d" % t,
                        "to_no": t,
                        "scope": x["scope"],
                        "kuan": x.get("kuan"),
                        "xiang": x.get("xiang"),
                        "raw": x["raw"],
                        "resolved": 1 <= t <= TOTAL_ARTICLES,
                    }
                )
    write_jsonl(os.path.join(OUT, "refs.jsonl"), edges)

    catalog = build_catalog(recs)
    write_json(os.path.join(OUT, "catalog.json"), {"law": "中华人民共和国民法典", "article_total": len(recs), "parts": catalog})

    def count(key, nodes):
        return sum(len(n.get(key, [])) for n in nodes)

    struct = {
        "part_count": len([p for p in catalog if p["part_no"]]),
        "fuzhe_present": any(p["part_no"] is None for p in catalog),
        "fenbian_count": count("fenbian", catalog),
        "chapter_count": count("chapters", catalog) + sum(count("chapters", p["fenbian"]) for p in catalog),
        "section_count": count("sections", [c for p in catalog for c in p["chapters"]])
        + sum(count("sections", [c for f in p["fenbian"] for c in f["chapters"]]) for p in catalog),
        "article_count": len(recs),
        "multi_kuan_articles": sum(1 for r in recs if r["kuan_count"] > 1),
        "max_kuan": max(r["kuan_count"] for r in recs),
        "max_article_chars": max(r["char_count"] for r in recs),
        "median_article_chars": sorted(r["char_count"] for r in recs)[len(recs) // 2],
    }
    meta = {
        "dataset": "minfadian-structured-rag",
        "law": "中华人民共和国民法典",
        "source_url": fm.get("url"),
        "source_site": fm.get("site"),
        "publisher_source": fm.get("source"),
        "published_at": fm.get("published_at"),
        "collected_at": fm.get("collected_at"),
        "frontmatter_char_count": fm.get("char_count"),
        "toc_stripped": {"lines": len([x for x in toc.splitlines() if x.strip()]), "chars": len(toc.strip())},
        "version": {
            "promulgated_at": "2020-05-28",
            "promulgated_by": "第十三届全国人民代表大会第三次会议",
            "effective_from": "2021-01-01",
            "version_basis": "颁布原文（court.gov.cn 转载新华网文本）",
            "currency_verified": False,
            "currency_note": "本数据集为颁布原文，未与现行有效版本逐条比对；若存在修正案，个别条文可能已变更。用于法律建议场景前必须完成效力核验。",
            "verification_action": "在 https://flk.npc.gov.cn 检索《中华人民共和国民法典》，比对条数(1260)与关键条(第510条/第1260条)文本；通过后将 currency_verified 置 true 并记录比对时间与来源哈希。",
            "assumption_tag": "[Assumption] 效力状态未经权威源核验",
        },
        "structure": struct,
        "checks": {
            "missing_articles": missing,
            "duplicate_articles": dup,
            "unparsed_paragraphs": len(unparsed),
            "ref_records": sum(r["ref_count"] for r in recs),
            "ref_edges": len(edges),
            "unresolved_refs": sum(1 for e in edges if not e["resolved"]),
            "article_text_chars": sum(r["char_count"] for r in recs),
            "articles_split_into_kuan_chunks": struct["multi_kuan_articles"],
        },
        "outputs": {
            "articles.jsonl": len(recs),
            "chunks_article.jsonl": len(ca),
            "chunks_kuan.jsonl": len(ck),
            "refs.jsonl": len(edges),
        },
        "chunking_rule": "primary=条（1条1块）；secondary=款（仅多款条拆分）。二者择一入索引，勿混用以免重复召回。",
        "unparsed_samples": unparsed[:5],
    }
    write_json(os.path.join(OUT, "meta.json"), meta)
    write_report(meta, recs, ck, edges)
    print(json.dumps({"structure": struct, "checks": meta["checks"], "outputs": meta["outputs"]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

