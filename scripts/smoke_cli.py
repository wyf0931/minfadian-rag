#!/usr/bin/env python3
"""无 UI 跑通一轮问答（供 QA 与 CI 复用）。

用法:
    python scripts/smoke_cli.py "夫妻共同债务怎么认定？"
    python scripts/smoke_cli.py "醉驾判几年"
无 key 时自动 Mock 模式（仍真实执行检索工具）。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.agent import run_turn  # noqa: E402
from app.config import get_config  # noqa: E402


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print('用法: python scripts/smoke_cli.py "<问题>"', file=sys.stderr)
        return 2
    query = " ".join(argv[1:])
    cfg = get_config()
    print(
        f"[mode] {cfg.mode.upper()}"
        + ("（未设置 DEEPSEEK_API_KEY，Mock 模式）" if cfg.mock else "")
    )
    print(f"[query] {query}\n")

    try:
        answer, trace = run_turn(query, cfg=cfg)
    except RuntimeError as exc:
        # QD-09：后端未实现等配置错误要显式报错（非 0 退出），不得伪装成“未检索到”
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 3
    print("[tool trace]")
    for s in trace.steps:
        print(
            f"  step {s['step']}: {s['tool']}({s['args']}) -> ok={s['ok']} "
            f"hits={s['hits']} score={s.get('top_score')} {s['elapsed_ms']}ms"
        )
    if not trace.steps:
        print("  (无工具调用)")

    print(
        f"\n[refused] {answer['refused']}   [steps] {answer['steps']}   "
        f"[citations] {len(answer['citations'])}"
    )
    # ADR-13：模型自声明的结构化引用（无围栏块时为 None/None，仅记账不作门禁）
    print(f"[declared] ids={answer.get('declared_ids')} status={answer.get('declared_status')}")
    if answer.get("error"):
        print(f"[error] {answer['error']}")
    print("\n[answer]")
    print(answer["answer_md"])

    if answer["citations"]:
        print("\n[citations]")
        for c in answer["citations"]:
            print(f"  - {c['article_label']}（{c['context_header']}）: {c['snippet'][:50]}…")

    # 断言：非拒答必须有合法引用
    if not answer["refused"] and not answer["citations"]:
        print("\n[FAIL] 非拒答回答却无引用", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
