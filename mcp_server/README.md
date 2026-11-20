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
