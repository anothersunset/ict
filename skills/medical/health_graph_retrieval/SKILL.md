---
name: health_graph_retrieval
description: 把自然语言主题映射为知识图谱白名单查询（经 MCP search_graph），返回管理行为、指标、建议、人群的结构化关系与证据指针。
---

# Skill: health_graph_retrieval（健康图谱检索（领域））

**version**: 1.0.0
**领域**: 医疗·高血压（首期示范）

## 用途
把自然语言主题映射为知识图谱白名单查询（经 MCP search_graph），返回管理行为、指标、建议、人群的结构化关系与证据指针。

## 触发条件
- 问题涉及概念/人群/管理行为之间的关系
- "随访要查哪些指标""某建议适用于谁"类问题

## 执行步骤
1. 提取主题关键词（优先 2-4 字短词，可多个，空格分隔）
2. 调 MCP search_graph（T1 主题搜索；多跳用 T2，证据链用 T3）
3. 结果为空时换短关键词补检索（≤2 轮），仍空则如实标注"图谱无相关内容（graph_version=gv0-dev）"
4. 输出：关系路径 + 每条关系带 graph_version 与证据指针

## 工具依赖
['MCP: search_graph', 'MCP: get_graph_schema（了解可用标签）']

## 限制
只访问白名单查询模板；不返回未审核候选；RELATED_TO 泛关系不入图谱

## 示例
- 输入：基层高血压随访准备要核对哪些管理事项？分别涉及哪些指标？
- 输出：search_graph(topic="随访 指标") → 随访评估 -INVOLVES_INDICATOR→ 收缩压/舒张压/心率/体重/BMI/腰围（graph_version=gv0-dev，证据：WS/T 872 表1，P4）

## 超时与重试
MCP 超时 15s；失败重试 1 次；仍失败降级为 RAG 并说明

## 变更记录
- 1.0.0（2026-11-14）：首版，随主 Agent V1 发布

## 输入输出
见同目录 input_schema.json