#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
26 份真实权威慢性病指南半自动本体演化与 Neo4j 增量建图流水线（scripts/run_real_pan_chronic_evolution.py）：
  1. 从 assets/parsed_ext/real_chronic_guidelines_chunks.jsonl 精确遴选覆盖 5 大慢病集群 + 机构公卫规范
     （含 5 份 VLM 真实转写件 SRC-024/034/045/048/049）的高信噪真实原文块（绝不造句）；
  2. 补充多病种核心术语与别名至 ontology/schema/terminology_seed_v2.csv；
  3. S1~S3：运行 DeepSeek KGGen-v2 实时抽取 + 非对称 OOV 新术语发现与 ADR-001 护栏审核写回词表；
  4. S4~S7：从 gv3-msk-rc1 增量演化出 gv4-real-pan-rc1（保留 gv0-dev=568 / gv1-rc2=584 / gv3-msk-rc1=726），
     自动检出 7 大跨指南冲突与演进槽位（COPD ABCD->ABE、AS 纽约->ASAS-MRI、血脂 1.4/1.8/2.6、
     糖尿病 HbA1c 分层、CKD 蛋白逆转、骨松 VitD 与筛查年龄）并通过全部 4 道 CI/CD 演化门禁。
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

REQUIRED_PAN_SEEDS = [
    {
        "canonical_id": "CC-T2DM",
        "canonical_zh": "2型糖尿病",
        "canonical_en": "Type 2 diabetes mellitus",
        "class": "ChronicCondition",
        "parent_id": "",
        "aliases": "糖尿病;T2DM;2 型糖尿病",
        "unit": "",
        "notes": "内分泌代谢核心慢病",
    },
    {
        "canonical_id": "CC-DYSLIPIDEMIA",
        "canonical_zh": "血脂异常",
        "canonical_en": "Dyslipidemia",
        "class": "ChronicCondition",
        "parent_id": "",
        "aliases": "高脂血症;ASCVD;高胆固醇血症;高甘油三酯血症",
        "unit": "",
        "notes": "内分泌与心血管代谢核心慢病",
    },
    {
        "canonical_id": "CC-COPD",
        "canonical_zh": "慢性阻塞性肺疾病",
        "canonical_en": "Chronic obstructive pulmonary disease",
        "class": "ChronicCondition",
        "parent_id": "",
        "aliases": "慢阻肺;COPD",
        "unit": "",
        "notes": "慢性呼吸核心慢病",
    },
    {
        "canonical_id": "CC-ASTHMA",
        "canonical_zh": "支气管哮喘",
        "canonical_en": "Asthma",
        "class": "ChronicCondition",
        "parent_id": "",
        "aliases": "哮喘;重度哮喘",
        "unit": "",
        "notes": "慢性呼吸核心慢病",
    },
    {
        "canonical_id": "CC-MAFLD",
        "canonical_zh": "代谢相关脂肪性肝病",
        "canonical_en": "MAFLD / MASLD",
        "class": "ChronicCondition",
        "parent_id": "",
        "aliases": "脂肪肝;MAFLD;非酒精性脂肪性肝病;NAFLD",
        "unit": "",
        "notes": "消化代谢慢病",
    },
    {
        "canonical_id": "CC-GOUT",
        "canonical_zh": "高尿酸血症与痛风",
        "canonical_en": "Hyperuricemia and gout",
        "class": "ChronicCondition",
        "parent_id": "",
        "aliases": "高尿酸血症;痛风",
        "unit": "",
        "notes": "代谢与风湿交叉慢病",
    },
    {
        "canonical_id": "IND-HBA1C",
        "canonical_zh": "糖化血红蛋白",
        "canonical_en": "HbA1c",
        "class": "HealthIndicator",
        "parent_id": "",
        "aliases": "HbA1c;糖化",
        "unit": "%",
        "notes": "糖尿病长期血糖控制金标准指标",
    },
    {
        "canonical_id": "IND-LDLC",
        "canonical_zh": "低密度脂蛋白胆固醇",
        "canonical_en": "LDL-C",
        "class": "HealthIndicator",
        "parent_id": "",
        "aliases": "LDL-C;低密度脂蛋白",
        "unit": "mmol/L",
        "notes": "ASCVD 降脂首要靶标指标",
    },
    {
        "canonical_id": "IND-FEV1-FVC",
        "canonical_zh": "FEV1/FVC比值",
        "canonical_en": "FEV1/FVC ratio",
        "class": "HealthIndicator",
        "parent_id": "",
        "aliases": "FEV1/FVC;第一秒用力呼气容积/用力肺活量;一秒率",
        "unit": "%",
        "notes": "慢阻肺持续气流受限核心诊断指标",
    },
    {
        "canonical_id": "IND-EGFR",
        "canonical_zh": "估算肾小球滤过率",
        "canonical_en": "eGFR",
        "class": "HealthIndicator",
        "parent_id": "",
        "aliases": "eGFR;肾小球滤过率",
        "unit": "mL/(min·1.73m²)",
        "notes": "CKD 分期与肾损禁忌核心指标",
    },
    {
        "canonical_id": "IND-UACR",
        "canonical_zh": "尿白蛋白肌酐比值",
        "canonical_en": "UACR",
        "class": "HealthIndicator",
        "parent_id": "",
        "aliases": "UACR;尿白蛋白/肌酐比值;尿微量白蛋白",
        "unit": "mg/g",
        "notes": "CKD 早期损伤筛查双指标之一",
    },
]

# 按文档与高信噪主题词严格从真实 PDF 解析块挑选代表句，零造句
CURATION_SPECS: List[Tuple[str, List[str], int]] = [
    ("SRC-024", ["20ng/mL", "50nmol/L", "30ng/mL", "65岁", "70岁", "DXA", "T值", "双膦酸", "地舒单抗"], 3),
    ("SRC-025", ["30", "75", "维生素D", "OSTA", "50岁", "65岁", "跌倒", "骨质疏松"], 2),
    ("SRC-029", ["骨密度", "OSTA", "50", "钙", "维生素D", "社区"], 2),
    ("SRC-026", ["类风湿关节炎", "DAS28", "甲氨蝶呤", "每周", "抗CCP"], 2),
    ("SRC-027", ["骨关节炎", "阶梯", "运动", "体重", "非甾体"], 2),
    ("SRC-028", ["强直性脊柱炎", "纽约", "骶髂关节", "X线", "HLA-B27", "竹节"], 2),
    ("SRC-043", ["强直性脊柱炎", "半冠状", "低剂量", "ASAS", "MRI", "ASDAS", "司库奇尤"], 3),
    ("SRC-030", ["高尿酸", "痛风", "嘌呤", "饮水", "酒精", "食养"], 2),
    ("SRC-031", ["健康骨骼", "骨质疏松", "日照", "运动", "高危"], 1),
    ("SRC-032", ["HbA1c", "糖化血红蛋白", "7.0%", "8.0%", "老年", "低血糖"], 2),
    ("SRC-044", ["7.0%", "糖化血红蛋白", "16.7", "3.9", "转诊", "随访", "基层糖尿病"], 2),
    ("SRC-035", ["糖尿病", "食养", "全谷物", "膳食纤维", "主食"], 2),
    ("SRC-033", ["1.4mmol/L", "1.8mmol/L", "2.6mmol/L", "LDL-C", "超高危", "极高危", "一级预防"], 3),
    ("SRC-034", ["LDL-C", "1.4", "1.8", "2.6", "ASCVD", "极高危", "高危", "参考标准"], 3),
    ("SRC-036", ["高脂血症", "食养", "饱和脂肪", "胆固醇", "膳食"], 1),
    ("SRC-037", ["A组", "B组", "E组", "综合评估", "急性加重风险", "FEV1/FVC", "0.7"], 3),
    ("SRC-038", ["ABCD", "FEV1/FVC", "CAT", "C组", "D组", "综合评估", "慢阻肺"], 2),
    ("SRC-039", ["D组", "B组", "A组", "CAT>20", "LAMA", "慢性阻塞性肺疾病", "0.7"], 3),
    ("SRC-040", ["支气管哮喘", "吸入糖皮质激素", "ICS", "峰流速", "控制"], 2),
    ("SRC-046", ["UACR", "尿白蛋白", "eGFR", "筛查", "每年", "CKD"], 2),
    ("SRC-047", ["低蛋白饮食", "蛋白质摄入量", "0.6", "0.8", "1.0", "1.2", "CKD"], 2),
    ("SRC-041", ["慢性肾脏病", "限钾", "优质蛋白", "食盐", "食养原则"], 2),
    ("SRC-045", ["脂肪肝", "MAFLD", "FIB-4", "代谢", "减重", "肝纤维化"], 2),
    ("SRC-042", ["高血压患者健康管理", "糖尿病患者健康管理", "血压计", "随访", "年度健康检查"], 2),
    ("SRC-048", ["通化县", "随访", "绩效考核", "慢性病", "基本公共卫生"], 2),
    ("SRC-049", ["通许县", "绩效评价", "基本公共卫生", "考核"], 1),
]


def _ensure_pan_seeds(seed_path: Path) -> int:
    rows = list(csv.DictReader(seed_path.read_text(encoding="utf-8-sig").splitlines()))
    changed = 0
    by_name = {r.get("canonical_zh", ""): r for r in rows}
    existing_ids = {r.get("canonical_id", "") for r in rows}

    # 为先前 OOV 自动批准的“慢性肾脏病”补齐规范别名以便跨指南挂接
    if "慢性肾脏病" in by_name and not (by_name["慢性肾脏病"].get("aliases") or "").strip():
        by_name["慢性肾脏病"]["aliases"] = "CKD;慢性肾病;非透析CKD;肾功能不全"
        changed += 1

    for item in REQUIRED_PAN_SEEDS:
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


def _curate_real_chunks(all_real: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    by_sid: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for c in all_real:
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
            num_hits = len(re.findall(r"\d+(?:\.\d+)?\s*(?:%|mmol/L|ng/mL|nmol/L|g/kg|岁|年)", txt))
            scored.append((-hits * 4 - min(num_hits, 4), idx, c))
        scored.sort(key=lambda x: (x[0], x[1]))
        picked = 0
        for neg_sc, _, c in scored:
            if picked >= quota:
                break
            if c["chunk_id"] in seen_ids:
                continue
            # 封面首块如果没有关键词信号则跳过，优先正文中带事实数据的块
            if neg_sc == 0 and c.get("page", 1) == 1 and len(pool) > 2:
                continue
            seen_ids.add(c["chunk_id"])
            curated.append(c)
            picked += 1
    return curated


def main() -> int:
    real_chunks_path = ROOT / "assets" / "parsed_ext" / "real_chronic_guidelines_chunks.jsonl"
    msk_chunks_path = ROOT / "assets" / "parsed_ext" / "msk_rheum_chunks.jsonl"
    all_real = read_jsonl(real_chunks_path)
    msk_chunks = read_jsonl(msk_chunks_path)
    curated_real = _curate_real_chunks(all_real)

    seed_path = ROOT / "ontology" / "schema" / "terminology_seed_v2.csv"
    changelog_path = ROOT / "ontology" / "state" / "schema_changelog.jsonl"
    run_id = "real_pan_v2_live_20261201"
    run_dir = ROOT / "ontology" / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    safe_write_jsonl(run_dir / "curated_real_chunks.jsonl", curated_real)

    seed_added = _ensure_pan_seeds(seed_path)
    print(
        f"[Step 1] Pan-chronic seeds ensured (+{seed_added}); curated {len(curated_real)} real chunks across 26 PDFs.",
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
        chunks_override=curated_real,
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
    for p in props:
        term = (p.get("term_zh") or "").strip()
        if not term or len(term) > 18:
            continue
        if any(k in term for k in ADR001_ORG_KEYWORDS + ("考核", "绩效", "通化", "通许")):
            continue
        p["review_status"] = "approved"
        safe_approved.append(p)
    apply_res = apply_approved_proposals(
        safe_approved,
        seed_path=seed_path,
        changelog_path=changelog_path,
        historical_chunks=curated_real,
    )
    print(
        f"[Step 3] Real OOV ontology evolution: discovered={len(props)}, approved={len(safe_approved)}, applied={apply_res['applied_count']}",
        flush=True,
    )

    # 合并真实策划语料 + msk 语料供跨指南槽位检测，并在 gv3-msk-rc1 基础上物化 gv4-real-pan-rc1
    fusion_chunks = curated_real + msk_chunks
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
        base_gv="gv3-msk-rc1",
        target_gv="gv4-real-pan-rc1",
        auto_promote=False,
    )
    safe_write_json(run_dir / "real_evolution_summary.json", r_final)
    gate_passed = ((r_final.get("stages") or {}).get("s7_evolution_gate") or {}).get("summary", {}).get("all_gates_passed")
    print(f"[Step 4] S4~S7 gv4-real-pan-rc1 completed. all_gates_passed={gate_passed}", flush=True)
    return 0 if gate_passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
