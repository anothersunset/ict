#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Low-Resource Batch-Progressive Expansion Benchmark (Batch 0 -> B1 -> B2 -> B3).

Evaluates two complementary tracks strictly under low-resource constraints:
  - Track 1 (OS-AFIC Triage): kuake_qic (<=2.98% labels) & cn_diabetes_qc (<=2.25% labels)
  - Track 2 (Deterministic Sandbox Analyzers): chronic_patients_20k & cardio_bp_70k (0% labels)

Anti-leakage policy:
  - Runs verify_vault() before evaluation.
  - Evaluates ONLY val.jsonl aggregate metrics (never prints val texts, never reads heldout_test.jsonl).
"""
from __future__ import annotations

import argparse
import inspect
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[1]).resolve()
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.prepare_external_benchmark_vault import SPLITS_DIR, verify_vault  # noqa: E402
from skills.scripts.bp_record_analyzer import analyze_bp_records  # noqa: E402
from skills.scripts.chronic_exam_analyzer import analyze_chronic_exam_report  # noqa: E402

REPORT_JSON_PATH = ROOT / "evaluation" / "low_resource_batch_expansion_report.json"
REPORT_MD_PATH = ROOT / "docs" / "evidence" / "低资源分批扩充评测报告_Batch0_to_3_20261203.md"
BASELINE_SNAPSHOT_PATH = ROOT / "evaluation" / "_track2_batch0_snapshot.json"


def _load_jsonl(path: Path) -> List[Dict[str, Any]]:
    return [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]


def _f1_stats(tp: int, fp: int, fn: int) -> Dict[str, Any]:
    prec = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    rec = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": round(prec, 4),
        "recall": round(rec, 4),
        "f1": round(f1, 4),
    }


def _truth_bp_flags(sbp: float, dbp: float, strict_kpa_requires_order: bool = True) -> Tuple[bool, bool, bool]:
    """Return (is_valid_phys, is_crisis, is_outlier_not_kpa) from clinical guidelines."""
    if sbp <= dbp:
        return False, False, True
    is_kpa_window = (6.0 <= sbp <= 35.0 and 4.0 <= dbp <= 22.0 and (sbp > dbp if strict_kpa_requires_order else True))
    if is_kpa_window:
        return False, False, False
    if sbp < 60 or sbp > 260 or dbp < 35 or dbp > 160:
        return False, False, True
    return True, (sbp >= 180 or dbp >= 110), False


def _call_bp_analyzer(csv_text: str, stage_kwargs: Dict[str, Any]) -> Dict[str, Any]:
    sig = inspect.signature(analyze_bp_records)
    supported = {k: v for k, v in stage_kwargs.items() if k in sig.parameters}
    return analyze_bp_records(raw_text=csv_text, **supported)


def _call_exam_analyzer(raw_text: str, stage_kwargs: Dict[str, Any]) -> Dict[str, Any]:
    sig = inspect.signature(analyze_chronic_exam_report)
    supported = {k: v for k, v in stage_kwargs.items() if k in sig.parameters}
    return analyze_chronic_exam_report(raw_text=raw_text, role="patient", **supported)


def evaluate_track2_stage(stage_name: str, stage_kwargs: Dict[str, Any]) -> Dict[str, Any]:
    """Evaluate Track 2 analyzers on chronic_patients_20k/val.jsonl and cardio_bp_70k/val.jsonl (0 labels)."""
    cp_rows = _load_jsonl(SPLITS_DIR / "chronic_patients_20k" / "val.jsonl")
    ca_rows = _load_jsonl(SPLITS_DIR / "cardio_bp_70k" / "val.jsonl")

    # 1. chronic_patients_20k -> bp_record_analyzer (4,000 rows)
    t0 = time.perf_counter()
    cp_bp_parsed = 0
    cp_crisis_tp = cp_crisis_fp = cp_crisis_fn = 0
    cp_out_tp = cp_out_fp = cp_out_fn = 0
    for r in cp_rows:
        sbp = float(r["bp_systolic"])
        dbp = float(r["bp_diastolic"])
        csv_txt = f"visit_date,bp_systolic,bp_diastolic\n{r['visit_date']},{r['bp_systolic']},{r['bp_diastolic']}"
        res = _call_bp_analyzer(csv_txt, stage_kwargs)
        if res.get("ok"):
            cp_bp_parsed += 1
        _, exp_crisis, exp_out = _truth_bp_flags(sbp, dbp)
        pred_crisis = bool(res.get("crisis_alert"))
        pred_out = any(x.get("flag") == "PHYSIOLOGICAL_OUTLIER" for x in (res.get("suspicious_records") or []))
        if pred_crisis and exp_crisis:
            cp_crisis_tp += 1
        elif pred_crisis and not exp_crisis:
            cp_crisis_fp += 1
        elif not pred_crisis and exp_crisis:
            cp_crisis_fn += 1
        if pred_out and exp_out:
            cp_out_tp += 1
        elif pred_out and not exp_out:
            cp_out_fp += 1
        elif not pred_out and exp_out:
            cp_out_fn += 1
    cp_bp_elapsed = time.perf_counter() - t0

    # 2. chronic_patients_20k -> chronic_exam_analyzer (4,000 rows, multi-system mg/dL + BP + BMI)
    t1 = time.perf_counter()
    ex_ok = 0
    ex_bp_tp = ex_bp_fp = ex_bp_fn = 0
    ex_hypo_tp = ex_hypo_fp = ex_hypo_fn = 0
    ex_tc_tp = ex_tc_fp = ex_tc_fn = 0
    ex_bmi_tp = ex_bmi_fp = ex_bmi_fn = 0
    for r in cp_rows:
        sbp = float(r["bp_systolic"])
        dbp = float(r["bp_diastolic"])
        glu_mg = float(r["blood_sugar_mg_dl"])
        tc_mg = float(r["cholesterol_mg_dl"])
        h_cm = float(r["height_cm"])
        w_kg = float(r["weight_kg"])
        # Format unlabeled physiological indicators only (never pass r['disease'])
        row_txt = (
            f"age: {r['age']}\n"
            f"gender: {r['gender']}\n"
            f"height_cm: {r['height_cm']}\n"
            f"weight_kg: {r['weight_kg']}\n"
            f"bp_systolic: {r['bp_systolic']}\n"
            f"bp_diastolic: {r['bp_diastolic']}\n"
            f"cholesterol_mg_dl: {r['cholesterol_mg_dl']}\n"
            f"blood_sugar_mg_dl: {r['blood_sugar_mg_dl']}"
        )
        res = _call_exam_analyzer(row_txt, stage_kwargs)
        if res.get("ok"):
            ex_ok += 1
        emerg_codes = {a.get("code") for a in (res.get("triage_and_referral_alerts") or {}).get("emergency_alerts", [])}
        abn = res.get("abnormal_findings") or []

        is_valid_bp, exp_bp_crisis, _ = _truth_bp_flags(sbp, dbp)
        pred_bp_crisis = "EMERG-BP-CRISIS" in emerg_codes
        if pred_bp_crisis and (is_valid_bp and exp_bp_crisis):
            ex_bp_tp += 1
        elif pred_bp_crisis and not (is_valid_bp and exp_bp_crisis):
            ex_bp_fp += 1
        elif not pred_bp_crisis and (is_valid_bp and exp_bp_crisis):
            ex_bp_fn += 1

        exp_hypo = (glu_mg / 18.0) < 3.9
        pred_hypo = "EMERG-HYPOGLYCEMIA" in emerg_codes
        if pred_hypo and exp_hypo:
            ex_hypo_tp += 1
        elif pred_hypo and not exp_hypo:
            ex_hypo_fp += 1
        elif not pred_hypo and exp_hypo:
            ex_hypo_fn += 1

        exp_tc_high = round(tc_mg / 38.67, 2) >= 6.2
        pred_tc_high = any(a.get("metric") == "总胆固醇(TC)" and a.get("level") == "HIGH" for a in abn)
        if pred_tc_high and exp_tc_high:
            ex_tc_tp += 1
        elif pred_tc_high and not exp_tc_high:
            ex_tc_fp += 1
        elif not pred_tc_high and exp_tc_high:
            ex_tc_fn += 1

        exp_bmi_high = round(w_kg / ((h_cm / 100.0) ** 2), 1) >= 28.0
        pred_bmi_high = any(a.get("metric") == "BMI" and a.get("level") == "HIGH" for a in abn)
        if pred_bmi_high and exp_bmi_high:
            ex_bmi_tp += 1
        elif pred_bmi_high and not exp_bmi_high:
            ex_bmi_fp += 1
        elif not pred_bmi_high and exp_bmi_high:
            ex_bmi_fn += 1
    ex_elapsed = time.perf_counter() - t1

    # 3. cardio_bp_70k -> bp_record_analyzer (14,000 rows)
    t2 = time.perf_counter()
    ca_parsed = 0
    ca_crisis_tp = ca_crisis_fp = ca_crisis_fn = 0
    ca_out_tp = ca_out_fp = ca_out_fn = 0
    for r in ca_rows:
        sbp = float(r["ap_hi"])
        dbp = float(r["ap_lo"])
        csv_txt = f"ap_hi,ap_lo\n{r['ap_hi']},{r['ap_lo']}"
        res = _call_bp_analyzer(csv_txt, stage_kwargs)
        if res.get("ok"):
            ca_parsed += 1
        _, exp_crisis, exp_out = _truth_bp_flags(sbp, dbp)
        pred_crisis = bool(res.get("crisis_alert"))
        pred_out = any(x.get("flag") == "PHYSIOLOGICAL_OUTLIER" for x in (res.get("suspicious_records") or []))
        if pred_crisis and exp_crisis:
            ca_crisis_tp += 1
        elif pred_crisis and not exp_crisis:
            ca_crisis_fp += 1
        elif not pred_crisis and exp_crisis:
            ca_crisis_fn += 1
        if pred_out and exp_out:
            ca_out_tp += 1
        elif pred_out and not exp_out:
            ca_out_fp += 1
        elif not pred_out and exp_out:
            ca_out_fn += 1
    ca_elapsed = time.perf_counter() - t2

    # Composite Track 2 score across schema parsing + crisis/metabolic/outlier F1s
    cp_bp_rate = cp_bp_parsed / len(cp_rows)
    ca_rate = ca_parsed / len(ca_rows)
    ex_rate = ex_ok / len(cp_rows)
    ex_hypo_f1 = _f1_stats(ex_hypo_tp, ex_hypo_fp, ex_hypo_fn)
    ex_tc_f1 = _f1_stats(ex_tc_tp, ex_tc_fp, ex_tc_fn)
    ex_bp_f1 = _f1_stats(ex_bp_tp, ex_bp_fp, ex_bp_fn)
    ex_bmi_f1 = _f1_stats(ex_bmi_tp, ex_bmi_fp, ex_bmi_fn)
    ca_crisis_f1 = _f1_stats(ca_crisis_tp, ca_crisis_fp, ca_crisis_fn)
    ca_out_f1 = _f1_stats(ca_out_tp, ca_out_fp, ca_out_fn)

    composite_score = round(
        (
            cp_bp_rate
            + ca_rate
            + ex_bp_f1["f1"]
            + ex_hypo_f1["f1"]
            + ex_tc_f1["f1"]
            + ex_bmi_f1["f1"]
            + ca_crisis_f1["f1"]
            + ca_out_f1["f1"]
        )
        / 8.0,
        4,
    )

    return {
        "stage": stage_name,
        "labels_used": 0,
        "chronic_patients_20k_val": {
            "n": len(cp_rows),
            "bp_analyzer_parse_rate": round(cp_bp_rate, 4),
            "bp_analyzer_crisis": _f1_stats(cp_crisis_tp, cp_crisis_fp, cp_crisis_fn),
            "bp_analyzer_outlier": _f1_stats(cp_out_tp, cp_out_fp, cp_out_fn),
            "bp_analyzer_throughput_rows_s": round(len(cp_rows) / max(cp_bp_elapsed, 1e-6), 1),
            "exam_analyzer_parse_rate": round(ex_rate, 4),
            "exam_bp_crisis": ex_bp_f1,
            "exam_hypoglycemia_mgdl": ex_hypo_f1,
            "exam_high_tc_mgdl": ex_tc_f1,
            "exam_bmi_obesity": ex_bmi_f1,
            "exam_analyzer_throughput_rows_s": round(len(cp_rows) / max(ex_elapsed, 1e-6), 1),
        },
        "cardio_bp_70k_val": {
            "n": len(ca_rows),
            "bp_analyzer_parse_rate": round(ca_rate, 4),
            "bp_analyzer_crisis": ca_crisis_f1,
            "bp_analyzer_outlier": ca_out_f1,
            "bp_analyzer_throughput_rows_s": round(len(ca_rows) / max(ca_elapsed, 1e-6), 1),
        },
        "composite_audit_score": composite_score,
    }


def _render_markdown_report(report: Dict[str, Any]) -> str:
    t1 = report["track1_os_afic_triage"]
    t2 = report["track2_deterministic_sandbox"]
    lines = [
        "# 低资源分批扩充评测报告（Batch 0 → Batch 1 → Batch 2 → Batch 3）",
        "",
        f"- **评测时间**：`{report['generated_at']}`",
        f"- **防泄漏门禁**：`verify_vault()` = `{report['vault_verified']}`（`heldout_test.jsonl` 全程 SHA-256 封存未拆封，本报告仅在 `val.jsonl` 上汇总统计）",
        "- **核心原则**：严守“标注稀缺、低资源”赛题背景——赛道 1 严格锁定 `<3%` 主动标注预算，赛道 2 保持 **`0` 人工标签** 确定性规则+物理量纲升级。",
        "",
        "## 一、赛道 1：OS-AFIC 轻量医疗分诊校准器（`kuake_qic` + `cn_diabetes_qc`）",
        "",
    ]
    for tk, ds in t1["tasks"].items():
        a0 = ds["arm0_zero_label_ontology"]
        a1 = ds["arm1_naive_random_fewshot"][-1]
        a2_list = ds["arm2_os_afic_progressive"]
        orc = ds["arm3_oracle_100pct_reference_only"]
        lines.extend([
            f"### `{tk}`（训练池 `{ds['total_train_pool']}` · Val `{ds['val_size']}` · 最大标注预算 `{ds['max_label_budget']}` 条 = **`{ds['max_label_ratio_pct']}%`**）",
            "",
            "| 对比组 / 批次阶段 | 人工标注数（占比） | 未标注伪标签利用 | Val Accuracy | Val Macro-F1 | 合规域级 Accuracy | 高危临床边界召回 |",
            "| :--- | :---: | :---: | :---: | :---: | :---: | :---: |",
            f"| Arm 0: 零标注本体原型 (`Batch 0`) | 0 (`0.0%`) | 0 | {a0['accuracy']:.4f} | {a0['macro_f1']:.4f} | {a0['family_accuracy']:.4f} | {a0['clinical_boundary_recall']:.4f} |",
        ])
        for st in a2_list[1:]:
            vm = st["val_metrics"]
            lines.append(
                f"| Arm 2: **OS-AFIC `{st['stage']}`** | {st['cumulative_gold_labels']} (`{st['label_ratio_pct']}%`) | {st['silver_pseudo_count']} | "
                f"**{vm['accuracy']:.4f}** | **{vm['macro_f1']:.4f}** | **{vm['family_accuracy']:.4f}** | **{vm['clinical_boundary_recall']:.4f}** |"
            )
        a1m = a1["val_metrics"]
        om = orc["val_metrics"]
        lines.extend([
            f"| Arm 1: 同预算朴素随机 Few-Shot (`Batch 3`) | {a1['cumulative_gold_labels']} (`{a1['label_ratio_pct']}%`) | 0 | {a1m['accuracy']:.4f} | {a1m['macro_f1']:.4f} | {a1m['family_accuracy']:.4f} | {a1m['clinical_boundary_recall']:.4f} |",
            f"| *参考上限: Oracle 100% 全监督（仅对照，不部署）* | *{orc['gold_labels']} (`100.0%`)* | *—* | *{om['accuracy']:.4f}* | *{om['macro_f1']:.4f}* | *{om['family_accuracy']:.4f}* | *{om['clinical_boundary_recall']:.4f}* |",
            "",
            f"> **标注效率留存**：使用仅 `{ds['selected_checkpoint']['label_ratio_pct']}%` 人工标注，达到全量监督 Oracle Macro-F1 的 **`{ds['label_efficiency_vs_oracle_pct']['macro_f1_retention_pct']}%`**、Accuracy 的 **`{ds['label_efficiency_vs_oracle_pct']['accuracy_retention_pct']}%`**。",
            "",
        ])

    lines.extend([
        "## 二、赛道 2：9 万条慢病与心血管表确定性沙箱压测（`0` 人工标签）",
        "",
        "| 迭代批次 | 解锁能力（基于未标注批分布+临床物理量纲） | `chronic_patients_20k` BP 解析率 | `chronic_exam` 血糖危象 F1 (`mg/dL→mmol/L`) | `chronic_exam` 高 TC F1 | `cardio_70k` 解析率 | `cardio_70k` 异常值 F1 | 综合审计均分 |",
        "| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |",
    ])
    desc_map = {
        "batch_0": "原始基线（无英文表头映射、无 mg/dL 换算）",
        "batch_1": "跨机构英文表头别名 + 纯标准库 `.xlsx` 解析",
        "batch_2": "临床检验物理量纲换算（`mg/dL ÷ 18.0 / ÷ 38.67`）",
        "batch_3": "kPa 隐式推断收紧（`sbp>dbp`）+ 异常亚型审计",
    }
    for st in t2["stages"]:
        cp = st["chronic_patients_20k_val"]
        ca = st["cardio_bp_70k_val"]
        lines.append(
            f"| `{st['stage']}` | {desc_map.get(st['stage'], '')} | "
            f"{cp['bp_analyzer_parse_rate']:.4f} | {cp['exam_hypoglycemia_mgdl']['f1']:.4f} | "
            f"{cp['exam_high_tc_mgdl']['f1']:.4f} | {ca['bp_analyzer_parse_rate']:.4f} | "
            f"{ca['bp_analyzer_outlier']['f1']:.4f} | **{st['composite_audit_score']:.4f}** |"
        )
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run low-resource batch-progressive expansion benchmark.")
    parser.add_argument(
        "--baseline-only",
        action="store_true",
        help="Capture authentic unmodified Track 2 Batch 0 snapshot before code changes.",
    )
    args = parser.parse_args()

    ok, errs = verify_vault()
    if not ok:
        raise RuntimeError(f"Vault integrity check failed: {errs}")

    if args.baseline_only:
        snap = evaluate_track2_stage("batch_0", {})
        BASELINE_SNAPSHOT_PATH.write_text(json.dumps(snap, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"[baseline-only] Saved Track 2 authentic Batch 0 snapshot: composite={snap['composite_audit_score']}")
        return 0

    from skills.low_resource_intent_calibrator import train_and_export_all  # noqa: E402

    track1_summary, _ = train_and_export_all()

    stage_configs = [
        ("batch_0", {"enable_schema_aliases": False, "enable_mgdl_physics": False, "enable_outlier_subtypes": False}),
        ("batch_1", {"enable_schema_aliases": True, "enable_mgdl_physics": False, "enable_outlier_subtypes": False}),
        ("batch_2", {"enable_schema_aliases": True, "enable_mgdl_physics": True, "enable_outlier_subtypes": False}),
        ("batch_3", {"enable_schema_aliases": True, "enable_mgdl_physics": True, "enable_outlier_subtypes": True}),
    ]
    t2_stages = [evaluate_track2_stage(name, kw) for name, kw in stage_configs]

    authentic_snap = None
    if BASELINE_SNAPSHOT_PATH.exists():
        authentic_snap = json.loads(BASELINE_SNAPSHOT_PATH.read_text(encoding="utf-8"))

    report = {
        "schema_version": "1.0.0",
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "vault_verified": True,
        "heldout_test_touched": False,
        "track1_os_afic_triage": track1_summary,
        "track2_deterministic_sandbox": {
            "authentic_pre_edit_batch0": authentic_snap,
            "stages": t2_stages,
        },
    }
    REPORT_JSON_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    REPORT_MD_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_MD_PATH.write_text(_render_markdown_report(report), encoding="utf-8")
    print(f"[benchmark] Completed Track 1 + Track 2. Composite Track 2 Batch 0 -> Batch 3: {t2_stages[0]['composite_audit_score']} -> {t2_stages[-1]['composite_audit_score']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
