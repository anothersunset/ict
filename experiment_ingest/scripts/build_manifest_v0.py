# -*- coding: utf-8 -*-
"""
生成 40 页资产清单机器初选版 assets_manifest_v0.csv。
基于 page_pool.csv 特征 + 人工看图复核结论（2026-11-17）：
- DOC-004 十三个图片页全部为图片化表格/图片化文字，无信息图
- 流程图富集页：DOC-001 p29/p53/p68、DOC-002 p2/p8（扫描版同页配对 DOC-005S p2/p8）
- 信息图/统计图类样本缺口：仅 DOC-006 p6，需补资料或调分层（用户决策）
运行： python experiment_ingest/scripts/build_manifest_v0.py
输出： experiment_ingest/assets_manifest_v0.csv
"""
import os
from pathlib import Path
import csv
import sys

ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2])
POOL = ROOT / "experiment_ingest" / "page_pool.csv"
OUT = ROOT / "experiment_ingest" / "assets_manifest_v0.csv"

# (doc_id, [页码], 初判类型, 真实性, 选择状态, 备注)
SELECTION = [
    # A 扫描文字类候选（11）
    ("DOC-005S", [4, 5, 6, 7, 9, 10, 12, 13], "text_scan", "synthetic_scan", "selected",
     "基层指南扫描版正文页；原生对照 DOC-002 同页"),
    ("DOC-003S", [2, 3, 5, 7], "text_scan", "synthetic_scan", "selected",
     "行业标准扫描版；原生对照 DOC-003 同页"),
    ("DOC-004", [1, 5, 14], "text_scan", "real_image_page", "selected",
     "图片化文字页（标题页/运动注意事项/运动禁忌证）"),
    # B 表格类候选（13）
    ("DOC-004", [3, 4, 6, 7, 8, 9, 10, 11, 12, 13], "table", "real_image_page", "selected",
     "图片化表格：表1/表2运动建议/食物等量交换表系列/酒精交换表"),
    ("DOC-001", [24], "table", "native_text", "selected", "原生表格页（9 表：血压分级/危险分层）"),
    ("DOC-002", [4], "table", "native_text", "selected", "原生表格页（7 表）"),
    ("DOC-003", [4, 6], "table", "native_text", "selected", "行业标准原生表格页"),
    # C 流程图类候选（8）
    ("DOC-001", [29, 53, 68], "flowchart", "native_text", "selected",
     "图4 心血管风险分层流程图 / 图9 CKD治疗流程 / 图10 诊治路径流程图"),
    ("DOC-002", [2, 8], "flowchart", "native_text", "selected",
     "图1 基层防治管理流程图 / 图2 转诊流程图"),
    ("DOC-005S", [2, 8], "flowchart", "synthetic_scan", "selected",
     "与 DOC-002 p2/p8 同页配对的图片化流程图"),
    # D 信息图/统计图候选（2026-11-18 补充后）
    ("DOC-009", [6], "infographic", "native_text", "selected",
     "五角星『成人高血压患者食养原则』信息图（官方一图读懂形态）"),
    ("DOC-001", [14], "infographic", "native_text", "selected",
     "图3 高血压分级和分期干预策略矩阵（颜色图例）+ 图4 短期降压目标"),
    ("DOC-006", [6], "chart", "native_text", "selected", "论文基线特征表页（统计图表页）"),
    ("DOC-009", [19, 20, 21, 22], "infographic", "native_text", "selected",
     "附录3 不同地区食谱示例（健康教育图文页，检验点：图文对应/关键事实）"),
    ("DOC-010", [10], "infographic", "native_text", "pending",
     "患者教育指南图占比最高页，看图后定类"),
    # 待人工确认补充
    ("DOC-003S", [4, 6], "table", "synthetic_scan", "pending",
     "与 DOC-003 p4/p6 同页配对的图片化标准表格，看图后定类"),
    ("DOC-002", [14], "table", "native_text", "pending", "5 表页，备用"),
    ("DOC-001", [22, 23, 25, 26, 60, 66], "table", "native_text", "pending", "备用表格页"),
]


def main():
    pool = {(r["doc_id"], int(r["page_no"])): r for r in csv.DictReader(POOL.open(encoding="utf-8-sig"))}
    rows = []
    for doc_id, pages, atype, origin, status, note in SELECTION:
        for p in pages:
            feat = pool.get((doc_id, p), {})
            asset_id = f"IMG-{doc_id.replace('DOC-', '')}-{p:03d}"
            rows.append({
                "asset_id": asset_id,
                "doc_id": doc_id,
                "page_no": p,
                "asset_type": atype,
                "sample_origin": origin,
                "difficulty": "",          # 人工标注
                "importance": "",          # 人工标注
                "selected": status,        # selected / pending
                "text_chars": feat.get("text_chars", ""),
                "img_area_ratio": feat.get("img_area_ratio", ""),
                "gold_status": "",         # 人工标注进度
                "note": note,
            })
    with OUT.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    n_sel = sum(1 for r in rows if r["selected"] == "selected")
    print(f"[完成] 候选 {len(rows)} 页（selected {n_sel} / pending {len(rows)-n_sel}）-> {OUT}")
    from collections import Counter
    sel = [r for r in rows if r["selected"] == "selected"]
    print("已选页类型分布:", dict(Counter(r["asset_type"] for r in sel)))
    print("目标 40 页：text_scan 10 / table 10 / flowchart 10 / infographic+chart 10")
    n_text = sum(1 for r in sel if r["asset_type"] == "text_scan")
    n_tab = sum(1 for r in sel if r["asset_type"] == "table")
    n_flow = sum(1 for r in sel if r["asset_type"] == "flowchart")
    n_chart = sum(1 for r in sel if r["asset_type"] == "chart")
    print(f"当前: text {n_text} / table {n_tab} / flow {n_flow} / chart {n_chart}")
    print(f"需人工处理: 表格删至10、流程补至10（或调分层）、信息图缺口 {10-n_chart} 页")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
