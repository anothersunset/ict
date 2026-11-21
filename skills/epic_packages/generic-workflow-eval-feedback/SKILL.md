---
name: generic-workflow-eval-feedback
description: 借鉴 CMU/MIT《Agent Workflow Memory (AWM)》与受控演化理念：自动解析工作流执行轨迹中的 0 命中、条件回跳、冲突捕获、A2A 拦截与人工修订信号，去例化提炼可复用改进候选并幂等写入待审演化队列，绝不绕过门禁静默改写线上系统。
tags:
  - generic
  - awm-feedback
  - governed-evolution
  - observability
  - epic-skill
---

# 通用·受控工作流轨迹归因与经验回流 (`generic-workflow-eval-feedback`)

> **体系版本**：EPIC-Skill v2.0（双向渐进式披露 · Nexent v2.7.0 原生合规包） | **分组**：`generic` | **类型**：`agent_with_script`

## 一、EPIC 交互体验契约（Interaction Contract）
- **安全覆写（Safety Override）**：强制 `auto_apply=false`：所有归纳出的模板/知识优化项必须进入审核与 CI/CD 回归门禁。
- **缺参前置分诊（Clarify-First）**：自动按 SHA-256 内容指纹幂等去重，防止同一高频缺口刷爆审核队列。
- **分级人工确认门（HITL Gate）**：改进候选标注 `review_status=pending` 与精确修改目标文件，交由知识维护员批量审批。
- **倒金字塔呈现规范**：严禁在正文首行输出 `graph_version` 或 `返回 0 条` 等后台日志；按「🎯 核心结论 → 📋 结构化表格/勾选卡 → ⚖️ 冲突并列（如有）→ 📚 文末循证依据（纯 Markdown 区块） → 👉 下一步引导」组织回复。
- **尖括号标签禁令**：严禁在回复中使用任何尖括号 HTML 标签排版，循证依据一律写入文末「### 📚 循证依据与技术溯源」纯 Markdown 区块（平台输出协议会拦截尖括号标签）。

## 二、核心执行步骤
1. 读取单次工作流执行轨迹 JSON（含步骤状态、检索计数、重试记录与人工确认意见）。
2. 调用 `scripts/feedback_collector.py` 执行 5 类自动归因（知识缺口 / 重试优化 / 人工修订信号 / 安全拦截 / 冲突巩固）。
3. 幂等写入 `workflows/feedback_queue.jsonl`，等待受控演化门禁审批。

## 三、确定性捆绑脚本与调用方式
<use_script path="scripts/feedback_collector.py" />

<code>
res = run_skill_script(
    skill_name="generic-workflow-eval-feedback",
    script_path="scripts/feedback_collector.py",
    params='--trace-json "{\"workflow\":\"plan_draft\",\"steps\":[]}"'
)
print(res)
</code>

## 四、下一步业务承接建议
- 将已批准的知识缺口候选送入 `ontology/pipeline_runner.py` 开启增量构建

## 五、按需加载详细示例（Layer 3 Progressive Disclosure）
<reference path="references/examples.md" />
