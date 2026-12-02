# -*- coding: utf-8 -*-
"""
决赛材料·Nexent 平台 UI 截图代拍脚本（只读浏览，不改任何配置）
阶段1：登录 + 智能体列表 + agent 26 编辑页 + tab 结构探测
运行：C:/Users/anoth/AppData/Local/hermes/hermes-agent/venv/Scripts/python.exe scripts/take_ui_shots.py
输出：docs/evidence/screenshots_v11/*.png
"""
import pathlib
import sys
import time

from playwright.sync_api import sync_playwright

BASE = "http://localhost:3000"
OUT = pathlib.Path(r"D:\htn-agent\docs\evidence\screenshots_v11")
OUT.mkdir(parents=True, exist_ok=True)
USER = "tenantadmin@nexent.com"
PWD = "Nexent@123"


def norm(s):
    return (s or "").replace("\u3000", "").replace(" ", "").strip()


def click_text(page, text, timeout=8000):
    """按可见文本点击：只匹配最内层交互元素（button/a/[role=button] 优先，
    避免 event 派发到不持有 onClick 的外层包装 div）。"""
    deadline = time.time() + timeout / 1000
    while time.time() < deadline:
        hit = page.evaluate(
            """(t) => {
                const want = t.replace(/[\\s\\u3000]/g, '');
                const selectors = ['button', 'a', '[role=button]', '[role=tab]', '[role=menuitem]', 'span', 'div'];
                for (const sel of selectors) {
                    const els = [...document.querySelectorAll(sel)];
                    for (const el of els) {
                        if (el.offsetParent === null) continue;
                        const txt = (el.innerText || '').replace(/[\\s\\u3000]/g, '');
                        if (!txt || txt.length > 30) continue;
                        if (txt === want || txt.includes(want)) {
                            const r = el.getBoundingClientRect();
                            if (r.width > 2 && r.height > 2) {
                                const cx = r.x + r.width / 2, cy = r.y + r.height / 2;
                                const opts = {bubbles: true, cancelable: true, clientX: cx, clientY: cy, button: 0};
                                el.dispatchEvent(new MouseEvent('mousedown', opts));
                                el.dispatchEvent(new MouseEvent('mouseup', opts));
                                el.dispatchEvent(new MouseEvent('click', opts));
                                return {x: cx, y: cy, txt: el.innerText, tag: el.tagName};
                            }
                        }
                    }
                }
                return null;
            }""",
            text,
        )
        if hit:
            return hit.get("txt")
        page.wait_for_timeout(300)
    raise RuntimeError(f"未找到可点击文本: {text}")


def shot(page, name):
    page.wait_for_timeout(700)
    path = OUT / name
    page.screenshot(path=str(path), full_page=False)
    print(f"截图: {path.name} ({path.stat().st_size // 1024} KB)")


def goto_ready(page, url, wait_ms=3500):
    page.goto(url, timeout=30000)
    page.wait_for_load_state("domcontentloaded")
    page.wait_for_timeout(wait_ms)


def main():
    profile = pathlib.Path(r"D:\pyvision\tmp_pw_profile_nexent")
    profile.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            str(profile), headless=True, channel="msedge",
            viewport={"width": 1600, "height": 900}, device_scale_factor=1.5,
            locale="zh-CN",
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()

        # ---- 登录 ----
        goto_ready(page, BASE, 4000)
        print("入口标题:", page.title())
        if page.get_by_text("tenantadmin", exact=False).count() == 0 and "login" not in page.url:
            # 可能已带会话
            pass
        # 探测登录墙
        need_login = page.evaluate(
            "() => !!(document.body && document.body.innerText.includes('欢迎使用'))"
        )
        if need_login or "login" in page.url:
            print("登录墙，执行登录…")
            click_text(page, "登录账户")
            # 轮询等表单 input 出现（最多 10s）
            inputs = []
            for _ in range(20):
                page.wait_for_timeout(500)
                inputs = page.evaluate(
                    """() => [...document.querySelectorAll('input')]
                        .filter(e => e.offsetParent !== null)
                        .map(e => ({type: e.type, id: e.id, name: e.name,
                                    x: e.getBoundingClientRect().x,
                                    y: e.getBoundingClientRect().y}))"""
                )
                if inputs:
                    break
            print("可见输入框:", inputs)
            if not inputs:
                raise RuntimeError("登录表单未出现")
            # React 受控组件：必须 focus + keyboard.type（mouse.click 坐标易偏、fill 不触发 onChange）
            page.evaluate("() => { const e=document.querySelector('input#email'); if(e) e.focus(); }")
            page.keyboard.type(USER, delay=20)
            page.evaluate("() => { const e=document.querySelector('input#password'); if(e) e.focus(); }")
            page.keyboard.type(PWD, delay=20)
            print("已填账号与密码")
            page.wait_for_timeout(500)
            click_text(page, "登录")
            # 等登录完成（弹窗消失/跳转）
            for _ in range(16):
                page.wait_for_timeout(500)
                gone = page.evaluate(
                    "() => !document.body.innerText.includes('欢迎使用')"
                )
                if gone:
                    break
            print("登录后 URL:", page.url)
        else:
            print("已登录态, URL:", page.url)

        # ---- 智能体列表 ----
        goto_ready(page, BASE + "/zh/agents", 4000)
        shot(page, "01_智能体列表页.png")

        # ---- agent 26 编辑页 ----
        goto_ready(page, BASE + "/zh/agents/26", 4500)
        shot(page, "02_智能体26编辑页_首屏.png")

        # ---- tab 结构探测（供后续阶段使用）----
        tabs = page.evaluate(
            """() => {
                const cands = [...document.querySelectorAll('[role=tab], .ant-tabs-tab, [class*=tab]')];
                return cands.filter(e => e.offsetParent !== null)
                    .map(e => ({text: (e.innerText||'').trim().slice(0, 20), cls: String(e.className||'').slice(0, 60)}))
                    .filter(t => t.text);
            }"""
        )
        print("编辑页 tab 候选:", tabs[:15])

        page.wait_for_timeout(500)
        ctx.close()
    print("阶段1完成")


if __name__ == "__main__":
    sys.exit(main())
