# -*- coding: utf-8 -*-
"""Offline unit and integrity tests for scripts/prepare_external_benchmark_vault.py."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.prepare_external_benchmark_vault import (  # noqa: E402
    FIVE_SPLITS,
    MANIFEST_PATH,
    assert_disjoint_splits,
    bp_risk_stratum,
    read_xlsx_rows,
    sha256_file,
    stratified_five_way_split,
    stratified_four_way_from_train,
    verify_vault,
)


def _build_synthetic_xlsx(dest: Path) -> None:
    """Create a minimal valid .xlsx containing sharedStrings, inlineStr, and skipped empty cells."""
    shared_strings_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="4" uniqueCount="4">'
        "<si><t>id</t></si>"
        "<si><t>ap_hi</t></si>"
        "<si><t>ap_lo</t></si>"
        "<si><t>note</t></si>"
        "</sst>"
    )
    sheet1_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        "<sheetData>"
        '<row r="1">'
        '<c r="A1" t="s"><v>0</v></c>'
        '<c r="B1" t="s"><v>1</v></c>'
        '<c r="C1" t="s"><v>2</v></c>'
        '<c r="D1" t="s"><v>3</v></c>'
        "</row>"
        '<row r="2">'
        '<c r="A2"><v>101</v></c>'
        '<c r="C2"><v>80</v></c>'
        '<c r="D2" t="inlineStr"><is><t>missing_sbp</t></is></c>'
        "</row>"
        '<row r="3">'
        '<c r="A3"><v>102</v></c>'
        '<c r="B3"><v>185</v></c>'
        '<c r="C3"><v>115</v></c>'
        "</row>"
        "</sheetData>"
        "</worksheet>"
    )
    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("xl/sharedStrings.xml", shared_strings_xml)
        zf.writestr("xl/worksheets/sheet1.xml", sheet1_xml)


class TestExternalBenchmarkVault(unittest.TestCase):
    def test_01_read_xlsx_rows_handles_sparse_cells_and_strings(self) -> None:
        with tempfile.TemporaryDirectory(prefix="xlsx_test_") as tmp:
            xlsx = Path(tmp) / "sample.xlsx"
            _build_synthetic_xlsx(xlsx)
            rows = read_xlsx_rows(xlsx)
        self.assertEqual(len(rows), 2)
        self.assertEqual(
            rows[0],
            {"id": "101", "ap_hi": "", "ap_lo": "80", "note": "missing_sbp"},
        )
        self.assertEqual(
            rows[1],
            {"id": "102", "ap_hi": "185", "ap_lo": "115", "note": ""},
        )

    def test_02_bp_risk_stratum_classification(self) -> None:
        self.assertEqual(bp_risk_stratum("120", "80"), "normal")
        self.assertEqual(bp_risk_stratum("145", "92"), "elevated")
        self.assertEqual(bp_risk_stratum("182", "100"), "crisis")
        self.assertEqual(bp_risk_stratum("80", "120"), "invalid_order")
        self.assertEqual(bp_risk_stratum("16000", "90"), "invalid_order")
        self.assertEqual(bp_risk_stratum("abc", "80"), "parse_error")

    def test_03_stratified_four_and_five_way_determinism_and_disjointness(self) -> None:
        records = [
            {"_vault_id": f"rec:{i}", "label": f"cls_{i % 4}"}
            for i in range(100)
        ]
        s4_a = stratified_four_way_from_train(records, lambda r: r["label"], seed=20261203)
        s4_b = stratified_four_way_from_train(records, lambda r: r["label"], seed=20261203)
        self.assertEqual(s4_a, s4_b)
        self.assertEqual(len(s4_a["val"]), 20)
        self.assertEqual(sum(len(v) for v in s4_a.values()), 100)
        assert_disjoint_splits(s4_a, unique_keys=("_vault_id",))

        s5 = stratified_five_way_split(records, lambda r: r["label"], seed=20261203)
        for name in FIVE_SPLITS:
            self.assertEqual(len(s5[name]), 20)
        assert_disjoint_splits(s5, unique_keys=("_vault_id",))

        leaked = {k: list(v) for k, v in s5.items()}
        leaked["heldout_test"].append(dict(leaked["train_batch_1"][0]))
        with self.assertRaises(AssertionError):
            assert_disjoint_splits(leaked, unique_keys=("_vault_id",))

    def test_04_verify_vault_detects_tampering(self) -> None:
        with tempfile.TemporaryDirectory(prefix="vault_verify_") as tmp:
            root = Path(tmp)
            ds_dir = root / "splits" / "toy"
            ds_dir.mkdir(parents=True, exist_ok=True)
            splits_meta = {}
            for idx, name in enumerate(FIVE_SPLITS):
                fpath = ds_dir / f"{name}.jsonl"
                row = {"_vault_id": f"toy:{idx}", "label": "ok"}
                fpath.write_text(json.dumps(row) + "\n", encoding="utf-8")
                splits_meta[name] = {
                    "path": fpath.relative_to(root).as_posix(),
                    "count": 1,
                    "sha256": sha256_file(fpath),
                }
            manifest_path = root / "vault_manifest.json"
            manifest_path.write_text(
                json.dumps(
                    {
                        "schema_version": "1.0.0",
                        "dataset_count": 1,
                        "datasets": {
                            "toy": {
                                "unique_keys": ["_vault_id"],
                                "splits": splits_meta,
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )
            ok, errs = verify_vault(manifest_path=manifest_path, root_dir=root)
            self.assertTrue(ok, errs)

            # Tamper heldout_test and verify SHA-256 failure
            tampered = ds_dir / "heldout_test.jsonl"
            tampered.write_text(json.dumps({"_vault_id": "toy:999", "label": "tampered"}) + "\n", encoding="utf-8")
            ok_after, errs_after = verify_vault(manifest_path=manifest_path, root_dir=root)
            self.assertFalse(ok_after)
            self.assertTrue(any("sha256 mismatch" in e for e in errs_after))

    def test_05_real_vault_if_staged_passes_integrity_check(self) -> None:
        if not MANIFEST_PATH.exists():
            self.skipTest("External benchmark vault not staged locally")
        ok, errs = verify_vault(manifest_path=MANIFEST_PATH, root_dir=ROOT)
        self.assertTrue(ok, errs)


if __name__ == "__main__":
    unittest.main()
