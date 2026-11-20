# 多租户与 A2A：开源项目/论文借鉴 → Nexent 落地对照（2026-11-20）

> 调研范围：A2A 协议生态、多租户数据隔离主流模式、LLM 多智能体论文（2025-2026）。
> 结论用途：把外部成熟做法映射到本项目的可实施项，标注状态（已做/待做/不引入）。
> 配套：方案 V2.0（docs/多租户与A2A慢性病健康管理系统开发实施方案_V2.0.docx）、
> 实测证据（docs/evidence/multi_tenant_a2a_evidence.md）。

## 一、A2A 生态：协议与项目

### 1.1 协议治理与核心概念

| 事实 | 来源 |
| --- | --- |
| Google 2025-06 将 A2A 捐给 Linux Foundation（Agent2Agent Foundation），Apache 2.0，150+ 组织 | linuxfoundation.org |
| Agent Card 发现：`/.well-known/agent.json`（Nexent 实现为 agent-card.json），描述能力、技能、端点、**认证要求** | a2a-protocol.org/latest |
| **Task 是核心动作单元**：身份 + 状态 + **artifacts（结果）** + 消息历史；**9 种任务状态**（submitted/working/input-required/completed/failed/canceled 等）+ 状态迁移规则 | a2a-protocol.org/specification |
| 长任务经 SSE `TaskStatusUpdateEvent` 流式推进，支持 webhook/回调 | agent2agent.info/docs/concepts/task |
| MCP 管"agent→工具/数据"，A2A 管"agent→agent"，互补不竞争 | a2a-protocol.org |

### 1.2 值得直接借鉴的开源项目

| 项目 | 数据/场景处理方式 | 对本项目的落地 |
| --- | --- | --- |
| **a2aproject/a2a-samples**（官方样例库） | 含**医疗多智能体协作示例**（跨框架、经 A2A Python SDK 组网）：患者任务拆给不同专科 agent，数据以 task/artifact 传递、不共享内存 | **直接同构于本方案"主控+专科子Agent"**。落地：外部审核 Agent（方案 5.2）用 a2a-python SDK 实现时，按其数据契约传 artifact（脱敏摘要+证据引用），不传原文病历 |
| **a2aproject/a2a-python**（官方 SDK） | Server 化封装：Agent Card 暴露、task 生命周期管理、SSE 流式 | 外部证据审核 Agent 的实现骨架首选（替代手写 FastAPI 协议层） |
| Awesome A2A（官方讨论区 #97） | 收录各语言实现与"结构化协商/承诺"模式 | 关注协商模式：agent 间任务委派带"能力确认"再执行，防越权委派 |

### 1.3 已落地验证（本次实测对照）

| A2A 规范概念 | Nexent v2.7.0 实测 |
| --- | --- |
| Agent Card 公开发现 | ✅ `agent-card.json` HTTP 200 无需认证 |
| 认证要求在 Card 中声明 | ✅ 调用侧 Bearer API Key（Card 内 auth 字段未细验，待补） |
| SendMessage / Tasks | ✅ message:send 双协议 200；`tasks/{task_id}` 未实测（待补一发 GetTask） |
| 9 状态生命周期 | ⚠️ Nexent 未暴露完整状态机（同步 send 直接回最终消息）；长任务用 message:stream |
| artifacts 传结果 | ⚠️ Nexent 返回 parts（text/data），未见 artifacts 字段——版本实现差异 |

## 二、多租户数据隔离：主流模式（"怎么处理数据"）

### 2.1 社区共识架构（三层纵深防御）

1. **身份透传链**：JWT/会话身份从 UI → 编排 → 工具 → DB 全链携带
   （AWS 三层架构：前端登录身份一路传到数据层）——**与 Nexent MCP 工具身份透传机制（inputSchema 约定字段自动注入）完全同构** ✅ 已在方案 B-3 规划。
2. **数据库层 RLS 兜底**：CockroachDB 观点——RLS 让租户访问控制成为"数据自身的属性"而非应用层承诺；
   "AI agent 不能被信任自己执行权限，服务端 RLS 必须在任何查询前隔离租户"。
   → **方案 V2.0 的 PostgreSQL 5 表 + RLS 设计正确且是主流**，答辩口径可引"业界共识=数据库层兜底"。
3. **向量库层确定性隔离**：多租户 RAG 必须在 vector DB 层做 namespace + JWT 隔离，**绝不依赖 LLM 自律**。
   → Nexent 每知识库独立 ES 索引天然具备；待做：跨租户检索隔离探针（安宁租户用户检索不到主租户索引，与 agent 零可见同源，预期通过）。

### 2.2 平台产品的隔离现实（校准预期）

| 平台 | 默认隔离 | 硬隔离 |
| --- | --- | --- |
| Dify | workspace **协作型**共享（成员互见资源） | 企业版授权 |
| Langfuse | project 作用域应用层隔离 | 自部署/独立实例 |
| **Nexent v2.7.0**（实测） | 租户间硬隔离（跨租户零可见 ✅）；**租户内组过滤不完整**（agent 列表全量可见） | 同上模式：组授权对普通用户不生效（版本差异已记录） |

→ **与 Dify/Langfuse 的"默认协作、硬隔离付费"是同一行业现实**。答辩被问"为什么组过滤不完整"时的标准答案：
"主流平台（Dify/Langfuse）同样默认协作型共享，硬隔离依赖企业能力；我们用**租户间硬隔离 + 服务端透传鉴权**补齐关键安全面"。

### 2.3 细粒度授权（OpenFGA / Zanzibar）

- OpenFGA（CNCF，Zanzibar 论文血统）：关系型授权（user→relation→object），有官方"Authorization for Agents"模式文档；
  Auth0 实战文：FGA 过滤 RAG 检索结果，防 agent 泄露用户无权看的文档。
- **判断：本期不引入**（新增组件重）。借鉴其模型：MCP 工具内过滤按"用户→组→资源"三元组写过滤逻辑即可
  （等价于 FGA 的简化子集），B-3 透传字段（user_groups/tenant_id）已具备输入。

## 三、论文（可信与互操作视角）

| 论文 | 核心内容 | 对本项目 |
| --- | --- | --- |
| **A Communication-Centric Survey of LLM-Based MAS**（arXiv:2502.14321） | 以通信为中心综述多智能体系统：拓扑、协议、消息结构 | 答辩"为什么 A2A 而不是自定义 RPC"的学术支撑；引用其通信拓扑分类给主控路由定性 |
| **TrustAgent: A Survey on Trustworthy LLM Agents**（github.com/Ymm-cll/TrustAgent） | 威胁分类（注入、越权、幻觉链式放大）+ 对策 + 评测 | 红队 20 条的**扩展框架**：按其威胁分类补多租户越权、委派注入两类用例 |
| TRiSM for Agentic AI（Trust/Risk/Security Management 综述） | 多智能体的信任风险管理分层 | 护栏（已配）+ RLS + 审计 = TRiSM 分层的具体化，答辩可引 |
| LLM Agents Security Duality（Springer, AI Review 2026） | 自进化 agent 的安全对偶 | "可进化闭环"（方案第 10 章）的安全性论据：进化必须受控 |
| 行业空白 | **"tenant isolation"在 agent 学术界非热词**，集中在系统安全文献（沙箱、执行隔离） | 说明我们做的"医疗多租户 + agent 隔离实测"有**材料差异化价值**——学术综述没覆盖的实操证据 |

## 四、落地实施项（对照状态）

| # | 实施项 | 依据 | 状态 |
| --- | --- | --- | --- |
| L1 | A2A Task 生命周期补验：`GET tasks/{task_id}` 实测（GetTask） | 1.1/1.3 表 | **本次补测** ✅/❌ 见文末 |
| L2 | 外部审核 Agent 改用 a2a-python SDK 骨架，数据契约按 artifact+脱敏摘要（a2a-samples 医疗示例同构） | 1.2 | 待做（方案 5.2 实施时） |
| L3 | PostgreSQL RLS 设计保留并在文档标注"业界共识=数据库层兜底"（引 CockroachDB/AWS 模式） | 2.1 | 方案 V2.0 已含 RLS，补引用即可 |
| L4 | 跨租户检索隔离探针：安宁租户用户对主租户 ES 索引检索（预期空） | 2.1 | 待做（10 分钟，与 B-2 复验合并） |
| L5 | MCP 工具内按"用户→组→资源"过滤（FGA 简化子集），不引入 OpenFGA | 2.3 | 待做（B-3，半天） |
| L6 | 红队用例按 TrustAgent 威胁分类扩展：+多租户越权、+委派注入 | 三 | 待做（红队 20→28 条） |
| L7 | 不引入：Dify 式企业版隔离（平台能力，非自建）、OpenFGA、独立沙箱 | 2.2/2.3 | 决策：不做 |

## 五、一句话总结

**外部世界的共识 = 我们已经踩对的路线**：身份全链透传（Nexent 原生）、数据库 RLS 兜底（方案已设计）、向量层确定性隔离（ES 每库独立索引）、agent 互操作走标准协议不造轮子（A2A 已打通）。差异化机会 = 学术界没做的"医疗多租户 agent 隔离实测证据"，恰好是我们手里最硬的答辩牌。

---

## 附：L1 补测结果（2026-11-20 实测）

**同步 message:send**：不返回 task id（直接回最终 message，顶层仅 message 键）——同步模式无任务生命周期。

**流式 message:stream（SSE）**：事件结构真实存在——
```
data: {"statusUpdate": {"taskId": "simple", "status": {"state": "TASK_STATE_WORKING"}}}
data: {"artifactUpdate": {"taskId": "simple", "artifact": {"parts": [...]}}}
```
- ✅ A2A 规范的 **Task 状态机（TASK_STATE_WORKING）与 artifacts 机制在流式端点真实出现**
- ⚠️ taskId 为常量 "simple"（非唯一 id）——GetTask 按任务追踪不可用，属简化实现
- 答辩口径："流式端点呈现 A2A 规范的状态与 artifacts 骨架；任务级持久追踪为平台简化实现"

**护栏端到端复测口径（同日）**：质控 V5 护栏激活后 A2A 调用（含身份证/手机号输入）HTTP 200 真实执行；
原始值仅出现在执行上下文回显（agent_new_run 含用户输入原文——**护栏未作用于输入段**），最终回答文本
不在 A2A 响应 parts 中（全为执行流 data），输出段脱敏效果无法从该路径直接判定；GLM 限流亦干扰复测。
**直接证据目前止于正则测试预览层（三规则各命中一次、误伤已修）**，端到端证据待平台调试面板复测或限流窗口后重试。
