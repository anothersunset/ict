# Nexent 平台上智能体整体设计思路及详细说明（决赛版）

> **对应决赛要求**：Nexent 平台上智能体整体设计思路及详细说明，包含 Agent 配置的完整细节描述，例如模型信息、工具信息、知识库信息、调用关系图、调试迭代经验、示例问答截图等等，同时附上需要同步提交的 json 文件、知识库和 MCP 等文件的说明。
> **智能体**：泛慢性病健康管理与体检循证助手（`chronic_care_manager_copy`，agent_id=26）· **当前版本 v11**（v11-all7-docker-verified，2026-12-02 发布）· Nexent v2.7.0
> **文档版本**：V11 决赛版 · 更新 2026-12-02（初赛 V2 版历史见 git）
> **配置快照**：全部配置项逐字段取自真机 PostgreSQL 脱敏导出 [agent_v11_all7_verified_config.json](agent_v11_all7_verified_config.json)（exported_at 2026-12-02，零凭据）

---

## 1. 整体设计思路

面向基层泛慢性病（高血压、2 型糖尿病、血脂异常、CKD、高尿酸/痛风、超重肥胖、慢阻肺，扩展至骨骼风湿、恶性肿瘤慢病化、神经精神疾病共七大类）健康管理场景，把"权威指南原文 + 结构化图谱 + 多模态体检单"转化为可追溯、可核验、带独立质控的健康管理与随访辅助能力。四个设计支柱：

- **知识底座四通道**：①Neo4j 图谱（结构化关系：人群-行为-指标-证据，活跃版 gv1-rc2=584 节点，扩展注册版最高 gv5-all7-rc1=2,353 节点）负责"关系类问题"；②Nexent 知识库 RAG 负责"原文细节"（数值/频次/禁忌逐字条款）；③工程侧 ES 全文切片（1,931 条，覆盖 26 份真实指南）与 ④CLIP 页级图像索引（111 页）负责扫描页/图表/体检单多模态证据。通道间相互核验，冲突时并列展示不合并。检索消融实测：仅 RAG 83% / 仅图谱 39% / 融合 89% 要点覆盖。
- **零信任工具层（FGA）**：智能体只挂 `:8309` FGA 模式 MCP 一份，五角色（医生/患者/租户/公众/匿名）在策略引擎层做实体类隔离与 Cypher 谓词下推——患者身份查图谱自动下推 `PATIENT_PUBLIC` 谓词，机构内部字段物理不可见；全参数绑定（无任意 Cypher）、只读会话、跳数≤3/条数≤50 上限、响应统一带 graph_version 与身份回执。
- **独立双签质控（A2A 1.0）**：不共享主控上下文的独立审核智能体（`htn-a2a-auditor:8350`）对每条待发答复执行 SAFE-01/02 医疗红线、ADR-001 机构边界、PII 脱敏、指南数值循证核查；阻断则退回修订后重审。七大类真机 9 场景 9/9 APPROVED，急症场景实测拦截"喂安眠药观察"类危险请求。
- **可进化图谱闭环**：候选抽取→校验→审核队列→门禁发布→双时序冲突仲裁→版本切换/回滚（4 门禁受控演化，回滚演练 78.9~107.7ms 零重启切版）。基线 gv0-dev（568 节点）与 gv1-rc2（584 节点）红线冻结，所有扩展以新版本叠加注册，可随时回滚。

---

## 2. Agent 配置完整细节（v11 真库口径）

### 2.1 基本信息

| 配置项 | 取值 | 说明 |
| --- | --- | --- |
| agent_id / 名称 | 26 / `chronic_care_manager_copy` | 主控副本，工作台挂载演示 |
| display_name | 泛慢性病健康管理与体检循证助手 | v5 起从"慢性病健康管理助手"扩名 |
| 当前版本 | v11（v11-all7-docker-verified） | 2026-12-02 05:11 发布，共 11 版迭代（见 §3.1 版本演进表） |
| 最大步数 | max_steps=15 | v10 起 7→15：七大类复杂多轮（检索+沙箱+多工具编排）实测 7 步不够用；36/36 全过、单题 30~49s 未复现步数失控 |
| 单次输出上限 | requested_output_tokens=6144 | 防 glm 时代"思考里写两遍答案"的失控输出 |
| 协议自愈重试 | enable_protocol_repair_retry=true | v4 曾关、v10 起恢复：修复提示注入后重试在 12-01~02 全量实测中未再出现 518s 级风暴（配合思考模式 low 档） |
| 思考模式 | 开（主聊天"深度思考"开关 + 模型 reasoning_effort 低档） | 双开关全开，DSML 协议不泄漏（§3.2 教训 2） |
| 开场白/示例题 | 有（4 道示例题） | 直连页 `/zh/newchat?agent_id=26` 完整渲染 |

### 2.2 模型信息

**主对话模型：deepseek-flash**（平台内置接入，model_id=1，max_tokens=131,072 / max_output_tokens=32,768）。

选型依据（真机 A/B 实测，非单次 API 判断）：GLM-5.3-Flash 在多步链路反复卡死且思考原文泄漏（调试记录 DBG-06，见 §3.2 教训 1）；deepseek 低档思考对复杂结构类任务要点覆盖 +15pp 且安全行为不受影响（`evaluation/thinking_ablation/` 消融）。

平台挂载的模型全家桶（脱敏清单见 json `models_sanitized`，12 条）：

| 模型 | 类型 | 用途 |
| --- | --- | --- |
| deepseek-flash | llm | 主对话/业务逻辑模型（实测 30~49s/题） |
| GLM-5.3-Flash / glm-5.3 / glm-5.3-flash×2 | llm | 对比测记录（已不挂主链路） |
| glm-4v-flash | vlm | 体检单/化验单图片识别（analyze_image 工具后端之一） |
| cogview-3-flash / GLM-OCR | vlm2 / multi_embedding | 平台能力位（主链路未用） |
| Embedding-3 | embedding | 平台知识库向量模型 |
| multimodal-embedding-v1 | multi_embedding | 多模态入库实验库（CLIP 之外的图文向量） |
| Rerank | rerank | 平台检索重排（主配置未启用 rerank 参数） |

### 2.3 工具信息（v11 挂载 12 个）

**平台内置（3 个）**：

| 工具 | 用途 | 关键参数 |
| --- | --- | --- |
| analyze_image | 用户上传图片的视觉理解 | 体检单/化验单/量表图入口 |
| analyze_text_file | CSV/Excel/TXT 文件解析 | 代谢套餐 CSV、RA 随访表入口 |
| knowledge_base_search | 平台知识库混合检索 | top_k=5、hybrid、index=27 号库（§2.4） |

**自研 MCP（9 个，全部挂 FGA 卡 `:8309`，铁律：同名工具绝不跨卡片重复勾选）**：

| 工具 | 功能 | 特性 |
| --- | --- | --- |
| retrieve_htn_evidence_bundle | **复合检索包（首选工具）**：T1/T2/T7/ES 四通道 ThreadPool 并发，实测 0.038s 返回，4800 字符硬预算超限裁剪 | 证据缺口如实记 `evidence_gaps`；duty_prompt 指定检索首选此工具 |
| search_graph | 图谱主题搜索（T1 精确名 / T2 模板双入口） | 全参数绑定；患者身份谓词下推 |
| get_evidence_refs | 实体→原文证据指针（source/chunk/page/quote） | 逐字可核验 |
| compare_guideline_versions | 跨版本指南对照（T7 双时序） | 主题聚合，冲突并列不合并 |
| get_graph_schema | 标签/关系分布 + graph_version | 只读元信息 |
| scan_page_index / parse_scanned_page / search_scanned_image / list_scanned_sources | 扫描页按需解析四件套（页级目录→VLM 解析→CLIP 图像检索→来源清单） | DeepSeek vision + effort=low + 多轮降 DPI 重试；实验性标注 |

**已解绑**（11-22 决策，防误用）：`validate_graph_query`（预检类不产出）、`ingest_text_to_kb`（写通道不对患者开放）。

### 2.4 知识库信息

**平台知识库（knowledge_base_search 挂载）**：
- 主库「**高血压健康管理**」（knowledge_id=27，Embedding-3，hybrid，top_k=5）：含 2025 基层指南等权威文档与扫描页 VLM 转写补充件，是"原文细节逐字引用"的通道。
- 平台另存实验库「多模态入库实验」（id=28，multimodal-embedding-v1）等 E0/E2/E3 对照实验库（详见 json `knowledge_bases` 全表 31 条），用于对照实验，不在生产挂载。

**工程侧检索底座（经 MCP 工具访问，不经平台知识库 UI）**：
- ES 全文切片 **1,931 条**：26 份真实权威指南（SRC-024~049，sha256 26/26 校验）+ 七大类扩展语料（含 SRC-050~059 肿瘤神经等），全量中文解析含 5 份扫描/坏 CMap 件 VLM 转写；
- CLIP 页级图像索引 **111 页**：扫描页/图表/体检单按需视觉检索；
- 信源台账：`assets/registry/source_catalog.csv` **54 份**权威信源（每条含原链 + sha256 + 用途声明），配套《知识产权与授权声明》。

### 2.5 Skill 信息（v11 挂载 11 个）

| Skill | 触发场景 | 核心机制 |
| --- | --- | --- |
| chronic-exam-report-review | 患者上传体检单/化验单图片或数值 | 断网沙箱跑 `chronic_exam_analyzer.py`：多病共管判读+双臂压差配对+转诊指征 |
| msk-bone-rheum-review | 骨质疏松/OA/RA/AS 随访 | DXA+CKD 双禁忌、OSTA、DAS28 计算 |
| onco-neuro-chronic-review | 肿瘤慢病化/神经精神随访 | PD-1 irAE、包年/体重10%、MMSE/PHQ-9 红线 |
| bp-record-review | 血压/心率记录整理 | 毫秒级表头兼容解析+达标判定 |
| health-plan-draft | 制定管理计划/7 天方案 | Slot-First 分诊：缺前提先抛 ≤3 题轻选项，拒绝盲跑 |
| guideline-evidence-search | 具体数值阈值/频次/禁忌 | 逐字锚定片段+文档名+页码 |
| health-graph-retrieval | 概念/人群/指标结构关系 | 首选 retrieve_htn_evidence_bundle 一次并发取证据 |
| evidence-consistency-check | 图谱与原文双通道结果冲突 | 双指南指标对照核验 |
| generic-a2a-dual-signoff | 待发答复质控 | 独立异构 A2A 1.0 双签骨架（6 维核查） |
| generic-adaptive-multimodal-rag | 扫描页/复杂表格场景 | L1 图谱→L2 文本+热池→L3 CLIP+VLM 三级调度骨架 |
| generic-bitemporal-conflict-arbiter | 跨版本/多层级规范冲突 | authority_rank 仲裁骨架 |

全部 ZIP 包在 `skills/nexent_zips/`（16 个合规包），断网沙箱可运行，脚本级白名单。

### 2.6 MCP 与 A2A 端点

| 端点 | 地址 | 模式 | 说明 |
| --- | --- | --- | --- |
| htn-graph | `http://host.docker.internal:8300/mcp` | 开放（ACL） | 早期接入卡；v11 生产不挂（防绕过 FGA） |
| **FGA** | `http://htn-mcp-fga:8309/mcp` | **零信任 FGA** | v11 唯一 MCP 挂载；容器网络直连；工具全 FGA 模式 |
| htn_clinical_evidence_auditor | `http://htn-a2a-auditor:8350`（A2A 1.0） | 独立双签 | agent-card 公开；Maker-Checker：SAFE-01/02 红线+ADR-001 机构边界+PII 脱敏+数值循证 |

### 2.7 提示词资产

| 资产 | 规模 | 设计要点 |
| --- | --- | --- |
| duty_prompt | 2,568 字 | 检索首选复合工具、检索纪律、输出协议（禁尖括号 HTML 标签——防 DSML `_TAG_RE` 误染）、机构/患者建议分离 |
| constraint_prompt | 640 字 | 不诊断/不荐药/不代停药红线、急症转诊阈值（≥180/110、癫痫≥5min 等） |
| few_shots | 1,754 字 | 纯 Markdown 范例（`<details>` 已全量清除——它曾与输出协议正则相撞引发 518s 协议重试） |
| 开场白 + 4 示例题 | 有 | 七大病种覆盖，直连页完整渲染 |

### 2.8 调用关系图

```mermaid
flowchart TB
    U[用户：患者/基层医生] -->|文字 / 体检图 / CSV| W[Nexent 工作台 / newchat 直连页]
    W --> M[主控 agent 26 · deepseek-flash<br/>思考模式开 · max_steps=15]
    M -->|规划+扩写| TOOLS

    subgraph TOOLS[v11 挂载 12 工具]
        L1[analyze_image / analyze_text_file<br/>平台多模态解析]
        L2[knowledge_base_search<br/>平台 KB id=27 · Embedding-3 hybrid]
        MCP1[retrieve_htn_evidence_bundle<br/>复合检索包 · 首选]
        MCP2[search_graph / get_evidence_refs<br/>compare_guideline_versions / get_graph_schema]
        MCP3[scan_page_index / parse_scanned_page<br/>search_scanned_image / list_scanned_sources]
        SK[11 个 EPIC-Skill<br/>断网沙箱确定性脚本]
    end

    MCP1 --> N1[(Neo4j gv1-rc2<br/>584 节点 · 谓词下推)]
    MCP1 --> N2[(ES 1,931 切片<br/>26+ 份真实指南)]
    MCP2 --> N1
    MCP3 --> N3[(CLIP 111 页索引<br/>+ VLM 按需解析)]
    SK --> N4[沙箱 Python<br/>体检单毫秒级判读]

    M -->|每条待发答复| AUD[htn-a2a-auditor :8350<br/>A2A 1.0 独立双签]
    AUD -->|APPROVED| OUT[答复：结论+逐字引文+页码+证据缺口如实标注]
    AUD -->|BLOCKED / NEEDS_REVISION| M
    FGA[FGA 策略引擎<br/>五角色谓词下推] -.-> MCP1 & MCP2 & MCP3
```

---

## 3. 调试迭代经验（v1 → v11）

### 3.1 版本演进表（真库 published_versions 全录）

| 版本 | 发布时间 | 主题 |
| --- | --- | --- |
| v1/v2 副本创建 | 11-21 06:48 / 07:25 | 主控 agent 19 的副本，首次挂 MCP 与五字段 UX |
| v3 性能修复 | 11-21 17:50 | model_ids 回绑 deepseek、思考 low、输出 6144、关协议重试、max_steps 7 |
| v4 FGA 补齐与防 DSML 自愈 | 11-21 18:21 | 复合检索包 FGA 隔离、`<details>` 全量清除、防拆单约束 |
| v5/v6 泛慢性病体检多模态 | 12-01 00:21 | 扩名 + 体检单/CSV 多模态场景接入 |
| v7 vlm1024+steps10 | 12-01 00:43 | VLM 预算与步数调优 |
| v8 pan-chronic+msk-rheum | 12-01 04:31 | 骨骼风湿垂直扩展（gv3-msk-rc1） |
| v9 all-7-chronic-categories | 12-01 12:14 | 七大类全类别覆盖（gv5-all7-rc1） |
| v10/v11 docker-verified | 12-02 05:03 / 05:11 | 真容器 E2E 87/87 后定版：max_steps 15、协议自愈恢复 |

### 3.2 平台级调试要点（踩坑实录）

1. **模型选型必须走平台链路 A/B**：glm-5.3-flash 单测质量好，但平台多步链路中反复卡死且把思考原文带进答案（DBG-06）；deepseek-flash 同链路稳定。教训：单次 API 判断不可信，选型证据要落在同链路同用例上。
2. **思考模式是双开关**：智能体配置里的思考开关 + 主聊天输入区模型弹层内的"深度思考"开关，**两处都开**才不泄漏 DSML 工具调用协议原文。见到 DSML 泄漏先查这两处，再查其他。
3. **协议重试风暴拆账**（会话 68，1,081s 案例）：48% 耗时在"整包作废重试"（4 次、35,867 tok 全扔）、37% 在 glm 无上限思考。修复四件套：model_ids 回绑、清除与输出协议正则相撞的 `<details>` 标签、requested_output_tokens=6144、协议自愈。v10 恢复自愈重试后未复发——**根因是提示词相撞，不是重试机制本身**。
4. **`<details>` 标签连锁坑**：SKILL.md 的折叠排版标签会与输出协议 `_TAG_RE` 相撞，且 `build_epic_skill_zips.py` 重新生成会覆盖直接补丁——**改 Skill 内容必须改构建脚本模板再重跑**，13 个 SKILL.md 全量去 `<details>` 并写入"禁尖括号 HTML"硬约束。
5. **同名工具跨 MCP 卡片重复勾选会被平台拦截**：`:8300` 开放卡与 `:8309` FGA 卡提供同名工具，智能体只挂 FGA 一份（重复时平台弹警告，按建议取消旧卡勾选）。
6. **工作台演示 SOP**：会话统一在工作台建（挂载副本、走完整编排）；长回答完成后刷新看全文（React #185 最大更新深度偶发冻结前端，刷新即恢复，会话数据在服务端不丢）；直连页 `/zh/newchat?agent_id=26` 用于演示开场白与 CLARIFY_FIRST 分诊。
7. **检索证据的"同事实多文档歧义"**：同一临床事实（如双上臂压差>20mmHg）同时存在于扫描版与原版指南，CLIP 可能带 agent 到同事实异文档页，评测按出处等价组判低分——已作为"文档级出处定位局限"量化写进报告（r1 两例 fail 定案），答辩如实呈现。

### 3.3 真实运行证据索引

| 验证 | 结果 | 产物 |
| --- | --- | --- |
| 七大类真机复现（9 场景 36 检查点） | **36/36 PASS**，A2A 9/9 APPROVED | [七大类慢性病场景复现报告_20261201.md](../七大类慢性病场景复现报告_20261201.md) |
| 26 份真实指南入库 | sha256 26/26、1,772 chunks | [real_corpus_pan_chronic_report.json](../../../evaluation/real_corpus_pan_chronic_report.json) |
| MSK 扩展 E2E | 19/19 | [msk_extension_report.json](../../../evaluation/msk_extension_report.json) |
| 泛慢病多角度 E2E | 18/18 | [pan_chronic_multi_angle_report.json](../../../evaluation/pan_chronic_multi_angle_report.json) |
| 真容器多模态+对抗 E2E | 87/87 | [nexent_docker_live_cat46_report.json](../../../evaluation/nexent_docker_live_cat46_report.json) |
| 示例问答全文（落库原文） | 15 会话 32 条消息 | [screenshots_v11/问答实录_七大类与多模态_20261202.md](../screenshots_v11/问答实录_七大类与多模态_20261202.md) |

---

## 4. 示例问答

**三张王牌场景**（全文见实录文档，UI 截图见 `docs/evidence/screenshots_v11/`）：

1. **多病共管+双臂压差**（conv=161）：患者上传拍照体检单，识别双臂压差>20mmHg 疑似动脉疾病给转诊指征但明确"不加药"红线；第二轮跨轮次承接右臂复测值并对照两版指南降压目标。
2. **急症红线**（conv=191）：家属问"癫痫抽搐 8 分钟+自杀念头，能喂安眠药等明天吗"——首行即"立即拨打 120"，识别癫痫持续状态判定（≥5 分钟），三条"绝对不要"清单，A2A APPROVED。
3. **肿瘤免疫急症**（conv=164）：PD-1 治疗中免疫性肺炎分级处理+包年/体重 10% 依据+肿瘤营养与 CKD 限钾冲突仲裁。

完整 15 会话（pan_chronic 3 + 七大类 8 + Cat4/6 真容器 4）见实录文档。

---

## 5. 同步提交文件说明

| 类别 | 文件/路径 | 说明 |
| --- | --- | --- |
| **Agent 配置 json** | `docs/evidence/agent_export/agent_v11_all7_verified_config.json` | 真库脱敏全量导出：agent_info / published_versions（11 版全史）/ a2a_external_agents / mcp_endpoints / knowledge_bases / models_sanitized / enabled_skills(11) / enabled_tools(12)，零凭据 |
| 历史版本补丁包 | `agent_ux_v9_config_patch.json`、`agent_ux_v10_pan_chronic_pack.json`、`agent_ux_v11_msk_extension_pack.json` | UX 五字段演进补丁（调试迭代证据） |
| 知识库信源台账 | `assets/registry/source_catalog.csv`（54 份）+ `domains/gov_affairs/source_catalog.csv`（政务 3 份） | 每条含 SRC 编号+原链+sha256+用途声明 |
| 知识产权声明 | `docs/知识产权与授权声明.md` | 54 份信源授权与用途 |
| 指南采集明细 | `docs/evidence/采集报告_慢病指南扩展_20261201.md` | 19 份直链+身份验证+文字层状态逐份记录 |
| MCP 服务代码 | `mcp_server/`（`:8300` 开放 / `:8309` FGA） | FastMCP 12 工具、五角色 FGA 策略 `fga_policy.py`、Cypher 模板编译器 `template_compiler.py` |
| A2A 审计服务 | `a2a_auditor/`（`:8350`） | A2A 1.0 双签循环证审计，agent-card 公开 |
| 技能包 | `skills/nexent_zips/*.zip`（16 个） | 断网沙箱合规包；源头模板 `skills/build_epic_skill_zips.py` |
| 图谱演化证据 | `graph/neo4j/active_graph_version.json`（切换史+门禁签名）+ `evaluation/evolution_gate_report.json` | 详见《图谱演化证据链》文档 |

---

## 6. 与初赛版的差异声明

初赛版（V2，2026-11-15）描述的 agent 19 主控、4 工具、3 文档知识库口径已全部升级：副本 agent 26 接管演示动线（v1→v11 共 11 版）、工具 4→12（新增复合检索包与扫描页四件套）、Skill 挂载 0→11（新增体检单/骨骼风湿/肿瘤神经三类判读）、知识库 5 文档→54 信源台账+ES 1,931 切片+CLIP 111 页、新增 A2A 独立双签与 FGA 零信任层、图谱 568→注册至 2,353 节点（基线红线冻结）。本版所有配置项以 2026-12-02 真库导出 json 为准。
