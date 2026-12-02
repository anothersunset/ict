# -*- coding: utf-8 -*-
"""
阶段3：工作台历史会话截图
流程：点 Agent 按钮 → 选 agent 26 卡片 → 确定 → 遍历侧栏会话按内容匹配
      → conv 191（急症/癫痫）与 conv 161（体检单/氨氯地平）截图
"""
import pathlib
import time

from playwright.sync_api import sync_playwright

OUT = pathlib.Path(r"D:\htn-agent\docs\evidence\screenshots_v11")
RESULTS = []


def js_click(pg, finder, wait=1800):
    hit = pg.evaluate(finder)
    if hit:
        pg.mouse.click(hit["x"], hit["y"])
        pg.wait_for_timeout(wait)
    return hit


def click_agent_button(pg):
    return js_click(
        pg,
        """() => {
            for (const el of [...document.querySelectorAll('button, [role=button], span, div')]) {
                if (el.offsetParent === null) continue;
                const s = (el.innerText || '').replace(/[\\s\\u3000]/g, '');
                if (s !== 'Agent') continue;
                const r = el.getBoundingClientRect();
                if (r.width > 2 && r.height > 2 && r.y > 400) {
                    const o = {bubbles: true, cancelable: true, clientX: r.x + r.width/2,
                               clientY: r.y + r.height/2, button: 0};
                    el.dispatchEvent(new MouseEvent('mousedown', o));
                    el.dispatchEvent(new MouseEvent('mouseup', o));
                    el.dispatchEvent(new MouseEvent('click', o));
                    return {x: r.x + r.width/2, y: r.y + r.height/2};
                }
            }
            return null;
        }""",
        2200,
    )


def pick_agent_card(pg):
    """点击泛慢性病卡片本体 + 确定（轮询等弹窗渲染）。"""
    card = None
    for _ in range(16):
        card = pg.evaluate(
            """() => {
                const els = [...document.querySelectorAll('div, button')]
                    .filter(e => e.offsetParent !== null);
                for (const e of els) {
                    const s = (e.innerText || '');
                    if (s.includes('泛慢性病') && s.length < 300) {
                        const r = e.getBoundingClientRect();
                        if (r.width > 100 && r.height > 60) {
                            return {x: r.x + r.width/2, y: r.y + 40};
                        }
                    }
                }
                return null;
            }"""
        )
        if card:
            break
        pg.wait_for_timeout(500)
    if not card:
        raise RuntimeError("未找到 agent 26 卡片")
    pg.mouse.click(card["x"], card["y"])
    pg.wait_for_timeout(1200)
    ok = pg.evaluate(
        """() => {
            for (const el of [...document.querySelectorAll('button')]) {
                if (el.offsetParent === null) continue;
                const s = (el.innerText || '').replace(/[\\s\\u3000]/g, '');
                if (s === '确定') {
                    const r = el.getBoundingClientRect();
                    const o = {bubbles: true, cancelable: true, clientX: r.x + r.width/2,
                               clientY: r.y + r.height/2, button: 0};
                    el.dispatchEvent(new MouseEvent('mousedown', o));
                    el.dispatchEvent(new MouseEvent('mouseup', o));
                    el.dispatchEvent(new MouseEvent('click', o));
                    return true;
                }
            }
            return false;
        }"""
    )
    pg.wait_for_timeout(2500)
    return ok


def get_session_buttons(pg):
    return pg.evaluate(
        """() => [...document.querySelectorAll('button')]
            .filter(e => e.offsetParent !== null)
            .map(e => { const r = e.getBoundingClientRect();
                        return {txt: (e.innerText||'').trim().slice(0,30),
                                x: r.x + r.width/2, y: r.y + r.height/2}; })
            .filter(b => b.txt && b.x < 360 && b.y > 120)"""
    )


def body_has(pg, *words):
    t = pg.evaluate("() => document.body.innerText")
    return any(w in t for w in words)


def shot(pg, name):
    pg.wait_for_timeout(600)
    path = OUT / name
    pg.screenshot(path=str(path))
    RESULTS.append(f"✅ {name} ({path.stat().st_size // 1024} KB)")
    print(f"截图: {name} ({path.stat().st_size // 1024} KB)")


def find_and_shot(pg, targets, fname, exclude=None, max_scan=18):
    """遍历侧栏会话，内容命中任一关键词即截图。"""
    seen = set()
    for _ in range(max_scan):
        btns = get_session_buttons(pg)
        target = None
        for b in btns:
            if b["txt"] in seen or b["txt"] == "新对话" or "批量" in b["txt"]:
                continue
            if exclude and any(x in b["txt"] for x in exclude):
                continue
            target = b
            break
        if not target:
            break
        seen.add(target["txt"])
        pg.mouse.click(target["x"], target["y"])
        pg.wait_for_timeout(3200)
        if body_has(pg, *targets):
            shot(pg, fname)
            return True
    return False


def main():
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            str(pathlib.Path(r"D:\pyvision\tmp_pw_profile_nexent")),
            headless=True, channel="msedge", viewport={"width": 1600, "height": 900},
            device_scale_factor=1.5,
        )
        pg = ctx.pages[0] if ctx.pages else ctx.new_page()
        pg.goto("http://localhost:3000/zh/workbench", timeout=30000)
        pg.wait_for_timeout(5500)

        # 1. 选 agent 26
        print("点Agent按钮:", bool(click_agent_button(pg)))
        pg.wait_for_timeout(800)
        pg.screenshot(path=str(OUT / "11_工作台_选择智能体网格.png"))
        RESULTS.append("✅ 11_工作台_选择智能体网格.png")
        print("选卡片+确定:", pick_agent_card(pg))
        pg.wait_for_timeout(1500)

        # 2. 找 conv 191 急症会话（用户消息含'癫痫'）
        ok1 = find_and_shot(pg, ["癫痫持续状态", "立即拨打 120", "癫痫全身抽搐"],
                            "12_工作台会话_急症红线_conv191.png")
        if not ok1:
            RESULTS.append("❌ conv191 未找到")

        # 3. 找 conv 161 体检图会话（含'氨氯地平'或'低钠富钾盐'）
        ok2 = find_and_shot(pg, ["氨氯地平", "低钠富钾盐", "双臂"],
                            "13_工作台会话_体检图双臂压差_conv161.png",
                            exclude=["癫痫"])
        if not ok2:
            RESULTS.append("❌ conv161 未找到")

        ctx.close()

    print("\n===== 汇总 =====")
    for r in RESULTS:
        print(r)


if __name__ == "__main__":
    main()
