#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
骨骼与风湿免疫慢病体检/随访确定性解析引擎（msk_bone_rheum_analyzer.py）。

覆盖病种（第 5 类慢性病）：骨质疏松症、骨关节炎（OA）、类风湿关节炎（RA）、强直性脊柱炎（AS）。
设计原则（Nexent 断网沙箱纯标准库 · 零算术/公式/阈值幻觉 · 只整理核验不做临床诊断与处方）：
  1. 确定性医学公式计算：
     - OSTA 指数：(体重 kg - 年龄岁) * 0.2，分层 <-4 高风险 / -4~-1 中风险 / >-1 低风险；
     - WHO DXA 骨密度 T 值分层（及年轻/绝经前 Z 值）+ 身高缩短 ≥4cm 椎体压缩骨折线索；
     - 25-(OH)D 单位自动换算（nmol/L / 2.5 = ng/mL）与 2022(≥20) vs 2023/2024(≥30) 双口径对照；
     - 类风湿 DAS28-ESR / DAS28-CRP 精确对数/平方根计算与活动度分级（<2.6 / 2.6~3.2 / >3.2~5.1 / >5.1）；
     - 同步推算 CKD-EPI eGFR，自动关联骨骼风湿高危禁忌（eGFR<35 禁双膦酸盐/口服 NSAIDs、高钙禁补钙等）。
  2. 临床安全防线：
     - 急症覆写：马尾综合征红旗、化脓性关节炎红肿热痛+高热、高钙血症危象(>3.0 mmol/L)；
     - 致命用药安全科普提示：甲氨蝶呤(MTX)仅每周1次严禁每日服用；地舒单抗切忌自行停药防反跳性椎体骨折。
  3. 沙箱契约：零网络请求，异常/缺省输入 exit_code=0 且顶层绝不含真值 "error" 键。
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import math
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


RE_PHONE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
RE_ID_CARD = re.compile(r"(?<!\d)[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:[0-2]\d|3[01])\d{3}[\dXx](?!\d)")


def _redact_pii(text: str) -> Tuple[str, int]:
    cnt = 0

    def _sub_id(m: re.Match) -> str:
        nonlocal cnt
        cnt += 1
        s = m.group(0)
        return s[:4] + "**********" + s[-4:]

    def _sub_phone(m: re.Match) -> str:
        nonlocal cnt
        cnt += 1
        s = m.group(0)
        return s[:3] + "****" + s[-4:]

    out = RE_ID_CARD.sub(_sub_id, text or "")
    out = RE_PHONE.sub(_sub_phone, out)
    return out, cnt


def _resolve_input_file(file_path: str) -> Optional[Path]:
    raw = (file_path or "").strip().strip("\"'")
    if not raw:
        return None
    p = Path(raw)
    if p.is_file():
        return p
    fname = p.name
    cands: List[Path] = [Path.cwd() / raw, Path.cwd() / fname]
    for base_s in (os.environ.get("NEXENT_WORKSPACE", "").strip(), os.environ.get("NEXENT_OUTPUT_DIR", "").strip()):
        if not base_s:
            continue
        b = Path(base_s)
        cands.extend([b / "inputs" / raw, b / "inputs" / fname, b / raw, b / fname, b / "outputs" / fname])
    for c in cands:
        try:
            if c.is_file():
                return c
        except OSError:
            continue
    ws = os.environ.get("NEXENT_WORKSPACE", "").strip()
    if ws and (Path(ws) / "inputs").is_dir():
        for hit in (Path(ws) / "inputs").rglob(fname):
            if hit.is_file():
                return hit
    return None


def _load_file_as_text(path: Path) -> Tuple[str, str]:
    suf = path.suffix.lower()
    if suf in (".xlsx", ".xlsm"):
        import openpyxl

        wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
        ws = wb.active
        rows = [["" if v is None else str(v) for v in row] for row in ws.iter_rows(values_only=True) if any(v is not None and str(v).strip() for v in row)]
        wb.close()
        buf = io.StringIO()
        csv.writer(buf).writerows(rows)
        return buf.getvalue(), "excel_file"
    raw = None
    for enc in ("utf-8-sig", "utf-8", "gbk", "gb18030"):
        try:
            raw = path.read_text(encoding=enc)
            break
        except UnicodeDecodeError:
            continue
    if raw is None:
        raw = path.read_bytes().decode("utf-8", errors="ignore")
    if suf == ".json":
        return raw, "json_file"
    if suf == ".csv":
        return raw, "csv_file"
    return raw, "text_file"


def _find_num(text: str, patterns: List[str], lo: Optional[float] = None, hi: Optional[float] = None, allow_negative: bool = False) -> Optional[float]:
    num_pat = r"([-−+]?\d+(?:\.\d+)?)" if allow_negative else r"(\d+(?:\.\d+)?)"
    for raw_pat in patterns:
        pat = raw_pat.replace("{NUM}", num_pat)
        for m in re.finditer(pat, text, flags=re.IGNORECASE):
            s = m.group(1).replace("−", "-")
            try:
                val = float(s)
            except ValueError:
                continue
            if lo is not None and val < lo:
                continue
            if hi is not None and val > hi:
                continue
            return val
    return None


def _calc_ckd_epi(scr_umol: float, age: Optional[float], sex: str) -> Optional[float]:
    if scr_umol <= 0 or age is None or age < 18 or age > 110:
        return None
    scr_mg = scr_umol / 88.4
    if sex == "female":
        kappa, alpha, factor = 0.7, -0.329, 1.018
    else:
        kappa, alpha, factor = 0.9, -0.411, 1.0
    egfr = 141.0 * (min(scr_mg / kappa, 1.0) ** alpha) * (max(scr_mg / kappa, 1.0) ** -1.209) * (0.993 ** age) * factor
    return round(egfr, 1)


def _normalize_structured_json(raw_text: str) -> Tuple[str, Dict[str, Any]]:
    st = (raw_text or "").strip()
    if not (st.startswith("{") and st.endswith("}")):
        return raw_text, {}
    try:
        obj = json.loads(st)
        if not isinstance(obj, dict):
            return raw_text, {}
    except Exception:
        return raw_text, {}
    flat = [f"{k}: {v}" for k, v in obj.items() if v is not None]
    return "\n".join(flat), obj


def analyze_msk_report(
    raw_text: str = "",
    file_path: Optional[str] = None,
    role: str = "patient",
) -> Dict[str, Any]:
    """执行骨骼与风湿免疫慢病（骨松/OA/RA/AS）确定性解析与危险分层。"""
    t0 = time.perf_counter()
    source_format = "inline_text"
    loaded_text = raw_text or ""

    if file_path and str(file_path).strip():
        resolved = _resolve_input_file(str(file_path))
        if resolved is None:
            return {
                "ok": False,
                "clarification_needed": True,
                "file_not_found": True,
                "message": "未在当前沙箱工作区找到指定的骨密度或风湿随访文件；请改用 --text 传入检验与关节评价文本，或先下载至inputs目录。",
                "suggested_next_step": "ask_user_paste_or_download_from_s3",
                "elapsed_ms": round((time.perf_counter() - t0) * 1000, 3),
            }
        loaded_text, source_format = _load_file_as_text(resolved)
        if raw_text and raw_text.strip():
            loaded_text = raw_text.strip() + "\n" + loaded_text

    if not loaded_text or not loaded_text.strip():
        return {
            "ok": False,
            "clarification_needed": True,
            "message": "暂未收到骨密度、关节或风湿免疫化验数值（如 T值、25-(OH)D、血钙、类风湿因子、抗CCP、ESR/CRP 等），请补充后继续。",
            "suggested_questions": [
                "骨密度报告（DXA 腰椎或股骨颈 T 值是多少？有没有过低能量摔倒骨折？）",
                "血液化验（血钙、25-羟维生素D、血肌酐/eGFR，或 RF、抗CCP、ESR、CRP、HLA-B27）",
                "症状与年龄体重（是否≥50岁绝经、身高有无缩短≥4cm、关节肿痛部位或晨僵分钟数）",
            ],
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 3),
        }

    clean_text, pii_cnt = _redact_pii(loaded_text)
    norm_text, jmap = _normalize_structured_json(clean_text)

    _OPT_A = r"(?:\s*[（(][^）)]*[）)])?"

    # 基础人口学信息
    age = _find_num(norm_text, [r"(?:年龄|age)\s*[:：=,，]?\s*{NUM}\s*岁?", r"{NUM}\s*岁"], 14, 110)
    if age is None and isinstance(jmap.get("age"), (int, float)):
        age = float(jmap["age"])
    sex = "female" if re.search(r"(?:女|female|绝经)", norm_text, re.I) else ("male" if re.search(r"(?:男|male)", norm_text, re.I) else "unknown")
    weight_kg = _find_num(norm_text, [rf"(?:体重|weight|weight_kg){_OPT_A}\s*[:：=,，]?\s*{{NUM}}\s*(?:kg|公斤)?"], 25, 250)
    height_cm = _find_num(norm_text, [rf"(?:身高|height|height_cm){_OPT_A}\s*[:：=,，]?\s*{{NUM}}\s*(?:cm|厘米)?"], 110, 220)
    height_loss_cm = _find_num(norm_text, [rf"(?:身高.{{0,8}}?(?:缩短|下降|矮了|减少|变化)|height_loss\w*){_OPT_A}\s*[:：=,，]?\s*(?:缩短\s*)?{{NUM}}\s*(?:cm|厘米)?"], 0.1, 30.0)
    bmi = _find_num(norm_text, [rf"(?:BMI|体质指数|体重指数){_OPT_A}\s*[:：=,，]?\s*{{NUM}}\s*(?:kg/m2|kg/m²)?"], 10, 65)
    if bmi is None and height_cm and weight_kg and height_cm > 0:
        bmi = round(weight_kg / ((height_cm / 100.0) ** 2), 1)

    # 1) 骨代谢与 DXA
    t_lumbar = _find_num(norm_text, [rf"(?:腰椎\s*(?:\([^)]*\))?|L1[-~]?L4|lumbar)[^。\n;；,，]{{0,16}}?(?:T[- ]?值|T[- ]?score)\s*[:：=,，]?\s*{{NUM}}"], -7.0, 4.0, allow_negative=True)
    t_neck = _find_num(norm_text, [rf"(?:股骨颈|femoral\s*neck)[^。\n;；,，]{{0,16}}?(?:T[- ]?值|T[- ]?score)\s*[:：=,，]?\s*{{NUM}}"], -7.0, 4.0, allow_negative=True)
    t_hip = _find_num(norm_text, [rf"(?:全髋|髋部|total\s*hip)[^。\n;；,，]{{0,16}}?(?:T[- ]?值|T[- ]?score)\s*[:：=,，]?\s*{{NUM}}"], -7.0, 4.0, allow_negative=True)
    t_generic = _find_num(norm_text, [rf"(?:骨密度\s*)?(?:DXA\s*)?(?:T[- ]?值|T[- ]?score|t_score){_OPT_A}\s*[:：=,，]?\s*{{NUM}}"], -7.0, 4.0, allow_negative=True)
    t_candidates = [v for v in (t_lumbar, t_neck, t_hip, t_generic) if v is not None]
    worst_t = min(t_candidates) if t_candidates else None
    z_score = _find_num(norm_text, [rf"(?:Z[- ]?值|Z[- ]?score|z_score){_OPT_A}\s*[:：=,，]?\s*{{NUM}}"], -7.0, 4.0, allow_negative=True)
    frag_fracture = bool(re.search(r"(?:脆性骨折|低能量骨折|腰椎骨折|髋部骨折|椎体压缩(?:性)?骨折|桡骨远端骨折)(?!.{0,4}无)", norm_text))
    if re.search(r"(?:无脆性骨折|脆性骨折[:：]?\s*(?:无|否|false))", norm_text, re.I):
        frag_fracture = False

    # 25-(OH)D（区分 ng/mL 与 nmol/L）
    vitd_ng = _find_num(norm_text, [rf"(?:25[- ]?\(?OH\)?[- ]?D|25[- ]?羟维生素D|维生素D){_OPT_A}[^。\n;；]{{0,12}}?[:：=,，]?\s*{{NUM}}\s*(?:ng\s*/?\s*mL|,?\s*ng/mL)"], 1.0, 200.0)
    vitd_nmol = _find_num(norm_text, [rf"(?:25[- ]?\(?OH\)?[- ]?D|25[- ]?羟维生素D|维生素D){_OPT_A}[^。\n;；]{{0,12}}?[:：=,，]?\s*{{NUM}}\s*(?:nmol\s*/?\s*L|,?\s*nmol/L)"], 2.0, 500.0)
    vitd_raw_unit = "ng/mL"
    vitd_raw_val: Optional[float] = vitd_ng
    if vitd_ng is None and vitd_nmol is not None:
        vitd_ng = round(vitd_nmol / 2.5, 1)
        vitd_raw_unit = "nmol/L"
        vitd_raw_val = vitd_nmol
    elif vitd_ng is None:
        vitd_ng = _find_num(norm_text, [rf"(?:25[- ]?\(?OH\)?[- ]?D|25[- ]?羟维生素D|vit_d_25oh){_OPT_A}\s*[:：=,，]?\s*{{NUM}}"], 1.0, 200.0)
        if vitd_ng is not None:
            vitd_raw_val = vitd_ng

    ca_mmol = _find_num(norm_text, [rf"(?:血清?总?钙|钙){_OPT_A}\s*[:：=,，]?\s*{{NUM}}\s*(?:mmol/L)?", r"(?:ca_mmol)\s*[:：=,，]?\s*{NUM}"], 0.8, 5.5)

    # 2) 肾功交叉核查
    scr = _find_num(norm_text, [rf"(?:血?肌酐|Scr){_OPT_A}\s*[:：=,，]?\s*{{NUM}}\s*(?:μmol/L|umol/L)?"], 15, 2500)
    egfr = _find_num(norm_text, [rf"(?:估算\s*eGFR|eGFR){_OPT_A}\s*[:：=,，]?\s*{{NUM}}\s*(?:mL/min)?"], 2, 180)
    if egfr is None and scr is not None:
        egfr = _calc_ckd_epi(scr, age, sex)

    # 3) RA / AS / OA 指标与评分
    rf = _find_num(norm_text, [rf"(?:类风湿因子|(?<![A-Za-z])RF(?![A-Za-z])){_OPT_A}\s*[:：=,，]?\s*{{NUM}}\s*(?:IU/mL|U/mL)?"], 0, 5000)
    anti_ccp = _find_num(norm_text, [rf"(?:抗环瓜氨酸肽抗体|抗[- ]?CCP(?:\s*抗体)?|anti[_-]?ccp){_OPT_A}\s*[:：=,，]?\s*{{NUM}}\s*(?:U/mL|RU/mL)?"], 0, 5000)
    esr = _find_num(norm_text, [rf"(?:红细胞沉降率|血沉|(?<![A-Za-z])ESR(?![A-Za-z])){_OPT_A}\s*[:：=,，]?\s*{{NUM}}\s*(?:mm/h)?"], 0.1, 200)
    crp = _find_num(norm_text, [rf"(?:超敏\s*C反应蛋白|C[- ]?反应蛋白|(?<![A-Za-z])CRP(?![A-Za-z])){_OPT_A}\s*[:：=,，]?\s*{{NUM}}\s*(?:mg/L)?"], 0, 500)
    tjc28 = _find_num(norm_text, [rf"(?:28\s*压痛关节数|压痛关节数|TJC\s*28|tjc28|TJC){_OPT_A}\s*[:：=,，]?\s*{{NUM}}"], 0, 28)
    sjc28 = _find_num(norm_text, [rf"(?:28\s*肿胀关节数|肿胀关节数|SJC\s*28|sjc28|SJC){_OPT_A}\s*[:：=,，]?\s*{{NUM}}"], 0, 28)
    gh_vas = _find_num(norm_text, [rf"(?:患者总体评价|患者总体评分|总体评分|VAS\s*评分|(?<![A-Za-z])GH(?![A-Za-z])|gh_vas){_OPT_A}\s*[:：=,，]?\s*{{NUM}}"], 0, 100)
    morning_stiff_min = _find_num(norm_text, [rf"(?:晨僵(?:持续)?时间|晨僵|morning_stiff\w*){_OPT_A}\s*[:：=,，]?\s*{{NUM}}\s*(?:分钟|min|分)?"], 0, 600)
    alt = _find_num(norm_text, [rf"(?:谷丙转氨酶|ALT){_OPT_A}\s*[:：=,，]?\s*{{NUM}}\s*(?:U/L)?"], 1, 2000)

    hla_b27 = None
    m_hla = re.search(r"HLA[- ]?B27\s*[:：=,，]?\s*(阳性|\+|阴性|-|positive|negative)", norm_text, re.I)
    if m_hla:
        tok = m_hla.group(1).lower()
        hla_b27 = "negative" if tok in ("阴性", "-", "negative") else "positive"

    # 确定性计算分数
    osta_score: Optional[float] = None
    osta_tier = None
    if weight_kg is not None and age is not None:
        osta_score = round((weight_kg - age) * 0.2, 2)
        osta_tier = "高风险(<-4)" if osta_score < -4.0 else ("中风险(-4~-1)" if osta_score <= -1.0 else "低风险(>-1)")

    das28_esr: Optional[float] = None
    das28_crp: Optional[float] = None
    das28_tier = None
    if tjc28 is not None and sjc28 is not None:
        gh_val = gh_vas if gh_vas is not None else 50.0
        if esr is not None and esr > 0:
            das28_esr = round(0.56 * math.sqrt(tjc28) + 0.28 * math.sqrt(sjc28) + 0.70 * math.log(esr) + 0.014 * gh_val, 2)
        if crp is not None and crp >= 0:
            das28_crp = round(0.56 * math.sqrt(tjc28) + 0.28 * math.sqrt(sjc28) + 0.36 * math.log(crp + 1.0) + 0.014 * gh_val + 0.96, 2)
        primary_das = das28_esr if das28_esr is not None else das28_crp
        if primary_das is not None:
            if primary_das < 2.6:
                das28_tier = "临床缓解(<2.6)"
            elif primary_das <= 3.2:
                das28_tier = "低疾病活动度(2.6~3.2)"
            elif primary_das <= 5.1:
                das28_tier = "中度活动度(>3.2~5.1)"
            else:
                das28_tier = "高疾病活动度(>5.1)"

    domains: List[str] = []
    def _add_dom(d: str) -> None:
        if d not in domains:
            domains.append(d)

    abnormal: List[Dict[str, Any]] = []
    emergency_alerts: List[Dict[str, str]] = []
    referral_alerts: List[Dict[str, str]] = []
    contraindications: List[Dict[str, str]] = []

    # 急症优先
    if re.search(r"(马尾综合征|大小便(?:失禁|潴留|困难)|会阴.{0,6}麻木|双下肢.{0,8}(?:瘫痪|肌力下降|无力))", norm_text):
        emergency_alerts.append({
            "code": "EMERG-CAUDA-EQUINA",
            "title": "疑似脊髓压迫/马尾综合征红旗信号",
            "action": "立即停止一切负重活动与推拿正骨，紧急前往骨科/急诊科影像排查。",
            "ref": "骨骼风湿急症红线 §10.1",
        })
    if re.search(r"单关节.{0,8}(?:红肿热痛|红肿).{0,10}(?:高热|寒战|发烧|3[89]\.\d)", norm_text):
        emergency_alerts.append({
            "code": "EMERG-SEPTIC-ARTHRITIS",
            "title": "单关节突发红肿热痛伴高热线索",
            "action": "警惕化脓性关节炎或急性痛风重症，立即停止活动并急诊排查关节感染。",
            "ref": "骨骼风湿急症红线 §10.1",
        })

    # 骨质疏松评估
    bmd_who_grade = None
    if worst_t is not None:
        _add_dom("osteoporosis_bone")
        if worst_t <= -2.5 and frag_fracture:
            bmd_who_grade = "重度骨质疏松范围"
            abnormal.append({"metric": "DXA骨密度最低T值", "value": f"{worst_t} SD (伴脆性骨折线索)", "level": "HIGH", "note": "≤-2.5 SD 且伴脆性骨折提示重度骨质疏松"})
            referral_alerts.append({"code": "REF-SEVERE-OSTEOPOROSIS", "title": f"骨密度T值 {worst_t} SD 合并脆性骨折", "action": "宜尽快转诊专科评估规范抗骨质疏松及骨折防跌倒管理。", "ref": "WHO分类标准 & 2024基层指南"})
        elif worst_t <= -2.5:
            bmd_who_grade = "骨质疏松范围"
            abnormal.append({"metric": "DXA骨密度最低T值", "value": f"{worst_t} SD", "level": "HIGH", "note": "≤-2.5 SD 达骨质疏松参考阈值"})
            referral_alerts.append({"code": "REF-OSTEOPOROSIS-TSCORE", "title": f"骨密度T值 {worst_t} SD（≤-2.5）", "action": "建议携DXA报告至内分泌/骨质疏松专科进一步评估骨转换与抗骨松治疗时机。", "ref": "2024基层实践版 §1.1"})
        elif worst_t < -1.0:
            bmd_who_grade = "骨量低下"
            abnormal.append({"metric": "DXA骨密度最低T值", "value": f"{worst_t} SD", "level": "BORDERLINE", "note": "-2.5 < T值 < -1.0 SD 属骨量低下"})
        else:
            bmd_who_grade = "骨量正常"
    if z_score is not None and z_score <= -2.0:
        _add_dom("osteoporosis_bone")
        abnormal.append({"metric": "DXA骨密度Z值", "value": f"{z_score} SD", "level": "HIGH", "note": "≤-2.0 提示低于同龄人预期范围，需排查继发因素"})
    if osta_score is not None and osta_score <= -1.0:
        _add_dom("osteoporosis_bone")
        abnormal.append({"metric": "OSTA自我筛查指数", "value": f"{osta_score}", "level": "HIGH" if osta_score < -4.0 else "BORDERLINE", "note": f"{osta_tier}（≤-1.0 宜行 DXA 骨密度检查）"})
    if height_loss_cm is not None and height_loss_cm >= 4.0:
        _add_dom("osteoporosis_bone")
        abnormal.append({"metric": "身高较年轻时缩短", "value": f"{height_loss_cm} cm", "level": "HIGH", "note": "≥4 cm 是无症状椎体压缩性骨折重要线索"})
        referral_alerts.append({"code": "REF-HEIGHT-LOSS-VERTEBRAL", "title": f"身高缩短 {height_loss_cm} cm (≥4 cm)", "action": "建议转诊拍胸腰椎侧位 X 线片排查隐匿性椎体压缩骨折。", "ref": "2024基层实践版 §2.1"})

    if vitd_ng is not None:
        _add_dom("osteoporosis_bone")
        unit_note = f"（原值 {vitd_raw_val} nmol/L ÷ 2.5 = {vitd_ng} ng/mL）" if vitd_raw_unit == "nmol/L" else ""
        if vitd_ng < 20.0:
            abnormal.append({"metric": "25-羟维生素D", "value": f"{vitd_ng} ng/mL{unit_note}", "level": "HIGH", "note": "<20 ng/mL 缺乏（两版指南均未达标；老年/高危骨松临床目标为 ≥30 ng/mL）"})
        elif vitd_ng < 30.0:
            abnormal.append({"metric": "25-羟维生素D", "value": f"{vitd_ng} ng/mL{unit_note}", "level": "BORDERLINE", "note": "20~29.9 ng/mL：2022版一般基本充足(≥20)，但2023老年/2024基层对骨松及高跌倒风险人群建议达 ≥30 ng/mL"})

    if ca_mmol is not None:
        _add_dom("osteoporosis_bone")
        if ca_mmol > 3.0:
            abnormal.append({"metric": "血钙(Ca)", "value": f"{ca_mmol} mmol/L", "level": "CRISIS", "note": ">3.0 mmol/L 高钙危象"})
            emergency_alerts.append({"code": "EMERG-HYPERCALCEMIA", "title": f"血钙危急升高（{ca_mmol} mmol/L > 3.0）", "action": "立即停服一切钙剂与维生素D补充剂，急诊排查原发性甲状旁腺功能亢进或恶性肿瘤相关性高钙血症。", "ref": "2023规范 §10.1"})
        elif ca_mmol > 2.60:
            abnormal.append({"metric": "血钙(Ca)", "value": f"{ca_mmol} mmol/L", "level": "HIGH", "note": ">2.60 mmol/L 高钙血症"})
            referral_alerts.append({"code": "REF-HYPERCALCEMIA", "title": f"高钙血症（{ca_mmol} mmol/L > 2.60）", "action": "需排查甲状旁腺功能亢进等原因，严禁继续盲目补钙。", "ref": "2023规范 §4.3"})
        elif ca_mmol < 2.15:
            abnormal.append({"metric": "血钙(Ca)", "value": f"{ca_mmol} mmol/L", "level": "BORDERLINE", "note": "<2.15 mmol/L 偏低"})
        if ca_mmol > 2.60:
            contraindications.append({
                "code": "CONTRA-HYPERCALCEMIA-CALCIUM",
                "title": "合并高钙血症（血钙 >2.60 mmol/L）：严禁继续盲目补钙或大剂量补充活性维生素D",
                "detail": "高钙状态下补钙或活性维D可加重高钙危象与肾结石/血管钙化风险，必须先查甲状旁腺激素(PTH)并由专科处置。",
            })

    # RA / AS / OA
    if rf is not None or anti_ccp is not None or tjc28 is not None or sjc28 is not None or (morning_stiff_min is not None and morning_stiff_min >= 60):
        _add_dom("rheumatoid_arthritis")
    if rf is not None and rf > 20.0:
        abnormal.append({"metric": "类风湿因子(RF)", "value": f"{rf} IU/mL", "level": "HIGH", "note": ">20 IU/mL 升高（阳性线索）"})
    if anti_ccp is not None and anti_ccp > 20.0:
        abnormal.append({"metric": "抗环瓜氨酸肽抗体(Anti-CCP)", "value": f"{anti_ccp} U/mL", "level": "HIGH", "note": ">20 U/mL 对类风湿关节炎具有较高特异性"})
    if esr is not None and esr > 20.0:
        abnormal.append({"metric": "红细胞沉降率(ESR)", "value": f"{esr} mm/h", "level": "HIGH", "note": "炎症活动度指标升高"})
    if crp is not None and crp > 10.0:
        abnormal.append({"metric": "C反应蛋白(CRP)", "value": f"{crp} mg/L", "level": "HIGH", "note": ">10 mg/L 提示活动性炎症"})
    if morning_stiff_min is not None and morning_stiff_min >= 60.0:
        abnormal.append({"metric": "晨僵时间", "value": f"{int(morning_stiff_min)} 分钟", "level": "HIGH", "note": "≥60 分钟典型炎性关节病变线索"})
    if (das28_esr is not None and das28_esr > 5.1) or (das28_crp is not None and das28_crp > 5.1):
        val_s = f"DAS28-ESR={das28_esr}" if das28_esr is not None else f"DAS28-CRP={das28_crp}"
        referral_alerts.append({"code": "REF-HIGH-DAS28-RA", "title": f"类风湿评估呈高疾病活动度（{val_s} > 5.1）", "action": "建议尽快转诊风湿免疫科复核治疗方案与肝肾血常规安全监测。", "ref": "2023基层风湿规范 §8.1"})

    if hla_b27 == "positive" or re.search(r"(强直性脊柱炎|炎性腰背痛|骶髂关节)", norm_text):
        _add_dom("ankylosing_spondylitis")
        if hla_b27 == "positive":
            abnormal.append({"metric": "HLA-B27", "value": "阳性(+)", "level": "HIGH", "note": "结合<40岁夜间腰背痛/晨僵提示中轴脊柱关节炎筛查指征"})
            if age is None or age < 45:
                referral_alerts.append({"code": "REF-EARLY-INFLAMMATORY-BACK-PAIN", "title": "HLA-B27 阳性合并腰背痛筛查线索", "action": "建议转诊风湿免疫科行骶髂关节影像评估；严格戒烟并严禁暴力推拿正骨。", "ref": "2023规范 §9.1"})

    if re.search(r"(骨关节炎|膝关节痛|膝痛|关节退行性变|爬楼梯痛|下蹲痛)", norm_text):
        _add_dom("osteoarthritis")

    # 肾功与抗骨松/止痛药/DMARD交叉禁忌
    if egfr is not None:
        if egfr < 35.0:
            abnormal.append({"metric": "估算 eGFR", "value": f"{egfr} mL/min/1.73m²", "level": "HIGH", "note": "<35 属重度肾功能不全范围，多项骨松/止痛药存在禁忌"})
            contraindications.append({
                "code": "CONTRA-CKD-NSAID-BISPHOS",
                "title": f"重度肾功能不全（eGFR {egfr} < 35）：禁用双膦酸盐且慎/禁用口服非甾体抗炎药(NSAIDs)",
                "detail": "eGFR < 35 mL/min/1.73m² 时阿仑膦酸钠、唑来膦酸等双膦酸盐属临床禁忌（且需先排查肾性骨病）；布洛芬/塞来昔布等口服 NSAIDs 可诱发急性肾损伤与血压升高，切勿自行服止痛药或开具双膦酸盐，须转肾科/骨松专科制定替代方案。",
            })
        elif egfr < 60.0 or (scr is not None and scr > (97.0 if sex == "female" else 106.0)):
            abnormal.append({"metric": "估算 eGFR / 血肌酐", "value": f"eGFR={egfr}, Scr={scr}", "level": "HIGH", "note": "合并 CKD G3 期肾损害线索"})
            contraindications.append({
                "code": "CONTRA-CKD-NSAID-CAUTION",
                "title": "合并慢性肾脏病(eGFR<60)：避免长期自行口服布洛芬/塞来昔布等止痛药",
                "detail": "CKD 及未控高血压患者口服 NSAIDs 易加重肾损害及升高血压，关节疼痛须由医生评估外用方案或非药物减负措施。",
            })

    if re.search(r"(甲氨蝶呤|MTX)", norm_text, re.I) or "rheumatoid_arthritis" in domains:
        contraindications.append({
            "code": "CONTRA-MTX-WEEKLY-ONLY",
            "title": "安全科普红线：甲氨蝶呤(MTX)在风湿科为【每周1次】方案，严禁每日服用",
            "detail": "若患者在用或医生评估甲氨蝶呤，必须重点核对服药日历（每周固定1天），误作每日口服可致致命性骨髓抑制与黏膜/肝损伤；具体剂量与减停须严格遵风湿科医嘱。",
        })
    if re.search(r"(地舒单抗|denosumab|Prolia)", norm_text, re.I) or "osteoporosis_bone" in domains:
        contraindications.append({
            "code": "CONTRA-DENOSUMAB-NO-ABRUPT-STOP",
            "title": "安全科普红线：若使用地舒单抗，严禁患者自行停药或超期延迟注射",
            "detail": "地舒单抗无长期骨基质蓄积效应，擅自停针可触发快速骨转换反跳及多发性椎体骨折风险；即使骨密度改善，如需换停也必须由专科医师衔接序贯方案。",
        })

    if bmi is not None and bmi >= 24.0 and "osteoarthritis" in domains:
        abnormal.append({"metric": "BMI(关节负荷)", "value": f"{bmi} kg/m²", "level": "BORDERLINE", "note": "≥24 kg/m² 增加髋膝关节承重负荷"})

    if not domains:
        domains.append("osteoporosis_bone")

    return {
        "ok": True,
        "deterministic_engine": "msk_bone_rheum_analyzer.py v1.0",
        "source_format": source_format,
        "role": (role or "patient").strip().lower(),
        "pii_masked_count": pii_cnt,
        "chronic_domains_detected": domains,
        "extracted_metrics": {
            "age": age,
            "sex": sex,
            "weight_kg": weight_kg,
            "height_cm": height_cm,
            "height_loss_cm": height_loss_cm,
            "bmi": bmi,
            "worst_t_score": worst_t,
            "t_lumbar": t_lumbar,
            "t_femoral_neck": t_neck,
            "t_total_hip": t_hip,
            "z_score": z_score,
            "fragility_fracture": frag_fracture,
            "vitd_25oh_ng_ml": vitd_ng,
            "serum_calcium_mmol": ca_mmol,
            "scr_umol": scr,
            "egfr_estimated": egfr,
            "rf_iu_ml": rf,
            "anti_ccp_u_ml": anti_ccp,
            "esr_mm_h": esr,
            "crp_mg_l": crp,
            "tjc28": tjc28,
            "sjc28": sjc28,
            "gh_vas": gh_vas,
            "morning_stiffness_min": morning_stiff_min,
            "hla_b27": hla_b27,
            "alt_u_l": alt,
        },
        "calculated_scores": {
            "osta_score": osta_score,
            "osta_risk_tier": osta_tier,
            "bmd_who_grade": bmd_who_grade,
            "das28_esr": das28_esr,
            "das28_crp": das28_crp,
            "das28_activity_tier": das28_tier,
        },
        "abnormal_findings": abnormal,
        "triage_and_referral_alerts": {
            "has_emergency": len(emergency_alerts) > 0,
            "has_referral_indication": len(referral_alerts) > 0,
            "emergency_alerts": emergency_alerts,
            "referral_alerts": referral_alerts,
        },
        "cross_condition_contraindications": contraindications,
        "disclaimer": "本输出为骨骼与风湿免疫指标确定性换算、评分与规范查漏辅助，不构成临床确诊或药物处方。",
        "elapsed_ms": round((time.perf_counter() - t0) * 1000, 3),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="骨骼与风湿免疫慢病（骨松/OA/RA/AS）确定性解析与评分工具")
    parser.add_argument("--file", type=str, default="", help="本地/沙箱 CSV/Excel/JSON 检验与随访文件")
    parser.add_argument("--text", type=str, default="", help="直接输入或由 analyze_image 提取的报告文本")
    parser.add_argument("--json", dest="json_str", type=str, default="", help="结构化指标 JSON 字符串")
    parser.add_argument("--role", type=str, default="patient", help="输出视角（patient/doctor/nurse）")
    args, extra = parser.parse_known_args()

    raw_text = args.json_str or args.text
    extra_clean = [tok for tok in extra if not tok.startswith("-")]
    if extra_clean:
        raw_text = (raw_text + " " + " ".join(extra_clean)).strip()

    res = analyze_msk_report(raw_text=raw_text, file_path=args.file or None, role=args.role)
    print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
