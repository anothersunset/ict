# -*- coding: utf-8 -*-
"""
独立异构 A2A 1.0 医疗循证双签质控智能体（Maker-Checker Dual-Signoff Auditor）。

架构定位：
  - 独立于 Nexent 运行的外部 A2A 1.0 服务（HTTP+JSON + JSON-RPC 2.0 + SSE + 持久化 Task 状态机），
    可被 Nexent 通过 URL 发现注册为外部协作 Agent；
  - 不共享主控 Agent 推理上下文，消除大模型“自导自审”盲区；
  - 显式消费 Nexent 通过 metadata.user_context 透传的零信任身份快照，形成
    “MCP FGA 策略网关 + 外部 A2A 双签质控”双协议零信任医疗安全防线。
"""
from .auditor_core import ClinicalDualSignoffAuditor

__all__ = ["ClinicalDualSignoffAuditor"]
