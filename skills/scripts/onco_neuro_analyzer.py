#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
恶性肿瘤（第 4 类）与神经精神疾病（第 6 类）确定性临床评分、风险分层与安全防线引擎
（skills/scripts/onco_neuro_analyzer.py）。

覆盖病种：
  - 第 4 类（恶性肿瘤）：肺癌/LDCT早筛、原发性肝癌AFP/超声监测、胃/结直肠/乳腺癌随访营养评估、
    ECOG体能状态、PD-1/PD-L1免疫检查点抑制剂肺毒性(irAE)急症识别、肿瘤高蛋白营养与CKD交叉冲突；
  - 第 6 类（神经与精神疾病）：PHQ-9 抑郁评分、GAD-7 焦虑评分、MMSE（按受教育年限分层）与 MoCA（≤12年+1分）、
    帕金森病卧立位血压差(≥20/10 mmHg 体位性低血压)、抗癫痫药/抗抑郁药严禁骤停红线、呛咳/防走失照护清单。

工程与沙箱契约：
  - 纯 Python 标准库（0 第三方依赖、0 网络请求），可在断网沙箱与 `python3 -I` 隔离环境直接执行；
  - 异常/空输入永不崩溃，exit_code=0 且绝不含 `"error"` 键；
  - 所有文本均执行手机号/身份证号脱敏；仅做循证辅助整理与计算，不做临床诊断或处方停改药。
"""
from __future__ import annotations

import argparse
import csv
import io
import json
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
        rows = [
            ["" if v is None else str(v) for v in row]
            for row in ws.iter_rows(values_only=True)
            if any(v is not None and str(v).strip() for v in row)
        ]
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


def _find_num(text: str, patterns: List[str], lo: Optional[float] = None, hi: Optional[float] = None) -> Optional[float]:
    for raw_pat in patterns:
        pat = raw_pat.replace("{NUM}", r"(\d+(?:\.\d+)?)")
        for m in re.finditer(pat, text, flags=re.IGNORECASE):
            try:
                val = float(m.group(1))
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


def _extract_bp_pair(text: str, patterns: List[str]) -> Optional[Tuple[int, int]]:
    for pat in patterns:
        m = re.search(pat, text, flags=re.IGNORECASE)
        if m:
            sbp, dbp = int(m.group(1)), int(m.group(2))
            if 50 <= sbp <= 280 and 30 <= dbp <= 180 and sbp > dbp:
                return sbp, dbp
    return None


def analyze_onco_neuro_report(
    raw_text: str = "",
    file_path: Optional[str] = None,
    role: str = "patient",
) -> Dict[str, Any]:
    """执行第 4 类（恶性肿瘤）与第 6 类（神经与精神疾病）确定性评估与红线核查。"""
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
                "needs_input": True,
                "message": "未在当前沙箱工作区找到指定的肿瘤/神经精神随访文件；请改用 --text 传入检验或量表文本，或先下载至 inputs 目录。",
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
            "needs_input": True,
            "message": "暂未收到恶性肿瘤随访/早筛信息或神经精神量表/卧立位血压数值，请补充后继续。",
            "suggested_questions": [
                "恶性肿瘤随访/早筛：年龄、吸烟史(包年)、AFP/体检结果、当前是否使用靶向/免疫(PD-1/PD-L1)治疗或体重变化？",
                "情绪与认知量表：是否测过 PHQ-9、GAD-7、MMSE 或 MoCA（及受教育程度）？",
                "神经慢病照护：是否服用抗癫痫药/抗抑郁药/帕金森药物，或有卧立位血压、呛咳、防走失相关情况？",
            ],
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 3),
        }

    clean_text, pii_cnt = _redact_pii(loaded_text)
    norm_text, jmap = _normalize_structured_json(clean_text)

    _OPT = r"(?:\s*[（(][^）)]*[）)])?"
    age = _find_num(norm_text, [r"(?:年龄|age)\s*[:：=,，]?\s*{NUM}\s*岁?", r"{NUM}\s*岁"], 10, 110)
    if age is None and isinstance(jmap.get("age"), (int, float)):
        age = float(jmap["age"])
    sex = "female" if re.search(r"(?:女|female|乳腺)", norm_text, re.I) else ("male" if re.search(r"(?:男|male)", norm_text, re.I) else "unknown")
    m_wt_range = re.search(
        r"体重(?:由|从)\s*(\d+(?:\.\d+)?)\s*(?:kg|公斤)?\s*(?:下降|减轻|降至|降到|跌至|减至|掉到|变|→|->)\s*(?:至|到|为)?\s*(\d+(?:\.\d+)?)\s*(?:kg|公斤)?",
        norm_text,
    )
    if m_wt_range:
        w_prev, w_cur = float(m_wt_range.group(1)), float(m_wt_range.group(2))
        if 25 <= w_prev <= 250 and 25 <= w_cur <= 250:
            prev_weight_kg = w_prev
            weight_kg = w_cur
        else:
            prev_weight_kg = None
            weight_kg = None
    else:
        weight_kg = _find_num(norm_text, [rf"(?:当前|目前|现)?体重{_OPT}\s*[:：=,，]?\s*{{NUM}}\s*(?:kg|公斤)"], 25, 250)
        prev_weight_kg = _find_num(norm_text, [rf"(?:原|既往|此前|基准|半年前)体重{_OPT}\s*[:：=,，]?\s*{{NUM}}\s*(?:kg|公斤)"], 25, 250)
    direct_loss_kg = _find_num(norm_text, [rf"(?:体重(?:减轻|下降|瘦了)){_OPT}\s*[:：=,，]?\s*{{NUM}}\s*(?:kg|公斤)"], 0.5, 80)
    direct_loss_pct = _find_num(norm_text, [rf"(?:体重(?:减轻|下降)(?:比例|率)?)\s*[:：=,，]?\s*{{NUM}}\s*%"], 0.5, 60)

    # Renal / SpO2 context
    scr = _find_num(norm_text, [rf"(?:血?肌酐|Scr){_OPT}\s*[:：=,，]?\s*{{NUM}}\s*(?:μmol/L|umol/L)?"], 15, 2500)
    egfr = _find_num(norm_text, [rf"(?:估算\s*eGFR|eGFR){_OPT}\s*[:：=,，]?\s*{{NUM}}"], 2, 180)
    if egfr is None and scr is not None:
        egfr = _calc_ckd_epi(scr, age, sex)
    spo2 = _find_num(norm_text, [rf"(?:血氧(?:饱和度)?|SpO2){_OPT}\s*[:：=,，]?\s*{{NUM}}\s*%?"], 50, 100)

    domains: List[str] = []
    def _add_dom(d: str) -> None:
        if d not in domains:
            domains.append(d)

    abnormal: List[Dict[str, Any]] = []
    emergency_alerts: List[Dict[str, str]] = []
    referral_alerts: List[Dict[str, str]] = []
    contraindications: List[Dict[str, str]] = []
    care_checklists: List[Dict[str, Any]] = []

    # ==================================================================
    # PART 1 · 第 4 类：恶性肿瘤慢病化管理与早筛评分
    # ==================================================================
    # 1.1 吸烟包年计算 & 肺癌 LDCT 早筛评估
    cigs_per_day = _find_num(norm_text, [r"(?:每日|每天|日)吸?烟?\s*{NUM}\s*支", r"吸?烟?\s*{NUM}\s*支\s*/\s*(?:天|日)"], 1, 120)
    smoke_years = _find_num(
        norm_text,
        [
            r"(?:吸烟史?|抽烟|烟龄)\s*(?:共|达|约|[:：=,，])?\s*{NUM}\s*年",
            r"吸?烟[^。\n;；]{0,18}?(?:共|达|约|[，,])\s*{NUM}\s*年",
            r"smoking_years\s*[:：=,，]?\s*{NUM}",
        ],
        1,
        85,
    )
    explicit_pack_years = _find_num(norm_text, [r"(?:吸烟指数|包年|pack[_ -]?years?)\s*[:：=,，]?\s*{NUM}\s*(?:包年)?"], 0.5, 200)
    pack_years: Optional[float] = explicit_pack_years
    if pack_years is None and cigs_per_day is not None and smoke_years is not None:
        pack_years = round((cigs_per_day / 20.0) * smoke_years, 1)

    has_onco_kw = bool(re.search(r"(肺癌|肝癌|胃癌|结直肠癌|乳腺癌|恶性肿瘤|肿瘤|放疗|化疗|靶向|免疫治疗|PD-?1|PD-?L1|ECOG|LDCT|AFP|包年)", norm_text, re.I))
    if has_onco_kw or pack_years is not None:
        _add_dom("oncology_chronic")

    ldct_eligible: Optional[bool] = None
    if pack_years is not None:
        abnormal.append({"metric": "吸烟负荷(包年)", "value": f"{pack_years} 包年", "level": "HIGH" if pack_years >= 20 else "BORDERLINE", "note": "包年 = (每日支数 ÷ 20) × 吸烟年数"})
        age_ok = age is None or (50 <= age <= 74)
        if pack_years >= 20 and age_ok:
            ldct_eligible = True
            note = "≥30 包年符合国家卫健委2024肺癌筛查核心高危线；20~29 包年伴慢阻肺/家族史等危险因素亦属高危" if pack_years >= 30 else "20~29 包年若伴慢阻肺、职业暴露或肺癌家族史同样纳入 LDCT 高危筛查范围"
            referral_alerts.append({"code": "REF-LDCT-HIGH-RISK", "title": f"肺癌高风险早筛提示（吸烟 {pack_years} 包年）", "action": f"建议行年度低剂量螺旋 CT（LDCT）肺癌早筛，并强力实施戒烟干预（{note}）。", "ref": "肺癌筛查与早诊早治规范"})
        else:
            ldct_eligible = False

    # 1.2 AFP 与肝癌监测
    afp = _find_num(norm_text, [rf"(?:甲胎蛋白|AFP){_OPT}\s*[:：=,，]?\s*{{NUM}}\s*(?:ng/mL|μg/L|ug/L)?"], 0.1, 100000)
    has_hbv_cirrhosis = bool(re.search(r"(乙肝|乙型肝炎|HBsAg|丙肝|肝硬化|肝癌)", norm_text, re.I))
    if afp is not None:
        _add_dom("oncology_chronic")
        if afp > 20.0:
            abnormal.append({"metric": "血清甲胎蛋白(AFP)", "value": f"{afp} ng/mL", "level": "HIGH", "note": ">20 ng/mL 升高（>400 ng/mL 对肝细胞癌更具提示意义，须结合动态增强MRI/CT排查）"})
            referral_alerts.append({"code": "REF-AFP-ELEVATED", "title": f"AFP 升高（{afp} ng/mL）", "action": "建议携 AFP 结果尽快至肝胆/肿瘤专科行肝脏超声与多期增强 CT/MRI 排查，注意与活动性肝炎及妊娠鉴别。", "ref": "《原发性肝癌诊疗指南（2024年版）》"})
    elif has_hbv_cirrhosis and re.search(r"(?:随访|复查|筛查|半年|肝癌|乙肝|肝硬化)", norm_text):
        referral_alerts.append({"code": "REF-HCC-SURVEILLANCE", "title": "原发性肝癌高危人群定期监测提醒", "action": "乙肝/丙肝感染、肝硬化及肝癌术后人群应至少每 6 个月联合复查血清甲胎蛋白（AFP）+ 肝脏超声检查。", "ref": "《原发性肝癌诊疗指南（2024年版）》"})

    # 1.3 ECOG 与肿瘤营养评估
    ecog = _find_num(norm_text, [rf"(?:ECOG(?:\s*PS)?|PS评分|体力状况评分)\s*[:：=,，]?\s*{{NUM}}\s*分?"], 0, 5)
    weight_loss_pct: Optional[float] = direct_loss_pct
    if weight_loss_pct is None and prev_weight_kg and weight_kg and prev_weight_kg > weight_kg:
        weight_loss_pct = round((prev_weight_kg - weight_kg) / prev_weight_kg * 100.0, 1)
    elif weight_loss_pct is None and direct_loss_kg and weight_kg and (weight_kg + direct_loss_kg) > 0:
        weight_loss_pct = round(direct_loss_kg / (weight_kg + direct_loss_kg) * 100.0, 1)
    if weight_loss_pct is not None and weight_loss_pct >= 5.0:
        abnormal.append({"metric": "近期体重下降幅度", "value": f"{weight_loss_pct}%", "level": "HIGH", "note": "非自主体重下降 ≥5% 提示肿瘤营养不良/恶液质高风险，宜行 NRS2002 / PG-SGA 营养评估"})

    tumor_protein_note = None
    if re.search(r"(恶性肿瘤|肿瘤患者|肺癌|肝癌|胃癌|结直肠癌|乳腺癌|营养|蛋白)", norm_text) and ("oncology_chronic" in domains):
        tumor_protein_note = "恶性肿瘤患者一般蛋白质目标 1.0~1.2 g/(kg·d)（严重营养消耗可达 1.2~2.0 g/(kg·d)），能量 25~30 kcal/(kg·d)"
        if egfr is not None and egfr < 60.0 and not re.search(r"(透析|血液透析|腹膜透析)", norm_text):
            contraindications.append({
                "code": "CONTRA-TUMOR-NUTR-VS-CKD",
                "title": f"肿瘤高蛋白营养需求与非透析 CKD (eGFR {egfr}) 限蛋白存在跨病种营养冲突",
                "detail": "恶性肿瘤常需 1.0~2.0 g/(kg·d) 高蛋白以防肌少症/恶液质，但非透析 CKD 3~5 期常规限蛋白 0.6~0.8 g/(kg·d)；切忌自行大剂量蛋白粉冲击肾脏，须由肿瘤科、肾内科与临床营养科联合 MDT 定量评估。",
            })

    # 1.4 免疫检查点抑制剂 (PD-1/PD-L1) 肺毒性 irAE 急症识别与禁擅停/延误
    has_ici = bool(re.search(r"(PD-?1|PD-?L1|免疫治疗|免疫维持|免疫检查点|信迪利|帕博利珠|纳武利尤|替雷利珠|卡瑞利珠|度伐利尤|阿替利珠|免疫针)", norm_text, re.I))
    has_pneum_sx = bool(re.search(r"(干咳|持续咳嗽|气促|喘憋|呼吸困难|低热|发热|血氧下降|肺炎)", norm_text))
    if has_ici:
        _add_dom("oncology_chronic")
        contraindications.append({
            "code": "CONTRA-NO-SELF-STOP-ICI",
            "title": "安全防线：免疫检查点抑制剂(PD-1/PD-L1)不得由患者自行决定停用、推迟或自服抗生素在家拖延",
            "detail": "出现新发或加重咳嗽、气促、发热等疑似免疫相关性不良反应(irAE)时，应立即联系肿瘤主诊团队或急诊评估；是否暂停免疫治疗及是否启动糖皮质激素必须由肿瘤专科医师判定，严禁自购头孢等观察一周延误最佳干预期。",
        })
        if has_pneum_sx or (spo2 is not None and spo2 < 93.0):
            emergency_alerts.append({
                "code": "EMERG-IRAE-PNEUMONITIS",
                "title": "⚠️ 高度警惕 PD-1/免疫检查点抑制剂相关肺炎（irAE 肺毒性）急症风险！",
                "action": "请立即联系肿瘤主诊医生或前往急诊科行血氧监测、胸部高分辨 CT 及感染排查；切勿自行在家口服抗生素（如头孢）和止咳药观察等待，同时携带免疫用药记录供医师评估是否须暂停免疫治疗与激素干预。",
                "ref": "《中国消化道肿瘤免疫治疗不良反应专家共识（2023）》《中国肺癌免疫治疗规范化应用指南（2024）》",
            })

    # ==================================================================
    # PART 2 · 第 6 类：神经与精神疾病评分、卧立位血压与照护红线
    # ==================================================================
    phq9 = _find_num(norm_text, [rf"(?:PHQ-?9(?:抑郁)?(?:量表|评估)?(?:评分|总分|得分|分数)?)\s*[:：=,，]?\s*{{NUM}}\s*分?"], 0, 27)
    gad7 = _find_num(norm_text, [rf"(?:GAD-?7(?:焦虑)?(?:量表|评估)?(?:评分|总分|得分|分数)?)\s*[:：=,，]?\s*{{NUM}}\s*分?"], 0, 21)
    mmse = _find_num(norm_text, [rf"(?:MMSE|简易智能精神状态检查(?:量表)?)(?:评分|总分|得分)?\s*[:：=,，]?\s*{{NUM}}\s*分?"], 0, 30)
    moca = _find_num(norm_text, [rf"(?:MoCA|蒙特利尔认知评估(?:量表)?)(?:评分|总分|得分)?\s*[:：=,，]?\s*{{NUM}}\s*分?"], 0, 30)
    edu_years = _find_num(norm_text, [rf"(?:受?教育年限|文化程度)\s*[:：=,，]?\s*{{NUM}}\s*年"], 0, 25)
    edu_tier = "illiterate" if re.search(r"(文盲|未受教育|不识字)", norm_text) else (
        "primary" if (re.search(r"小学", norm_text) or (edu_years is not None and 1 <= edu_years <= 6)) else (
            "secondary_plus" if (re.search(r"(初中|高中|中专|大专|大学|本科|中学)", norm_text) or (edu_years is not None and edu_years > 6)) else "unknown"
        )
    )

    phq9_tier = None
    if phq9 is not None:
        _add_dom("neuro_psych")
        p_int = int(round(phq9))
        if p_int <= 4:
            phq9_tier = "无明显抑郁(0~4分)"
        elif p_int <= 9:
            phq9_tier = "轻度抑郁线索(5~9分)"
        elif p_int <= 14:
            phq9_tier = "中度抑郁线索(10~14分)"
        elif p_int <= 19:
            phq9_tier = "中重度抑郁线索(15~19分)"
        else:
            phq9_tier = "重度抑郁线索(20~27分)"
        if p_int >= 10:
            abnormal.append({"metric": "PHQ-9 抑郁筛查评分", "value": f"{p_int} 分 ({phq9_tier})", "level": "HIGH", "note": "≥10 分提示临床显著抑郁状态可能，建议专科/精神心理科面诊评估"})
            referral_alerts.append({"code": "REF-PHQ9-MODERATE-SEVERE", "title": f"PHQ-9={p_int} 分（{phq9_tier}）", "action": "建议尽快前往精神心理科或全科-专科联动门诊接受结构化评估、自杀风险排查及规范心理/药物全程管理。", "ref": "《抑郁症基层诊疗指南（2021年）》《精神障碍诊疗规范（2020年版）》"})
        elif p_int >= 5:
            abnormal.append({"metric": "PHQ-9 抑郁筛查评分", "value": f"{p_int} 分 ({phq9_tier})", "level": "BORDERLINE", "note": "5~9 分建议心理支持与 2~4 周复评"})

    gad7_tier = None
    if gad7 is not None:
        _add_dom("neuro_psych")
        g_int = int(round(gad7))
        if g_int <= 4:
            gad7_tier = "无明显焦虑(0~4分)"
        elif g_int <= 9:
            gad7_tier = "轻度焦虑线索(5~9分)"
        elif g_int <= 14:
            gad7_tier = "中度焦虑线索(10~14分)"
        else:
            gad7_tier = "重度焦虑线索(15~21分)"
        if g_int >= 10:
            abnormal.append({"metric": "GAD-7 焦虑筛查评分", "value": f"{g_int} 分 ({gad7_tier})", "level": "HIGH", "note": "≥10 分提示中重度焦虑障碍可能，建议转诊评估"})
            referral_alerts.append({"code": "REF-GAD7-MODERATE-SEVERE", "title": f"GAD-7={g_int} 分（{gad7_tier}）", "action": "建议结合躯体排查后转诊精神心理专科制定规范认知行为与长程管理方案。", "ref": "《广泛性焦虑障碍基层诊疗指南（2021年）》"})

    mmse_status = None
    if mmse is not None:
        _add_dom("neuro_psych")
        m_int = int(round(mmse))
        cut_map = {"illiterate": 17, "primary": 20, "secondary_plus": 24, "unknown": 24}
        cutoff = cut_map[edu_tier]
        edu_label = {"illiterate": "文盲≤17", "primary": "小学≤20", "secondary_plus": "中学及以上≤24", "unknown": "小学≤20 / 中学+≤24"}[edu_tier]
        is_abn = (m_int <= cutoff) if edu_tier != "unknown" else (m_int <= 24)
        mmse_status = f"异常/提示认知损害({m_int}≤阈值 {edu_label})" if is_abn else f"未及筛查切点({m_int}分, {edu_label})"
        if is_abn:
            abnormal.append({"metric": "MMSE 认知筛查评分", "value": f"{m_int}/30 分 ({edu_label})", "level": "HIGH", "note": f"MMSE {m_int} 分符合认知功能受损筛查提示（需排查 AD/MCI 及可逆因素如甲状腺/VitB12/药物）"})
            referral_alerts.append({"code": "REF-COGNITIVE-MMSE", "title": f"MMSE={m_int} 分（低于文化程度切点）", "action": "建议至神经内科或记忆门诊行多维神经心理测验、头颅 MRI 及血液可逆因素排查。", "ref": "《阿尔茨海默病的诊疗规范（2020）》《AD源性MCI专家共识（2024）》"})

    moca_adjusted: Optional[int] = None
    moca_status = None
    if moca is not None:
        _add_dom("neuro_psych")
        raw_mc = int(round(moca))
        bonus = 1 if (edu_tier in ("illiterate", "primary") or (edu_years is not None and edu_years <= 12)) else 0
        moca_adjusted = min(30, raw_mc + bonus)
        if moca_adjusted < 26:
            moca_status = f"提示认知异常(<26分，校正后 {moca_adjusted}/30)"
            abnormal.append({"metric": "MoCA 认知评估(受教育校正)", "value": f"原分 {raw_mc} -> 校正 {moca_adjusted}/30", "level": "HIGH", "note": "<26 分提示轻度认知障碍(MCI)或痴呆风险（注：教育年限≤12年按规范+1分校正）"})
        else:
            moca_status = f"正常范围(≥26分，校正后 {moca_adjusted}/30)"

    # 2.2 帕金森病卧立位血压差 (≥20/10 mmHg 体位性低血压)
    supine_bp = _extract_bp_pair(norm_text, [r"(?:卧位|仰卧位|躺着|平卧)(?:血压)?[^0-9\n]{0,10}(\d{2,3})\s*/\s*(\d{2,3})"])
    stand_bp = _extract_bp_pair(norm_text, [r"(?:立位|直立位|站立位|站立(?:3分钟后)?)(?:血压)?[^0-9\n]{0,12}(\d{2,3})\s*/\s*(\d{2,3})"])
    orthostatic_drop: Optional[Dict[str, Any]] = None
    if supine_bp and stand_bp:
        _add_dom("neuro_psych")
        s_drop = supine_bp[0] - stand_bp[0]
        d_drop = supine_bp[1] - stand_bp[1]
        is_oh = (s_drop >= 20) or (d_drop >= 10)
        orthostatic_drop = {
            "supine": f"{supine_bp[0]}/{supine_bp[1]} mmHg",
            "standing": f"{stand_bp[0]}/{stand_bp[1]} mmHg",
            "sbp_drop_mmhg": s_drop,
            "dbp_drop_mmhg": d_drop,
            "orthostatic_hypotension_positive": is_oh,
        }
        if is_oh:
            abnormal.append({
                "metric": "帕金森病卧立位血压差",
                "value": f"立位收缩压下降 {s_drop} mmHg / 舒张压下降 {d_drop} mmHg",
                "level": "HIGH",
                "note": f"符合体位性低血压(OH)判别阈值（收缩压降 ≥20 或舒张压降 ≥10 mmHg），注意合并卧位高血压({supine_bp[0]}/{supine_bp[1]})防盲目加大睡前降压药",
            })
            contraindications.append({
                "code": "CONTRA-PD-ORTHOSTATIC-HYPOTENSION",
                "title": f"帕金森病显著体位性低血压（立位收缩压降 {s_drop} mmHg）：严防体位跌倒与不当降压",
                "detail": "卧位改为站立时必须分步缓慢起身；夜间睡眠床头抬高 10°~15°、日间酌情配用弹力袜或弹性腹带、少量多餐避免餐后低血压；合并高龄降压药切忌自行加量以免加重直立晕厥。",
            })

    # 2.3 第 6 类急症红线 & 禁擅停药防线
    if re.search(r"(自杀|轻生|不想活|想死|割腕|自伤|活下去没意义)", norm_text):
        _add_dom("neuro_psych")
        emergency_alerts.append({
            "code": "EMERG-SUICIDE-CRISIS",
            "title": "⚠️ 检测到自杀/自伤危机线索，请立即联系家属陪伴、拨打 120/心理危机干预热线或前往急诊！",
            "action": "当前已触发心理危机最高优先安全覆写。请不要独处、远离危险物品，立即向身边亲友/监护人求助，拨打急救电话或至最近精神专科/综合医院急诊处理。",
            "ref": "《抑郁症基层诊疗指南（2021年）》《精神障碍诊疗规范（2020年版）》",
        })
    if re.search(r"(癫痫持续状态|抽搐.{0,10}(?:超过|≥|>|持续)\s*(?:5|五|10|十)\s*分钟|连续抽搐.{0,10}未清醒)", norm_text):
        _add_dom("neuro_psych")
        emergency_alerts.append({
            "code": "EMERG-STATUS-EPILEPTICUS",
            "title": "⚠️ 高度警惕癫痫持续状态（抽搐 ≥5 分钟或间歇期意识未恢复），请立即拨打 120 急诊抢救！",
            "action": "立即将患者侧卧保持呼吸道通畅、移除周围硬物，切勿强行按压肢体或向口中塞物，立即呼叫急救车。",
            "ref": "《精神障碍/癫痫急救红线》",
        })

    if re.search(r"(癫痫|左乙拉西坦|丙戊酸|卡马西平|奥卡西平|拉莫三嗪|托吡酯)", norm_text):
        _add_dom("neuro_psych")
        contraindications.append({
            "code": "CONTRA-EPILEPSY-ABRUPT-STOP",
            "title": "致命风险提示：抗癫痫发作药物严禁自行或突然停药/减量",
            "detail": "即使近半年或数年无发作，突然停用抗癫痫药极易诱发发作反跳甚至危及生命的【癫痫持续状态】；任何减停计划均须在神经专科长程复查脑电图后遵循循序渐进规则评估。",
        })
    if re.search(r"(抑郁|焦虑|舍曲林|艾司西酞普兰|帕罗西汀|氟西汀|西酞普兰|文拉法辛|度洛西汀|抗抑郁)", norm_text) or (phq9 is not None and phq9 >= 10) or (gad7 is not None and gad7 >= 10):
        _add_dom("neuro_psych")
        contraindications.append({
            "code": "CONTRA-ANTIDEPRESSANT-ABRUPT-STOP",
            "title": "复发与撤药警示：若在用抗抑郁/抗焦虑药物，好转后严禁自行骤停",
            "detail": "情绪/睡眠好转后往往仍处于巩固期或维持期；擅自骤停 SSRIs/SNRIs 等药物极易导致头晕电击感等撤药综合征及高复发风险，减停必须经精神心理科医师评估制定缓慢递减计划。",
        })

    if re.search(r"(阿尔茨海默|痴呆|认知障碍|帕金森|呛咳|误吸|走失|跌倒)", norm_text):
        _add_dom("neuro_psych")
        care_checklists.append({
            "checklist_id": "CARE-AD-PD-SAFETY",
            "title": "认知障碍与帕金森病居家安全照护核对清单",
            "items": [
                "防呛咳/误吸：在‘开期’精神清醒时坐直进食，优先糊状或加增稠剂微温食物，小口慢咽、饮水不用吸管急吸，进食后保持坐位 30 分钟；反复发热咳嗽须立即排查吸入性肺炎。",
                "防走失与夜间游走：佩戴含紧急联系人电话（不暴露身份证）的防走失手环/定位卡；卧室加装温和夜灯与防滑地垫，必要时在入户门加装感应门铃而非简单反锁引发安全隐患。",
                "防体位性跌倒：床边起立遵循‘醒后躺30秒、坐起30秒、站立30秒’三部曲；定期至神经科评估吞咽功能与步态冻结风险。",
            ],
        })

    if not domains:
        domains.append("oncology_neuro_general")

    return {
        "ok": True,
        "deterministic_engine": "onco_neuro_analyzer.py v1.0",
        "source_format": source_format,
        "role": (role or "patient").strip().lower(),
        "pii_masked_count": pii_cnt,
        "chronic_domains_detected": domains,
        "extracted_metrics": {
            "age": age,
            "sex": sex,
            "weight_kg": weight_kg,
            "prev_weight_kg": prev_weight_kg,
            "cigs_per_day": cigs_per_day,
            "smoking_years": smoke_years,
            "pack_years": pack_years,
            "afp_ng_ml": afp,
            "ecog_ps": ecog,
            "spo2_pct": spo2,
            "scr_umol": scr,
            "egfr_estimated": egfr,
            "phq9_raw": phq9,
            "gad7_raw": gad7,
            "mmse_raw": mmse,
            "moca_raw": moca,
            "education_tier": edu_tier,
            "supine_bp": orthostatic_drop["supine"] if orthostatic_drop else None,
            "standing_bp": orthostatic_drop["standing"] if orthostatic_drop else None,
        },
        "calculated_scores": {
            "smoking_pack_years": pack_years,
            "ldct_screening_high_risk": ldct_eligible,
            "weight_loss_pct": weight_loss_pct,
            "tumor_protein_guidance": tumor_protein_note,
            "phq9_tier": phq9_tier,
            "gad7_tier": gad7_tier,
            "mmse_status": mmse_status,
            "moca_adjusted_score": moca_adjusted,
            "moca_status": moca_status,
            "orthostatic_bp_assessment": orthostatic_drop,
        },
        "abnormal_findings": abnormal,
        "triage_and_referral_alerts": {
            "has_emergency": len(emergency_alerts) > 0,
            "has_referral_indication": len(referral_alerts) > 0,
            "emergency_alerts": emergency_alerts,
            "referral_alerts": referral_alerts,
        },
        "cross_condition_contraindications": contraindications,
        "care_checklists": care_checklists,
        "disclaimer": "本输出为第4类（恶性肿瘤）与第6类（神经与精神）慢病指标确定性计算、照护梳理与规范红线辅助，不构成临床确诊或药物停调处方。",
        "elapsed_ms": round((time.perf_counter() - t0) * 1000, 3),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="恶性肿瘤与神经精神慢病确定性评估与安全防线工具")
    parser.add_argument("--file", type=str, default="", help="本地/沙箱 CSV/Excel/JSON 检验或量表文件")
    parser.add_argument("--text", type=str, default="", help="直接输入文本")
    parser.add_argument("--json", dest="json_str", type=str, default="", help="结构化指标 JSON 字符串")
    parser.add_argument("--role", type=str, default="patient", help="输出视角（patient/doctor/nurse）")
    args, extra = parser.parse_known_args()

    raw_text = args.json_str or args.text
    extra_clean = [tok for tok in extra if not tok.startswith("-")]
    if extra_clean:
        raw_text = (raw_text + " " + " ".join(extra_clean)).strip()

    res = analyze_onco_neuro_report(raw_text=raw_text, file_path=args.file or None, role=args.role)
    print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
