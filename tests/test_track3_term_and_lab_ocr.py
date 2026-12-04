# -*- coding: utf-8 -*-
"""Offline unit & verification tests for Track 3 (CHIP-CDN Terminology + CMDD Lab OCR)."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from multimodal_ingest.lab_table_reconstructor import (  # noqa: E402
    reconstruct_lab_sheet,
    reconstructed_to_exam_text,
)
from ontology.fusion.clinical_term_normalizer import (  # noqa: E402
    STATE_OUT_PATH,
    canonicalize_clinical_surface,
    split_compound_diagnosis,
)
from scripts.prepare_external_benchmark_vault import MANIFEST_PATH, verify_vault  # noqa: E402
from skills.scripts.chronic_exam_analyzer import analyze_chronic_exam_report  # noqa: E402


class TestTrack3TermAndLabOCR(unittest.TestCase):
    def test_01_clinical_morphology_canonicalizer_and_splitter(self) -> None:
        c1 = canonicalize_clinical_surface("心功能4级(KILLIP分级)")
        self.assertIn("4级", c1)
        self.assertIn("killip", c1)
        self.assertEqual(canonicalize_clinical_surface("KillipIV级"), "killip4级")
        self.assertEqual(canonicalize_clinical_surface("II型糖尿病请结合临床？"), "2型糖尿病")

        parts = split_compound_diagnosis("2型糖尿病；原发性高血压3级、高尿酸血症")
        self.assertEqual(parts, ["2型糖尿病", "原发性高血压3级", "高尿酸血症"])

    def test_02_term_normalizer_state_respects_low_resource_budget(self) -> None:
        if not STATE_OUT_PATH.exists():
            self.skipTest("low_resource_term_normalizer.json not generated yet")
        state = json.loads(STATE_OUT_PATH.read_text(encoding="utf-8"))
        self.assertLessEqual(state["gold_labels_used"], 120)
        self.assertLess(state["label_ratio_pct"], 3.0)
        self.assertEqual(len(state["gray_zone_ledger"]), state["gold_labels_used"])

    def test_03_tilted_lab_sheet_deskew_and_three_zone_reconstruction(self) -> None:
        # Simulate camera tilt slope dy/dx = 0.045 (across 1800px width = 81px drop > row spacing 65px)
        k = 0.045
        raw_rows = [
            # Zone 0 top banner
            {"table_no": "0", "cell_row": "1", "cell_col": "0", "x": 230.0, "y": 180.0, "w": 170.0, "h": 40.0, "text": "报告时间："},
            {"table_no": "0", "cell_row": "2", "cell_col": "0", "x": 1340.0, "y": 180.0, "w": 320.0, "h": 40.0, "text": "报告类型：肾功能检查"},
            # Zone 1 patient grid
            {"table_no": "1", "cell_row": "1", "cell_col": "1", "x": 230.0, "y": 260.0, "w": 140.0, "h": 38.0, "text": "ID号："},
            {"table_no": "1", "cell_row": "1", "cell_col": "4", "x": 1800.0, "y": 260.0, "w": 160.0, "h": 38.0, "text": "采集时间："},
            {"table_no": "1", "cell_row": "2", "cell_col": "1", "x": 230.0, "y": 330.0, "w": 140.0, "h": 38.0, "text": "姓   名："},
            {"table_no": "1", "cell_row": "2", "cell_col": "4", "x": 1800.0, "y": 330.0, "w": 180.0, "h": 38.0, "text": "临床诊断："},
            # Zone 2 assay header (row 1)
            {"table_no": "2", "cell_row": "1", "cell_col": "2", "x": 350.0, "y": 540.0, "w": 180.0, "h": 40.0, "text": "项目名称"},
            {"table_no": "2", "cell_row": "1", "cell_col": "3", "x": 1020.0, "y": 540.0, "w": 140.0, "h": 40.0, "text": "结  果"},
            {"table_no": "2", "cell_row": "1", "cell_col": "4", "x": 1370.0, "y": 540.0, "w": 100.0, "h": 40.0, "text": "单位"},
            {"table_no": "2", "cell_row": "1", "cell_col": "5", "x": 1650.0, "y": 540.0, "w": 180.0, "h": 40.0, "text": "参考范围"},
            # Zone 2 assay row 2
            {"table_no": "2", "cell_row": "2", "cell_col": "1", "x": 225.0, "y": 605.0, "w": 40.0, "h": 38.0, "text": "1"},
            {"table_no": "2", "cell_row": "2", "cell_col": "2", "x": 360.0, "y": 605.0, "w": 220.0, "h": 38.0, "text": "血肌酐CREA"},
            {"table_no": "2", "cell_row": "2", "cell_col": "3", "x": 1020.0, "y": 605.0, "w": 120.0, "h": 38.0, "text": "138.30"},
            {"table_no": "2", "cell_row": "2", "cell_col": "4", "x": 1370.0, "y": 605.0, "w": 110.0, "h": 38.0, "text": "umol/L"},
            # Zone 2 assay row 3
            {"table_no": "2", "cell_row": "3", "cell_col": "1", "x": 225.0, "y": 670.0, "w": 40.0, "h": 38.0, "text": "2"},
            {"table_no": "2", "cell_row": "3", "cell_col": "2", "x": 360.0, "y": 670.0, "w": 200.0, "h": 38.0, "text": "糖GLU"},
            {"table_no": "2", "cell_row": "3", "cell_col": "3", "x": 1020.0, "y": 670.0, "w": 120.0, "h": 38.0, "text": "20.54"},
            {"table_no": "2", "cell_row": "3", "cell_col": "4", "x": 1370.0, "y": 670.0, "w": 110.0, "h": 38.0, "text": "mmol/L"},
            # Zone 0 footer
            {"table_no": "0", "cell_row": "3", "cell_col": "0", "x": 220.0, "y": 820.0, "w": 220.0, "h": 40.0, "text": "报告者签名："},
        ]
        tilted_input = []
        for idx, b in enumerate(raw_rows):
            tilted_input.append({
                "box_idx": idx,
                "x": b["x"],
                "y": b["y"] + k * b["x"],
                "width": b["w"],
                "height": b["h"],
                "text": b["text"],
            })

        rec = reconstruct_lab_sheet(tilted_input, enable_deskew=True, enable_zone_partition=True)
        self.assertAlmostEqual(rec["slope"], k, delta=0.005)
        pred_map = {b["box_idx"]: b for b in rec["boxes"]}
        for idx, gt in enumerate(raw_rows):
            self.assertEqual(pred_map[idx]["table_no"], gt["table_no"])
        self.assertEqual(
            [(r["item"], r["value"]) for r in rec["assay_rows"]],
            [("血肌酐CREA", "138.30"), ("糖GLU", "20.54")],
        )
        exam_txt = reconstructed_to_exam_text(rec)
        exam = analyze_chronic_exam_report(raw_text=exam_txt, role="patient")
        self.assertTrue(exam["ok"])
        self.assertEqual(exam["extracted_metrics"]["creatinine_umol_l"], 138.3)
        self.assertEqual(exam["extracted_metrics"]["fpg_mmol_l"], 20.54)
        self.assertIn("EMERG-HYPERGLYCEMIA", {a["code"] for a in exam["triage_and_referral_alerts"]["emergency_alerts"]})

    def test_04_hospital_lis_concat_codes_and_contraindications(self) -> None:
        lis_txt = (
            "*总蛋白Tp: 84.75 g/L\n"
            "尿酸UUA: 696.98 umom/L\n"
            "血肌酐CREA: 138.30 umol/L\n"
            "*总胆固醇TC: 4.17 mmol/L\n"
            "糖GLU: 20.54 mmol/L\n"
            "钾K+: 4.52 mmol/L\n"
        )
        res = analyze_chronic_exam_report(raw_text=lis_txt, role="patient")
        self.assertTrue(res["ok"])
        ext = res["extracted_metrics"]
        self.assertEqual(ext["fpg_mmol_l"], 20.54)
        self.assertEqual(ext["creatinine_umol_l"], 138.3)
        self.assertEqual(ext["uric_acid_umol_l"], 696.98)
        self.assertEqual(ext["tc_mmol_l"], 4.17)
        self.assertEqual(ext["potassium_mmol_l"], 4.52)
        contra_codes = {c["code"] for c in res["cross_condition_contraindications"]}
        self.assertIn("CONTRA-RENAL-HIGH-K-SALT", contra_codes)
        self.assertIn("CONTRA-HYPERURICEMIA-PURINE", contra_codes)

    def test_05_track3_report_assertions_and_vault_integrity(self) -> None:
        if MANIFEST_PATH.exists():
            ok, errs = verify_vault(MANIFEST_PATH, ROOT)
            self.assertTrue(ok, errs)
        rep_path = ROOT / "evaluation" / "track3_term_and_lab_ocr_report.json"
        if not rep_path.exists():
            self.skipTest("Track 3 benchmark report not generated yet")
        rep = json.loads(rep_path.read_text(encoding="utf-8"))
        self.assertTrue(rep["vault_verified"])
        self.assertFalse(rep["heldout_test_touched"])
        t3a = rep["track3a_chip_cdn"]
        self.assertLessEqual(t3a["max_label_budget"], 120)
        self.assertGreater(
            t3a["arm2_progressive_ours"][-1]["val_metrics"]["micro_f1"],
            t3a["arm0_baseline"]["micro_f1"],
        )
        self.assertGreater(
            t3a["arm2_progressive_ours"][-1]["val_metrics"]["micro_f1"],
            t3a["arm1_naive_random_fewshot"]["val_metrics"]["micro_f1"],
        )
        t3b = rep["track3b_cmdd_lab_ocr"]["stages"]
        self.assertGreater(t3b[-1]["overall_val"]["assay_tuple_f1"], t3b[0]["overall_val"]["assay_tuple_f1"])
        self.assertGreater(t3b[-1]["overall_val"]["lis_chronic_analyte_f1"], t3b[0]["overall_val"]["lis_chronic_analyte_f1"])
        live = rep.get("track3b_live_nexent_a2a") or {}
        if live and not live.get("skipped"):
            self.assertTrue(live.get("all_passed"))
            for c in live.get("cases") or []:
                self.assertEqual(c.get("ingest_mode"), "northbound_jpg_attachment")
                self.assertIsNone(c.get("minio_note"))
                self.assertTrue(c.get("passed"))


if __name__ == "__main__":
    unittest.main()
