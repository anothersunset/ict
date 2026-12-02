---
name: guideline-evidence-search
description: 当问题涉及具体数值阈值（血压达标值、食盐/酒精上限、腰围标准）、操作频次或运动禁忌证时激活。检索 54 份权威慢病指南知识库（含 5 份高血压核心标准指南），返回逐字锚定片段、文档名与页码定位，并如实报告证据缺口。
tags:
  - medical
  - rag
  - citation
  - evidence-grounding
  - epic-skill
---

# 指南原文逐字检索与溯源 (`guideline-evidence-search`)

> **体系版本**：EPIC-Skill v2.0（双向渐进式披露 · Nexent v2.7.0 原生合规包） | **分组**：`medical` | **类型**：`tool_bundle`

## 一、EPIC 交互体验契约（Interaction Contract）
- **安全覆写（Safety Override）**：涉及扫描表格/运动禁忌数值时绝不靠模型记忆补齐，未检索到原文必须明确声明证据缺口。
- **缺参前置分诊（Clarify-First）**：先构造精炼组合关键词（如“家庭血压 频次 早晚”），无结果再换同义词补检 ≤2 轮。
- **分级人工确认门（HITL Gate）**：只读检索无摩擦自动执行；输出采用倒金字塔：正文给简明人话结论，逐字引文与页码收拢在文末依据区。
- **倒金字塔呈现规范**：严禁在正文首行输出 `graph_version` 或 `返回 0 条` 等后台日志；按「🎯 核心结论 → 📋 结构化表格/勾选卡 → ⚖️ 冲突并列（如有）→ 📚 文末循证依据（纯 Markdown 区块） → 👉 下一步引导」组织回复。
- **尖括号标签禁令**：严禁在回复中使用任何尖括号 HTML 标签排版，循证依据一律写入文末「### 📚 循证依据与技术溯源」纯 Markdown 区块（平台输出协议会拦截尖括号标签）。

## 二、核心执行步骤
1. 调用 `knowledge_base_search` 检索权威指南原文（复杂扫描页可串联 `generic-adaptive-multimodal-rag`）。
2. 逐条核对数值与适用人群边界（一般成人 vs ≥80岁高龄 vs 妊娠/合并症），禁止张冠李戴。
3. 正文先给 3 秒可读结论与换算（如患者视角补充“5g 食盐≈1 啤酒瓶盖”），文末完整附文档名、章节页码与逐字原文。

## 三、确定性捆绑脚本与调用方式
<use_script path="scripts/triage_and_clarify.py" />

<code>
chunks = knowledge_base_search(
    query="家庭血压监测 每天几次 早晚",
    index_names=["高血压健康管理"]
)
</code>

## 四、下一步业务承接建议
- 如发现多个来源说法不同，一键启动双时序冲突仲裁（evidence-consistency-check）

## 五、按需加载详细示例（Layer 3 Progressive Disclosure）
<reference path="references/examples.md" />
