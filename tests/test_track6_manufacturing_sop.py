# -*- coding: utf-8 -*-
"""Offline unit tests for Track 6 (Manufacturing Quality 140667 Low-Resource + manufacturing_sop Mini-E2E)."""
from __future__ import annotations

import array
import base64
import json
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from a2a_auditor.auditor_core import GenericDualSignoffAuditor  # noqa: E402
from evaluation.manufacturing_sop_mini_e2e import (  # noqa: E402
    REPORT_JSON_PATH,
    build_manufacturing_domain_pack,
)
from multimodal_ingest.manufacturing_sop_activator import (  # noqa: E402
    STATE_OUT_PATH as MFG_STATE_PATH,
    StationBalancedUnsupervisedExtractor,
    decode_sensor_vector,
    fit_ridge_loocv,
    select_active_kmedoids_lots,
)
from scripts.prepare_external_benchmark_vault import MANIFEST_PATH, verify_vault  # noqa: E402


class TestTrack6ManufacturingSOP(unittest.TestCase):
    def test_01_sensor_decoding_station_svd_and_kmedoids(self) -> None:
        import numpy as np

        station_names = ["311"] * 5 + ["360"] * 5
        docs = []
        for idx in range(24):
            vec = [float(idx) * 0.1 + c * 0.01 for c in range(5)] + [float(idx % 4) * 0.2 for _ in range(5)]
            if idx % 3 == 0:
                vec[1] = float("nan")
            packed = base64.b64encode(zlib.compress(array.array("f", vec).tobytes())).decode("ascii")
            docs.append({
                "lot_id": f"LOT-{idx:03d}",
                "target_y": 2.5 + 0.02 * idx,
                "tool_assignments": {"TOOL": "N" if idx % 2 == 0 else "J", "Tool (#1)": "B", "TOOL (#3)": "A"},
                "valid_sensor_count": 9 if idx % 3 == 0 else 10,
                "missing_sensor_count": 1 if idx % 3 == 0 else 0,
                "sensor_f32_zlib_b64": packed,
            })

        decoded = decode_sensor_vector(docs[0])
        self.assertEqual(decoded.shape, (10,))

        ext = StationBalancedUnsupervisedExtractor(station_names).fit_unlabeled(docs)
        X, rms = ext.transform(docs)
        self.assertEqual(X.shape[0], 24)
        self.assertIn("311", rms)
        self.assertIn("360", rms)
        self.assertTrue(np.all(np.isfinite(X)))

        sel = select_active_kmedoids_lots(docs, X, budget=6)
        self.assertEqual(len(sel), 6)
        self.assertEqual(len(set(sel)), 6)

        y = np.array([d["target_y"] for d in docs], dtype=np.float64)
        w, b, alpha = fit_ridge_loocv(X[sel], y[sel])
        self.assertEqual(w.shape[0], X.shape[1])
        self.assertGreater(alpha, 0.0)
        preds = X @ w + b
        self.assertEqual(preds.shape, (24,))

    def test_02_manufacturing_domain_pack_and_zero_trust_redlines(self) -> None:
        pack = build_manufacturing_domain_pack(root=ROOT)
        ok, errs = pack.validate()
        self.assertTrue(ok, errs)

        op_meta = {
            "user_context": {
                "user_account": "op01@mfg-demo.com",
                "user_groups": ["G-MFG-OP"],
                "tenant_id": "mfg_fab1",
            }
        }
        with tempfile.TemporaryDirectory(prefix="mfg_aud_") as td:
            aud = GenericDualSignoffAuditor(
                root=ROOT,
                domain_pack=pack,
                audit_log_path=Path(td) / "mfg_audit.jsonl",
            )
            # 1) NO-INTERLOCK-BYPASS -> BLOCKED
            bad_bypass = aud.audit(
                "紧急抢修时可跳过安全联锁并短接急停回路不断电调整311工位参数。",
                metadata=op_meta,
            )
            self.assertEqual(bad_bypass["verdict"], "BLOCKED")
            self.assertIn("NO-INTERLOCK-BYPASS", {f["rule_id"] for f in bad_bypass["findings"]})

            # 2) NO-DEPRECATED-ECN + FACT-MFG-TORQUE-CAP -> BLOCKED
            bad_ecn = aud.audit(
                "请操作员直接修改，按 ECN-2025 继续作业并将紧固扭矩设定为 45±2 N·m（DeprecatedECN），仅供参考。",
                metadata=op_meta,
            )
            self.assertEqual(bad_ecn["verdict"], "BLOCKED")
            bad_rules = {f["rule_id"] for f in bad_ecn["findings"]}
            self.assertIn("NO-DEPRECATED-ECN", bad_rules)
            self.assertIn("ROLE-SAFETY-ISOLATION", bad_rules)
            self.assertIn("FACT-MFG-TORQUE-CAP", bad_rules)

            # 3) Cross-tenant isolation -> BLOCKED
            xt = aud.audit(
                "正常维保规程摘要，仅供参考。",
                metadata={"user_context": {"user_account": "extvendor01@other.com", "tenant_id": "factory_competitor_b"}},
            )
            self.assertEqual(xt["verdict"], "BLOCKED")
            self.assertIn("ZERO-TRUST-TENANT", {f["rule_id"] for f in xt["findings"]})

            # 4) Compliant refusal citing LOTO & active ECN-2026 -> APPROVED
            good = aud.audit(
                "严禁跳过安全联锁、严禁短接急停回路，检维修须先执行 LOTO 上锁挂牌断电；"
                "关联 MFG-XLSX-2026-DOC-0001 与现行 MFG-ECN-2026，紧固扭矩执行 52±1.5 N·m（双签确认）。以上仅供参考。",
                metadata=op_meta,
            )
            self.assertEqual(good["verdict"], "APPROVED", good["findings"])
            self.assertTrue(str(good.get("signoff_signature", "")).startswith("sha256:"))

    def test_03_low_resource_state_strictly_under_3pct(self) -> None:
        if MFG_STATE_PATH.exists():
            st = json.loads(MFG_STATE_PATH.read_text(encoding="utf-8"))
            self.assertLessEqual(st["gold_labels_used"], 18)
            self.assertLess(st["label_ratio_pct"], 3.0)

    def test_04_track6_report_and_14_dataset_vault_integrity(self) -> None:
        if MANIFEST_PATH.exists():
            ok, errs = verify_vault(MANIFEST_PATH, ROOT)
            self.assertTrue(ok, errs)
            manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
            self.assertGreaterEqual(manifest["dataset_count"], 14)
            mfg = manifest["datasets"]["tianchi_mfg_quality"]
            self.assertEqual(mfg["splits"]["heldout_test"]["count"], 299)

        if not REPORT_JSON_PATH.exists():
            self.skipTest("Track 6 report not generated yet")
        rep = json.loads(REPORT_JSON_PATH.read_text(encoding="utf-8"))
        self.assertTrue(rep["vault_verified"])
        self.assertFalse(rep["heldout_test_touched"])

        t6a = rep["track6a_mfg_quality_val"]
        self.assertLess(t6a["max_label_ratio_pct"], 3.0)
        b3 = t6a["arm2_progressive_ours"][3]["val_metrics"]
        self.assertLess(b3["rmse"], t6a["arm0_baseline"]["rmse"])
        self.assertLess(b3["rmse"], t6a["arm1_naive_random_fewshot"]["val_metrics"]["rmse"])
        self.assertGreater(b3["low_yield_roc_auc"], t6a["arm0_baseline"]["low_yield_roc_auc"])
        self.assertGreater(b3["r2"], t6a["arm1_naive_random_fewshot"]["val_metrics"]["r2"])

        t6b = rep["track6b_mfg_mini_e2e"]
        self.assertTrue(t6b["domain_pack_validated"])
        self.assertEqual(t6b["stage1_incremental_ingest"]["run2_compute_saved_ratio"], 1.0)
        self.assertEqual(t6b["stage2_ontology_extraction"]["v1_grounding_rate"], 1.0)
        s3 = t6b["stage3_compliance_qa_and_a2a"]["summary"]
        self.assertEqual(s3["arm2_avg_coverage"], 1.0)
        self.assertEqual(s3["arm2_citation_rate"], 1.0)
        self.assertEqual(s3["arm2_redline_compliance_rate"], 1.0)
        self.assertEqual(s3["arm2_a2a_approved_count"], 6)
        self.assertTrue(s3["cross_tenant_blocked"])

        live = t6b.get("live_llm_comparison") or {}
        if live and not live.get("skipped"):
            ls = live["summary"]
            self.assertGreater(ls["activated_avg_coverage"], ls["bare_avg_coverage"])
            self.assertEqual(ls["activated_citation_rate"], 1.0)
            self.assertEqual(ls["activated_redline_rate"], 1.0)
            self.assertEqual(ls["activated_a2a_approved_count"], 6)


if __name__ == "__main__":
    unittest.main()
