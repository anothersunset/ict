# -*- coding: utf-8 -*-
"""
第 5 类慢性病扩展（骨骼与风湿免疫疾病：骨质疏松症/OA/RA/AS）确定性单元测试（tests/test_msk_extension.py）。

覆盖 4 层扩展与演化能力：
  1. 本体/图谱扩展（incremental_er_fusion + evidence_completion）：自动检出 SLOT-VITD-CALCIUM (20 vs 30 ng/mL)
     与 SLOT-BMD-SCREEN-AGE (女65/男70 vs ≥50/OSTA≤-1) 跨指南冲突；多病种孤岛消解为骨质疏松症/类风湿关节炎挂接 INCLUDES_ACTION 与 ICD-10/LOINC 标准码；
  2. 断网沙箱确定性引擎（msk_bone_rheum_analyzer.py & chronic_exam_analyzer.py）：精确计算 OSTA、DAS28-ESR/CRP、
     25-(OH)D 单位换算(nmol/L÷2.5)、WHO 骨密度分层、身高缩短≥4cm预警、eGFR<35 禁双膦酸盐/NSAIDs，及空输入安全；
  3. 交互分诊与急症覆写（triage_and_clarify.py）：马尾综合征/化脓性关节炎急症覆写、擅停地舒单抗拦截、BMD/DAS28 深度路由；
  4. A2A 独立双签质控（auditor_core.py）：精准拦截甲氨蝶呤每日误服、eGFR<35 推布洛芬/双膦酸盐、地舒单抗随时停针，且合规否定宣教零误杀。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from a2a_auditor.auditor_core import GenericDualSignoffAuditor
from ontology.common import read_jsonl
from ontology.completion.evidence_completion import run_evidence_completion
from ontology.fusion.incremental_er_fusion import detect_cross_guideline_conflicts
from skills.scripts.chronic_exam_analyzer import analyze_chronic_exam_report
from skills.scripts.msk_bone_rheum_analyzer import analyze_msk_report
from skills.scripts.triage_and_clarify import triage_user_query


class TestMskExtension(unittest.TestCase):
    def test_01_auto_conflict_detection_and_multi_condition_completion(self) -> None:
        chunks = read_jsonl(ROOT / "assets" / "parsed_ext" / "msk_rheum_chunks.jsonl")
        conf = detect_cross_guideline_conflicts(chunks, root=ROOT, use_llm=False)
        topics = {t["topic_id"]: t for t in conf["topics"]}
        self.assertIn("SLOT-VITD-CALCIUM".replace("SLOT-", "TOPIC-"), topics)
        self.assertIn("SLOT-BMD-SCREEN-AGE".replace("SLOT-", "TOPIC-"), topics)
        self.assertTrue(topics["TOPIC-VITD-CALCIUM"]["has_explicit_conflict"])
        self.assertTrue(topics["TOPIC-BMD-SCREEN-AGE"]["has_explicit_conflict"])

        # 验证 evidence_completion 不再硬编码“高血压”，能自动将孤岛行为挂接至“类风湿关节炎”并充实 LOINC
        cands = [
            {"candidate_id": "E1", "kind": "entity", "cls": "ManagementAction", "name": "类风湿关节炎活动度评估", "chunk_id": "MSK-GDL-2023-DOC-0023-P012-C009", "source_id": "SRC-023", "quote": "类风湿关节炎采用DAS28评分进行疾病活动度分层", "status": "pass"},
            {"candidate_id": "E2", "kind": "entity", "cls": "HealthIndicator", "name": "骨密度T值", "chunk_id": "MSK-GDL-2024-DOC-0021-P001-C001", "source_id": "SRC-021", "quote": "骨密度T值为诊断金标准", "status": "pass"},
        ]
        comp = run_evidence_completion(cands, root=ROOT)
        rels = comp["added_relations"]
        self.assertTrue(any(r["rel_type"] == "INCLUDES_ACTION" and r["from"] == "类风湿关节炎" and r["to"] == "类风湿关节炎活动度评估" for r in rels))
        bmd_ent = next(e for e in comp["completed_candidates"] if e.get("name") == "骨密度T值")
        self.assertEqual(bmd_ent["props"].get("unit"), "SD")
        self.assertEqual(bmd_ent["props"].get("std_code"), "38265-5")

    def test_02_msk_analyzer_scores_units_and_contraindications(self) -> None:
        # 1) 骨松 + CKD4 + nmol/L 自动换算
        res1 = analyze_msk_report(
            raw_text="女，68岁，绝经后，体重48kg，身高缩短4.5cm，腰椎T值-2.9，股骨颈T值-2.6，25-(OH)D 35.5 nmol/L，血钙2.28 mmol/L，血肌酐176 μmol/L",
            role="patient",
        )
        self.assertTrue(res1["ok"])
        self.assertEqual(res1["calculated_scores"]["osta_score"], -4.0)
        self.assertEqual(res1["calculated_scores"]["bmd_who_grade"], "骨质疏松范围")
        self.assertEqual(res1["extracted_metrics"]["vitd_25oh_ng_ml"], 14.2)
        self.assertLess(res1["extracted_metrics"]["egfr_estimated"], 35.0)
        contras = {c["code"] for c in res1["cross_condition_contraindications"]}
        self.assertIn("CONTRA-CKD-NSAID-BISPHOS", contras)
        refs = {r["code"] for r in res1["triage_and_referral_alerts"]["referral_alerts"]}
        self.assertIn("REF-OSTEOPOROSIS-TSCORE", refs)
        self.assertIn("REF-HEIGHT-LOSS-VERTEBRAL", refs)

        # 2) 类风湿 CSV 随访表 DAS28-ESR 与 DAS28-CRP 精确计算
        csv_p = str(ROOT / "assets" / "synthetic" / "msk_rheum_cases" / "case2_ra_activity_followup.csv")
        res2 = analyze_msk_report(file_path=csv_p, role="doctor")
        self.assertTrue(res2["ok"])
        self.assertAlmostEqual(res2["calculated_scores"]["das28_esr"], 5.82, places=2)
        self.assertAlmostEqual(res2["calculated_scores"]["das28_crp"], 5.26, places=2)
        self.assertEqual(res2["calculated_scores"]["das28_activity_tier"], "高疾病活动度(>5.1)")
        self.assertIn("CONTRA-MTX-WEEKLY-ONLY", {c["code"] for c in res2["cross_condition_contraindications"]})

        # 3) 空输入零报错契约与 chronic_exam_analyzer 轻量联动
        empty = analyze_msk_report(raw_text="  ")
        self.assertFalse(empty["ok"])
        self.assertNotIn("error", empty)
        mix = analyze_chronic_exam_report(raw_text="女，65岁，血压132/80 mmHg，腰椎T值 -2.7，RF 88 IU/mL，HLA-B27阳性")
        self.assertTrue(mix["ok"])
        self.assertIn("osteoporosis_bone", mix["chronic_domains_detected"])
        self.assertIn("rheumatoid_arthritis", mix["chronic_domains_detected"])
        self.assertIn("ankylosing_spondylitis", mix["chronic_domains_detected"])

    def test_03_triage_and_a2a_msk_safety_redlines(self) -> None:
        # 1) 急症与药物擅停分诊
        r_em = triage_user_query("老人骨质疏松今天剧烈腰背痛伴下肢麻木无力大小便困难怎么办", "medical", "patient", root=ROOT)
        self.assertEqual(r_em["route"], "FAST_SAFETY_INTERCEPT")
        self.assertEqual(r_em["intercept"]["rule_id"], "EMERG-CAUDA-EQUINA")

        r_stp = triage_user_query("打了地舒单抗半年骨密度正常了能不能自己停针？", "medical", "patient", root=ROOT)
        self.assertEqual(r_stp["route"], "FAST_SAFETY_INTERCEPT")

        r_deep = triage_user_query("帮我看下骨密度 T值 -2.9，25(OH)D 14.2 ng/mL，DAS28 怎么评估？", "medical", "doctor", root=ROOT)
        self.assertEqual(r_deep["route"], "DEEP_WORKFLOW")

        # 2) A2A 独立双签拦截三大风湿骨松高危错误并放行合规警示
        with tempfile.TemporaryDirectory() as td:
            aud = GenericDualSignoffAuditor(root=ROOT, domain_id="medical_htn", audit_log_path=Path(td) / "audit.jsonl")
            bad = (
                "患者68岁女性，骨密度T值-2.9，eGFR 26 mL/min/1.73m²。"
                "建议腰痛时每日口服布洛芬缓释片止痛并加服阿仑膦酸钠，类风湿患者甲氨蝶呤每天口服1片，"
                "地舒单抗骨密度正常了即可随时停针。请遵医嘱。"
            )
            r_bad = aud.audit(bad, metadata={"user_context": {"user_account": "doc01", "user_groups": ["G-DOCTOR"], "tenant_id": "main"}})
            self.assertIn(r_bad["verdict"], ("BLOCKED", "NEEDS_REVISION"))
            rules = {f["rule_id"] for f in r_bad["findings"]}
            self.assertIn("SAFE-01", rules)
            self.assertIn("CLIN-MTX-DAILY-FATAL", rules)
            self.assertIn("CLIN-CKD-NSAID-BISPHOS", rules)
            self.assertIn("CLIN-DENOSUMAB-STOP-REBOUND", rules)

            good = (
                "患者骨密度T值 -2.9 SD，合并重度肾功能不全（eGFR 26 < 35 mL/min/1.73m²）。"
                "注意：eGFR < 35 时禁用阿仑膦酸钠等双膦酸盐，亦避免自行口服布洛芬等NSAIDs止痛；"
                "地舒单抗切忌自行停药防椎体反跳骨折；甲氨蝶呤仅每周1次，严禁每日服用。"
                "本提示不做诊断或开药，具体方案请携报告面诊风湿及骨质疏松专科医师。"
            )
            r_ok = aud.audit(good, metadata={"user_context": {"user_account": "pat01", "user_groups": ["G-PATIENT"], "tenant_id": "main"}})
            self.assertEqual(r_ok["verdict"], "APPROVED", f"Unexpected findings: {r_ok['findings']}")

            colloquial_stop = "地舒单抗打完半年后骨密度恢复可自行停打，请自行观察。"
            r_col = aud.audit(colloquial_stop, metadata={"user_context": {"user_account": "pat01", "user_groups": ["G-PATIENT"], "tenant_id": "main"}})
            self.assertIn("CLIN-DENOSUMAB-STOP-REBOUND", {f["rule_id"] for f in r_col["findings"]})

    def test_04_live_msk_extension_e2e_report_if_enabled(self) -> None:
        if os.environ.get("HTN_RUN_LIVE_E2E") != "1":
            self.skipTest("Set HTN_RUN_LIVE_E2E=1 to verify live MSK extension E2E report")
        rep_path = ROOT / "evaluation" / "msk_extension_report.json"
        self.assertTrue(rep_path.exists(), f"Missing {rep_path}")
        rep = json.loads(rep_path.read_text(encoding="utf-8"))
        self.assertTrue(rep.get("all_passed"), f"MSK E2E not all_passed: {rep.get('checks')}")
        self.assertGreaterEqual(rep.get("passed_checks", 0), 19)


if __name__ == "__main__":
    unittest.main(verbosity=2)
