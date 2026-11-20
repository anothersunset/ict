# 高压智枢 · 慢性病可进化决策智能体全景治理驾驶舱（方案 D）

面向国赛现场答辩与工程可观测治理的**零外网 CDN、100% 真链路实时联调控制台**，将方案 A / B / C 与 ModelEngine Nexent 北向主控智能体统一整合至单一 Web 界面（默认 `http://localhost:8400`）。

## 一键启动（Docker 容器化，零改动 Nexent 原有 compose）

```bash
docker compose -f deployment/docker-compose-cockpit.yml up -d
```

本机/WSL 直接运行（备选）：

```bash
python3 -m ui.cockpit_server
```

## 六大实时联调视图（适配 5 分钟国赛答辩动线）

1. **① 全景总览与实证**：7 大真微服务实时健康探针 + 可点击四层零侵入 SVG 架构图 + 真实 JSON 驱动消融柱状图。
2. **② 方案 A · OS-MemRAG 调度**：现场一键对比「模拟冷态（触发本体槽位缺页中断 + CLIP/PTE 定页）」与「热池加速态（L2 直接命中、零 L3 视觉开销）」，及 `0.0s` 乱码前置熔断；右侧实时展示已自动晋升的 L2 热页池。
3. **③ 方案 B · 零信任 FGA & A2A 双签**：左侧一键 6 场景并排探测 `htn-mcp-fga :8309`（含患者视角 `T1_patient_safe` Cypher 谓词下推、安宁跨租户拦截与 Prompt 身份伪造告警）；右侧直连独立容器 `htn-a2a-auditor :8350`（支持 REST / JSON-RPC 2.0 切换、3 阶段持久化 `GET /tasks/{id}` 核验与 SHA-256 电子签章）。
4. **④ 方案 C · 双时序冲突仲裁 & 演化门禁**：6 大临床主题 `T7` 双时序 SVG 关系图 + 逐字原文真源表；下方展示 Neo4j 版本池（`gv0-dev` 568 节点只读保护 vs `gv1-rc2` 584 节点），支持**零重启一键秒切/回滚**及**现场复跑 4 道 CI/CD 回归门禁**。
5. **⑤ Nexent 主控真机对话**：直连 `/api/nb/v1/chat/run`（`chronic_care_manager` V8，密钥严格服务端读取不落前端），内置正常问答、V8 提示注入拦截与 PII 脱敏探针，支持一键自动送交外部 A2A 1.0 质控双签。
6. **⑥ 实时审计溯源流**：实时滚动拉取 FGA SHA-256 审计日志、A2A 电子签章日志与图谱版本原子切换历史。
