#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
骨骼与风湿免疫疾病（第 5 类慢性病）半自动本体演化与 Neo4j 增量建图执行脚本
（scripts/run_msk_ontology_evolution.py）。

完整复现并验证项目核心论文架构在【跨病种扩展】上的可扩展性：
  1. S1~S3：运行 KGGen-v2 实时抽取 msk_rheum_chunks.jsonl → OOV 非对称本体自生长提案；
  2. 人工/门控审核并原子写入 ontology/schema/terminology_seed_v2.csv + schema_changelog.jsonl；
  3. S4~S7：增量实体消歧 ER + 元数据驱动双时序冲突自动发现（SLOT-VITD-CALCIUM & SLOT-BMD-SCREEN-AGE）
     + T6 多病种孤岛消解 + ICD-10/LOINC 标准码充实 + Neo4j 增量版本 gv3-msk-rc1 物化 + 4 道 CI 演化门禁。

工程约定：
  - 全部写盘通过 Path.write_text / ontology.common.safe_write_*，零裸 open(..., 'w')；
  - 绝不修改受保护版本 gv0-dev (568节点) 与 gv1-rc2 (584节点)，主指针保持 gv1-rc2。
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ontology.common import read_jsonl, safe_write_json, sha256_text
from ontology.evolution.ontology_evolver import (
    ADR001_ORG_KEYWORDS,
    apply_approved_proposals,
    discover_ontology_proposals,
)
from ontology.pipeline_runner import run_pipeline

REQUIRED_MSK_SEEDS = [
    {
        "canonical_id": "CC-OSTEOPOROSIS",
        "canonical_zh": "骨质疏松症",
        "canonical_en": "Osteoporosis",
        "class": "ChronicCondition",
        "parent_id": "",
        "aliases": "原发性骨质疏松症;重度骨质疏松症;骨松",
        "unit": "",
        "notes": "骨骼慢病扩展主题",
    },
    {
        "canonical_id": "CC-OSTEOARTHRITIS",
        "canonical_zh": "骨关节炎",
        "canonical_en": "Osteoarthritis",
        "class": "ChronicCondition",
        "parent_id": "",
        "aliases": "膝骨关节炎;OA;退行性骨关节病",
        "unit": "",
        "notes": "骨骼慢病扩展主题",
    },
    {
        "canonical_id": "CC-RA",
        "canonical_zh": "类风湿关节炎",
        "canonical_en": "Rheumatoid arthritis",
        "class": "ChronicCondition",
        "parent_id": "",
        "aliases": "RA;类风湿性关节炎",
        "unit": "",
        "notes": "风湿免疫慢病扩展主题",
    },
    {
        "canonical_id": "CC-AS",
        "canonical_zh": "强直性脊柱炎",
        "canonical_en": "Ankylosing spondylitis",
        "class": "ChronicCondition",
        "parent_id": "",
        "aliases": "AS;脊柱关节炎",
        "unit": "",
        "notes": "风湿免疫慢病扩展主题",
    },
    {
        "canonical_id": "IND-BMD-T",
        "canonical_zh": "骨密度T值",
        "canonical_en": "BMD T-score",
        "class": "HealthIndicator",
        "parent_id": "",
        "aliases": "T值;DXA骨密度T值;腰椎骨密度T值;股骨颈T值",
        "unit": "SD",
        "notes": "WHO 骨质疏松金标准指标",
    },
    {
        "canonical_id": "IND-VITD-25OH",
        "canonical_zh": "25-羟维生素D",
        "canonical_en": "25-hydroxyvitamin D",
        "class": "HealthIndicator",
        "parent_id": "",
        "aliases": "血清25-羟维生素D;25(OH)D;25-(OH)D;维生素D",
        "unit": "ng/mL",
        "notes": "骨代谢维生素D指标(标准ng/mL)",
    },
    {
        "canonical_id": "IND-CA",
        "canonical_zh": "血钙",
        "canonical_en": "Serum calcium",
        "class": "HealthIndicator",
        "parent_id": "",
        "aliases": "血清钙",
        "unit": "mmol/L",
        "notes": "高钙血症与补钙监测指标",
    },
    {
        "canonical_id": "IND-RF",
        "canonical_zh": "类风湿因子",
        "canonical_en": "Rheumatoid factor",
        "class": "HealthIndicator",
        "parent_id": "",
        "aliases": "RF",
        "unit": "IU/mL",
        "notes": "RA 自身抗体指标",
    },
    {
        "canonical_id": "IND-ANTI-CCP",
        "canonical_zh": "抗环瓜氨酸肽抗体",
        "canonical_en": "Anti-CCP antibody",
        "class": "HealthIndicator",
        "parent_id": "",
        "aliases": "Anti-CCP;抗CCP抗体",
        "unit": "U/mL",
        "notes": "RA 高特异性自身抗体指标",
    },
    {
        "canonical_id": "IND-ESR",
        "canonical_zh": "红细胞沉降率",
        "canonical_en": "ESR",
        "class": "HealthIndicator",
        "parent_id": "",
        "aliases": "血沉;ESR",
        "unit": "mm/h",
        "notes": "炎症活动度指标",
    },
    {
        "canonical_id": "IND-CRP",
        "canonical_zh": "C反应蛋白",
        "canonical_en": "CRP",
        "class": "HealthIndicator",
        "parent_id": "",
        "aliases": "CRP",
        "unit": "mg/L",
        "notes": "炎症活动度指标",
    },
]


def _ensure_required_msk_seeds(seed_path: Path) -> int:
    rows = list(csv.DictReader(seed_path.read_text(encoding="utf-8-sig").splitlines()))
    existing_ids = {r.get("canonical_id", "") for r in rows}
    existing_names = {(r.get("class", ""), r.get("canonical_zh", "")) for r in rows}
    added = 0
    for item in REQUIRED_MSK_SEEDS:
        if item["canonical_id"] in existing_ids or (item["class"], item["canonical_zh"]) in existing_names:
            continue
        rows.append(item)
        added += 1
    if added > 0:
        import io
        buf = io.StringIO()
        fieldnames = ["canonical_id", "canonical_zh", "canonical_en", "class", "parent_id", "aliases", "unit", "notes"]
        writer = csv.DictWriter(buf, fieldnames=fieldnames)
        writer.writeheader()
        for r in rows:
            writer.writerow({k: r.get(k, "") for k in fieldnames})
        seed_path.write_text(buf.getvalue(), encoding="utf-8")
    return added


def main() -> int:
    chunks_path = ROOT / "assets" / "parsed_ext" / "msk_rheum_chunks.jsonl"
    chunks = read_jsonl(chunks_path)
    seed_path = ROOT / "ontology" / "schema" / "terminology_seed_v2.csv"
    changelog_path = ROOT / "ontology" / "state" / "schema_changelog.jsonl"
    run_id = "msk_v2_live_20261201"
    run_dir = ROOT / "ontology" / "runs" / run_id

    seed_added = _ensure_required_msk_seeds(seed_path)
    print(f"[Step 1] MSK core seeds ensured (+{seed_added}), loaded {len(chunks)} MSK chunks.", flush=True)

    # S1 -> S3: live LLM KGGen-v2 抽取与初始本体提案发现
    r_extract = run_pipeline(
        root=ROOT,
        mode="incremental",
        profile="medical",
        from_stage="s1_delta_ingest",
        to_stage="s3_ontology_evolve",
        run_id=run_id,
        chunks_override=chunks,
        use_llm=True,
        dry_run=False,
        commit_state=False,
    )
    print("[Step 2] S1~S3 KGGen-v2 live extract completed:", json.dumps(r_extract.get("stages", {}), ensure_ascii=False)[:400], flush=True)

    cands = read_jsonl(run_dir / "candidates_v2.jsonl")
    # S3 强化：以 min_oov_freq=1 发现领域涌现 OOV 新词（如 OSTA指数、DAS28评分、HLA-B27、脆性骨折等）并经门控写入词表
    props, prop_sum = discover_ontology_proposals(
        cands,
        root=ROOT,
        seed_path=seed_path,
        min_oov_freq=1,
        include_emergent=True,
        use_llm=False,
        max_proposals=15,
        out_path=run_dir / "ontology_proposals.jsonl",
    )
    safe_approved = []
    for p in props:
        term = (p.get("term_zh") or "").strip()
        if not term or len(term) > 18:
            continue
        # 严格 ADR-001 护栏：禁止任何含机构配置词的术语或无效片段进入自动批准
        if any(k in term for k in ADR001_ORG_KEYWORDS):
            continue
        p["review_status"] = "approved"
        safe_approved.append(p)
    apply_res = apply_approved_proposals(
        safe_approved,
        seed_path=seed_path,
        changelog_path=changelog_path,
        historical_chunks=chunks,
    )
    print(f"[Step 3] Semi-auto ontology evolution: discovered={len(props)}, approved={len(safe_approved)}, applied={apply_res['applied_count']}", flush=True)

    # S4 -> S7: 续跑 ER 融合、自动冲突检测、决策包、T6 多病种补全与 Neo4j gv3-msk-rc1 物化 + CI 门禁
    r_final = run_pipeline(
        root=ROOT,
        mode="incremental",
        profile="medical",
        from_stage="s4_incremental_er_fusion",
        to_stage="s7_evolution_gate",
        resume_run=run_id,
        chunks_override=chunks,
        candidates_override=cands,
        use_llm=False,
        dry_run=False,
        commit_state=False,
        target_gv="gv3-msk-rc1",
        auto_promote=False,
    )
    safe_write_json(run_dir / "msk_evolution_summary.json", r_final)
    gate_passed = ((r_final.get("stages") or {}).get("s7_evolution_gate") or {}).get("summary", {}).get("all_gates_passed")
    print(f"[Step 4] S4~S7 gv3-msk-rc1 completed. all_gates_passed={gate_passed}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
