#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build and verify the zero-leakage 5-way external benchmark vault.

Splits external public healthcare benchmarks into five physically isolated sets:
  - train_batch_1.jsonl / train_batch_2.jsonl / train_batch_3.jsonl (incremental training/tuning)
  - val.jsonl (validation for hyperparameter/threshold selection; aggregate metrics only)
  - heldout_test.jsonl (sealed blind test set locked by SHA-256 until final evaluation)

Anti-leakage rules:
  - CBLUE benchmarks have blank labels in official *_test files, so 100% of official
    labeled *_dev files are sealed as heldout_test, and official *_train files are
    stratified into val (20%) + train_batch_1/2/3 (26.7% / 26.7% / 26.6%).
  - CMDD lab-sheet OCR has identical stems in val.txt and test.txt (52 docs); those 52
    docs are sealed as heldout_test, and the 186 train.txt docs are split by document stem.
  - Structured chronic tabular benchmarks (20k + 70k) are stratified 5-way (20% each)
    across disease/outcome labels and blood-pressure anomaly/crisis flags.

Repository invariants (AGENTS.md / ci_guardrails.py):
  - All writes use pathlib.Path.write_text / Path.write_bytes exclusively.
  - Paths resolve via HTN_AGENT_ROOT / Path(__file__).resolve() with stdlib only.
"""
from __future__ import annotations

import argparse
import array
import base64
import csv
import hashlib
import io
import json
import math
import os
import random
import re
import zipfile
import zlib
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[1]).resolve()
VAULT_DIR = ROOT / "assets" / "external_benchmarks"
RAW_DIR = VAULT_DIR / "raw"
SPLITS_DIR = VAULT_DIR / "splits"
MANIFEST_PATH = VAULT_DIR / "vault_manifest.json"
README_PATH = VAULT_DIR / "README.md"

SEED = 20261203
FIVE_SPLITS = ("train_batch_1", "train_batch_2", "train_batch_3", "val", "heldout_test")
FOUR_TRAIN_SPLITS = ("val", "train_batch_1", "train_batch_2", "train_batch_3")
THREE_TRAIN_BATCHES = ("train_batch_1", "train_batch_2", "train_batch_3")


def sha256_bytes(data: bytes) -> str:
    """Compute hex SHA-256 digest of a byte buffer."""
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    """Compute hex SHA-256 digest of a file."""
    return sha256_bytes(path.read_bytes())


def _col_letters_to_index(cell_ref: str) -> int:
    """Convert Excel column reference (e.g. 'A1', 'AB12') to zero-based column index."""
    match = re.match(r"([A-Za-z]+)", cell_ref or "")
    if not match:
        return -1
    idx = 0
    for ch in match.group(1).upper():
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return idx - 1


def _extract_cell_text(cell: ET.Element, shared_strings: Sequence[str]) -> str:
    """Extract string value from an OOXML <c> element."""
    ctype = cell.attrib.get("t", "")
    v_el: Optional[ET.Element] = None
    is_el: Optional[ET.Element] = None
    for child in cell:
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "v":
            v_el = child
        elif tag == "is":
            is_el = child

    if ctype == "s" and v_el is not None and v_el.text is not None:
        idx = int(v_el.text)
        return shared_strings[idx] if 0 <= idx < len(shared_strings) else ""
    if ctype == "inlineStr" and is_el is not None:
        return "".join((el.text or "") for el in is_el.iter() if el.tag.rsplit("}", 1)[-1] == "t")
    if v_el is not None and v_el.text is not None:
        return v_el.text
    return ""


def read_xlsx_sheet_matrix(
    xlsx_source: Path | bytes,
    sheet_xml: str = "xl/worksheets/sheet1.xml",
) -> List[List[str]]:
    """Read a specific worksheet of an .xlsx file/buffer into a list of cell-text rows using stdlib only."""
    fp_or_path: Any = io.BytesIO(xlsx_source) if isinstance(xlsx_source, (bytes, bytearray)) else xlsx_source
    with zipfile.ZipFile(fp_or_path, "r") as zf:
        names = set(zf.namelist())
        shared_strings: List[str] = []
        if "xl/sharedStrings.xml" in names:
            with zf.open("xl/sharedStrings.xml") as ss_fp:
                for _, elem in ET.iterparse(ss_fp, events=("end",)):
                    if elem.tag.rsplit("}", 1)[-1] == "si":
                        shared_strings.append(
                            "".join((t.text or "") for t in elem.iter() if t.tag.rsplit("}", 1)[-1] == "t")
                        )
                        elem.clear()

        if sheet_xml not in names:
            sheet_candidates = sorted(
                n for n in names if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")
            )
            if not sheet_candidates:
                raise FileNotFoundError(f"No worksheet XML found inside {xlsx_source!r}")
            sheet_xml = sheet_candidates[0]

        rows: List[List[str]] = []
        with zf.open(sheet_xml) as ws_fp:
            for _, elem in ET.iterparse(ws_fp, events=("end",)):
                if elem.tag.rsplit("}", 1)[-1] != "row":
                    continue
                sparse: Dict[int, str] = {}
                seq_idx = 0
                for child in elem:
                    if child.tag.rsplit("}", 1)[-1] != "c":
                        continue
                    col_idx = _col_letters_to_index(child.attrib.get("r", ""))
                    if col_idx < 0:
                        col_idx = seq_idx
                    seq_idx = col_idx + 1
                    sparse[col_idx] = _extract_cell_text(child, shared_strings)
                elem.clear()
                if not sparse:
                    continue
                max_col = max(sparse.keys())
                row = [sparse.get(i, "") for i in range(max_col + 1)]
                if any(cell.strip() != "" for cell in row):
                    rows.append(row)
        return rows


def read_xlsx_rows(xlsx_path: Path) -> List[Dict[str, str]]:
    """Stream-parse the first populated worksheet of an .xlsx file using Python stdlib only."""
    matrix = read_xlsx_sheet_matrix(xlsx_path, sheet_xml="xl/worksheets/sheet1.xml")
    if not matrix:
        return []
    headers = [c.strip() or f"col_{i}" for i, c in enumerate(matrix[0])]
    rows: List[Dict[str, str]] = []
    for raw_row in matrix[1:]:
        if len(raw_row) > len(headers):
            headers.extend(f"col_{i}" for i in range(len(headers), len(raw_row)))
        row_dict = {headers[i]: (raw_row[i] if i < len(raw_row) else "") for i in range(len(headers))}
        if any(v != "" for v in row_dict.values()):
            rows.append(row_dict)
    return rows


def bp_risk_stratum(sbp_raw: Any, dbp_raw: Any) -> str:
    """Categorize blood pressure readings including invalid/inverted outliers and crisis thresholds."""
    try:
        sbp = float(str(sbp_raw).strip())
        dbp = float(str(dbp_raw).strip())
    except (TypeError, ValueError):
        return "parse_error"
    if sbp <= dbp or sbp > 300 or dbp < 30 or sbp < 40 or dbp > 200:
        return "invalid_order"
    if sbp >= 180 or dbp >= 110:
        return "crisis"
    if sbp >= 140 or dbp >= 90:
        return "elevated"
    return "normal"


def _group_by_stratum(
    items: Sequence[Dict[str, Any]],
    strat_key_fn: Callable[[Dict[str, Any]], str],
    rng: random.Random,
) -> List[List[Dict[str, Any]]]:
    """Deterministically group and shuffle records by stratification key."""
    buckets: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for item in items:
        buckets[str(strat_key_fn(item))].append(item)
    ordered_keys = sorted(buckets.keys())
    rng.shuffle(ordered_keys)
    grouped: List[List[Dict[str, Any]]] = []
    for key in ordered_keys:
        bucket = list(buckets[key])
        rng.shuffle(bucket)
        grouped.append(bucket)
    return grouped


def stratified_four_way_from_train(
    items: Sequence[Dict[str, Any]],
    strat_key_fn: Callable[[Dict[str, Any]], str],
    seed: int = SEED,
) -> Dict[str, List[Dict[str, Any]]]:
    """Split official training data into val (20%) and train_batch_1/2/3 (~26.7% each)."""
    rng = random.Random(seed)
    out: Dict[str, List[Dict[str, Any]]] = {name: [] for name in FOUR_TRAIN_SPLITS}
    val_cursor = 0
    batch_cursor = 0
    for bucket in _group_by_stratum(items, strat_key_fn, rng):
        for item in bucket:
            if val_cursor % 5 == 0:
                out["val"].append(item)
            else:
                out[THREE_TRAIN_BATCHES[batch_cursor % 3]].append(item)
                batch_cursor += 1
            val_cursor += 1
    return out


def stratified_five_way_split(
    items: Sequence[Dict[str, Any]],
    strat_key_fn: Callable[[Dict[str, Any]], str],
    seed: int = SEED,
) -> Dict[str, List[Dict[str, Any]]]:
    """Split full dataset evenly into 5 stratified 20% slices."""
    rng = random.Random(seed)
    out: Dict[str, List[Dict[str, Any]]] = {name: [] for name in FIVE_SPLITS}
    cursor = 0
    for bucket in _group_by_stratum(items, strat_key_fn, rng):
        for item in bucket:
            out[FIVE_SPLITS[cursor % 5]].append(item)
            cursor += 1
    return out


def assert_disjoint_splits(
    splits: Dict[str, List[Dict[str, Any]]],
    unique_keys: Iterable[str] = ("_vault_id",),
) -> None:
    """Assert pairwise disjointness and non-empty unique keys across all 5 splits."""
    for key in unique_keys:
        seen_by_split: Dict[str, set[str]] = {}
        for split_name, rows in splits.items():
            vals: set[str] = set()
            for r in rows:
                if key not in r or r[key] in (None, ""):
                    raise ValueError(f"Missing unique key {key!r} in split {split_name}")
                val = str(r[key])
                if val in vals:
                    raise ValueError(f"Duplicate key {key}={val!r} inside split {split_name}")
                vals.add(val)
            seen_by_split[split_name] = vals

        names = list(seen_by_split.keys())
        for i in range(len(names)):
            for j in range(i + 1, len(names)):
                overlap = seen_by_split[names[i]] & seen_by_split[names[j]]
                if overlap:
                    raise AssertionError(
                        f"Leakage detected on {key!r} between {names[i]} and {names[j]}: {len(overlap)} overlaps"
                    )


def _write_jsonl(path: Path, rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Serialize rows as UTF-8 JSONL via pathlib.Path.write_text and return digest metadata."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = "\n".join(json.dumps(r, ensure_ascii=False) for r in rows)
    if rows:
        payload += "\n"
    path.write_text(payload, encoding="utf-8")
    return {
        "path": path.relative_to(ROOT).as_posix(),
        "count": len(rows),
        "sha256": sha256_file(path),
    }


def _read_zip_json_or_jsonl(zf: zipfile.ZipFile, member: str) -> List[Dict[str, Any]]:
    raw_txt = zf.read(member).decode("utf-8-sig")
    if member.endswith(".jsonl"):
        return [json.loads(ln) for ln in raw_txt.splitlines() if ln.strip()]
    obj = json.loads(raw_txt)
    if not isinstance(obj, list):
        raise ValueError(f"Expected JSON list in {member}, got {type(obj).__name__}")
    return obj


def _extract_meta_bytes(zf: zipfile.ZipFile, member: str, dest: Path) -> str:
    dest.parent.mkdir(parents=True, exist_ok=True)
    data = zf.read(member)
    dest.write_bytes(data)
    return dest.relative_to(ROOT).as_posix()


def _tag_cblue_records(
    rows: Sequence[Dict[str, Any]],
    dataset_key: str,
    origin: str,
    id_field: Optional[str] = "id",
) -> List[Dict[str, Any]]:
    tagged: List[Dict[str, Any]] = []
    for idx, row in enumerate(rows):
        rec = dict(row)
        orig_id = rec.get(id_field) if id_field else None
        rec["_vault_id"] = f"{dataset_key}:{origin}:{idx}:{orig_id if orig_id is not None else idx}"
        rec["_source_split"] = origin
        tagged.append(rec)
    return tagged


def build_standard_cblue_dataset(
    key: str,
    zip_name: str,
    train_member: str,
    dev_member: str,
    strat_fn: Callable[[Dict[str, Any]], str],
    task: str,
    id_field: Optional[str] = "id",
    meta_members: Sequence[Tuple[str, str]] = (),
    auto_meta_suffixes: Sequence[str] = (),
) -> Dict[str, Any]:
    """Process a standard CBLUE ZIP archive with labeled train and dev files."""
    zip_path = RAW_DIR / zip_name
    with zipfile.ZipFile(zip_path, "r") as zf:
        train_rows = _tag_cblue_records(_read_zip_json_or_jsonl(zf, train_member), key, "train", id_field=id_field)
        dev_rows = _tag_cblue_records(_read_zip_json_or_jsonl(zf, dev_member), key, "dev", id_field=id_field)

        meta_files: List[str] = []
        meta_dir = SPLITS_DIR / key / "meta"
        for src_member, out_name in meta_members:
            if src_member in zf.namelist():
                meta_files.append(_extract_meta_bytes(zf, src_member, meta_dir / out_name))
        if auto_meta_suffixes:
            for idx, info in enumerate(zf.infolist()):
                if info.file_size > 0 and info.filename.lower().endswith(tuple(auto_meta_suffixes)):
                    ext = Path(info.filename).suffix.lower()
                    safe_name = f"reference_{idx}{ext}"
                    meta_files.append(_extract_meta_bytes(zf, info.filename, meta_dir / safe_name))

    splits = stratified_four_way_from_train(train_rows, strat_fn, seed=SEED)
    splits["heldout_test"] = dev_rows
    return _finalize_dataset(
        key=key,
        raw_files=[zip_path],
        task=task,
        split_strategy="official_dev_locked_as_heldout_test__official_train_stratified_val20_b123",
        strat_fn=strat_fn,
        splits=splits,
        unique_keys=("_vault_id",),
        meta_files=meta_files,
    )


def build_imcs_v2_dac() -> Dict[str, Any]:
    """Process IMCS-V2-DAC dialogue dict files into dialogue-level 5-way splits."""
    key = "imcs_v2_dac"
    zip_path = RAW_DIR / "IMCS-V2-DAC.zip"
    with zipfile.ZipFile(zip_path, "r") as zf:
        tr_dict = json.loads(zf.read("IMCS-V2-DAC/IMCS-V2_train.json").decode("utf-8"))
        dv_dict = json.loads(zf.read("IMCS-V2-DAC/IMCS-V2_dev.json").decode("utf-8"))
        meta_files = [
            _extract_meta_bytes(zf, "IMCS-V2-DAC/mappings.json", SPLITS_DIR / key / "meta" / "mappings.json")
        ]

    def _to_rows(mapping: Dict[str, Dict[str, Any]], origin: str) -> List[Dict[str, Any]]:
        rows: List[Dict[str, Any]] = []
        for dlg_id in sorted(mapping.keys()):
            rec = dict(mapping[dlg_id])
            rec["dialogue_id"] = dlg_id
            rec["_vault_id"] = f"{key}:{origin}:{dlg_id}"
            rec["_source_split"] = origin
            rows.append(rec)
        return rows

    train_rows = _to_rows(tr_dict, "train")
    dev_rows = _to_rows(dv_dict, "dev")
    strat_fn = lambda r: str(r.get("diagnosis") or "unknown")
    splits = stratified_four_way_from_train(train_rows, strat_fn, seed=SEED)
    splits["heldout_test"] = dev_rows
    return _finalize_dataset(
        key=key,
        raw_files=[zip_path],
        task="dialogue_act_and_symptom_intent",
        split_strategy="official_dev_locked_as_heldout_test__official_train_stratified_by_diagnosis",
        strat_fn=strat_fn,
        splits=splits,
        unique_keys=("_vault_id", "dialogue_id"),
        meta_files=meta_files,
    )


def build_cn_diabetes_qc() -> Dict[str, Any]:
    """Process CBLUE 4.0 CN-Diabetes-QC tab-delimited question classification files."""
    key = "cn_diabetes_qc"
    zip_path = RAW_DIR / "CN-Diabetes-QC.zip"
    with zipfile.ZipFile(zip_path, "r") as zf:
        cls_txt = zf.read("CN-Diabetes-QC/CN-Diabetes-QC_class.txt").decode("utf-8")
        label_map: Dict[str, str] = {}
        for ln in cls_txt.splitlines():
            parts = ln.strip().rsplit(None, 1)
            if len(parts) == 2:
                label_map[parts[1]] = parts[0].strip()

        def _parse_tsv_lines(member: str, origin: str) -> List[Dict[str, Any]]:
            raw_txt = zf.read(member).decode("utf-8-sig")
            rows: List[Dict[str, Any]] = []
            for idx, ln in enumerate(raw_txt.splitlines()):
                if not ln.strip():
                    continue
                query, label_id = ln.split("\t", 1)
                lid = label_id.strip()
                rows.append({
                    "_vault_id": f"{key}:{origin}:{idx}",
                    "_source_split": origin,
                    "query": query,
                    "label_id": lid,
                    "label_name": label_map.get(lid, lid),
                })
            return rows

        train_rows = _parse_tsv_lines("CN-Diabetes-QC/CN-Diabetes-QC_train.txt", "train")
        dev_rows = _parse_tsv_lines("CN-Diabetes-QC/CN-Diabetes-QC_dev.txt", "dev")
        meta_files = [
            _extract_meta_bytes(
                zf,
                "CN-Diabetes-QC/CN-Diabetes-QC_class.txt",
                SPLITS_DIR / key / "meta" / "CN-Diabetes-QC_class.txt",
            )
        ]

    strat_fn = lambda r: str(r.get("label_id", ""))
    splits = stratified_four_way_from_train(train_rows, strat_fn, seed=SEED)
    splits["heldout_test"] = dev_rows
    return _finalize_dataset(
        key=key,
        raw_files=[zip_path],
        task="diabetes_question_intent_classification",
        split_strategy="official_dev_locked_as_heldout_test__official_train_stratified_by_label",
        strat_fn=strat_fn,
        splits=splits,
        unique_keys=("_vault_id",),
        meta_files=meta_files,
    )


def build_cmdd_lab_ocr() -> Dict[str, Any]:
    """Process CMDD real medical lab-report images and table annotations by document stem."""
    key = "cmdd_lab_ocr"
    zip_path = RAW_DIR / "cmdd.zip"
    img_dir = SPLITS_DIR / key / "images"
    img_dir.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            if info.filename.startswith("cmdd/src_image/") and not info.filename.endswith("/"):
                dest = img_dir / Path(info.filename).name
                if not dest.exists() or dest.stat().st_size != info.file_size:
                    dest.write_bytes(zf.read(info.filename))

        labels_src = json.loads(zf.read("cmdd/labels_src.json").decode("utf-8"))
        train_stems = {
            re.sub(r"_t\d+$", "", Path(ln.split()[0]).stem)
            for ln in zf.read("cmdd/train.txt").decode("utf-8").splitlines()
            if ln.strip()
        }
        val_stems = {
            re.sub(r"_t\d+$", "", Path(ln.split()[0]).stem)
            for ln in zf.read("cmdd/val.txt").decode("utf-8").splitlines()
            if ln.strip()
        }

    if train_stems & val_stems:
        raise AssertionError(f"Unexpected CMDD train/val stem overlap: {len(train_stems & val_stems)}")

    train_docs: List[Dict[str, Any]] = []
    heldout_docs: List[Dict[str, Any]] = []
    for entry in labels_src:
        fname = entry["filename"]
        doc_stem = Path(fname).stem
        prefix = "scan" if doc_stem.startswith("scan_") else ("illu" if doc_stem.startswith("illu_") else "other")
        row = {
            "_vault_id": doc_stem,
            "doc_stem": doc_stem,
            "filename": fname,
            "image_relpath": f"assets/external_benchmarks/splits/{key}/images/{fname}",
            "class": entry.get("class", ""),
            "capture_type": prefix,
            "annotation_count": len(entry.get("annotations", [])),
            "annotations": entry.get("annotations", []),
        }
        if doc_stem in val_stems:
            row["_source_split"] = "official_val_eq_test"
            heldout_docs.append(row)
        elif doc_stem in train_stems:
            row["_source_split"] = "official_train"
            train_docs.append(row)
        else:
            raise ValueError(f"CMDD doc stem {doc_stem!r} missing from train.txt and val.txt")

    strat_fn = lambda r: f"{r.get('class', 'unk')}|{r.get('capture_type', 'other')}"
    splits = stratified_four_way_from_train(train_docs, strat_fn, seed=SEED)
    splits["heldout_test"] = heldout_docs
    return _finalize_dataset(
        key=key,
        raw_files=[zip_path],
        task="real_medical_lab_sheet_ocr_table_structure",
        split_strategy="official_52_val_test_doc_stems_locked_as_heldout__186_train_doc_stems_stratified_val20_b123",
        strat_fn=strat_fn,
        splits=splits,
        unique_keys=("_vault_id", "doc_stem"),
        extra_meta={"images_dir": f"assets/external_benchmarks/splits/{key}/images", "image_count": len(labels_src)},
    )


def build_chronic_patients_20k() -> Dict[str, Any]:
    """Process 20k chronic disease records CSV into stratified 5-way splits."""
    key = "chronic_patients_20k"
    csv_path = RAW_DIR / "chronic_patients.csv"
    with csv_path.open("r", encoding="utf-8-sig", newline="") as fp:
        raw_rows = list(csv.DictReader(fp))

    rows: List[Dict[str, Any]] = []
    for idx, r in enumerate(raw_rows):
        rec = dict(r)
        bp_flag = bp_risk_stratum(rec.get("bp_systolic"), rec.get("bp_diastolic"))
        rec["_vault_id"] = f"{key}:{idx}:{rec.get('patient_id', idx)}"
        rec["_bp_risk_stratum"] = bp_flag
        rows.append(rec)

    strat_fn = lambda r: f"{r.get('disease', 'unk')}|{r.get('_bp_risk_stratum', 'unk')}"
    splits = stratified_five_way_split(rows, strat_fn, seed=SEED)
    return _finalize_dataset(
        key=key,
        raw_files=[csv_path],
        task="chronic_disease_physiological_table_and_anomaly_audit",
        split_strategy="stratified_5way_20pct_each_by_disease_and_bp_risk_stratum",
        strat_fn=strat_fn,
        splits=splits,
        unique_keys=("_vault_id", "patient_id"),
    )


def build_cardio_bp_70k() -> Dict[str, Any]:
    """Process 70k cardiovascular clinical indicators XLSX into stratified 5-way splits."""
    key = "cardio_bp_70k"
    xlsx_path = RAW_DIR / "cardio_70k.xlsx"
    raw_rows = read_xlsx_rows(xlsx_path)

    rows: List[Dict[str, Any]] = []
    for idx, r in enumerate(raw_rows):
        rec = dict(r)
        bp_flag = bp_risk_stratum(rec.get("ap_hi"), rec.get("ap_lo"))
        rec["_vault_id"] = f"{key}:{idx}:{rec.get('id', idx)}"
        rec["_bp_risk_stratum"] = bp_flag
        rows.append(rec)

    strat_fn = lambda r: f"{r.get('cardio', 'unk')}|{r.get('_bp_risk_stratum', 'unk')}"
    splits = stratified_five_way_split(rows, strat_fn, seed=SEED)
    return _finalize_dataset(
        key=key,
        raw_files=[xlsx_path],
        task="cardiovascular_bp_lipid_glucose_anomaly_and_crisis_audit",
        split_strategy="stratified_5way_20pct_each_by_cardio_target_and_bp_risk_stratum",
        strat_fn=strat_fn,
        splits=splits,
        unique_keys=("_vault_id",),
    )


def _decode_zip_name(raw_name: str) -> str:
    """Decode macOS/UTF-8 filenames stored under CP437 ZIP headers."""
    try:
        return raw_name.encode("cp437").decode("utf-8")
    except Exception:
        return raw_name


def _parse_ccks2021_xlsx_annotations(xlsx_bytes: bytes) -> Tuple[List[Dict[str, str]], List[Dict[str, str]]]:
    """Parse CCKS2021 insurance contract sheet1 (heading hierarchy) and sheet2 (clause attribute-values)."""
    headings: List[Dict[str, str]] = []
    sheet1 = read_xlsx_sheet_matrix(xlsx_bytes, "xl/worksheets/sheet1.xml")
    for idx, row in enumerate(sheet1):
        c0 = row[0].strip() if len(row) > 0 else ""
        c1 = row[1].strip() if len(row) > 1 else ""
        if idx == 0 and ("标题" in c0 or "标题" in c1):
            continue
        if not c0 and not c1:
            continue
        headings.append({"no": c0, "title": c1})

    clauses: List[Dict[str, str]] = []
    sheet2 = read_xlsx_sheet_matrix(xlsx_bytes, "xl/worksheets/sheet2.xml")
    for idx, row in enumerate(sheet2):
        attr = row[0].strip() if len(row) > 0 else ""
        val = row[1].strip() if len(row) > 1 else ""
        if idx == 0 and ("属性" in attr or "标题" in attr) and "属性" in val:
            continue
        if not attr and not val:
            continue
        clauses.append({"attribute": attr, "value": val})
    return headings, clauses


def _extract_ccks2021_zip_docs(
    zip_path: Path,
    origin: str,
    doc_prefix: str,
    docs_dir: Path,
) -> List[Dict[str, Any]]:
    """Extract matched (pdf, txt, xlsx) real insurance contract documents from a CCKS2021 archive."""
    by_dir: Dict[str, List[Tuple[str, str, str, int]]] = defaultdict(list)
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            dec = _decode_zip_name(info.filename)
            if "__MACOSX" in dec:
                continue
            parts = dec.split("/")
            fname = parts[-1]
            if not fname or fname.startswith(".") or fname.startswith("~$"):
                continue
            ext = Path(fname).suffix.lower()
            if ext not in {".pdf", ".txt", ".xlsx"}:
                continue
            parent = "/".join(parts[:-1])
            by_dir[parent].append((ext, fname, info.filename, info.file_size))

        records: List[Dict[str, Any]] = []
        seq = 0
        for parent in sorted(by_dir.keys()):
            files = by_dir[parent]
            pdfs = [f for f in files if f[0] == ".pdf"]
            xlsxs = [f for f in files if f[0] == ".xlsx"]
            txts = [f for f in files if f[0] == ".txt"]
            if not pdfs or not xlsxs:
                continue

            triples: List[Tuple[Tuple[str, str, str, int], Tuple[str, str, str, int], Optional[Tuple[str, str, str, int]]]] = []
            if len(pdfs) == 1 and len(xlsxs) == 1:
                triples.append((pdfs[0], xlsxs[0], txts[0] if len(txts) == 1 else None))
            else:
                xlsx_by_stem = {Path(f[1]).stem.strip(): f for f in xlsxs}
                txt_by_stem = {Path(f[1]).stem.strip(): f for f in txts}
                for pdf_f in sorted(pdfs, key=lambda x: x[1]):
                    stem = Path(pdf_f[1]).stem.strip()
                    if stem in xlsx_by_stem:
                        triples.append((pdf_f, xlsx_by_stem[stem], txt_by_stem.get(stem)))

            parent_parts = [p for p in parent.split("/") if p]
            insurer = parent_parts[1] if len(parent_parts) >= 2 else "unknown"
            product_category = parent_parts[2] if len(parent_parts) >= 3 else "general"

            for pdf_f, xlsx_f, txt_f in triples:
                seq += 1
                doc_id = f"{doc_prefix}_{seq:03d}"
                pdf_dest = docs_dir / f"{doc_id}.pdf"
                if not pdf_dest.exists() or pdf_dest.stat().st_size != pdf_f[3]:
                    pdf_dest.write_bytes(zf.read(pdf_f[2]))

                txt_relpath = ""
                if txt_f is not None:
                    txt_dest = docs_dir / f"{doc_id}.txt"
                    if not txt_dest.exists() or txt_dest.stat().st_size != txt_f[3]:
                        txt_dest.write_bytes(zf.read(txt_f[2]))
                    txt_relpath = txt_dest.relative_to(ROOT).as_posix()

                headings, clauses = _parse_ccks2021_xlsx_annotations(zf.read(xlsx_f[2]))
                non_empty_clauses = sum(1 for c in clauses if c["value"])
                records.append({
                    "_vault_id": f"ccks2021_insurance_pdf:{origin}:{doc_id}",
                    "_source_split": origin,
                    "doc_id": doc_id,
                    "insurer": insurer,
                    "product_category": product_category,
                    "product_name": Path(xlsx_f[1]).stem.strip(),
                    "pdf_relpath": pdf_dest.relative_to(ROOT).as_posix(),
                    "layout_txt_relpath": txt_relpath,
                    "heading_count": len(headings),
                    "clause_count": len(clauses),
                    "non_empty_clause_count": non_empty_clauses,
                    "headings": headings,
                    "clauses": clauses,
                })
    return records


def build_ccks2021_insurance_pdf() -> Dict[str, Any]:
    """Process CCKS2021 low-resource real insurance contract PDFs into document-level 5-way splits."""
    key = "ccks2021_insurance_pdf"
    train_zip = RAW_DIR / "ccks2021_insurance_train.zip"
    val_zip = RAW_DIR / "ccks2021_insurance_val.zip"
    docs_dir = SPLITS_DIR / key / "docs"
    docs_dir.mkdir(parents=True, exist_ok=True)

    train_docs = _extract_ccks2021_zip_docs(train_zip, origin="official_train", doc_prefix="train", docs_dir=docs_dir)
    heldout_docs = _extract_ccks2021_zip_docs(val_zip, origin="official_val", doc_prefix="heldout", docs_dir=docs_dir)

    strat_fn = lambda r: str(r.get("insurer") or "unknown")
    splits = stratified_four_way_from_train(train_docs, strat_fn, seed=SEED)
    splits["heldout_test"] = heldout_docs
    return _finalize_dataset(
        key=key,
        raw_files=[train_zip, val_zip],
        task="real_insurance_pdf_low_resource_hierarchy_and_clause_ie",
        split_strategy="official_47_val_pdfs_locked_as_heldout__54_train_pdfs_stratified_by_insurer_val20_b123",
        strat_fn=strat_fn,
        splits=splits,
        unique_keys=("_vault_id", "doc_id"),
        extra_meta={
            "docs_dir": f"assets/external_benchmarks/splits/{key}/docs",
            "pdf_count": len(train_docs) + len(heldout_docs),
            "skipped_legacy_xls_count": 2,
        },
    )


def build_tianchi_mfg_quality() -> Dict[str, Any]:
    """Process Tianchi 140667 TFT-LCD manufacturing 5,954-col XLSX into 5-way zero-leakage splits."""
    key = "tianchi_mfg_quality"
    train_xlsx = RAW_DIR / "tianchi_mfg_140667_train.xlsx"
    test_a_xlsx = RAW_DIR / "tianchi_mfg_140667_test_a.xlsx"
    test_a_csv = RAW_DIR / "tianchi_mfg_140667_test_a_labels.csv"

    m_tr = read_xlsx_sheet_matrix(train_xlsx, "xl/worksheets/sheet1.xml")
    m_te = read_xlsx_sheet_matrix(test_a_xlsx, "xl/worksheets/sheet1.xml")
    lbl_map: Dict[str, float] = {}
    for row in csv.reader(test_a_csv.read_text(encoding="utf-8-sig").splitlines()):
        if len(row) >= 2 and row[0].strip():
            lbl_map[row[0].strip()] = float(row[1])

    hdr = m_tr[0]
    cat_names = {"TOOL", "Tool", "TOOL_ID", "Tool (#1)", "TOOL (#1)", "TOOL (#2)", "Tool (#2)", "Tool (#3)", "Tool (#4)", "OPERATION_ID", "Tool (#5)", "TOOL (#3)", "Chamber ID", "Chamber"}
    cat_indices: List[Tuple[int, str]] = []
    err_indices: List[int] = []
    sensor_indices: List[Tuple[int, str, str]] = []
    for ci in range(1, len(hdr) - 1):
        cname = hdr[ci].strip()
        if cname.startswith("ERROR:"):
            err_indices.append(ci)
        elif cname in cat_names or "TOOL" in cname.upper() or "CHAMBER" in cname.upper() or cname == "OPERATION_ID":
            cat_indices.append((ci, cname))
        else:
            st = cname[:3] if len(cname) >= 3 and cname[:3].isdigit() else "OTHER"
            sensor_indices.append((ci, cname, st))

    meta_dir = SPLITS_DIR / key / "meta"
    meta_dir.mkdir(parents=True, exist_ok=True)
    schema_meta_path = meta_dir / "sensor_schema.json"
    schema_meta = {
        "total_raw_columns": len(hdr),
        "categorical_slots": [{"col_idx": ci, "name": cname} for ci, cname in cat_indices],
        "error_formula_columns_dropped": len(err_indices),
        "clean_sensor_columns": [{"col_idx": ci, "name": cname, "station": st} for ci, cname, st in sensor_indices],
        "station_column_counts": dict(sorted(Counter(st for _, _, st in sensor_indices).items())),
    }
    schema_meta_path.write_text(json.dumps(schema_meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def _encode_rows(matrix_rows: Sequence[Sequence[str]], origin: str, has_inline_y: bool) -> List[Dict[str, Any]]:
        out_rows: List[Dict[str, Any]] = []
        seen_lots: set[str] = set()
        for r_idx, row in enumerate(matrix_rows):
            if not row:
                continue
            lot_id = str(row[0] or "").strip()
            if not lot_id or lot_id in seen_lots:
                continue
            if has_inline_y:
                try:
                    y_val = float(str(row[-1]).strip())
                except (ValueError, IndexError):
                    continue
            else:
                if lot_id not in lbl_map:
                    continue
                y_val = lbl_map[lot_id]
            seen_lots.add(lot_id)

            tools = {cname: (str(row[ci]).strip() if ci < len(row) else "") for ci, cname in cat_indices}
            err_nonempty = sum(1 for ci in err_indices if ci < len(row) and str(row[ci]).strip() != "")

            fvec = array.array("f")
            st_vals: Dict[str, List[float]] = defaultdict(list)
            st_miss: Counter[str] = Counter()
            valid_cnt = 0
            miss_cnt = 0
            for ci, _, st in sensor_indices:
                raw_v = str(row[ci]).strip() if ci < len(row) else ""
                if not raw_v:
                    fvec.append(float("nan"))
                    st_miss[st] += 1
                    miss_cnt += 1
                    continue
                try:
                    fv = float(raw_v)
                    if math.isfinite(fv):
                        fvec.append(fv)
                        st_vals[st].append(fv)
                        valid_cnt += 1
                    else:
                        fvec.append(float("nan"))
                        st_miss[st] += 1
                        miss_cnt += 1
                except ValueError:
                    fvec.append(float("nan"))
                    st_miss[st] += 1
                    miss_cnt += 1

            station_profiles: Dict[str, Dict[str, Any]] = {}
            for st in schema_meta["station_column_counts"]:
                vals = st_vals.get(st, [])
                if vals:
                    mu = sum(vals) / len(vals)
                    var = sum((v - mu) ** 2 for v in vals) / len(vals)
                    station_profiles[st] = {
                        "n_valid": len(vals),
                        "n_missing": int(st_miss.get(st, 0)),
                        "mean": round(mu, 6),
                        "std": round(math.sqrt(var), 6),
                        "min": round(min(vals), 6),
                        "max": round(max(vals), 6),
                    }
                else:
                    station_profiles[st] = {
                        "n_valid": 0,
                        "n_missing": int(st_miss.get(st, 0)),
                        "mean": None,
                        "std": None,
                        "min": None,
                        "max": None,
                    }

            packed_b64 = base64.b64encode(zlib.compress(fvec.tobytes(), level=6)).decode("ascii")
            out_rows.append({
                "_vault_id": f"{key}:{origin}:{r_idx}:{lot_id}",
                "_source_split": origin,
                "lot_id": lot_id,
                "target_y": round(y_val, 8),
                "tool_assignments": tools,
                "error_na_col_count": len(err_indices),
                "error_na_nonempty_cells": err_nonempty,
                "valid_sensor_count": valid_cnt,
                "missing_sensor_count": miss_cnt,
                "station_profiles": station_profiles,
                "sensor_f32_zlib_b64": packed_b64,
            })
        return out_rows

    train_docs = _encode_rows(m_tr[1:], origin="official_train", has_inline_y=True)
    heldout_docs = _encode_rows(m_te[1:], origin="official_test_a", has_inline_y=False)

    strat_fn = lambda r: f"{(r.get('tool_assignments') or {}).get('TOOL', 'unk')}|{round(float(r['target_y']) * 2.0) / 2.0:.1f}"
    splits = stratified_four_way_from_train(train_docs, strat_fn, seed=SEED)
    splits["heldout_test"] = heldout_docs
    return _finalize_dataset(
        key=key,
        raw_files=[train_xlsx, test_a_xlsx, test_a_csv],
        task="tft_lcd_multi_station_manufacturing_quality_and_anomaly",
        split_strategy="official_299_test_a_lots_locked_as_heldout__765_train_lots_stratified_by_tool_and_y_val20_b123",
        strat_fn=strat_fn,
        splits=splits,
        unique_keys=("_vault_id", "lot_id"),
        meta_files=[schema_meta_path.relative_to(ROOT).as_posix()],
        extra_meta={"sensor_dim": len(sensor_indices), "dropped_error_cols": len(err_indices)},
    )


def _finalize_dataset(
    key: str,
    raw_files: Sequence[Path],
    task: str,
    split_strategy: str,
    strat_fn: Callable[[Dict[str, Any]], str],
    splits: Dict[str, List[Dict[str, Any]]],
    unique_keys: Iterable[str],
    meta_files: Sequence[str] = (),
    extra_meta: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Verify split disjointness, write JSONL files, and return manifest metadata."""
    assert_disjoint_splits(splits, unique_keys=unique_keys)
    ds_dir = SPLITS_DIR / key
    split_meta: Dict[str, Dict[str, Any]] = {}
    total_count = 0
    for split_name in FIVE_SPLITS:
        rows = splits[split_name]
        total_count += len(rows)
        info = _write_jsonl(ds_dir / f"{split_name}.jsonl", rows)
        stratum_counts = Counter(str(strat_fn(r)) for r in rows)
        info["stratum_distinct_count"] = len(stratum_counts)
        if len(stratum_counts) <= 25:
            info["stratum_counts"] = dict(sorted(stratum_counts.items()))
        split_meta[split_name] = info

    raw_info = [
        {"path": p.relative_to(ROOT).as_posix(), "bytes": p.stat().st_size, "sha256": sha256_file(p)}
        for p in raw_files
    ]
    entry: Dict[str, Any] = {
        "dataset_key": key,
        "task": task,
        "split_strategy": split_strategy,
        "unique_keys": list(unique_keys),
        "total_records": total_count,
        "raw_files": raw_info,
        "meta_files": list(meta_files),
        "splits": split_meta,
    }
    if extra_meta:
        entry.update(extra_meta)
    return entry


def build_all() -> Dict[str, Any]:
    """Build all 12 external benchmarks and persist manifest + README."""
    datasets: Dict[str, Dict[str, Any]] = {}

    cblue_specs = [
        {
            "key": "kuake_qic",
            "zip_name": "KUAKE-QIC.zip",
            "train_member": "KUAKE-QIC/KUAKE-QIC_train.json",
            "dev_member": "KUAKE-QIC/KUAKE-QIC_dev.json",
            "strat_fn": lambda r: str(r.get("label", "")),
            "task": "medical_query_intent_classification",
        },
        {
            "key": "chip_cdn",
            "zip_name": "CHIP-CDN.zip",
            "train_member": "CHIP-CDN/CHIP-CDN_train.json",
            "dev_member": "CHIP-CDN/CHIP-CDN_dev.json",
            "strat_fn": lambda r: (
                f"{'multi' if ('##' in str(r.get('normalized_result', '')) or ',' in str(r.get('normalized_result', ''))) else 'single'}"
                f"_len{min(len(str(r.get('text', ''))) // 15, 2)}"
            ),
            "task": "clinical_diagnosis_terminology_normalization",
            "id_field": None,
            "auto_meta_suffixes": (".xlsx", ".tsv"),
        },
        {
            "key": "kuake_qtr",
            "zip_name": "KUAKE-QTR.zip",
            "train_member": "KUAKE-QTR/KUAKE-QTR_train.json",
            "dev_member": "KUAKE-QTR/KUAKE-QTR_dev.json",
            "strat_fn": lambda r: str(r.get("label", "")),
            "task": "query_title_retrieval_relevance",
        },
        {
            "key": "kuake_qqr",
            "zip_name": "KUAKE-QQR.zip",
            "train_member": "KUAKE-QQR/KUAKE-QQR_train.json",
            "dev_member": "KUAKE-QQR/KUAKE-QQR_dev.json",
            "strat_fn": lambda r: str(r.get("label", "")),
            "task": "query_query_semantic_equivalence",
        },
        {
            "key": "cmeie_v2",
            "zip_name": "CMeIE-V2.zip",
            "train_member": "CMeIE-V2/CMeIE-V2_train.jsonl",
            "dev_member": "CMeIE-V2/CMeIE-V2_dev.jsonl",
            "strat_fn": lambda r: str((r.get("spo_list") or [{}])[0].get("predicate", "empty")),
            "task": "medical_relation_spo_extraction",
            "id_field": None,
            "meta_members": (("CMeIE-V2/53_schemas.json", "53_schemas.json"),),
        },
        {
            "key": "cmeee_v2",
            "zip_name": "CMeEE-V2.zip",
            "train_member": "CMeEE-V2/CMeEE-V2_train.json",
            "dev_member": "CMeEE-V2/CMeEE-V2_dev.json",
            "strat_fn": lambda r: str((r.get("entities") or [{}])[0].get("type", "empty")),
            "task": "medical_named_entity_recognition",
            "id_field": None,
        },
        {
            "key": "text2dt",
            "zip_name": "Text2DT.zip",
            "train_member": "Text2DT/Text2DT_train.json",
            "dev_member": "Text2DT/Text2DT_dev.json",
            "strat_fn": lambda r: f"nodes_{min(len(r.get('tree') or []), 6)}",
            "task": "clinical_guideline_decision_tree_extraction",
            "id_field": None,
        },
    ]

    for spec in cblue_specs:
        entry = build_standard_cblue_dataset(**spec)
        datasets[entry["dataset_key"]] = entry

    builders: List[Callable[[], Dict[str, Any]]] = [
        build_imcs_v2_dac,
        build_cn_diabetes_qc,
        build_cmdd_lab_ocr,
        build_chronic_patients_20k,
        build_cardio_bp_70k,
    ]
    if (RAW_DIR / "ccks2021_insurance_train.zip").exists() and (RAW_DIR / "ccks2021_insurance_val.zip").exists():
        builders.append(build_ccks2021_insurance_pdf)
    if (
        (RAW_DIR / "tianchi_mfg_140667_train.xlsx").exists()
        and (RAW_DIR / "tianchi_mfg_140667_test_a.xlsx").exists()
        and (RAW_DIR / "tianchi_mfg_140667_test_a_labels.csv").exists()
    ):
        builders.append(build_tianchi_mfg_quality)

    for builder in builders:
        entry = builder()
        datasets[entry["dataset_key"]] = entry

    manifest: Dict[str, Any] = {
        "schema_version": "1.0.0",
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "seed": SEED,
        "access_policy": {
            "train_batch_1": "Unlocked for Batch 1 feature learning and rule/synonym induction",
            "train_batch_2": "Unlocked sequentially after Batch 1 validation acceptance",
            "train_batch_3": "Unlocked sequentially after Batch 2 validation acceptance (subject to early stopping)",
            "val": "Aggregate metrics and confusion matrix only; NEVER inspect sample rows or tune rules directly on val text",
            "heldout_test": "SEALED until final pre-submission evaluation; single final run only",
        },
        "dataset_count": len(datasets),
        "datasets": datasets,
    }
    MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST_PATH.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    README_PATH.write_text(_render_readme(manifest), encoding="utf-8")
    return manifest


def _render_readme(manifest: Dict[str, Any]) -> str:
    lines = [
        "# 外部公开医疗评测基准仓库（Zero-Leakage 5-Way Vault）",
        "",
        f"- **随机种子**：`{manifest['seed']}`",
        f"- **生成时间**：`{manifest['generated_at']}`",
        "- **目录策略**：原始压缩包（`raw/`）与切分后数据集（`splits/`）已纳入 `.gitignore`，本说明与 [vault_manifest.json](vault_manifest.json) 留仓跟踪 SHA-256 与规模台账。",
        "",
        "## 防泄漏数据访问铁律",
        "",
        "1. **`train_batch_1` → `train_batch_2` → `train_batch_3`**：严格按批次顺序解锁用于轻量模型训练与词表/阈值归纳。",
        "2. **`val`**：每轮仅查看整体指标（Accuracy/Macro-F1/Recall/错漏率），**严禁人工或脚本读取样本正文并针对性抄写规则**。",
        "3. **`heldout_test`**：全程 SHA-256 封存，留到封版前只执行**唯一一次**最终泛化评测。",
        "",
        "## 数据集与五分切分台账",
        "",
        "| 数据集 Key | 任务方向 | 总样本 | Batch 1 | Batch 2 | Batch 3 | Val | Held-out Test |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for key, ds in manifest["datasets"].items():
        sp = ds["splits"]
        lines.append(
            f"| `{key}` | `{ds['task']}` | {ds['total_records']} | "
            f"{sp['train_batch_1']['count']} | {sp['train_batch_2']['count']} | "
            f"{sp['train_batch_3']['count']} | {sp['val']['count']} | {sp['heldout_test']['count']} |"
        )
    lines.extend([
        "",
        "## 校验命令",
        "",
        "```bash",
        "python3 scripts/prepare_external_benchmark_vault.py --verify-vault",
        "```",
        "",
    ])
    return "\n".join(lines)


def verify_vault(manifest_path: Path = MANIFEST_PATH, root_dir: Path = ROOT) -> Tuple[bool, List[str]]:
    """Verify SHA-256 checksums, counts, and pairwise split disjointness without printing samples."""
    errors: List[str] = []
    if not manifest_path.exists():
        return False, [f"Missing manifest: {manifest_path}"]
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    datasets = manifest.get("datasets") or {}
    if not datasets:
        return False, ["Manifest contains zero datasets"]

    for ds_key, ds in datasets.items():
        unique_keys = ds.get("unique_keys") or ["_vault_id"]
        seen: Dict[str, Dict[str, set[str]]] = {uk: {} for uk in unique_keys}
        for split_name in FIVE_SPLITS:
            meta = (ds.get("splits") or {}).get(split_name)
            if not meta:
                errors.append(f"{ds_key}: missing split metadata for {split_name}")
                continue
            fpath = root_dir / meta["path"]
            if not fpath.exists():
                errors.append(f"{ds_key}/{split_name}: missing file {meta['path']}")
                continue
            actual_sha = sha256_file(fpath)
            if actual_sha != meta["sha256"]:
                errors.append(
                    f"{ds_key}/{split_name}: sha256 mismatch (expected {meta['sha256'][:12]}, got {actual_sha[:12]})"
                )
            lines = [ln for ln in fpath.read_text(encoding="utf-8").splitlines() if ln.strip()]
            if len(lines) != meta["count"]:
                errors.append(f"{ds_key}/{split_name}: count mismatch (expected {meta['count']}, got {len(lines)})")
                continue
            for uk in unique_keys:
                seen[uk][split_name] = set()
            for ln in lines:
                obj = json.loads(ln)
                for uk in unique_keys:
                    val = obj.get(uk)
                    if val in (None, ""):
                        errors.append(f"{ds_key}/{split_name}: record missing unique key {uk!r}")
                    else:
                        sval = str(val)
                        if sval in seen[uk][split_name]:
                            errors.append(f"{ds_key}/{split_name}: duplicate {uk!r} within split")
                        seen[uk][split_name].add(sval)

        for uk, per_split in seen.items():
            snames = list(per_split.keys())
            for i in range(len(snames)):
                for j in range(i + 1, len(snames)):
                    overlap = per_split[snames[i]] & per_split[snames[j]]
                    if overlap:
                        errors.append(
                            f"{ds_key}: overlap on {uk!r} between {snames[i]} and {snames[j]} ({len(overlap)} rows)"
                        )
    return len(errors) == 0, errors


def main() -> int:
    parser = argparse.ArgumentParser(description="Build or verify the 5-way external benchmark vault.")
    parser.add_argument(
        "--verify-vault",
        action="store_true",
        help="Verify SHA-256 digests and split disjointness of existing vault without modifying files.",
    )
    args = parser.parse_args()

    if args.verify_vault:
        ok, errs = verify_vault()
        if not ok:
            print(f"[verify-vault] FAIL ({len(errs)} error(s)):")
            for err in errs:
                print(f"  - {err}")
            return 1
        manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        print(f"[verify-vault] PASS: {manifest['dataset_count']} datasets verified (0 overlaps, all SHA-256 intact).")
        return 0

    manifest = build_all()
    print(f"[prepare-vault] Built {manifest['dataset_count']} datasets (seed={manifest['seed']}).")
    for key, ds in manifest["datasets"].items():
        sp = ds["splits"]
        print(
            f"  - {key}: total={ds['total_records']} | "
            f"b1={sp['train_batch_1']['count']} b2={sp['train_batch_2']['count']} "
            f"b3={sp['train_batch_3']['count']} val={sp['val']['count']} "
            f"heldout={sp['heldout_test']['count']} | "
            f"heldout_sha={sp['heldout_test']['sha256'][:12]}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
