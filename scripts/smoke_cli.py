#!/usr/bin/env python3
"""无 UI 跑通一轮问答（供 QA 与 CI 复用）。

用法::

    python scripts/smoke_cli.py "夫妻共同债务怎么认定？"
    python scripts/smoke_cli.py "醉驾判几年"
    python scripts/smoke_cli.py --mock "夫妻共同债务怎么认定？"

默认口径：无 ``DEEPSEEK_API_KEY``（含仓库 ``.env``）时自动 Mock 模式（仍真实执行
检索工具）。``--mock`` 显式强制离线：行为等价于清空 ``DEEPSEEK_API_KEY``，即使
仓库 ``.env`` 里存在真实 key 也不会发起上游调用（QA/CI 复跑用，见 QA_SMOKE_R4 O-1）。
"""

from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.agent import run_turn  # noqa: E402
from app.config import get_config  # noqa: E402

USAGE = """用法: python scripts/smoke_cli.py [--mock] "<问题>"

选项:
  --mock        强制离线 Mock 模式：等价于清空 DEEPSEEK_API_KEY，
                忽略仓库 .env 里的真实 key（不会发起任何上游 API 调用）；
                检索工具仍真实执行。默认行为不变：按 .env/环境变量自动判定。
  -h, --help    显示本帮助。

示例:
  QA_MODE 建议显式离线：python scripts/smoke_cli.py --mock "夫妻共同债务怎么认定？"
"""


def main(argv: list[str]) -> int:
    force_mock = False
    query_parts: list[str] = []
    for arg in argv[1:]:
        if arg in ("-h", "--help"):
            print(USAGE, end="")
            return 0
        if arg == "--mock":
            force_mock = True
        else:
            query_parts.append(arg)
    if not query_parts:
        print(USAGE, end="", file=sys.stderr)
        return 2
    query = " ".join(query_parts)
    cfg = get_config()
    if force_mock:
        # 与清空 DEEPSEEK_API_KEY 等价：只影响 mode/mock，其余配置保持不变
        cfg = replace(cfg, api_key="")
    print(
        f"[mode] {cfg.mode.upper()}"
        + (
            "（--mock 强制离线 Mock 模式，忽略 .env 真实 key）"
            if force_mock
            else ("（未设置 DEEPSEEK_API_KEY，Mock 模式）" if cfg.mock else "")
        )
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
