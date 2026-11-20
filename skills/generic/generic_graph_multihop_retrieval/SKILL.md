---
name: generic_graph_multihop_retrieval
description: 通用模板：白名单查询模板上的多跳关系检索（主题/实体/关系类型/最大跳数→路径+节点+来源指针），N-gram 宽匹配兜底。
---

# Skill: generic_graph_multihop_retrieval（通用·图谱多跳检索）

**version**: 1.0.0
**领域**: 通用模板（domain_profile 注入）

## 用途
白名单查询模板上的多跳关系检索：主题/实体/关系类型/最大跳数 → 路径+节点+来源指针；关键词 N-gram 宽匹配兜底。

## 触发条件
- domain_profile.yaml 的 query_templates（Cypher 白名单）、relation_whitelist

## 执行步骤（通用骨架）
关键词提取 → 模板选择 → 参数化查询 → 空结果 N-gram 补偿 → 结构化返回带 graph_version

## 领域配置注入点
domain_profile.yaml 的 query_templates（Cypher 白名单）、relation_whitelist

## 医疗首期实例
随访任务—管理行为—指标—规范—证据路径（T1-T5）

## 迁移方式
换查询模板与关系白名单即可；MCP 安全架构（参数绑定/只读）原样复用

## 变更记录
- 1.0.0（2026-11-14）：首版，随主 Agent V1 发布

## 输入输出
见同目录 input_schema.json