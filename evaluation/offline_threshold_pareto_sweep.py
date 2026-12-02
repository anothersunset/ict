# -*- coding: utf-8 -*-
"""
离线阈值敏感性与质量-时延帕累托扫描脚本（0 API 成本）。

严格遵循诚实数据口径，拆分为两张独立日志重放表：
  1. 表 1（10 题本体槽位门控 2D 网格重放）：基于 evaluation/os_crag_benchmark_results.json 的
     exp2_per_question（唯一含逐题 max_chunk_score 与 slot_coverage 的真跑日志），离线扫描
     th_hit_chunk_score ∈ [0.50, 0.90] × slot_coverage_th ∈ [0.50, 1.00]；
  2. 表 2（40 题 Adaptive-RAG 路由器细粒度阈值扫描）：基于 adaptive_scheduler/label_synthesizer.py
     的 40 题真实 E0/E2/E3 得分矩阵，离线扫描 tau_e3 ∈ [0.10, 0.90]（步长 0.05）。
"""
from __future__ import annotations

import datetime
import json
import sys
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from adaptive_scheduler.label_synthesizer import (  # noqa: E402
    load_e0e2e3_40q_scores,
    run_cv_and_ood_study,
)


def _mark_pareto_front(points: List[Dict[str, Any]], score_key: str, latency_key: str) -> None:
    """标记在 (最大化 score_key, 最小化 latency_key) 目标下的帕累托非支配前沿点。"""
    for i, pi in enumerate(points):
        dominated = False
        for j, pj in enumerate(points):
            if i == j:
                continue
            if pj[score_key] >= pi[score_key] and pj[latency_key] <= pi[latency_key]:
                if pj[score_key] > pi[score_key] or pj[latency_key] < pi[latency_key]:
                    dominated = True
                    break
        pi["pareto_optimal"] = not dominated


def run_slot_gate_10q_sweep(os_report_path: Path) -> Dict[str, Any]:
    raw = json.loads(os_report_path.read_text(encoding="utf-8"))
    items = raw.get("exp2_per_question") or []

    parsed_rows = []
    for it in items:
        a1 = it.get("arm1_pure_l2") or {}
        a3 = it.get("arm3_os_memrag") or it.get("arm3_os_memrag_cold") or {}
        gate = next((s for s in (a3.get("trace") or []) if s.get("step") == "ontology_slot_gate"), {})
        pf = str(a3.get("page_fault_state") or "")
        parsed_rows.append({
            "tid": it.get("tid"),
            "expect_l3": bool(it.get("expect_l3_cold", False)),
            "blocked": pf == "BLOCKED_PRE_FLIGHT",
            "max_chunk_score": gate.get("max_chunk_score"),
            "slot_coverage": gate.get("slot_coverage"),
            "a1_cov": float(a1.get("coverage") or 0.0),
            "a1_lat": float(a1.get("latency_s") or 0.0),
            "a3_cov": float(a3.get("coverage") or 0.0),
            "a3_lat": float(a3.get("latency_s") or 0.0),
        })

    th_scores = [0.50, 0.60, 0.65, 0.70, 0.80, 0.90]
    slot_ths = [0.50, 0.65, 0.75, 0.85, 1.00]
    grid: List[Dict[str, Any]] = []

    for th_cs in th_scores:
        for th_sc in slot_ths:
            covs, lats = [], []
            l3_cnt = 0
            route_ok = 0
            for r in parsed_rows:
                if r["blocked"]:
                    trig = False
                    cov = r["a3_cov"]
                    lat = r["a3_lat"]
                else:
                    mcs = float(r["max_chunk_score"] if r["max_chunk_score"] is not None else 0.0)
                    scv = float(r["slot_coverage"] if r["slot_coverage"] is not None else 0.0)
                    trig = (mcs < th_cs) or (scv < th_sc)
                    cov = r["a3_cov"] if trig else r["a1_cov"]
                    lat = r["a3_lat"] if trig else r["a1_lat"]
                if trig:
                    l3_cnt += 1
                if trig == r["expect_l3"]:
                    route_ok += 1
                covs.append(cov)
                lats.append(lat)

            n = max(len(parsed_rows), 1)
            grid.append({
                "th_hit_chunk_score": th_cs,
                "slot_coverage_th": th_sc,
                "avg_coverage": round(sum(covs) / n, 4),
                "avg_latency_s": round(sum(lats) / n, 2),
                "l3_trigger_rate": round(l3_cnt / n, 3),
                "route_accuracy": round(route_ok / n, 3),
            })

    _mark_pareto_front(grid, "avg_coverage", "avg_latency_s")
    pareto_points = [g for g in grid if g["pareto_optimal"]]
    return {
        "name": "Table 1: Ontology Slot Gate 2D Threshold Sensitivity (10q Log Replay)",
        "sample_size": len(parsed_rows),
        "source_file": "evaluation/os_crag_benchmark_results.json#exp2_per_question",
        "data_provenance": "offline_replay_from_measured_logs",
        "grid_size": len(grid),
        "pareto_frontier": pareto_points,
        "grid": grid,
    }


def run_adaptive_rag_40q_sweep(root: Path = ROOT) -> Dict[str, Any]:
    dataset = load_e0e2e3_40q_scores(root)
    taus = [round(0.10 + 0.05 * i, 2) for i in range(17)]
    rows: List[Dict[str, Any]] = []
    for tau in taus:
        res_q = run_cv_and_ood_study(dataset, include_page_prior=False, threshold=tau)
        cv = res_q["in_domain_5fold_cv"]
        ood = res_q["ood_leave_one_doc_family_out"]
        hyb = res_q["hybrid_static_plus_runtime_gate_projection"]
        rows.append({
            "tau_e3": tau,
            "cv_avg_score": cv["avg_score"],
            "cv_avg_latency_s": cv["avg_latency_s"],
            "cv_e3_trigger_rate": cv["e3_trigger_rate"],
            "cv_e3_recall": cv["e3_recall"],
            "cv_route_accuracy": cv["route_accuracy"],
            "ood_avg_score": ood["avg_score"],
            "ood_avg_latency_s": ood["avg_latency_s"],
            "ood_e3_trigger_rate": ood["e3_trigger_rate"],
            "ood_e3_recall": ood["e3_recall"],
            "ood_route_accuracy": ood["route_accuracy"],
            "hybrid_ood_avg_score": hyb["avg_score"],
            "hybrid_ood_avg_latency_s": hyb["avg_latency_s"],
        })

    _mark_pareto_front(rows, "cv_avg_score", "cv_avg_latency_s")
    pareto_points = [r for r in rows if r["pareto_optimal"]]
    return {
        "name": "Table 2: Adaptive-RAG tau_e3 Fine-Grained Sweep (40q Real E0/E2/E3 Matrix)",
        "sample_size": len(dataset),
        "source_file": "experiment_ingest/platform_eval/评估结果汇总_E0E2E3.xlsx",
        "data_provenance": "offline_replay_from_measured_logs",
        "grid_size": len(rows),
        "pareto_frontier": pareto_points,
        "grid": rows,
    }


def main() -> int:
    t1 = run_slot_gate_10q_sweep(ROOT / "evaluation" / "os_crag_benchmark_results.json")
    t2 = run_adaptive_rag_40q_sweep(ROOT)
    report = {
        "benchmark": "OS-MemRAG 阈值敏感性与质量-时延帕累托离线扫描（0 API 成本）",
        "generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "api_calls": 0,
        "slot_gate_10q_2d_grid": t1,
        "adaptive_rag_40q_tau_grid": t2,
    }
    out_p = ROOT / "evaluation" / "threshold_pareto_sweep_report.json"
    out_p.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "status": "OK",
        "api_calls": 0,
        "table1_samples": t1["sample_size"],
        "table1_pareto_count": len(t1["pareto_frontier"]),
        "table2_samples": t2["sample_size"],
        "table2_pareto_count": len(t2["pareto_frontier"]),
        "out": str(out_p),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
