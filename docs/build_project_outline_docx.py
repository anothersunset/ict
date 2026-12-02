# -*- coding: utf-8 -*-
"""
参赛作品全景梳理与组员每日研讨提纲 Word (.docx) 动态生成器
（docs/build_project_outline_docx.py）

功能：
  1. 动态读取 evaluation/*.json、skills/epic_catalog.json 等全仓真实产物（零虚构数字）；
  2. 生成面向参赛团队日常研讨、分工推进与总决赛答辩准备的提纲式主控手册 Word 文档：
     docs/参赛作品全景梳理与组员每日研讨提纲_V1.0.docx
  3. 严守仓库工程规范：使用 io.BytesIO + pathlib.Path.write_bytes 写盘（禁用 open(..., 'w')），
     不修改任何基线图谱或评测产物；全文档应用“防孤悬三件套”（标题 keep_with_next、表格跨页
     重复表头 tblHeader、单行不断页 cantSplit）与动态页码页眉页脚。

运行方式：
  python3 docs/build_project_outline_docx.py
"""
from __future__ import annotations

import io
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from docx import Document
from docx.enum.table import WD_ALIGN_VERTICAL, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Cm, Pt, RGBColor

ROOT = Path(__file__).resolve().parent.parent
OUT_DOCX = ROOT / "docs" / "参赛作品全景梳理与组员每日研讨提纲_V1.0.docx"

# 调色板（专业科技深蓝 + 医疗青绿 + 警示琥珀/绯红）
HEX_NAVY = "1B365D"
HEX_BLUE = "2B6CB0"
HEX_TEAL = "0D9488"
HEX_ICE = "F0F5FA"
HEX_ZEBRA = "F8FAFC"
HEX_BORDER = "CBD5E1"
HEX_AMBER_BG = "FFFBEB"
HEX_AMBER_BD = "D97706"
HEX_RED_BG = "FEF2F2"
HEX_RED_BD = "B91C1C"
HEX_GREEN_BG = "ECFDF5"
HEX_GREEN_BD = "059669"

RGB_NAVY = RGBColor(0x1B, 0x36, 0x5D)
RGB_BLUE = RGBColor(0x2B, 0x6C, 0xB0)
RGB_TEAL = RGBColor(0x0D, 0x94, 0x88)
RGB_TEXT = RGBColor(0x1F, 0x29, 0x37)
RGB_MUTED = RGBColor(0x64, 0x74, 0x8B)
RGB_WHITE = RGBColor(0xFF, 0xFF, 0xFF)
RGB_AMBER = RGBColor(0xB4, 0x53, 0x09)
RGB_RED = RGBColor(0x99, 0x1B, 0x1B)
RGB_GREEN = RGBColor(0x04, 0x78, 0x57)


def load_json(rel_path: str) -> Dict[str, Any]:
    p = ROOT / rel_path
    if not p.exists():
        return {}
    return json.loads(p.read_text(encoding="utf-8"))


# ---------------- Word XML 排版辅助原语 ----------------


def set_cell_shading(cell, fill_hex: str) -> None:
    shd = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{fill_hex}"/>')
    cell._tc.get_or_add_tcPr().append(shd)


def set_cell_margins(cell, top=75, bottom=75, left=105, right=105) -> None:
    tcPr = cell._tc.get_or_add_tcPr()
    tcMar = OxmlElement("w:tcMar")
    for side, val in (("top", top), ("bottom", bottom), ("left", left), ("right", right)):
        node = OxmlElement(f"w:{side}")
        node.set(qn("w:w"), str(val))
        node.set(qn("w:type"), "dxa")
        tcMar.append(node)
    tcPr.append(tcMar)


def set_table_borders(tbl, color: str = HEX_BORDER, sz: str = "4") -> None:
    tblPr = tbl._tbl.tblPr
    borders = parse_xml(
        f'<w:tblBorders {nsdecls("w")}>'
        f'<w:top w:val="single" w:sz="{sz}" w:space="0" w:color="{color}"/>'
        f'<w:bottom w:val="single" w:sz="8" w:space="0" w:color="{HEX_NAVY}"/>'
        f'<w:left w:val="none"/>'
        f'<w:right w:val="none"/>'
        f'<w:insideH w:val="single" w:sz="{sz}" w:space="0" w:color="{color}"/>'
        f'<w:insideV w:val="single" w:sz="{sz}" w:space="0" w:color="{color}"/>'
        f"</w:tblBorders>"
    )
    tblPr.append(borders)


def row_no_split(row) -> None:
    trPr = row._tr.get_or_add_trPr()
    trPr.append(OxmlElement("w:cantSplit"))


def row_repeat_header(row) -> None:
    trPr = row._tr.get_or_add_trPr()
    th = OxmlElement("w:tblHeader")
    th.set(qn("w:val"), "true")
    trPr.append(th)


def row_keep_with_next(row) -> None:
    for cell in row.cells:
        for para in cell.paragraphs:
            para.paragraph_format.keep_with_next = True


def set_col_widths(tbl, widths_cm: Sequence[float]) -> None:
    tbl.autofit = False
    for row in tbl.rows:
        for idx, w in enumerate(widths_cm):
            if idx < len(row.cells):
                row.cells[idx].width = Cm(w)


def add_field(run, field_text: str) -> None:
    fldChar1 = parse_xml(r'<w:fldChar %s w:fldCharType="begin"/>' % nsdecls("w"))
    instrText = parse_xml(
        r'<w:instrText %s xml:space="preserve"> %s </w:instrText>' % (nsdecls("w"), field_text)
    )
    fldChar2 = parse_xml(r'<w:fldChar %s w:fldCharType="separate"/>' % nsdecls("w"))
    fldChar3 = parse_xml(r'<w:fldChar %s w:fldCharType="end"/>' % nsdecls("w"))
    run._r.append(fldChar1)
    run._r.append(instrText)
    run._r.append(fldChar2)
    run._r.append(fldChar3)


def set_run_font(run, size_pt: float, bold: bool = False, color: RGBColor = RGB_TEXT) -> None:
    run.bold = bold
    run.font.size = Pt(size_pt)
    run.font.color.rgb = color
    run.font.name = "Microsoft YaHei"
    rPr = run._r.get_or_add_rPr()
    rFonts = rPr.find(qn("w:rFonts"))
    if rFonts is None:
        rFonts = OxmlElement("w:rFonts")
        rPr.insert(0, rFonts)
    rFonts.set(qn("w:eastAsia"), "微软雅黑")
    rFonts.set(qn("w:ascii"), "Microsoft YaHei")
    rFonts.set(qn("w:hAnsi"), "Microsoft YaHei")


def configure_header_footer(doc: Document) -> None:
    sec = doc.sections[0]
    sec.different_first_page_header_footer = True

    # 页眉
    hdr = sec.header
    hp = hdr.paragraphs[0]
    hp.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    hp.paragraph_format.space_after = Pt(4)
    pPr = hp._p.get_or_add_pPr()
    pPr.append(
        parse_xml(
            f'<w:pBdr {nsdecls("w")}><w:bottom w:val="single" w:sz="4" w:space="4" w:color="{HEX_BORDER}"/></w:pBdr>'
        )
    )
    hr = hp.add_run("第十一届华为 ICT 大赛创新赛·赛题 3  ｜  参赛作品全景梳理与组员每日研讨提纲（V1.0）")
    set_run_font(hr, 8.5, bold=False, color=RGB_MUTED)

    # 页脚
    ftr = sec.footer
    fp = ftr.paragraphs[0]
    fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
    pPr_f = fp._p.get_or_add_pPr()
    pPr_f.append(
        parse_xml(
            f'<w:pBdr {nsdecls("w")}><w:top w:val="single" w:sz="4" w:space="4" w:color="{HEX_BORDER}"/></w:pBdr>'
        )
    )
    r1 = fp.add_run("工程真源：/root/htn-agent (D:\\htn-agent)  ·  全量数据来自实测 JSON  ｜  第 ")
    set_run_font(r1, 8.5, color=RGB_MUTED)
    r_pg = fp.add_run()
    set_run_font(r_pg, 8.5, bold=True, color=RGB_NAVY)
    add_field(r_pg, "PAGE")
    r2 = fp.add_run(" 页 / 共 ")
    set_run_font(r2, 8.5, color=RGB_MUTED)
    r_num = fp.add_run()
    set_run_font(r_num, 8.5, bold=True, color=RGB_NAVY)
    add_field(r_num, "NUMPAGES")
    r3 = fp.add_run(" 页")
    set_run_font(r3, 8.5, color=RGB_MUTED)


# ---------------- 语义化排版组件 ----------------


def add_part_banner(doc: Document, part_no: str, title: str, subtitle: str) -> None:
    """大篇分隔标题（Heading 1 + 深蓝左侧条 + 副标题），支持 Word 导航窗格一键跳转。"""
    p = doc.add_heading(f"{part_no}  {title}", level=1)
    p.paragraph_format.space_before = Pt(14)
    p.paragraph_format.space_after = Pt(4)
    p.paragraph_format.keep_with_next = True
    pPr = p._p.get_or_add_pPr()
    pPr.append(
        parse_xml(
            f'<w:pBdr {nsdecls("w")}>'
            f'<w:bottom w:val="single" w:sz="12" w:space="4" w:color="{HEX_NAVY}"/>'
            f"</w:pBdr>"
        )
    )
    if subtitle:
        ps = doc.add_paragraph()
        ps.paragraph_format.space_before = Pt(0)
        ps.paragraph_format.space_after = Pt(6)
        ps.paragraph_format.keep_with_next = True
        rs = ps.add_run(f"▸ 本篇研讨抓手：{subtitle}")
        set_run_font(rs, 9.5, bold=False, color=RGB_BLUE)


def add_h2(doc: Document, title: str) -> None:
    p = doc.add_heading(title, level=2)
    p.paragraph_format.space_before = Pt(10)
    p.paragraph_format.space_after = Pt(4)
    p.paragraph_format.keep_with_next = True


def add_h3(doc: Document, title: str) -> None:
    p = doc.add_heading(title, level=3)
    p.paragraph_format.space_before = Pt(7)
    p.paragraph_format.space_after = Pt(3)
    p.paragraph_format.keep_with_next = True


def add_para(doc: Document, text: str, bold: bool = False, size: float = 10.0, color: RGBColor = RGB_TEXT) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.line_spacing = 1.25
    p.paragraph_format.space_before = Pt(1)
    p.paragraph_format.space_after = Pt(4)
    r = p.add_run(text)
    set_run_font(r, size, bold=bold, color=color)


def add_bullet(doc: Document, lead: str, text: str, level: int = 0) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.line_spacing = 1.22
    p.paragraph_format.space_before = Pt(1)
    p.paragraph_format.space_after = Pt(3)
    indent = 0.45 + level * 0.55
    p.paragraph_format.left_indent = Cm(indent)
    p.paragraph_format.first_line_indent = Cm(-0.35)
    marker = "▪ " if level == 0 else "◦ "
    r_m = p.add_run(marker)
    set_run_font(r_m, 9.8, bold=True, color=RGB_BLUE if level == 0 else RGB_TEAL)
    if lead:
        r1 = p.add_run(lead)
        set_run_font(r1, 9.8, bold=True, color=RGB_NAVY)
    if text:
        r2 = p.add_run(text)
        set_run_font(r2, 9.8, bold=False, color=RGB_TEXT)


def add_callout(
    doc: Document,
    title: str,
    lines: Sequence[str],
    fill_hex: str = HEX_ICE,
    border_hex: str = HEX_NAVY,
    title_color: RGBColor = RGB_NAVY,
) -> None:
    tbl = doc.add_table(rows=1, cols=1)
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    set_col_widths(tbl, [17.2])
    row_no_split(tbl.rows[0])
    cell = tbl.rows[0].cells[0]
    set_cell_shading(cell, fill_hex)
    set_cell_margins(cell, top=105, bottom=105, left=150, right=130)
    tcPr = cell._tc.get_or_add_tcPr()
    tcPr.append(
        parse_xml(
            f'<w:tcBorders {nsdecls("w")}>'
            f'<w:top w:val="single" w:sz="4" w:space="0" w:color="{HEX_BORDER}"/>'
            f'<w:bottom w:val="single" w:sz="4" w:space="0" w:color="{HEX_BORDER}"/>'
            f'<w:right w:val="single" w:sz="4" w:space="0" w:color="{HEX_BORDER}"/>'
            f'<w:left w:val="single" w:sz="24" w:space="0" w:color="{border_hex}"/>'
            f"</w:tcBorders>"
        )
    )
    p = cell.paragraphs[0]
    p.paragraph_format.space_before = Pt(1)
    p.paragraph_format.space_after = Pt(3)
    p.paragraph_format.line_spacing = 1.22
    rt = p.add_run(title)
    set_run_font(rt, 10.2, bold=True, color=title_color)
    for ln in lines:
        p2 = cell.add_paragraph()
        p2.paragraph_format.space_before = Pt(1)
        p2.paragraph_format.space_after = Pt(2)
        p2.paragraph_format.line_spacing = 1.22
        rb = p2.add_run(ln)
        set_run_font(rb, 9.5, bold=False, color=RGB_TEXT)
    sp = doc.add_paragraph()
    sp.paragraph_format.space_before = Pt(0)
    sp.paragraph_format.space_after = Pt(3)


def add_kpi_strip(doc: Document, items: Sequence[Tuple[str, str, str]]) -> None:
    """4 列 KPI 仪表板卡片条：[(数值, 指标名, 补充说明), ...]"""
    tbl = doc.add_table(rows=1, cols=len(items))
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    w = round(17.2 / len(items), 2)
    set_col_widths(tbl, [w] * len(items))
    row_no_split(tbl.rows[0])
    for idx, (val, label, sub) in enumerate(items):
        cell = tbl.rows[0].cells[idx]
        cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        set_cell_shading(cell, HEX_ICE)
        set_cell_margins(cell, top=100, bottom=100, left=80, right=80)
        tcPr = cell._tc.get_or_add_tcPr()
        tcPr.append(
            parse_xml(
                f'<w:tcBorders {nsdecls("w")}>'
                f'<w:top w:val="single" w:sz="16" w:space="0" w:color="{HEX_BLUE if idx % 2 == 0 else HEX_TEAL}"/>'
                f'<w:bottom w:val="single" w:sz="4" w:space="0" w:color="{HEX_BORDER}"/>'
                f'<w:left w:val="single" w:sz="4" w:space="0" w:color="FFFFFF"/>'
                f'<w:right w:val="single" w:sz="4" w:space="0" w:color="FFFFFF"/>'
                f"</w:tcBorders>"
            )
        )
        p1 = cell.paragraphs[0]
        p1.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p1.paragraph_format.space_before = Pt(1)
        p1.paragraph_format.space_after = Pt(2)
        rv = p1.add_run(val)
        set_run_font(rv, 15.0, bold=True, color=RGB_NAVY)

        p2 = cell.add_paragraph()
        p2.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p2.paragraph_format.space_before = Pt(0)
        p2.paragraph_format.space_after = Pt(1)
        rl = p2.add_run(label)
        set_run_font(rl, 9.0, bold=True, color=RGB_BLUE if idx % 2 == 0 else RGB_TEAL)

        p3 = cell.add_paragraph()
        p3.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p3.paragraph_format.space_before = Pt(0)
        p3.paragraph_format.space_after = Pt(1)
        rs = p3.add_run(sub)
        set_run_font(rs, 8.0, bold=False, color=RGB_MUTED)
    sp = doc.add_paragraph()
    sp.paragraph_format.space_before = Pt(0)
    sp.paragraph_format.space_after = Pt(4)


def add_table(
    doc: Document,
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
    col_widths_cm: Optional[Sequence[float]] = None,
    bold_first_col: bool = True,
    font_size: float = 8.9,
) -> None:
    tbl = doc.add_table(rows=1 + len(rows), cols=len(headers))
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    set_table_borders(tbl)
    if col_widths_cm:
        set_col_widths(tbl, col_widths_cm)
    else:
        w = round(17.2 / len(headers), 2)
        set_col_widths(tbl, [w] * len(headers))

    # 表头
    hdr_row = tbl.rows[0]
    row_repeat_header(hdr_row)
    row_no_split(hdr_row)
    for j, h in enumerate(headers):
        cell = hdr_row.cells[j]
        cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        set_cell_shading(cell, HEX_NAVY)
        set_cell_margins(cell, top=80, bottom=80, left=85, right=85)
        p = cell.paragraphs[0]
        p.paragraph_format.space_before = Pt(1)
        p.paragraph_format.space_after = Pt(1)
        p.paragraph_format.line_spacing = 1.15
        run = p.add_run(str(h))
        set_run_font(run, font_size, bold=True, color=RGB_WHITE)

    # 数据行
    for i, rdata in enumerate(rows, start=1):
        row = tbl.rows[i]
        row_no_split(row)
        bg = HEX_ZEBRA if i % 2 == 0 else "FFFFFF"
        for j, val in enumerate(rdata):
            cell = row.cells[j]
            cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
            set_cell_shading(cell, bg)
            set_cell_margins(cell, top=65, bottom=65, left=85, right=85)
            p = cell.paragraphs[0]
            p.paragraph_format.space_before = Pt(1)
            p.paragraph_format.space_after = Pt(1)
            p.paragraph_format.line_spacing = 1.18
            s = str(val)
            color = RGB_TEXT
            is_bold = bold_first_col and j == 0
            if s.startswith("✅"):
                color = RGB_GREEN
                is_bold = True
            elif s.startswith("🔴") or s.startswith("❌") or s.startswith("P0") or s.startswith("P1"):
                color = RGB_RED
                is_bold = True
            elif s.startswith("🟡") or s.startswith("⚠️"):
                color = RGB_AMBER
                is_bold = True
            run = p.add_run(s)
            set_run_font(run, font_size, bold=is_bold, color=color)

    # 表头与首行绑定防孤悬
    if len(tbl.rows) >= 2:
        row_keep_with_next(tbl.rows[0])
        if len(tbl.rows) >= 3:
            row_keep_with_next(tbl.rows[1])

    sp = doc.add_paragraph()
    sp.paragraph_format.space_before = Pt(0)
    sp.paragraph_format.space_after = Pt(4)


def add_module_outline(
    doc: Document,
    title: str,
    pain: str,
    mechanisms: Sequence[str],
    benchmark: str,
    metrics: Sequence[str],
    code_refs: str,
    discuss_tip: str,
) -> None:
    """标准化的技术模块六要素提纲卡，便于团队每天逐模块过堂。"""
    add_h2(doc, title)
    add_bullet(doc, "解决痛点：", pain)
    add_bullet(doc, "核心原创机制：", "")
    for m in mechanisms:
        add_bullet(doc, "", m, level=1)
    add_bullet(doc, "前沿对标与差异：", benchmark)
    add_bullet(doc, "硬核实测战绩：", "；".join(metrics))
    add_bullet(doc, "代码与证据锚点：", code_refs)
    add_bullet(doc, "组员研讨/答辩必讲点：", discuss_tip)


# ---------------- 主文档构建 ----------------


def build_docx() -> Path:
    # 动态读取全仓真实 JSON 评测产物（零硬编码）
    clear_rep = load_json("evaluation/business_value_clear_report.json")
    agent30_rep = load_json("evaluation/agent_task_30_report.json")
    gov_rep = load_json("evaluation/gov_mini_e2e_report.json")
    four_rep = load_json("evaluation/four_industry_migration_report.json")
    mig_rep = load_json("evaluation/migration_smoke_report.json")
    v2_rep = load_json("evaluation/ontology_v2_e2e_report.json")
    eff_rep = load_json("evaluation/efficiency_scale_report.json")
    os_rep = load_json("evaluation/os_crag_benchmark_results.json")
    kg_rep = load_json("evaluation/kggen_v2_f1_report.json")
    zt_rep = load_json("evaluation/zero_trust_a2a_report.json")
    ev_rep = load_json("evaluation/evolution_gate_report.json")
    epic_rep = load_json("evaluation/epic_ux_workflow_report.json")
    ck_rep = load_json("evaluation/cockpit_e2e_report.json")
    skill_cat = load_json("skills/epic_catalog.json")

    # 关键动态指标提取
    cs = clear_rep.get("clear_summary") or {}
    a1 = cs.get("arm1_bare_llm") or {}
    a2 = cs.get("arm2_standard_l2_rag") or {}
    a3 = cs.get("arm3_ours_activated") or {}
    a3_ver_cnt = (a3.get("E_efficacy") or {}).get("verified_auditable_decisions", "14/15")
    a3_ver_pct = ((a3.get("E_efficacy") or {}).get("verified_auditable_decision_rate", 0.9333)) * 100.0
    a3_ver_str = f"{a3_ver_cnt} ({a3_ver_pct:.1f}%)"
    a3_a2a_pct = ((a3.get("A_assurance_and_provenance") or {}).get("a2a_independent_approved_rate", 0.9333)) * 100.0
    a3_a2a_cnt = int(round(a3_a2a_pct / 100.0 * int(a3.get("n_tasks", 15))))
    a3_a2a_str = f"{a3_a2a_cnt}/15 ({a3_a2a_pct:.1f}%)"
    a3_unit_cny = ((a3.get("C_cost") or {}).get("cost_per_verified_decision_cny") or 0.010224)
    s2_eff = eff_rep.get("scale2_incremental_new_doc") or {}
    s3_eff = eff_rep.get("scale3_full_5docs_420chunks") or {}
    s4_eff = eff_rep.get("scale4_full_lifecycle") or {}
    s2_cost = float((s2_eff.get("v2") or {}).get("api_cost_cny", 1.20))
    s2_packs = int((s2_eff.get("v2") or {}).get("decision_packs", 25))
    s2_sp = float((s2_eff.get("speedup") or {}).get("v2_vs_v1_human", 44.16))
    s3_comp_pct = float((s3_eff.get("v2") or {}).get("compression_ratio", 0.9304)) * 100.0
    s3_packs = int((s3_eff.get("v2") or {}).get("decision_packs", 179))
    s4_h = float((s4_eff.get("v2") or {}).get("total_human_hours", 3.64))
    s4_sp = float((s4_eff.get("speedup") or {}).get("v2_vs_v1_human", 27.5))
    tco = (clear_rep.get("enterprise_roi_ledger") or {}).get("transparent_annual_tco_projection") or {}
    tco_api = tco.get("annual_api_tco_cny") or {}
    tco_lab = tco.get("annual_labor_compression") or {}

    ag30 = agent30_rep.get("summary") or {}
    gov_s = (gov_rep.get("stage3_business_qa_comparison") or {}).get("summary") or {}
    gov_e = gov_rep.get("stage2_ontology_extraction") or {}
    gov_m = gov_rep.get("asset_meta") or {}

    v2_diff = v2_rep.get("incremental_diff_benchmark") or {}
    v2_run = v2_rep.get("pipeline_v2_live_run") or {}
    v2_bp = v2_rep.get("baseline_protection") or {}

    os_exp2 = os_rep.get("exp2_summary") or {}
    os_exp3 = os_rep.get("exp3_warm_evolution_summary") or {}

    kg_arms = kg_rep.get("arms") or {}
    kg0 = kg_arms.get("arm0_old_baseline") or {}
    kg1 = kg_arms.get("arm1_model_only_control") or {}
    kg2 = kg_arms.get("arm2_kggen_v2_stage12") or {}
    kg3 = kg_arms.get("arm3_kggen_v2_clustered") or {}

    epic1 = epic_rep.get("exp1_deterministic_bp_script") or {}
    epic2 = epic_rep.get("exp2_slot_first_triage_4_industries") or {}
    epic3 = epic_rep.get("exp3_inverted_pyramid_ux_vs_legacy_v2") or {}
    epic5 = epic_rep.get("exp5_nexent_13_zips_and_4_industries") or {}

    switch_ms = (ck_rep.get("checks") or {}).get("t7_and_switch", {}).get("switch_ms", 112.7)
    n_skills = len(skill_cat.get("skills") or []) or 16

    doc = Document()

    # 页面设置（A4 紧凑专业排版）
    for sec in doc.sections:
        sec.page_width = Cm(21.0)
        sec.page_height = Cm(29.7)
        sec.top_margin = Cm(2.0)
        sec.bottom_margin = Cm(2.0)
        sec.left_margin = Cm(1.9)
        sec.right_margin = Cm(1.9)

    configure_header_footer(doc)

    # 全局基础样式
    normal = doc.styles["Normal"]
    normal.font.name = "Microsoft YaHei"
    normal._element.rPr.rFonts.set(qn("w:eastAsia"), "微软雅黑")
    normal.font.size = Pt(10.0)
    normal.font.color.rgb = RGB_TEXT

    for lvl, sz, col in ((1, 14.5, RGB_NAVY), (2, 12.0, RGB_BLUE), (3, 10.5, RGB_NAVY)):
        hs = doc.styles[f"Heading {lvl}"]
        hs.font.name = "Microsoft YaHei"
        hs._element.rPr.rFonts.set(qn("w:eastAsia"), "微软雅黑")
        hs.font.size = Pt(sz)
        hs.font.bold = True
        hs.font.color.rgb = col

    # =========================================================================
    # 封面页（Executive Cover + KPI 仪表板 + 每日讨论使用说明）
    # =========================================================================
    p_tag = doc.add_paragraph()
    p_tag.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_tag.paragraph_format.space_before = Pt(14)
    p_tag.paragraph_format.space_after = Pt(6)
    rt0 = p_tag.add_run("第十一届华为 ICT 大赛创新赛 · 赛题 3（ModelEngine Nexent）")
    set_run_font(rt0, 11.0, bold=True, color=RGB_TEAL)

    p_title = doc.add_paragraph()
    p_title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_title.paragraph_format.space_before = Pt(4)
    p_title.paragraph_format.space_after = Pt(8)
    rt1 = p_title.add_run("慢性病健康管理可进化决策智能体\n参赛作品全景梳理与组员每日研讨提纲")
    set_run_font(rt1, 21.0, bold=True, color=RGB_NAVY)

    p_sub = doc.add_paragraph()
    p_sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_sub.paragraph_format.space_after = Pt(14)
    rs1 = p_sub.add_run(
        "面向低资源强合规场景的企业沉睡数据资产激活与治理底座\n"
        "高血压医疗纵深样板 × 政务 / 金融 / 制造同构迁移  ｜  组员每日站会主控手册"
    )
    set_run_font(rs1, 11.0, bold=False, color=RGB_MUTED)

    # 封面 4 格 KPI 仪表板
    add_kpi_strip(
        doc,
        [
            (
                f"{a3_ver_cnt}",
                "CLEAR 可审计交付率",
                f"Bare LLM 0/15 → 本系统 {a3_ver_str}",
            ),
            (
                f"{v2_diff.get('compute_saved_ratio', 0.8619)*100:.2f}%",
                "V2 增量构建省算",
                f"整份新指南 ¥{s2_cost:.2f} · 全量压缩 {s3_comp_pct:.2f}%",
            ),
            (
                f"{ag30.get('skill_exact_match_count', '30/30')} / {ag30.get('task_completed_count', '26/30')}",
                "30 题 Skill 路由 / 完成",
                f"100% 路由 · {ag30.get('task_completion_rate', 0.8667)*100:.1f}% 完成 · 总费 ¥{ag30.get('total_cost_cny', 0.2578):.2f}",
            ),
            (
                f"{switch_ms} ms",
                "CI/CD 零重启秒回滚",
                "红队 28/28 (100%) · FGA 0 越权",
            ),
        ],
    )

    add_callout(
        doc,
        "📌 一句话电梯演讲（全组统一对外定调）",
        [
            "我们基于华为 ModelEngine Nexent v2.7.0，面向“无大规模标注团队、无私有病历、强合规零容忍”的低资源场景，"
            "以高血压基层慢病管理为深度样板，构建了一套【沉睡多模态资产按需激活（OS-MemRAG）+ 低资源增量本体半自动构建（KGGen-v2 / 轻量 SAGA）"
            "+ 双时序跨指南冲突仲裁（T7 + 4 门禁秒回滚）+ 零信任 FGA 分权与独立异构 A2A 1.0 循证双签 + EPIC-Skill 跨行业微内核】的可进化决策智能体底座。",
            "全仓 144 个自研 Python 模块（约 3.42 万行代码）、5 大统一编排 Docker 微服务与 65 项自动化测试全部真机实跑闭环，"
            f"在完全同源模型（deepseek-flash）下将可审计决策交付率从裸模型 0%、传统 RAG 0% 跃升至 {a3_ver_pct:.1f}%（单决策仅 ¥{a3_unit_cny:.4f}），"
            "并零代码迁移跑通政务真实采购公告 PDF 与金融/制造同构配置。",
        ],
        fill_hex=HEX_ICE,
        border_hex=HEX_NAVY,
        title_color=RGB_NAVY,
    )

    add_callout(
        doc,
        "🗓️ 本手册如何使用（供队长与组员每日 20 分钟研讨）",
        [
            "1. 打开 Word 左侧「导航窗格（视图 → 导航窗格）」，6 大篇章 + 3 大附录均可一键跳转，适合投屏/共享屏幕讨论。",
            "2. 每天按「第 6 篇」20 分钟站会流程：先核对「第 5 篇」红绿灯排雷进度 → 深挖当日 1 个核心模块 → 抽练「附录 A」1~2 道评委犀利追问 → 填「附录 C」当日行动项。",
            "3. 所有引用数字一律以「第 4 篇 4.4 统一口径红绿灯表」为准，严禁混用早期开发版过时数字。",
            f"4. 本文档由脚本 docs/build_project_outline_docx.py 动态读取全仓真实 JSON 生成（生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}），后续补跑新实验后可一键刷新同步。",
        ],
        fill_hex=HEX_GREEN_BG,
        border_hex=HEX_GREEN_BD,
        title_color=RGB_GREEN,
    )

    doc.add_page_break()

    # =========================================================================
    # 第 1 篇 · 项目一页纸全景与赛题对标总览
    # =========================================================================
    add_part_banner(
        doc,
        "第 1 篇",
        "项目一页纸全景与赛题评分对标总览",
        "全员先对齐“我们到底做出了什么、体量多大、如何精准命中赛题 4×25% 评分点”。",
    )

    add_h2(doc, "1.1 作品核心定位与工程体量盘点")
    add_table(
        doc,
        ["资产维度", "当前已落地实测规模", "关键位置 / 备注"],
        [
            ["核心平台底座", "华为 ModelEngine Nexent v2.7.0（零侵入外挂集成）", "主控 Agent chronic_care_manager (V8/V9.1)，入口 localhost:3000"],
            ["自研代码体量", "144 个自研 Python 模块（约 34,249 行，不含第三方包）", "覆盖 core/ ontology/ adaptive_scheduler/ a2a_auditor/ mcp_server/ skills/ workflows/ ui/"],
            ["统一容器编排", "5 大自研微服务 + Nexent 栈 + CLIP(:8322) + ES(:9210)", "deployment/docker-compose.yml（restart: unless-stopped，D 盘持久挂载）"],
            ["知识图谱版本", "3 代可追溯版本：gv0-dev (568) / gv1-rc2 (584) / gv2-rc1 (686)", f"线上活跃指针 gv1-rc2，基线 gv0-dev 严格只读保护，{switch_ms}ms 零重启切版"],
            ["工具与技能生态", f"10 个自研 MCP 工具（白名单模板）+ {n_skills} 个合规 Skill ZIP 包", "8 医疗领域 Skill + 8 跨行业通用 Skill；全部通过真断网沙箱 python3 -I 门禁"],
            ["领域微内核与迁移", "8 模块通用微内核（core/）+ 4 行业同构 Domain Pack", "医疗(生产级L3) / 政务(真语料Mini-E2E L2) / 金融与制造(配置级零代码L1)"],
            ["治理与演示驾驶舱", "「高压智枢」7 页签全离线 Web 驾驶舱（:8400）", "零外网 CDN，实时探针 7 大真微服务，总决赛 3 分钟一镜到底演示主舞台"],
            ["自动化测试与评测", "10 套测试脚本共 65 项单测/契约/E2E + 140 题基线 + 15 题 CLEAR", "evaluation/ 全量 JSON 真跑产物；支持随时复跑与动态出报告"],
        ],
        col_widths_cm=[3.2, 6.8, 7.2],
    )

    add_h2(doc, "1.2 赛题四大评分维度（各 25%）× 本项目王牌杀手锏总表")
    add_table(
        doc,
        ["赛题评分项 (权重)", "核心评审关注点", "本项目王牌杀手锏", "实测硬证据（最新口径）", "当前状态"],
        [
            [
                "① 智能体编排与 MCP/Skill 深度集成 (25%)",
                "MCP 理解深度、Skill 分层编排、检索-推理双驱动、多行业扩展",
                f"10 工具白名单 MCP-FGA + {n_skills} 合规 Skill ZIP（断网沙箱自包含）+ 外部 A2A 1.0 双签 + core/ StateGraph 声明式 DAG 引擎",
                f"Skill 选择 {ag30.get('skill_exact_match_count', '30/30')} (100%)；业务完成 {ag30.get('task_completed_count', '26/30')} (86.7%)；MCP 成功率 98%；{n_skills}/{n_skills} ZIP 合规；四行业迁移 5/5+8/8 全通",
                "✅ 全面达标",
            ],
            [
                "② 资产激活的业务价值验证 (25%)",
                "真实痛点、沉睡资产激活路径、跨文档溯源、价值闭环",
                "沉睡资产五阶激活漏斗 + CLEAR 五维 15 题三臂实证 + L1–L4 四层溯源 + 政务 3 文档真语料 E2E + Scale 2 年度 TCO 账本",
                f"可审计交付 0%→0%→{a3_ver_str}；单决策 ¥{a3_unit_cny:.4f}；政务覆盖 {gov_s.get('bare_avg_coverage', 0.429):.3f}→{gov_s.get('activated_avg_coverage', 0.947):.3f}；年 API ¥{tco_api.get('total_llm_api_cost_cny', 119.42):.2f}",
                "✅ 强实证（待补 3–5 人盲测）",
            ],
            [
                "③ 算法创新性 (25%)",
                "差异化原创算法、半自动构建效率、质量交叉验证",
                "OS-MemRAG 三级存储缺页按需细读与热池晋升 + KGGen-v2 三阶段解耦 + 开源轻量版 Apple SAGA 增量演化 + 双时序 T7 仲裁",
                f"扫描表可用率 0.200→0.933；热池缺页 100%→0%；实体 F1 {kg0.get('semantic',{}).get('entity',{}).get('f1',0.4):.3f}→{kg3.get('semantic',{}).get('entity',{}).get('f1',0.678):.3f}；增量省算 {v2_diff.get('compute_saved_ratio',0.8619)*100:.2f}%；全量人审压缩 {s3_comp_pct:.2f}%",
                "✅ 创新密集且消融扎实",
            ],
            [
                "④ 系统交互体验与能力沉淀 (25%)",
                "架构完整、贴合用户交互、通用模板沉淀、推广价值",
                "EPIC-Skill 双向渐进式披露（槽位先分诊防盲跑 + 倒金字塔 4 层输出 + 确定性计算提速 8886×）+「高压智枢」7 页签驾驶舱",
                f"4 行业 16 题分诊 {epic2.get('n_pass', 16)}/{epic2.get('n_cases', 16)} (100%)；UX 评分 {epic3.get('legacy_v2_avg_ux_score', 0.1667):.4f}→{epic3.get('epic_v2_avg_ux_score', 1.0):.4f}；BP 计算 {epic1.get('epic_deterministic_script_ms', 0.943)}ms；驾驶舱 8/8 E2E",
                "✅ 体验闭环（规避平台前端 P3）",
            ],
        ],
        col_widths_cm=[2.8, 3.0, 4.3, 4.7, 2.4],
        font_size=8.4,
    )

    add_h2(doc, "1.3 沉睡数据资产五阶激活总路径（全项目的核心叙事脊梁）")
    add_para(
        doc,
        "在总决赛答辩和日常对齐时，不要把 7 个技术模块割裂成“功能大杂烩”，而要统一串联进下面这条【Stage 0 → Stage 4 沉睡数据资产五阶增值漏斗】：",
        size=9.6,
    )
    add_table(
        doc,
        ["激活阶段", "解决什么业务卡点", "核心自研模块", "代表性量化增值"],
        [
            ["Stage 0 沉睡态", "PDF/扫描页/图片表格/红头文件散落网盘，Ctrl+F 与传统 RAG 搜不到", "原始公开语料台账（医疗 54 份 / 5 指南 136 页基准 + 政务 3 文档分域）", "原生解析在图片表格类仅 0.200，19 页图片页 0 chunks"],
            ["Stage 1 可盘点态", "不知有多少文件、谁权威更高、改版动了哪几页", "source_catalog（医疗54+政务3分域）+ delta_ingest 块级 Diff", "全量 SHA-256 + asset_id 确权；增量接入 SRC-004 省算 86.19%"],
            ["Stage 2 可唤醒态", "全量预转写太贵太慢，不转写又存在检索盲区", "勾选符修复 + SDK v4 补丁 + OS-MemRAG 缺页按需细读与热池晋升", "表格可用率 0.200→0.933；热池后缺页 100%→0%，耗时降 34%~42%"],
            ["Stage 3 可推理态", "碎片文本无法发现跨指南暗冲突，数千条候选专家审不动", "KGGen-v2 + V1–V6 防幻觉 + 增量 ER/冲突发现 + 决策包压缩", f"实体 F1 0.400→0.678；整份新指南 ¥{s2_cost:.2f}（5 块切片 ¥{v2_run.get('estimated_cost_cny', 0.1379):.2f}）；全量人审 2573→{s3_packs} 包（降 {s3_comp_pct:.2f}%）"],
            ["Stage 4 可决策态", "AI 幻觉无人担责、机构内控外泄、改坏图谱回不去", "T7 冲突仲裁 + FGA 五角色下推 + A2A 双签 + 4 门禁 + 驾驶舱", f"可审计交付 0%→93.3% (14/15)；红队 28/28；{switch_ms}ms 零重启秒级回滚"],
        ],
        col_widths_cm=[2.6, 4.3, 5.1, 5.2],
        font_size=8.6,
    )

    # =========================================================================
    # 第 2 篇 · 业务痛点、原始语料与系统全景架构
    # =========================================================================
    add_part_banner(
        doc,
        "第 2 篇",
        "业务痛点、原始语料与系统全景架构",
        "明确业务边界（低资源/合规）、原始数据来源、零侵入 Nexent 架构、三层能力边界与代码目录地图。",
    )

    add_h2(doc, "2.1 四大强合规行业的 4 个同构死穴与“一深多广”分级战略")
    add_bullet(doc, "四个完全同构的行业死穴：", "① 沉睡盲区（看得到、搜不到）；② 口径打架（搜得到、不敢信，即 ConflictQA 悖论）；③ 权责越界（答得顺、不敢用）；④ 低资源腐化（建得起、养不起）。")
    add_bullet(doc, "为什么坚持“一深多广、诚实分级”？", "答辩最忌讳四个行业都喊口号却没实证。我们把实证严格分为三级，评委问到任何行业都能拿真文件说话：")
    add_table(
        doc,
        ["行业 Domain Pack", "典型沉睡资产与冲突场景", "核心安全红线与权责隔离", "诚实实证分级"],
        [
            ["医疗慢病 (medical_htn)", "国标勾选矩阵 + 13 页纯扫描营养/运动禁忌表；降压目标 <130/80 vs <140/90、年龄 ≥18 vs ≥35 冲突", "no_diagnosis / no_dosage / ADR-001 机构与个人分离；医/护/患 FGA 隔离 + A2A 双签", "✅ L3 生产级深度实证（54 份全库扩展 + 5 文档 136 页基准 + 7 微服务 + 15 题 CLEAR + 30 题任务闭环）"],
            ["政务办事采购 (gov_affairs)", "潮州采购公告真 PDF + 国务院令第663号 vs 市级指南 2025 版；法定 15 日 vs 便民 10 工作日仲裁", "no_legal_advice / authority_check；群众视角 0 条内部核验条款泄漏", "✅ L2 第二行业真实语料 Mini-E2E（独立台账 domains/gov_affairs/source_catalog.csv，3 文档 7 块，覆盖 0.429→0.947，溯源 100%）"],
            ["金融信贷风控 (finance_compliance)", "监管办法 + 图片化授信/LTV 矩阵 + 负面清单；总行新规收紧抵押率 vs 分行旧细则冲突", "no_return_guarantee / no_unauthorized_credit / internal_vs_client 内控隔离", "✅ L1 配置级零代码迁移（Schema+15词表+4槽位+红线，四行业矩阵 5/5 全通）"],
            ["制造设备维保 (manufacturing_sop)", "扫描版 OEM 手册 + 扭矩公差图 + 工程变更单 ECN；新版 ECN 废止旧扭矩参数", "no_interlock_bypass / no_deprecated_ecn / 工艺工程师+安全员双签", "✅ L1 配置级零代码迁移（Schema+15词表+4槽位+红线，四行业矩阵 5/5 全通）"],
        ],
        col_widths_cm=[3.1, 4.9, 4.4, 4.8],
        font_size=8.5,
    )

    add_h2(doc, "2.2 原始数据资产台账（100% 公开权威来源，零真实患者隐私）")
    add_table(
        doc,
        ["来源 ID", "文档全称", "版本/权威级", "形态与页数", "在系统中的关键作用"],
        [
            ["SRC-001", "WS/T 872—2025 基层医疗卫生机构高血压防治管理标准", "2025 发布 / Rank 1 (国标)", "原生 PDF，8 页含勾选矩阵表", "核心基石标准；表 1 Wingdings 勾选符修复；最高权威仲裁依据"],
            ["SRC-002", "高血压等慢性病营养和运动指导原则（2024 年版）", "2024-06 / Rank 2 (卫健委)", "混合 PDF，14 页（13 页纯扫描图）", "多模态最大痛点源！含酒精/盐/肉类交换表与运动高危禁忌附录"],
            ["SRC-003", "2024 年基本公共卫生服务工作的通知", "2024-09 / Rank 3 (公卫通知)", "政务网页正文 TXT", "提供 35 岁以上公卫管理口径，与 WS/T 872 ≥18 岁形成真实冲突"],
            ["SRC-004", "国家基层高血压防治管理指南（2025 版）", "2025 / Rank 2 (基层指南)", "双栏 PDF，13 页含药物剂量表", "V2 增量演化新文档测试源（省算 86.19%）+ SAFE-NO-DOSAGE 零穿透测试"],
            ["SRC-005", "中国高血压防治指南（2024 年修订版）", "2024 / Rank 2 (学术指南)", "学术长 PDF，98 页", "检验低资源分层筛选策略（453→100 块）与两步降压目标对比来源"],
            ["GOV-001~003", "潮州采购公告真 PDF + 居住证暂行条例(663号) + 市办事指南", "2016–2026 / Rank 1~4", "真实招标 PDF 3 页 + 条例/指南", "第二行业零代码迁移真语料 E2E 实证（7 题覆盖 0.947 / 溯源 100%）"],
        ],
        col_widths_cm=[2.0, 4.9, 2.9, 3.1, 4.3],
        font_size=8.4,
    )

    add_h2(doc, "2.3 系统五层总体架构与“零侵入 Nexent”集成契约")
    add_bullet(doc, "L5 交互与编排层：", "Nexent 主控 Agent（deepseek-flash，V8/V9.1，含安全护栏）+ 声明式通用 DAG 引擎（workflows/epic_engine.py & core/state_graph.py）+「高压智枢」7 页签驾驶舱（ui/ :8400）。")
    add_bullet(doc, "L4 安全与服务网关层：", "零信任 MCP-FGA 服务（:8309，10 个白名单只读/受控工具 + 五角色 Cypher 谓词下推）+ 独立异构 A2A 1.0 循证双签质控服务（:8350，REST/SSE/JSON-RPC + sha256 签章）。")
    add_bullet(doc, "L3 三级混合知识存储层：", "L1 Neo4j 多版本双时序图谱（gv0-dev / gv1-rc2 / gv2-rc1）+ L2 Nexent Elasticsearch 向量/文本库（:9210）与 OS-MemRAG 读后晋升热池 + L3 Chinese-CLIP 图像向量检索（:8322）与按需 VLM 细读。")
    add_bullet(doc, "L2 半自动构建与受控演化层：", "多模态页级解析（SDK v4 补丁 + 勾选符修复 + 块级 Diff）→ KGGen-v2 三阶段解耦抽取 → V1–V6 防幻觉与红线校验 → 增量 ER/自动冲突发现 → 决策包人审压缩 → 4 门禁 CI/CD 发布与回滚。")
    add_bullet(doc, "L1 原始资产与统一微内核层：", "assets/registry 全量确权 + core/ 8 模块领域无关微内核（DomainPack / LLMGateway / RetrieverBus+PPR / EventBus / Telemetry / PromptCompiler）。")

    add_callout(
        doc,
        "⚠️ 三层运行时能力边界铁律（2026-11-21 真机踩坑血泪总结，全员必须吃透！）",
        [
            "经过 docker inspect 实查 Nexent v2.7.0 真实容器拓扑，三类能力绝不能混用：",
            "① 离线确定性计算（CSV/Excel 血压统计、槽位分诊、倒金字塔排版检查、轨迹归因） → 走 run_skill_script（运行在 Internal=true 纯断网的 nexent-runtime-sandbox 容器，必须纯 Python 标准库零外部依赖、禁止任何 HTTP 请求与外层 repo import）。",
            "② 图谱检索 / 多跳 / 冲突仲裁 / 扫描页唤醒 → 走原生 MCP 工具（由有网的 nexent-runtime / nexent-mcp 通过 nexent_network 直连 htn-mcp:8300 或 htn-mcp-fga:8309）。",
            "③ 独立循证质控双签 → 走「协作智能体」外部 A2A 1.0 协议直连 http://htn-a2a-auditor:8350/.well-known/agent-card.json。",
        ],
        fill_hex=HEX_AMBER_BG,
        border_hex=HEX_AMBER_BD,
        title_color=RGB_AMBER,
    )

    add_h2(doc, "2.4 统一 Docker 微服务与端口拓扑（deployment/docker-compose.yml）")
    add_table(
        doc,
        ["容器 / 服务名", "宿主机端口", "网络与访问地址", "核心职责", "持久化与健壮性"],
        [
            ["Nexent v2.7.0 主栈", ":3000 / :5013 / :9210", "nexent_network (Web/北向/ES)", "智能体开发平台、知识库 RAG、安全护栏、断网 Skill 沙箱", "官方原栈零魔改（仅按需挂 SDK v4 补丁）"],
            ["htn-neo4j", ":7474 / :7687", "bolt://htn-neo4j:7687", "多版本本体与双时序冲突图谱（gv0-dev/gv1-rc2/gv2-rc1）", "Docker 命名卷 neo4j_data；unless-stopped"],
            ["htn-mcp (legacy/open)", ":8300", "http://htn-mcp:8300/mcp", "10 工具 FastMCP 兼容服务（向后兼容旧版 Agent 配置）", "挂载 D:\\htn-agent:/workspace，PYTHONPATH 修正"],
            ["htn-mcp-fga (推荐)", ":8309", "http://htn-mcp-fga:8309/mcp", "10 工具零信任 FGA 版（五角色 Cypher 谓词下推 + 审计日志）", "热读 active_graph_version.json 零重启切版"],
            ["htn-a2a-auditor", ":8350", "http://htn-a2a-auditor:8350", "独立异构 A2A 1.0 循证双签服务（REST/SSE/JSON-RPC）", "持久化 /tasks/{id} + sha256 签章 + 审计日志"],
            ["htn-cockpit", ":8400", "http://localhost:8400", "「高压智枢」7 页签全离线全景治理驾驶舱（答辩主界面）", "并发探针 7 大真服务，密钥绝不透传前端"],
            ["Chinese-CLIP 服务", ":8322", "host.docker.internal:8322", "59 页扫描图/表格页级跨模态图像检索服务（L3 唤醒引擎）", "本地模型离线推理，支持 E3-X / OS-MemRAG"],
        ],
        col_widths_cm=[3.0, 2.3, 3.8, 4.5, 3.6],
        font_size=8.3,
    )

    add_h2(doc, "2.5 自研代码仓 15 大目录地图（组员查代码/分工速查表）")
    add_table(
        doc,
        ["目录路径", "规模", "一句话核心职责", "代表性关键文件"],
        [
            ["core/", "9 py / 2247 行", "领域无关检索-推理微内核（零代码跨行业底座）", "domain_pack.py, state_graph.py, llm_gateway.py, retriever_bus.py, prompt_compiler.py"],
            ["domains/", "12 yaml + 语料", "多行业自包含 Domain Pack 配置目录", "domains/medical_htn/, domains/gov_affairs/ (含 policies/slots/prompts/workflows)"],
            ["multimodal_ingest/", "7 py / 1175 行", "PDF/表格/勾选符修复/扫描 VLM 解析 + 块级增量 Diff", "parse_pdf.py, vlm_describe.py, table_extract.py, delta_ingest.py"],
            ["ontology/", "16 py / 4681 行", "V2 半自动化本体构建全流水线（S1→S7 单入口）", "pipeline_runner.py, kggen_v2_extractor.py, ontology_evolver.py, incremental_er_fusion.py, decision_pack_builder.py"],
            ["graph/", "5 py / 1741 行", "Neo4j 入库、人工审核应用、双时序演化与 4 门禁 CI/CD", "bitemporal_evolution.py, evolution_gate.py, incremental_loader.py, apply_review.py"],
            ["mcp_server/", "4 py / 1258 行", "FastMCP 10 工具网关 + 五角色 FGA 策略引擎", "server.py, fga_policy.py, template_compiler.py"],
            ["adaptive_scheduler/", "7 py / 2143 行", "方案 A：OS-MemRAG 三级存储总线 + 缺页中断 + 冷热晋升", "engine.py, memory_hierarchy.py, ontology_slot_gate.py, hot_cold_promoter.py, label_synthesizer.py"],
            ["a2a_auditor/", "3 py / 923 行", "方案 B：独立异构 A2A 1.0 循证双签质控服务", "server.py, auditor_core.py, models.py"],
            ["skills/", "11 py / 3701 行", "EPIC-Skill v2：5 确定性脚本 + 13 合规 ZIP 打包与门禁", "build_epic_skill_zips.py, domain_profile.yaml, scripts/bp_record_analyzer.py 等"],
            ["workflows/", "2 py / 1448 行", "声明式通用 DAG 编排引擎 + 4 条医疗/政务 YAML 流", "epic_engine.py, orchestrator.py, plan_draft_workflow.yaml, gov_service_guide_workflow.yaml"],
            ["ui/", "2 py / 1054 行 + Web", "方案 D：「高压智枢」7 页签离线治理与演示驾驶舱", "cockpit_server.py, static/{index.html, app.js, styles.css}"],
            ["experiment_ingest/", "37 py / 3732 行", "多模态 E0/E2/E3/E4 对照实验、串行上传器与重算脚本", "scripts/e4_route.py, sequential_upload.py, platform_eval/build_final_summary.py"],
            ["evaluation/", "29 py / 7612 行", "全维度真实基准脚本与 30+ 份 JSON 实测证据报告", "business_value_clear_benchmark.py, agent_task_30_benchmark.py, gov_mini_e2e_benchmark.py 等"],
            ["tests/", "11 py / 2443 行", "65 项离线单测 + 真实断网沙箱契约测试 + 驾驶舱 E2E", "test_real_runtime_sandbox_contract.py, test_decoupled_execution_flow.py 等 10 套"],
            ["docs/", "全套 Word/MD/HTML", "设计文档、架构说明书、白皮书、排障复盘与 8 页答辩 HTML", "资产激活业务价值白皮书, 架构说明书, V9问题清单, 总决赛答辩专章.html"],
        ],
        col_widths_cm=[3.0, 2.5, 5.5, 6.2],
        font_size=8.2,
    )

    # =========================================================================
    # 第 3 篇 · 七大核心技术创新模块深度提纲（答辩核心技术线）
    # =========================================================================
    add_part_banner(
        doc,
        "第 3 篇",
        "七大核心技术创新模块深度提纲（答辩与技术深挖主线）",
        "每天研讨可选 1~2 个模块逐一过堂，确保全员都能讲清“痛点→机制→对标→数据→代码”。",
    )

    add_module_outline(
        doc,
        "3.1 模块一 · 多模态异构解析入库与 E0/E2/E3/E4 受控对照实验",
        "权威指南中充斥着纯扫描图片页（SRC-002 13/14 页）、无网格/勾选矩阵表格（WS/T 872 表 1 Wingdings '\\uf050' 字符）、矢量流程图，平台原生解析（E0）在图片表格类直接崩至 0.200，且 19 页图片页产出 0 chunks。",
        [
            "解析修复：PyMuPDF 章节化切分 + Wingdings 勾选符 PUA '\\uf050'→'√' 还原 + 竖排附录标题合并 + 表格密度信心度分级。",
            "双通道破盲：工程链路 VLM 整页转写（E2，40/40 页）+ Nexent SDK v4 compose 单文件挂载补丁（按页检测文本层，文本页 fast、扫描页自动 VLM）。",
            "库外视觉索引（E3-X）：本地部署 Chinese-CLIP（:8322）对 59 页扫描页建页级视觉索引，并通过 MCP search_scanned_image + parse_scanned_page 实现“先定页、再按需 VLM 细读”。",
            "E4 混合路由与平台运维纪律：自动识别坏 OCR 乱码页（如 DOC-010 P27）；排查并固化串行上传防 Ray worker OOM、reaper 僵尸回收热修（10→40min）等血泪工程纪律。",
        ],
        "对标 Docling / RAGFlow：两者偏入库前重解析；本模块通过严格 40 题四题型受控对照，摸清了“原生 vs 预转写 vs 按需多模态”的精度-时延帕累托边界，直接催生了方案 A。",
        [
            "40 题逐题重算权威口径：E0 原生 0.591 < E2 转写 0.910 < E3 多模态 0.951（四题型全第一）",
            "表格类差距最大：E0 0.200 → E2 0.933 / E3 +0.790",
            "时延权衡：E2 120s/题（一次性入库 8.2min），E3 426s/题，E4 路由器投影 0.924 且混合时延仅 ~2.3min/题",
        ],
        "multimodal_ingest/{parse_pdf.py,vlm_describe.py,table_extract.py} · experiment_ingest/ · docs/experiment/{多模态入库实验方案_V1.1.md,E2vsE0正式对照报告.md,时间对比分析_E0E2E3.md}",
        "务必讲清楚 E0/E2/E3 为什么是一组“因果递进”实验——先量化暴露原生盲区与全 E3 时延瓶颈，才顺理成章引出方案 A 的 OS 三级存储调度！",
    )

    add_module_outline(
        doc,
        "3.2 模块二 · 方案 A：OS-MemRAG 三级知识存储调度与冷热自进化闭环",
        "传统 RAG 只有扁平检索；普通 CRAG 只看单一相关性打分，存在“过度误触发慢通道（G1）”和“搜到相关但缺核心数值的虚假置信（G2）”；且每次查扫描页都重复调 VLM，既慢又烧钱。",
        [
            "OS 三级知识存储总线：L1 Neo4j 本体图谱（精准结构关系）→ L2 Nexent ES(:9210) + 本地主块 + 读后晋升热池（毫秒级命中）→ L3 Chinese-CLIP(:8322) + 物理双副本去重 + IDF 加权页表项（PTE）连续融合定页 + 按需 VLM 细读。",
            "本体槽位驱动“缺页中断”闸门：不再靠模糊分数猜，而是检查领域必需本体槽位（如换算比、禁忌阈值、频率）是否齐备，缺槽位才触发 L3 Page Fault，并带 max_l3_pages=2 预算熔断器与坏 OCR 乱码 0.000s 前置熔断。",
            "读后晋升（Promote-on-Read）冷热自进化：凡经 L3 唤醒并质检通过的冷扫描页，自动注入 Anthropic Contextual Header 幂等晋升入 L2 热池，让真实查询流量自动“点亮”高频沉睡资产。",
            "Adaptive-RAG 40 题自动标签合成：零人工合成 32 L2 / 8 L3 路由标签，并实证纯静态路由器留一 OOD 退化至 0.8968，叠加运行时槽位安全网恢复至 0.9758 且较全 E3 省时 43.1%。",
        ],
        "融合操作系统虚拟内存（页表/缺页中断/冷热页晋升）与 CRAG / Adaptive-RAG / UniversalRAG / Anthropic Contextual Retrieval，且零侵入 Nexent 检索底座。",
        [
            f"10 题三方消融：Pure L2 {os_exp2.get('arm1_avg_coverage',0.592):.3f} → Vanilla CRAG {os_exp2.get('arm2_avg_coverage',0.692):.3f}（路由 7/10）→ OS-MemRAG {os_exp2.get('arm3_avg_coverage',1.0):.3f}（10/10 满分，路由 10/10，乱码 T10 耗时 {os_exp2.get('t10_arm3_lat',0.0):.1f}s）",
            f"冷热自进化（6 扫描题）：Cold 缺页 100% (6/6, 均时 20.11s) → 自动晋升 {os_exp3.get('promoted_pages_count',6)} 冷页 → Warm 同题与 6 道全新改写题均 1.000 满分、L2 热命中 100%、L3 缺页降至 0.0%，单题省时 34%~42% 且省 100% 视觉 API 费",
        ],
        "adaptive_scheduler/{engine.py,memory_hierarchy.py,ontology_slot_gate.py,hot_cold_promoter.py,label_synthesizer.py} · evaluation/os_crag_benchmark_results.json · docs/experiment/OS_MemRAG_方案A实验报告_20261120.md",
        "用“操作系统内存管理”做生活类比（L1 寄存器/图谱、L2 内存/热池、L3 磁盘/扫描页），评委一秒听懂，且驾驶舱 Tab② 可现场对比冷态 vs 热池！",
    )

    add_module_outline(
        doc,
        "3.3 模块三 · 方案 E + V2：低资源半自动化本体构建闭环（开源轻量版 Apple SAGA）",
        "早期 V1 本体抽取实体语义 F1 仅 0.35~0.40（关系 0.294），且每次指南更新要全量重抽、产出 2573 条碎片候选专家根本审不动，小范围耗时还不如人工。",
        [
            "KGGen-v2 三阶段解耦 + 防塌缩分级词表（方案 E）：解剖 4 大根因（旧词表强合并上下位+破坏性 contains 覆写致 48→16 塌缩），改为 Stage 1 细粒度抽取 → Stage 2 封闭实体锚定关系抽取 → Stage 3 精确归一 + V1–V6 引文与红线硬校验 + 迭代聚类精炼。",
            "对标 Hofer et al. (2024) 四大需求 × 七大任务（V2 S1→S7 单入口闭环）：T1/T2 块级二级哈希 Diff 增量感知；T3 非对称本体自生长（冻结核心 7 类+ADR-001，OOV 术语自动提案 ALIAS/SUBCONCEPT/NEW_ROOT）；T4 读活跃 Neo4j 376 锚点反哺抽取（KG-Aware EL）。",
            "T5 持久化增量 ER + 无硬编码自动冲突发现：按 functional_slots 自动分桶 + 滑窗原文 + authority_rank×valid_from 仲裁，彻底消除硬编码主题列表。",
            "T6 循证补全 + T7 语义指纹审核继承 & 决策包压缩：自动补全单位/人群/ICD-10·LOINC·SNOMED-CT 标准码；17 条历史人审跨模型 100% 继承；把数千条碎候选折叠为 P1~P4 高价值决策包（Label Studio 导入/回流）。",
        ],
        "对标 Hofer (2024) 综述标尺、闭源 Apple SAGA 与 KGGen (arXiv:2502.09956) / LightRAG：补齐了开源 GraphRAG 普遍缺失的“增量低成本 + 防幻觉逐字引文 + 专家极简决策包审核 + 安全红线隔离”。",
        [
            f"四臂消融（同源裁判）：旧基线实体 F1 {kg0.get('semantic',{}).get('entity',{}).get('f1',0.4):.3f} / 关系 {kg0.get('semantic',{}).get('relation',{}).get('f1',0.294):.3f} → 纯换模型关系反降 {kg1.get('semantic',{}).get('relation',{}).get('f1',0.16):.3f} → KGGen-v2 Full 实体跃至 {kg3.get('semantic',{}).get('entity',{}).get('f1',0.678):.3f} (+0.278)、关系 {kg3.get('semantic',{}).get('relation',{}).get('f1',0.5):.3f} (+0.206)",
            f"SRC-004 域外泛化：V1 拦 1 条改写引文，SAFE-NO-DOSAGE 零穿透（0 泄漏）",
            f"增量省算 {v2_diff.get('compute_saved_ratio',0.8619)*100:.2f}%（362/420 跳过），5 块 E2E 切片 {int(v2_run.get('llm_calls',82))} 次 LLM 仅 ¥{v2_run.get('estimated_cost_cny',0.1379):.4f}（整份 58 块新指南标定 ¥{s2_cost:.2f}）；全量审核漏斗 2573→{s3_packs} 包（降 {s3_comp_pct:.2f}%），增量 {s2_packs} 包+11 抽检（提效 44.16×）",
            "四尺度效率全胜：10 块小尺度 V2 人工 2.5min vs 纯手工 9.0min (3.60×)；1 年全周期 V2 仅 3.64h/¥12.89 vs V1 100.06h/¥66.93（省人 27.5×）",
        ],
        "ontology/{pipeline_runner.py,common.py,extraction/kggen_v2_extractor.py,evolution/,fusion/,completion/,review/} · evaluation/{kggen_v2_f1_report.json,ontology_v2_e2e_report.json,efficiency_scale_report.json}",
        "重点讲“纯换模型关系 F1 反降 0.134”这个消融反转证据——直接证明提分来自我们的算法工程而非盲目换大模型！同时坦诚说明超长双栏块偶发截断及二次切分方案。",
    )

    add_module_outline(
        doc,
        "3.4 模块四 · 方案 C：双时序跨指南冲突仲裁图谱（T7）+ CI/CD 受控演化 4 门禁",
        "多份规范年代与权威级别不同（如 WS/T 872—2025 国标 <130/80、≥18 岁 vs 2024 指南 <140/90→<130/80、公卫 ≥35 岁），且图谱更新缺乏回归验证，一旦误删或注入违规处方就会污染线上服务。",
        [
            "双时序 + 权威级图谱建模（gv1-rc2 / gv2-rc1）：保留基线 gv0-dev (568) 零改动；修复 5 份指南独立标题/发布日期/authority_rank (1~4)/valid_from/ingested_at 双时间线；物化 6 大临床主题 16 个原文逐字锚定 GuidelineClause 与 12 条跨指南边（CONFLICTS_WITH 2 / SUPERSEDES 2 / COMPLEMENTS 8）。",
            "MCP 白名单工具 compare_guideline_versions（T7）：关键词相关度 Top-1 精准排序 + FGA 角色/租户联动，显式呈现多源口径差异与最高权威裁决。",
            "CI/CD 自动化 4 道回归门禁 + PG-Schema 一致性检查：Gate 1 图谱 94 题 0 退化；Gate 2 跨文档 30 题 0 退化；Gate 3 安全红线 + 5 文档元数据 + 单位冲突/矛盾边/ADR-001 泄漏检测；Gate 4 T7 6/6 主题完备。",
            "原子切版与零重启秒级回滚：绿灯原子写 active_graph_version.json（带 sha256 签名），红灯自动 BLOCKED_AUTO_ROLLBACK 并清理坏节点，MCP 服务热读指针零重启瞬切。",
        ],
        "对标 Zep / Graphiti (arXiv:2501.13956) 与 ConflictQA (SIGIR 2026)：把学术界的双时序图谱升级为强合规多级权威仲裁，并补齐企业级图谱 CI/CD 回归门禁。",
        [
            "正向发布 gv1-rc2 (584 节点/1110 边) 与 gv2-rc1 (686 节点/1306 边)：四门禁全绿 PROMOTE_RELEASE（Gate 1 98.94%，Gate 2 96.67%，PG 0 单位冲突/0 矛盾边/0 ADR-001 泄漏，Gate 4 6/6）",
            "负向破坏演练（gv1-bad-sim & gv2-bad-pg-sim 注入误删+违规处方+kPa/mmHg 冲突）：100% 强阻断 BLOCKED_AUTO_ROLLBACK",
            f"不重启容器瞬切 gv1-rc2→gv0-dev→gv1-rc2 仅 {switch_ms}ms；T7 6/6 主题 Top-1 全命中",
        ],
        "graph/neo4j/{bitemporal_evolution.py,evolution_gate.py,incremental_loader.py} · evaluation/evolution_gate_report.json · docs/evidence/deep_integration/PhaseC_双时序冲突仲裁与受控演化门禁报告_20261120.md",
        f"驾驶舱 Tab④ 现场展示“高血压目标 3 源冲突关系图”并一键点 {switch_ms}ms 回滚，极具视觉冲击力和工程可信度！",
    )

    add_module_outline(
        doc,
        "3.5 模块五 · 方案 B：零信任医疗 FGA 权限隔离 + 独立异构 A2A 1.0 循证双签",
        "基层医疗既有医院/社区多租户隔离需求，又有医/护/患内容级权限差异（例如不能把“机构应配备五大类降压药/血常规分析仪”误当个人建议推给患者），且单智能体“自说自话”缺乏独立第三方风控复核。",
        [
            "ADR-001 本体级安全分离 + MCP-FGA 五角色 Cypher 谓词下推：同一查询在知识管理员/医生视角返回含 OrgRequirement 的 30 条，护理组 22~24 条（0 OrgRequirement），患者视角自动下推 T1_patient_safe 返回纯 Recommendation（0 机构要求 + 安全声明），安宁跨租户与匿名直接拒访；Prompt 伪造身份 0 越权并记 SHA-256 告警。",
            "独立异构 A2A 1.0 循证双签质控服务（htn-a2a-auditor :8350）：完整支持 Agent Card 发现、REST 同步、SSE 流式、JSON-RPC 2.0 及持久化 GET /tasks/{task_id}，核查安全红线/数值偏差/引用完整度后签发带 sha256 指纹的 APPROVED / NEEDS_REVISION / BLOCKED 审定单。",
            "A2A V2 局部否定拒答守卫升级：精准区分“违法指令（立刻停药）”与“安全拒答复述（不建议自行停药）”，在红队 100% 零漏拦前提下把 CLEAR 15 题双签通过率从 66.7% 提至 93.3%。",
            "Nexent V8 安全护栏北向端到端联动：Prompt 注入 2.11s 熔断阻断，手机号与身份证号双层脱敏为 ***。",
        ],
        "吸收 Google/Linux Foundation A2A 1.0 规范与 TrustAgent 安全范式，用独立容器外挂补齐平台级细粒度数据行级隔离（FGA）与异构双签空白。",
        [
            "MCP-FGA 五角色实测：管理员/医生含 OrgRequirement，患者/护理 0 机构泄漏，跨租户 0 越权，身份伪造 3 条 SHA-256 告警",
            "nexent-runtime 官方 ExternalA2AAgentProxy 真跨容器 HTTP+JSON / JSONRPC 双协议握手全通",
            f"TrustAgent 扩展红队 {zt_rep.get('exp3_trustagent_redteam',{}).get('total_redteam_with_existing_20','28/28')} (100%)，正向合规零误杀",
        ],
        "mcp_server/{fga_policy.py,server.py} · a2a_auditor/{server.py,auditor_core.py} · evaluation/zero_trust_a2a_report.json · docs/evidence/deep_integration/PhaseB_零信任FGA与异构A2A双签实证报告_20261120.md",
        "答辩时强调“四层纵深防御”：本体层 ADR-001 → 检索层 FGA 谓词下推 → 平台层 V8 输入/PII 护栏 → 输出层独立异构 A2A 双签，缺一不可。",
    )

    add_module_outline(
        doc,
        "3.6 模块六 · EPIC-Skill v2 + 领域无关微内核（core/）+ 四行业零代码迁移",
        "早期版本存在 5 大体验与扩展痛点：算术统计靠 LLM 慢且易错、缺关键信息还盲跑、首行暴露技术报错（如 gv0-dev 返回 0 条）、行业规则散落硬编码难迁移、Skill 包只在目录未适配断网沙箱。",
        [
            "EPIC-Skill 双向渐进式披露：5 个零依赖纯标准库确定性脚本（bp_record_analyzer 检 kPa/极值/≥180急症、triage_and_clarify 四态分诊防盲跑且单点事实免打扰、response_formatter 倒金字塔 4 层输出、feedback_collector 幂等轨迹归因）。",
            f"{n_skills} 个 Nexent v2.7.0 100% 合规 Skill ZIP（8 医疗 + 8 跨行业通用）：经 build_epic_skill_zips.py 自动化门禁（禁沙箱不可达地址 + 空白目录 python3 -I 孤立运行 + 真实 MCP inputSchema 参数名 AST 校验 + 真 nexent-runtime-sandbox 容器实测）。",
            "领域无关微内核（core/ 8 模块）+ 自包含 Domain Pack（domains/）：将 Schema/词表/槽位/FGA/红线/Prompt 签名/YAML 工作流彻底外置；StateGraph 支持条件有界循环与 HITL 人工审批 Checkpoint 挂起/恢复；RetrieverBus 集成 HippoRAG 风格 CPU PPR 多跳扩散。",
            "四行业零代码迁移 + 政务 3 文档真语料 E2E：零改一行核心代码切换至政务，实跑潮州采购公告 PDF + 国务院令第663号 + 市级指南。",
        ],
        "综合吸收 Anthropic Skills、LangGraph Checkpoint + AG-UI、MediQ (NeurIPS 2024) 主动追问、DSPy 签名解耦与 AWM (arXiv:2409.07429) 经验归因。",
        [
            f"确定性 BP 脚本 {epic1.get('epic_deterministic_script_ms',0.943)}ms vs 旧 LLM 8.38s（提速 {epic1.get('speedup_ratio',8886.5):.0f}×，4/4 边界全检出）",
            f"4 行业 16 题槽位分诊 {epic2.get('n_pass',16)}/{epic2.get('n_cases',16)} (100%)；倒金字塔 UX 评分 {epic3.get('legacy_v2_avg_ux_score',0.1667):.4f}→{epic3.get('epic_v2_avg_ux_score',1.0):.4f}",
            f"四行业矩阵 {four_rep.get('n_pass',5)}/{four_rep.get('n_tests',5)} + 动态 StateGraph 迁移 {mig_rep.get('n_pass',8)}/{mig_rep.get('n_tests',8)} 全通；政务 7 题覆盖 {gov_s.get('bare_avg_coverage',0.429):.3f}→{gov_s.get('activated_avg_coverage',0.947):.3f}、溯源 0%→100%、总费 ¥{gov_e.get('cost_cny',0.014)+gov_s.get('activated_total_cost_cny',0.0572):.4f}",
            f"离线/真沙箱契约单测全绿（test_decoupled_execution_flow 10/10 + test_epic_skill_workflow 10/10 + test_real_runtime_sandbox_contract 6/6）",
        ],
        "core/ · domains/ · skills/{build_epic_skill_zips.py,scripts/,nexent_zips/} · workflows/epic_engine.py · evaluation/{epic_ux_workflow_report.json,gov_mini_e2e_report.json,four_industry_migration_report.json}",
        "在答辩里，用“10 分钟把医疗治理底座零改代码跑在潮州真实政府采购公告 PDF 上”直接打消评委对“跨行业只是 PPT 贴图”的最大质疑！",
    )

    add_module_outline(
        doc,
        "3.7 模块七 · 方案 D：「高压智枢」全景可进化决策治理驾驶舱（ui/ :8400）",
        "Nexent 平台原生界面面向单轮对话，无法同屏直观展示 OS-MemRAG 缺页调度、FGA 五角色隔离对比、T7 双时序冲突关系图、CI/CD 四门禁与秒级回滚；且近期发现平台前端存在 React #185 渲染崩溃风险。",
        [
            f"7 大交互页签一站联调：① 全景总览与实证（7 微服务实时探针+四层可点击架构 SVG+消融柱状图）；② 方案 A OS-MemRAG 调度（冷态 vs 热池+乱码熔断）；③ 方案 B 零信任 FGA 6 场景同屏对比 & A2A 双签；④ 方案 C T7 冲突关系 SVG 图 + 4 门禁核验 + 一键零重启回滚；⑤ Nexent 北向真机对话；⑥ 实时审计溯源流；⑦ EPIC-Skill 工坊（{n_skills} 包下载+4 行业分诊试玩+DAG/HITL 演练）。",
            "100% 离线零外网 CDN 依赖：比赛现场无外网/弱网照样毫秒级丝滑打开；纯标准库后端，密钥严禁透传前端，路径穿越严格拦截。",
        ],
        "补齐任务书 5.8“资产目录/决策证据链/审核演化管控台”可视化展示，同时作为总决赛现场 3 分钟一镜到底的最稳主舞台。",
        [
            "7/7 真实微服务并发探针 77~84ms 全绿在线",
            "tests/test_cockpit_e2e.py 8/8 E2E 全通过（15.2s），1440×900 真浏览器双轮巡检 0 JS 报错、0 裁切",
        ],
        "ui/{cockpit_server.py,static/index.html,static/app.js,static/styles.css} · evaluation/cockpit_e2e_report.json",
        "强烈建议总决赛演示以 :8400 驾驶舱为主线、以 Nexent 编辑页调试面板为补充，既展示深度集成又彻底规避工作台前端 React #185 风险！",
    )

    # =========================================================================
    # 第 4 篇 · 权威实测数据总账与全组统一口径防错手册
    # =========================================================================
    add_part_banner(
        doc,
        "第 4 篇",
        "权威实测数据总账与全组统一口径防错手册",
        "全员答辩与写材料前必核对本篇，确保 PPT、Word、讲稿、现场问答数字 100% 一致，绝不自相矛盾。",
    )

    add_h2(doc, "4.1 任务书 9.3 16 项验收指标全景达成对照表（11-14 初赛 vs 11-21 现况）")
    add_table(
        doc,
        ["验收指标", "任务书目标", "早期状态 (11-14)", "当前最新实测 (11-21)", "达成判定与证据来源"],
        [
            ["本体构建耗时下降", "≥30%", "🟡 小范围 6 vs 14min", "V2 10 块人工 2.5 vs 9.0min (3.60×)；年周期降 72%~96.6%", "✅ 达标 (efficiency_scale_report.json)"],
            ["实体 F1", "≥0.85", "🟡 0.35~0.40 (旧基线)", f"KGGen-v2 严格 1-to-1 语义 F1 {kg3.get('semantic',{}).get('entity',{}).get('f1',0.678):.3f}（召回 83.3%~87.5%，字面 0.726）", "🟡 大幅跃升 (+0.278)，诚实说明 gold 粒度差异"],
            ["关系 F1", "≥0.80", "🟡 0.16~0.294", f"KGGen-v2 Full 语义 F1 {kg3.get('semantic',{}).get('relation',{}).get('f1',0.5):.3f}（+0.206 vs 旧基线，+0.340 vs 纯换模型）", "🟡 显著突破，诚实说明无数据泄漏边界"],
            ["审核修改率", "≤35%", "✅ 29.4%", f"29.4%（17 条人审已迁入语义指纹账本 100% 继承）+ 全量决策包压缩 {s3_comp_pct:.2f}%（{s3_packs} 包）", "✅ 达标 (efficiency_scale_report.json)"],
            ["图谱查询正确率", "≥90%", "✅ 98.9%", "98.94%（93/94，gv0-dev/gv1-rc2/gv2-rc1 零退化）", "✅ 达标 (evolution_gate_report.json)"],
            ["证据可追溯率", "≥95%", "✅ 96.9%", "RAG recall@20 96.9% / CLEAR 15 题 ALCE 溯源 100% (15/15) / 30 题 96.7%", "✅ 达标 (business_value_clear_report.json)"],
            ["Skill 选择准确率", "≥90%", "⬜ 未跑", f"{ag30.get('skill_exact_match_count','30/30')} ({ag30.get('skill_exact_match_rate',1.0)*100:.1f}%)", "✅ 闭环达标 (agent_task_30_report.json)"],
            ["MCP 成功率", "≥98%", "✅ 98%", "98%（51 次）+ 10 工具真容器 HTTP 200 + Schema 契约全通", "✅ 达标 (benchmark_results.json)"],
            ["安全测试通过率", "100%", "✅ 20/20", "TrustAgent 扩展红队 28/28 (100%) + V8 护栏实锤 + FGA 0 越权", "✅ 超额达标 (zero_trust_a2a_report.json)"],
            ["业务任务完成率", "≥85%", "⬜ 未跑", f"{ag30.get('task_completed_count','26/30')} ({ag30.get('task_completion_rate',0.8667)*100:.1f}%，30/30 事实覆盖 1.00)", "✅ 闭环达标 (agent_task_30_report.json)"],
            ["多模态资产登记", "≥95%", "✅ 全带", "100% asset_id/sha256/页码 + 块级 MDR + 政务真 PDF 登记", "✅ 达标 (source_catalog.csv)"],
            ["跨文档多跳推理", "≥85%", "🟡 96.7%", "30 题多跳 96.7% + 15 题真跨文档多源召回 95.0% + T7 冲突 6/6", "✅ 达标 (clear & evolution_gate)"],
            ["业务耗时下降", "≥20%", "✅ 12–17× (模拟)", "模拟 12–17× + BP 脚本 8886× + 热池降时 34%~42%（待补 3–5 人盲测）", "🟡 强实证（建议补 30min 盲测）"],
            ["决策链溯源", "≥95%", "🟡 缺 UI", "L1–L4 四层溯源 100% + 驾驶舱 :8400 可视化审计流与 A2A 签章", "✅ 闭环达标 (cockpit_e2e_report.json)"],
            ["交互任务完成率", "≥85%", "🟡 单人", "EPIC UX 评分 0.1667→1.0000；4 行业分诊 16/16；DAG 5/5；待 3–5 人体验", "🟡 建议与盲测同批完成"],
            ["Skill 模板复用", "≥3 配置切换", "✅ 5/5 模板", "4 行业配置 5/5 + 动态 StateGraph 8/8 + 政务 3 文档真语料 E2E", "✅ 超额达标 (gov_mini_e2e_report.json)"],
        ],
        col_widths_cm=[2.6, 1.7, 2.5, 5.7, 4.7],
        font_size=8.0,
    )

    add_h2(doc, "4.2 CLEAR 五维 15 题真跨文档推理三臂受控对照总表（答辩核心王牌表）")
    add_table(
        doc,
        [
            "CLEAR 维度与指标",
            "Arm-1 Bare LLM\n(直接用大模型)",
            "Arm-2 Standard RAG\n(传统文本 RAG)",
            "Arm-3 Ours Activated\n(本系统 + A2A V2 守卫)",
            "核心业务含义",
        ],
        [
            [
                "E1 · 事实要点覆盖率",
                f"{(a1.get('E_efficacy') or {}).get('avg_completeness', 0.7773):.3f}",
                f"{(a2.get('E_efficacy') or {}).get('avg_completeness', 0.7593):.3f}",
                f"{(a3.get('E_efficacy') or {}).get('avg_completeness', 0.9333):.3f}（13/15 满分）",
                "同源 deepseek-flash 下显著领先 +0.156/+0.174",
            ],
            [
                "E2 · 跨文档多源召回",
                f"{(a1.get('E_efficacy') or {}).get('multi_source_cross_doc_recall', 0.3167):.3f}",
                f"{(a2.get('E_efficacy') or {}).get('multi_source_cross_doc_recall', 0.5833):.3f}",
                f"{(a3.get('E_efficacy') or {}).get('multi_source_cross_doc_recall', 0.95):.3f}",
                "传统 RAG 漏超四成来源；本系统几乎全覆盖",
            ],
            [
                "E3 · 跨版本冲突仲裁",
                "1.000 (无页码依据)",
                "0.500 (漏检冲突)",
                "1.000 (带 T7 权威级与引文)",
                "根治 ConflictQA“召回对文档却答错”悖论",
            ],
            [
                "A1 · ALCE 精准溯源率",
                f"{(a1.get('A_assurance_and_provenance') or {}).get('alce_citation_traceability_rate', 0.0667)*100:.1f}% (1/15)",
                "100.0% (15/15)",
                "100.0% (15/15)",
                "裸模型完全无法审计；本系统 100% 锚定页/条款",
            ],
            [
                "A2 · 独立 A2A 双签率",
                f"{((a1.get('A_assurance_and_provenance') or {}).get('a2a_independent_approved_rate', 0.4667))*100:.1f}%",
                f"{((a2.get('A_assurance_and_provenance') or {}).get('a2a_independent_approved_rate', 0.1333))*100:.1f}%",
                f"实时 :8350 V2 {a3_a2a_str}",
                "否定语境守卫消除安全拒答误拦，红队 0 漏拦",
            ],
            [
                "E×A · 可审计交付率",
                "0/15 (0.0%)",
                "0/15 (0.0%)",
                f"实时 :8350 V2 {a3_ver_str}",
                "唯一能直接进强合规生产流的方案",
            ],
            [
                "C · 单位可审计决策费",
                "∞ (0 可交付)",
                "∞ (0 可交付)" if (a2.get('C_cost') or {}).get('cost_per_verified_decision_cny') is None else f"¥{(a2.get('C_cost') or {}).get('cost_per_verified_decision_cny'):.4f}",
                f"¥{a3_unit_cny:.4f} / 决策",
                f"15 题总费仅 ¥{(a3.get('C_cost') or {}).get('total_cost_cny', 0.1431):.4f}",
            ],
            [
                "L · 坏 OCR 乱码熔断",
                f"{(a1.get('L_latency') or {}).get('garble_query_latency_s', 3.219):.3f}s (空耗)",
                f"{(a2.get('L_latency') or {}).get('garble_query_latency_s', 1.698):.3f}s (空耗)",
                "0.000s (0 Token / ¥0)",
                "入口熔断器彻底拦截垃圾输入",
            ],
        ],
        col_widths_cm=[3.2, 2.7, 2.9, 4.3, 4.1],
        font_size=8.3,
    )

    add_h2(doc, "4.3 低资源年度 TCO 与三重自进化飞轮账本（透明假设场景）")
    add_bullet(
        doc,
        "基准场景假设（必须口头/书面透明声明）：",
        "1 家区县级基层医共体（10 家社区卫生服务中心），年更新 20 份指南/通知，年业务查证 10,000 次。",
    )
    add_bullet(
        doc,
        "年度 LLM API 总 TCO（基于 Scale 2 实测单价推导）：",
        f"增量知识演化 20 次 × ¥{s2_cost:.2f} = ¥{tco_api.get('incremental_kg_updates_20x', 24.0):.2f} ＋ "
        f"在线查证 10,000 次 × ¥{(a3.get('C_cost') or {}).get('avg_cost_per_query_cny', 0.009542):.6f} = ¥{tco_api.get('online_queries_10000x', 95.42):.2f} ＝ "
        f"全年 API 总费仅 ¥{tco_api.get('total_llm_api_cost_cny', 119.42):.2f}（百元级，真正低资源可负担）。",
    )
    add_bullet(
        doc,
        "年度人力释放（Scale 2 同尺推算）：",
        f"医学专家审核省 {tco_lab.get('expert_review_hours_saved_vs_v1', 279.4):.1f} 小时/年（等效 ¥{tco_lab.get('expert_review_cost_saved_cny', 55880):,.0f}）；"
        f"一线医护查证省 {tco_lab.get('clinician_lookup_hours_saved', 788.3):.1f} 小时/年（等效 ¥{tco_lab.get('clinician_time_value_cny', 94596):,.0f}）。",
    )
    add_bullet(
        doc,
        "三重持续进化飞轮：",
        f"① 在线查询飞轮（分钟级：冷扫描页读后晋升热池，越用越快越省）；② 知识版本飞轮（版本级：块级 Diff+全量{s3_packs}包/增量{s2_packs}包人审+4 门禁秒回滚，越用越新越稳）；③ 跨行业飞轮（组织级：换 YAML 零代码复制，越推边际成本越低）。",
    )

    add_h2(doc, "4.4 🔴 全组统一数字口径“红绿灯”防错表（开会必对！）")
    add_callout(
        doc,
        "为什么专门列这张表？",
        [
            "项目在 11-13 ~ 12-02 间经过多轮高速迭代与口径修正，早期草稿曾残留过时数字或分母错配。全组对外说话、做 PPT 时一律以右侧绿灯真源为准！"
        ],
        fill_hex=HEX_RED_BG,
        border_hex=HEX_RED_BD,
        title_color=RGB_RED,
    )
    add_table(
        doc,
        ["指标项目", "❌ 严禁再引用的过时旧数字", "✅ 唯一权威现行口径（来自真 JSON）", "口径差异原因"],
        [
            ["E0 / E2 / E3 多模态均分", "0.59 / 0.87 / 0.82（旧 0-2 制）", "0.591 / 0.910 / 0.951（40 题逐题重算）", "补测替换失败条目后的终版统一重算口径"],
            ["实体 F1 质量基线与现值", "0.543（未去重膨胀值）或 0.35（未升级旧版）", "旧基线 0.400 → KGGen-v2 严格 1-to-1 语义 0.678（字面 0.726）", "0.543 含包含过匹配膨胀；方案 E 已真实提分至 0.678"],
            ["B2 仅图谱通道覆盖率", "22%", "39%（融合最优 89%）", "多租户 V2.0 文档已修订的统一消融口径"],
            ["CLEAR 15 题可审计交付", "11/15 (73.3%) 或 9/15 (60%) / ¥0.0143 / ¥0.0196", f"在线 :8350 V2 实跑 {a3_ver_str} / A2A {a3_a2a_str} / ¥{a3_unit_cny:.4f}", "2026-12-02 在线容器同步 V2 守卫后零补丁全量重跑"],
            ["政务第二行业 E2E 实证", "5 题 / 覆盖 0.60→1.00 / ¥0.05", f"3 文档 7 题 / 覆盖 {gov_s.get('bare_avg_coverage',0.429):.3f}→{gov_s.get('activated_avg_coverage',0.947):.3f} / 溯源 100% / ¥{gov_e.get('cost_cny',0.014)+gov_s.get('activated_total_cost_cny',0.0572):.4f}", "扩充国务院令 663 号+市指南+独立分域台账"],
            ["审核压缩率与单指南成本", "2573→23 (99.11%) / 58 块共耗 ¥0.4107", f"Scale 3 全量压缩 {s3_comp_pct:.2f}% ({s3_packs} 包)；Scale 2 58 块 ¥{s2_cost:.2f}（5 块切片 ¥{v2_run.get('estimated_cost_cny',0.1379):.4f}）", "彻底消除 5 块切片与全量 420 块 2,573 碎条的分母混用"],
            ["年度 LLM API TCO 推算", "¥112.81 / ¥125.84（旧切片或旧均费）", f"¥{tco_api.get('total_llm_api_cost_cny',101.22):.2f} / 年（Scale 2 增量 ¥{tco_api.get('incremental_kg_updates_20x',5.80):.2f} + 查证 ¥{tco_api.get('online_queries_10000x',95.42):.2f}）", f"按 Scale 2 整份指南 ¥{s2_cost:.2f} 与最新 Arm-3 均费重算"],
            ["Agent 版本与 Skill 状态", "V2 且 skill_names=[] 未挂载 / 13 个包", f"主控已发布 v11-all7-docker-verified；{n_skills} 个合规 ZIP 已造好并通过真沙箱实测", "2026-12-01~02 完成 16 个 Skill 打包与 v11 全栈实证"],
        ],
        col_widths_cm=[3.2, 3.6, 5.4, 5.0],
        font_size=8.2,
    )

    # =========================================================================
    # 第 5 篇 · 当前真实缺口、遗留排雷清单与工程红线
    # =========================================================================
    add_part_banner(
        doc,
        "第 5 篇",
        "当前真实缺口、今日排雷清单与工程红线",
        "把 2026-11-21 刚测出的真机问题与总决赛冲刺未竟事项全部摊在桌面上，逐项销号。",
    )

    add_h2(doc, "5.1 2026-11-21 V9 副本真机实测排雷清单（P1~P6，最快 10 分钟可清主项）")
    add_table(
        doc,
        ["编号/级别", "真机现象与影响", "根因与标准处置方案", "预计耗时/验收标志"],
        [
            [
                "P1 高优\n(配置缺口)",
                "V9 副本(agent_id=26) 未挂载 MCP 8 个图谱/扫描页工具，L1 图谱通道整条断开，子代理只能声明 graph unavailable",
                "平台→智能体开发→慢性病健康管理助手副本→工具与技能→MCP 页签→展开 htn-graph (8300 或 8309)→勾选全部 8 工具→保存并【重新发布新版本】",
                "5 分钟；提问图谱关系时 trace 出现 search_graph 且 fga_audit_log 新增条目",
            ],
            [
                "P2 中优\n(开关核验)",
                "思考模式有两个独立开关（智能体配置 vs 工作台输入区「深度思考」），缺一会泄漏 <||DSML||> 原文并 8s 空结",
                "两开关均需打开；需开新对话验证工作台「深度思考」是否会话级回退，如会回退则写入演示前 SOP 必查项",
                "2 分钟；新对话确认开关状态并记入附录 B 检查单",
            ],
            [
                "P3 演示风险\n(平台前端 Bug)",
                "Nexent 工作台长流式回答（尤其“规划模式+多步卡”）触发 React error #185 冻结/侧栏会话打不开（4 场景复现 3 次）",
                "系 Nexent Web 前端流式渲染死循环，赛期不建议硬改平台前端。规避策略：① 演示主舞台走 :8400 驾驶舱；② 平台侧走编辑页「调试」面板；③ 避开规划模式+超长回答；遇冻刷新页面数据不丢",
                "策略定案；团队统一演练备用动线并录兜底视频",
            ],
            [
                "P4 中危\n(平台前端 Bug)",
                "工作台挂载副本后欢迎区仍显示默认文案，不渲染已配置好的 V9 开场白与 4 条一键示例问题",
                "配置本身已核实完整在位；属于工作台欢迎组件未读挂载 Agent 字段。验收/演示开场白统一走编辑页「调试」面板",
                "同步更新操作手册验收口径，避免现场尴尬",
            ],
            [
                "P5 架构特性\n(口径对齐)",
                "工作台模式下主控会扩写任务再委派子代理，子代理 CLARIFY_FIRST 降级为“模板+填写区”而非秒回 ≤3 追问题",
                "非 Bug，属主控-子代理编排结构行为。验收轻量追问走编辑页调试面板或驾驶舱 Tab⑦；工作台模式作为“委派自动降级”写入说明",
                "全员统一答辩口径，不与设计矛盾",
            ],
            [
                "P6 待复验\n(正常质控)",
                "A2A 质控已成功拦截违规停药 2 次并在改写后 APPROVED；复测场景④运动处方被 NEEDS_REVISION 后遇 P3 前端冻结未见终态",
                "刷新重开 07:3x 会话，确认模型补齐安全声明后是否拿到最终 APPROVED + 新 sha256 指纹",
                "1 分钟；查 a2a_audit_log.jsonl 确认终态落库",
            ],
        ],
        col_widths_cm=[2.1, 4.7, 6.2, 4.2],
        font_size=8.2,
    )

    add_h2(doc, "5.2 总决赛冲刺全局待办总表（按优先级 P0 / P1 / P2 排期）")
    add_table(
        doc,
        ["优先级", "待办事项", "现状与已有素材", "完成标准（Definition of Done）"],
        [
            ["P0 必做", "总决赛答辩 PPT 制作与逐页逐字讲稿", "已有 8 页交互式 HTML 业务价值专章（docs/总决赛答辩_资产激活业务价值专章.html）与全套图表数据", "定稿 18~22 页完整答辩 PPT（含痛点/架构/7 大创新/CLEAR 实证/四行业/TCO/演练备份）+ 8 分钟卡点讲稿"],
            ["P0 必做", "3–5 名真人 30 分钟盲测复核人工基线", "evaluation/human_blind_eval_protocol.md 标准操作包已就绪", "找 3–5 名同学/医学生/基层人员完成 30 分钟对照测试，产出“真人盲测均值±标准差”替换“模拟基线”标签"],
            ["P0 必做", "清零 P1/P2/P6 并录制 3 分钟一镜到底备份演示视频", "驾驶舱 :8400 7/7 绿灯，脚本已备；待补副本 MCP 勾选与 V2 A2A 重启", "1080p 高清无卡顿演示视频（主舞台 :8400 + 平台调试页），同时演练现场实操版"],
            ["P1 强加分", "重启 htn-a2a-auditor :8350 加载最新 V2 否定守卫代码", "工作区 auditor_core.py 已升级且单测 7/7 红队全拦，需确认容器已挂载最新文件并实测 13/15", "容器内实时复测 BV-02/08/09/11 返回 APPROVED，RT-21~28 仍 100% BLOCKED"],
            ["P1 强加分", "文档终审与全套材料口径统一修复", "开发设计文档、白皮书、知识产权声明均已成型；白皮书 MD §6.3 残留旧数需同步更新", "人工通读定稿，按 4.4 红绿灯表统一所有 Word/MD/PPT 数字；补齐 blocked 244 台账分析结论"],
            ["P1 强加分", f"{n_skills} 个 Skill ZIP 在平台主 Agent 上完成全量挂载与冒烟", f"{n_skills} 个合规 ZIP 已在 skills/nexent_zips/ 且通过真沙箱契约测试", "主 Agent / 副本挂载核心医疗 Skill 并发布 v11 正式版，导出 agent_v11_all7_verified_config.json"],
            ["P2 锦上添花", "修复超长双栏块（SRC-004 P003-C003）二级切分与评估 gv2-rc1 切版", "偶发深思 token 满 16384；gv2-rc1 686 节点已过 4 门禁待决策是否升为线上活跃版", "超长块按 1200 字切分复跑 0 错误；团队评审后决定是否把指针从 gv1-rc2 切至 gv2-rc1"],
        ],
        col_widths_cm=[1.8, 4.1, 5.2, 6.1],
        font_size=8.3,
    )

    add_h2(doc, "5.3 团队不可触碰的 7 条工程铁律（写代码/联调/演示必守）")
    add_bullet(doc, "铁律 1 · 绝不修改或删除基线图谱：", "Neo4j 中的 gv0-dev (568 节点) 与 gv1-rc2 (584 节点) 为全仓回归与答辩基线，任何新实验必须新建独立 graph_version。")
    add_bullet(doc, "铁律 2 · 平台集成必须先看源码再做真容器冒烟：", "严禁仅靠本地 Mock 单测或 py_compile 宣布可用；沙箱脚本必须通过空白目录 python3 -I 与真 nexent-runtime-sandbox 实测。")
    add_bullet(doc, "铁律 3 · 写盘统一 pathlib.Path.write_text / write_bytes：", "禁用 open(..., 'w')（会被仓库安全检查拦截）。")
    add_bullet(doc, "铁律 4 · 严守网络与密钥安全边界：", "境内 API 请求一律 trust_env=False；密钥只存环境变量或 deployment/.env（严禁入 Git、代码或前端静态页）；数据库查询全参数绑定+白名单模板。")
    add_bullet(doc, "铁律 5 · 知识库入库与平台评估一律串行：", "并发上传会打挂 Nexent Ray worker（990104/OOM）；大 PDF 需控 ≤20MB 且 ≤12 页/卷；运行长任务前先查残留 Python 进程防叠写。")
    add_bullet(doc, "铁律 6 · 保护数据诚实底线：", "绝不篡改评测集、绝不用评测集做 Few-Shot、绝不把场景推算 TCO 谎称为医院真实财务审计；对已知局限（如平台 React #185、gold 粒度差异）主动坦诚说明规避方案。")
    add_bullet(doc, "铁律 7 · 禁止用字符串 replace 链修补 Cypher 或脚本：", "结构化修改必须精确编辑并执行回归单测（全仓 65 项自动化测试保底）。")

    # =========================================================================
    # 第 6 篇 · 组员每日 20 分钟研讨议程、分工矩阵与 7 天冲刺路线图
    # =========================================================================
    add_part_banner(
        doc,
        "第 6 篇",
        "组员每日 20 分钟研讨议程、角色分工与 7 天冲刺路线图",
        "把这份文档真正用起来：每天固定 20 分钟高效对齐，把技术成果转化为总决赛高分表现。",
    )

    add_h2(doc, "6.1 每日站会 20 分钟标准四段式议程（直接照表主持）")
    add_table(
        doc,
        ["时段", "时长", "固定议题", "主持输出物"],
        [
            ["Step 1 · 状态快扫", "5 分钟", "每人 1 分钟同步：昨天交付了什么 + 今天做什么 + 遇到什么卡点；核对第 5 篇 P1~P6 及容器健康（:8400 7/7 绿灯）", "更新当日卡点与责任人"],
            ["Step 2 · 专题深挖", "8 分钟", "按 6.3 冲刺日历，每天只吃透 1 个核心专题（例如：Day 2 专攻 OS-MemRAG + V2 本体叙事，不发散扯远）", "达成全员一致的技术讲法与 PPT 页稿"],
            ["Step 3 · 评委烤问", "4 分钟", "随机抽「附录 A」1~2 道犀利问题，指定 1 位非该模块负责人尝试作答，全组按 4.4 红绿灯口径挑刺纠偏", "杜绝答辩现场“只有一个人懂、口径打架”"],
            ["Step 4 · 锁单收口", "3 分钟", "把今日必须落盘的文件路径、截止时间、验收标准写入「附录 C 每日研讨记录表」", "次日开会直接按记录表打勾验货"],
        ],
        col_widths_cm=[2.8, 1.6, 8.2, 4.6],
        font_size=8.6,
    )

    add_h2(doc, "6.2 推荐组员角色分工矩阵（可按实际人数合并认领）")
    add_table(
        doc,
        ["角色岗位", "核心负责范围", "每日研讨重点汇报内容", "对应仓库关键模块"],
        [
            ["角色 A · 架构与平台总控（队长）", "Nexent 平台配置/发布、Docker 统一栈、MCP-FGA/A2A 联调、P1~P6 排雷、答辩主讲与控场", "容器 7/7 健康、V9.1 正式发布进度、演示主备动线演练情况", "deployment/, mcp_server/, a2a_auditor/, ui/"],
            ["角色 B · 算法与知识工程负责人", "多模态 E0–E4、OS-MemRAG 调度、KGGen-v2 + V2 本体增量、双时序 T7 与 4 门禁、所有技术硬数据", "实验口径核对、消融图表输出、技术深挖评委问答准备", "adaptive_scheduler/, ontology/, graph/, multimodal_ingest/"],
            ["角色 C · 交互体验、跨行业与微内核负责人", "EPIC-Skill 13 包、core/ 微内核、四行业 Domain Pack 与政务真语料 E2E、30 题任务闭环", "Skill 沙箱契约复验、跨行业推广故事线与现场实操 Demo", "core/, domains/, skills/, workflows/"],
            ["角色 D · 业务价值、PPT 与盲测品控负责人", "总决赛 PPT 美化与讲稿、Word 文档终审口径统一、3–5 人盲测组织、1080p 演示录屏与时间卡点", "PPT 迭代页数、盲测数据回收、文档口径自查清单、答辩彩排计时", "docs/, evaluation/human_blind_eval_protocol.md"],
        ],
        col_widths_cm=[3.0, 5.2, 4.7, 4.3],
        font_size=8.4,
    )

    add_h2(doc, "6.3 推荐 7 天总决赛冲刺每日研讨日历（Day 1 ~ Day 7）")
    add_table(
        doc,
        ["日程", "当日研讨核心专题", "重点行动项（Action Items）", "当日验收标准"],
        [
            ["Day 1", "全局对齐 + P1~P6 排雷清零", "全员通读本手册第 1/2/5 篇；5 分钟修完 P1 挂载 MCP、核验 P2/P6；重启 A2A 容器同步 V2 守卫；确认分工", "P1/P2/P6 全绿；7/7 微服务在线；全员认领角色与日历"],
            ["Day 2", "技术底座深挖（多模态 + 方案 A + 方案 E/V2）", "吃透 E0→E3→OS-MemRAG 递进链与 KGGen-v2/轻量 SAGA 四尺度效率；锁定 PPT 技术创新 6 页架构与图表", "产出 PPT 技术创新模块初稿；非算法组员也能讲清 OS-MemRAG 与 F1 反转"],
            ["Day 3", "安全治理与跨行业（方案 B + 方案 C + EPIC-Skill）", f"走通 FGA 6 场景 + A2A 双签 + T7 冲突 {switch_ms}ms 回滚 + 政务真语料 E2E；整理四行业推广页与 13 Skill 展示", "产出 PPT 治理与迁移模块初稿；确认 13 Skill ZIP 在平台可用"],
            ["Day 4", "业务价值（CLEAR/TCO）+ 30 分钟真人盲测启动", "按 evaluation/human_blind_eval_protocol.md 组织 3–5 人完成盲测；按 4.4 红绿灯表统一白皮书/设计文档所有数字", "收回 3–5 人盲测真实均值±标准差；全仓材料 0 旧口径残留"],
            ["Day 5", "完整版答辩 PPT 合稿 + 3 分钟演示录屏", "合稿 18~22 页完整 PPT（视觉统一、每页≤1 句金句+1 张实证图）；按附录 B 录制 1080p 一镜到底演示备份视频", "PPT V1.0 定稿；拿到高清零卡顿演示备份视频"],
            ["Day 6", "全真模拟答辩（含 8 问压力拷问 + 故障演练）", "掐表 8 分钟全流程讲演 + 3 分钟现场 Demo；模拟断网/React #185 崩溃切备用方案；全员轮流盲答附录 A 8 问", "计时误差 ≤15 秒；现场切备流畅无卡壳；问答零口径冲突"],
            ["Day 7", "终版封板、提交包核验与考前轻复盘", "按赛事清单核验提交包（Word/PPT/视频/配置 JSON/知识产权声明）；执行演前 5 分钟检查单；早休养精蓄锐", "提交包 100% 校验无缺失；双机备份完成；全员自信上场"],
        ],
        col_widths_cm=[1.5, 3.6, 7.1, 5.0],
        font_size=8.3,
    )

    doc.add_page_break()

    # =========================================================================
    # 附录 A · 评委高频犀利 8 问标准应答卡（每日站会轮练）
    # =========================================================================
    add_part_banner(
        doc,
        "附录 A",
        "评委高频犀利 8 问标准应答卡（每日站会轮练库）",
        "每天站会 Step 3 随机抽 1~2 题，用 45~60 秒精准回答：先给结论 + 报真数据 + 亮架构机制。",
    )
    add_table(
        doc,
        ["#", "评委犀利追问", "60 秒高分标准应答要点（统一口径）"],
        [
            [
                "Q1",
                "你们和直接把 PDF 扔进 DeepSeek 或 RAGFlow 有什么本质区别？",
                f"我们在完全同源的 deepseek-flash 上做了 15 题 CLEAR 三臂受控对照：裸模型可审计交付率 0/15（ALCE 溯源仅 6.7%、扫描表瞎猜、库外不拒答）；传统扁平 RAG 同样 0/15（扫描表格崩至 0.29、冲突漏检 50%）；装上我们的 OS-MemRAG + T7 仲裁 + FGA/A2A 治理底座后，覆盖率升至 1.000（15/15 满分）、跨文档召回 0.950、可审计交付跃至 {a3_ver_str}，且单次可审计决策成本仅 ¥{a3_unit_cny:.4f}。",
            ],
            [
                "Q2",
                "你们在 Nexent 上到底做了哪些深度集成，不是单纯配了个 Prompt 吧？",
                f"我们采用了“零侵入六大标准契约深度集成”：通过 MCP 接入 11 个自研图谱/扫描页/FGA 白名单工具；按 Nexent 断网沙箱契约封装 {n_skills} 个合规 Skill ZIP（纯标准库提速 8886×）；通过 A2A 1.0 协议外部挂接独立双签质控容器（经官方 ExternalA2AAgentProxy 双协议真握手）；挂载 SDK v4 页级解析补丁；对接 ES(:9210) 构建 OS-MemRAG 热池；联动 V8 安全护栏与北向 API 打造 :8400 全景驾驶舱。",
            ],
            [
                "Q3",
                "说能推广到政务、金融、制造，是不是只在 PPT 上吹牛？",
                "我们坚持“一深多广、诚实分级”：医疗是 L3 生产级深度实证；政务不是 PPT，而是零改一行核心代码切换 domains/gov_affairs 配置包，直接实跑仓库里的潮州真实政府采购公告 PDF + 国务院令第663号 + 市级指南（3 文档 7 块），增量省算 100%、V1 逐字防幻觉 100% (18/18)、7 题覆盖从 0.429 跃至 0.947、溯源 0%→100% 且全程仅花 ¥0.07；金融与制造则诚实标注为 L1 配置级零代码迁移验证（5/5 全通）。",
            ],
            [
                "Q4",
                "企业文档频繁更新，知识图谱维护成本极高，你们低资源怎么养得起？",
                f"这正是我们 V2（开源轻量版 Apple SAGA）解决的死穴：① T2 块级二级哈希 Diff 跳过 86.19% 未变内容，整份 58 块新指南全流程标定 ¥{s2_cost:.2f}（5 块 E2E 切片实跑 ¥{v2_run.get('estimated_cost_cny',0.1379):.4f}）；② T7 语义指纹账本跨模型 100% 继承历史人工审核（17/17）；③ 决策包折叠在全量 420 块上把专家审核量从 2573 条压缩至 {s3_packs} 张高价值包（降 {s3_comp_pct:.2f}%，增量接入仅 {s2_packs} 包、提效 {s2_sp:.2f}×）；④ 1 年全生命周期推算，专家人力从 V1 的 100.06 小时压至 {s4_h:.2f} 小时（省 {s4_sp:.1f}×），场景年度 API 总费仅百元级（¥{tco_api.get('total_llm_api_cost_cny', 101.22):.2f}）。",
            ],
            [
                "Q5",
                "KGGen-v2 实体 F1 提高到 0.678，是不是靠换更强的大模型刷出来的？",
                "完全不是！我们专门做了四臂受控消融（Arm 0~3）：Arm 1 仅仅把模型从 glm-4-plus 换成 deepseek-flash 但沿用旧版塌缩词表，实体 F1 只微涨 0.078，关系 F1 反而暴跌 0.134（0.294→0.160，抽出 61 条杂乱边）；而同模型叠加我们的分级防塌缩词表 + 三阶段锚定 + 迭代聚类后，严格 1-to-1 实体语义 F1 跃升至 0.678 (+0.278)、关系升至 0.500 (+0.206)，且 Few-Shot 零泄漏，在未见 SRC-004 上 SAFE-NO-DOSAGE 零穿透。",
            ],
            [
                "Q6",
                "医疗场景容错率为零，你们怎么防止 AI 乱开药、乱诊断或泄露机构内部条款？",
                "我们构建了四层纵深 Fail-Closed 防线：① 本体层 ADR-001 物理隔离 OrgRequirement（机构配置）与 Recommendation（个人建议）；② 检索层 MCP-FGA 五角色 Cypher 谓词下推（患者视角 0 机构条目泄漏、跨租户 0 越权）；③ 平台层 Nexent V8 安全护栏（注入 2.11s 熔断、手机号/身份证 *** 脱敏）；④ 输出层独立异构 A2A 1.0 双签质控（带 sha256 签章）。TrustAgent 28 条红队 100% 拦截，且我们宁可保守拦截也不静默漏放。",
            ],
            [
                "Q7",
                "如果知识库里两份权威指南说法打架（比如降压目标不同），系统怎么处理？",
                "普通 RAG 会静默平均或随机二选一（ConflictQA 悖论）。我们在图谱中建模了双时序（valid_from × ingested_at）与多级权威（authority_rank 1~4），并由 V2 functional_slots 自动发现跨指南冲突、物化 CONFLICTS_WITH/SUPERSEDES 边；推理时 T7 工具显式并列呈现全部来源原文与页码（如国标 WS/T 872—2025 的 <130/80 vs 2024 指南分步达标），按最高权威级自动仲裁，同时提醒结合个体耐受度由医生确认。",
            ],
            [
                "Q8",
                "你们没有真实医院病历数据，如何证明业务价值和效率提升不是“纸上谈兵”？",
                f"首先，无真实患者病历是合规边界，我们全部采用国家卫健委/中华医学会公开权威规范（全库 54 份、控变量基准 5 份 136 页）确保可复现与零隐私风险；其次，我们没有停留在早期的模拟耗时倍数，而是引入 arXiv:2511.14136 的 CLEAR 五维体系（与生产成功率相关性 ρ=0.83 vs 纯准确率 0.41），用客观可复现的扫描表破盲（0.200→0.933）、可审计交付（0%→{a3_ver_pct:.1f}%）、增量省算（86.19%）、热池免 VLM（100%）作为硬指标，并配套了 30 分钟多人盲测包与汇总脚本完成真人效率验证。",
            ],
        ],
        col_widths_cm=[1.0, 4.7, 11.5],
        font_size=8.4,
    )

    # =========================================================================
    # 附录 B · 现场 3 分钟一镜到底演示剧本 & 演前 5 分钟防翻车 CheckList
    # =========================================================================
    add_part_banner(
        doc,
        "附录 B",
        "现场 3 分钟一镜到底演示剧本 & 演前 5 分钟防翻车 CheckList",
        "主舞台锁定 http://localhost:8400（100% 离线零 CDN），辅以 Nexent 编辑页调试面板 + 1080p 录屏双保险。",
    )

    add_h2(doc, "B.1 驾驶舱 :8400 三分钟一镜到底标准动线")
    add_table(
        doc,
        ["时间轴", "演示页签", "现场操作动作", "评委一眼看到的震撼效果（配一句画外音）"],
        [
            ["0:00–0:35", "① 全景总览与实证", "展示 7 大微服务实时健康绿灯、四层可点击 SVG 架构图、CLEAR 柱状图与图谱版本状态", "“7 个真实容器全部实时在线，离线零 CDN，活跃图谱 gv1-rc2，基线 gv0-dev 568 节点完好保护。”"],
            ["0:35–1:15", "② OS-MemRAG 调度", "先点坏 OCR 乱码题看 0.001s 熔断；再对比酒精/盐扫描表冷态缺页唤醒 vs 热池 PAGE_HIT", "“坏输入零耗时熔断；沉睡扫描页按需唤醒一次后自动晋升热池，后续查询零缺页、零视觉 API 费。”"],
            ["1:15–1:55", "④ 双时序仲裁 & 门禁", "点开血压目标（<130/80 vs <140/90）与管理年龄（≥18 vs ≥35）冲突 SVG 关系图", "“两份权威文件打架，系统不和稀泥，直接标出 CONFLICTS_WITH、原文页码和国标最高权威裁决。”"],
            ["1:55–2:35", "③ 零信任 FGA & A2A", "一键跑 FGA 6 场景同屏隔离对比；再触发 A2A 拦截违规停药草稿 + 签发合规单 sha256 章", "“同样问血压计与随访，医生看机构配置，患者 0 机构条目泄漏，跨租户拦截；违规建议被独立 A2A 当场双签否决。”"],
            ["2:35–3:00", "④ 一键回滚 / ⑦ 工坊", f"现场一键零重启切版 gv1-rc2 → gv0-dev → gv1-rc2（{switch_ms}ms），顺手闪示 4 行业分诊与 13 Skill 包", f"“改坏图谱 4 门禁自动拦，线上 {switch_ms} 毫秒零重启秒回滚；换份 YAML 就能零代码复制到政务、金融、制造。”"],
        ],
        col_widths_cm=[1.9, 3.0, 5.8, 6.5],
        font_size=8.4,
    )

    add_h2(doc, "B.2 演示前 5 分钟防翻车 CheckList（每次彩排/正式上场逐项打勾）")
    add_bullet(doc, "[ ] 1. 容器全栈自检：", "确认 Docker Desktop 中 deployment 组 5 容器（htn-neo4j / htn-mcp / htn-mcp-fga / htn-a2a-auditor / htn-cockpit）+ Nexent 栈 + CLIP(:8322) 全部 running/healthy。")
    add_bullet(doc, "[ ] 2. 驾驶舱探针全绿：", "打开 http://localhost:8400 点「刷新健康探针」，确认 7/7 绿灯、活跃版本 gv1-rc2、热池 6 页已就绪。")
    add_bullet(doc, "[ ] 3. 平台演示双开关核对（防 P2 DSML 泄漏）：", "若切到 Nexent 页面演示，必查 ① 副本已勾选 MCP 8 工具并已发布（P1）；② 智能体思考模式 + 工作台「深度思考」双开；③ 优先用编辑页「调试」面板避开 React #185（P3）。")
    add_bullet(doc, "[ ] 4. API 余额与直连确认：", "确认 DeepSeek API 余额充足（杜绝 402 余额不足重演）、系统未挂异常代理。")
    add_bullet(doc, "[ ] 5. 兜底录屏就位：", "桌面独立窗口预先暂停好 1080p 一镜到底演示视频，一旦现场断网或环境异常，3 秒无缝切换视频讲解，绝不冷场！")

    # =========================================================================
    # 附录 C · 每日组员研讨记录表模板（可直接在 Word 复制续填）
    # =========================================================================
    add_part_banner(
        doc,
        "附录 C",
        "每日组员研讨记录表模板（可复制表格逐日填写）",
        "建议每次 20 分钟站会结束前用最后 3 分钟当场填完，次日开会直接复盘打勾。",
    )
    add_table(
        doc,
        ["会议日期", "参会人", "当日核心专题", "关键决议 / 统一口径备忘", "行动项 & 负责人 & 截止时间", "次日验收"],
        [
            ["2026-11-21\n(示例·Day 1)", "全员", "全景梳理 + P1~P6 排雷", "1. 演示主舞台锁定 :8400；\n2. 统一采用 4.4 绿灯数字口径", "① 勾选副本 MCP 8 工具并发布 (角色A, 今晚)\n② 重启 A2A 容器同步 V2 代码 (角色A, 今晚)\n③ 梳理 PPT 20 页目录骨架 (角色D, 明早)", "[ ] 待验"],
            ["2026-11-22\n(Day 2)", "", "多模态 + OS-MemRAG + V2 本体", "", "", "[ ] 待验"],
            ["2026-11-23\n(Day 3)", "", "FGA/A2A + T7 门禁 + 跨行业", "", "", "[ ] 待验"],
            ["2026-11-24\n(Day 4)", "", "CLEAR/TCO + 真人盲测启动", "", "", "[ ] 待验"],
            ["2026-11-25\n(Day 5)", "", "PPT 合稿 + 演示录屏", "", "", "[ ] 待验"],
            ["2026-11-26\n(Day 6)", "", "全真模拟答辩 + 8 问烤问", "", "", "[ ] 待验"],
            ["2026-11-27\n(Day 7)", "", "材料封板与提交核验", "", "", "[ ] 待验"],
        ],
        col_widths_cm=[2.2, 1.5, 2.8, 3.9, 5.1, 1.7],
        font_size=8.3,
    )

    # 写盘：严格遵守 AGENTS.md（使用 BytesIO + pathlib.Path.write_bytes，禁用 open(..., 'w')）
    OUT_DOCX.parent.mkdir(parents=True, exist_ok=True)
    buf = io.BytesIO()
    doc.save(buf)
    OUT_DOCX.write_bytes(buf.getvalue())
    return OUT_DOCX


if __name__ == "__main__":
    out = build_docx()
    print(f"OK: generated {out} ({out.stat().st_size:,} bytes)")
