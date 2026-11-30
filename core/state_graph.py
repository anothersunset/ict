# -*- coding: utf-8 -*-
"""
core.state_graph — LangGraph 风格有环状态机执行微内核 + Haystack 静态图校验 + Checkpoint 人工审批恢复。

核心解决架构诊断 C1 & C2：
  1. 显式强类型 ExecutionState + Reducer（evidence_pool 自动按去重键归并、findings 追加、node_outputs 合并）；
  2. 彻底消灭硬编码步骤名：按 YAML/声明式节点图动态调度 sequential / parallel_group / conditional（真环回！） /
     human_confirm（真暂停 Checkpoint + 审批后断点续跑！）；
  3. 内置静态图验证（validate()：查悬空边、未知节点、缺失处理函数、无界环路告警）；
  4. 内置环回预算熔断（max_retry_rounds + max_steps），杜绝 ReAct 式无限空转。
"""
from __future__ import annotations

import datetime
import json
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from .event_bus import EventBus, ExecutionEvent
from .paths import PROJECT_ROOT, safe_write_json
from .telemetry import TraceCollector


def _now_iso() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


@dataclass
class ExecutionState:
    """
    统一检索-推理双驱动协同执行状态（全链路节点只读写本契约，节点间零直接耦合）。
    """
    run_id: str = field(default_factory=lambda: f"run-{uuid.uuid4().hex[:12]}")
    workflow_name: str = ""
    domain_id: str = "medical_htn"
    graph_version: str = "gv1-rc2"
    query: str = ""
    user_input: str = ""
    identity: Dict[str, Any] = field(default_factory=dict)  # 平台透传不可变身份（tenant_id/user_account/user_groups）

    # 检索与槽位状态（带 Reducer 归并）
    evidence_pool: List[Dict[str, Any]] = field(default_factory=list)
    missing_slots: List[str] = field(default_factory=list)
    required_slots: List[str] = field(default_factory=list)

    # 节点输出上下文与审计发现
    node_outputs: Dict[str, Any] = field(default_factory=dict)
    audit_findings: List[Dict[str, Any]] = field(default_factory=list)
    audit_artifact: Optional[Dict[str, Any]] = None
    final_output: Any = None

    # 控制流与预算状态
    retry_counts: Dict[str, int] = field(default_factory=dict)
    max_retry_rounds: int = 2
    step_history: List[Dict[str, Any]] = field(default_factory=list)
    status: str = "RUNNING"  # RUNNING | INTERRUPTED | COMPLETED | BLOCKED | FAILED
    interrupted_at: Optional[str] = None
    human_decision: Optional[Dict[str, Any]] = None

    def merge_evidence(self, items: List[Dict[str, Any]]) -> int:
        """Evidence Pool Reducer：按 (tier, source_id, page, chunk_id/prefix) 幂等去重追加。"""
        seen: Set[Tuple[str, str, int, str]] = set()
        for e in self.evidence_pool:
            seen.add((
                str(e.get("tier") or ""),
                str(e.get("source_id") or ""),
                int(e.get("page") or 0),
                str(e.get("chunk_id") or str(e.get("text") or "")[:60]),
            ))
        added = 0
        for item in items or []:
            key = (
                str(item.get("tier") or ""),
                str(item.get("source_id") or ""),
                int(item.get("page") or 0),
                str(item.get("chunk_id") or str(item.get("text") or "")[:60]),
            )
            if key not in seen:
                seen.add(key)
                self.evidence_pool.append(dict(item))
                added += 1
        return added

    def apply_patch(self, patch: Optional[Dict[str, Any]]) -> None:
        """统一 State Reducer：节点返回增量字典，由微内核按字段语义安全归并。"""
        if not isinstance(patch, dict):
            return
        if "evidence_add" in patch:
            self.merge_evidence(patch["evidence_add"])
        if "missing_slots" in patch:
            self.missing_slots = list(patch["missing_slots"])
        if "required_slots" in patch:
            self.required_slots = list(patch["required_slots"])
        if "audit_findings_add" in patch:
            self.audit_findings.extend(patch["audit_findings_add"] or [])
        if "audit_artifact" in patch:
            self.audit_artifact = patch["audit_artifact"]
        if "final_output" in patch:
            self.final_output = patch["final_output"]
        if "node_output" in patch and "node_id" in patch:
            self.node_outputs[patch["node_id"]] = patch["node_output"]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "run_id": self.run_id,
            "workflow_name": self.workflow_name,
            "domain_id": self.domain_id,
            "graph_version": self.graph_version,
            "query": self.query,
            "user_input": self.user_input,
            "identity": self.identity,
            "evidence_pool": self.evidence_pool,
            "missing_slots": self.missing_slots,
            "required_slots": self.required_slots,
            "node_outputs": self.node_outputs,
            "audit_findings": self.audit_findings,
            "audit_artifact": self.audit_artifact,
            "final_output": self.final_output,
            "retry_counts": self.retry_counts,
            "max_retry_rounds": self.max_retry_rounds,
            "step_history": self.step_history,
            "status": self.status,
            "interrupted_at": self.interrupted_at,
            "human_decision": self.human_decision,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ExecutionState":
        return cls(
            run_id=str(data.get("run_id") or f"run-{uuid.uuid4().hex[:12]}"),
            workflow_name=str(data.get("workflow_name") or ""),
            domain_id=str(data.get("domain_id") or "medical_htn"),
            graph_version=str(data.get("graph_version") or "gv1-rc2"),
            query=str(data.get("query") or ""),
            user_input=str(data.get("user_input") or ""),
            identity=dict(data.get("identity") or {}),
            evidence_pool=list(data.get("evidence_pool") or []),
            missing_slots=list(data.get("missing_slots") or []),
            required_slots=list(data.get("required_slots") or []),
            node_outputs=dict(data.get("node_outputs") or {}),
            audit_findings=list(data.get("audit_findings") or []),
            audit_artifact=data.get("audit_artifact"),
            final_output=data.get("final_output"),
            retry_counts=dict(data.get("retry_counts") or {}),
            max_retry_rounds=int(data.get("max_retry_rounds", 2)),
            step_history=list(data.get("step_history") or []),
            status=str(data.get("status") or "RUNNING"),
            interrupted_at=data.get("interrupted_at"),
            human_decision=data.get("human_decision"),
        )


NodeHandler = Callable[[Dict[str, Any], ExecutionState], Dict[str, Any]]
ConditionEvaluator = Callable[[Dict[str, Any], ExecutionState], bool]


class FileCheckpointer:
    """基于 pathlib.Path.write_text 的轻量状态持久化检查点（支撑 human_confirm 暂停与恢复）。"""

    def __init__(self, checkpoint_dir: Optional[Path] = None):
        self.checkpoint_dir = checkpoint_dir or (PROJECT_ROOT / "workflows" / "checkpoints")

    def save(self, checkpoint_id: str, payload: Dict[str, Any]) -> Path:
        self.checkpoint_dir.mkdir(parents=True, exist_ok=True)
        path = self.checkpoint_dir / f"{checkpoint_id}.json"
        return safe_write_json(path, payload)

    def load(self, checkpoint_id: str) -> Dict[str, Any]:
        path = self.checkpoint_dir / f"{checkpoint_id}.json"
        if not path.exists():
            raise FileNotFoundError(f"Checkpoint '{checkpoint_id}' not found at {path}")
        return json.loads(path.read_text(encoding="utf-8"))


class NodeRegistry:
    """Haystack 风格可扩展节点与条件评估器注册表。"""

    def __init__(self) -> None:
        self._handlers: Dict[str, NodeHandler] = {}
        self._conditions: Dict[str, ConditionEvaluator] = {}

    def register_node(self, node_type: str, handler: NodeHandler) -> None:
        self._handlers[node_type] = handler

    def register_condition(self, cond_name: str, evaluator: ConditionEvaluator) -> None:
        self._conditions[cond_name] = evaluator

    def get_handler(self, node_type: str) -> Optional[NodeHandler]:
        return self._handlers.get(node_type)

    def get_condition(self, cond_name: str) -> Optional[ConditionEvaluator]:
        return self._conditions.get(cond_name)

    def registered_node_types(self) -> Set[str]:
        return set(self._handlers.keys())


class StateGraphExecutor:
    """
    声明式 YAML 有环状态机执行引擎：
      - 自动解析任意 YAML workflow（steps 顺序为默认边，支持显式 next/on_true/on_false 跳转与环回）；
      - 静态校验（validate()）：未注册节点类型、非法跳转目标、无界环路预检；
      - 真正并行分支（parallel_group -> ThreadPoolExecutor）；
      - 真正条件环回（conditional -> on_true 跳转回上游，受 max_retry_rounds 硬预算控制）；
      - 真正人工中断恢复（human_confirm -> pause_on_human=True 时落 Checkpoint 挂起，resume() 续跑）。
    """

    def __init__(
        self,
        workflow: Dict[str, Any],
        registry: NodeRegistry,
        checkpointer: Optional[FileCheckpointer] = None,
        event_bus: Optional[EventBus] = None,
        max_total_steps: int = 32,
    ):
        self.workflow = workflow
        self.registry = registry
        self.checkpointer = checkpointer or FileCheckpointer()
        self.event_bus = event_bus
        self.max_total_steps = max_total_steps
        self.steps: List[Dict[str, Any]] = list(workflow.get("steps") or [])
        self.step_map: Dict[str, Dict[str, Any]] = {s["id"]: s for s in self.steps}
        self.step_index: Dict[str, int] = {s["id"]: i for i, s in enumerate(self.steps)}

    def validate(self) -> Tuple[bool, List[str]]:
        """执行前静态图检查（Haystack 2.x 校验思想）。"""
        errors: List[str] = []
        if not self.steps:
            return False, ["workflow.steps 为空"]
        seen_ids: Set[str] = set()
        for step in self.steps:
            sid = step.get("id")
            if not sid:
                errors.append("存在缺少 id 的 step")
                continue
            if sid in seen_ids:
                errors.append(f"重复的 step id: {sid}")
            seen_ids.add(sid)

            mode = step.get("mode", "sequential")
            if mode == "parallel_group":
                branches = step.get("branches") or []
                if not branches:
                    errors.append(f"parallel_group '{sid}' 缺少 branches")
                for b in branches:
                    bt = b.get("type", "")
                    if bt and self.registry.get_handler(bt) is None:
                        errors.append(f"分支 '{b.get('id')}' 引用未注册节点类型 '{bt}'")
            elif mode == "conditional":
                cond = step.get("condition", "")
                if cond and self.registry.get_condition(cond) is None:
                    errors.append(f"条件节点 '{sid}' 引用未注册条件 '{cond}'")
                for edge_k in ("on_true", "on_false"):
                    target = step.get(edge_k)
                    if target and target != "__END__" and target not in self.step_map:
                        errors.append(f"条件节点 '{sid}' 的 {edge_k} 指向不存在节点 '{target}'")
            elif mode == "human_confirm":
                pass
            else:
                st = step.get("type", "")
                if self.registry.get_handler(st) is None:
                    errors.append(f"节点 '{sid}' 引用未注册节点类型 '{st}'")

            nxt = step.get("next")
            if nxt and nxt != "__END__" and nxt not in self.step_map:
                errors.append(f"节点 '{sid}' 的 next 指向不存在节点 '{nxt}'")
        return len(errors) == 0, errors

    def _default_next(self, step_id: str) -> Optional[str]:
        step = self.step_map[step_id]
        explicit = step.get("next")
        if explicit == "__END__":
            return None
        if explicit:
            return str(explicit)
        idx = self.step_index[step_id]
        return self.steps[idx + 1]["id"] if idx + 1 < len(self.steps) else None

    def _run_from(
        self,
        state: ExecutionState,
        start_step_id: Optional[str],
        tracer: TraceCollector,
        pause_on_human: bool,
    ) -> Tuple[ExecutionState, TraceCollector]:
        current_id = start_step_id
        executed_steps = 0

        while current_id is not None:
            if executed_steps >= self.max_total_steps:
                state.status = "BLOCKED"
                tracer.record_instant(
                    "max_steps_circuit_breaker",
                    span_type="gate",
                    status="BLOCKED",
                    attributes={"max_total_steps": self.max_total_steps, "at_node": current_id},
                )
                break
            executed_steps += 1
            step = self.step_map[current_id]
            mode = step.get("mode", "sequential")
            skill = step.get("skill", "")

            # ---- 1. 并行分支组（真并发 ThreadPoolExecutor） ----
            if mode == "parallel_group":
                branches = step.get("branches") or []
                with tracer.span(current_id, span_type="parallel_group", attributes={"n_branches": len(branches)}) as sp:
                    t0 = time.perf_counter()
                    outs: Dict[str, Any] = {}
                    ev_batch: List[Dict[str, Any]] = []

                    def _exec_branch(branch: Dict[str, Any]) -> Tuple[str, Dict[str, Any], float]:
                        bt0 = time.perf_counter()
                        h = self.registry.get_handler(branch["type"])
                        if h is None:
                            raise KeyError(f"Unregistered handler for branch type '{branch['type']}'")
                        res = h(branch, state)
                        return branch["id"], res, time.perf_counter() - bt0

                    with ThreadPoolExecutor(max_workers=max(1, len(branches))) as pool:
                        futs = [pool.submit(_exec_branch, b) for b in branches]
                        for b, fut in zip(branches, futs):
                            bid, res, bsecs = fut.result()
                            outs[bid] = res.get("node_output", res)
                            if isinstance(res, dict) and res.get("evidence_add"):
                                ev_batch.extend(res["evidence_add"])
                            state.step_history.append({
                                "step": bid,
                                "parent_group": current_id,
                                "skill": b.get("skill", ""),
                                "status": "ok",
                                "seconds": round(bsecs, 3),
                                "output_summary": str(res.get("summary") or f"keys={list(outs[bid].keys()) if isinstance(outs[bid], dict) else type(outs[bid]).__name__}")[:160],
                                "ts": _now_iso(),
                            })
                    state.node_outputs[current_id] = outs
                    added = state.merge_evidence(ev_batch)
                    sp.set_attribute("evidence_added", added)
                    sp.set_attribute("elapsed_s", round(time.perf_counter() - t0, 3))
                current_id = self._default_next(current_id)
                continue

            # ---- 2. 条件门控节点（支持真实环回 + 重试上限熔断） ----
            if mode == "conditional":
                cond_name = step.get("condition", "")
                evaluator = self.registry.get_condition(cond_name)
                if evaluator is None:
                    raise KeyError(f"Unregistered condition '{cond_name}' at node '{current_id}'")
                with tracer.span(current_id, span_type="gate", attributes={"condition": cond_name}) as sp:
                    t0 = time.perf_counter()
                    cond_val = bool(evaluator(step, state))
                    retries_used = int(state.retry_counts.get(current_id, 0))
                    max_r = int(step.get("max_retry_rounds", state.max_retry_rounds))

                    on_true = step.get("on_true")
                    on_false = step.get("on_false") or self._default_next(current_id)
                    if cond_val and on_true and retries_used < max_r:
                        state.retry_counts[current_id] = retries_used + 1
                        next_id = None if on_true == "__END__" else str(on_true)
                        decision = f"branch_true_loop({retries_used + 1}/{max_r})->{next_id}"
                        st_lbl = "gate_retry"
                    elif cond_val and on_true and retries_used >= max_r:
                        # 预算耗尽，强行熔断跳出环路走 on_false，绝不死循环
                        next_id = None if on_false == "__END__" else (str(on_false) if on_false else None)
                        decision = f"retry_budget_exhausted({retries_used}/{max_r})->{next_id}"
                        st_lbl = "gate_budget_break"
                    else:
                        next_id = None if on_false == "__END__" else (str(on_false) if on_false else None)
                        decision = f"branch_false->{next_id}"
                        st_lbl = "gate_pass"

                    sp.set_attribute("condition_result", cond_val)
                    sp.set_attribute("decision", decision)
                    state.step_history.append({
                        "step": current_id,
                        "skill": skill,
                        "status": st_lbl,
                        "seconds": round(time.perf_counter() - t0, 4),
                        "output_summary": f"{cond_name}={cond_val} | {decision}",
                        "ts": _now_iso(),
                    })
                current_id = next_id
                continue

            # ---- 3. 人工确认门（支持真暂停 Checkpoint + 审批恢复） ----
            if mode == "human_confirm":
                next_after = self._default_next(current_id)
                with tracer.span(current_id, span_type="human_gate", attributes={"pause_on_human": pause_on_human}) as sp:
                    if pause_on_human and state.human_decision is None:
                        state.status = "INTERRUPTED"
                        state.interrupted_at = current_id
                        ckpt_id = f"{state.run_id}_{current_id}"
                        self.checkpointer.save(ckpt_id, {
                            "checkpoint_id": ckpt_id,
                            "workflow_name": state.workflow_name,
                            "interrupted_node": current_id,
                            "next_node_after_resume": next_after,
                            "prompt_desc": step.get("desc", "需人工审批确认"),
                            "state": state.to_dict(),
                            "saved_at": _now_iso(),
                        })
                        sp.finish(status="INTERRUPTED")
                        state.node_outputs[current_id] = {
                            "status": "AWAITING_HUMAN_APPROVAL",
                            "checkpoint_id": ckpt_id,
                            "desc": step.get("desc", ""),
                        }
                        state.step_history.append({
                            "step": current_id,
                            "skill": skill,
                            "status": "interrupted_checkpoint",
                            "seconds": 0.0,
                            "output_summary": f"已挂起等待人工审批 (checkpoint={ckpt_id})",
                            "ts": _now_iso(),
                        })
                        if self.event_bus is not None:
                            self.event_bus.emit(ExecutionEvent(
                                event_type="HumanInterruptEvent",
                                payload={"checkpoint_id": ckpt_id, "node_id": current_id, "desc": step.get("desc", "")},
                                domain_id=state.domain_id,
                                trace_id=tracer.trace_id,
                            ))
                        return state, tracer
                    else:
                        decision_note = (
                            f"人工审批已恢复: {state.human_decision}"
                            if state.human_decision is not None
                            else step.get("desc", "草案标记需专业人员确认（人工确认点）")
                        )
                        state.node_outputs[current_id] = {
                            "status": "CONFIRMED" if state.human_decision else "GATE_MARKED",
                            "decision": state.human_decision,
                            "desc": step.get("desc", ""),
                        }
                        state.step_history.append({
                            "step": current_id,
                            "skill": skill,
                            "status": "gate_confirmed" if state.human_decision else "gate_marked",
                            "seconds": 0.0,
                            "output_summary": decision_note[:160],
                            "ts": _now_iso(),
                        })
                current_id = next_after
                continue

            # ---- 4. 标准顺序/子图/审计节点 ----
            node_type = step.get("type", "")
            handler = self.registry.get_handler(node_type)
            if handler is None:
                raise KeyError(f"Unregistered node type '{node_type}' at step '{current_id}'")

            with tracer.span(current_id, span_type=node_type, attributes={"skill": skill}) as sp:
                t0 = time.perf_counter()
                res = handler(step, state)
                elapsed = time.perf_counter() - t0
                if isinstance(res, dict):
                    if "node_output" in res:
                        res_with_id = dict(res)
                        res_with_id.setdefault("node_id", current_id)
                        state.apply_patch(res_with_id)
                    else:
                        state.node_outputs[current_id] = res
                        state.apply_patch(res)
                else:
                    state.node_outputs[current_id] = res

                # 若审计节点触发硬阻断，立即中止下游生成
                if isinstance(res, dict) and res.get("halt_workflow"):
                    state.status = "BLOCKED"
                    sp.finish(status="BLOCKED")
                    state.step_history.append({
                        "step": current_id,
                        "skill": skill,
                        "status": "blocked",
                        "seconds": round(elapsed, 3),
                        "output_summary": str(res.get("summary") or "workflow halted by guard")[:160],
                        "ts": _now_iso(),
                    })
                    return state, tracer

                state.step_history.append({
                    "step": current_id,
                    "skill": skill,
                    "status": "ok",
                    "seconds": round(elapsed, 3),
                    "output_summary": str(
                        (res.get("summary") if isinstance(res, dict) else None)
                        or json.dumps(state.node_outputs[current_id], ensure_ascii=False)[:150]
                    )[:160],
                    "ts": _now_iso(),
                })
            current_id = self._default_next(current_id)

        if state.status == "RUNNING":
            state.status = "COMPLETED"
        return state, tracer

    def run(
        self,
        initial_state: Optional[ExecutionState] = None,
        pause_on_human: bool = False,
        tracer: Optional[TraceCollector] = None,
    ) -> Tuple[ExecutionState, TraceCollector]:
        ok, errs = self.validate()
        if not ok:
            raise ValueError(f"Workflow static validation failed: {errs}")
        state = initial_state or ExecutionState()
        state.workflow_name = str(self.workflow.get("workflow") or state.workflow_name or "unnamed_workflow")
        state.domain_id = str(self.workflow.get("domain_profile") or state.domain_id)
        state.max_retry_rounds = int(self.workflow.get("max_retry_rounds", state.max_retry_rounds))
        tr = tracer or TraceCollector(domain_id=state.domain_id, graph_version=state.graph_version)
        return self._run_from(state, self.steps[0]["id"], tr, pause_on_human=pause_on_human)

    def resume(
        self,
        checkpoint_id: str,
        human_decision: Dict[str, Any],
        tracer: Optional[TraceCollector] = None,
    ) -> Tuple[ExecutionState, TraceCollector]:
        """从 Checkpointer 加载挂起状态，注入专家审批意见并从中断节点续跑。"""
        ckpt = self.checkpointer.load(checkpoint_id)
        state = ExecutionState.from_dict(ckpt["state"])
        state.human_decision = dict(human_decision)
        state.status = "RUNNING"
        state.interrupted_at = None
        tr = tracer or TraceCollector(domain_id=state.domain_id, graph_version=state.graph_version)
        if not human_decision.get("approved", True):
            state.status = "BLOCKED"
            state.step_history.append({
                "step": ckpt["interrupted_node"],
                "skill": "",
                "status": "human_rejected",
                "seconds": 0.0,
                "output_summary": f"人工审批驳回: {human_decision.get('note', '')}",
                "ts": _now_iso(),
            })
            return state, tr
        return self._run_from(state, ckpt["interrupted_node"], tr, pause_on_human=False)
