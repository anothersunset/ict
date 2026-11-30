# -*- coding: utf-8 -*-
"""
生成最终 40 页资产清单 assets_manifest_v1.csv（模拟人工选页确认版，2026-11-18）。
依据：全部候选页渲染浏览后的删留决策 + 难度/重要性标注。
规则：四类各 10 页；跨类微调已记录在 note；同质页（DOC-004 蔬菜/水果/坚果、DOC-009 p22 纯延续页）剔除并在 note 说明。
运行： python experiment_ingest/scripts/build_manifest_v1.py
输出： experiment_ingest/assets_manifest_v1.csv
"""
import os
from pathlib import Path
import csv
import sys

ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2])
ING = ROOT / "experiment_ingest"
OUT = ING / "assets_manifest_v1.csv"

# (doc_id, page, type, origin, difficulty, importance, note)
ROWS = [
    # ---- A 扫描文字类 10 ----
    ("DOC-005S", 4, "text_scan", "synthetic_scan", "medium", "normal", "基层指南双栏正文页"),
    ("DOC-005S", 6, "text_scan", "synthetic_scan", "medium", "important", "运动指导文字（与图像chunk运动建议同主题）"),
    ("DOC-005S", 9, "text_scan", "synthetic_scan", "medium", "important", "双栏文字+黄色底表格混排（随访频次）"),
    ("DOC-005S", 10, "text_scan", "synthetic_scan", "medium", "important", "双栏文字+随访内容表混排"),
    ("DOC-005S", 13, "text_scan", "synthetic_scan", "medium", "normal", "双栏文字+结构图混排"),
    ("DOC-003S", 3, "text_scan", "synthetic_scan", "medium", "important", "行业标准：术语与血压测量要求"),
    ("DOC-003S", 5, "text_scan", "synthetic_scan", "medium", "important", "行业标准：管理要求条文"),
    ("DOC-004", 1, "text_scan", "real_image_page", "medium", "important", "标题页+营养指导原则（真实图片型文字页）"),
    ("DOC-004", 5, "text_scan", "real_image_page", "medium", "important", "运动注意事项文字页（真实图片型）"),
    ("DOC-004", 14, "text_scan", "real_image_page", "medium", "high", "运动训练禁忌证13条（真实图片型，安全关键）"),
    # ---- B 表格类 10 ----
    ("DOC-004", 3, "table", "real_image_page", "medium", "important", "表1 常见食物举例（真实图片化表格）"),
    ("DOC-004", 4, "table", "real_image_page", "hard", "high", "表2 高血压患者运动建议（核心表格，行列嵌套）"),
    ("DOC-004", 6, "table", "real_image_page", "medium", "normal", "谷薯类等量交换表（真实图片化）"),
    ("DOC-004", 9, "table", "real_image_page", "medium", "normal", "肉类等量交换表（真实图片化）"),
    ("DOC-004", 11, "table", "real_image_page", "medium", "normal", "大豆乳及制品交换表（真实图片化）"),
    ("DOC-004", 12, "table", "real_image_page", "medium", "important", "调味料盐含量交换表（限盐安全相关）"),
    ("DOC-004", 13, "table", "real_image_page", "medium", "important", "酒精等量交换表（限酒安全相关）"),
    ("DOC-001", 24, "table", "native_text", "easy", "high", "原生表格页（血压分级/危险分层等9表，原生对照）"),
    ("DOC-002", 4, "table", "native_text", "easy", "important", "原生表格页（7表：随访管理，原生对照）"),
    ("DOC-003", 4, "table", "native_text", "easy", "important", "行业标准原生表格页（原生对照）"),
    # ---- C 流程图类 10 ----
    ("DOC-001", 29, "flowchart", "native_text", "hard", "high", "图4 心血管风险分层流程图（原生矢量）"),
    ("DOC-001", 53, "flowchart", "native_text", "hard", "high", "图9 高血压合并CKD治疗流程（原生矢量）"),
    ("DOC-001", 68, "flowchart", "native_text", "hard", "high", "图10 诊治路径流程图（原生矢量）"),
    ("DOC-001", 9, "flowchart", "native_text", "medium", "important", "鉴别诊断/评估流程竖图（新增，看图确认）"),
    ("DOC-001", 11, "flowchart", "native_text", "medium", "important", "难治性高血压治疗路径图（新增，看图确认）"),
    ("DOC-002", 2, "flowchart", "native_text", "medium", "high", "图1 基层高血压防治管理流程图（原生）"),
    ("DOC-002", 8, "flowchart", "native_text", "medium", "high", "图2 基层高血压转诊流程图（原生）"),
    ("DOC-005S", 2, "flowchart", "synthetic_scan", "hard", "high", "与DOC-002 p2同页配对的图片化流程图"),
    ("DOC-005S", 8, "flowchart", "synthetic_scan", "hard", "high", "与DOC-002 p8同页配对的图片化流程图"),
    ("DOC-010", 10, "flowchart", "native_text", "medium", "important", "患者教育指南诊断思路流程图（从信息图类挪入，看图确认）"),
    # ---- D 信息图/统计图类 10 ----
    ("DOC-009", 6, "infographic", "native_text", "medium", "high", "图2 成人高血压患者食养原则五角星信息图（官方一图读懂形态）"),
    ("DOC-001", 14, "infographic", "native_text", "hard", "high", "图3 分级分期干预策略矩阵（颜色图例）+图4 短期降压目标"),
    ("DOC-009", 19, "infographic", "native_text", "medium", "normal", "附录3 华北地区食谱示例开头（健康教育图文页）"),
    ("DOC-009", 20, "infographic", "native_text", "medium", "normal", "华北地区一周食谱示例表（图文页）"),
    ("DOC-009", 21, "infographic", "native_text", "medium", "normal", "食谱示例表延续（图文页）"),
    ("DOC-009", 23, "infographic", "native_text", "medium", "normal", "华北一周食谱表（续，图文页）"),
    ("DOC-009", 24, "infographic", "native_text", "medium", "important", "西北地区饮食特点介绍+食谱表（文字+表组合页）"),
    ("DOC-009", 25, "infographic", "native_text", "medium", "normal", "西北地区一周食谱表（图文页）"),
    ("DOC-010", 27, "infographic", "native_text", "medium", "normal", "患者教育指南尾页（备用图文页）"),
    ("DOC-006", 6, "chart", "native_text", "medium", "important", "论文研究对象基线特征统计表页"),
]

DOC_FILES = {
    "DOC-001": "中国高血压防治指南_2024年修订版.pdf",
    "DOC-002": "国家基层高血压防治管理指南_2025版.pdf",
    "DOC-003": "WS_T_872-2025_基层医疗卫生机构高血压防治管理标准.pdf",
    "DOC-003S": "synthetic_scan/synthetic_scan_WS_T_872_扫描版.pdf",
    "DOC-004": "高血压营养和运动指导原则_2024年版.pdf",
    "DOC-005S": "synthetic_scan/synthetic_scan_基层指南2025_扫描版.pdf",
    "DOC-006": "真实样本_界首市高血压服药研究_ChinaXiv.pdf",
    "DOC-009": "成人高血压食养指南_2023年版_卫健委发布.pdf",
    "DOC-010": "中国高血压患者教育指南_2014_中华医学会.pdf",
}


def main():
    pool = {}
    pp = ING / "page_pool.csv"
    if pp.exists():
        for r in csv.DictReader(pp.open(encoding="utf-8-sig")):
            pool[(r["doc_id"], int(r["page_no"]))] = r

    rows = []
    for doc_id, page, atype, origin, diff, imp, note in ROWS:
        feat = pool.get((doc_id, page), {})
        asset_id = f"IMG-{doc_id.replace('DOC-', '')}-{page:03d}"
        rows.append({
            "asset_id": asset_id,
            "doc_id": doc_id,
            "file": DOC_FILES.get(doc_id, ""),
            "page_no": page,
            "asset_type": atype,
            "sample_origin": origin,
            "difficulty": diff,
            "importance": imp,
            "selected": "selected",
            "text_chars": feat.get("text_chars", ""),
            "img_area_ratio": feat.get("img_area_ratio", ""),
            "gold_status": "",
            "note": note,
        })

    with OUT.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    from collections import Counter
    print(f"[完成] {len(rows)} 页 -> {OUT}")
    print("类型分布:", dict(Counter(r["asset_type"] for r in rows)))
    print("难度分布:", dict(Counter(r["difficulty"] for r in rows)))
    print("重要性分布:", dict(Counter(r["importance"] for r in rows)))
    print("文档分布:", dict(Counter(r["doc_id"] for r in rows)))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
