# -*- coding: utf-8 -*-
"""
决赛材料·Nexent 平台 UI 截图代拍脚本 阶段2（v2）
要点：tab 切换必须用真实鼠标坐标点击（合成事件被 isTrusted 拦），截图前验证 state=active。
"""
import pathlib
import time

from playwright.sync_api import sync_playwright

BASE = "http://localhost:3000"
OUT = pathlib.Path(r"D:\htn-agent\docs\evidence\screenshots_v11")
OUT.mkdir(parents=True, exist_ok=True)
RESULTS = []


def shot(page, name):
    page.wait_for_timeout(700)
    path = OUT / name
    page.screenshot(path=str(path), full_page=False)
    RESULTS.append(f"✅ {name} ({path.stat().st_size // 1024} KB)")
    print(f"截图: {name} ({path.stat().st_size // 1024} KB)")


def click_tab(page, name, timeout=8000):
    """真实鼠标点击 role=tab，并等待 data-state=active 自证成功。"""
    deadline = time.time() + timeout / 1000
    while time.time() < deadline:
        tabs = page.evaluate(
            """() => [...document.querySelectorAll('[role=tab]')]
                .filter(e => e.offsetParent !== null)
                .map(e => { const r = e.getBoundingClientRect();
                    return {txt: (e.innerText||'').trim(), x: r.x + r.width/2, y: r.y + r.height/2,
                            state: e.getAttribute('data-state')}; })"""
        )
        t = next((x for x in tabs if name in x["txt"]), None)
        if t:
            page.mouse.click(t["x"], t["y"])
            page.wait_for_timeout(1500)
            active = page.evaluate(
                """() => [...document.querySelectorAll('[role=tab]:not([data-state=inactive])')]
                    .filter(e => e.offsetParent !== null)
                    .map(e => (e.innerText||'').trim())"""
            )
            if any(name in a for a in active):
                return True
        page.wait_for_timeout(300)
    raise RuntimeError(f"tab 切换失败: {name}")


def click_text(page, text, timeout=8000, wait_ms=1500):
    """可见文本点击：先合成指针序列（对 button 有效），再兜底真实坐标点击。"""
    deadline = time.time() + timeout / 1000
    while time.time() < deadline:
        hit = page.evaluate(
            """(t) => {
                const want = t.replace(/[\\s\\u3000]/g, '');
                const selectors = ['button', 'a', '[role=button]', '[role=menuitem]', 'span', 'div'];
                for (const sel of selectors) {
                    for (const el of [...document.querySelectorAll(sel)]) {
                        if (el.offsetParent === null) continue;
                        const txt = (el.innerText || '').replace(/[\\s\\u3000]/g, '');
                        if (!txt || txt.length > 40) continue;
                        if (txt === want || txt.includes(want)) {
                            const r = el.getBoundingClientRect();
                            if (r.width > 2 && r.height > 2) {
                                return {x: r.x + r.width/2, y: r.y + r.height/2};
                            }
                        }
                    }
                }
                return null;
            }""",
            text,
        )
        if hit:
            page.mouse.click(hit["x"], hit["y"])  # 真实输入事件，isTrusted=true
            page.wait_for_timeout(wait_ms)
            return True
        page.wait_for_timeout(300)
    raise RuntimeError(f"未找到可点击文本: {text}")


def goto_ready(page, url, wait_ms=5000):
    page.goto(url, timeout=30000)
    page.wait_for_load_state("domcontentloaded")
    page.wait_for_timeout(wait_ms)


def ensure_login(page):
    page.goto(BASE + "/zh/workbench", timeout=30000)
    page.wait_for_timeout(3500)
    if page.evaluate("() => document.body.innerText.includes('欢迎使用')"):
        raise RuntimeError("未登录（持久会话失效），先跑阶段1登录")


def close_gen_panel(page):
    """关闭编辑页左侧智能生成面板（若开着）。"""
    try:
        btn = page.evaluate(
            """() => {
                const dlg = document.querySelector('[role=dialog]');
                if (!dlg) return null;
                const cands = [...dlg.querySelectorAll('button')].filter(b => b.offsetParent !== null);
                const c = cands.find(b => (b.getAttribute('aria-label')||'').toLowerCase().includes('close'))
                    || cands.find(b => { const s=(b.innerText||'').trim(); return s === '' && b.querySelector('svg'); });
                if (!c) return null;
                const r = c.getBoundingClientRect();
                return {x: r.x + r.width/2, y: r.y + r.height/2};
            }"""
        )
        if btn:
            page.mouse.click(btn["x"], btn["y"])
            page.wait_for_timeout(900)
            print("已关闭智能生成面板")
    except Exception as e:
        print("关闭面板跳过:", str(e)[:60])


def main():
    with sync_playwright() as p:
        profile = pathlib.Path(r"D:\pyvision\tmp_pw_profile_nexent")
        ctx = p.chromium.launch_persistent_context(
            str(profile), headless=True, channel="msedge",
            viewport={"width": 1600, "height": 900}, device_scale_factor=1.5,
            locale="zh-CN",
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        ensure_login(page)

        def safe(label, fn):
            try:
                fn()
            except Exception as e:
                RESULTS.append(f"❌ {label}: {type(e).__name__}: {str(e)[:70]}")
                print(f"❌ {label}: {str(e)[:100]}")

        # ============ 1. 编辑页：关面板 + 三 tab ============
        def edit_tabs():
            goto_ready(page, BASE + "/zh/agents/26", 5000)
            close_gen_panel(page)
            shot(page, "02_智能体26编辑页_基本设置.png")
            click_tab(page, "工具与技能")
            shot(page, "03_智能体26_工具与技能tab.png")
            # 若工具区有折叠块，展开一张全景
            click_tab(page, "高级设置")
            shot(page, "04_智能体26_高级设置tab.png")
        safe("编辑页三tab", edit_tabs)

        # ============ 2. 版本管理弹窗 ============
        def versions():
            goto_ready(page, BASE + "/zh/agents/26", 4500)
            close_gen_panel(page)
            click_text(page, "版本管理")
            shot(page, "05_智能体26_版本管理.png")
            page.keyboard.press("Escape")
            page.wait_for_timeout(600)
        safe("版本管理", versions)

        # ============ 3. MCP 仓库 ============
        def mcp():
            goto_ready(page, BASE + "/zh/mcp-space", 5000)
            shot(page, "06_MCP仓库页.png")
        safe("MCP仓库", mcp)

        # ============ 4. 知识库（资源管理内 tab）============
        def kb():
            goto_ready(page, BASE + "/zh/resource-manage", 4500)
            try:
                click_tab(page, "知识库")
            except Exception:
                click_text(page, "知识库")
            shot(page, "07_资源管理_知识库tab.png")
        safe("知识库", kb)

        # ============ 5. newchat 直连页 ============
        def newchat():
            goto_ready(page, BASE + "/zh/newchat?agent_id=26", 6500)
            shot(page, "08_newchat直连页_开场白示例题.png")
        safe("newchat直连页", newchat)

        # ============ 6. 驾驶舱 ============
        def cockpit():
            goto_ready(page, "http://localhost:8400", 5000)
            shot(page, "09_驾驶舱_全景.png")
        safe("驾驶舱", cockpit)

        # ============ 7. Neo4j Browser ============
        def neo4j():
            goto_ready(page, "http://localhost:7474", 6000)
            has_login = page.evaluate(
                "() => document.body.innerText.includes('Connect URL') "
                "|| document.body.innerText.includes('Username') "
                "|| document.body.innerText.includes('用户名')"
            )
            if has_login:
                page.evaluate(
                    """() => {
                        const f = [...document.querySelectorAll('input')].filter(e => e.offsetParent !== null);
                        const set = (el, v) => {
                            const d = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), 'value');
                            d.set.call(el, v);
                            el.dispatchEvent(new Event('input', {bubbles: true}));
                        };
                        if (f.length >= 2) { set(f[0], 'neo4j'); set(f[1], 'htn-demo-2026'); }
                    }"""
                )
                page.wait_for_timeout(500)
                click_text(page, "Connect")
                page.wait_for_timeout(4000)
            page.keyboard.type(
                "MATCH (n) RETURN n.graph_version AS v, count(n) AS nodes ORDER BY v", delay=8
            )
            page.wait_for_timeout(600)
            page.keyboard.press("Control+Enter")
            page.wait_for_timeout(6000)
            shot(page, "10_Neo4j图谱版本计数.png")
        safe("Neo4j", neo4j)

        ctx.close()

    print("\n===== 汇总 =====")
    for r in RESULTS:
        print(r)


if __name__ == "__main__":
    main()
