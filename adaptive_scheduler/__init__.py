# -*- coding: utf-8 -*-
"""
OS-MemRAG：面向慢病循证决策的 OS 三级存储自适应调度与自进化引擎（方案 A 核心工程模块）。

核心架构映射（类比操作系统虚拟内存与缺页中断）：
  - L1 高速缓存（Neo4j 领域本体图谱，via FastMCP :8300）：毫秒级临床骨架锚定
  - L2 主存（Nexent ES 知识库 + 本地文本块 + 读后晋升热池）：低时延可读原文（E2 默认主路径）
  - L3 磁盘冷存储（CLIP :8322 页图检索 + PTE 页表重排 + 按需 VLM 细读）：高保真视觉兜底（E3）
  - 缺页中断闸门（Ontology-Guided Page-Fault Gate）：本体槽位完备性核验，专治普通 CRAG 虚假置信与误触发
  - 预算熔断器（BudgetCircuitBreaker）：硬预算防探索死循环与乱码空转
  - 读后晋升器（HotColdPromoter）：验证通过的冷扫描页带 Contextual Header 晋升 L2，形成冷热自进化闭环
  - 自适应标签合成器（AdaptiveLabelSynthesizer）：基于 40 题 E0/E2/E3 历史结果零人工合成路由标签并验证域内/OOD
"""
from .config import SchedulerConfig, resolve_project_root

__all__ = ["SchedulerConfig", "resolve_project_root"]
