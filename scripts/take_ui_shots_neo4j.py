# -*- coding: utf-8 -*-
"""单独重拍 Neo4j Browser 图谱版本计数截图。"""
import pathlib
import time

from playwright.sync_api import sync_playwright

OUT = pathlib.Path(r"D:\htn-agent\docs\evidence\screenshots_v11")


def click_exact(page, text, timeout=8000, wait_ms=1500):
    """精确全等文本点击（真实鼠标），不误命中'Connect with SSO'。"""
    deadline = time.time() + timeout / 1000
    while time.time() < deadline:
        hit = page.evaluate(
            """(t) => {
                const want = t.replace(/[\\s\\u3000]/g, '');
                for (const sel of ['button', 'a', '[role=button]', 'span', 'div']) {
                    for (const el of [...document.querySelectorAll(sel)]) {
                        if (el.offsetParent === null) continue;
                        const txt = (el.innerText || '').replace(/[\\s\\u3000]/g, '');
                        if (txt !== want) continue;
                        const r = el.getBoundingClientRect();
                        if (r.width > 2 && r.height > 2) return {x: r.x + r.width/2, y: r.y + r.height/2};
                    }
                }
                return null;
            }""",
            text,
        )
        if hit:
            page.mouse.click(hit["x"], hit["y"])
            page.wait_for_timeout(wait_ms)
            return True
        page.wait_for_timeout(300)
    raise RuntimeError(f"未找到: {text}")


def main():
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            str(pathlib.Path(r"D:\pyvision\tmp_pw_profile_nexent")),
            headless=True, channel="msedge",
            viewport={"width": 1600, "height": 900}, device_scale_factor=1.5,
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto("http://localhost:7474", timeout=30000)
        page.wait_for_timeout(6000)

        # 登录（若弹窗在）——按 aria-label 精确定位三个字段
        need = page.evaluate("() => document.body.innerText.includes('Connect to instance')")
        if need:
            page.evaluate(
                """() => {
                    const set = (el, v) => {
                        const d = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), 'value');
                        d.set.call(el, v);
                        el.dispatchEvent(new Event('input', {bubbles: true}));
                    };
                    for (const el of [...document.querySelectorAll('input')]) {
                        const a = el.getAttribute('aria-label') || '';
                        if (a === 'Connection URL' && el.value !== 'localhost:7687') set(el, 'localhost:7687');
                        else if (a === 'Database user' && el.value !== 'neo4j') set(el, 'neo4j');
                        else if (a === 'Password') set(el, 'htn-demo-2026');
                    }
                }"""
            )
            page.wait_for_timeout(500)
            click_exact(page, "Connect")
            page.wait_for_timeout(4500)
            print("已点 Connect，弹窗消失?", not page.evaluate(
                "() => document.body.innerText.includes('Connect to instance')"))

        # 关引导弹窗（Dismiss）
        try:
            click_exact(page, "Dismiss", timeout=4000)
            page.wait_for_timeout(800)
            print("已关引导弹窗")
        except Exception:
            print("无引导弹窗")

        # 点顶部 $ 命令框：找含 $ 前缀的编辑器容器（CodeMirror）
        cm = page.evaluate(
            """() => {
                const cands = [...document.querySelectorAll('.CodeMirror, [class*=cm-editor]')]
                    .filter(e => e.offsetParent !== null);
                // 取最靠上、最靠左的（顶部命令栏）
                cands.sort((a, b) => {
                    const ra = a.getBoundingClientRect(), rb = b.getBoundingClientRect();
                    return (ra.y + ra.x) - (rb.y + rb.x);
                });
                if (!cands.length) return null;
                const r = cands[0].getBoundingClientRect();
                return {x: r.x + 60, y: r.y + r.height / 2};
            }"""
        )
        print("命令框:", cm)
        if cm:
            page.mouse.click(cm["x"], cm["y"])
            page.wait_for_timeout(800)
        page.keyboard.type(
            "MATCH (n) RETURN n.graph_version AS v, count(n) AS nodes ORDER BY v", delay=8
        )
        page.wait_for_timeout(600)
        page.keyboard.press("Control+Enter")
        page.wait_for_timeout(8000)
        path = OUT / "10_Neo4j图谱版本计数.png"
        page.screenshot(path=str(path))
        print("截图:", path, path.stat().st_size // 1024, "KB")
        ctx.close()


if __name__ == "__main__":
    main()
