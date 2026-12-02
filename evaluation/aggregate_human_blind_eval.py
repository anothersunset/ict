# -*- coding: utf-8 -*-
"""
多人盲测人工基线数据汇总工具（配合 evaluation/human_blind_eval_protocol.md 使用）。

用途：
  1. 生成空白录入模板 CSV：`python3 evaluation/aggregate_human_blind_eval.py --init-template`
  2. 汇总 3-5 名盲测受试者实测记录（耗时/要点得分/溯源完整率），计算均值 ± 标准差，
     并与 business_value_clear_report.json 中对应题（BV-01/02/04/05/08）Arm-3 实测同题对比，
     输出至 evaluation/human_blind_eval_report.json（绝不伪造无人实测数据）。
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import math
import sys
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ontology.common import PROJECT_ROOT, now_iso, safe_write_json, safe_write_text

TASK_QID_MAP = {
    "H-1": "BV-01",
    "H-2": "BV-02",
    "H-3": "BV-05",
    "H-4": "BV-04",
    "H-5": "BV-08",
}

TEMPLATE_COLUMNS = [
    "participant_id",
    "background",
    "task_id",
    "elapsed_seconds",
    "keypoint_score_0_to_1",
    "citation_complete_0_or_1",
    "notes",
]


def _mean_sd(vals: List[float]) -> Dict[str, Any]:
    if not vals:
        return {"n": 0, "mean": None, "sd": None}
    n = len(vals)
    mu = sum(vals) / n
    var = sum((x - mu) ** 2 for x in vals) / max(n - 1, 1) if n > 1 else 0.0
    return {"n": n, "mean": round(mu, 3), "sd": round(math.sqrt(var), 3)}


def write_template(out_csv: Path) -> Path:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(TEMPLATE_COLUMNS)
    for pid in ("P01", "P02", "P03"):
        for hid in TASK_QID_MAP:
            writer.writerow([pid, "医学/公卫/非研发", hid, "", "", "", ""])
    safe_write_text(out_csv, buf.getvalue())
    return out_csv


def aggregate_blind_eval(input_csv: Path, clear_report_path: Path, out_json: Path) -> Dict[str, Any]:
    raw_text = input_csv.read_text(encoding="utf-8-sig")
    rows = [r for r in csv.DictReader(io.StringIO(raw_text)) if (r.get("elapsed_seconds") or "").strip()]
    if not rows:
        raise ValueError(f"输入文件 {input_csv} 中没有已填写的 elapsed_seconds 实测记录")

    clear_data = json.loads(clear_report_path.read_text(encoding="utf-8")) if clear_report_path.exists() else {}
    clear_by_qid = {
        t["qid"]: t.get("arm3_ours_activated") or {}
        for t in (clear_data.get("per_task_details") or [])
    }

    by_task: Dict[str, List[Dict[str, float]]] = {hid: [] for hid in TASK_QID_MAP}
    participants = set()
    for r in rows:
        hid = (r.get("task_id") or "").strip()
        if hid not in by_task:
            continue
        participants.add((r.get("participant_id") or "").strip())
        by_task[hid].append(
            {
                "elapsed_seconds": float(r["elapsed_seconds"]),
                "keypoint_score": float(r.get("keypoint_score_0_to_1") or 0.0),
                "citation_complete": float(r.get("citation_complete_0_or_1") or 0.0),
            }
        )

    per_task_summary: Dict[str, Any] = {}
    all_sec: List[float] = []
    all_cov: List[float] = []
    all_cite: List[float] = []
    for hid, qid in TASK_QID_MAP.items():
        items = by_task[hid]
        secs = [x["elapsed_seconds"] for x in items]
        covs = [x["keypoint_score"] for x in items]
        cites = [x["citation_complete"] for x in items]
        all_sec.extend(secs)
        all_cov.extend(covs)
        all_cite.extend(cites)

        arm3 = clear_by_qid.get(qid) or {}
        sec_stat = _mean_sd(secs)
        arm3_lat = arm3.get("latency_s")
        speedup = round(sec_stat["mean"] / arm3_lat, 2) if (sec_stat["mean"] and arm3_lat) else None
        per_task_summary[hid] = {
            "aligned_qid": qid,
            "human_elapsed_s": sec_stat,
            "human_keypoint_score": _mean_sd(covs),
            "human_citation_rate": _mean_sd(cites),
            "arm3_latency_s": arm3_lat,
            "arm3_completeness": arm3.get("completeness"),
            "arm3_alce_traceable": arm3.get("alce_citation_traceable"),
            "speedup_vs_human_mean": speedup,
        }

    overall_human_sec = _mean_sd(all_sec)
    overall_human_cov = _mean_sd(all_cov)
    overall_human_cite = _mean_sd(all_cite)

    arm3_subset = [clear_by_qid.get(qid) or {} for qid in TASK_QID_MAP.values() if clear_by_qid.get(qid)]
    arm3_avg_lat = round(sum(x.get("latency_s", 0.0) for x in arm3_subset) / max(len(arm3_subset), 1), 3)
    arm3_avg_cov = round(sum(x.get("completeness", 0.0) for x in arm3_subset) / max(len(arm3_subset), 1), 4)

    payload = {
        "benchmark": "3–5 名真实受试者盲测人工基线汇总（对齐 human_blind_eval_protocol.md）",
        "generated_at": now_iso(),
        "input_csv": str(input_csv),
        "n_participants": len([p for p in participants if p]),
        "n_observations": len(all_sec),
        "overall_human": {
            "elapsed_seconds": overall_human_sec,
            "elapsed_minutes_mean": round(overall_human_sec["mean"] / 60.0, 2) if overall_human_sec["mean"] is not None else None,
            "keypoint_score": overall_human_cov,
            "citation_complete_rate": overall_human_cite,
        },
        "overall_arm3_aligned_5tasks": {
            "avg_latency_s": arm3_avg_lat,
            "avg_completeness": arm3_avg_cov,
            "speedup_vs_human_mean": round(overall_human_sec["mean"] / arm3_avg_lat, 2) if (overall_human_sec["mean"] and arm3_avg_lat) else None,
        },
        "per_task_comparison": per_task_summary,
    }
    safe_write_json(out_json, payload)
    return payload


def main() -> int:
    parser = argparse.ArgumentParser(description="汇总 3-5 人盲测人工基线数据")
    parser.add_argument("--init-template", action="store_true", help="生成空白录入模板 CSV")
    parser.add_argument("--input", type=Path, default=PROJECT_ROOT / "evaluation" / "human_blind_eval_template.csv")
    parser.add_argument("--out", type=Path, default=PROJECT_ROOT / "evaluation" / "human_blind_eval_report.json")
    args = parser.parse_args()

    if args.init_template:
        p = write_template(args.input)
        print(f"已生成盲测录入模板：{p}")
        return 0

    res = aggregate_blind_eval(
        args.input,
        PROJECT_ROOT / "evaluation" / "business_value_clear_report.json",
        args.out,
    )
    print(f"已汇总 {res['n_participants']} 名受试者 / {res['n_observations']} 条实测记录 -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
