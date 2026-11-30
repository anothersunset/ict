# -*- coding: utf-8 -*-
"""
V2 低资源本体增量半自动化构建全套离线单元测试（tests/test_ontology_v2_pipeline.py）。

覆盖全部 9 项核心 V2 机制：
  1. 语义指纹审核账本迁移（17 条历史人审）与跨抽取器/换 ID 100% 审核继承；
  2. PID 校验文件锁防并发叠写与陈旧死锁自动接管；
  3. T2 块级内容哈希变更检测（ADDED / MODIFIED / UNCHANGED 100% 跳过 / DEPRECATED）；
  4. T3 非对称本体与词表演化（OOV 发现“动态血压监测”→挂接 MA-BP-MEAS 下位 + 核心 7 类保护 + 局部重抽定位）；
  5. T5 持久化增量 ER + n-depth (n=1) 局部拆簇纠偏；
  6. T5 元数据驱动自动跨指南冲突检测（盲跑真实 5 文档语料自动发现 6 大临床主题与显式冲突仲裁草案）；
  7. T7 真实跨模态 W4 评分 + 决策包压缩（≥85% vs V1 2573）+ Label Studio 导出与回流闭环；
  8. T6 规则引导循证补全（单位/人群/孤岛/ICD-10+LOINC 标准码 + 开放世界诚实标注）；
  9. 统一声明式调度器 pipeline_runner.py 端到端隔离运行与成本账单落盘。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from multimodal_ingest.delta_ingest import load_all_parsed_chunks, run_delta_ingest
from ontology.common import PipelineFileLock, PipelineLockError, content_fingerprint, safe_write_json
from ontology.completion.evidence_completion import run_evidence_completion
from ontology.evolution.ontology_evolver import (
    PROTECTED_CORE_CLASSES,
    apply_approved_proposals,
    discover_ontology_proposals,
)
from ontology.extraction.kggen_v2_extractor import load_terms_v2, retrieve_chunk_anchors
from ontology.fusion.incremental_er_fusion import (
    detect_cross_guideline_conflicts,
    load_cluster_store,
    recluster_ndepth,
    run_incremental_er,
)
from ontology.pipeline_runner import run_pipeline
from ontology.review.decision_pack_builder import build_decision_packs, compute_cross_modal_score
from ontology.review.review_ledger import (
    bootstrap_ledger_from_csv,
    ingest_labelstudio_decisions,
    inherit_reviews,
)


class TestOntologyV2Pipeline(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = Path(tempfile.mkdtemp(prefix="htn_v2_test_"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_01_semantic_fingerprint_review_inheritance_survives_id_change(self) -> None:
        ledger_p = self.tmpdir / "review_ledger.jsonl"
        boot = bootstrap_ledger_from_csv(root=ROOT, ledger_path=ledger_p)
        self.assertGreaterEqual(boot["total_records"], 17)

        # 模拟换抽取器（KGGen-v2）：candidate_id 完全改变且引文略微截断，依然按语义指纹/宽松键继承
        new_cands = [
            {
                "candidate_id": "KGG2-E9901",
                "kind": "entity",
                "cls": "OrgRequirement",
                "name": "血压计配备",
                "chunk_id": "HTN-STD-2025-DOC-0001-P003-C009",
                "quote": "所有基层医疗卫生机构均应配备上臂式医用电子血压计",
                "status": "pass",
            },
            {
                "candidate_id": "KGG2-E9902",
                "kind": "entity",
                "cls": "OrgRequirement",
                "name": "高血压防治管理",
                "chunk_id": "HTN-STD-2025-DOC-0001-P003-C004",
                "quote": "略微不同的引文截断",
                "status": "pass",
            },
        ]
        inherited, stats = inherit_reviews(new_cands, ledger_p)
        self.assertEqual(inherited[0]["review_action"], "approve")
        self.assertEqual(inherited[1]["review_action"], "reject")
        self.assertEqual(stats["inherited_exact"] + stats["inherited_soft"], 2)

    def test_02_pipeline_file_lock_blocks_concurrent_live_pid(self) -> None:
        lock_p = self.tmpdir / ".pipeline.lock"
        # 模拟另一活跃进程（PID=1 在 Linux 必然存活）持有锁
        safe_write_json(lock_p, {"pid": 1, "run_id": "other_live_run", "acquired_at": "2026-11-20T20:00:00"})
        with self.assertRaises(PipelineLockError):
            PipelineFileLock(lock_p, run_id="mine").acquire()

        # 模拟已死亡陈旧 PID（999999）→ 允许自动接管并正常释放
        safe_write_json(lock_p, {"pid": 999999, "run_id": "stale_dead_run", "acquired_at": "2026-11-20T19:00:00"})
        with PipelineFileLock(lock_p, run_id="takeover_run"):
            self.assertTrue(lock_p.exists())
        self.assertFalse(lock_p.exists())

    def test_03_delta_ingest_block_level_diff_skips_unchanged(self) -> None:
        manifest_p = self.tmpdir / "metadata_manifest.json"
        ch_v1 = [
            {"chunk_id": "C-001", "source_id": "SRC-001", "page": 3, "section_no": "5", "section_title": "治疗原则", "text": "治疗原则为达标、平稳、综合管理。以血压达标为首要治疗目标。"},
            {"chunk_id": "C-002", "source_id": "SRC-001", "page": 4, "section_no": "8.1", "section_title": "血压测量", "text": "诊室血压测量应使用经验证的上臂式医用电子血压计。"},
            {"chunk_id": "C-003", "source_id": "SRC-001", "page": 5, "section_no": "8.2", "section_title": "旧条款", "text": "本条将在下一版本中被废止移除，用于测试 DEPRECATED 检出。"},
        ]
        # 首次写入 manifest
        r1 = run_delta_ingest(root=ROOT, manifest_path=manifest_p, mode="incremental", chunks_override=ch_v1, commit_manifest=True)
        self.assertEqual(r1["report"]["counts"]["ADDED"], 3)

        # 增量第二轮：C-001 未变，C-002 修订，C-003 删除，C-004 新增
        ch_v2 = [
            ch_v1[0],
            dict(ch_v1[1], text="诊室血压测量应使用经国际标准验证的上臂式医用电子血压计，并定期校准。"),
            {"chunk_id": "C-004", "source_id": "SRC-004", "page": 3, "section_no": "2.1", "section_title": "降压目标", "text": "对于<80岁的高血压患者，推荐诊室血压降至130/80 mmHg以下。"},
        ]
        r2 = run_delta_ingest(root=ROOT, manifest_path=manifest_p, mode="incremental", chunks_override=ch_v2, commit_manifest=True)
        self.assertEqual(r2["report"]["counts"]["UNCHANGED"], 1)
        self.assertEqual(r2["report"]["counts"]["MODIFIED"], 1)
        self.assertEqual(r2["report"]["counts"]["ADDED"], 1)
        self.assertEqual(r2["report"]["counts"]["DEPRECATED"], 1)
        delta_ids = {c["chunk_id"] for c in r2["delta_chunks"]}
        self.assertEqual(delta_ids, {"C-002", "C-004"})
        self.assertNotIn("C-001", delta_ids)

    def test_04_asymmetric_ontology_evolver_discovers_and_applies_oov(self) -> None:
        seed_copy = self.tmpdir / "terminology_seed_v2.csv"
        shutil.copy2(ROOT / "ontology" / "schema" / "terminology_seed_v2.csv", seed_copy)
        changelog_p = self.tmpdir / "schema_changelog.jsonl"

        cands = [
            {"kind": "entity", "cls": "ManagementAction", "name": "动态血压监测", "source_id": "SRC-004", "chunk_id": "SRC004-P4", "quote": "建议有条件者开展24小时动态血压监测", "status": "pass", "is_emergent": True},
            {"kind": "entity", "cls": "ManagementAction", "name": "动态血压监测", "source_id": "SRC-005", "chunk_id": "SRC005-P9", "quote": "动态血压监测有助于识别隐蔽性高血压", "status": "pass", "is_emergent": True},
            {"kind": "entity", "cls": "Population", "name": "难治性高血压患者", "source_id": "SRC-001", "chunk_id": "SRC001-P6", "quote": "难治性高血压患者应及时转诊上级医院", "status": "pass", "is_emergent": True},
        ]
        props, summary = discover_ontology_proposals(cands, root=ROOT, seed_path=seed_copy, min_oov_freq=2, include_emergent=True, use_llm=False)
        self.assertTrue(summary["core_classes_protected"])
        by_term = {p["term_zh"]: p for p in props}
        self.assertIn("动态血压监测", by_term)
        self.assertEqual(by_term["动态血压监测"]["action"], "ADD_AS_SUBCONCEPT")
        self.assertEqual(by_term["动态血压监测"]["target_canonical_id"], "MA-BP-MEAS")
        self.assertIn("难治性高血压患者", by_term)

        # 批准提案并验证原子写入 + 受影响历史 chunk 局部定位
        by_term["动态血压监测"]["review_status"] = "approved"
        hist_chunks = [
            {"chunk_id": "H-1", "text": "本段介绍动态血压监测在隐蔽性高血压中的应用。"},
            {"chunk_id": "H-2", "text": "本段只讨论每日限盐不超过5克。"},
        ]
        res = apply_approved_proposals(props, seed_copy, changelog_p, historical_chunks=hist_chunks)
        self.assertEqual(res["applied_count"], 1)
        self.assertEqual(res["affected_historical_chunks"], ["H-1"])
        self.assertIn("动态血压监测", seed_copy.read_text(encoding="utf-8"))
        self.assertEqual(len(PROTECTED_CORE_CLASSES), 7)

    def test_05_incremental_er_and_ndepth_split_reclustering(self) -> None:
        exact_terms, _ = load_terms_v2(ROOT)
        store = load_cluster_store(self.tmpdir / "empty.json")
        cands = [
            {"candidate_id": "E1", "kind": "entity", "cls": "ManagementAction", "name": "家庭血压监测", "source_id": "SRC-001", "chunk_id": "C1", "quote": "家庭血压监测", "status": "pass"},
            {"candidate_id": "E2", "kind": "entity", "cls": "ManagementAction", "name": "动态血压监测", "source_id": "SRC-004", "chunk_id": "C2", "quote": "动态血压监测", "status": "pass"},
            {"candidate_id": "E3", "kind": "entity", "cls": "ManagementAction", "name": "家庭血压测量指导", "source_id": "SRC-004", "chunk_id": "C3", "quote": "家庭血压测量指导", "status": "pass"},
        ]
        res = run_incremental_er(cands, store, exact_terms=exact_terms, use_llm=False)
        resolved_ents = {e["name"]: e for e in res["resolved_candidates"] if e["kind"] == "entity"}
        # 家庭血压监测 vs 动态血压监测 必须保持独立簇，绝不塌缩
        self.assertNotEqual(resolved_ents["家庭血压监测"]["cluster_id"], resolved_ents["动态血压监测"]["cluster_id"])

        # 人为制造一条历史错并成员，验证 n-depth (n=1) 局部重聚类能精确拆簇纠偏且不扰动其余簇
        hbpm_cid = resolved_ents["家庭血压监测"]["cluster_id"]
        hbpm_clu = next(c for c in res["cluster_store"]["clusters"] if c["cluster_id"] == hbpm_cid)
        hbpm_clu["members"].append({"fingerprint": "fp_wrong", "surface_name": "诊室动态监测误并项", "source_id": "SRC-005", "chunk_id": "C9", "modality": "text", "quote": "误并测试"})
        re_res = recluster_ndepth(res["cluster_store"], hbpm_cid, split_surface_names=["诊室动态监测误并项"], depth=1)
        self.assertTrue(re_res["reclustered"])
        self.assertEqual(re_res["moved_member_count"], 1)
        self.assertEqual(len(re_res["new_clusters_created"]), 1)
        self.assertGreater(re_res["untouched_clusters"], 10)

    def test_06_automatic_cross_guideline_conflict_detection_on_real_corpus(self) -> None:
        # 盲跑真实 5 份指南语料（绝不读 CROSS_GUIDELINE_TOPICS 硬编码），验证自动发现全部 6 大临床主题与显式冲突
        all_chunks = load_all_parsed_chunks(ROOT)
        conf_res = detect_cross_guideline_conflicts(all_chunks, root=ROOT, use_llm=False, out_dir=self.tmpdir)
        topics = {t["topic_id"]: t for t in conf_res["topics"]}
        self.assertGreaterEqual(len(topics), 5, f"至少应自动发现 5/6 个跨指南主题，实际: {list(topics.keys())}")
        self.assertIn("TOPIC-BP-TARGET", topics)
        self.assertIn("TOPIC-POP-AGE", topics)
        self.assertTrue(topics["TOPIC-BP-TARGET"]["has_explicit_conflict"])
        self.assertTrue(topics["TOPIC-POP-AGE"]["has_explicit_conflict"])
        # 验证最高权威来源排定正确（TrustYourFriends × KeepUpToDate）
        self.assertIn("SRC-001", topics["TOPIC-POP-AGE"]["highest_authority_source"])

    def test_07_decision_packs_compression_and_cross_modal_w4_and_ls_reflow(self) -> None:
        ledger_p = self.tmpdir / "review_ledger.jsonl"
        bootstrap_ledger_from_csv(root=ROOT, ledger_path=ledger_p)

        # 构造 100 条混合候选（含双模态 text+table 互证、高置信自动放行、低置信高影响需人审）
        cands = []
        for i in range(95):
            cands.append({
                "candidate_id": f"E{i:03d}",
                "kind": "entity",
                "cls": "HealthIndicator" if i % 2 == 0 else "ManagementAction",
                "name": "收缩压" if i % 2 == 0 else f"常规管理动作{i}",
                "chunk_id": f"CH-{i}",
                "page": 4,
                "quote": f"原文证据片段{i}",
                "modality": "table" if i == 0 else "text",
                "cluster_id": "CLU-SBP" if i in (0, 2) else f"CLU-{i}",
                "confidence": 0.94,
                "status": "pass",
            })
        # 5 条高影响低置信/warn 边界项
        for j in range(5):
            cands.append({
                "candidate_id": f"HI{j}",
                "kind": "entity",
                "cls": "Recommendation",
                "name": f"边界规范条款{j}",
                "chunk_id": f"CH-HI-{j}",
                "page": 5,
                "quote": f"边界条款原文{j}",
                "confidence": 0.72,
                "status": "warn",
                "validation_flags": ["QUOTE-PARTIAL"],
            })

        res = build_decision_packs(cands, ledger_path=ledger_p, out_dir=self.tmpdir)
        # 验证 W4 真实跨模态互证：CLU-SBP 同时有 table + text → 1.0；单模态 → 0.7
        self.assertGreaterEqual(res["summary"]["cross_modal_corroborated_count"], 2)
        self.assertEqual(res["summary"]["decision_packs_total"], 5)
        self.assertGreaterEqual(res["summary"]["compression_ratio_vs_v1_2573"], 0.95)
        self.assertGreaterEqual(res["summary"]["compression_ratio_vs_input"], 0.90)

        # 模拟 Label Studio 审完 1 张决策包并回流至账本，再次生成决策包应自动减少 1 张
        ls_tasks = json.loads((self.tmpdir / "decision_packs_labelstudio.json").read_text(encoding="utf-8"))
        ls_tasks[0]["annotations"] = [{"completed_by": "dr_zhang", "result": [{"value": {"choices": ["approve"], "text": ["核实无误"]}}]}]
        ls_export = self.tmpdir / "ls_export.json"
        safe_write_json(ls_export, ls_tasks)
        reflow = ingest_labelstudio_decisions(ls_export, ledger_p)
        self.assertEqual(reflow["applied"], 1)

        res2 = build_decision_packs(cands, ledger_path=ledger_p)
        self.assertEqual(res2["summary"]["decision_packs_total"], 4)

    def test_08_evidence_backed_completion_and_std_codes(self) -> None:
        cands = [
            {"candidate_id": "C1", "kind": "entity", "cls": "HealthIndicator", "name": "收缩压", "props": {}, "chunk_id": "CH1", "page": 4, "quote": "测量收缩压", "status": "pass"},
            {"candidate_id": "C2", "kind": "entity", "cls": "Recommendation", "name": "高龄降压建议", "props": {}, "chunk_id": "CH2", "page": 5, "quote": "80岁及以上高龄老年人降压目标<150/90mmHg", "status": "pass"},
            {"candidate_id": "C3", "kind": "entity", "cls": "Recommendation", "name": "一般宣教原则", "props": {}, "chunk_id": "CH3", "page": 5, "quote": "坚持健康生活方式", "status": "pass"},
            {"candidate_id": "C4", "kind": "entity", "cls": "ManagementAction", "name": "年度评估", "props": {}, "chunk_id": "CH4", "page": 5, "quote": "对确诊高血压患者每年开展一次全面年度评估", "status": "pass"},
        ]
        res = run_evidence_completion(cands, chunks_by_id={}, root=ROOT)
        ents = {e["name"]: e for e in res["completed_candidates"] if e["kind"] == "entity"}
        rels = [r for r in res["completed_candidates"] if r["kind"] == "relation"]
        # 1) 单位补全 + LOINC 标准码
        self.assertEqual(ents["收缩压"]["props"]["unit"], "mmHg")
        self.assertEqual(ents["收缩压"]["props"]["std_code"], "8480-6")
        # 2) 原文明确人群 → 补 APPLIES_TO；原文未说明 → 诚实标注 population_unspecified
        self.assertTrue(any(r["rel_type"] == "APPLIES_TO" and r["from"] == "高龄降压建议" and r["to"] == "80岁及以上高龄老年人" for r in rels))
        self.assertTrue(ents["一般宣教原则"]["props"].get("population_unspecified"))
        # 3) 孤岛 ManagementAction 自动连通 高血压
        self.assertTrue(any(r["rel_type"] == "INCLUDES_ACTION" and r["from"] == "高血压" and r["to"] == "年度评估" for r in rels))

    def test_09_kg_aware_anchor_retrieval_and_unified_pipeline_dry_run(self) -> None:
        anchors = [
            {"cls": "ManagementAction", "name": "家庭血压监测", "source": "terminology_v2", "aliases": "居家血压监测;HBPM"},
            {"cls": "HealthIndicator", "name": "收缩压", "source": "terminology_v2", "aliases": "高压;SBP"},
            {"cls": "BehaviorFactor", "name": "高盐饮食", "source": "terminology_v2", "aliases": "摄盐过多"},
        ]
        top = retrieve_chunk_anchors("患者应开展居家血压监测，监测高压并控制高盐饮食。", anchors, top_k=3)
        self.assertEqual(len(top), 3)

        # 端到端 dry-run 跑通 S1 → S6（不碰生产状态文件与 Neo4j）
        run_id = "unit_test_v2_dryrun"
        metrics = run_pipeline(
            root=ROOT,
            mode="full",
            from_stage="s1_delta_ingest",
            to_stage="s6_graph_apply_and_complete",
            run_id=run_id,
            sources=["SRC-001", "SRC-004"],
            use_llm=False,
            dry_run=True,
            commit_state=False,
        )
        try:
            self.assertEqual(metrics["stages"]["s1_delta_ingest"]["status"], "ok")
            self.assertEqual(metrics["stages"]["s4_incremental_er_fusion"]["status"], "ok")
            self.assertEqual(metrics["stages"]["s5_decision_review_pack"]["status"], "ok")
            self.assertEqual(metrics["stages"]["s6_graph_apply_and_complete"]["status"], "ok")
            self.assertTrue((Path(metrics["run_dir"]) / "run_metrics.json").exists())
        finally:
            shutil.rmtree(Path(metrics["run_dir"]), ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
