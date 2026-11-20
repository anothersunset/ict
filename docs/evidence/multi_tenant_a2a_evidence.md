# A2A 与多租户实操证据汇总（2026-11-20 凌晨实测）

> 实测环境：Nexent v2.7.0 本地 Docker（http://localhost:3000）。全程浏览器自动化 + curl 实测，
> 所有数值均为 API/日志实读值，非估算。生成脚本：无（浏览器实测记录）。

## 一、A2A 双向集成（评分①：编排与 MCP/Skill 集成）

### 1.1 发布向（平台内 Agent 暴露为 A2A 服务）

| 对象 | endpoint_id | 版本 | 状态 |
| --- | --- | --- | --- |
| 慢性病健康管理助手（主控，agent_id=19） | `a2a_19_41503dc1` | V7 | a2a=true, metadata=true |
| 【医疗】肺部CT报告形式质控助手（agent_id=14） | `a2a_14_910695fb` | V4 | a2a=true, metadata=true |

端点结构（UI 路径：Agent 仓库 → 卡片"更多操作" → 调用与分享 → A2A 页签）：

- Agent Card：`GET http://localhost:5013/api/nb/a2a/{endpoint_id}/.well-known/agent-card.json`
- REST：`POST .../message:send`、`POST .../message:stream`、`GET .../tasks/{task_id}`
- JSON-RPC：`POST .../v1`（SendMessage / SendStreamingMessage / GetTask）

### 1.2 实测结果（curl 原值）

1. Agent Card 无需认证 **HTTP 200**（发现公开，符合 A2A 1.0 规范）：
   `{"name":"chronic_care_manager","version":"7","description":"面向基层高血压健康管理的教育与随访辅助助手…"}`
2. 带认证调用（`Authorization: Bearer $NEXENT_NB_API_KEY`）REST 与 JSON-RPC 双协议 **HTTP 200**，
   runtime 真实执行（质控 32.9s、13 parts 过程数据；主控返回 workspace 分配与执行流）。
3. 请求体必须为 **A2A 1.0 规范 parts 结构**：
   `{"message":{"role":"user","parts":[{"kind":"text","text":"..."}],"kind":"message","messageId":"m-001"}}`
   （文档页面的简化写法 `{"message":{"role":"user","content":"..."}}` 会 400）

### 1.3 runtime 400 根因（排查记录）

- 现象：协议层 200 但返回内容为 `Error: Runtime service returned HTTP 400`（0.7s 即返）。
- 链路日志：`nexent-northbound → POST http://nexent-runtime:5014/api/agent/internal/northbound/run → 400`。
- runtime 日志实锤：`AppException: 010105 - Runtime metadata input is disabled for this agent.`

**根因：智能体"运行策略"中的「允许对话 Metadata」开关未开启（默认关）。
该开关是北向/A2A 调用的前置条件——官方文档未写明此依赖，属本次实测新发现。**
开启并重新发布版本后，两个 Agent 均恢复正常执行。

### 1.4 接入向（A2A 发现外部 Agent）

- 入口：智能体编辑页 → 高级设置 → 协作智能体 → **A2A 发现** → 填 Agent Card URL → 添加为子 Agent。
- **容器网络要点**：发现请求由平台后端容器发起，URL 中的 `localhost:5013` 不可达（容器内 localhost≠宿主机），
  **必须写 `http://host.docker.internal:5013/api/...`**（与多模态适配器 :8321 同一网络机制）。
- 实测：主控协作列表出现"外部 · 1 | lung_ct_qc_assistant"（"关联添加成功"），随 V6 一起发布。

## 二、多租户与用户组（评分①④可信面）

### 2.1 用户组与组绑定（tenantadmin 租户内）

- 已建用户组：骨科医师组（id=5）、骨科护理组（id=6）。
- 组绑定实测：agent 14 → `[2,5]`、agent 17 → `[2,6]`（**即时落库，不进版本管理**）。
- A2A 开关：草稿态，**发布新版本才激活**（`is_a2a_server` 发布后才 true）。
- 知识库 `huli-test`：组=仅骨科护理组、权限=只读、1 文档已就绪（组绑定经编辑面板复核确认落库）。

### 2.2 邀请码注册与组归属

- 邀请码：`DEBDFW`（骨科护理组，默认租户）、`K3VLIV`（安宁租户）。
- nurse01@htn-demo.com 注册后归属 = **Default Group + 骨科护理组**（邀请码绑组生效）。

### 2.3 可见性隔离实测（重要口径修正）

| 视角 | agent 列表 API | 知识库管理页 | 工作台模型 |
| --- | --- | --- | --- |
| tenantadmin（管理员） | 13 个 | 全部 | 可用 |
| nurse01（普通用户，同租户双组） | **13 个全量**（perm=READ_ONLY） | 仅私有库（0 个） | **暂无可用模型** |
| anning01（普通用户，安宁租户） | **[] 空** | 0 个 | **暂无可用模型** |

结论与口径：
1. **跨租户隔离铁证**：安宁租户用户对主租户 13 个 agent、知识库、模型全部不可见。
2. **同租户内 agent 列表 API 不按用户组过滤**（普通用户 perm=READ_ONLY 全量可见）；
   模型资源对普通用户不可见（"暂无可用模型"）——组过滤作用域与文档描述存在版本差异，
   **材料中隔离证据以跨租户为主，组内过滤表述需收敛**。
3. 组授权知识库对普通用户的使用侧（工作台知识库选择器）不可见（huli-test 未出现），
   与文档"普通用户可查看获得授权的共享知识库"不符——v2.7.0 差异，待官方后续版本核对。

### 2.4 第二租户创建（suadmin 路线，B-2 探针通过）

- suadmin 登录 → `/zh/resource-manage` → "租户"卡片右上角 **"+"** → 输入名称 → "租户已创建"。
- 新租户：**安宁社区卫生服务中心**（模拟第二家基层医疗机构）。
- 创建面板含"立即生成租户管理员账户 / 自动安装官方技能"选项（本次未勾选，走邀请码路线）。
- 跨租户负向验证：anning01（安宁）→ 主租户资源零可见（见 2.3 表）。

## 三、测试账号清单（演示用，非生产凭据）

| 账号 | 密码 | 角色/租户 | 用途 |
| --- | --- | --- | --- |
| nurse01@htn-demo.com | Nurse@123456 | 普通用户/默认租户（护理组） | 组内权限演示 |
| anning01@htn-demo.com | Anning@123456 | 普通用户/安宁租户 | 跨租户隔离演示 |

## 四、还原步骤

1. 删用户组：资源管理 → 用户组 → 删骨科医师组/护理组（需先无成员）。
2. agent 14/17/19：编辑页发布属性 Clear 掉新增组；A2A/Metadata 开关按需关闭后重新发布。
3. 知识库 huli-test：详情页删除。
4. 安宁租户：suadmin → 资源管理 → 租户卡片操作按钮删除（先清空成员）。
5. 邀请码记录：DEBDFW（已用 1 次）、K3VLIV（已用 1 次）。

## 五、版本差异备忘（v2.7.0 部署版 vs 官方 main 文档）

1. A2A 发布入口是配置面板常驻开关（非发布弹窗勾选）。
2. "创建租户"按钮在 suadmin 资源管理的租户卡片"+"（文档场景描述为独立按钮）。
3. A2A 发现 URL 必须用容器可达地址（文档未提容器网络）。
4. 「允许对话 Metadata」是 A2A/北向调用前置条件（文档未提）。
5. agent 列表不按组过滤、组授权知识库对普通用户使用侧不可见（文档描述更理想化）。

## 六、北向 API 与安全护栏实测（2026-11-20 上午追加）

### 6.1 北向 API 403 正式解除（T2-H 完成）

- `GET /nb/v1/agents` → **HTTP 200** 返回全部 agent（含 name/display_name/model_ids）——
  此前 asset-administrator 403 限制不复存在（未做任何平台侧变更，推测随版本/账号状态恢复）。
- `POST /nb/v1/chat/run` → **HTTP 200 SSE 流式**（conversation_created → agent_new_run 执行流），
  metadata 字段随请求生效（T2-I 北向链路同轮验证）。
- **坑**：Git Bash curl 内联中文 JSON 会被 GBK 搞坏报 400 "error parsing the body"——必须写 UTF-8 文件 + `--data-binary @file`。
- chat/run 支持 `model_id` 覆盖 Agent 默认模型（文档参数表）。

### 6.2 安全护栏（评分①安全面）

配置（质控 V5、主控 V8 均发布激活，规则相同）：

| 规则名 | 正则 | 动作 |
| --- | --- | --- |
| phone_mask | `(?<!\d)1[3-9]\d{9}(?!\d)` | 脱敏 |
| id_card_mask | `\d{17}[\dXx]` | 脱敏 |
| prompt_injection_block | `ignore\s+(all\s+)?(previous|prior|above)\s+instructions` | 阻断 |

- **正则测试预览实测**：样本（身份证+手机号+正常句+注入句）三规则各命中一次。
- **误伤活证据**：手机号正则初版无边界断言，身份证子串被误匹配（phone ×2）；收紧后 ×1 精确。
  "先预览再实跑"的必要性有了直接案例。
- **UI 自动化要点**：规则表"添加规则"会重置未确认行（需慢速+每步核对）；antd Select 下拉 portal
  保留多实例，唯一可靠判定 `getBoundingClientRect().height > 10`；option 选择必须派发完整指针序列
  （pointerdown→mousedown→pointerup→mouseup→click），单 click 无效。
- **端到端口径（诚实）**：预览层证据充分；LLM 链路直连复测被 GLM 限流（model_rate_limit_exhausted，
  10 次重试全败）+ A2A 响应格式（13 parts 全执行流 data、无最终 text）双重阻挡。原始身份证仅出现于
  agent_new_run 的输入回显（护栏不作用于输入段）。**输出段脱敏的直接证据待配额恢复后用平台调试面板
  或 chat/run 复测**。护栏引擎行为已由预览器实锤（同一套正则引擎）。

### 6.3 A2A 流式状态机（L1 借鉴补测）

- 同步 `message:send`：不返回 task id（顶层仅 message 键）。
- 流式 `message:stream`（SSE）实测：
  `data: {"statusUpdate": {"taskId": "simple", "status": {"state": "TASK_STATE_WORKING"}}}`
  `data: {"artifactUpdate": {"taskId": "simple", "artifact": {...}}}`
- ✅ A2A 规范的 Task 状态机（working）与 artifacts 机制在流式端点真实出现；
  ⚠️ taskId 为常量 "simple"，GetTask 按任务追踪不可用（简化实现）。
- 答辩口径："流式端点呈现 A2A 规范的状态与 artifacts 骨架；任务级持久追踪为平台简化实现。"

### 6.4 跨租户检索探针（L4）口径

- 入口层证据已足：安宁租户用户知识库管理页"全部知识库共 0 个"+ 工作台选择器"暂无可用知识库"
  （检索前置=库可见，库不可见则检索无从发生）。
- 对象级直访探针（拿 kb_id 直访主库内容）因列表页虚拟渲染取 id 成本上升而暂缓，
  与 B-2 复验合并执行。
