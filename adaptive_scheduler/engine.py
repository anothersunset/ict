# -*- coding: utf-8 -*-
"""
模块 5：OS-MemRAG 统一自适应调度引擎（P0+P1+P2 解耦升级版）。

架构演进亮点：
  1. 领域无关：全部槽位、词典、PromptSignature、来源映射均来自 DomainPack (`domains/<domain_id>/`)；
  2. 零信任融合：支持透传 `identity` 到 L1 MCP FGA 网关，并可选挂载行业独立 A2A 双签审计器；
  3. 事件驱动异步自进化（P2）：通过 `EventBus` 派发 `PageFaultEvent` / `PromoteOnReadEvent`，
     `cfg.async_promotion=True` 时读后晋升与反馈写盘在后台线程池异步执行，零阻塞主回答时延；
  4. HippoRAG 轻量 CPU PPR 扩展（P2）：可插拔 `PPRGraphRetriever` 在毫秒级完成单步多跳图扩散；
  5. 统一 OpenTelemetry GenAI 追踪（`otel_trace`），同时 100% 保留原有 `result` 字段结构与接口兼容。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from a2a_auditor.auditor_core import GenericDualSignoffAuditor  # noqa: E402
from core.domain_pack import DomainPack, load_domain_pack  # noqa: E402
from core.event_bus import EventBus, ExecutionEvent  # noqa: E402
from core.retriever_bus import PPRGraphRetriever  # noqa: E402
from core.telemetry import TraceCollector  # noqa: E402

from .config import SchedulerConfig  # noqa: E402
from .hot_cold_promoter import HotColdPromoter  # noqa: E402
from .memory_hierarchy import OSMemoryHierarchy  # noqa: E402
from .ontology_slot_gate import (  # noqa: E402
    BudgetCircuitBreaker,
    DeepSeekClient,
    OntologySlotGate,
    classify_query_prototype,
    is_garbled_query,
)


class OSMemRAGEngine:
    """OS-MemRAG 统一调度与自进化引擎（支持任意 DomainPack 热插拔与作为 StateGraph 子图运行）。"""

    def __init__(
        self,
        cfg: Optional[SchedulerConfig] = None,
        domain_pack: Optional[DomainPack] = None,
        llm: Optional[DeepSeekClient] = None,
        event_bus: Optional[EventBus] = None,
        auditor: Optional[GenericDualSignoffAuditor] = None,
        ppr_retriever: Optional[PPRGraphRetriever] = None,
    ):
        self.cfg = cfg or SchedulerConfig()
        self.cfg.ensure_dirs()
        self.pack: DomainPack = domain_pack or load_domain_pack(self.cfg.domain_id, project_root=self.cfg.project_root)
        self.llm = llm or DeepSeekClient(self.cfg)
        self.mem = OSMemoryHierarchy(self.cfg, domain_pack=self.pack)
        self.gate = OntologySlotGate(self.cfg, self.llm, domain_pack=self.pack)
        self.promoter = HotColdPromoter(self.cfg, source_titles=self.pack.source_titles)
        self.ppr_retriever = ppr_retriever
        self.retriever_bus = self.mem.build_retriever_bus(ppr_retriever=ppr_retriever)
        self.event_bus = event_bus or EventBus(max_workers=2)
        self.auditor: Optional[GenericDualSignoffAuditor] = auditor
        if self.auditor is None and self.cfg.enable_a2a_audit:
            self.auditor = GenericDualSignoffAuditor(root=self.cfg.project_root, domain_pack=self.pack)

        # 注册事件驱动 Promote-on-Read 处理器（同步/异步解耦统一入口）
        self.event_bus.subscribe("PromoteOnReadEvent", self._handle_promote_event)

    def _handle_promote_event(self, ev: ExecutionEvent) -> Dict[str, Any]:
        p = ev.payload
        return self.promoter.promote_page(
            p["page_read"],
            p["verify_res"],
            p["prototype_zh"],
            p["query"],
        )

    def flush_events(self, timeout: float = 15.0) -> List[Dict[str, Any]]:
        """等待所有异步事件（如后台热池晋升）完成落盘。"""
        return self.event_bus.flush(timeout=timeout)

    def run_query(
        self,
        query: str,
        keywords: Optional[List[str]] = None,
        enable_promotion: Optional[bool] = None,
        skip_answer_gen: bool = False,
        identity: Optional[Dict[str, Any]] = None,
        enable_a2a_audit: Optional[bool] = None,
        tracer: Optional[TraceCollector] = None,
    ) -> Dict[str, Any]:
        t_start = time.time()
        llm_calls_before = self.llm.total_calls
        promote_on = self.cfg.enable_promotion if enable_promotion is None else enable_promotion
        audit_on = self.cfg.enable_a2a_audit if enable_a2a_audit is None else enable_a2a_audit
        trace: List[Dict[str, Any]] = []
        otel = tracer or TraceCollector(
            domain_id=self.pack.domain_id,
            graph_version=str(self.pack.manifest.get("default_graph_version") or "gv1-rc2"),
        )

        # ---- Step 0: 乱码死题前置熔断 ----
        garbled_q, garbled_reason = is_garbled_query(query)
        if garbled_q:
            trace.append({"step": "entry_guard", "status": "BLOCKED_GARBLED_QUERY", "reason": garbled_reason})
            otel.record_instant("entry_guard", span_type="gate", status="BLOCKED", attributes={"reason": garbled_reason})
            ans = (
                f"【熔断拦截·证据不足说明】检测到输入查询核心片段疑似乱码或坏文字层（{garbled_reason}），"
                "系统预算熔断器已前置阻断无效检索与视觉读图调用。请核对原文档对应页并重新表述问题。"
            )
            res = {
                "domain_id": self.pack.domain_id,
                "query": query,
                "prototype": "GARBLED_BLOCKED",
                "page_fault_state": "BLOCKED_PRE_FLIGHT",
                "l3_triggered": False,
                "false_confidence_caught": False,
                "l2_hot_hit": False,
                "l3_pages_read": [],
                "promotions": [],
                "circuit_breaker": {"tripped": True, "stop_reason": f"GARBLED_INPUT_BLOCKED: {garbled_reason}", "pages_read": 0},
                "answer": ans,
                "audit_artifact": None,
                "llm_calls": 0,
                "latency_s": round(time.time() - t_start, 3),
                "trace": trace,
                "otel_trace": otel.export_dict(),
            }
            self.promoter.append_feedback_log({
                "domain_id": self.pack.domain_id,
                "query": query[:120],
                "state": "BLOCKED_PRE_FLIGHT",
                "l3_triggered": False,
                "latency_s": res["latency_s"],
            })
            return res

        prototype = classify_query_prototype(query, domain_pack=self.pack)

        # ---- Step 1: L1 图谱毫秒级骨架检索（+ 可选 P2 PPR 多跳图扩散） ----
        with otel.span("L1_graph", span_type="retrieval") as sp:
            l1_res = self.mem.fetch_l1_graph(query, keywords=keywords, identity=identity)
            if self.ppr_retriever is not None:
                ppr_kws = keywords or self.pack.extract_query_terms(query)
                ppr_res = self.ppr_retriever.retrieve(query, keywords=ppr_kws, top_k=self.cfg.l1_limit)
                for h in ppr_res.hits:
                    l1_res["triples"].append({
                        "from": h.metadata.get("from", ""),
                        "from_cls": h.metadata.get("from_cls", ""),
                        "rel": h.metadata.get("rel", ""),
                        "to": h.metadata.get("to", ""),
                        "to_cls": h.metadata.get("to_cls", ""),
                        "quote": (h.metadata.get("quote") or "")[:140],
                        "ppr_score": h.score,
                    })
                l1_res["n_hits"] = len(l1_res["triples"])
                l1_res["ppr_hits"] = len(ppr_res.hits)
            sp.set_attribute("n_hits", l1_res["n_hits"])
        trace.append({
            "step": "L1_graph",
            "topic": l1_res["topic"],
            "n_hits": l1_res["n_hits"],
            "ppr_hits": l1_res.get("ppr_hits", 0),
            "latency_s": l1_res["latency_s"],
            "error": l1_res.get("error"),
        })

        # ---- Step 2: L2 主存检索（基础库 + 读后晋升热池） ----
        with otel.span("L2_main", span_type="retrieval") as sp:
            l2_res = self.mem.fetch_l2_text(query, keywords=keywords)
            l2_hot_hit = l2_res["n_hot_hits"] > 0
            if l2_hot_hit:
                hot_ids = [
                    str(c["chunk_id"])
                    for c in (l2_res.get("chunks") or [])
                    if c.get("is_promoted_hot") and c.get("chunk_id")
                ]
                self.promoter.touch_hot_pages(hot_ids)
            sp.set_attribute("n_hits", l2_res["n_hits"])
            sp.set_attribute("n_hot_hits", l2_res["n_hot_hits"])
        trace.append({
            "step": "L2_main",
            "backend": l2_res["layer"],
            "keywords": l2_res["keywords"],
            "n_hits": l2_res["n_hits"],
            "n_hot_hits": l2_res["n_hot_hits"],
            "latency_s": l2_res["latency_s"],
        })

        # ---- Step 3: 本体槽位缺页中断闸门 ----
        with otel.span("ontology_slot_gate", span_type="gate", attributes={"prototype": prototype}) as sp:
            gate_res = self.gate.evaluate_l2(query, prototype, l1_res, l2_res)
            sp.set_attribute("page_fault_state", gate_res["page_fault_state"])
            sp.set_attribute("slot_coverage", gate_res["slot_coverage"])
            sp.set_attribute("trigger_l3", gate_res["trigger_l3"])
        trace.append({
            "step": "ontology_slot_gate",
            "prototype": prototype,
            "page_fault_state": gate_res["page_fault_state"],
            "slot_coverage": gate_res["slot_coverage"],
            "max_chunk_score": gate_res["max_chunk_score"],
            "false_confidence_caught": gate_res["false_confidence_caught"],
            "missing_slots": gate_res["missing_slots"],
            "trigger_l3": gate_res["trigger_l3"],
            "latency_s": gate_res["latency_s"],
        })

        if gate_res["trigger_l3"]:
            self.event_bus.emit(
                ExecutionEvent(
                    event_type="PageFaultEvent",
                    payload={
                        "query": query[:120],
                        "prototype": prototype,
                        "page_fault_state": gate_res["page_fault_state"],
                        "missing_slots": gate_res["missing_slots"],
                    },
                    domain_id=self.pack.domain_id,
                    trace_id=otel.trace_id,
                ),
                async_dispatch=False,
            )

        # ---- Step 4: 若发生缺页中断 → 启动预算受控 L3 渐进读页 ----
        breaker = BudgetCircuitBreaker(
            max_l3_pages=self.cfg.max_l3_pages,
            min_clip_score=self.cfg.min_clip_score,
            max_zero_gain_reads=self.cfg.max_zero_gain_reads,
            max_explore_budget_s=self.cfg.max_explore_budget_s,
        )
        l3_evidences: List[Dict[str, Any]] = []
        l3_pages_read: List[str] = []
        promotions: List[Dict[str, Any]] = []
        remaining_missing = list(gate_res["missing_slots"])
        l3_triggered = False

        if gate_res["trigger_l3"]:
            with otel.span("L3_locate", span_type="retrieval") as sp:
                loc = self.mem.locate_l3_candidates(query, missing_slots=gate_res["missing_slot_queries"])
                sp.set_attribute("n_candidates", len(loc["candidates"]))
            trace.append({
                "step": "L3_locate",
                "clip_raw_count": loc["clip_raw_count"],
                "shadow_copies_deduped": loc["shadow_copies_deduped"],
                "max_clip_score": loc["max_clip_score"],
                "top_candidates": [
                    {
                        "page": f"{c['source_id']} P{c['page']}",
                        "clip": c["clip_score"],
                        "pte": c["pte_score"],
                        "fused": c["fused_score"],
                        "shadow_docs": c["shadow_docs"],
                    }
                    for c in loc["candidates"][:4]
                ],
                "latency_s": loc["latency_s"],
            })

            is_table_hint = prototype == "TABLE_LOOKUP"
            for cand in loc["candidates"]:
                if not remaining_missing:
                    breaker.stop_reason = "ALL_SLOTS_SATISFIED_EARLY_EXIT"
                    break
                allowed, reason = breaker.allow_next_read(cand["clip_score"], cand.get("pte_score", 0.0))
                if not allowed:
                    trace.append({"step": "circuit_breaker", "tripped": True, "reason": reason})
                    break

                l3_triggered = True
                page_read = self.mem.read_l3_page(cand["source_id"], cand["page"], is_table_hint=is_table_hint)
                page_tag = f"{cand['source_id']} P{cand['page']}"
                l3_pages_read.append(page_tag)

                if page_read["garbled_blocked"]:
                    breaker.record_read(slot_gain=0, garbled=True)
                    promo = self.promoter.promote_page(page_read, {"page_matches_query": False, "slot_gain": 0}, gate_res["prototype_zh"], query)
                    trace.append({
                        "step": "L3_read_blocked_garbled",
                        "page": page_tag,
                        "zh_ratio": page_read["zh_ratio"],
                        "n_digits": page_read["n_digits"],
                        "promo": promo,
                    })
                    continue

                ver = self.gate.verify_l3_page(query, prototype, remaining_missing, page_read)
                breaker.record_read(slot_gain=ver["slot_gain"], garbled=False)
                trace.append({
                    "step": "L3_read_and_verify",
                    "page": page_tag,
                    "cached": page_read["cached"],
                    "read_latency_s": page_read["latency_s"],
                    "verify_latency_s": ver["latency_s"],
                    "page_matches_query": ver["page_matches_query"],
                    "filled_slots": ver["filled_slots"],
                    "still_missing": ver["still_missing_slots"],
                    "reason": ver["reason"],
                })

                if ver["page_matches_query"] and ver["slot_gain"] > 0:
                    l3_evidences.append({
                        "source_id": cand["source_id"],
                        "title": page_read["title"],
                        "page": cand["page"],
                        "clip_score": cand["clip_score"],
                        "cached": page_read["cached"],
                        "filled_slots": ver["filled_slots"],
                        "refined_text": ver["refined_evidence"],
                    })
                    remaining_missing = ver["still_missing_slots"]
                    # ---- Step 6: 读后晋升（经 EventBus 支持同步/异步非阻塞落盘） ----
                    if promote_on:
                        ev = ExecutionEvent(
                            event_type="PromoteOnReadEvent",
                            payload={
                                "page_read": page_read,
                                "verify_res": ver,
                                "prototype_zh": gate_res["prototype_zh"],
                                "query": query,
                            },
                            domain_id=self.pack.domain_id,
                            trace_id=otel.trace_id,
                        )
                        dispatched = self.event_bus.emit(ev, async_dispatch=self.cfg.async_promotion)
                        if self.cfg.async_promotion:
                            promo = {"promoted": True, "async_dispatched": True, "page_key": f"{cand['source_id']}_P{int(cand['page']):03d}"}
                        else:
                            promo = dispatched[0]["result"] if dispatched and dispatched[0].get("ok") else {"promoted": False}
                        promotions.append(promo)
                        trace.append({"step": "promote_on_read", **promo})
                    if not remaining_missing:
                        breaker.stop_reason = "ALL_SLOTS_SATISFIED_EARLY_EXIT"
                        break

        # ---- Step 5: 循证分层回答生成（由 DomainPack Signature 动态渲染） ----
        answer_text = ""
        if not skip_answer_gen:
            with otel.span("answer_generate", span_type="llm") as sp:
                t_ans = time.time()
                l1_ctx = json.dumps(l1_res["triples"][:6], ensure_ascii=False)[:1200] if l1_res["triples"] else "无"
                l2_ctx_items = [
                    {
                        "source": f"{c.get('source_id','?')} P{c.get('page',0)}" + (" (热晋升页)" if c.get("is_promoted_hot") else ""),
                        "text": c.get("text", ""),
                    }
                    for c in gate_res["kept_chunks"][:5]
                ]
                l2_ctx = json.dumps(l2_ctx_items, ensure_ascii=False)[:2800] if l2_ctx_items else "无直接可用片段"
                l3_ctx = ""
                if l3_evidences:
                    l3_blocks = [
                        f"[{e['source_id']}《{e['title']}》P{e['page']}，已补齐槽位:{','.join(e['filled_slots'])}]\n{e['refined_text']}"
                        for e in l3_evidences
                    ]
                    l3_ctx = "\n\n【L3 扫描页精炼证据（缺页中断现读）】\n" + "\n---\n".join(l3_blocks)
                user_prompt = (
                    f"【L1 图谱骨架】\n{l1_ctx}\n\n"
                    f"【L2 权威原文精炼片段】\n{l2_ctx}"
                    f"{l3_ctx}\n\n"
                    f"【用户问题】{query}"
                )
                ans_sig = self.pack.build_signature("answer_synthesizer")
                answer_text = self.llm.chat(ans_sig.render_system(), user_prompt, temperature=0.1, max_tokens=4500, tag="answer_synthesizer")
                sp.set_attribute("chars", len(answer_text))
                trace.append({"step": "answer_generate", "latency_s": round(time.time() - t_ans, 3), "chars": len(answer_text)})

        # ---- Step 5b: 可选独立 A2A 双签质控 ----
        audit_artifact = None
        if audit_on and answer_text:
            aud = self.auditor or GenericDualSignoffAuditor(root=self.cfg.project_root, domain_pack=self.pack)
            with otel.span("a2a_dual_signoff", span_type="audit") as sp:
                audit_artifact = aud.audit(answer_text, metadata={"user_context": identity or {}})
                sp.set_attribute("verdict", audit_artifact["verdict"])
                if audit_artifact["verdict"] in ("BLOCKED", "NEEDS_REVISION"):
                    answer_text = audit_artifact["sanitized_draft"]
                trace.append({
                    "step": "a2a_dual_signoff",
                    "verdict": audit_artifact["verdict"],
                    "risk_level": audit_artifact["risk_level"],
                    "n_findings": audit_artifact["n_findings"],
                    "signoff_signature": audit_artifact["signoff_signature"],
                })

        total_lat = round(time.time() - t_start, 2)
        llm_calls_used = self.llm.total_calls - llm_calls_before
        final_slot_cov = round(
            1.0 - (len(remaining_missing) / max(len(gate_res["slots"]), 1)), 3
        )

        result = {
            "domain_id": self.pack.domain_id,
            "query": query,
            "prototype": prototype,
            "prototype_zh": gate_res["prototype_zh"],
            "page_fault_state": gate_res["page_fault_state"],
            "initial_slot_coverage": gate_res["slot_coverage"],
            "final_slot_coverage": final_slot_cov,
            "max_chunk_score": gate_res["max_chunk_score"],
            "false_confidence_caught": gate_res["false_confidence_caught"],
            "l1_hits": l1_res["n_hits"],
            "l2_hits": l2_res["n_hits"],
            "l2_hot_hit": l2_hot_hit,
            "l3_triggered": l3_triggered,
            "l3_pages_read": l3_pages_read,
            "l3_evidences_used": [f"{e['source_id']} P{e['page']}" for e in l3_evidences],
            "promotions": promotions,
            "circuit_breaker": breaker.summary(),
            "answer": answer_text,
            "audit_artifact": audit_artifact,
            "llm_calls": llm_calls_used,
            "latency_s": total_lat,
            "trace": trace,
            "otel_trace": otel.export_dict(),
        }

        self.promoter.append_feedback_log({
            "domain_id": self.pack.domain_id,
            "query": query[:120],
            "prototype": prototype,
            "state": gate_res["page_fault_state"],
            "init_slot_cov": gate_res["slot_coverage"],
            "final_slot_cov": final_slot_cov,
            "false_confidence_caught": gate_res["false_confidence_caught"],
            "l2_hot_hit": l2_hot_hit,
            "l3_triggered": l3_triggered,
            "l3_pages_read": l3_pages_read,
            "promoted": [p.get("page_key") for p in promotions if p.get("promoted")],
            "latency_s": total_lat,
        })
        return result
