#!/usr/bin/env python3
"""一条命令构建 FTS5 索引（幂等，原子替换）。

用法:
    python scripts/build_index.py                  # 条粒度（默认，1260 块）
    python scripts/build_index.py --granularity article
    python scripts/build_index.py --granularity kuan   # 未实现 → 明确拒绝（exit 2）
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import get_config  # noqa: E402
from app.index import build  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="构建《民法典》FTS5 索引（条粒度，幂等）")
    ap.add_argument(
        "--granularity",
        choices=["article", "kuan"],
        default="article",
        help="检索粒度：MVP 仅实现 article（1 条 1 块）；kuan（款级 888 块）未实现，见 DEC-01",
    )
    args = ap.parse_args(argv)
    if args.granularity != "article":
        # 不假装支持：显式拒绝，避免"静默按条级构建"
        print(
            "[build_index] FAIL --granularity kuan 未实现：MVP 仅支持条粒度 article"
            "（ADR-02 / DEC-01：条级与款级择一，勿混用），已拒绝构建。",
            file=sys.stderr,
        )
        return 2

    cfg = get_config()
    print(f"[build_index] target db = {cfg.db_path}")
    try:
        summary = build(cfg.db_path, verbose=True)
    except AssertionError as exc:
        print(f"[build_index] FAIL 基线断言未通过: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001
        print(f"[build_index] FAIL {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print(f"[build_index] summary = {summary}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
