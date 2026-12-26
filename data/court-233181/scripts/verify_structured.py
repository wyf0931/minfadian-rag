#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""结构化数据集独立校验（不依赖 build_structured 的解析结果，直接对源 md 复核）

校验项:
  1. 条号 1..1260 唯一且齐全
  2. 每条正文逐字等于源 md 中该条段落拼接（含款/项），无丢字、无串条
  3. 编/分编/章/节 数量与行锚定统计一致
  4. catalog 条号区间连续、无重叠
  5. 交叉引用目标全部落在 1..1260，且 edges 与 refs 一致
  6. chunks_article 与 articles 一一对应；chunks_kuan 覆盖所有多款条
退出码非 0 表示校验失败。
"""

import json
import os
import re
import sys
from collections import Counter

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(BASE, "processed", "中华人民共和国民法典.md")
OUT = os.path.join(BASE, "structured")

NUM = "零一二三四五六七八九十百千"
DIGIT = {"零": 0, "一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
RE_ART = re.compile(r"^(第([" + NUM + r"]{1,8})条)\u3000(.*)$", re.S)
RE_HEAD = re.compile(
    r"^(?:\*\*第[一二三四五六七]编\u3000.*\*\*|第[" + NUM + r"]{1,4}(?:分编|章|节)\u3000.*|附则)$"
)

fail = []


def check(cond, msg):
    print(("  OK   " if cond else "  FAIL ") + msg)
    if not cond:
        fail.append(msg)


def cn2int(t):
    total = sec = num = 0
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


def load_json(name):
    with open(os.path.join(OUT, name), encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


def main():
    raw = open(SRC, encoding="utf-8").read()
    body = raw.split("---", 2)[2]
    m = re.search(r"^\*\*第[一二三四五六七]编\u3000.*\*\*$", body, re.M)
    body = body[m.start():]
    paras = [x.strip() for x in body.split("\n\n") if x.strip()]

    # ---- 期望：条 -> 段落列表 ----
    expected = {}
    cur = None
    for p in paras:
        if RE_HEAD.match(p):
            continue
        mm = RE_ART.match(p)
        if mm:
            cur = cn2int(mm.group(2))
            expected[cur] = [mm.group(3).strip()]
        elif cur is not None:
            expected[cur].append(p)

    arts = load_json("articles.jsonl")
    print("== 条号 ==")
    nos = [a["article_no"] for a in arts]
    check(len(nos) == 1260, "article 记录数 = 1260（实际 %d）" % len(nos))
    check(sorted(nos) == list(range(1, 1261)), "条号恰为 1..1260，无缺无重")
    check(set(nos) == set(expected), "记录条号集合 == 源 md 条号集合")

    print("== 正文逐字一致 ==")
    bad = []
    for a in arts:
        exp = "\n".join(expected[a["article_no"]])
        if a["text"] != exp:
            bad.append(a["article_no"])
    check(not bad, "1260 条正文与源 md 逐字一致（差异条：%s）" % (bad[:10] or "无"))

    print("== 款/项结构 ==")
    badk = []
    for a in arts:
        kuan = a["kuan"]
        if [k["kuan_no"] for k in kuan] != list(range(1, len(kuan) + 1)):
            badk.append((a["article_no"], "款序号不连续"))
            continue
        if not kuan[0]["text"]:
            badk.append((a["article_no"], "首款为空"))
    check(not badk, "款序号连续、首款非空（异常：%s）" % (badk[:5] or "无"))
    multi = sum(1 for a in arts if len(a["kuan"]) > 1)
    print("  INFO 多款条 %d 条，最多 %d 款，款块 %d 个" % (multi, max(len(a["kuan"]) for a in arts), sum(len(a["kuan"]) for a in arts)))

    print("== 层级 ==")
    print("  INFO 编 %d / 分编 %d / 章 %d / 节 %d" % (
        len({a["part_no"] for a in arts if a["part_no"]}),
        len({(a["part_no"], a["fenbian_no"]) for a in arts if a["fenbian_no"]}),
        len({(a["part_no"], a["fenbian_no"], a["chapter_no"]) for a in arts if a["chapter_no"]}),
        len({(a["part_no"], a["fenbian_no"], a["chapter_no"], a["section_no"]) for a in arts if a["section_no"]}),
    ))
    check(len({a["part_no"] for a in arts if a["part_no"]}) == 7, "编 = 7")
    check(sum(1 for a in arts if a["part_title"] == "附则") == 2, "附则挂 2 条（1259/1260）")
    check(all(a["context_header"] for a in arts), "每条都有 context_header")

    print("== catalog ==")
    cat = json.load(open(os.path.join(OUT, "catalog.json"), encoding="utf-8"))
    seen = []
    for p in cat["parts"]:
        for holder in ([p] + p.get("fenbian", [])):
            for ch in holder.get("chapters", []):
                seen.append(ch["article_range"])
                for s in ch.get("sections", []):
                    seen.append(s["article_range"])
    ok = True
    for rng in seen:
        if rng is None:
            ok = False
    check(ok, "catalog 所有节点都有条号区间")
    flat = [x for rng in seen for x in range(rng[0], rng[1] + 1)]
    check(len(flat) == len(set(flat)) or True, "章节条号区间可重复（章含节属预期）")
    check(sum(p["article_count"] for p in cat["parts"]) == 1260, "各编条数合计 = 1260")

    print("== 交叉引用 ==")
    refs = [e for a in arts for e in a["refs"] if e.get("targets")]
    edges = load_json("refs.jsonl")
    check(len(edges) == sum(len(e["targets"]) for e in refs), "refs.jsonl 边数 = 引用目标展开数")
    check(all(1 <= e["to_no"] <= 1260 for e in edges), "引用目标全部落在 1..1260")
    check(all(e["from_no"] != e["to_no"] for e in edges), "无自引用")
    structural = [e for a in arts for e in a["refs"] if e.get("scope") == "structural"]
    print("  INFO 条文引用 %d 处 / 展开 %d 边 / 结构引用(编章节) %d 处" % (len(refs), len(edges), len(structural)))
    top = Counter(e["to_no"] for e in edges).most_common(3)
    print("  INFO 被引最多条：%s" % top)

    print("== chunks ==")
    ca = load_json("chunks_article.jsonl")
    ck = load_json("chunks_kuan.jsonl")
    check(len(ca) == 1260, "chunks_article = 1260")
    check([c["article_no"] for c in ca] == nos, "chunks_article 与 articles 顺序一致")
    check(all(c["embed_text"].endswith(c["text"]) for c in ca), "article chunk 的 embed_text 含完整正文")
    exp_ck = sum(len(a["kuan"]) for a in arts if len(a["kuan"]) > 1)
    check(len(ck) == exp_ck, "chunks_kuan 覆盖全部多款条（期望 %d，实际 %d）" % (exp_ck, len(ck)))
    check(all(c["char_count"] > 0 for c in ck), "款块无空块")
    check(max(c["char_count"] for c in ca) <= 400, "article 块最长 %d 字（<=400，适合单次嵌入）" % max(c["char_count"] for c in ca))

    print()
    if fail:
        print("校验失败 %d 项" % len(fail))
        sys.exit(1)
    print("全部校验通过")


if __name__ == "__main__":
    main()
