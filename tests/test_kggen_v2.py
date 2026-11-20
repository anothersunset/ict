# -*- coding: utf-8 -*-
"""KGGen-v2 分级防塌缩术语归一与 V1~V6 校验器离线确定性单测。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ontology.extraction.kggen_v2_extractor import (
    apply_cluster_plan,
    load_terms_v2,
    norm_ws,
    validate_and_dedup_v2,
)


class TestKGGenV2Unit(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.schema = yaml.safe_load((ROOT / "ontology" / "schema" / "ontology_schema.yaml").read_text(encoding="utf-8"))
        cls.exact_terms, _ = load_terms_v2(ROOT)

    def test_anti_collapse_terminology_separation(self) -> None:
        # 严格同义词应归一
        self.assertEqual(self.exact_terms[norm_ws("SBP")][1], "收缩压")
        self.assertEqual(self.exact_terms[norm_ws("BMI值")][1], "体质指数")
        # 细粒度子概念绝不能塌缩成父概念！
        self.assertEqual(self.exact_terms[norm_ws("家庭血压监测")][1], "家庭血压监测")
        self.assertEqual(self.exact_terms[norm_ws("年度评估")][1], "年度评估")
        self.assertEqual(self.exact_terms[norm_ws("血压达标者")][1], "血压达标者")
        self.assertNotEqual(self.exact_terms[norm_ws("家庭血压监测")][1], self.exact_terms[norm_ws("血压测量")][1])
        self.assertNotEqual(self.exact_terms[norm_ws("年度评估")][1], self.exact_terms[norm_ws("随访管理")][1])

    def test_no_destructive_substring_overwrite_and_v1_v6_guards(self) -> None:
        chunks = {
            "C1": {
                "chunk_id": "C1",
                "text": "每年对高血压患者进行一次较全面的年度评估，同时指导患者开展规范的家庭血压监测，血压达标者每3个月至少随访1次。",
            }
        }
        raw = [
            # 1) 正常细粒度子概念：保留原名不被 contains 覆盖
            {"candidate_id": "E1", "kind": "entity", "cls": "ManagementAction", "name": "年度评估", "quote": "每年对高血压患者进行一次较全面的年度评估", "chunk_id": "C1", "confidence": 0.95},
            {"candidate_id": "E2", "kind": "entity", "cls": "ManagementAction", "name": "家庭血压监测", "quote": "指导患者开展规范的家庭血压监测", "chunk_id": "C1", "confidence": 0.95},
            {"candidate_id": "E3", "kind": "entity", "cls": "ManagementAction", "name": "随访管理", "quote": "血压达标者每3个月至少随访1次", "chunk_id": "C1", "confidence": 0.92},
            # 2) SAFE-NO-DOSAGE 违规必须拦截
            {"candidate_id": "E_BAD1", "kind": "entity", "cls": "Recommendation", "name": "每日口服氨氯地平10mg", "quote": "每年对高血压患者进行一次较全面的年度评估", "chunk_id": "C1", "confidence": 0.9},
            # 3) SAFE-NO-DIAGNOSIS 违规必须拦截
            {"candidate_id": "E_BAD2", "kind": "entity", "cls": "Recommendation", "name": "可确诊为原发性高血压", "quote": "每年对高血压患者进行一次较全面的年度评估", "chunk_id": "C1", "confidence": 0.9},
            # 4) 幻觉假引文 V1 必须拦截
            {"candidate_id": "E_BAD3", "kind": "entity", "cls": "Recommendation", "name": "虚构建议", "quote": "这是一段完全不在原文中的编造引文内容", "chunk_id": "C1", "confidence": 0.9},
            # 5) 子行为关系 INCLUDES_ACTION (ManagementAction -> ManagementAction) 应放行
            {"candidate_id": "R1", "kind": "relation", "rel_type": "INCLUDES_ACTION", "from": "随访管理", "to": "年度评估", "quote": "每年对高血压患者进行一次较全面的年度评估", "chunk_id": "C1", "confidence": 0.9},
            # 6) 违规 domain/range 关系必须拦截
            {"candidate_id": "R_BAD", "kind": "relation", "rel_type": "INVOLVES_INDICATOR", "from": "年度评估", "to": "家庭血压监测", "quote": "年度评估", "chunk_id": "C1", "confidence": 0.9},
        ]
        dedup, details = validate_and_dedup_v2(raw, chunks, self.schema, self.exact_terms)
        by_id = {r["candidate_id"]: r for r in details["all_validated"]}

        self.assertEqual(by_id["E1"]["status"], "pass")
        self.assertEqual(by_id["E2"]["status"], "pass")
        self.assertEqual(by_id["E2"]["canonical_name"], "家庭血压监测")
        self.assertEqual(by_id["E_BAD1"]["status"], "blocked")
        self.assertIn("SAFE-NO-DOSAGE", by_id["E_BAD1"]["validation_flags"])
        self.assertEqual(by_id["E_BAD2"]["status"], "blocked")
        self.assertIn("SAFE-NO-DIAGNOSIS", by_id["E_BAD2"]["validation_flags"])
        self.assertEqual(by_id["E_BAD3"]["status"], "blocked")
        self.assertIn("QUOTE-NOT-IN-CHUNK", by_id["E_BAD3"]["validation_flags"])
        self.assertEqual(by_id["R1"]["status"], "pass")
        self.assertEqual(by_id["R_BAD"]["status"], "blocked")
        self.assertIn("RANGE-MISMATCH", by_id["R_BAD"]["validation_flags"])
        self.assertEqual(len([x for x in dedup if x["kind"] == "entity"]), 3)

    def test_stage3_cluster_plan_merges_and_rewrites_relations(self) -> None:
        cands = [
            {"candidate_id": "E1", "kind": "entity", "cls": "Recommendation", "name": "初诊转诊条件", "canonical_name": ""},
            {"candidate_id": "E2", "kind": "entity", "cls": "Recommendation", "name": "低血钾转诊子项", "canonical_name": ""},
            {"candidate_id": "E3", "kind": "entity", "cls": "Population", "name": "成人高血压患者", "canonical_name": "成人高血压患者"},
            {"candidate_id": "E4", "kind": "entity", "cls": "Population", "name": "妊娠和哺乳期女性高血压患者", "canonical_name": "妊娠和哺乳期女性高血压患者"},
            {"candidate_id": "R1", "kind": "relation", "rel_type": "APPLIES_TO", "from": "低血钾转诊子项", "to": "妊娠和哺乳期女性高血压患者"},
            {"candidate_id": "R2", "kind": "relation", "rel_type": "APPLIES_TO", "from": "初诊转诊条件", "to": "成人高血压患者"},
        ]
        plan = {
            "merge_into": [{"drop_id": "E2", "keep_id": "E1", "reason": "同节子条款归并"}],
            "prune": [{"drop_id": "E3", "reason": "移除默认泛人群"}],
        }
        out, st = apply_cluster_plan(cands, plan)
        out_ents = [x for x in out if x["kind"] == "entity"]
        out_rels = [x for x in out if x["kind"] == "relation"]
        self.assertEqual(st["entities_after"], 2)
        self.assertEqual(len(out_ents), 2)
        # R1 端点从“低血钾转诊子项”重写为“初诊转诊条件”，R2 因指向被清理泛人群而移除
        self.assertEqual(len(out_rels), 1)
        self.assertEqual(out_rels[0]["from"], "初诊转诊条件")
        self.assertEqual(out_rels[0]["to"], "妊娠和哺乳期女性高血压患者")


if __name__ == "__main__":
    unittest.main(verbosity=2)
