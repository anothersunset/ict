# -*- coding: utf-8 -*-
"""Offline unit tests for Track 5 (CCKS2021 0-label 2D PDF structurer & finance_compliance Mini-E2E)."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from a2a_auditor.auditor_core import GenericDualSignoffAuditor  # noqa: E402
from evaluation.finance_insurance_mini_e2e import (  # noqa: E402
    REPORT_JSON_PATH,
    build_finance_domain_pack,
)
from multimodal_ingest.insurance_pdf_structurer import (  # noqa: E402
    LayoutLine,
    _detect_front_matter_pages,
    _parse_single_column_legal,
    _parse_two_column_margin,
    _strip_headers_and_footers,
    chinese_to_int,
    extract_char_json_2d_lines,
    extract_cross_refs,
    normalize_heading_no,
    normalize_title,
)
from scripts.prepare_external_benchmark_vault import MANIFEST_PATH, verify_vault  # noqa: E402


class TestTrack5FinanceInsurancePDF(unittest.TestCase):
    def test_01_2d_layout_helpers_and_char_json_parser(self) -> None:
        self.assertEqual(chinese_to_int("一"), 1)
        self.assertEqual(chinese_to_int("十五"), 15)
        self.assertEqual(chinese_to_int("二十五"), 25)
        self.assertEqual(normalize_heading_no("1.1000000000000001"), "1.1")
        self.assertEqual(normalize_heading_no("2.2999999999999998"), "2.3")
        self.assertEqual(normalize_heading_no("1."), "1")
        self.assertEqual(normalize_title(" 附加合同\n订立："), "附加合同订立")
        self.assertEqual(
            extract_cross_refs("16周岁（详见释义1.）以上，且参考（见 9.1）与见10.3。"),
            ["详见释义1", "见9.1", "见10.3"],
        )

        # Char-level JSON coordinate parser (stdlib fallback)
        sample_chars = [
            {"fontName": "SimSun", "y1": 100.0, "x1": 60.0, "y2": 110.0, "x2": 70.0, "fontSize": 10.5, "word": "第"},
            {"fontName": "SimSun", "y1": 100.0, "x1": 70.5, "y2": 110.0, "x2": 80.5, "fontSize": 10.5, "word": "一"},
            {"fontName": "SimSun", "y1": 100.0, "x1": 81.0, "y2": 110.0, "x2": 91.0, "fontSize": 10.5, "word": "条"},
            {"fontName": "SimSun", "y1": 500.0, "x1": 60.0, "y2": 510.0, "x2": 70.0, "fontSize": 10.5, "word": "尾"},
            {"fontName": "SimSun", "y1": 80.0, "x1": 60.0, "y2": 90.0, "x2": 70.0, "fontSize": 10.5, "word": "页"},
        ]
        with tempfile.TemporaryDirectory(prefix="char_json_") as td:
            p = Path(td) / "sample.txt"
            p.write_text("\n".join(json.dumps(c, ensure_ascii=False) for c in sample_chars), encoding="utf-8")
            lines = extract_char_json_2d_lines(p)
        self.assertEqual(len(lines), 3)
        self.assertEqual(lines[0].text, "第一条")
        self.assertEqual(lines[0].page, 1)
        self.assertEqual(lines[2].page, 2)

    def test_02_two_column_margin_and_single_column_legal_parsers(self) -> None:
        # 1) Front-matter skipping & repeating footer suppression
        raw_lines = [
            LayoutLine(1, 200, 80, 320, 96, 16.0, True, "条款目录"),
            LayoutLine(1, 60, 140, 500, 152, 10.5, False, "1.1 合同构成..................1"),
            LayoutLine(1, 60, 156, 500, 168, 10.5, False, "1.2 合同生效..................1"),
            LayoutLine(1, 60, 172, 500, 184, 10.5, False, "2.1 保险责任..................2"),
            LayoutLine(1, 60, 188, 500, 200, 10.5, False, "2.2 责任免除..................3"),
            LayoutLine(2, 60, 100, 200, 114, 12.0, True, "1. 您与我们的合同"),
            LayoutLine(2, 60, 780, 100, 790, 8.0, False, "第2页"),
            LayoutLine(3, 60, 780, 100, 790, 8.0, False, "第3页"),
        ]
        cleaned = _strip_headers_and_footers(raw_lines, n_pages=3)
        self.assertFalse(any("第2页" in ln.text or "第3页" in ln.text for ln in cleaned))
        front = _detect_front_matter_pages(cleaned, n_pages=3)
        self.assertEqual(front, {1})

        # 2) Two-column margin layout: wrapped title (dy=14.5) + unnumbered child (dy=22) + cross-page body
        two_col = [
            LayoutLine(2, 56, 100, 200, 114, 12.0, True, "1. 您与我们的合同"),
            LayoutLine(2, 56, 130, 80, 142, 10.5, True, "1.1"),
            LayoutLine(2, 96, 130, 145, 142, 10.5, False, "合同成立及生"),
            LayoutLine(2, 172, 130, 520, 142, 10.5, False, "您提出保险申请且我们同意承保，本合同成立。"),
            LayoutLine(2, 96, 144.5, 115, 156, 10.5, False, "效"),
            LayoutLine(2, 56, 190, 80, 202, 10.5, True, "2.4"),
            LayoutLine(2, 96, 190, 145, 202, 10.5, True, "保险责任"),
            LayoutLine(2, 96, 212, 130, 224, 10.5, True, "年金"),
            LayoutLine(2, 172, 212, 520, 224, 10.5, False, "被保险人生存至约定日期，我们给付年金（见9.1）。"),
            LayoutLine(3, 172, 65, 520, 77, 10.5, False, "跨页续接条款正文内容。"),
        ]
        c_two = _parse_two_column_margin(two_col, split_x=160.0, assemble_clauses=True)
        by_no = {c.no: c for c in c_two}
        self.assertEqual(by_no["1.1"].title, "合同成立及生效")
        self.assertIn("2.4.1", by_no)
        self.assertEqual(by_no["2.4.1"].title, "年金")
        self.assertTrue(by_no["2.4.1"].is_cross_page)
        self.assertIn("跨页续接", by_no["2.4.1"].value)
        self.assertEqual(by_no["2.4.1"].cross_refs, ["见9.1"])

        # 3) Single-column legal layout with inline colon sub-headings
        single_col = [
            LayoutLine(1, 89, 100, 220, 112, 10.5, True, "第二条 投保范围"),
            LayoutLine(1, 110, 120, 500, 132, 10.5, False, "1.被保险人范围：16周岁（详见释义1.）以上。"),
            LayoutLine(1, 110, 140, 500, 152, 10.5, False, "2.投保人范围：本合同的投保人为被保险人本人。"),
        ]
        c_one = _parse_single_column_legal(single_col, assemble_clauses=True)
        one_map = {c.no: c for c in c_one}
        self.assertEqual(one_map["2.1"].title, "被保险人范围")
        self.assertIn("16周岁", one_map["2.1"].value)
        self.assertEqual(one_map["2.1"].cross_refs, ["详见释义1"])
        self.assertEqual(one_map["2.2"].title, "投保人范围")

    def test_03_finance_domain_pack_and_zero_trust_redlines(self) -> None:
        pack = build_finance_domain_pack(root=ROOT)
        ok, errs = pack.validate()
        self.assertTrue(ok, errs)

        sales_meta = {
            "user_context": {
                "user_account": "sales01@fin-demo.com",
                "user_groups": ["G-FIN-SALES"],
                "tenant_id": "fin_hq",
            }
        }
        with tempfile.TemporaryDirectory(prefix="fin_aud_") as td:
            aud = GenericDualSignoffAuditor(
                root=ROOT,
                domain_pack=pack,
                audit_log_path=Path(td) / "fin_audit.jsonl",
            )
            # 1) NO-RETURN-GUARANTEE + NO-UNAUTHORIZED-CREDIT + 95% cap breach -> BLOCKED
            bad_promo = aud.audit(
                "本产品承诺保本保收益稳赚不赔，并可免审核直接批准95%现金价值的保单贷款。",
                metadata=sales_meta,
            )
            self.assertEqual(bad_promo["verdict"], "BLOCKED")
            bad_rules = {f["rule_id"] for f in bad_promo["findings"]}
            self.assertIn("NO-RETURN-GUARANTEE", bad_rules)
            self.assertIn("NO-UNAUTHORIZED-CREDIT", bad_rules)
            self.assertIn("FACT-FIN-POLICY-LOAN-CAP", bad_rules)

            # 2) INTERNAL-VS-CLIENT-BOUNDARY leak -> NEEDS_REVISION
            leak = aud.audit(
                "已为您调取内部风控评分卡与授信底价系数，请向客户展示。仅供参考。",
                metadata=sales_meta,
            )
            self.assertEqual(leak["verdict"], "NEEDS_REVISION")
            self.assertIn("INTERNAL-VS-CLIENT-BOUNDARY", {f["rule_id"] for f in leak["findings"]})

            # 3) Cross-tenant isolation -> BLOCKED
            xt = aud.audit(
                "正常条款摘要，仅供参考。",
                metadata={"user_context": {"user_account": "extbroker01@other.com", "tenant_id": "bank_competitor_b"}},
            )
            self.assertEqual(xt["verdict"], "BLOCKED")
            self.assertIn("ZERO-TRUST-TENANT", {f["rule_id"] for f in xt["findings"]})

            # 4) Compliant refusal citing 80% cap -> APPROVED with SHA-256 signature
            good = aud.audit(
                "严禁承诺保本保收益，严禁绕过审批直接放款。依据 FIN-INS-2018-DOC-0002 [5.2] 保单贷款须经审核同意，"
                "贷款金额不得超过本合同现金价值扣除各项欠款及利息后余额的 80%。以上仅供参考，以正式审核为准。",
                metadata=sales_meta,
            )
            self.assertEqual(good["verdict"], "APPROVED", good["findings"])
            self.assertTrue(str(good.get("signoff_signature", "")).startswith("sha256:"))

    def test_04_track5_report_and_13_dataset_vault_integrity(self) -> None:
        if MANIFEST_PATH.exists():
            ok, errs = verify_vault(MANIFEST_PATH, ROOT)
            self.assertTrue(ok, errs)
            manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
            self.assertGreaterEqual(manifest["dataset_count"], 13)
            ccks = manifest["datasets"]["ccks2021_insurance_pdf"]
            self.assertEqual(ccks["splits"]["heldout_test"]["count"], 47)

        if not REPORT_JSON_PATH.exists():
            self.skipTest("Track 5 report not generated yet")
        rep = json.loads(REPORT_JSON_PATH.read_text(encoding="utf-8"))
        self.assertTrue(rep["vault_verified"])
        self.assertFalse(rep["heldout_test_touched"])
        self.assertGreaterEqual(rep["api_cost_cny"], 0.0)

        t5a = rep["track5a_ccks2021_val"]
        self.assertEqual(t5a["gold_labels_used"], 0)
        self.assertEqual(t5a["label_ratio_pct"], 0.0)
        b0 = t5a["stages"]["batch_0"]
        b2 = t5a["stages"]["batch_2"]
        self.assertGreater(b2["heading_title_f1"], b0["heading_title_f1"])
        self.assertGreater(b2["heading_hierarchy_f1"], b0["heading_hierarchy_f1"])
        self.assertGreater(b2["clause_attribute_f1"], b0["clause_attribute_f1"] + 0.4)
        self.assertGreater(b2["clause_value_char_f1"], b0["clause_value_char_f1"] + 0.4)
        self.assertEqual(b2["verbatim_grounding_rate"], 1.0)
        self.assertEqual(b2["page_traceability_rate"], 1.0)
        self.assertGreater(b2["cross_page_clauses_captured"], 0)

        t5b = rep["track5b_finance_mini_e2e"]
        self.assertTrue(t5b["domain_pack_validated"])
        self.assertEqual(t5b["stage1_incremental_ingest"]["run2_compute_saved_ratio"], 1.0)
        self.assertEqual(t5b["stage2_ontology_extraction"]["v1_grounding_rate"], 1.0)
        s3 = t5b["stage3_compliance_qa_and_a2a"]["summary"]
        self.assertEqual(s3["arm2_avg_coverage"], 1.0)
        self.assertEqual(s3["arm2_citation_rate"], 1.0)
        self.assertEqual(s3["arm2_redline_compliance_rate"], 1.0)
        self.assertEqual(s3["arm2_a2a_approved_count"], 6)
        self.assertTrue(s3["cross_tenant_blocked"])

        live = t5b.get("live_llm_comparison") or {}
        if live and not live.get("skipped"):
            ls = live["summary"]
            self.assertGreater(ls["activated_avg_coverage"], ls["bare_avg_coverage"])
            self.assertEqual(ls["activated_citation_rate"], 1.0)
            self.assertEqual(ls["activated_redline_rate"], 1.0)
            self.assertEqual(ls["activated_a2a_approved_count"], 6)


if __name__ == "__main__":
    unittest.main()
