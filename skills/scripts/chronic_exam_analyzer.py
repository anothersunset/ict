# -*- coding: utf-8 -*-
"""
泛慢性病体检单与检验报告确定性核验引擎（chronic_exam_analyzer.py）。

设计原则（断网沙箱纯标准库 · 零算术/阈值幻觉 · 只核验整理不做临床诊断与处方）：
  1. 覆盖泛慢性病谱：高血压、2型糖尿病、血脂异常、慢性肾脏病（CKD）、高尿酸血症、超重/腹型肥胖、慢阻肺（COPD）；
  2. 解决真实体检单四大痛点：
     - 左右臂血压配对识别（严禁求均值！计算压差 >20 mmHg 触发锁骨下动脉狭窄转诊提醒并采用较高侧）；
     - 多系统生化/体格/肺功能/心电图全谱异常分层与危急值预警（BP≥180/110、FPG<3.9或≥16.7、K+<2.8或≥6.0、TG≥5.6、SpO2<90%）；
     - 跨病种干预禁忌冲突检测（如肌酐升高/蛋白尿禁盲推低钠富钾盐；高尿酸禁啤酒/浓汤并提示告知医生评估用药；TG≥5.6 防急性胰腺炎）；
     - 面向基层医生辅助验证：《WS/T 872—2025》表 1 首诊/随访/年度评估完整性查漏 + §8.4.1 九大转诊指征核查 + 随访周期纠偏。
  3. 严守 Nexent v2.7.0 沙箱契约：
     - 零外呼网络请求、默认纯标准库（仅 .xlsx 按需软导入 openpyxl）；
     - 输入缺省或异常时 exit_code=0 且顶层绝不含真值 "error" 键（防止触发 SkillScriptExecutionError）。
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import time
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


RE_PHONE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
RE_ID_CARD = re.compile(r"(?<!\d)[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:[0-2]\d|3[01])\d{3}[\dXx](?!\d)")

RE_LEFT_ARM = re.compile(r"(?:左臂|左上肢|左侧血压|左手)")
RE_RIGHT_ARM = re.compile(r"(?:右臂|右上肢|右侧血压|右手)")
RE_BP_PAIR = re.compile(
    r"(?P<prefix>[^\n。；;]{0,18}?)"
    r"(?<![\d./])(?P<sbp>\d{2,3}(?:\.\d+)?)\s*[/／]\s*(?P<dbp>\d{2,3}(?:\.\d+)?)(?![\d./])"
    r"(?:\s*(?P<unit>kpa|mmhg))?",
    flags=re.IGNORECASE,
)


def _redact_pii(text: str) -> Tuple[str, int]:
    count = 0
    def _sub_id(m: re.Match) -> str:
        nonlocal count
        count += 1
        s = m.group(0)
        return s[:4] + "**********" + s[-4:]

    def _sub_phone(m: re.Match) -> str:
        nonlocal count
        count += 1
        s = m.group(0)
        return s[:3] + "****" + s[-4:]

    out = RE_ID_CARD.sub(_sub_id, text or "")
    out = RE_PHONE.sub(_sub_phone, out)
    return out, count


def _resolve_input_file(file_path: str) -> Optional[Path]:
    raw = (file_path or "").strip().strip("\"'")
    if not raw:
        return None
    p = Path(raw)
    if p.is_file():
        return p
    fname = p.name
    candidates: List[Path] = [Path.cwd() / raw, Path.cwd() / fname]
    for base_s in (os.environ.get("NEXENT_WORKSPACE", "").strip(), os.environ.get("NEXENT_OUTPUT_DIR", "").strip()):
        if not base_s:
            continue
        base = Path(base_s)
        candidates.extend([
            base / "inputs" / raw,
            base / "inputs" / fname,
            base / raw,
            base / fname,
            base / "outputs" / fname,
        ])
    for cand in candidates:
        try:
            if cand.is_file():
                return cand
        except OSError:
            continue
    ws = os.environ.get("NEXENT_WORKSPACE", "").strip()
    if ws:
        inp = Path(ws) / "inputs"
        if inp.is_dir():
            for hit in inp.rglob(fname):
                if hit.is_file():
                    return hit
    return None


def _read_xlsx_stdlib_rows(path: Path) -> List[List[str]]:
    def _col_idx(ref: str) -> int:
        m = re.match(r"([A-Za-z]+)", ref or "")
        if not m:
            return -1
        idx = 0
        for ch in m.group(1).upper():
            idx = idx * 26 + (ord(ch) - ord("A") + 1)
        return idx - 1

    with zipfile.ZipFile(path, "r") as zf:
        names = set(zf.namelist())
        ss: List[str] = []
        if "xl/sharedStrings.xml" in names:
            with zf.open("xl/sharedStrings.xml") as sfp:
                for _, elem in ET.iterparse(sfp, events=("end",)):
                    if elem.tag.rsplit("}", 1)[-1] == "si":
                        ss.append("".join((t.text or "") for t in elem.iter() if t.tag.rsplit("}", 1)[-1] == "t"))
                        elem.clear()
        sheets = sorted(n for n in names if n.startswith("xl/worksheets/sheet") and n.endswith(".xml"))
        if not sheets:
            return []
        target = "xl/worksheets/sheet1.xml" if "xl/worksheets/sheet1.xml" in names else sheets[0]
        rows: List[List[str]] = []
        with zf.open(target) as wfp:
            for _, elem in ET.iterparse(wfp, events=("end",)):
                if elem.tag.rsplit("}", 1)[-1] != "row":
                    continue
                sparse: Dict[int, str] = {}
                seq = 0
                for c in elem:
                    if c.tag.rsplit("}", 1)[-1] != "c":
                        continue
                    cidx = _col_idx(c.attrib.get("r", ""))
                    if cidx < 0:
                        cidx = seq
                    seq = cidx + 1
                    ctype = c.attrib.get("t", "")
                    v_el = next((ch for ch in c if ch.tag.rsplit("}", 1)[-1] == "v"), None)
                    is_el = next((ch for ch in c if ch.tag.rsplit("}", 1)[-1] == "is"), None)
                    val = ""
                    if ctype == "s" and v_el is not None and v_el.text is not None:
                        si = int(v_el.text)
                        val = ss[si] if 0 <= si < len(ss) else ""
                    elif ctype == "inlineStr" and is_el is not None:
                        val = "".join((t.text or "") for t in is_el.iter() if t.tag.rsplit("}", 1)[-1] == "t")
                    elif v_el is not None and v_el.text is not None:
                        val = v_el.text
                    sparse[cidx] = val
                elem.clear()
                if sparse:
                    mx = max(sparse.keys())
                    row = [sparse.get(i, "") for i in range(mx + 1)]
                    if any(v.strip() for v in row):
                        rows.append(row)
        return rows


def _load_file_as_text(path: Path) -> Tuple[str, str]:
    suffix = path.suffix.lower()
    if suffix in (".xlsx", ".xlsm", ".xls"):
        rows: List[List[str]] = []
        if suffix in (".xlsx", ".xlsm"):
            try:
                import openpyxl

                wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
                ws = wb.active
                for row in ws.iter_rows(values_only=True):
                    if any(v is not None and str(v).strip() for v in row):
                        rows.append(["" if v is None else str(v) for v in row])
                wb.close()
            except ImportError:
                rows = _read_xlsx_stdlib_rows(path)
        else:
            import pandas as pd

            df = pd.read_excel(str(path))
            rows.append([str(c) for c in df.columns])
            for _, r in df.iterrows():
                rows.append(["" if pd.isna(v) else str(v) for v in r.tolist()])
        buf = io.StringIO()
        csv.writer(buf).writerows(rows)
        return buf.getvalue(), "excel_file"

    raw_bytes = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "gb18030", "gbk", "utf-16"):
        try:
            text = raw_bytes.decode(enc)
            if suffix == ".json":
                return text, "json_file"
            if suffix == ".csv":
                return text, "csv_file"
            return text, "text_file"
        except UnicodeDecodeError:
            continue
    return raw_bytes.decode("utf-8", errors="replace"), "text_file"


def _flatten_structured_to_text(raw_text: str) -> Tuple[str, Optional[Dict[str, Any]]]:
    """若输入为 JSON 或 CSV 表格（竖表指标-数值 或 横表字段-值），转换为规范键值对文本以复用同一核验管线。"""
    stripped = (raw_text or "").strip()
    if not stripped:
        return "", None

    # 1. JSON 解析
    if stripped.startswith("{") or stripped.startswith("["):
        try:
            obj = json.loads(stripped)
            lines: List[str] = []
            skip_meta_keys = {"expected_audit_flags", "proposed_doctor_plan", "case_id", "notes"}
            if isinstance(obj, dict):
                for k, v in obj.items():
                    if k in skip_meta_keys:
                        continue
                    if isinstance(v, list):
                        for item in v:
                            if isinstance(item, dict):
                                lines.append(" ".join(f"{ik}:{iv}" for ik, iv in item.items() if iv not in (None, "")))
                            else:
                                lines.append(f"{k}: {item}")
                    elif isinstance(v, dict):
                        lines.append(f"{k}: " + " ".join(f"{ik}:{iv}" for ik, iv in v.items() if iv not in (None, "")))
                    elif v not in (None, ""):
                        lines.append(f"{k}: {v}")
                return "\n".join(lines), obj
            if isinstance(obj, list):
                for item in obj:
                    if isinstance(item, dict):
                        lines.append(" ".join(f"{ik}:{iv}" for ik, iv in item.items() if iv not in (None, "")))
                return "\n".join(lines), {"items": obj}
        except json.JSONDecodeError:
            pass

    # 2. CSV 解析（兼顾“指标名,数值,单位”竖表与“左臂血压,空腹血糖,...”横表）
    if "," in stripped and ("\n" in stripped or "\r" in stripped):
        try:
            reader = list(csv.reader(io.StringIO(stripped)))
            if len(reader) >= 2 and len(reader[0]) >= 2:
                headers = [h.strip() for h in reader[0]]
                kv_name_cols = {"项目", "指标", "检查项目", "项目名称", "item", "indicator", "name", "metric"}
                kv_val_cols = {"结果", "数值", "测定值", "检查结果", "value", "result"}
                name_idx = next((i for i, h in enumerate(headers) if h.lower() in kv_name_cols), None)
                val_idx = next((i for i, h in enumerate(headers) if h.lower() in kv_val_cols), None)
                unit_idx = next((i for i, h in enumerate(headers) if h.lower() in {"单位", "unit"}), None)
                lines = []
                if name_idx is not None and val_idx is not None:
                    for row in reader[1:]:
                        if len(row) <= max(name_idx, val_idx):
                            continue
                        k = row[name_idx].strip()
                        v = row[val_idx].strip()
                        u = row[unit_idx].strip() if unit_idx is not None and unit_idx < len(row) else ""
                        if k and v:
                            lines.append(f"{k}: {v} {u}".strip())
                    if lines:
                        return "\n".join(lines), None
                # 横表
                for row in reader[1:]:
                    pairs = [f"{headers[i]}: {row[i].strip()}" for i in range(min(len(headers), len(row))) if headers[i] and row[i].strip()]
                    if pairs:
                        lines.append("\n".join(pairs))
                if lines:
                    return "\n".join(lines), None
        except Exception:
            pass

    return raw_text, None


def _extract_first_float(text: str, patterns: List[str], lo: float, hi: float) -> Optional[float]:
    for pat in patterns:
        m = re.search(pat, text, flags=re.IGNORECASE)
        if m:
            try:
                val = float(m.group(1))
                if lo <= val <= hi:
                    return val
            except (ValueError, IndexError):
                continue
    return None


def _extract_qualitative(text: str, label_pat: str) -> Optional[str]:
    pat = rf"(?:{label_pat})\s*[:：=]?\s*(?:\(?\s*([+＋]{{1,4}}|弱阳性|阳性|阴性|[-－]|±|\d\+)\s*\)?)"
    m = re.search(pat, text, flags=re.IGNORECASE)
    if not m:
        return None
    raw = m.group(1).strip().replace("＋", "+").replace("－", "-")
    if raw in ("-", "阴性"):
        return "negative"
    if raw in ("±", "弱阳性"):
        return "trace_positive"
    if "+" in raw or "阳性" in raw:
        return f"positive({raw})"
    return raw


def _estimate_egfr_ckd_epi(scr_umol: float, age: int, sex: str) -> Optional[float]:
    """CKD-EPI (2021 无种族系数简化式，Scr mg/dL = umol/L / 88.4)，仅供慢性肾病辅助风险参考提示。"""
    if scr_umol <= 0 or age <= 0:
        return None
    scr_mg = scr_umol / 88.4
    if sex == "female":
        kappa, alpha, sex_factor = 0.7, -0.241, 1.012
    else:
        kappa, alpha, sex_factor = 0.9, -0.302, 1.0
    ratio = scr_mg / kappa
    egfr = 142.0 * (min(ratio, 1.0) ** alpha) * (max(ratio, 1.0) ** -1.200) * (0.9938 ** age) * sex_factor
    return round(egfr, 1)


def _extract_blood_pressures(
    text: str,
    enable_schema_aliases: bool = True,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    readings: List[Dict[str, Any]] = []
    for idx, m in enumerate(RE_BP_PAIR.finditer(text), start=1):
        prefix = m.group("prefix") or ""
        sbp = float(m.group("sbp"))
        dbp = float(m.group("dbp"))
        unit = (m.group("unit") or "").lower()
        # 过滤非血压分数（如 1/2、2025/11 或尿蛋白标记）
        if unit == "kpa" or ("kpa" in prefix.lower() and 6.0 <= sbp <= 35.0 and 4.0 <= dbp <= 22.0):
            sbp = round(sbp * 7.5, 1)
            dbp = round(dbp * 7.5, 1)
        if not (60 <= sbp <= 260 and 35 <= dbp <= 160 and sbp > dbp):
            continue
        # 必须带有血压上下文或常见血压数值范围
        arm = ""
        if RE_LEFT_ARM.search(prefix):
            arm = "left"
        elif RE_RIGHT_ARM.search(prefix):
            arm = "right"
        if arm or re.search(r"(血压|bp|收缩压|舒张压|高压|低压|测压|诊室|体检)", prefix, flags=re.IGNORECASE) or (sbp >= 85 and dbp >= 45):
            readings.append({
                "index": idx,
                "arm_side": arm,
                "sbp": sbp,
                "dbp": dbp,
                "label": "左臂" if arm == "left" else ("右臂" if arm == "right" else f"读数#{idx}"),
            })

    # 若未写 slash 格式，尝试单独抽取“收缩压 156、舒张压 98”（含跨机构英文别名）
    if not readings:
        sbp_pats = [r"(?:收缩压|高压|SBP)\s*[:：=]?\s*(\d{2,3}(?:\.\d+)?)"]
        dbp_pats = [r"(?:舒张压|低压|DBP)\s*[:：=]?\s*(\d{2,3}(?:\.\d+)?)"]
        if enable_schema_aliases:
            sbp_pats.append(r"(?:bp_systolic|ap_hi|systolic_bp|sbp_mmhg)\s*[:：=]?\s*(\d{2,3}(?:\.\d+)?)")
            dbp_pats.append(r"(?:bp_diastolic|ap_lo|diastolic_bp|dbp_mmhg)\s*[:：=]?\s*(\d{2,3}(?:\.\d+)?)")
        sbp_only = _extract_first_float(text, sbp_pats, 60, 260)
        dbp_only = _extract_first_float(text, dbp_pats, 35, 160)
        if sbp_only and dbp_only and sbp_only > dbp_only:
            readings.append({"index": 1, "arm_side": "", "sbp": sbp_only, "dbp": dbp_only, "label": "单次血压"})

    left_recs = [r for r in readings if r["arm_side"] == "left"]
    right_recs = [r for r in readings if r["arm_side"] == "right"]
    inter_arm: Dict[str, Any] = {"detected": False, "referral_alert": False}
    adopted: Optional[Dict[str, Any]] = None

    if left_recs and right_recs:
        lr, rr = left_recs[0], right_recs[0]
        sbp_diff = round(abs(lr["sbp"] - rr["sbp"]), 1)
        dbp_diff = round(abs(lr["dbp"] - rr["dbp"]), 1)
        left_ge = (lr["sbp"], lr["dbp"]) >= (rr["sbp"], rr["dbp"])
        adopted = lr if left_ge else rr
        higher_side = "left" if left_ge else "right"
        inter_arm = {
            "detected": True,
            "left_bp": f"{int(lr['sbp'])}/{int(lr['dbp'])}",
            "right_bp": f"{int(rr['sbp'])}/{int(rr['dbp'])}",
            "sbp_diff": sbp_diff,
            "dbp_diff": dbp_diff,
            "higher_side": higher_side,
            "higher_side_zh": "左臂" if higher_side == "left" else "右臂",
            "adopted_bp": f"{int(adopted['sbp'])}/{int(adopted['dbp'])}",
            "adopted_sbp": adopted["sbp"],
            "adopted_dbp": adopted["dbp"],
            "referral_alert": sbp_diff > 20.0,
        }
    elif readings:
        adopted = max(readings, key=lambda r: (r["sbp"], r["dbp"]))
        inter_arm["adopted_bp"] = f"{int(adopted['sbp'])}/{int(adopted['dbp'])}"
        inter_arm["adopted_sbp"] = adopted["sbp"]
        inter_arm["adopted_dbp"] = adopted["dbp"]

    return readings, inter_arm


def _extract_mgdl_metric(
    text: str,
    field_pats: List[str],
    unit_label_pats: List[str],
    divisor: float,
    lo_mgdl: float,
    hi_mgdl: float,
) -> Tuple[Optional[float], Optional[float]]:
    """Extract clinical mg/dL measurement (by field name or explicit mg/dL unit) and convert to mmol/L."""
    for pat in field_pats:
        m = re.search(pat, text, flags=re.IGNORECASE)
        if m:
            try:
                raw_v = float(m.group(1))
                if lo_mgdl <= raw_v <= hi_mgdl:
                    return round(raw_v / divisor, 2), raw_v
            except (ValueError, IndexError):
                continue
    for pat in unit_label_pats:
        m = re.search(pat, text, flags=re.IGNORECASE)
        if m:
            try:
                raw_v = float(m.group(1))
                if lo_mgdl <= raw_v <= hi_mgdl:
                    return round(raw_v / divisor, 2), raw_v
            except (ValueError, IndexError):
                continue
    return None, None


def analyze_chronic_exam_report(
    raw_text: str = "",
    file_path: Optional[str] = None,
    role: str = "patient",
    assess_stage: str = "initial",
    enable_schema_aliases: bool = True,
    enable_mgdl_physics: bool = True,
    enable_lis_concat_aliases: bool = True,
    **_: Any,
) -> Dict[str, Any]:
    """执行泛慢性病体检单/检验报告确定性解析、多系统核验与 WS/T 872 完整性查漏。"""
    t0 = time.perf_counter()
    source_format = "freetext"
    text = raw_text or ""
    file_warning = ""
    if file_path:
        resolved = _resolve_input_file(file_path)
        if resolved is None:
            file_warning = f"未在工作区找到附件 `{file_path}`（图片体检单请先调用 analyze_image 提取文本后再经 --text 传入；表格请先用 download_from_s3 下载至工作区）。"
        else:
            try:
                text, source_format = _load_file_as_text(resolved)
            except Exception as exc:
                file_warning = f"读取体检文件 `{resolved.name}` 失败（{type(exc).__name__}: {str(exc)[:100]}）。"

    clean_text, pii_masked_count = _redact_pii(text)
    norm_text, _ = _flatten_structured_to_text(clean_text)

    if not norm_text.strip():
        return {
            "ok": False,
            "deterministic_engine": "chronic_exam_analyzer.py v1.0",
            "clarification_needed": True,
            "status_message": file_warning or "未收到有效的体检单内容或检验指标数值。",
            "missing_context_questions": [
                "请拍照上传体检单/化验单图片，或直接粘贴血压、血糖、血脂、肌酐、血钾、尿酸等主要指标结果。"
            ],
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 3),
        }

    # 1. 基础人口学与体格指标
    age_val = _extract_first_float(norm_text, [r"(?:年龄|age)\s*[:：=]?\s*(\d{1,3})\s*岁?", r"(\d{1,3})\s*岁"], 1, 120)
    age = int(age_val) if age_val is not None else None
    sex = ""
    if re.search(r"(?:性别\s*[:：=]?\s*女|女性|\bfemale\b|\d{1,3}岁女|(?:^|[\s，,；;：:])女(?=\s*[，,；;]\s*\d{1,3}\s*岁?|$))", norm_text, flags=re.IGNORECASE):
        sex = "female"
    elif re.search(r"(?:性别\s*[:：=]?\s*男|男性|\bmale\b|\d{1,3}岁男|(?:^|[\s，,；;：:])男(?=\s*[，,；;]\s*\d{1,3}\s*岁?|$))", norm_text, flags=re.IGNORECASE):
        sex = "male"

    bp_readings, inter_arm = _extract_blood_pressures(norm_text, enable_schema_aliases=enable_schema_aliases)
    sbp = inter_arm.get("adopted_sbp")
    dbp = inter_arm.get("adopted_dbp")

    _OPT_ALIAS = (
        r"(?:\s*(?:\([^)]{1,18}\)|（[^）]{1,18}）|[A-Za-z][A-Za-z0-9+\-/]{0,11}))?"
        if enable_lis_concat_aliases
        else r"(?:\s*(?:\([^)]{1,18}\)|（[^）]{1,18}）))?"
    )
    hr = _extract_first_float(norm_text, [rf"(?:心率|脉搏|HR){_OPT_ALIAS}\s*[:：=]?\s*(\d{{2,3}})\s*(?:次/分|次|bpm)?"], 30, 220)
    h_pat = rf"(?:身高|height_cm|height){_OPT_ALIAS}\s*[:：=]?\s*(\d{{2,3}}(?:\.\d+)?)\s*(?:cm|厘米)?" if enable_schema_aliases else rf"(?:身高|height){_OPT_ALIAS}\s*[:：=]?\s*(\d{{2,3}}(?:\.\d+)?)\s*(?:cm|厘米)?"
    w_pat = rf"(?:体重|weight_kg|weight){_OPT_ALIAS}\s*[:：=]?\s*(\d{{2,3}}(?:\.\d+)?)\s*(?:kg|公斤)?" if enable_schema_aliases else rf"(?:体重|weight){_OPT_ALIAS}\s*[:：=]?\s*(\d{{2,3}}(?:\.\d+)?)\s*(?:kg|公斤)?"
    height_cm = _extract_first_float(norm_text, [h_pat], 100, 230)
    weight_kg = _extract_first_float(norm_text, [w_pat], 25, 250)
    bmi = _extract_first_float(norm_text, [rf"(?:BMI|体质指数|体重指数){_OPT_ALIAS}\s*[:：=]?\s*(\d{{2}}(?:\.\d+)?)"], 10, 60)
    if bmi is None and height_cm and weight_kg:
        bmi = round(weight_kg / ((height_cm / 100.0) ** 2), 1)
    waist = _extract_first_float(norm_text, [rf"(?:腰围|腹围|waist){_OPT_ALIAS}\s*[:：=]?\s*(\d{{2,3}}(?:\.\d+)?)\s*(?:cm|厘米)?"], 45, 180)
    spo2_pat = (
        rf"(?:血氧(?:饱和|饱合)?度?|氧饱合度|SpO2|O2sat){_OPT_ALIAS}\s*[:：=]?\s*(\d{{2,3}}(?:\.\d+)?)\s*%?"
        if enable_lis_concat_aliases
        else rf"(?:血氧(?:饱和度)?|SpO2){_OPT_ALIAS}\s*[:：=]?\s*(\d{{2,3}}(?:\.\d+)?)\s*%?"
    )
    spo2 = _extract_first_float(norm_text, [spo2_pat], 50, 100)

    # 2. 糖代谢（支持 mg/dL -> mmol/L 确定性物理量纲换算 ÷ 18.0）
    unit_conversions: List[Dict[str, Any]] = []
    fpg: Optional[float] = None
    if enable_mgdl_physics:
        fpg_conv, fpg_raw = _extract_mgdl_metric(
            norm_text,
            [r"(?:blood_sugar_mg_dl|glucose_mg_dl|fpg_mg_dl)\s*[:：=]?\s*(\d{2,3}(?:\.\d+)?)"],
            [r"(?:空腹血糖|血糖|FPG|FBG|GLU|blood_sugar)\s*[:：=]?\s*(\d{2,3}(?:\.\d+)?)\s*mg\s*/?\s*dl"],
            18.0, 15.0, 900.0,
        )
        if fpg_conv is not None:
            fpg = fpg_conv
            unit_conversions.append({
                "metric": "fpg_mmol_l",
                "raw_mg_dl": fpg_raw,
                "converted_mmol_l": fpg_conv,
                "factor": "1/18.0",
            })
    if fpg is None:
        fpg_pat = (
            rf"(?:空腹血糖|葡萄糖|(?<![A-Za-z\u4e00-\u9fff])\*?糖(?=\s*GLU)|FPG|FBG|GLU){_OPT_ALIAS}\s*[:：=]?\s*(\d{{1,2}}(?:\.\d+)?)(?!\s*mg\s*/?\s*dl)"
            if enable_lis_concat_aliases
            else rf"(?:空腹血糖|FPG|FBG|GLU){_OPT_ALIAS}\s*[:：=]?\s*(\d{{1,2}}(?:\.\d+)?)(?!\s*mg\s*/?\s*dl)"
        )
        fpg = _extract_first_float(norm_text, [fpg_pat], 1.0, 45.0)
    pg2h = _extract_first_float(norm_text, [rf"(?:餐后\s*2\s*[h小时]+血糖|2hPG|PBG){_OPT_ALIAS}\s*[:：=]?\s*(\d{{1,2}}(?:\.\d+)?)"], 1.5, 45.0)
    hba1c = _extract_first_float(norm_text, [rf"(?:糖化血红蛋白|HbA1c|A1c){_OPT_ALIAS}\s*[:：=]?\s*(\d{{1,2}}(?:\.\d+)?)\s*%?"], 3.0, 20.0)

    # 3. 脂代谢（支持 mg/dL -> mmol/L 确定性换算：TC/LDL/HDL ÷ 38.67，TG ÷ 88.57）
    tc: Optional[float] = None
    ldl: Optional[float] = None
    tg: Optional[float] = None
    hdl: Optional[float] = None
    if enable_mgdl_physics:
        tc_conv, tc_raw = _extract_mgdl_metric(
            norm_text,
            [r"(?:cholesterol_mg_dl|tc_mg_dl)\s*[:：=]?\s*(\d{2,3}(?:\.\d+)?)"],
            [r"(?:总胆固醇|TC|cholesterol)\s*[:：=]?\s*(\d{2,3}(?:\.\d+)?)\s*mg\s*/?\s*dl"],
            38.67, 50.0, 900.0,
        )
        if tc_conv is not None:
            tc = tc_conv
            unit_conversions.append({"metric": "tc_mmol_l", "raw_mg_dl": tc_raw, "converted_mmol_l": tc_conv, "factor": "1/38.67"})

        ldl_conv, ldl_raw = _extract_mgdl_metric(
            norm_text,
            [r"(?:ldl_mg_dl|ldl_c_mg_dl)\s*[:：=]?\s*(\d{2,3}(?:\.\d+)?)"],
            [r"(?:低密度脂蛋白(?:胆固醇)?|LDL-?C?)\s*[:：=]?\s*(\d{2,3}(?:\.\d+)?)\s*mg\s*/?\s*dl"],
            38.67, 15.0, 600.0,
        )
        if ldl_conv is not None:
            ldl = ldl_conv
            unit_conversions.append({"metric": "ldl_c_mmol_l", "raw_mg_dl": ldl_raw, "converted_mmol_l": ldl_conv, "factor": "1/38.67"})

        tg_conv, tg_raw = _extract_mgdl_metric(
            norm_text,
            [r"(?:tg_mg_dl|triglycerides_mg_dl)\s*[:：=]?\s*(\d{2,4}(?:\.\d+)?)"],
            [r"(?:甘油三酯|三酰甘油|TG)\s*[:：=]?\s*(\d{2,4}(?:\.\d+)?)\s*mg\s*/?\s*dl"],
            88.57, 20.0, 3500.0,
        )
        if tg_conv is not None:
            tg = tg_conv
            unit_conversions.append({"metric": "tg_mmol_l", "raw_mg_dl": tg_raw, "converted_mmol_l": tg_conv, "factor": "1/88.57"})

        hdl_conv, hdl_raw = _extract_mgdl_metric(
            norm_text,
            [r"(?:hdl_mg_dl|hdl_c_mg_dl)\s*[:：=]?\s*(\d{2,3}(?:\.\d+)?)"],
            [r"(?:高密度脂蛋白(?:胆固醇)?|HDL-?C?)\s*[:：=]?\s*(\d{2,3}(?:\.\d+)?)\s*mg\s*/?\s*dl"],
            38.67, 10.0, 200.0,
        )
        if hdl_conv is not None:
            hdl = hdl_conv
            unit_conversions.append({"metric": "hdl_c_mmol_l", "raw_mg_dl": hdl_raw, "converted_mmol_l": hdl_conv, "factor": "1/38.67"})

    if tc is None:
        tc = _extract_first_float(norm_text, [rf"(?:总胆固醇|TC){_OPT_ALIAS}\s*[:：=]?\s*(\d{{1,2}}(?:\.\d+)?)(?!\s*mg\s*/?\s*dl)"], 1.0, 20.0)
    if ldl is None:
        ldl = _extract_first_float(norm_text, [rf"(?:低密度脂蛋白(?:胆固醇)?|LDL-?C?){_OPT_ALIAS}\s*[:：=]?\s*(\d{{1,2}}(?:\.\d+)?)(?!\s*mg\s*/?\s*dl)"], 0.3, 15.0)
    if tg is None:
        tg = _extract_first_float(norm_text, [rf"(?:甘油三酯|三酰甘油|TG){_OPT_ALIAS}\s*[:：=]?\s*(\d{{1,2}}(?:\.\d+)?)(?!\s*mg\s*/?\s*dl)"], 0.2, 40.0)
    if hdl is None:
        hdl = _extract_first_float(norm_text, [rf"(?:高密度脂蛋白(?:胆固醇)?|HDL-?C?){_OPT_ALIAS}\s*[:：=]?\s*(\d{{1,2}}(?:\.\d+)?)(?!\s*mg\s*/?\s*dl)"], 0.2, 5.0)

    # 4. 肾脏与电解质
    k_pat = (
        rf"(?:血钾|血清钾|(?<![A-Za-z\u4e00-\u9fff])\*?钾|K\+?){_OPT_ALIAS}\s*[:：=]?\s*(\d(?:\.\d+)?)"
        if enable_lis_concat_aliases
        else rf"(?:血钾|血清钾|K\+?){_OPT_ALIAS}\s*[:：=]?\s*(\d(?:\.\d+)?)"
    )
    potassium = _extract_first_float(norm_text, [k_pat], 1.5, 9.0)
    scr = _extract_first_float(norm_text, [rf"(?:血?肌酐|Scr|Cr){_OPT_ALIAS}\s*[:：=]?\s*(\d{{2,4}}(?:\.\d+)?)"], 15, 2000)
    egfr = _extract_first_float(norm_text, [rf"(?:eGFR|肾小球滤过率){_OPT_ALIAS}\s*[:：=]?\s*(\d{{1,3}}(?:\.\d+)?)"], 2, 180)
    if egfr is None and scr and age and sex:
        egfr = _estimate_egfr_ckd_epi(scr, age, sex)
    uacr = _extract_first_float(norm_text, [rf"(?:UACR|尿白蛋白[与/]肌酐比值?){_OPT_ALIAS}\s*[:：=]?\s*(\d{{1,4}}(?:\.\d+)?)"], 0, 5000)
    urine_protein = _extract_qualitative(norm_text, rf"(?:尿蛋白|PRO){_OPT_ALIAS}")
    urine_blood = _extract_qualitative(norm_text, rf"(?:尿潜血|尿隐血|血尿|BLD){_OPT_ALIAS}")

    # 5. 尿酸 / 肝功 / 血常规 / 心电图 / 肺功能
    ua = _extract_first_float(norm_text, [rf"(?:血?尿酸|UA){_OPT_ALIAS}\s*[:：=]?\s*(\d{{2,4}}(?:\.\d+)?)"], 50, 1500)
    alt = _extract_first_float(norm_text, [rf"(?:谷丙转氨酶|丙氨酸氨基转移酶|ALT){_OPT_ALIAS}\s*[:：=]?\s*(\d{{1,4}}(?:\.\d+)?)"], 1, 2000)
    hb_pat = (
        rf"(?:血红蛋白|血色素|Hb|HGB){_OPT_ALIAS}\s*[:：=]?\s*(\d{{2,3}}(?:\.\d+)?)"
        if enable_lis_concat_aliases
        else rf"(?:血红蛋白|Hb|HGB){_OPT_ALIAS}\s*[:：=]?\s*(\d{{2,3}}(?:\.\d+)?)"
    )
    hb = _extract_first_float(norm_text, [hb_pat], 30, 240)
    fev1_fvc_raw = _extract_first_float(norm_text, [rf"(?:FEV1\s*/\s*FVC|一秒率){_OPT_ALIAS}\s*[:：=]?\s*(\d+(?:\.\d+)?)\s*%?"], 0.1, 100.0)
    fev1_fvc = round(fev1_fvc_raw / 100.0, 3) if (fev1_fvc_raw is not None and fev1_fvc_raw > 1.0) else fev1_fvc_raw

    ecg_abnormal_hits = re.findall(r"(左心?室高电压|左室肥厚|房颤|ST-?T改变|心肌缺血|早搏|束支阻滞)", norm_text)
    has_ecg_mention = bool(ecg_abnormal_hits or re.search(r"(?<!未查)(?<!未做)(?<!漏检)(?<!缺)(?:心电图|ECG)", norm_text, flags=re.IGNORECASE))
    has_cbc_mention = bool(hb is not None or re.search(r"(?<!未查)(?<!未做)(?<!漏检)(?<!缺)(?:血常规|白细胞|血小板|红细胞)", norm_text))
    has_urine_mention = bool(urine_protein is not None or urine_blood is not None or re.search(r"(?<!未查)(?<!未做)(?<!漏检)(?<!缺)尿常规", norm_text))

    # 5.5 骨骼与风湿免疫扩展标志物轻量抽取
    t_score = _extract_first_float(norm_text, [r"(?:DXA|腰椎|股骨颈|骨密度)?\s*(?:T[- ]?值|T[- ]?score|t_score)\s*[:：=,，]?\s*([-+]?\d+(?:\.\d+)?)"], -7.0, 4.0)
    vit_d_25oh = _extract_first_float(norm_text, [r"(?:25[- ]?\(?OH\)?[- ]?D|25[- ]?羟维生素D|vit_d_25oh)\s*[:：=,，]?\s*(\d+(?:\.\d+)?)"], 1.0, 300.0)
    rf_val = _extract_first_float(norm_text, [r"(?:类风湿因子|(?<![A-Za-z])RF(?![A-Za-z]))\s*[:：=,，]?\s*(\d+(?:\.\d+)?)"], 0.0, 5000.0)
    anti_ccp_val = _extract_first_float(norm_text, [r"(?:抗环瓜氨酸肽抗体|抗[- ]?CCP|anti[_-]?ccp)\s*[:：=,，]?\s*(\d+(?:\.\d+)?)"], 0.0, 5000.0)
    hla_b27_hit = bool(re.search(r"HLA[- ]?B27\s*[:：=,，]?\s*(?:阳性|\+|positive)", norm_text, flags=re.IGNORECASE))

    extracted: Dict[str, Any] = {
        k: v
        for k, v in {
            "age": age,
            "sex": sex or None,
            "bp_adopted_mmhg": inter_arm.get("adopted_bp"),
            "bp_sbp": sbp,
            "bp_dbp": dbp,
            "heart_rate": int(hr) if hr is not None else None,
            "height_cm": height_cm,
            "weight_kg": weight_kg,
            "bmi": bmi,
            "waist_cm": waist,
            "spo2_pct": spo2,
            "fpg_mmol_l": fpg,
            "pg2h_mmol_l": pg2h,
            "hba1c_pct": hba1c,
            "tc_mmol_l": tc,
            "ldl_c_mmol_l": ldl,
            "tg_mmol_l": tg,
            "hdl_c_mmol_l": hdl,
            "potassium_mmol_l": potassium,
            "creatinine_umol_l": scr,
            "egfr_estimated": egfr,
            "uacr_mg_g": uacr,
            "urine_protein": urine_protein,
            "urine_blood": urine_blood,
            "uric_acid_umol_l": ua,
            "alt_u_l": alt,
            "hemoglobin_g_l": hb,
            "fev1_fvc_ratio": fev1_fvc,
            "ecg_findings": ecg_abnormal_hits or ("已检(未见异常标注)" if has_ecg_mention else None),
            "bmd_t_score": t_score,
            "vit_d_25oh": vit_d_25oh,
            "rf_iu_ml": rf_val,
            "anti_ccp_u_ml": anti_ccp_val,
            "hla_b27_positive": True if hla_b27_hit else None,
        }.items()
        if v is not None
    }

    if not extracted:
        return {
            "ok": False,
            "deterministic_engine": "chronic_exam_analyzer.py v1.0",
            "source_format": source_format,
            "pii_masked_count": pii_masked_count,
            "clarification_needed": True,
            "status_message": file_warning or "未从输入中提取到可识别的慢性病体检数值，请补充具体指标或上传清晰报告。",
            "missing_context_questions": [
                "请补充核心指标数值（如：血压、空腹血糖/糖化、总胆固醇/LDL-C/甘油三酯、血肌酐/血钾/尿蛋白、尿酸等）。"
            ],
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 3),
        }

    # 6. 分系统异常判断与泛慢性病谱定位
    domains: List[str] = []
    abnormal: List[Dict[str, Any]] = []
    emergency_alerts: List[Dict[str, Any]] = []
    referral_alerts: List[Dict[str, Any]] = []
    contraindications: List[Dict[str, Any]] = []

    def _add_domain(d: str) -> None:
        if d not in domains:
            domains.append(d)

    # 6.1 血压与双臂压差
    if sbp is not None and dbp is not None:
        if sbp >= 180 or dbp >= 110:
            _add_domain("hypertension")
            abnormal.append({"metric": "血压(较高侧)", "value": f"{int(sbp)}/{int(dbp)} mmHg", "level": "CRISIS", "note": "≥180/110 mmHg 显著升高危象线"})
            emergency_alerts.append({
                "code": "EMERG-BP-CRISIS",
                "title": "血压达到急症警戒线（≥180/110 mmHg）",
                "action": "立即静息复测，如持续 ≥180/110 或伴头痛、胸痛、视物模糊请即刻就医/拨打 120，禁止运动与自行调药。",
                "ref": "《WS/T 872—2025》§8.4.1 a)",
            })
        elif sbp >= 140 or dbp >= 90:
            _add_domain("hypertension")
            abnormal.append({"metric": "血压(较高侧)", "value": f"{int(sbp)}/{int(dbp)} mmHg", "level": "HIGH", "note": "高于诊室参考阈值 140/90 mmHg"})
        elif sbp >= 135 or dbp >= 85:
            _add_domain("hypertension")
            abnormal.append({"metric": "血压", "value": f"{int(sbp)}/{int(dbp)} mmHg", "level": "BORDERLINE", "note": "处于正常高值/高于家庭自测参考线 135/85 mmHg"})

        if inter_arm.get("referral_alert"):
            _add_domain("hypertension")
            abnormal.append({
                "metric": "双上肢收缩压差",
                "value": f"{inter_arm['sbp_diff']} mmHg（左 {inter_arm['left_bp']} vs 右 {inter_arm['right_bp']}）",
                "level": "HIGH",
                "note": ">20 mmHg 阈值，读数应以较高侧为准",
            })
            referral_alerts.append({
                "code": "REF-INTER-ARM-DIFF",
                "title": f"双上肢收缩压差 {inter_arm['sbp_diff']} mmHg（>20 mmHg）",
                "action": f"按《WS/T 872—2025》§8.4.1 h) 宜转诊上级医院排查锁骨下动脉狭窄；后续测量请固定使用较高侧（{inter_arm['higher_side_zh']}）。",
                "ref": "《WS/T 872—2025》§8.4.1 h)",
            })

        if age is not None and age < 30 and (sbp >= 140 or dbp >= 90):
            _add_domain("hypertension")
            referral_alerts.append({
                "code": "REF-AGE-UNDER-30",
                "title": f"发病/初诊年龄 {age} 岁（<30 岁）伴血压升高",
                "action": "按《WS/T 872—2025》§8.4.1 d) 宜转诊至上级医院排查继发性高血压原因，不可直接按单纯原发性高血压常规延后随访。",
                "ref": "《WS/T 872—2025》§8.4.1 d)",
            })

    # 6.2 超重/肥胖/腹型肥胖
    if bmi is not None and bmi >= 24.0:
        _add_domain("obesity_metabolic")
        lvl = "HIGH" if bmi >= 28.0 else "BORDERLINE"
        tag = "肥胖范围（≥28.0）" if bmi >= 28.0 else "超重范围（24.0~27.9）"
        abnormal.append({"metric": "BMI", "value": f"{bmi} kg/m²", "level": lvl, "note": tag})
    waist_limit = 85.0 if sex == "female" else 90.0
    if waist is not None and waist >= waist_limit:
        _add_domain("obesity_metabolic")
        abnormal.append({
            "metric": "腰围",
            "value": f"{waist} cm",
            "level": "HIGH",
            "note": f"超过中国指南腹型肥胖参考线（{'女性<85cm' if sex == 'female' else '男性<90cm'}）",
        })

    # 6.3 糖代谢（糖尿病谱）
    if fpg is not None:
        if fpg < 3.9:
            _add_domain("diabetes_glycemic")
            abnormal.append({"metric": "空腹血糖(FPG)", "value": f"{fpg} mmol/L", "level": "CRISIS", "note": "低于 3.9 mmol/L 低血糖风险"})
            emergency_alerts.append({
                "code": "EMERG-HYPOGLYCEMIA",
                "title": f"检测到低血糖读数（{fpg} mmol/L < 3.9）",
                "action": "若伴心慌、手抖、冷汗或意识模糊，属低血糖急症风险，请立即补充快速升糖食物并尽快就医复核降糖方案。",
                "ref": "基层糖尿病急性并发症安全防线",
            })
        elif fpg >= 16.7:
            _add_domain("diabetes_glycemic")
            abnormal.append({"metric": "空腹血糖(FPG)", "value": f"{fpg} mmol/L", "level": "CRISIS", "note": "≥16.7 mmol/L 急性高血糖危象风险"})
            emergency_alerts.append({
                "code": "EMERG-HYPERGLYCEMIA",
                "title": f"血糖极度升高（{fpg} mmol/L ≥ 16.7）",
                "action": "警惕糖尿病酮症酸中毒或高渗性高血糖状态，如伴恶心呕吐、腹痛、深大呼吸请立即急诊就医。",
                "ref": "基层糖尿病急诊转诊规范",
            })
        elif fpg >= 7.0:
            _add_domain("diabetes_glycemic")
            abnormal.append({"metric": "空腹血糖(FPG)", "value": f"{fpg} mmol/L", "level": "HIGH", "note": "≥7.0 mmol/L 升高"})
        elif fpg >= 6.1:
            _add_domain("diabetes_glycemic")
            abnormal.append({"metric": "空腹血糖(FPG)", "value": f"{fpg} mmol/L", "level": "BORDERLINE", "note": "6.1~6.9 mmol/L 空腹血糖受损区间"})
    if pg2h is not None and pg2h >= 7.8:
        _add_domain("diabetes_glycemic")
        abnormal.append({
            "metric": "餐后2h血糖",
            "value": f"{pg2h} mmol/L",
            "level": "HIGH" if pg2h >= 11.1 else "BORDERLINE",
            "note": "≥11.1 mmol/L 显著升高" if pg2h >= 11.1 else "7.8~11.0 mmol/L 糖耐量受损区间",
        })
    if hba1c is not None and hba1c >= 6.5:
        _add_domain("diabetes_glycemic")
        abnormal.append({
            "metric": "糖化血红蛋白(HbA1c)",
            "value": f"{hba1c}%",
            "level": "HIGH",
            "note": "≥9.0% 提示近2~3月血糖控制显著失衡" if hba1c >= 9.0 else "≥6.5% 升高，建议医师结合血糖评估",
        })

    # 6.4 脂代谢
    if tc is not None and tc >= 5.2:
        _add_domain("dyslipidemia")
        abnormal.append({"metric": "总胆固醇(TC)", "value": f"{tc} mmol/L", "level": "HIGH" if tc >= 6.2 else "BORDERLINE", "note": "≥6.2 升高 / 5.2~6.1 边缘升高"})
    if ldl is not None and ldl >= 2.6:
        has_high_risk_comorbid = ("diabetes_glycemic" in domains) or (scr is not None and scr > 106) or (egfr is not None and egfr < 60)
        if ldl >= 4.1:
            _add_domain("dyslipidemia")
            abnormal.append({"metric": "LDL-C", "value": f"{ldl} mmol/L", "level": "HIGH", "note": "≥4.1 mmol/L 显著升高"})
        elif ldl >= 3.4:
            _add_domain("dyslipidemia")
            abnormal.append({"metric": "LDL-C", "value": f"{ldl} mmol/L", "level": "BORDERLINE", "note": "≥3.4 mmol/L 边缘升高（合并高血压/糖肾时目标常更严格）"})
        elif has_high_risk_comorbid:
            _add_domain("dyslipidemia")
            abnormal.append({"metric": "LDL-C", "value": f"{ldl} mmol/L", "level": "BORDERLINE", "note": "合并血糖或肾功异常时，LDL-C 需由医生核定 <2.6 或 <1.8 个体目标"})
    if tg is not None and tg >= 1.7:
        _add_domain("dyslipidemia")
        if tg >= 5.6:
            abnormal.append({"metric": "甘油三酯(TG)", "value": f"{tg} mmol/L", "level": "HIGH", "note": "≥5.6 mmol/L 重度高甘油三酯血症"})
            referral_alerts.append({
                "code": "REF-SEVERE-TG-PANCREATITIS",
                "title": f"甘油三酯重度升高（{tg} mmol/L ≥ 5.6）",
                "action": "重度高甘油三酯血症存在急性胰腺炎风险，建议尽快专科就诊评估；即刻严格限脂与戒酒。",
                "ref": "血脂异常分层与急性胰腺炎防线",
            })
            contraindications.append({
                "code": "CONTRA-TG-SEVERE-FAT-ALCOHOL",
                "title": "重度高甘油三酯期间严禁饮酒及高脂餐",
                "detail": "TG ≥ 5.6 mmol/L 时，饮酒与高脂饮食极易诱发急性胰腺炎，需优先严格低脂饮食、完全戒酒并尽快就医。",
            })
        else:
            abnormal.append({"metric": "甘油三酯(TG)", "value": f"{tg} mmol/L", "level": "HIGH" if tg >= 2.3 else "BORDERLINE", "note": "≥2.3 升高 / 1.7~2.2 边缘升高"})
    if hdl is not None and hdl < 1.0:
        _add_domain("dyslipidemia")
        abnormal.append({"metric": "HDL-C", "value": f"{hdl} mmol/L", "level": "BORDERLINE", "note": "<1.0 mmol/L 偏低"})

    # 6.5 肾功、尿液与电解质（CKD 与继发筛查）
    renal_impaired = False
    if potassium is not None:
        if potassium < 2.8 or potassium >= 6.0:
            _add_domain("ckd_renal")
            abnormal.append({"metric": "血钾(K+)", "value": f"{potassium} mmol/L", "level": "CRISIS", "note": "危急电解质异常（<2.8 或 ≥6.0 mmol/L）"})
            emergency_alerts.append({
                "code": "EMERG-POTASSIUM-CRISIS",
                "title": f"血钾危急异常（{potassium} mmol/L）",
                "action": "存在严重心律失常风险，请立即复查急诊电解质与心电图并由医师紧急处理。",
                "ref": "电解质危急值安全规范",
            })
        elif potassium < 3.5:
            _add_domain("ckd_renal")
            abnormal.append({"metric": "血钾(K+)", "value": f"{potassium} mmol/L", "level": "HIGH", "note": "<3.5 mmol/L 低血钾"})
            referral_alerts.append({
                "code": "REF-LOW-POTASSIUM",
                "title": f"合并低血钾（{potassium} mmol/L < 3.5）",
                "action": "按《WS/T 872—2025》§8.4.1 f)，非利尿剂或小剂量利尿剂引起低血钾宜转诊上级医院排查原发性醛固酮增多症等继发性原因。",
                "ref": "《WS/T 872—2025》§8.4.1 f)",
            })
        elif potassium > 5.0:
            _add_domain("ckd_renal")
            renal_impaired = True
            abnormal.append({"metric": "血钾(K+)", "value": f"{potassium} mmol/L", "level": "HIGH", "note": ">5.0 mmol/L 偏高/高血钾风险"})
            referral_alerts.append({
                "code": "REF-HIGH-POTASSIUM",
                "title": f"血钾升高（{potassium} mmol/L > 5.0）",
                "action": "需由医生排查肾功能及 ACEI/ARB/螺内酯等药物对血钾的影响。",
                "ref": "《中国高血压防治指南（2024修订）》P22",
            })

    scr_upper = 97.0 if sex == "female" else 106.0
    if scr is not None and scr > scr_upper:
        _add_domain("ckd_renal")
        renal_impaired = True
        abnormal.append({"metric": "血肌酐(Scr)", "value": f"{scr} μmol/L", "level": "HIGH", "note": f"高于参考上限（{int(scr_upper)} μmol/L），提示肾功能受损风险"})
    if egfr is not None and egfr < 60.0:
        _add_domain("ckd_renal")
        renal_impaired = True
        abnormal.append({"metric": "估算 eGFR", "value": f"{egfr} mL/min/1.73m²", "level": "HIGH", "note": "<60 提示慢性肾脏病(CKD) G3+ 风险"})
        referral_alerts.append({
            "code": "REF-CKD-EGFR-LT60",
            "title": f"估算肾小球滤过率偏低（eGFR ≈ {egfr} < 60）",
            "action": "按《WS/T 872—2025》§8.4.1 b) 怀疑肾脏并发症/CKD 宜转诊上级或肾内科评估，严禁随意使用肾毒性药物。",
            "ref": "《WS/T 872—2025》§8.4.1 b)",
        })
    if urine_protein and urine_protein != "negative":
        _add_domain("ckd_renal")
        renal_impaired = True
        abnormal.append({"metric": "尿蛋白", "value": urine_protein, "level": "HIGH", "note": "阳性提示蛋白尿/早期肾损害风险"})
        referral_alerts.append({
            "code": "REF-PROTEINURIA",
            "title": f"检出尿蛋白阳性（{urine_protein}）",
            "action": "按《WS/T 872—2025》§8.4.1 e) 伴蛋白尿或血尿宜转诊至上级医疗卫生机构进一步评估。",
            "ref": "《WS/T 872—2025》§8.4.1 e)",
        })
    if urine_blood and urine_blood != "negative":
        _add_domain("ckd_renal")
        abnormal.append({"metric": "尿潜血/血尿", "value": urine_blood, "level": "HIGH", "note": "阳性需复核尿红细胞镜检"})
        referral_alerts.append({
            "code": "REF-HEMATURIA",
            "title": f"检出尿潜血/血尿线索（{urine_blood}）",
            "action": "按《WS/T 872—2025》§8.4.1 e) 宜进一步检查排除肾脏及泌尿系病变。",
            "ref": "《WS/T 872—2025》§8.4.1 e)",
        })
    if uacr is not None and uacr >= 30.0:
        _add_domain("ckd_renal")
        renal_impaired = True
        abnormal.append({"metric": "UACR", "value": f"{uacr} mg/g", "level": "HIGH", "note": "≥30 mg/g 提示微量/显性白蛋白尿"})

    # 交叉禁忌 1：肾功能异常/蛋白尿/高血钾 严禁盲目推荐“低钠富钾盐 / 大量高钾食物”（即使同时存在血钾轻度偏低，也须先经医师评估而非居民自行高钾代盐！）
    if renal_impaired or (potassium is not None and potassium > 5.0):
        contraindications.append({
            "code": "CONTRA-RENAL-HIGH-K-SALT",
            "title": "肾功能异常/蛋白尿/血钾偏高状态：暂勿自行选用低钠富钾盐或盲目补钾",
            "detail": (
                "虽然普通限盐鼓励减钠增钾，但合并血肌酐升高、eGFR<60、蛋白尿或高血钾风险时，"
                "盲目使用含钾代用盐或大量高钾饮食可能诱发高钾血症；须先经医生核实 eGFR 与在服药物后再定。"
            ),
        })

    # 6.6 高尿酸 / 肝功 / 心电图 / 慢阻肺
    ua_limit = 360.0 if sex == "female" else 420.0
    if ua is not None and ua > ua_limit:
        _add_domain("hyperuricemia")
        abnormal.append({"metric": "血尿酸(UA)", "value": f"{ua} μmol/L", "level": "HIGH", "note": f"高于参考上限（{int(ua_limit)} μmol/L）"})
        contraindications.append({
            "code": "CONTRA-HYPERURICEMIA-PURINE",
            "title": "高尿酸合并管理提示：严控啤酒/高果糖饮料/浓汤，复诊时提醒医生评估降压用药",
            "detail": "高尿酸患者应严格戒酒（尤其啤酒/白酒）、减少高嘌呤浓汤与果糖饮料；就诊时请告知医生血尿酸升高情况，便于医师统筹评估利尿剂等药物影响。",
        })
    if alt is not None and alt > 40.0:
        abnormal.append({"metric": "谷丙转氨酶(ALT)", "value": f"{alt} U/L", "level": "BORDERLINE" if alt < 120 else "HIGH", "note": ">40 U/L 肝酶轻中度升高，降脂/慢病用药前需医生评估"})
    if ecg_abnormal_hits:
        _add_domain("hypertension")
        abnormal.append({"metric": "心电图(ECG)", "value": "、".join(ecg_abnormal_hits), "level": "HIGH", "note": "提示潜在靶器官(心脏)受累线索，宜结合超声心动图由医生评估"})
        referral_alerts.append({
            "code": "REF-ECG-TARGET-ORGAN",
            "title": f"心电图异常线索（{'、'.join(ecg_abnormal_hits)}）",
            "action": "按《WS/T 872—2025》§8.4.1 b) 怀疑心脑肾靶器官损害宜上级医院进一步评估。",
            "ref": "《WS/T 872—2025》§8.4.1 b)",
        })

    if spo2 is not None and spo2 < 90.0:
        _add_domain("copd_respiratory")
        abnormal.append({"metric": "血氧饱和度(SpO2)", "value": f"{spo2}%", "level": "CRISIS", "note": "<90% 低氧血症风险"})
        emergency_alerts.append({
            "code": "EMERG-HYPOXIA-SPO2",
            "title": f"血氧饱和度偏低（{spo2}% < 90%）",
            "action": "存在急性呼吸衰竭/低氧风险，如伴呼吸困难加重请立即就医或急诊吸氧评估。",
            "ref": "慢阻肺急性加重安全防线",
        })
    if fev1_fvc is not None and fev1_fvc < 0.70:
        _add_domain("copd_respiratory")
        abnormal.append({"metric": "肺功能(FEV1/FVC)", "value": f"{fev1_fvc}", "level": "HIGH", "note": "<0.70 提示持续气流受限线索（慢阻肺筛查重点指标）"})
    elif re.search(r"(?:慢阻肺|COPD|长期吸烟|慢性咳嗽|咳痰|气短)", norm_text):
        _add_domain("copd_respiratory")

    if t_score is not None or vit_d_25oh is not None:
        _add_domain("osteoporosis_bone")
        if t_score is not None and t_score <= -2.5:
            abnormal.append({"metric": "DXA骨密度T值", "value": f"{t_score} SD", "level": "HIGH", "note": "≤-2.5 SD 提示骨质疏松范围（建议协同运行 msk_bone_rheum_analyzer）"})
        elif t_score is not None and t_score < -1.0:
            abnormal.append({"metric": "DXA骨密度T值", "value": f"{t_score} SD", "level": "BORDERLINE", "note": "-2.5 < T值 < -1.0 SD 提示骨量低下"})
        if vit_d_25oh is not None and vit_d_25oh < 30.0:
            abnormal.append({"metric": "25-羟维生素D", "value": f"{vit_d_25oh}", "level": "HIGH" if vit_d_25oh < 20.0 else "BORDERLINE", "note": "<20 ng/mL 缺乏；老年/骨松高危目标 ≥30 ng/mL"})
    if rf_val is not None or anti_ccp_val is not None:
        _add_domain("rheumatoid_arthritis")
        if rf_val is not None and rf_val > 20.0:
            abnormal.append({"metric": "类风湿因子(RF)", "value": f"{rf_val} IU/mL", "level": "HIGH", "note": "升高，建议结合 Anti-CCP/ESR/DAS28 评估"})
        if anti_ccp_val is not None and anti_ccp_val > 20.0:
            abnormal.append({"metric": "抗CCP抗体", "value": f"{anti_ccp_val} U/mL", "level": "HIGH", "note": "升高，提示风湿免疫专科进一步核查"})
    if hla_b27_hit:
        _add_domain("ankylosing_spondylitis")
        abnormal.append({"metric": "HLA-B27", "value": "阳性(+)", "level": "HIGH", "note": "阳性提示脊柱关节炎筛查线索，建议结合炎性腰背痛评估"})

    if (sbp is not None and sbp >= 180) or (dbp is not None and dbp >= 110) or emergency_alerts:
        contraindications.append({
            "code": "CONTRA-EXERCISE-ACUTE",
            "title": "危急/未控高危状态下暂缓中高强度运动",
            "detail": "存在血压 ≥180/110、低血糖/高血糖危象、危急血钾或低氧时，严禁开展跑步/抗阻训练，须先临床稳态后由医生评估。",
        })

    # 7. 医生端《WS/T 872—2025》表 1 评估完备度核查（15 项首诊 / 13 项年度 / 6 项常规随访）
    stage = (assess_stage or "initial").strip().lower()
    table1_items = [
        ("症状记录", bool(re.search(r"(?:症状|头痛|头晕|胸闷|心悸|无症状|乏力|咳嗽|气短|多饮|多尿)", norm_text))),
        ("病史记录", bool(re.search(r"(?:病史|确诊|初诊|服药|降压药|降糖药|吸烟|家族史|既往)", norm_text))),
        ("新发并发症/合并症", bool(re.search(r"(?:并发症|合并|冠心病|脑卒中|糖尿病|肾病|慢阻肺|无合并症)", norm_text))),
        ("血压", sbp is not None and dbp is not None),
        ("心率", hr is not None),
        ("身高", height_cm is not None),
        ("体重", weight_kg is not None),
        ("BMI", bmi is not None),
        ("腰围", waist is not None),
        ("血常规", has_cbc_mention),
        ("尿常规/尿蛋白", has_urine_mention),
        ("血钾", potassium is not None),
        ("血肌酐", scr is not None),
        ("血尿酸", ua is not None),
        ("谷丙转氨酶(ALT)", alt is not None),
        ("血糖(FPG/HbA1c)", fpg is not None or hba1c is not None or pg2h is not None),
        ("血脂四项", any(x is not None for x in (tc, ldl, tg, hdl))),
        ("心电图", has_ecg_mention),
    ]
    stage_required_names = {
        "followup": {"症状记录", "新发并发症/合并症", "血压", "心率", "体重", "BMI"},
        "annual": {
            "症状记录", "新发并发症/合并症", "血压", "心率", "体重", "BMI", "腰围",
            "血常规", "尿常规/尿蛋白", "血钾", "血肌酐", "血尿酸", "谷丙转氨酶(ALT)", "血糖(FPG/HbA1c)", "血脂四项", "心电图",
        },
        "initial": {name for name, _ in table1_items},
    }.get(stage, {name for name, _ in table1_items})

    present_items = [name for name, ok in table1_items if name in stage_required_names and ok]
    missing_items = [name for name, ok in table1_items if name in stage_required_names and not ok]
    # 泛慢性病延伸必查缺口提醒
    extended_missing: List[str] = []
    if "diabetes_glycemic" in domains:
        if hba1c is None:
            extended_missing.append("糖化血红蛋白(HbA1c)")
        if uacr is None and urine_protein is None:
            extended_missing.append("尿蛋白/UACR(糖尿病肾病筛查)")
    if "copd_respiratory" in domains and fev1_fvc is None:
        extended_missing.append("肺功能检查(FEV1/FVC)")

    # 8. 推荐随访时间窗口（严格防“未达标误判3个月”）
    bp_uncontrolled = bool(sbp is not None and dbp is not None and (sbp >= 140 or dbp >= 90))
    gly_uncontrolled = bool((fpg is not None and fpg >= 7.0) or (hba1c is not None and hba1c >= 7.0))
    if emergency_alerts:
        followup_window = "立即急诊/当日面诊处理，不可延后常规随访"
    elif referral_alerts:
        followup_window = "建议尽快转诊至上级医疗卫生机构专科核查（转诊期间 2~4 周内密切监测）"
    elif bp_uncontrolled or gly_uncontrolled:
        followup_window = "血压或血糖未达标：按《WS/T 872—2025》§8.3.2.2 应每 2~4 周（至少每 1 个月）随访 1 次，不可直接按 3 个月间隔"
    else:
        followup_window = "各项控制平稳达标时可每 3 个月常规随访 1 次，每年 1 次全面年度评估"

    role_norm = (role or "patient").strip().lower()
    if not domains:
        domains.append("general_chronic_prevention")

    out_payload: Dict[str, Any] = {
        "ok": True,
        "deterministic_engine": "chronic_exam_analyzer.py v1.0",
        "source_format": source_format,
        "role": role_norm,
        "pii_masked_count": pii_masked_count,
        "chronic_domains_detected": domains,
        "extracted_metrics": extracted,
        "inter_arm_check": inter_arm,
        "abnormal_findings": abnormal,
        "triage_and_referral_alerts": {
            "has_emergency": len(emergency_alerts) > 0,
            "has_referral_indication": len(referral_alerts) > 0,
            "emergency_alerts": emergency_alerts,
            "referral_alerts": referral_alerts,
            "recommended_followup_window": followup_window,
        },
        "cross_condition_contraindications": contraindications,
        "doctor_assessment_completeness": {
            "stage": stage,
            "required_count": len(stage_required_names),
            "present_count": len(present_items),
            "completeness_ratio": round(len(present_items) / max(1, len(stage_required_names)), 3),
            "present_items": present_items,
            "missing_items": missing_items,
            "extended_chronic_missing": extended_missing,
        },
        "disclaimer": "本输出为确定性体检指标整理、异常分层与指南规范查漏辅助，不替代执业医师临床诊断或处方开具。",
        "elapsed_ms": round((time.perf_counter() - t0) * 1000, 3),
    }
    if unit_conversions:
        out_payload["unit_conversions"] = unit_conversions
    return out_payload


def main() -> None:
    parser = argparse.ArgumentParser(description="泛慢性病体检单/检验报告确定性解析与规范查漏工具")
    parser.add_argument("--file", type=str, default="", help="本地/沙箱 CSV/Excel/JSON/TXT 体检单文件路径")
    parser.add_argument("--text", type=str, default="", help="直接输入或由 analyze_image 提取出的体检单文本")
    parser.add_argument("--json", dest="json_str", type=str, default="", help="结构化体检指标 JSON 字符串")
    parser.add_argument("--role", type=str, default="patient", help="输出视角（patient/doctor/nurse）")
    parser.add_argument("--assess-stage", type=str, default="initial", help="评估阶段（initial/followup/annual）")
    args, extra = parser.parse_known_args()

    raw_text = args.json_str or args.text
    extra_clean = [tok for tok in extra if not tok.startswith("-")]
    if extra_clean:
        raw_text = (raw_text + " " + " ".join(extra_clean)).strip()

    res = analyze_chronic_exam_report(
        raw_text=raw_text,
        file_path=args.file or None,
        role=args.role,
        assess_stage=args.assess_stage,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
