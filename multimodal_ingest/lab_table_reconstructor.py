#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Zero-Label 2D Spatial Lab-Sheet Table Reconstructor (multimodal_ingest/lab_table_reconstructor.py).

Reconstructs unordered OCR bounding boxes from hospital laboratory reports (both flat
scans `scan_*` and tilted/unevenly-lit camera photos `illu_*`) into structured:
  - 3-zone partitioning: table_no="0" (banner/footer), "1" (patient grid), "2" (assay table)
  - Deskewed 2D row clustering (linear template slope k = dy/dx)
  - Header-anchored 6-column alignment for assay rows (index, item, value, unit, ref, method)
  - Canonical key-value export for chronic_exam_analyzer.py

Zero training labels required. Pure Python stdlib only.
"""
from __future__ import annotations

import os
import re
import statistics
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[1]).resolve()

RE_HEADER_TOKEN = {
    2: re.compile(r"项目名称|检验项目"),
    3: re.compile(r"^结果$|^测定结果$"),
    4: re.compile(r"^单位$"),
    5: re.compile(r"参考范围|参考值"),
    6: re.compile(r"实验方法|检测方法|方法"),
}
RE_TOP_BANNER = re.compile(r"^(?:报告时间|报告日期|报告类型)[:：]")
RE_FOOTER = re.compile(
    r"^(?:报告者签名|审核者签名|检验者签名|核对者签名|说明[:：]|.*一单通|.*危机[高低]值|本报告仅对|该报告的数据仅对)"
)
RE_PATIENT_FIELD = re.compile(
    r"^(?:ID号|序号单数|科室|采集时间|姓名|病房床号|开单[着者]|收标时间|性别|门诊/?住院号|检验者|临床诊断|年龄|标本种类|核对者|备注)[:：]?"
)


def _norm_no_space(txt: str) -> str:
    return re.sub(r"\s+", "", (txt or "").strip())


def _box_center(box: Dict[str, Any]) -> Tuple[float, float]:
    x = float(box.get("x", 0.0))
    y = float(box.get("y", 0.0))
    w = float(box.get("width", 0.0))
    h = float(box.get("height", 0.0))
    return x + 0.5 * w, y + 0.5 * h


def _fit_line_slope(points: Sequence[Tuple[float, float]]) -> Optional[float]:
    if len(points) < 2:
        return None
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    mx = sum(xs) / len(xs)
    my = sum(ys) / len(ys)
    denom = sum((x - mx) ** 2 for x in xs)
    if denom < 1e4:  # require meaningful horizontal span
        return None
    slope = sum((x - mx) * (y - my) for x, y in points) / denom
    return max(-0.22, min(0.22, slope))


def estimate_skew_slope(boxes: Sequence[Dict[str, Any]]) -> float:
    """Estimate document tilt slope k = dy/dx from template anchor groups without any labels."""
    candidates: List[float] = []

    # 1. Assay header row anchor boxes (项目名称 / 结果 / 单位 / 参考范围 / 实验方法)
    hdr_pts: List[Tuple[float, float]] = []
    for b in boxes:
        nt = _norm_no_space(str(b.get("text", "")))
        if any(pat.search(nt) for pat in RE_HEADER_TOKEN.values()):
            hdr_pts.append(_box_center(b))
    s_hdr = _fit_line_slope(hdr_pts)
    if s_hdr is not None:
        candidates.append(s_hdr)

    # 2. Known collinear patient-grid row anchors (4 horizontal templates)
    patient_row_groups = [
        (r"ID号", r"序号单数", r"科室", r"采集时间"),
        (r"姓名", r"病房床号", r"开单", r"收标时间"),
        (r"性别", r"住院号", r"检验者", r"临床诊断"),
        (r"年龄", r"标本种类", r"核对者", r"备注"),
    ]
    for grp in patient_row_groups:
        pts: List[Tuple[float, float]] = []
        for b in boxes:
            nt = _norm_no_space(str(b.get("text", "")))
            if any(re.search(p, nt) for p in grp):
                pts.append(_box_center(b))
        sl = _fit_line_slope(pts)
        if sl is not None:
            candidates.append(sl)

    if not candidates:
        return 0.0
    return float(statistics.median(candidates))


def _cluster_rows_deskewed(
    boxes: Sequence[Dict[str, Any]],
    slope: float,
    enable_deskew: bool = True,
) -> List[List[Dict[str, Any]]]:
    """Cluster unordered boxes into horizontal rows."""
    if not boxes:
        return []
    heights = [float(b.get("height", 40.0)) for b in boxes if float(b.get("height", 0.0)) > 0]
    h_med = statistics.median(heights) if heights else 42.0

    enriched: List[Tuple[float, float, Dict[str, Any]]] = []
    for b in boxes:
        cx, cy = _box_center(b)
        y_adj = (cy - slope * cx) if enable_deskew else cy
        enriched.append((y_adj, cx, b))

    if not enable_deskew:
        # Batch 0 baseline: naive fixed 25px y-grid bucket
        buckets: Dict[int, List[Tuple[float, Dict[str, Any]]]] = {}
        for y_adj, cx, b in enriched:
            buckets.setdefault(int(y_adj // 25), []).append((cx, b))
        return [[b for _, b in sorted(buckets[k], key=lambda x: x[0])] for k in sorted(buckets)]

    enriched.sort(key=lambda t: (t[0], t[1]))
    row_thresh = max(14.0, 0.54 * h_med)
    rows: List[List[Tuple[float, float, Dict[str, Any]]]] = []
    for item in enriched:
        y_adj = item[0]
        if not rows:
            rows.append([item])
            continue
        cur_mean_y = sum(x[0] for x in rows[-1]) / len(rows[-1])
        if abs(y_adj - cur_mean_y) <= row_thresh:
            rows[-1].append(item)
        else:
            rows.append([item])

    return [[x[2] for x in sorted(r, key=lambda t: t[1])] for r in rows]


def _nearest_col(cx: float, anchors: Dict[int, float]) -> int:
    return min(anchors.keys(), key=lambda col_id: abs(cx - anchors[col_id]))


def reconstruct_lab_sheet(
    boxes: Sequence[Dict[str, Any]],
    enable_deskew: bool = True,
    enable_zone_partition: bool = True,
) -> Dict[str, Any]:
    """Reconstruct unordered 2D boxes into zone/row/col structured tables."""
    slope = estimate_skew_slope(boxes) if enable_deskew else 0.0
    rows = _cluster_rows_deskewed(boxes, slope=slope, enable_deskew=enable_deskew)

    reconstructed: List[Dict[str, Any]] = []
    if not enable_zone_partition:
        for r_idx, row in enumerate(rows, start=1):
            for c_idx, b in enumerate(row, start=1):
                reconstructed.append({
                    "box_idx": b.get("box_idx"),
                    "text": str(b.get("text", "")),
                    "table_no": "2",
                    "cell_row": str(r_idx),
                    "cell_col": str(c_idx),
                })
        return {
            "slope": round(slope, 6),
            "assay_header_row_idx": None,
            "boxes": reconstructed,
            "assay_rows": [],
            "patient_meta": {},
        }

    # Find assay header row (contains >= 2 standard assay column headers)
    hdr_row_idx: Optional[int] = None
    col_anchors: Dict[int, float] = {}
    for r_i, row in enumerate(rows):
        matched_cols: Dict[int, float] = {}
        for b in row:
            nt = _norm_no_space(str(b.get("text", "")))
            cx, _ = _box_center(b)
            for col_id, pat in RE_HEADER_TOKEN.items():
                if pat.search(nt):
                    matched_cols[col_id] = cx
                    break
        if len(matched_cols) >= 2:
            hdr_row_idx = r_i
            col_anchors = dict(matched_cols)
            break

    # Fallback default column centers if header was partially cropped
    if 2 in col_anchors and 1 not in col_anchors:
        col_anchors[1] = col_anchors[2] - 130.0
    default_anchors = {1: 230.0, 2: 370.0, 3: 1030.0, 4: 1370.0, 5: 1640.0, 6: 2050.0}
    for cid, dx in default_anchors.items():
        col_anchors.setdefault(cid, dx)

    # Identify top banner and bottom footer boundaries
    patient_start_idx = 0
    for r_i, row in enumerate(rows[: hdr_row_idx if hdr_row_idx is not None else len(rows)]):
        row_texts = [_norm_no_space(str(b.get("text", ""))) for b in row]
        if any(RE_PATIENT_FIELD.match(t) for t in row_texts):
            patient_start_idx = r_i
            break
        if any(RE_TOP_BANNER.match(t) for t in row_texts):
            patient_start_idx = r_i + 1

    footer_start_idx = len(rows)
    scan_from = (hdr_row_idx + 1) if hdr_row_idx is not None else len(rows)
    for r_i in range(scan_from, len(rows)):
        row_texts = [_norm_no_space(str(b.get("text", ""))) for b in rows[r_i]]
        if any(RE_FOOTER.match(t) for t in row_texts):
            footer_start_idx = r_i
            break

    # Classify rows into zones: table_no="0" (banner/footer), "1" (patient grid), "2" (assay table)
    t0_row = 0
    t1_row = 0
    t2_row = 0
    assay_rows_struct: List[Dict[str, str]] = []
    patient_meta: Dict[str, str] = {}

    # Learn 4 patient-grid x anchors from table 1 rows if present
    p_x_buckets: List[float] = []
    if hdr_row_idx is not None and patient_start_idx < hdr_row_idx:
        for r_i in range(patient_start_idx, hdr_row_idx):
            for b in rows[r_i]:
                cx, _ = _box_center(b)
                p_x_buckets.append(cx)
    patient_col_anchors = {1: 250.0, 2: 750.0, 3: 1350.0, 4: 1850.0}

    for r_i, row in enumerate(rows):
        row_texts = [_norm_no_space(str(b.get("text", ""))) for b in row]
        is_top_banner = (hdr_row_idx is None or r_i < patient_start_idx) and any(
            RE_TOP_BANNER.match(t) or RE_FOOTER.match(t) for t in row_texts
        )
        is_footer = r_i >= footer_start_idx or (
            (hdr_row_idx is not None and r_i > hdr_row_idx) and any(RE_FOOTER.match(t) for t in row_texts)
        )

        if is_top_banner or is_footer:
            # Assign table_no="0" banner/footer rows (multiple boxes on banner row share same or incremental row)
            for b in row:
                t0_row += 1
                reconstructed.append({
                    "box_idx": b.get("box_idx"),
                    "text": str(b.get("text", "")),
                    "table_no": "0",
                    "cell_row": str(t0_row),
                    "cell_col": "0",
                })
            continue

        if hdr_row_idx is not None and r_i < hdr_row_idx:
            t1_row += 1
            for b in row:
                cx, _ = _box_center(b)
                pcol = _nearest_col(cx, patient_col_anchors)
                txt = str(b.get("text", "")).strip()
                reconstructed.append({
                    "box_idx": b.get("box_idx"),
                    "text": txt,
                    "table_no": "1",
                    "cell_row": str(t1_row),
                    "cell_col": str(pcol),
                })
                if "：" in txt or ":" in txt:
                    k, v = re.split(r"[:：]", txt, maxsplit=1)
                    if v.strip():
                        patient_meta[_norm_no_space(k)] = v.strip()
            continue

        # Table 2: Assay rows
        t2_row += 1
        row_dict: Dict[int, str] = {}
        for b in row:
            cx, _ = _box_center(b)
            txt = str(b.get("text", "")).strip()
            nt = _norm_no_space(txt)
            # Check explicit header match on header row first
            col_id: Optional[int] = None
            if r_i == hdr_row_idx:
                for cid, pat in RE_HEADER_TOKEN.items():
                    if pat.search(nt):
                        col_id = cid
                        break
            if col_id is None:
                col_id = _nearest_col(cx, col_anchors)
                # Disambiguate col 1 (index number) vs col 2 (item name)
                if col_id == 1 and not re.fullmatch(r"\d{1,3}", txt):
                    col_id = 2
                elif col_id == 2 and re.fullmatch(r"\d{1,2}", txt) and cx < (col_anchors[2] - 40.0):
                    col_id = 1
            reconstructed.append({
                "box_idx": b.get("box_idx"),
                "text": txt,
                "table_no": "2",
                "cell_row": str(t2_row),
                "cell_col": str(col_id),
            })
            if col_id in row_dict and row_dict[col_id]:
                row_dict[col_id] = f"{row_dict[col_id]} {txt}".strip()
            else:
                row_dict[col_id] = txt

        if r_i != hdr_row_idx:
            item_name = row_dict.get(2, "").strip()
            val_txt = row_dict.get(3, "").strip()
            if item_name or val_txt:
                assay_rows_struct.append({
                    "item": item_name,
                    "value": val_txt,
                    "unit": row_dict.get(4, "").strip(),
                    "ref_range": row_dict.get(5, "").strip(),
                    "method": row_dict.get(6, "").strip(),
                })

    return {
        "slope": round(slope, 6),
        "assay_header_row_idx": hdr_row_idx,
        "boxes": reconstructed,
        "assay_rows": assay_rows_struct,
        "patient_meta": patient_meta,
    }


def reconstructed_to_exam_text(reconstructed: Dict[str, Any]) -> str:
    """Format reconstructed lab-sheet tables into canonical key-value text for chronic_exam_analyzer."""
    lines: List[str] = []
    meta = reconstructed.get("patient_meta") or {}
    for mk, mv in meta.items():
        if mv:
            lines.append(f"{mk}: {mv}")
    for row in reconstructed.get("assay_rows") or []:
        item = (row.get("item") or "").strip()
        val = (row.get("value") or "").strip()
        unit = (row.get("unit") or "").strip()
        if item and val:
            lines.append(f"{item}: {val} {unit}".strip())
    return "\n".join(lines)
