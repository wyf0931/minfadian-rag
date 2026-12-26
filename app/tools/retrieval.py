"""检索工具层（S2）：3 个工具 + ``Retriever`` 协议。

契约见 USER_STORIES.md §7.1。本模块**不 import 任何 LLM SDK**，可离线单测。
- ``search_articles`` / ``get_article`` / ``list_structure`` 返回统一 ToolResult。
- ``Retriever`` 为向量扩展点；BM25 是唯一实现，``vector/hybrid`` → NOT_IMPLEMENTED（不静默降级）。
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Protocol, runtime_checkable

from app import corpus
from app.config import Config, get_config
from app.index import open_db
from app.lexicon import get_stats
from app.numeral import extract_article_no
from app.scoring import ScoreConfig, score_query
from app.text import make_snippet

# 错误码枚举（§7.1）
ERR_OUT_OF_RANGE = "OUT_OF_RANGE"
ERR_BAD_ARGS = "BAD_ARGS"
ERR_INDEX_MISSING = "INDEX_MISSING"
ERR_NOT_IMPLEMENTED = "NOT_IMPLEMENTED"

_K_MIN, _K_MAX = 1, 20
_SNIPPET_MAX = 200
# 候选池大小：OR 召回后按「BM25 × (1 + 词覆盖率权重)」重排，再取 top-k。
_POOL = 50
_COVERAGE_BOOST = 2.0


class ToolError(Exception):
    """内部错误，携带契约错误码。"""

    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(message)


@runtime_checkable
class Retriever(Protocol):
    """检索扩展点。新增实现（如向量）无需改调用方。"""

    def search(self, query: str, k: int = 5, *, part_no: int | None = None) -> list[dict]: ...

    def get(self, article_no: int) -> dict | None: ...


def _tool_result(
    tool: str,
    ok: bool,
    *,
    elapsed_ms: int,
    results: list | None = None,
    article: dict | None = None,
    nodes: list | None = None,
    error: dict | None = None,
    retrieval: dict | None = None,
) -> dict:
    out: dict = {"tool": tool, "ok": ok, "elapsed_ms": elapsed_ms, "error": error}
    if results is not None:
        out["results"] = results
    if article is not None:
        out["article"] = article
    if nodes is not None:
        out["nodes"] = nodes
    if retrieval is not None:
        out["retrieval"] = retrieval
    return out


def _error(tool: str, code: str, message: str, elapsed_ms: int = 0) -> dict:
    return _tool_result(
        tool, False, elapsed_ms=elapsed_ms, error={"code": code, "message": message}
    )


class BM25Retriever:
    """FTS5 BM25 + 字 bigram/单字混合检索（ADR-09）。

    打分与相关性判定全部下沉到 ``app.scoring``；本类只负责打开索引（校验索引
    存在性）并把结果补成对外契约字段。
    """

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)

    @staticmethod
    def _meta_value(conn, key: str, default: str) -> str:
        try:
            row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        except Exception:  # pragma: no cover - 旧索引没有 meta 表
            return default
        return row["value"] if row else default

    def search_with_meta(
        self,
        query: str,
        k: int = 5,
        *,
        part_no: int | None = None,
        cfg: Config | None = None,
    ) -> tuple[list[dict], dict]:
        cfg = cfg or get_config()
        conn = open_db(self.db_path)
        try:
            scored, meta = score_query(
                conn,
                query,
                stats=get_stats(),
                cfg=ScoreConfig(
                    abs_floor=cfg.abs_floor,
                    rel_ratio=cfg.rel_ratio,
                ),
                part_no=part_no,
            )
        finally:
            conn.close()

        arts = corpus.load_articles()
        results: list[dict] = []
        for rank, item in enumerate(scored[:k], start=1):
            art = arts[item.article_no]
            results.append(
                {
                    "rank": rank,
                    "article_no": item.article_no,
                    "article_label": art["article_label"],
                    "context_header": art["context_header"],
                    "snippet": make_snippet(art["text"], item.matched_terms),
                    # score = 有界融合支持度（0–1，供相关性判定/UI）
                    "score": round(item.final_score, 4),
                    # bm25_score = FTS5 BM25 原分（诊断字段，不参与判定，ADR-09）
                    "bm25_score": round(item.bm25, 4),
                    "bigram_score": round(item.bigram_support, 4),
                    "char_score": round(item.char_support, 4),
                    "expand_score": round(item.expand_support, 4),
                    "coverage": round(item.word_support, 4),
                    "matched_terms": item.matched_terms,
                    "direct_hit": False,
                    "confidence": "low" if meta.get("weak") else "high",
                    "source_ref": f"articles.jsonl#{art['article_id']}",
                }
            )
        return results, meta

    def search(self, query: str, k: int = 5, *, part_no: int | None = None) -> list[dict]:
        return self.search_with_meta(query, k, part_no=part_no)[0]

    def get(self, article_no: int) -> dict | None:
        return corpus.load_articles().get(article_no)


def get_retriever(cfg: Config | None = None) -> Retriever:
    """按 RETRIEVER_BACKEND 返回实现。vector/hybrid → NOT_IMPLEMENTED。"""
    cfg = cfg or get_config()
    backend = (cfg.retriever_backend or "bm25").lower()
    if backend == "bm25":
        return BM25Retriever(cfg.db_path)
    raise ToolError(
        ERR_NOT_IMPLEMENTED,
        f"检索后端 {backend!r} 未在 MVP 实现（仅 bm25）；见 USER_STORIES §1.2，不做静默降级。",
    )


# --------------------------------------------------------------------------- #
# 工具函数（对外契约）
# --------------------------------------------------------------------------- #
def search_articles(
    query: str,
    k: int = 5,
    part_no: int | None = None,
    expand_refs: bool = False,
    *,
    cfg: Config | None = None,
) -> dict:
    tool = "search_articles"
    t0 = time.perf_counter()
    try:
        if not isinstance(query, str) or not query.strip():
            raise ToolError(ERR_BAD_ARGS, "query 不能为空")
        if not isinstance(k, int):
            raise ToolError(ERR_BAD_ARGS, "k 必须为整数")
        k = max(_K_MIN, min(_K_MAX, k))

        retriever = get_retriever(cfg)  # 可能抛 NOT_IMPLEMENTED
        if not isinstance(retriever, BM25Retriever):  # pragma: no cover - 未来实现
            raise ToolError(ERR_NOT_IMPLEMENTED, "非 BM25 实现暂不支持 expand_refs")

        # ① 条号直达（第510条 / 510条 / 五百一十条 / 纯数字 510）
        direct_no = extract_article_no(query)
        if direct_no is not None:
            if not corpus.in_range(direct_no):
                raise ToolError(ERR_OUT_OF_RANGE, f"条号超出范围(1-1260): {direct_no}")
            art = corpus.load_articles()[direct_no]
            results = [
                {
                    "rank": 1,
                    "article_no": direct_no,
                    "article_label": art["article_label"],
                    "context_header": art["context_header"],
                    "snippet": make_snippet(art["text"], [query]),
                    # 直达命中不计 BM25 分，用 direct_hit 标记；阈值判定不参与（QD-02）
                    "score": 0.0,
                    "bm25_score": 0.0,
                    "bigram_score": 0.0,
                    "char_score": 0.0,
                    "coverage": 1.0,
                    "matched_terms": [],
                    "direct_hit": True,
                    "confidence": "high",
                    "source_ref": f"articles.jsonl#{art['article_id']}",
                }
            ]
            elapsed = int((time.perf_counter() - t0) * 1000)
            return _tool_result(tool, True, elapsed_ms=elapsed, results=results)

        results, retrieval_meta = retriever.search_with_meta(query, k=k, part_no=part_no, cfg=cfg)

        # ② 一跳引用扩展（S7）
        if expand_refs and results:
            results = _append_refs(results, k)

        elapsed = int((time.perf_counter() - t0) * 1000)
        return _tool_result(
            tool, True, elapsed_ms=elapsed, results=results, retrieval=retrieval_meta
        )
    except ToolError as exc:
        elapsed = int((time.perf_counter() - t0) * 1000)
        return _error(tool, exc.code, exc.message, elapsed)
    except FileNotFoundError:
        elapsed = int((time.perf_counter() - t0) * 1000)
        return _error(
            tool, ERR_INDEX_MISSING, "索引不存在，请先运行 scripts/build_index.py", elapsed
        )


def _append_refs(results: list[dict], k: int) -> list[dict]:
    """为 top 结果追加一跳引用条文（去重、score 略低）。"""
    arts = corpus.load_articles()
    seen = {r["article_no"] for r in results}
    refs = corpus.load_refs()
    out = list(results)
    for base in results[: max(1, k // 2)]:
        for edge in refs:
            if edge["from_no"] == base["article_no"]:
                to_no = edge["to_no"]
                if to_no in seen:
                    continue
                seen.add(to_no)
                art = arts[to_no]
                out.append(
                    {
                        "rank": len(out) + 1,
                        "article_no": to_no,
                        "article_label": art["article_label"],
                        "context_header": art["context_header"],
                        "snippet": make_snippet(art["text"], []),
                        "score": round(base["score"] * 0.5, 4),
                        "confidence": base.get("confidence", "high"),
                        "source_ref": f"articles.jsonl#{art['article_id']}",
                        "via_ref": base["article_no"],
                    }
                )
    return out


def get_article(article_no: int, *, cfg: Config | None = None) -> dict:
    tool = "get_article"
    t0 = time.perf_counter()
    try:
        if isinstance(article_no, bool) or not isinstance(article_no, (int, str)):
            raise ToolError(ERR_BAD_ARGS, "article_no 必须为整数")
        if isinstance(article_no, str):
            if not article_no.strip().isdigit():
                raise ToolError(ERR_BAD_ARGS, f"article_no 非数字: {article_no!r}")
            article_no = int(article_no)
        if not corpus.in_range(article_no):
            raise ToolError(ERR_OUT_OF_RANGE, f"条号越界: {article_no}（范围 1-1260）")
        art = corpus.load_articles().get(article_no)
        if art is None:
            raise ToolError(ERR_OUT_OF_RANGE, f"条号不存在: {article_no}")
        article = {
            "article_no": art["article_no"],
            "article_label": art["article_label"],
            "path": art.get("path", []),
            "context_header": art["context_header"],
            "text": art["text"],
            "kuan": art.get("kuan", []),
            "refs": art.get("refs", []),
        }
        elapsed = int((time.perf_counter() - t0) * 1000)
        return _tool_result(tool, True, elapsed_ms=elapsed, article=article)
    except ToolError as exc:
        elapsed = int((time.perf_counter() - t0) * 1000)
        return _error(tool, exc.code, exc.message, elapsed)


def list_structure(part_no: int | None = None, chapter_no: int | None = None) -> dict:
    tool = "list_structure"
    t0 = time.perf_counter()
    try:
        if part_no is not None and (not isinstance(part_no, int) or part_no < 1):
            raise ToolError(ERR_BAD_ARGS, "part_no 非法")
        catalog = corpus.load_catalog()
        nodes: list[dict] = []
        for part in catalog.get("parts", []):
            if part_no is not None and part.get("part_no") != part_no:
                continue
            # 第 2/3 编的「章」挂在分编（fenbian）下；附则无 part_no。
            part_chapters = list(part.get("chapters", []))
            for fb in part.get("fenbian", []):
                part_chapters.extend(fb.get("chapters", []))

            if chapter_no is None:
                nodes.append(
                    {
                        "level": "part",
                        "title": _part_title(part),
                        "article_range": _part_range(part),
                    }
                )
                for fb in part.get("fenbian", []):
                    nodes.append(
                        {
                            "level": "fenbian",
                            "title": f"第{fb['fenbian_no']}分编　{fb['fenbian_title']}",
                            "article_range": fb.get("article_range"),
                        }
                    )
            for ch in part_chapters:
                if chapter_no is not None and ch.get("chapter_no") != chapter_no:
                    continue
                nodes.append(
                    {
                        "level": "chapter",
                        "title": f"第{ch['chapter_no']}章　{ch['chapter_title']}",
                        "article_range": ch.get("article_range"),
                    }
                )
                for sec in ch.get("sections", []):
                    nodes.append(
                        {
                            "level": "section",
                            "title": f"第{sec['section_no']}节　{sec['section_title']}",
                            "article_range": sec.get("article_range"),
                        }
                    )
        elapsed = int((time.perf_counter() - t0) * 1000)
        return _tool_result(tool, True, elapsed_ms=elapsed, nodes=nodes)
    except ToolError as exc:
        elapsed = int((time.perf_counter() - t0) * 1000)
        return _error(tool, exc.code, exc.message, elapsed)


def _part_title(part: dict) -> str:
    """编标题；附则（part_no=None）不再出现『第None编』。"""
    part_no = part.get("part_no")
    title = part.get("part_title") or ""
    if part_no is None:
        return title or "附则"
    return f"第{part_no}编　{title}"


def _part_range(part: dict) -> list | None:
    # catalog 已给出 part.article_range；旧实现只从 part.chapters 推，导致第2/3编为 null。
    rng = part.get("article_range")
    if rng:
        return list(rng)
    ranges = [
        ch.get("article_range") for fb in part.get("fenbian", []) for ch in fb.get("chapters", [])
    ] + [ch.get("article_range") for ch in part.get("chapters", []) if ch.get("article_range")]
    if not ranges:
        return None
    return [min(r[0] for r in ranges), max(r[1] for r in ranges)]


# 工具 schema（供 LLM function calling）
TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "search_articles",
            "description": "按自然语言或法律术语检索民法典条文，返回 top-k 条。口语化问题可先自行改写为法律术语再检索。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "检索关键词或问题改写"},
                    "k": {"type": "integer", "description": "返回条数，1-20，默认 5"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_article",
            "description": "按条号精确获取条文全文（label、编章节出处、正文、款、引用）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "article_no": {"type": "integer", "description": "条号，1-1260"},
                },
                "required": ["article_no"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_structure",
            "description": "查看民法典的编/分编/章/节目录与条号区间，用于回答结构类问题。",
            "parameters": {
                "type": "object",
                "properties": {
                    "part_no": {"type": "integer", "description": "编号，可选"},
                    "chapter_no": {"type": "integer", "description": "章号，可选"},
                },
                "required": [],
            },
        },
    },
]


def _as_int_or_none(value) -> int | None:
    """工具入参来自 LLM，可能给字符串：能安全转换才用，否则当作"未指定"。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def dispatch_tool(name: str, args: dict, *, cfg: Config | None = None) -> dict:
    """按工具名分派，未知工具返回 BAD_ARGS。"""
    args = args or {}
    if name == "search_articles":
        return search_articles(
            args.get("query", ""),
            k=int(args.get("k", 5) or 5),
            part_no=_as_int_or_none(args.get("part_no")),
            cfg=cfg,
        )
    if name == "get_article":
        return get_article(args.get("article_no") or 0, cfg=cfg)
    if name == "list_structure":
        return list_structure(
            _as_int_or_none(args.get("part_no")), _as_int_or_none(args.get("chapter_no"))
        )
    return _error("dispatch", ERR_BAD_ARGS, f"未知工具: {name}")
