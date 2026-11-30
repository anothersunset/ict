# -*- coding: utf-8 -*-
"""
确定性血压记录解析与质控脚本（bp_record_analyzer.py）。

借鉴 Claude Code / Codex Skills“确定性计算下沉脚本，拒绝 LLM 算术幻觉”原则，
同时严格恪守医疗安全边界：只做数据整理、单位校验、异常标记与描述性统计，绝不做临床诊断。

支持输入：
  1. CSV 文本或 CSV 文件路径（兼容表头别名：date/日期, time/时间, systolic_mmHg/收缩压/高压,
     diastolic_mmHg/舒张压/低压, heart_rate/心率, scenario/场景, note/备注）
  2. 中文/混合自然语言自由文本（如“周一早 145/92，周二晚 138/88，第3天 150/95 心率78”）

CLI 运行示例：
  python3 bp_record_analyzer.py --file assets/synthetic/synthetic_bp_record.csv
  python3 bp_record_analyzer.py --text "周一 145/92，周二 138/88，周三 192/115"
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import statistics
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


def _resolve_input_file(csv_path: str) -> Optional[Path]:
    """兼容 Nexent 沙箱目录拓扑：依次探测原路径、CWD(outputs/)、$NEXENT_WORKSPACE/inputs/、$NEXENT_WORKSPACE/。"""
    raw = (csv_path or "").strip().strip("\"'")
    if not raw:
        return None
    p = Path(raw)
    if p.is_file():
        return p

    fname = p.name
    candidates: List[Path] = [Path.cwd() / raw, Path.cwd() / fname]
    ws = os.environ.get("NEXENT_WORKSPACE", "").strip()
    out_dir = os.environ.get("NEXENT_OUTPUT_DIR", "").strip()
    for base_s in (ws, out_dir):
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

    # 最后在 $NEXENT_WORKSPACE/inputs 下按文件名浅扫匹配
    if ws:
        inp_dir = Path(ws) / "inputs"
        if inp_dir.is_dir():
            for hit in inp_dir.rglob(fname):
                if hit.is_file():
                    return hit
    return None


def _read_table_file_as_text(path: Path) -> Tuple[str, str]:
    """读取 CSV（支持 UTF-8-SIG / UTF-8 / GB18030 / UTF-16）或 Excel（.xlsx/.xls）为标准 CSV 文本。"""
    suffix = path.suffix.lower()
    if suffix in (".xlsx", ".xlsm", ".xls"):
        rows: List[List[str]] = []
        if suffix in (".xlsx", ".xlsm"):
            import openpyxl  # Nexent 沙箱已内置

            wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
            ws = wb.active
            for row in ws.iter_rows(values_only=True):
                if any(v is not None and str(v).strip() for v in row):
                    rows.append(["" if v is None else str(v) for v in row])
            wb.close()
        else:
            import pandas as pd  # Nexent 沙箱已内置

            df = pd.read_excel(str(path))
            rows.append([str(c) for c in df.columns])
            for _, r in df.iterrows():
                rows.append(["" if pd.isna(v) else str(v) for v in r.tolist()])
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerows(rows)
        return buf.getvalue(), "excel_file"

    raw_bytes = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "gb18030", "gbk", "utf-16"):
        try:
            return raw_bytes.decode(enc), "csv_file"
        except UnicodeDecodeError:
            continue
    return raw_bytes.decode("utf-8", errors="replace"), "csv_file"


HEADER_ALIASES = {
    "date": {"date", "日期", "测量日期", "天", "day"},
    "time": {"time", "时间", "时段", "测量时间"},
    "sbp": {"systolic_mmhg", "systolic", "sbp", "收缩压", "高压", "收缩压(mmhg)"},
    "dbp": {"diastolic_mmhg", "diastolic", "dbp", "舒张压", "低压", "舒张压(mmhg)"},
    "hr": {"heart_rate", "hr", "pulse", "心率", "脉搏"},
    "scenario": {"scenario", "场景", "测量场景", "类型"},
    "note": {"note", "notes", "备注", "说明", "症状"},
}

RE_SLASH_BP = re.compile(
    r"(?P<label>(?:\d{4}[-/年]\d{1,2}[-/月]\d{1,2}日?|第\s*[0-9一二三四五六七八九十两]+\s*天|周[一二三四五六七日天]|星期[一二三四五六日天]|今[天日]|昨[天日])?\s*(?:早[上晨起]?|晚[上间睡前]?|中?午|上午|下午|\d{1,2}:\d{2})?)"
    r"[^\d]{0,8}?"
    r"(?P<sbp>\d{1,3}(?:\.\d+)?)\s*[/／]\s*(?P<dbp>\d{1,3}(?:\.\d+)?)"
    r"(?:\s*(?P<unit>kpa|mmhg))?"
    r"(?:[^\n，。；,;]{0,20}?(?:心率|脉搏|hr)\s*[:：=]?\s*(?P<hr>\d{2,3}))?",
    flags=re.IGNORECASE,
)


def _match_col(headers: List[str], field: str) -> Optional[str]:
    aliases = HEADER_ALIASES[field]
    for h in headers:
        norm = re.sub(r"\s+", "", (h or "").strip().lower())
        if norm in aliases:
            return h
    return None


def _parse_float(val: Any) -> Optional[float]:
    if val is None:
        return None
    s = str(val).strip()
    if not s:
        return None
    m = re.search(r"-?\d+(?:\.\d+)?", s)
    return float(m.group(0)) if m else None


def _detect_period(time_str: str, label_str: str = "") -> str:
    combined = f"{time_str} {label_str}"
    if any(k in combined for k in ("早", "晨", "上午")):
        return "morning"
    if any(k in combined for k in ("晚", "睡前", "夜")):
        return "evening"
    m = re.search(r"(\d{1,2}):(\d{2})", combined)
    if m:
        hh = int(m.group(1))
        if 4 <= hh < 12:
            return "morning"
        if hh >= 17 or hh < 4:
            return "evening"
    return "unknown"


def _parse_csv_records(raw_text: str) -> Tuple[List[Dict[str, Any]], List[str]]:
    reader = csv.DictReader(io.StringIO(raw_text.strip()))
    headers = reader.fieldnames or []
    col_sbp = _match_col(headers, "sbp")
    col_dbp = _match_col(headers, "dbp")
    if not col_sbp or not col_dbp:
        return [], []

    col_date = _match_col(headers, "date")
    col_time = _match_col(headers, "time")
    col_hr = _match_col(headers, "hr")
    col_sc = _match_col(headers, "scenario")
    col_note = _match_col(headers, "note")

    records: List[Dict[str, Any]] = []
    notes: List[str] = []
    for idx, row in enumerate(reader, start=1):
        sbp = _parse_float(row.get(col_sbp))
        dbp = _parse_float(row.get(col_dbp))
        hr = _parse_float(row.get(col_hr)) if col_hr else None
        date_v = (row.get(col_date) or "").strip() if col_date else ""
        time_v = (row.get(col_time) or "").strip() if col_time else ""
        note_v = (row.get(col_note) or "").strip() if col_note else ""
        sc_v = (row.get(col_sc) or "").strip() if col_sc else ""
        if sbp is None and dbp is None:
            notes.append(f"第 {idx} 行缺少收缩压与舒张压读数")
            continue
        records.append({
            "row_index": idx,
            "date": date_v,
            "time": time_v,
            "period": _detect_period(time_v, note_v),
            "sbp": sbp,
            "dbp": dbp,
            "heart_rate": int(hr) if hr is not None else None,
            "scenario": sc_v or "家庭",
            "note": note_v,
            "unit_hint": "kpa" if ("kpa" in col_sbp.lower()) else "mmhg",
        })
    return records, notes


def _parse_freetext_records(raw_text: str) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    global_kpa = "kpa" in raw_text.lower()
    for idx, m in enumerate(RE_SLASH_BP.finditer(raw_text), start=1):
        label = re.sub(r"\s+", "", m.group("label") or "")
        sbp = float(m.group("sbp"))
        dbp = float(m.group("dbp"))
        unit = (m.group("unit") or ("kpa" if global_kpa and sbp < 40 else "mmhg")).lower()
        hr_s = m.group("hr")
        records.append({
            "row_index": idx,
            "date": label or f"记录#{idx}",
            "time": "",
            "period": _detect_period("", label),
            "sbp": sbp,
            "dbp": dbp,
            "heart_rate": int(hr_s) if hr_s else None,
            "scenario": "家庭",
            "note": "",
            "unit_hint": unit,
        })
    return records


def analyze_bp_records(
    raw_text: str = "",
    csv_path: Optional[str] = None,
    target_sbp: float = 135.0,
    target_dbp: float = 85.0,
) -> Dict[str, Any]:
    """
    执行确定性血压记录解析、数据质控与描述性统计。
    绝不修改/删除原始异常值，仅标记 suspicious；若触发 ≥180/110 急症红线，立即置 crisis_alert=True。
    """
    t0 = time.perf_counter()
    source_format = "freetext"
    text = raw_text or ""
    file_warning = ""
    if csv_path:
        resolved = _resolve_input_file(csv_path)
        if resolved is None:
            file_warning = f"未在沙箱工作区或 inputs 目录找到文件 `{csv_path}`（若文件在对话附件中，可先调用 analyze_text_file 读取内容再经 --text 传入）"
        else:
            try:
                text, source_format = _read_table_file_as_text(resolved)
            except Exception as exc:
                file_warning = f"读取表格文件 `{resolved.name}` 失败（{type(exc).__name__}: {str(exc)[:120]}），请确认 CSV/Excel 格式或直接粘贴文本读数"

    records: List[Dict[str, Any]] = []
    quality_issues: List[str] = []

    if "," in text and ("\n" in text or "\r" in text):
        csv_recs, csv_notes = _parse_csv_records(text)
        if csv_recs:
            records = csv_recs
            quality_issues.extend(csv_notes)
            if source_format == "freetext":
                source_format = "csv_text"

    if not records:
        records = _parse_freetext_records(text)

    if not records:
        # 注意：严禁在此返回顶级 "error" 键！
        # Nexent RunSkillScriptTool (run_skill_script_tool.py:275) 会把任意非空 result_data["error"]
        # 视为沙箱脚本崩溃并抛出 SkillScriptExecutionError！业务级未命中必须用 status_message 表达。
        msg = file_warning or "未识别到有效血压读数（示例格式：145/92 或标准 CSV/Excel 表）"
        return {
            "ok": False,
            "source_format": source_format,
            "n_records": 0,
            "status_message": msg,
            "clarification_needed": True,
            "missing_context_questions": [
                "请粘贴至少 3~7 天家庭血压读数（例如：周一早 145/92，周一晚 140/88），或直接拖拽上传 CSV/Excel 表格。"
            ],
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 3),
        }

    valid_records: List[Dict[str, Any]] = []
    suspicious_records: List[Dict[str, Any]] = []
    crisis_records: List[Dict[str, Any]] = []
    unit_warnings: List[str] = []

    missing_hr_count = 0
    missing_date_count = 0
    missing_period_count = 0

    for rec in records:
        sbp = rec["sbp"]
        dbp = rec["dbp"]
        if rec["heart_rate"] is None:
            missing_hr_count += 1
        if not rec["date"] or rec["date"].startswith("记录#"):
            missing_date_count += 1
        if rec["period"] == "unknown":
            missing_period_count += 1

        # 检测 kPa 误用（典型血压 kPa 范围约 8~30 / 5~18）
        if (sbp is not None and dbp is not None) and (
            rec["unit_hint"] == "kpa" or (6.0 <= sbp <= 35.0 and 4.0 <= dbp <= 22.0)
        ):
            conv_sbp = round(sbp * 7.5, 1)
            conv_dbp = round(dbp * 7.5, 1)
            unit_warnings.append(
                f"第 {rec['row_index']} 条（{rec['date']}）读数 {sbp}/{dbp} 疑似 kPa 单位（折合约 {conv_sbp}/{conv_dbp} mmHg），已标记待核实而非自动覆盖原值。"
            )
            suspicious_records.append({
                **rec,
                "flag": "UNIT_KPA_SUSPECT",
                "reason": f"疑似 kPa 单位（折合约 {conv_sbp}/{conv_dbp} mmHg）",
            })
            continue

        # 生理极值或高低压倒挂核验（只标记 suspicious，不篡改）
        if sbp is None or dbp is None or sbp < 60 or sbp > 260 or dbp < 35 or dbp > 160 or sbp <= dbp:
            suspicious_records.append({
                **rec,
                "flag": "PHYSIOLOGICAL_OUTLIER",
                "reason": f"读数 {sbp}/{dbp} 超出常规生理范围或收缩压≤舒张压，请核对录入是否正确",
            })
            continue

        valid_records.append(rec)

        # 急症/危象红线检测（WS/T 872 与 2025 基层指南：≥180/110 mmHg）
        if sbp >= 180 or dbp >= 110:
            crisis_records.append({
                **rec,
                "flag": "CRISIS_THRESHOLD_GE_180_110",
                "reason": "达到收缩压 ≥180 mmHg 和/或舒张压 ≥110 mmHg 急症警戒阈值",
            })

    if unit_warnings:
        quality_issues.extend(unit_warnings)
    if missing_hr_count > 0:
        quality_issues.append(f"共 {missing_hr_count}/{len(records)} 条记录缺少心率字段。")
    if missing_date_count > 0:
        quality_issues.append(f"共 {missing_date_count}/{len(records)} 条记录缺少明确测量日期。")
    if missing_period_count > 0:
        quality_issues.append(f"共 {missing_period_count}/{len(records)} 条记录未区分早/晚测量时段。")

    # 检测早晚频次宣称 vs 实际记录数一致性
    if "早晚各一次" in text and len(records) == 14 and "两周" in text:
        quality_issues.append("文本描述“两周早晚各一次”预期 28 条读数，实际解析 14 条，疑似缺漏一半时段记录。")

    def _summarize(sub: List[Dict[str, Any]]) -> Dict[str, Any]:
        if not sub:
            return {"count": 0}
        sbps = [r["sbp"] for r in sub]
        dbps = [r["dbp"] for r in sub]
        hrs = [r["heart_rate"] for r in sub if r["heart_rate"] is not None]
        in_target = sum(1 for r in sub if r["sbp"] < target_sbp and r["dbp"] < target_dbp)
        return {
            "count": len(sub),
            "sbp_mean": round(statistics.mean(sbps), 1),
            "sbp_max": round(max(sbps), 1),
            "sbp_min": round(min(sbps), 1),
            "sbp_sd": round(statistics.pstdev(sbps), 1) if len(sbps) > 1 else 0.0,
            "dbp_mean": round(statistics.mean(dbps), 1),
            "dbp_max": round(max(dbps), 1),
            "dbp_min": round(min(dbps), 1),
            "dbp_sd": round(statistics.pstdev(dbps), 1) if len(dbps) > 1 else 0.0,
            "hr_mean": round(statistics.mean(hrs), 1) if hrs else None,
            "hr_count": len(hrs),
            "below_ref_count": in_target,
            "below_ref_ratio": round(in_target / len(sub), 3),
            "reference_threshold": f"<{int(target_sbp)}/{int(target_dbp)} mmHg（家庭参考口径，个体目标以随访医生为准）",
        }

    full_stats = _summarize(valid_records)
    # 最近 7 天（按不同日期倒序取最近 7 个日期；若无日期则取最后 14 条）
    unique_dates = []
    for r in valid_records:
        d = r["date"]
        if d and not d.startswith("记录#") and d not in unique_dates:
            unique_dates.append(d)
    if len(unique_dates) >= 7:
        recent_dates = set(unique_dates[-7:])
        recent_sub = [r for r in valid_records if r["date"] in recent_dates]
    else:
        recent_sub = valid_records[-min(len(valid_records), 14):]
    recent_7d_stats = _summarize(recent_sub)

    morning_recs = [r for r in valid_records if r["period"] == "morning"]
    evening_recs = [r for r in valid_records if r["period"] == "evening"]
    period_split = {
        "morning_count": len(morning_recs),
        "morning_sbp_mean": round(statistics.mean([r["sbp"] for r in morning_recs]), 1) if morning_recs else None,
        "morning_dbp_mean": round(statistics.mean([r["dbp"] for r in morning_recs]), 1) if morning_recs else None,
        "evening_count": len(evening_recs),
        "evening_sbp_mean": round(statistics.mean([r["sbp"] for r in evening_recs]), 1) if evening_recs else None,
        "evening_dbp_mean": round(statistics.mean([r["dbp"] for r in evening_recs]), 1) if evening_recs else None,
    }

    attention_signals: List[str] = []
    if crisis_records:
        attention_signals.append(
            f"🚨 存在 {len(crisis_records)} 次 ≥180/110 mmHg 高危读数，请立即复测并尽快就医（若伴头痛/胸痛/视物模糊请即拨 120）！"
        )
    if full_stats.get("count", 0) > 0:
        if full_stats["sbp_mean"] >= 135 or full_stats["dbp_mean"] >= 85:
            attention_signals.append(
                f"全周期均值 {full_stats['sbp_mean']}/{full_stats['dbp_mean']} mmHg，高于指南家庭自测参考线（135/85 mmHg），建议携带完整记录表复诊评估。"
            )
        if full_stats["sbp_max"] - full_stats["sbp_min"] >= 15:
            attention_signals.append(
                f"收缩压波幅达 {round(full_stats['sbp_max'] - full_stats['sbp_min'], 1)} mmHg（{full_stats['sbp_min']}~{full_stats['sbp_max']}），可结合备注关注睡眠/情绪/测量前休息状态。"
            )
    if period_split["morning_sbp_mean"] and period_split["evening_sbp_mean"]:
        diff = round(period_split["morning_sbp_mean"] - period_split["evening_sbp_mean"], 1)
        if diff >= 3.0:
            attention_signals.append(
                f"晨起收缩压均值（{period_split['morning_sbp_mean']} mmHg）高于晚间（{period_split['evening_sbp_mean']} mmHg）约 {diff} mmHg，随访时可重点向医生反馈晨峰趋势。"
            )
    noted_events = [f"{r['date']} {r['time']}({int(r['sbp'])}/{int(r['dbp'])}): {r['note']}" for r in valid_records if r["note"]]

    # 轻量补齐提示（≤3 项，绝不冗长）
    followups: List[str] = []
    if missing_period_count > 0:
        followups.append("建议后续记录标明「晨起服药前」或「晚间睡前」，便于医生评估晨峰血压。")
    if missing_hr_count > 0:
        followups.append("电子血压计屏幕同时显示心率，补记心率有助于随访综合评估。")
    if len(valid_records) < 7:
        followups.append("当前有效读数不足 7 次，建议按《WS/T 872—2025》连续早晚各测 2~3 次并完整记录 7 天。")

    return {
        "ok": True,
        "deterministic_engine": "bp_record_analyzer.py v2.0",
        "source_format": source_format,
        "n_records_total": len(records),
        "n_valid": len(valid_records),
        "n_suspicious": len(suspicious_records),
        "crisis_alert": len(crisis_records) > 0,
        "crisis_records": crisis_records,
        "full_period": full_stats,
        "recent_7d": recent_7d_stats,
        "period_split": period_split,
        "quality_issues": quality_issues,
        "suspicious_records": suspicious_records,
        "attention_signals": attention_signals,
        "noted_events": noted_events[:6],
        "lightweight_followups": followups[:3],
        "disclaimer": "本输出仅为测量数据的确定性统计整理与数据质量核查，不构成高血压诊断结论或药物调整建议。",
        "elapsed_ms": round((time.perf_counter() - t0) * 1000, 3),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="确定性血压记录解析与质控工具")
    parser.add_argument("--file", type=str, default="", help="CSV 文件路径")
    parser.add_argument("--text", type=str, default="", help="直接粘贴的血压记录文本或 CSV")
    parser.add_argument("--target-sbp", type=float, default=135.0)
    parser.add_argument("--target-dbp", type=float, default=85.0)
    args, extra = parser.parse_known_args()
    raw_text = args.text
    extra_clean = [tok for tok in extra if not tok.startswith("-")]
    if extra_clean:
        raw_text = (raw_text + " " + " ".join(extra_clean)).strip()
    res = analyze_bp_records(
        raw_text=raw_text,
        csv_path=args.file or None,
        target_sbp=args.target_sbp,
        target_dbp=args.target_dbp,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
