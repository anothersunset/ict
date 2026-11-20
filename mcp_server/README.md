# htn-graph MCP 服务说明（同步提交材料）

## 服务信息

| 项 | 值 |
| --- | --- |
| 服务名 | htn-graph（Nexent MCP 仓库中显示名"mcp"） |
| 接入方式 | 远程链接（HTTP 传输，FastMCP） |
| URL | `http://host.docker.internal:8300/mcp`（Nexent 容器视角；宿主机为 `http://localhost:8300/mcp`） |
| 鉴权 | 无（本机开发环境，8300 仅本机可达） |
| 源码 | `mcp_server/server.py`（单文件，约 300 行） |
| 依赖 | fastmcp、neo4j（Python driver）；启动命令 `python server.py` |
| 图谱后端 | Neo4j 5 社区版（Docker 容器 htn-neo4j，bolt://localhost:7687，图谱版本 gv0-dev） |

## 工具清单（4 个，全部只读）

| 工具 | 输入 Schema | 输出 | 白名单模板 |
| --- | --- | --- | --- |
| search_graph | `topic: str, max_hops: int(1-3,默认2), limit: int(1-50,默认20), query_template_id: str(默认T1)` | `{request_schema_version, query_template_id, graph_version, n_results, results[], error}` | T1 主题搜索（N-gram 子串宽匹配）/ T2 慢病→行为→指标多跳 / T3 建议证据链 / T4 行为→指标 / T5 建议→人群；T6 仅内部 |
| get_evidence_refs | `entity_name: str, limit: int(1-30,默认10)` | 证据指针（source_id/chunk_id/page/section/quote/document_id/document_title） | 固定模板 |
| validate_graph_query | `query_template_id: str, keyword: str, limit: int` | `{valid, matched_count, warnings[], errors[]}` | 只预检，不执行 |
| get_graph_schema | 无 | `{graph_version, mode, node_labels[], relation_types[], query_templates[]}` | 固定模板 |

## 安全设计（对应任务书 MCP-01/7.4 统一接口约束）

1. **无任意 Cypher 接口**：Agent 只能选模板 ID + 传参数；Cypher 文本全部为服务端硬编码常量。
2. **全参数绑定**：所有值经 `$param` 传入，无字符串拼接（Mimosa 扫描要求 + 提示注入防御）。
3. **只读**：`default_access_mode='READ'`；写接口（submit_ontology_candidates）不在 MCP 暴露，留待审核工作台。
4. **边界限制**：max_hops≤3、limit≤50、超时、异常统一捕获返回 error 字段。
5. **可追溯**：每个响应带 `graph_version`（gv0-dev），结果区分空/错误。

## 返回结构示例

```json
{
  "request_schema_version": "1.0",
  "query_template_id": "T1_search_by_topic",
  "graph_version": "gv0-dev",
  "n_results": 20,
  "results": [
    {"from_name": "随访评估", "from_cls": "ManagementAction", "rel": "INVOLVES_INDICATOR",
     "to_name": "收缩压", "to_cls": "HealthIndicator", "condition": "", "quote": "..."}
  ],
  "error": null
}
```

## 已知行为

- T1 对 topic 做 N-gram 子串展开（DBG-05 修复）：Agent 传整句（"高血压随访 管理事项 指标"）也能命中（0→20 条）；代价是可能返回较宽结果集，由 Agent 自行筛选。
- 服务重启需在 Nexent MCP 仓库点"连通性校验"刷新状态。

## 2026-11-20 方案 B 升级：医疗零信任 FGA 策略引擎（`fga_policy.py`）

- 声明全量 5 项 Nexent 官方约定身份字段：`user_account / user_name / user_groups / tenant_id / tenant_name`（平台自动从会话注入，模型不可见不可伪造）。
- 通过 `HTN_MCP_ACL_MODE=fga` 启用四级医疗角色内容级裁剪（`ADMIN_KNOWLEDGE` 全量读写、`CLINICAL_DOCTOR` 全量临床+机构保障只读、`CLINICAL_NURSE` 屏蔽 `OrgRequirement`、`PATIENT_PUBLIC` 硬隔离 `OrgRequirement` 与机构管理词并强制 PII 脱敏+患者安全声明；跨租户与匿名直接拒绝）。
- 业务入参实时运行 Prompt Injection 身份伪造检测，违规企图写入带 SHA-256 防篡改摘要的 `fga_audit_log.jsonl`。
- 容器化隔离验证部署：`docker compose -f deployment/docker-compose-mcp-fga.yml up -d`（默认 `:8309`，零干扰宿主机 `:8300`）。

## 2026-11-20 方案 C 升级：双时序冲突仲裁（`T7`）与零重启原子切版

- **新增工具 `compare_guideline_versions`（白名单模板 `T7_compare_guideline_versions`）**：面向血压目标/管理年龄/家庭测压/限盐腰围/运动禁忌/危象转诊 6 大临床主题，返回按权威等级（`authority_rank` 1~4：国标 WS/T 872 > 2025 基层指南 > 2024 综合指南 > 食养指南）与生效期（`valid_from`）排序的多源指南逐字对照、跨指南关系边（`CONFLICTS_WITH / SUPERSEDES / COMPLEMENTS`）及循证仲裁规则，支持查询关键词相关度 Top-1 精准排序与 FGA 角色/租户隔离。
- **动态版本指针与零重启秒级回滚**：当未显式指定环境变量 `NEO4J_GRAPH_VERSION` 时，服务端按请求动态读取 `graph/neo4j/active_graph_version.json`，配合 `graph/neo4j/evolution_gate.py`（4 道 CI/CD 回归门禁）实现 `gv0-dev ↔ gv1-rc2` 零重启原子切版与一键秒级回滚。
- **审核拒绝态过滤**：`T1_search_by_topic` / `T1_patient_safe` / `T3_evidence_of_recommendation` 均统一排除 `review_status = 'rejected_v1'` 节点，保证人工审核驳回项在演化新版本中立即生效且不影响基线 `gv0-dev`。
