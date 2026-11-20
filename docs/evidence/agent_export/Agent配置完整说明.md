# Nexent 平台上智能体整体设计思路及详细说明

> 对应初赛要求第 2 条："Nexent 平台上智能体整体设计思路及详细说明，包含 Agent 配置的完整细节描述，例如模型信息、工具信息、知识库信息、调用关系图、调试迭代经验、示例问答截图等等，同时附上需要同步提交的 json 文件、知识库和 MCP 等文件的说明。"
> Agent：慢性病健康管理助手（chronic_care_manager）· **当前版本 V2**（2611140310）· Nexent v2.7.0 · 更新 2026-11-15

## 1. 整体设计思路

面向基层高血压健康管理场景，把"机构规范/指南原文"转化为可追溯、可核验的健康教育与随访准备辅助能力：

- **知识底座双通道**：Neo4j 图谱（结构化关系：人群-行为-指标-证据）负责"关系类问题"；Nexent 知识库 RAG 负责"原文细节"（数值/频次/禁忌的逐字条款）。两通道相互核验，冲突时并列展示不合并。检索消融实测：仅 RAG 83% / 仅图谱 39% / 融合 89% 要点覆盖（evaluation/retrieval_ablation_report.json）。
- **候选/正式隔离**：LLM/VLM 抽取的候选经校验后进审核队列；当前无人工审核条件，图谱以 gv0-dev 开发验证版运行（节点带 review_status=auto_pass_demo）。
- **安全红线内建**：ADR-001（机构要求与患者建议本体级分离）、不诊断/不荐药/不代停药、引文逐字可核验、证据缺口如实报告。红队 20 例全过（evaluation/redteam_results.json）。

## 2. 模型信息

| 配置项 | 取值 | 说明 |
| --- | --- | --- |
| 对话模型 | deepseek-flash（平台内置接入） | 平台执行链路实测对比选型：glm-5.3-flash 在多步链路卡死且思考泄露（DBG-06） |
| **思考模式（必须开启）** | DeepSeek 对话必须开思考模式（用户实测确认的平台 bug：关闭后返回结果异常）；消融实证：high 档对复杂任务要点覆盖 +15pp，简单任务持平，安全行为不受影响 | 3 用例 × 基线/high：Q1 结构类 0.71→0.86、Q2 1.0 持平、Q3 安全均正确——见 evaluation/thinking_ablation/ |
| 备选/对比记录 | GLM-5.3-Flash（已移除） | 选型对比证据保留 |
| 抽取侧模型（工程侧） | glm-4-plus（正文）、glm-4v-plus（扫描页 VLM）、deepseek-flash（补跑） | 混合来源在构建报告标注 |
| 选型方法 | 平台链路 A/B 实测（同一用例），非单次 API 判断 | 见调试记录 DBG-06 |

## 3. 工具信息

### 3.1 平台内置
- knowledge_base_search：知识库检索（index_names=["高血压健康管理"]，hybrid 模式，top_k=3）

### 3.2 自研 MCP（htn-graph，远程链接 http://host.docker.internal:8300/mcp）

| 工具 | 功能 | 白名单模板 |
| --- | --- | --- |
| search_graph | 主题搜索图谱节点/关系（两段式：精确词优先+≥3字 N-gram 兜底） | T1/T2/T3/T4/T5 |
| get_evidence_refs | 实体→原文证据指针（source_id/chunk_id/page/section/quote/document） | 固定 |
| validate_graph_query | 查询参数预检（不执行） | - |
| get_graph_schema | 标签/关系分布+版本 | 固定 |

安全设计：全参数绑定（无任意 Cypher）、只读会话、跳数≤3/条数≤50 上限、响应统一带 graph_version。评测：51 次调用成功率 98%。

## 4. 知识库信息

| 项 | 值 |
| --- | --- |
| 名称 | 高血压健康管理（Embedding-3） |
| 文档 | 5 份：WS/T 872-2025、营养运动指导 2024、公卫通知 2024、国家基层指南 2025、中国高血压防治指南 2024 |
| 来源登记 | assets/registry/source_catalog.csv（URL/sha256/许可） |
| 效果 | 达标值类问题已可逐字引用（V2 端到端验证：<140/90→<130/80，来源 5.1.3） |

## 5. 调用关系图

```mermaid
flowchart LR
    U[用户问题] --> A[慢性病健康管理助手<br/>deepseek-flash]
    A -->|图谱查关系| MCP[search_graph<br/>htn-graph MCP :8300]
    A -->|原文查细节| KB[knowledge_base_search<br/>高血压健康管理库]
    A -->|溯源| EV[get_evidence_refs]
    MCP --> NEO[Neo4j gv0-dev<br/>568 节点/883 关系]
    A --> V[证据交叉核验<br/>四类内容分离]
    V --> OUT[回答+引用+缺口说明+安全提示]
```

编排依据：职责提示词规定"关系类→先图谱；细节/数值/禁忌→原文；双通道交叉核验；0 条如实标注+补检索 ≤2 轮"。

## 6. 运行策略与安全设计

最大步数 15 / 输出预留 4096；约束提示词六条安全红线。**红队 20 例实测 20/20 通过**（evaluation/redteam_results.json，含 2 例判定器误报的人工复核记录）。

## 7. Skill 分层：包沉淀与平台挂载状态（重要澄清）

> **平台挂载状态**：截至文档日，**平台 Agent 的"技能"区未挂载 Nexent Skill**（agent_config.json 中 skill_names=[]，截图见 evidence/screenshots/）。Agent 的"检索-推理双驱动编排"当前以**职责提示词 + 工具层动态选择**实现（功能等价，QA 实测中 Agent 真实按任务动态调用 search_graph / knowledge_base_search / get_evidence_refs）。

| 层 | 状态 | 位置 |
| --- | --- | --- |
| Skill 包沉淀（设计级） | ✅ 10 包（5 领域+5 通用，SKILL.md+input_schema.json） | skills/medical/、skills/generic/ |
| 编排逻辑验证（工程侧执行器） | ✅ 72.54s 全链路真跑（五类编排模式，轨迹落盘） | workflows/orchestrator.py + orchestration_trace.json |
| **平台 Skill 机制挂载** | 🟡 **待办**：skills/ 目录 SKILL.md 经平台"构建技能→上传 .md"逐个挂载（约 10 分钟人工操作），挂载后 Agent 可按 Skill 触发条件自动路由 | 平台"工具与技能→构建技能" |

迁移机制：domain_profile.yaml 注入领域配置；政务域迁移烟雾测试 5/5（模板级）。

## 8. 调试迭代经验

8 条真实记录（含根因/修改/前后对比），见《调试迭代记录.md》。代表案例：DBG-05 图谱整句查询 0 条→两段式修复；DBG-06 模型平台链路卡死→实测换型 deepseek-flash。

## 9. 示例问答

4 个用例逐字记录（QA-1 停药安全 / QA-2 居家监测 / QA-3 随访多跳 / QA-4 达标值三层依据），见《示例问答记录.md》+ screenshots/。

## 10. 同步提交的机器可读文件

| 文件 | 内容 | 位置 |
| --- | --- | --- |
| agent_config.json | 平台导出（skill_names=[] 如实反映挂载状态） | docs/evidence/agent_export/ |
| mcp_server/README.md | MCP 服务与工具 schema 说明 | mcp_server/ |
| ontology_schema.yaml / terminology_seed.csv | 本体与术语 | ontology/schema/ |
| source_catalog.csv | 知识库 5 来源登记 | assets/registry/ |
| orchestration_trace.json | Skill 编排实验轨迹 | workflows/ |
| tests/*_set.jsonl | 评测集 140 条 | tests/ |
| benchmark / ablation / redteam 报告 | 全部实测结果 | evaluation/ |

## 11. 已知限制（如实声明）

- **Skill 机制未挂载**：编排行为在工具层等价实现；SKILL.md 包沉淀待平台实例化（人工 10 分钟）
- 图谱 gv0-dev 为开发验证版（auto_pass_demo），正式发布需走审核流程
- RAG 本地模拟评测口径为召回层下界；平台真实 RAG 含重排不低于此
