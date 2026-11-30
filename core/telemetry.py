# -*- coding: utf-8 -*-
"""
core.telemetry — OpenTelemetry GenAI Semantic Conventions 风格的轻量统一追踪。

目标：统一本仓原先分散的 4 套日志格式（orchestration_trace / routing_feedback /
fga_audit / a2a_audit），为任意行业的执行流提供带 trace_id / span_id /
domain_id / graph_version 的标准可观测 Span，直接喂给驾驶舱 (:8400) 与离线评测。
"""
from __future__ import annotations

import datetime
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from .paths import safe_append_jsonl, safe_write_json


def _now_iso() -> str:
    return datetime.datetime.now().isoformat(timespec="milliseconds")


def _new_id(n: int = 16) -> str:
    return uuid.uuid4().hex[:n]


@dataclass
class Span:
    trace_id: str
    span_id: str
    parent_span_id: Optional[str]
    name: str
    span_type: str  # workflow | retrieval | gate | llm | audit | human_gate | event | subgraph
    domain_id: str
    graph_version: str
    started_at: str = field(default_factory=_now_iso)
    ended_at: str = ""
    latency_ms: float = 0.0
    status: str = "OK"  # OK | ERROR | INTERRUPTED | BLOCKED | SKIPPED
    attributes: Dict[str, Any] = field(default_factory=dict)
    events: List[Dict[str, Any]] = field(default_factory=list)
    _t0: float = field(default_factory=time.perf_counter, repr=False)

    def add_event(self, name: str, attributes: Optional[Dict[str, Any]] = None) -> None:
        self.events.append({
            "ts": _now_iso(),
            "name": name,
            "attributes": attributes or {},
        })

    def set_attribute(self, key: str, value: Any) -> None:
        self.attributes[key] = value

    def finish(self, status: Optional[str] = None, error: Optional[str] = None) -> None:
        if status is not None:
            self.status = status
        if error:
            self.status = "ERROR"
            self.attributes["error.message"] = str(error)[:400]
        self.ended_at = _now_iso()
        self.latency_ms = round((time.perf_counter() - self._t0) * 1000.0, 2)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "trace_id": self.trace_id,
            "span_id": self.span_id,
            "parent_span_id": self.parent_span_id,
            "name": self.name,
            "span_type": self.span_type,
            "domain_id": self.domain_id,
            "graph_version": self.graph_version,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "latency_ms": self.latency_ms,
            "status": self.status,
            "attributes": self.attributes,
            "events": self.events,
        }


class TraceCollector:
    """单次执行流的统一 Span 收集器，支持父子嵌套与落盘导出。"""

    def __init__(
        self,
        domain_id: str = "medical_htn",
        graph_version: str = "gv1-rc2",
        trace_id: Optional[str] = None,
    ):
        self.trace_id: str = trace_id or _new_id(24)
        self.domain_id: str = domain_id
        self.graph_version: str = graph_version
        self.spans: List[Span] = []
        self._stack: List[str] = []

    @property
    def current_parent_id(self) -> Optional[str]:
        return self._stack[-1] if self._stack else None

    @contextmanager
    def span(
        self,
        name: str,
        span_type: str = "node",
        attributes: Optional[Dict[str, Any]] = None,
    ) -> Iterator[Span]:
        sp = Span(
            trace_id=self.trace_id,
            span_id=_new_id(16),
            parent_span_id=self.current_parent_id,
            name=name,
            span_type=span_type,
            domain_id=self.domain_id,
            graph_version=self.graph_version,
            attributes=dict(attributes or {}),
        )
        self.spans.append(sp)
        self._stack.append(sp.span_id)
        try:
            yield sp
        except Exception as exc:
            sp.finish(status="ERROR", error=f"{type(exc).__name__}: {exc}")
            raise
        else:
            if not sp.ended_at:
                sp.finish()
        finally:
            if self._stack and self._stack[-1] == sp.span_id:
                self._stack.pop()

    def record_instant(
        self,
        name: str,
        span_type: str,
        status: str = "OK",
        latency_ms: float = 0.0,
        attributes: Optional[Dict[str, Any]] = None,
    ) -> Span:
        now = _now_iso()
        sp = Span(
            trace_id=self.trace_id,
            span_id=_new_id(16),
            parent_span_id=self.current_parent_id,
            name=name,
            span_type=span_type,
            domain_id=self.domain_id,
            graph_version=self.graph_version,
            started_at=now,
            ended_at=now,
            latency_ms=round(latency_ms, 2),
            status=status,
            attributes=dict(attributes or {}),
        )
        self.spans.append(sp)
        return sp

    def export_dict(self) -> Dict[str, Any]:
        total_ms = round(sum(s.latency_ms for s in self.spans if s.parent_span_id is None), 2)
        if total_ms == 0.0 and self.spans:
            total_ms = round(sum(s.latency_ms for s in self.spans), 2)
        return {
            "schema": "otel-genai-lite/1.0",
            "trace_id": self.trace_id,
            "domain_id": self.domain_id,
            "graph_version": self.graph_version,
            "n_spans": len(self.spans),
            "total_latency_ms": total_ms,
            "spans": [s.to_dict() for s in self.spans],
        }

    def save_json(self, path: Path) -> Path:
        return safe_write_json(path, self.export_dict())

    def append_jsonl(self, path: Path) -> Path:
        return safe_append_jsonl(path, self.export_dict())
