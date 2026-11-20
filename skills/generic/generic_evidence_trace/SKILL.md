---
name: generic_evidence_trace
description: 通用模板：把候选结论绑定到图谱路径+原文片段+文档位置+版本的证据包，支撑决策链溯源与冲突并列呈现。
---

# Skill: generic_evidence_trace（通用·证据溯源）

**version**: 1.0.0
**领域**: 通用模板（domain_profile 注入）

## 用途
把候选结论绑定到"图谱路径+原文片段+文档位置+版本"的证据包（evidence bundle），支撑决策链溯源与冲突并列呈现。

## 触发条件
- domain_profile.yaml 的来源等级、引用格式、冲突策略

## 执行步骤（通用骨架）
结论分解 → 图谱路径取证 → 原文 chunk 取证 → 组装 evidence bundle → 冲突检测并列呈现

## 领域配置注入点
domain_profile.yaml 的来源等级、引用格式、冲突策略

## 医疗首期实例
结论→WS/T 872 表1 原文→P4 chunk；两来源冲突并列

## 迁移方式
换引用格式与冲突策略；溯源结构（结论→路径→片段→文档→版本）不变

## 变更记录
- 1.0.0（2026-11-14）：首版，随主 Agent V1 发布

## 输入输出
见同目录 input_schema.json