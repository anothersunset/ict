# -*- coding: utf-8 -*-
"""
实验方案 V1.1 docx 生成器：把《多模态入库实验方案_V1.1.md》转成 Word 文档。
运行： python docs/experiment/build_plan_docx.py
输出： docs/experiment/多模态入库实验方案_V1.1.docx
支持：标题(#/##/###)、markdown 表格、有序/无序列表、**粗体**、~~删除线~~、`代码`、水平线。
"""
from pathlib import Path
import re
import sys

from docx import Document
from docx.shared import Pt, Cm, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn

BASE = Path(__file__).resolve().parent
SRC_MD = BASE / "多模态入库实验方案_V1.1.md"
OUT_DOCX = BASE / "多模态入库实验方案_V1.1.docx"

# ---------- 行内格式解析：**粗体**、~~删除线~~、`代码` ----------
INLINE_RE = re.compile(r"(\*\*.+?\*\*|~~.+?~~|`[^`]+?`)")

def add_runs(paragraph, text):
    """把一行 markdown 文本按行内格式拆成多个 run 塞进段落。"""
    for piece in INLINE_RE.split(text):
        if not piece:
            continue
        if piece.startswith("**") and piece.endswith("**") and len(piece) > 4:
            run = paragraph.add_run(piece[2:-2])
            run.bold = True
        elif piece.startswith("~~") and piece.endswith("~~") and len(piece) > 4:
            run = paragraph.add_run(piece[2:-2])
            run.font.strike = True
        elif piece.startswith("`") and piece.endswith("`") and len(piece) > 2:
            run = paragraph.add_run(piece[1:-1])
            run.font.name = "Consolas"
            run.font.color.rgb = RGBColor(0x8A, 0x2B, 0x2B)
        else:
            paragraph.add_run(piece)

def set_cn_font(run, name="微软雅黑", size=None):
    run.font.name = name
    run._element.rPr.rFonts.set(qn("w:eastAsia"), name)
    if size:
        run.font.size = Pt(size)

def add_heading(doc, text, level):
    p = doc.add_heading("", level=level)
    add_runs(p, text)
    for run in p.runs:
        set_cn_font(run, size={1: 16, 2: 14, 3: 12, 4: 12}.get(level, 12))
    return p

def add_table(doc, header, rows):
    table = doc.add_table(rows=1, cols=len(header))
    table.style = "Table Grid"
    hdr = table.rows[0].cells
    for i, cell_text in enumerate(header):
        hdr[i].text = ""
        p = hdr[i].paragraphs[0]
        add_runs(p, cell_text)
        for run in p.runs:
            run.bold = True
            set_cn_font(run, size=10)
    for row in rows:
        cells = table.add_row().cells
        for i in range(len(header)):
            text = row[i] if i < len(row) else ""
            cells[i].text = ""
            p = cells[i].paragraphs[0]
            add_runs(p, text)
            for run in p.runs:
                set_cn_font(run, size=10)
    return table

def split_table_row(line):
    """| a | b | -> [a, b]；保内嵌转义竖线不考虑（本文档无）。"""
    parts = [c.strip() for c in line.strip().strip("|").split("|")]
    return parts

def main():
    if not SRC_MD.exists():
        print(f"[错误] 找不到源文件: {SRC_MD}")
        sys.exit(1)
    lines = SRC_MD.read_text(encoding="utf-8").splitlines()

    doc = Document()
    style = doc.styles["Normal"]
    style.font.name = "微软雅黑"
    style.element.rPr.rFonts.set(qn("w:eastAsia"), "微软雅黑")
    style.font.size = Pt(10.5)
    for section in doc.sections:
        section.left_margin = Cm(2.2)
        section.right_margin = Cm(2.2)

    i = 0
    first_h1_done = False
    while i < len(lines):
        line = lines[i].rstrip()

        # markdown 表格块
        if line.startswith("|") and i + 1 < len(lines) and re.match(r"^\|[\s:|-]+\|?\s*$", lines[i + 1]):
            header = split_table_row(line)
            rows = []
            j = i + 2
            while j < len(lines) and lines[j].strip().startswith("|"):
                rows.append(split_table_row(lines[j]))
                j += 1
            add_table(doc, header, rows)
            i = j
            continue

        stripped = line.strip()
        if not stripped:
            i += 1
            continue
        if stripped == "---":
            i += 1
            continue

        m = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if m:
            level = len(m.group(1))
            text = m.group(2)
            if level == 1 and not first_h1_done:
                # 文档主标题
                p = doc.add_paragraph()
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                add_runs(p, text)
                for run in p.runs:
                    run.bold = True
                    set_cn_font(run, size=20)
                first_h1_done = True
            else:
                add_heading(doc, text, min(level, 4))
            i += 1
            continue

        m = re.match(r"^[-*]\s+\[( |x|☐)\]\s*(.*)$", stripped)  # 检查清单
        if re.match(r"^[-*]\s+", stripped):
            p = doc.add_paragraph(style="List Bullet")
            add_runs(p, re.sub(r"^[-*]\s+", "", stripped))
            for run in p.runs:
                set_cn_font(run, size=10.5)
            i += 1
            continue
        m = re.match(r"^(\d+)\.\s+(.*)$", stripped)
        if m:
            p = doc.add_paragraph(style="List Number")
            add_runs(p, m.group(2))
            for run in p.runs:
                set_cn_font(run, size=10.5)
            i += 1
            continue
        if stripped.startswith("```"):
            # 代码块：原样收进段落，Consolas
            j = i + 1
            buf = []
            while j < len(lines) and not lines[j].strip().startswith("```"):
                buf.append(lines[j])
                j += 1
            p = doc.add_paragraph()
            run = p.add_run("\n".join(buf))
            run.font.name = "Consolas"
            run._element.rPr.rFonts.set(qn("w:eastAsia"), "微软雅黑")
            run.font.size = Pt(9)
            i = j + 1
            continue

        # 普通段落
        p = doc.add_paragraph()
        add_runs(p, stripped)
        for run in p.runs:
            set_cn_font(run, size=10.5)
        i += 1

    doc.save(str(OUT_DOCX))
    size = OUT_DOCX.stat().st_size
    print(f"[完成] {OUT_DOCX}  ({size} bytes)")

if __name__ == "__main__":
    main()
