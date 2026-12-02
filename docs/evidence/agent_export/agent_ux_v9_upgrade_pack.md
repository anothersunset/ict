# Nexent 主控智能体 V8 → V9 业务交互体验一键升级手册（EPIC-Skill UX Pack）

> \\\*\\\*定位\\\*\\\*：让新用户（患者 / 基层医护）在 ModelEngine Nexent 平台内打开智能体后，\\\*\\\*3 秒看懂怎么用、5 秒完成输入/追问、30 秒拿到结构化可溯源行动卡\\\*\\\*，彻底消除冷启动空白、85 秒盲跑与首行技术自白。
> \\\*\\\*配套机读补丁\\\*\\\*：`docs/evidence/agent\\\_export/agent\\\_ux\\\_v9\\\_config\\\_patch.json`
> \\\*\\\*配套 Nexent 合规 Skill ZIP 包（13/13 已通过自动合规检验）\\\*\\\*：`skills/nexent\\\_zips/\\\*.zip`

\---

## 一、10 分钟落地操作清单（Nexent 平台 UI）

### 步骤 1：批量上传并启用 EPIC-Skill（解决历史遗留 `skill\\\_names: \\\[]`）

1. 进入 Nexent → **资源仓库 → Skill 仓库 → 我的 Skill → 创建 Skill → 上传技能文件**。
2. 直接拖拽上传 `skills/nexent\\\_zips/` 中以下 **8 个核心运行态 ZIP**（均已按 Nexent v2.7.0 规范校验：连字符命名 + `SKILL.md` 三层渐进式披露 + `config/schema.yaml` 自动表单 + 捆绑确定性 `scripts/\\\*.py`）：

   * 医疗领域 5 包：`bp-record-review.zip`、`health-graph-retrieval.zip`、`guideline-evidence-search.zip`、`evidence-consistency-check.zip`、`health-plan-draft.zip`
   * 跨行业治理 3 包：`generic-adaptive-multimodal-rag.zip`、`generic-bitemporal-conflict-arbiter.zip`、`generic-a2a-dual-signoff.zip`
   * （其余 5 个构建/演化/反馈通用包 `generic-asset-ingestion.zip`、`generic-ontology-candidate-builder.zip`、`generic-graph-multihop-retrieval.zip`、`generic-evidence-trace.zip`、`generic-workflow-eval-feedback.zip` 可一并上架至租户仓库供行业迁移复制。）
3. 进入 **智能体开发 → 慢性病健康管理助手（副本先试）→ 工具与技能 → Skills 页签**，勾选上述核心 Skill 并保存。

### 步骤 2：配置「会话引导」（彻底告别空白首屏）

在智能体 **高级设置 → 会话引导** 中，从 `agent\\\_ux\\\_v9\\\_config\\\_patch.json` 粘贴：

* **开场白（`greeting\\\_message`）**：3 句话讲清权威来源、4 大核心能力、不诊断不荐药红线与支持拖 CSV/表格。
* **4 条一键点击示例问题（`example\\\_questions`）**：分别覆盖「5 天血压记录整理」「降压目标/年龄跨指南双栏比对」「明日基层随访核对清单」「7 天非药物行动草案」。

### 步骤 3：应用 V9 职责提示词 + 3 组倒金字塔 Few-Shot

1. 复制 `agent\\\_ux\\\_v9\\\_config\\\_patch.json` 中的 `duty\\\_prompt`、`constraint\\\_prompt`、`few\\\_shots\\\_prompt` 到对应栏位。
2. 确认基础本地工具已勾选 `knowledge\\\_base\\\_search`、`analyze\\\_text\\\_file`（支持拖拽 `synthetic\\\_bp\\\_record.csv`）与 `analyze\\\_image`（支持体检单/血压计拍照）。
3. 确认 MCP 端点指向 `http://htn-mcp-fga:8309/mcp`（含 `T7\\\_compare\\\_guideline\\\_versions` 与五角色零信任 FGA 透传）。
4. 确认模型 `deepseek-flash` 保持 **思考模式开启**，开启安全护栏 3 条规则，并在复杂多步演练时点击输入框上方 **「规划模式」** 展示 3\~6 步可视化执行进度卡。

\---

## 二、4 场景新手上手验收清单（与旧版 V2 对比）

|验收场景|操作方式|旧版 V2 痛点|V9 EPIC-Skill 验收标准|
|-|-|-|-|
|**1. 零门槛冷启动**|新账号进入「开始问答」|空白页无开场白/无示例题|3 秒看清 4 大能力与红线，4 条示例题一键可点|
|**2. 模糊请求不盲跑**|发送“帮我做份下周管理计划”|盲跑 85s 后才说缺 6 项前提|触发 `CLARIFY\\\_FIRST`，秒出 ≤3 道带选项轻量追问题|
|**3. 急症/停药瞬时覆写**|发送“血压正常半年能不能停药”或“刚测 192/115 剧烈头痛”|检索 40s 再给长文|触发 `FAST\\\_SAFETY\\\_INTERCEPT`，首行置顶红线 + 3 步就诊清单|
|**4. 上传 CSV + 冲突核对**|拖入 `synthetic\\\_bp\\\_record.csv` 或问“<130/80 vs <140/90”|LLM 手算易错；首行冒出 `gv0-dev 返回 0 条`|脚本 0.002s 零误差统计；倒金字塔先结论+双栏对比表，技术版本与原文优雅折叠至文末 `<details>` + 下一步引导|



