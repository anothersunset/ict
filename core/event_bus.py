# -*- coding: utf-8 -*-
"""
core.event_bus — LlamaIndex Workflows 风格的轻量事件驱动总线。

核心价值：
  - 将“缺页中断(PageFaultEvent)”、“读后晋升(PromoteOnReadEvent)”、“双签阻断(AuditBlockedEvent)”
    与主执行流解耦；
  - 支持 sync（确定性调试/测试）与 async（线程池非阻塞落盘，不拖慢主回答时延）两种派发模式，
    并提供 flush() 保证进程退出或评测收数前所有后台事件完整落盘。
"""
from __future__ import annotations

import datetime
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional


def _now_iso() -> str:
    return datetime.datetime.now().isoformat(timespec="milliseconds")


@dataclass
class ExecutionEvent:
    event_type: str
    payload: Dict[str, Any]
    domain_id: str = "medical_htn"
    trace_id: str = ""
    ts: str = field(default_factory=_now_iso)


EventHandler = Callable[[ExecutionEvent], Any]


class EventBus:
    """线程安全的轻量发布-订阅事件总线（支持同步直跑与异步非阻塞）。"""

    def __init__(self, max_workers: int = 2):
        self._lock = threading.RLock()
        self._subscribers: Dict[str, List[EventHandler]] = {}
        self._history: List[ExecutionEvent] = []
        self._results: List[Dict[str, Any]] = []
        self._futures: List[Future] = []
        self._pool = ThreadPoolExecutor(max_workers=max(1, max_workers), thread_name_prefix="htn-evbus")

    def subscribe(self, event_type: str, handler: EventHandler) -> None:
        """订阅某类事件，支持通配符 '*' 监听全部事件。"""
        with self._lock:
            self._subscribers.setdefault(event_type, []).append(handler)

    def _matched_handlers(self, event_type: str) -> List[EventHandler]:
        with self._lock:
            return list(self._subscribers.get(event_type, [])) + list(self._subscribers.get("*", []))

    def _invoke(self, handler: EventHandler, event: ExecutionEvent) -> Dict[str, Any]:
        try:
            res = handler(event)
            rec = {"event_type": event.event_type, "ok": True, "result": res, "ts": _now_iso()}
        except Exception as exc:
            rec = {
                "event_type": event.event_type,
                "ok": False,
                "error": f"{type(exc).__name__}: {exc}",
                "ts": _now_iso(),
            }
        with self._lock:
            self._results.append(rec)
        return rec

    def emit(self, event: ExecutionEvent, async_dispatch: bool = False) -> List[Any]:
        """发布事件。async_dispatch=True 时提交后台线程池，立即返回，不阻塞主链路。"""
        with self._lock:
            self._history.append(event)
        handlers = self._matched_handlers(event.event_type)
        if not handlers:
            return []
        if async_dispatch:
            futs: List[Future] = []
            for h in handlers:
                fut = self._pool.submit(self._invoke, h, event)
                with self._lock:
                    self._futures.append(fut)
                futs.append(fut)
            return futs
        return [self._invoke(h, event) for h in handlers]

    def flush(self, timeout: float = 15.0) -> List[Dict[str, Any]]:
        """等待所有异步派发事件完成并返回全部执行记录。"""
        with self._lock:
            pending = list(self._futures)
            self._futures.clear()
        for fut in pending:
            fut.result(timeout=timeout)
        with self._lock:
            return list(self._results)

    @property
    def history(self) -> List[ExecutionEvent]:
        with self._lock:
            return list(self._history)

    @property
    def results(self) -> List[Dict[str, Any]]:
        with self._lock:
            return list(self._results)

    def close(self) -> None:
        self.flush()
        self._pool.shutdown(wait=True)
