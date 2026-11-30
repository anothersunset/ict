# -*- coding: utf-8 -*-
"""修复三个题集 xlsx 中的乱码废题（DOC-010 P27 文献页，PDF 文字层损坏产物）。

替换为已验证的真实题：DOC-001 P9《中国高血压防治指南2024》图1
「高血压初步诊断评估简易流程图」四环节。
每个文件先备份为 .bak-fixgarble，再原地替换单元格并回读校验。
"""
import os
import shutil
from pathlib import Path
from openpyxl import load_workbook

BASE = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2]) / "experiment_ingest"

NEW_QUERY = "图中「高血压初步诊断评估简易流程图」依次包含哪四个环节？"
KEY_FACT = "详细了解病史、体格检查、实验室检查、评估靶器官损害"

# (路径, 工作表, 行号, answer列写法)
JOBS = [
    (
        BASE / "eval_sets" / "信息图统计图类_10题.xlsx",
        "评测集", 10,
        f"回答需包含关键事实（{KEY_FACT}）并标注来源页 P9；无来源或环节缺失记 0 分",
    ),
    (
        BASE / "platform_eval" / "r4.xlsx",
        "评测集", 10,
        f"关键事实：{KEY_FACT}｜来源：DOC-001 P9",
    ),
    (
        BASE / "platform_eval" / "智能体21_r4失败重测_1题.xlsx",
        "评测集", 2,
        f"关键事实：{KEY_FACT}｜来源：DOC-001 P9",
    ),
]

for path, sheet, row_no, answer_text in JOBS:
    bak = path.with_suffix(path.suffix + ".bak-fixgarble")
    shutil.copy2(path, bak)
    wb = load_workbook(path)
    ws = wb[sheet]
    ws.cell(row=row_no, column=1, value=NEW_QUERY)
    ws.cell(row=row_no, column=2, value=answer_text)
    wb.save(path)
    wb.close()
    # 回读校验
    wb2 = load_workbook(path, read_only=True, data_only=True)
    ws2 = wb2[sheet]
    q = ws2.cell(row=row_no, column=1).value
    a = ws2.cell(row=row_no, column=2).value
    wb2.close()
    ok = (q == NEW_QUERY) and (KEY_FACT in str(a)) and ("DOC-001 P9" in str(a) or "来源页 P9" in str(a))
    print(("OK  " if ok else "FAIL") + f" {path.name} 第{row_no}行")
    print(f"     query = {q}")
    print(f"     answer= {a}")
    if not ok:
        raise SystemExit(f"校验失败：{path}")
    print(f"     备份: {bak.name}")

print("ALL DONE")
