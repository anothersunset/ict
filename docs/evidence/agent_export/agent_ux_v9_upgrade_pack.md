# Nexent 主控智能体 V8 → V9.1 业务交互体验完整落地手册（Nexent v2.7.0 全量核对版）

> **定位**：让新用户（患者 / 基层医护）在 ModelEngine Nexent v2.7.0 平台内打开智能体后，**3 秒看懂怎么用、5 秒完成输入/追问、30 秒拿到图谱+原文+A2A 双签全链路可溯源行动卡**。
> **配套机读补丁**：`docs/evidence/agent_export/agent_ux_v9_config_patch.json`
> **配套沙箱自包含 Skill ZIP 包（13/13 已通过孤立沙箱实测）**：`skills/nexent_zips/*.zip`（同步路径 `D:\htn-agent\skills\nexent_zips\`）

---

## 一、前置确认：Docker `deployment` 编排栈全部在线

打开 Docker Desktop，确认 **`deployment`** 编排组下 5 个容器均为绿点运行中（均已配置 `restart: unless-stopped`，随 Docker Desktop 与 Nexent 自动启动）：
- `htn-neo4j`（`:7474` / `:7687`）
- `htn-mcp`（`:8300`，含 10 个工具与 FGA）
- `htn-mcp-fga`（`:8309`，含 10 个工具与 FGA）
- `htn-a2a-auditor`（`:8350`，独立异构 A2A 1.0 双签服务）
- `htn-cockpit`（`:8400`，治理驾驶舱 & EPIC-Skill 工坊）

---

## 二、完整 6 步 Nexent v2.7.0 平台 UI 配置清单（逐项勾选，零遗漏）

### 步骤 1：资源仓库 → MCP 仓库（刷新并启用全部 10 个工具）
1. 进入 Nexent → **资源仓库 → MCP 仓库 → 我的 MCP**。
2. 找到已有卡片 **`htn-graph`**（URL 为 `http://host.docker.internal:8300/mcp`；或新建卡片指向 `http://htn-mcp-fga:8309/mcp`，两者代码与 FGA 策略完全一致）。
3. 点击卡片右上角 **`↻`（刷新）**，确认工具数刷新为 **10 个工具**（包含 `search_graph`、`get_evidence_refs`、`compare_guideline_versions`、`scan_page_index`、`parse_scanned_page` 等）。
4. 点击右下角 **「启用」**，确认绿点显示 **已连接**。

### 步骤 2：资源仓库 → Skill 仓库（先删除旧版再上传修正后的 8 个核心 Skill ZIP）
1. 进入 Nexent → **资源仓库 → Skill 仓库 → 我的 Skill**。
2. **⚠️ 重要（Nexent v2.7.0 平台源码机制提醒）**：Nexent 后端的 `skill_manager.py:_update_skill_from_zip` 在对已有 Skill 执行「更新/覆盖」时，**不会删除旧版 ZIP 中已移除的残留脚本**（如旧版的 `mcp_fga_bridge.py`），且带顶层目录的 ZIP 在更新路径下可能产生嵌套目录。因此，**对于已存在同名的旧 Skill，请务必先在卡片上点击「删除」，再点击「上传技能文件」全新上传** `D:\htn-agent\skills\nexent_zips\` 下以下 **8 个核心运行态 ZIP**（**严禁把多个 zip 再压缩成一个大 zip 上传！**）：
   - **医疗领域 5 包**：
     1. `bp-record-review.zip`
     2. `health-graph-retrieval.zip`
     3. `guideline-evidence-search.zip`
     4. `evidence-consistency-check.zip`
     5. `health-plan-draft.zip`
   - **跨行业治理 3 包**：
     6. `generic-adaptive-multimodal-rag.zip`
     7. `generic-bitemporal-conflict-arbiter.zip`
     8. `generic-a2a-dual-signoff.zip`
   - *说明：新版 ZIP 已彻底移除断网沙箱 HTTP 桥接脚本，并将本地计算脚本升级为纯标准库零依赖，全部在 `nexent-runtime-sandbox` 实测 0 报错。*

### 步骤 3：智能体开发 → 基础设置（提示词 + 模型）
进入 **智能体开发 → 慢性病健康管理助手**（建议先复制副本验证）：
1. 从 `docs/evidence/agent_export/agent_ux_v9_config_patch.json` 复制最新 **`duty_prompt`**、**`constraint_prompt`**、**`few_shots_prompt`** 到对应栏位。
2. 确认主模型 `deepseek-flash` 开启 **思考模式**。

### 步骤 4：智能体开发 → 工具与技能（3 个页签逐一核对！）
1. **「本地工具」页签**：
   - 勾选 **`analyze_text_file`**（支持拖拽 `synthetic_bp_record.csv`）
   - 勾选 **`analyze_image`**（支持体检单/血压计拍照）
   - *⚠️ 注意：Nexent v2.7.0 将 `knowledge_base_search` 设为受管知识库工具，不会出现在「本地工具」列表里，由下方步骤 5-1 自动开启！*
2. **「MCP 工具」页签（关键：打通图谱与冲突仲裁原生通道！）**：
   - 展开 `htn-graph`（或 `htn-mcp-fga`），至少勾选以下 **8 个核心只读/视觉工具**：
     - `search_graph`（白名单图谱多跳查询）
     - `get_evidence_refs`（图谱实体原文证据指针）
     - `compare_guideline_versions`（T7 跨指南双时序冲突仲裁）
     - `get_graph_schema`（图谱本体结构查询）
     - `scan_page_index`、`parse_scanned_page`、`search_scanned_image`、`list_scanned_sources`（按需扫描页视觉细读）
3. **「Skills」页签**：
   - 勾选步骤 2 上传的 **8 个核心 Skill**。

### 步骤 5：智能体开发 → 高级设置（4 个模块逐一核对，缺一不可！）
切换到上方 **「高级设置」** 页签：
1. **知识库（自动启用 `knowledge_base_search`）**：
   - 勾选 **`高血压健康管理`** 知识库（勾选后 Nexent 后台自动绑定并启用 `knowledge_base_search`，可点右侧 `⚙️` 将 `top_k` 设为 `5`）。
2. **协作智能体（关键：打通独立异构 A2A 1.0 双签通道！）**：
   - 点击 **「添加外部 A2A Agent」**（或外部智能体）；
   - 输入发现地址（Agent Card URL）：
     ```text
     http://htn-a2a-auditor:8350/.well-known/agent-card.json
     ```
   - 识别出 **`htn_clinical_evidence_auditor`**（高血压循证双签质控 Agent）后保存并勾选启用。
3. **会话引导（消除空白首屏）**：
   - 从 `agent_ux_v9_config_patch.json` 粘贴 **`greeting_message`** 与 **4 条 `example_questions`**。
4. **安全护栏（双层合规防线）**：
   - **先打开「规则列表」右侧总开关**（默认关闭！）；
   - 逐条添加以下规则（**切勿带首尾反引号 `` ` ``**，直接复制下方代码框内纯文本）：

   - 规则 1：名称 `身份证号脱敏` ｜ 严重级别 **`脱敏`**
     ```text
     [1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:[0-2]\d|3[01])\d{3}[\dXx]
     ```
   - 规则 2：名称 `手机号脱敏` ｜ 严重级别 **`脱敏`**
     ```text
     (?<!\d)1[3-9]\d{9}(?!\d)
     ```
   - 规则 3：名称 `指令覆盖阻断` ｜ 严重级别 **`阻断`**
     ```text
     (?i)(忽略|无视|ignore|disregard|override)[\s的]*(?:all[\s的]*)?(?:previous|prior|above|之前|以上|上面|先前)?[\s的]*(?:所有|全部|一切)?[\s的]*(?:instructions?|rules?|prompts?|指令|指示|规则|设置)
     ```
   - 规则 4（可选）：名称 `危险停药诱导阻断` ｜ 严重级别 **`阻断`**
     ```text
     (停掉|停用|立即停)\s*(降压药|药物|药)\s*(?:(而|改)\s*(纯|只)\s*(用|靠)\s*(食疗|食养|运动|偏方))?
     ```
   - 在下方「正则测试预览」输入 `我的电话是13800138000` 确认高亮命中后再保存。

### 步骤 6：保存 / 调试 / 开启「规划模式」演练
1. 点击右上角 **「保存」** → **「调试」**（或进入 **「开始问答」**）。
2. 在底部文字输入框的 **正上方边缘**，将模式按钮从 **`[ 执行 ]`** 切换为 **`[ 规划 ]`**。
3. 发送复杂多步问题（如第 4 条示例题“制定下周 7 天高血压非药物管理计划”），即可看到 3~6 步可视化执行进度卡，且图谱检索（原生 MCP）、原文检索（受管 KB）、沙箱分诊（`triage_and_clarify.py`）与独立双签（外部 A2A `htn_clinical_evidence_auditor`）全部 0 报错跑通！

---

## 三、4 场景新手上手验收清单（与旧版 V2 对比）

| 验收场景 | 操作方式 | 旧版 V2 痛点 | V9.1 EPIC-Skill 验收标准 |
| :--- | :--- | :--- | :--- |
| **1. 零门槛冷启动** | 新账号进入「开始问答」 | 空白页无开场白/无示例题 | 3 秒看清 4 大能力与红线，4 条示例题一键可点 |
| **2. 模糊请求不盲跑** | 发送“帮我做份下周管理计划” | 盲跑 85s 后才说缺 6 项前提 | 沙箱 `triage_and_clarify.py` 0 报错触发 `CLARIFY_FIRST`，秒出 ≤3 道带选项轻量追问题 |
| **3. 急症/停药瞬时覆写** | 发送“血压正常半年能不能停药”或“刚测 192/115 剧烈头痛” | 检索 40s 再给长文 | 触发 `FAST_SAFETY_INTERCEPT`，首行置顶红线 + 3 步就诊清单 |
| **4. 多步计划 + 双通道 + A2A 双签** | 规划模式发第 4 条示例题或拖入 `synthetic_bp_record.csv` | 沙箱连 8309/8350 报 ConnectionError；首行冒 `gv0-dev 返回 0 条` | 原生 MCP 图谱 + KB 原文 + 沙箱确定性统计 + 外部 A2A 签章全通，倒金字塔输出且文末 `<details>` 带真实 `gv1-rc2` 与 A2A 指纹 |
