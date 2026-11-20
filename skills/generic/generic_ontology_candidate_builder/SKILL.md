---
name: generic_ontology_candidate_builder
description: 通用模板：从资产集合按领域 schema 抽取实体/关系/属性候选，带逐字引文+定位+置信度；术语归一用领域种子词表。
---

# Skill: generic_ontology_candidate_builder（通用·本体候选构建）

**version**: 1.0.0
**领域**: 通用模板（domain_profile 注入）

## 用途
从资产集合按领域 schema 抽取实体/关系/属性候选，带逐字引文+定位+置信度；术语归一用领域种子词表。

## 触发条件
- domain_profile.yaml 的 ontology_schema、term_seed、safety_rules、类判定要点

## 执行步骤（通用骨架）
解析 chunk 化 → schema 约束提示词抽取 → 术语归一 → 规则校验（引文/domain-range/安全）→ 审核队列

## 领域配置注入点
domain_profile.yaml 的 ontology_schema、term_seed、safety_rules、类判定要点

## 医疗首期实例
HealthIndicator/ManagementAction/Recommendation/OrgRequirement 候选 + QUOTE-VERIFIABLE 校验

## 迁移方式
换 ontology schema、词表、安全红线即迁移；流程与校验器骨架不变

## 变更记录
- 1.0.0（2026-11-14）：首版，随主 Agent V1 发布

## 输入输出
见同目录 input_schema.json