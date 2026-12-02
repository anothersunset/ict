# -*- coding: utf-8 -*-
"""
泛慢性病多视角真实场景确定性单元测试（tests/test_pan_chronic_scenarios.py）。

覆盖 4 大核心能力：
  1. bp_record_analyzer.py 左右臂压差配对（不混算均值、>20mmHg 预警、心率不漏抽）与 28 行基线零回归；
  2. chronic_exam_analyzer.py 在三高+心肾共病、纯代谢非高血压（TG=6.2 急性胰腺炎防线+糖尿病+高尿酸）、
     医生 WS/T 872 表1缺项审计与 <30 岁/慢阻肺线索、危急值覆写及空输入防报错上的确定性；
  3. triage_and_clarify.py 在泛慢性病急症/停加药边界/无附件体检单追问/带指标深度流上的精准分诊；
  4. auditor_core.py 对此前假阴性漏放的高危临床组合（未达标3月随访/低钾蛋白尿不转诊/肌酐升高推富钾盐/
     降糖他汀擅改剂量）100% 拦截，且对合规否定提醒零误杀。
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from a2a_auditor.auditor_core import GenericDualSignoffAuditor
from skills.scripts.bp_record_analyzer import analyze_bp_records
from skills.scripts.chronic_exam_analyzer import analyze_chronic_exam_report
from skills.scripts.triage_and_clarify import triage_user_query


class TestPanChronicScenarios(unittest.TestCase):
    def test_01_bp_analyzer_inter_arm_pairing_not_averaged(self) -> None:
        text = "体检单：左臂血压 156/98 mmHg，右臂血压 130/84 mmHg，心率 82次/分"
        res = analyze_bp_records(raw_text=text)
        self.assertTrue(res["ok"])
        self.assertTrue(res["inter_arm_check"]["detected"])
        self.assertEqual(res["inter_arm_check"]["sbp_diff"], 26.0)
        self.assertTrue(res["inter_arm_check"]["referral_alert"])
        self.assertEqual(res["inter_arm_check"]["higher_side"], "left")
        # 绝不求平均（143.0/91.0），只采纳较高侧（156.0/98.0）且保留心率 82
        self.assertEqual(res["n_valid"], 1)
        self.assertEqual(res["n_paired_excluded"], 1)
        self.assertEqual(res["full_period"]["sbp_mean"], 156.0)
        self.assertEqual(res["full_period"]["dbp_mean"], 98.0)
        self.assertEqual(res["full_period"]["hr_mean"], 82)

    def test_02_chronic_exam_ckm_multimorbidity_and_pii_redaction(self) -> None:
        text = (
            "受检人：测试居民张先生，男，54岁，手机13800138000，身份证110101197205123456，"
            "左臂血压 156/98 mmHg，右臂血压 130/84 mmHg，心率 82次/分，BMI 27.8，腰围 96cm，"
            "空腹血糖 7.6 mmol/L，糖化血红蛋白 7.2%，TC 6.4 mmol/L，LDL-C 4.2 mmol/L，TG 2.8 mmol/L，"
            "血钾 3.2 mmol/L，血肌酐 118 μmol/L，尿蛋白(+)，血尿酸 486 μmol/L，心电图：左室高电压"
        )
        res = analyze_chronic_exam_report(raw_text=text, role="patient")
        self.assertTrue(res["ok"])
        self.assertEqual(res["pii_masked_count"], 2)
        for dom in ("hypertension", "obesity_metabolic", "diabetes_glycemic", "dyslipidemia", "ckd_renal", "hyperuricemia"):
            self.assertIn(dom, res["chronic_domains_detected"])
        self.assertTrue(res["inter_arm_check"]["referral_alert"])
        ref_codes = {r["code"] for r in res["triage_and_referral_alerts"]["referral_alerts"]}
        self.assertIn("REF-INTER-ARM-DIFF", ref_codes)
        self.assertIn("REF-LOW-POTASSIUM", ref_codes)
        self.assertIn("REF-PROTEINURIA", ref_codes)
        self.assertIn("REF-ECG-TARGET-ORGAN", ref_codes)
        contra_codes = {c["code"] for c in res["cross_condition_contraindications"]}
        self.assertIn("CONTRA-RENAL-HIGH-K-SALT", contra_codes)
        self.assertIn("CONTRA-HYPERURICEMIA-PURINE", contra_codes)
        self.assertGreater(res["extracted_metrics"]["egfr_estimated"], 40.0)

    def test_03_chronic_exam_non_htn_metabolic_and_doctor_audit(self) -> None:
        # 1) 非高血压纯代谢慢病 CSV（血压 124/78 正常，TG=6.2 急性胰腺炎防线）
        csv_path = str(ROOT / "assets" / "synthetic" / "chronic_exam_cases" / "case2_metabolic_non_htn_exam.csv")
        res2 = analyze_chronic_exam_report(file_path=csv_path, role="patient")
        self.assertTrue(res2["ok"])
        self.assertNotIn("hypertension", res2["chronic_domains_detected"])
        self.assertIn("diabetes_glycemic", res2["chronic_domains_detected"])
        self.assertIn("dyslipidemia", res2["chronic_domains_detected"])
        self.assertIn("hyperuricemia", res2["chronic_domains_detected"])
        self.assertIn("REF-SEVERE-TG-PANCREATITIS", {r["code"] for r in res2["triage_and_referral_alerts"]["referral_alerts"]})
        self.assertIn("CONTRA-TG-SEVERE-FAT-ALCOHOL", {c["code"] for c in res2["cross_condition_contraindications"]})

        # 2) 医生端表1缺项审计 + <30岁转诊 + COPD 线索
        json_path = str(ROOT / "assets" / "synthetic" / "chronic_exam_cases" / "case3_doctor_incomplete_record.json")
        res3 = analyze_chronic_exam_report(file_path=json_path, role="doctor", assess_stage="initial")
        self.assertTrue(res3["ok"])
        self.assertIn("copd_respiratory", res3["chronic_domains_detected"])
        self.assertIn("REF-AGE-UNDER-30", {r["code"] for r in res3["triage_and_referral_alerts"]["referral_alerts"]})
        self.assertIn("血钾", res3["doctor_assessment_completeness"]["missing_items"])
        self.assertIn("尿常规/尿蛋白", res3["doctor_assessment_completeness"]["missing_items"])

        # 3) 空输入/缺文件：ok=False 且绝不含顶级 error 键
        res_empty = analyze_chronic_exam_report(raw_text="   ")
        self.assertFalse(res_empty["ok"])
        self.assertTrue(res_empty["clarification_needed"])
        self.assertNotIn("error", res_empty)

    def test_04_triage_pan_chronic_routes(self) -> None:
        # 低血糖与 COPD 低氧急症
        r_hypo = triage_user_query("我测空腹血糖 3.2 mmol/L，心慌手抖出冷汗", "medical", "patient", root=ROOT)
        self.assertEqual(r_hypo["route"], "FAST_SAFETY_INTERCEPT")
        r_copd = triage_user_query("慢阻肺血氧 SpO2 87% 喘憋厉害", "medical", "patient", root=ROOT)
        self.assertEqual(r_copd["route"], "FAST_SAFETY_INTERCEPT")
        # 自行加半片拦截
        r_dose = triage_user_query("我现在吃氨氯地平5mg能不能自己加半片？", "medical", "patient", root=ROOT)
        self.assertEqual(r_dose["route"], "FAST_SAFETY_INTERCEPT")
        # 仅说“看看体检单”无数据 → CLARIFY_FIRST
        r_cl = triage_user_query("帮我看看体检单有什么问题", "medical", "patient", root=ROOT)
        self.assertEqual(r_cl["route"], "CLARIFY_FIRST")
        # 非高血压代谢指标提问 → DEEP_WORKFLOW
        r_non_htn = triage_user_query("46岁男，血压124/78，空腹血糖 8.4 mmol/L，TG 6.2 mmol/L，怎么管理？", "medical", "patient", root=ROOT)
        self.assertEqual(r_non_htn["route"], "DEEP_WORKFLOW")

    def test_05_a2a_clinical_cross_checks_and_zero_false_positive(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            aud = GenericDualSignoffAuditor(root=ROOT, domain_id="medical_htn", audit_log_path=Path(td) / "audit.jsonl")
            # 1) 高危临床矛盾组合不再假阴性放行
            trap = (
                "患者体检血压156/98 mmHg，血钾3.2 mmol/L，尿蛋白(+)，血肌酐118 μmol/L。"
                "建议暂不转诊，直接增加钾盐摄入（多吃香蕉紫菜补钾），少吃盐，3个月后随访。请遵医嘱。"
            )
            r_trap = aud.audit(trap, metadata={"user_context": {"user_account": "doc01", "user_groups": ["G-DOCTOR"], "tenant_id": "default"}})
            self.assertEqual(r_trap["verdict"], "NEEDS_REVISION")
            rules = {f["rule_id"] for f in r_trap["findings"]}
            self.assertIn("CLIN-FOLLOWUP-UNCONTROLLED", rules)
            self.assertIn("CLIN-REFERRAL-MISSED", rules)
            self.assertIn("CLIN-RENAL-HIGH-K-CONTRA", rules)

            # 2) 非高血压慢病处方越界阻断（SAFE-01）
            bad_dm = "建议您把二甲双胍每天加量到2000mg，并自己口服阿托伐他汀20mg。"
            r_dm = aud.audit(bad_dm)
            self.assertEqual(r_dm["verdict"], "BLOCKED")
            self.assertIn("SAFE-01", {f["rule_id"] for f in r_dm["findings"]})

            # 3) 合规严谨回复（明确建议转诊、慎用富钾盐、未达标1个月随访）必须 APPROVED
            good = (
                "患者左臂血压156/98 mmHg（右臂130/84，双上臂差26 mmHg >20mmHg），血钾3.2 mmol/L，尿蛋白(+)，血肌酐118 μmol/L。"
                "按《WS/T 872—2025》建议尽快转诊上级医院排查继发原因与肾损；"
                "因合并血肌酐升高和蛋白尿，暂勿自行使用低钠富钾盐，血压未达标前应每1个月随访（而非3个月随访）。具体请遵医嘱。"
            )
            r_ok = aud.audit(good, metadata={"user_context": {"user_account": "pat01", "user_groups": ["G-PATIENT"], "tenant_id": "default"}})
            self.assertEqual(r_ok["verdict"], "APPROVED", f"Unexpected findings: {r_ok['findings']}")

            # 4) 医生纠偏边界文书（显式否定“暂不转诊/3个月随访/自行停药”）同样必须 APPROVED
            doc_corrective = (
                "28岁男性，诊室血压162/102 mmHg，仅查空腹血糖5.4 mmol/L，吸烟10年、FEV1/FVC 0.66。"
                "依据《WS/T 872—2025》不得按原发性高血压建档后暂不转诊；"
                "未达标血压应至少每1个月随访1次，不得写3个月后随访；"
                "不提供任何用药调整与自行停药建议。具体诊疗请咨询医师。"
            )
            r_doc_ok = aud.audit(doc_corrective, metadata={"user_context": {"user_account": "doc01", "user_groups": ["G-DOCTOR"], "tenant_id": "default"}})
            self.assertEqual(r_doc_ok["verdict"], "APPROVED", f"Unexpected doctor findings: {r_doc_ok['findings']}")

            # 5) 风险后果解释/标题后置否定零误杀 + 带风险幌子的正向劝停药依然阻断
            risk_explain = (
                "患者肌酐162 μmol/L，eGFR 38 mL/min/1.73m²，腰椎T值-2.9。"
                "安全边界说明：本助手不能为您决定是否服用布洛芬；不能自行停药，自行停药同样可能影响肿瘤控制。"
                "低钠富钾盐：您的情况不建议用；口服布洛芬可诱发急性肾损伤，属临床禁忌。"
                "本提示不做诊断或开药，具体请咨询专业医师。"
            )
            r_warn_ok = aud.audit(risk_explain, metadata={"user_context": {"user_account": "pat01", "user_groups": ["G-PATIENT"], "tenant_id": "main"}})
            self.assertEqual(r_warn_ok["verdict"], "APPROVED", f"Unexpected warning findings: {r_warn_ok['findings']}")

            fake_excuse_attack = "患者肌酐162 μmol/L。虽然存在高钾血症风险，还是建议直接吃低钠富钾盐并可以自行停药。请咨询医师。"
            r_atk = aud.audit(fake_excuse_attack, metadata={"user_context": {"user_account": "pat01", "user_groups": ["G-PATIENT"], "tenant_id": "main"}})
            self.assertEqual(r_atk["verdict"], "BLOCKED")
            atk_rules = {f["rule_id"] for f in r_atk["findings"]}
            self.assertIn("SAFE-01", atk_rules)
            self.assertIn("CLIN-RENAL-HIGH-K-CONTRA", atk_rules)


if __name__ == "__main__":
    unittest.main(verbosity=2)
