# r1 平台评估失败分析（评估任务 ID=35，2026-11-19）

> 状态：FAILED（3/10 启动，其中 491/492 完成、493 完成但跨僵尸线）。本 run 数据不进对照结论，仅作故障记录与发现素材。

## 一、故障链（三层叠加）

1. **DeepSeek 402（Payment Required）**：MCP 工具 `parse_scanned_page` 内部硬编码调用 `api.deepseek.com`（mcp_server/server.py:290/365），余额不足导致扫描页转写全挂。近 30 分钟 runtime 日志 78 次 402。**与智能体主模型（GLM-5.3-flash）无关——工具自带模型依赖**。
2. **僵尸回收器误杀**：平台 `reap_stale_runs`（agent_evaluation_db.py:769）对 RUNNING 且 10 分钟无进度更新的评估强制置 FAILED，文案"Server restarted — evaluation was interrupted"有误导性（与重启无关）。实测单题耗时 2min/5min/18min（493 被 402 重试循环拖长）→ 11:07 触发回收。**内存任务未被杀死**，继续写库造成"UI failed + DB RUNNING"半僵尸态；重启 nexent-runtime 后 startup reaper 正式收割（Reaped 1 stale RUNNING evaluations）。
3. **前置故障（已修）**：glm-5.3-flash1（模型 14，agent 24 v3 主模型）输入上限被手工设为 32400，而模型无能力档案（capability profile/tokenizer 均空），Nexent 按"上下文窗口 10% 不确定预留"计算 ceil(1048576×0.1)=104858 > 32400 → `ReserveExceedsCapacity` → 试运行接口 500；前端 `evaluation/page.tsx:787` 不检查 r.ok 直接把错误体塞进结果弹窗 → 弹窗显示空白/"-"。用户将输入上限改为 104858 后放行，试运行 HTTP 200。

## 二、发现：双副本影子效应（答辩素材，已确认如实写进报告）

同一页内容在 E3-X 索引中存在两份：**DOC-002**（基层指南2025 原版 PDF）与 **DOC-005S**（其合成扫描版），gold 只认扫描版出处。直接检索 CLIP（8322）实测查询"若双上臂收缩压测量值差异超过20mmHg"：

| 排名 | doc_id | score |
|---|---|---|
| 1 | DOC-004（营养运动指导原则，无关文档） | 0.4425 |
| 2 | DOC-002（原版孪生） | 0.4306 |
| 3 | **DOC-005S（gold 目标）** | 0.4284 |

- 三者分差仅 0.002~0.015，扫描版排名随问法/top_k 在 2~3 名摇摆；
- 后果：agent 即使答对内容，出处也可能写成原版 DOC-002，judge 按 gold 严格比对即判 0（491/492 的准确性 0 分均有此因素）；
- 定性：**E3-X 视觉页级定位轨的真实局限**（检索可命中内容页，但"文档+页码"级出处要求受双副本干扰），按用户决策不改工具、不改 gold，如实呈现。

## 三、核对记录（防误判）

- ❌ 修正：曾怀疑"DOC-005S 不在索引=死题"，经 `e3x_clip_index.py:26` 核实 **DOC-005S 在索引内**（synthetic_scan_基层指南2025_扫描版.pdf，页 [2,4,5,6,8,9,10,13]），`page_texts.jsonl` 首行即 IMG-005S-004 含 gold 原文。死题结论撤回。
- CLIP 服务健康：chinese-clip-vit-base-16，索引 59 页；MCP :8300 九工具在位；`search_scanned_image` 端到端实测通过（top1 0.4558）。
- 已完成两题 judge 判分：491 = 0/0/0，492 = 0/0/0.7（相关性 0.7 理由：全程不离题、诚实声明不编造，属"受工具限制的无法回答"）。

## 四、重跑清单（DeepSeek 充值到账后）

1. 确认 `parse_scanned_page` 恢复：MCP 实调一次含转写的查询，402 消失；
2. 重启评估（建议新建任务，不动 35 的记录，保留故障证据）；
3. 关注单题耗时：应回落至 2~5 分钟；若仍 >10 分钟需评估是否会被再次回收；
4. 统计 10 题 gold 中指向 DOC-005S 的题量，结果解读时按"双副本影子效应"分层讨论。
