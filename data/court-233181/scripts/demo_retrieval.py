#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""零依赖检索自测：验证 chunks 层可直接用于召回（char-bigram + IDF，非生产用）

用法: python3 scripts/demo_retrieval.py "夫妻共同债务" "高空抛物"
仅用于证明数据层可用、字段足够；不替代真实向量检索。
"""
import json
import math
import os
import sys
from collections import Counter, defaultdict

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PATH = os.path.join(BASE, "structured", "chunks_article.jsonl")


def grams(s):
    s = "".join(ch for ch in s if not ch.isspace())
    return [s[i : i + 2] for i in range(len(s) - 1)]


def main(queries):
    chunks = [json.loads(l) for l in open(PATH, encoding="utf-8")]
    df = Counter()
    for c in chunks:
        df.update(set(grams(c["embed_text"])))
    n = len(chunks)
    for q in queries:
        qg = grams(q)
        scored = []
        for c in chunks:
            tf = Counter(grams(c["embed_text"]))
            s = sum(tf[g] * math.log((n + 1) / (df[g] + 1)) for g in qg if g in df)
            if s > 0:
                scored.append((s, c))
        scored.sort(key=lambda x: -x[0])
        print("\n" + "=" * 72)
        print("QUERY:", q)
        for s, c in scored[:3]:
            print("  %.1f  %s  %s｜%s（%d字）" % (s, c["chunk_id"], c["context_header"], c["article_label"], c["char_count"]))
            print("      " + c["text"].replace("\n", " ")[:88] + "…")
        if not scored:
            print("  (无命中)")


if __name__ == "__main__":
    main(sys.argv[1:] or ["夫妻共同债务", "高空抛物致人损害", "违约金过分高于损失"])
