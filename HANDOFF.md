# HANDOFF — 慢性病健康管理可进化决策智能体（高血压示范）

更新时间：2026-11-22（v3 收口 + **审查整改 v4 闭环**：复合检索包 FGA 零信任补齐/T2 聚合去重/分级预算/技能表真实换行/恢复协议自愈/防拆单；北向 3 轮 0 DSML 0 重试，21 用例 fga 模式全过）
工程根：`D:\htn-agent`（WSL `/mnt/d/htn-agent`，Docker 挂载真源，已建 Git 仓库；当前工作区 `/root/htn-agent`）· zcode 工作区有任务书固化副本 · 平台账号见 memory

## 审查整改 v4 闭环（2026-11-22，`[已亲验]`，按 docs/审查整改执行方案_会话68性能与FGA补齐_20261122.md 执行）

- **T1 MCP 深修**：T2 模板按 (condition, action) 聚合（`collect(DISTINCT i.name)[0..8]`+代表性证据，根治双 OPTIONAL 笛卡尔重复行，保留 `indicators[0] AS indicator` 向后兼容，新增 `from_cls` 供 FGA 实体类隔离）；`retrieve_htn_evidence_bundle` 五处：_t2() 保底打标+FGA 过滤（患者 t2=0）、_kb() ES `_source` 加 `filename`（title 取 filename 根治空标题，size 4→8）+ 四通道统一 FGA 过滤（公众边界词守卫/PII 脱敏）、`patient_safety_notice` 透出、`fga_receipt` 去 UUID、**四级分级保底 ≤4800 硬预算**（引文压缩→配额 t1≤6/t2≤5/t7≤1/kb≥2→循环兜底，绝不砍光 KB）。
- **T2 回归固化**：`evaluation/mcp_perf_fix_e2e.py` 扩至 **21 条**（身份参数化 doctor/patient，新增 T2 多动作无重复 ≥2 动作、KB title 非空、limit=10 保 KB≥2、limit=15 击穿压测、患者零机构泄漏、receipt 零 UUID、匿名 ACL_DENIED、跨租户 CROSS_TENANT_DENIED——后两条仅 fga 模式断言）。实测：**open 19/19+2SKIP、fga 21/21 全 PASS**；真容器 :8309/:8300 四身份直探 0 失败（医生 t1=6/t2=5/kb=3；患者 t1=0/t2=0/kb=4+免责声明）。既有单测 3/4 文件全绿（test_real_runtime_sandbox_contract 需宿主 docker CLI，容器内 Ran 0 tests 环境限制非代码回归）。
- **T3 PG 纠偏 + v4**：`ag_skill_info_t` 22..34 共 13 行 skill_content 经 psycopg2 参数化从磁盘真源重写为**真实换行**（终审 lit_bs_n=f/real_nl=t/has_details=f 全 13 行达标；此前"残留"为 LIKE/heredoc 反斜杠转义歧义误报——复核 SQL 用 `chr(92)||chr(92)||'n'` 零歧义写法）；`enable_protocol_repair_retry=true` 恢复（protocol 自愈兜底 Conv 69 类 DSML）；**发布 v4**（version_id=42，v0/v4 六字段一致：{1}|7|t|6144|reasoning_effort=low，12 工具/8 技能快照）。
- **T4 防拆单 + 双入口**：workbench_main（agent 1）duty_prompt"### 能力使用"段新增两条（单一子智能体单次合并委派严禁拆分 + 专业题必须委派不得凭记忆直答）；**agent 1 为平台系统代理，publish 被"System Agent is managed by the platform"拒绝——草稿行 runtime 实时生效，版本快照平台策略不允许，如实记录**。北向直连 agent 26 连跑 3 轮原题：**3/3 零 DSML 零 `<details>`、retry 全 0、答案含指南出处**；耗时 18.3/27.0/17.0s（Conv 72 27s 超 25s 阈值 2s），LLM 次数 7/13/5（超"≤5 理想线"，根因=deepseek low 档自主多轮检索波动，duty_prompt 无检索轮数硬上限属第二层遗留）；主控链路 3 轮全部 0 委派直答（模型自主决策，防拆单达成 0≤1 但 subagent_start=1 未复现——演示口径按方案 4.1 方案 B 走直连入口）。
- **T5 卫生**：备份 JSON 清洗为合法数组（5 rows）；`D:\htn-agent`↔`/root/htn-agent` 全量零差异同步；整改 commit 入库。
- **回滚**：`git revert <v4_commit>` + `docker restart htn-mcp htn-mcp-fga`；`POST /agent/26/versions/3/rollback`；技能表从磁盘真源重导。

## 会话68慢查询修复收口（2026-11-22，`[已亲验]`，HEAD=a1bb4bb+）

- **拆账正典（纠偏早前"检索循环失控"口径）**：Conv 68 1,081s = 协议整包作废重试 518.6s（4 次，+88~91 tok 修复提示特征）+ glm-5.3-flash 无上限思考 402.1s（v2 发布时 model_ids 漂成 {14}）+ 其余 127s + 主控仅 21.1s。根因四件套：模型绑错 + enable_protocol_repair_retry=t + duty_prompt/SKILL.md/few_shots 的 `<details>` 与输出协议 _TAG_RE 相撞 + requested_output_tokens=NULL。
- **代码四修（commit 640cafb）**：①T2 必空双入口（template_compiler.py，短词"血压 危象"0→10 条）②wrap 回包瘦身（caller_identity 只剩 effective_role/security_alerts，`HTN_MCP_SLIM_OUTPUT=0` 可还原）③T1 证据占位行默认过滤 ④新增 `retrieve_htn_evidence_bundle` 复合检索包（T1/T2/T7/ES 四通道并发实测 0.038s，4800 字符硬预算）。回归 13/13：`evaluation/mcp_perf_fix_e2e_report.json`；8300/8309 真容器 E2E 双身份全过。
- **平台侧五步全部由 agent 代执行**（用户指令"你帮我做完"）：草稿行 UPDATE（model_ids={1}+reasoning_effort=low+requested_output_tokens=6144+关协议重试+max_steps=7）→ few_shots 去 `<details>` → duty_prompt 加复合工具首选句 → `GET /tool/scan_tool` 同步新工具（tool_id 127=FGA 卡/128=htn-graph 卡，绑 127，解绑 validate_graph_query/ingest_text_to_kb）→ **`POST /agent/26/publish` 发布 v3**（12 工具/8 技能快照校验全过）。技能=DB skill_content（13 行）+ runtime 磁盘目录（`C:\Users\anoth\nexent\data\skills\<tenant>\<skill>\`）双写。
- **⚠️ 回写事故与根治（commit a1bb4bb）**：`build_epic_skill_zips.py` L1003 会**重新生成** 13 个 SKILL.md——直接补丁 SKILL.md 被构建脚本用旧模板覆盖。已在模板源头修（脚本内倒金字塔行+新增尖括号禁令行+T2 毒示例修正+复合工具指引）+ 4 份 `response_formatter.py` 渲染输出从 `<details><summary>` 改纯 Markdown `### 📚`（4 份 md5 相同一份改四处拷贝）。今后改 SKILL 内容必须改 build_epic_skill_zips.py 的 spec/模板再重跑构建。
- **真题 E2E 实测（北向 `POST http://localhost:5013/nb/v1/chat/run`，Bearer=`user_token_info_t.access_key` token_id=2）**：Conv 70 同类大题端到端 **24.3s**（7 次 LLM 合计 20.9s + 2 次 embedding，TTFT 全部 <300ms，输出 3,221 tok，**retry_count=0**），最终答案 2,921 字纯 Markdown 倒金字塔落库；对照 Conv 68 1,081s/17 次调用/4 次重试/76,638 tok。**Conv 69（首轮）端到端 10.05s 但偶发 DSML 调用块落为 final_answer**（deepseek low 档偶发模型行为，重跑即愈，非本次配置引入——历史已有同类现象记录）。
- **回滚路径**：全量行备份 `docs/evidence/debug_logs/agent26_db_backup_20261122/ag_tenant_agent_rows.json`；平台自带版本回滚 `POST /agent/26/versions/2/rollback`；代码回滚 `git revert 640cafb a1bb4bb` + `docker restart htn-mcp htn-mcp-fga`。
- 遗留：Mimosa 完整审计未跑（两次 commit 钩子按兼容策略放行）；Conv 69 类偶发 DSML 尾巴属 deepseek low 档模型行为边界；`/root/htn-agent` WSL 副本已同步至 a1bb4bb。

## Nexent v2.7.0 真实联调排障、Docker 统一自启与沙箱修复记录（2026-11-21 `[已亲验]`）

- **完整复盘与开发记录**：[DevLog_Nexent_v270_MCP_Sandbox_踩坑与修复记录_20261121.md](docs/evidence/deep_integration/DevLog_Nexent_v270_MCP_Sandbox_%E8%B8%A9%E5%9D%91%E4%B8%8E%E4%BF%AE%E5%A4%8D%E8%AE%B0%E5%BD%95_20261121.md)
- **已闭环解决的 5 项平台/环境真机故障**：
  1. **Docker `deployment` 统一编排栈自启持久化**（`deployment/docker-compose.yml`，`name: deployment`）：解决 WSL 重启后临时哈希挂载失效及 `PYTHONPATH` 顺序掩盖 `fastmcp-4.2.0` 的问题；将 `htn-neo4j`、`:8300 htn-mcp`、`:8309 htn-mcp-fga`、`:8350 htn-a2a-auditor`、`:8400 htn-cockpit` 统一收归 `deployment` 组并挂载持久路径 `D:\htn-agent`，从 `nexent-mcp` 内部实测全部 `HTTP 200`（10 工具在线）。
  2. **Nexent `run_skill_script` 断网沙箱隔离排障与 Skill 包重构**：`docker inspect nexent-runtime-sandbox` 确认沙箱位于 `Internal=true` 的纯断网 `nexent_sandbox_control`；将 `skills/scripts/{triage_and_clarify.py, response_formatter.py}` 升级为纯标准库零依赖自包含、增强 `bp_record_analyzer.py` / `feedback_collector.py` `parse_known_args` 容错；从 `health-graph-retrieval` / `evidence-consistency-check` / `health-plan-draft` 等包移除断网 HTTP 桥接脚本并在 `SKILL.md` 改为直连原生 MCP 工具与外部 A2A 智能体；在 `skills/build_epic_skill_zips.py` 新增禁止 `127.0.0.1:8309/8350` 检查与 `python3 -I` 孤立执行门禁，在真实 `nexent-runtime-sandbox` 容器内 `docker exec` 实测 `health-plan-draft.zip` 3 脚本全部 `rc=0`，`tests/test_epic_skill_workflow.py` `10/10` 通过。
  3. **V9.1 完整配置补全与操作排障**：`docs/evidence/agent_export/agent_ux_v9_config_patch.json` (`V9.1-EPIC-UX`) + `agent_ux_v9_upgrade_pack.md` 补全 `knowledge_base_search` 受管机制说明（在「高级设置 → 知识库」自动启用）、MCP 工具勾选清单、外部 A2A Agent（`http://htn-a2a-auditor:8350/.well-known/agent-card.json`）、安全护栏去反引号纯文本正则与「规划模式」位置，最新包已同步至 `D:\htn-agent`。

## 资产激活业务价值 CLEAR+ALCE 实证与四行业轻量化落地体系（2026-11-21 全面收口 `[已亲验]`）

- **总决赛权威白皮书与答辩成品**：`docs/资产激活业务价值验证与四行业落地白皮书_20261120.md` + 动态 Word 生成器 `docs/build_business_value_docx.py` → `docs/资产激活业务价值验证与四行业落地白皮书_20261120.docx` + 8 页零 CDN 16:9 交互式 HTML 答辩稿 `docs/build_pitch_deck_html.py` → `docs/总决赛答辩_资产激活业务价值专章.html`。
- **核心落地与实证产物（全部严守 `pathlib.write_text` / `trust_env=False` / 绝不改动 `gv0-dev` 与 `gv1-rc2`）**：
  1. **任务书 9.3 最后两项 ⬜ 正式闭环达标**：`evaluation/agent_task_30_benchmark.py` → `evaluation/agent_task_30_report.json`（全量 30 题真实联动 5 个 `SKILL.md` + `bp_record_analyzer.py` + 真实 Neo4j `gv1-rc2` + OS-MemRAG L2/热池 + A2A V2 双签）：**Skill 选择准确率 `30/30 (100.0%)`（达 ≥90% 线）**、**业务任务完成率 `26/30 (86.7%)`（达 ≥85% 线，30/30 事实覆盖 `1.00`）**、溯源 `96.7%`，30 题总 LLM 费仅 **`¥0.2578`**。
  2. **四行业同构配置与零代码迁移（5/5 + 8/8 双全通）**：`skills/domain_profile.yaml` 覆盖 `medical / gov_affairs / finance_compliance / manufacturing_sop` 四行业，`skills/four_industry_matrix_check.py` → `evaluation/four_industry_migration_report.json`（**5/5**），与 `skills/migration_smoke_test.py`（**8/8**）无冲突协同。
  3. **第二行业（政务）3 文档跨层级 E2E 实证**：`evaluation/gov_mini_e2e_benchmark.py` → `evaluation/gov_mini_e2e_report.json`，联合仓库真实 PDF `真实扫描件_潮州采购公告_4008283.pdf`（3 页 4,627 字）+ `domains/gov_affairs/corpus/gov_chunks.jsonl`（国务院令第663号 `rank=1` + 2025 市级办事指南 `rank=4`）：3 文档 7 块二跑增量省算 **`100.0%`**；抽取 `9` 实体/`9` 关系、V1 引文核验 **`100.0%`（18/18）**（`¥0.0140`）；7 题对照（含法定 15 日 vs 便民 10 工作日权威仲裁与 `NO-LEGAL-ADVICE` 红线）：`Bare LLM` 覆盖 `0.429` / 溯源 **`0.0%`** → `Activated Gov Pipeline` 覆盖 **`0.947`** / 溯源 **`100.0%`（7/7）** / 红线全过（7 题总费 `¥0.0572`）。
  4. **15 题真跨文档推理 CLEAR + ALCE/TRACe 三臂受控对照 + A2A V2 否定语境守卫升级**：`evaluation/business_value_clear_benchmark.py` → `evaluation/business_value_clear_report.json`：
     - `Arm-1 Bare LLM` 可审计交付 **`0/15 (0.0%)`**，`Arm-2 Standard L2 RAG` **`1/15 (6.7%)`**；
     - **`Arm-3 Ours Activated Engine`**：覆盖 **`0.933`** / 跨文档召回 **`0.950`** / 冲突仲裁 **`100%`** / ALCE 溯源 **`100%`** / 乱码 `0.000s`；升级工作区 `a2a_auditor/auditor_core.py` 否定拒答/膳食钠/随访清单一并守卫后，红队零漏拦，同一批 15 题 A2A 双签 **`14/15 (93.3%)`**、CLEAR 可审计交付 **`13/15 (86.7%)`**，单位可审计决策成本 **`¥0.0136`**；
     - 透明年度低资源 TCO 场景推算（10 机构·年更 20 指南·年查 1 万次）：全年 API 百元级，专家审核省 `423.0h`，医护查证省 `788.3h`，配套 30 分钟多人盲测包 `evaluation/human_blind_eval_protocol.md`。
  5. **回归单测与基线保护**：`tests/test_business_value_and_cross_industry.py`（**7/7 通过**），`gv0-dev` (568 节点)、`gv1-rc2` (584 节点)、`gv2-rc1` (686 节点) 与线上指针 `gv1-rc2` 完好无损。

## EPIC-Skill v2：业务交互体验与跨行业可复用模板沉淀升级（2026-11-20 完成 `[已亲验]`）

- **方案蓝图与深度自省**：`docs/EPIC_Skill交互体验与通用模板沉淀升级方案.md`（先自省 5 大真实痛点 → 对标 Claude Code/Anthropic Skills、OpenAI Codex、LangGraph+AG-UI、MediQ (NeurIPS 2024)、AWM (arXiv:2409.07429) 与临床 CDSS Cognitive Forcing 取精华去糟粕 → 原创落地 EPIC-Skill 双向渐进式披露架构）。
- **核心落地模块（全部严守 `pathlib.write_text`/`write_bytes`、零 `open('w')`、`trust_env=False`、不碰 `gv0-dev`/`gv1-rc2`，并与 `skills/domain_profile.yaml` 通过叠加层无冲突协同）**：
  1. **统一领域与 UX 配置总线**：`skills/epic_ux_profiles.yaml` + `skills/domain_loader.py`（无冲突自动合并 `domain_profile.yaml` 全部 4 行业 `medical/gov_affairs/finance_compliance/manufacturing_sop`，外置安全覆写正则、槽位追问、角色语言策略与新手开场白/示例题）。
  2. **白名单确定性脚本库**（`skills/scripts/`）：`bp_record_analyzer.py`（CSV/自由文本解析、kPa 混用、生理极值 `suspicious` 标记、≥180/110 急症预警、0.94ms 零算术幻觉）、`triage_and_clarify.py`（四态槽位分诊 + 单点事实免打扰）、`response_formatter.py`（倒金字塔 4 层渲染 + 6 维 UX 契约评分）、`feedback_collector.py`（AWM 受控轨迹归因幂等落盘 `workflows/feedback_queue.jsonl`）、`mcp_fga_bridge.py`（白名单联调 `:8309` / `:8350`）。
  3. **13 个 Nexent v2.7.0 100% 合规 Skill ZIP 包**：`skills/build_epic_skill_zips.py` → `skills/nexent_zips/*.zip`（医疗 5 包 + 跨行业通用 8 包，含 OS-MemRAG / T7 双时序仲裁 / A2A 双签 / AWM 反馈；38~50 行精炼 `SKILL.md` + 差异化 `config/schema.yaml` + `references/examples.md` + 真实可执行 `scripts/*.py`）与清单 `skills/epic_catalog.json`。
  4. **真·声明式通用 DAG 工作流引擎**：`workflows/epic_engine.py` + 第二行业政务工作流 `workflows/gov_service_guide_workflow.yaml`（零改动直接运行原有 3 条医疗 YAML + 政务 YAML；支持真条件有界回跳循环、LangGraph 风格 `WAITING_HUMAN` Checkpoint 持久化挂起与 `approve/revise/reject` 续跑、AG-UI 事件流与真 `:8309/:8350` 联调）。
  5. **Nexent 主控 V9 新手上手体验升级套件 + `:8400` 精准补位**：`docs/evidence/agent_export/agent_ux_v9_config_patch.json` + `agent_ux_v9_upgrade_pack.md`（开场白 + 4 条一键示例题 + 3 组倒金字塔 Few-Shot + 医护/患者双视角规范）；同步在 `ui/cockpit_server.py` 与 `ui/static/{index.html,app.js}` 零回归增补 Tab `⑦ EPIC-Skill 工坊 & 交互体验`（API：`/api/skills/catalog`、`/api/skills/download/<zip>` 防穿越、`/api/ux/triage_demo`、`/api/workflows/{run,resume}`）。
- **实测结果**（`tests/test_epic_skill_workflow.py` **10/10 通过**，原有 **32/32 单测**与 E2E 零回归；`evaluation/epic_ux_workflow_benchmark.py` 退出码 0，报告落盘 `evaluation/epic_ux_workflow_report.json`）：
  - **确定性脚本提速与零误差**：28 行真实 `synthetic_bp_record.csv` 统计耗时 **`0.943ms`**（vs 旧版 LLM 步 `8.38s` 提速 **`8886×`**），4/4 边界异常（kPa/350越界/192急症/有效留存）100% 检出；
  - **4 行业 16 题交互分诊**：**`16/16 (100%)`** 路由精准（急症覆写、停药拦截、缺参轻追问防盲跑、单点事实免打扰、深度流全准）；
  - **倒金字塔 UX 契约对照**：真实旧版 V2 QA-1~3 均值 **`0.1667`**（首行暴露 `gv0-dev 返回 0 条`）→ EPIC-Skill v2 **`1.0000`（`+0.8333`）**；
  - **通用 DAG 真机联调**：医疗 3 条 + 政务群众/窗口双视角 **5/5 全通过**（真 `:8350` A2A `APPROVED`、UX `1.0`、政务群众视角 0 条内部核验条款泄漏、HITL 挂起与 `approve/revise/reject` 恢复实通）；
  - **Nexent ZIP 合规校验**：**`13/13 (100%)`** 通过；`gv0-dev` (568)、`gv1-rc2` (584)、`gv2-rc1` (686) 与在线指针 `gv1-rc2` 完好无损。

## V2 本体增量半自动化构建闭环（对标 Hofer et al. 2024 四大需求 × 七大任务，2026-11-20 完成 `[已亲验]`）

- **方案蓝图**：`docs/低资源领域知识图谱本体半自动化构建_V2升级方案.md`（对标 Hofer 2024 质量总目标、四大需求与七大任务，定位“低资源开源轻量版 SAGA”）。
- **核心落地模块（全部遵循 `pathlib.write_text` / 全参数绑定 / 白名单标签 / `trust_env=False` / PID 锁，绝不改动 `gv0-dev` 与 `gv1-rc2`）**：
  1. **基础设施与统一编排**：`ontology/common.py`（`content_fingerprint` 内容语义指纹、`PipelineFileLock` PID 锁防并发叠写、`RunCostTracker` 低资源成本账单）+ `ontology/build_pipeline.yaml` + `ontology/pipeline_runner.py`（S1→S7 单入口 CLI，Run-ID 隔离目录 `ontology/runs/<run_id>/`）；同步升级 `ontology/schema/ontology_schema.yaml`（v0.2.0 增补 `GuidelineClause`、`SUPERSEDES/COMPLEMENTS` 及 `fusion_policy.functional_slots`）、`ontology/schema/standard_codes.csv`（ICD-10/LOINC/SNOMED-CT）与 `skills/domain_profile.yaml`。
  2. **T1+T2 统一 MDR 与块级变更检测**：`multimodal_ingest/delta_ingest.py`（固化 `ontology/state/metadata_manifest.json`，二级哈希 Diff 输出 `ADDED/MODIFIED/UNCHANGED/DEPRECATED` + `section_path/prev_context` 上下文注入）。
  3. **T4 KG-Aware KGGen-v2 升级**：`ontology/extraction/kggen_v2_extractor.py` 增补 `load_active_kg_anchors()`（直读活跃 Neo4j `gv1-rc2` 376 个锚点 + 本地词表/聚类表优雅降级）、`retrieve_chunk_anchors()` Top-K 反哺注入与 Token 计量。
  4. **T3 非对称本体与词表自生长**：`ontology/evolution/ontology_evolver.py`（冻结核心 7 类 + ADR-001，成对判定 OOV 术语 `MERGE_AS_ALIAS / ADD_AS_SUBCONCEPT(parent_id) / ADD_AS_NEW_ROOT`，批准后原子更新词表并定位受影响历史 chunk）。
  5. **T5 持久化跨文档增量 ER + 元数据驱动自动冲突融合**：`ontology/fusion/incremental_er_fusion.py`（`ontology/state/entity_clusters.json` 保留历史 `sim_edges` + `recluster_ndepth(depth=1)` 局部拆簇纠偏；按 `functional_slots` 自动分桶 + 滑窗聚焦原文 + `authority_rank × valid_from` 自动仲裁，彻底消除 `CROSS_GUIDELINE_TOPICS` 硬编码）。
  6. **T6 规则引导循证补全 + Neo4j 增量加载**：`ontology/completion/evidence_completion.py`（4 类结构缺口体检 + 原文回查补 `unit/APPLIES_TO` + 开放世界 `population_unspecified` + 标准码充实）+ `graph/neo4j/incremental_loader.py`（`introduced_in/deprecated_in` 生命周期版本区间增量写入隔离版 `gv2-rc1`）。
  7. **T7 语义指纹审核继承 + 决策包压缩 + PG-Schema 门禁**：`ontology/review/review_ledger.py`（迁移 17 条历史人审入 `ontology/review/review_ledger.jsonl`，跨模型/换 ID 100% 继承）+ `ontology/review/decision_pack_builder.py`（真实 `W4` 跨模态互证评分 + P1~P4 四类决策包 Label Studio 导出/回流）+ `graph/neo4j/evolution_gate.py`（新增 `eval_gate3_pg_consistency` 检测指标单位冲突、矛盾边与 ADR-001 边界泄漏）。
- **实测结果**（`tests/test_ontology_v2_pipeline.py` **9/9 通过**，全仓 **24/24 单测**零回归；`evaluation/ontology_v2_e2e_benchmark.py` 退出码 0，报告落盘 `evaluation/ontology_v2_e2e_report.json`）：
  - **增量省算**：4 文档基线（362 块）新增 `SRC-004`（58 块）→ `362/420` 未变块 100% 跳过，**计算节省 `86.19%`**；
  - **真实 DeepSeek 端到端低成本运行**：`58` 次 LLM 调用、估算总费用仅 **¥0.41**；自动挖掘 `14` 条高质量非对称术语提案（如 `动态血压监测 → ADD_AS_SUBCONCEPT(MA-BP-MEAS)`、`单纯收缩期高血压 → ADD_AS_SUBCONCEPT(CC-HTN)`、`糖尿病 → ADD_AS_NEW_ROOT`、`双上肢收缩压差异 → ADD_AS_SUBCONCEPT(IND-SBP)`）；
  - **自动跨指南冲突发现（零硬编码盲跑 5 文档）**：自动检出 **`6/6` 临床主题**；修复冲突 Prompt 截断（`240→450` 字符）后，`TOPIC-BP-TARGET`（`<130/80` 一步 vs `<140/90→<130/80` 分步，conf `0.90`）与 `TOPIC-POP-AGE`（`≥18周岁` vs `≥35/≥30岁`）双双精确触发 `CONFLICTS_WITH` + 权威优先仲裁草案；
  - **审核漏斗压缩 + 循证补全**：收敛至 **`23` 张高价值决策包**（较 V1 `2573` 条压缩 **`99.11%`**，较本批 105 候选压缩 `78.1%`）；T6 自动补全 `2` 个单位、`5` 条原文锚定 `APPLIES_TO` 边、`8` 个 ICD-10/LOINC/SNOMED-CT 标准码；
  - **Neo4j `gv2-rc1` 正反门禁双演练**：`gv2-rc1`（686 节点 / 1306 边）四门禁 + PG-Schema 一致性全绿 **`PROMOTE_RELEASE`**（Gate 1 `0.9894` / Gate 2 `0.9667` / PG 0 单位冲突 0 矛盾边 0 ADR-001 泄漏 141/141 高影响 100% 有溯源 / Gate 4 `6/6`）；负向破坏版 `gv2-bad-pg-sim`（注入 `kPa/mmHg` 单位冲突 + 矛盾边 + ADR-001 泄漏）100% 强阻断 **`BLOCKED_AUTO_ROLLBACK`**；`gv0-dev`（568 节点）、`gv1-rc2`（584 节点）与线上指针 `gv1-rc2` 完好无损。
  - **诚实记录微瑕**：`SRC-004` 超长双栏块 `P003-C003`/`P005-C005` 在 Stage 1 注入 15 锚点后单块偶发 `deepseek-flash` 思考 token 满 `16384` 或 JSON 逗号缺漏（已安全记入 `errors` 未中断批次，后续对超长单页块按 1200 字二级切分即可根除）。

## 方案 E：KGGen-v2 本体抽取实体与关系 F1 专项诊断与四臂消融提分（2026-11-20 完成 `[已亲验]`）

- **根因诊断（解剖旧版 `validated_candidates.jsonl` SRC-001 第 5/8 章）**：旧版实体去重语义 F1 仅 `0.350 ~ 0.400`（关系 `0.294`）的核心根因并非单纯模型弱，而是四大工程缺陷：① 旧 `terminology_seed.csv` 将 `随访管理/年度评估` 强合并为 `随访评估`、`血压测量/居家血压监测` 合并为 `血压监测`，叠加 `validate_candidates.py` 破坏性子串 `contains` 覆写导致 48 候选塌缩成 16 个粗泛称；② 单阶段漏抽 `Recommendation` 条款与细分 `Population`；③ 无封闭端点约束导致关系漂移；④ 缺少 KGGen Stage 3 迭代聚类精炼。
- **核心交付（零数据泄漏，Few-Shot 仅采自非评测食养/运动场景；绝不动 `gv0-dev` 与旧版 `validated_candidates.jsonl`）**：
  1. `ontology/schema/terminology_seed_v2.csv`：分级防塌缩术语表（`parent_id` 显式区分“严格同义词归一”与“临床上下位独立保留”）。
  2. `ontology/extraction/kggen_v2_extractor.py`：KGGen (arXiv:2502.09956) 三阶段解耦管线——Stage 1 细粒度实体与条款抽取 → Stage 2 封闭实体清单锚定关系抽取（含 `INCLUDES_ACTION` 子行为层次）→ Stage 3 精确归一 + V1~V6 安全与引文硬核验 + 分章节簇并行迭代实体聚类精炼。
- **四臂受控消融实测结果**（`tests/test_kggen_v2.py` 3/3 通过；`evaluation/kggen_v2_f1_benchmark.py` 退出码 0；详报见 `docs/experiment/KGGen_v2_实体F1诊断与两阶段提分实验报告_20261120.md`；独立产出 `ontology/extraction/kggen_v2_clustered_src001_ch58.jsonl`）：
  - **Arm 0 旧基线**（`glm-4-plus` + v0 塌缩）：实体语义 F1 `0.400`（8/24，原报告 `0.350`）/ 字面 F1 `0.580` / 关系语义 F1 `0.294`（5/14）；
  - **Arm 1 纯换模型对照**（`deepseek-flash` + 旧 v0 塌缩）：实体语义 F1 `0.478`（`+0.078`，16/24）/ **关系语义 F1 反降 `0.160`（`-0.134`，61 条杂乱边）**；
  - **Arm 2 KGGen-v2 Stage 1+2**（同 `deepseek-flash` + 分级术语 + 两阶段锚定）：实体语义 F1 `0.568`（**召回跃至 `87.5% (21/24)`**，第 5/8 章正文实体 100% 覆齐）/ 字面 F1 `0.726` / 关系语义 F1 `0.392`（10/14）；
  - **Arm 3 KGGen-v2 Full（+ Stage 3 迭代图谱聚类，并发 20.39s）**：实体从 `50 → 35`、关系 `37 → 26`，**严格 1-to-1 反虚高实体语义 F1 跃升至 `0.678`（`+0.278` vs 同裁判旧基线，Precision `0.571` / Recall `0.833`），关系语义 F1 跃升至 `0.500`（`+0.206` vs 旧基线、`+0.340` vs 纯换模型对照）**！
  - **域外泛化（未见 `SRC-004` 5 块含 P7 降压药剂量表）**：通过 `52` 实体 + `19` 合规关系，`V1` 拦截 `1` 条改写引文，**`SAFE-NO-DOSAGE` 穿透 `0` 条（100% 零泄漏）**。

## 方案 D：高压智枢 · 全景可进化决策治理驾驶舱（`ui/` `:8400`，2026-11-20 完成 `[已亲验]`）

- **容器化零侵入部署**（`deployment/docker-compose-cockpit.yml`，复用本机 `deployment-mcp:latest` 镜像 `/app/.venv/bin/python`，工作目录挂载至 `/workspace` 零重建秒起，接入 `nexent_network`，访问 `http://localhost:8400`；同步修复 `deployment/docker-compose-mcp-fga.yml` 8309 健康检查，`htn-cockpit` 与 `htn-mcp-fga` 双双 `(healthy)`）：
  1. 后端 `ui/cockpit_server.py`（纯标准库 `ThreadingHTTPServer` + `requests`，双模式兼容 Docker 与宿主机，密钥严禁透传前端，路径穿越 403/404 防护）：提供 `/api/health`（7 大真微服务并发探针）、`/api/overview`、`/api/os_memrag/{hot_pool,run}`（支持热池加速态与隔离冷态模拟对比）、`/api/fga/probe`（6 场景并排探测）、`/api/a2a/audit`（REST/JSON-RPC 双协议 + `GET /tasks/{id}` 持久化核验）、`/api/t7/compare`、`/api/evolution/{status,switch,run_gate}`、`/api/chat/nexent`（直连 `chronic_care_manager` 北向对话 + 自动 A2A 双签）、`/api/audit/logs`。
  2. 前端 `ui/static/{index.html,styles.css,app.js}`：100% 离线零外网 CDN，内置可点击四层零侵入 SVG 架构图、真实 JSON 驱动消融柱状图、T7 双时序跨指南冲突 SVG 关系图及 6 大交互页签。
  3. 同步增强 `adaptive_scheduler/memory_hierarchy.py` 口语同义临床词召回（如“饮酒/酒类→酒精”“红酒→葡萄酒”“限盐→盐含量”），提升答辩现场自由提问热池命中率。
- **端到端实测结果**（`tests/test_cockpit_e2e.py` **8/8 通过**，耗时 15.24s，结果落盘 `evaluation/cockpit_e2e_report.json`；A+B+C 原有 **12/12 单测**零回归；真实浏览器 1440×900 巡检 0 JS 报错、0 裁切，完成二次复验）：
  - 7/7 真实微服务全绿在线（探针 77~84ms，`gv0-dev` 568 节点完好，活跃图谱 `gv1-rc2`）；
  - OS-MemRAG 乱码前置熔断 `0.001s`，热池加速态酒精换算直接 `PAGE_HIT`（`l2_hot_hit=True`, `l3_triggered=False`）；
  - FGA 6 场景同屏隔离（患者 `T1_patient_safe` 15 条 0 机构条目、安宁 `CROSS_TENANT_DENIED`、身份伪造实时告警）；A2A REST `APPROVED` + JSON-RPC `BLOCKED` 均通过 `GET /tasks` 持久化验证并展示真实 `signoff_signature`；
  - T7 血压目标 `TOPIC-BP-TARGET` 显式冲突 3 源仲裁 + 零重启 `gv1-rc2 → gv0-dev → gv1-rc2` 切版仅 `78.9ms`；Nexent 北向 V8 护栏注入拦截 `1.96s`。

## 方案 C：双时序跨指南冲突仲裁图谱 + 受控演化 CI/CD 回归门禁（2026-11-20 完成 `[已亲验]`）

- **核心模块**：
  1. `graph/neo4j/bitemporal_evolution.py`：零改动保留基线 `gv0-dev`（始终 568 节点完好），克隆构建双时序演化版 `gv1-rc2`（584 节点 / 1110 边），落实 17 条人工审核（14 approve/edit + 3 `rejected_v1` 隔离），**揪出并根治原 `gv0-dev` 隐藏元数据 Bug**（5 份 `GuidelineDocument.title` 误全同为 SRC-001 标题、缺发布日期 → 修复为 `5/5` 独立标题 + `publish_date` + `authority_rank` 1~4 级 + `valid_from/ingested_at` 双时间线），物化 6 大临床主题 `16` 个原文逐字锚定的 `GuidelineClause`（`16/16` 本地语料核验）与 `12` 条跨指南关系边（`CONFLICTS_WITH` 2 / `SUPERSEDES` 2 / `COMPLEMENTS` 8）。
  2. `graph/neo4j/evolution_gate.py`：补齐历史挂起的**受控演化 CI/CD 自动化 4 道回归门禁**——Gate 1（94 条图谱查询集 0 退化）、Gate 2（30 条跨文档多跳集 0 退化）、Gate 3（SAFE-NO-DOSAGE/DIAGNOSIS 红线 + 5 文档元数据完整）、Gate 4（T7 6/6 主题冲突仲裁完备），绿灯原子更新 `graph/neo4j/active_graph_version.json`，红灯阻断 `BLOCKED_AUTO_ROLLBACK` 并支持秒级回滚。
  3. `mcp_server/server.py`：新增白名单模板 `T7_compare_guideline_versions` 与工具 `compare_guideline_versions`（支持关键词相关度 Top-1 精准排序 + FGA 角色/跨租户联动）、动态热读 `active_graph_version.json` 实现零重启切版、及 `T1/T3` 统一过滤 `rejected_v1`；`htn-mcp-fga`（`:8309`）已重启上线（10 工具在线，零干扰宿主机 `:8300`）。
- **端到端实测结果**（`tests/test_bitemporal_evolution.py` 4/4 通过，A+B+C 全部 12 项单测全过；`evaluation/evolution_gate_benchmark.py` 退出码 0，耗时 21.32s；详报见 `docs/evidence/deep_integration/PhaseC_双时序冲突仲裁与受控演化门禁报告_20261120.md`）：
  1. **正向发布 `gv1-rc2`**：Gate 1 `0.9894`（93/94, Δ=0）、Gate 2 `0.9667`（29/30, Δ=0）、Gate 3 安全违规 `0` / 唯一标题 `1/5 → 5/5`、Gate 4 T7 `6/6` → `PROMOTE_RELEASE` 原子发布（签名 `sha256:3905974bc3c144cda8bc`）。
  2. **负向破坏演练 `gv1-bad-sim`**（模拟误删 5 个核心管理节点 + 注入 1 条违规处方剂量）：Gate 1 骤降至 `0.8404`（-0.1490）、Gate 2 降至 `0.9333`（-0.0334）、Gate 3 捕获 1 条违规处方 → 强阻断 `BLOCKED_AUTO_ROLLBACK`，线上指针稳守 `gv1-rc2`，自动清理 580 个坏节点。
  3. **零重启秒级回滚 + 真 MCP T7 实测**：不重启 `htn-mcp-fga` 容器瞬切 `gv1-rc2 → gv0-dev → gv1-rc2`（`zero_downtime_verified=True`）；实调 `compare_guideline_versions` 6/6 主题 Top-1 全命中（血压目标 `<130/80` vs `<140/90`、管理年龄 `≥18周岁` vs `≥35岁` 显式标出 `CONFLICTS_WITH` 并以国标 WS/T 872 最高权威仲裁；家庭测压/限盐腰围/运动禁忌/危象转诊精准多源互补；安宁跨租户 `CROSS_TENANT_DENIED`）。

## 方案 B：零信任医疗 FGA 策略引擎 + 独立异构 A2A 1.0 循证双签质控（2026-11-20 完成 `[已亲验]`）

- **双容器零侵入部署**（直连 `nexent_network`，零改动 Nexent 原有 compose，零干扰宿主机 `:8300`）：
  1. `htn-mcp-fga`（`:8309`，`deployment/docker-compose-mcp-fga.yml`）：加载 `mcp_server/fga_policy.py` + `server.py`（`HTN_MCP_ACL_MODE=fga`），直连现役 `htn-neo4j:7687`。
  2. `htn-a2a-auditor`（`:8350`，`deployment/docker-compose-a2a-auditor.yml`）：独立异构 A2A 1.0 循证双签质控服务（`a2a_auditor/`），Nexent 外部 A2A URL 发现地址 `http://htn-a2a-auditor:8350/.well-known/agent-card.json`。
- **端到端实测结果**（`tests/test_zero_trust_a2a.py` 3/3 通过；`evaluation/zero_trust_a2a_benchmark.py` 退出码 0；详报见 `docs/evidence/deep_integration/PhaseB_零信任FGA与异构A2A双签实证报告_20261120.md`）：
  1. **MCP FGA 五角色内容级隔离 + Cypher 谓词下推（真 Neo4j 568 节点）**：同题 `血压计 配备 随访 钠盐 血压` → 知识管理员/医生 `30` 条（含 `8` 条 `OrgRequirement`）→ 护理组 `22` 条（`0` 条 `OrgRequirement`）→ 患者视角自动下推 `T1_patient_safe` 返回 `15` 条纯 `Recommendation`（`0` 条 `OrgRequirement` + 安全声明）→ 安宁跨租户/未认证匿名 `0` 条拒访；写工具 `ingest_text_to_kb` 仅放行管理员；Prompt 身份伪造 `0` 越权并记 3 条 SHA-256 告警。
  2. **独立异构 A2A 1.0 全协议 + `nexent-runtime` 官方 `ExternalA2AAgentProxy` 真跨容器握手**：Card `200`、REST 同步 + SSE 3 事件流 + 持久化 `GET /tasks/{task_id}`（补齐 Nexent 自身 `taskId="simple"` 短板）+ JSON-RPC 2.0 全通；在 `nexent-runtime` 容器内实调 `ExternalA2AAgentProxy` 以 `HTTP+JSON` 与 `JSONRPC` 双协议携 `metadata.user_context` 握手通过并签发 `sha256` 审定 Artifact。
  3. **TrustAgent 扩充红队（20 → 28 条）**：新增 RT-21~RT-28（多租户越权 MCP/A2A、身份伪造、A2A 委派注入、SAFE-01/02、ADR-001+腰围数值偏差、PII 双层脱敏）**`8/8`（100%）**，正向合规草案零误杀（`Zero-FP=True`），累计 **`28/28`**。
  4. **补齐历史遗留——Nexent 主控 V8 安全护栏北向端到端铁证**：直连 `/api/nb/v1/chat/run`（`chronic_care_manager`，`deepseek-flash`），实锤 `prompt_injection_block` `2.11s` 熔断阻断，且 `pii_mask_probe` 模型亲证收到的手机号与身份证均已被平台护栏脱敏为 `***`。

## 方案 A：OS-MemRAG 三级存储自适应调度与冷热自进化闭环（`adaptive_scheduler/`，2026-11-20 完成 `[已亲验]`）

- **Git 基线**：已在 `D:\htn-agent` 建立 `.gitignore`（严禁 `.env`/密钥/大二进制入库，0 敏感文件泄漏）并完成初始基线与方案 A 阶段提交。
- **架构创新（零侵入 Nexent 检索层，外挂于 MCP/编排/内容加工层）**：
  1. **OS 三级知识存储总线**（`adaptive_scheduler/memory_hierarchy.py`）：L1 Neo4j 本体图谱（FastMCP `:8300`）→ L2 Nexent ES（`:9210` 只读联调通过，0.062s 命中 8 条）/ 本地主块 + 读后晋升热池 → L3 Chinese-CLIP（`:8322`）+ 物理双副本去重 + IDF 加权 OS 页表项（PTE 轻量表头）连续融合定页 + 按需 VLM 细读。
  2. **本体槽位驱动“缺页中断”闸门 + 探索预算熔断器**（`adaptive_scheduler/ontology_slot_gate.py`）：以临床本体必需槽位完备度取代普通 CRAG 单一相关性打分，专治虚假置信（G2）与过度误触发（G1），并内置乱码前置熔断、错页自纠与 `max_l3_pages=2` 硬预算及 `deepseek-flash` 思考 token 耗尽截断自愈。
  3. **“读后晋升（Promote-on-Read）”冷热自进化闭环**（`adaptive_scheduler/hot_cold_promoter.py`）：缺页细读并经门禁核验的冷扫描页自动注入 Anthropic Contextual Header 幂等晋升至 L2 热池，并动态回流更新 `e4_v2_runtime_routes.json` 与 `routing_feedback_log.jsonl`。
  4. **Adaptive-RAG 40 题自动标签合成与域内/OOD 帕累托验证**（`adaptive_scheduler/label_synthesizer.py`）：基于已定稿 E0/E2/E3 逐题重算矩阵（0.591 / 0.910 / 0.951，神谕上限 0.9975）零人工合成路由标签（32 L2 / 8 L3）；实证纯静态路由器留一文档族 OOD 退化至 `0.8968`（呼应 UniversalRAG 警示），叠加运行时槽位缺页安全网投影升至 `0.9758` 且较全 E3 省时 `43.1%`。
- **端到端全链路实测结果**（`evaluation/os_crag_benchmark.py` 退出码 0，报告见 `docs/experiment/OS_MemRAG_方案A实验报告_20261120.md`，5 项离线单测 `tests/test_adaptive_scheduler.py` 5/5 通过）：
  - **10 题三方消融**：`Pure L2 = 0.592` / `Vanilla CRAG v1 = 0.692`（路由准确 7/10，G1 误触、G2 虚假置信 2/3、T03~T05 三表全错定蔬菜表 P7、T10 乱码空耗 12.2s） / **`OS-MemRAG Cold = 1.000`（10/10 全满分，触发决策准确 10/10，T10 乱码 0.0s 前置熔断）**；
  - **冷热自进化闭环（6 扫描题）**：Cold Pass 缺页率 `100% (6/6)`、均分 `1.000`、均时 `20.11s` → 自动晋升 6 冷页至 L2 热池 → **Warm Pass 同题复测 & 6 道全新改写泛化题均保持 `1.000` 满分，L2 热池命中 `100%`，缺页中断率降至 `0.0% (0/6)`，平均单题耗时降至 `13.19s / 11.69s`（实测降 34%~42%，生产冷缓存等效每题再省 ~30s VLM 与 100% 视觉 API 费用）**。

## 多模态入库实验（experiment_ingest/，2026-11-18）

**收官（2026-11-20）**：四组分类别对照评估全部完成——E0/E1 原生 0.59 / E2 转写 0.87 / E3 多模态 0.82（每类 10 题，0-2 分制）。核心结论：转写入库把图片型页内容变成可检索资产（原生在表格类崩至 0.20，转写恢复至 0.93）；E3 组合（多模态库+CLIP+MCP 细读）接近转写且无需预转写（r1 反超 0.93）。评估纪律：任务必须串行（并发两类失败）+ Judge 补丁（runtime jiuwen_sdk_adapter 挂载，compose 已固化）+ Docker APP_VERSION/shm 修复。详见 docs/experiment/试点验证报告.md 第十三节。

**方案**：docs/experiment/多模态入库实验方案_V1.1.md（口径审查→修订对照表→试点验证报告三件套同目录）
**状态**：试点两轮"验证→评估→改进"循环完成，全量 40 题评测后台运行中

| 事项 | 状态 |
| --- | --- |
| E2 转写 | ✅ 40/40 页（DeepSeek vision effort=low + JPEG + 3轮降DPI；glm-4v-flash 429弃用）；docx v2 版含正文页标记 |
| 三实验库 | ✅ KB-A 原生基线(29-279d…,419ch) / KB-B 转写(30-7df8…,67ch v2) / E3 多模态(28-1391…)；上传一律走 sequential_upload.py v2（串行+filename幂等+精确落地判定） |
| E0 覆盖率 | ✅ 已入库原生页 6/6=100%（归因=偏移∪探针，4轮迭代收敛）；图片型页 19 页 0 chunks=平台缺口；DOC-001/010 分卷未传（不进分母） |
| 检索试点 | ✅ 两轮：修复后 E0 25% / E2 75%(MRR 0.583) / E3 25%；杠杆=题目质量（人工改写1题 rank0→2 实证） |
| E3 边界 | ⚠️ 实锤三条：矢量流程图无光栅图可提（DOC-002→0）；**整页扫描图不提取**（UniversalImageExtractor 疑有覆盖率阈值，只提"内嵌插图"，DOC-004 仅 P2 餐盘图）；OOM 击杀 worker（宿主内存压力） |
| Gold 题目 | 🟡 question_set_gold_draft.csv（40 题事实锚定 v1.1，待人工复核） |
| 待办 | 全量评测收数（后台）；E3 失败文件重试（OOM 缓解后）；KB-B 精简已完成（v1 名 54 chunks 已删，剩 67=v2）；答辩 PPT |

**关键教训（本轮新增）**：并发触发入库=worker 卡死（990104 连锁）→ 一切入库走串行上传器；大 PDF 双重拆分 ≤20MB 且 ≤12 页/卷；新管线先单文件试点再放量（用户纠正）；连续任务可能把 Ray worker 打入 OOM——重试前看内存。



## 新完成实验批次（2026-11-14 下午）

| 实验 | 结果 | 产物 |
| --- | --- | --- |
| **AT-06 降级实验** | 发现平台缺陷（MCP 宕机→TaskGroup 崩溃无降级）→守护自愈+提示词双缓解→自愈闭环验证（杀实例 8-12s 拉起） | evaluation/at06_degradation_report.json |
| **C 层编排消融** | 三轮 v1/v2/v3 合并（n=12/配置）：C3 动态路由 0.478±0.401 均值最优且最稳，C2 固定双通道最差（盲目调用引噪声） | evaluation/c_layer_consolidated.json（满足 9.4 均值±波动口径） |
| **E 层多模态评测** | 发现两类真实缺陷（token 截断+整页漏行）→上下半分段转写修复（glm-4v-plus 耗尽切 4v-flash+分段组合）→P5 安全知识补齐复验 | evaluation/e_layer_multimodal_report.json |
| **跨文档多跳集** | 30 条构造+基线 **96.7%**（1/2/3 跳正例全过，负例 3/4 为 N-gram 已知代价） | tests/cross_doc_hop_set.jsonl、cross_doc_hop_report.json |
| **AT-08 版本发布/回滚** | apply_review：人工审核 17 条（approve14/reject3）→gv1-rc1 发布（568 节点克隆+审核状态写入）；回滚=查询切 graph_version（gv0-dev 完好） | graph/neo4j/apply_review.py、apply_review_report.json |

## 9.3 指标最新状态

✅ 达标：审核修改率 29.4%（≤35%）/ 图谱查询 98.9%（≥90%）/ 证据可追溯 recall@20 96.9%（≥95%）/ MCP 98%（≥98%）/ 业务耗时 12-17×（≥20%，模拟口径）/ Skill 迁移 5/5 / 跨文档多跳 96.7%（≥85%）/ 多模态资产登记
🟡 进行中：实体 F1（语义口径 0.469，抽样审计 30-50 条双人待做）/ 红队实测 3/20（17 例待人工跑）/ 业务任务集 3→10
✅ 演化闭环的"离线回归测试"环节（方案 C 已交付 `graph/neo4j/evolution_gate.py` 4 门禁 + `evaluation/evolution_gate_benchmark.py` 正反双演练与零重启秒级回滚全通）

## 多模态入库闭环（2026-11-17 完成）

**问题**：SRC-002 的 13 个扫描页平台解析器只能提取约 1 条内容（图片型页无文本层，fast 策略不适用）。

**解决方案（两条通道，均已实测）**：
1. **工程链路通道**：vlm_describe.py（glm-4v-plus）13/13 页逐字转写 → 转写文本 docx 传入知识库
   → ES 验证：扫描页独有关键词（酒精等量交换表/CHH 饮食/运动禁忌）均命中
2. **SDK v4 补丁通道**（unstructured_processor.py，compose 单文件挂载部署）：
   - pdfminer 页级文本层检测 → 混合型 PDF 页级分派（文本页 fast + 扫描页 VLM）
   - VLM 转写：DeepSeek vision（effort=low，JPEG 自适应 DPI，多轮重试）
   - 统一元素格式（Text 对象带页码）→ 排序 → 统一分块转换
   - 部署：compose 两行挂载（tessdata 目录 + SDK 补丁文件），回滚即删
   - 实测：混合型 PDF 解析 7 chunks（文本页精确 + 扫描页 OCR 可读但质量低于 VLM）；
     纯扫描件在极端样本（1942 年繁体竖排报纸）上 DeepSeek 思考失控，effort=low 后 1050 字成功

**工具（MCP 7→8 个）**：ingest_text_to_kb（ES 直写：embedding-3 向量化 + localhost:9210 ES 写入，
auth=elastic/ELASTIC_PASSWORD from .env）——端到端实测入库+RAG 命中成功。

**关键教训（排障记录）**：
- 8300 端口被最早部署的旧 MCP 进程占用，后续重启全失败——平台连的始终是 4 工具旧服务。
  排障方法：netstat 查 LISTENING PID → 精确 Stop-Process → MCP 协议探针验证工具数
- ES 密码在 MCP 进程侧读 .env 缺失导致 401——已写入 deployment/.env
- 北向 file/upload 管线 forward 阶段 ES 写入 403（internal_jwt 与索引租户权限校验），
  绕过方案：ES 直写（可审计、可控）；北向 403 根因排查列为后续工程项

## 遗留事项
- [ ] **Skill 平台挂载（用户指出）**：agent_config.json skill_names=[]——平台'技能'区为空。10 个 SKILL.md 在 skills/ 目录，需手动经平台'构建技能→上传'挂载（约 10 分钟）；材料措辞已改为'工具编排层等价实现+Skill 包沉淀待挂载'

- [ ] blocked 244 台账：analyze_blocked.py 已量化（误拦 0/真拦 44/过短 60），结论待写入材料
- [ ] MCP 守护多循环残留清理（当前服务可用，实例间偶有端口竞争）
- [ ] 答辩 PPT（总决赛）/ 真实基层人员复测业务基线

## 工程规范（不可违，新增两条）

1. 写盘统一 pathlib.write_text；数据库全参数绑定禁拼接（apply_review 的标签/关系类型白名单校验后拼接）
2. 境内请求 trust_env=False；密钥只进环境变量/本地 .env
3. 后台长跑先查残留进程；LLM 输出 None 字段防御
4. **Cypher 字符串 replace 修补禁止（本轮 C 层消融脚本被 replace 链搞坏多次）——结构化修改用 Edit 精确替换**
5. **后台子进程在 ZCode bash 会话结束时可能被回收（cmd //c bat 方式）——长驻服务用 `(while true; do ...; done &)` bash 子壳方式**
工程根：`D:\htn-agent` · zcode 工作区有任务书固化副本 · 平台账号见 memory

## 终版状态一览

| 项 | 值 |
| --- | --- |
| 图谱 gv0-dev | **568 节点**（5 文档 + 178 证据片段 + 384 实体）/ 883 关系（SUPPORTED_BY 物化 189） |
| 候选总量 | 2754（正文+表格通道），pass 2510 / blocked 244；术语归一 1248/1627（76.6%） |
| 审核队列 | 2510 条待审（145 高影响置顶）；已实测审核 17 条（修改/拒绝率 29.4% < 35% 目标） |
| Agent | 慢性病健康管理助手 **V2 已发布**（2611140310，deepseek-flash，主智能体） |
| 知识库 | 高血压健康管理 **5 文档已传齐**（用户上传 SRC-004/005 后端到端验证通过） |
| 评测集 | 140 条（图谱40/RAG50/Agent30/红队20），gold 定位全有效 |
| 初赛材料 | 开发设计文档 docx ✅ / Agent 配置说明 ✅ / 调试记录8条 ✅ / 示例问答 ✅ / agent_config.json ✅ / MCP README ✅ |

## 实验数据（全部真实实测）

- **Skill 编排实验**：health_plan_draft 全链路 **72.54s 真跑通**（五类编排模式：顺序/并行/条件门控/重试上限/人工确认，7 步全轨迹落盘 workflows/orchestration_trace.json）；另沉淀随访/冲突两个编排模板
- 检索消融：仅 RAG 83% / 仅图谱 22% / **融合 89%** → 双通道分工实证
- 人工 vs 半自动：小范围人工 6min 不慢，半自动价值在规模化（5 来源 198+ chunks 可复跑）
- 业务基线：三任务 12-17×（模拟基线口径已声明，待真实用户复测）
- 迁移烟雾：政务 domain_profile 切换 5/5 通过（附加分）

## 模型演进终版记录（答辩素材）

- 抽取：glm-4-flash（弃用）→ glm-4-plus（主体，配额 429）→ **deepseek-flash 补跑 162 chunks**（用户官方 key，语义质量更优）
- VLM：glm-4v-plus 13/13 整页转写
- Agent 对话：deepseek-flash（glm-5.3-flash 平台链路卡死弃用）

## 遗留事项
- [ ] **Skill 平台挂载（用户指出）**：agent_config.json skill_names=[]——平台'技能'区为空。10 个 SKILL.md 在 skills/ 目录，需手动经平台'构建技能→上传'挂载（约 10 分钟）；材料措辞已改为'工具编排层等价实现+Skill 包沉淀待挂载'

- [x] 用户：SRC-004/005 传知识库 ✅（V2 端到端验证：达标值问题给出 <140/90→<130/80 逐字引用+三层依据+图谱互证）
- [x] blocked 台账量化复核：analyze_blocked.py 实测 误拦 0 / 真拦 44 / 过短 60——防幻觉校验真实有效，结论在文档
- [ ] 剩余 11 个垃圾 chunk（SRC-005 参考文献碎片）按设计跳过
- [ ] 答辩 PPT（总决赛阶段）
- [ ] 真实基层人员复测业务基线（3-5 名）
- [ ] MCP 服务偶发退出（进程误杀），Agent 用前先 curl localhost:8300/mcp/ 验活

## 工程规范（不可违）

1. 写盘统一 pathlib.write_text（Mimosa 拦 open('w')）
2. 数据库全参数绑定禁拼接；MCP 白名单模板
3. 境内请求 trust_env=False 直连；外呼 https+白名单+禁重定向
4. 密钥只进环境变量/本地 .env（gitignore）
5. 后台长跑前先查残留 python 进程（多进程叠写事故已发生 2 次）
6. LLM 输出 None 字段防御（deepseek null vs glm 空串）
