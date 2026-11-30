# 开发排障与架构复盘记录：Nexent v2.7.0 平台联调、Docker 统一编排与沙箱隔离踩坑实录

> **记录日期**：2026-11-21  
> **涉及版本**：`htn-agent`（`EPIC-Skill v2` / `V9.1-EPIC-UX`） ↔ `ModelEngine Nexent v2.7.0`  
> **状态**：5 类问题全部根因定位、修复并在真实 Docker 容器（含 `nexent-runtime-sandbox` / `nexent-mcp`）中实测闭环；经验教训同步沉淀为工程校验规范。

---

## 一、问题全景与根因-修复对照表

| # | 现场故障现象 | 深度根因（非表面症状） | 修复措施与落盘产物 | 真实环境验证结果 |
| :-: | :--- | :--- | :--- | :--- |
| **1** | Skill 上传报错：`技能文件中未找到 name 或 description 字段，请检查文件格式` | 上传了包含 8 个子 `.zip` 的套娃外层包；Nexent 前端 `skillFileUtils.tsx` 与后端 `service.py` 要求上传**单个 `.zip`**，顶层目录须为 `<skill-name>/SKILL.md` 且 `description` 为单行文本。 | 通过 `skills/build_epic_skill_zips.py` 独立输出 13 个规范单包至 `skills/nexent_zips/*.zip`（单层目录 + 单行 `description` + YAML/脚本校验）。 | 13/13 ZIP 通过 `validate_skill_zip()` 合规校验。 |
| **2** | 重启后 `htn-graph` MCP（`:8300`）连接失败；`htn-mcp-fga`（`:8309`）、`htn-a2a-auditor`（`:8350`）、`htn-cockpit`（`:8400`）无限重启 | ① WSL 重启后旧临时绑定路径（`/mnt/wsl/docker-desktop-bind-mounts/...`）为空且 `/var/run/docker.sock` 断开；② 容器内 `/app/.venv` 掩盖了 `/home/appuser/.local` 的 `fastmcp-4.2.0`（报 `No module named 'mcp.server.request_state'`）；③ 原先服务分散在不同 compose project，`:8300` 未随 `deployment` 组自启。 | ① 全量代码同步至宿主机持久路径 `D:\htn-agent`；② 新建统一栈 `deployment/docker-compose.yml`（`name: deployment`，挂载 `/run/desktop/mnt/host/d/htn-agent:/workspace`，显式设置 `PYTHONPATH` 使 `/home/appuser/.local` 优先于 `/app/.venv`），纳管 Neo4j + `htn-mcp` + `htn-mcp-fga` + `htn-a2a-auditor` + `htn-cockpit`，全部 `restart: unless-stopped`。 | `docker exec nexent-mcp` 实测 `http://host.docker.internal:8300/mcp`、`http://htn-mcp:8300/mcp`、`http://htn-mcp-fga:8309/mcp` 均 `HTTP 200`（10 工具在线）；`:8350` 与 `:8400` 均健康在线。 |
| **3** | 智能体「本地工具」面板找不到 `knowledge_base_search` | **非故障，属 Nexent v2.7.0 设计机制**：核查 `frontend/lib/managedKnowledgeTools.ts` 与 `ToolManagement.tsx` (L135)，`knowledge_base_search` 被列为受管知识库工具并从「本地工具」主动隐藏，只有在「高级设置 → 知识库」勾选知识库后系统才在后台自动绑定。 | 更新 `docs/evidence/agent_export/agent_ux_v9_upgrade_pack.md` 与 `agent_ux_v9_config_patch.json` 明确配置路径。 | 源码级确认 + 操作手册补齐。 |
| **4** | 安全护栏「正则测试预览」输入 `我的电话是13800138000` 提示无命中 | 从 Markdown 文档/聊天框复制正则时，误把首尾反引号（`` ` ``）一起粘进了规则输入框，Python `re` 将反引号视为字面字符导致匹配失败。 | 移除正则首尾反引号；在配置手册中改用独立纯文本代码块提供正则，并高亮标注禁止复制反引号。 | 去掉反引号后 `re.search(r'(?<!\d)1[3-9]\d{9}(?!\d)', '我的电话是13800138000')` 命中 `True`。 |
| **5** | 规划模式实跑 `health-plan-draft` 连续报 3 个沙箱错：`No module named 'skills'`、`argparse unrecognized arguments`、`127.0.0.1:8309 ConnectionError` | **忽略了 Nexent 运行时源码与容器网络拓扑的 4 个测试盲区**（详见下文第二节深度复盘）。 | ① `triage_and_clarify.py`、`response_formatter.py` 改为零依赖纯标准库自包含；② `bp_record_analyzer.py` 等兼容 `parse_known_args`；③ 从 `health-plan-draft` 等 6 个包移除沙箱 HTTP 桥接脚本，在 `SKILL.md` 与 `duty_prompt` 明确“计算走沙箱、图谱走原生 MCP、双签走外部 A2A 协作智能体”；④ 在 `validate_skill_zip()` 新增 `python3 -I` 孤立执行门禁与禁止 `127.0.0.1:8309/8350` 检查。 | 在真实 `nexent-runtime-sandbox` 容器内 `docker exec` 实跑 `health-plan-draft.zip` 的 3 个脚本全部 `rc=0`；`tests/test_epic_skill_workflow.py` `10/10` 通过。 |

---

## 二、重点复盘：为什么第 5 题在交付时单测全绿（13/13 + 10/10），一上真实 Nexent 就报错？

这次故障暴露了“**本机进程内单元测试 + 静态语法检查 ≠ 真实目标容器运行时**”的经典工程盲区，具体体现在以下 4 点：

1. **打包校验只做 `py_compile` 静态编译，未执行真实孤立运行**：
   - 旧版 `skills/build_epic_skill_zips.py` 仅调用 `py_compile.compile()` 检查语法，不会执行 `import` 语句，放过了 `from skills.domain_loader import DomainProfileLoader`。
   - 同时 `tests/test_epic_skill_workflow.py` 在开头手动写了 `sys.path.insert(0, str(ROOT))`，在完整代码仓库里永远能导入 `skills`；而上传到 Nexent 后，沙箱仅解压单个 ZIP（如 `.../skills/health-plan-draft-xxx/`），没有外层 `skills/` 包，运行时立即崩溃。
2. **Mock 单测掩盖了 Docker 容器网络硬隔离**：
   - `tests/test_epic_skill_workflow.py` 默认传 `use_live_services=False` 走本地逻辑分支，误以为 `run_skill_script` 运行在有网的 `nexent-runtime` 容器中。
   - 经 `docker inspect nexent-runtime-sandbox` 与 `docker network inspect nexent_sandbox_control` 核实：`nexent-runtime-sandbox` 挂载于 **`Internal=true`、`Gateway=""` 的完全断网隔离网络**，无法访问宿主机或 `nexent_network` 上任何服务（`127.0.0.1:8309` / `:8350` 指向沙箱自身回环口，必然触发 `ConnectionError`）。真正处于 `nexent_network` 且可联网调用 MCP（`htn-mcp`/`htn-mcp-fga`）与 A2A（`htn-a2a-auditor:8350`）的是主控运行时容器 `nexent-runtime` 与 `nexent-mcp`。
3. **未提前核对平台工具源码的参数契约**：
   - 查阅 `nexent/sdk/nexent/core/tools/run_skill_script_tool.py` (L43-47) 确认，Nexent v2.7.0 规定 `run_skill_script` 的 `params` 字段为 **string 类型的原始命令行参数**（`"Optional raw command-line arguments"`），而此前 `SKILL.md` 示例误写为 JSON/Python dict，诱导模型在运行时临时拼接未加引号参数触发 `argparse` 报错。
4. **旧配置手册未对照平台最新源码清单做全路径核对**：
   - 旧版 `agent_ux_v9_upgrade_pack.md` 遗漏了「工具与技能 → MCP 工具」勾选列表与「高级设置 → 协作智能体 → 外部 A2A Agent (`http://htn-a2a-auditor:8350/.well-known/agent-card.json`)」接入步骤，现已升级为 V9.1 完整手册（`agent_ux_v9_upgrade_pack.md` + `agent_ux_v9_config_patch.json`）。

---

## 三、沉淀的永久性工程防线（已在代码与校验门禁生效）

1. **Skill 打包离线孤立执行门禁**（`skills/build_epic_skill_zips.py`）：
   - 禁止任何捆绑脚本包含沙箱不可达地址（`127.0.0.1:8309` / `127.0.0.1:8350`）；
   - 解压每个 `.py` 到空白临时目录后，必须通过 `python3 -I <script.py> --help`（`-I` 隔离模式屏蔽环境变量与外层包路径）真实子进程执行校验。
2. **三层能力边界严格分层**：
   - **离线确定性计算**（CSV 统计、槽位分诊、倒金字塔校验） → 走纯标准库 `run_skill_script`；
   - **图谱检索与双时序仲裁** → 走智能体原生 MCP 工具（`search_graph`、`get_evidence_refs`、`compare_guideline_versions`）；
   - **独立质控双签** → 走智能体「协作智能体」外部 A2A 1.0 协议直连 `htn_clinical_evidence_auditor`（`:8350`）。
3. **跨平台集成工作流原则（拟通过 `AGENTS.md` 规则固化）**：
   - 涉及平台（Nexent）或 Docker 容器集成时，**先查真实运行时源码（工具定义/前端过滤/参数 schema）与真实容器网络拓扑（`docker inspect` / `docker network inspect`）→ 再在真实目标容器/隔离沙箱内执行冒烟实测**，禁止仅凭本机进程内 Mock 单测或静态语法检查宣布可用。
