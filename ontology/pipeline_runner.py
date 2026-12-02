# -*- coding: utf-8 -*-
"""
V2 低资源领域知识图谱本体半自动化构建 · 统一声明式流水线调度器
（ontology/pipeline_runner.py）。

职责（回应 Hofer 2024 需求 ③ 流水线与工具）：
  1. 单入口声明式编排 S1 → S7，读取 ontology/build_pipeline.yaml，消除 10+ 分散手工脚本；
  2. 强制 PID 文件锁（PipelineFileLock）+ Run-ID 隔离目录（ontology/runs/<run_id>/），根治多进程叠写；
  3. 完整支持 --mode incremental|full、--from-stage / --to-stage、--resume-run、--reflow-ls、
     --profile medical|gov_affairs、--sources、--dry-run、--use-llm、--auto-promote；
  4. 自动生成低资源成本与效能账单 run_metrics.json（耗时/LLM调用/Token/估算费用/人审压缩比/省算比）。
"""
from __future__ import annotations

import argparse
import datetime
import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from multimodal_ingest.delta_ingest import load_manifest, run_delta_ingest
from ontology.common import (
    PROJECT_ROOT,
    PipelineFileLock,
    RunCostTracker,
    now_iso,
    read_jsonl,
    safe_write_json,
    safe_write_jsonl,
)
from ontology.completion.evidence_completion import run_evidence_completion
from ontology.evolution.ontology_evolver import discover_ontology_proposals
from ontology.extraction.kggen_v2_extractor import (
    consolidate_kggen_stage3,
    extract_chunks_kggen_v2,
    load_terms_v2,
)
from ontology.fusion.incremental_er_fusion import (
    detect_cross_guideline_conflicts,
    load_cluster_store,
    run_incremental_er,
    save_cluster_store,
)
from ontology.review.decision_pack_builder import build_decision_packs
from ontology.review.review_ledger import bootstrap_ledger_from_csv, ingest_labelstudio_decisions

STAGE_ORDER = [
    "s1_delta_ingest",
    "s2_kggen_v2_extract",
    "s3_ontology_evolve",
    "s4_incremental_er_fusion",
    "s5_decision_review_pack",
    "s6_graph_apply_and_complete",
    "s7_evolution_gate",
]


def load_pipeline_config(root: Path = PROJECT_ROOT, config_path: Optional[Path] = None) -> Dict[str, Any]:
    p = config_path or (root / "ontology" / "build_pipeline.yaml")
    return yaml.safe_load(p.read_text(encoding="utf-8"))


def _stage_params(cfg: Dict[str, Any], stage_id: str) -> Dict[str, Any]:
    for s in (cfg.get("stages") or []):
        if s.get("id") == stage_id:
            return dict(s.get("params") or {})
    return {}


def run_pipeline(
    root: Path = PROJECT_ROOT,
    config_path: Optional[Path] = None,
    mode: str = "incremental",
    profile: Optional[str] = None,
    from_stage: str = "s1_delta_ingest",
    to_stage: str = "s5_decision_review_pack",
    run_id: Optional[str] = None,
    resume_run: Optional[str] = None,
    reflow_ls: Optional[str] = None,
    sources: Optional[List[str]] = None,
    chunk_ids: Optional[List[str]] = None,
    chunks_override: Optional[List[Dict[str, Any]]] = None,
    candidates_override: Optional[List[Dict[str, Any]]] = None,
    use_llm: bool = False,
    dry_run: bool = False,
    commit_state: bool = False,
    base_gv: Optional[str] = None,
    target_gv: Optional[str] = None,
    auto_promote: bool = False,
) -> Dict[str, Any]:
    """执行 V2 声明式本体构建流水线并返回完整 run_metrics 报告。"""
    cfg = load_pipeline_config(root, config_path)
    rt = cfg["runtime"]
    llm_cfg = cfg["llm_policy"]
    budget = llm_cfg.get("budget_guard") or {}
    prof_name = profile or cfg.get("domain_profile", "medical")

    if from_stage not in STAGE_ORDER or to_stage not in STAGE_ORDER:
        raise ValueError(f"Invalid stage range: {from_stage} -> {to_stage}")
    s_idx = STAGE_ORDER.index(from_stage)
    e_idx = STAGE_ORDER.index(to_stage)
    if s_idx > e_idx:
        raise ValueError(f"from_stage ({from_stage}) cannot be after to_stage ({to_stage})")
    selected_stages = STAGE_ORDER[s_idx:e_idx + 1]

    rid = resume_run or run_id or ("run_" + datetime.datetime.now().strftime("%Y%m%d_%H%M%S"))
    run_dir = root / rt["runs_dir"] / rid
    run_dir.mkdir(parents=True, exist_ok=True)

    lock_path = root / rt["lock_file"]
    manifest_path = root / rt["manifest"]
    ledger_path = root / rt["review_ledger"]
    cluster_path = root / rt["cluster_store"]

    # 确保旧版 17 条人工审核已幂等迁入语义指纹账本
    if not ledger_path.exists():
        bootstrap_ledger_from_csv(root=root, ledger_path=ledger_path)

    # 若指定 Label Studio 导出回流，先写入语义指纹账本
    reflow_res = None
    if reflow_ls:
        reflow_res = ingest_labelstudio_decisions(Path(reflow_ls), ledger_path)

    tracker = RunCostTracker(
        run_id=rid,
        mode=mode,
        max_llm_calls=int(budget.get("max_llm_calls_per_run", 300)),
        max_cost_cny=float(budget.get("max_estimated_cost_cny", 15.0)),
    )
    if reflow_res:
        tracker.extra_metrics["labelstudio_reflow"] = reflow_res

    with PipelineFileLock(lock_path, run_id=rid):
        ctx: Dict[str, Any] = {
            "delta_chunks": [],
            "all_chunks": [],
            "deprecated_chunks": [],
            "updated_manifest": load_manifest(manifest_path),
            "candidates": list(candidates_override) if candidates_override is not None else [],
            "proposals": [],
            "cluster_store": load_cluster_store(cluster_path),
            "er_gray_cards": [],
            "discovered_topics": [],
            "conflict_cards": [],
            "decision_packs": [],
            "completed_candidates": [],
        }

        # 支持续跑时自动从 run_dir 恢复已有前置产物
        if resume_run:
            if (run_dir / "delta_chunks.jsonl").exists():
                ctx["delta_chunks"] = read_jsonl(run_dir / "delta_chunks.jsonl")
            if (run_dir / "candidates_v2.jsonl").exists() and not ctx["candidates"]:
                ctx["candidates"] = read_jsonl(run_dir / "candidates_v2.jsonl")
            if (run_dir / "resolved_graph_delta.jsonl").exists():
                ctx["candidates"] = read_jsonl(run_dir / "resolved_graph_delta.jsonl")
            if (run_dir / "ontology_proposals.jsonl").exists():
                ctx["proposals"] = read_jsonl(run_dir / "ontology_proposals.jsonl")
            if (run_dir / "discovered_topics.json").exists():
                ctx["discovered_topics"] = json.loads((run_dir / "discovered_topics.json").read_text(encoding="utf-8")).get("topics") or []
            if (run_dir / "conflict_cards.jsonl").exists():
                ctx["conflict_cards"] = read_jsonl(run_dir / "conflict_cards.jsonl")

        # ---- S1: Delta Ingest ----
        if "s1_delta_ingest" in selected_stages:
            t0 = time.time()
            s1_res = run_delta_ingest(
                root=root,
                manifest_path=manifest_path,
                out_dir=run_dir,
                mode=mode,
                profile_name=prof_name,
                chunks_override=chunks_override,
                source_filter=sources,
                commit_manifest=(commit_state and not dry_run),
            )
            delta = s1_res["delta_chunks"]
            if chunk_ids:
                allow_ids = set(chunk_ids)
                delta = [c for c in delta if c["chunk_id"] in allow_ids]
                safe_write_jsonl(run_dir / "delta_chunks.jsonl", delta)
            ctx["delta_chunks"] = delta
            ctx["all_chunks"] = s1_res["all_chunks"]
            ctx["deprecated_chunks"] = s1_res["deprecated_chunks"]
            ctx["updated_manifest"] = s1_res["updated_manifest"]
            tracker.extra_metrics["compute_saved_ratio"] = s1_res["report"]["compute_saved_ratio"]
            tracker.record_stage("s1_delta_ingest", "ok", time.time() - t0, s1_res["report"])

        # ---- S2: KG-Aware KGGen-v2 Extract ----
        if "s2_kggen_v2_extract" in selected_stages:
            t0 = time.time()
            sp = _stage_params(cfg, "s2_kggen_v2_extract")
            if candidates_override is not None:
                cands = list(candidates_override)
                s2_summary = {"mode": "candidates_override", "n_candidates": len(cands)}
            elif dry_run or not use_llm:
                # 离线 dry-run 模式：若存在既有 KGGen-v2 样例产物则复用，否则空集合安全跳过
                sample_p = root / "ontology" / "extraction" / "kggen_v2_clustered_src001_ch58.jsonl"
                cands = read_jsonl(sample_p) if sample_p.exists() else []
                s2_summary = {"mode": "offline_reuse_sample", "n_candidates": len(cands)}
            else:
                target_chunks = ctx["delta_chunks"]
                eff_w = int(llm_cfg.get("max_workers", 8))
                cands, meta = extract_chunks_kggen_v2(
                    target_chunks,
                    root=root,
                    max_workers=eff_w,
                    model=str(llm_cfg.get("primary_model", "deepseek-flash")),
                    kg_aware_el=bool(sp.get("kg_aware_el", True)),
                    top_k_anchors=int(sp.get("top_k_anchors", 15)),
                    use_cache=bool(sp.get("use_cache", True)),
                )
                tracker.record_llm_usage(meta.get("llm_calls", 0), meta.get("prompt_tokens", 0), meta.get("completion_tokens", 0))
                tracker.check_budget()
                if sp.get("enable_stage3_cluster", True) and any(c.get("kind") == "entity" for c in cands):
                    cands, c_stats = consolidate_kggen_stage3(
                        cands,
                        root=root,
                        model=str(llm_cfg.get("primary_model", "deepseek-flash")),
                        max_workers=eff_w,
                    )
                    tracker.record_llm_usage(c_stats.get("llm_calls", 0), c_stats.get("prompt_tokens", 0), c_stats.get("completion_tokens", 0))
                    meta["stage3_cluster_stats"] = {k: v for k, v in c_stats.items() if k != "cluster_plan"}
                s2_summary = {k: v for k, v in meta.items() if k not in ("all_validated", "emergent_oov")}
            ctx["candidates"] = cands
            safe_write_jsonl(run_dir / "candidates_v2.jsonl", cands)
            safe_write_json(run_dir / "extract_report.json", s2_summary)
            tracker.record_stage("s2_kggen_v2_extract", "ok", time.time() - t0, s2_summary)

        # ---- S3: Asymmetric Ontology & Terminology Evolution ----
        if "s3_ontology_evolve" in selected_stages:
            t0 = time.time()
            sp = _stage_params(cfg, "s3_ontology_evolve")
            proposals, p_summary = discover_ontology_proposals(
                ctx["candidates"],
                root=root,
                min_oov_freq=int(sp.get("min_oov_freq", 2)),
                include_emergent=bool(sp.get("include_emergent", True)),
                use_llm=(use_llm and not dry_run),
                model=str(llm_cfg.get("primary_model", "deepseek-flash")),
                out_path=run_dir / "ontology_proposals.jsonl",
                max_workers=int(llm_cfg.get("max_workers", 8)),
            )
            tracker.record_llm_usage(p_summary.get("llm_calls", 0), p_summary.get("prompt_tokens", 0), p_summary.get("completion_tokens", 0))
            ctx["proposals"] = proposals
            tracker.record_stage("s3_ontology_evolve", "ok", time.time() - t0, p_summary)

        # ---- S4: Persistent Incremental ER + Metadata-Driven Automatic Conflict Fusion ----
        if "s4_incremental_er_fusion" in selected_stages:
            t0 = time.time()
            sp = _stage_params(cfg, "s4_incremental_er_fusion")
            exact_terms, _ = load_terms_v2(root)
            er_res = run_incremental_er(
                ctx["candidates"],
                cluster_store=ctx["cluster_store"],
                exact_terms=exact_terms,
                gray_low=float(sp.get("gray_zone_low", 0.60)),
                gray_high=float(sp.get("gray_zone_high", 0.92)),
                use_llm=(use_llm and not dry_run),
                root=root,
                model=str(llm_cfg.get("primary_model", "deepseek-flash")),
            )
            tracker.record_llm_usage(
                er_res["stats"].get("llm_calls", 0),
                er_res["stats"].get("prompt_tokens", 0),
                er_res["stats"].get("completion_tokens", 0),
            )
            ctx["candidates"] = er_res["resolved_candidates"]
            ctx["cluster_store"] = er_res["cluster_store"]
            ctx["er_gray_cards"] = er_res["er_gray_cards"]

            safe_write_jsonl(run_dir / "resolved_graph_delta.jsonl", ctx["candidates"])
            safe_write_jsonl(run_dir / "er_gray_cards.jsonl", ctx["er_gray_cards"])
            safe_write_json(run_dir / "entity_clusters_snapshot.json", ctx["cluster_store"])
            if commit_state and not dry_run:
                save_cluster_store(cluster_path, ctx["cluster_store"])

            # 跨指南冲突融合：联合抽取候选与增量/全量原文块，防止候选引文截断漏掉多源数值阈值
            fusion_pool = list(ctx["candidates"])
            extra_chunks = ctx["all_chunks"] or ctx["delta_chunks"]
            if extra_chunks:
                fusion_pool.extend(extra_chunks)
            conf_res = detect_cross_guideline_conflicts(
                fusion_pool,
                root=root,
                manifest=ctx["updated_manifest"],
                use_llm=(use_llm and not dry_run),
                model=str(llm_cfg.get("primary_model", "deepseek-flash")),
                out_dir=run_dir,
            )
            tracker.record_llm_usage(
                conf_res["summary"].get("llm_calls", 0),
                conf_res["summary"].get("prompt_tokens", 0),
                conf_res["summary"].get("completion_tokens", 0),
            )
            ctx["discovered_topics"] = conf_res["topics"]
            ctx["conflict_cards"] = conf_res["conflict_cards"]
            tracker.record_stage(
                "s4_incremental_er_fusion",
                "ok",
                time.time() - t0,
                {"er_stats": er_res["stats"], "conflict_summary": conf_res["summary"]},
            )

        # ---- S5: Decision-Pack Human Review Builder ----
        if "s5_decision_review_pack" in selected_stages:
            t0 = time.time()
            sp = _stage_params(cfg, "s5_decision_review_pack")
            dp_res = build_decision_packs(
                resolved_candidates=ctx["candidates"],
                conflict_cards=ctx["conflict_cards"],
                ontology_proposals=ctx["proposals"],
                er_gray_cards=ctx["er_gray_cards"],
                cluster_store=ctx["cluster_store"],
                ledger_path=ledger_path,
                out_dir=run_dir,
                v1_baseline_queue_size=int(sp.get("v1_baseline_queue_size", 2573)),
                auto_pass_conf_threshold=float(sp.get("auto_pass_conf_threshold", 0.88)),
            )
            ctx["decision_packs"] = dp_res["decision_packs"]
            tracker.extra_metrics["compression_ratio_vs_v1_2573"] = dp_res["summary"]["compression_ratio_vs_v1_2573"]
            tracker.record_stage("s5_decision_review_pack", "ok", time.time() - t0, dp_res["summary"])

        # ---- S6: Evidence Completion + Incremental Graph Apply ----
        if "s6_graph_apply_and_complete" in selected_stages:
            t0 = time.time()
            chunks_by_id = {c["chunk_id"]: c for c in (ctx["all_chunks"] or ctx["delta_chunks"]) if c.get("chunk_id")}
            comp_res = run_evidence_completion(
                ctx["candidates"],
                chunks_by_id=chunks_by_id,
                root=root,
                out_path=run_dir / "completion_report.json",
            )
            ctx["completed_candidates"] = comp_res["completed_candidates"]
            safe_write_jsonl(run_dir / "completed_candidates.jsonl", ctx["completed_candidates"])

            load_rep = {"skipped": True, "reason": "dry_run"}
            if not dry_run:
                from graph.neo4j.incremental_loader import apply_v2_delta_to_neo4j
                sp = _stage_params(cfg, "s6_graph_apply_and_complete")
                dst_gv = target_gv or rt.get("target_graph_version", "gv2-rc1")
                src_base_gv = base_gv or rt.get("base_graph_version", "gv1-rc2")
                load_rep = apply_v2_delta_to_neo4j(
                    base_gv=src_base_gv,
                    target_gv=dst_gv,
                    completed_candidates=ctx["completed_candidates"],
                    discovered_topics=ctx["discovered_topics"],
                    deprecated_chunk_ids=[d["chunk_id"] for d in ctx["deprecated_chunks"]],
                    replace_clauses_with_auto=bool(sp.get("replace_clauses_with_auto", False)),
                    root=root,
                    out_path=run_dir / "load_delta_report.json",
                )
            tracker.record_stage(
                "s6_graph_apply_and_complete",
                "ok",
                time.time() - t0,
                {"completion": comp_res["report"], "load": load_rep},
            )

        # ---- S7: Extended CI/CD 4-Gate + PG-Schema Consistency ----
        if "s7_evolution_gate" in selected_stages:
            t0 = time.time()
            if dry_run:
                gate_res = {"skipped": True, "reason": "dry_run"}
            else:
                from graph.neo4j.evolution_gate import run_evolution_gate
                sp = _stage_params(cfg, "s7_evolution_gate")
                dst_gv = target_gv or rt.get("target_graph_version", "gv2-rc1")
                gate_res = run_evolution_gate(
                    candidate_gv=dst_gv,
                    baseline_gv=str(sp.get("baseline_gv", "gv0-dev")),
                    auto_promote=(auto_promote or bool(sp.get("auto_promote_on_green", False))),
                    root=root,
                    check_pg_consistency=bool(sp.get("check_pg_consistency", True)),
                )
                safe_write_json(run_dir / "evolution_gate_report.json", gate_res)
            tracker.record_stage("s7_evolution_gate", "ok", time.time() - t0, gate_res)

    metrics = tracker.to_dict()
    metrics["run_dir"] = str(run_dir)
    metrics["selected_stages"] = selected_stages
    safe_write_json(run_dir / "run_metrics.json", metrics)
    return metrics


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="V2 低资源本体增量构建统一流水线调度器")
    parser.add_argument("--mode", choices=["incremental", "full"], default="incremental")
    parser.add_argument("--profile", default="medical")
    parser.add_argument("--from-stage", default="s1_delta_ingest", choices=STAGE_ORDER)
    parser.add_argument("--to-stage", default="s5_decision_review_pack", choices=STAGE_ORDER)
    parser.add_argument("--run-id", default=None)
    parser.add_argument("--resume-run", default=None)
    parser.add_argument("--reflow-ls", default=None)
    parser.add_argument("--sources", nargs="*", default=None)
    parser.add_argument("--use-llm", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--commit-state", action="store_true")
    parser.add_argument("--target-gv", default=None)
    parser.add_argument("--auto-promote", action="store_true")
    args = parser.parse_args()

    res = run_pipeline(
        root=PROJECT_ROOT,
        mode=args.mode,
        profile=args.profile,
        from_stage=args.from_stage,
        to_stage=args.to_stage,
        run_id=args.run_id,
        resume_run=args.resume_run,
        reflow_ls=args.reflow_ls,
        sources=args.sources,
        use_llm=args.use_llm,
        dry_run=args.dry_run,
        commit_state=args.commit_state,
        target_gv=args.target_gv,
        auto_promote=args.auto_promote,
    )
    print(json.dumps({
        "run_id": res["run_id"],
        "mode": res["mode"],
        "total_runtime_s": res["total_runtime_s"],
        "llm_calls": res["llm_calls"],
        "estimated_cost_cny": res["estimated_cost_cny"],
        "stages": {k: v["status"] for k, v in res["stages"].items()},
        "run_dir": res["run_dir"],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
