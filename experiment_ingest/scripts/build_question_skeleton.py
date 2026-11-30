# -*- coding: utf-8 -*-
"""
生成 40 题问题集骨架 question_set_v0.csv：每个 selected 页至少绑 1 题，
题目文本/标准答案留待 Gold 标注后填写；并预置 3 道跨页结构题示例行。
运行： python experiment_ingest/scripts/build_question_skeleton.py
输出： experiment_ingest/question_set_v0.csv
"""
import os
from pathlib import Path
import csv
import sys

ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2])
ING = ROOT / "experiment_ingest"

TYPE_MAP = {"text_scan": "扫描文字类", "table": "表格信息类",
            "flowchart": "流程图类", "chart": "信息图/统计图类", "infographic": "信息图/统计图类"}


def main():
    src = ING / "assets_manifest_v1.csv"
    if not src.exists():
        src = ING / "assets_manifest_v0.csv"
        print(f"[提示] v1 不存在，回退用 {src.name}")
    rows = list(csv.DictReader(src.open(encoding="utf-8-sig")))
    rows = [r for r in rows if r["selected"] == "selected"]

    out = []
    n = 0
    per_type = {}
    for r in rows:
        qtype = TYPE_MAP.get(r["asset_type"])
        if not qtype:
            continue
        n += 1
        per_type[qtype] = per_type.get(qtype, 0) + 1
        out.append({
            "question_id": f"Q{n:03d}",
            "q_type": qtype,
            "bind_asset_id": r["asset_id"],
            "gold_doc_id": r["doc_id"],
            "gold_page": r["page_no"],
            "structure_question": "是" if qtype == "流程图类" else "待定",
            "cross_page": "否",
            "question_text": "",      # Gold 标注时填写（不得复制答案原句）
            "expected_answer": "",    # Gold 标注时填写
            "gold_evidence": "",      # 至少一段原文证据 + 页码
            "scorer": "", "score": "", "error_type": "",
        })

    # 跨页结构题示例（3 道，Gold 时完善）
    for i, (docs, desc) in enumerate([
        ("DOC-002 p2 + DOC-002 p4", "管理流程图出口 -> 具体管理要求表格"),
        ("DOC-001 p29 + DOC-001 p24", "风险分层流程图 -> 分层标准表格"),
        ("DOC-004 p4 + DOC-004 p14", "运动建议表 -> 运动禁忌证清单"),
    ]):
        n += 1
        out.append({
            "question_id": f"Q{n:03d}", "q_type": "跨页组合", "bind_asset_id": docs,
            "gold_doc_id": docs, "gold_page": "", "structure_question": "是", "cross_page": "是",
            "question_text": f"[跨页示例{ i+1 }] {desc}：……（Gold 时改写为自然问题）",
            "expected_answer": "", "gold_evidence": "须列出全部页证据",
            "scorer": "", "score": "", "error_type": "",
        })

    out_path = ING / "question_set_v0.csv"
    with out_path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(out[0].keys()))
        w.writeheader()
        w.writerows(out)
    print(f"[完成] {len(out)} 题骨架 -> {out_path}")
    print("各类型题数:", per_type, "| 跨页示例 3 题")
    print("注意：题目上限 40，Gold 标注时按最终 40 页清单增删并保持每题绑一页主证据")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
