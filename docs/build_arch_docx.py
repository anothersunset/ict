# -*- coding: utf-8 -*-
"""架构说明书 md → docx 转换（标题/段落/代码块/表格简化转换）"""
import os
import re
from pathlib import Path

from docx import Document
from docx.shared import Pt, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH

PROJECT_ROOT = Path(os.environ.get('HTN_AGENT_ROOT') or Path(__file__).resolve().parents[1])
SRC = PROJECT_ROOT / 'docs' / '架构实现与设计模式说明书.md'
OUT = PROJECT_ROOT / 'docs' / '架构实现与设计模式说明书.docx'

doc = Document()
style = doc.styles['Normal']
style.font.name = '宋体'
style.font.size = Pt(11)
for i, (nm, sz) in [(1, ('黑体', 16)), (2, ('黑体', 14)), (3, ('黑体', 12.5))]:
    hs = doc.styles[f'Heading {i}']
    hs.font.name = nm
    hs.font.size = Pt(sz)
    hs.font.color.rgb = RGBColor(0x1F, 0x3B, 0x63)

def add_code(text):
    para = doc.add_paragraph()
    run = para.add_run(text)
    run.font.name = 'Consolas'
    run.font.size = Pt(9)
    run.font.color.rgb = RGBColor(0x33, 0x33, 0x66)
    para.paragraph_format.left_indent = Pt(18)

def add_table(headers, rows):
    t = doc.add_table(rows=1 + len(rows), cols=len(headers))
    t.style = 'Light Grid Accent 1'
    for j, h in enumerate(headers):
        t.rows[0].cells[j].text = h
    for i, r in enumerate(rows, 1):
        for j, v in enumerate(r):
            t.rows[i].cells[j].text = v

lines = SRC.read_text(encoding='utf-8').split('\n')
i = 0
while i < len(lines):
    ln = lines[i]
    if ln.startswith('```'):
        buf = []
        i += 1
        while i < len(lines) and not lines[i].startswith('```'):
            buf.append(lines[i]); i += 1
        if buf:
            add_code('\n'.join(buf))
        i += 1
        continue
    if ln.startswith('|') and i + 1 < len(lines) and re.match(r'^\|[\s\-|]+\|$', lines[i+1] or '|'):
        rows = []
        j = i
        while j < len(lines) and lines[j].startswith('|'):
            cells = [c.strip() for c in lines[j].strip().strip('|').split('|')]
            if not all(re.match(r'^[-\s]+$', c) for c in cells):
                rows.append([re.sub(r'\*\*(.+?)\*\*', r'\1', c) for c in cells])
            j += 1
        if len(rows) >= 2:
            add_table(rows[0], rows[1:])
        i = j
        continue
    m = re.match(r'^(#{1,4})\s+(.*)', ln)
    if m:
        doc.add_heading(m.group(2), min(len(m.group(1)), 3))
        i += 1
        continue
    m = re.match(r'^\| (.+?) \|$', ln)   # 独立单格表
    if m:
        para = doc.add_paragraph()
        run = para.add_run(m.group(1))
        run.bold = True
        i += 1
        continue
    if ln.strip():
        para = doc.add_paragraph()
        run = para.add_run(re.sub(r'\*\*(.+?)\*\*', r'\1', ln))
        if ln.startswith('**') and ln.rstrip().endswith('**'):
            run.bold = True
    i += 1

doc.save(str(OUT))
print('已生成:', OUT, OUT.stat().st_size, 'bytes')
