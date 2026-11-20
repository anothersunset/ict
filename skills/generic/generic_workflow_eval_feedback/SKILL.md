---
name: generic_workflow_eval_feedback
description: 通用模板：收集任务轨迹/用户反馈/失败案例，分类为改进候选进入受控演化流程（离线回归→人工审批→版本发布）。
---

# Skill: generic_workflow_eval_feedback（通用·工作流评估反馈）

**version**: 1.0.0
**领域**: 通用模板（domain_profile 注入）

## 用途
收集任务轨迹/用户反馈/失败案例，分类为知识缺口/Skill 失败/引用错误/术语冲突，产出改进候选进入受控演化流程。

## 触发条件
- domain_profile.yaml 的业务 KPI、验收规则、审核角色

## 执行步骤（通用骨架）
轨迹采集 → 问题分类 → 改进候选生成 → 离线回归 → 人工审批 → 版本发布/回滚

## 领域配置注入点
domain_profile.yaml 的业务 KPI、验收规则、审核角色

## 医疗首期实例
知识缺口（缺国家基层指南）→ 补语料候选；DBG-05 查询 0 条 → 模板修复

## 迁移方式
换 KPI 与审核角色；演化闭环（候选→回归→审批→版本）不变

## 变更记录
- 1.0.0（2026-11-14）：首版，随主 Agent V1 发布

## 输入输出
见同目录 input_schema.json