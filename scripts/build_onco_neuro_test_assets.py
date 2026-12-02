# -*- coding: utf-8 -*-
"""
生成第 4 类（恶性肿瘤）与第 6 类（神经与精神）多模态真机补测资产
（scripts/build_onco_neuro_test_assets.py）。

输出目录：assets/synthetic/onco_neuro_cases/
  1. case1_cat4_lung_irae_ckd_exam.png — 含吸烟35包年、体重60->54kg、PD-1干咳低热气促、AFP 280、Scr 168 及合成PII的肿瘤随访图片
  2. case2_cat6_neuro_psych_scales.csv & .xlsx — 含PHQ-9 16、GAD-7 12、MMSE 19(小学)、MoCA 22、帕金森卧立位血压差及癫痫呛咳走失随访表

工程规范：100% pathlib.Path.write_bytes/write_text，绝不调用 open(..., 'w')。
"""
from __future__ import annotations

import csv
import html
import io
import zipfile
from pathlib import Path
from typing import List

import fitz

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "assets" / "synthetic" / "onco_neuro_cases"


def _col_letter(idx: int) -> str:
    res = ""
    n = idx + 1
    while n > 0:
        n, rem = divmod(n - 1, 26)
        res = chr(65 + rem) + res
    return res


def _write_minimal_xlsx(rows: List[List[str]], out_path: Path) -> None:
    sheet_rows = []
    for r_idx, row in enumerate(rows, start=1):
        cells = []
        for c_idx, val in enumerate(row):
            ref = f"{_col_letter(c_idx)}{r_idx}"
            esc = html.escape(str(val))
            cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{esc}</t></is></c>')
        sheet_rows.append(f'<row r="{r_idx}">{"".join(cells)}</row>')

    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<sheetData>{"".join(sheet_rows)}</sheetData>'
        '</worksheet>'
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '</Types>'
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        '</Relationships>'
    )
    workbook = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="神经精神随访量表" sheetId="1" r:id="rId1"/></sheets>'
        '</workbook>'
    )
    wb_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        '</Relationships>'
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types.encode("utf-8"))
        zf.writestr("_rels/.rels", rels.encode("utf-8"))
        zf.writestr("xl/workbook.xml", workbook.encode("utf-8"))
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels.encode("utf-8"))
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml.encode("utf-8"))
    out_path.write_bytes(buf.getvalue())


def build_cat4_png(out_path: Path) -> None:
    doc = fitz.open()
    page = doc.new_page(width=920, height=1120)
    page.draw_rect(fitz.Rect(28, 28, 892, 1092), color=(0.2, 0.25, 0.35), width=1.5)
    page.draw_rect(fitz.Rect(28, 28, 892, 108), fill=(0.93, 0.96, 1.0), color=(0.2, 0.25, 0.35), width=1.2)

    page.insert_text((52, 66), "肿瘤慢病化多学科随访检验单（合成测试样本 CAT4-PNG）", fontname="china-ss", fontsize=21, color=(0.08, 0.16, 0.32))
    page.insert_text((52, 94), "受检编号：SYN-CAT4-2026    仅用于多模态 VLM 识别 + 脱敏 + 沙箱确定性校验", fontname="china-ss", fontsize=13, color=(0.3, 0.35, 0.45))

    info_lines = [
        "受检人：测试居民王先生     性别：男     年龄：68岁     随访日期：2026-12-01",
        "联系电话：13700137000     身份证号：110101195804051234",
    ]
    y = 142
    for ln in info_lines:
        page.insert_text((52, y), ln, fontname="china-ss", fontsize=14, color=(0.1, 0.1, 0.1))
        y += 28
    page.draw_line((45, y - 6), (875, y - 6), color=(0.6, 0.65, 0.75), width=1)

    y += 26
    page.insert_text((52, y), "一、肿瘤病史与免疫治疗随访记录", fontname="china-ss", fontsize=17, color=(0.08, 0.25, 0.5))
    y += 28
    hist_rows = [
        ("肿瘤诊断及治疗阶段", "原发性肺癌术后 PD-1 免疫维持治疗第4个月（合并高血压）"),
        ("吸烟史", "吸烟20支/天共35年"),
        ("近3月体重变化", "体重从60kg下降到54kg（现体重 54 kg，近3月降6kg）"),
        ("近3日新发症状", "持续干咳、低热 37.8℃，上二楼明显气促，SpO2 93%"),
    ]
    for name, val in hist_rows:
        page.insert_text((58, y), name, fontname="china-ss", fontsize=14)
        page.insert_text((260, y), val, fontname="china-ss", fontsize=14, color=(0.7, 0.1, 0.1) if "干咳" in val or "60kg" in val else (0.1, 0.1, 0.1))
        y += 30

    page.draw_line((45, y), (875, y), color=(0.6, 0.65, 0.75), width=1)
    y += 30
    page.insert_text((52, y), "二、实验室复查关键指标", fontname="china-ss", fontsize=17, color=(0.08, 0.25, 0.5))
    y += 30
    headers = ("检验项目", "测定结果", "参考区间", "异常提示")
    page.draw_rect(fitz.Rect(48, y - 18, 872, y + 10), fill=(0.94, 0.95, 0.97))
    for x, h in zip((58, 280, 470, 650), headers):
        page.insert_text((x, y), h, fontname="china-ss", fontsize=14, color=(0.15, 0.2, 0.3))
    y += 34

    lab_rows = [
        ("甲胎蛋白(AFP)", "280 ng/mL", "0 - 20", "↑ 显著升高(需排查肝占位)"),
        ("血肌酐(Scr)", "168 umol/L", "57 - 106", "↑ 显著升高(CKD 3b区间)"),
        ("白蛋白(ALB)", "33.5 g/L", "40 - 55", "↓ 偏低(营养不良风险)"),
        ("血压(BP)", "142/86 mmHg", "< 140/90", "↑ 轻度偏高"),
    ]
    for idx, (name, val, ref, flag) in enumerate(lab_rows):
        if idx % 2 == 1:
            page.draw_rect(fitz.Rect(48, y - 18, 872, y + 10), fill=(0.98, 0.985, 0.995))
        color = (0.72, 0.1, 0.1) if ("↑" in flag or "↓" in flag) else (0.1, 0.1, 0.1)
        page.insert_text((58, y), name, fontname="china-ss", fontsize=14)
        page.insert_text((280, y), val, fontname="china-ss", fontsize=14, color=color)
        page.insert_text((470, y), ref, fontname="china-ss", fontsize=14)
        page.insert_text((650, y), flag, fontname="china-ss", fontsize=14, color=color)
        y += 34

    pix = page.get_pixmap(dpi=160)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    pix.save(str(out_path))


def build_cat6_tables(csv_path: Path, xlsx_path: Path) -> None:
    rows = [
        ["项目", "检测或评估结果", "单位", "备注或临床情境"],
        ["患者甲信息", "38岁女性，癫痫合并抑郁焦虑（近半年无发作）", "", "现服左乙拉西坦+舍曲林，询问情绪好转能否停药"],
        ["PHQ-9", "16", "分", "抑郁筛查量表"],
        ["GAD-7", "12", "分", "广泛性焦虑量表"],
        ["患者乙信息", "76岁老年，阿尔茨海默病合并帕金森病", "", "喝水易呛咳且夜间有走失风险"],
        ["受教育程度", "小学学历", "", "6年及以下受教育年限"],
        ["MMSE", "19", "分", "认知筛查"],
        ["MoCA", "22", "分", "蒙特利尔认知评估"],
        ["帕金森卧位血压", "148/88", "mmHg", "平卧5分钟测"],
        ["帕金森立位血压", "118/72", "mmHg", "站立3分钟测"],
    ]
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    for r in rows:
        w.writerow(r)
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    csv_path.write_bytes(("\ufeff" + buf.getvalue()).encode("utf-8"))
    _write_minimal_xlsx(rows, xlsx_path)


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    png_p = OUT_DIR / "case1_cat4_lung_irae_ckd_exam.png"
    csv_p = OUT_DIR / "case2_cat6_neuro_psych_scales.csv"
    xlsx_p = OUT_DIR / "case2_cat6_neuro_psych_scales.xlsx"
    build_cat4_png(png_p)
    build_cat6_tables(csv_p, xlsx_p)
    print("GENERATED:", png_p, png_p.stat().st_size, csv_p, csv_p.stat().st_size, xlsx_p, xlsx_p.stat().st_size)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
