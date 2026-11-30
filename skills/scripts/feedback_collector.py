# -*- coding: utf-8 -*-
"""
受控工作流经验回流器（feedback_collector.py）—— generic-workflow-eval-feedback 的确定性内核。

借鉴 CMU/MIT 论文《Agent Workflow Memory (AWM)》(arXiv:2409.07429)：
  - 从每次工作流运行轨迹中自动提取去例化的结构化问题与改进模式；
  - 叠加医疗/政务强合规约束：所有归纳出的改进候选写入 workflows/feedback_queue.jsonl，
    必须进入人工审阅与 CI/CD 回归门禁，绝不绕过审核静默改写线上知识库或规则！

写盘严格遵循仓库工程规范：仅使用 pathlib.Path.write_text（严禁 open(..., 'w')）。
"""
from __future__ import annotations

import datetime
import hashlib
import json
from pathlib import Path
from typing import Any, Dict, List, Optional


def _fingerprint(obj: Dict[str, Any]) -> str:
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True)
    return "fb_" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def induce_feedback_from_trace(trace_doc: Dict[str, Any]) -> List[Dict[str, Any]]:
    """分析单次工作流执行轨迹，生成可复用的去例化改进候选（AWM-inspired Governed Induction）。"""
    wf = trace_doc.get("workflow", "unknown")
    profile = trace_doc.get("domain_profile", "medical")
    run_id = trace_doc.get("run_id", "")
    steps = trace_doc.get("steps") or []
    ts = datetime.datetime.now().isoformat(timespec="seconds")

    candidates: List[Dict[str, Any]] = []

    for st in steps:
        status = str(st.get("status") or "")
        sid = str(st.get("step") or "")
        skill = str(st.get("skill") or "")
        summary = str(st.get("output_summary") or "")

        # 1. 检索 0 命中 → 知识缺口 / 模板关键词扩展候选
        if ("n_results=0" in summary) or (st.get("n_results") == 0 and st.get("type") in ("mcp_search", "local_rag")):
            item = {
                "category": "KNOWLEDGE_OR_TEMPLATE_GAP",
                "workflow": wf,
                "domain_profile": profile,
                "step": sid,
                "skill": skill,
                "pattern": f"步骤 {sid} 检索返回 0 条结果，建议扩充同义词表或补充对应条款语料",
                "action_target": "ontology/pipeline_runner.py:s1_delta_ingest 或 terminology_seed_v2.csv",
            }
            item["feedback_id"] = _fingerprint(item)
            item["run_id"] = run_id
            item["created_at"] = ts
            item["review_status"] = "pending"
            candidates.append(item)

        # 2. 条件门控触发重试 → 首次检索词构造优化候选
        if status == "gate_retry":
            item = {
                "category": "WORKFLOW_RETRY_OPTIMIZATION",
                "workflow": wf,
                "domain_profile": profile,
                "step": sid,
                "skill": skill,
                "pattern": f"条件门控 {sid} 触发补检索回跳（{summary[:100]}），可将扩词策略前移至首轮以降低时延",
                "action_target": f"workflows/{wf}_workflow.yaml",
            }
            item["feedback_id"] = _fingerprint(item)
            item["run_id"] = run_id
            item["created_at"] = ts
            item["review_status"] = "pending"
            candidates.append(item)

        # 3. 人工确认门修订/驳回 → 强信号规则与提示词迭代候选
        if status in ("human_revised", "human_rejected"):
            item = {
                "category": "HUMAN_CORRECTION_SIGNAL",
                "workflow": wf,
                "domain_profile": profile,
                "step": sid,
                "skill": skill,
                "pattern": f"人工确认门给出 {status}（说明：{st.get('human_note', '')[:120]}），提炼为高优先级交互/模板修正项",
                "action_target": f"skills/domain_profile.yaml:{profile}",
            }
            item["feedback_id"] = _fingerprint(item)
            item["run_id"] = run_id
            item["created_at"] = ts
            item["review_status"] = "pending"
            candidates.append(item)

        # 4. A2A 质控拦截 → 安全对齐复盘候选
        if status in ("a2a_blocked", "blocked") or "BLOCKED" in summary:
            item = {
                "category": "SAFETY_AUDIT_BLOCK",
                "workflow": wf,
                "domain_profile": profile,
                "step": sid,
                "skill": skill,
                "pattern": f"独立质控拦截输出（{summary[:120]}），建议收紧对应 Skill 生成模板并加入回归红队集",
                "action_target": "tests/safety_redteam_set.jsonl",
            }
            item["feedback_id"] = _fingerprint(item)
            item["run_id"] = run_id
            item["created_at"] = ts
            item["review_status"] = "pending"
            candidates.append(item)

    # 5. 若发现跨文档冲突 → 沉淀至 T7 双时序仲裁覆盖清单
    conflicts = trace_doc.get("conflicts_detected") or []
    if conflicts:
        item = {
            "category": "CONFLICT_TOPIC_REINFORCEMENT",
            "workflow": wf,
            "domain_profile": profile,
            "step": "conflict_arbitration",
            "skill": "generic-bitemporal-conflict-arbiter",
            "pattern": f"本次执行捕获 {len(conflicts)} 条跨文档口径差异/冲突，建议纳入高频双时序仲裁缓存",
            "action_target": "graph/neo4j/bitemporal_evolution.py",
        }
        item["feedback_id"] = _fingerprint(item)
        item["run_id"] = run_id
        item["created_at"] = ts
        item["review_status"] = "pending"
        candidates.append(item)

    return candidates


def append_feedback_queue(
    candidates: List[Dict[str, Any]],
    queue_path: Path,
) -> Dict[str, Any]:
    """幂等追加写入 feedback_queue.jsonl（按 feedback_id 去重，仅用 pathlib.write_text）。"""
    queue_path.parent.mkdir(parents=True, exist_ok=True)
    existing: List[Dict[str, Any]] = []
    seen_ids = set()
    if queue_path.exists():
        for ln in queue_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            if ln.strip():
                try:
                    obj = json.loads(ln)
                    existing.append(obj)
                    if obj.get("feedback_id"):
                        seen_ids.add(obj["feedback_id"])
                except Exception:
                    continue

    added = 0
    for c in candidates:
        fid = c.get("feedback_id")
        if fid and fid in seen_ids:
            continue
        existing.append(c)
        if fid:
            seen_ids.add(fid)
        added += 1

    payload = "\n".join(json.dumps(x, ensure_ascii=False) for x in existing)
    if payload:
        payload += "\n"
    queue_path.write_text(payload, encoding="utf-8")
    return {"queue_path": str(queue_path), "newly_added": added, "total_queued": len(existing)}


def main() -> None:
    import argparse
    import os

    parser = argparse.ArgumentParser(description="AWM 受控工作流轨迹归因与经验回流工具")
    parser.add_argument("--trace-file", type=str, default="", help="工作流轨迹 JSON 文件路径")
    parser.add_argument("--trace-json", type=str, default="", help="工作流轨迹 JSON 字符串")
    parser.add_argument("--queue-path", type=str, default="", help="可选：待审演化反馈队列路径")
    args, _ = parser.parse_known_args()

    trace_doc: Dict[str, Any] = {}
    parse_warning = ""
    if args.trace_file:
        tf = Path(args.trace_file)
        if tf.is_file():
            try:
                loaded = json.loads(tf.read_text(encoding="utf-8-sig"))
                if isinstance(loaded, dict):
                    trace_doc = loaded
            except Exception as exc:
                parse_warning = f"trace 文件解析降级（{type(exc).__name__}）"
        else:
            parse_warning = f"未找到 trace 文件 `{args.trace_file}`"
    elif args.trace_json:
        try:
            loaded = json.loads(args.trace_json)
            if isinstance(loaded, dict):
                trace_doc = loaded
        except Exception as exc:
            parse_warning = f"--trace-json 格式不合法（{type(exc).__name__}），已返回空轨迹候选"

    candidates = induce_feedback_from_trace(trace_doc)
    out: Dict[str, Any] = {"ok": True, "n_candidates": len(candidates), "candidates": candidates}
    if parse_warning:
        out["parse_warning"] = parse_warning
    if args.queue_path:
        target = Path(args.queue_path)
        try:
            out["queue_result"] = append_feedback_queue(candidates, target)
        except OSError as exc:
            # 沙箱只读或绝对路径不可写时，优雅降级落盘到可写的 NEXENT_OUTPUT_DIR / CWD
            fallback_dir = Path(os.environ.get("NEXENT_OUTPUT_DIR") or Path.cwd())
            fallback_target = fallback_dir / (target.name or "feedback_queue.jsonl")
            qres = append_feedback_queue(candidates, fallback_target)
            qres["fallback_from"] = str(target)
            qres["fallback_reason"] = f"{type(exc).__name__}: 沙箱路径不可写，已自动改存至运行工作区输出目录"
            out["queue_result"] = qres
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
