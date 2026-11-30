# -*- coding: utf-8 -*-
"""向汇总 xlsx 追加「补测对账」工作表：10 个 1~2 题补测任务的完整去向。"""
import os
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.styles import Font, PatternFill

XLSX = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2]) / "experiment_ingest/platform_eval/评估结果汇总_E0E2E3.xlsx"
wb = load_workbook(XLSX)
if "补测对账" in wb.sheetnames:
    del wb["补测对账"]
ws = wb.create_sheet("补测对账")

head_fill = PatternFill("solid", fgColor="4472C4")
head_font = Font(color="FFFFFF", bold=True)
ws.append(["补测评估", "组/版本", "题库xlsx", "替换槽位", "补测题", "补测分", "判定", "入账去向"])
for c in ws[1]:
    c.fill = head_fill
    c.font = head_font

ROWS = [
    (44, "E2 v3", "智能体21_失败重测_1题.xlsx", "r3-Q4", "肌无力流程图分支", 0.70,
     "废弃（输出仍为思考型）", "被 46 号取代"),
    (46, "E2 v3", "智能体21_失败重测_1题.xlsx", "r3-Q4", "肌无力流程图分支", 1.00,
     "采用", "E2 r3-Q4 = 1.00"),
    (45, "E3 v6", "智能体24_失败重测_2题.xlsx", "r2-Q3/Q4", "附录一食物交换表 / 肉类等量交换表", 1.00,
     "采用（两题均满分）", "E3 r2-Q3、Q4 = 1.00"),
    (50, "E2 v3", "（平台评测集11·修复前乱码原题）", "r4-Q9", "*18/.4M-B.-@-1/*41%（乱码废题）", 0.00,
     "废弃（题本身为死题）", "被 56 号（替换题）取代"),
    (52, "E3 v6", "（平台评测集12）", "r4-Q10", "65岁以上老年人收缩压控制值 150mmHg", 0.80,
     "采用", "E3 r4-Q10 = 0.80"),
    (53, "E3 v6", "智能体24_r3额度中断重测_2题.xlsx", "r3-Q9/Q10", "培哚普利/吲达帕胺流程 / 供参考分支", 1.00,
     "采用（两题均满分）", "E3 r3-Q9、Q10 = 1.00"),
    (55, "E3 v6", "智能体24_r4失败重测_1题.xlsx", "r4-Q9", "诊断评估简易流程图四环节（替换题）", 1.00,
     "采用", "E3 r4-Q9 = 1.00"),
    (56, "E2 v3", "智能体21_r4失败重测_1题.xlsx", "r4-Q9", "诊断评估简易流程图四环节（替换题）", 0.70,
     "采用", "E2 r4-Q9 = 0.70"),
    (57, "E0 v4", "多模态智能体r4失败重测（平台集）", "r4-Q9", "诊断评估简易流程图四环节（替换题）", 0.00,
     "废弃（空输出）", "被 64 号（v5）取代"),
    (64, "E0 v5", "多模态智能体r4失败重测（平台集）", "r4-Q9", "诊断评估简易流程图四环节（替换题）", 0.60,
     "采用（v5 唯一用例）", "E0 r4-Q9 = 0.60"),
]
for r in ROWS:
    ws.append(list(r))

for col, w in zip("ABCDEFGH", (9, 9, 34, 10, 38, 8, 22, 22)):
    ws.column_dimensions[col].width = w
wb.save(XLSX)
print("sheet added:", XLSX)
