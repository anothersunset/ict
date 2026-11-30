# -*- coding: utf-8 -*-
"""
模块 2：本体槽位驱动的“缺页中断”闸门（Ontology-Guided Page-Fault Gate）+ 探索预算熔断器。

P0/P1 解耦升级：
  - 题型原型分类器与必需槽位清单完全由 DomainPack (`slots/slot_profiles.yaml`) 驱动，零医疗硬编码；
  - 门控与 L3 精炼提示词通过 `DomainPack.build_signature()` 动态渲染（自动加载 DSPy 离线编译 Few-Shot）；
  - `DeepSeekClient` 底层委托至统一 `core.llm_gateway.LLMGateway`（统一重试、思考截断自愈、成本计量与 mock 注入）。
"""
from __future__ import annotations

import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from core.domain_pack import DomainPack, load_domain_pack  # noqa: E402
from core.llm_gateway import LLMGateway, MockResponder, ProviderSpec  # noqa: E402
from .config import SchedulerConfig  # noqa: E402

_DEFAULT_PACK = load_domain_pack("medical_htn")


def is_garbled_query(query: str) -> Tuple[bool, str]:
    """
    入口乱码前置熔断（领域无关）：检查引号内核心锚点的有效中文/正常数字词占比。
    """
    m = re.search(r"[「“\"]([^」”\"]+)[」”\"]", query or "")
    anchor = m.group(1).strip() if m else (query or "").strip()
    if not anchor:
        return True, "空查询"
    weird = sum(1 for ch in anchor if ch in "*@#\\^$`~")
    zh = sum(1 for ch in anchor if "\u4e00" <= ch <= "\u9fff")
    non_space = len(re.sub(r"\s+", "", anchor))
    if non_space >= 6 and weird >= 2 and (zh / non_space) < 0.15:
        return True, f"核心锚点疑似乱码坏文本（中文占比 {zh/non_space:.2f}，异常符号 {weird} 个）"
    return False, ""


def classify_query_prototype(
    query: str,
    domain_pack: Optional[DomainPack] = None,
    domain_id: Optional[str] = None,
) -> str:
    """将领域问题映射到当前 DomainPack 声明的本体槽位原型（完全声明式，零医疗硬编码）。"""
    pack = domain_pack or (load_domain_pack(domain_id) if domain_id else _DEFAULT_PACK)
    return pack.classify_query_prototype(query)


class DeepSeekClient:
    """
    向后兼容适配壳：底层统一收口至 core.llm_gateway.LLMGateway，
    保留 .chat() / .chat_json() / .total_calls / .total_latency_s 接口，并支持注入 mock_responder。
    """

    def __init__(
        self,
        cfg: SchedulerConfig,
        gateway: Optional[LLMGateway] = None,
        mock_responder: Optional[MockResponder] = None,
    ):
        self.cfg = cfg
        if gateway is not None:
            self.gateway = gateway
        else:
            spec = ProviderSpec(
                name="deepseek",
                endpoint=cfg.deepseek_url,
                model=cfg.llm_model,
                api_key_env="DEEPSEEK_API_KEY",
                timeout=240,
                default_max_tokens=4500,
            )
            self.gateway = LLMGateway(
                primary_provider="deepseek",
                providers={"deepseek": spec},
                project_root=cfg.project_root,
                mock_responder=mock_responder,
            )

    @property
    def total_calls(self) -> int:
        return self.gateway.ledger.total_calls

    @property
    def total_latency_s(self) -> float:
        return self.gateway.ledger.total_latency_s

    def chat(self, system: str, user: str, temperature: float = 0.05, max_tokens: int = 4500, tag: str = "") -> str:
        return self.gateway.chat(system, user, temperature=temperature, max_tokens=max_tokens, tag=tag)

    def chat_json(self, system: str, user: str, max_tokens: int = 3500, tag: str = "") -> Dict:
        return self.gateway.chat_json(system, user, max_tokens=max_tokens, tag=tag)


@dataclass
class BudgetCircuitBreaker:
    """探索预算熔断器（领域无关）：防止无限换词重试与乱码空转（硬上限保障时延有界）。"""
    max_l3_pages: int = 2
    min_clip_score: float = 0.25
    max_zero_gain_reads: int = 1
    max_explore_budget_s: float = 90.0
    started_at: float = field(default_factory=time.time)
    pages_read: int = 0
    zero_gain_streak: int = 0
    stop_reason: str = ""
    tripped: bool = False

    def allow_next_read(self, clip_score: float, pte_score: float = 0.0) -> Tuple[bool, str]:
        elapsed = time.time() - self.started_at
        if self.pages_read >= self.max_l3_pages:
            self.tripped = True
            self.stop_reason = f"MAX_PAGES_BUDGET_REACHED ({self.pages_read}/{self.max_l3_pages})"
            return False, self.stop_reason
        if elapsed >= self.max_explore_budget_s:
            self.tripped = True
            self.stop_reason = f"LATENCY_BUDGET_EXCEEDED ({elapsed:.1f}s >= {self.max_explore_budget_s}s)"
            return False, self.stop_reason
        if self.zero_gain_streak >= self.max_zero_gain_reads:
            self.tripped = True
            self.stop_reason = f"ZERO_GAIN_EARLY_STOP (连续 {self.zero_gain_streak} 页无槽位增益)"
            return False, self.stop_reason
        if clip_score < self.min_clip_score and pte_score <= 0.0:
            self.tripped = True
            self.stop_reason = f"LOW_CLIP_SIMILARITY_CIRCUIT_BREAK (clip={clip_score:.3f} < {self.min_clip_score})"
            return False, self.stop_reason
        return True, "OK"

    def record_read(self, slot_gain: int, garbled: bool = False) -> None:
        self.pages_read += 1
        if garbled or slot_gain <= 0:
            self.zero_gain_streak += 1
        else:
            self.zero_gain_streak = 0

    def summary(self) -> Dict:
        return {
            "pages_read": self.pages_read,
            "max_l3_pages": self.max_l3_pages,
            "zero_gain_streak": self.zero_gain_streak,
            "tripped": self.tripped,
            "stop_reason": self.stop_reason or "COMPLETED_WITHIN_BUDGET",
            "elapsed_s": round(time.time() - self.started_at, 2),
        }


class OntologySlotGate:
    """本体槽位驱动的缺页中断闸门（完全由 DomainPack 驱动，支持任意行业槽位与签名）。"""

    def __init__(
        self,
        cfg: SchedulerConfig,
        llm: DeepSeekClient,
        domain_pack: Optional[DomainPack] = None,
    ):
        self.cfg = cfg
        self.llm = llm
        self.pack: DomainPack = domain_pack or load_domain_pack(cfg.domain_id, project_root=cfg.project_root)

    def evaluate_l2(
        self,
        query: str,
        prototype: str,
        l1_result: Dict,
        l2_result: Dict,
    ) -> Dict:
        t0 = time.time()
        profile = self.pack.get_slot_profile(prototype)
        req_slots = profile.get("required_slots") or []
        chunks = l2_result.get("chunks", [])
        triples = l1_result.get("triples", [])

        # 若 L2 检索完全为空，零 LLM 浪费，直接确定性抛出 FULL_FAULT
        if not chunks:
            return {
                "prototype": prototype,
                "prototype_zh": profile.get("name_zh", prototype),
                "page_fault_state": "FULL_FAULT",
                "trigger_l3": True,
                "false_confidence_caught": False,
                "slot_coverage": 0.0,
                "max_chunk_score": 0.0,
                "mean_chunk_score": 0.0,
                "chunk_scores": [],
                "slots": [
                    {"id": s["id"], "label": s["label"], "supported": False, "confidence": 0.0, "evidence": "L2检索为空"}
                    for s in req_slots
                ],
                "missing_slots": [s["id"] for s in req_slots],
                "missing_slot_queries": [query],
                "kept_chunks": [],
                "latency_s": round(time.time() - t0, 3),
                "llm_skipped": True,
            }

        slot_desc = "\n".join(f"- {s['id']}（{s['label']}）：{s['desc']}" for s in req_slots)
        chunk_body = "\n".join(
            f"[{i}] ({c.get('source_id','?')} P{c.get('page',0)}{'·热晋升页' if c.get('is_promoted_hot') else ''}) "
            f"{(c.get('text') or '')[:(1400 if c.get('is_promoted_hot') else 380)]}"
            for i, c in enumerate(chunks)
        )
        l1_body = (
            "\n".join(
                f"- ({t['from']}:{t['from_cls']}) -[{t['rel']}]-> ({t['to']}:{t['to_cls']}) {(t.get('quote') or '')[:80]}"
                for t in triples[:5]
            )
            if triples
            else "（无直接 L1 图谱命中）"
        )
        user_msg = (
            f"【领域】{self.pack.domain_name}（{self.pack.industry}）\n"
            f"【用户问题】{query}\n"
            f"【题型原型】{profile.get('name_zh', prototype)}（关联本体类：{', '.join(profile.get('ontology_classes') or [])}）\n\n"
            f"【必需领域槽位清单】\n{slot_desc}\n\n"
            f"【L1 图谱骨架】\n{l1_body}\n\n"
            f"【L2 检索片段】\n{chunk_body}"
        )

        sig = self.pack.build_signature("slot_gate")
        verdict = self.llm.chat_json(sig.render_system(), user_msg, max_tokens=1600, tag="slot_gate")

        score_map = {}
        for item in verdict.get("chunk_scores") or []:
            if isinstance(item, dict) and item.get("i") is not None:
                try:
                    score_map[int(item["i"])] = float(item.get("score") or 0.0)
                except Exception:
                    pass
        scores = [round(score_map.get(i, 0.0), 2) for i in range(len(chunks))]
        max_s = max(scores) if scores else 0.0
        mean_s = round(sum(scores) / len(scores), 3) if scores else 0.0

        slot_by_id = {}
        for s in verdict.get("slots") or []:
            if isinstance(s, dict) and s.get("id"):
                slot_by_id[s["id"]] = s

        checked_slots = []
        applicable_cnt = 0
        supported_cnt = 0
        missing_slots: List[str] = []
        for req in req_slots:
            sid = req["id"]
            got = slot_by_id.get(sid, {})
            not_app = bool(got.get("not_applicable", False))
            cids = got.get("chunk_ids") or []
            conf = float(got.get("confidence") or 0.0)
            is_sup = bool(got.get("supported")) and (len(cids) > 0 or conf >= 0.75)
            if not not_app:
                applicable_cnt += 1
                if is_sup:
                    supported_cnt += 1
                else:
                    missing_slots.append(sid)
            checked_slots.append({
                "id": sid,
                "label": req["label"],
                "not_applicable": not_app,
                "supported": is_sup,
                "confidence": round(conf, 2),
                "chunk_ids": cids,
                "evidence": (got.get("evidence") or "")[:140],
            })

        denom = applicable_cnt if applicable_cnt > 0 else len(req_slots)
        slot_coverage = round(supported_cnt / max(denom, 1), 3)
        false_confidence_caught = (max_s >= 0.70) and (slot_coverage < 1.0)
        if slot_coverage >= 1.0 and max_s >= self.cfg.th_hit_chunk_score:
            fault_state = "PAGE_HIT"
            trigger_l3 = False
        elif slot_coverage == 0.0:
            fault_state = "FULL_FAULT"
            trigger_l3 = True
        else:
            fault_state = "PARTIAL_FAULT"
            trigger_l3 = True if self.cfg.fail_towards_expensive else (slot_coverage < 0.5)

        kept_chunks = [c for c, sc in zip(chunks, scores) if sc >= self.cfg.keep_chunk_score]
        if not kept_chunks and fault_state != "FULL_FAULT":
            kept_chunks = chunks[:2]

        missing_queries = [
            str(q).strip() for q in (verdict.get("missing_slot_queries") or []) if str(q).strip()
        ]
        if missing_slots and not missing_queries:
            missing_queries = [f"{s['label']}" for s in checked_slots if not s["supported"]]

        return {
            "prototype": prototype,
            "prototype_zh": profile.get("name_zh", prototype),
            "page_fault_state": fault_state,
            "trigger_l3": trigger_l3,
            "false_confidence_caught": false_confidence_caught,
            "slot_coverage": slot_coverage,
            "max_chunk_score": round(max_s, 2),
            "mean_chunk_score": mean_s,
            "chunk_scores": scores,
            "slots": checked_slots,
            "missing_slots": missing_slots,
            "missing_slot_queries": missing_queries,
            "kept_chunks": kept_chunks,
            "latency_s": round(time.time() - t0, 3),
            "llm_skipped": False,
        }

    def verify_l3_page(
        self,
        query: str,
        prototype: str,
        missing_slots: List[str],
        page_read: Dict,
    ) -> Dict:
        """核验刚细读的 L3 扫描页是否真正填补缺失槽位，并执行 CRAG 精炼提取。"""
        t0 = time.time()
        profile = self.pack.get_slot_profile(prototype)
        req_map = {s["id"]: f"{s['label']}（{s['desc']}）" for s in (profile.get("required_slots") or [])}
        miss_desc = "\n".join(f"- {sid}: {req_map.get(sid, sid)}" for sid in missing_slots)

        user_msg = (
            f"【用户问题】{query}\n"
            f"【此前缺失槽位】\n{miss_desc}\n\n"
            f"【L3 扫描页来源】{page_read['source_id']}《{page_read['title']}》第 {page_read['page']} 页\n"
            f"【扫描页原文】\n{(page_read.get('text') or '')[:3200]}"
        )
        sig = self.pack.build_signature("l3_verify")
        verdict = self.llm.chat_json(sig.render_system(), user_msg, max_tokens=1500, tag="l3_verify")
        filled = [s for s in (verdict.get("filled_slots") or []) if s in missing_slots]
        still_missing = [s for s in missing_slots if s not in filled]
        matches = bool(verdict.get("page_matches_query")) and len(filled) > 0
        refined = (verdict.get("refined_evidence") or "").strip()
        if matches and not refined:
            refined = (page_read.get("text") or "")[:1200]
        return {
            "page_matches_query": matches,
            "filled_slots": filled,
            "still_missing_slots": still_missing,
            "slot_gain": len(filled),
            "refined_evidence": refined,
            "reason": (verdict.get("reason") or "")[:160],
            "latency_s": round(time.time() - t0, 3),
        }
