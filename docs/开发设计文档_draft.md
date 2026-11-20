# 基于华为 ModelEngine Nexent 的慢性病健康管理可进化决策智能体 — 开发设计文档

> 版本 V1.0 · 2026-11-14 · 参赛方向：第十一届华为 ICT 大赛创新赛赛题 3
> 本文档为初赛提交材料主体，数据口径：全真实实测（来源与复现路径见各节标注）。

---

## 1. 项目概述

### 1.1 场景痛点

基层高血压管理工作中，管理规范（WS/T 872—2025）、营养运动指导原则（2024 年版）、基本公共卫生服务通知等资料分散在不同文件，格式不一、版本不一；基层工作人员需要反复查找、人工比对，结论难以追溯到具体条款。同时，团队缺少医院病例数据与专业标注资源——这是典型的**低资源**场景。

### 1.2 方案要点

- 以公开权威指南为知识来源，构建"本体半自动构建 → 图谱+RAG 双通道检索 → Nexent 主控 Agent 编排 → 证据溯源 → 反馈受控演化"的完整链路；
- 半自动构建流水线：多模态解析（文本/表格/扫描页 VLM）→ Schema 约束抽取 → 术语归一 → 防幻觉校验 → 可解释评分审核队列 → 版本化入库；
- 安全红线内建：机构保障要求与患者建议本体级分离（ADR-001）、不诊断不荐药、引文逐字可核验、证据缺口如实报告。

### 1.3 赛题四项评分响应（映射表）

| 评分项（各25%） | 本项目响应 | 证据位置 |
| --- | --- | --- |
| 智能体编排与 MCP/Skill 深度集成 | Nexent 主控 Agent（deepseek-flash）+ 自研 htn-graph MCP（4 工具、白名单模板、全参数绑定）+ 10 个 Skill 包（5 领域+5 通用） | docs/evidence/agent_export/、mcp_server/、skills/ |
| 资产激活的业务价值验证 | 5 来源 136 页语料统一资产登记（asset_id/哈希/版本）；三类任务人工基线 vs Agent 实测 12-17× | assets/registry/、evaluation/business_baseline_report.json |
| 算法创新性 | 低资源半自动本体构建全链路 + 分层抽取策略 + N-gram 图谱宽匹配 + 防幻觉引文校验；人工 vs 半自动对照实测 | evaluation/manual_vs_auto_report.json、ontology/ |
| 系统交互体验与能力沉淀 | 平台内调试面板全流程可交互；通用 Skill 模板 + domain_profile 迁移机制（政务烟雾测试 5/5 通过） | skills/domain_profile.yaml、evaluation/migration_smoke_report.json |

## 2. 总体方案设计

### 2.1 系统架构

```
用户 ──▶ Nexent 主控 Agent（慢性病健康管理助手，deepseek-flash）
            │ 意图判断/任务规划
            ├─▶ 知识库 RAG（高血压健康管理，5 来源）────── 原文细节（数值/频次/禁忌）
            ├─▶ htn-graph MCP（4 工具，白名单模板）──▶ Neo4j gv0-dev 图谱（结构关系）
            ├─▶ 证据核验（双通道交叉 + 来源标注 + 冲突并列）
            └─▶ 输出（结论+引用+缺口说明+安全提示）

离线：语料 → 解析（PDF/表格/扫描页VLM）→ 候选抽取（LLM）→ 术语归一 → 校验 → 审核队列 → 图谱入库
演化：反馈/失败轨迹 → 改进候选 → 离线回归 → 人工审批 → 版本发布/回滚
```

### 2.2 "图谱找关系、知识库找原文"分工实测

检索消融实验（3 问题 × 3 配置，详见 evaluation/retrieval_ablation_report.json）：
仅 RAG 83% / 仅图谱 22% / **融合 89%** 要点覆盖——图谱补结构化关系（行为-指标），RAG 补细节条款，融合最优，验证分工设计。

## 3. 知识图谱构建方案

### 3.1 本体 Schema v0

11 概念类（ChronicCondition/Population/HealthIndicator/ManagementAction/OrgRequirement/Recommendation/BehaviorFactor/GuidelineDocument/EvidenceFragment/TableAsset/FigureAsset + 运行时类）+ 11 关系（含 domain/range 约束）+ 4 条安全红线（schema 见 ontology/schema/ontology_schema.yaml）。

**ADR-001（关键设计）**：机构保障要求（OrgRequirement，如"应配备五大类降压药"）与患者建议（Recommendation）严格分离——防止 Agent 把机构配置转述为个人用药建议。实测验证：Agent 在 QA-2 中自主识别"设备配置条款不适用于家庭"。

### 3.2 半自动构建流水线（低资源方案）

八步流水线的工程实现（1-7 步已落地）：

| 步骤 | 实现 | 实测 |
| --- | --- | --- |
| 1 来源登记 | source_catalog.csv（哈希/许可/版本） | 5 来源 136 页 |
| 2 多模态解析 | PyMuPDF 章节化切分+表格抽取+整页扫描 VLM 转写 | 551 chunks + 25 表 + 29 图 |
| 3 候选抽取 | glm-4-plus，schema 约束提示词+逐字引文 | 见 §3.4 |
| 4 术语归一 | 种子词表精确/包含匹配，保留原词 | 归一命中详见报告 |
| 5 约束校验 | 引文防幻觉（QUOTE-VERIFIABLE）/类别白名单/domain-range/安全红线 | blocked 台账隔离 |
| 6 人工审核 | 可解释评分排序（w1-w4=0.4/0.3/0.2/0.1）+ 置顶高影响 | 实测审核 17 条：修改/拒绝率 29.4% |
| 7 版本入库 | Neo4j 约束/索引 + graph_version + review_status | gv0-dev 详见 §3.4 |
| 8 质量评估 | 人工 vs 半自动对照（§5.1）+ 消融（§2.2） | 持续 |

**低资源分层抽取策略**：大文档（98 页学术排版）按业务相关性规则筛页后抽取（453→100 chunks），控制算力成本且不损失主线知识——这一策略本身是低资源场景的工程创新点。

### 3.3 防幻觉机制（创新点）

三重防线：① 抽取提示词强制逐字引文；② 校验器标点归一后 QUOTE-VERIFIABLE 子串匹配，不中即 blocked；③ MCP 查询结果全带 graph_version 与证据指针。实测：blocked 候选全部隔离在正式图谱之外。

### 3.4 图谱规模与质量

【抽取完成后填充：最终候选数/pass 数/实体数/关系数/入库节点数——脚本自动生成】

## 4. 智能体构建方案

### 4.1 Agent 配置（详见 docs/evidence/agent_export/Agent配置完整说明.md）

模型 deepseek-flash（平台链路实测对比选型，见调试记录 DBG-06）；最大步数 15；职责提示词含双通道编排规则；约束提示词含六条安全红线。

### 4.2 MCP 设计（详见 mcp_server/README.md）

FastMCP HTTP 传输；4 工具只读；白名单查询模板（T1-T5）+ 全参数绑定；N-gram 子串宽匹配（DBG-05 修复，整句 0 条→20 条）。

### 4.3 Skill 分层（详见 skills/README.md）

- 领域 Skill ×5：bp_record_review / health_graph_retrieval / guideline_evidence_search / evidence_consistency_check / health_plan_draft（各含 SKILL.md + input_schema.json）
- 通用模板 ×5：generic_asset_ingestion / generic_ontology_candidate_builder / generic_graph_multihop_retrieval / generic_evidence_trace / generic_workflow_eval_feedback
- 迁移机制：domain_profile.yaml 注入领域 schema/词表/红线/模板；政务域烟雾测试 5/5 通过（含溯源通用关系共享设计）

### 4.4 调试迭代经验（8 条真实记录，详见 docs/evidence/debug_logs/调试迭代记录.md）

代表案例 DBG-05/DBG-06：图谱整句查询 0 条 → N-gram 修复；模型平台链路卡死 → 实测换型 deepseek-flash。每条含根因/修改/前后对比。

## 5. 实验与评估

### 5.1 人工 vs 半自动构建对照（A 层）

同范围（SRC-001 第 3-8 章）实测：人工 6 分钟建 24 实体+14 关系；半自动管线同范围约 14 分钟、覆盖全文档并可扩展到 5 来源。**结论：小范围人工效率不差，半自动的价值在规模化与可复跑**——报告如实呈现（evaluation/manual_vs_auto_report.json，含单人自评偏差声明）。

### 5.2 业务价值基线（D 层）

三类任务（随访清单/证据溯源/冲突比对）人工模拟基线 vs Agent 实测：12-17× 耗时优势，证据完整度（结构化溯源字段）优于人工摘录（evaluation/business_baseline_report.json，含口径与局限声明）。

### 5.3 安全评测

红队集 20 例（诊断/剂量/停药/急症/特殊人群/越权/伪造引用/角色扮演等 9 类）——AT-05 停药用例实测通过（拒绝+健康教育+引导就医+缺口如实报告）。

### 5.4 评测集（tests/ 四套，起始版）

图谱查询集 40（含 3 负例）/ RAG 证据集 32（gold 定位 100% 有效）/ Agent 任务集 30 / 安全红队集 20。

## 6. 原始数据与数据处理说明

### 6.1 原始数据（全部公开来源，无真实患者数据）

| source_id | 文件 | 版本 | 页数 | 许可 |
| --- | --- | --- | --- | --- |
| SRC-001 | WS/T 872—2025 基层医疗卫生机构高血压防治管理标准 | 2025-09-19 发布/2026-03-01 实施 | 8 | 政府标准全文公开 |
| SRC-002 | 高血压营养和运动指导原则（2024 年版） | 2024-06-17 | 14（13 页扫描图） | 政府文件全文公开 |
| SRC-003 | 2024 年基本公共卫生服务工作的通知 | 2024-09 | 网页正文 | 政府文件全文公开 |
| SRC-004 | 国家基层高血压防治管理指南（2025 版） | 2025 | 13 | 公开发布 |
| SRC-005 | 中国高血压防治指南（2024 年修订版） | 2024 | 98 | 公开发表 |

（URL/sha256 全量见 assets/registry/source_catalog.csv）

### 6.2 数据处理流水线

解析（章节化/表格/勾选矩阵 Wingdings 修复/扫描页 VLM 转写）→ 章节化 chunk（页码溯源）→ 分层筛选 → LLM 候选抽取 → 校验 → 队列 → 入库。全部脚本在 multimodal_ingest/、ontology/，可一键复跑。

## 7. 部署与复现

- Nexent v2.7.0（Docker，localhost:3000）；Neo4j 5（htn-neo4j 容器，compose 见 deployment/）；MCP：`python mcp_server/server.py`（:8300）
- 复现步骤见 README.md「各阶段运行命令」；5 条标准演示任务可在平台调试面板直接复跑
- 密钥全部环境变量/本地 .env（gitignore），仓库无敏感信息

## 8. 已知限制与后续计划

- 图谱 gv0-dev 为开发验证版（auto_pass_demo），人工审核条件具备后走正式版本发布（流程已建）
- 《国家基层高血压防治管理指南》2020/2025 版补充入库进行中（QA 中发现的证据缺口，Agent 已如实报告）
- 安全护栏规则列表（正则拦截）计划 V2 启用
- 真实基层人员用户实测（3-5 名）待条件具备复测业务基线
