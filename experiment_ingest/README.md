# experiment_ingest — 异构扫描件与图片知识入库实验工作区

配套方案：`D:\htn-agent\docs\experiment\多模态入库实验方案_V1.1.md`（md 为权威版，同名 docx 供传阅）
口径修订依据：`D:\htn-agent\docs\experiment\口径审查与修订对照表.md`
创建：2026-11-17 · 状态：骨架已建，等待人工选页确认与 Gold 标注

## 目录结构

| 文件/目录 | 说明 | 状态 |
| --- | --- | --- |
| `page_pool.csv` | 9 份资料共 179 页的页级特征（字符数/图片数/图占比/表格探测/真实性标签） | ✅ 已生成 |
| `assets_manifest_v0.csv` | 40 页机器初选清单（46 行：37 selected + 9 pending），含配对设计说明 | ✅ 已生成，**待人工增删确认 → 改名另存 assets_manifest_v1.csv** |
| `question_set_v0.csv` | 40 题骨架（37 页各 1 题 + 3 道跨页示例），题目/答案待 Gold 填写 | ✅ 骨架已生成 |
| `routes_v0.csv` | E4 路由示意结果（importance 未标注，HOLD 多为占位行为） | ✅ 脚本已跑通 |
| `config_freeze.yaml` | 配置冻结清单（阶段 C 开跑前必须冻结并填哈希） | ✅ 模板已建，待填实测值 |
| `gold/Gold标注模板.md` | 各类型 Gold 字段定义与复核规则 | ✅ 已建 |
| `scripts/build_page_pool.py` | 页级特征统计（重跑安全，覆盖写） | ✅ |
| `scripts/build_manifest_v0.py` | 资产清单初选（重跑安全） | ✅ |
| `scripts/build_question_skeleton.py` | 问题集骨架生成 | ✅ |
| `scripts/e4_route.py` | E4 路由规则 v0（读 manifest_v1 优先，回退 v0） | ✅ |
| `runs/` | 运行日志与选页用渲染图（doc4_grid*.png / flow_grid.png 建议保留） | 使用中 |

## 下一步操作顺序（人工 + 脚本）

1. **人工选页确认**（约 30-60 分钟）：看 `runs/doc4_grid1/2.png`、`runs/flow_grid.png` 与 `assets_manifest_v0.csv`，把 46 行增删到最终 40 页（每类 10），标注 difficulty/importance，另存为 `assets_manifest_v1.csv`。
   - 已知缺口：**信息图/统计图类现成样本仅 1 页**（DOC-004 十三个图片页实为图片化表格/文字，实测结论）。两个选项：① 补 1-2 份公开高血压健康教育信息图资料；② 调整分层为 表格 12 / 信息图 4（须同步改方案 3.2 并在报告披露）。
2. **Gold 标注**（人工，按 `gold/Gold标注模板.md`）：优先标 flowchart 和 table（E3/E2 差异最大的类型），20% 二次复核。
3. **PDF 拆分**：DOC-003S 49.85MB / DOC-005S 90.0MB 超 20MB 上传限制，按页拆分为 ≤20MB 分卷（脚本待写：`scripts/split_pdf.py`），页码映射保持原页码。
4. **E3-N 探测**（约 30 分钟，见 config_freeze.yaml `e3_native_probe` 清单）：平台模型管理只读查看 → 建实验知识库选 multi_embedding 模型 → 传含图 PDF → 检索/细读链路验证 → 结论写回 config_freeze.yaml。探测不通过 → 启用 E3-X（Chinese-CLIP CPU + MCP 工具）。
5. **冻结配置**：填齐 `config_freeze.yaml` 实测值，算 sha256，version 改 v1.0-frozen。
6. **建组入库**：E0/E1 实验知识库 A（原始文件直传）；E2 实验知识库 B（multimodal_ingest 链路转写 docx 后上传）。**不要用主知识库"高血压健康管理"**。
7. **跑题 + 盲评**：五组同题，每题独立会话，规则式预分诊 + 人工 0-2 定分。

## 校验点（每步做完看什么）

- 选页确认后：`csv 行数=40`，四类各 10，`sample_origin` 无空。
- Gold 完成后：每页 gold_status 非空，20% 页 review_status=已复核。
- 拆分后：各分卷 `size ≤ 20MB`，总页数=原页数，page_no 映射表落盘。
- E3-N 探测后：config_freeze.yaml `verdict` 非空。
- 入库后：平台页面显示"已就绪"，E0 组记录四档状态（上传失败/解析失败/入库成功但无有效文本/有效解析）。

## 与工程其他目录的关系

- E2 转写复用 `multimodal_ingest/`（vlm_describe_v2.py 上下半页分段、table_extract.py、kb_auto_ingest.py），不重写。
- MCP 备用工具在 `mcp_server/`（scan_page_index / parse_scanned_page / list_scanned_sources / ingest_text_to_kb，平台已同步）。
- 本体抽取复用 `ontology/` + `graph/` 管线；CQ 从 `tests/` 图谱评测集 40 条中选设。
- 规则式预分诊复用 `evaluation/eval_utils.py` 原语（归一化/要点命中），不替代人工评分。

## 工程规范（沿用 HANDOFF 硬规则 + 本轮新增）

1. 写盘统一 pathlib.write_text；境内请求 trust_env=False。
2. 后台长跑前先查残留 python 进程（叠写事故已发生 2 次）。
3. 实验知识库与主知识库隔离；所有组配置快照入 runs/。
4. 测试集只正式跑一次；异常重跑记录原因。
5. **新管线必须先单文件试点再放量；入库一律用 sequential_upload.py 串行（一次一个、按 filename 判落地、幂等跳过），禁止未经试点的并发提交**（2026-11-18 并发轰炸导致 worker 卡死的教训）。
6. 大 PDF 双重拆分：≤20MB 且 ≤12 页/卷（平台 990104 聚合超时约束）。
7. 评测先审设计再跑量：落地判定、映射口径、幂等性必须在试点期验证。
