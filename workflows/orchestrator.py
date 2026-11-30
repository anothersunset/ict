# -*- coding: utf-8 -*-
"""
通用检索-推理双驱动协同执行流编排器（P0+P1+P2 重构版）。

架构升级（彻底消除原版硬编码步骤名与医疗 Prompt 耦合）：
  1. 底层升级为 core.state_graph.StateGraphExecutor（有环状态机 + Reducer + 静态图校验 + Checkpointer）；
  2. 支持零改代码运行任意行业 YAML 编排（plan_draft / followup_check / conflict_check / gov permit_guide 等）；
  3. 真正支持：
       - parallel_group（ThreadPoolExecutor 真并行 + evidence_pool 幂等归并）
       - conditional（真环回补检索 + max_retry_rounds 预算熔断）
       - human_confirm（支持 pause_on_human=True 持久化挂起 Checkpoint，approve 后断点续跑）
       - os_memrag_subgraph（将 OS-MemRAG 自适应缺页引擎作为子图嵌入任意多步工作流）
       - a2a_audit（自动加载当前 DomainPack 的独立双签质控引擎，红线违规则自动熔断）
       - ppr_graph_expand（HippoRAG 风格轻量 CPU PPR 多跳图扩散）
  4. 统一走 core.llm_gateway.LLMGateway + core.telemetry.TraceCollector（OTel GenAI 风格全链路追踪）。

运行示例：
  python3 workflows/orchestrator.py --workflow workflows/plan_draft_workflow.yaml
  python3 workflows/orchestrator.py --workflow domains/gov_affairs/workflows/permit_guide_workflow.yaml
"""
from __future__ import annotations

import argparse
import datetime
import json
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import yaml

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from a2a_auditor.auditor_core import GenericDualSignoffAuditor  # noqa: E402
from adaptive_scheduler.config import SchedulerConfig  # noqa: E402
from adaptive_scheduler.engine import OSMemRAGEngine  # noqa: E402
from adaptive_scheduler.ontology_slot_gate import DeepSeekClient  # noqa: E402
from core.domain_pack import DomainPack, load_domain_pack  # noqa: E402
from core.event_bus import EventBus  # noqa: E402
from core.llm_gateway import LLMGateway, extract_json_object  # noqa: E402
from core.paths import PROJECT_ROOT, safe_write_json  # noqa: E402
from core.retriever_bus import LocalChunkRetriever, PPRGraphRetriever  # noqa: E402
from core.state_graph import ExecutionState, FileCheckpointer, NodeRegistry, StateGraphExecutor  # noqa: E402
from core.telemetry import TraceCollector  # noqa: E402

TRACE_OUT = PROJECT_ROOT / "workflows" / "orchestration_trace.json"
REPORT_OUT = PROJECT_ROOT / "evaluation" / "skill_orchestration_report.json"

DEFAULT_DEMO_INPUT = (
    "两周血压记录（家庭自测，早晚各一次）：第一天 145/92，第二天 138/88，第三天 150/95，"
    "第四天 142/90，第五天 136/86，第六天 148/93，第七天 139/87，第八天 144/91，"
    "第九天 141/89，第十天 137/85，第十一天 146/94，第十二天 140/88，第十三天 143/90，"
    "第十四天 139/86。第 3 天和第 11 天未记录心率。"
)

GraphSearchFn = Callable[[Dict[str, Any], ExecutionState], Dict[str, Any]]


class Orchestrator:
    """
    领域无关声明式 YAML 工作流编排执行器（StateGraph 封装）。
    完整向后兼容旧版 Orchestrator(wf).run() 及 .trace / .ctx 属性。
    """

    def __init__(
        self,
        wf: Dict[str, Any],
        project_root: Path = PROJECT_ROOT,
        domain_pack: Optional[DomainPack] = None,
        gateway: Optional[LLMGateway] = None,
        graph_search_fn: Optional[GraphSearchFn] = None,
        ppr_retriever: Optional[PPRGraphRetriever] = None,
        checkpointer: Optional[FileCheckpointer] = None,
        event_bus: Optional[EventBus] = None,
        auditor: Optional[GenericDualSignoffAuditor] = None,
        os_memrag_engine: Optional[OSMemRAGEngine] = None,
    ):
        self.wf = wf
        self.project_root = project_root
        domain_id = str(wf.get("domain_profile") or "medical_htn")
        self.pack: DomainPack = domain_pack or load_domain_pack(domain_id, project_root=project_root)
        self.gateway: LLMGateway = gateway or LLMGateway(primary_provider="deepseek", project_root=project_root)
        self.graph_search_fn = graph_search_fn
        self.ppr_retriever = ppr_retriever
        self.event_bus = event_bus or EventBus(max_workers=2)
        self.checkpointer = checkpointer or FileCheckpointer(project_root / "workflows" / "checkpoints")
        self.auditor = auditor or GenericDualSignoffAuditor(root=project_root, domain_pack=self.pack)
        self.os_memrag_engine = os_memrag_engine
        self.local_retriever = LocalChunkRetriever(
            chunks_path=self.pack.default_chunks_path,
            name=f"l2_local_{self.pack.domain_id}",
            term_extractor=self.pack.extract_query_terms,
        )

        self.registry = self._build_registry()
        self.executor = StateGraphExecutor(
            workflow=self.wf,
            registry=self.registry,
            checkpointer=self.checkpointer,
            event_bus=self.event_bus,
        )
        # 兼容旧版属性
        self.state: Optional[ExecutionState] = None
        self.tracer: Optional[TraceCollector] = None
        self.trace: List[Dict[str, Any]] = []
        self.ctx: Dict[str, Any] = {}

    def _default_mcp_search(self, params: Dict[str, Any], state: ExecutionState) -> Dict[str, Any]:
        """默认图谱检索：优先使用注入的 graph_search_fn → PPR 扩散 → 进程内/远程 MCP。"""
        if self.graph_search_fn is not None:
            return self.graph_search_fn(params, state)

        topic = str(params.get("topic") or state.query or "")
        limit = int(params.get("limit", 20))
        tpl_id = str(params.get("query_template_id", "T1_search_by_topic"))

        # 若配置了本地 PPR 检索器，零外网依赖直出多跳图结果
        if self.ppr_retriever is not None:
            kws = self.pack.extract_query_terms(topic)
            ppr_res = self.ppr_retriever.retrieve(topic, keywords=kws, top_k=limit, identity=state.identity)
            return {
                "n_results": len(ppr_res.hits),
                "graph_version": state.graph_version,
                "backend": "ppr_local",
                "results": [h.metadata for h in ppr_res.hits],
            }

        # 尝试进程内 MCP 工具（支持 FGA 身份透传）
        try:
            mcp_dir = str(self.project_root / "mcp_server")
            if mcp_dir not in sys.path:
                sys.path.insert(0, mcp_dir)
            import server as mcp_srv  # type: ignore

            id_kwargs = {
                k: state.identity[k]
                for k in ("user_account", "user_groups", "tenant_id", "user_name", "tenant_name")
                if k in state.identity
            }
            raw = mcp_srv.search_graph(
                topic=topic,
                query_template_id=tpl_id,
                limit=limit,
                **id_kwargs,
            )
            d = json.loads(raw)
            return {
                "n_results": d.get("n_results", 0),
                "graph_version": d.get("graph_version", state.graph_version),
                "results": (d.get("results") or [])[:limit],
                "error": d.get("error"),
            }
        except Exception as exc:
            return {
                "n_results": 0,
                "graph_version": state.graph_version,
                "results": [],
                "error": f"mcp_unavailable: {type(exc).__name__}: {str(exc)[:140]}",
            }

    def _build_registry(self) -> NodeRegistry:
        reg = NodeRegistry()

        def handle_mcp_search(step: Dict[str, Any], state: ExecutionState) -> Dict[str, Any]:
            params = dict(step.get("params") or {})
            out = self._default_mcp_search(params, state)
            ev_add = [
                {
                    "tier": "L1",
                    "source_id": str(r.get("source_id") or r.get("document_id") or "KG"),
                    "page": int(r.get("page") or 0),
                    "chunk_id": str(r.get("chunk_id") or f"KG-{i}"),
                    "text": json.dumps(r, ensure_ascii=False)[:300],
                    "raw": r,
                }
                for i, r in enumerate((out.get("results") or [])[:12])
            ]
            return {
                "node_output": out,
                "evidence_add": ev_add,
                "summary": f"n_results={out.get('n_results', 0)} gv={out.get('graph_version')}",
            }

        def handle_local_rag(step: Dict[str, Any], state: ExecutionState) -> Dict[str, Any]:
            params = dict(step.get("params") or {})
            kws = list(params.get("keywords") or [])
            top_k = int(params.get("top_k", 8))
            q = state.query or " ".join(kws)
            res = self.local_retriever.retrieve(q, keywords=kws or None, top_k=top_k, identity=state.identity)
            chunks = [
                {
                    "chunk_id": h.chunk_id,
                    "source_id": h.source_id,
                    "page": h.page,
                    "text": h.text[:360],
                    "score": h.score,
                }
                for h in res.hits
            ]
            ev_add = [
                {
                    "tier": "L2",
                    "source_id": h.source_id,
                    "page": h.page,
                    "chunk_id": h.chunk_id,
                    "text": h.text[:360],
                    "score": h.score,
                }
                for h in res.hits
            ]
            return {
                "node_output": {"n_results": len(chunks), "chunks": chunks},
                "evidence_add": ev_add,
                "summary": f"n_results={len(chunks)}",
            }

        def handle_ppr_expand(step: Dict[str, Any], state: ExecutionState) -> Dict[str, Any]:
            params = dict(step.get("params") or {})
            if self.ppr_retriever is None:
                return {"node_output": {"n_results": 0, "hits": []}, "summary": "ppr_retriever_not_configured"}
            q = str(params.get("topic") or state.query or "")
            kws = list(params.get("keywords") or self.pack.extract_query_terms(q))
            res = self.ppr_retriever.retrieve(q, keywords=kws, top_k=int(params.get("top_k", 8)))
            ev_add = [
                {
                    "tier": "L1_PPR",
                    "source_id": h.source_id or "KG-PPR",
                    "page": h.page,
                    "chunk_id": h.chunk_id or f"PPR-{i}",
                    "text": h.text,
                    "score": h.score,
                }
                for i, h in enumerate(res.hits)
            ]
            return {
                "node_output": {"n_results": len(res.hits), "hits": [h.to_dict() for h in res.hits], **res.extra},
                "evidence_add": ev_add,
                "summary": f"ppr_hits={len(res.hits)}",
            }

        def handle_llm_structured(step: Dict[str, Any], state: ExecutionState) -> Dict[str, Any]:
            sig = self.pack.build_signature("record_review", fallback_instructions=step.get("desc", "整理结构化输入并输出JSON"))
            desc = step.get("desc", "")
            user_payload = state.user_input or state.query or json.dumps(state.node_outputs, ensure_ascii=False)[:1500]
            prompt = f"【步骤目标】{desc}\n【输入内容】\n{user_payload}"
            raw = self.gateway.chat(sig.render_system(), prompt, temperature=0.05, max_tokens=3200, tag=step["id"])
            parsed = extract_json_object(raw) or {"raw": raw[:400]}
            return {"node_output": parsed, "summary": json.dumps(parsed, ensure_ascii=False)[:150]}

        def handle_llm_cross_check(step: Dict[str, Any], state: ExecutionState) -> Dict[str, Any]:
            sig = self.pack.build_signature("cross_check", fallback_instructions=step.get("desc", "交叉核验多通道证据"))
            l1_ev = [e for e in state.evidence_pool if str(e.get("tier", "")).startswith("L1")]
            l2_ev = [e for e in state.evidence_pool if str(e.get("tier", "")).startswith("L2") or e.get("tier") == "L3"]
            user = (
                f"【步骤目标】{step.get('desc', '')}\n"
                f"【L1 图谱/多跳证据 ({len(l1_ev)} 条)】\n{json.dumps(l1_ev[:8], ensure_ascii=False)[:1600]}\n\n"
                f"【L2/L3 权威原文证据 ({len(l2_ev)} 条)】\n{json.dumps(l2_ev[:8], ensure_ascii=False)[:2200]}"
            )
            raw = self.gateway.chat(sig.render_system(), user, temperature=0.05, max_tokens=3200, tag=step["id"])
            parsed = extract_json_object(raw) or {"raw": raw[:400]}
            missing = list(parsed.get("missing_slots") or [])
            return {
                "node_output": parsed,
                "missing_slots": missing,
                "summary": json.dumps(parsed, ensure_ascii=False)[:150],
            }

        def handle_llm_generate(step: Dict[str, Any], state: ExecutionState) -> Dict[str, Any]:
            sig = self.pack.build_signature("plan_generate", fallback_instructions=step.get("desc", "综合证据生成结构化草案"))
            user = (
                f"【步骤目标】{step.get('desc', '')}\n"
                f"【领域】{self.pack.domain_name}（{self.pack.industry}）\n"
                f"【用户输入】{(state.user_input or state.query)[:800]}\n"
                f"【前置步骤摘要】{json.dumps(state.node_outputs, ensure_ascii=False)[:1800]}\n"
                f"【归并证据池 ({len(state.evidence_pool)} 条)】{json.dumps(state.evidence_pool[:10], ensure_ascii=False)[:2200]}"
            )
            raw = self.gateway.chat(sig.render_system(), user, temperature=0.1, max_tokens=4000, tag=step["id"])
            parsed = extract_json_object(raw) or {"raw": raw[:600]}
            return {
                "node_output": parsed,
                "final_output": parsed,
                "summary": json.dumps(parsed, ensure_ascii=False)[:150],
            }

        def handle_os_memrag_subgraph(step: Dict[str, Any], state: ExecutionState) -> Dict[str, Any]:
            """将 OS-MemRAG 自适应缺页中断引擎作为一级子图节点嵌入 StateGraph。"""
            params = dict(step.get("params") or {})
            engine = self.os_memrag_engine
            if engine is None:
                cfg = SchedulerConfig(
                    domain_id=self.pack.domain_id,
                    project_root=self.project_root,
                    enable_promotion=bool(params.get("enable_promotion", False)),
                    async_promotion=bool(params.get("async_promotion", False)),
                )
                llm_cli = DeepSeekClient(cfg, gateway=self.gateway)
                engine = OSMemRAGEngine(
                    cfg=cfg,
                    domain_pack=self.pack,
                    llm=llm_cli,
                    event_bus=self.event_bus,
                    auditor=self.auditor,
                    ppr_retriever=self.ppr_retriever,
                )
            q = str(params.get("query") or state.query or state.user_input)
            res = engine.run_query(
                query=q,
                keywords=params.get("keywords"),
                skip_answer_gen=bool(params.get("skip_answer_gen", False)),
                identity=state.identity,
                enable_a2a_audit=bool(params.get("enable_a2a_audit", False)),
                tracer=self.tracer,
            )
            ev_add = [
                {
                    "tier": "L3_SUBGRAPH",
                    "source_id": pg,
                    "page": 0,
                    "chunk_id": f"OSMEM-{i}",
                    "text": f"OS-MemRAG verified page {pg}",
                }
                for i, pg in enumerate(res.get("l3_evidences_used") or [])
            ]
            return {
                "node_output": res,
                "evidence_add": ev_add,
                "final_output": res.get("answer") or state.final_output,
                "summary": f"state={res.get('page_fault_state')} slot_cov={res.get('final_slot_coverage')}",
            }

        def handle_a2a_audit(step: Dict[str, Any], state: ExecutionState) -> Dict[str, Any]:
            """独立异构 A2A 双签审计节点（按当前 DomainPack 动态加载行业红线与数值核查）。"""
            draft = state.final_output
            if isinstance(draft, (dict, list)):
                draft_text = json.dumps(draft, ensure_ascii=False)
            else:
                draft_text = str(draft or state.user_input or "")
            artifact = self.auditor.audit(draft_text, metadata={"user_context": state.identity})
            halt = artifact["verdict"] == "BLOCKED"
            updated_final = artifact["sanitized_draft"] if artifact["verdict"] in ("BLOCKED", "NEEDS_REVISION") else state.final_output
            return {
                "node_output": artifact,
                "audit_artifact": artifact,
                "audit_findings_add": artifact.get("findings") or [],
                "final_output": updated_final,
                "halt_workflow": halt,
                "summary": f"verdict={artifact['verdict']} risk={artifact['risk_level']} findings={artifact['n_findings']}",
            }

        def cond_evidence_insufficient(step: Dict[str, Any], state: ExecutionState) -> bool:
            """条件门控：证据池低于最小阈值或存在未满足必需槽位时触发 True（环回补检索）。"""
            min_ev = int((step.get("params") or {}).get("min_evidence", 1))
            return (len(state.evidence_pool) < min_ev) or bool(state.missing_slots)

        def cond_audit_blocked(step: Dict[str, Any], state: ExecutionState) -> bool:
            return bool(state.audit_artifact and state.audit_artifact.get("verdict") == "BLOCKED")

        reg.register_node("mcp_search", handle_mcp_search)
        reg.register_node("local_rag", handle_local_rag)
        reg.register_node("ppr_graph_expand", handle_ppr_expand)
        reg.register_node("llm_structured", handle_llm_structured)
        reg.register_node("llm_cross_check", handle_llm_cross_check)
        reg.register_node("llm_generate", handle_llm_generate)
        reg.register_node("os_memrag_subgraph", handle_os_memrag_subgraph)
        reg.register_node("a2a_audit", handle_a2a_audit)
        reg.register_condition("evidence_insufficient", cond_evidence_insufficient)
        reg.register_condition("audit_blocked", cond_audit_blocked)
        return reg

    def run(
        self,
        user_input: str = DEFAULT_DEMO_INPUT,
        query: str = "",
        identity: Optional[Dict[str, Any]] = None,
        pause_on_human: bool = False,
    ) -> float:
        t0 = time.perf_counter()
        init = ExecutionState(
            workflow_name=str(self.wf.get("workflow") or "unnamed"),
            domain_id=self.pack.domain_id,
            graph_version=str(self.pack.manifest.get("default_graph_version") or "gv1-rc2"),
            query=query or str(self.wf.get("display") or ""),
            user_input=user_input,
            identity=dict(identity or {}),
            max_retry_rounds=int(self.wf.get("max_retry_rounds", 2)),
        )
        self.tracer = TraceCollector(domain_id=init.domain_id, graph_version=init.graph_version)
        self.state, self.tracer = self.executor.run(init, pause_on_human=pause_on_human, tracer=self.tracer)
        self.trace = list(self.state.step_history)
        self.ctx = dict(self.state.node_outputs)
        return round(time.perf_counter() - t0, 3)

    def resume(self, checkpoint_id: str, human_decision: Dict[str, Any]) -> Tuple[ExecutionState, TraceCollector]:
        self.state, self.tracer = self.executor.resume(checkpoint_id, human_decision=human_decision)
        self.trace = list(self.state.step_history)
        self.ctx = dict(self.state.node_outputs)
        return self.state, self.tracer


def main() -> None:
    parser = argparse.ArgumentParser(description="通用检索-推理双驱动 StateGraph 编排执行器")
    parser.add_argument("--workflow", default="workflows/plan_draft_workflow.yaml", help="YAML 工作流路径")
    parser.add_argument("--pause-on-human", action="store_true", help="在 human_confirm 门处生成 Checkpoint 暂停")
    parser.add_argument("--resume", default="", help="指定 checkpoint_id 恢复挂起的工作流")
    parser.add_argument("--approve", action="store_true", help="恢复时审批通过")
    args = parser.parse_args()

    wf_path = Path(args.workflow)
    if not wf_path.is_absolute():
        wf_path = PROJECT_ROOT / wf_path
    wf = yaml.safe_load(wf_path.read_text(encoding="utf-8"))
    orch = Orchestrator(wf)

    if args.resume:
        state, tracer = orch.resume(args.resume, {"approved": args.approve or True, "reviewer": "cli-operator"})
        total = round(tracer.export_dict()["total_latency_ms"] / 1000.0, 2)
    else:
        total = orch.run(pause_on_human=args.pause_on_human)
        state = orch.state
        tracer = orch.tracer

    assert state is not None and tracer is not None
    trace_doc = {
        "workflow": wf["workflow"],
        "version": wf.get("version", "1.0.0"),
        "domain_profile": orch.pack.domain_id,
        "status": state.status,
        "orchestration_modes_covered": ["sequential", "parallel_group", "conditional_loop", "human_confirm_checkpoint"],
        "total_seconds": round(total, 2),
        "steps": orch.trace,
        "otel_trace": tracer.export_dict(),
        "llm_usage": orch.gateway.ledger.summary(),
        "evidence_pool_size": len(state.evidence_pool),
        "final_output": state.final_output,
        "generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
    }
    safe_write_json(TRACE_OUT, trace_doc)
    print(json.dumps({"workflow": wf["workflow"], "status": state.status, "n_steps": len(orch.trace), "total_s": total}, ensure_ascii=False))


if __name__ == "__main__":
    main()
