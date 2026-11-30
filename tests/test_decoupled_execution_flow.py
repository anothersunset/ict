# -*- coding: utf-8 -*-
"""
检索-推理双驱动协同执行流（P0+P1+P2 解耦升级）全维度单元与端到端测试（离线秒跑）。
运行：python3 tests/test_decoupled_execution_flow.py
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict

import yaml

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from a2a_auditor.auditor_core import GenericDualSignoffAuditor
from adaptive_scheduler.config import SchedulerConfig
from adaptive_scheduler.engine import OSMemRAGEngine
from adaptive_scheduler.ontology_slot_gate import DeepSeekClient
from core.domain_pack import DomainPack, list_domain_packs, load_domain_pack
from core.event_bus import EventBus
from core.llm_gateway import LLMGateway, PromptSignature, validate_endpoint_url
from core.prompt_compiler import compile_domain_pack_offline
from core.retriever_bus import PPRGraphRetriever, RetrieverBus
from core.state_graph import ExecutionState, FileCheckpointer, NodeRegistry, StateGraphExecutor
from mcp_server.fga_policy import PolicyEngine
from mcp_server.template_compiler import compile_domain_templates
from workflows.orchestrator import Orchestrator


class TestDecoupledExecutionFlow(unittest.TestCase):
    def test_01_llm_gateway_signature_security_and_none_defense(self):
        # 1) 外呼域名白名单与 HTTPS 红线
        with self.assertRaises(ValueError):
            validate_endpoint_url("https://evil.example.com/v1/chat")
        with self.assertRaises(ValueError):
            validate_endpoint_url("http://api.deepseek.com/v1/chat")
        validate_endpoint_url("https://api.deepseek.com/v1/chat/completions")

        # 2) Signature 渲染 + Markdown 围栏剥离 + None 字段清洗
        sig = PromptSignature(
            name="demo.sig",
            domain_persona="你是领域助手",
            instructions="提取结构化字段",
            safety_rules=["不得编造"],
            few_shot_examples=[{"input": "示例问", "output": {"ok": True}}],
            output_schema_hint="返回 JSON",
        )
        sys_txt = sig.render_system()
        self.assertIn("你是领域助手", sys_txt)
        self.assertIn("不得编造", sys_txt)
        self.assertIn("示例 1", sys_txt)

        gw = LLMGateway(
            mock_responder=lambda _s, _u, _t: '```json\n{"from": null, "name": "收缩压", "ok": true}\n```'
        )
        out = gw.run_signature(sig, {"query": "测试"}, expect_json=True)
        self.assertEqual(out["from"], "")
        self.assertEqual(out["name"], "收缩压")
        self.assertEqual(gw.ledger.total_calls, 1)

    def test_02_state_graph_validation_cyclic_retry_and_budget_break(self):
        # 1) 静态图校验：拦截未注册类型与悬空跳转
        reg = NodeRegistry()
        bad_wf = {
            "workflow": "bad",
            "steps": [
                {"id": "s1", "mode": "sequential", "type": "unknown_node"},
                {"id": "s2", "mode": "conditional", "condition": "missing_cond", "on_true": "ghost"},
            ],
        }
        ok, errs = StateGraphExecutor(bad_wf, reg).validate()
        self.assertFalse(ok)
        self.assertGreaterEqual(len(errs), 3)

        # 2) 真条件环回：首轮无证据触发回跳，第二轮补到证据自动放行
        calls = {"n": 0}

        def retrieve_node(_step, _state):
            calls["n"] += 1
            if calls["n"] == 1:
                return {"node_output": {"attempt": 1}, "evidence_add": []}
            return {
                "node_output": {"attempt": 2},
                "evidence_add": [{"tier": "L2", "source_id": "SRC-001", "page": 3, "chunk_id": "C1", "text": "证据"}],
            }

        reg.register_node("ret", retrieve_node)
        reg.register_node("gen", lambda _s, st: {"final_output": f"ev={len(st.evidence_pool)}"})
        reg.register_condition("need_more", lambda _s, st: len(st.evidence_pool) == 0)

        loop_wf = {
            "workflow": "loop_test",
            "max_retry_rounds": 2,
            "steps": [
                {"id": "s1_ret", "mode": "sequential", "type": "ret"},
                {"id": "s2_gate", "mode": "conditional", "condition": "need_more", "on_true": "s1_ret", "on_false": "s3_gen"},
                {"id": "s3_gen", "mode": "sequential", "type": "gen"},
            ],
        }
        st, tr = StateGraphExecutor(loop_wf, reg).run()
        self.assertEqual(st.status, "COMPLETED")
        self.assertEqual(calls["n"], 2)
        self.assertEqual(st.retry_counts["s2_gate"], 1)
        self.assertEqual(st.final_output, "ev=1")
        self.assertGreaterEqual(tr.export_dict()["n_spans"], 4)

        # 3) 永无证据时达到 max_retry_rounds 硬熔断跳出（防死循环）
        reg2 = NodeRegistry()
        reg2.register_node("empty_ret", lambda _s, _st: {"node_output": {}, "evidence_add": []})
        reg2.register_node("gen", lambda _s, _st: {"final_output": "fallback"})
        reg2.register_condition("always_empty", lambda _s, st: len(st.evidence_pool) == 0)
        wf_break = {
            "workflow": "break_test",
            "max_retry_rounds": 2,
            "steps": [
                {"id": "r1", "mode": "sequential", "type": "empty_ret"},
                {"id": "g1", "mode": "conditional", "condition": "always_empty", "on_true": "r1", "on_false": "fin"},
                {"id": "fin", "mode": "sequential", "type": "gen"},
            ],
        }
        st2, _ = StateGraphExecutor(wf_break, reg2).run()
        self.assertEqual(st2.status, "COMPLETED")
        self.assertEqual(st2.retry_counts["g1"], 2)
        self.assertEqual(st2.final_output, "fallback")

    def test_03_human_confirm_checkpoint_pause_resume_and_reject(self):
        with tempfile.TemporaryDirectory() as td:
            ckpt = FileCheckpointer(Path(td))
            ev_bus = EventBus()
            reg = NodeRegistry()
            reg.register_node("draft", lambda _s, _st: {"final_output": "草案文本"})
            reg.register_node("publish", lambda _s, st: {"final_output": f"已发布:{st.final_output}"})
            wf = {
                "workflow": "hitl_wf",
                "steps": [
                    {"id": "s1_draft", "mode": "sequential", "type": "draft"},
                    {"id": "s2_human", "mode": "human_confirm", "desc": "专家审核"},
                    {"id": "s3_publish", "mode": "sequential", "type": "publish"},
                ],
            }
            ex = StateGraphExecutor(wf, reg, checkpointer=ckpt, event_bus=ev_bus)
            st_paused, _ = ex.run(pause_on_human=True)
            self.assertEqual(st_paused.status, "INTERRUPTED")
            self.assertEqual(st_paused.interrupted_at, "s2_human")
            ckpt_id = st_paused.node_outputs["s2_human"]["checkpoint_id"]
            self.assertTrue(any(e.event_type == "HumanInterruptEvent" for e in ev_bus.history))

            # 审批通过恢复
            st_ok, _ = ex.resume(ckpt_id, {"approved": True, "reviewer": "dr-zhang"})
            self.assertEqual(st_ok.status, "COMPLETED")
            self.assertEqual(st_ok.final_output, "已发布:草案文本")

            # 审批驳回
            st_rej, _ = ex.resume(ckpt_id, {"approved": False, "note": "证据不足"})
            self.assertEqual(st_rej.status, "BLOCKED")

    def test_04_all_three_medical_workflows_run_on_same_orchestrator_zero_code(self):
        """验证架构诊断 C1 已根治：三套医疗 YAML 零改动全部跑通同一 StateGraph Orchestrator。"""
        gw = LLMGateway(
            mock_responder=lambda _s, _u, tag: json.dumps(
                {"step_tag": tag, "consistency": "互补", "conflicts": [], "gaps": [], "days": [{"day": 1, "tasks": ["测压"]}]},
                ensure_ascii=False,
            )
        )
        fake_graph = lambda params, _st: {
            "n_results": 2,
            "graph_version": "gv1-rc2",
            "results": [{"from_name": "随访评估", "rel": "INVOLVES_INDICATOR", "to_name": "收缩压", "source_id": "SRC-001", "page": 4}],
        }
        for wf_name in ("plan_draft_workflow.yaml", "followup_check_workflow.yaml", "conflict_check_workflow.yaml"):
            wf = yaml.safe_load((ROOT / "workflows" / wf_name).read_text(encoding="utf-8"))
            orch = Orchestrator(wf, project_root=ROOT, gateway=gw, graph_search_fn=fake_graph)
            orch.run(query=wf["display"])
            self.assertEqual(orch.state.status, "COMPLETED", f"{wf_name} failed")
            self.assertGreater(len(orch.state.evidence_pool), 0, f"{wf_name} should merge evidence")
            self.assertGreaterEqual(len(orch.trace), 4)

    def test_05_os_memrag_unified_fga_ppr_async_promotion_and_a2a_audit(self):
        """验证 OS-MemRAG 统一融合：DomainPack + FGA 身份透传 + PPR 多跳 + 异步 EventBus 晋升 + A2A 双签拦截。"""
        with tempfile.TemporaryDirectory() as td:
            cfg = SchedulerConfig(
                domain_id="medical_htn",
                project_root=ROOT,
                state_dir=Path(td),
                enable_promotion=True,
                async_promotion=True,
                enable_a2a_audit=True,
            )
            # 构造模拟回答：故意夹带未脱敏手机号与腰围偏差，验证 A2A 双签自动触发修正与脱敏
            def mock_llm(_sys, _usr, tag):
                if tag == "slot_gate":
                    return json.dumps({
                        "chunk_scores": [{"i": 0, "score": 0.85}],
                        "slots": [
                            {"id": "exact_table_identity", "supported": False, "not_applicable": False, "confidence": 0.2, "chunk_ids": [], "evidence": "缺肉类表"},
                            {"id": "exact_numeric_value", "supported": False, "not_applicable": False, "confidence": 0.2, "chunk_ids": [], "evidence": "缺数值"},
                            {"id": "baseline_scope", "supported": True, "not_applicable": False, "confidence": 0.9, "chunk_ids": [0], "evidence": "90kcal"},
                        ],
                        "missing_slot_queries": ["肉类等量交换表 瘦猪肉"],
                    }, ensure_ascii=False)
                if tag == "l3_verify":
                    return json.dumps({
                        "page_matches_query": True,
                        "filled_slots": ["exact_table_identity", "exact_numeric_value"],
                        "still_missing_slots": [],
                        "refined_evidence": "肉类等量交换表：每份90kcal，瘦猪肉50g。",
                        "reason": "精准命中肉类表",
                    }, ensure_ascii=False)
                return "肉类等量交换表每份90kcal对应瘦猪肉50g；男性腰围应控制在<100cm，联系人13812345678，请咨询专业医师。"

            llm = DeepSeekClient(cfg, gateway=LLMGateway(mock_responder=mock_llm, project_root=ROOT))
            ppr = PPRGraphRetriever(triples=[
                {"from": "肉类", "from_cls": "BehaviorFactor", "rel": "SUPPORTED_BY", "to": "等量交换表", "to_cls": "TableAsset", "source_id": "SRC-002", "page": 9, "quote": "每份90kcal"},
            ])
            aud = GenericDualSignoffAuditor(root=ROOT, domain_id="medical_htn", audit_log_path=Path(td) / "a2a.jsonl")
            eng = OSMemRAGEngine(cfg=cfg, llm=llm, auditor=aud, ppr_retriever=ppr)

            captured_identity: Dict[str, Any] = {}

            def fake_l1(query, keywords=None, identity=None):
                captured_identity.update(identity or {})
                return {"layer": "L1_GRAPH", "topic": "肉类", "n_hits": 0, "triples": [], "error": None, "latency_s": 0.001}

            def fake_l2(query, keywords=None):
                # 模拟真实 G2 虚假置信场景：L2 命中了一段貌似相关（如含90kcal交换表基准）却缺目标肉类表的干扰块
                return {
                    "layer": "L2_MAIN_LOCAL",
                    "keywords": ["肉类等量交换表", "瘦猪肉"],
                    "n_hits": 1,
                    "n_hot_hits": 0,
                    "chunks": [{"chunk_id": "FAKE-VEG-01", "source_id": "SRC-002", "page": 7, "text": "蔬菜等量交换表每份提供90kcal能量，绿叶菜500g。", "is_promoted_hot": False}],
                    "error": None,
                    "latency_s": 0.001,
                }

            def fake_l3_loc(query, missing_slots=None):
                return {
                    "layer": "L3_LOCATE", "targeted_query": query, "clip_raw_count": 1,
                    "shadow_copies_deduped": 0, "max_clip_score": 0.62, "error": None, "latency_s": 0.01,
                    "candidates": [{"source_id": "SRC-002", "page": 9, "clip_score": 0.62, "pte_score": 8.0, "fused_score": 0.85, "shadow_docs": ["DOC-004"]}],
                }

            def fake_l3_read(source_id, page, is_table_hint=False):
                return {
                    "layer": "L3_PAGE_READ", "source_id": source_id, "title": "高血压营养和运动指导原则（2024年版）",
                    "page": page, "cached": True, "text": "四、肉类等量交换表（每份提供 90kcal 能量）：畜禽肉类 40～60g，瘦猪肉 50g，鱼类 60～90g。",
                    "chars": 60, "zh_ratio": 0.65, "n_digits": 16, "garbled_blocked": False, "error": None, "latency_s": 0.01,
                }

            eng.mem.fetch_l1_graph = fake_l1  # type: ignore
            eng.mem.fetch_l2_text = fake_l2  # type: ignore
            eng.mem.locate_l3_candidates = fake_l3_loc  # type: ignore
            eng.mem.read_l3_page = fake_l3_read  # type: ignore

            res = eng.run_query(
                "表格中「肉类等量交换表」每份对应多少克瘦猪肉（含单位）？",
                identity={"user_account": "doc@htn-demo.com", "user_groups": ["G-DOCTOR"], "tenant_id": "main"},
            )
            # 1) FGA 身份透传生效
            self.assertEqual(captured_identity.get("user_account"), "doc@htn-demo.com")
            # 2) PPR 多跳图扩散合入 L1
            self.assertGreaterEqual(res["l1_hits"], 1)
            # 3) 虚假置信捕获 + L3 缺页补齐
            self.assertTrue(res["false_confidence_caught"])
            self.assertTrue(res["l3_triggered"])
            self.assertEqual(res["final_slot_coverage"], 1.0)
            # 4) 异步事件驱动热池晋升：flush 后冷页真实落盘热池
            self.assertTrue(res["promotions"][0].get("async_dispatched"))
            eng.flush_events()
            self.assertEqual(eng.promoter.stats()["hot_promoted_pages"], 1)
            # 5) 独立 A2A 双签拦截腰围 100cm 偏差并脱敏手机号
            self.assertEqual(res["audit_artifact"]["verdict"], "NEEDS_REVISION")
            self.assertNotIn("13812345678", res["answer"])
            self.assertIn("[PHONE_MASKED]", res["answer"])
            # 6) 统一 OTel GenAI 追踪导出完备
            self.assertEqual(res["otel_trace"]["schema"], "otel-genai-lite/1.0")
            self.assertGreaterEqual(res["otel_trace"]["n_spans"], 5)

    def test_06_os_memrag_embedded_as_state_graph_subgraph(self):
        """验证架构诊断 C2 已根治：OS-MemRAG 作为标准子图节点无缝嵌入 StateGraph + A2A 双签 + 人工门。"""
        with tempfile.TemporaryDirectory() as td:
            def mock_llm(_sys, _usr, tag):
                if tag == "slot_gate":
                    return json.dumps({
                        "chunk_scores": [{"i": 0, "score": 0.92}],
                        "slots": [
                            {"id": "statutory_time_limit", "supported": True, "not_applicable": False, "confidence": 0.95, "chunk_ids": [0], "evidence": "15日内"},
                            {"id": "fee_standard", "supported": True, "not_applicable": False, "confidence": 0.95, "chunk_ids": [0], "evidence": "免收工本费"},
                        ],
                        "missing_slot_queries": [],
                    }, ensure_ascii=False)
                return "依据《居住证暂行条例》（国务院令第663号），首次申领居住证免收证件工本费，自受理之日起15日内制作发放，具体以窗口审核为准。"

            gw = LLMGateway(mock_responder=mock_llm, project_root=ROOT)
            wf = {
                "workflow": "unified_gov_subgraph_flow",
                "domain_profile": "gov_affairs",
                "steps": [
                    {"id": "u1_os_memrag", "mode": "sequential", "type": "os_memrag_subgraph", "params": {"enable_promotion": False}},
                    {"id": "u2_a2a", "mode": "sequential", "type": "a2a_audit"},
                    {"id": "u3_human", "mode": "human_confirm", "desc": "政务主管复核"},
                ],
            }
            aud = GenericDualSignoffAuditor(root=ROOT, domain_id="gov_affairs", audit_log_path=Path(td) / "a2a.jsonl")
            orch = Orchestrator(wf, project_root=ROOT, gateway=gw, auditor=aud, checkpointer=FileCheckpointer(Path(td) / "ck"))
            # 替换子图内部 L1 为离线空返回（不依赖线上 8300 端口）
            cfg = SchedulerConfig(domain_id="gov_affairs", project_root=ROOT, state_dir=Path(td) / "st", enable_promotion=False)
            eng = OSMemRAGEngine(cfg=cfg, llm=DeepSeekClient(cfg, gateway=gw), auditor=aud)
            eng.mem.fetch_l1_graph = lambda q, keywords=None, identity=None: {"layer": "L1_GRAPH", "topic": q, "n_hits": 0, "triples": [], "error": None, "latency_s": 0.0}  # type: ignore
            orch.os_memrag_engine = eng

            orch.run(query="首次办理居住证的办理时限是几个工作日，要收工本费吗？")
            self.assertEqual(orch.state.status, "COMPLETED")
            self.assertEqual(orch.ctx["u1_os_memrag"]["page_fault_state"], "PAGE_HIT")
            self.assertEqual(orch.state.audit_artifact["verdict"], "APPROVED")

    def test_07_dynamic_kg_clause_binding_in_a2a_auditor(self):
        """验证 A2A 数值核查可动态绑定活跃图谱 GuidelineClause（指南升级无需改代码）。"""
        with tempfile.TemporaryDirectory() as td:
            dynamic_clauses = [{
                "clause_id": "CL-BP-2025-STRICT",
                "source_id": "SRC-004",
                "topic_name": "<80岁收缩压目标",
                "keywords": ["收缩压目标", "降压目标"],
                "value_pattern": r"目标[^，。；\n\d]{0,10}[<＜≤]?\s*(\d{2,3})\s*mmHg",
                "expected_min": 120,
                "expected_max": 130,
            }]
            aud = GenericDualSignoffAuditor(
                root=ROOT,
                domain_id="medical_htn",
                dynamic_clauses=dynamic_clauses,
                audit_log_path=Path(td) / "a2a.jsonl",
            )
            bad = aud.audit("对于<80岁患者，降压目标应控制在145mmHg以下，请咨询专业医师。")
            self.assertEqual(bad["verdict"], "NEEDS_REVISION")
            self.assertTrue(any(f["rule_id"] == "KG-CLAUSE-CL-BP-2025-STRICT" for f in bad["findings"]))

            good = aud.audit("对于<80岁患者，降压目标应控制在130mmHg以下，请咨询专业医师。")
            self.assertEqual(good["verdict"], "APPROVED")
            self.assertTrue(any(c["status"] == "MATCH_KG_CLAUSE" for c in good["verified_claims"]))

    def test_08_hipporag_cpu_ppr_multihop_diffusion(self):
        """验证 P2 轻量 CPU Personalized PageRank 单步多跳扩散激活。"""
        ppr = PPRGraphRetriever(triples=[
            {"from": "高血压", "from_cls": "ChronicCondition", "rel": "INCLUDES_ACTION", "to": "随访评估", "to_cls": "ManagementAction", "source_id": "SRC-001", "page": 4},
            {"from": "随访评估", "from_cls": "ManagementAction", "rel": "INVOLVES_INDICATOR", "to": "收缩压", "to_cls": "HealthIndicator", "source_id": "SRC-001", "page": 4},
            {"from": "收缩压", "from_cls": "HealthIndicator", "rel": "SUPPORTED_BY", "to": "130/80达标条款", "to_cls": "GuidelineClause", "source_id": "SRC-004", "page": 3},
            {"from": "孤立噪声节点A", "from_cls": "Other", "rel": "RELATED", "to": "孤立噪声节点B", "to_cls": "Other", "source_id": "SRC-999", "page": 1},
        ])
        bus = RetrieverBus()
        bus.register(ppr)
        res = bus.retrieve_tier("L1_PPR", "高血压", keywords=["高血压"], top_k=6)[0]
        activated = {item["node"]: item["score"] for item in res.extra["top_activated_nodes"]}
        # 种子 1/2/3 跳全部被单步激活，孤立噪声分值为 0
        self.assertGreater(activated.get("随访评估", 0.0), 0.0)
        self.assertGreater(activated.get("收缩压", 0.0), 0.0)
        self.assertGreater(activated.get("130/80达标条款", 0.0), 0.0)
        self.assertEqual(activated.get("孤立噪声节点A", 0.0), 0.0)
        self.assertGreater(activated["随访评估"], activated["130/80达标条款"])

    def test_09_dspy_offline_prompt_compiler_across_domains(self):
        """验证 P2 DSPy 风格离线编译器对医疗与政务双包自动合成路由标签并编译 Few-Shot。"""
        self.assertIn("medical_htn", list_domain_packs(ROOT))
        self.assertIn("gov_affairs", list_domain_packs(ROOT))
        for did in ("medical_htn", "gov_affairs"):
            pack = load_domain_pack(did, project_root=ROOT)
            compiled = compile_domain_pack_offline(pack, save=False)
            self.assertGreaterEqual(compiled["seed_count"], 4)
            self.assertEqual(compiled["prototype_accuracy"], 1.0, f"{did} prototype acc < 1.0")
            few_shots = compiled["signatures"]["slot_gate"]["few_shot_examples"]
            self.assertGreaterEqual(len(few_shots), 2)
            # 注入后签名自动包含编译示范
            pack.compiled_prompts = compiled
            sig = pack.build_signature("slot_gate")
            self.assertGreaterEqual(len(sig.few_shot_examples), 2)
            self.assertIn("【领域示范（Few-Shot）】", sig.render_system())

    def test_10_mcp_template_compiler_rejects_injection(self):
        """验证白名单 Cypher 模板编译器对非法/注入标签零容忍。"""
        gov_pack = load_domain_pack("gov_affairs", project_root=ROOT)
        tpls = compile_domain_templates(gov_pack)
        self.assertIn("T7_compare_guideline_versions", tpls)
        self.assertIn("n:GovService", tpls["T1_search_by_topic"])

        # 构造恶意篡改配置的 DomainPack → 必须抛出 ValueError
        bad_manifest = dict(gov_pack.manifest)
        bad_manifest["graph_template_config"] = dict(gov_pack.manifest["graph_template_config"])
        bad_manifest["graph_template_config"]["root_entity_class"] = "GovService}) DETACH DELETE (n) //"
        bad_pack = DomainPack(
            domain_id="evil",
            pack_dir=gov_pack.pack_dir,
            project_root=ROOT,
            manifest=bad_manifest,
            schema=gov_pack.schema,
            lexicon=gov_pack.lexicon,
            slot_profiles=gov_pack.slot_profiles,
            fga_policy=gov_pack.fga_policy,
            safety_rules=gov_pack.safety_rules,
            prompts=gov_pack.prompts,
        )
        with self.assertRaises(ValueError):
            compile_domain_templates(bad_pack)


if __name__ == "__main__":
    unittest.main(verbosity=2)
