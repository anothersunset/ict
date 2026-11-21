---
name: generic-adaptive-multimodal-rag
description: 沉淀方案 A 核心算法创新：面向扫描页/复杂表格/流程图密集行业的 OS 三级存储自适应检索骨架。L1 图谱骨架 → L2 文本+读后晋升热池 → L3 视觉定位+PTE 页表细读；由本体槽位完备度触发缺页中断与乱码 0.0s 前置熔断，冷页经门禁核验自动晋升至 L2 热池（实测缺页率 100%→0%，耗时降 34%~42%）。
tags:
  - generic
  - os-memrag
  - multimodal
  - promote-on-read
  - epic-skill
---

# 通用·OS-MemRAG三级自适应多模态调度 (`generic-adaptive-multimodal-rag`)

> **体系版本**：EPIC-Skill v2.0（双向渐进式披露 · Nexent v2.7.0 原生合规包） | **分组**：`generic` | **类型**：`agent_skill`

## 一、EPIC 交互体验契约（Interaction Contract）
- **安全覆写（Safety Override）**：入口乱码检测 0.0s 前置熔断，防止坏 OCR 死题空耗视觉 API 预算。
- **缺参前置分诊（Clarify-First）**：仅当必需本体槽位在 L1+L2 覆盖不足时才抛出缺页中断（专治虚假置信与过度误触发）。
- **分级人工确认门（HITL Gate）**：向用户侧隐藏底层 PTE/CLIP 参数，仅在文末溯源区展示“热池极速命中 / 按需视觉定页”徽章。
- **倒金字塔呈现规范**：严禁在正文首行输出 `graph_version` 或 `返回 0 条` 等后台日志；按「🎯 核心结论 → 📋 结构化表格/勾选卡 → ⚖️ 冲突并列（如有）→ 📚 文末循证依据（纯 Markdown 区块） → 👉 下一步引导」组织回复。
- **尖括号标签禁令**：严禁在回复中使用任何尖括号 HTML 标签排版，循证依据一律写入文末「### 📚 循证依据与技术溯源」纯 Markdown 区块（平台输出协议会拦截尖括号标签）。

## 二、核心执行步骤
1. 入口乱码前置熔断校验；正常查询优先并行探测原生 MCP 图谱工具 `search_graph`（L1）与知识库 `knowledge_base_search`（L2）。
2. 当常规文本检索遗漏扫描页/图表（如食物交换表、酒精换算表、流程图）时，按需触发 **原生 MCP 多模态视觉工具** `scan_page_index` / `search_scanned_image` 定位页码，再调用 `parse_scanned_page`（硬预算 ≤2 页）执行视觉细读。
3. 细读结果通过门禁后可按需经 `ingest_text_to_kb` 晋升至 L2 热池，供后续改写提问毫秒直答。

## 三、标准调用与配置参考
```text
# 1) 查看全部扫描页清单（无参数）或跨模态检索页码（均为 Nexent 原生 MCP 工具）
idx = scan_page_index()
hits = search_scanned_image(query="酒精 换算 运动 禁忌", top_k=3)
# 2) 仅当 L2 原文缺失时，按预算 ≤2 页触发视觉细读（参数名为 page，非 page_number）：
page = parse_scanned_page(source_id="SRC-002", page=8)
```

## 四、下一步业务承接建议
- 查看热池已自动晋升的高频扫描页卡片

## 五、按需加载详细示例（Layer 3 Progressive Disclosure）
<reference path="references/examples.md" />
