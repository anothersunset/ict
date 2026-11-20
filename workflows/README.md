# Workflow 编排仓库（任务书 4.2 / 7.6 / 评分项"检索-推理双驱动协同执行流"）

## 已实测编排

| Workflow | 场景 | 编排模式覆盖 | 实测结果 |
| --- | --- | --- | --- |
| [plan_draft_workflow.yaml](plan_draft_workflow.yaml) | UC-03 管理计划草案 | 顺序/并行/条件门控/人工确认 | **72.54s 端到端跑通**，7 步全轨迹落盘（orchestration_trace.json） |

实测要点（2026-11-14，详见 evaluation/skill_orchestration_report.json）：
- s1 记录整理（deepseek-flash 结构化）：14 次测量统计正确（收缩压均值 142/最高 150）
- s2 **双通道并行**（ThreadPool 真并行）：图谱 20 条 + 原文 10 条
- s3 交叉核验：判定"互补"并如实列出 gap（图谱引用的证据片段超出 KB 检索范围——通道互补性的真实发现）
- s4 条件门控：证据充分放行（不足时回补检索 ≤2 轮）
- s6 人工确认门：草案标记"需专业人员确认"

## 模板沉淀（复用同一执行器 orchestrator.py）

| Workflow | 场景 | 与已实测编排的关系 |
| --- | --- | --- |
| [followup_check_workflow.yaml](followup_check_workflow.yaml) | UC-08 随访准备核对 | 复用 plan_draft 的双通道+核验骨架，前置 T2 多跳模板 |
| [conflict_check_workflow.yaml](conflict_check_workflow.yaml) | UC-05 跨文档冲突核对 | 双源并行 + 冲突不合并 + 版本标注（任务书 8.1） |

## 执行器

[orchestrator.py](orchestrator.py)：读 YAML 编排定义 → 逐步执行 → 轨迹逐条落盘。
步骤类型：`llm_structured` / `llm_cross_check` / `llm_generate`（DeepSeek 官方 deepseek-flash，与平台 Agent 同模型）、
`mcp_search`（进程内调用 htn-graph 工具函数，与远程同实现）、`local_rag`（本地 chunk 检索，模拟平台 RAG 召回层）。
编排模式：sequential / parallel_group（真并行）/ conditional（条件门控+重试上限）/ human_confirm。

## 与 Skill 包的映射

五个领域 Skill（skills/medical/）全部有编排落点；通用模板（skills/generic/）与执行器骨架对应关系：
- generic_graph_multihop_retrieval → orchestrator 的 mcp_search 步骤类型
- generic_evidence_trace → llm_cross_check 步骤类型 + 轨迹溯源字段
- generic_workflow_eval_feedback → 轨迹文件本身（orchestration_trace.json 即反馈输入）

迁移：换 domain_profile.yaml（schema/词表/红线/模板）+ 新 workflow YAML，执行器零改动。
