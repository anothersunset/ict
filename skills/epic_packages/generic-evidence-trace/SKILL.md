---
name: generic-evidence-trace
description: 跨行业通用双向渐进式披露呈现骨架（EPIC-Skill 核心创新）。将任意领域的检索片段、图谱路径、冲突条款与质控签章，自动按角色组装为“L0安全首屏 → L1三秒结论与行动卡 → L2角色安全尾注 → L3文末折叠溯源+下一步引导”的可读成品。
tags:
  - generic
  - evidence-trace
  - inverted-pyramid
  - ux-contract
  - epic-skill
---

# 通用·倒金字塔循证溯源与角色呈现 (`generic-evidence-trace`)

> **体系版本**：EPIC-Skill v2.0（双向渐进式披露 · Nexent v2.7.0 原生合规包） | **分组**：`generic` | **类型**：`agent_with_script`

## 一、EPIC 交互体验契约（Interaction Contract）
- **安全覆写（Safety Override）**：严禁把 `graph_version`、`n_results=0` 等后台调试日志放在回复开头第一屏。
- **缺参前置分诊（Clarify-First）**：从 `epic_ux_profiles.yaml` 读取对应领域的倒金字塔章节标签、角色语气与安全尾注。
- **分级人工确认门（HITL Gate）**：涉及高风险结论或规范冲突时，显性呈现人工确认条与双栏对比表。
- **倒金字塔呈现规范**：严禁在正文首行输出 `graph_version` 或 `返回 0 条` 等后台日志；按「🎯 核心结论 → 📋 结构化表格/勾选卡 → ⚖️ 冲突并列（如有）→ 📚 文末循证依据（纯 Markdown 区块） → 👉 下一步引导」组织回复。
- **尖括号标签禁令**：严禁在回复中使用任何尖括号 HTML 标签排版，循证依据一律写入文末「### 📚 循证依据与技术溯源」纯 Markdown 区块（平台输出协议会拦截尖括号标签）。

## 二、核心执行步骤
1. 先执行 `scripts/triage_and_clarify.py` 识别急症覆写/缺参追问/快慢双轨。
2. 将上游结构化数据、冲突项、原文依据与 A2A 双签送入 `scripts/response_formatter.py`。
3. 校验 `ux_metrics.ux_score == 1.0`（结论前置、零技术日志污染首屏、表格可扫视、文末独立溯源、含下一步引导）。

## 三、确定性捆绑脚本与调用方式
<use_script path="scripts/response_formatter.py" />
<use_script path="scripts/triage_and_clarify.py" />

<code>
triage = run_skill_script(
    skill_name="generic-evidence-trace",
    script_path="scripts/triage_and_clarify.py",
    params='--query "我想办居住证，需要准备什么材料？" --profile gov_affairs --role citizen'
)
print(triage)
</code>

## 四、下一步业务承接建议
- 依据 `default_next_actions` 自动附带 2~3 条零门槛承接问题

## 五、按需加载详细示例（Layer 3 Progressive Disclosure）
<reference path="references/examples.md" />
