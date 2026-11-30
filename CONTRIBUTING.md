# 团队协作与开发规范（CONTRIBUTING）

欢迎加入 **HTN-Agent（高压智枢）** 研发协作！为避免多人同时改动引发模块冲突或污染云端共享底座，请严格遵守以下协作约定。

---

## 1. 六大解耦赛道与模块认领

推荐按模块认领任务，尽量保证每位成员在独立目录内开发：

| 赛道 | 负责目录 | 关键注意点 |
| --- | --- | --- |
| **1. 多模态解析与本体抽取** | `multimodal_ingest/`、`ontology/` | 新增抽取逻辑走 `ontology/pipeline_runner.py` 的 Run-ID 隔离目录 `ontology/runs/` |
| **2. 图谱与受控演化门禁** | `graph/neo4j/` | **严禁改动 `gv0-dev`、`gv1-rc2`** 及默认 `active_graph_version.json` |
| **3. MCP 服务与零信任 FGA** | `mcp_server/` | 变更工具入参 Schema 后需同步更新 `tests/test_real_runtime_sandbox_contract.py` 契约 |
| **4. A2A 质控与 OS-MemRAG** | `a2a_auditor/`、`adaptive_scheduler/` | 测试产生的新任务/状态文件已 gitignore，勿强制 `git add -f` |
| **5. EPIC-Skill 与 DAG 工作流** | `skills/`、`workflows/` | 改 `SKILL.md` **必须**改 `skills/build_epic_skill_zips.py` 模板并重跑生成；沙箱脚本禁用网络请求 |
| **6. 驾驶舱前端、评测与文档** | `ui/`、`evaluation/`、`docs/` | 前端保持 100% 离线零 CDN；修改后需运行 `test_cockpit_e2e.py` 或浏览器自检 |

---

## 2. Git 分支与 PR 工作流

1. 从最新 `main` 拉取个人特性分支，命名规范：`feat/<姓名>-<模块>` 或 `fix/<姓名>-<问题>`：
   ```bash
   git checkout main && git pull origin main
   git checkout -b feat/zhangsan-fga-rule
   ```
2. 开发自测通过后，**提交前务必本地运行 CI 门禁与单测**：
   ```bash
   python3 scripts/collab/ci_guardrails.py
   python3 -m unittest discover -s tests -p "test_*.py" -v
   ```
3. 推送个人分支到 GitHub 并发起 **Pull Request → `main`**，等待 GitHub Actions `HTN-Agent CI` 全绿后合并。
   - **禁止**直接向 `main` 强推（`git push --force`）。
   - **禁止**提交 `deployment/.env`、临时日志（`*audit_log.jsonl`）、或含 Windows 非法字符 `:` 的文件。

---

## 3. 云端共享环境防互踩协议

当多名成员同时通过 `scripts/collab/ssh_tunnel_dev.sh` 连接同一台云服务器底座时：

1. **Neo4j 图谱隔离**：
   - 基线版 `gv0-dev` 与线上活跃版 `gv1-rc2` 为只读公共基准，**严禁执行 `DELETE` 或覆盖写**。
   - 调试增量写入或新演化实验时，必须使用个人专属版本前缀，例如：`gv2-dev-<你的名字拼音>`。
2. **Nexent 平台隔离**：
   - 不要直接修改线上主智能体 `chronic_care_manager` 的配置草稿。
   - 调试 Prompt、模型或工具绑定时，请在 Nexent 平台复制生成个人测试副本 `chronic_care_dev_<姓名>`，调通后导出配置补丁提 PR。
3. **端口与服务重启**：
   - 重启云服务器共享容器（`htn-mcp` / `htn-mcp-fga` / `htn-cockpit`）前，先在组内群同步确认无人正在跑长程基准测试。

---

## 4. 高频踩坑速查

- **Q1：我在 Linux/macOS/Windows 其他目录克隆，脚本找不到文件怎么办？**
  - 检查是否在项目根目录运行，或显式设置环境变量 `export HTN_AGENT_ROOT=/path/to/htn-agent`。所有核心脚本均通过 `core.paths.PROJECT_ROOT` 或 `Path(__file__).resolve()` 自动寻址。
- **Q2：为什么我直接改了 `skills/nexent_zips/*.zip` 里的 `SKILL.md`，下次运行构建又被还原了？**
  - `skills/build_epic_skill_zips.py` 是全部 13 个 Skill ZIP 的唯一真源，任何修改请改该脚本中的规范定义并重新运行 `python3 skills/build_epic_skill_zips.py`。
- **Q3：运行 `unittest discover` 时有两项测试显示 `SKIP`？**
  - `test_cockpit_e2e.py` 默认为按需启用（需设置 `HTN_RUN_LIVE_E2E=1` 才触发 7 服务与实时 LLM 联调），`test_real_runtime_sandbox_contract.py` 在本地无 `nexent-runtime-sandbox` 容器时（例如 GitHub Actions CI）也会自动安全跳过。若需完整真容器端到端验收，请先启动容器并设置 `HTN_RUN_LIVE_E2E=1 HTN_REQUIRE_LIVE_E2E=1`。
