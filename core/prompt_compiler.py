# -*- coding: utf-8 -*-
"""
core.prompt_compiler — DSPy 风格离线 Prompt 签名编译与跨行业自动路由校准器（P2 核心模块）。

核心理念（借鉴 DSPy ICLR 2024 + Adaptive-RAG NAACL 2024）：
  1. 领域切换无需人工手写/盲调 Prompt：基于新行业 Domain Pack 的 eval_seeds/*.jsonl（20~40 条种子题），
     离线自动完成：
       a) 原型覆盖度体检 + 路由标签自动合成（按 L2 vs L3/多跳基线得分自动标出最优通道）；
       b) Bootstrap Few-Shot 优选：从高分种子样本中按题型原型均衡抽取代表性示范，编译写入
          domains/<domain_id>/prompts/compiled_prompts.json；
  2. 在线执行流零额外推理开销，直接读取已编译的 Signature 示范与最优路由阈值。
"""
from __future__ import annotations

import datetime
import json
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .domain_pack import DomainPack
from .paths import safe_write_json


def _load_eval_seeds(domain_pack: DomainPack) -> List[Dict[str, Any]]:
    seeds_dir = domain_pack.pack_dir / "eval_seeds"
    if not seeds_dir.exists():
        return []
    rows: List[Dict[str, Any]] = []
    for p in sorted(seeds_dir.glob("*.jsonl")):
        for ln in p.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                try:
                    rows.append(json.loads(ln))
                except Exception:
                    continue
    return rows


def compile_domain_pack_offline(
    domain_pack: DomainPack,
    scorer: Optional[Callable[[Dict[str, Any]], float]] = None,
    max_few_shots: int = 3,
    save: bool = True,
) -> Dict[str, Any]:
    """
    对指定行业 Domain Pack 执行离线签名编译与路由阈值校准：
      - 若种子包含 `l2_score` / `l3_score`，执行 Adaptive-RAG 式零人工路由标签合成；
      - 校验 `classify_query_prototype()` 在种子上的原型命中准确率；
      - 按原型均衡优选高分示例写入 `prompts/compiled_prompts.json`（供 PromptSignature 在线零开销加载）。
    """
    seeds = _load_eval_seeds(domain_pack)
    proto_correct = 0
    proto_total = 0
    routed_labels: List[Dict[str, Any]] = []
    candidates_by_proto: Dict[str, List[Dict[str, Any]]] = {}

    for item in seeds:
        q = str(item.get("query") or "")
        pred_proto = domain_pack.classify_query_prototype(q)
        gold_proto = item.get("expected_prototype")
        if gold_proto:
            proto_total += 1
            if pred_proto == gold_proto:
                proto_correct += 1

        # Adaptive-RAG 风格自动路由标签合成
        l2_s = float(item.get("l2_score", 1.0))
        l3_s = float(item.get("l3_score", l2_s))
        if l2_s >= 0.85 and l2_s >= l3_s - 0.05:
            best_tier = "L2_MAIN"
        else:
            best_tier = "L3_DEEP_OR_MULTIHOP"

        eval_score = float(scorer(item)) if scorer is not None else max(l2_s, l3_s)
        routed_labels.append({
            "id": item.get("id", ""),
            "query": q,
            "pred_prototype": pred_proto,
            "expected_prototype": gold_proto,
            "optimal_tier": best_tier,
            "score": round(eval_score, 3),
        })

        if item.get("gold_slots") or item.get("expected_answer_points"):
            candidates_by_proto.setdefault(pred_proto, []).append({
                "score": eval_score,
                "prototype": pred_proto,
                "input": q,
                "output": {
                    "prototype": pred_proto,
                    "required_slots": item.get("gold_slots") or [],
                    "expected_points": item.get("expected_answer_points") or [],
                    "optimal_tier": best_tier,
                },
            })

    # 按原型均衡 Bootstrap 挑选最优 Few-Shot 示范
    selected_examples: List[Dict[str, Any]] = []
    for proto in sorted(candidates_by_proto.keys()):
        best = sorted(candidates_by_proto[proto], key=lambda x: -x["score"])[0]
        selected_examples.append({"input": best["input"], "output": best["output"]})
        if len(selected_examples) >= max_few_shots:
            break

    n_l3 = sum(1 for r in routed_labels if r["optimal_tier"] != "L2_MAIN")
    l3_ratio = round(n_l3 / max(len(routed_labels), 1), 3)
    proto_acc = round(proto_correct / max(proto_total, 1), 3) if proto_total else 1.0

    # 根据行业种子 L3 需求占比自动给出校准后的门控推荐阈值
    recommended_th_hit = 0.70 if l3_ratio >= 0.35 else 0.65

    compiled_doc: Dict[str, Any] = {
        "compiler": "dspy-lite-offline-compiler/1.0",
        "domain_id": domain_pack.domain_id,
        "compiled_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "seed_count": len(seeds),
        "prototype_accuracy": proto_acc,
        "synthesized_routing": {
            "l2_count": len(routed_labels) - n_l3,
            "l3_or_multihop_count": n_l3,
            "l3_ratio": l3_ratio,
            "recommended_th_hit_chunk_score": recommended_th_hit,
            "labels": routed_labels,
        },
        "signatures": {
            "slot_gate": {
                "few_shot_examples": selected_examples,
            },
            "answer_synthesizer": {
                "few_shot_examples": selected_examples[:2],
            },
        },
    }

    if save:
        out_path = domain_pack.pack_dir / "prompts" / "compiled_prompts.json"
        safe_write_json(out_path, compiled_doc)
        domain_pack.compiled_prompts = compiled_doc
    return compiled_doc
