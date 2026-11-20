# OS-MemRAG：面向慢病循证决策的 OS 三级存储自适应调度与自进化引擎

> 所属项目：第十一届华为 ICT 大赛创新赛赛题 3 —— 基于 ModelEngine Nexent 的慢性病健康管理可进化决策智能体（高血压示范）  
> 模块位置：`adaptive_scheduler/` · 零侵入 Nexent 平台检索层，合法外挂于 MCP / 编排与内容加工层

---

## 一、设计动机（直面真实工程实验暴露的四大难题）

在 E0/E2/E3 四轮平台评估（`E3 0.951 > E2 0.910 > E0 0.591`）与原版 CRAG 阈值实验（`evaluation/crag_gate_experiment.py`）中，我们通过一手实测发现四个共性工程痛点：

1. **单一通道无帕累托最优**：E3 虽然总分第一，但查询时延是 E2 的 **3.5×**（7.1 分钟 vs 2.0 分钟），且 40 题中有 **9 题 E2 反超 E3**（源于双副本影子效应与跨模态漂移）；理论神谕上限 `Oracle(E2, E3) = 0.9975` 显著高于任意单一策略。
2. **纯小样本静态路由器存在 OOD 退化**：在留一文档族（Leave-One-Document-Out）验证中，纯特征分类器面对新指南时精度跌破全 E2 基线（实证 UniversalRAG 论文的 OOD 警示）。
3. **通用 CRAG 存在“虚假置信”与“纯 CLIP 错页”**：
   - G2（双上臂收缩压差异 >20mmHg）：原版 CRAG 看到片段命中“20mmHg”给出满分 `1.0` 直接放行，结果漏掉“转诊”与“锁骨下动脉狭窄”，要点覆盖仅 `1/3`；
   - G1（家庭血压监测）：原版 CRAG 文本足够却误触发 E3；
   - G3（肉类等量交换表）：纯 CLIP 单向量区分度不足，将 `SRC-002 P7`（蔬菜表）错当肉类表（真页为 `SRC-002 P9`）。
4. **探索型自适应缺乏终局预算与冷热沉淀**：坏文字层乱码死题曾令 Agent 空转 17 分钟，极端流程图曾触发 77 次 CLIP 检索耗时 69 分钟；且解析过的冷扫描页未沉淀回流，每次复查重复付高昂时延。

---

## 二、核心架构：类比操作系统的三级存储 + 缺页中断 + 读后晋升

```text
用户查询 ──▶ [入口乱码前置熔断]
               │
               ├──▶ L1 高速缓存：Neo4j 本体图谱 (FastMCP :8300，毫秒级骨架)
               ├──▶ L2 主存：Nexent ES 知识库 / 本地主块 + 读后晋升热池
               │
               ▼
       [本体槽位驱动“缺页中断”闸门 (Ontology-Guided Page-Fault Gate)]
               │
     ┌─────────┼───────────────────┐
     ▼         ▼                   ▼
  PAGE_HIT  PARTIAL_FAULT       FULL_FAULT
 (槽位100%) (捕获虚假置信!)      (冷页/图片表)
     │         └────────┬──────────┘
     │                  ▼
     │       [探索预算熔断器 (BudgetCircuitBreaker)]
     │       • CLIP (:8322) top-8 初筛
     │       • DOC-002/005S 物理双副本去重
     │       • OS 页表项 PTE 轻量表头 IDF 加权连续融合重排
     │       • 渐进细读 (≤2页) + E4防乱码质检 + 槽位齐备早停
     │                  │
     │                  ▼
     │       [读后晋升 (Promote-on-Read)]
     │       • 注入 Anthropic Contextual Header
     │       • 幂等晋升 L2 热池 + 更新 E4 v2 路由表
     └─────────┬────────┘
               ▼
       [循证分层答案生成 + 全链路审计轨迹]
```

---

## 三、模块清单

| 文件 | 职责 |
| --- | --- |
| `config.py` | 跨平台路径自动解析、环境变量安全读取、双副本映射、6 类临床本体槽位原型与预算参数 |
| `label_synthesizer.py` | Adaptive-RAG 40 题零人工标签合成器 + 加权 Logistic 路由器 + 5-Fold CV & 留一文档族 OOD 检验 |
| `memory_hierarchy.py` | OS 三级存储总线：L1 FastMCP Neo4j、L2 本地对照/真实 ES 只读直连 + 热池、L3 CLIP+PTE 去重重排 + 按需 VLM |
| `ontology_slot_gate.py` | 本体槽位完备性核验器（反虚假置信 + 反误触发）+ 探索预算熔断器 + L3 槽位增益精炼器 |
| `hot_cold_promoter.py` | “读后晋升”冷热自进化引擎（Contextual Header 注入、沙箱热池持久化、E4 v2 运行时路由回流） |
| `engine.py` | OS-MemRAG 统一调度编排器，输出可对接驾驶舱的结构化执行轨迹 |

---

## 四、快速复现命令

```bash
# 1. 仅跑实验 1（40 题 Adaptive-RAG 自动标签合成与域内/OOD 帕累托分析，零 LLM 费用，约 2 秒）
python3 -m adaptive_scheduler.label_synthesizer

# 2. 全链路端到端三方消融 + 冷热自进化 Warm Pass + ES 只读联调（需 8300 MCP 与 8322 CLIP 在线）
python3 evaluation/os_crag_benchmark.py
```
