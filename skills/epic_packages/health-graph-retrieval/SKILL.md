---
name: health-graph-retrieval
description: 当问题涉及慢病概念、适用人群、随访管理行为、必查健康指标与转诊条件之间的结构关系时激活。首选 retrieve_htn_evidence_bundle 一次并发取齐图谱关系、条件多跳、跨指南冲突与知识库原文四通道；补充精查用 search_graph / get_evidence_refs，按调用者角色自动执行 Cypher 谓词下推隔离，绝不向患者泄漏机构保障条款（OrgRequirement）。
tags:
  - medical
  - neo4j
  - mcp-fga
  - multihop-graph
  - epic-skill
---

# 零信任健康知识图谱多跳检索 (`health-graph-retrieval`)

> **体系版本**：EPIC-Skill v2.0（双向渐进式披露 · Nexent v2.7.0 原生合规包） | **分组**：`medical` | **类型**：`tool_bundle`

## 一、EPIC 交互体验契约（Interaction Contract）
- **安全覆写（Safety Override）**：严禁提交自由 Cypher；所有参数走白名单绑定，患者角色自动下推 T1_patient_safe。注意：Nexent 脚本沙箱默认断网，严禁通过 run_skill_script 发起 HTTP 访问 MCP，必须直接调用智能体已挂载的原生 MCP 工具。
- **缺参前置分诊（Clarify-First）**：把自然语言长句自动拆解为 2~4 字核心短词（如“随访 指标 转诊”），首轮空结果换同义短词补检索 ≤2 轮。
- **分级人工确认门（HITL Gate）**：只读查询自动快跑，不打扰用户；若图谱无命中，将零命中说明放入文末折叠溯源区而非首行报错。
- **倒金字塔呈现规范**：严禁在正文首行输出 `graph_version` 或 `返回 0 条` 等后台日志；按「🎯 核心结论 → 📋 结构化表格/勾选卡 → ⚖️ 冲突并列（如有）→ 📚 文末循证依据（纯 Markdown 区块） → 👉 下一步引导」组织回复。
- **尖括号标签禁令**：严禁在回复中使用任何尖括号 HTML 标签排版，循证依据一律写入文末「### 📚 循证依据与技术溯源」纯 Markdown 区块（平台输出协议会拦截尖括号标签）。

## 二、核心执行步骤
1. 提取 2~4 字临床实体短词（空格分隔），严禁把整句口语直接传入 `topic`。
2. 直接调用智能体已挂载的 **Nexent 原生 MCP 工具**：检索类问题**首选 `retrieve_htn_evidence_bundle`（一次并发取齐图谱关系、条件多跳、跨指南冲突与知识库原文四通道）**；补充精查用 `search_graph`（多跳关系用 `T2_multihop_from_condition` 且必须传确切疾病名，指标核对用 `T4_indicators_of_action`）和 `get_evidence_refs`（严禁在断网沙箱中调用 HTTP 桥接脚本）。
3. 若返回 0 条，换同义短词最多补检索 2 轮；仍空时无缝降级至原文检索并在文末折叠溯源区如实注明，**严禁在正文第一行输出 `gv0-dev 返回 0 条` 干扰阅读**。
4. 输出以结构化表格或路径清单呈现，保留 `graph_version` 与 `frag_id` 证据指针。

## 三、标准调用与配置参考
```text
# 直接调用智能体挂载的原生 MCP 工具（由有网的 nexent-runtime 执行，严禁放进断网沙箱脚本）
# 首选：一次调用并发取齐"图谱关系 + 条件多跳 + 跨指南冲突 + 知识库原文"四通道证据包
res = retrieve_htn_evidence_bundle(topic="随访 指标 转诊", limit=8)
print(res)

# 补充精查：T1 主题关系（默认模板，传 2~4 字临床短词）
res1 = search_graph(topic="随访 指标 转诊", limit=20)
# 补充精查：T2 疾病条件→管理动作多跳（topic 必须传确切疾病名或含它的短词，如"高血压"/"血压 危象"；
# 传"随访 指标 转诊"这类主题词给 T2 会命中 0 条——那是 T1 的活）
res2 = search_graph(topic="高血压", query_template_id="T2_multihop_from_condition", limit=20)
print(res1); print(res2)
```

## 四、下一步业务承接建议
- 展开核验对应原文逐字条款（guideline-evidence-search）
- 比对新旧指南是否存在口径差异（evidence-consistency-check）

## 五、按需加载详细示例（Layer 3 Progressive Disclosure）
<reference path="references/examples.md" />
