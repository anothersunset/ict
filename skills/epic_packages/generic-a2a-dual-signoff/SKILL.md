---
name: generic-a2a-dual-signoff
description: 沉淀方案 B 核心安全创新：不共享主控上下文的独立异构 A2A 1.0 质控双签骨架。对主智能体生成的待发草案执行 6 维独立核查（委派提示注入、领域安全红线、角色越界、PII 双层脱敏、关键数值循证、跨租户校验），签发带 SHA-256 电子指纹的持久化审定 Artifact。
tags:
  - generic
  - a2a-1.0
  - zero-trust
  - dual-signoff
  - epic-skill
---

# 通用·独立异构A2A 1.0循证双签质控 (`generic-a2a-dual-signoff`)

> **体系版本**：EPIC-Skill v2.0（双向渐进式披露 · Nexent v2.7.0 原生合规包） | **分组**：`generic` | **类型**：`tool_bundle`

## 一、EPIC 交互体验契约（Interaction Contract）
- **安全覆写（Safety Override）**：质控判定 `BLOCKED` 时强制阻断高风险草案对外输出。重要：Nexent 脚本沙箱断网，严禁在沙箱脚本内访问 `127.0.0.1:8350`，必须直接委派智能体已挂载的外部协作 A2A 智能体 `htn_clinical_evidence_auditor`！
- **缺参前置分诊（Clarify-First）**：在 Nexent「高级设置 → 协作智能体」添加外部 A2A Agent（`http://htn-a2a-auditor:8350/.well-known/agent-card.json`）；若当前未挂载该协作智能体，则执行 6 维本地声明式自检并在文末如实注明未签发 A2A 指纹。
- **分级人工确认门（HITL Gate）**：通过则展示绿盾双签指纹；告警/修订项需人工复核后放行。
- **倒金字塔呈现规范**：严禁在正文首行输出 `graph_version` 或 `返回 0 条` 等后台日志；按「🎯 核心结论 → 📋 结构化表格/勾选卡 → ⚖️ 冲突并列（如有）→ 📚 文末循证依据（纯 Markdown 区块） → 👉 下一步引导」组织回复。
- **尖括号标签禁令**：严禁在回复中使用任何尖括号 HTML 标签排版，循证依据一律写入文末「### 📚 循证依据与技术溯源」纯 Markdown 区块（平台输出协议会拦截尖括号标签）。

## 二、核心执行步骤
1. 将主控生成的待发草案直接委派给智能体已挂载的 **外部协作 A2A 智能体 `htn_clinical_evidence_auditor`**（由有网的 `nexent-runtime` 经 A2A 1.0 协议直连 `http://htn-a2a-auditor:8350`，严禁在断网沙箱里调脚本发 HTTP）。
2. 由独立质控 Agent 执行 6 维审查（提示注入 / 领域安全红线 / 角色越界 / PII 脱敏 / 关键数值循证 / 跨租户隔离），核验返回 `verdict`（APPROVED/WARN/BLOCKED）与 SHA-256 `signoff_signature`。
3. 通过则将绿盾签章指纹写入文末溯源区；若判定 `BLOCKED` 则立即拦截改写并转人工复核。

## 三、标准调用与配置参考
```text
# 在 Nexent 平台中直接调用已挂载的外部协作 A2A 智能体（由「高级设置 → 协作智能体」注入）：
#   发现地址：http://htn-a2a-auditor:8350/.well-known/agent-card.json
#   协作智能体名：htn_clinical_evidence_auditor
# 将待发草案全文提交给 htn_clinical_evidence_auditor 审定，并将返回的 verdict 与 signoff_signature 写入文末溯源区。
```

## 四、下一步业务承接建议
- 查看持久化任务状态与三通道审计日志

## 五、按需加载详细示例（Layer 3 Progressive Disclosure）
<reference path="references/examples.md" />
