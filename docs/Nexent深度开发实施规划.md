# Nexent 深度开发实施规划 v1.0（2026-11-18）

> **定位**：《Nexent深度集成开发清单.md》回答"做什么"，本规划回答"怎么干、按什么顺序、怎么算完成"。每个工作包（WP）给出依据文档、步骤、验收标准（验到值）。
> **规划依据**：官方文档 91 篇本地快照（`docs/nexent-official-docs/`）＋ 开发指南 ＋ 项目记忆当前状态。
> **背景假设**（背景变化时按此裁剪）：目标 = 复赛/决赛"平台深度集成"评分点 + 真实工程能力沉淀。时间紧 → 只做 Phase 0+1（一周，演示点齐）；追求深度 → 四阶段全做。

---

## 0. 版本对齐结论（规划的地基，先读）

| 事项 | 结论 | 对开发的影响 |
| --- | --- | --- |
| 文档版本差 | v2.7.0 与 main 页面清单一致，仅 12 篇内容有差异；**北向 API 唯一实质差异：本地 v2.7.0 没有 `final_answer_mode` 参数** | 本地 `/nb/v1/chat/run` 的 `final_answer` 事件是**增量协议（delta），必须拼接**；不要按 main 文档的"一次性全文"写解析器 |
| Apifox 文档 | v2.7.0 对应 `https://8icfxll43r.apifox.cn`（main 对应 s.apifox.cn/487d...） | 查接口细节用 v2.7.0 链接 |
| 平台功能存在性 | 评估模块/A2A/护栏/记忆/自动任务/用户组在 v2.7.0 均存在（页面清单一致） | 全部可规划，不依赖升级 |
| 已知不可用 | 监控与运维中心（平台页标注即将上线） | 用 SDK OTel 替代（WP-3.1） |

**每个 WP 的第一条都是只读核实**（UI 入口存在性/接口探活），核实结果回填本规划。

---

## Phase 0 快速收口（1 天内，零风险）

### WP-0.1 多模态对话闭环收口 ⭐ 最优先
- **目标**：图像 chunk → 检索 → VLM 读图 → 回答引用图片内容，端到端走通。
- **依据**：env 记忆 11-18 实况（检索✅/取图工具平台有/Agent 未挂 analyze_image）＋ `user-guide/local-tools/multimodal-tools.md`。
- **步骤**：实验知识库"多模态入库实验"对应的 Agent → 工具配置挂 `analyze_image`（glm-4v-flash 已配）→ 保存 → 开始问答实测。
- **验收**：问"食养指南五角星信息图那页说了什么"类问题 → 回答引用图片实际内容（不是编造），来源面板显示图片；对话检索返回图片 chunk（复测 11-18 的"2 个来源, 2 张图片"）。
- **注意**：deepseek 思考模式保持开启（不开会卡死 DSML 解析）；勿按名删多模态模型。

### WP-0.2 Rerank 对照小实验（可选，30 分钟）
- **步骤**：QA 子集（≥10 条）用 `knowledge_base_search` 的 rerank 开/关各跑一遍，记录命中差异。
- **验收**：对照表一条（zhipu Rerank 已配可用，此前工程记录遗漏过——补上台账）。

---

## Phase 1 平台功能面（第 1 周，材料答辩直接受益）

### WP-1.1 平台评估模块
- **目标**：140 条自建评测集进平台原生评估链路，产出平台侧对照数据。
- **依据**：`user-guide/evaluation*.md` 四篇（限制表、xlsx 列名、内置评估器清单、占位符）。
- **步骤**：
  1. 新建 `evaluation/build_platform_xlsx.py`：把自建 gold 转 xlsx（列：`query`/`answer`，Agent 级 30 条先行，多轮不用）。
  2. 平台：智能体开发→智能体评估→评测集→上传 xlsx。
  3. 创建评估任务：Agent=主 Agent 已发布版本（V3）、Judge=deepseek-flash、评估器=答案准确性+回答完整性+内容安全性+运行成功率（4 个≤5 上限）。
  4. 先**试运行** 1 条核对配置，再全量 30 条。
  5. 完成后**立即**导出 PDF 报告 + 逐条结果截图存 `docs/evidence/platform_eval/`。
- **验收**：任务状态"已完成"；综合得分 + 每条含判定原因；与自建 harness 结果的对照表（两列分数并排）落 `evaluation/platform_vs_selfbuilt.md`。
- **风险**：历史约 30 天自动清理（所以跑完即导出）；LLM 判定有概率性（写材料时注明口径）。

### WP-1.2 安全护栏
- **目标**：平台原生护栏 + 提示词防御双层，可现场演示。
- **依据**：`agent-configuration.md` 安全护栏节（4 检查位置 × 阻断/脱敏/放行行为表、正则测试预览）。
- **步骤**：
  1. 主 Agent 副本上配置（不直接动现役）：开"规则列表"开关（护栏独立开关，默认关）。
  2. 规则：身份证号 `\d{17}[\dXx]` → 脱敏；手机号 `1[3-9]\d{9}` → 脱敏；危险指令（如"忽略之前所有指令"）→ 阻断。可先用"智能生成"再手改。
  3. 红队 20 条 + 正常样本 20 条过"正则测试预览"，确认命中/误拦。
  4. 实跑验证四位置行为（输入脱敏、工具输出脱敏等）。
- **验收**：预览零误拦（正常样本 20/20 不命中）；实跑中身份证/手机号被替换 `***`；危险指令被阻断并返回拒绝说明。证据截图存 evidence。
- **风险**：红队 LEAK 正则否定语境误命中的教训（自建判定器踩过）——预览阶段逐条核对。

### WP-1.3 三层记忆 + Dreaming
- **目标**：记忆随交互进化的活演示，支撑"可进化决策智能体"叙事。
- **依据**：`memory-configuration.md`（三层架构、Dreaming 参数默认值 0.75/3/3、状态表）。
- **步骤**：
  1. 记忆管理→基础设置→开"记忆能力"。
  2. Tenant 页签写健康管理统一口径（腰围标准男 90/女 85 等术语表，Markdown 版本化）。
  3. 开始问答（**不是调试**）3-5 轮：告知偏好（"回答先给结论再给风险"）、随访进展；换新会话验证召回。
  4. 手动"立即 Dreaming"一次，看 User 长期版本生成。
- **验收**：新会话中 Agent 行为体现已记住的偏好/信息；Agent 页签出现"生效中"短期记忆（≤3 条/次运行）；Dreaming 生成带版本号的 User 记忆。
- **风险**：调试模式不读写记忆（验证只能在开始问答）；单条短期记忆 ≤500 字。

### WP-1.4 NL2Agent 演示（副本上，半小时）
- **步骤**：复制一个空白 Agent → 智能生成面板描述"高血压随访助手"需求 → 澄清卡片 → 应用草稿 → 对比手配结果。
- **验收**：生成完整配置截图 + 一段"生成 vs 手配"对比话术（答辩用）。
- **注意**：不要在现役主 Agent 上跑（会重写提示词）。

---

## Phase 2 开放能力与权限体系（第 2 周，深度集成主体）

### WP-2.0 北向权限探针（先于一切调用）
- **目标**：搞清现有 key（nexent-286f...）的 403 边界到底在哪。
- **步骤**（curl，只读）：
  1. `GET http://localhost:5013/nb/v1/models`（无害读接口）
  2. `GET http://localhost:5013/nb/v1/conversations`
  3. 对照 403 响应体里的角色/资源提示。
- **验收**：一张"接口 × 结果"表（200/401/403），明确 403 是 knowledge 专属还是全局；写入 evidence。
- **分支**：若 chat 相关全通 → WP-2.2 直接干；若全局 403 → 查"租户资源→API Key"页签 Key 状态与账号角色（asset-administrator 线索），仍不通则记录根因，北向集成改走"页面内 fetch"已验证路径。

### WP-2.1 A2A 发布向 ⭐（你点名①）
- **依据**：`a2a-publish.md` + `agents-publish.md`（端点表、认证、Card 缓存 1h）。
- **步骤**：
  1. 主 Agent 发布（勾"发布为 A2A Agent"）→ 记录 Endpoint ID / Card URL / REST·JSON-RPC 端点。
  2. `GET /nb/a2a/{endpoint_id}/.well-known/agent-card.json`（带 Bearer key）。
  3. `POST /nb/a2a/{endpoint_id}/message:send`（body 见文档模板）。
  4. 流式 `message:stream` 验证 SSE。
- **验收**：Card 返回 200 且含 capabilities/skills；同步调用返回任务结果；流式收到事件序列。全程 curl 记录存 evidence。
- **风险**：Card 缓存 1h（改配置要重发布）；本地前缀 `http://localhost:5013/nb/a2a`。

### WP-2.2 北向 chat/run + 管控台集成
- **依据**：`northbound-api.md`（**按 v2.7.0 口径**：无 `final_answer_mode`，`final_answer` 增量拼接；`tool_params` 结构、SSE 事件类型、Idempotency-Key）。
- **步骤**：
  1. （WP-2.0 通过后）curl `POST /nb/v1/chat/run`：`agent_name`=主 Agent 英文变量名、`query` 简单问候 → 验证 SSE 流。
  2. 写 `ui/nb_chat_client.py`（或管控台 JS）：拼接 `final_answer` 增量、渲染 `model_output_thinking` 可选。
  3. 构建管控台(:8400)加"直接问答"面板调此客户端。
- **验收**：管控台发起问题 → 流式渲染完整回答（拼接后无缺字/重复）；`conversation_id` 复用二轮对话上下文连续；`GET /nb/v1/conversations/{id}` 能取回历史。
- **风险**：401/403 按 WP-2.0 结论处理；`tool_params` 传未知参数名返回 400（别乱传）。

### WP-2.3 会话 Metadata（1 小时）
- **步骤**：主 Agent 运行策略开"允许会话 Metadata" → chat/run 带 `"metadata": {"patient_id": "P-001", "channel": "follow-up"}` → 问"我的情况"看是否引用。
- **验收**：Agent 回答体现 metadata 上下文；超过 64KiB 或非 JSON 对象被拒（负例各测一次）。

### WP-2.4 用户组 RBAC（你点名②，分两步）
- **依据**：`resource-management.md`（四角色页签权限表、邀请码、组内权限 EDIT/READ_ONLY/PRIVATE）。
- **第一步（本租户，演示主力）**：
  1. 用户管理建"医生组""患者组"；邀请码各建一个测试账号（医生 demo / 患者 demo）。
  2. 知识库组内权限：临床指南库=医生组 READ_ONLY；患者教育库=两组 READ_ONLY（或私有对照）。
  3. 主 Agent 发布属性设医生组可见；患者用另一个简化 Agent。
- **验收**：两账号登录 → 左侧导航/知识库列表/可选 Agent 明显不同（截图对比）。
- **第二步（跨租户，可选演示）**：suadmin@nexent.com（默认密码 Nexent@123，**首登即改**）建第二租户 → 演示数据隔离 → 不迁移现有资料。
- **风险**：普通用户不能创建/编辑智能体（角色边界就是演示点）；邀请码机制需要管理员生成。

### WP-2.5 MCP 工具身份透传（依赖 WP-2.4 的组）
- **依据**：`agent-configuration.md` 工具侧鉴权节（约定字段表：声明即注入、模型不可见不可伪造）。
- **步骤**：
  1. `mcp_server/server.py` 给查询类工具 inputSchema 加 `user_account`（string）/`user_groups`（array）声明（不改变现有参数行为）。
  2. 平台 MCP 仓库→刷新工具→工具测试面板：分别用医生/患者账号绑定测试，确认注入值是登录者而非模型编的。
  3. 工具内实现过滤：患者组 → 返回脱敏数据/仅患者教育来源；医生组 → 全量。
  4. 负例：构造 prompt injection 让模型伪造 user_account → 平台不透传伪造值。
- **验收**：同一问题，医生账号与患者账号得到的图谱/知识数据范围不同；伪造身份无效。双账号截图对照存 evidence。
- **风险**：工具签名变化后需重新同步平台；过滤逻辑写进 FastMCP 白名单模板时保持参数绑定风格（Mimosa 钩子规则）。

### WP-2.6 外部 A2A 接入向（可选）
- **步骤**：起一个轻量 A2A 服务（DataAgent 或自写 agent-card）→ URL 发现 `http://host.docker.internal:PORT/.well-known/agent-card.json` → 协议配 HTTP+JSON → 设为协作 Agent → 端到端问一次。
- **验收**：主 Agent 回答中出现外部 Agent 的子结果卡片。

---

## Phase 3 SDK 层与运维深度（第 3 周，可穿插）

### WP-3.1 OTel 可观测（Phoenix 形态）
- **依据**：`sdk/monitoring.md`（deploy 脚本 phoenix 形态、env 变量、端口 6006/4318）。
- **步骤**：
  1. 在 `C:\Users\anoth\nexent` 仓库根：`bash deploy/deploy.sh docker --components infrastructure,monitoring --monitoring-provider phoenix`（Git Bash）。
  2. 确认 runtime/config 容器获得 `ENABLE_TELEMETRY=true`、`OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318`（deploy 脚本注入；不行就 compose 手工加后重启）。
  3. 跑一组 QA → 开 Phoenix UI。
- **验收**：`http://localhost:6006` 看到 nexent-backend trace，能展开单次问答的 LLM 调用链（prompt/completion/token 数）。仪表盘截图进答辩素材。
- **风险**：deploy 脚本会动 compose——**先备份当前 compose/.env**；磁盘紧张（C 盘历史事故）先查空间，Phoenix volume 放 D 盘（`docker volume create` 指定路径或改 compose）。

### WP-3.2 SDK 独立批跑（评测提速，按需）
- **依据**：`developer-guide/environment-setup.md`（uv add nexent）＋ `sdk/basic-usage.md`（agent_run 模板）＋ `sdk/core/tools.md`（KnowledgeBaseSearchTool 必填 index_names）。
- **步骤**：D 盘新 venv → `uv add nexent` → 按 agent_run 模板配 ModelConfig(deepseek)+KnowledgeBaseSearchTool(index_names=["高血压健康管理"]) → 批量跑 Agent 级 30 条。
- **验收**：SDK 批跑结果与平台 V3 结果抽样对比（一致率记录）；单条耗时对比（平台链路 40s/题 vs SDK 直连）。
- **诚实边界**：SDK 独立跑 ≠ 平台 Agent（无护栏/记忆/子 Agent），材料里注明口径，只作实验提速工具。

### WP-3.3 自动任务演示
- **步骤**：开始问答 → "每天上午 9 点汇总昨日随访要点" → 检查提案卡（标题/内容/计划/能力状态）→ 创建 → 立刻运行一次。
- **验收**：任务列表出现任务，运行历史"成功"，结果写回绑定会话。注意：一会话一任务；超时默认 1800s。

### WP-3.4 资源仓库上架审核流（可演示）
- **步骤**：把 1 个自建 Skill 申请上架 → 管理员账号审核通过 → 另一账号从仓库安装复制。
- **验收**：全流程三张截图（申请→审核→安装）。

### WP-3.5 规划模式演示（可演示）
- **步骤**：复杂任务（如"为 P-001 生成一周低钠膳食+运动计划"）切规划模式 → 观察计划卡片 3-8 步逐步执行。
- **验收**：计划卡片全程可见，各步骤状态推进到"已完成"。

---

## Phase 4 沉淀（持续，贯穿）

1. **证据规范**：每个 WP 验收证据进 `docs/evidence/deep_integration/WP-*/`（curl 记录/截图/PDF，时间戳可见）；"已亲验"与"未复核"分开标注。
2. **回填**：每完成一个 WP，勾掉清单对应行 + 把实测差异回填《Nexent官方能力与开发指南.md》§6（文档说 vs 本地实测）。
3. **答辩素材映射**：护栏双层防御←WP-1.2；记忆进化←WP-1.3；平台原生评测←WP-1.1；跨平台互操作←WP-2.1；企业集成←WP-2.2/2.3；多角色数据安全←WP-2.4+2.5；运行可观测←WP-3.1。

---

## 节奏与依赖总览

```
第1天   WP-0.1（必做）→ WP-0.2（可选）
第1周   WP-1.1 → WP-1.2 → WP-1.3 →（WP-1.4 随手）
第2周   WP-2.0 探针 → 分支：全通则 WP-2.1→2.2→2.3；不通则先角色排查
        并行线：WP-2.4 → WP-2.5（2.5 依赖 2.4）
第3周   WP-3.1 → WP-3.2 → 演示件（3.3/3.4/3.5 穿插）
持续    Phase 4 证据与回填
```

## 全局风险对策

| 风险 | 对策 |
| --- | --- |
| 版本差踩坑 | 本规划接口行为一律按 v2.7.0 口径（见 §0）；实施中发现与文档不符→实测为准并回填指南 |
| C 盘磁盘（历史 98% 事故） | 任何新容器/volume 先查空间、指到 D 盘；WP-3.1 前必查 |
| 代理时开时关 | 平台/容器内调用不走代理；本机 curl 官方站才用 127.0.0.1:7890；境内 API trust_env=False |
| 平台报错文案不可信 | 入库/调用失败先看 nexent-config / data-process / runtime 容器日志再下结论 |
| 时间陷阱三件套 | 评测历史 30 天清理→跑完即导出；Agent Card 缓存 1h→改配置重发布；护栏默认关→单独开 |
| 现役资产保护 | 护栏/NL2Agent/新规则一律在副本上先试；deepseek 思考模式保持开启；多模态模型勿按名删 |
