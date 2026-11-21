---
name: generic-bitemporal-conflict-arbiter
description: 沉淀方案 C 核心创新：跨版本、多层级规范冲突自动发现与双时序仲裁骨架。按 domain_profile 声明的 authority_rank（法规/国标/指南层级）× valid_from（生效时间）自动排序，显式输出 CONFLICTS_WITH/SUPERSEDES/COMPLEMENTS，杜绝旧版废止条款覆盖现行标准。
tags:
  - generic
  - bitemporal
  - conflict-arbitration
  - t7-template
  - epic-skill
---

# 通用·双时序跨文档冲突自动仲裁 (`generic-bitemporal-conflict-arbiter`)

> **体系版本**：EPIC-Skill v2.0（双向渐进式披露 · Nexent v2.7.0 原生合规包） | **分组**：`generic` | **类型**：`agent_with_script`

## 一、EPIC 交互体验契约（Interaction Contract）
- **安全覆写（Safety Override）**：显式冲突绝不静默合并；已废止/低权威条款必须标注生效区间与受限范围。注意：冲突仲裁必须直接调用原生 MCP 工具 `compare_guideline_versions`，严禁在断网沙箱里发起 HTTP 请求。
- **缺参前置分诊（Clarify-First）**：从 `domain_profile.yaml` 读取 `authority_levels` 与 `functional_slots`。
- **分级人工确认门（HITL Gate）**：输出双栏并列对照表 + 权威优先裁决草案，保留人类专家最终复核权。
- **倒金字塔呈现规范**：严禁在正文首行输出 `graph_version` 或 `返回 0 条` 等后台日志；按「🎯 核心结论 → 📋 结构化表格/勾选卡 → ⚖️ 冲突并列（如有）→ 📚 文末循证依据（纯 Markdown 区块） → 👉 下一步引导」组织回复。
- **尖括号标签禁令**：严禁在回复中使用任何尖括号 HTML 标签排版，循证依据一律写入文末「### 📚 循证依据与技术溯源」纯 Markdown 区块（平台输出协议会拦截尖括号标签）。

## 二、核心执行步骤
1. 直接调用智能体挂载的 **原生 MCP 工具** `compare_guideline_versions`（或通用语料双源检索 `knowledge_base_search`）提取同槽位多源条款（严禁在断网沙箱中调用 HTTP 桥接脚本）。
2. 依据 `authority_rank`（升序）与 `valid_from`（降序）计算权威优先序列并标注 `CONFLICTS_WITH / SUPERSEDES / COMPLEMENTS` 关系。
3. 输出双栏对比表、原文逐字引文与仲裁依据。

## 三、标准调用与配置参考
```text
# 直接调用智能体挂载的原生 MCP 工具 T7 双时序仲裁（勿放进断网沙箱）
res = compare_guideline_versions(topic="18周岁 35岁 年龄", limit=20)
print(res)
```

## 四、下一步业务承接建议
- 在演化门禁通过后一键零重启切换活跃知识版本

## 五、按需加载详细示例（Layer 3 Progressive Disclosure）
<reference path="references/examples.md" />
