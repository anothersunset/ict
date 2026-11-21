---
name: generic-graph-multihop-retrieval
description: 跨行业通用零信任图谱多跳检索骨架。通过白名单参数化查询模板与 FGA 角色谓词下推，保障跨租户与角色内容级隔离，杜绝任意 Cypher 注入与越权数据泄漏。
tags:
  - generic
  - graph
  - zero-trust-fga
  - whitelist-cypher
  - epic-skill
---

# 通用·零信任白名单图谱多跳检索 (`generic-graph-multihop-retrieval`)

> **体系版本**：EPIC-Skill v2.0（双向渐进式披露 · Nexent v2.7.0 原生合规包） | **分组**：`generic` | **类型**：`tool_bundle`

## 一、EPIC 交互体验契约（Interaction Contract）
- **安全覆写（Safety Override）**：所有查询走全参数绑定只读会话；跨租户与身份伪造直接拦截并记 SHA-256 告警。注意：Nexent 沙箱断网，必须直接调用智能体挂载的原生 MCP 工具，严禁在沙箱脚本内发 HTTP。
- **缺参前置分诊（Clarify-First）**：按 `domain_profile.yaml` 裁剪合法模板子集；空命中自动执行 N-gram 宽匹配补偿。
- **分级人工确认门（HITL Gate）**：只读检索无审批摩擦；返回结果强制携带 `graph_version` 供文末溯源。
- **倒金字塔呈现规范**：严禁在正文首行输出 `graph_version` 或 `返回 0 条` 等后台日志；按「🎯 核心结论 → 📋 结构化表格/勾选卡 → ⚖️ 冲突并列（如有）→ 📚 文末循证依据（纯 Markdown 区块） → 👉 下一步引导」组织回复。
- **尖括号标签禁令**：严禁在回复中使用任何尖括号 HTML 标签排版，循证依据一律写入文末「### 📚 循证依据与技术溯源」纯 Markdown 区块（平台输出协议会拦截尖括号标签）。

## 二、核心执行步骤
1. 按 `domain_profile` 校验请求模板是否在允许白名单子集中（必要时先调原生 MCP 工具 `get_graph_schema`）。
2. 直接调用智能体挂载的 **原生 MCP 工具** `search_graph` / `get_evidence_refs`，由底层 FGA 策略引擎执行 Cypher 谓词下推与敏感类裁剪（严禁在断网沙箱中调用 HTTP 桥接脚本）。
3. 返回结构化路径、节点类别与证据指针，异常统一捕获为可读降级提示并放入文末溯源区。

## 三、标准调用与配置参考
```text
# 直接调用智能体挂载的原生 MCP 工具（严禁在断网沙箱脚本发 HTTP）
res = search_graph(topic="随访 指标", query_template_id="T1_search_by_topic", limit=20)
print(res)
```

## 四、下一步业务承接建议
- 交由 generic-evidence-trace 组装完整证据包

## 五、按需加载详细示例（Layer 3 Progressive Disclosure）
<reference path="references/examples.md" />
