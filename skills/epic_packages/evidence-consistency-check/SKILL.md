---
name: evidence-consistency-check
description: 当图谱与原文双通道均返回证据，或用户询问两份指南对同一临床指标（如降压目标 <130/80 vs <140/90、管理年龄 ≥18 vs ≥35 岁）说法不一致时激活。执行可控认知摩擦（Judicial AI）：严禁静默合并冲突，必须双栏并列原文并按权威等级×生效日期给出透明仲裁。
tags:
  - medical
  - conflict-arbitration
  - bitemporal
  - cognitive-friction
  - epic-skill
---

# 跨指南证据一致性核验与冲突并列 (`evidence-consistency-check`)

> **体系版本**：EPIC-Skill v2.0（双向渐进式披露 · Nexent v2.7.0 原生合规包） | **分组**：`medical` | **类型**：`agent_with_script`

## 一、EPIC 交互体验契约（Interaction Contract）
- **安全覆写（Safety Override）**：发现冲突时严禁私自平均或丢弃旧版说法，必须完整保留各方原文、发布年份与适用人群。冲突查询直接调原生 MCP 工具 `compare_guideline_versions`，不要在断网沙箱里发起 HTTP。
- **缺参前置分诊（Clarify-First）**：同时拉取原生 MCP 工具 `compare_guideline_versions`（T7）与 `knowledge_base_search` 原文片段交叉互证。
- **分级人工确认门（HITL Gate）**：触发可控认知摩擦（Calibrated Cognitive Friction）：对显式冲突输出双栏对照表并标注“以现行高权威规范为主，具体采纳由临床人员确认”。
- **倒金字塔呈现规范**：严禁在正文首行输出 `graph_version` 或 `返回 0 条` 等后台日志；按「🎯 核心结论 → 📋 结构化表格/勾选卡 → ⚖️ 冲突并列（如有）→ 📚 文末循证依据（纯 Markdown 区块） → 👉 下一步引导」组织回复。
- **尖括号标签禁令**：严禁在回复中使用任何尖括号 HTML 标签排版，循证依据一律写入文末「### 📚 循证依据与技术溯源」纯 Markdown 区块（平台输出协议会拦截尖括号标签）。

## 二、核心执行步骤
1. 直接调用智能体已挂载的 **原生 MCP 工具** `compare_guideline_versions`（T7 双时序模板），获取权威等级（`authority_rank`）与生效日期（`valid_from`），并辅以 `knowledge_base_search` 核验原文。
2. 区分三类关系：`CONSISTENT（一致）`、`COMPLEMENTS（定性/定量互补）`、`CONFLICTS_WITH（显式冲突）`。
3. 使用双栏对比表并列呈现双方原文、文档版本、适用人群，再单独列出“权威优先仲裁建议”，绝不静默覆盖；必要时可调用本地沙箱脚本 `scripts/response_formatter.py` 校验 6 维 UX 契约。

## 三、确定性捆绑脚本与调用方式
<use_script path="scripts/response_formatter.py" />

<code>
# 1) 直接调用原生 MCP 工具 T7 双时序冲突仲裁（勿放进断网沙箱）
res = compare_guideline_versions(topic="血压目标 130/80 140/90", limit=20)
print(res)
# 2) 可选：在沙箱内校验倒金字塔 UX 契约（params 传 CLI 字符串）
ux = run_skill_script(
    skill_name="evidence-consistency-check",
    script_path="scripts/response_formatter.py",
    params='--profile medical --role doctor --headline "已并列两版指南降压目标差异"'
)
</code>

## 四、下一步业务承接建议
- 按现行优先规范继续生成随访核对清单或行动草案

## 五、按需加载详细示例（Layer 3 Progressive Disclosure）
<reference path="references/examples.md" />
