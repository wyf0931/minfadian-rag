#!/usr/bin/env python3
"""离线图可行性探针：法条交叉引用图有多稀疏？1-hop 扩展能否救回漏召？门槛是否漂移？

只读实验。**不修改 app/、不修改任何评测集/jsonl 语料、不调 LLM、不联网、不装依赖。**

口径（严格对齐 scripts/qa_holdout.py，不自创公式）：
- 基线排名 = ``app.scoring.score_query`` 的融合支持度排序（= ``search_articles`` 的实际排序，
  脚本内有 CHECK 断言两者一致）；
- hit@5 = 1 if set(gold) ∩ top5 else 0；recall@5 = |∩| / |gold|；MRR = 1/首个命中排名；
- 只在 ``expected_article_nos`` 非空且 ``expect_refusal=false`` 的题上计分；
- 三态判定直接复用 ``app.scoring`` 的公式与 ``ScoreConfig`` 阈值（abs_floor=0.03,
  confident_floor=0.10, rel_ratio=1.35），不重写。

用法：
    python scripts/probe_graph_expand.py
    python scripts/probe_graph_expand.py --k-neighbors 5 --budget 10
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import corpus  # noqa: E402
from app.config import get_config  # noqa: E402
from app.numeral import extract_article_no  # noqa: E402
from app.scoring import ScoreConfig, score_query  # noqa: E402
from app.tools.retrieval import search_articles  # noqa: E402

# ---- 口径常量（与 app/scoring.ScoreConfig 默认值一致，仅用于打印说明） ----
DEFAULT_CFG = ScoreConfig()
ALPHAS = (0.2, 0.3, 0.5, 0.7, 0.9)
SETS = {
    "holdout(域内)": ROOT / "data" / "eval" / "golden_queries.holdout.jsonl",
    "dev_v2": ROOT / "data" / "eval" / "dev_queries_v2.jsonl",
    "round2(域内)": ROOT / "data" / "eval" / "qa_in_domain_round2.jsonl",
}


# --------------------------------------------------------------------------- #
# 载入
# --------------------------------------------------------------------------- #
def load_rows(path: Path) -> list[dict]:
    rows = []
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise SystemExit(f"[schema] {path.name}:{lineno} JSON 解析失败: {exc}") from exc
    return rows


def scorable(rows: list[dict]) -> list[dict]:
    """对齐 qa_holdout 的计分口径：有 gold 且非 expect_refusal。"""
    return [
        r for r in rows if (r.get("expected_article_nos") or []) and not r.get("expect_refusal")
    ]


def load_graph():
    refs = corpus.load_refs()
    arts = corpus.load_articles()
    nodes = sorted(arts)
    edges = [(int(r["from_no"]), int(r["to_no"])) for r in refs]
    uniq = sorted(set(edges))
    out_e: dict[int, set[int]] = {}
    in_e: dict[int, set[int]] = {}
    for a, b in uniq:
        out_e.setdefault(a, set()).add(b)
        in_e.setdefault(b, set()).add(a)
    return refs, nodes, edges, uniq, out_e, in_e


# --------------------------------------------------------------------------- #
# 指标（唯一实现：所有策略/所有集合都调用这里，禁止各自重写公式）
# --------------------------------------------------------------------------- #
def metrics(ranking: list[int], gold: list[int], k: int = 5) -> tuple[float, float, float]:
    top = ranking[:k]
    inter = set(gold) & set(top)
    recall = len(inter) / len(gold) if gold else 0.0
    hit = 1.0 if inter else 0.0
    rr = 0.0
    for rank, no in enumerate(top, start=1):
        if no in gold:
            rr = 1.0 / rank
            break
    return hit, recall, rr


def agg(per: list[tuple[float, float, float]]) -> dict:
    if not per:
        return {"n": 0, "hit@5": 0.0, "recall@5": 0.0, "mrr": 0.0}
    return {
        "n": len(per),
        "hit@5": round(sum(p[0] for p in per) / len(per), 4),
        "recall@5": round(sum(p[1] for p in per) / len(per), 4),
        "mrr": round(sum(p[2] for p in per) / len(per), 4),
    }


# --------------------------------------------------------------------------- #
# A. 图结构
# --------------------------------------------------------------------------- #
def wcc(nodes: list[int], uniq: list[tuple[int, int]]) -> Counter[int]:
    parent = {n: n for n in nodes}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b in uniq:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb
    return Counter(find(n) for n in nodes)


def section_a(nodes, refs, edges, uniq, out_e, in_e, n_neighbors) -> None:
    arts = corpus.load_articles()
    print("\n## A. 图结构统计\n")
    n = len(nodes)
    print(f"- 节点数（articles.jsonl）= {n}")
    print(f"- 引用记录数（refs.jsonl 行）= {len(refs)}")
    print(f"- 展开边数 = {len(edges)}；去重边数 = {len(uniq)}；重复记录 = {len(edges) - len(uniq)}")
    self_loop = [e for e in uniq if e[0] == e[1]]
    print(f"- 自环 = {len(self_loop)}")
    unresolved = [r for r in refs if not r.get("resolved", True)]
    print(f"- resolved=false 记录数 = {len(unresolved)}")
    # 交叉核对：articles.jsonl 内嵌 refs 字段
    inline = [(a["article_no"], r) for a in arts.values() for r in (a.get("refs") or [])]
    print(f"- 交叉核对：articles.jsonl 内嵌 refs 记录 = {len(inline)}（refs.jsonl 为其展开结果）")

    has_out = len(out_e)
    has_in = len(in_e)
    isolated = [x for x in nodes if x not in out_e and x not in in_e]
    print(f"- 有 ≥1 条出边节点 = {has_out}（{has_out / n:.2%}）")
    print(f"- 有 ≥1 条入边节点 = {has_in}（{has_in / n:.2%}）")
    print(f"- 孤立节点（无任何边）= {len(isolated)}（{len(isolated) / n:.2%}）")
    touched = n - len(isolated)
    print(f"- 至少被一条边触及的节点 = {touched}（{touched / n:.2%}）")

    indeg = {x: len(in_e.get(x, ())) for x in nodes}
    outdeg = {x: len(out_e.get(x, ())) for x in nodes}

    def bucket(deg: dict[int, int]) -> dict[str, int]:
        return {
            "0": sum(1 for v in deg.values() if v == 0),
            "1": sum(1 for v in deg.values() if v == 1),
            "2": sum(1 for v in deg.values() if v == 2),
            "3+": sum(1 for v in deg.values() if v >= 3),
        }

    bo, bi = bucket(outdeg), bucket(indeg)
    print("\n| 度数 | 出边节点数 | 入边节点数 |")
    print("|---|---|---|")
    for key in ("0", "1", "2", "3+"):
        print(f"| {key} | {bo[key]} | {bi[key]} |")
    print(
        f"\n出度：max={max(outdeg.values())}，总出边={sum(outdeg.values())}，均值={sum(outdeg.values()) / n:.4f}"
    )
    print(
        f"入度：max={max(indeg.values())}，总入边={sum(indeg.values())}，均值={sum(indeg.values()) / n:.4f}"
    )

    print("\n**入度 Top-10**\n")
    print("| 排名 | 条号 | 入度 | 条首 20 字 |")
    print("|---|---|---|---|")
    for rank, (no, d) in enumerate(sorted(indeg.items(), key=lambda kv: (-kv[1], kv[0]))[:10], 1):  # noqa: B007
        if d == 0:
            break
        txt = arts[no]["text"].replace("\n", "")[:20]
        print(f"| {rank} | {no} | {d} | {txt} |")

    comps = wcc(nodes, uniq)
    sizes = sorted(comps.values(), reverse=True)
    biggest = sizes[0] if sizes else 0
    print(f"\n- 弱连通分量个数 = {len(sizes)}（其中单节点分量 {sizes.count(1)} 个）")
    print(f"- 最大分量节点数 = {biggest}（{biggest / n:.2%}）")
    print(f"- 分量规模 Top-10 = {sizes[:10]}")
    print(
        f"- 边是否单向：语句层面 from→to 有向；无向化后仍出现 {len(sizes)} 个分量，"
        f"说明引用图**不是**一个连通骨架。"
    )
    if biggest / n < 0.10:
        print(
            f"\n> ⚠️ **图基本是碎片**：最大分量仅 {biggest} 节点（{biggest / n:.2%} < 10%）。"
            f"1-hop 扩展的理论上限被这个结构直接限制。"
        )


# --------------------------------------------------------------------------- #
# 检索池
# --------------------------------------------------------------------------- #
def pool_for(cfg, query: str):
    conn_cfg = ScoreConfig(abs_floor=cfg.abs_floor, rel_ratio=cfg.rel_ratio)
    from app.index import open_db
    from app.lexicon import get_stats

    conn = open_db(cfg.db_path)
    try:
        scored, meta = score_query(conn, query, stats=get_stats(), cfg=conn_cfg)
    finally:
        conn.close()
    return scored, meta


def baseline(cfg, query: str) -> dict:
    """复刻 search_articles 的完整语义（含①条号直达短路，QD-02）。

    qa_holdout 调的是 search_articles；漏掉直达短路会让留出集数字与账本对不上
    （gq-014『第1260条讲什么』就是直达命中）。
    """
    direct = extract_article_no(query)
    if direct is not None and corpus.in_range(direct):
        return {"scored": None, "meta": None, "ranking": [direct], "direct": direct}
    scored, meta = pool_for(cfg, query)
    return {
        "scored": scored,
        "meta": meta,
        "ranking": [s.article_no for s in scored],
        "direct": None,
    }


def neighbors_of(
    bases: list[int], out_e, in_e, direction: str, cap: int, edge_w=None
) -> list[tuple[int, int]]:
    """返回 [(neighbor_no, parent_no)]，按 bases 顺序、去重、最多 cap 个。"""
    seen: dict[int, int] = {}
    order: list[tuple[int, int]] = []
    for parent in bases:
        if direction in ("out", "both"):
            for nb in sorted(out_e.get(parent, ())):
                if nb not in seen:
                    seen[nb] = parent
                    order.append((nb, parent))
        if direction in ("in", "both"):
            for nb in sorted(in_e.get(parent, ())):
                if nb not in seen:
                    seen[nb] = parent
                    order.append((nb, parent))
    return order[:cap]


# --------------------------------------------------------------------------- #
# B. 1-hop 可达性
# --------------------------------------------------------------------------- #
def section_b(cfg, sets_rows, out_e, in_e, cap, expected_ledger) -> dict:
    print("\n## B. 1-hop 可达性（能否救回漏召）\n")
    print("> 基线 = search_articles 语义（含条号直达短路）。逐题漏召诊断在后。\n")
    cache: dict[str, dict] = {}
    for name, rows in sets_rows.items():
        per5, per20 = [], []
        miss_q = []  # 题级：top5 未全命中
        gold_missed = []  # gold 级
        reach = {"out": 0, "in": 0, "both": 0}
        reach20 = {"out": 0, "in": 0, "both": 0}
        gold_in_graph = {"has_edge": 0, "total": 0}
        q_reach = {"out": 0, "in": 0, "both": 0}
        n_direct = 0
        n_with_nb = 0
        n_nb_total = 0
        diag = []  # 漏召诊断行

        for r in rows:
            gold = list(r["expected_article_nos"])
            c = baseline(cfg, r["query"])
            c.update({"query": r["query"], "gold": gold, "id": r["id"]})
            cache[r["id"]] = c
            ranking = c["ranking"]
            n_direct += int(c["direct"] is not None)
            b5, b20 = ranking[:5], ranking[:20]
            if c["direct"] is None:
                nbs5 = neighbors_of(b5, out_e, in_e, "both", 9999)
                n_with_nb += int(bool(nbs5))
                n_nb_total += len(nbs5)
            per5.append(metrics(ranking, gold, 5))
            per20.append(metrics(ranking, gold, 20))
            for no in gold:
                gold_in_graph["total"] += 1
                if no in out_e or no in in_e:
                    gold_in_graph["has_edge"] += 1
            missed = [g for g in gold if g not in b5]
            if missed and c["direct"] is None:
                miss_q.append(r["id"])
                nbs = {
                    "out": {a for a, _ in neighbors_of(b5, out_e, in_e, "out", 9999)},
                    "in": {a for a, _ in neighbors_of(b5, out_e, in_e, "in", 9999)},
                    "both": {a for a, _ in neighbors_of(b5, out_e, in_e, "both", 9999)},
                }
                nbs20 = {
                    "out": {a for a, _ in neighbors_of(b20, out_e, in_e, "out", 9999)},
                    "in": {a for a, _ in neighbors_of(b20, out_e, in_e, "in", 9999)},
                    "both": {a for a, _ in neighbors_of(b20, out_e, in_e, "both", 9999)},
                }
                for g in missed:
                    gold_missed.append(g)
                    for d in ("out", "in", "both"):
                        if g in nbs[d]:
                            reach[d] += 1
                        if g in nbs20[d]:
                            reach20[d] += 1
                    rank_in_pool = ranking.index(g) + 1 if g in ranking else None
                    diag.append(
                        (r["id"], g, rank_in_pool, len(out_e.get(g, ())), len(in_e.get(g, ())))
                    )
                for d in ("out", "in", "both"):
                    if set(missed) & nbs[d]:
                        q_reach[d] += 1

        a5, a20 = agg(per5), agg(per20)
        print(f"### {name}（n={a5['n']}）\n")
        print("| 指标 | top-5（基线口径） | top-20 |")
        print("|---|---|---|")
        print(f"| hit | {a5['hit@5']} | {a20['hit@5']} |")
        print(f"| recall | {a5['recall@5']} | {a20['recall@5']} |")
        print(f"| MRR | {a5['mrr']} | {a20['mrr']} |")
        print(f"\n- 条号直达题数：{n_direct} / {a5['n']}（不参与图扩展）")
        print(f"- 未全命中题数（top-5）：{len(miss_q)} / {a5['n']}")
        print(f"- 漏掉的 gold 条数：{len(gold_missed)}（去重 {len(set(gold_missed))}）")
        print(
            f"- top-5 中存在 ≥1 个 1-hop 邻居的题数：{n_with_nb} / {a5['n'] - n_direct}"
            f"（邻居总数 {n_nb_total}）"
        )
        print(
            f"- **gold 是否在图里**：{gold_in_graph['has_edge']} / {gold_in_graph['total']} "
            f"条 gold 有 ≥1 条边（{gold_in_graph['has_edge'] / max(1, gold_in_graph['total']):.2%}）"
        )
        print("\n| 1-hop 方向 | top-5 邻居可达 gold 条 | 题级可救回 | top-20 邻居可达 gold 条 |")
        print("|---|---|---|---|")
        for d in ("out", "in", "both"):
            print(
                f"| {d} | {reach[d]} / {len(gold_missed)} | {q_reach[d]} / {len(miss_q)} | "
                f"{reach20[d]} / {len(gold_missed)} |"
            )
        if diag:
            print("\n漏召 gold 逐条诊断（rank=在该查询全候选池中的位次，None=不在池内）\n")
            print("| 题 | gold | 池内位次 | 出边 | 入边 |")
            print("|---|---|---|---|---|")
            for qid, g, rank, od, idg in diag:
                print(f"| {qid} | {g} | {rank if rank else 'None'} | {od} | {idg} |")
        if expected_ledger and name in expected_ledger:
            exp = expected_ledger[name]
            ok = (
                abs(a5["hit@5"] - exp["hit@5"]) < 1e-4
                and abs(a5["recall@5"] - exp["recall@5"]) < 1e-4
                and abs(a5["mrr"] - exp["mrr"]) < 1e-4
            )
            print(
                f"\n- CHECK 账本口径：hit@5={exp['hit@5']} recall@5={exp['recall@5']} MRR={exp['mrr']} "
                f"→ {'一致' if ok else '不一致⚠️'}"
            )

    # 与生产入口 search_articles 的一致性断言（防止基线口径漂移）
    for name, rows in sets_rows.items():
        for r in rows:
            if cache[r["id"]]["direct"] is not None:
                continue
            res = search_articles(r["query"], k=5, cfg=cfg)
            top5_prod = [x["article_no"] for x in res.get("results", [])]
            top5_probe = cache[r["id"]]["ranking"][:5]
            print(
                f"\n- CHECK score_query 排序 == search_articles 排序（{name}/{r['id']}）："
                f"{'一致' if top5_prod == top5_probe else '不一致⚠️ ' + str((top5_prod, top5_probe))}"
            )
            break
        break
    return cache


# --------------------------------------------------------------------------- #
# C. 扩展模拟
# --------------------------------------------------------------------------- #
def rank_B(c: dict, alpha: float, direction: str, out_e, in_e, cap: int, budget: int) -> list[int]:
    if c["direct"] is not None:
        return [c["direct"]]  # 条号直达：生产路径不扩展（QD-02）
    base = [(no, sc.final_score) for no, sc in zip(c["ranking"][:5], c["scored"][:5], strict=False)]
    by_no = {no: s for no, s in base}
    for nb, parent in neighbors_of(c["ranking"][:5], out_e, in_e, direction, cap):
        if nb in by_no:
            continue
        parent_score = by_no[parent]
        by_no[nb] = max(by_no.get(nb, 0.0), parent_score * alpha)
    ranked = sorted(by_no.items(), key=lambda kv: (-kv[1], kv[0]))[:budget]
    return [no for no, _ in ranked]


def rank_C(
    c: dict, alpha: float, direction: str, out_e, in_e, cap: int, budget: int, edge_w: float = 1.0
) -> list[int]:
    if c["direct"] is not None:
        return [c["direct"]]
    smax = max((sc.final_score for sc in c["scored"][:20]), default=1.0) or 1.0
    norm = {sc.article_no: sc.final_score / smax for sc in c["scored"][:20]}
    by_no = dict(norm)
    for nb, parent in neighbors_of(c["ranking"][:5], out_e, in_e, direction, cap):
        v = norm.get(parent, 0.0) * alpha * edge_w
        by_no[nb] = max(by_no.get(nb, 0.0), v)
    ranked = sorted(by_no.items(), key=lambda kv: (-kv[1], kv[0]))[: max(budget, 5)]
    return [no for no, _ in ranked]


def three_state(top: float, mean: float, n_pool: int, cfg) -> str:
    """三态判定的唯一实现（对齐 app/scoring.score_query 的公式）。"""
    discriminative = mean <= 0 or top >= cfg.rel_ratio * mean
    if n_pool == 0 or top < cfg.abs_floor or not discriminative:
        return "no_hit"
    return "weak" if top < DEFAULT_CFG.confident_floor else "ok"


def flags_after(
    meta: dict, c: dict, alpha: float, direction: str, out_e, in_e, cap: int, cfg
) -> tuple[dict, float, float]:
    """按 app.scoring 的同一公式重算三态：返回 (flags, top, mean)。"""
    if c["meta"] is None:  # 条号直达：不参与阈值判定
        return {"no_hit": False, "weak": False, "state": "direct"}, 0.0, 0.0
    top = meta["top_score"]
    n_pool = meta["pool_size"]
    mean0 = meta["mean_score"]
    total = mean0 * n_pool
    in_pool = set(c["ranking"])
    added = []
    for nb, parent in neighbors_of(c["ranking"][:5], out_e, in_e, direction, cap):
        if nb in in_pool or nb in added:
            continue
        p = c["scored"][c["ranking"].index(parent)].final_score
        added.append(p * alpha)
    new_mean = (total + sum(added)) / (n_pool + len(added)) if (n_pool + len(added)) else 0.0
    state = three_state(top, new_mean, n_pool, cfg)
    return {"no_hit": state == "no_hit", "weak": state == "weak", "state": state}, top, new_mean


def section_c(cfg, cache, sets_rows, out_e, in_e, cap, budget) -> None:
    print("\n## C. 1-hop 扩展模拟（A/B/C × α 扫描）\n")
    print(
        f"预算：邻居 ≤{cap}，总候选 ≤{budget}；边权重 = 1.0（refs 全部 scope=本法，未按 kuan/xiang 细分）。"
    )
    for direction in ("out", "both"):
        print(f"\n### 边方向 = {direction}\n")
        for name, rows in sets_rows.items():
            ids = [(r["id"], list(r["expected_article_nos"])) for r in rows]
            print(f"#### {name}（n={len(ids)}）\n")
            base_flags = [
                flags_after(cache[i]["meta"], cache[i], 1.0, direction, out_e, in_e, 0, cfg)[0][
                    "state"
                ]
                for i, _ in ids
            ]
            hdr = "| 策略 | α | hit@5 | recall@5 | MRR | 新命中题 | 被挤掉命中题 | 净收益 | 命中位次变差题 | no_hit 题数 |"
            print(hdr)
            print("|---" * 10 + "|")
            base_m = agg([metrics(cache[i]["ranking"], g, 5) for i, g in ids])
            base_rr = {i: metrics(cache[i]["ranking"], g, 5)[2] for i, g in ids}
            base_hitset = {i for i, g in ids if metrics(cache[i]["ranking"], g, 5)[0] == 1.0}
            print(
                f"| A 基线 | - | {base_m['hit@5']} | {base_m['recall@5']} | {base_m['mrr']} | - | - | 0 | - | "
                f"{base_flags.count('no_hit')} |"
            )
            for tag, fn in (("B top5+邻居附录", rank_B), ("C 扩展后统一重排", rank_C)):
                for alpha in ALPHAS:
                    rank = {
                        i: fn(cache[i], alpha, direction, out_e, in_e, cap, budget) for i, _ in ids
                    }
                    m = agg([metrics(rank[i], g, 5) for i, g in ids])
                    hitset = {i for i, g in ids if metrics(rank[i], g, 5)[0] == 1.0}
                    new = len(hitset - base_hitset)
                    lost = len(base_hitset - hitset)
                    worse_rank = sum(
                        1
                        for i, g in ids
                        if metrics(rank[i], g, 5)[0] == 1.0
                        and metrics(rank[i], g, 5)[2] < base_rr[i]
                    )
                    nh = 0
                    for i, _ in ids:
                        fl, _, _ = flags_after(
                            cache[i]["meta"], cache[i], alpha, direction, out_e, in_e, cap, cfg
                        )
                        nh += fl["no_hit"]
                    print(
                        f"| {tag} | {alpha} | {m['hit@5']} | {m['recall@5']} | {m['mrr']} | {new} | {lost} | "
                        f"{new - lost:+d} | {worse_rank} | {nh} |"
                    )

            # 逐题表：只给 hit 标记，便于核对"谁被救回/谁被挤掉"
            print(f"\n逐题（{name}, 方向 {direction}）：A=基线, B/C 为 α=0.5, .9\n")
            print("| id | gold | A | B.5 | B.9 | C.5 | C.9 | 备注 |")
            print("|---|---|---|---|---|---|---|---|")
            for i, g in ids:
                hA = metrics(cache[i]["ranking"], g, 5)[0]
                hB = metrics(rank_B(cache[i], 0.5, direction, out_e, in_e, cap, budget), g, 5)[0]
                hB9 = metrics(rank_B(cache[i], 0.9, direction, out_e, in_e, cap, budget), g, 5)[0]
                hC = metrics(rank_C(cache[i], 0.5, direction, out_e, in_e, cap, budget), g, 5)[0]
                hC9 = metrics(rank_C(cache[i], 0.9, direction, out_e, in_e, cap, budget), g, 5)[0]
                note = ""
                if max(hB, hB9, hC, hC9) == 1.0 and hA == 0.0:
                    note = "扩展救回"
                elif hA == 1.0 and min(hB, hB9, hC, hC9) == 0.0:
                    note = "扩展挤掉"
                elif max(hB, hB9, hC, hC9) == 0.0 and hA == 0.0:
                    note = "仍漏"
                if cache[i]["direct"] is not None:
                    note = (note + " 条号直达").strip()
                print(
                    f"| {i} | {g} | {int(hA)} | {int(hB)} | {int(hB9)} | {int(hC)} | {int(hC9)} | {note} |"
                )


# --------------------------------------------------------------------------- #
# D. 门槛漂移
# --------------------------------------------------------------------------- #
def section_d(cfg, cache, sets_rows, out_e, in_e, cap, direction="out") -> None:
    print(
        f"\n## D. 评分门槛漂移量化（方向={direction}，阈值 abs_floor={cfg.abs_floor}, "
        f"rel_ratio={cfg.rel_ratio}, confident_floor={DEFAULT_CFG.confident_floor}）\n"
    )
    for name, rows in sets_rows.items():
        ids = [r["id"] for r in rows if cache[r["id"]]["meta"] is not None]
        n_direct = len(rows) - len(ids)
        print(f"### {name}（n={len(rows)}，其中条号直达 {n_direct} 题跳过阈值分析）\n")
        print(
            "| α | 候选均值 mean（平均） | top 支持度（平均） | rel 边际 top/mean（平均） | "
            "ok | weak | no_hit | ok→weak/no_hit | 反向恢复 |"
        )
        print("|---|---|---|---|---|---|---|---|---|")

        def row_of(alpha: float, query_ids: list[str]):
            means, tops, margins, states = [], [], [], []
            for i in query_ids:
                fl, top, mean = flags_after(
                    cache[i]["meta"],
                    cache[i],
                    alpha,
                    direction,
                    out_e,
                    in_e,
                    cap if alpha < 1.0 else 0,
                    cfg,
                )
                means.append(mean)
                tops.append(top)
                margins.append(top / mean if mean else float("inf"))
                states.append(fl["state"])
            return means, tops, margins, states

        # 基线：不加邻居（meta 原值）
        b_means = [cache[i]["meta"]["mean_score"] for i in ids]
        b_tops = [cache[i]["meta"]["top_score"] for i in ids]
        b_states = []
        for i in ids:
            m = cache[i]["meta"]
            st = "no_hit" if m["no_hit"] else ("weak" if m["weak"] else "ok")
            b_states.append(st)
        b_margins = [(t / m if m else float("inf")) for t, m in zip(b_tops, b_means, strict=False)]
        n_nb = sum(
            len(neighbors_of(cache[i]["ranking"][:5], out_e, in_e, direction, cap)) for i in ids
        )
        n_out_pool = 0
        for i in ids:
            pool = set(cache[i]["ranking"])
            n_out_pool += sum(
                1
                for nb, _ in neighbors_of(cache[i]["ranking"][:5], out_e, in_e, direction, cap)
                if nb not in pool
            )
        print(
            f"\n- 1-hop 邻居总数 = {n_nb}；其中“池外新增候选” = {n_out_pool}"
            f"（只有这部分才会改变均值分母）"
        )
        print(f"- 基线候选池均值 mean（平均）= {statistics.mean(b_means):.4f}")
        print()
        print(
            "| α | 候选均值 mean（平均） | top 支持度（平均） | rel 边际 top/mean（平均） | "
            "ok | weak | no_hit | ok→weak/no_hit | 反向恢复 |"
        )
        print("|---|---|---|---|---|---|---|---|---|")
        print(
            f"| 基线 | {statistics.mean(b_means):.4f} | {statistics.mean(b_tops):.4f} | "
            f"{statistics.mean(b_margins):.4f} | {b_states.count('ok')} | {b_states.count('weak')} | "
            f"{b_states.count('no_hit')} | - | - |"
        )
        for alpha in ALPHAS:
            means, tops, margins, states = row_of(alpha, ids)
            worse = sum(
                1 for a, b in zip(b_states, states, strict=False) if a == "ok" and b != "ok"
            )
            better = sum(
                1 for a, b in zip(b_states, states, strict=False) if a != "ok" and b == "ok"
            )
            print(
                f"| {alpha} | {statistics.mean(means):.4f} | {statistics.mean(tops):.4f} | "
                f"{statistics.mean(margins):.4f} | {states.count('ok')} | {states.count('weak')} | "
                f"{states.count('no_hit')} | {worse} | {better} |"
            )
        # 单题最小边际（最脆弱的题）
        if ids:
            worst = min(
                (
                    (i, cache[i]["meta"]["top_score"] / cache[i]["meta"]["mean_score"])
                    for i in ids
                    if cache[i]["meta"]["mean_score"]
                ),
                key=lambda kv: kv[1],
            )
            print(
                f"\n- 最脆弱题：{worst[0]} 基线 rel 边际 = {worst[1]:.4f}（阈值 {cfg.rel_ratio}）"
            )

        # 分母敏感度上界：若候选池只有 top-20（均值分母小得多，稀释才可能显著）
        print("\n分母敏感度（模拟池 = top-20；仅作稀释上界参考，与实际 pool≈400 基线不可比）：\n")
        print("| α | top-20 均值 mean（平均） | rel 边际（平均） | ok→weak/no_hit | 反向 |")
        print("|---|---|---|---|---|")
        bm = [statistics.mean(sc.final_score for sc in cache[i]["scored"][:20]) for i in ids]
        bt = [cache[i]["meta"]["top_score"] for i in ids]
        bs = [three_state(t, m, 20, cfg) for t, m in zip(bt, bm, strict=False)]
        print(
            f"| 基线 | {statistics.mean(bm):.4f} | "
            f"{statistics.mean(t / m if m else float('inf') for t, m in zip(bt, bm, strict=False)):.4f} "
            f"| - | - |"
        )
        for alpha in ALPHAS:
            ms, ss = [], []
            for i in ids:
                c = cache[i]
                top20 = c["scored"][:20]
                m0 = statistics.mean(sc.final_score for sc in top20)
                total = m0 * len(top20)
                in_pool = {sc.article_no for sc in top20}
                add = []
                for nb, parent in neighbors_of(c["ranking"][:5], out_e, in_e, direction, cap):
                    if nb in in_pool:
                        continue
                    in_pool.add(nb)
                    add.append(c["scored"][c["ranking"].index(parent)].final_score * alpha)
                m = (total + sum(add)) / (len(top20) + len(add))
                ms.append(m)
                ss.append(three_state(c["meta"]["top_score"], m, len(top20) + len(add), cfg))
            worse = sum(1 for a, b in zip(bs, ss, strict=False) if a == "ok" and b != "ok")
            better = sum(1 for a, b in zip(bs, ss, strict=False) if a != "ok" and b == "ok")
            print(
                f"| {alpha} | {statistics.mean(ms):.4f} | "
                f"{statistics.mean(t / m if m else float('inf') for t, m in zip(bt, ms, strict=False)):.4f} "
                f"| {worse} | {better} |"
            )
        print()


# --------------------------------------------------------------------------- #
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--k-neighbors", type=int, default=5)
    ap.add_argument("--budget", type=int, default=10)
    args = ap.parse_args()

    cfg = get_config()
    print(
        f"# 图可行性探针（离线）  mode={cfg.mode} backend={cfg.retriever_backend} db={cfg.db_path.name}"
    )
    refs, nodes, edges, uniq, out_e, in_e = load_graph()
    section_a(nodes, refs, edges, uniq, out_e, in_e, args.k_neighbors)

    sets_rows = {}
    for name, path in SETS.items():
        sets_rows[name] = scorable(load_rows(path))
    ledger = {"holdout(域内)": {"hit@5": 0.3333, "recall@5": 0.2778, "mrr": 0.2037}}
    cache = section_b(cfg, sets_rows, out_e, in_e, args.k_neighbors, ledger)
    section_c(cfg, cache, sets_rows, out_e, in_e, args.k_neighbors, args.budget)
    section_d(cfg, cache, sets_rows, out_e, in_e, args.k_neighbors)
    print("\n--- 完成（全部数字来自本次运行） ---")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
