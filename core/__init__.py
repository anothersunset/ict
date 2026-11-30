# -*- coding: utf-8 -*-
"""
core — 领域无关的检索-推理双驱动协同执行流微内核。

模块组成：
  - paths:           跨平台路径解析、安全密钥读取、pathlib 统一写盘原语
  - llm_gateway:     统一多模型网关 + DSPy 风格声明式 PromptSignature
  - telemetry:       OpenTelemetry GenAI 轻量统一追踪 (TraceCollector / Span)
  - event_bus:       LlamaIndex Workflows 风格轻量事件总线（支撑异步读后晋升）
  - domain_pack:     自包含多行业 Domain Pack 加载器、校验器与术语/签名编译器
  - retriever_bus:   Haystack 风格 Retriever SPI + HippoRAG CPU PPR 多跳图扩散
  - state_graph:     LangGraph 风格有环状态机执行器（并行/条件回环/Checkpointer 人工审批恢复）
  - prompt_compiler: DSPy 风格离线签名编译与跨行业路由校准器
"""
from .domain_pack import DomainPack, list_domain_packs, load_domain_pack
from .event_bus import EventBus, ExecutionEvent
from .llm_gateway import LLMGateway, PromptSignature, ProviderSpec, UsageLedger
from .paths import PROJECT_ROOT, read_env_value, resolve_project_root, safe_append_jsonl, safe_write_json, safe_write_text
from .prompt_compiler import compile_domain_pack_offline
from .retriever_bus import (
    BaseRetriever,
    LocalChunkRetriever,
    PPRGraphRetriever,
    RetrievalHit,
    RetrievalResult,
    RetrieverBus,
    RetrieverCapability,
)
from .state_graph import ExecutionState, FileCheckpointer, NodeRegistry, StateGraphExecutor
from .telemetry import Span, TraceCollector

__all__ = [
    "PROJECT_ROOT",
    "resolve_project_root",
    "read_env_value",
    "safe_write_text",
    "safe_write_json",
    "safe_append_jsonl",
    "LLMGateway",
    "PromptSignature",
    "ProviderSpec",
    "UsageLedger",
    "Span",
    "TraceCollector",
    "EventBus",
    "ExecutionEvent",
    "DomainPack",
    "load_domain_pack",
    "list_domain_packs",
    "RetrieverCapability",
    "RetrievalHit",
    "RetrievalResult",
    "BaseRetriever",
    "RetrieverBus",
    "LocalChunkRetriever",
    "PPRGraphRetriever",
    "ExecutionState",
    "FileCheckpointer",
    "NodeRegistry",
    "StateGraphExecutor",
    "compile_domain_pack_offline",
]
