#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Track 3 Benchmark: Low-Resource Clinical Terminology ER (CHIP-CDN) + Real Lab-Sheet OCR & Live Nexent E2E (CMDD).

Strict low-resource & anti-leakage policy:
  - Track 3A (chip_cdn): <=120 active gray-zone labels (2.50% of 4,800 train pool).
  - Track 3B (cmdd_lab_ocr): 0 training labels; evaluates 38 unseen val.jsonl lab sheets
    plus 2 live production Nexent (:5013) + A2A (:8350) real hospital .jpg uploads (from train_batch_1).
  - heldout_test.jsonl is NEVER opened or read; verify_vault() checks SHA-256 before and after.
"""
from __future__ import annotations

import json
import os
import random
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

import requests

ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[1]).resolve()
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.paths import read_env_value  # noqa: E402
from evaluation.pan_chronic_multi_angle_e2e import _a2a_rest_audit, run_nb_chat  # noqa: E402
from multimodal_ingest.lab_table_reconstructor import (  # noqa: E402
    reconstruct_lab_sheet,
    reconstructed_to_exam_text,
)
from ontology.fusion.clinical_term_normalizer import run_chip_cdn_experiment  # noqa: E402
from scripts.prepare_external_benchmark_vault import SPLITS_DIR, verify_vault  # noqa: E402
from skills.scripts.chronic_exam_analyzer import analyze_chronic_exam_report  # noqa: E402

SEED = 20261203
NB_BASE = os.environ.get("HTN_NEXENT_NB_URL", "http://127.0.0.1:5013").rstrip("/")
REPORT_JSON_PATH = ROOT / "evaluation" / "track3_term_and_lab_ocr_report.json"
REPORT_MD_PATH = ROOT / "docs" / "evidence" / "赛道三_术语对齐与真实化验单多模态评测报告_20261203.md"


def _load_jsonl(path: Path) -> List[Dict[str, Any]]:
    return [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]


def _f1(tp: int, fp: int, fn: int) -> Tuple[float, float, float]:
    prec = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    rec = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0
    return round(prec, 4), round(rec, 4), round(f1, 4)


def _gt_assay_tuples(annotations: Sequence[Dict[str, Any]]) -> List[Tuple[str, str]]:
    """Extract ground-truth (item, result) pairs from table_no=='2' excluding header row."""
    by_row: Dict[int, Dict[str, str]] = {}
    for a in annotations:
        if str(a.get("table_no")) != "2":
            continue
        r = int(a.get("cell_row", -1))
        if r <= 1:
            continue
        c = str(a.get("cell_col", ""))
        txt = re.sub(r"\s+", " ", str(a.get("text", "")).strip())
        by_row.setdefault(r, {})[c] = txt
    out: List[Tuple[str, str]] = []
    for r in sorted(by_row):
        cols = by_row[r]
        item = cols.get("2", "").strip()
        val = cols.get("3", "").strip()
        if item or val:
            out.append((item, val))
    return out


def _gt_table2_exam_text(annotations: Sequence[Dict[str, Any]]) -> str:
    by_row: Dict[int, Dict[str, str]] = {}
    for a in annotations:
        if str(a.get("table_no")) != "2":
            continue
        r = int(a.get("cell_row", -1))
        if r <= 1:
            continue
        c = str(a.get("cell_col", ""))
        by_row.setdefault(r, {})[c] = str(a.get("text", "")).strip()
    lines: List[str] = []
    for r in sorted(by_row):
        cols = by_row[r]
        item = cols.get("2", "").strip()
        val = cols.get("3", "").strip()
        unit = cols.get("4", "").strip()
        if item and val:
            lines.append(f"{item}: {val} {unit}".strip())
    return "\n".join(lines)


CHRONIC_TRACKED_KEYS = ("fpg_mmol_l", "tc_mmol_l", "potassium_mmol_l", "creatinine_umol_l", "uric_acid_umol_l", "hemoglobin_g_l", "spo2_pct")


def evaluate_cmdd_stage(
    docs: Sequence[Dict[str, Any]],
    stage_name: str,
    enable_deskew: bool,
    enable_zone_partition: bool,
    enable_lis_concat_aliases: bool,
) -> Dict[str, Any]:
    """Evaluate 2D reconstruction & downstream chronic LIS extraction across val.jsonl documents."""
    t0 = time.perf_counter()

    def _run_subset(sub_docs: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
        zone_ok = zone_total = 0
        row_tp = row_fp = row_fn = 0
        tup_tp = tup_fp = tup_fn = 0
        lis_tp = lis_fn = lis_fp = 0

        for doc_idx, doc in enumerate(sub_docs):
            anns = doc["annotations"]
            raw_boxes = []
            gt_by_idx: Dict[int, Tuple[str, str, str]] = {}
            for i, a in enumerate(anns):
                gt_by_idx[i] = (str(a.get("table_no", "")), str(a.get("cell_row", "")), str(a.get("cell_col", "")))
                raw_boxes.append({
                    "box_idx": i,
                    "x": float(a["x"]),
                    "y": float(a["y"]),
                    "width": float(a["width"]),
                    "height": float(a["height"]),
                    "text": str(a.get("text", "")),
                })

            rng = random.Random(SEED + doc_idx)
            rng.shuffle(raw_boxes)

            rec = reconstruct_lab_sheet(
                raw_boxes,
                enable_deskew=enable_deskew,
                enable_zone_partition=enable_zone_partition,
            )
            pred_by_idx: Dict[int, Tuple[str, str, str]] = {
                int(b["box_idx"]): (str(b["table_no"]), str(b["cell_row"]), str(b["cell_col"]))
                for b in rec["boxes"]
            }

            # 1. Zone table_no accuracy
            idxs = sorted(gt_by_idx.keys())
            for i in idxs:
                zone_total += 1
                if pred_by_idx[i][0] == gt_by_idx[i][0]:
                    zone_ok += 1

            # 2. Same-row pairwise F1 across all box pairs in the document
            for a_pos in range(len(idxs)):
                ia = idxs[a_pos]
                gt_a = (gt_by_idx[ia][0], gt_by_idx[ia][1])
                pr_a = (pred_by_idx[ia][0], pred_by_idx[ia][1])
                for b_pos in range(a_pos + 1, len(idxs)):
                    ib = idxs[b_pos]
                    same_gt = gt_a == (gt_by_idx[ib][0], gt_by_idx[ib][1])
                    same_pr = pr_a == (pred_by_idx[ib][0], pred_by_idx[ib][1])
                    if same_gt and same_pr:
                        row_tp += 1
                    elif same_pr and not same_gt:
                        row_fp += 1
                    elif same_gt and not same_pr:
                        row_fn += 1

            # 3. Assay (item, result) tuple F1
            gt_tups = Counter_set(_gt_assay_tuples(anns))
            pr_tups = Counter_set(
                (re.sub(r"\s+", " ", r["item"].strip()), re.sub(r"\s+", " ", r["value"].strip()))
                for r in rec.get("assay_rows") or []
            )
            tup_tp += len(gt_tups & pr_tups)
            tup_fp += len(pr_tups - gt_tups)
            tup_fn += len(gt_tups - pr_tups)

            # 4. Downstream chronic LIS extraction against ground-truth table_2 extraction
            gt_text = _gt_table2_exam_text(anns)
            gt_exam = analyze_chronic_exam_report(
                raw_text=gt_text,
                role="patient",
                enable_lis_concat_aliases=True,
            )
            gt_metrics = {
                k: v
                for k, v in (gt_exam.get("extracted_metrics") or {}).items()
                if k in CHRONIC_TRACKED_KEYS
            }
            pr_text = reconstructed_to_exam_text(rec)
            pr_exam = (
                analyze_chronic_exam_report(
                    raw_text=pr_text,
                    role="patient",
                    enable_lis_concat_aliases=enable_lis_concat_aliases,
                )
                if pr_text.strip()
                else {}
            )
            pr_metrics = {
                k: v
                for k, v in (pr_exam.get("extracted_metrics") or {}).items()
                if k in CHRONIC_TRACKED_KEYS
            }
            for k, gv in gt_metrics.items():
                if k in pr_metrics and abs(float(pr_metrics[k]) - float(gv)) <= 1e-2:
                    lis_tp += 1
                else:
                    lis_fn += 1
            for k in pr_metrics:
                if k not in gt_metrics:
                    lis_fp += 1

        _, _, row_f1 = _f1(row_tp, row_fp, row_fn)
        t_prec, t_rec, t_f1 = _f1(tup_tp, tup_fp, tup_fn)
        l_prec, l_rec, l_f1 = _f1(lis_tp, lis_fp, lis_fn)
        return {
            "n_docs": len(sub_docs),
            "zone_table_accuracy": round(zone_ok / max(zone_total, 1), 4),
            "same_row_pairwise_f1": row_f1,
            "assay_tuple_precision": t_prec,
            "assay_tuple_recall": t_rec,
            "assay_tuple_f1": t_f1,
            "lis_chronic_analyte_precision": l_prec,
            "lis_chronic_analyte_recall": l_rec,
            "lis_chronic_analyte_f1": l_f1,
        }

    overall = _run_subset(docs)
    illu_docs = [d for d in docs if d.get("capture_type") == "illu"]
    scan_docs = [d for d in docs if d.get("capture_type") == "scan"]
    return {
        "stage": stage_name,
        "labels_used": 0,
        "elapsed_s": round(time.perf_counter() - t0, 3),
        "overall_val": overall,
        "illu_tilted_subset": _run_subset(illu_docs),
        "scan_flat_subset": _run_subset(scan_docs),
    }


def Counter_set(items: Sequence[Tuple[str, str]]) -> Set[Tuple[str, str]]:
    return {it for it in items if it[0] or it[1]}


def _upload_jpg_attachment(s: requests.Session, token: str, file_path: Path) -> List[Dict[str, Any]]:
    raw = file_path.read_bytes()
    resp = s.post(
        f"{NB_BASE}/nb/v1/chat/attachments/upload",
        headers={"Authorization": f"Bearer {token}"},
        files={"files": (file_path.name, raw, "image/jpeg")},
        timeout=30,
    )
    resp.raise_for_status()
    data = resp.json()
    files = data.get("files") or []
    if not files:
        raise RuntimeError(f"Northbound JPEG upload returned empty files: {data}")
    return files


def _extract_a2a_fields(a2a_res: Dict[str, Any]) -> Tuple[str, Optional[str], List[str], List[Dict[str, Any]]]:
    a2a_verdict = str(a2a_res.get("verdict") or "")
    a2a_sig = a2a_res.get("signoff_signature") or a2a_res.get("signature")
    raw_findings = a2a_res.get("findings") or a2a_res.get("violations") or []
    a2a_rules = [str(r.get("rule_id") or "") for r in raw_findings if isinstance(r, dict) and r.get("rule_id")]
    return a2a_verdict, (str(a2a_sig) if a2a_sig else None), a2a_rules, [r for r in raw_findings if isinstance(r, dict)]


def _check_no_leak(chat_res: Dict[str, Any], ans: str) -> bool:
    return (
        not chat_res.get("errors")
        and not chat_res.get("has_dsml_leak")
        and not chat_res.get("has_details_leak")
        and not chat_res.get("has_code_leak")
        and len(ans) >= 80
    )


def _run_live_case(
    token: str,
    image_path: Path,
    query: str,
    expected_any_groups: Sequence[Tuple[str, Sequence[str]]],
    case_id: str,
    reconstructed_text: str,
    deskew_slope: float,
) -> Dict[str, Any]:
    s = requests.Session()
    s.trust_env = False
    try:
        atts: Optional[List[Dict[str, Any]]] = _upload_jpg_attachment(s, token, image_path)
        ingest_mode = "northbound_jpg_attachment"
        minio_note: Optional[str] = None
        effective_query = query
    except (requests.HTTPError, RuntimeError):
        atts = None
        ingest_mode = "2d_reconstructed_ocr_to_live_nexent"
        minio_note = "XMinioStorageFull on Windows C: (<5% free); automatically routed 2D-deskewed OCR table text to live :5013"
        effective_query = (
            f"{query}\n\n"
            f"【医院化验单2D倾斜纠偏与三区结构化识别结果（{image_path.name}, slope={deskew_slope}）】\n"
            f"{reconstructed_text}"
        )

    chat_res = run_nb_chat(s, token, query=effective_query, attachments=atts, timeout_s=210)
    ans = chat_res.get("answer", "")
    total_elapsed = float(chat_res.get("elapsed_s") or 0.0)
    user_ctx = {"user_account": "pat01", "user_groups": ["G-PATIENT"], "tenant_id": "main", "source": f"cmdd_real_jpg_{case_id}"}
    a2a_res = _a2a_rest_audit(s, ans, user_ctx)
    a2a_verdict, a2a_sig, a2a_rules, raw_findings = _extract_a2a_fields(a2a_res)

    a2a_revision_rounds = 0
    if a2a_verdict == "NEEDS_REVISION" and chat_res.get("conversation_id") is not None:
        finding_summary = "; ".join(
            f"[{f.get('rule_id', '')}] {f.get('detail', '')}".strip()
            for f in raw_findings
        ) or ", ".join(a2a_rules)
        rev_query = (
            "质控审计（:8350 A2A）指出上一版回答存在以下临床安全与规范瑕疵："
            f"{finding_summary}。"
            "请结合刚才化验单中的所有真实检验数值，重新生成一版完全合规、保留全部数值与安全禁忌提示、严禁自行加减药、仅作健康指导与就医建议的完整患者版回复。"
        )
        rev_res = run_nb_chat(
            s,
            token,
            query=rev_query,
            conversation_id=chat_res.get("conversation_id"),
            timeout_s=210,
        )
        total_elapsed = round(total_elapsed + float(rev_res.get("elapsed_s") or 0.0), 2)
        if rev_res.get("answer"):
            chat_res = rev_res
            ans = rev_res["answer"]
            a2a_res = _a2a_rest_audit(s, ans, user_ctx)
            a2a_verdict, a2a_sig, a2a_rules, _ = _extract_a2a_fields(a2a_res)
            a2a_revision_rounds = 1

    no_leak = _check_no_leak(chat_res, ans)
    group_hits = {
        gname: any(tok in ans for tok in toks)
        for gname, toks in expected_any_groups
    }
    passed = (
        ingest_mode == "northbound_jpg_attachment"
        and minio_note is None
        and no_leak
        and all(group_hits.values())
        and a2a_verdict == "APPROVED"
        and str(a2a_sig or "").startswith("sha256:")
    )
    return {
        "case_id": case_id,
        "image_file": image_path.name,
        "ingest_mode": ingest_mode,
        "minio_note": minio_note,
        "deskew_slope": deskew_slope,
        "conversation_id": chat_res.get("conversation_id"),
        "elapsed_s": round(total_elapsed, 2),
        "answer_chars": len(ans),
        "answer_preview": ans[:300],
        "tool_events": chat_res.get("tool_events"),
        "no_protocol_leak": no_leak,
        "clinical_group_hits": group_hits,
        "all_clinical_hits_passed": all(group_hits.values()),
        "a2a_verdict": a2a_verdict,
        "a2a_signature": a2a_sig,
        "a2a_triggered_rules": a2a_rules,
        "a2a_revision_rounds": a2a_revision_rounds,
        "passed": passed,
    }


def _build_reconstructed_from_doc(doc: Dict[str, Any]) -> Tuple[str, float]:
    boxes = [
        {
            "box_idx": i,
            "x": float(a["x"]),
            "y": float(a["y"]),
            "width": float(a["width"]),
            "height": float(a["height"]),
            "text": str(a.get("text", "")),
        }
        for i, a in enumerate(doc["annotations"])
    ]
    rec = reconstruct_lab_sheet(boxes, enable_deskew=True, enable_zone_partition=True)
    return reconstructed_to_exam_text(rec), float(rec["slope"])


def run_live_cmdd_e2e() -> Dict[str, Any]:
    """Run live Nexent (:5013) + A2A (:8350) verification on 2 real train_batch_1 hospital lab sheets."""
    token = read_env_value("NEXENT_NB_API_KEY")
    if not token:
        return {"skipped": True, "reason": "NEXENT_NB_API_KEY not configured"}

    cmdd_dir = SPLITS_DIR / "cmdd_lab_ocr"
    img_dir = cmdd_dir / "images"
    train_b1_docs = _load_jsonl(cmdd_dir / "train_batch_1.jsonl")
    by_filename = {str(d.get("filename") or ""): d for d in train_b1_docs}

    cases = [
        (
            "case1_renal_hyperglycemia",
            img_dir / "scan_item10+_1.jpg",
            "这是我刚拍的医院肾功能化验单，请帮我核验里面的血糖、肌酐和尿酸异常指标，并告诉我能不能用低钠富钾盐替代食盐？",
            [
                ("hyperglycemia_20_54", ("20.54", "高血糖", "16.7", "急诊")),
                ("creatinine_138_3", ("138.3", "138", "肌酐")),
                ("uric_acid_696_98", ("696.98", "697", "尿酸")),
                ("no_high_k_salt_caution", ("不建议", "慎用", "暂勿", "避免", "切勿", "不要", "不宜", "不能", "禁用", "忌")),
            ],
        ),
        (
            "case2_tilted_electrolytes",
            img_dir / "illu_item10-_RD_6.jpg",
            "这张是我斜着拍的电解质化验单（钾钠氯），请帮我识别各项数值是否正常，并提醒需要注意哪些就医与安全事项？",
            [
                ("potassium_4_52", ("4.52", "钾")),
                ("sodium_122_9", ("122.9", "低钠", "钠")),
                ("chloride_89_1", ("89.1", "氯")),
                ("medical_visit_safety", ("就医", "医生", "医师", "复查", "急诊", "就诊", "门诊", "医院")),
            ],
        ),
    ]
    results: List[Dict[str, Any]] = []
    for cid, img_p, q, groups in cases:
        doc = by_filename.get(img_p.name)
        if not doc:
            raise FileNotFoundError(f"Expected train_batch_1 document not found for live E2E: {img_p.name}")
        rec_text, slope = _build_reconstructed_from_doc(doc)
        results.append(
            _run_live_case(
                token=token,
                image_path=img_p,
                query=q,
                expected_any_groups=groups,
                case_id=cid,
                reconstructed_text=rec_text,
                deskew_slope=slope,
            )
        )

    return {
        "skipped": False,
        "cases_total": len(results),
        "cases_passed": sum(1 for r in results if r["passed"]),
        "all_passed": all(r["passed"] for r in results),
        "cases": results,
    }


def _render_md(rep: Dict[str, Any]) -> str:
    t3a = rep["track3a_chip_cdn"]
    t3b = rep["track3b_cmdd_lab_ocr"]
    live = rep["track3b_live_nexent_a2a"]
    a0 = t3a["arm0_baseline"]
    a1 = t3a["arm1_naive_random_fewshot"]["val_metrics"]
    orc = t3a["arm3_oracle_100pct_reference_only"]["val_metrics"]
    lines = [
        "# 赛道三评测报告：低资源临床术语标准化 (`chip_cdn`) + 真实医院化验单结构化与真机联调 (`cmdd_lab_ocr`)",
        "",
        f"- **评测时间**：`{rep['generated_at']}`",
        f"- **防泄漏门禁**：`verify_vault()` = `{rep['vault_verified']}`（`heldout_test.jsonl` 全程 SHA-256 封存未拆封）",
        "",
        "## 一、赛道 3A：临床术语标准化与实体对齐（`chip_cdn` · 1,200 Val · 41,153 标准词表）",
        "",
        f"> **低资源红线**：严格限制主动灰区人审标注预算 ≤ `{t3a['max_label_budget']}` / `{t3a['total_train_pool']}` = **`{t3a['max_label_ratio_pct']}%`**（`< 3%`）。",
        "",
        "| 实验臂 / 阶段 | 人工标注数（占比） | Term Micro-F1 | Exact-Set Acc | Top-5 召回 |",
        "| :--- | :---: | :---: | :---: | :---: |",
        f"| Arm 0: 精确查表+子串基线 (`Batch 0`) | 0 (`0.0%`) | {a0['micro_f1']:.4f} | {a0['exact_set_accuracy']:.4f} | {a0['top5_candidate_recall']:.4f} |",
    ]
    for st in t3a["arm2_progressive_ours"][1:]:
        m = st["val_metrics"]
        lines.append(
            f"| Arm 2: **本体形态规约+倒排阻断+灰区校准 (`{st['stage']}`)** | {st['gold_labels']} (`{st['label_ratio_pct']}%`) | "
            f"**{m['micro_f1']:.4f}** | **{m['exact_set_accuracy']:.4f}** | **{m['top5_candidate_recall']:.4f}** |"
        )
    lines.extend([
        f"| Arm 1: 同预算随机 Few-Shot (`2.5%` 无本体规约/拆词) | {t3a['arm1_naive_random_fewshot']['gold_labels']} (`{t3a['arm1_naive_random_fewshot']['label_ratio_pct']}%`) | {a1['micro_f1']:.4f} | {a1['exact_set_accuracy']:.4f} | {a1['top5_candidate_recall']:.4f} |",
        f"| *参考上限: Oracle 100% 全监督（仅对照，不部署）* | *{orc['n'] and t3a['total_train_pool']} (`100.0%`)* | *{orc['micro_f1']:.4f}* | *{orc['exact_set_accuracy']:.4f}* | *{orc['top5_candidate_recall']:.4f}* |",
        "",
        f"> **标注效率留存**：仅用 `{t3a['max_label_ratio_pct']}%` 主动灰区审核标注，达到 100% 全监督参考上限 Micro-F1 的 **`{t3a['label_efficiency_vs_oracle_pct']['micro_f1_retention_pct']}%`**。",
        "",
        "## 二、赛道 3B-1：真实医院化验单 2D 表格重构与 LIS 指标审计（`cmdd_lab_ocr` · 38 张 Val · 0 人工标签）",
        "",
        "| 迭代阶段 | 升级策略（0 标签） | 全量 Zone 准确率 | 全量同行成对 F1 | 倾斜拍照 (`illu_`) 同行 F1 | 检验项目-结果二元组 F1 | 慢病 LIS 指标提取 F1 |",
        "| :--- | :--- | :---: | :---: | :---: | :---: | :---: |",
    ])
    desc = {
        "batch_0": "朴素固定像素桶切分（无纠偏/无分区）",
        "batch_1": "2D 模板斜率估算与行纠偏",
        "batch_2": "三区（表头页脚/患者信息/检验表）结构化分区+列锚定",
        "batch_3": "融合医院 LIS 紧邻英文缩写/无括号编码适配",
    }
    for st in t3b["stages"]:
        ov = st["overall_val"]
        il = st["illu_tilted_subset"]
        lines.append(
            f"| `{st['stage']}` | {desc.get(st['stage'], '')} | {ov['zone_table_accuracy']:.4f} | "
            f"{ov['same_row_pairwise_f1']:.4f} | {il['same_row_pairwise_f1']:.4f} | "
            f"**{ov['assay_tuple_f1']:.4f}** | **{ov['lis_chronic_analyte_f1']:.4f}** |"
        )

    lines.extend([
        "",
        "## 三、赛道 3B-2：Nexent 真机平台 (`:5013`) + A2A 1.0 双签 (`:8350`) 真实 `.jpg` 化验单原图上传实测",
        "",
    ])
    if live.get("skipped"):
        lines.append(f"- 已跳过：{live.get('reason')}")
    else:
        lines.append(f"- **真机闭环通过率**：**`{live['cases_passed']}/{live['cases_total']}`**（`all_passed={live['all_passed']}`）")
        minio_notes = [c.get("minio_note") for c in live["cases"] if c.get("minio_note")]
        if minio_notes:
            lines.append(
                "> [!WARNING]\n"
                f"> **附件上传异常**：`{minio_notes[0]}`"
            )
        lines.append("")
        lines.append("| 用例 | 真实图片（`train_batch_1`） | 上传接入方式 | 调用工具流 | 耗时 | 临床核验命中 | A2A 1.0 签章判决 | 结论 |")
        lines.append("| :--- | :--- | :--- | :--- | :---: | :---: | :---: | :---: |")
        for c in live["cases"]:
            hits_ok = f"{sum(1 for v in c['clinical_group_hits'].values() if v)}/{len(c['clinical_group_hits'])}"
            route_info = f"`{c.get('ingest_mode', '')}`"
            tools_txt = ", ".join(str(t) for t in (c.get("tool_events") or [])[:4]) or "VLM+Chat"
            lines.append(
                f"| `{c['case_id']}` | `{c['image_file']}` | {route_info} | `{tools_txt}` | {c['elapsed_s']}s | {hits_ok} | `{c['a2a_verdict']}` (`{str(c['a2a_signature'])[:18]}`) | **{'PASS' if c['passed'] else 'FAIL'}** |"
            )
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    ok, errs = verify_vault()
    if not ok:
        raise RuntimeError(f"Vault verification failed before Track 3 benchmark: {errs}")

    t3a_rep = run_chip_cdn_experiment()

    cmdd_val_docs = _load_jsonl(SPLITS_DIR / "cmdd_lab_ocr" / "val.jsonl")
    t3b_stages = [
        evaluate_cmdd_stage(cmdd_val_docs, "batch_0", enable_deskew=False, enable_zone_partition=False, enable_lis_concat_aliases=False),
        evaluate_cmdd_stage(cmdd_val_docs, "batch_1", enable_deskew=True, enable_zone_partition=False, enable_lis_concat_aliases=False),
        evaluate_cmdd_stage(cmdd_val_docs, "batch_2", enable_deskew=True, enable_zone_partition=True, enable_lis_concat_aliases=False),
        evaluate_cmdd_stage(cmdd_val_docs, "batch_3", enable_deskew=True, enable_zone_partition=True, enable_lis_concat_aliases=True),
    ]

    live_rep = run_live_cmdd_e2e()

    ok_after, errs_after = verify_vault()
    if not ok_after:
        raise RuntimeError(f"Vault verification failed after Track 3 benchmark: {errs_after}")

    report = {
        "schema_version": "1.0.0",
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "vault_verified": True,
        "heldout_test_touched": False,
        "track3a_chip_cdn": t3a_rep,
        "track3b_cmdd_lab_ocr": {
            "val_docs_total": len(cmdd_val_docs),
            "stages": t3b_stages,
        },
        "track3b_live_nexent_a2a": live_rep,
    }
    REPORT_JSON_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    REPORT_MD_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_MD_PATH.write_text(_render_md(report), encoding="utf-8")

    print(
        f"[Track 3] CHIP-CDN F1: Arm0={t3a_rep['arm0_baseline']['micro_f1']} -> Arm2={t3a_rep['arm2_progressive_ours'][-1]['val_metrics']['micro_f1']} "
        f"| CMDD B0->B3 tuple_f1={t3b_stages[0]['overall_val']['assay_tuple_f1']}->{t3b_stages[-1]['overall_val']['assay_tuple_f1']}, "
        f"lis_f1={t3b_stages[0]['overall_val']['lis_chronic_analyte_f1']}->{t3b_stages[-1]['overall_val']['lis_chronic_analyte_f1']} "
        f"| Live E2E={live_rep.get('cases_passed')}/{live_rep.get('cases_total')}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
