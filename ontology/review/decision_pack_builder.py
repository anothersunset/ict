# -*- coding: utf-8 -*-
"""
V2 阶段 S5（T7 人机协同审核漏斗重构）：决策包生成器与跨模态评分器
（ontology/review/decision_pack_builder.py）。

职责（对应 Hofer 2024 需求 ④ / 挑战 5 与 V2 方案第 3.7 节）：
  1. 通过 review_ledger.py 按内容语义指纹自动继承历史人工审核（跨模型/跨抽取器 100% 留存）；
  2. 真实激活 W4 跨模态一致性评分（取代 v0 的 W4 * 1.0 常量占位：正文+表格/扫描双模态互证=1.0，单模态=0.7）；
  3. 将数千条零散候选折叠压缩为四类高杠杆专家决策包：
       - P1_CONFLICT_ARBITRATION（跨指南冲突仲裁卡）
       - P2_ONTOLOGY_PROPOSAL（非对称术语/Schema 演化提案卡）
       - P3_ER_GRAY_ZONE（跨文档 ER 灰区消歧卡）
       - P4_HIGH_IMPACT_BOUNDARY（高影响低置信/warn/安全边界卡）
     高置信+已命中锚点+全绿低风险项归入 auto_pass_audit_pool（10% 确定性抽检审计）；
  4. 直接导出可导入 Label Studio 的预标注 JSON 与分层审核界面 XML。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from ontology.common import (
    PROJECT_ROOT,
    content_fingerprint,
    now_iso,
    safe_write_json,
    safe_write_jsonl,
    safe_write_text,
    sanitize_candidate,
    sha256_text,
)
from ontology.review.review_ledger import inherit_reviews, load_ledger

W1, W2, W3, W4 = 0.4, 0.3, 0.2, 0.1
HIGH_IMPACT_CLASSES = {"Recommendation", "OrgRequirement"}

LS_DECISION_PACK_XML = """<View className="root" style="maxWidth:780px; fontSize:14px; lineHeight:1.75">
  <Header value="V2 低资源本体增量演化 · 专家决策包审核" style="fontSize:20px; fontWeight:bold; marginBottom:4px"/>
  <Text name="header" value="$title" style="fontSize:16px; fontWeight:600; color:#1d4ed8; marginBottom:4px"/>
  <Text name="meta" value="$meta" style="fontSize:12px; color:#6b7280; marginBottom:8px"/>
  <Header value="① 决策要点与机器草案" style="fontSize:13px; color:#475569; marginTop:8px"/>
  <Text name="summary" value="$summary" style="background:#eff6ff; border:1px solid #93c5fd; borderRadius:6px; padding:10px; color:#1e3a8a"/>
  <Header value="② 原文逐字证据链" style="fontSize:13px; color:#475569; marginTop:8px"/>
  <Text name="evidence" value="$evidence" style="background:#fffbeb; border:1px solid #f59e0b; borderRadius:6px; padding:10px; color:#78350f"/>
  <Header value="③ 专家决策（必填）" style="fontSize:13px; color:#475569; marginTop:10px"/>
  <Choices name="decision" toName="header" choice="single-radio" required="true">
    <Choice value="approve">approve 确认采纳机器草案</Choice>
    <Choice value="edit">edit 修改后采纳（须填理由）</Choice>
    <Choice value="reject">reject 拒绝/拆开/维持现状（须填理由）</Choice>
    <Choice value="defer">defer 暂缓待议</Choice>
  </Choices>
  <TextArea name="note" toName="header" placeholder="审核理由 / 修改后的仲裁口径或规范名" maxRows="3"/>
</View>"""


def _compute_cross_modal_map(
    candidates: List[Dict[str, Any]],
    cluster_store: Optional[Dict[str, Any]] = None,
) -> Dict[str, Set[str]]:
    """计算每个 cluster_id（或规范名键）覆盖的模态集合（text / table / vlm_scan）。"""
    mods: Dict[str, Set[str]] = {}
    if cluster_store:
        for clu in (cluster_store.get("clusters") or []):
            cid = clu.get("cluster_id") or ""
            for m in (clu.get("members") or []):
                if cid:
                    mods.setdefault(cid, set()).add(m.get("modality") or "text")
    for c in candidates:
        key = c.get("cluster_id") or c.get("resolved_name") or c.get("name") or ""
        if key:
            mods.setdefault(key, set()).add(c.get("modality") or "text")
    return mods


def compute_cross_modal_score(candidate: Dict[str, Any], modal_map: Dict[str, Set[str]]) -> float:
    """
    真实跨模态一致性评分 W4（取代 v0 恒定 1.0 占位）：
      - 存在 text + (table 或 vlm_scan) 双模态独立互证 → 1.0
      - 仅单模态证据 → 0.7
      - 存在跨模态/引文异常标记 → 0.2
    """
    flags = candidate.get("validation_flags") or []
    if any(f in flags for f in ("QUOTE-PARTIAL", "QUOTE-ELSEWHERE")):
        return 0.2
    key = candidate.get("cluster_id") or candidate.get("resolved_name") or candidate.get("name") or ""
    mset = modal_map.get(key) or {candidate.get("modality") or "text"}
    has_text = "text" in mset
    has_visual_or_table = bool(mset & {"table", "vlm_scan"})
    if has_text and has_visual_or_table:
        return 1.0
    return 0.7


def _rule_consistency(row: Dict[str, Any]) -> float:
    st = row.get("status") or "pass"
    if st == "pass":
        return 1.0
    if st == "blocked":
        return 0.0
    return max(1.0 - 0.25 * len(row.get("validation_flags") or []), 0.0)


def _evidence_completeness(row: Dict[str, Any]) -> float:
    sc = 0.0
    if (row.get("quote") or "").strip():
        sc += 0.5
    if row.get("chunk_id"):
        sc += 0.25
    if row.get("page"):
        sc += 0.25
    return sc


def build_decision_packs(
    resolved_candidates: List[Dict[str, Any]],
    conflict_cards: Optional[List[Dict[str, Any]]] = None,
    ontology_proposals: Optional[List[Dict[str, Any]]] = None,
    er_gray_cards: Optional[List[Dict[str, Any]]] = None,
    cluster_store: Optional[Dict[str, Any]] = None,
    ledger_path: Optional[Path] = None,
    out_dir: Optional[Path] = None,
    v1_baseline_queue_size: int = 2573,
    auto_pass_conf_threshold: float = 0.88,
) -> Dict[str, Any]:
    """构建四类高杠杆专家决策包，同时输出低风险自动放行审计池与 Label Studio 导出产物。"""
    lp = ledger_path or (PROJECT_ROOT / "ontology" / "review" / "review_ledger.jsonl")
    inherited_cands, inherit_stats = inherit_reviews(resolved_candidates, lp)
    exact_ledger, _ = load_ledger(lp)

    modal_map = _compute_cross_modal_map(inherited_cands, cluster_store)
    decision_packs: List[Dict[str, Any]] = []
    auto_pass_pool: List[Dict[str, Any]] = []
    already_reviewed_pool: List[Dict[str, Any]] = []
    cross_modal_corroborated = 0

    # 1) P1 跨指南冲突仲裁卡
    for card in (conflict_cards or []):
        fp = card.get("content_fingerprint") or card["pack_id"]
        if fp in exact_ledger:
            continue
        ev_lines = [
            f"[{c['source_id']} · rank={c['authority_rank']} · {c['valid_from']} · P{c['page']}] {c['quote']}"
            for c in (card.get("clauses") or [])
        ]
        decision_packs.append({
            "pack_id": card["pack_id"],
            "pack_type": "P1_CONFLICT_ARBITRATION",
            "priority": 0 if card.get("has_explicit_conflict") else 1,
            "review_score": 0.10 if card.get("has_explicit_conflict") else 0.45,
            "title": f"[冲突仲裁] {card['topic_name']} ({card['n_sources']} 源{' · 显式冲突' if card.get('has_explicit_conflict') else ' · 互补'})",
            "meta": f"pack_id={card['pack_id']} | topic={card['topic_id']} | 最高权威={card.get('highest_authority_source', '')}",
            "summary": card.get("auto_arbitration_draft", ""),
            "evidence": "\n\n".join(ev_lines),
            "content_fingerprint": fp,
            "payload": card,
        })

    # 2) P2 非对称本体/词表演化提案卡
    for prop in (ontology_proposals or []):
        pid = prop["proposal_id"]
        fp = "fp_" + sha256_text(pid + "|" + prop.get("term_zh", ""), 16)
        if fp in exact_ledger or prop.get("review_status") == "approved":
            continue
        target_str = f" → {prop.get('target_canonical_zh')} ({prop.get('target_canonical_id')})" if prop.get("target_canonical_id") else ""
        decision_packs.append({
            "pack_id": f"PACK-ONT-{pid}",
            "pack_type": "P2_ONTOLOGY_PROPOSAL",
            "priority": 0 if prop.get("layer") == "schema_extension" or prop.get("adr001_warning") else 1,
            "review_score": round(0.30 + 0.3 * float(prop.get("confidence", 0.8)), 3),
            "title": f"[本体演化 · {prop['action']}] {prop['term_zh']} ({prop['cls']})",
            "meta": f"proposal={pid} | layer={prop['layer']} | freq={prop.get('evidence_freq', 1)} | sources={prop.get('sources', [])}",
            "summary": f"建议动作：{prop['action']}{target_str}\n理由：{prop.get('reason', '')}" + (f"\n⚠️ {prop['adr001_warning']}" if prop.get("adr001_warning") else ""),
            "evidence": "\n".join(prop.get("sample_quotes") or []),
            "content_fingerprint": fp,
            "payload": prop,
        })

    # 3) P3 跨文档 ER 灰区消歧卡
    for card in (er_gray_cards or []):
        fp = card.get("content_fingerprint") or card["pack_id"]
        if fp in exact_ledger:
            continue
        ea = card.get("entity_a") or {}
        eb = card.get("entity_b") or {}
        decision_packs.append({
            "pack_id": card["pack_id"],
            "pack_type": "P3_ER_GRAY_ZONE",
            "priority": 1,
            "review_score": round(float(card.get("confidence", 0.7)), 3),
            "title": f"[ER消歧 · {card['cls']}] {ea.get('name', '')} ⇄ {eb.get('name', '')} (sim={card.get('similarity', 0):.2f})",
            "meta": f"pack_id={card['pack_id']} | cls={card['cls']} | sim={card.get('similarity', 0):.2f}",
            "summary": f"候选A：{ea.get('name')} ({ea.get('source_id', '')})\n已有簇B：{eb.get('name')} (aliases={eb.get('aliases', [])})\n机器说明：{card.get('reason', '')}",
            "evidence": ea.get("quote", ""),
            "content_fingerprint": fp,
            "payload": card,
        })

    # 4) P4 高影响低置信/安全边界卡 vs 低风险自动放行审计池
    seen_p4_keys: Set[str] = set()
    for row in inherited_cands:
        row = sanitize_candidate(row)
        w4_val = compute_cross_modal_score(row, modal_map)
        if w4_val >= 1.0:
            cross_modal_corroborated += 1
        score = (
            W1 * float(row.get("confidence", 0.5))
            + W2 * _rule_consistency(row)
            + W3 * _evidence_completeness(row)
            + W4 * w4_val
        )
        row["cross_modal_score"] = w4_val
        row["review_score"] = round(score, 3)

        if row.get("review_action"):
            already_reviewed_pool.append(row)
            continue

        cls = row.get("cls") or ""
        st = row.get("status") or "pass"
        conf = float(row.get("confidence") or 0.5)
        is_high_impact = (row.get("kind") == "entity" and cls in HIGH_IMPACT_CLASSES)

        # 分流逻辑：高影响且非高置信/有警告/低综合分 → P4 决策包；其余锚点可信全绿项 → 自动放行审计池
        needs_human = (
            st == "warn"
            or (is_high_impact and (conf < auto_pass_conf_threshold or score < 0.88))
            or (conf < 0.78)
        )
        if needs_human:
            if row.get("kind") == "relation":
                dedup_k = f"R|{row.get('rel_type', '')}|{row.get('from', '')}|{row.get('to', '')}"
            else:
                dedup_k = row.get("cluster_id") or row.get("content_fingerprint") or content_fingerprint(row)
            if dedup_k in seen_p4_keys:
                continue
            seen_p4_keys.add(dedup_k)
            nm = row.get("resolved_name") or row.get("canonical_name") or row.get("name") or f"{row.get('from')}→{row.get('to')}"
            decision_packs.append({
                "pack_id": f"PACK-HI-{row['content_fingerprint'][-8:].upper()}",
                "pack_type": "P4_HIGH_IMPACT_BOUNDARY",
                "priority": 0 if is_high_impact else 2,
                "review_score": row["review_score"],
                "title": f"[高影响边界 · {cls or row.get('rel_type')}] {nm}",
                "meta": f"fp={row['content_fingerprint']} | chunk={row.get('chunk_id')} | P{row.get('page')} | score={row['review_score']} | W4={w4_val} | flags={row.get('validation_flags')}",
                "summary": f"类型：{cls or row.get('rel_type')} | 置信度：{conf} | 模态：{row.get('modality')} | 状态：{st}",
                "evidence": row.get("quote", ""),
                "content_fingerprint": row["content_fingerprint"],
                "soft_semantic_key": row.get("soft_semantic_key", ""),
                "candidate_id": row.get("candidate_id", ""),
                "cls": cls,
                "name": nm,
                "chunk_id": row.get("chunk_id", ""),
                "quote": row.get("quote", ""),
                "payload": row,
            })
        else:
            auto_pass_pool.append(row)

    # 先按唯一图谱事实（实体按 cluster_id、关系按三元组）去重，再做确定性 10% 抽检审计（避免重复抽检同一规范实体）
    unique_auto_pass: List[Dict[str, Any]] = []
    seen_auto_keys: Set[str] = set()
    for r in auto_pass_pool:
        if r.get("kind") == "relation":
            ak = f"R|{r.get('rel_type', '')}|{r.get('from', '')}|{r.get('to', '')}"
        else:
            ak = r.get("cluster_id") or r.get("content_fingerprint") or content_fingerprint(r)
        if ak not in seen_auto_keys:
            seen_auto_keys.add(ak)
            unique_auto_pass.append(r)

    audit_sample = [
        r for r in unique_auto_pass
        if int(sha256_text(r.get("content_fingerprint") or r.get("name") or "", 4), 16) % 10 == 0
    ]

    decision_packs.sort(key=lambda p: (p["priority"], p["review_score"], p["pack_id"]))

    # Label Studio 导入格式
    ls_tasks = [
        {
            "data": {
                "pack_id": p["pack_id"],
                "pack_type": p["pack_type"],
                "content_fingerprint": p["content_fingerprint"],
                "soft_semantic_key": p.get("soft_semantic_key", ""),
                "title": p["title"],
                "meta": p["meta"],
                "summary": p["summary"],
                "evidence": p["evidence"],
                "cls": p.get("cls", ""),
                "name": p.get("name", p["title"]),
                "chunk_id": p.get("chunk_id", ""),
                "quote": p.get("quote", p["evidence"][:200]),
            }
        }
        for p in decision_packs
    ]

    n_packs = len(decision_packs)
    compression_vs_v1 = round(1.0 - (n_packs / max(v1_baseline_queue_size, 1)), 4)
    compression_vs_input = round(1.0 - (n_packs / max(len(resolved_candidates), 1)), 4) if resolved_candidates else 0.0

    summary = {
        "generated_at": now_iso(),
        "input_candidates": len(resolved_candidates),
        "inherit_stats": inherit_stats,
        "already_reviewed_reused": len(already_reviewed_pool),
        "auto_pass_low_risk_count": len(auto_pass_pool),
        "auto_pass_audit_sample_10pct": len(audit_sample),
        "cross_modal_corroborated_count": cross_modal_corroborated,
        "decision_packs_total": n_packs,
        "by_pack_type": {
            pt: sum(1 for p in decision_packs if p["pack_type"] == pt)
            for pt in ("P1_CONFLICT_ARBITRATION", "P2_ONTOLOGY_PROPOSAL", "P3_ER_GRAY_ZONE", "P4_HIGH_IMPACT_BOUNDARY")
        },
        "compression_ratio_vs_v1_2573": compression_vs_v1,
        "compression_ratio_vs_input": compression_vs_input,
    }

    if out_dir is not None:
        safe_write_json(out_dir / "decision_packs.json", {"summary": summary, "packs": decision_packs})
        safe_write_json(out_dir / "decision_packs_labelstudio.json", ls_tasks)
        safe_write_text(out_dir / "decision_packs_label_config.xml", LS_DECISION_PACK_XML)
        safe_write_jsonl(out_dir / "auto_pass_audit_sample.jsonl", audit_sample)
        safe_write_json(out_dir / "review_summary.json", summary)

    return {
        "decision_packs": decision_packs,
        "auto_pass_pool": auto_pass_pool,
        "already_reviewed_pool": already_reviewed_pool,
        "audit_sample": audit_sample,
        "summary": summary,
    }
