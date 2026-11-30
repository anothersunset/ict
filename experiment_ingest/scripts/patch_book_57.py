# -*- coding: utf-8 -*-
"""一次性文档补丁：向实验书 V1.1 第五章末尾插入 5.7 落地实施版（E4 路由器 v1.0）。

幂等：若已存在 5.7 标题则跳过。
"""
import os
import sys
from pathlib import Path

BOOK = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2]) / "docs/experiment/多模态入库实验方案_V1.1.md"
ANCHOR = "# 6. 评价指标与计算口径"
TITLE = "## 5.7 落地实施版：E4 路由器 v1.0（2026-11-20 实施记录）"

SECTION = """## 5.7 落地实施版：E4 路由器 v1.0（2026-11-20 实施记录）

**实施产物**：`experiment_ingest/scripts/e4_route.py`（可解释规则版）→
`routes_v1.csv`（40 页精选池路由）+ `routes_pool.csv`（279 页全池扩展扫描）。

**特征实现（对照 5.2）**：
- Q（转写可表达度）实测回填：VLM 转写文本中文占比；表格/图表类页改用数字证据
  （≥15 个数字视作结构保真，数字为主是表格页正常形态）；
- L（关键含义对空间布局的依赖）按页型静态赋值：flowchart 0.8 > chart/infographic 0.6 >
  table 0.5 > text_scan 0.2；
- V（重要性）人工标注三档 0.9/0.6/0.3；T（审核耗时分钟）按页型 5~20。

**路由规则（对照 5.3，v1 修订）**：
1. **BLOCK**：实测中文占比 < 阈值（文字类 0.25 / 表格类 0.20）→ 判乱码死页，
   禁止入库与出题（来源：r4-Q9 乱码事故，agent 空探索 17 分钟）；
2. **native_text 页强制 E2**：文字轨已有内容不走 E3
   （实证：r3 肌无力题 E2 六胜一负，E3 的 CLIP 未检到文字层可覆盖的页）；
3. L ≥ 0.7 的扫描页 → E3 图像 chunk（保留视觉检索）；
4. 表格类转写可表达（中文 ≥ 0.25）→ E2；
5. Q 低 V 高 → REVIEW 人工；Q 低 V 低 → HOLD 暂缓。

**审核优先级（对照 5.4）**：Priority = V × L × dQ / max(T, 0.1)，
三档预算（25%/50%/100%，按可审核页耗时总和）贪心选取：
40 页池实测 25% 预算（122 分钟）入选 9 页、50%（245 分钟）20 页、100%（490 分钟）39 页。

**回代仿真（40 题，防失真口径见 5.6）**：

| 策略 | 质量 | 每题时延 |
|---|---|---|
| 全 E2 | 0.915 | 120s |
| 全 E3 | 0.950 | 426s |
| **E4 路由器 v1（时间优先）** | **0.924** | **136s** |
| 神谕上界（逐题取最优，事后可知） | 0.997 | - |

v1 取时间优先取向：BLOCK 拦截 1 题、E2 37 页、E3 2 页，质量与全 E2 相当且拦掉死题。
**参数旋钮**：L_BY_TYPE 阈值控制 E2↔E3 配比——把 infographic 的 L 从 0.6 上调至 0.7
即可将 r4 信息图页推向 E3（质量向 0.95 逼近，时延相应上升），按业务对时延的容忍度调节。

**OS 调度类比**（设计参考）：页=作业；BLOCK=拒绝调度；native_text 强制 E2=短作业优先；
E3 慢轨=高代价系统调用仅在高价值页使用；三档预算=CPU fair-share；
审核置顶=优先级队列；页缓存=TLB；看护器=watchdog timer。

**防失真声明**：回代质量使用各题观测分（单次运行噪声约 ±0.2）仅作评估；
路由决策本身只依赖路由前可得特征。神谕上界为事后可知信息，不可作为可达目标。

"""


def main() -> int:
    md = BOOK.read_text(encoding="utf-8")
    if TITLE in md:
        print("5.7 已存在，跳过")
        return 0
    i = md.find(ANCHOR)
    if i < 0:
        print("锚点未找到，中止")
        return 1
    md = md[:i] + SECTION + md[i:]
    BOOK.write_text(md, encoding="utf-8")
    print("5.7 已插入，新长度:", len(md))
    return 0


if __name__ == "__main__":
    sys.exit(main())
