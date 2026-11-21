# agent 26 提速第一层操作清单（2026-11-22）

> **✅ 状态更新（2026-11-22 晚）：本清单 5 步已全部由 agent 代执行完毕并验证**（用户指令"你帮我做完"）。
> 执行方式：草稿行 SQL 直改 + 平台 API 发布（`POST /agent/26/publish` → v3）+ 技能 DB/磁盘双写，非 UI 点击。
> **真题 E2E 实测：同类大题端到端 24.3s（旧版 1,081s，快 45×）、协议重试 0 次、输出 3,221 tok（旧版 76,638）、答案 2,921 字纯 Markdown 正常落库。**
> 全量回滚备份：`docs/evidence/debug_logs/agent26_db_backup_20261122/ag_tenant_agent_rows.json`；平台版本回滚 `POST /agent/26/versions/2/rollback`；代码 `git revert 640cafb a1bb4bb`。
> 下文操作步骤保留作为配置基线记录与未来重放清单。

> 对应会话 68（1,081s）拆账结论：518.6s 协议整包作废重试 + 402.1s glm-5.3-flash 无上限思考 + 双层串行拆单。
> **代码侧四项修复已由 agent 完成并全量验证（见文末"已完成"节），本清单只列需要你在 Nexent 页面上亲手做的 5 步**（写操作和 GUI 点击由你执行的规矩）。全部做完预期 1,081s → 35~55s。

---

## 操作 1：切回 deepseek-flash + 控思考 + 控输出 + 关协议重试（核心，约 5 分钟）

平台入口 `http://localhost:3000` → 登录 → **智能体管理** → 打开工作台子代理「慢性病健康管理助手」（数据库 agent_id=26）→ **编辑**：

| 设置项 | 位置 | 现值 | 改成 |
| --- | --- | --- | --- |
| 主模型 model_ids | 模型设置 | glm-5.3-flash1（id=14） | **deepseek-flash（id=1）** |
| 深度思考 | 模型设置 | 开（思考强度 auto） | **开 + 思考强度=low** |
| 输出上限 requested_output_tokens | 高级设置 | 空（无上限） | **6144** |
| 协议校验失败重试 enable_protocol_repair_retry | 高级设置 | 开 | **关**（与主控 agent 1 保持一致） |
| 最大步数 max_steps | 高级设置 | 15 | **7** |

保存后**发布新版本 v3**（必须走发布，v2 的模型绑定是发布时固化的）。

**校验（粘贴整段执行，两行都要命中预期值）：**

```bash
docker exec nexent-postgresql psql -U root -d nexent -tAc "set search_path=nexent; select agent_id, model_ids, max_steps, enable_protocol_repair_retry, requested_output_tokens, version_no from ag_tenant_agent_t where agent_id=26 and version_no=(select max(version_no) from ag_tenant_agent_t where agent_id=26)"
```

预期：`26 | {1} | 7 | f | 6144 | 3`。若 model_ids 仍为 `{14}`，说明发布没生效，回页面重发一次。

## 操作 2：few_shots_prompt 替换（拆掉第二颗 <details> 地雷）

当前 few_shots（1,770 字）里范例 2 的溯源区用了 `<details><summary>` HTML 标签，与输出协议校验 `_TAG_RE` 相撞——这是 4 次整包作废的提示词源头之一。在**高级设置 → few_shots_prompt（范例提示词）**编辑框中：

**原样（范例 2 末尾这段）：**
```
<details>
<summary>📚 循证依据与技术溯源（展开核验）</summary>

- 《WS/T 872—2025》P5（最高行业标准，委托引用国家基层指南）
- 《国家基层高血压防治管理指南（2025版）》5.1.3 节
- 《中国高血压防治指南（2024年修订版）》降压目标章节
- 图谱核验：T7 双时序冲突仲裁已命中 `TOPIC-BP-TARGET`（版本 `gv1-rc2`）

</details>
```

**改成：**
```
### 📚 循证依据与技术溯源（文末纯 Markdown 区块，全回复禁用任何尖括号标签）

- 《WS/T 872—2025》P5（最高行业标准，委托引用国家基层指南）
- 《国家基层高血压防治管理指南（2025版）》5.1.3 节
- 《中国高血压防治指南（2024年修订版）》降压目标章节
- 图谱核验：T7 双时序冲突仲裁已命中 `TOPIC-BP-TARGET`（版本 `gv1-rc2`）
```

其余三个范例都不动。duty_prompt 当前版本（V9）已经没有尖括号标签，**不用改**；可选微调见操作 5。

**校验：**

```bash
docker exec nexent-postgresql psql -U root -d nexent -tAc "set search_path=nexent; select version_no, few_shots_prompt like '%<details%' as still_has_details, length(few_shots_prompt) from ag_tenant_agent_t where agent_id=26 order by version_no desc limit 1"
```

预期：`still_has_details = f`。

## 操作 3：重传更新后的 Skill zip（约 5 分钟）

13 个 epic Skill 包已全部重建（`D:\htn-agent\skills\nexent_zips\`，时间戳 2026-11-22 02:17）：去掉了全部 `<details>` 要求、修正了 health-graph-retrieval 的 T2 必空示例、加入了新工具用法与"禁用尖括号标签"硬约束。

平台 → **构建技能** → 上传替换（agent 26 绑定的 8 个里优先重传这 4 个）：
1. `health-graph-retrieval.zip`（T2 示例修正 + 复合工具首选指引）
2. `guideline-evidence-search.zip`
3. `evidence-consistency-check.zip`
4. `health-plan-draft.zip`

其余跨行业通用包可顺手一起传，不阻塞。

## 操作 4：给 agent 26 挂载新工具 retrieve_htn_evidence_bundle

编辑 agent 26 → **MCP 工具** → `htn-graph` 服务下勾选新增的 **`retrieve_htn_evidence_bundle`**（现共 11 个工具）。
顺手**解绑**对话用不到的 `ingest_text_to_kb`、`validate_graph_query`（少两个工具描述，每步输入更瘦）。

## 操作 5（可选推荐）：duty_prompt 检索策略一句话微调

在 duty_prompt 第【一】节第 4 条「关系查图谱、细节查原文、冲突用 T7」末尾追加一句：

```
检索类问题首选一次调用 `retrieve_htn_evidence_bundle`（并发取齐图谱关系+条件多跳+跨指南冲突+知识库原文四通道），空缺通道按其 evidence_gaps 提示补检，避免多轮手工拼装。
```

---

## 全部做完的端到端验收

1. **直连入口（推荐）**：浏览器开 `http://localhost:3000/zh/newchat?agent_id=26`，重问会话 68 的原题，预期 **15~55s** 出完整倒金字塔回复，且前端不再 React #185 崩溃。
2. **协议重试归零复核**（答完题后跑）：

```bash
docker exec nexent-postgresql psql -U root -d nexent -tAc "set search_path=nexent; select monitoring_id, request_time, input_tokens, output_tokens, duration_seconds from model_monitoring_record_t where conversation_id=(select max(conversation_id) from conversation_message_unit_t) order by monitoring_id desc limit 10"
```

看两个信号：`input_tokens` 相邻步出现 **+88~+91 的修复提示增量**应消失；单步 `output_tokens` 不应再有 14,000+ 的巨型步。

---

## 代码侧已由 agent 完成（无需你操作，全部真库实测）

| 修复 | 文件 | 验证 |
| --- | --- | --- |
| ① T2 必空修复：`{name:$condition_name}` 精确匹配 → 精确名 OR 关键词包含双入口（全参数绑定） | `mcp_server/template_compiler.py` | `血压 危象` 短词 0→10 条命中 |
| ② 回包瘦身：caller_identity 只回显 effective_role/security_alerts（全量身份照旧落盘审计） | `mcp_server/server.py` | 回显键 7→2 |
| ③ T1 证据占位行默认过滤（`[证据片段]` 无正文行），需证据指针时 `include_frag_edges=True` | `mcp_server/server.py` | 20 条结果 0 占位行 |
| ④ 新增复合检索包 `retrieve_htn_evidence_bundle`：T1/T2/T7/ES 四通道 ThreadPool 并发 + 4800 字符硬预算 + evidence_gaps 如实回告 | `mcp_server/server.py` | **四通道并发总耗时 0.038s**，包体 4,617 字符 |
| ⑤ T7 主题聚合抽公共助手 `_aggregate_t7_topics`（compare_guideline_versions 行为不变） | `mcp_server/server.py` | 回归 6 主题命中 |
| ⑥ 13 个 SKILL.md 去 `<details>` + 禁尖括号硬约束 + health-graph-retrieval T2 示例修正，zip 全部重建 | `skills/epic_packages/*`、`skills/nexent_zips/*` | 构建脚本 13/13 PASS |

- 回归报告：`evaluation/mcp_perf_fix_e2e_report.json`（**13/13 PASS**，镜像内直连真实 Neo4j gv1-rc2 + ES）
- 真容器 E2E：8300/8309 双双 11 工具在线；8309 医生身份放行（t1=6, kb=4）、患者身份自动谓词下推 PATIENT_PUBLIC（t1=1）、匿名拒访保持
- 改动已提交 git；`HTN_MCP_SLIM_OUTPUT=0` 可随时恢复完整身份回显以兼容旧对照脚本
