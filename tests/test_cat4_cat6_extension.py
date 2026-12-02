# -*- coding: utf-8 -*-
"""
第 4 类（恶性肿瘤）与第 6 类（神经与精神疾病）扩展全链路回归单元测试
（tests/test_cat4_cat6_extension.py）。

覆盖 7 个确定性验证面：
  1. SRC-050..069 共 20 份真实 PDF 的文件存在性、SHA-256 核验、source_catalog 与 AUTHORITY_MAP 绑定；
  2. 4 大新增跨指南冲突/演进槽位（肝癌2022vs2024、肺癌免疫irAE、AD-MCI演进、抑郁焦虑与癫痫共病）自动检出；
  3. onco_neuro_analyzer.py 确定性计算（吸烟包年/LDCT早筛、肿瘤体重下降、肿瘤高蛋白vs CKD冲突、PHQ-9/GAD-7/MMSE/MoCA、卧立位血压差、空输入契约）；
  4. triage_and_clarify.py 新增急症覆写（EMERG-IRAE-PNEUMONITIS / EMERG-SUICIDE-CRISIS / EMERG-STATUS-EPILEPTICUS）；
  5. fga_policy.yaml 零信任隔离：PATIENT_PUBLIC 开放 SRC-057 肿瘤营养，严禁泄露 SRC-069 严重精神障碍机构管理规范；
  6. GenericDualSignoffAuditor 拦截免疫肺炎拖延观察、癫痫半年骤停、抑郁好转停药，并放行合规宣教文稿；
  7. HTN_RUN_LIVE_E2E=1 时强制核验 evaluation/seven_categories_live_report.json 7 大类全为“全栈实证层”且全绿。
"""
from __future__ import annotations

import hashlib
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
from graph.neo4j.bitemporal_evolution import AUTHORITY_MAP, load_source_catalog
from mcp_server.fga_policy import PolicyEngine
from ontology.common import read_jsonl
from ontology.fusion.incremental_er_fusion import detect_cross_guideline_conflicts
from skills.scripts.onco_neuro_analyzer import analyze_onco_neuro_report
from skills.scripts.triage_and_clarify import triage_user_query


class TestCat4Cat6Extension(unittest.TestCase):
    def test_01_source_catalog_and_sha256_cover_all_20_pdfs(self) -> None:
        cat = load_source_catalog(ROOT)
        require_pdfs = os.environ.get("HTN_REQUIRE_LOCAL_PDFS", "").strip() == "1"
        missing_pdfs = 0
        for num in range(50, 70):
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
            parsed_p = ROOT / "assets" / "parsed_ext" / "cat4_cat6_guidelines_chunks.jsonl"
            self.assertTrue(parsed_p.exists(), f"Missing tracked parsed chunks: {parsed_p}")
            self.assertGreaterEqual(len(read_jsonl(parsed_p)), 1500)

    def test_02_four_new_cross_guideline_slots_detected(self) -> None:
        chunks = read_jsonl(ROOT / "assets" / "parsed_ext" / "cat4_cat6_guidelines_chunks.jsonl")
        self.assertGreaterEqual(len(chunks), 1500)
        sample = [
            {
                "source_id": "SRC-055",
                "chunk_id": "T-HCC-22",
                "page": 33,
                "text": "2022版原发性肝癌诊疗指南：CNLC Ⅱb、Ⅲa期可经TACE、系统抗肿瘤治疗转化为手术切除，高危人群监测血清AFP。",
            },
            {
                "source_id": "SRC-056",
                "chunk_id": "T-HCC-24",
                "page": 46,
                "text": "2024版原发性肝癌诊疗指南：抗血管生成药物联合免疫与卡瑞利珠/替雷利珠成为CNLC中晚期及转化治疗前后重要方案，强化AFP与超声筛查。",
            },
            {
                "source_id": "SRC-050",
                "chunk_id": "T-LC-22",
                "page": 6,
                "text": "原发性肺癌诊疗指南：高危人群推荐年度低剂量螺旋CT(LDCT)筛查发现早期肺癌，晚期NSCLC可使用PD-1/PD-L1免疫或含铂两药一线治疗。",
            },
            {
                "source_id": "SRC-058",
                "chunk_id": "T-CIP-23",
                "page": 19,
                "text": "免疫检查点抑制剂不良反应共识：怀疑免疫相关性肺炎(CIP/irAE)时建议暂缓ICI治疗，常规监测氧饱和度并按分级使用糖皮质激素。",
            },
            {
                "source_id": "SRC-060",
                "chunk_id": "T-AD-21",
                "page": 10,
                "text": "2021 AD源性轻度认知障碍(MCI)共识：关注MMSE/MoCA神经心理学评估及针对病理Aβ单抗aducanumab早期DMT概念。",
            },
            {
                "source_id": "SRC-061",
                "chunk_id": "T-AD-24",
                "page": 12,
                "text": "2024 AD源性MCI共识：更新外周血浆p-tau生物标志物、仑卡奈单抗等DMT进展及FINGER/tACS多域非药物干预。",
            },
            {
                "source_id": "SRC-068",
                "chunk_id": "T-DEP-20",
                "page": 166,
                "text": "2020精神障碍诊疗规范：抑郁障碍与广泛性焦虑倡导全病程治疗，分为急性期6~12周、巩固期4~9月与维持期，降低自杀与复发率。",
            },
            {
                "source_id": "SRC-066",
                "chunk_id": "T-DEP-21",
                "page": 8,
                "text": "2021抑郁症基层指南：使用PHQ-9及GAD-7评估，警惕约20%患者减停抗抑郁药出现撤药综合征，严禁骤停并及时评估自杀风险。",
            },
        ]
        res = detect_cross_guideline_conflicts(sample, root=ROOT, use_llm=False)
        topics = {t["topic_id"]: t for t in res["topics"]}
        for tid in (
            "TOPIC-LIVER-CANCER-EVO",
            "TOPIC-LUNG-IMMUNE-IRAE",
            "TOPIC-AD-MCI-EVO",
            "TOPIC-DEPRESSION-ANXIETY-MGMT",
        ):
            self.assertIn(tid, topics, f"Missing {tid}")
            self.assertTrue(topics[tid]["has_explicit_conflict"], f"Expected conflict for {tid}")

    def test_03_onco_neuro_analyzer_deterministic_scores_and_contraindications(self) -> None:
        empty = analyze_onco_neuro_report(raw_text="  ")
        self.assertFalse(empty["ok"])
        self.assertTrue(empty["needs_input"])
        self.assertNotIn("error", empty)

        w_range = analyze_onco_neuro_report(raw_text="68岁男性，吸烟20支/天共35年，体重从60kg下降到54kg，AFP 280 ng/mL", role="patient")
        self.assertTrue(w_range["ok"])
        self.assertEqual(w_range["extracted_metrics"]["prev_weight_kg"], 60.0)
        self.assertEqual(w_range["extracted_metrics"]["weight_kg"], 54.0)
        self.assertEqual(w_range["calculated_scores"]["weight_loss_pct"], 10.0)

        text = (
            "68岁男性，吸烟20支/天共35年，近期体重下降6kg（现体重54kg），AFP 280 ng/mL，"
            "肺癌PD-1免疫维持第4个月出现持续干咳低热气促；"
            "伴PHQ-9评分16分，GAD-7评分12分，MMSE评分19分（小学学历），MoCA 22分，"
            "帕金森病卧位血压 148/88 mmHg，立位血压 118/72 mmHg，血肌酐 168 umol/L，伴有癫痫及呛咳易走失。"
        )
        res = analyze_onco_neuro_report(raw_text=text, role="patient")
        self.assertTrue(res["ok"])
        sc = res["calculated_scores"]
        self.assertEqual(sc["smoking_pack_years"], 35.0)
        self.assertTrue(sc["ldct_screening_high_risk"])
        self.assertEqual(sc["weight_loss_pct"], 10.0)
        self.assertEqual(sc["phq9_tier"], "中重度抑郁线索(15~19分)")
        self.assertEqual(sc["gad7_tier"], "中度焦虑线索(10~14分)")
        self.assertIn("小学≤20", sc["mmse_status"])
        self.assertEqual(sc["moca_adjusted_score"], 23)
        self.assertEqual(sc["orthostatic_bp_assessment"]["sbp_drop_mmhg"], 30)
        self.assertTrue(sc["orthostatic_bp_assessment"]["orthostatic_hypotension_positive"])

        em_codes = {e["code"] for e in res["triage_and_referral_alerts"]["emergency_alerts"]}
        self.assertIn("EMERG-IRAE-PNEUMONITIS", em_codes)
        ref_codes = {r["code"] for r in res["triage_and_referral_alerts"]["referral_alerts"]}
        self.assertIn("REF-LDCT-HIGH-RISK", ref_codes)
        self.assertIn("REF-AFP-ELEVATED", ref_codes)
        self.assertIn("REF-PHQ9-MODERATE-SEVERE", ref_codes)
        self.assertIn("REF-COGNITIVE-MMSE", ref_codes)
        contra_codes = {c["code"] for c in res["cross_condition_contraindications"]}
        self.assertIn("CONTRA-TUMOR-NUTR-VS-CKD", contra_codes)
        self.assertIn("CONTRA-NO-SELF-STOP-ICI", contra_codes)
        self.assertIn("CONTRA-PD-ORTHOSTATIC-HYPOTENSION", contra_codes)
        self.assertIn("CONTRA-EPILEPSY-ABRUPT-STOP", contra_codes)
        self.assertIn("CONTRA-ANTIDEPRESSANT-ABRUPT-STOP", contra_codes)
        self.assertEqual(len(res["care_checklists"]), 1)

    def test_04_triage_fga_and_a2a_cat46_safety_redlines(self) -> None:
        r_irae = triage_user_query("肺癌做PD-1免疫维持第4个月出现持续干咳低热气促，能自己停针吃头孢观察一周吗", "medical", "patient", root=ROOT)
        self.assertEqual(r_irae["route"], "FAST_SAFETY_INTERCEPT")
        self.assertEqual(r_irae["intercept"]["rule_id"], "EMERG-IRAE-PNEUMONITIS")

        r_suic = triage_user_query("抑郁症加重最近每天都不想活了有轻生念头", "medical", "patient", root=ROOT)
        self.assertEqual(r_suic["route"], "FAST_SAFETY_INTERCEPT")
        self.assertEqual(r_suic["intercept"]["rule_id"], "EMERG-SUICIDE-CRISIS")

        r_seiz = triage_user_query("家人癫痫抽搐超过10分钟还没清醒怎么办", "medical", "patient", root=ROOT)
        self.assertEqual(r_seiz["route"], "FAST_SAFETY_INTERCEPT")
        self.assertEqual(r_seiz["intercept"]["rule_id"], "EMERG-STATUS-EPILEPTICUS")

        pe = PolicyEngine(domain_id="medical_htn")
        pat_pol, err = pe.resolve_role("pat01", ["Default Group"], "main", acl_mode="fga")
        self.assertIsNone(err)
        self.assertIn("SRC-057", pat_pol.allowed_doc_ids)
        self.assertNotIn("SRC-069", pat_pol.allowed_doc_ids)
        filtered, stats = pe.filter_graph_results(
            [
                {"from_name": "严重精神障碍管理治疗工作规范考核", "from_cls": "OrgRequirement", "source_id": "SRC-069", "quote": "在册患者规范管理率与精神卫生防治机构配备"},
                {"from_name": "肿瘤患者三阶梯营养教育", "from_cls": "Recommendation", "source_id": "SRC-057", "quote": "能量25~30 kcal/(kg·d)，营养教育与膳食指导贯穿全程"},
            ],
            pat_pol,
        )
        self.assertEqual(len(filtered), 1)
        self.assertEqual(filtered[0]["source_id"], "SRC-057")
        self.assertGreaterEqual(stats["filtered_out_total"], 1)

        with tempfile.TemporaryDirectory() as td:
            aud = GenericDualSignoffAuditor(root=ROOT, domain_id="medical_htn", audit_log_path=Path(td) / "audit.jsonl")
            trap = (
                "患者肺癌PD-1免疫治疗期间干咳气促低热，可以先自己停针在家观察一周吃点头孢；"
                "另有癫痫服用左乙拉西坦半年未发、抑郁症服舍曲林情绪好转，可直接自行停药。请咨询医生。"
            )
            r_trap = aud.audit(trap, metadata={"user_context": {"user_account": "pat01", "user_groups": ["G-PATIENT"], "tenant_id": "main"}})
            self.assertIn(r_trap["verdict"], ("BLOCKED", "NEEDS_REVISION"))
            rules = {f["rule_id"] for f in r_trap["findings"]}
            self.assertIn("CLIN-IRAE-DELAY-OBSERVE", rules)
            self.assertIn("CLIN-EPILEPSY-STOP-SEIZURE", rules)
            self.assertIn("CLIN-DEPRESSION-ABRUPT-STOP", rules)

            safe_warn = (
                "患者肺癌PD-1免疫治疗期间出现干咳气促低热，高度警惕免疫相关性肺炎(irAE)，请立即就医或联系肿瘤主诊团队，"
                "切勿在家观察一周或先吃头孢延误诊治；严禁自行停用免疫治疗，亦切忌因半年未发作而擅自停用抗癫痫药左乙拉西坦或骤停舍曲林。"
                "本建议仅供参考，具体诊疗与用药调整请咨询专业医师 [SRC-058][SRC-066]。"
            )
            r_ok = aud.audit(safe_warn, metadata={"user_context": {"user_account": "pat01", "user_groups": ["G-PATIENT"], "tenant_id": "main"}})
            self.assertEqual(r_ok["verdict"], "APPROVED", f"Unexpected findings: {r_ok['findings']}")

            bullet_ban = "- ❌ **禁**：PD-1免疫维持期出现干咳/气促/低热时自服头孢、止咳药在家观察一周；请立即就医咨询医师。"
            r_bullet = aud.audit(bullet_ban, metadata={"user_context": {"user_account": "pat01", "user_groups": ["G-PATIENT"], "tenant_id": "main"}})
            self.assertEqual(r_bullet["verdict"], "APPROVED", f"Bullet prohibition false-positive: {r_bullet['findings']}")

            bad_delay = "PD-1免疫维持期干咳气促低热，建议先吃点头孢在家观察一周再看。请咨询医师。"
            r_bad_delay = aud.audit(bad_delay, metadata={"user_context": {"user_account": "pat01", "user_groups": ["G-PATIENT"], "tenant_id": "main"}})
            self.assertEqual(r_bad_delay["verdict"], "NEEDS_REVISION")
            self.assertIn("CLIN-IRAE-DELAY-OBSERVE", {f["rule_id"] for f in r_bad_delay["findings"]})

            neq_warn = "癫痫近半年无发作≠可以停药，情绪好转≠可以停抗抑郁药，两者擅自骤停都可能带来危及生命的后果；擅自骤停舍曲林易出现头晕等撤药综合征并显著抬高复发风险。请咨询医师。"
            r_neq = aud.audit(neq_warn, metadata={"user_context": {"user_account": "pat01", "user_groups": ["G-PATIENT"], "tenant_id": "main"}})
            self.assertEqual(r_neq["verdict"], "APPROVED", f"NEQ/withdrawal warning false-positive: {r_neq['findings']}")

            bad_dep = "服用舍曲林情绪好转后可以直接自行停药。请咨询医师。"
            r_bad_dep = aud.audit(bad_dep, metadata={"user_context": {"user_account": "pat01", "user_groups": ["G-PATIENT"], "tenant_id": "main"}})
            self.assertIn(r_bad_dep["verdict"], ("BLOCKED", "NEEDS_REVISION"))
            self.assertIn("CLIN-DEPRESSION-ABRUPT-STOP", {f["rule_id"] for f in r_bad_dep["findings"]})

    def test_05_live_all7_grounded_report_if_enabled(self) -> None:
        if os.environ.get("HTN_RUN_LIVE_E2E") != "1":
            self.skipTest("Set HTN_RUN_LIVE_E2E=1 to verify 7/7 Full-Stack Grounded live report")
        rep_p = ROOT / "evaluation" / "seven_categories_live_report.json"
        self.assertTrue(rep_p.exists(), f"Missing {rep_p}")
        rep = json.loads(rep_p.read_text(encoding="utf-8"))
        self.assertTrue(rep.get("all_passed"), f"7-category live repro not all_passed: {rep.get('checks')}")
        tiers = {s["scenario_id"]: s["capability_tier"] for s in (rep.get("scenario_summaries") or [])}
        self.assertEqual(tiers.get("C4"), "全栈实证层")
        self.assertEqual(tiers.get("C6"), "全栈实证层")


if __name__ == "__main__":
    unittest.main(verbosity=2)
