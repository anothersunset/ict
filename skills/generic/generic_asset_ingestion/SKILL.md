---
name: generic_asset_ingestion
description: 通用模板：把文件/表格/图片类原始资料登记为带唯一 asset_id 的资产卡片（来源元数据、哈希去重、父子关系、解析状态）。
---

# Skill: generic_asset_ingestion（通用·资产接入登记）

**version**: 1.0.0
**领域**: 通用模板（domain_profile 注入）

## 用途
把文件/表格/图片类原始资料登记为带唯一 asset_id 的资产卡片：来源元数据、哈希去重、父子资产关系、解析状态。

## 触发条件
- domain_profile.yaml 的 allowed_file_types、metadata_schema、asset_id 规则

## 执行步骤（通用骨架）
登记来源 → 哈希去重 → 解析（文本/表格/图）→ 生成 asset_id 与资产卡片 → 挂父子关系

## 领域配置注入点
domain_profile.yaml 的 allowed_file_types、metadata_schema、asset_id 规则

## 医疗首期实例
高血压指南 PDF/指标表/流程图 → HTN-STD-2025-DOC-0001-P004-T01 等

## 迁移方式
替换允许文件类型、元数据 schema、asset_id 前缀规则即可迁移到政务/制造

## 变更记录
- 1.0.0（2026-11-14）：首版，随主 Agent V1 发布

## 输入输出
见同目录 input_schema.json