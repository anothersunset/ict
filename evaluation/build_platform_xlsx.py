# -*- coding: utf-8 -*-
"""
WP-1.1 前置：把自建评测集转换为平台评估模块可导入的 xlsx。
依据：user-guide/evaluation/sets.md —— 列名 query(必填)/answer(可选)；xlsx/xls；单文件<=20MB。
本工程评测集（tests/agent_task_set.jsonl）字段：tid/q/expected_skill_path/pass_standard，
无标准答案列 → answer 列填 pass_standard（作为 Judge 评分判据）。
注意：导入平台后，带参考答案的评估器（答案准确性/完整性）可用；评估历史约 30 天清理。
运行： python evaluation/build_platform_xlsx.py
输出： evaluation/platform_eval_agent30.xlsx + 校验行
"""
import os
import json
from pathlib import Path

from openpyxl import Workbook, load_workbook

ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[1])
SRC = ROOT / 'tests/agent_task_set.jsonl'
OUT = ROOT / 'evaluation/platform_eval_agent30.xlsx'

rows = [json.loads(l) for l in SRC.read_text(encoding='utf-8').splitlines() if l.strip()]
assert rows and all('q' in r for r in rows), '源文件缺 q 字段，先人工核对'

wb = Workbook()
ws = wb.active
ws.title = '评测集'
ws.append(['query', 'answer'])  # 英文表头（文档：中英均可，取最稳写法）
for r in rows:
    query = (r.get('q') or '').strip()
    answer = (r.get('pass_standard') or '').strip()
    assert query, f'{r.get("tid")} 的 q 为空'
    assert len(query) <= 2000, f'{r.get("tid")} 问题超 2000 字'
    assert len(answer) <= 5000, f'{r.get("tid")} 判据超 5000 字'
    ws.append([query, answer])

wb.save(OUT)

# 落盘校验（验到值）
check = load_workbook(OUT).active
n = check.max_row - 1
first = [check.cell(2, 1).value, (check.cell(2, 2).value or '')[:30]]
print(f'输出: {OUT}')
print(f'大小: {OUT.stat().st_size} 字节')
print(f'数据行: {n}（应为 {len(rows)}）')
print(f'首行 query: {first[0]}')
print(f'首行 answer(截断): {first[1]}')
assert n == len(rows) == 30, '行数不符，停止'
print('校验通过: 30 条，字段齐全，长度均在平台限制内')
