#!/usr/bin/env python3
"""可复现的 dev 留出集生成/校验（Round-3 防过拟合协议）。

设计（D-1）：
- 用固定 seed 从 1..1260 随机抽 24 条法条；
- 人工用**条文原词**改写成自然问句（不是抄 QA 用例），并记录 source_article_no；
- 另加 4 条域外问题（刑法/劳动法/知识产权/税法）。

用法:
    python scripts/make_dev_set.py --emit            # 打印抽样骨架（含原文摘录）
    python scripts/make_dev_set.py --check           # 校验 dev_queries.jsonl 与抽样一致
    python scripts/make_dev_set.py --check --v2      # 校验 dev_queries_v2.jsonl（真口语集）

``dev_queries_v2.jsonl`` 是 Round-3 调参口径：从另一组固定 seed 抽样后**用真口语
改写**（不抄条文原词、不抄 QA 用例词），用于回答"换一种说法还成不成立"。
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import corpus  # noqa: E402

SEED = 20261225
N_IN_DOMAIN = 24
DEV_PATH = ROOT / "data" / "eval" / "dev_queries.jsonl"
DEV_V2_PATH = ROOT / "data" / "eval" / "dev_queries_v2.jsonl"
# QA 冻结资产：dev 集不得与之出现同一条 query（防"拿 QA 用例当调参集"）
QA_FROZEN = (
    ROOT / "data" / "eval" / "golden_queries.holdout.jsonl",
    ROOT / "data" / "eval" / "qa_in_domain_round2.jsonl",
)
SEED_V2 = 777001
N_V2_IN_DOMAIN = 30


def sample_articles() -> list[int]:
    return sorted(random.Random(SEED).sample(range(1, 1261), N_IN_DOMAIN))


def emit() -> int:
    arts = corpus.load_articles()
    for no in sample_articles():
        art = arts[no]
        print(
            json.dumps(
                {
                    "source_article_no": no,
                    "article_label": art["article_label"],
                    "context_header": art["context_header"],
                    "excerpt": art["text"][:80],
                },
                ensure_ascii=False,
            )
        )
    return 0


def sample_articles_v2() -> list[int]:
    return sorted(random.Random(SEED_V2).sample(range(1, 1261), N_V2_IN_DOMAIN))


def check_v2() -> int:
    """校验 dev_queries_v2.jsonl：schema、抽样来源、expected 与 source 一致、零泄漏。"""
    if not DEV_V2_PATH.exists():
        print(f"[dev-v2] 不存在: {DEV_V2_PATH}", file=sys.stderr)
        return 2
    rows = [
        json.loads(line)
        for line in DEV_V2_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    problems: list[str] = []
    ids: set[str] = set()
    expected = sample_articles_v2()
    got = sorted(
        r["source_article_no"] for r in rows if isinstance(r.get("source_article_no"), int)
    )
    if got != expected:
        problems.append(f"抽样不一致: got={got} expected={expected}")

    frozen: dict[str, str] = {}
    for path in QA_FROZEN:
        if not path.exists():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                frozen[row["query"].strip()] = path.name

    for r in rows:
        rid = r.get("id")
        if rid in ids:
            problems.append(f"id 重复: {rid}")
        ids.add(rid)
        query = str(r.get("query") or "").strip()
        if not query:
            problems.append(f"{rid} query 为空")
        if not str(r.get("notes") or "").strip():
            problems.append(f"{rid} notes 为空（须写明核对依据）")
        if r.get("type") == "out_of_scope":
            if r.get("expected_article_nos"):
                problems.append(f"{rid} out_of_scope 不应有 expected")
            continue
        exp = r.get("expected_article_nos") or []
        src = r.get("source_article_no")
        if exp != [src]:
            problems.append(f"{rid} expected={exp} 与 source_article_no={src} 不一致")
        if query in frozen:
            problems.append(f"{rid} 与 QA 冻结集重复（{frozen[query]}）: {query}")
    n_oos = sum(1 for r in rows if r.get("type") == "out_of_scope")
    if problems:
        for p in problems:
            print(f"[dev-v2] FAIL {p}", file=sys.stderr)
        return 1
    print(f"[dev-v2] PASS n={len(rows)} in_domain={len(rows) - n_oos} out_of_scope={n_oos}")
    return 0


def check() -> int:
    if not DEV_PATH.exists():
        print(f"[dev] 不存在: {DEV_PATH}", file=sys.stderr)
        return 2
    rows = [
        json.loads(line)
        for line in DEV_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    expected = sample_articles()
    got = sorted(r["source_article_no"] for r in rows if r.get("source_article_no"))
    problems: list[str] = []
    if got != expected:
        problems.append(f"抽样不一致: got={got} expected={expected}")
    for r in rows:
        if not str(r.get("query") or "").strip():
            problems.append(f"{r.get('id')} query 为空")
        if r.get("type") != "out_of_scope" and not r.get("expected_article_nos"):
            problems.append(f"{r.get('id')} 缺 expected_article_nos")
    if problems:
        for p in problems:
            print(f"[dev] FAIL {p}", file=sys.stderr)
        return 1
    print(f"[dev] PASS n={len(rows)} sample={expected}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--emit", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--v2", action="store_true", help="校验真口语 dev 集 dev_queries_v2.jsonl")
    args = ap.parse_args()
    if args.emit:
        return emit()
    if args.v2:
        return check_v2()
    return check()


if __name__ == "__main__":
    raise SystemExit(main())
