# 独立异构 A2A 1.0 医疗循证双签质控智能体（`a2a_auditor/`）

> 方案 B 核心交付件之一 · 跨框架 A2A 1.0 互操作 + 医疗 Maker-Checker 双签质控 + `metadata.user_context` 零信任身份透传

## 为什么做外部独立 A2A 双签 Agent？

1. **打破大模型“自导自审”盲区**：不共享主控 Agent 推理上下文，作为独立异构服务对主控生成的慢病管理草案执行 6 维独立审计（委派注入、SAFE-01 处方剂量、SAFE-02 临床诊断、ADR-001 机构边界、PII 自动脱敏、指南核心临床数值与 551 原文块独立反查）。
2. **补齐 Nexent v2.7.0 原生 A2A 协议短板**：Nexent 自带发布向 A2A 的 `taskId` 为常量 `"simple"` 且 `GetTask` 不可用；本服务完整实现 Linux Foundation A2A 1.0 协议——唯一 `task_<uuid>`、持久化 `GET /tasks/{task_id}` 状态迁移历史（`SUBMITTED → WORKING → COMPLETED`）、Structured Artifact（含 SHA-256 防篡改签章）以及 REST (`HTTP+JSON`) + JSON-RPC 2.0 双协议。
3. **打通“MCP + A2A”双协议零信任身份总线**：严格消费 Nexent 官方通过 `metadata.user_context` 透传的可信身份快照，实施跨租户硬拒绝与患者视角 ADR-001 强制加严。

## Docker 一键部署（直连 `nexent_network`，零改 Nexent compose）

```bash
cd D:\htn-agent
docker compose -f deployment/docker-compose-a2a-auditor.yml up -d
```

- 宿主机验活：`curl http://localhost:8350/health`
- Agent Card 发现：`curl http://localhost:8350/.well-known/agent-card.json`
- **Nexent 平台接入**：智能体开发 → 高级设置 → 协作智能体 → 添加外部 A2A Agent → URL 发现填入：
  `http://htn-a2a-auditor:8350/.well-known/agent-card.json`（协议可选 `HTTP+JSON` 或 `JSONRPC`，双协议均 100% 兼容）。
