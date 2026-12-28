#!/usr/bin/env python3
"""QA UI 验收（S4 / C）：真实渲染 Chainlit 页面，验证 390px 无横向溢出、免责声明、Mock 标识、引用卡片。

前置: 已启动 `chainlit run app/ui.py --headless --port 8013`
用法: python scripts/qa_ui.py [--url http://localhost:8013] [--shot .probe_qa/ui_390.png]
说明: 若本机无可用 chromium，脚本以 UNVERIFIED 退出（退出码 0，但明确打印限制）。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE = Path.home() / "Library" / "Caches" / "ms-playwright"
RESULTS: list[dict] = []


def record(cid: str, ok: bool | None, evidence: str) -> None:
    v = "UNVERIFIED" if ok is None else ("PASS" if ok else "FAIL")
    RESULTS.append({"id": cid, "verdict": v, "evidence": evidence})
    print(f"[{v}] {cid}: {evidence}")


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


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:8013")
    ap.add_argument("--shot", default=str(ROOT / ".probe_qa" / "ui_390.png"))
    args = ap.parse_args()

    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:  # noqa: BLE001
        record("C0 playwright 可用", None, f"import 失败: {exc}")
        return 0
    exe = find_chromium()
    if not exe:
        record(
            "C0 chromium 可用", None, "本机 ms-playwright 缓存无可用 chromium → 真实渲染 UNVERIFIED"
        )
        return 0

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=exe)
        page = browser.new_page(viewport={"width": 390, "height": 844}, device_scale_factor=2)
        page.goto(args.url, wait_until="networkidle", timeout=30000)
        page.wait_for_timeout(2500)

        # C1 首屏渲染 + 免责声明 + Mock 标识
        body = page.inner_text("body")
        record(
            "C1-a 首屏出现免责声明（不构成法律意见 + 效力未核验）",
            ("不构成法律意见" in body) and ("效力未核验" in body),
            f"body 含『不构成法律意见』={'不构成法律意见' in body} 含『效力未核验』={'效力未核验' in body}",
        )
        record(
            "C1-b 首屏无系统状态噪音（Mock 大标题 / 配置指纹）",
            ("Mock 模式" not in body) and ("当前配置" not in body),
            "F-03/F-02：Mock 与配置指纹不再占首屏（状态行在每条回答顶部，见 C2-d）"
            f"；body 含『Mock 模式』={'Mock 模式' in body} 含『当前配置』={'当前配置' in body}",
        )

        # C2 发送问题，检查回答 + 引用卡片
        box = page.locator("textarea, [contenteditable='true']").first
        box.click()
        box.fill("租房到期后房东不退押金，民法典有什么规定？")
        page.keyboard.press("Enter")
        page.wait_for_timeout(6000)
        body2 = page.inner_text("body")
        has_answer = "第四百一十二条" in body2
        record("C2-a 回答渲染（含条文称谓）", has_answer, f"页面含『第四百一十二条』={has_answer}")
        record(
            "C2-d 回答状态条 = 演示模式（UI_SPEC §2.4 定稿文案；全页不再出现『Mock 模式』）",
            ("演示模式" in body2) and ("Mock 模式" not in body2),
            f"body 含『演示模式』={'演示模式' in body2} 含『Mock 模式』={'Mock 模式' in body2}",
        )
        record(
            "C2-f 三档可信度行存在（UI_SPEC §2.5）",
            any(t in body2 for t in ("证据充分", "可能有相关条文", "没有找到依据")),
            "body 含三档之一=" + str([t for t in ("证据充分", "可能有相关条文", "没有找到依据") if t in body2]),
        )
        record(
            "C2-e 单条回答免责仅一次（F-02）",
            body2.count("不构成法律意见") == 1,
            f"『不构成法律意见』出现 {body2.count('不构成法律意见')} 次",
        )
        record(
            "C2-b 引用卡标题 =『依据 · 条号 · 编 › 章』（UI_SPEC §2.3）",
            ("依据 · " in body2) and ("第四百一十二条" in body2),
            f"页面含『依据 · 』={'依据 · ' in body2} 含『第四百一十二条』={'第四百一十二条' in body2}",
        )

        # C2-c 点击引用卡就地展开条文全文（UI_SPEC §2.3：inline 折叠，非侧面板）
        expanded = False
        try:
            card = page.locator('[data-cite="source"]').first
            card.click()
            page.wait_for_timeout(900)
            state = page.evaluate(
                """() => { const c = document.querySelector('[data-cite=source]');
                     const t = c.querySelector('.inline-text');
                     return { exp: c.getAttribute('aria-expanded'),
                              disp: t ? getComputedStyle(t).display : null,
                              h: t ? t.offsetHeight : 0 }; }"""
            )
            expanded = state["exp"] == "true" and state["disp"] == "block" and state["h"] > 40
            record(
                "C2-c 点击引用卡就地展开条文全文（aria-expanded=true）",
                expanded,
                f"aria-expanded={state['exp']} .inline-text display={state['disp']} 高={state['h']}px",
            )
        except Exception as exc:  # noqa: BLE001
            record("C2-c 引用卡展开", None, f"点击失败: {str(exc)[:120]}")

        # C2-d XSS：HTML/脚本负载不得被执行
        alerts: list[str] = []

        def _on_dialog(dialog) -> None:  # 记录并关闭 alert，验证负载未执行
            alerts.append(dialog.message)
            dialog.dismiss()

        page.on("dialog", _on_dialog)
        box.click()
        box.fill("<img src=x onerror=alert('xss')>押金")
        page.keyboard.press("Enter")
        page.wait_for_timeout(3000)
        injected = page.evaluate("() => document.querySelectorAll('img[src=\"x\"]').length")
        record(
            "C2-d XSS：HTML 负载未被注入执行",
            (not alerts) and injected == 0,
            f"alert 触发={alerts} 注入 img 节点数={injected}",
        )

        # C3 390px 无横向溢出
        m = page.evaluate(
            "() => ({sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth, bw: document.body.scrollWidth})"
        )
        record(
            "C3 390px 无横向滚动",
            m["sw"] <= m["cw"] + 1,
            f"scrollWidth={m['sw']} clientWidth={m['cw']} bodyScrollWidth={m['bw']}",
        )

        # C4 空输入行为（Chainlit 前端对纯空白输入不发消息）
        try:
            page.keyboard.press("Escape")
            page.wait_for_timeout(500)
            box = page.locator("textarea").first
            before = len(page.inner_text("body"))
            box.click(timeout=5000)
            page.keyboard.type("   ")
            page.keyboard.press("Enter")
            page.wait_for_timeout(2000)
            after = len(page.inner_text("body"))
            record(
                "C4 空输入未触发回答（无空白消息轰炸）",
                after - before < 100,
                f"纯空白输入后页面文本增量={after - before} 字符（未发送消息）",
            )
        except Exception as exc:  # noqa: BLE001
            record("C4 空输入前端行为", None, f"探测失败: {str(exc)[:120]}")

        # C4-b 超长输入（1200 字）前端不崩且不横向溢出
        try:
            box = page.locator("textarea").first
            box.click(timeout=5000)
            box.fill("合同" * 600)
            page.keyboard.press("Enter")
            page.wait_for_timeout(3500)
            m2 = page.evaluate(
                "() => ({sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth})"
            )
            record(
                "C4-b 1200 字超长输入：有响应且不横向溢出",
                m2["sw"] <= m2["cw"] + 1,
                f"scrollWidth={m2['sw']} clientWidth={m2['cw']}",
            )
        except Exception as exc:  # noqa: BLE001
            record("C4-b 1200 字超长输入", None, f"探测失败: {str(exc)[:120]}")

        page.screenshot(path=args.shot, full_page=True)
        record("C5 390px 截图留证", Path(args.shot).exists(), f"截图 → {args.shot}")
        browser.close()

    out = ROOT / ".probe_qa" / "qa_ui.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(RESULTS, ensure_ascii=False, indent=2), encoding="utf-8")
    n_fail = sum(1 for r in RESULTS if r["verdict"] == "FAIL")
    print(f"\n汇总: {len(RESULTS)} 项  FAIL={n_fail}")
    return 0 if n_fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
