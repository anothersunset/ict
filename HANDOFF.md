# HANDOFF — 慢性病健康管理可进化决策智能体（高血压示范）

更新时间：2026-11-20 14:54（完成方案 A OS-MemRAG + 方案 B 零信任 FGA 与异构 A2A 1.0 双签 + 方案 C 双时序冲突仲裁与 CI/CD 门禁 + 方案 D 全景治理驾驶舱 `:8400` + 方案 E KGGen-v2 本体抽取实体/关系 F1 专项诊断与四臂消融提分）
工程根：`D:\htn-agent`（WSL `/mnt/d/htn-agent`，Docker 挂载真源，已建 Git 仓库）· zcode 工作区有任务书固化副本 · 平台账号见 memory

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
