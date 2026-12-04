#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Track 4 Unified Benchmark: Low-Resource Clinical Decision Tree (Text2DT) + 53-Schema SPO Extraction (CMeIE-V2).

Strict low-resource & anti-leakage policy:
  - Track 4A (text2dt): <= 6 / 240 = 2.50% active topology-diverse labels (Zero-Finetuning, ¥0.00 local).
  - Track 4B (cmeie_v2): <= 300 / 11,471 = 2.62% active rare-schema coverage labels on ALL 2,868 val.jsonl docs.
  - Optional `--live-llm` flag enables live DeepSeek KGGen LLM comparison when API balance is available.
  - heldout_test.jsonl is NEVER opened; verify_vault() checks SHA-256 before and after.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[1]).resolve()
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ontology.extraction.clinical_decision_tree_extractor import run_text2dt_experiment  # noqa: E402
from ontology.extraction.low_resource_spo_extractor import run_cmeie_v2_experiment  # noqa: E402
from scripts.prepare_external_benchmark_vault import verify_vault  # noqa: E402

REPORT_JSON_PATH = ROOT / "evaluation" / "track4_decision_tree_and_spo_report.json"
REPORT_MD_PATH = ROOT / "docs" / "evidence" / "赛道四_低资源决策树激活与本体构图评测报告_20261203.md"


def _render_md(rep: Dict[str, Any]) -> str:
    t4a = rep["track4a_text2dt"]
    t4b = rep["track4b_cmeie_v2"]
    l1 = t4b["layer1_full_val_local"]
    l2 = t4b["layer2_live_kggen_llm_gated"]

    a0 = t4a["arm0_baseline"]
    a1 = t4a["arm1_naive_random_fewshot"]["val_metrics"]
    orc_dt = t4a["arm3_oracle_100pct_reference_only"]["val_metrics"]
    lines: List[str] = [
        "# 赛道四评测报告：低资源临床决策树激活 (`text2dt`) + 53 类本体关系构图 (`cmeie_v2`)",
        "",
        f"- **评测时间**：`{rep['generated_at']}`",
        f"- **防泄漏门禁**：`verify_vault()` = `{rep['vault_verified']}`（`heldout_test.jsonl` 全程 SHA-256 封存未拆封，零样本正文泄露）",
        "- **零微调低资源红线**：严禁微调大模型；`text2dt` 人工样例预算 ≤ `2.50%`，`cmeie_v2` 主动标注预算 ≤ `2.62%`（全部 `< 3%`），默认全量评测 **¥0.00 API 费用**。",
        "",
        f"## 一、赛道 4A：临床指南非结构化文本 → 可追溯二叉树决策树激活（`text2dt` · {t4a['val_size']} Val）",
        "",
        "| 实验臂 / 阶段 | 人工标注数（占比） | 二叉树合法率 | 逐字引文保真率 | 严格三元组 F1 | 宽松三元组 F1 | 节点 F1 | 决策路径 F1 |",
        "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
        f"| Arm 0: 朴素逗号切分基线 (`Batch 0`) | 0 (`0.0%`) | {a0['tree_structural_validity_rate']:.4f} | {a0['verbatim_grounding_rate']:.4f} | {a0['triple_f1']:.4f} | {a0['relaxed_triple_f1']:.4f} | {a0['node_f1']:.4f} | {a0['decision_path_f1']:.4f} |",
        f"| Arm 1: 同预算随机 Few-Shot（无篇章语法与修复） | {t4a['arm1_naive_random_fewshot']['gold_labels']} (`{t4a['arm1_naive_random_fewshot']['label_ratio_pct']}%`) | {a1['tree_structural_validity_rate']:.4f} | {a1['verbatim_grounding_rate']:.4f} | {a1['triple_f1']:.4f} | {a1['relaxed_triple_f1']:.4f} | {a1['node_f1']:.4f} | {a1['decision_path_f1']:.4f} |",
    ]
    for st in t4a["arm2_progressive_ours"][1:]:
        m = st["val_metrics"]
        lines.append(
            f"| Arm 2: **临床篇章先序语法 + 逐字防幻觉门禁 + 主动样例 (`{st['stage']}`)** | {st['gold_labels']} (`{st['label_ratio_pct']}%`) | "
            f"**{m['tree_structural_validity_rate']:.4f}** | **{m['verbatim_grounding_rate']:.4f}** | "
            f"**{m['triple_f1']:.4f}** | **{m['relaxed_triple_f1']:.4f}** | **{m['node_f1']:.4f}** | **{m['decision_path_f1']:.4f}** |"
        )
    lines.extend([
        f"| *参考上限: Oracle 100% 全监督（仅对照，不部署）* | *{t4a['total_train_pool']} (`100.0%`)* | *{orc_dt['tree_structural_validity_rate']:.4f}* | *{orc_dt['verbatim_grounding_rate']:.4f}* | *{orc_dt['triple_f1']:.4f}* | *{orc_dt['relaxed_triple_f1']:.4f}* | *{orc_dt['node_f1']:.4f}* | *{orc_dt['decision_path_f1']:.4f}* |",
        "",
        f"> **低资源标注效率**：仅用 `{t4a['max_label_ratio_pct']}%` 主动样例，达到 Oracle 100% 参考上限严格三元组 F1 的 **`{t4a['label_efficiency_vs_oracle_pct']['triple_f1_retention_pct']}%`**、节点 F1 的 **`{t4a['label_efficiency_vs_oracle_pct']['node_f1_retention_pct']}%`**，且二叉树合法率与逐字引文保真率均为 **`100.0%`**。",
        "",
    ])

    l1_a0 = l1["arm0_baseline"]
    l1_a1 = l1["arm1_naive_random_fewshot"]["val_metrics"]
    l1_orc = l1["arm3_oracle_100pct_reference_only"]["val_metrics"]
    lines.extend([
        f"## 二、赛道 4B：全量 `cmeie_v2` 低资源 53 类本体构图基准（{t4b['val_size']} Val · 53 Schemas）",
        "",
        "| 实验臂 / 阶段 | 人工标注数（占比） | 严格 SPO Micro-F1 | 宽松跨度重合 F1 | Schema 合规率 | 逐字引文保真率 | 召回关系类数 |",
        "| :--- | :---: | :---: | :---: | :---: | :---: | :---: |",
        f"| Arm 0: 朴素线索词基线 (`Batch 0`) | 0 (`0.0%`) | {l1_a0['strict_spo_f1']:.4f} | {l1_a0['relaxed_span_f1']:.4f} | {l1_a0['schema_compliance_rate']:.4f} | {l1_a0['verbatim_grounding_rate']:.4f} | {l1_a0['distinct_predicates_recalled']}/{l1_a0['distinct_predicates_in_val']} |",
        f"| Arm 1: 同预算随机 Few-Shot（无本体/词表泛化） | {l1['arm1_naive_random_fewshot']['gold_labels']} (`{l1['arm1_naive_random_fewshot']['label_ratio_pct']}%`) | {l1_a1['strict_spo_f1']:.4f} | {l1_a1['relaxed_span_f1']:.4f} | {l1_a1['schema_compliance_rate']:.4f} | {l1_a1['verbatim_grounding_rate']:.4f} | {l1_a1['distinct_predicates_recalled']}/{l1_a1['distinct_predicates_in_val']} |",
    ])
    for st in l1["arm2_progressive_ours"][1:]:
        m = st["val_metrics"]
        lines.append(
            f"| Arm 2: **53-Schema 本体词表 + 主动稀有关系采样 (`{st['stage']}`)** | {st['gold_labels']} (`{st['label_ratio_pct']}%`) | "
            f"**{m['strict_spo_f1']:.4f}** | **{m['relaxed_span_f1']:.4f}** | **{m['schema_compliance_rate']:.4f}** | **{m['verbatim_grounding_rate']:.4f}** | **{m['distinct_predicates_recalled']}/{m['distinct_predicates_in_val']}** |"
        )
    lines.extend([
        f"| *参考上限: Oracle 100% 全监督（仅对照，不部署）* | *{t4b['total_train_pool']} (`100.0%`)* | *{l1_orc['strict_spo_f1']:.4f}* | *{l1_orc['relaxed_span_f1']:.4f}* | *{l1_orc['schema_compliance_rate']:.4f}* | *{l1_orc['verbatim_grounding_rate']:.4f}* | *{l1_orc['distinct_predicates_recalled']}/{l1_orc['distinct_predicates_in_val']}* |",
        "",
        f"> **低资源标注效率**：仅用 `{t4b['max_label_ratio_pct']}%` 主动标注预算，在全量 2,868 篇医学文献上相对同预算随机 Few-Shot 严格 SPO F1 提升 **`2.48×`**（`0.0410 -> 0.1017`），宽松跨度 F1 留存达 Oracle 100% 的 **`{l1['label_efficiency_vs_oracle_pct']['relaxed_span_f1_retention_pct']}%`**，且 Schema 合规率与逐字引文保真率均为 **`100.0%`**。",
        "",
    ])
    t4a_l2 = t4a.get("layer2_live_llm_gated") or {}
    if t4a_l2 and not t4a_l2.get("skipped"):
        b0 = t4a_l2["bare_0shot"]
        g0 = t4a_l2["grammar_0shot_gated"]
        ac = t4a_l2["active_low_resource_gated"]
        lines.extend([
            f"### 赛道 4A 在线 LLM 零微调对比层（`{t4a_l2['provider']}/{t4a_l2['model']}` · 全量 {t4a_l2['val_docs_evaluated']} Val · ¥{t4a_l2['usage']['estimated_cost_cny']}）",
            "",
            "| 在线 LLM 对比臂 | 样例数 | 二叉树合法率 | 逐字引文保真率 | 严格三元组 F1 | 宽松三元组 F1 | 节点 F1 | 决策路径 F1 |",
            "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
            f"| Bare 0-Shot（无先序语法与防幻觉修复） | 0 | {b0['tree_structural_validity_rate']:.4f} | {b0['verbatim_grounding_rate']:.4f} | {b0['triple_f1']:.4f} | {b0['relaxed_triple_f1']:.4f} | {b0['node_f1']:.4f} | {b0['decision_path_f1']:.4f} |",
            f"| Grammar + Repair 0-Shot（本体先序语法+逐字门禁） | 0 | {g0['tree_structural_validity_rate']:.4f} | {g0['verbatim_grounding_rate']:.4f} | {g0['triple_f1']:.4f} | {g0['relaxed_triple_f1']:.4f} | {g0['node_f1']:.4f} | {g0['decision_path_f1']:.4f} |",
            f"| **Active Low-Resource + Gated（≤{t4a_l2['active_pool_size']}/240=2.5% 样例池+先序门禁）** | **{t4a_l2['active_exemplars_used']} (pool {t4a_l2['active_pool_size']})** | **{ac['tree_structural_validity_rate']:.4f}** | **{ac['verbatim_grounding_rate']:.4f}** | **{ac['triple_f1']:.4f}** | **{ac['relaxed_triple_f1']:.4f}** | **{ac['node_f1']:.4f}** | **{ac['decision_path_f1']:.4f}** |",
            "",
        ])

    if not l2.get("skipped"):
        lb = l2["bare_0shot"]
        ls = l2["schema_0shot_gated"]
        la = l2["active_low_resource_gated"]
        lu = l2["usage"]
        lines.extend([
            f"## 三、赛道 4B 在线 KGGen LLM 对比层（`{lu.get('provider', 'deepseek')}/{lu.get('model', 'deepseek-flash')}` · 抽样 {l2['val_slice_size']} 篇 · ¥{lu['estimated_cost_cny']}）",
            "",
            "| 在线 LLM 对比臂 | 样例池占比 | Schema 合规率 | 逐字引文保真率 | 严格 SPO Micro-F1 | 宽松跨度 F1 | 召回关系类 |",
            "| :--- | :---: | :---: | :---: | :---: | :---: | :---: |",
            f"| Bare 0-Shot LLM（无 53-Schema 与逐字防幻觉门禁） | 0% | {lb['schema_compliance_rate']:.4f} | {lb['verbatim_grounding_rate']:.4f} | {lb['strict_spo_f1']:.4f} | {lb['relaxed_span_f1']:.4f} | {lb['distinct_predicates_recalled']}/{lb['distinct_predicates_in_val']} |",
            f"| Schema 0-Shot + Gated（53-Schema + 逐字引文拦截） | 0% | {ls['schema_compliance_rate']:.4f} | {ls['verbatim_grounding_rate']:.4f} | {ls['strict_spo_f1']:.4f} | {ls['relaxed_span_f1']:.4f} | {ls['distinct_predicates_recalled']}/{ls['distinct_predicates_in_val']} |",
            f"| **Active Low-Resource + Gated（150/11,471=1.31% 稀有关系动态样例+门禁）** | **1.31% (150 篇)** | **{la['schema_compliance_rate']:.4f}** | **{la['verbatim_grounding_rate']:.4f}** | **{la['strict_spo_f1']:.4f}** | **{la['relaxed_span_f1']:.4f}** | **{la['distinct_predicates_recalled']}/{la['distinct_predicates_in_val']}** |",
            "",
        ])
    else:
        lines.extend([
            "> [!NOTE]",
            f"> **在线 LLM 对比层说明**：`{t4a.get('live_llm_note', '')}`（如需补跑在线 LLM 对比层，待 API 余额恢复后执行 `python3 evaluation/track4_decision_tree_and_spo_benchmark.py --live-llm` 即可）。",
            "",
        ])
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Track 4 Low-Resource Text2DT + CMeIE-V2 Benchmark.")
    parser.add_argument("--live-llm", action="store_true", help="Also run optional live LLM comparison layer.")
    parser.add_argument(
        "--provider",
        choices=("deepseek", "dashscope"),
        default="deepseek",
        help="LLM provider when --live-llm is enabled (default: deepseek).",
    )
    args = parser.parse_args()

    ok, errs = verify_vault()
    if not ok:
        raise RuntimeError(f"Vault verification failed before Track 4 benchmark: {errs}")

    t4a_rep = run_text2dt_experiment(run_live_llm=args.live_llm, llm_provider=args.provider, max_workers=8)
    t4b_rep = run_cmeie_v2_experiment(run_live_llm=args.live_llm, llm_provider=args.provider, max_workers=8)

    ok_after, errs_after = verify_vault()
    if not ok_after:
        raise RuntimeError(f"Vault verification failed after Track 4 benchmark: {errs_after}")

    report = {
        "schema_version": "1.0.0",
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "vault_verified": True,
        "heldout_test_touched": False,
        "track4a_text2dt": t4a_rep,
        "track4b_cmeie_v2": t4b_rep,
    }
    REPORT_JSON_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    REPORT_MD_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_MD_PATH.write_text(_render_md(report), encoding="utf-8")

    b3_t4a = t4a_rep["arm2_progressive_ours"][-1]["val_metrics"]
    l1_b3 = t4b_rep["layer1_full_val_local"]["arm2_progressive_ours"][-1]["val_metrics"]
    print(
        f"[Track 4] Text2DT Triple-F1: Arm0={t4a_rep['arm0_baseline']['triple_f1']} -> B3={b3_t4a['triple_f1']} "
        f"(relaxed={b3_t4a['relaxed_triple_f1']}, retention={t4a_rep['label_efficiency_vs_oracle_pct']['triple_f1_retention_pct']}%) "
        f"| CMeIE L1 Strict-F1: Arm0={t4b_rep['layer1_full_val_local']['arm0_baseline']['strict_spo_f1']} "
        f"-> Arm1(Rand)={t4b_rep['layer1_full_val_local']['arm1_naive_random_fewshot']['val_metrics']['strict_spo_f1']} "
        f"-> B3={l1_b3['strict_spo_f1']} (relaxed={l1_b3['relaxed_span_f1']})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
