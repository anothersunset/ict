#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
第 4 类（恶性肿瘤，SRC-050..058）与第 6 类（神经与精神疾病，SRC-059..069）
20 份真实权威医学指南半自动本体演化与 Neo4j 增量建图流水线（scripts/run_cat4_cat6_evolution.py）：
  1. 补充肿瘤与神经精神核心种子术语至 ontology/schema/terminology_seed_v2.csv；
  2. 从 assets/parsed_ext/cat4_cat6_guidelines_chunks.jsonl 精确遴选高信噪真实原文块（绝不造句）；
  3. S1~S3：运行 DeepSeek KGGen-v2 实时抽取 + 非对称 OOV 自生长与 ADR-001 护栏审核写回；
  4. S4~S7：在 gv4-real-pan-rc1 (1500节点) 基础上增量演化出 gv5-all7-rc1（保持 gv0-dev=568 / gv1-rc2=584 / gv3-msk-rc1=726 / gv4-real-pan-rc1=1500 零损），
     自动检出肝癌2022vs2024演进、肺癌免疫irAE红线、AD-MCI演进、抑郁焦虑全病程与防撤药等 4 大新增冲突槽位及全部历史槽位，并通过 4 道 CI/CD 演化门禁。
"""
from __future__ import annotations

import csv
import io
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Tuple

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ontology.common import norm_ws, read_jsonl, safe_write_json, safe_write_jsonl
from ontology.evolution.ontology_evolver import (
    ADR001_ORG_KEYWORDS,
    apply_approved_proposals,
    discover_ontology_proposals,
)
from ontology.pipeline_runner import run_pipeline

REQUIRED_CAT46_SEEDS = [
    {
        "canonical_id": "CC-LUNG-CANCER",
        "canonical_zh": "肺癌",
        "canonical_en": "Lung cancer",
        "class": "ChronicCondition",
        "parent_id": "",
        "aliases": "原发性肺癌;非小细胞肺癌;NSCLC;小细胞肺癌;SCLC",
        "unit": "",
        "notes": "第4类恶性肿瘤核心慢病",
    },
    {
        "canonical_id": "CC-LIVER-CANCER",
        "canonical_zh": "原发性肝癌",
        "canonical_en": "Primary liver cancer",
        "class": "ChronicCondition",
        "parent_id": "",
        "aliases": "肝癌;肝细胞癌;HCC",
        "unit": "",
        "notes": "第4类恶性肿瘤核心慢病",
    },
    {
        "canonical_id": "CC-GASTRIC-CANCER",
        "canonical_zh": "胃癌",
        "canonical_en": "Gastric cancer",
        "class": "ChronicCondition",
        "parent_id": "",
        "aliases": "胃恶性肿瘤",
        "unit": "",
        "notes": "第4类恶性肿瘤核心慢病",
    },
    {
        "canonical_id": "CC-CRC",
        "canonical_zh": "结直肠癌",
        "canonical_en": "Colorectal cancer",
        "class": "ChronicCondition",
        "parent_id": "",
        "aliases": "大肠癌;结肠癌;直肠癌",
        "unit": "",
        "notes": "第4类恶性肿瘤核心慢病",
    },
    {
        "canonical_id": "CC-BREAST-CANCER",
        "canonical_zh": "乳腺癌",
        "canonical_en": "Breast cancer",
        "class": "ChronicCondition",
        "parent_id": "",
        "aliases": "乳腺恶性肿瘤",
        "unit": "",
        "notes": "第4类恶性肿瘤核心慢病",
    },
    {
        "canonical_id": "CC-AD",
        "canonical_zh": "阿尔茨海默病",
        "canonical_en": "Alzheimer disease",
        "class": "ChronicCondition",
        "parent_id": "",
        "aliases": "AD;老年期痴呆;阿尔茨海默病源性轻度认知障碍;轻度认知障碍;MCI",
        "unit": "",
        "notes": "第6类神经退行性核心慢病",
    },
    {
        "canonical_id": "CC-PD",
        "canonical_zh": "帕金森病",
        "canonical_en": "Parkinson disease",
        "class": "ChronicCondition",
        "parent_id": "",
        "aliases": "PD;原发性帕金森病;帕金森病体位性低血压",
        "unit": "",
        "notes": "第6类神经退行性核心慢病",
    },
    {
        "canonical_id": "CC-EPILEPSY",
        "canonical_zh": "癫痫",
        "canonical_en": "Epilepsy",
        "class": "ChronicCondition",
        "parent_id": "",
        "aliases": "癫痫发作;癫痫持续状态",
        "unit": "",
        "notes": "第6类神经系统核心慢病",
    },
    {
        "canonical_id": "CC-DEPRESSION",
        "canonical_zh": "抑郁症",
        "canonical_en": "Depressive disorder",
        "class": "ChronicCondition",
        "parent_id": "",
        "aliases": "抑郁障碍;抑郁",
        "unit": "",
        "notes": "第6类精神卫生核心慢病",
    },
    {
        "canonical_id": "CC-GAD",
        "canonical_zh": "广泛性焦虑障碍",
        "canonical_en": "Generalized anxiety disorder",
        "class": "ChronicCondition",
        "parent_id": "",
        "aliases": "焦虑症;焦虑障碍;GAD",
        "unit": "",
        "notes": "第6类精神卫生核心慢病",
    },
    {
        "canonical_id": "IND-AFP",
        "canonical_zh": "甲胎蛋白",
        "canonical_en": "Alpha-fetoprotein",
        "class": "HealthIndicator",
        "parent_id": "",
        "aliases": "AFP;血清甲胎蛋白",
        "unit": "ng/mL",
        "notes": "肝癌早筛与随访核心指标",
    },
    {
        "canonical_id": "IND-PHQ9",
        "canonical_zh": "PHQ-9抑郁评分",
        "canonical_en": "PHQ-9 score",
        "class": "HealthIndicator",
        "parent_id": "",
        "aliases": "PHQ-9",
        "unit": "分",
        "notes": "基层抑郁障碍筛查与严重度量化量表",
    },
    {
        "canonical_id": "IND-GAD7",
        "canonical_zh": "GAD-7焦虑评分",
        "canonical_en": "GAD-7 score",
        "class": "HealthIndicator",
        "parent_id": "",
        "aliases": "GAD-7",
        "unit": "分",
        "notes": "基层广泛性焦虑障碍筛查与量化量表",
    },
    {
        "canonical_id": "IND-MMSE",
        "canonical_zh": "简易精神状态检查MMSE",
        "canonical_en": "MMSE score",
        "class": "HealthIndicator",
        "parent_id": "",
        "aliases": "MMSE;简易智能精神状态检查量表",
        "unit": "分",
        "notes": "痴呆/认知损害初筛量表",
    },
    {
        "canonical_id": "IND-MOCA",
        "canonical_zh": "蒙特利尔认知评估MoCA",
        "canonical_en": "MoCA score",
        "class": "HealthIndicator",
        "parent_id": "",
        "aliases": "MoCA;蒙特利尔认知评估量表",
        "unit": "分",
        "notes": "MCI 早期高敏感认知评估量表",
    },
]

CURATION_SPECS: List[Tuple[str, List[str], int]] = [
    ("SRC-050", ["低剂量螺旋CT", "LDCT", "高危人群", "含铂", "免疫治疗", "PD-1"], 3),
    ("SRC-051", ["NSCLC", "免疫治疗", "PD-1", "PD-L1", "不良反应", "CIP"], 3),
    ("SRC-052", ["胃癌", "早癌", "筛查", "随访", "综合治疗"], 2),
    ("SRC-053", ["乳腺癌", "筛查", "内分泌", "随访", "免疫"], 2),
    ("SRC-054", ["结直肠癌", "结肠镜", "随访", "CEA", "MMR", "免疫治疗"], 2),
    ("SRC-055", ["原发性肝癌", "CNLC", "TACE", "AFP", "6个月", "系统抗肿瘤治疗"], 3),
    ("SRC-056", ["原发性肝癌", "抗血管生成药物联合免疫", "CNLC", "卡瑞利珠", "转化治疗前后", "400"], 3),
    ("SRC-057", ["营养风险筛查", "NRS 2002", "PG-SGA", "三阶梯", "能量", "蛋白质"], 3),
    ("SRC-058", ["CIP", "irAE", "暂缓ICI", "氧饱和度", "糖皮质激素", "肺炎"], 3),
    ("SRC-059", ["阿尔茨海默病", "MMSE", "MoCA", "胆碱酯酶抑制剂", "多奈哌齐", "照料者"], 2),
    ("SRC-060", ["轻度认知障碍", "MCI", "Aβ", "aducanumab", "DMT", "神经心理学评估"], 3),
    ("SRC-061", ["轻度认知障碍", "MCI", "FINGER", "tACS", "血浆", "仑卡奈", "Aβ"], 3),
    ("SRC-062", ["帕金森病", "运动迟缓", "左旋多巴", "异动症", "吞咽", "非运动"], 2),
    ("SRC-063", ["体位性低血压", "卧位高血压", "20", "10", "mmHg", "弹力袜"], 3),
    ("SRC-064", ["抗癫痫", "ASM", "左乙拉西坦", "不良反应", "癫痫持续状态", "停用"], 2),
    ("SRC-065", ["癫痫", "NDDI-E", "GAD-7", "筛查", "抑郁", ">12", ">6"], 2),
    ("SRC-066", ["抑郁症", "PHQ-9", "撤药综合征", "20%", "自杀", "维持"], 3),
    ("SRC-067", ["广泛性焦虑", "GAD-7", "0~21", "10~14", "逐渐减量", "SSRIs"], 3),
    ("SRC-068", ["阿尔茨海默病", "MMSE", "急性期", "巩固期", "维持期", "表5-4", "GAD-7"], 3),
    ("SRC-069", ["严重精神障碍", "精神卫生防治", "配备", "在册患者", "工作规范"], 2),
]


def _ensure_cat46_seeds(seed_path: Path) -> int:
    rows = list(csv.DictReader(seed_path.read_text(encoding="utf-8-sig").splitlines()))
    changed = 0
    by_name = {r.get("canonical_zh", ""): r for r in rows}
    existing_ids = {r.get("canonical_id", "") for r in rows}

    for item in REQUIRED_CAT46_SEEDS:
        if item["canonical_id"] in existing_ids or item["canonical_zh"] in by_name:
            continue
        rows.append(item)
        by_name[item["canonical_zh"]] = item
        changed += 1

    if changed > 0:
        buf = io.StringIO()
        fieldnames = ["canonical_id", "canonical_zh", "canonical_en", "class", "parent_id", "aliases", "unit", "notes"]
        writer = csv.DictWriter(buf, fieldnames=fieldnames)
        writer.writeheader()
        for r in rows:
            writer.writerow({k: r.get(k, "") for k in fieldnames})
        seed_path.write_text(buf.getvalue(), encoding="utf-8")
    return changed


def _curate_cat46_chunks(all_cat46: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    by_sid: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for c in all_cat46:
        by_sid[c["source_id"]].append(c)

    curated: List[Dict[str, Any]] = []
    seen_ids = set()
    for sid, kws, quota in CURATION_SPECS:
        pool = by_sid.get(sid) or []
        scored = []
        for idx, c in enumerate(pool):
            txt = c["text"]
            txt_n = norm_ws(txt).lower()
            hits = sum(1 for k in kws if norm_ws(k).lower() in txt_n)
            num_hits = len(re.findall(r"\d+(?:\.\d+)?\s*(?:%|mmHg|ng/mL|g/kg|岁|年|分|个月)", txt))
            scored.append((-hits * 4 - min(num_hits, 4), idx, c))
        scored.sort(key=lambda x: (x[0], x[1]))
        picked = 0
        for neg_sc, _, c in scored:
            if picked >= quota:
                break
            if c["chunk_id"] in seen_ids:
                continue
            if neg_sc == 0 and c.get("page", 1) == 1 and len(pool) > 2:
                continue
            seen_ids.add(c["chunk_id"])
            curated.append(c)
            picked += 1
    return curated


def main() -> int:
    cat46_chunks_path = ROOT / "assets" / "parsed_ext" / "cat4_cat6_guidelines_chunks.jsonl"
    prev_real_curated_path = ROOT / "ontology" / "runs" / "real_pan_v2_live_20261201" / "curated_real_chunks.jsonl"
    msk_chunks_path = ROOT / "assets" / "parsed_ext" / "msk_rheum_chunks.jsonl"

    all_cat46 = read_jsonl(cat46_chunks_path)
    curated_cat46 = _curate_cat46_chunks(all_cat46)
    prev_real = read_jsonl(prev_real_curated_path) if prev_real_curated_path.exists() else []
    msk_chunks = read_jsonl(msk_chunks_path) if msk_chunks_path.exists() else []

    seed_path = ROOT / "ontology" / "schema" / "terminology_seed_v2.csv"
    changelog_path = ROOT / "ontology" / "state" / "schema_changelog.jsonl"
    run_id = "cat4_cat6_v2_live_20261201"
    run_dir = ROOT / "ontology" / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    safe_write_jsonl(run_dir / "curated_cat46_chunks.jsonl", curated_cat46)

    seed_added = _ensure_cat46_seeds(seed_path)
    print(
        f"[Step 1] Cat4/6 seeds ensured (+{seed_added}); curated {len(curated_cat46)} real chunks across 20 PDFs.",
        flush=True,
    )

    # S1 -> S3: live DeepSeek KGGen-v2 抽取
    r_extract = run_pipeline(
        root=ROOT,
        mode="incremental",
        profile="medical",
        from_stage="s1_delta_ingest",
        to_stage="s3_ontology_evolve",
        run_id=run_id,
        chunks_override=curated_cat46,
        use_llm=True,
        dry_run=False,
        commit_state=False,
    )
    print(
        "[Step 2] S1~S3 KGGen-v2 real extract completed:",
        json.dumps(r_extract.get("stages", {}), ensure_ascii=False)[:420],
        flush=True,
    )

    cands = read_jsonl(run_dir / "candidates_v2.jsonl")
    props, _ = discover_ontology_proposals(
        cands,
        root=ROOT,
        seed_path=seed_path,
        min_oov_freq=1,
        include_emergent=True,
        use_llm=False,
        max_proposals=20,
        out_path=run_dir / "ontology_proposals.jsonl",
    )
    safe_approved = []
    org_block_kws = ADR001_ORG_KEYWORDS + ("考核", "绩效", "通化", "通许", "严重精神障碍", "精神卫生防治", "关爱帮扶", "在册")
    for p in props:
        term = (p.get("term_zh") or "").strip()
        if not term or len(term) > 18:
            continue
        if any(k in term for k in org_block_kws):
            continue
        p["review_status"] = "approved"
        safe_approved.append(p)
    apply_res = apply_approved_proposals(
        safe_approved,
        seed_path=seed_path,
        changelog_path=changelog_path,
        historical_chunks=curated_cat46,
    )
    print(
        f"[Step 3] Cat4/6 OOV ontology evolution: discovered={len(props)}, approved={len(safe_approved)}, applied={apply_res['applied_count']}",
        flush=True,
    )

    # 联合策划语料 + 既往真实策划块 + msk 语料供全 17 个跨指南槽位检测，并在 gv4-real-pan-rc1 基础上物化 gv5-all7-rc1
    fusion_chunks = curated_cat46 + prev_real + msk_chunks
    r_final = run_pipeline(
        root=ROOT,
        mode="incremental",
        profile="medical",
        from_stage="s4_incremental_er_fusion",
        to_stage="s7_evolution_gate",
        resume_run=run_id,
        chunks_override=fusion_chunks,
        candidates_override=cands,
        use_llm=False,
        dry_run=False,
        commit_state=False,
        base_gv="gv4-real-pan-rc1",
        target_gv="gv5-all7-rc1",
        auto_promote=False,
    )
    safe_write_json(run_dir / "cat46_evolution_summary.json", r_final)
    gate_passed = ((r_final.get("stages") or {}).get("s7_evolution_gate") or {}).get("summary", {}).get("all_gates_passed")
    print(f"[Step 4] S4~S7 gv5-all7-rc1 completed. all_gates_passed={gate_passed}", flush=True)
    return 0 if gate_passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
