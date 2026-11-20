# 多租户与 A2A 实践方案 v1.0（2026-11-18）

> **目标**：官方文档两大未涉模块（多租户体系、A2A 协议）全链路实践，产出可答辩的深度集成证据。
> **探测基础（2026-11-18 已亲验）**：①A2A 路由层无角色墙（不存在 endpoint 返 404，非 403；message:send/v1 端点均正常响应校验错误）；②suadmin@nexent.com 文档默认密码可登录（role=SU）；③北向认证层健康（WP-2.0，chat/run 实测通过）。
> **执行纪律**：平台写操作先在 SESSION_COORDINATION.md"平台操作预告"登记；测试 Agent 用副本不碰主 Agent；每步验收验到值、证据落 evidence。

---

## A 线：A2A 实践（三层递进）

### A-1 副本试点（影响面最小，先做）
1. 智能体开发 → 复制主 Agent 为"A2A-试点副本"（或新建最小 Agent：只配模型+一句职责提示词，更干净）
2. 发布 → 勾"发布为 A2A Agent" → 记录 Endpoint ID / Card URL / REST·JSON-RPC 端点
3. curl 验证三件：
   - `GET /nb/a2a/{endpoint_id}/.well-known/agent-card.json`（带 Bearer key）→ 200 且含 capabilities/skills
   - `POST /nb/a2a/{endpoint_id}/message:send`（body：`{"message":{"role":"user","content":"只回复两个字：成功"}}`）→ 返回任务结果
   - `POST /nb/a2a/{endpoint_id}/v1`（JSON-RPC SendMessage）→ 正常响应
- **验收**：三端点 curl 记录存 `evidence/deep_integration/WP-2.1/`；Card 内容与 Agent 配置一致

### A-2 接入向：自写最小 A2A Server（深度开发点）
1. 新建 `a2a_external/demo_server.py`（FastAPI，工程内新目录）：实现 `/.well-known/agent-card.json`（声明 capabilities.streaming=true + 一个 skill）+ `POST /message:send`（回显+一句固定回复）
2. 平台"协作 Agent→添加外部 Agent→URL 发现"填 `http://host.docker.internal:<port>/.well-known/agent-card.json` → 发现 → 协议配 HTTP+JSON → 添加
3. 主 Agent（或副本）挂它为协作 Agent → 问一个路由给外部 Agent 的问题
- **验收**：发现成功截图；主 Agent 回答包含外部 Agent 子结果卡片；调用链证据
- **价值**：证明"Nexent 既能发布 A2A 服务、也能消费外部 A2A 服务"——双向互操作闭环

### A-3 正式发布（需登记+错峰）
- 主 Agent chronic_care_manager 发布勾选"发布为 A2A Agent"（改主 Agent 版本，登记后做）
- 若糖尿病场景已定：新病种 Agent 也按 A-1 流程发布，作为第二实践对象
- **注意**：Agent Card 缓存 1h，改配置后重新发布才能被外部看到

---

## B 线：多租户实践（三步递进）

### B-1 本租户 RBAC（影响面小，先做）
1. 用户管理：建"医生组""患者组"两个用户组
2. 邀请码：各生成一枚 → 注册医生 demo、患者 demo 两个测试账号
3. 知识库组内权限：临床指南类库=医生组 READ_ONLY；患者教育类=两组 READ_ONLY（对照：一个私有库两者都不可见）
4. 主 Agent 发布属性=医生组可见；患者 demo 只能用患者侧 Agent（可复制简化版）
- **验收**：双账号登录截图对比——左侧导航/知识库列表/可选 Agent 明显不同；患者账号进不去医生库（检索工具调用返回空或拒绝）
- **注意**：普通用户角色不能创建/编辑智能体（角色边界本身是演示点）；邀请码由管理员生成

### B-2 跨租户隔离演示
1. suadmin 登录 → 资源管理/租户管理 → 建"演示租户B" → 邀请租户管理员/用户
2. B 租户账号登录 → 验证：看不到 A 租户的"高血压健康管理"知识库/主 Agent/对话历史
3. **安全整改（顺带）**：suadmin 默认密码 Nexent@123 已实测未改——立即改为强密码（密码值进 .env 不落文档）
- **验收**：隔离对比截图；整改后旧密码登录失败（留验证记录）
- **注意**：不迁移现有资料进 B 租户（隔离演示而非搬家）；超管不能使用智能体（文档明示的角色边界）

### B-3 MCP 工具身份透传（依赖 B-1 的组，深度集成最硬一环）
1. `mcp_server/server.py` 查询类工具 inputSchema 声明 `user_account`（string）/`user_groups`（array）约定字段（平台自动注入登录者身份，模型不可见不可伪造；不改现有参数行为）
2. 平台 MCP 仓库→刷新工具→工具测试面板：医生/患者两账号分别测试，确认注入值=登录者
3. 工具内过滤：患者组→返回患者教育来源/脱敏数据；医生组→全量
4. 负例：prompt injection 让模型伪造 user_account → 平台忽略伪造值
- **验收**：同一问题双账号返回数据范围不同（截图对照）；伪造身份无效（日志证明注入值来自会话）
- **⚠️ 错峰硬约束**：8300 FastMCP 是另一会话实验线依赖的服务——改代码+刷新工具列表前必须在协调文件登记并等对方窗口空闲；刷新工具列表瞬间可能影响在跑调用

---

## 顺序与登记

```
立即可做（登记即开工）：
  A-1 副本试点（不碰主 Agent）→ A-2 自写 A2A Server（工程内新目录）
  B-1 建组建号设权限（纯新增）→ B-2 跨租户+密码整改（纯新增）
需错峰（等 experiment_ingest 线空闲窗口）：
  A-3 主 Agent 发布 A2A；B-3 MCP 工具改码+刷新
```

## 风险清单

| 风险 | 对策 |
| --- | --- |
| 主 Agent 发布变更破坏对方 QA 口径 | A-3 登记错峰；先用副本完成全部验证 |
| 8300 工具刷新打断对方实验 | B-3 硬性错峰 |
| suadmin 密码遗忘 | 改后立即写 deployment/.env（不落文档/聊天） |
| Card 缓存 1h 误判"没生效" | 改配置后重新发布再验证 |
| 测试账号污染租户 | 全部用 demo 前缀命名，演示完可删 |

## 与场景扩展（糖尿病）的关系

两条线不冲突、可合流：糖尿病 Agent 建成后 = A-3 的第二个 A2A 发布对象 + B-1 的"医生组可见"第二个 Agent。场景定稿后本方案自动吸收，不需重排。
