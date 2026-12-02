# -*- coding: utf-8 -*-
"""
阶段6：展开侧栏全部分组（更早等），遍历找 conv161。
匹配词扩：氨氯地平/低钠富钾盐/血钾3.2/加半片。
"""
import pathlib

from playwright.sync_api import sync_playwright

OUT = pathlib.Path(r"D:\htn-agent\docs\evidence\screenshots_v11")

WORDS = ["氨氯地平", "低钠富钾盐", "血钾3.2", "血钾 3.2", "加半片"]


def session_items(pg):
    return pg.evaluate(
        """() => {
            const out = [];
            const seen = new Set();
            for (const e of [...document.querySelectorAll('button, div, li, a, span')]) {
                if (e.offsetParent === null) continue;
                const t = (e.innerText || '').trim();
                if (t !== 'New Conversation') continue;
                const r = e.getBoundingClientRect();
                if (r.x > 360 || r.width < 20) continue;
                const key = Math.round(r.y) + '_' + Math.round(r.x);
                if (seen.has(key)) continue;
                seen.add(key);
                out.push({x: r.x + Math.min(80, r.width/2), y: r.y + r.height/2});
            }
            out.sort((a, b) => a.y - b.y);
            return out;
        }"""
    )


def expand_groups(pg):
    """点击侧栏中的折叠分组头（'更早'等 chevron）。"""
    clicked = pg.evaluate(
        """() => {
            let n = 0;
            for (const e of [...document.querySelectorAll('span, div, button')]) {
                if (e.offsetParent === null) continue;
                const t = (e.innerText || '').trim();
                if (t === '更早' || t === 'Earlier' || t === '昨天') {
                    const r = e.getBoundingClientRect();
                    if (r.y < 600) {
                        const o = {bubbles: true, cancelable: true, clientX: r.x + r.width/2,
                                   clientY: r.y + r.height/2, button: 0};
                        e.dispatchEvent(new MouseEvent('click', o));
                        n++;
                    }
                }
            }
            return n;
        }"""
    )
    pg.wait_for_timeout(1500)
    return clicked


def main():
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            str(pathlib.Path(r"D:\pyvision\tmp_pw_profile_nexent")),
            headless=True, channel="msedge", viewport={"width": 1600, "height": 900},
            device_scale_factor=1.5,
        )
        pg = ctx.pages[0] if ctx.pages else ctx.new_page()
        pg.goto("http://localhost:3000/zh/newchat?agent_id=26", timeout=30000)
        pg.wait_for_timeout(7000)
        print("初始:", len(session_items(pg)))
        print("展开分组:", expand_groups(pg))
        # 滚动加载
        for _ in range(5):
            pg.mouse.move(230, 450)
            for _ in range(3):
                pg.mouse.wheel(0, 1500)
                pg.wait_for_timeout(350)
            pg.wait_for_timeout(1000)
        items = session_items(pg)
        print("展开+滚动后:", len(items))

        found = False
        for i, it in enumerate(items, 1):
            pg.mouse.click(it["x"], it["y"])
            pg.wait_for_timeout(2500)
            t = pg.evaluate("() => document.body.innerText")
            if any(w in t for w in WORDS) and ("体检单" in t or "异常指标" in t):
                print(f"[{i}] 命中 conv161")
                pg.wait_for_timeout(600)
                path = OUT / "13_工作台会话_体检图双臂压差_conv161.png"
                pg.screenshot(path=str(path))
                print("✅ 截图", path.name, path.stat().st_size // 1024, "KB")
                found = True
                break
        if not found:
            print("❌ 仍未找到 conv161（可能不在 UI 列表：分页上限或分组过滤）")
        ctx.close()


if __name__ == "__main__":
    main()
