# 慢性病健康管理可进化决策智能体（高血压示范）

华为 ICT 大赛创新赛 3 · 基于 ModelEngine Nexent 的低资源慢性病健康管理可进化决策智能体。
指导文件：任务书 V1.1（固化副本在 zcode 工作区 `任务书_V1.1_固化版.md`）。

## 当前阶段：W2/W3 本体半自动化构建（P0 核心创新模块）

```
数据流（任务书 6.1 八步流水线，当前实现 1→6 步）：
raw PDF ──parse_pdf──▶ chunks/tables/figures ──extract_candidates──▶ candidates.jsonl
        ──validate_candidates──▶ validated.jsonl ──build_review_queue──▶ review_queue.csv
        ──（人工审核 approve/edit/reject/defer）──▶ approved ──▶ Neo4j 正式图谱（版本化）
```

## 运行环境

- Python：`D:\ANACONDA\python.exe`（主环境，依赖见 requirements.txt，勿在 C 盘建环境）
- LLM：智谱 GLM（OpenAI 兼容端点），Key 从环境变量 `GLM_API_KEY` 读取，不落盘
- Nexent v2.7.0：docker 已部署，入口 http://localhost:3000（compose 在 C:\Users\anoth\nexent\deploy\docker\compose）
- Neo4j：待部署（W4 阶段，放 D:\htn-agent\deployment 单独 compose，接入 nexent_network）

## 各阶段运行命令

```bash
cd /d/htn-agent
# 1. 解析 PDF → TextChunk/TableAsset/FigureAsset（解析目标在脚本头部 RUN_CONFIG）
/d/ANACONDA/python.exe multimodal_ingest/parse_pdf.py
# 2. LLM 候选抽取（需 GLM_API_KEY 环境变量）
/d/ANACONDA/python.exe ontology/extraction/extract_candidates.py
# 3. 术语归一 + 约束校验 + 防幻觉校验 + 安全红线
/d/ANACONDA/python.exe ontology/extraction/validate_candidates.py
# 4. 生成人工审核队列（评分排序：低分先审、高影响置顶）
/d/ANACONDA/python.exe ontology/review/build_review_queue.py
```

## 工程规范（本仓库强制）

1. **写盘统一 `pathlib.Path.write_text`**：`open(..., 'w')` 模式会被安全钩子（Mimosa）拦截。
2. **路径一律工程根常量**：argv/环境变量不参与任何 open/write 路径；解析目标写在脚本头部 RUN_CONFIG。
3. **网络外呼**：仅 https + 域名白名单（`ALLOWED_API_HOSTS`）+ `allow_redirects=False`。
4. **密钥不落盘**：GLM_API_KEY 只从环境变量读；Nexent/Neo4j 密钥同样只进 .env（gitignore）。
5. **每阶段产物落盘 + 校验报告**：任何"跑通"的宣告以 parse_report/validation_report/report 的时间戳与计数为准。
6. **候选与正式隔离**：LLM 产物永远是 candidate；只有人工 approve 后的候选才能进正式图谱（任务书 1.4、8.3）。

## 目录索引

| 目录 | 内容 |
| --- | --- |
| assets/raw | 公开来源原文件（哈希登记于 assets/registry/source_catalog.csv） |
| assets/parsed | chunks.jsonl / table_assets.jsonl / figure_assets.jsonl / parse_report.json |
| ontology/schema | ontology_schema.yaml（本体 v0，含 ADR-001）+ terminology_seed.csv |
| ontology/extraction | 抽取与校验脚本 + candidates/validated JSONL |
| ontology/review | 审核队列 CSV/JSONL + blocked 台账 |
| graph/ mcp_server/ skills/ | W4/W5 阶段填充（Neo4j 初始化、FastMCP 服务、Skill 包） |

## 语料状态

| source_id | 文件 | 状态 |
| --- | --- | --- |
| SRC-001 | WS/T 872—2025 基层医疗卫生机构高血压防治管理标准（官方 PDF，8 页） | 已登记已解析 |
| SRC-002 | 高血压等慢性病营养和运动指导原则（2024 年版） | 官网反爬，待浏览器取附件 |
| SRC-003 | 2024 年基本公共卫生服务工作的通知 | 官网反爬，待浏览器取附件 |
