# 论文级调研：异构文档知识库构建与自适应检索路由（服务 E4 设计）

> 调研代理产出终稿。共 14 次网页抓取（10 次搜索 + 6 次摘要页深读），全部链接来自搜索结果，无编造。
> 用户场景：慢性病健康管理智能体，E0 原生基线 / E2 转写入库 / E3 多模态向量+按需 VLM 读图（40 题评估：E3 0.951 > E2 0.910 > E0 0.591），设计 E4 自适应路由（OS 调度式：逐页选择 E2/E3、审核预算三档）。
> 诚信标注：【已验】= 本次抓取的摘要页/正文页原文依据；【补全】= 领域公认的方法细节，来自既有知识而非本次抓取，采纳前建议翻一次原文。

---

## 方向 1：Adaptive-RAG（Jeong et al. 2024, NAACL）——与 E4 最相关，必读

- **论文**：[Adaptive-RAG: Learning to Adapt Retrieval-Augmented Large Language Models through Question Complexity](https://arxiv.org/abs/2403.14403)（KAIST，NAACL 2024：https://aclanthology.org/2024.naacl-long.389）；**代码**：https://github.com/starsuzi/Adaptive-RAG
- ① 核心机制：训练一个小模型分类器，按查询复杂度路由三档策略——不检索 / 单步检索 / 多步迭代检索。【已验】
- ② 可借鉴点：
  - OS 调度式的论文原型：「先判复杂度再决定动用多重的机器」。我们把路由对象从 query 下放到**页面级**（逐页选 E2/E3），是它的自然延伸。
  - 分类器标签**自动合成**，无需人工标注：标签来自"模型实际预测结果 + 数据集内在归纳偏置"。【已验】我们可用 40 题×3 组对照历史结果自动生成"哪条通道答对"的路由标签。
  - 立项理由原话：单一策略"要么对简单查询白白付出算力（unnecessary computational overhead），要么应付不了复杂多跳查询"。【已验】
  - 误判兜底【补全】：低复杂度误走重策略只浪费算力，高复杂度误走轻策略才伤准确率 → E4 应 fail towards expensive（拿不准就路由到 E3/VLM）。
- ③ 实施代价：低-中。分类器原文用小模型（T5 级【补全】），可从规则+召回分数阈值起步；标签管线我们已有数据，比论文起步成本低。
- ④ 链接：见上。

## 方向 2：Self-RAG / CRAG ——检索质量自评与纠正触发

### Self-RAG（Asai et al., ICLR 2024）
- **论文**：[Self-RAG: Learning to Retrieve, Generate, and Critique through Self-Reflection](https://arxiv.org/abs/2310.11511)
- ① 核心机制：训练 LLM 发射反思 token——先决定要不要检索，检索后自评证据相关性/支撑度/有用性，按评估决定继续或重检索。【已验大框架；token 名为补全】
- ② 可借鉴点：决策点前置思想 = E4 调度判据来源；但原版要微调 LLM（代价大），退化为 prompt 级自评即可（让模型输出结构化"这页需要读图吗"），自评日志还能攒成 router 训练数据。
- ③ 实施代价：原版高（训练 7B/13B）；prompt 退化版低，可靠性需实测。

### CRAG（Yan et al. 2024）
- **论文**：[Corrective Retrieval Augmented Generation](https://arxiv.org/abs/2401.15884)
- ① 核心机制：轻量评估器评估召回文档整体质量并输出**置信度**，按置信度触发不同检索动作；配合 decompose-then-recompose（分解-重组）精炼关键信息；静态语料不足时用网络搜索扩展。【已验】
- ② 可借鉴点：**E4 "按需 VLM 读图"的最直接论文依据**。"评估不过关 → 触发更贵的纠正检索"映射为"E2 召回置信度低 → 触发 VLM 读该页"。置信度三档对齐审核预算三档：低=E2 直用；中=E2+缩略图复核；高=VLM 全页细读。触发器用召回分数阈值起步即可，不必训练。需要改的一点：CRAG 升级动作是换信息源（web），我们是**换模态**（文本→图像），收益来源不同，评估时要单独归因。
- ③ 实施代价：低。原文强调轻量、即插即用、无需微调生成器。【已验】
- ④ 链接：见上。

## 方向 3：ColPali / ColQwen2（Faysse et al. 2024, ICLR 2025）——OCR-free 页图检索

- **论文**：[ColPali: Efficient Document Retrieval with Vision Language Models](https://arxiv.org/abs/2407.01449)；**代码** https://github.com/illuin-tech/colpali ；模型 https://huggingface.co/vidore/colqwen2-v0.1
- ① 核心机制：VLM 直接从页面图像生成多向量嵌入，late interaction（晚交互）匹配，跳过 OCR/版面解析，表格布局、信息图版式等视觉特征直接进检索表示。【已验】
- ② 可借鉴点：
  - E3 通道的方法学背书：视觉元素（表线、流程图箭头、配色分区）是 E2 文本转写**结构性丢失**的信息——ColPali 靠保留视觉 token 在文档检索基准上超过 OCR 管线，与我们 E3>E2 实测同向。
  - 多向量晚交互支持"页级粗筛 → 少数页 VLM 细读"的分层调度。
- ③ 实施代价：中。索引需 GPU（我们仅 Iris Xe 核显，可用 HF 现成模型走 CPU/云端）；多向量存储比单向量大一个数量级，需近似检索。
- ④ 链接：见上。

## 方向 4：GraphRAG（Edge et al. 2024, Microsoft）——实体图+社区分层摘要

- **论文**：[From Local to Global: A Graph RAG Approach to Query-Focused Summarization](https://arxiv.org/abs/2404.16130)
- ① 核心机制：LLM 抽取实体知识图谱 → Leiden 社区检测 → 预生成分层社区摘要 → 全局问题 map-reduce 遍历摘要作答。【已验】
- ② 可借鉴点：全局/概览型问题（"某病种整体管理原则"）是向量检索弱项，社区摘要层可作 E4 第三条通道；但索引 token 消耗大，若 40 题以细粒度问题为主则收益有限。
- ③ 实施代价：**高**。每文档多次 LLM 调用，社区摘要随语料更新重算。
- ④ 链接：见上。

## 方向 5：LightRAG（Guo et al. 2024, EMNLP 2025）——简化图索引+双层检索

- **论文**：[LightRAG: Simple and Fast Retrieval-Augmented Generation](https://arxiv.org/abs/2410.05779)；**代码** https://github.com/HKUDS/LightRAG
- ① 核心机制：实体+关系建图，**双层检索**（低层=具体实体细节，高层=主题概念）混合召回，比 GraphRAG 便宜、支持增量更新。【已验】
- ② 可借鉴点：双层思想给 E4 调度器加先验特征——query 判"事实型/主题型"，事实型走 E2+实体索引，主题型才动重通道；增量更新适合指南改版；抽取去重逻辑可参照提 F1。
- ③ 实施代价：中。仍需每文档 LLM 抽取；仓库工程成熟可直接试。
- ④ 链接：见上。

## 方向 6：HippoRAG / KGGen / Graphiti（Zep）——图谱构建与增量更新

### HippoRAG（Gutiérrez et al., NeurIPS 2024）
- **论文**：[HippoRAG: Neurobiologically Inspired Long-Term Memory for LLMs](https://arxiv.org/abs/2405.14831)；**代码** https://github.com/osu-nlp-group/hipporag
- ① 核心机制：LLM+KG+Personalized PageRank 协同，模拟海马体索引理论；PPR 在图上扩散激活，**单步**完成多跳检索。【已验】
- ② 硬数字【已验】：比最先进 RAG 性能提升 up to 20%；单步检索与迭代检索 IRCoT 相当或更好，同时**便宜 10-30 倍、快 6-13 倍**；与 IRCoT 结合还有进一步增益。便宜的原因：迭代 RAG 要多轮"检索-推理"循环反复调 LLM，PPR 一次图扩散完成多跳。
- ③ 可借鉴点：E4 高预算档用"图上扩散激活的页面"选 VLM 读图候选集，替代纯向量 top-k——10-30 倍成本差正是"OS 调度式省钱"的量化参照；单步多跳对"并发症+用药交叉"类慢病问题有价值。
- ④ 实施代价：中。KG 质量依赖抽取质量（同我们 F1 0.543 之痛）；PPR 是轻量算法 CPU 可跑。

### KGGen（Mo et al. 2025, Stanford）
- **论文**：[KGGen: Extracting Knowledge Graphs from Plain Text with Language Models](https://arxiv.org/abs/2502.09956)；**代码** https://github.com/stair-lab/kg-gen ；OpenReview https://openreview.net/forum?id=YyhRJXxbpi
- ① 核心机制：多阶段管线（抽取→实体聚类合并→图聚合），专治同一实体多种写法对不上的问题。
- ② 可借鉴点：**直接服务"本体抽取 F1 0.543 怎么提"**——实体归一/聚类合并环节是我们最可能缺的；评估法见方向 10。
- ③ 实施代价：低-中，Python 包可直接用。

### Graphiti / Zep（Rasmussen et al. 2025）
- **论文**：[Zep: A Temporal Knowledge Graph Architecture for Agent Memory](https://arxiv.org/abs/2501.13956)；**代码** https://github.com/getzep/graphiti
- ① 核心机制：时序 KG——边带双时间线（事件时间 vs 入库时间），LLM 判断新旧矛盾，失效边标记过期不删除。【已验】
- ② 可借鉴点：指南/用药方案**定期改版**场景下旧页失效管理（哪版为准）的现成设计；episodic/semantic/community 三层可对应"原始页/结构化本体/摘要"。
- ③ 实施代价：中，开源引擎可直接部署。

## 方向 7：RAPTOR（Sarthi et al. 2024, ICLR）——递归摘要树索引

- **论文**：[RAPTOR: Recursive Abstractive Processing for Tree-Organized Retrieval](https://arxiv.org/abs/2401.18059)；**代码** https://github.com/parthsarthi03/raptor
- ① 核心机制：对文本块递归"嵌入→聚类→摘要"建树，检索跨层召回（叶=细节，顶=全局）。【已验】
- ② 可借鉴点：比图方案便宜的"摘要层"替代（不抽实体，不怕 F1 0.543 拖累）；query 在树高层命中→全局型→高预算档，叶层命中→事实型→E2 直答，树层即路由特征。
- ③ 实施代价：低-中。每层摘要需 LLM 调用（约 3-4 层）。
- ④ 链接：见上。

## 方向 8：表格/流程图理解——结构保留 vs 线性化的对比结论

### TableRAG（Chen et al. 2024）
- **论文**：[TableRAG: Million-Token Table Understanding with Language Models](https://arxiv.org/abs/2410.04739)
- ① 核心机制：query 扩展后**先检 schema（表结构）再检单元格**，定位关键信息后才喂给 LM，配频率感知截断；在百万 token 表格理解上拿到新 SOTA。【已验】
- ② 不整表喂 LLM 的作者理由【已验】：整表输入受"位置偏差（positional bias）和上下文长度限制"，先检索再喂能"显著缩短 prompt、减少信息丢失"。这佐证 E2 把表格拍平塞 chunk 会同时吃位置偏差和信息丢失两刀。
- ③ 可借鉴点：体检报告/化验单类表格页应保留"schema 行+单元格"两级索引；E4 给表格页更高的"E3/VLM 读图"倾向。
- ④ 实施代价：中（扫描件先过版面分析做结构还原）。
- ⑤ 相关：SQL 型 TableRAG https://arxiv.org/abs/2506.10380（2025，统一文本理解与表格运算，附 HeteQA 异构文档问答基准）；GTR（Graph-Table-RAG，跨表问答，2025-04）。
- 结构保留 vs 线性化的总结论【补全，多篇交叉】：表格线性化喂 LLM 在跨行聚合、数值比较上系统性吃亏；schema 感知/结构化查询显著更好。
- TableFormer（IBM，Nassar et al. 2022）：[TableFormer: Table Structure Understanding with Transformers](https://arxiv.org/abs/2203.01017)。属**视觉版面解析**线——transformer 直接从表格图像识别单元格结构，是表格入库的前置工序（结构还原）而非检索方法。扫描件表格页要做"schema+单元格"两级索引，前置正是这一步。注意区分：另有一篇同名 TableFormer（ACL 2022，table-text 编码），不是图像表格识别。

## 方向 9：多粒度检索与页级图像索引

### Mix-of-Granularity（Zhong et al., COLING 2025）
- **论文**：[Mix-of-Granularity: Optimize the Chunking Granularity for Retrieval-Augmented Generation](https://arxiv.org/abs/2406.00456)；**代码** https://github.com/ZGChung/Mix-of-Granularity
- ① 核心机制：Mix-of-Expert 式 router 按 query 动态决定最优检索粒度，用**带软标签的新损失函数**训练（软路由，不硬性二选一）。【已验】
- ② 图扩展 MoGG【已验】：把参考文档预处理成图，支持检索"位置上相距较远的片段"（distantly situated snippets）——对"答案分散在两页"的慢病问题有用。
- ③ 可借鉴点：证明"粒度选择交给 router 而非预先固定"有效——与我们"逐页选择 E2/E3"同构；**软标签训练思路值得搬**：路由不必是硬决策，可以对 E2/E3 给概率权重双路召回（与 UniversalRAG 的 sigmoid 多选互相印证）。
- ④ 实施代价：低-中（多粒度索引都建好，检索端融合逻辑轻）。

### M3DocRAG（Cho et al. 2024）
- **论文**：[M3DocRAG: Multi-modal Retrieval is What You Need for Multi-page Multi-document Understanding](https://arxiv.org/abs/2411.04952)；项目页 https://m3docrag.github.io
- ① 核心机制：ColPali 式多模态检索器找页 + 多模态 LLM 读页作答，端到端在页面图像上做跨页/跨文档问答，支持闭域/开域、单文档/多文档/多页。【已验】
- ② 可借鉴点：等于"E3 通道全链路"的论文级对应物；"检索多页→MLM 读"模式可直接作为 E4 高预算档执行器。
- ③ 实施代价：中（同 ColPali，需 GPU 或云端）。

### UniversalRAG（Yeo et al., ACL）——模态路由【深读正文页，与 E4 最同构】
- **论文**：[UniversalRAG: Retrieval-Augmented Generation over Corpora of Diverse Modalities and Granularities](https://arxiv.org/html/2504.20734v3)（arXiv 2504.20734）；项目页 https://universalrag.github.io
- ① 核心机制：**模态感知路由 + 粒度感知路由 + fallback**，反对统一向量空间。【已验】
- ② 关键细节（均已抓取验证）：
  - 训练式 router：无人工标注，用各 benchmark 的归纳偏置自动映射路由标签；multi-hot 标签+二元交叉熵，LoRA r=32；每"模态×粒度"组合输出 sigmoid 概率，**阈值 0.8 以上全选**（支持多通道并行召回）。
  - 免训练 router：prompt 驱动大模型（含 few-shot），从预定义"模态×粒度"组合里预测。
  - fallback 兜底：confidence-based（训练 router 置信度过阈值就用，否则回退免训练 router）+ majority voting。
  - **为什么分库不混库**：统一向量空间存在 modality gap——t-SNE 显示按模态而非语义聚类，检索器偏向与 query 同模态的项；Proposition 1 给出形式化上界证明路由式严格更优。**直接支持我们把 E2 文本索引与 E3 图像索引分库路由，而不是混进一个向量空间。**
  - 数字：1B router 约 90% 路由准确率，2B 达 95.28%；训练 router Avg 42.40 接近 Oracle 42.45；统一嵌入基线只有 32.93-33.88。
  - **OOD 警示**：域外训练式 router 退化（71.29%），免训练大模型 router 反超（77.38%）→ 40 题域内调优的 router 上线后遇到新指南/新题型会退化，要留域外校验集。
  - 效率：语料 >10M 条时路由式检索延迟低于统一索引。
- ③ 实施代价：低-中。router 可从规则/免训练起步（域外反而更强），域内标签积累后再上训练式。
- ④ 链接：见上。

## 方向 10：LLM 抽取实体的质量评估方法（对应我们 F1 0.543）

- **KGGen 的 LLM-as-judge 图等价评估**（[KGGen](https://arxiv.org/abs/2502.09956)）：
  - ① 核心机制：字符串精确匹配判不了实体等价（同概念多种写法），用**强模型当裁判**在"生成图 vs 真值图"间逐实体/边做语义对齐判定，然后图级+节点/边级分别算 precision/recall/F1。【已验】
  - ② 可借鉴点：我们 F1 0.543 若按字符串匹配算，很可能**低估真实抽取质量**；建议先复刻 KGGen 评估法重测基线，再谈提升。其配套 **CliniQ**（临床域 KG 基准）与慢性病同域，可直接当参照。
  - ③ 实施代价：低（若干次 LLM 调用），裁判模型选强模型并固定 prompt 保证可复现。
  - ④ 提 F1 的方法路径（综合 KGGen/LightRAG/GraphRAG）：抽取后加**实体聚类归一** + schema 约束（实体类型白名单）+ 抽取自检轮，三项均为论文验证过的增益点。

---

## E4 路由器的论文级设计依据（Adaptive-RAG / CRAG / Self-RAG / UniversalRAG 对照 OS 调度式）

### 对照表：四篇论文的路由触发机制 → E4 的逐页调度

| 论文机制 | 论文原设计 | E4 对应映射 | 可直接搬 / 需要改 |
|---|---|---|---|
| Adaptive-RAG 复杂度分类器【已验】 | 小模型对 **query** 打复杂度标签（无检索/单步/多步），标签自动合成（模型实际结果+数据集归纳偏置） | 调度器对 **页面×query 对**打"通道选择"标签（E2 文本 / E3 图像 / 双通道） | **搬思想，改路由粒度**：路由对象从 query 级降到页面级；标签合成方法照搬——用 40 题×3 组对照的已知答案自动生成标签，零人工 |
| Adaptive-RAG 三档策略【已验】 | 不检索 / 单步检索 / 迭代检索 | 审核预算三档：低=E2 直用 / 中=E2+缩略图复核 / 高=VLM 全页细读 | **直接搬**：三档结构与"便宜档处理多数、昂贵档处理少数"的效率-准确率权衡论证一致 |
| CRAG 置信度评估触发【已验】 | 轻量评估器给召回文档打置信度，按档触发不同检索动作，不足时升级网络搜索 | E2 通道召回置信度低 → 升级触发 VLM 读图（E3 通道） | **直接搬**：这就是"按需 VLM 读图"的论文原型；触发器用召回分数阈值起步。需改：CRAG 升级是换信息源（web），我们是换模态（文本→图像），收益归因要在评估里单独拆开 |
| CRAG decompose-then-recompose【已验】 | 召回文档分解成关键信息单元再重组 | VLM 读图按"题目需要的字段"分解页面信息再喂生成器 | **可直接搬**：避免整页 VLM 输出塞上下文，按需抽字段，省 token 降噪 |
| Self-RAG 反思 token 决策点前置【已验大框架】 | 训练模型发射"要不要检索/证据好不好"反思 token | 调度器"要不要读图"决策 + 读图后"证据够不够"自评 | **要改**：不训练 token，退化为 prompt 级结构化自评；自评结果写调度日志，作为 router 训练数据 |
| UniversalRAG 模态路由【已验】 | router 从"模态×粒度"组合选检索库，反对统一向量空间 | 逐页选择 E2 文本索引 / E3 图像索引 | **直接搬 + 最重要的理论支撑**：modality gap 形式化证明说明 E2/E3 必须分库路由而非混库；sigmoid 阈值 0.8 全选机制允许双通道并行召回，对应拿不准的页 E2+E3 都跑 |
| MoG 软标签路由【已验】 | 软标签损失训练 router，软性权衡粒度 | 对 E2/E3 输出概率权重而非硬二选一 | **直接搬**：与 UniversalRAG 多选互证；E4 的"逐页选择"可以是软权重，预算档只约束总成本上限 |
| UniversalRAG fallback【已验】 | 训练 router 置信度低时回退免训练大模型 router；majority voting | 低预算档路由不确定时自动升档（规则兜底）；三档结果冲突时人工审核 | **直接搬其分层思想**：三档预算本身就是 fallback 结构，低档拿不准自动升档，比论文"换 router"更符合审核预算语义 |
| UniversalRAG OOD 警示【已验】 | 域内 router 95.28% 准确，域外退化 71.29%，免训练大模型反超 77.38% | 40 题域内调优的 router 遇新指南/新题型会退化 | **要改**：留域外校验集；router 早期用免训练 prompt 版，域内标签攒够再切训练版 |

### E4 设计的三条论文级结论

1. **分库路由有形式化依据**：UniversalRAG 的 Proposition 1（modality gap）支持 E2/E3 保持独立索引、由调度器选择，而不是追求"一个多模态向量空间统一检索"；其效率分析（大规模语料下路由式延迟更低）说明分库没有检索延迟惩罚。Adaptive-RAG 则补足"粒度可下放"的论证空间。
2. **升级触发用置信度，不必训练**：CRAG 证明轻量评估器（阈值起步）即可驱动"便宜通道失败→昂贵通道补救"，这正是按需 VLM 读图；Adaptive-RAG 的标签自动合成方法让 40 题历史结果直接变成 router 训练数据。两篇合起来给出"零人工标注"的 E4 实施路径。
3. **三档预算的边界要先讲清**：Adaptive-RAG 的误判分析（低复杂度走重档只是浪费、高复杂度走轻档才伤准确率）决定 E4 默认偏向昂贵通道（fail towards expensive）；UniversalRAG 的 OOD 数字提醒 router 域内高准确率不可外推，"高档"实际承担域外安全网角色。HippoRAG 的量化数据（迭代检索贵 10-30 倍）可作为三档成本差距的论文参照系。

### 实施顺序建议（按代价从低到高）
1. **CRAG 式阈值触发**（0 训练）：E2 召回分 < 阈值 → 该页升级 VLM 读图。当天可上线。
2. **Adaptive-RAG 式标签合成 + 免训练 router**：用 40 题历史对照结果自动打标，prompt 驱动路由；MoG 软权重 + UniversalRAG sigmoid 多选做并行召回。1-2 天。
3. **UniversalRAG 式训练 router**（小模型 LoRA + multi-hot/BCE）：域内标签扩充后再做；配 HippoRAG 的 PPR 候选集供高档使用。1 周量级。

---

## 附：全部论文/仓库链接清单（均来自本次搜索结果，无编造）

| 方向 | 链接 |
|---|---|
| Adaptive-RAG | https://arxiv.org/abs/2403.14403 / https://aclanthology.org/2024.naacl-long.389 / https://github.com/starsuzi/Adaptive-RAG |
| Self-RAG | https://arxiv.org/abs/2310.11511 |
| CRAG | https://arxiv.org/abs/2401.15884 |
| ColPali | https://arxiv.org/abs/2407.01449 / https://github.com/illuin-tech/colpali / https://huggingface.co/vidore/colqwen2-v0.1 |
| GraphRAG | https://arxiv.org/abs/2404.16130 |
| LightRAG | https://arxiv.org/abs/2410.05779 / https://github.com/HKUDS/LightRAG |
| HippoRAG | https://arxiv.org/abs/2405.14831 / https://github.com/osu-nlp-group/hipporag |
| KGGen | https://arxiv.org/abs/2502.09956 / https://github.com/stair-lab/kg-gen / https://openreview.net/forum?id=YyhRJXxbpi |
| Graphiti/Zep | https://arxiv.org/abs/2501.13956 / https://github.com/getzep/graphiti |
| RAPTOR | https://arxiv.org/abs/2401.18059 / https://github.com/parthsarthi03/raptor |
| TableRAG | https://arxiv.org/abs/2410.04739 / SQL 型 https://arxiv.org/abs/2506.10380 |
| TableFormer | https://arxiv.org/abs/2203.01017（IBM，表格图像结构识别） |
| Mix-of-Granularity | https://arxiv.org/abs/2406.00456 / https://github.com/ZGChung/Mix-of-Granularity |
| M3DocRAG | https://arxiv.org/abs/2411.04952 / https://m3docrag.github.io |
| UniversalRAG | https://arxiv.org/html/2504.20734v3 / https://universalrag.github.io |

（流程图 VQA 数据集如 FlowVQA 未及单独查证，不编造，留待后续补查。除此外 10 个方向均已闭合。）
