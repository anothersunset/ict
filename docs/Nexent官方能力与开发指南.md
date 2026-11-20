# Nexent 官方能力与开发指南（AI 开发必读）

> **本文是什么**：Nexent 官方文档全站（91 篇中文文档）的整合提炼，是本工程后续一切开发的**第一参考资料**。
> **为什么存在**：2026-11-17 之前的开发没有读过官方文档，导致多块工作重复造轮子（评测、官方 Agent 同步、Skill 构建、红队防御等）。从本文档起，**动手前先查这里**。
> **整合日期**：2026-11-17。原文档快照见 `D:\htn-agent\docs\nexent-official-docs\`（main 分支 92 篇）和 `nexent-official-docs-v270\`（v2.7.0 标签 91 篇）。

---

## 0. 文档源与版本对齐

| 事项 | 说明 |
| --- | --- |
| 官方文档站 | https://modelengine-group.github.io/nexent/zh/ （VitePress 静态站，内容随 main 分支） |
| 文档源码位置 | GitHub 仓库 `modelengine-group/nexent` 的 `doc/docs/zh/` 目录（注意是 `doc` 不是 `docs`） |
| 本地快照 | `docs/nexent-official-docs/docs/zh/`（main，92 篇含 nl2agent 设计稿）＋ `docs/nexent-official-docs-v270/`（v2.7.0，91 篇） |
| 版本差异 | 两版**页面清单完全一致**，仅 12 篇内容有改动（api-reference / northbound-api / prompt-development / start-chat / software-architecture 等）。本地部署是 **v2.7.0**，文档站对应更新版本，读文档时以 main 为主、遇接口细节可对照 v270 目录 |
| 完整 API 参考 | 后端接口托管在 Apifox：https://s.apifox.cn/487d01f6-1b3c-45fe-8185-307296a685e5 |
| 重新同步方法 | `curl -x http://127.0.0.1:7890 https://raw.githubusercontent.com/modelengine-group/nexent/main/<路径>` 逐篇拉取；页面清单用 GitHub trees API：`/repos/modelengine-group/nexent/git/trees/main?recursive=1` |

**文档板块地图**（本地快照内路径）：

| 板块 | 路径 | 篇数 | 一句话 |
| --- | --- | --- | --- |
| 用户指南 | `docs/zh/user-guide/` | 33 | 平台全部页面操作：模型/知识库/记忆/智能体/A2A/问答/评测/自动任务/资源仓库 |
| SDK | `docs/zh/sdk/` | 10 | nexent SDK 编程：CoreAgent、工具规范、向量库、数据处理、可观测性 |
| 后端 | `docs/zh/backend/` | 11 | 服务架构、API 参考、提示词系统、工具开发（MCP/LangChain）、Skill 机制、版本管理 |
| 集成 | `docs/zh/integration/` | 8 | 接入方向（Agent/MCP/Skill）＋导出方向（导出/发布/北向 API/A2A） |
| MCP 生态 | `docs/zh/mcp-ecosystem/` | 3 | MCP 概念、推荐清单、场景 |
| 快速开始 | `docs/zh/quick-start/` | 5 | Docker/K8s 安装升级、FAQ |
| 部署 | `docs/zh/deployment/` | 4 | Docker 构建、devcontainer、**官方 Agent 部署脚本**、K8s 多副本 |
| 开发者指南/其他 | `docs/zh/developer-guide/` 等 | 7 | 源码开发环境、前后端架构、测试、贡献规范 |

---

## 1. 平台架构速查（服务与端口）

五個 FastAPI 服务 + 前端 + 存储，全部容器化：

| 服务 | 端口 | 职责 |
| --- | --- | --- |
| nexent-web | 3000 | Next.js 前端（页面入口 localhost:3000） |
| nexent-config | 5010 | 配置 API：智能体/会话/模型/知识库/记忆/权限/资源仓库 |
| nexent-runtime | 5014 | 运行时：智能体执行、沙箱协调、SSE 流式 |
| nexent-mcp | 5011/5015 | MCP 配置 + FastMCP 服务、容器管理 |
| nexent-northbound | 5013 | 北向 API（/nb/v1、/nb/a2a）：外部调用、A2A |
| nexent-data-process | 5012 | 文档解析、分块、向量化（Celery + Redis） |
| 沙箱 | 按需 | nexent/nexent-sandbox 镜像，隔离执行代码与 Skill 脚本 |

存储层：PostgreSQL 5434（业务数据）/ Elasticsearch 9210（知识库向量+全文）/ Redis 6379（缓存、锁、Celery 队列）/ MinIO 9010（对象存储：附件、源文件、产物）。

智能体执行引擎基于 **smolagents CodeAgent**（CoreAgent），ReAct 循环，SSE 输出；运行工作区卷 `nexent-agent-workspace`，产物结束后同步 MinIO。

---

## 2. 核心概念词典（每个一句话）

- **草稿/发布版本**：智能体配置分草稿和已发布版本；只有**发布成功的主智能体**出现在"开始问答"入口。调试不读写记忆。
- **主智能体**：发布时可设 `is_main_agent`，决定是否进入问答入口。
- **协作 Agent**：主 Agent 可挂内部已发布 Agent 或外部 A2A Agent（URL 发现 / Nacos 发现），执行结果由主 Agent 汇总。
- **工具（Tool）**：原子操作，每次对话都占上下文（LLM 每步都要"看到"工具列表）。
- **技能（Skill）**：`SKILL.md` + 参数模板 + 脚本的包，**渐进式披露**——LLM 判断需要时才加载，省 Token。草稿 version=0 即时生效，发布后参数锁定。
- **MCP 三种接入**：远程 URL（HTTP/SSE）、容器化（npx/docker JSON）、**API 转 MCP**（贴 OpenAPI 3.x JSON 即可，免写 MCP Server）。
- **知识库**：创建时绑定 embedding 模型（贯穿生命周期）；名称只能中文或小写字母；单文件 ≤20MB；6 种处理状态；支持手动 Chunk 增删改、知识库总结（可定时自动总结，总结帮助 Agent 检索时选库）。
- **knowledge_base_search 工具**：平台原生检索工具，参数 `query` / `search_mode`（默认 hybrid）/ `index_names`（不填=检索全部勾选库）/ rerank 开关。**知识库的 embedding 模型必须与当前生效向量模型一致，否则检索失败**。
- **三层记忆**：Tenant（租户级长期，Markdown 版本化）/ User（个人长期）/ Agent（用户×Agent 短期，自动归纳，单次运行最多存 3 条，单条 ≤500 字）。**Dreaming** 把稳定短期记忆固化为 User 长期版本（阈值：评分 0.75 / 召回 3 / 查询 3，可调）。
- **NL2Agent / NL2Skill**：自然语言生成整套智能体配置（职责/约束/示例提示词、开场白）或技能包；智能生成面板有快捷操作（生成提示词/推荐工具/推荐技能/生成会话引导），按最小范围修改。
- **安全护栏**：正则规则列表，按序匹配，级别=阻断/脱敏/放行；检查 4 个位置（最新用户输入/历史消息/工具入参/工具输出）；历史消息和工具输出命中"阻断"时降级为脱敏。默认关闭，独立开关。
- **自检（自验证）**：分层 ReAct 验证（代码语法/越权检查→执行结果→检索证据→子 Agent 结论→最终答案），默认关；最终答案验证默认最多 2 轮。
- **执行/规划模式**：执行=直接 ReAct；规划=先拆 3~8 步计划卡片再逐步执行（CreatePlanTool/UpdatePlanStepTool + ParallelExecutorTool 并行子 Agent）。
- **会话 Metadata**：运行策略里开启后，问答页可为会话填 JSON（≤64KiB，对模型可见）传业务参数。
- **artifact**：文件生成类 Skill 脚本的交付契约（见 §6.3）。
- **A2A**：Agent-to-Agent 协议 1.0；发布时勾选"发布为 A2A Agent"，得 Agent Card URL + REST/JSON-RPC 端点；Agent Card 缓存 1 小时。
- **北向 API**：`/nb/v1/*`，Bearer API Key（个人信息→生成 API 密钥；租户管理员可在"租户资源→API Key"集中管理/刷新/删除）。
- **资源仓库**：Agent/MCP/Skill 的租户内共享市场，开发者申请上架、管理员审核；复制时做模型/工具/Skill 冲突检查。
- **四层角色**：超级管理员（跨租户，不能用智能体）/ 管理员（租户内全部）/ 开发者（创建编辑资源）/ 普通用户（只用 + 私有知识库）。页签权限表见 `user-guide/resource-management.md`。
- **官方 Agent / 官方 Skill**：官方维护的行业模板与技能包；官方 Agent 用部署脚本同步（见 §6.6），用户从仓库复制时才建知识库/选模型。
- **自动任务**：会话里说"做什么+什么时候"生成提案，确认后按 Cron/间隔执行，结果写回绑定会话；一会话一任务；连败 5 次系统暂停。
- **智能体评估**：平台内置评测模块（见 §6.7）。

---

## 3. 平台已有能力 vs 本工程造过的轮子（重要！防重复）

| 能力 | 平台原生做法 | 本工程之前的做法 | 结论 |
| --- | --- | --- | --- |
| **智能体评测** | 内置评估模块：11 个内置评估器 + 自定义评估器（LLM Prompt 占位符 `{{query}}/{{expected}}/{{actual}}/{{runtime_stats}}` 或受限 Python Code 判定）+ 评测集（Excel 导入，≤2000 条/集，支持多轮 session_id/request_id）+ Judge 模型 + 人工标注标签 + PDF 报告 + 智能分析 | `evaluation/` 自建 140 条评测集与 harness、自写归一化/要点命中评估器 | **自建 harness 保留**（它能测 RAG/图谱中间层，平台只能测 Agent 整体）；但 **Agent 级回归评测应改用/并用平台评估模块**——140 条评测集可整理成 xlsx 直接导入 |
| **官方 Agent 获取** | `bash deploy/deploy-official-agents.sh --source hub --profiles <行业>`，脚本自动克隆 Agent Hub → 拷进 nexent-config 容器 → 调 `/repository/agent/internal/official/sync` 登记 | 手动逐个复制导入 6 个官方 Agent | 已完成不必返工；**再要官方 Agent 时用脚本** |
| **Skill 构建** | NL-to-Skill 自然语言生成技能包；官方技能库自带 create-docx / create-excel / search-knowledge-base / analyze-image / analyze-text-file / email-utils / run-shell-ssh / 文件操作 5 件 / 公网搜索 3 件 | 手写 10 个 Skill 包（5 领域+5 通用） | 已上线不动；**新 Skill 先看官方库有没有，没有再用 NL-to-Skill 起草再手改** |
| **文件生成（docx）** | 官方 `create-docx` Skill（一次性生成+细粒度编辑）；自定义文件生成按 artifact 契约声明 `script_outputs` | 扫描页转写 docx 走工程侧脚本 | 链路已闭环不动；**以后要在对话里产文件给用户，按 §6.3 artifact 契约写 Skill** |
| **红队/安全防御** | 安全护栏：正则规则×4 检查位置×阻断/脱敏/放行，带规则测试预览和智能生成 | 红队 20 条靠提示词工程 | **护栏和提示词防御互补**：敏感模式（身份证号、手机号等）迁移到护栏规则可减提示词负担；红队用例继续作为评测手段 |
| **知识库自动化** | 北向 `/nb/v1/knowledge/*`（建索引/删文档/混合检索/文件列表），管理员 API Key | 手写 ES 脚本直操作索引；北向入库自动化因 403 搁置 | 查询类自动化优先走北向 API；**403 未解前**，运维类（重建索引等）继续用 ES 直连但要记录台账 |
| **记忆能力** | 三层记忆 + Dreaming，开箱即用 | 未启用 | 慢病管理场景"用户偏好/随访进展"很适合 Agent 记忆；**材料定稿后可作为进化点演示**（注意：调试模式不读写记忆，须在开始问答验证） |
| **工具身份透传** | MCP 工具 inputSchema 声明 `user_account`/`user_groups`/`tenant_id` 等约定字段，平台自动注入当前登录者身份，模型不可见不可伪造 | 未使用（图谱查询工具无用户维度） | 若做多用户/权限演示，给 MCP 工具加约定字段即可，**不要自己写鉴权透传** |
| **Agent 导出迁移** | 界面导出 JSON（纯配置）/ ZIP（含 Skill 包），导入时检查依赖、重名可 LLM 重命名 | 页面内 fetch `/api/agent/export` 手动拿 JSON | 以后迁移/备份用界面导出导入 |
| **定时执行** | 自动任务（Cron/间隔，提案确认制） | 无此需求 | 复诊提醒类演示可用 |

---

## 4. 高频操作正确姿势（How-to）

### 4.1 程序化调用主 Agent（评测/集成首选：北向 API）

- 认证：`Authorization: Bearer <access_key>`，Key 在"个人信息→生成 API 密钥"生成。
- Docker 本地前缀：`http://localhost:5013/nb/v1`。
- 核心接口：
  - `POST /nb/v1/chat/run`：`agent_name`（**填 Agent 的英文变量名**，不是显示名）、`query`、`conversation_id`（不填新建）、`attachments`（s3_url 数组）、`model_id`、`metadata`（对 Agent 可见）/`meta_data`（仅审计）、`tool_params`（见下）、`final_answer_mode`（`complete` 默认=结束一次性返回全文；`delta`=增量，`answer_phase` 区分追加/替换）。
  - `POST /nb/v1/chat/attachments/upload`（multipart `files`）先传附件拿 s3_url。
  - `GET /nb/v1/chat/stop/{conversation_id}`、`GET /nb/v1/conversations`、`GET /nb/v1/conversations/{id}`（历史）、`POST /nb/v1/generate_title`、`PUT .../title`。
- `tool_params` 单次覆盖工具参数（优先级：请求 > 库里配置；未知参数名报 400）：
  ```json
  {"agents": {"<agent变量名>": {"tools": {"knowledge_base_search": {"top_k": 10, "rerank": true, "index_names": ["高血压健康管理"]}}}}}
  ```
- SSE 事件：`model_output_thinking`（思考流）、`final_answer`（最终答案）、`human_interaction`（结构化反问，content 是 JSON 表单，≤5 问，text/single_choice/multiple_choice）。反问后把答案组合成普通 query 再发同一 conversation 即可。
- 旧 HITL（`enable_hitl` 等字段）已移除，传了直接 400。
- 幂等：请求头可带 `Idempotency-Key`。

### 4.2 A2A 调用（已发布为 A2A 的 Agent）

- Agent Card：`GET /nb/a2a/{endpoint_id}/.well-known/agent-card.json`
- 同步：`POST /nb/a2a/{endpoint_id}/message:send`；流式：`.../message:stream`；任务状态：`GET /nb/a2a/{endpoint_id}/tasks/{task_id}`
- JSON-RPC 2.0：`POST /nb/a2a/{endpoint_id}/v1`，method=`SendMessage` / `SendStreamingMessage` / `GetTask`
- 同样 Bearer 认证；Card 缓存 1 小时，改配置要重新发布版本。

### 4.3 知识库操作

- 创建：名称只能中文/小写字母；选对 embedding（**全库生命周期绑定**）；可选保留源文件、存储配额、用户组权限（EDIT/READ_ONLY/PRIVATE）。
- 上传：单文件 ≤20MB；状态机=等待处理→解析中→入库中→已就绪（+两种失败态，悬停看原因）；失败先查 embedding 配额/维度/ES 状态，别重复提交。
- **入库报"ES HTTP 500"不一定是 ES**：data-process 会把 embedding 429 等都包装成 500 文案，先看 nexent-config / data-process 日志定位真因（本项目已两次踩坑）。
- 检索工具参数：`search_mode`（hybrid/accurate/semantic）、`index_names`、rerank。混合检索权重自动推断：query 含数字时偏向精确搜索（weight_accurate 0.7），否则 0.3。
- 知识库**总结**要写好（可自动总结+定时刷新），Agent 靠它决定检索哪个库。

### 4.4 MCP 工具开发/接入（FastMCP）

```python
from fastmcp import FastMCP
mcp = FastMCP(name="...")
@mcp.tool(name="tool_name", description="...")
def tool_name(param: str) -> str: ...
mcp.run(transport="sse", port=8300)   # SSE / HTTP 流式
```

- **Docker 部署的 Nexent 访问宿主机服务：`127.0.0.1` 必须换成 `host.docker.internal`**（本项目 FastMCP :8300 已如此接入）。
- 服务器名称只能英文字母/数字/`_`/`-`。
- stdio 传输时**禁止 print 到 stdout**（会污染协议流），日志走 stderr/文件。
- 接入三选一：远程 URL / 容器 JSON（`{"mcpServers": {...}}`）/ OpenAPI 3.x 直接转 MCP。
- 工具入参 schema 里声明 `tenant_id`/`user_id`/`user_account`/`user_groups` 等字段 → 平台自动注入登录者身份，模型看不到也伪造不了（鉴权由工具自己做）。
- 平台侧有**工具测试**（⚙️→工具测试→填参数→执行测试），绑定 Agent 前先测。
- MCP 服务可申请上架资源仓库供全租户安装。

### 4.5 Skill 编写规范

包结构：`SKILL.md`（必须，根目录）+ `config/schema.yaml`（参数表单）+ `config/config.yaml`（默认值）+ `scripts/*.py` + `examples.md`。

- `SKILL.md` 头部 YAML：`name`（小写连字符，唯一）、`description`（1-3 句，第三人称，**写场景不写功能**）、`tags`、可选 `allowed-tools`、可选 `script_outputs`。
- schema.yaml 参数类型：string/number/boolean/array/object，含 `required`/`default`/`description`/`description_zh`。
- 特殊标签：`<reference path="..."/>`（按需加载文件省 Token）、`<use_script path="..."/>`（声明脚本）、`<code>`（可执行示例）。
- 辅助函数：`run_skill_script(skill_name, script_path, params)`、`read_skill_md(skill_name, files)`。
- 正文 ≤500 行；路径一律正斜杠；同一 Skill 不同 Agent 可配不同参数（实例化）。
- **NL-to-Skill**：资源仓库→我的 Skill→创建 Skill→交互式创建，描述清输入输出/场景/边界即可生成，先简单模式试、复杂模式正式生成。

### 4.6 官方 Agent 同步（不要手动搬）

```bash
cd <nexent仓库根>
bash deploy/deploy-official-agents.sh --source hub --ref main --profiles <general|medical|finance...>
# 中文目录加 --profile-root "行业智能体"；本地目录/zip 用 --source local --path <路径>
```
脚本自动：稀疏克隆 Agent Hub（默认 `https://gitcode.com/ModelEngine/AgentsHub`）→ 拷到 `nexent-config:/mnt/nexent/official-agents/{profile}/{bundle}/` → 容器内调 `/repository/agent/internal/official/sync` 登记。用户再从"智能体仓库"复制（复制时才建知识库/选模型/处理同名冲突）。删官方模板只有超级管理员能在"资源管理→智能体→管理官方智能体"做（用户副本不受影响）。

### 4.7 平台评估模块跑回归

1. 评测集：Excel 导入，列名 `query`（必填）/`answer`（参考答案，别名 answer/reference_output/expected_output）/`session_id`+`request_id`（多轮，每会话最多 10 轮）；问题 ≤2000 字、答案 ≤5000 字；每租户 50 集、每集 2000 条。
2. 评估器：内置 11 个（答案准确性/回答完整性/内容安全性/格式规范性/答案相关性/事实准确性/运行成功率/工具调用健康度/Token 效率/响应完整性/MCP 连接健康度）；自定义 = LLM Prompt（占位符 `{{query}}{{expected}}{{actual}}{{runtime_stats}}`，要求 Judge 返回 `{"score": x, "reason": "..."}`）或 Code（`def evaluate(query, expected, actual, runtime_events)` 返回 score+reason，**禁止**文件/网络/系统命令/任意 import）。草稿→发布才能选，每任务 ≤5 个。
3. 任务：选已发布版本 + Judge 模型 + 评估器；支持**试运行** 1 条；限制：租户并发 5 任务、历史约 30 天自动清理。
4. 结果：综合得分/分布/逐条原因/标注标签（分类/布尔/数字/文本）/智能分析报告/PDF 导出。

### 4.8 Agent 导出/导入

导出 JSON（仅配置）或 ZIP（配置+全部 Skill 包）；导入时依赖检查：模型需已配置、知识库**不继承原作者权限**（检索范围=导入者权限）、MCP 需手动加、Skill 随 ZIP 自动导入、协作 Agent 需重配；重名可"直接导入"或 LLM"重新生成"改名。**导入/复制后必须重新检查知识库和协作 Agent 关联**。

---

## 5. 执行协议要点（Agent 内部行为，写提示词/评测时要知道）

- ReAct 循环：Think → `<code>...</code>` 包 Python 行动 → `Observation:` 真实结果 → 循环；结束以 `<FINAL_ANSWER>...</FINAL_ANSWER>` 显式提交，或达最大步数。
- 用了检索工具的答案要带引用标记 `[[字母+数字]]`；前端句末渲染圆形引用编号，点开看命中 Chunk（蓝色=检索精确命中词，黄色=共现词；点击定位高亮默认关，前端配置 `ENABLE_CITATION_CLICK_HIGHLIGHT` 开启）。
- `<DISPLAY:语言>...</DISPLAY>` 包仅展示用的代码。
- 反问：Agent 可输出 `ask_user(questions=[...])`（仅接受字面量表单），平台转成 `human_interaction` 事件 + 普通文本 final_answer 兜底。
- 自动纠错：代码执行出错时 Agent 会分析-改码-重试；能力受模型/工具/任务复杂度限制。
- 最大步数在"运行策略"配置；达到后停止并返回已有结果。
- 多工具并行、多子 Agent 并行（嵌套卡片展示）。
- 附件：对话单条消息最多 50 个、单文件 ≤100MB；图片需配视觉模型+analyze_image，文档需 analyze_text_file。
- 生成文件走沙箱工作区→MinIO，消息里是稳定存储引用（不会签名过期）。

---

## 6. 已知坑与硬边界（含本项目实测）

**平台文档明示的**：
1. 知识库 embedding 与当前生效向量模型不一致 → 检索失败/不准；换 embedding 模型还会把旧 Agent 记忆标记"已停用"。
2. 调试模式不读不写记忆——跨会话记忆效果只能在"开始问答"里验证。
3. Agent Card 缓存 1 小时；改 A2A 信息要重新发布。
4. Code 评估器沙箱禁网络/文件/命令；评测历史约 30 天清理，长期基准先导出。
5. 沙箱镜像不保证含所有第三方包——依赖要预先打进自定义镜像，别运行时装。
6. 数据库迁移文件（deploy/sql/migrations）**已部署的不可改内容**（校验和机制会级联重放）。
7. 纯扫描 PDF 可能提取不出文本（知识库文档明示），需先 OCR 或用多模态向量模型。
8. 消息格式兼容性：有的纯文本接口不接受多块 content 数组（FAQ 明示）。
9. 平台 bug（本项目确认）：仓库复制官方 Agent 遇同名知识库冲突分支会卡死；deepseek 对话思考模式必须开。
10. ES 水位线/磁盘满 → 索引只读 → 入库 500（本项目事故 1）；embedding 429 被包装成 ES 500（事故 2，先查配额：`curl /v4/embeddings`）。
11. data-process Celery worker 里 `asyncio.get_running_loop()` 有 RuntimeError 前科（平台已有 fallback）。
12. Windows Docker 场景宿主机服务一律 `host.docker.internal`。

**硬限制速查**：知识库单文件 20MB；对话附件 100MB×50 个；Metadata 64KiB；记忆长期 10k 字/短期 500 字/单次运行存 3 条；评测集 50 集×2000 条、并发 5 任务；反问表单 ≤5 问；规划模式 3-8 步。

---

## 7. 后续开发决策清单（按当前项目状态给出）

**材料阶段（当前重心）**：
- [ ] 答辩材料补"平台能力对照"叙事：消融实验（RAG/图谱/融合）继续用自建 harness 数据；同时演示平台内置评估模块跑同一批 Agent 级用例（体现工程化）。
- [ ] 安全护栏可以现场演示：给主 Agent 配 2-3 条正则规则（如身份证号脱敏），配合红队用例讲"提示词防御+平台护栏双层"。
- [ ] 三层记忆作为"可进化决策"的现成论据：Tenant 层放健康管理的统一口径/术语，User 层放个人健康偏好，讲分层记忆架构比自建记忆表更有说服力。

**如继续开发**：
- [ ] 北向 API 403（asset-administrator）：按本文 §4.1 用"个人信息→生成 API 密钥"的 Key 走 `/nb/v1/chat/run` 复测；知识库自动化查 `/nb/v1/knowledge/*`；若仍 403，检查账号角色与"租户资源→API Key"页签的 Key 状态。
- [ ] 评测集 xlsx 化：把 `evaluation/` 140 条 gold 转成平台评测集（query/answer 两列），Agent 级 30 条子集先用平台跑通，对照自建结果。
- [ ] 评测历史 30 天清理：平台跑完立即导出 PDF/记录到 evidence/。

**规则（写进工作习惯）**：
1. 任何"我要给平台加个能力"的想法，先查本文 §2/§3——大概率平台已有。
2. 接口细节先查 Apifox + 本地快照，不要抓包猜。
3. 平台报错文案不可信（500 包装），定位看 nexent-config / data-process / runtime 容器日志。
4. 文档站内容随 main 分支走，本地是 v2.7.0——接口行为不一致时以本地实测为准，并回填本文件。

---

## 附：本地快照完整文件清单

main 分支 92 篇清单存于 `docs/_zh_doc_paths.txt`，v2.7.0 清单存于 `docs/_zh_doc_paths_v270.txt`；仓库文件树缓存 `docs/_nexent_repo_tree.json`（2.9MB，含全部 9265 个文件路径，查代码文件位置可直接 grep 它）。重拉脚本逻辑见 §0。
