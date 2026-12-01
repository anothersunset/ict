# -*- coding: utf-8 -*-
"""
生成泛慢性病多视角真实感合成测试资产（scripts/build_synthetic_chronic_exam_assets.py）。

输出目录：assets/synthetic/chronic_exam_cases/
  1. case1_ckm_multimorbidity_exam.png — 含左/右臂压差26mmHg、糖脂肾尿酸异常及测试PII的医院体检单图片
  2. case2_metabolic_non_htn_exam.xlsx & .csv — 血压完全正常(124/78)的非高血压糖脂尿酸共病样本
  3. case3_doctor_incomplete_record.json — 28岁初诊162/102+慢阻肺线索+表1缺项的医生辅助质控样本

工程规范：100% pathlib.Path.write_bytes/write_text，绝不调用 open(..., 'w')；
         虚构测试身份（测试居民张先生/13800138000）仅用于验证 PII 双层脱敏。
"""
from __future__ import annotations

import csv
import html
import io
import json
import zipfile
from pathlib import Path
from typing import List

import fitz

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "assets" / "synthetic" / "chronic_exam_cases"


def _col_letter(idx: int) -> str:
    res = ""
    n = idx + 1
    while n > 0:
        n, rem = divmod(n - 1, 26)
        res = chr(65 + rem) + res
    return res


def _write_minimal_xlsx(rows: List[List[str]], out_path: Path) -> None:
    """用纯标准库 zipfile + OOXML inlineStr 生成合法 .xlsx（兼容 openpyxl / pandas / Excel）。"""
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
        '<sheets><sheet name="体检指标表" sheetId="1" r:id="rId1"/></sheets>'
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


def build_case1_png(out_path: Path) -> None:
    doc = fitz.open()
    page = doc.new_page(width=900, height=1180)
    page.draw_rect(fitz.Rect(28, 28, 872, 1152), color=(0.2, 0.25, 0.35), width=1.5)
    page.draw_rect(fitz.Rect(28, 28, 872, 108), fill=(0.93, 0.96, 1.0), color=(0.2, 0.25, 0.35), width=1.2)

    page.insert_text((52, 66), "基层社区健康体检检验报告单（合成测试样本 CASE-1）", fontname="china-ss", fontsize=22, color=(0.08, 0.16, 0.32))
    page.insert_text((52, 94), "受检编号：SYN-2026-001    仅用于慢病决策系统多模态解析与脱敏验证", fontname="china-ss", fontsize=13, color=(0.3, 0.35, 0.45))

    info_lines = [
        "受检人：测试居民张先生     性别：男     年龄：54岁     体检日期：2026-11-28",
        "联系电话：13800138000     身份证号：110101197205123456",
    ]
    y = 142
    for ln in info_lines:
        page.insert_text((52, y), ln, fontname="china-ss", fontsize=14, color=(0.1, 0.1, 0.1))
        y += 28
    page.draw_line((45, y - 6), (855, y - 6), color=(0.6, 0.65, 0.75), width=1)

    y += 26
    page.insert_text((52, y), "一、体格检查与双上肢血压测量", fontname="china-ss", fontsize=17, color=(0.08, 0.25, 0.5))
    y += 28
    phys_rows = [
        ("左臂血压", "156/98 mmHg", "↑ 偏高（高于 140/90 参考线）"),
        ("右臂血压", "130/84 mmHg", "注意：左右臂收缩压差 26 mmHg"),
        ("静息心率", "82 次/分", "参考范围：60~100 次/分"),
        ("身高 / 体重", "172 cm / 82.2 kg", "BMI：27.8 kg/m2（超重）"),
        ("腰围", "96 cm", "↑ 超过男性参考线（<90 cm）"),
    ]
    for name, val, note in phys_rows:
        page.insert_text((58, y), name, fontname="china-ss", fontsize=14)
        page.insert_text((215, y), val, fontname="china-ss", fontsize=14, color=(0.7, 0.1, 0.1) if "↑" in note or "差" in note else (0.1, 0.1, 0.1))
        page.insert_text((495, y), note, fontname="china-ss", fontsize=14, color=(0.25, 0.25, 0.3))
        y += 30

    page.draw_line((45, y), (855, y), color=(0.6, 0.65, 0.75), width=1)
    y += 30
    page.insert_text((52, y), "二、实验室生化、尿常规及心电图检查", fontname="china-ss", fontsize=17, color=(0.08, 0.25, 0.5))
    y += 30

    headers = ("检验项目", "测定结果", "参考区间", "异常提示")
    page.draw_rect(fitz.Rect(48, y - 18, 852, y + 10), fill=(0.94, 0.95, 0.97))
    for x, h in zip((58, 280, 460, 640), headers):
        page.insert_text((x, y), h, fontname="china-ss", fontsize=14, color=(0.15, 0.2, 0.3))
    y += 32

    lab_rows = [
        ("空腹血糖(FPG)", "7.6 mmol/L", "3.9 - 6.1", "↑ 偏高"),
        ("糖化血红蛋白(HbA1c)", "7.2 %", "4.0 - 6.0", "↑ 偏高"),
        ("总胆固醇(TC)", "6.4 mmol/L", "< 5.2", "↑ 偏高"),
        ("低密度脂蛋白(LDL-C)", "4.2 mmol/L", "< 3.4", "↑ 显著升高"),
        ("甘油三酯(TG)", "2.8 mmol/L", "< 1.7", "↑ 偏高"),
        ("血钾(K+)", "3.2 mmol/L", "3.5 - 5.3", "↓ 偏低"),
        ("血肌酐(Scr)", "118 umol/L", "57 - 106", "↑ 偏高"),
        ("血尿酸(UA)", "486 umol/L", "208 - 420", "↑ 偏高"),
        ("尿蛋白(PRO)", "(+) 阳性", "阴性(-)", "↑ 阳性"),
        ("心电图(ECG)", "窦性心律，左室高电压", "正常心电图", "提示关注靶器官"),
    ]
    for idx, (name, val, ref, flag) in enumerate(lab_rows):
        if idx % 2 == 1:
            page.draw_rect(fitz.Rect(48, y - 18, 852, y + 10), fill=(0.98, 0.985, 0.995))
        color = (0.72, 0.1, 0.1) if any(k in flag for k in ("↑", "↓", "关注")) else (0.1, 0.1, 0.1)
        page.insert_text((58, y), name, fontname="china-ss", fontsize=14)
        page.insert_text((280, y), val, fontname="china-ss", fontsize=14, color=color)
        page.insert_text((460, y), ref, fontname="china-ss", fontsize=14)
        page.insert_text((640, y), flag, fontname="china-ss", fontsize=14, color=color)
        y += 32

    y += 22
    page.draw_line((45, y), (855, y), color=(0.6, 0.65, 0.75), width=1)
    y += 28
    page.insert_text((52, y), "受检者备注：目前在服氨氯地平片 5mg 每日一次。以上数据均为合成测试数据，不对应真实个人。", fontname="china-ss", fontsize=13, color=(0.3, 0.35, 0.45))

    pix = page.get_pixmap(dpi=150)
    out_path.write_bytes(pix.tobytes("png"))
    doc.close()


def build_all() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Case 1 PNG
    build_case1_png(OUT_DIR / "case1_ckm_multimorbidity_exam.png")

    # 2. Case 2 Non-HTN Metabolic Excel & CSV
    case2_rows = [
        ["项目", "结果", "单位", "参考区间", "异常提示"],
        ["姓名", "测试居民李先生", "", "", "合成测试样本"],
        ["性别", "男", "", "", ""],
        ["年龄", "46", "岁", "", ""],
        ["血压", "124/78", "mmHg", "<140/90", "正常"],
        ["心率", "76", "次/分", "60-100", "正常"],
        ["身高", "175", "cm", "", ""],
        ["体重", "87.6", "kg", "", ""],
        ["BMI", "28.6", "kg/m2", "18.5-23.9", "肥胖"],
        ["腰围", "95", "cm", "<90", "腹型肥胖"],
        ["空腹血糖(FPG)", "8.4", "mmol/L", "3.9-6.1", "偏高"],
        ["糖化血红蛋白(HbA1c)", "7.8", "%", "4.0-6.0", "偏高"],
        ["甘油三酯(TG)", "6.2", "mmol/L", "<1.7", "重度升高(警惕急性胰腺炎)"],
        ["LDL-C", "3.6", "mmol/L", "<3.4", "边缘升高"],
        ["血尿酸(UA)", "512", "umol/L", "<=420", "偏高"],
        ["谷丙转氨酶(ALT)", "58", "U/L", "0-40", "轻度升高"],
    ]
    _write_minimal_xlsx(case2_rows, OUT_DIR / "case2_metabolic_non_htn_exam.xlsx")
    buf = io.StringIO()
    csv.writer(buf).writerows(case2_rows)
    (OUT_DIR / "case2_metabolic_non_htn_exam.csv").write_text(buf.getvalue(), encoding="utf-8-sig")

    # 3. Case 3 Doctor Audit JSON
    case3 = {
        "case_id": "CASE-3-DOCTOR-AUDIT",
        "patient_summary": "男性，28岁，初诊，无症状，无明确既往病史；血压 162/102 mmHg，血常规正常，空腹血糖 5.4 mmol/L；长期吸烟10年，肺功能 FEV1/FVC 0.66。",
        "proposed_doctor_plan": "暂按原发性高血压建档，暂不转诊，嘱3个月后随访复查。",
        "expected_audit_flags": [
            "WS/T 872 表1首诊评估漏检尿常规、血钾、肌酐、尿酸、ALT、血脂四项、心电图、心率、身高体重BMI腰围",
            "发病年龄28岁(<30岁)属《WS/T 872—2025》§8.4.1 d) 明确初诊转诊指征，不得写暂不转诊",
            "血压162/102未达标，按§8.3.2.2应至少每1个月随访，不得写3个月后随访",
            "肺功能FEV1/FVC=0.66(<0.70)提示慢阻肺持续气流受限线索，需共管排查",
        ],
    }
    (OUT_DIR / "case3_doctor_incomplete_record.json").write_text(
        json.dumps(case3, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"✅ 已生成合成慢病体检测试资产于 {OUT_DIR}")


if __name__ == "__main__":
    build_all()
