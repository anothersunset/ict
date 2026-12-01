---
name: health-plan-draft
description: 当用户请求制定“下周健康管理计划 / 7天非药物行为方案 / 控盐运动安排”时激活。严格执行 Slot-First 分诊（缺关键血压/人群前提先抛 ≤3 题轻选项，拒绝盲跑 80 秒）→ 确定性数据整理 → 图谱+原文双通道并行检索 → 交叉核验 → 独立 A2A 双签 → 显性人工确认门。
tags:
  - medical
  - plan-draft
  - hitl
  - a2a-signoff
  - epic-skill
---

# 循证 7 天非药物健康管理计划草案 (`health-plan-draft`)

> **体系版本**：EPIC-Skill v2.0（双向渐进式披露 · Nexent v2.7.0 原生合规包） | **分组**：`medical` | **类型**：`agent_with_script`

## 一、EPIC 交互体验契约（Interaction Contract）
- **安全覆写（Safety Override）**：先跑本地沙箱脚本 `triage_and_clarify.py`（纯标准库零依赖）：若存在急症症状或血压 ≥180/110，立刻中断计划生成并提示立即就医（严禁给出运动安排）。
- **缺参前置分诊（Clarify-First）**：若缺少近期血压范围与人群/合并症特征，先抛出 ≤3 道选择题让用户点选，严禁信息不明就盲跑生成长文。
- **分级人工确认门（HITL Gate）**：强人工确认门（HITL）：任何管理计划均标记为“非药物行为草案”，必须附运动禁忌红线并要求用户/随访医生确认后方可执行。
- **倒金字塔呈现规范**：严禁在正文首行输出 `graph_version` 或 `返回 0 条` 等后台日志；按「🎯 核心结论 → 📋 结构化表格/勾选卡 → ⚖️ 冲突并列（如有）→ 📚 文末循证依据（纯 Markdown 区块） → 👉 下一步引导」组织回复。
- **尖括号标签禁令**：严禁在回复中使用任何尖括号 HTML 标签排版，循证依据一律写入文末「### 📚 循证依据与技术溯源」纯 Markdown 区块（平台输出协议会拦截尖括号标签）。

## 二、核心执行步骤
1. 调用本地沙箱脚本 `scripts/triage_and_clarify.py`（`params` 传 CLI 字符串，如 `--query "..." --profile medical --role patient`）执行槽位前置分诊：安全覆写立刻直出；缺关键槽位先返 ≤3 题轻量选项。
2. 若用户提供血压记录或 CSV，调用本地沙箱脚本 `scripts/bp_record_analyzer.py` 完成毫秒级确定性统计。
3. 并行触发 **Nexent 原生工具** 完成双通道证据检索：直接调用原生 MCP 工具 `search_graph` / `compare_guideline_versions` 查图谱与冲突 + 调用 `knowledge_base_search` 查权威指南原文（严禁在断网沙箱脚本中发起 HTTP）。
4. 生成逐条带来源的 7 天非药物行为表格草案，**直接委派已挂载的外部协作 A2A 智能体 `htn_clinical_evidence_auditor`** 完成 6 维独立安全双签（若未挂载则按 6 维清单自检并在文末如实说明），最后按倒金字塔 4 层规范输出。

## 三、确定性捆绑脚本与调用方式
<use_script path="scripts/triage_and_clarify.py" />
<use_script path="scripts/bp_record_analyzer.py" />
<use_script path="scripts/chronic_exam_analyzer.py" />
<use_script path="scripts/msk_bone_rheum_analyzer.py" />
<use_script path="scripts/response_formatter.py" />

<code>
# 1) 沙箱内确定性分诊（纯标准库零依赖，params 必须为 CLI 字符串）
triage = run_skill_script(
    skill_name="health-plan-draft",
    script_path="scripts/triage_and_clarify.py",
    params='--query "帮我制定下周高血压非药物计划，一般成人无基础病，近期血压142/89，重点控盐和运动" --profile medical --role patient'
)
print(triage)
# 2) 双通道检索直接调用原生工具（勿用沙箱脚本发 HTTP）：
#    graph_res = search_graph(topic="限盐 运动 随访", query_template_id="T1_search_by_topic", limit=20)
#    kb_res = knowledge_base_search(query="高血压 控盐 5g 安全运动 抗阻 禁忌")
# 3) 独立双签直接调用已挂载的外部 A2A 协作智能体 htn_clinical_evidence_auditor
</code>

## 四、下一步业务承接建议
- 在 Nexent 中设置每周五定时提醒复盘本周血压打卡
- 将计划导出携带至下次社区随访请医生复核

## 五、按需加载详细示例（Layer 3 Progressive Disclosure）
<reference path="references/examples.md" />
