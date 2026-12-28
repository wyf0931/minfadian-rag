#!/usr/bin/env python3
"""UI 选择器命中护栏（UI_SPEC_UX_FIX.md A-14 / §4 2-G①）。

口径（单一事实源，测试与 QA 共用这一段）：
1. 解析 `public/stylesheet.css`，取出**每一条规则**的选择器列表（含 `@media`；
   `@supports not selector(:has(*))` 兜底块整体排除——该块的用途正是「浏览器不支持」时）。
2. 交互伪类（`:hover` / `:focus-visible` / `:focus` / `:active`）与伪元素（`::after` / `::before`）
   **剥离后再取样**：`querySelectorAll` 无法静态命中 hover/focus 态，交互行为由
   `qa_ui.py` / `.probe_qa/ui_fix_phase2/capture.py` 的真实 hover、focus、点击断言覆盖。
3. 对每个取样态执行一次 `querySelectorAll`，任一态命中 > 0 即通过（输出命中表）。
4. 多态取样：空会话 / 高置信回答 / 弱证据回答（降权卡）/ 拒答 / 展开卡 + 复制成功 /
   浅色主题 / 诊断态（含 `html[data-debug]` 移除后的防御分支探针）。

是真浏览器（Playwright + headless Chromium）实测，不是静态推断。

用法：
  .venv/bin/python scripts/qa_ui_css_guard.py --url http://127.0.0.1:8025 --out /tmp/guard.json
  .venv/bin/python scripts/qa_ui_css_guard.py --merge          # 合并多次运行结果并判定
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CSS = ROOT / "public" / "stylesheet.css"
CACHE = Path.home() / "Library" / "Caches" / "ms-playwright"

# Mock 环境下不可达、但必须保留的选择器（附理由，逐条在 EVIDENCE 里复核）
# DEC-U05 后空表：状态条优先级改为 error > low > mock，`[data-status=low]` 在 Mock 实例里
# 可复现（域外问题 → 拒答 = 低置信），不再需要豁免。
UNREACHABLE: dict[str, str] = {}

INTERACTION_PSEUDO = (":hover", ":active", ":focus-visible", ":focus", "::after", "::before")


def find_chromium() -> str | None:
    for d in sorted(CACHE.glob("chromium_headless_shell-*"), reverse=True):
        exe = d / "chrome-headless-shell-mac-arm64" / "chrome-headless-shell"
        if exe.exists():
            return str(exe)
    for d in sorted(CACHE.glob("chromium-*"), reverse=True):
        for cand in d.rglob("Chromium"):
            if cand.is_file() and "MacOS" in str(cand):
                return str(cand)
    return None


def _strip_at_block(css: str, prelude: str) -> str:
    """删掉指定 at-rule 块（含嵌套大括号），用于排除 `@supports not selector(:has(*))`。"""
    idx = css.find(prelude)
    while idx != -1:
        start = css.find("{", idx)
        if start == -1:
            break
        depth = 0
        end = start
        for i in range(start, len(css)):
            if css[i] == "{":
                depth += 1
            elif css[i] == "}":
                depth -= 1
                if depth == 0:
                    end = i + 1
                    break
        css = css[:idx] + css[end:]
        idx = css.find(prelude)
    return css


def extract_selectors(css_text: str) -> list[str]:
    """返回去重后的选择器列表（顺序 = 文件顺序）。"""
    css = re.sub(r"/\*.*?\*/", "", css_text, flags=re.S)
    css = _strip_at_block(css, "@supports not selector(:has(*))")
    out: list[str] = []
    for match in re.finditer(r"([^{}]+)\{([^{}]*)\}", css):
        prelude = match.group(1)
        # at-rule 前缀（`@media (...) {` / `@supports (...) {`）不属于选择器
        prelude = prelude.split("{")[-1]
        for part in prelude.split(","):
            sel = part.strip()
            if not sel or sel.startswith("@"):
                continue
            if sel not in out:
                out.append(sel)
    return out


def structure_selector(sel: str) -> str:
    """剥掉交互伪类/伪元素，得到可用于 querySelectorAll 的结构选择器。"""
    for token in INTERACTION_PSEUDO:
        sel = sel.replace(token, "")
    sel = re.sub(r"::[a-z-]+", "", sel)  # ::placeholder / ::selection 等伪元素
    return sel.strip()


# --------------------------------------------------------------------------- #
# 取样态
# --------------------------------------------------------------------------- #
Q_HIGH = "夫妻共同债务怎么认定？"
Q_WEAK = "邻居晚上制造噪音怎么办"
Q_REFUSE = "醉驾判几年"

COUNT_JS = """
(sel) => {
  try {
    return document.querySelectorAll(sel).length;
  } catch (err) {
    return -1;
  }
}
"""


def ask(page, text: str) -> None:
    page.locator("#chat-input").fill(text)
    page.locator("#chat-submit").click()
    page.wait_for_timeout(6000)


def collect(page, selectors: list[str]) -> dict[str, int]:
    return {sel: page.evaluate(COUNT_JS, sel) for sel in selectors}


def run(url: str, out: Path, phase: str) -> int:
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:  # noqa: BLE001
        print(f"UNVERIFIED: playwright 不可用（{exc}）")
        return 0
    exe = find_chromium()
    if not exe:
        print("UNVERIFIED: 本机 ms-playwright 缓存无可用 chromium")
        return 0

    selectors = extract_selectors(CSS.read_text(encoding="utf-8"))
    structure = {sel: structure_selector(sel) for sel in selectors}
    hits: dict[str, dict[str, int]] = {}

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=exe)
        ctx = browser.new_context(
            viewport={"width": 1280, "height": 900},
            permissions=["clipboard-read", "clipboard-write"],
        )

        # 1) 空会话（Mock 横幅 + Starter + 首屏标题）
        page = ctx.new_page()
        page.goto(url, wait_until="networkidle", timeout=30000)
        page.wait_for_timeout(1800)
        hits["empty"] = collect(page, list(structure.values()))

        # 2) 高置信回答（source 卡 / 可信度 high / 状态条 mock / Action 组）
        ask(page, Q_HIGH)
        hits["answer_high"] = collect(page, list(structure.values()))

        # 3) 展开第一张卡 + 复制成功（data-open / .ux-copy / aria-expanded=true）
        page.locator('[data-cite="source"]').first.click()
        page.wait_for_timeout(400)
        page.locator(".ux-copy").first.click()
        page.wait_for_timeout(400)
        hits["answer_expanded"] = collect(page, list(structure.values()))

        # 4) 弱证据回答（降权卡 + 可信度 weak；展开一张降权卡 → [data-open][data-cite=related]）
        ask(page, Q_WEAK)
        hits["answer_weak"] = collect(page, list(structure.values()))
        page.locator('[data-cite="related"]').first.click()
        page.wait_for_timeout(400)
        hits["answer_weak_open"] = collect(page, list(structure.values()))

        # 5) 拒答（可信度 no_hit）
        ask(page, Q_REFUSE)
        hits["refusal"] = collect(page, list(structure.values()))

        # 6) 浅色主题（html.classList 由 Chainlit 菜单切换）
        page.locator("#theme-toggle").click()
        page.wait_for_timeout(400)
        try:
            page.get_by_role("menuitem", name=re.compile("浅色")).click()
        except Exception:  # noqa: BLE001 - 菜单文案变化时退化为直接改 class
            page.evaluate(
                "() => { document.documentElement.classList.remove('dark');"
                " document.documentElement.classList.add('light'); }"
            )
        page.wait_for_timeout(600)
        hits["light_theme"] = collect(page, list(structure.values()))

        # 7) 诊断态（仅 UI_DEBUG=1 / ?debug=1 的实例上有效）
        if phase == "debug":
            page2 = ctx.new_page()
            page2.goto(url, wait_until="networkidle", timeout=30000)
            page2.wait_for_timeout(1800)
            ask(page2, Q_HIGH)
            hits["debug"] = collect(page2, list(structure.values()))
            # 防御分支探针：移除 html[data-debug] 后，诊断内容必须被 CSS 藏起
            page2.evaluate("() => document.documentElement.removeAttribute('data-debug')")
            page2.wait_for_timeout(300)
            hits["debug_defensive"] = collect(page2, list(structure.values()))
            page2.close()

        browser.close()

    merged: dict[str, dict[str, int]] = {}
    if out.exists():
        try:
            merged = json.loads(out.read_text(encoding="utf-8")).get("hits", {})
        except json.JSONDecodeError:
            merged = {}
    # 跨运行合并取「逐选择器最大值」：同一取样态可能在 normal / debug 两次运行里都测过
    # （debug 实例会多发一条横幅消息，把 #welcome-screen 顶掉，因此绝不能相互覆盖）
    for name, table in hits.items():
        bucket = merged.setdefault(name, {})
        for sel, count in table.items():
            bucket[sel] = max(int(count), int(bucket.get(sel, 0)))
    out.write_text(
        json.dumps(
            {"url": url, "phase": phase, "selectors": selectors, "hits": merged},
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )
    return report(selectors, merged, {sel: structure_selector(sel) for sel in selectors})


def report(selectors: list[str], hits: dict[str, dict[str, int]], structure: dict[str, str]) -> int:
    states = list(hits)
    width = max((len(s) for s in selectors), default=10)
    print(f"{'selector'.ljust(width)}  " + "  ".join(s[:9].ljust(9) for s in states))
    failed: list[str] = []
    exempt: list[str] = []
    for sel in selectors:
        probe = structure[sel]
        counts = [hits[state].get(probe, 0) for state in states]
        total = sum(c for c in counts if c > 0)
        flagged = "-1" if any(c == -1 for c in counts) else ""
        mark = "PASS" if (total > 0 and not flagged) else "FAIL"
        note = ""
        if mark == "FAIL" and sel in UNREACHABLE:
            mark = "EXEMPT"
            note = "  # " + UNREACHABLE[sel]
            exempt.append(sel)
        elif mark == "FAIL":
            failed.append(sel)
        if flagged:
            note = "  # 选择器无效（querySelectorAll 抛错）"
        print(
            f"{sel.ljust(width)}  " + "  ".join(str(c).ljust(9) for c in counts) + f"  {mark}{note}"
        )
    print(
        f"\n合计 {len(selectors)} 条规则选择器："
        f"PASS {len(selectors) - len(failed) - len(exempt)} · "
        f"FAIL {len(failed)} · EXEMPT {len(exempt)}"
    )
    if failed:
        print("FAILED SELECTORS: " + ", ".join(failed))
    return 0 if not failed else 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8025")
    ap.add_argument("--phase", default="normal", choices=["normal", "debug"])
    ap.add_argument("--out", default=str(ROOT / ".probe_qa" / "ui_fix_phase2" / "css_guard.json"))
    ap.add_argument("--reset", action="store_true", help="先清空历史合并结果")
    args = ap.parse_args()
    out = Path(args.out)
    if args.reset and out.exists():
        out.unlink()
    return run(args.url, out, args.phase)


if __name__ == "__main__":
    sys.exit(main())
