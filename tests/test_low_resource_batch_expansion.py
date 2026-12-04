# -*- coding: utf-8 -*-
"""Offline unit & verification tests for low-resource batch-progressive expansion."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.prepare_external_benchmark_vault import MANIFEST_PATH, verify_vault  # noqa: E402
from skills.scripts.bp_record_analyzer import analyze_bp_records  # noqa: E402
from skills.scripts.chronic_exam_analyzer import analyze_chronic_exam_report  # noqa: E402
from skills.scripts.triage_and_clarify import triage_user_query  # noqa: E402


def _make_bp_xlsx(dest: Path) -> None:
    """Create minimal synthetic .xlsx with ap_hi / ap_lo headers for stdlib fallback verification."""
    ss_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="3" uniqueCount="3">'
        "<si><t>visit_date</t></si>"
        "<si><t>ap_hi</t></si>"
        "<si><t>ap_lo</t></si>"
        "</sst>"
    )
    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        "<sheetData>"
        '<row r="1">'
        '<c r="A1" t="s"><v>0</v></c>'
        '<c r="B1" t="s"><v>1</v></c>'
        '<c r="C1" t="s"><v>2</v></c>'
        "</row>"
        '<row r="2">'
        '<c r="A2" t="inlineStr"><is><t>2026-12-01</t></is></c>'
        '<c r="B2"><v>186</v></c>'
        '<c r="C2"><v>112</v></c>'
        "</row>"
        '<row r="3">'
        '<c r="A3" t="inlineStr"><is><t>2026-12-02</t></is></c>'
        '<c r="B3"><v>15</v></c>'
        '<c r="C3"><v>80</v></c>'
        "</row>"
        "</sheetData>"
        "</worksheet>"
    )
    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("xl/sharedStrings.xml", ss_xml)
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)


class TestLowResourceBatchExpansion(unittest.TestCase):
    def test_01_model_bundle_enforces_strict_label_scarcity_budget(self) -> None:
        model_path = ROOT / "skills" / "low_resource_intent_model.json"
        self.assertTrue(model_path.exists(), "Missing exported low_resource_intent_model.json")
        bundle = json.loads(model_path.read_text(encoding="utf-8"))
        kuake = bundle["models"]["kuake_qic"]
        diab = bundle["models"]["cn_diabetes_qc"]
        self.assertLessEqual(kuake["gold_labels_used"], 165)
        self.assertLess(kuake["label_ratio_pct"], 3.0)
        self.assertLessEqual(diab["gold_labels_used"], 108)
        self.assertLess(diab["label_ratio_pct"], 3.0)

    def test_02_benchmark_report_verifies_os_afic_beats_zero_label_and_random(self) -> None:
        rep_path = ROOT / "evaluation" / "low_resource_batch_expansion_report.json"
        if not rep_path.exists():
            self.skipTest("Benchmark report not generated yet")
        rep = json.loads(rep_path.read_text(encoding="utf-8"))
        self.assertTrue(rep["vault_verified"])
        self.assertFalse(rep["heldout_test_touched"])

        for tk in ("kuake_qic", "cn_diabetes_qc"):
            ds = rep["track1_os_afic_triage"]["tasks"][tk]
            a0 = ds["arm0_zero_label_ontology"]
            a1 = ds["arm1_naive_random_fewshot"][-1]["val_metrics"]
            a2_best = max(ds["arm2_os_afic_progressive"][1:], key=lambda s: s["val_metrics"]["macro_f1"])["val_metrics"]
            self.assertGreater(a2_best["macro_f1"], a0["macro_f1"], f"{tk}: OS-AFIC must beat Arm0")
            self.assertGreater(a2_best["macro_f1"], a1["macro_f1"], f"{tk}: OS-AFIC must beat Random Few-Shot")
            self.assertGreater(a2_best["accuracy"], a1["accuracy"], f"{tk}: OS-AFIC accuracy must beat Random")

        t2_stages = rep["track2_deterministic_sandbox"]["stages"]
        self.assertEqual(len(t2_stages), 4)
        self.assertGreater(t2_stages[-1]["composite_audit_score"], t2_stages[0]["composite_audit_score"])
        self.assertGreaterEqual(t2_stages[-1]["composite_audit_score"], 0.99)

    def test_03_triage_isolated_python_minus_i_uses_embedded_weights(self) -> None:
        with tempfile.TemporaryDirectory(prefix="triage_iso_") as tmp:
            dst = Path(tmp) / "triage_and_clarify.py"
            shutil.copy(ROOT / "skills" / "scripts" / "triage_and_clarify.py", dst)
            proc = subprocess.run(
                [sys.executable, "-I", str(dst), "--query", "血糖偏高可以吃红薯吗", "--profile", "medical"],
                cwd=tmp,
                capture_output=True,
                text=True,
                timeout=15,
                check=True,
            )
        out = json.loads(proc.stdout)
        self.assertNotIn("error", out)
        self.assertIn("low_resource_intent", out)
        lr = out["low_resource_intent"]
        self.assertEqual(lr["label_scarcity_meta"]["method"], "OS-AFIC")
        self.assertLess(lr["label_scarcity_meta"]["kuake_label_ratio_pct"], 3.0)
        self.assertGreater(lr["kuake_confidence"], 0.0)
        self.assertGreater(lr["diabetes_qc_confidence"], 0.0)

        # Ensure non-medical routes remain untouched
        r_gov = triage_user_query("我想办居住证需要什么材料", profile_name="gov_affairs", role="citizen", root=ROOT)
        self.assertEqual(r_gov["route"], "CLARIFY_FIRST")
        self.assertNotIn("low_resource_intent", r_gov)

    def test_04_bp_analyzer_aliases_outlier_subtypes_and_stdlib_xlsx(self) -> None:
        csv_txt = (
            "visit_date,bp_systolic,bp_diastolic\n"
            "2026-12-01,185,112\n"
            "2026-12-02,-120,80\n"
            "2026-12-03,15,20\n"
            "2026-12-04,14020,90\n"
            "2026-12-05,19.5,12.2\n"
        )
        res = analyze_bp_records(raw_text=csv_txt)
        self.assertTrue(res["ok"])
        self.assertTrue(res["crisis_alert"])
        self.assertEqual(res["n_valid"], 1)
        flags = [r["flag"] for r in res["suspicious_records"]]
        self.assertEqual(flags.count("PHYSIOLOGICAL_OUTLIER"), 3)
        self.assertEqual(flags.count("UNIT_KPA_SUSPECT"), 1)
        subtypes = {r.get("outlier_subtype") for r in res["suspicious_records"] if r["flag"] == "PHYSIOLOGICAL_OUTLIER"}
        self.assertEqual(subtypes, {"NEGATIVE_OR_ZERO", "PULSE_PRESSURE_INVERTED", "EXTREME_SCALE_TYPO"})

        # Verify isolated stdlib .xlsx reading (even when openpyxl is blocked)
        with tempfile.TemporaryDirectory(prefix="bp_xlsx_iso_") as tmp:
            tmp_path = Path(tmp)
            shutil.copy(ROOT / "skills" / "scripts" / "bp_record_analyzer.py", tmp_path / "bp_record_analyzer.py")
            xlsx_path = tmp_path / "bp_sample.xlsx"
            _make_bp_xlsx(xlsx_path)
            proc = subprocess.run(
                [sys.executable, "-I", str(tmp_path / "bp_record_analyzer.py"), "--file", str(xlsx_path)],
                cwd=tmp,
                capture_output=True,
                text=True,
                timeout=15,
                check=True,
            )
        xlsx_out = json.loads(proc.stdout)
        self.assertTrue(xlsx_out["ok"])
        self.assertTrue(xlsx_out["crisis_alert"])
        self.assertEqual(xlsx_out["n_suspicious"], 1)
        self.assertEqual(xlsx_out["suspicious_records"][0]["outlier_subtype"], "PULSE_PRESSURE_INVERTED")

    def test_05_chronic_exam_mgdl_physics_and_crisis_detection(self) -> None:
        # 324 mg/dL = 18.0 mmol/L (>=16.7 hyperglycemic crisis); 255 mg/dL = 6.59 mmol/L (>=6.2 high TC)
        text = (
            "age: 58\n"
            "gender: Female\n"
            "height_cm: 160\n"
            "weight_kg: 76\n"
            "bp_systolic: 184\n"
            "bp_diastolic: 112\n"
            "cholesterol_mg_dl: 255\n"
            "blood_sugar_mg_dl: 324\n"
        )
        res = analyze_chronic_exam_report(raw_text=text, role="patient")
        self.assertTrue(res["ok"])
        emerg_codes = {a["code"] for a in res["triage_and_referral_alerts"]["emergency_alerts"]}
        self.assertIn("EMERG-BP-CRISIS", emerg_codes)
        self.assertIn("EMERG-HYPERGLYCEMIA", emerg_codes)
        self.assertIn("unit_conversions", res)
        metrics_conv = {c["metric"]: c["converted_mmol_l"] for c in res["unit_conversions"]}
        self.assertAlmostEqual(metrics_conv["fpg_mmol_l"], 18.0, places=2)
        self.assertAlmostEqual(metrics_conv["tc_mmol_l"], 6.59, places=2)
        abn = {a["metric"]: a["level"] for a in res["abnormal_findings"]}
        self.assertEqual(abn.get("总胆固醇(TC)"), "HIGH")
        self.assertEqual(abn.get("BMI"), "HIGH")

        # Hypoglycemia check: 65 mg/dL = 3.61 mmol/L (<3.9)
        res_hypo = analyze_chronic_exam_report(raw_text="blood_sugar_mg_dl: 65\nbp_systolic: 122\nbp_diastolic: 78", role="patient")
        emerg_hypo = {a["code"] for a in res_hypo["triage_and_referral_alerts"]["emergency_alerts"]}
        self.assertIn("EMERG-HYPOGLYCEMIA", emerg_hypo)

    def test_06_vault_integrity_remains_sealed(self) -> None:
        if not MANIFEST_PATH.exists():
            self.skipTest("External benchmark vault not staged locally")
        ok, errs = verify_vault(MANIFEST_PATH, ROOT)
        self.assertTrue(ok, errs)


if __name__ == "__main__":
    unittest.main()
