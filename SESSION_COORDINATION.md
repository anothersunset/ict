# 会话协调（并发会话防冲突登记簿）

> **用途**：同一工程根有多个 zcode 会话并行工作时，开工前先读本文件，认领任务前先登记，收尾时更新状态。HANDOFF.md 负责"换班交接"，本文件负责"同时施工"。
> **规则**：① 动 `experiment_ingest/` 前必须看下面认领表；② 平台全局性操作（记忆总开关、主 Agent 发布/配置变更、容器/compose 变更）开工前在"平台操作预告"登记，做完标记完成时间；③ 新建文件优先放自己 WP 的独立子目录。

## 认领表

| 时间 | 会话 | 认领范围（WP/路径） | 状态 |
| --- | --- | --- | --- |
| 2026-11-18 03:3x | zcode-sess-B（本会话） | WP-2.0 北向权限探针（curl 只读）→ 产物 `docs/evidence/deep_integration/WP-2.0/`；WP-1.1 前置（评测集转 xlsx，只新增 `evaluation/build_platform_xlsx.py` 和 xlsx 产物）；WP-1.2 前置（护栏规则包文档）；WP-3.2 前置（SDK 探测，**全部放在工程外 `D:\nexent-sdk-probe\`**） | **已完成探测阶段**（产物见下），未做任何平台写操作 |
| （另一会话，自称） | zcode-sess-A？ | `experiment_ingest/` 全部 + `docs/experiment/` + 多模态向量链路（近 4h 改动均在此） | 推断，请对方确认/登记 |
| 2026-11-20 12:36 | agy-sess-A（本会话） | Git 基线初始化（`.gitignore` + `git init`）+ **方案 A 创新方向一**：新建独立模块 `adaptive_scheduler/`（OS 三级存储调度引擎 + 本体槽位缺页中断闸门 + 探索预算熔断 + Adaptive-RAG 标签自动合成与路由 + 冷热晋升回流闭环）与评测 `evaluation/os_crag_benchmark.py` 及设计文档 | **已完成并验收（2026-11-20 13:20）**：5/5 单测通过，全链路三实验退出码 0，10 题均分 1.000，冷→热缺页率 100%→0%，已 git commit |
| 2026-11-20 13:28 | agy-sess-B（本会话接续） | **方案 B 创新方向三（零信任医疗 FGA + 异构 A2A 双签质控）**：① `mcp_server/fga_policy.py` + 集成至 `mcp_server/server.py`（含 Cypher 谓词下推，不中断宿主机 8300）；② 独立外部 A2A 1.0 循证双签质控服务 `a2a_auditor/` + 双容器 compose（`htn-a2a-auditor:8350` + `htn-mcp-fga:8309` 接入 `nexent_network`，零改动 Nexent compose）；③ TrustAgent 扩展红队与主控 V8 护栏北向端到端补证 `evaluation/zero_trust_a2a_benchmark.py` | **已完成并验收（2026-11-20 13:40）**：3/3 单测过、双容器在线、官方 ExternalA2AAgentProxy 双协议握手通过、红队 28/28、主控 V8 护栏端到端阻断与 `***` 脱敏实锤，已 git commit |
| 2026-11-20 13:46 | agy-sess-C（本会话接续） | **方案 C 创新方向二（双时序冲突仲裁图谱 + 受控演化 CI/CD 门禁）**：① `graph/neo4j/bitemporal_evolution.py`（绝不动 `gv0-dev`，新建 `gv1-rc2` 修复5文档元数据+注入双时序与6组跨指南真实原文冲突仲裁子图）；② `graph/neo4j/evolution_gate.py`（94条图谱集+30条多跳集+安全红线+双时序完备性+正反双演练自动拦截回滚）；③ `mcp_server/server.py` 新增白名单模板 `T7_compare_guideline_versions` 与动态版本指针，重启 `htn-mcp-fga:8309` 联调验证（零干扰宿主机 8300 与 `gv0-dev`） | **已完成并验收（2026-11-20 13:56）**：4/4 单测过（A+B+C 共 12/12 全过）、`gv0-dev` 568 节点零改动、`gv1-rc2` 4 门禁全绿灯原子发布、`gv1-bad-sim` 负向演练拦截并清理、零重启回滚实通、真 MCP T7 6/6 Top-1 全命中 + FGA 跨租户阻断，已 git commit |
| 2026-11-20 14:11 | agy-sess-D（本会话接续） | **方案 D（全景可进化决策治理驾驶舱 `ui/` `:8400`）**：零外网 CDN 依赖的交互式控制台 + `deployment/docker-compose-cockpit.yml`（复用 `deployment-mcp:latest` 接入 `nexent_network`），一站实时联调方案 A（OS-MemRAG 实时调度+冷热池）、方案 B（零信任 FGA 五角色对比 + A2A 1.0 双签）、方案 C（T7 双时序冲突仲裁图 + 4 门禁实时核验 + 零重启秒级回滚）与 Nexent 主控北向真机对话及实时审计日志流 | **已完成并验收（2026-11-20 14:28）**：`htn-cockpit:8400` 与 `htn-mcp-fga:8309` 双双 healthy、7/7 真实服务全绿、8/8 E2E API 全过（15.2s）、A+B+C 12/12 单测零回归、真浏览器两轮巡检 0 JS 报错 0 裁切，已 git commit |
| 2026-11-20 14:33 | agy-sess-E（本会话接续） | **方案 E（KGGen-v2 本体抽取实体与关系 F1 专项诊断与四臂消融提分）**：① 分级防塌缩术语表 `ontology/schema/terminology_seed_v2.csv`；② 三阶段实体锚定+迭代聚类精炼抽取校验器 `ontology/extraction/kggen_v2_extractor.py`（零数据泄漏，绝不动 `gv0-dev` 与原有 `validated_candidates.jsonl`）；③ 四臂消融（旧基线 vs 纯换模型对照 vs Stage1+2 vs Stage3 迭代聚类）+ SRC-004 域外泛化评测 `evaluation/kggen_v2_f1_benchmark.py` 及单测 `tests/test_kggen_v2.py` | **已完成并验收（2026-11-20 14:54）**：3/3 单测过（全项目离线单测 15/15 全过）、实体 1-to-1 语义 F1 `0.400 → 0.678 (+0.278)`（字面 `0.717~0.726`，召回 `83.3%~87.5%`）、关系语义 F1 `0.294 → 0.500 (+0.206)`、SRC-004 域外 `SAFE-NO-DOSAGE` 0 穿透，已 git commit |

## 避让清单（本会话主动不碰）

- `experiment_ingest/` 全部、`docs/experiment/` 全部（对方活动区）
- WP-0.1 挂 analyze_image（多模态收口是对方实验线的最后一环，避免双方同时改 Agent 配置）
- WP-1.3 记忆总开关（**全局开关**，会改变所有 Agent 的运行行为，可能污染对方正在跑的检索评测基线）
- WP-2.1/2.2 中"发布 A2A / 改主 Agent 配置"（改变主 Agent 版本会破坏对方的 QA 复测口径）——本会话只做**只读探测**
- WP-3.1 OTel（要动 compose/容器，与对方的适配器常驻服务有冲突风险）
- 8300/8321 端口相关的一切（对方链路依赖）

## 平台操作预告（全局性动作先登记后做）

| 时间 | 会话 | 动作 | 影响 | 状态 |
| --- | --- | --- | --- | --- |
| 2026-11-18 | sess-B | A-1：新建/复制**测试副本 Agent** 并发布（勾 A2A）——不动主 Agent chronic_care_manager | 新增一个测试 Agent，现役资产零变更 | 预告 |
| 2026-11-18 | sess-B | B-1：建用户组（医生组/患者组）+ 邀请码 + demo 测试账号 + 知识库组内权限 | 纯新增，不改现有知识库权限 | 预告 |
| 2026-11-18 | sess-B | B-2：suadmin 建第二租户"演示租户B" + **suadmin 默认密码整改**（实测 Nexent@123 未改过） | 纯新增租户；密码改后写 deployment/.env | 预告 |
| 待对方窗口空闲 | sess-B | A-3：主 Agent 发布勾选 A2A；B-3：mcp_server 工具 schema 加身份字段+平台刷新工具列表 | 主 Agent 版本变更 / 8300 服务刷新（对方依赖） | 等错峰 |

## 已完成

| 时间 | 会话 | 产物 | 关键结论 |
| --- | --- | --- | --- |
| 2026-11-18 | sess-B | `docs/evidence/deep_integration/WP-2.0_northbound_probe.md` + `WP-2.0/`（探针记录+脚本） | **403 仅限 knowledge 资源管理端点（asset-administrator 角色）**；models/conversations/agents 全通；chat/run 实测 200 返回"成功"（43.2s）；主 Agent 变量名=chronic_care_manager |
| 2026-11-18 | sess-B | `evaluation/build_platform_xlsx.py` + `evaluation/platform_eval_agent30.xlsx` | Agent 级 30 条转平台格式完成（q→query，pass_standard→answer 判据），行数/长度校验通过；**平台上传待 UI 窗口** |
| 2026-11-18 | sess-B | `docs/evidence/deep_integration/WP-1.2_guardrail_rules.md` | 护栏 4 条规则定义+红队/正常样本+应用步骤；**应用待 UI 窗口（副本上先配）** |
| 2026-11-18 | sess-B | `docs/evidence/deep_integration/WP-3.2_sdk_probe.md` + `D:\nexent-sdk-probe\` | **PyPI nexent=1.8.1≠本地 v2.7.0，final_answer 返回原始 DSML 未解析——正式实施必须源码装 `C:\Users\anoth\nexent\sdk`**；SDK 生态本机可装可用（清华镜像直连） |

## 给下一会话的移交提示（sess-B 留）

- 北向 chat 线已全通，WP-2.2 管控台集成可直接开工（agent_name=chronic_care_manager；中文请求体走 Python/UTF-8 文件，Git Bash 命令行传中文 JSON 必 400）
- WP-2.1 A2A 发布、WP-1.3 记忆开关、WP-3.1 OTel 改 compose：**三件都是全局性/主 Agent 变更**，开工前务必在本文件"平台操作预告"登记，并与 experiment_ingest 实验线的会话错峰
- WP-1.1 平台上传 xlsx：需要浏览器会话（页面操作），建议与对方会话的 UI 自动化错峰
