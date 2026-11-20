# -*- coding: utf-8 -*-
"""
模块 5：OS-MemRAG 统一自适应调度引擎。

完整执行流（单次查询全链路可审计、时延有上界、冷热自进化）：
  Step 0: 入口乱码前置熔断（防坏文本/废题空转 17 分钟）
  Step 1: L1 图谱毫秒级骨架检索（Neo4j via FastMCP :8300）
  Step 2: L2 主存检索（Nexent ES 或本地对照块 + 读后晋升热池）
  Step 3: 本体槽位缺页中断闸门（Ontology-Guided Page-Fault Gate）：
          - PAGE_HIT      → 零 L3 开销，直接 CRAG Refine 生成
          - PARTIAL_FAULT → 捕获虚假置信，按缺失槽位靶向重写查询触发 L3
          - FULL_FAULT    → 冷页中断，触发 L3 三信号混合定页
  Step 4: 预算受控 L3 渐进读页（BudgetCircuitBreaker）：
          - CLIP (:8322) 初筛 → 物理双副本去重 → PTE 轻量表头 RRF 重排
          - 逐页细读（≤max_l3_pages）+ E4 防乱码质检 + 槽位增益核验
          - 槽位齐备立即早停（Early-Exit）；零增益/低相似度立即熔断
  Step 5: 循证分层回答生成（遵循项目医疗安全红线与来源分层声明）
  Step 6: 读后晋升（Promote-on-Read）+ E4 v2 运行时路由反馈落盘
"""
from __future__ import annotations

import json
import time
from typing import Dict, List, Optional

from .config import SchedulerConfig
from .hot_cold_promoter import HotColdPromoter
from .memory_hierarchy import OSMemoryHierarchy
from .ontology_slot_gate import (
    BudgetCircuitBreaker,
    DeepSeekClient,
    OntologySlotGate,
    classify_query_prototype,
    is_garbled_query,
)


ANSWER_SYS = (
    "你是“慢性病健康管理助手（高血压循证决策模式）”。请严格基于提供的【L1图谱骨架】、【L2指南原文】"
    "与【L3扫描页精炼证据】作答，遵守以下规范：\n"
    "1. 精确忠于原文数值、单位、阈值、排查病因、处置/转诊动作与适用人群，绝不编造未出现的数据；\n"
    "2. 每个关键结论明确标注来源（如“指南原文 SRC-xxx Pxx”或“扫描页现读 SRC-xxx Pxx”或“图谱关系”）；\n"
    "3. 显式区分四类层次：【图谱结构结果】、【指南原文/扫描页证据】、【核心结论】、【安全提示】；\n"
    "4. 若多源证据存在口径差异，并列呈现不强行合并；若证据不足，如实说明缺失之处；\n"
    "5. 严禁开具药物处方/剂量调整指令，结尾给出就医/专业咨询安全提示。使用清晰中文白话。"
)


class OSMemRAGEngine:
    """OS-MemRAG 统一调度与自进化引擎。"""

    def __init__(self, cfg: Optional[SchedulerConfig] = None):
        self.cfg = cfg or SchedulerConfig()
        self.cfg.ensure_dirs()
        self.llm = DeepSeekClient(self.cfg)
        self.mem = OSMemoryHierarchy(self.cfg)
        self.gate = OntologySlotGate(self.cfg, self.llm)
        self.promoter = HotColdPromoter(self.cfg)

    def run_query(
        self,
        query: str,
        keywords: Optional[List[str]] = None,
        enable_promotion: Optional[bool] = None,
        skip_answer_gen: bool = False,
    ) -> Dict:
        t_start = time.time()
        llm_calls_before = self.llm.total_calls
        promote_on = self.cfg.enable_promotion if enable_promotion is None else enable_promotion
        trace: List[Dict] = []

        # ---- Step 0: 乱码死题前置熔断（秒级拦截，告别 17 分钟空转） ----
        garbled_q, garbled_reason = is_garbled_query(query)
        if garbled_q:
            trace.append({"step": "entry_guard", "status": "BLOCKED_GARBLED_QUERY", "reason": garbled_reason})
            ans = (
                f"【熔断拦截·证据不足说明】检测到输入查询核心片段疑似乱码或坏文字层（{garbled_reason}），"
                "系统预算熔断器已前置阻断无效检索与 VLM 读图调用。请核对原文档对应页并重新表述问题。"
                "【安全提示】本助手仅提供健康管理信息参考，具体诊疗请咨询专业医师。"
            )
            res = {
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
                "llm_calls": 0,
                "latency_s": round(time.time() - t_start, 3),
                "trace": trace,
            }
            self.promoter.append_feedback_log({
                "query": query[:120],
                "state": "BLOCKED_PRE_FLIGHT",
                "l3_triggered": False,
                "latency_s": res["latency_s"],
            })
            return res

        prototype = classify_query_prototype(query)

        # ---- Step 1: L1 图谱毫秒级骨架检索 ----
        l1_res = self.mem.fetch_l1_graph(query, keywords=keywords)
        trace.append({
            "step": "L1_graph",
            "topic": l1_res["topic"],
            "n_hits": l1_res["n_hits"],
            "latency_s": l1_res["latency_s"],
            "error": l1_res.get("error"),
        })

        # ---- Step 2: L2 主存检索（基础库 + 读后晋升热池） ----
        l2_res = self.mem.fetch_l2_text(query, keywords=keywords)
        l2_hot_hit = l2_res["n_hot_hits"] > 0
        trace.append({
            "step": "L2_main",
            "backend": l2_res["layer"],
            "keywords": l2_res["keywords"],
            "n_hits": l2_res["n_hits"],
            "n_hot_hits": l2_res["n_hot_hits"],
            "latency_s": l2_res["latency_s"],
        })

        # ---- Step 3: 本体槽位缺页中断闸门 ----
        gate_res = self.gate.evaluate_l2(query, prototype, l1_res, l2_res)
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

        # ---- Step 4: 若发生缺页中断 → 启动预算受控 L3 渐进读页 ----
        breaker = BudgetCircuitBreaker(
            max_l3_pages=self.cfg.max_l3_pages,
            min_clip_score=self.cfg.min_clip_score,
            max_zero_gain_reads=self.cfg.max_zero_gain_reads,
            max_explore_budget_s=self.cfg.max_explore_budget_s,
        )
        l3_evidences: List[Dict] = []
        l3_pages_read: List[str] = []
        promotions: List[Dict] = []
        remaining_missing = list(gate_res["missing_slots"])
        l3_triggered = False

        if gate_res["trigger_l3"]:
            loc = self.mem.locate_l3_candidates(query, missing_slots=gate_res["missing_slot_queries"])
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
                    # ---- Step 6: 读后晋升（Promote-on-Read） ----
                    if promote_on:
                        promo = self.promoter.promote_page(page_read, ver, gate_res["prototype_zh"], query)
                        promotions.append(promo)
                        trace.append({"step": "promote_on_read", **promo})
                    if not remaining_missing:
                        breaker.stop_reason = "ALL_SLOTS_SATISFIED_EARLY_EXIT"
                        break

        # ---- Step 5: 循证分层回答生成 ----
        answer_text = ""
        if not skip_answer_gen:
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
                f"【L2 指南原文精炼片段】\n{l2_ctx}"
                f"{l3_ctx}\n\n"
                f"【用户问题】{query}"
            )
            answer_text = self.llm.chat(ANSWER_SYS, user_prompt, temperature=0.1, max_tokens=4500)
            trace.append({"step": "answer_generate", "latency_s": round(time.time() - t_ans, 3), "chars": len(answer_text)})

        total_lat = round(time.time() - t_start, 2)
        llm_calls_used = self.llm.total_calls - llm_calls_before
        final_slot_cov = round(
            1.0 - (len(remaining_missing) / max(len(gate_res["slots"]), 1)), 3
        )

        result = {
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
            "llm_calls": llm_calls_used,
            "latency_s": total_lat,
            "trace": trace,
        }

        # 追加反馈日志
        self.promoter.append_feedback_log({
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
