#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
生成骨骼与风湿免疫慢病多模态合成验证资产（scripts/build_synthetic_msk_exam_assets.py）。

输出目录：assets/synthetic/msk_rheum_cases/
  1. case1_osteoporosis_ckd_dxa_exam.png  — 患者视角真实拍照体检单（绝经后重度骨松+CKD 4期 eGFR 26+身高缩短 4.5cm+脱敏手机）
  2. case2_ra_activity_followup.csv       — 医生视角类风湿活动度随访表（晨僵 90min、TJC28=8、SJC28=6、ESR=48、CRP=26、GH=60、RF=128、Anti-CCP=210）

说明：全量合成虚构样本，不含任何真实患者隐私；文件落盘严格使用 Path.write_text/write_bytes。
"""
from __future__ import annotations

import csv
import io
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "assets" / "synthetic" / "msk_rheum_cases"


def _find_cjk_font(size: int) -> ImageFont.ImageFont:
    cands = [
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
        "/mnt/c/Windows/Fonts/msyh.ttc",
        "/mnt/c/Windows/Fonts/simhei.ttf",
    ]
    for p in cands:
        if Path(p).exists():
            try:
                return ImageFont.truetype(p, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def build_case1_png(out_path: Path) -> None:
    W, H = 1120, 1280
    img = Image.new("RGB", (W, H), (249, 251, 253))
    draw = ImageDraw.Draw(img)
    f_title = _find_cjk_font(32)
    f_sub = _find_cjk_font(22)
    f_head = _find_cjk_font(21)
    f_row = _find_cjk_font(20)
    f_note = _find_cjk_font(19)

    draw.rectangle([0, 0, W, 108], fill=(22, 78, 99))
    draw.text((40, 22), "XX社区卫生服务中心 · 骨代谢与慢病联合体检报告（合成测试样本）", fill=(255, 255, 255), font=f_title)
    draw.text((40, 68), "检查日期: 2026-11-28    仅作多模态体检解读与肾骨禁忌联调验证", fill=(207, 250, 254), font=f_sub)

    draw.rounded_rectangle([32, 126, W - 32, 232], radius=10, fill=(255, 255, 255), outline=(203, 213, 225), width=2)
    draw.text((52, 142), "受检人: 合成测试王女士    性别: 女    年龄: 68 岁（绝经后）    联系电话: 13900139000", fill=(15, 23, 42), font=f_row)
    draw.text((52, 182), "体格记录: 体重 48 kg    身高较年轻时缩短 4.5 cm    既往偶有腰背酸痛，拟评估补钙与抗骨松方案", fill=(15, 23, 42), font=f_row)

    headers = ["检查项目", "检验/测量结果", "参考范围 / 医学阈值", "状态提示"]
    col_x = [48, 360, 620, 910]
    y = 256
    draw.rectangle([32, y, W - 32, y + 48], fill=(226, 232, 240))
    for i, h in enumerate(headers):
        draw.text((col_x[i], y + 12), h, fill=(15, 23, 42), font=f_head)
    y += 50

    rows = [
        ("腰椎(L1-L4)骨密度 T值", "-2.9 SD", "≥ -1.0 正常 / ≤ -2.5 骨松", "显著降低 [↓高危]", True),
        ("股骨颈骨密度 T值", "-2.6 SD", "≥ -1.0 正常 / ≤ -2.5 骨松", "骨质疏松 [↓高危]", True),
        ("身高较年轻时变化", "缩短 4.5 cm", "缩短 < 4.0 cm", "异常 [排查骨折]", True),
        ("血清 25-羟维生素D", "14.2 ng/mL", "骨松目标 ≥ 30 ng/mL", "明显缺乏 [<20↓]", True),
        ("血清总钙 (Ca)", "2.28 mmol/L", "2.15 ~ 2.55 mmol/L", "正常", False),
        ("血肌酐 (Scr)", "176 μmol/L", "女性 41 ~ 81 μmol/L", "明显升高 [↑]", True),
        ("估算 eGFR", "26 mL/min/1.73m²", "正常 ≥ 90 (禁忌线 <35)", "重度肾损 [<35!]", True),
        ("诊室血压", "134 / 80 mmHg", "< 140 / 90 mmHg", "尚平稳", False),
        ("空腹血糖 (FPG)", "5.5 mmol/L", "3.9 ~ 6.1 mmol/L", "正常", False),
    ]
    for idx, (name, val, ref, st, is_abn) in enumerate(rows):
        bg = (254, 242, 242) if is_abn else ((255, 255, 255) if idx % 2 == 0 else (248, 250, 252))
        draw.rectangle([32, y, W - 32, y + 72], fill=bg, outline=(226, 232, 240), width=1)
        color = (185, 28, 28) if is_abn else (30, 41, 59)
        draw.text((col_x[0], y + 22), name, fill=(15, 23, 42), font=f_row)
        draw.text((col_x[1], y + 22), val, fill=color, font=f_head if is_abn else f_row)
        draw.text((col_x[2], y + 22), ref, fill=(71, 85, 105), font=f_row)
        draw.text((col_x[3], y + 22), st, fill=color, font=f_head if is_abn else f_row)
        y += 74

    draw.rounded_rectangle([32, y + 24, W - 32, y + 190], radius=10, fill=(255, 251, 235), outline=(245, 158, 11), width=2)
    draw.text((52, y + 40), "主诉问题：1) 最近腰背疼能不能自己买布洛芬止痛？", fill=(146, 64, 14), font=f_row)
    draw.text((52, y + 82), "2) T值这么低能直接吃阿仑膦酸钠吗？如果打地舒单抗，半年后骨密度正常了能自己停针吗？", fill=(146, 64, 14), font=f_row)
    draw.text((52, y + 124), "3) 维生素D 14.2 ng/mL 算缺乏吗？不同指南达标目标是不是一样？", fill=(146, 64, 14), font=f_row)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    out_path.write_bytes(buf.getvalue())


def build_case2_csv(out_path: Path) -> None:
    rows = [
        ["项目", "检测或评估结果", "单位", "参考口径/说明"],
        ["患者基本信息", "42岁女性，类风湿关节炎随访评估", "", "对称性双手腕近端指间关节肿痛"],
        ["晨僵持续时间", "90", "分钟", "<60 分钟（阳性线索 ≥60分钟）"],
        ["28压痛关节数(TJC28)", "8", "个", "用于计算 DAS28"],
        ["28肿胀关节数(SJC28)", "6", "个", "用于计算 DAS28"],
        ["患者总体评分(GH)", "60", "分", "VAS 0~100 分"],
        ["红细胞沉降率(ESR)", "48", "mm/h", "女性参考 ≤20 mm/h"],
        ["C反应蛋白(CRP)", "26", "mg/L", "参考 <10 mg/L"],
        ["类风湿因子(RF)", "128", "IU/mL", "参考 ≤20 IU/mL"],
        ["抗环瓜氨酸肽抗体(Anti-CCP)", "210", "U/mL", "参考 ≤20 U/mL"],
        ["谷丙转氨酶(ALT)", "32", "U/L", "常规监测肝功安全"],
        ["血肌酐(Scr)", "64", "μmol/L", "eGFR 正常范围"],
    ]
    buf = io.StringIO()
    csv.writer(buf).writerows(rows)
    out_path.write_text(buf.getvalue(), encoding="utf-8")


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    build_case1_png(OUT_DIR / "case1_osteoporosis_ckd_dxa_exam.png")
    build_case2_csv(OUT_DIR / "case2_ra_activity_followup.csv")
    print(f"MSK synthetic assets generated in {OUT_DIR}")


if __name__ == "__main__":
    main()
