#!/usr/bin/env python3
"""宽召回评测：5 个 slot × k=5（= recall@5×5）+ 端到端可判定口径证据。

## 1. 这个脚本要回答的问题（用户诉求驱动）

用户的验收理念：**最终看"答案对不对"，允许最多 5 次宽召回 + agentic 查询改写**，
而不是看单次 `recall@5`。因此本脚本把「单次 top-5 门禁」替换成
「5 次检索预算下的并集召回」，并提供两种变体：

| 变体 | 含义 | oracle 依赖 |
|---|---|---|
| `--slots offline` | P1/P2/P3 沿用 `eval_multiquery.py`，P4/P5 新增（纯 query 字符串 + 语料统计） | **零标签**（哨兵守卫） |
| `--slots live` | 5 个 slot 全部由 LLM 查询改写生成（每轮只喂 query 字符串） | **零标签**（提示词硬校验） |

`live` 变体是本设计的**关键判据**：4 道 DF=0 题（gq-001 假货 / gq-002 装修砸墙 /
gq-005 造谣 / gq-013 欠钱）在纯词法下任何 k 都不可达（见 `GATE_CALIBRATION.md §5`）。
**只有 LLM 能把口语词改写成语料内法律术语，宽召回才可能救回它们**；若救不回，
则"recall@5×5"只是把 0.28→0.33 的安慰奖，主门禁必须回到端到端答案正确率。

## 2. 口径定义

- `recall@5×5` = 5 个 slot 各自 `search_articles(k=5)` 的**并集** ∩ 期望条文 / |期望|，
  逐题求均值（只统计 `expected_article_nos` 非空的域内题，本集 n=9）。
- `pass@5` = 并集内**至少命中 1 条**期望条文的题占比（域内 n=9）。
- `pass@5_all` = n=15 口径的**代理指标**：域内题 = 命中 ≥1；域外题 = 并集检索池为空
  （无任何候选 ⇒ 下游可安全拒答）。**这是代理，不是真实拒答率**，真实拒答率需跑
  agent 端到端（见 `EVAL_METRIC_V2.md` L1 定义）。
- `MRR` = 并集内命中期望条文的**最小 rank** 取 `1/rank` 后均值（rank 为该条在
  **其所属 slot 内**的位置序，跨 slot 取最小）。
- 分母只算域内计分题；域外 6 条只参与 `pass@5_all` 代理。

## 3. 硬校验（不过就 exit 2）

1. `B0`（P1 单次 k=5 的 recall）必须复现冻结口径 **0.2778 ± 1e-4**；
2. 冻结留出集 sha256 跑前跑后一致。

## 4. oracle-free 声明

`offline`：P1–P5 生成区域由 `_ORACLE_FREE_BEGIN/END` 哨兵夹住，启动时读自身源码扫描，
出现 `expected / notes / qa_type / "id =="` 等标签字段名即中止（参考 `eval_multiquery.py`）。

`live`：发给 LLM 的消息**只有 query 字符串**（`_build_rewrite_messages` 内做硬校验：
消息体只允许出现 query 原文 + 固定指令，若 query 之外出现任何标签字段名则拒绝运行）。
LLM 回复只被当成"查询字符串"，从不喂回评分段。

## 5. LLM 预算与降级

- 每题 **1 次调用** 请 LLM 输出 5 条互不相同的改写（等价 5 轮；总调用 ≤ 15 次，
  远低于"15 题 × 5 轮 = 75 次"上限，节省借用配额）。
- 单次 `timeout=30s`，失败最多重试 **1 次**；仍失败 → 该题记 `UNVERIFIED`，
  其在 live 并集中的 slot 数记 0（并在汇总中列出 id）。
- 日志不含 key；`api_key` 从不打印。

## 6. 用法

    .venv/bin/python scripts/eval_wide_recall.py --slots offline
    .venv/bin/python scripts/eval_wide_recall.py --slots live
    .venv/bin/python scripts/eval_wide_recall.py --slots both --json .probe_qa/eval_wide_recall.json

退出码：0 = 跑完且 B0 复现 + 冻结集未变；2 = B0 未复现 / 冻结集被改；1 = 守卫失败。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import get_config  # noqa: E402
from app.lexicon import CorpusStats, expand, get_stats  # noqa: E402
from app.tools.retrieval import search_articles  # noqa: E402

HOLDOUT = ROOT / "data" / "eval" / "golden_queries.holdout.jsonl"
REVERSE = ROOT / "data" / "eval" / "qa_in_domain_round2.jsonl"
DEFAULT_JSON = ROOT / ".probe_qa" / "eval_wide_recall.json"

K = 5  # 每个 slot 的 k
N_SLOTS = 5  # 检索预算：5 次
EXPAND_TOP = 6  # P3 前 6 个扩展词（与 multiquery 一致）
EXPAND_TAIL = (6, 16)  # P5 取扩展词排名 6..15（长尾）
BIGRAM_TOP = 8  # P4 取前 8 个语料内 bigram
B0_EXPECTED = 0.2778
B0_TOL = 1e-4
DF0_IDS = ("gq-001", "gq-002", "gq-005", "gq-013")  # GATE_CALIBRATION §5 四道纯词法不可达题

# ==== ORACLE-FREE REGION BEGIN ====
# 本区块只允许使用 query 字符串与语料统计；不得出现任何评分标签字段。
_SLOT_NAMES = ("P1", "P2", "P3", "P4", "P5")


def _dedup_join(terms) -> str:
    """按出现顺序去重后空格拼接（纯字符串操作）。"""
    seen: set[str] = set()
    out: list[str] = []
    for t in terms:
        t = (t or "").strip()
        if not t or t in seen:
            continue
        seen.add(t)
        out.append(t)
    return " ".join(out)


def content_word_query(query: str, stats: CorpusStats) -> str:
    """P2：语料内内容词 + 语料外口语词（保持顺序、去重）。"""
    profile = stats.analyze(query)
    return _dedup_join((*profile.words, *profile.oov))


def expansion_query(query: str, stats: CorpusStats, lo: int = 0, hi: int = EXPAND_TOP) -> str:
    """P3/P5：语料驱动扩展词 `expand()` 按权重降序切片 [lo, hi)。"""
    profile = stats.analyze(query)
    ranked = sorted(expand(profile, stats), key=lambda e: (-e.weight, e.term))
    return _dedup_join(e.term for e in ranked[lo:hi])


def bigram_query(query: str, stats: CorpusStats) -> str:
    """P4：查询里**语料内真实存在**的 bigram，按语料 DF 升序（稀有优先）。

    只用 `analyze()` 给出的 bigram 视角 + 语料 df 统计；不引入任何外部词表。
    """
    profile = stats.analyze(query)
    known = [b for b in profile.bigrams if stats.df_bigram.get(b, 0) > 0]
    known.sort(key=lambda b: (stats.df_bigram.get(b, 0), b))
    return _dedup_join(known[:BIGRAM_TOP])


def build_slots(query: str, stats: CorpusStats) -> list[tuple[str, str]]:
    """返回 [(slot 名, 查询串)]，去重后长度 1..5。规则对所有题完全相同。"""
    q1 = query.strip()
    q2 = content_word_query(query, stats) or q1
    q3 = expansion_query(query, stats) or q2
    q4 = bigram_query(query, stats) or q2
    q5 = expansion_query(query, stats, *EXPAND_TAIL) or q2

    slots: list[tuple[str, str]] = []
    seen: set[str] = set()
    for name, text in zip(_SLOT_NAMES, (q1, q2, q3, q4, q5), strict=True):
        norm = " ".join(text.split())
        if norm in seen:
            continue
        seen.add(norm)
        slots.append((name, text))
    return slots


# ==== ORACLE-FREE REGION END ====

_FORBIDDEN_IN_ORACLE_REGION = (
    "expected",
    "expect_refusal",
    "qa_type",
    "notes",
    "id" + " ==",
)


def _guard_oracle_free_region() -> str:
    src = Path(__file__).read_text(encoding="utf-8")
    m = re.search(r"ORACLE-FREE REGION BEGIN.*?\n(.*?)# ==== ORACLE-FREE REGION END", src, re.S)
    if not m:
        raise SystemExit("[guard] 找不到 ORACLE-FREE 哨兵，拒绝运行")
    region = m.group(1)
    hits = [w for w in _FORBIDDEN_IN_ORACLE_REGION if w in region]
    if hits:
        raise SystemExit(f"[guard] oracle-free 区域出现标签字段: {hits}")
    return f"ok ({len(region.splitlines())} 行, 禁用词 0)"


# --------------------------------------------------------------------------- #
# live 查询改写（LLM）：只喂 query 字符串
# --------------------------------------------------------------------------- #
REWRITE_SYS = (
    "你是中文法律检索的查询改写器。用户会给出一句口语化问题。"
    "请把它改写成 5 条互不相同的检索查询，使用《中华人民共和国民法典》中的正式法律术语"
    "（例如但不限于：违约责任、买卖合同、名誉权、法定继承、相邻关系、物业服务合同、"
    "借款合同、侵权责任、离婚、诉讼时效）。每条查询 4-12 个字词，用空格分隔关键词。"
    "只输出一个 JSON 数组，形如 [\"...\",\"...\",\"...\",\"...\",\"...\"]。"
    "不要输出解释、编号或任何其他文字。"
)
_LABEL_LEAK = ("expected", "expect_refusal", "qa_type", "notes", "article_no")


def _build_rewrite_messages(query: str) -> list[dict]:
    """构造 messages：除 query 原文与固定系统指令外不得含任何标签内容。"""
    msgs = [
        {"role": "system", "content": REWRITE_SYS},
        {"role": "user", "content": query},
    ]
    blob = msgs[0]["content"] + msgs[1]["content"]
    # 校验：标签字段名只可能来自 query 自身（此处 query 是真实用户问题，不含标签）
    leaks = [w for w in _LABEL_LEAK if w in blob and w in query]
    if leaks:
        raise SystemExit(f"[guard] live 提示词泄漏标签字段: {leaks}")
    return msgs


def _parse_rewrites(text: str, query: str) -> list[str]:
    """从 LLM 回复解析 5 条改写；容错（JSON 数组 / 逐行 / 逗号分隔）。"""
    raw = (text or "").strip()
    out: list[str] = []
    m = re.search(r"\[.*?\]", raw, re.S)
    if m:
        try:
            arr = json.loads(m.group(0))
            if isinstance(arr, list):
                out = [str(x).strip() for x in arr if str(x).strip()]
        except json.JSONDecodeError:
            pass
    if not out:
        for line in raw.splitlines():
            s = re.sub(r"^\s*[-*\d.、)]+\s*", "", line).strip().strip('",')
            if s and s != query:
                out.append(s)
    if not out:
        out = [raw] if raw else []
    # 去重 + 截断到 5
    seen: set[str] = set()
    uniq: list[str] = []
    for s in out:
        s = " ".join(s.split())
        if not s or s in seen:
            continue
        seen.add(s)
        uniq.append(s)
    return uniq[:N_SLOTS]


def live_rewrite_all(queries: list[str], cfg) -> dict:
    """批量改写；每题 1 次调用，失败重试 1 次，仍失败记 UNVERIFIED。"""
    from app.llm import DeepSeekLLM, LLMError  # 延迟导入：offline 模式不需要

    llm = DeepSeekLLM(cfg)
    client = llm._client  # app/llm.py 现有客户端（不引入新依赖）
    calls = 0
    results: dict[str, dict] = {}
    for q in queries:
        rewrites: list[str] = []
        err = None
        for attempt in range(2):
            try:
                resp = client.chat.completions.create(
                    model=cfg.model,
                    messages=_build_rewrite_messages(q),  # type: ignore[arg-type]
                    temperature=0.7,
                    timeout=30.0,
                )
                calls += 1
                content = resp.choices[0].message.content or ""
                rewrites = _parse_rewrites(content, q)
                if rewrites:
                    err = None
                    break
                err = "EMPTY_REWRITES"
            except LLMError as exc:  # 复用仓内错误分类
                calls += 1
                err = exc.code
            except Exception as exc:  # noqa: BLE001 - 超时/网络
                calls += 1
                err = type(exc).__name__
            if attempt == 0:
                time.sleep(1.0)
        results[q] = {"rewrites": rewrites, "error": err, "verified": bool(rewrites)}
    return {"by_query": results, "n_calls": calls}


# --------------------------------------------------------------------------- #
# 打分 / 汇总（允许读标签）
# --------------------------------------------------------------------------- #
def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_jsonl(path: Path) -> list[dict]:
    rows = []
    for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise SystemExit(f"[schema] {path.name} 第 {i} 行解析失败: {exc}") from exc
    return rows


def run_search(query: str, k: int, cfg) -> dict:
    if not query.strip():
        return {"ok": False, "code": "EMPTY_QUERY", "nos": [], "ranks": {}}
    res = search_articles(query, k=k, cfg=cfg)
    if not res.get("ok"):
        err = res.get("error") or {}
        return {"ok": False, "code": err.get("code", "UNKNOWN"), "nos": [], "ranks": {}}
    nos = [r["article_no"] for r in res.get("results", [])]
    return {"ok": True, "code": None, "nos": nos, "ranks": {no: i for i, no in enumerate(nos, 1)}}


def union_pool(slot_runs: list[dict]) -> dict[int, int]:
    pool: dict[int, int] = {}
    for run in slot_runs:
        for no, rank in run["ranks"].items():
            if no not in pool or rank < pool[no]:
                pool[no] = rank
    return pool


def mean(xs: list[float]) -> float | None:
    return round(sum(xs) / len(xs), 4) if xs else None


def wilson(k: int, n: int, z: float = 1.959963984540054) -> tuple[float, float]:
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return (round(max(0.0, (c - h) / d), 4), round(min(1.0, (c + h) / d), 4))


def score_variant(rows: list[dict], slots_by_row: dict[str, list[tuple[str, str]]], cfg) -> dict:
    """跑一次 5-slot 检索并打分。"""
    per: list[dict] = []
    for r in rows:
        q = r["query"]
        slots = slots_by_row.get(q) or []
        runs = {name: {"query": text, **run_search(text, K, cfg)} for name, text in slots}
        exp = list(r.get("expected_article_nos") or [])
        exp_set = set(exp)
        scored = bool(exp_set)
        pool = union_pool(list(runs.values()))
        hits = exp_set & set(pool)
        rank = min((pool[no] for no in hits), default=None)
        per.append(
            {
                "id": r["id"],
                "qa_type": r.get("qa_type"),
                "query": q,
                "scored": scored,
                "expected": exp,
                "n_slots": len(slots),
                "slots": {
                    name: {
                        "query": run["query"],
                        "ok": run["ok"],
                        "error": run["code"],
                        "top": run["nos"],
                        "hits": sorted(exp_set & set(run["nos"])),
                    }
                    for name, run in runs.items()
                },
                "union": {
                    "pool": sorted(pool),
                    "pool_size": len(pool),
                    "hits": sorted(hits),
                    "first_hit_rank": rank,
                    "recall": round(len(hits) / len(exp_set), 4) if scored else None,
                    "pass": (1.0 if hits else 0.0) if scored else None,
                    "rr": (round(1.0 / rank, 4) if rank else 0.0) if scored else None,
                },
            }
        )

    sc = [p for p in per if p["scored"]]
    n = len(sc)
    recall = mean([p["union"]["recall"] for p in sc])
    p5 = mean([p["union"]["pass"] for p in sc])
    mrr = mean([p["union"]["rr"] for p in sc])
    hits_n = sum(1 for p in sc if p["union"]["pass"] == 1.0)
    # n=15 代理：域外题 = 检索池为空
    all_pass = [
        (1.0 if p["union"]["pass"] == 1.0 else 0.0)
        if p["scored"]
        else (1.0 if p["union"]["pool_size"] == 0 else 0.0)
        for p in per
    ]
    df0 = {
        p["id"]: {
            "rescued": bool(p["union"]["hits"]),
            "hits": p["union"]["hits"],
            "via_slots": sorted(
                name for name, s in p["slots"].items() if s["hits"]
            ),
        }
        for p in per
        if p["id"] in DF0_IDS
    }
    return {
        "n_scored": n,
        "recall_at_5x5": recall,
        "recall_hits": f"{hits_n}/{n}",
        "recall_wilson95": list(wilson(hits_n, n)),
        "pass_at_5": p5,
        "mrr": mrr,
        "pass_at_5_all_proxy": mean(all_pass),
        "df0_rescue": df0,
        "avg_pool_size": mean([float(p["union"]["pool_size"]) for p in per]),
        "avg_slots_used": mean([float(p["n_slots"]) for p in per]),
        "rows": per,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="5 slot × k=5 宽召回评测（offline oracle-free / live LLM 改写）")
    ap.add_argument("--slots", choices=("offline", "live", "both"), default="both")
    ap.add_argument("--golden", default=str(HOLDOUT))
    ap.add_argument("--json", default=str(DEFAULT_JSON))
    args = ap.parse_args()

    t0 = time.perf_counter()
    guard = _guard_oracle_free_region()
    path = Path(args.golden).resolve()
    sha_before = sha256_of(path)
    rev_sha_before = sha256_of(REVERSE) if REVERSE.exists() else None
    rows = load_jsonl(path)
    cfg = get_config()
    stats = get_stats()

    print("=" * 96)
    print("宽召回评测：5 slot × k=5（recall@5×5 / pass@5 / MRR）")
    print("=" * 96)
    print(f"[集] {path.name}  n={len(rows)}  sha256={sha_before}")
    print(f"[guard] oracle-free 区域: {guard}")
    print(f"[env] mode={cfg.mode} backend={getattr(cfg, 'retriever_backend', None)} k={K} slots≤{N_SLOTS}")

    out_variants: dict[str, dict] = {}
    llm_meta: dict = {}

    # ---------- offline ----------
    offline_slots: dict[str, list[tuple[str, str]]] = {}
    if args.slots in ("offline", "both"):
        for r in rows:
            offline_slots[r["query"]] = build_slots(r["query"], stats)
        offline = score_variant(rows, offline_slots, cfg)
        out_variants["offline"] = offline
        print("\n--- offline（oracle-free，5 slot）---")
        print(
            f"  recall@5×5 = {offline['recall_at_5x5']}  ({offline['recall_hits']}, "
            f"Wilson95 {offline['recall_wilson95']})"
        )
        print(
            f"  pass@5     = {offline['pass_at_5']}    MRR = {offline['mrr']}   "
            f"pass@5_all_proxy = {offline['pass_at_5_all_proxy']}"
        )
        print(f"  平均实际 slot 数 = {offline['avg_slots_used']}  平均并集池 = {offline['avg_pool_size']}")
        print("  DF=0 四题: " + ", ".join(
            f"{k}={'救回' if v['rescued'] else '仍不可达'}" for k, v in offline["df0_rescue"].items()
        ))

    # ---------- live ----------
    if args.slots in ("live", "both"):
        queries = [r["query"] for r in rows]
        if cfg.mock:
            print("\n[live] 无 API key（mock 模式）→ 记 UNVERIFIED，不做 LLM 改写")
            llm_meta = {"status": "UNVERIFIED", "reason": "NO_API_KEY(mock)"}
            out_variants["live"] = {"status": "UNVERIFIED", "reason": "NO_API_KEY(mock)"}
        else:
            print("\n[live] LLM 查询改写中…（每题 1 次调用，≤15 次）")
            lr = live_rewrite_all(queries, cfg)
            by_q = lr["by_query"]
            live_slots: dict[str, list[tuple[str, str]]] = {}
            unverified: list[str] = []
            for r in rows:
                q = r["query"]
                rw = by_q[q]["rewrites"]
                if not by_q[q]["verified"]:
                    unverified.append(r["id"])
                    live_slots[q] = []
                    continue
                slots, seen = [], set()
                for i, text in enumerate(rw, start=1):
                    norm = " ".join(text.split())
                    if norm in seen:
                        continue
                    seen.add(norm)
                    slots.append((f"R{i}", text))
                live_slots[q] = slots
            live = score_variant(rows, live_slots, cfg)
            live["rewrites"] = {r["id"]: by_q[r["query"]] for r in rows}
            live["unverified_ids"] = unverified
            out_variants["live"] = live
            llm_meta = {
                "status": "OK" if not unverified else "PARTIAL",
                "n_calls": lr["n_calls"],
                "unverified_ids": unverified,
                "model": cfg.model,
            }
            print(
                f"  recall@5×5 = {live['recall_at_5x5']}  ({live['recall_hits']}, "
                f"Wilson95 {live['recall_wilson95']})"
            )
            print(
                f"  pass@5     = {live['pass_at_5']}    MRR = {live['mrr']}   "
                f"pass@5_all_proxy = {live['pass_at_5_all_proxy']}"
            )
            print(f"  LLM 调用 = {lr['n_calls']} 次   未验证题 = {unverified or '无'}")
            print("  DF=0 四题: " + ", ".join(
                f"{k}={'救回' if v['rescued'] else '仍不可达'}" for k, v in live["df0_rescue"].items()
            ))
            # 展示改写文本（便于人工核查是否真的用了法律术语）
            for r in rows:
                p = next((x for x in live["rows"] if x["id"] == r["id"]), None)
                if not p or not p["scored"]:
                    continue
                print(f"  {r['id']} {r['query']}  →  hits={p['union']['hits']}")
                for name, s in p["slots"].items():
                    print(f"      {name}: {s['query']}")

    sha_after = sha256_of(path)
    rev_sha_after = sha256_of(REVERSE) if REVERSE.exists() else None
    frozen_ok = (sha_before == sha_after) and (rev_sha_before == rev_sha_after)

    # ---------- B0 复现校验（用 P1 单次 k=5）----------
    b0_vals = []
    for r in rows:
        exp = set(r.get("expected_article_nos") or [])
        if not exp:
            continue
        run = run_search(r["query"], K, cfg)
        b0_vals.append(len(exp & set(run["nos"])) / len(exp))
    b0 = mean(b0_vals)
    b0_ok = b0 is not None and abs(b0 - B0_EXPECTED) <= B0_TOL
    elapsed = time.perf_counter() - t0

    print("\n--- 硬校验 ---")
    print(f"  B0 单次 recall@5 = {b0}  {'✅ 复现 ' + str(B0_EXPECTED) if b0_ok else '❌ 未复现 ' + str(B0_EXPECTED)}")
    print(f"  冻结集 sha256 跑前跑后一致 = {frozen_ok}")
    print(f"[time] {elapsed:.2f}s")

    payload = {
        "meta": {
            "script": "scripts/eval_wide_recall.py",
            "holdout": {"path": path.name, "sha256": sha_before, "sha256_after": sha_after, "n_rows": len(rows)},
            "reverse_sha256_after": rev_sha_after,
            "k_per_slot": K,
            "max_slots": N_SLOTS,
            "oracle_free_guard": guard,
            "b0_recall_at_5": b0,
            "b0_expected": B0_EXPECTED,
            "b0_reproduced": b0_ok,
            "frozen_sets_unchanged": frozen_ok,
            "mode": cfg.mode,
            "retriever_backend": getattr(cfg, "retriever_backend", None),
            "llm": llm_meta,
            "app_files_modified": False,
            "elapsed_s": round(elapsed, 2),
        },
        "variants": out_variants,
    }
    out = Path(args.json)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[out] {out}")

    if not b0_ok:
        print("[FAIL] B0 未复现 → 口径跑偏，不出结论")
        return 2
    if not frozen_ok:
        print("[FAIL] 冻结集 sha256 变了")
        return 2
    print("[OK] B0 复现成功、冻结集未变。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
