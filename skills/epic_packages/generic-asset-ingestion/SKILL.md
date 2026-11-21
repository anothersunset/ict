---
name: generic-asset-ingestion
description: 跨行业通用资产接入骨架（由 domain_profile.yaml 驱动）。将 PDF/Word/表格/扫描图登记为带唯一 asset_id 与 SHA-256 指纹的受控资产，执行块级二级哈希 Diff（ADDED/MODIFIED/UNCHANGED/DEPRECATED），跳过未变内容大幅省算（实测省算 86.19%）。
tags:
  - generic
  - multimodal
  - delta-ingest
  - domain-profile
  - epic-skill
---

# 通用·多模态资产增量接入与变更检测 (`generic-asset-ingestion`)

> **体系版本**：EPIC-Skill v2.0（双向渐进式披露 · Nexent v2.7.0 原生合规包） | **分组**：`generic` | **类型**：`agent_skill`

## 一、EPIC 交互体验契约（Interaction Contract）
- **安全覆写（Safety Override）**：大 PDF 自动执行页型路由与乱码前置检测，拒绝脏文字层污染知识库。
- **缺参前置分诊（Clarify-First）**：自动从 `domain_profile.yaml` 读取允许文件类型、跳过章节（前言/参考文献）与资产编号规则。
- **分级人工确认门（HITL Gate）**：解析报告与跳过块比例强制落盘 `metadata_manifest.json`，便于审计追溯。
- **倒金字塔呈现规范**：严禁在正文首行输出 `graph_version` 或 `返回 0 条` 等后台日志；按「🎯 核心结论 → 📋 结构化表格/勾选卡 → ⚖️ 冲突并列（如有）→ 📚 文末循证依据（纯 Markdown 区块） → 👉 下一步引导」组织回复。
- **尖括号标签禁令**：严禁在回复中使用任何尖括号 HTML 标签排版，循证依据一律写入文末「### 📚 循证依据与技术溯源」纯 Markdown 区块（平台输出协议会拦截尖括号标签）。

## 二、核心执行步骤
1. 加载指定 `domain_profile` 的 `asset_rules` 与 `ingest_rules`。
2. 计算文件级与块级 SHA-256 哈希，对比 `metadata_manifest.json` 标记 `ADDED/MODIFIED/UNCHANGED/DEPRECATED`。
3. 仅对变更块执行版面解析与页级 VLM/表格路由，输出带页码与 `section_path` 的标准化资产块。

## 三、标准调用与配置参考
```text
# 通过统一 V2 声明式流水线运行 S1 增量接入
# python3 ontology/pipeline_runner.py --profile gov_affairs --from-stage s1_delta_ingest --to-stage s1_delta_ingest
```

## 四、下一步业务承接建议
- 进入通用本体候选抽取（generic-ontology-candidate-builder）

## 五、按需加载详细示例（Layer 3 Progressive Disclosure）
<reference path="references/examples.md" />
