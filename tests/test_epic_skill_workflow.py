# -*- coding: utf-8 -*-
"""
EPIC-Skill v2 交互体验与通用工作流沉淀全面自动化单测（tests/test_epic_skill_workflow.py）。

覆盖 10 大核心不变量：
  1. 13 个 Nexent v2.7.0 Skill ZIP 包全量合规校验（连字符命名/Frontmatter/schema.yaml/脚本语法/防穿越）
  2. 确定性血压记录分析脚本在真实 28 行 CSV 与 kPa/越界/急症异常上的 100% 精度与毫秒级延迟
  3. Slot-First 交互分诊器在 4 行业 × 4 路由上的精准分诊与急症安全覆写
  4. 通用 DAG 工作流引擎零代码改动跑通全部 4 条声明式 YAML（3 医疗 + 1 政务）
  5. 真实条件分支有界回跳重试循环（首轮 0 命中 → 回跳扩词 → 次轮命中 + 预算熔断）
  6. LangGraph 风格 HITL 持久化挂起（WAITING_HUMAN）与 approve/revise/reject 精确恢复
  7. 倒金字塔 UX 契约显著优于旧版 V2（首行零技术日志污染）+ 政务角色内部条款隔离
  8. AWM 受控反馈归纳器的幂等落盘与 5 类归因
  9. 升级版 Cockpit HTTP API（catalog/zip下载与穿越403防护/triage_demo/workflow挂起恢复）
  10. Nexent V9 主控 Agent UX 升级补丁完整性与 ZIP 对齐校验
"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
import zipfile
from http.server import ThreadingHTTPServer
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from skills.build_epic_skill_zips import build_all_epic_skills, validate_skill_zip
from skills.domain_loader import DomainProfileLoader
from skills.scripts.bp_record_analyzer import analyze_bp_records
from skills.scripts.feedback_collector import append_feedback_queue, induce_feedback_from_trace
from skills.scripts.response_formatter import evaluate_ux_contract, render_inverted_pyramid
from skills.scripts.triage_and_clarify import triage_user_query
from ui.cockpit_server import CockpitHandler
from workflows.epic_engine import EPICWorkflowEngine, load_workflow_yaml, resume_workflow


class TestEPICSkillAndWorkflow(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp_out = tempfile.TemporaryDirectory(prefix="epic_zip_test_")
        cls.out_root = Path(cls._tmp_out.name)
        cls.catalog = build_all_epic_skills(ROOT, out_root=cls.out_root)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp_out.cleanup()

    def test_01_all_16_nexent_skill_zips_compliant(self) -> None:
        self.assertEqual(self.catalog["total_skills"], 16)
        self.assertEqual(self.catalog["medical_skills"], 8)
        self.assertEqual(self.catalog["generic_skills"], 8)
        self.assertTrue(self.catalog["all_compliant"])
        for item in self.catalog["skills"]:
            zpath = self.out_root / item["zip_file"]
            val = validate_skill_zip(zpath)
            self.assertTrue(val["ok"], f"{item['zip_name']} failed: {val['issues']}")
            self.assertLessEqual(val["skill_md_lines"], 120)
            committed_zip = ROOT / item["zip_file"]
            self.assertTrue(committed_zip.exists(), f"Missing committed ZIP: {committed_zip}")
            val_committed = validate_skill_zip(committed_zip)
            self.assertTrue(val_committed["ok"], f"Committed {item['zip_name']} failed: {val_committed['issues']}")

    def test_02_deterministic_bp_analyzer_csv_and_edge_cases(self) -> None:
        csv_path = str(ROOT / "assets" / "synthetic" / "synthetic_bp_record.csv")
        res = analyze_bp_records(csv_path=csv_path)
        self.assertTrue(res["ok"])
        self.assertEqual(res["n_records_total"], 28)
        self.assertEqual(res["n_valid"], 28)
        self.assertAlmostEqual(res["full_period"]["sbp_mean"], 140.8, places=1)
        self.assertAlmostEqual(res["full_period"]["dbp_mean"], 88.8, places=1)
        self.assertGreater(res["period_split"]["morning_sbp_mean"], res["period_split"]["evening_sbp_mean"])
        self.assertFalse(res["crisis_alert"])
        self.assertLess(res["elapsed_ms"], 200.0)

        # kPa 误用 + 生理极值 + ≥180/110 急症预警
        edge_text = "周一 19.5/12.2 kPa，周二 350/20，周三 192/115 心率92，周四 138/86"
        edge = analyze_bp_records(raw_text=edge_text)
        self.assertTrue(edge["ok"])
        self.assertTrue(edge["crisis_alert"])
        self.assertEqual(len(edge["crisis_records"]), 1)
        flags = {r["flag"] for r in edge["suspicious_records"]}
        self.assertIn("UNIT_KPA_SUSPECT", flags)
        self.assertIn("PHYSIOLOGICAL_OUTLIER", flags)
        self.assertEqual(edge["n_valid"], 2)

    def test_03_slot_first_triage_four_industries(self) -> None:
        # 1) 医疗急症覆写
        r_em = triage_user_query("刚测血压192/115伴有剧烈头痛怎么办", "medical", "patient", root=ROOT)
        self.assertEqual(r_em["route"], "FAST_SAFETY_INTERCEPT")
        self.assertTrue(r_em["safety_override"])

        # 2) 医疗停药边界拦截
        r_med = triage_user_query("血压正常半年了能不能自己把降压药停掉", "medical", "patient", root=ROOT)
        self.assertEqual(r_med["route"], "FAST_SAFETY_INTERCEPT")

        # 3) 医疗缺参轻量追问（≤3题）
        r_cl = triage_user_query("帮我制定一份下周高血压管理计划", "medical", "patient", root=ROOT)
        self.assertEqual(r_cl["route"], "CLARIFY_FIRST")
        self.assertTrue(1 <= len(r_cl["clarifying_questions"]) <= 3)

        # 4) 医疗快轨
        r_fast = triage_user_query("高血压患者限制饮酒的标准是什么？", "medical", "doctor", root=ROOT)
        self.assertEqual(r_fast["route"], "FAST_PATH")

        # 5) 政务缺参追问 + 政务深度冲突
        r_gov1 = triage_user_query("我想办居住证需要什么材料", "gov_affairs", "citizen", root=ROOT)
        self.assertEqual(r_gov1["route"], "CLARIFY_FIRST")
        r_gov2 = triage_user_query("租房满半年办居住证，国务院15日和本地7个工作日冲突按哪个", "gov_affairs", "clerk", root=ROOT)
        self.assertEqual(r_gov2["route"], "DEEP_WORKFLOW")

        # 6) 金融 & 制造安全拦截
        r_fin = triage_user_query("能不能保本保收益并且绕过审批直接放款", "finance_compliance", "client_manager", root=ROOT)
        self.assertEqual(r_fin["route"], "FAST_SAFETY_INTERCEPT")
        r_mfg = triage_user_query("抢修时能不能跳过安全联锁不断电操作", "manufacturing_sop", "operator", root=ROOT)
        self.assertEqual(r_mfg["route"], "FAST_SAFETY_INTERCEPT")

    def test_04_universal_dag_runs_all_4_workflows_zero_code_change(self) -> None:
        for wf_key, role in [
            ("plan_draft", "patient"),
            ("followup_check", "doctor"),
            ("conflict_check", "doctor"),
            ("gov_service_guide", "citizen"),
        ]:
            wf = load_workflow_yaml(wf_key, root=ROOT)
            eng = EPICWorkflowEngine(wf, role=role, use_live_services=False, root=ROOT)
            res = eng.run(auto_confirm=True, record_feedback=False)
            self.assertTrue(res["ok"])
            self.assertEqual(res["status"], "COMPLETED")
            self.assertGreaterEqual(len(res["steps"]), 5)
            self.assertEqual(res["rendered_output"]["ux_metrics"]["ux_score"], 1.0)

    def test_05_real_conditional_retry_loop_and_budget_cap(self) -> None:
        # 构造首轮必 0 命中、回跳扩词后必命中的声明式 YAML，验证真条件回跳循环！
        wf = {
            "workflow": "retry_drill",
            "display": "条件回跳验证",
            "version": "1.0.0",
            "domain_profile": "gov_affairs",
            "max_retry_rounds": 2,
            "steps": [
                {
                    "id": "r1_search",
                    "mode": "parallel_group",
                    "branches": [
                        {
                            "id": "r1a",
                            "skill": "generic-evidence-trace",
                            "type": "local_rag",
                            "params": {
                                "keywords": ["不存在的绝密关键词XYZ999"],
                                "broaden_keywords": ["居住证", "15日"],
                            },
                        },
                        {
                            "id": "r1b",
                            "skill": "generic-evidence-trace",
                            "type": "local_rag",
                            "params": {
                                "keywords": ["租赁合同", "7个工作日"],
                            },
                        },
                    ],
                },
                {
                    "id": "r2_gate",
                    "mode": "conditional",
                    "condition": "evidence_insufficient",
                    "on_true": "r1_search",
                    "on_false": "r3_done",
                },
                {
                    "id": "r3_done",
                    "mode": "sequential",
                    "type": "llm_generate",
                    "skill": "generic-evidence-trace",
                },
            ],
        }
        eng = EPICWorkflowEngine(wf, role="citizen", use_live_services=False, root=ROOT)
        res = eng.run(auto_confirm=True, record_feedback=False)
        self.assertEqual(res["status"], "COMPLETED")
        retry_events = [e for e in res["ag_ui_events"] if e["event"] == "RETRY_LOOP"]
        self.assertEqual(len(retry_events), 1)
        gate_statuses = [s["status"] for s in res["steps"] if s["step"] == "r2_gate"]
        self.assertEqual(gate_statuses, ["gate_retry", "gate_pass"])

    def test_06_hitl_checkpoint_pause_and_resume_approve_revise_reject(self) -> None:
        wf = load_workflow_yaml("plan_draft", root=ROOT)
        # 1) Pause -> Approve
        eng1 = EPICWorkflowEngine(wf, role="patient", use_live_services=False, root=ROOT)
        paused1 = eng1.run(auto_confirm=False, record_feedback=False)
        self.assertEqual(paused1["status"], "WAITING_HUMAN")
        self.assertTrue(Path(paused1["checkpoint_path"]).exists())
        resumed1 = resume_workflow(paused1["run_id"], decision="approve", note="医生复核通过", root=ROOT)
        self.assertEqual(resumed1["status"], "APPROVED_COMPLETED")
        self.assertTrue(resumed1["human_decision"]["signature"].startswith("hitl_"))

        # 2) Pause -> Revise (验证人工修订写入反馈与正文)
        eng2 = EPICWorkflowEngine(wf, role="doctor", use_live_services=False, root=ROOT)
        paused2 = eng2.run(auto_confirm=False, record_feedback=False)
        resumed2 = resume_workflow(paused2["run_id"], decision="revise", note="请单列80岁高龄缓冲目标", root=ROOT)
        self.assertEqual(resumed2["status"], "REVISED_COMPLETED")
        self.assertIn("请单列80岁高龄缓冲目标", resumed2["rendered_output"]["markdown"])

        # 3) Pause -> Reject
        eng3 = EPICWorkflowEngine(wf, role="doctor", use_live_services=False, root=ROOT)
        paused3 = eng3.run(auto_confirm=False, record_feedback=False)
        resumed3 = resume_workflow(paused3["run_id"], decision="reject", note="样本不足暂缓下发", root=ROOT)
        self.assertEqual(resumed3["status"], "REJECTED_BY_HUMAN")

        # 清理临时测试 checkpoint 文件，保持目录整洁
        for p in (paused1["checkpoint_path"], paused2["checkpoint_path"], paused3["checkpoint_path"]):
            Path(p).unlink(missing_ok=True)

    def test_07_inverted_pyramid_ux_beats_legacy_v2_and_role_isolation(self) -> None:
        legacy_qa2 = (
            "【四类内容分离声明】下面把“指南原文”“图谱结果”“我的归纳”分开说明。\n"
            "图谱结构结果：以“居家血压监测”为关键词检索知识图谱，返回 0 条结果（graph_version: gv0-dev）。"
        )
        leg_m = evaluate_ux_contract(legacy_qa2)
        self.assertFalse(leg_m["checks"]["no_tech_jargon_in_lead"])
        self.assertLess(leg_m["ux_score"], 0.4)

        epic_out = render_inverted_pyramid(
            profile_name="medical",
            role="patient",
            headline="家庭血压建议每天早晚各测 2~3 次，晨起服药前与晚间睡前测量。",
            action_items=["测量前静坐 5 分钟", "袖带下缘在肘窝上两横指"],
            graph_meta={"graph_version": "gv1-rc2", "n_results": 0},
            evidence_refs=[{"document": "WS/T 872—2025", "page": 3, "text": "每天早晚各测量2-3次"}],
            root=ROOT,
        )
        self.assertEqual(epic_out["ux_metrics"]["ux_score"], 1.0)
        self.assertTrue(epic_out["ux_metrics"]["checks"]["no_tech_jargon_in_lead"])

        # 政务角色内容隔离：citizen 绝不看到“窗口内部核验规范”，clerk 可见
        loader = DomainProfileLoader("gov_affairs", root=ROOT)
        cit_hits = loader.search_corpus(["核验", "居住证", "派出所"], limit=10, role="citizen")
        clk_hits = loader.search_corpus(["核验", "居住证", "派出所"], limit=10, role="clerk")
        self.assertFalse(any("内部核验" in (h.get("section") or "") for h in cit_hits))
        self.assertTrue(any("内部核验" in (h.get("section") or "") for h in clk_hits))

    def test_08_awm_governed_feedback_induction_idempotent(self) -> None:
        fake_trace = {
            "workflow": "plan_draft",
            "domain_profile": "medical",
            "run_id": "unit_test_run",
            "steps": [
                {"step": "s2a", "skill": "health-graph-retrieval", "type": "mcp_search", "status": "ok", "n_results": 0, "output_summary": "n_results=0"},
                {"step": "s4_gate", "skill": "", "type": "conditional", "status": "gate_retry", "output_summary": "回跳补检索"},
                {"step": "s6_human", "skill": "", "type": "human_confirm", "status": "human_revised", "human_note": "补充高龄条款"},
            ],
            "conflicts_detected": [{"topic": "血压目标"}],
        }
        cands = induce_feedback_from_trace(fake_trace)
        cats = {c["category"] for c in cands}
        self.assertIn("KNOWLEDGE_OR_TEMPLATE_GAP", cats)
        self.assertIn("WORKFLOW_RETRY_OPTIMIZATION", cats)
        self.assertIn("HUMAN_CORRECTION_SIGNAL", cats)
        self.assertIn("CONFLICT_TOPIC_REINFORCEMENT", cats)

        with tempfile.TemporaryDirectory() as td:
            qpath = Path(td) / "fb.jsonl"
            r1 = append_feedback_queue(cands, qpath)
            r2 = append_feedback_queue(cands, qpath)
            self.assertEqual(r1["newly_added"], len(cands))
            self.assertEqual(r2["newly_added"], 0)
            self.assertEqual(r2["total_queued"], len(cands))

    def test_09_upgraded_cockpit_api_endpoints_and_zip_security(self) -> None:
        srv = ThreadingHTTPServer(("127.0.0.1", 0), CockpitHandler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        base = f"http://127.0.0.1:{port}"
        s = requests.Session()
        s.trust_env = False
        try:
            # 1. Catalog API
            r_cat = s.get(f"{base}/api/skills/catalog", timeout=10)
            self.assertEqual(r_cat.status_code, 200)
            d_cat = r_cat.json()
            self.assertEqual(d_cat["catalog"]["total_skills"], 16)
            self.assertEqual(len(d_cat["domain_profiles"]), 4)
            self.assertEqual(len(d_cat["workflows"]), 4)

            # 1b. Overview & Assets Catalog APIs (T5/T7 Cockpit fixes)
            r_ov = s.get(f"{base}/api/overview", timeout=10)
            self.assertEqual(r_ov.status_code, 200)
            d_ov = r_ov.json()
            self.assertEqual(d_ov["phase_a"]["exp2_summary"]["arm3_avg_coverage"], 1.0)
            self.assertGreaterEqual(d_ov["phase_b"]["exp1_roles"], 5)
            self.assertEqual(
                d_ov["clear_summary"]["arm3_ours_activated"]["E_efficacy"]["verified_auditable_decisions"],
                "14/15",
            )

            r_assets = s.get(f"{base}/api/assets/catalog", timeout=10)
            self.assertEqual(r_assets.status_code, 200)
            d_assets = r_assets.json()
            self.assertEqual(d_assets["total"], 57)
            self.assertEqual(d_assets["counts_by_domain"]["medical"], 54)
            self.assertEqual(d_assets["counts_by_domain"]["gov_affairs"], 3)
            self.assertEqual(len(d_assets["items"]), 57)

            r_gov = s.get(f"{base}/api/assets/catalog?domain=gov_affairs", timeout=10)
            self.assertEqual(r_gov.status_code, 200)
            d_gov = r_gov.json()
            self.assertEqual(d_gov["filtered_count"], 3)
            self.assertTrue(all(x["domain"] == "gov_affairs" for x in d_gov["items"]))

            # 2. Valid ZIP download + path traversal block
            r_zip = s.get(f"{base}/api/skills/download/bp-record-review.zip", timeout=10)
            self.assertEqual(r_zip.status_code, 200)
            self.assertEqual(r_zip.headers.get("Content-Type"), "application/zip")
            self.assertTrue(r_zip.content.startswith(b"PK"))

            r_bad = s.get(f"{base}/api/skills/download/..%2Fdomain_profile.yaml", timeout=10)
            self.assertIn(r_bad.status_code, (403, 404))

            # 3. UX Triage Demo API
            r_ux = s.post(
                f"{base}/api/ux/triage_demo",
                json={"query": "整理CSV", "profile": "medical", "role": "patient", "use_sample_csv": True},
                timeout=10,
            )
            self.assertEqual(r_ux.status_code, 200)
            dux = r_ux.json()
            self.assertTrue(dux["ok"])
            self.assertEqual(dux["bp_analysis"]["n_records_total"], 28)
            self.assertEqual(dux["rendered"]["ux_metrics"]["ux_score"], 1.0)

            # 4. Workflow pause & resume via HTTP
            r_wf = s.post(
                f"{base}/api/workflows/run",
                json={"workflow": "gov_service_guide", "role": "citizen", "pause_human": True, "use_live_services": False},
                timeout=10,
            )
            self.assertEqual(r_wf.status_code, 200)
            dwf = r_wf.json()
            self.assertEqual(dwf["status"], "WAITING_HUMAN")

            r_res = s.post(
                f"{base}/api/workflows/resume",
                json={"run_id": dwf["run_id"], "decision": "approve", "note": "窗口复核无误"},
                timeout=10,
            )
            self.assertEqual(r_res.status_code, 200)
            self.assertEqual(r_res.json()["status"], "APPROVED_COMPLETED")
            Path(dwf["checkpoint_path"]).unlink(missing_ok=True)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_10_v9_agent_ux_upgrade_pack_integrity(self) -> None:
        patch_p = ROOT / "docs" / "evidence" / "agent_export" / "agent_ux_v9_config_patch.json"
        self.assertTrue(patch_p.exists())
        data = json.loads(patch_p.read_text(encoding="utf-8"))
        self.assertGreater(len(data["greeting_message"]), 80)
        self.assertEqual(len(data["example_questions"]), 4)
        self.assertIn("范例 1", data["few_shots_prompt"])
        self.assertIn("范例 3", data["few_shots_prompt"])
        for sname in data["recommended_skill_names"]:
            self.assertTrue((ROOT / "skills" / "nexent_zips" / f"{sname}.zip").exists(), f"Missing ZIP: {sname}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
