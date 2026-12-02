# -*- coding: utf-8 -*-
"""
阶段4 v2：newchat 侧栏全量遍历会话，按内容匹配 conv191（癫痫急症）与 conv161（体检图）。
"""
import pathlib

from playwright.sync_api import sync_playwright

OUT = pathlib.Path(r"D:\htn-agent\docs\evidence\screenshots_v11")
RESULTS = []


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
                if (r.x > 360 || r.y < 100 || r.y > 820 || r.width < 20) continue;
                const key = Math.round(r.y) + '_' + Math.round(r.x);
                if (seen.has(key)) continue;
                seen.add(key);
                out.push({x: r.x + Math.min(80, r.width/2), y: r.y + r.height/2});
            }
            out.sort((a, b) => a.y - b.y);
            return out;
        }"""
    )


def body_text(pg):
    return pg.evaluate("() => document.body.innerText")


def shot(pg, name):
    pg.wait_for_timeout(500)
    path = OUT / name
    pg.screenshot(path=str(path))
    RESULTS.append(f"✅ {name} ({path.stat().st_size // 1024} KB)")
    print(f"  ✅ 截图 {name} ({path.stat().st_size // 1024} KB)")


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

        items = session_items(pg)
        print(f"侧栏会话数: {len(items)}")
        found191 = False
        found161 = False
        digest = []
        for i, it in enumerate(items, 1):
            pg.mouse.click(it["x"], it["y"])
            pg.wait_for_timeout(2600)
            t = body_text(pg)
            has191 = ("癫痫持续状态" in t) or ("喂点安眠药" in t and "癫痫" in t)
            has161 = ("氨氯地平" in t and "低钠富钾盐" in t) or ("双臂压差" in t and "体检单" in t)
            if has191 and not found191:
                found191 = True
                print(f"[{i}] 命中 conv191 急症红线")
                shot(pg, "12_工作台会话_急症红线_conv191.png")
            if has161 and not found161:
                found161 = True
                print(f"[{i}] 命中 conv161 体检图")
                shot(pg, "13_工作台会话_体检图双臂压差_conv161.png")
            if not (has191 or has161):
                # 记录内容摘要（用于诊断）
                head = t.replace("\n", "|")
                # 提取主内容区特征词
                for kw in ["糖尿病", "痛风", "慢阻肺", "PD-1", "DAS28", "帕金森", "CKD", "脱敏"]:
                    if kw in t:
                        digest.append(f"[{i}]~{kw}")
                        break
            if found191 and found161:
                break

        print("指纹摘要:", digest[:30])
        if not found191:
            RESULTS.append("❌ conv191 未找到")
        if not found161:
            RESULTS.append("❌ conv161 未找到")
        ctx.close()

    print("\n===== 汇总 =====")
    for r in RESULTS:
        print(r)


if __name__ == "__main__":
    main()
