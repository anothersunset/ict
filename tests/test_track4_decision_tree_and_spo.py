# -*- coding: utf-8 -*-
"""Offline unit & integrity tests for Track 4 (Text2DT Decision Tree + CMeIE-V2 53-Schema SPO)."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ontology.extraction.clinical_decision_tree_extractor import (  # noqa: E402
    STATE_OUT_PATH as DT_STATE_PATH,
    is_valid_binary_decision_tree,
    validate_and_repair_decision_tree,
)
from ontology.extraction.low_resource_spo_extractor import (  # noqa: E402
    STATE_OUT_PATH as SPO_STATE_PATH,
    apply_schema_and_verbatim_gate,
    load_cmeie_53_schemas,
)
from scripts.prepare_external_benchmark_vault import MANIFEST_PATH, verify_vault  # noqa: E402


class TestTrack4DecisionTreeAndSPO(unittest.TestCase):
    def test_01_binary_decision_tree_validator_and_structural_repair(self) -> None:
        valid_cd = [
            {"role": "C", "triples": [["高血压患者", "临床表现", "收缩压≥180"]], "logical_rel": "null"},
            {"role": "D", "triples": [["高血压患者", "治疗方案", "立即转诊"]], "logical_rel": "null"},
            {"role": "D", "triples": [], "logical_rel": "null"},
        ]
        self.assertTrue(is_valid_binary_decision_tree(valid_cd))
        # Missing trailing else leaf -> invalid before repair, valid after repair
        broken = valid_cd[:2]
        self.assertFalse(is_valid_binary_decision_tree(broken))

        src = "高血压患者@若收缩压≥180，应立即转诊；禁止自行使用氨氯地平加量，禁用利血平。"
        raw_with_hallucination = [
            {
                "role": "C",
                "triples": [
                    ["患者", "症状", "收缩压≥180"],
                    ["患者", "临床表现", "虚构的脑出血症状"],
                ],
                "logical_rel": "and",
            },
            {
                "role": "D",
                "triples": [
                    ["患者", "疗法", "立即转诊"],
                    ["患者", "禁用药", "利血平"],
                ],
                "logical_rel": "null",
            },
        ]
        repaired, stats = validate_and_repair_decision_tree(
            raw_with_hallucination,
            source_text=src,
            apply_verbatim_gate=True,
            apply_structural_repair=True,
        )
        self.assertTrue(is_valid_binary_decision_tree(repaired))
        self.assertEqual(stats["hallucinations_dropped"], 1)
        self.assertEqual(len(repaired), 3)
        self.assertEqual(repaired[0]["triples"], [["高血压患者", "临床表现", "收缩压≥180"]])
        self.assertEqual(repaired[0]["logical_rel"], "null")
        self.assertEqual(repaired[1]["logical_rel"], "and")
        self.assertEqual(repaired[2], {"role": "D", "triples": [], "logical_rel": "null"})

    def test_02_cmeie_53_schemas_and_verbatim_anti_hallucination_gate(self) -> None:
        schemas = load_cmeie_53_schemas()
        self.assertEqual(len(schemas), 53)
        valid_preds = {s["predicate"] for s in schemas}
        self.assertIn("临床表现", valid_preds)
        self.assertIn("药物治疗", valid_preds)
        self.assertIn("同义词", valid_preds)

        src = "慢性阻塞性肺疾病（COPD）常见临床表现为慢性咳嗽、咳痰，常用药物治疗包括沙丁胺醇。"
        raw = [
            {"subject": "慢性阻塞性肺疾病", "predicate": "同义词", "object": "COPD"},
            {"subject": "慢性阻塞性肺疾病", "predicate": "临床表现", "object": "慢性咳嗽"},
            {"subject": "慢性阻塞性肺疾病", "predicate": "非法关系", "object": "咳痰"},
            {"subject": "慢性阻塞性肺疾病", "predicate": "药物治疗", "object": "虚构特效药XYZ"},
        ]
        kept, stats = apply_schema_and_verbatim_gate(
            raw, src, valid_preds, apply_schema_gate=True, apply_verbatim_gate=True
        )
        self.assertEqual(len(kept), 2)
        self.assertEqual(stats["invalid_schema_rejected"], 1)
        self.assertEqual(stats["non_verbatim_rejected"], 1)

    def test_03_low_resource_state_budgets_strictly_under_3pct(self) -> None:
        if DT_STATE_PATH.exists():
            dt_st = json.loads(DT_STATE_PATH.read_text(encoding="utf-8"))
            self.assertLessEqual(dt_st["gold_labels_used"], 6)
            self.assertLess(dt_st["label_ratio_pct"], 3.0)
        if SPO_STATE_PATH.exists():
            spo_st = json.loads(SPO_STATE_PATH.read_text(encoding="utf-8"))
            self.assertLessEqual(spo_st["gold_labels_used"], 300)
            self.assertLess(spo_st["label_ratio_pct"], 3.0)

    def test_04_track4_report_assertions_and_vault_integrity(self) -> None:
        if MANIFEST_PATH.exists():
            ok, errs = verify_vault(MANIFEST_PATH, ROOT)
            self.assertTrue(ok, errs)
        rep_path = ROOT / "evaluation" / "track4_decision_tree_and_spo_report.json"
        if not rep_path.exists():
            self.skipTest("Track 4 benchmark report not generated yet")
        rep = json.loads(rep_path.read_text(encoding="utf-8"))
        self.assertTrue(rep["vault_verified"])
        self.assertFalse(rep["heldout_test_touched"])

        t4a = rep["track4a_text2dt"]
        self.assertLessEqual(t4a["max_label_budget"], 6)
        self.assertLess(t4a["max_label_ratio_pct"], 3.0)
        b3_dt = t4a["arm2_progressive_ours"][-1]["val_metrics"]
        self.assertEqual(b3_dt["tree_structural_validity_rate"], 1.0)
        self.assertEqual(b3_dt["verbatim_grounding_rate"], 1.0)
        self.assertGreater(b3_dt["triple_f1"], t4a["arm0_baseline"]["triple_f1"])
        self.assertGreater(b3_dt["triple_f1"], t4a["arm1_naive_random_fewshot"]["val_metrics"]["triple_f1"])

        t4b = rep["track4b_cmeie_v2"]
        self.assertLessEqual(t4b["max_label_budget"], 300)
        self.assertLess(t4b["max_label_ratio_pct"], 3.0)
        l1 = t4b["layer1_full_val_local"]
        self.assertGreater(
            l1["arm2_progressive_ours"][-1]["val_metrics"]["strict_spo_f1"],
            l1["arm0_baseline"]["strict_spo_f1"],
        )
        self.assertGreater(
            l1["arm2_progressive_ours"][-1]["val_metrics"]["strict_spo_f1"],
            l1["arm1_naive_random_fewshot"]["val_metrics"]["strict_spo_f1"],
        )
        l2 = t4b["layer2_live_kggen_llm_gated"]
        if l2 and not l2.get("skipped"):
            self.assertEqual(l2["schema_0shot_gated"]["schema_compliance_rate"], 1.0)
            self.assertEqual(l2["schema_0shot_gated"]["verbatim_grounding_rate"], 1.0)
            self.assertEqual(l2["active_low_resource_gated"]["schema_compliance_rate"], 1.0)
            self.assertEqual(l2["active_low_resource_gated"]["verbatim_grounding_rate"], 1.0)
            self.assertGreater(
                l2["active_low_resource_gated"]["strict_spo_f1"],
                l2["bare_0shot"]["strict_spo_f1"],
            )
        t4a_l2 = t4a.get("layer2_live_llm_gated") or {}
        if t4a_l2 and not t4a_l2.get("skipped"):
            self.assertEqual(t4a_l2["grammar_0shot_gated"]["tree_structural_validity_rate"], 1.0)
            self.assertEqual(t4a_l2["active_low_resource_gated"]["tree_structural_validity_rate"], 1.0)
            self.assertEqual(t4a_l2["active_low_resource_gated"]["verbatim_grounding_rate"], 1.0)
            self.assertGreater(
                t4a_l2["active_low_resource_gated"]["triple_f1"],
                t4a_l2["bare_0shot"]["triple_f1"],
            )


if __name__ == "__main__":
    unittest.main()
