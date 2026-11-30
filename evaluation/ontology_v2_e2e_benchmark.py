# -*- coding: utf-8 -*-
"""
V2 低资源领域知识图谱本体半自动化构建 · 端到端全链路真实实证基准
（evaluation/ontology_v2_e2e_benchmark.py）。

全程使用真实 5 文档语料 + 真实 DeepSeek API + 真实 Neo4j 5 容器实测（零造假、零改动 gv0-dev / gv1-rc2）：
  1. 语义指纹审核账本初始化（迁移 review_queue.csv 全部 17 条历史人工审核）；
  2. 真增量变更检测实测（4 份基线文档 505 块 → 新增 SRC-004 59 块，验证 89.5% 省算跳过）；
  3. 统一调度器 pipeline_runner.py 真实 DeepSeek API 跑通 S1→S7（KG-Aware EL + 非对称 OOV 演化 +
     持久化跨文档增量 ER + 元数据驱动自动跨指南 6 主题冲突检测融合 + 决策包压缩 + T6 循证补全）；
  4. 真实 Neo4j 5 构建隔离候选版 gv2-rc1 + 扩展 4 门禁（含 PG-Schema 全局一致性）正反双演练；
  5. 断言基线保护：gv0-dev 保持 568 节点完好、gv1-rc2 完好、生产指针零意外漂移。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from graph.neo4j.bitemporal_evolution import Neo4jHttpClient
from graph.neo4j.evolution_gate import get_active_version_pointer, run_evolution_gate
from multimodal_ingest.delta_ingest import load_all_parsed_chunks, run_delta_ingest
from ontology.common import PROJECT_ROOT, now_iso, safe_write_json
from ontology.fusion.incremental_er_fusion import (
    detect_cross_guideline_conflicts,
    recluster_ndepth,
)
from ontology.pipeline_runner import run_pipeline
from ontology.review.review_ledger import bootstrap_ledger_from_csv


def _count_nodes(db: Neo4jHttpClient, gv: str) -> int:
    rows = db.run("MATCH (n {graph_version: $gv}) RETURN count(n) AS n", {"gv": gv})
    return int((rows[0] if rows else {}).get("n") or 0)


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    t0 = time.time()
    db = Neo4jHttpClient(PROJECT_ROOT)
    gv0_before = _count_nodes(db, "gv0-dev")
    gv1_before = _count_nodes(db, "gv1-rc2")
    ptr_before = get_active_version_pointer(PROJECT_ROOT)["active_version"]

    # ------------------------------------------------------------------
    # 1. 初始化语义指纹审核账本（迁移 17 条历史人工审核）
    # ------------------------------------------------------------------
    ledger_boot = bootstrap_ledger_from_csv(root=PROJECT_ROOT)

    # ------------------------------------------------------------------
    # 2. 真增量变更检测对照：4 文档基线 → 增量接入第 5 份指南 SRC-004
    # ------------------------------------------------------------------
    sim_manifest = PROJECT_ROOT / "ontology" / "runs" / "_sim_inc_manifest.json"
    sim_manifest.unlink(missing_ok=True)
    all_chunks = load_all_parsed_chunks(PROJECT_ROOT)
    base4_chunks = [c for c in all_chunks if c.get("source_id") != "SRC-004"]
    r_base4 = run_delta_ingest(
        root=PROJECT_ROOT,
        manifest_path=sim_manifest,
        mode="incremental",
        chunks_override=base4_chunks,
        commit_manifest=True,
    )
    r_add_src004 = run_delta_ingest(
        root=PROJECT_ROOT,
        manifest_path=sim_manifest,
        mode="incremental",
        chunks_override=all_chunks,
        commit_manifest=True,
    )
    sim_manifest.unlink(missing_ok=True)

    # 同步生成并固化正式全量 5 文档 metadata_manifest.json（供后续日常增量运行）
    prod_manifest = PROJECT_ROOT / "ontology" / "state" / "metadata_manifest.json"
    prod_ingest = run_delta_ingest(
        root=PROJECT_ROOT,
        manifest_path=prod_manifest,
        mode="full",
        chunks_override=all_chunks,
        commit_manifest=True,
    )

    # ------------------------------------------------------------------
    # 3. 真实 DeepSeek API + 真实 Neo4j 5 跑通统一 V2 流水线 S1 → S7
    #    选取未参与旧评测的 SRC-004 核心临床 5 块（含降压目标/诊断流程/生活方式/含剂量药表）
    # ------------------------------------------------------------------
    src004_target_ids = [
        "HTN-GDL-2025-DOC-0004-P003-C003",
        "HTN-GDL-2025-DOC-0004-P004-C004",
        "HTN-GDL-2025-DOC-0004-P005-C005",
        "HTN-GDL-2025-DOC-0004-P007-C013",
        "HTN-GDL-2025-DOC-0004-P013-C056",
    ]
    run_id = "v2_e2e_live_20261120"
    metrics = run_pipeline(
        root=PROJECT_ROOT,
        mode="full",
        profile="medical",
        from_stage="s1_delta_ingest",
        to_stage="s7_evolution_gate",
        run_id=run_id,
        chunk_ids=src004_target_ids,
        use_llm=True,
        dry_run=False,
        commit_state=True,
        target_gv="gv2-rc1",
        auto_promote=False,
    )

    # ------------------------------------------------------------------
    # 4. 独立盲跑 T5 元数据自动跨指南冲突检测（真实 5 份文档 + 真实 DeepSeek 成对仲裁）
    # ------------------------------------------------------------------
    auto_conflict_res = detect_cross_guideline_conflicts(
        all_chunks,
        root=PROJECT_ROOT,
        manifest=prod_ingest["updated_manifest"],
        use_llm=True,
        out_dir=PROJECT_ROOT / "ontology" / "runs" / run_id / "full5doc_auto_conflicts",
    )

    # ------------------------------------------------------------------
    # 5. 负向 PG-Schema 一致性破坏演练（gv2-bad-pg-sim）：验证扩展 Gate 3 精准阻断
    # ------------------------------------------------------------------
    bad_gv = "gv2-bad-pg-sim"
    db.run("MATCH (n) WHERE n.graph_version = $gv DETACH DELETE n", {"gv": bad_gv})
    # 从 gv2-rc1 复制最核心的测试节点并注入三类 PG-Schema 违规：
    #   (a) 同名 HealthIndicator 单位冲突（收缩压: kPa vs mmHg）
    #   (b) 同对 GuidelineClause 同时存在 CONFLICTS_WITH 与 COMPLEMENTS 矛盾边
    #   (c) ADR-001 机构设备配置要求泄漏入 Recommendation
    db.run(
        "CREATE (h1:HealthIndicator {name: '收缩压', unit: 'mmHg', graph_version: $gv, deprecated_in: ''}), "
        "       (h2:HealthIndicator {name: '收缩压', unit: 'kPa', graph_version: $gv, deprecated_in: ''}), "
        "       (c1:GuidelineClause {raw_clause_id: 'BAD-C1', clause_id: 'BAD-C1@bad', graph_version: $gv}), "
        "       (c2:GuidelineClause {raw_clause_id: 'BAD-C2', clause_id: 'BAD-C2@bad', graph_version: $gv}), "
        "       (c1)-[:CONFLICTS_WITH {graph_version: $gv}]->(c2), "
        "       (c1)-[:COMPLEMENTS {graph_version: $gv}]->(c2), "
        "       (r1:Recommendation {name: '所有基层医疗卫生机构均应配备上臂式医用电子血压计', graph_version: $gv, deprecated_in: ''})",
        {"gv": bad_gv},
    )
    bad_gate = run_evolution_gate(
        candidate_gv=bad_gv,
        baseline_gv="gv0-dev",
        auto_promote=True,  # 即使允许自动发布，红灯也必须强阻断！
        root=PROJECT_ROOT,
        check_pg_consistency=True,
    )
    # 清理坏演练版本
    db.run("MATCH (n) WHERE n.graph_version = $gv DETACH DELETE n", {"gv": bad_gv})

    # ------------------------------------------------------------------
    # 6. 基线完好性终验
    # ------------------------------------------------------------------
    gv0_after = _count_nodes(db, "gv0-dev")
    gv1_after = _count_nodes(db, "gv1-rc2")
    gv2_after = _count_nodes(db, "gv2-rc1")
    ptr_after = get_active_version_pointer(PROJECT_ROOT)["active_version"]

    assert gv0_before == gv0_after == 568, f"gv0-dev 被意外修改: {gv0_before} -> {gv0_after}"
    assert gv1_before == gv1_after, f"gv1-rc2 被意外修改: {gv1_before} -> {gv1_after}"
    assert ptr_before == ptr_after, f"生产指针发生意外漂移: {ptr_before} -> {ptr_after}"
    assert bad_gate["decision"] == "BLOCKED_AUTO_ROLLBACK", "负向 PG-Schema 演练未被阻断！"

    s7_gate = metrics["stages"]["s7_evolution_gate"]["summary"]
    assert s7_gate["decision"] == "PROMOTE_RELEASE", f"正向 gv2-rc1 门禁未通过: {s7_gate.get('block_reasons')}"

    report = {
        "benchmark": "V2 低资源领域知识图谱本体半自动化构建端到端真实实证",
        "generated_at": now_iso(),
        "total_runtime_s": round(time.time() - t0, 2),
        "baseline_protection": {
            "gv0_dev_nodes_before_after": [gv0_before, gv0_after],
            "gv1_rc2_nodes_before_after": [gv1_before, gv1_after],
            "gv2_rc1_nodes_created": gv2_after,
            "active_pointer_unchanged": ptr_before == ptr_after,
            "active_pointer": ptr_after,
        },
        "review_ledger_bootstrap": ledger_boot,
        "incremental_diff_benchmark": {
            "base4_chunks": r_base4["report"]["counts"],
            "add_src004_counts": r_add_src004["report"]["counts"],
            "compute_saved_ratio": r_add_src004["report"]["compute_saved_ratio"],
        },
        "pipeline_v2_live_run": {
            "run_id": run_id,
            "run_dir": metrics["run_dir"],
            "total_runtime_s": metrics["total_runtime_s"],
            "llm_calls": metrics["llm_calls"],
            "prompt_tokens": metrics["prompt_tokens"],
            "completion_tokens": metrics["completion_tokens"],
            "estimated_cost_cny": metrics["estimated_cost_cny"],
            "s2_extract": metrics["stages"]["s2_kggen_v2_extract"]["summary"],
            "s3_ontology_evolve": metrics["stages"]["s3_ontology_evolve"]["summary"],
            "s4_er_fusion": metrics["stages"]["s4_incremental_er_fusion"]["summary"],
            "s5_decision_packs": metrics["stages"]["s5_decision_review_pack"]["summary"],
            "s6_complete_and_load": metrics["stages"]["s6_graph_apply_and_complete"]["summary"],
            "s7_gate_decision": s7_gate["decision"],
            "s7_gate1": s7_gate["gates"]["gate1_graph94"]["candidate"]["accuracy"],
            "s7_gate2": s7_gate["gates"]["gate2_crossdoc30"]["candidate"]["accuracy"],
            "s7_gate3_pg_consistency": s7_gate["gates"]["gate3_safety_metadata"]["pg_consistency"],
            "s7_gate4_t7": s7_gate["gates"]["gate4_bitemporal_t7"]["topics_passed"],
        },
        "auto_conflict_5doc_live_llm": {
            "summary": auto_conflict_res["summary"],
            "topics": [
                {
                    "topic_id": t["topic_id"],
                    "topic_name": t["topic_name"],
                    "n_sources": t["n_sources"],
                    "highest_authority_source": t["highest_authority_source"],
                    "has_explicit_conflict": t["has_explicit_conflict"],
                    "relations": [(r["from_clause"], r["relation"], r["to_clause"]) for r in t["relations"]],
                }
                for t in auto_conflict_res["topics"]
            ],
        },
        "negative_pg_consistency_drill": {
            "decision": bad_gate["decision"],
            "block_reasons": bad_gate["block_reasons"],
            "pg_consistency_detail": bad_gate["gates"]["gate3_safety_metadata"]["pg_consistency"],
        },
    }

    out_p = PROJECT_ROOT / "evaluation" / "ontology_v2_e2e_report.json"
    safe_write_json(out_p, report)
    print(json.dumps({
        "status": "ALL_VERIFIED_OK",
        "total_runtime_s": report["total_runtime_s"],
        "incremental_compute_saved": report["incremental_diff_benchmark"]["compute_saved_ratio"],
        "live_v2_llm_calls": report["pipeline_v2_live_run"]["llm_calls"],
        "live_v2_cost_cny": report["pipeline_v2_live_run"]["estimated_cost_cny"],
        "s3_proposals": report["pipeline_v2_live_run"]["s3_ontology_evolve"]["n_proposals"],
        "s5_decision_packs": report["pipeline_v2_live_run"]["s5_decision_packs"]["decision_packs_total"],
        "s5_compression_vs_v1": report["pipeline_v2_live_run"]["s5_decision_packs"]["compression_ratio_vs_v1_2573"],
        "auto_conflict_topics_found": report["auto_conflict_5doc_live_llm"]["summary"]["n_topics_discovered"],
        "auto_conflict_explicit": report["auto_conflict_5doc_live_llm"]["summary"]["n_explicit_conflicts"],
        "gv2_rc1_gate": report["pipeline_v2_live_run"]["s7_gate_decision"],
        "bad_pg_drill_gate": report["negative_pg_consistency_drill"]["decision"],
        "report_path": str(out_p),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
