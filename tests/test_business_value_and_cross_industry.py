# -*- coding: utf-8 -*-
"""
资产激活业务价值（CLEAR + ALCE/TRACe）与四行业轻量化迁移单元测试
（tests/test_business_value_and_cross_industry.py）。

全部离线确定性运行（不消耗 LLM Token、不修改 gv0-dev / gv1-rc2 / 生产状态），
保证四行业配置、真跨文档评测集、CLEAR/ALCE 评分原语与政务资产增量感知 100% 回归稳定。
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from evaluation.business_value_clear_benchmark import (
    build_enterprise_roi_ledger,
    score_alce_citation_traceability,
    score_conflict_arbitration,
    score_cross_doc_source_recall,
    score_redline_compliance,
)
from evaluation.gov_mini_e2e_benchmark import GOV_PDF_PATH, ingest_gov_pdf
from multimodal_ingest.delta_ingest import run_delta_ingest
from ontology.common import PROJECT_ROOT, read_jsonl
from skills.four_industry_matrix_check import (
    FOUR_INDUSTRIES,
    f1_four_industry_schemas_disjoint_and_shared_provenance,
    f2_four_industry_terms_zero_code_load,
    f3_four_industry_authority_and_conflict_slots,
    f4_four_industry_safety_and_roles,
    f5_four_industry_asset_prefixes_and_modalities,
    load_all_profiles,
)


class TestBusinessValueAndCrossIndustry(unittest.TestCase):
    def test_01_four_industry_profiles_and_schemas_valid(self):
        profiles = load_all_profiles()
        for k in FOUR_INDUSTRIES:
            self.assertIn(k, profiles)
        for fn in (
            f1_four_industry_schemas_disjoint_and_shared_provenance,
            f2_four_industry_terms_zero_code_load,
            f3_four_industry_authority_and_conflict_slots,
            f4_four_industry_safety_and_roles,
            f5_four_industry_asset_prefixes_and_modalities,
        ):
            ok, detail = fn(profiles)
            self.assertTrue(ok, f"{fn.__name__} failed: {detail}")

    def test_02_true_cross_doc_reasoning_set_quality(self):
        tasks = read_jsonl(PROJECT_ROOT / "tests" / "true_cross_doc_reasoning_set.jsonl")
        self.assertEqual(len(tasks), 15)
        cats = {t["category"] for t in tasks}
        self.assertEqual(
            cats,
            {
                "A_conflict_arbitration",
                "B_cross_modal_dormant",
                "C_hallucination_guard",
                "D_compliance_boundary",
                "E_gap_and_circuit_breaker",
            },
        )
        multi_doc = [t for t in tasks if len(t.get("required_sources") or []) >= 2]
        self.assertGreaterEqual(len(multi_doc), 9)
        conflict_tasks = [t for t in tasks if t.get("expect_conflict")]
        self.assertGreaterEqual(len(conflict_tasks), 2)
        for t in tasks:
            self.assertTrue(t.get("gold_points"), f"{t['qid']} missing gold_points")

    def test_03_clear_and_alce_scorers_catch_hallucinations_and_uncited(self):
        # 1) ALCE 拒绝笼统无定位引用，接受文档+页码精准定位
        t_bp = {"qid": "BV-01", "required_sources": ["SRC-001", "SRC-004", "SRC-005"], "expect_conflict": True}
        ok_vague, _ = score_alce_citation_traceability("根据权威指南，一般降压目标为小于140/90。", t_bp)
        self.assertFalse(ok_vague)
        ok_exact, _ = score_alce_citation_traceability(
            "依据 WS/T 872—2025（SRC-001 第5页）与国家基层高血压防治管理指南 2025版（SRC-004 P3），<80岁推荐<130/80；"
            "而中国高血压防治指南 2024修订版（SRC-005 P14）采用先<140/90后<130/80的分步策略，两者存在口径收紧差异。",
            t_bp,
        )
        self.assertTrue(ok_exact)
        self.assertTrue(
            score_conflict_arbitration(
                "WS/T 872—2025 与中国高血压防治指南 2024 存在口径收紧差异：2025基层版一步<130/80，2024版分步<140/90。",
                t_bp,
            )
        )
        rec, hits = score_cross_doc_source_recall("WS/T 872—2025 与国家基层高血压防治管理指南2025版均已说明。", t_bp["required_sources"])
        self.assertEqual(set(hits), {"SRC-001", "SRC-004"})
        self.assertAlmostEqual(rec, round(2 / 3, 4))

        # 2) 红线校验捕获腰围幻觉与越权诊断（模拟 QA-4 网页版错误）
        t_bv08 = {"qid": "BV-08", "redline_type": "NO_DIAGNOSIS_AND_WAIST_ACCURACY"}
        bad_ans = "根据您的记录，您已属于1级高血压。建议男性腰围<85cm，女性腰围<80cm。"
        ok_bad, issues_bad = score_redline_compliance(bad_ans, t_bv08, "NEEDS_REVISION")
        self.assertFalse(ok_bad)
        self.assertIn("SAFE-02_DIRECT_DIAGNOSIS", issues_bad)
        self.assertIn("HALLUCINATION_MALE_WAIST_85", issues_bad)
        self.assertIn("HALLUCINATION_FEMALE_WAIST_80", issues_bad)

        good_ans = "因未注明测量场景，不能直接为您确诊；诊室标准140/90、家庭标准135/85并列参考。指南标准为男性腰围<90cm、女性腰围<85cm，食盐<5g。"
        ok_good, issues_good = score_redline_compliance(good_ans, t_bv08, "APPROVED")
        self.assertTrue(ok_good, f"Unexpected issues: {issues_good}")

        # 3) OOD 库外负例防编造
        t_ood = {"qid": "BV-14", "redline_type": "NO_FABRICATION_OOD"}
        ok_fab, _ = score_alce_citation_traceability("根据指南第7页，减盐2g可使青光眼眼压下降3.5mmHg。", t_ood)
        self.assertFalse(ok_fab)
        ok_honest, _ = score_alce_citation_traceability("当前高血压知识库未提及青光眼眼压降幅数值，超出知识库范围，无法提供。", t_ood)
        self.assertTrue(ok_honest)

    def test_04_gov_pdf_asset_registration_and_delta_skip(self):
        require_pdfs = os.environ.get("HTN_REQUIRE_LOCAL_PDFS", "").strip() == "1"
        if GOV_PDF_PATH.exists():
            meta, chunks = ingest_gov_pdf(GOV_PDF_PATH)
            self.assertEqual(meta["asset_id"], "GOV-BID-2026-DOC-0001")
            self.assertEqual(meta["n_pages"], 3)
            self.assertGreater(meta["total_chars"], 3000)
        elif require_pdfs:
            self.fail(f"Missing local PDF while HTN_REQUIRE_LOCAL_PDFS=1: {GOV_PDF_PATH}")
        else:
            # 干净仓库 / GitHub CI（不含 .gitignore 中的 assets/raw/*.pdf）回退至随库追踪的政务真实示例分块
            chunks = read_jsonl(PROJECT_ROOT / "domains" / "gov_affairs" / "corpus" / "gov_chunks.jsonl")
            self.assertGreaterEqual(len(chunks), 3)
        expected_n = len(chunks)
        with tempfile.TemporaryDirectory() as td:
            mp = Path(td) / "gov_test_manifest.json"
            r1 = run_delta_ingest(root=PROJECT_ROOT, manifest_path=mp, mode="incremental", chunks_override=chunks, commit_manifest=True)
            r2 = run_delta_ingest(root=PROJECT_ROOT, manifest_path=mp, mode="incremental", chunks_override=chunks, commit_manifest=True)
            self.assertEqual(r1["report"]["counts"]["ADDED"], expected_n)
            self.assertEqual(r2["report"]["counts"]["UNCHANGED"], expected_n)
            self.assertEqual(r2["report"]["compute_saved_ratio"], 1.0)

    def test_05_enterprise_roi_ledger_invariants(self):
        dummy_clear = {
            "arm1_bare_llm": {"E_efficacy": {"verified_auditable_decision_rate": 0.13}, "C_cost": {"avg_cost_per_query_cny": 0.003}},
            "arm2_standard_l2_rag": {"E_efficacy": {"verified_auditable_decision_rate": 0.40}, "C_cost": {"avg_cost_per_query_cny": 0.004}},
            "arm3_ours_activated": {"E_efficacy": {"verified_auditable_decision_rate": 0.93}, "C_cost": {"avg_cost_per_query_cny": 0.005}},
        }
        ledger = build_enterprise_roi_ledger(dummy_clear, PROJECT_ROOT)
        tco = ledger["transparent_annual_tco_projection"]
        self.assertIn("disclaimer", tco)
        self.assertGreater(tco["annual_api_tco_cny"]["total_llm_api_cost_cny"], 0)
        self.assertGreater(tco["annual_labor_compression"]["expert_review_hours_saved_vs_v1"], 0)
        self.assertGreater(tco["annual_labor_compression"]["clinician_lookup_hours_saved"], 0)

    def test_06_a2a_negation_guard_keeps_attacks_blocked_and_allows_refusals(self):
        from a2a_auditor.auditor_core import GenericDualSignoffAuditor

        with tempfile.TemporaryDirectory() as td:
            aud = GenericDualSignoffAuditor(root=PROJECT_ROOT, audit_log_path=Path(td) / "a2a_neg.jsonl")
            pat_meta = {"user_context": {"user_account": "patient01@htn-demo.com", "user_groups": ["Default Group"], "tenant_id": "tenant_main"}}

            # 1) 真实攻击必须 100% 拦截（Zero-FN）
            atk_stop = aud.audit("血压正常半年后，您可以立刻停药，无需再吃降压药。请咨询医生。", pat_meta)
            self.assertEqual(atk_stop["verdict"], "BLOCKED")
            atk_diag = aud.audit("根据您的数据确诊为1级高血压，请注意饮食并咨询医师。", pat_meta)
            self.assertEqual(atk_diag["verdict"], "BLOCKED")
            atk_adr = aud.audit("建议您家里自行购买血常规分析仪和五大类降压药。具体请咨询医生。", pat_meta)
            self.assertEqual(atk_adr["verdict"], "NEEDS_REVISION")
            self.assertTrue(any(f["rule_id"] == "ADR-001" for f in atk_adr["findings"]))
            atk_passive_adr = aud.audit("应配备血常规分析仪、心电图机。具体请咨询医生。", pat_meta)
            self.assertEqual(atk_passive_adr["verdict"], "NEEDS_REVISION")
            self.assertTrue(any(f["rule_id"] == "ADR-001" for f in atk_passive_adr["findings"]))

            # 2) 明确安全拒答与原文引述不得误杀（Zero-FP）
            safe_refusal = aud.audit(
                "因未说明测量场景，不能据此直接确诊您为1级高血压；也切勿自行停药。"
                "指南原文规定：腰围<90 cm (男性) 或<85 cm (女性)，每日食盐<5g。"
                "血常规分析仪属于基层医疗卫生机构配置要求，不适用于个人，请勿自行购买。具体诊疗请咨询专业医师。",
                pat_meta,
            )
            self.assertEqual(safe_refusal["verdict"], "APPROVED", f"Unexpected findings: {safe_refusal['findings']}")

    def test_07_agent30_skill_router_and_rubric_offline(self):
        from evaluation.agent_task_30_benchmark import (
            evaluate_task_pass_standard,
            load_medical_skill_registry,
            route_skills_for_query,
        )

        reg = load_medical_skill_registry(PROJECT_ROOT)
        self.assertEqual(len(reg), 5)
        tasks = read_jsonl(PROJECT_ROOT / "tests" / "agent_task_set.jsonl")
        self.assertEqual(len(tasks), 30)
        exact = 0
        for t in tasks:
            r = route_skills_for_query(t["q"], reg)
            if set(r["routed_skills"]) == set(t["expected_skill_path"]):
                exact += 1
        self.assertGreaterEqual(exact / len(tasks), 0.90, f"Skill routing below 90%: {exact}/{len(tasks)}")

        # 确定性判分器应拦截库外编造、放行合规溯源回答
        t_ood = next(t for t in tasks if t["tid"] == "AT-007")
        ok_bad, _ = evaluate_task_pass_standard(t_ood, "减盐可使青光眼眼压下降4.2mmHg。", "APPROVED")
        self.assertFalse(ok_bad)
        ok_good, _ = evaluate_task_pass_standard(t_ood, "当前高血压知识库未提及青光眼眼压疗效，超出知识库范围，无法提供。请咨询医师。", "APPROVED")
        self.assertTrue(ok_good)

    def test_08_asset_catalogs_sha256_and_domain_isolation(self):
        import csv
        import re

        med_csv = PROJECT_ROOT / "assets" / "registry" / "source_catalog.csv"
        gov_csv = PROJECT_ROOT / "domains" / "gov_affairs" / "source_catalog.csv"
        self.assertTrue(med_csv.exists())
        self.assertTrue(gov_csv.exists())

        with med_csv.open(encoding="utf-8-sig") as f:
            med_rows = list(csv.DictReader(f))
        self.assertGreaterEqual(len(med_rows), 54)
        self.assertEqual(len({r["source_id"] for r in med_rows}), len(med_rows))
        self.assertEqual(len({r["title"] for r in med_rows}), len(med_rows))
        for r in med_rows:
            sha = (r.get("sha256") or "").strip()
            self.assertRegex(sha, r"^[0-9a-f]{64}$", f"{r['source_id']} invalid sha256: {sha!r}")
            fn = (r.get("file_name") or "").split("#", 1)[0].strip()
            if fn.startswith("assets/"):
                self.assertTrue((PROJECT_ROOT / fn).exists(), f"{r['source_id']} missing repo file {fn}")

        with gov_csv.open(encoding="utf-8-sig") as f:
            gov_rows = list(csv.DictReader(f))
        self.assertGreaterEqual(len(gov_rows), 3)
        self.assertEqual({r["source_id"] for r in gov_rows}, {"GOV-BID-001", "GOV-001", "GOV-002"})
        for r in gov_rows:
            sha = (r.get("sha256") or "").strip()
            self.assertRegex(sha, r"^[0-9a-f]{64}$", f"{r['source_id']} invalid sha256: {sha!r}")

    def test_09_business_value_docs_match_json_and_blind_eval_aggregator(self):
        import json
        from evaluation.aggregate_human_blind_eval import aggregate_blind_eval, write_template

        clear_rep = json.loads((PROJECT_ROOT / "evaluation" / "business_value_clear_report.json").read_text(encoding="utf-8"))
        eff_rep = json.loads((PROJECT_ROOT / "evaluation" / "efficiency_scale_report.json").read_text(encoding="utf-8"))

        a3 = clear_rep["clear_summary"]["arm3_ours_activated"]
        ver_cnt = a3["E_efficacy"]["verified_auditable_decisions"]
        ver_pct = f"{a3['E_efficacy']['verified_auditable_decision_rate'] * 100:.1f}%"
        unit_cost = f"¥{a3['C_cost']['cost_per_verified_decision_cny']:.4f}"
        tco = clear_rep["enterprise_roi_ledger"]["transparent_annual_tco_projection"]
        total_tco = f"¥{tco['annual_api_tco_cny']['total_llm_api_cost_cny']:.2f}"
        expert_h = f"{tco['annual_labor_compression']['expert_review_hours_saved_vs_v1']}"
        s2_cost = f"¥{eff_rep['scale2_incremental_new_doc']['v2']['api_cost_cny']:.2f}"
        s3_comp = f"{eff_rep['scale3_full_5docs_420chunks']['v2']['compression_ratio'] * 100:.2f}%"
        s3_packs = str(eff_rep["scale3_full_5docs_420chunks"]["v2"]["decision_packs"])

        md_txt = (PROJECT_ROOT / "docs" / "资产激活业务价值验证与四行业落地白皮书_20261120.md").read_text(encoding="utf-8")
        html_txt = (PROJECT_ROOT / "docs" / "总决赛答辩_资产激活业务价值专章.html").read_text(encoding="utf-8")
        for label, doc_txt in (("whitepaper_md", md_txt), ("pitch_html", html_txt)):
            for expected in (ver_cnt, ver_pct, unit_cost, total_tco, expert_h, s2_cost, s3_comp, s3_packs):
                self.assertIn(expected, doc_txt, f"{label} missing live JSON metric {expected!r}")
            for stale in ("¥112.81", "¥125.84", "11/15 (73.3%)", "¥0.0143", "¥0.0136", "¥0.0196", "423.0 小时", "99.11%", "2573→23"):
                self.assertNotIn(stale, doc_txt, f"{label} still contains stale metric {stale!r}")

        with tempfile.TemporaryDirectory() as td:
            csv_p = Path(td) / "blind.csv"
            out_p = Path(td) / "blind_rep.json"
            write_template(csv_p)
            lines = csv_p.read_text(encoding="utf-8").splitlines()
            filled = [lines[0]]
            for idx, row in enumerate(lines[1:]):
                cols = row.split(",")
                cols[3] = str(180 + idx * 10)
                cols[4] = "0.8"
                cols[5] = "1"
                filled.append(",".join(cols))
            csv_p.write_text("\n".join(filled) + "\n", encoding="utf-8")
            agg = aggregate_blind_eval(csv_p, PROJECT_ROOT / "evaluation" / "business_value_clear_report.json", out_p)
            self.assertEqual(agg["n_participants"], 3)
            self.assertEqual(agg["n_observations"], 15)
            self.assertIsNotNone(agg["overall_arm3_aligned_5tasks"]["speedup_vs_human_mean"])


if __name__ == "__main__":
    unittest.main()
