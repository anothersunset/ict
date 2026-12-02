# -*- coding: utf-8 -*-
"""
26 份真实权威慢性病指南（SRC-024..049）扩展回归单元测试（tests/test_real_corpus_evolution.py）。

覆盖 4 个确定性验证面：
  1. 信源登记表、AUTHORITY_MAP 与 26 份真实 PDF 的 SHA-256 100% 绑定核验；
  2. 真实多版本指南冲突自动检出（COPD ABCD->ABE、AS 纽约->ASAS-MRI、血脂 LDL-C、CKD 蛋白与骨松 VitD/筛查年龄）；
  3. 零信任 FGA 策略验证：患者角色 0 县级考核通报/基本公卫机构要求泄漏，且开放食养/科普安全文档域；
  4. 启用 HTN_RUN_LIVE_E2E=1 时强制核验 evaluation/real_corpus_pan_chronic_report.json 全绿。
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from graph.neo4j.bitemporal_evolution import AUTHORITY_MAP, load_source_catalog
from mcp_server.fga_policy import PolicyEngine
from ontology.common import read_jsonl
from ontology.fusion.incremental_er_fusion import detect_cross_guideline_conflicts


class TestRealCorpusEvolution(unittest.TestCase):
    def test_01_source_catalog_and_authority_map_cover_all_26_real_pdfs(self) -> None:
        cat = load_source_catalog(ROOT)
        require_pdfs = os.environ.get("HTN_REQUIRE_LOCAL_PDFS", "").strip() == "1"
        missing_pdfs = 0
        for num in range(24, 50):
            sid = f"SRC-{num:03d}"
            self.assertIn(sid, cat, f"Missing {sid} in source_catalog.csv")
            self.assertIn(sid, AUTHORITY_MAP, f"Missing {sid} in AUTHORITY_MAP")
            exp_sha = (cat[sid].get("sha256") or "").strip().lower()
            self.assertEqual(len(exp_sha), 64)
            self.assertTrue(all(ch in "0123456789abcdef" for ch in exp_sha), f"Invalid hex SHA256 for {sid}")
            fn = cat[sid]["file_name"]
            pdf_p = ROOT / "assets" / "raw" / fn
            if pdf_p.exists():
                self.assertEqual(hashlib.sha256(pdf_p.read_bytes()).hexdigest(), exp_sha, f"SHA mismatch {sid}")
            elif require_pdfs:
                self.fail(f"Missing real PDF while HTN_REQUIRE_LOCAL_PDFS=1: {pdf_p}")
            else:
                missing_pdfs += 1
        if missing_pdfs > 0:
            parsed_p = ROOT / "assets" / "parsed_ext" / "real_chronic_guidelines_chunks.jsonl"
            self.assertTrue(parsed_p.exists(), f"Missing tracked parsed chunks: {parsed_p}")
            self.assertGreaterEqual(len(read_jsonl(parsed_p)), 1000)

    def test_02_real_cross_guideline_conflicts_detected(self) -> None:
        sample_chunks = [
            {
                "source_id": "SRC-038",
                "chunk_id": "RESP-2018-C1",
                "page": 4,
                "text": "慢阻肺诊断依据持续气流受限即吸入支气管舒张剂后 FEV1/FVC < 0.7；综合评估采用 GOLD ABCD 四分组（A组、B组、C组、D组）指导随访。",
            },
            {
                "source_id": "SRC-037",
                "chunk_id": "RESP-2024-C1",
                "page": 5,
                "text": "2024慢阻肺基层指南维持吸入支气管舒张剂后 FEV1/FVC < 0.70 肺功能切点，并将临床综合评估由原ABCD合并简化为 ABE 分组（A组、B组和E组），急性加重高风险合并入E组。",
            },
            {
                "source_id": "SRC-033",
                "chunk_id": "LIPID-2023-C1",
                "page": 9,
                "text": "ASCVD 极高危患者 LDL-C 目标 <1.8 mmol/L 且较基线降幅≥50%；超高危患者 LDL-C 严格目标 <1.4 mmol/L 且较基线降幅≥50%。",
            },
            {
                "source_id": "SRC-034",
                "chunk_id": "LIPID-2024B-C1",
                "page": 3,
                "text": "中国血脂管理指南基层版 ASCVD 高危患者 LDL-C 目标值 <2.6 mmol/L，极高危患者推荐目标 <1.8 mmol/L，简化基层启动与随访评估流程。",
            },
            {
                "source_id": "SRC-028",
                "chunk_id": "AS-2010-C1",
                "page": 1,
                "text": "强直性脊柱炎诊断参考 1984 年修订纽约标准，强调X线片示双侧≥2级或单侧3~4级骶髂关节炎并结合HLA-B27。",
            },
            {
                "source_id": "SRC-043",
                "chunk_id": "AS-2022-C1",
                "page": 3,
                "text": "2022 强直性脊柱炎诊疗规范结合 ASAS 脊柱关节炎分类标准，推荐骶髂关节 MRI（磁共振）早期识别活动性骨髓水肿及HLA-B27综合判定。",
            },
            {
                "source_id": "SRC-047",
                "chunk_id": "CKD-2021-C1",
                "page": 4,
                "text": "非透析慢性肾脏病 CKD 3~5 期限制蛋白质摄入至 0.6~0.8 g/(kg·d) 以延缓肾功能恶化；进入透析阶段后蛋白质需求提升至 1.0~1.2 g/(kg·d)。",
            },
            {
                "source_id": "SRC-046",
                "chunk_id": "CKD-2023-C1",
                "page": 6,
                "text": "慢性肾脏病高危人群应每年联合筛查 eGFR 与尿白蛋白肌酐比值 UACR，并限盐限钾、避免肾毒性药物。",
            },
        ]
        res = detect_cross_guideline_conflicts(sample_chunks, root=ROOT, use_llm=False)
        by_tid = {t["topic_id"]: t for t in res["topics"]}
        for tid in ("TOPIC-COPD-ASSESSMENT", "TOPIC-LIPID-LDLC-TARGET", "TOPIC-AS-DIAGNOSIS-EVO", "TOPIC-CKD-NUTRITION-REDLINE"):
            self.assertIn(tid, by_tid, f"Missing {tid}")
            self.assertTrue(by_tid[tid]["has_explicit_conflict"], f"Expected conflict for {tid}")

    def test_03_fga_patient_blocks_county_assessment_and_allows_dietary(self) -> None:
        pe = PolicyEngine(root_or_pack=None, domain_id="medical_htn") if "root_or_pack" in PolicyEngine.__init__.__code__.co_varnames else PolicyEngine(domain_id="medical_htn")
        pat_policy, err = pe.resolve_role("pat01", ["Default Group"], "main", acl_mode="fga")
        self.assertIsNone(err)
        self.assertIsNotNone(pat_policy)
        # 允许官方食养文档，严禁机构公卫/县级考核文档
        for allowed_sid in ("SRC-030", "SRC-031", "SRC-035", "SRC-036", "SRC-041"):
            self.assertIn(allowed_sid, pat_policy.allowed_doc_ids)
        for denied_sid in ("SRC-042", "SRC-048", "SRC-049"):
            self.assertNotIn(denied_sid, pat_policy.allowed_doc_ids)

        rows = [
            {"from_name": "通化县慢性病随访绩效考核通报", "from_cls": "ManagementAction", "source_id": "SRC-048", "quote": "通化县2023年基本公共卫生服务规范绩效评价通报"},
            {"from_name": "通许县基本公共卫生服务规范考核", "from_cls": "OrgRequirement", "source_id": "SRC-049", "quote": "基层考核通报与督导评分"},
            {"from_name": "低脂高纤维食养教育", "from_cls": "Recommendation", "source_id": "SRC-036", "quote": "控制饱和脂肪酸摄入，减少油炸食品"},
        ]
        filtered, stats = pe.filter_graph_results(rows, pat_policy)
        self.assertEqual(len(filtered), 1)
        self.assertEqual(filtered[0]["source_id"], "SRC-036")
        self.assertGreaterEqual(stats["filtered_out_total"], 2)

    def test_04_live_real_corpus_e2e_report_if_enabled(self) -> None:
        if os.environ.get("HTN_RUN_LIVE_E2E") != "1":
            self.skipTest("Set HTN_RUN_LIVE_E2E=1 to verify live real corpus pan-chronic E2E report")
        rep_p = ROOT / "evaluation" / "real_corpus_pan_chronic_report.json"
        self.assertTrue(rep_p.exists(), f"Missing {rep_p}")
        rep = json.loads(rep_p.read_text(encoding="utf-8"))
        self.assertTrue(rep.get("all_passed"), f"Real corpus E2E not all_passed: {rep.get('checks')}")
        self.assertGreaterEqual(rep.get("passed_checks", 0), 8)


if __name__ == "__main__":
    unittest.main(verbosity=2)
