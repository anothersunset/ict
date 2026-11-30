# 高压智枢 · 慢性病健康管理可进化决策智能体（HTN-Agent）

华为 ICT 大赛创新赛作品 · 基于 **ModelEngine Nexent** 的低资源慢性病健康管理可进化决策智能体（高血压示范 + 四行业同构迁移）。

---

## 系统核心架构

本项目在零侵入 Nexent 检索/编排底座的前提下，构建了 **5 大自研子系统 + 全景治理驾驶舱**：

1. **OS-MemRAG 三级存储自适应调度（`adaptive_scheduler/`）**
   - L1（Neo4j 本体图谱）→ L2（ES 文本块 + 读后晋升热池）→ L3（Chinese-CLIP 图像页表 + VLM 按需细读），由本体槽位缺页中断闸门驱动“读后晋升（Promote-on-Read）”。
2. **双时序跨指南冲突图谱与受控演化门禁（`graph/neo4j/`）**
   - `gv0-dev`（568 节点基线）与 `gv1-rc2`（584 节点双时序演进版，含 `GuidelineClause`、`CONFLICTS_WITH` / `SUPERSEDES` / `COMPLEMENTS` 边及权威等级仲裁），配合 4 道自动化回归门禁与零重启秒级回滚。
3. **零信任医疗 FGA + 异构 A2A 1.0 双签质控（`mcp_server/`、`a2a_auditor/`）**
   - FastMCP 服务（`:8300` 开放模式 / `:8309` FGA 零信任模式）支持角色实体类隔离与 Cypher 谓词下推，提供 `retrieve_htn_evidence_bundle` 四通道并发检索包；独立 `htn-a2a-auditor`（`:8350`）实现 REST/SSE/JSON-RPC 2.0 双签审计。
4. **EPIC-Skill 与声明式通用 DAG 引擎（`skills/`、`workflows/`）**
   - 13 个 Nexent 断网沙箱合规 Skill ZIP 包（`skills/nexent_zips/*.zip`）与多行业配置总线（`skills/domain_profile.yaml` + `skills/epic_ux_profiles.yaml`）。
5. **全景可进化决策治理驾驶舱（`ui/` `:8400`）**
   - 100% 离线零 CDN Web 控制台，实时联调 7 大服务状态、OS-MemRAG、FGA 五角色探测、A2A 质控、T7 冲突仲裁与图谱版本切换。

---

## 组内开发快速上手（三种启动模式）

> 无论哪种模式，请先克隆仓库并准备环境变量（严禁提交 `.env`）：
> ```bash
> git clone https://github.com/anothersunset/ict.git htn-agent
> cd htn-agent
> cp deployment/.env.example deployment/.env
> ```

### 模式 A：本地纯 Python 轻量化开发 + 云服务器共享底座（推荐日常开发）

无需本地启动大内存 Docker 全栈，直接用本地 Python 跑开发与单测；需要联调 Neo4j / MCP / A2A / Nexent 时一条命令建立加密 SSH 隧道：

```bash
# 1. 创建 Python 3.12 环境并安装依赖
python3 -m venv .venv
source .venv/bin/activate        # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt

# 2. 运行离线工程门禁与全部单元测试（无需连接云端或数据库）
python3 scripts/collab/ci_guardrails.py
python3 -m unittest discover -s tests -p "test_*.py" -v

# 3. 如需联调云服务器上的 Neo4j / MCP / A2A / 驾驶舱(:8400) / Nexent
bash scripts/collab/ssh_tunnel_dev.sh <user>@<cloud-server-ip>
# 隧道打通后，浏览器直接访问 http://127.0.0.1:8400 即可打开驾驶舱
```

### 模式 B：本地独立 Docker 5 容器栈（无 Nexent 环境，约需 1.2 GB 内存）

仅启动本项目的 **Neo4j + MCP + MCP-FGA + A2A + 驾驶舱（`:8400`）**，自动创建本地隔离网络：

```bash
# 1. 编辑 deployment/.env，至少设置 NEO4J_AUTH=neo4j/<强口令> 与 DEEPSEEK_API_KEY
# 2. 一键构建并拉起 5 容器（独立网络模式）
docker compose --env-file deployment/.env \
  -f deployment/docker-compose.yml \
  -f deployment/docker-compose.standalone.yml \
  up -d --build

# 3. 初始化图谱基线（或用离线快照包恢复，见下文）
bash scripts/collab/restore_offline_assets.sh --bootstrap-neo4j
```

### 模式 C：云服务器 / 高配机全栈部署（对接已有 Nexent v2.7.0）

在已部署 Nexent（存在 `nexent_network` 网络）的 Ubuntu/Linux 云服务器上：

```bash
bash scripts/collab/cloud_server_setup.sh
```

脚本会自动识别 `nexent_network` 是否存在（存在则直接融入，否则自动叠加 `docker-compose.standalone.yml`），构建 `htn-agent-runtime:latest` 镜像、拉起 5 大容器并探活 `:8350` 与 `:8400`。

> **云服务器安全铁律**：默认 `HTN_BIND_IP=127.0.0.1`，数据库与内部 MCP/A2A 端口仅绑定回环地址，**切勿在云安全组裸开 `7474/7687/8300/8309/8350/9200`**。组员统一通过 `ssh_tunnel_dev.sh` 映射访问。

---

## 离线资产同步（大文件不进 Git）

以下大体积或有状态资产不纳入 Git 仓库，由维护者打包至 `dist_bundles/` 并上传云服务器供按需下载：

| 资产包 | 内容 | 何时需要下载 |
| --- | --- | --- |
| `htn_neo4j_data.tar.gz` | Neo4j 数据卷快照（含 `gv0-dev`、`gv1-rc2`、`gv2-rc1`） | 本地起 Neo4j 且不想从 JSONL 重建时 |
| `htn_raw_assets.tar.gz` | `assets/raw/` 原始指南 PDF（~207 MB） | 修改 PDF 解析或多模态抽取时（日常检索/单测直接用仓内 `assets/parsed/*.jsonl`） |
| `htn_chinese_clip.tar.gz` | `experiment_ingest/models/chinese-clip` 权重（~1.5 GB） | 本地启动 L3 Chinese-CLIP 图像检索引擎时 |

维护者打包与组员恢复命令：

```bash
# 维护者打包（当前仓库已配好容器与 assets/raw 时运行）
bash scripts/collab/pack_offline_assets.sh            # 打包 raw PDF + Neo4j 卷
bash scripts/collab/pack_offline_assets.sh --with-clip # 含 1.5GB CLIP 模型

# 组员/新服务器校验并恢复（将下载的包放入 dist_bundles/）
bash scripts/collab/restore_offline_assets.sh
```

---

## 目录导航

| 目录 | 职责说明 |
| --- | --- |
| `core/` | 跨平台根目录解析（`HTN_AGENT_ROOT`）、安全环境变量读取与 `pathlib` 写盘原语 |
| `multimodal_ingest/` | PDF 文本/表格/扫描图多模态解析与增量变更检测（`delta_ingest.py`） |
| `ontology/` | 本体 Schema（`ontology_schema.yaml`）、KGGen-v2 三阶段抽取、术语演化与审核决策包 |
| `graph/neo4j/` | Neo4j 约束、基线导入、双时序跨指南演进与 4 道自动化回归门禁 |
| `mcp_server/` | FastMCP 工具服务（`:8300` / `:8309` FGA）、零信任策略引擎与 Cypher 模板编译器 |
| `a2a_auditor/` | 独立异构 A2A 1.0 循证双签质控服务（`:8350`） |
| `adaptive_scheduler/` | OS-MemRAG 三级存储调度、本体槽位缺页中断闸门与冷热自进化闭环 |
| `skills/` | EPIC-Skill 模板源（`build_epic_skill_zips.py`）、断网沙箱脚本与 13 个合规 ZIP 包 |
| `workflows/` | 声明式通用 DAG 工作流引擎（`epic_engine.py`）与医疗/政务工作流定义 |
| `ui/` | 全景治理驾驶舱后端（`cockpit_server.py`）与零 CDN 静态前端 |
| `evaluation/` & `tests/` | CLEAR+ALCE/KGGen-v2/V2 评测基准与全套离线/契约单测 |
| `deployment/` | 标准 `Dockerfile.mcp`、`docker-compose*.yml` 与 `.env.example` |
| `scripts/collab/` | CI 门禁脚本、云服务器一键部署、SSH 开发隧道与离线资产包工具 |

---

## 工程规范红线（CI 自动拦截）

完整开发细则见 [AGENTS.md](AGENTS.md) 与 [CONTRIBUTING.md](CONTRIBUTING.md)：
1. **写盘统一 `pathlib.Path.write_text` / `write_bytes`**：严禁裸用 `open(..., 'w')` 或 `io.open(..., 'w')`。
2. **禁止硬编码本机盘符**：所有路径必须通过 `core.paths.PROJECT_ROOT` 或 `HTN_AGENT_ROOT` + `Path(__file__).resolve()` 解析。
3. **保护基线图谱版本**：严禁修改或删除 Neo4j `gv0-dev` 与 `gv1-rc2`，以及 `graph/neo4j/active_graph_version.json` 默认指针。
4. **Skill 沙箱隔离铁律**：`skills/nexent_zips/*.zip` 内脚本必须保持 100% 标准库离线可运行（`python3 -I` 通过），禁止放置任何 HTTP/MCP/A2A 网络请求；修改 `SKILL.md` 必须通过 `skills/build_epic_skill_zips.py` 重新生成。
5. **内网请求与密钥**：境内/内部 HTTP 请求统一 `trust_env=False`；严禁将 `.env` 或任何 API Key 提交进 Git。
