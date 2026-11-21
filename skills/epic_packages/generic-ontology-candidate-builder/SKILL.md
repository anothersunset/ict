---
name: generic-ontology-candidate-builder
description: 跨行业通用低资源本体半自动化构建骨架（对标 Hofer 2024 七大任务）。按 domain_profile 注入领域 Schema、分级防塌缩词表与安全红线，执行 KG-Aware 三阶段解耦抽取、非对称 OOV 术语自生长、语义指纹审核继承与 P1~P4 高价值决策包压缩（较 V1 压缩 99.11%）。
tags:
  - generic
  - ontology
  - kggen-v2
  - decision-pack
  - epic-skill
---

# 通用·KGGen三阶段本体候选构建与决策包压缩 (`generic-ontology-candidate-builder`)

> **体系版本**：EPIC-Skill v2.0（双向渐进式披露 · Nexent v2.7.0 原生合规包） | **分组**：`generic` | **类型**：`agent_skill`

## 一、EPIC 交互体验契约（Interaction Contract）
- **安全覆写（Safety Override）**：候选域与正式图谱域物理隔离；V1 引文防幻觉与领域安全红线全量硬拦截。
- **缺参前置分诊（Clarify-First）**：从 `domain_profile.yaml` 读取核心类/关系白名单、标准码与审核角色。
- **分级人工确认门（HITL Gate）**：仅输出 P1~P4 高价值决策包送人工审阅（语义指纹跨模型 100% 继承，绝不让专家重复审旧条目）。
- **倒金字塔呈现规范**：严禁在正文首行输出 `graph_version` 或 `返回 0 条` 等后台日志；按「🎯 核心结论 → 📋 结构化表格/勾选卡 → ⚖️ 冲突并列（如有）→ 📚 文末循证依据（纯 Markdown 区块） → 👉 下一步引导」组织回复。
- **尖括号标签禁令**：严禁在回复中使用任何尖括号 HTML 标签排版，循证依据一律写入文末「### 📚 循证依据与技术溯源」纯 Markdown 区块（平台输出协议会拦截尖括号标签）。

## 二、核心执行步骤
1. Stage 1+2：注入活跃图谱 Top-K 锚点执行细粒度实体与封闭端点关系抽取。
2. Stage 3：精确归一 + V1~V6 硬核验 + 迭代图谱聚类精炼 + 非对称 OOV 术语提案。
3. 压缩收敛至 P1~P4 高价值决策包，人审回流并经 PG-Schema 四门禁验证后原子发布。

## 三、标准调用与配置参考
```text
# python3 ontology/pipeline_runner.py --profile medical --from-stage s2_kggen_v2_extract --to-stage s5_decision_review_pack --dry-run
```

## 四、下一步业务承接建议
- 经人审通过后触发 CI/CD 四门禁与增量版本入库

## 五、按需加载详细示例（Layer 3 Progressive Disclosure）
<reference path="references/examples.md" />
