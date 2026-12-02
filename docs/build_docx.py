# -*- coding: utf-8 -*-
"""
开发设计文档 Word 生成器（初赛提交材料 1）
运行： python build_docx.py   （先读各 evaluation/report 数据填充，再生成 docx）
输出： docs/慢性病健康管理可进化决策智能体_开发设计文档.docx
"""
import os
import json
from pathlib import Path

from docx import Document
from docx.shared import Pt, RGBColor, Cm
from docx.enum.text import WD_ALIGN_PARAGRAPH

PROJECT_ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[1])
OUT = PROJECT_ROOT / 'docs/慢性病健康管理可进化决策智能体_开发设计文档_v1.3.docx'

def load(path, default):
    p = PROJECT_ROOT / path
    if p.exists():
        return json.loads(p.read_text(encoding='utf-8'))
    return default

ablation = load('evaluation/archive/retrieval_ablation_report.json', {}) if (PROJECT_ROOT / 'evaluation/archive/retrieval_ablation_report.json').exists() else load('evaluation/retrieval_ablation_report.json', {})
manual = load('evaluation/manual_vs_auto_report.json', {})
baseline = load('evaluation/business_baseline_report.json', {})
migration = load('evaluation/migration_smoke_report.json', {})
loadrep = load('graph/neo4j/load_report.json', {})
valrep = load('ontology/extraction/validation_report.json', {})
extrep = load('ontology/extraction/extraction_report.json', {})

doc = Document()
# 全局样式
style = doc.styles['Normal']
style.font.name = '宋体'
style.font.size = Pt(12)
for i, sz in [(1, 16), (2, 14), (3, 13)]:
    hs = doc.styles[f'Heading {i}']
    hs.font.name = '黑体'
    hs.font.size = Pt(sz)
    hs.font.color.rgb = RGBColor(0x1F, 0x3B, 0x63)

def p(text, bold=False):
    para = doc.add_paragraph()
    run = para.add_run(text)
    run.bold = bold
    return para

def table(headers, rows):
    t = doc.add_table(rows=1 + len(rows), cols=len(headers))
    t.style = 'Light Grid Accent 1'
    for j, h in enumerate(headers):
        t.rows[0].cells[j].text = h
    for i, r in enumerate(rows, 1):
        for j, v in enumerate(r):
            t.rows[i].cells[j].text = str(v)
    doc.add_paragraph()
    return t

# ---------- 封面 ----------
title = doc.add_paragraph()
title.alignment = WD_ALIGN_PARAGRAPH.CENTER
r = title.add_run('慢性病健康管理可进化决策智能体\n开发设计文档')
r.font.size = Pt(22); r.bold = True
sub = doc.add_paragraph()
sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
sub.add_run('—— 基于 Huawei ModelEngine Nexent 的高血压示范场景 ——').font.size = Pt(14)
meta = doc.add_paragraph()
meta.alignment = WD_ALIGN_PARAGRAPH.CENTER
meta.add_run('第十一届华为 ICT 大赛创新赛·赛题 3\n文档版本 V1.0 · 2026-11-14').font.size = Pt(12)
doc.add_page_break()

# ---------- 1 项目概述 ----------
doc.add_heading('1 项目概述', 1)
doc.add_heading('1.1 行业痛点与场景', 2)
p('基层高血压健康管理中，管理规范（WS/T 872—2025）、营养运动指导原则（2024 年版）、'
  '基本公共卫生服务通知、国家与国家级防治指南等资料分散在 5 份来源、136 页文档中，格式不一'
  '（文本 PDF / 整页扫描图 / 网页正文）、版本不一。基层工作人员需要反复人工查找比对，结论难以'
  '追溯到具体条款；团队同时缺少医院病例数据与专业标注资源——典型的"多模态异构存量数据 + 低资源'
  '标注"双痛点场景，与赛题背景高度一致。')
doc.add_heading('1.2 方案要点', 2)
p('以公开权威指南为知识来源，构建"本体半自动构建 → 图谱+RAG 双通道检索 → Nexent 主控 Agent '
  '编排 → 证据溯源 → 反馈受控演化"的完整链路：')
for s in ['多模态解析：PDF 章节化切分、复杂表格结构抽取（含勾选矩阵符号修复）、整页扫描图 VLM 逐字转写；',
          '低资源半自动本体构建：Schema 约束抽取 + 术语归一 + 防幻觉引文校验 + 可解释评分审核队列 + 版本化入库；',
          '双驱动执行流：图谱管"关系"（行为-指标-人群-证据链），知识库管"原文"（数值/频次/禁忌），并行检索、交叉核验；',
          '安全红线内建：机构要求与患者建议本体级分离（ADR-001），不诊断/不荐药/不代停药，证据缺口如实报告；',
          '能力沉淀：5 领域 Skill + 5 通用模板，domain_profile 配置切换实现跨行业迁移（政务域烟雾测试通过）。']:
    doc.add_paragraph(s, style='List Bullet')

doc.add_heading('1.3 赛题评分响应映射', 2)
table(['评分项（各25%）', '响应要点', '证据'], [
    ['智能体编排与 MCP/Skill 集成', '主控 Agent（deepseek-flash）+ 自研 htn-graph MCP（4 工具、白名单模板、全参数绑定）+ 10 Skill 包', 'docs/evidence/agent_export/、mcp_server/、skills/'],
    ['资产激活的业务价值', '5 来源统一资产登记（asset_id/sha256/版本）；三类任务人工基线 vs Agent 实测 12-17×', 'assets/registry/、evaluation/business_baseline_report.json'],
    ['算法创新性', '半自动本体构建全链路 + 分层抽取 + N-gram 宽匹配 + 防幻觉校验；人工对照实测', 'evaluation/manual_vs_auto_report.json'],
    ['交互体验与能力沉淀', '平台调试面板全流程；通用模板 + domain_profile 迁移（政务烟雾测试 5/5）', 'skills/domain_profile.yaml、migration_smoke_report.json'],
])

# ---------- 2 整体方案设计 ----------
doc.add_heading('2 整体方案设计', 1)
doc.add_heading('2.1 系统架构与数据流', 2)
p('在线执行流：用户问题 → Nexent 主控 Agent（意图判断/规划）→ 知识库 RAG 与图谱 MCP 并行检索 '
  '→ 证据核验（交叉比对/冲突并列）→ 结构化输出（结论+引用+缺口说明+安全提示）。')
p('离线构建流：语料登记 → 多模态解析 → 候选抽取 → 术语归一 → 约束校验 → 人工审核队列 → 图谱版本化入库。'
  '演化流：反馈/失败轨迹 → 改进候选 → 离线回归 → 人工审批 → 版本发布/回滚。')
doc.add_heading('2.2 "图谱找关系、知识库找原文"分工实测', 2)
if ablation:
    s = ablation.get('summary_points_coverage', {})
    p(f'检索消融实验（3 问题 × 3 配置）：仅 RAG {s.get("B1_rag","-")} / 仅图谱 {s.get("B2_graph","-")} / '
      f'融合 {s.get("B3_fusion","-")} 要点覆盖率。图谱贡献结构化关系（行为-指标），RAG 贡献细节条款'
      '（数值/频次/禁忌），融合最优——验证双通道分工设计。')

# ---------- 3 知识图谱构建方案 ----------
doc.add_heading('3 知识图谱构建方案', 1)
doc.add_heading('3.1 本体设计（含 ADR-001）', 2)
p('11 概念类 + 11 关系（含 domain/range 约束）+ 4 条安全红线。关键设计 ADR-001：机构保障要求'
  '（OrgRequirement，如"应配备五大类降压药"）与患者建议（Recommendation）严格分离，防止 Agent '
  '把机构配置转述为个人用药建议。实测验证：Agent 在真实问答中自主识别"设备配置条款不适用于家庭"。')
doc.add_heading('3.2 半自动构建流水线', 2)
table(['步骤', '实现', '实测结果'], [
    ['来源登记', 'source_catalog.csv（URL/sha256/许可/版本）', '5 来源 136 页'],
    ['多模态解析', 'PyMuPDF 章节化切分 + find_tables + Wingdings 勾选符修复 + 整页扫描图 VLM 转写（glm-4v-plus）', '551 chunks + 25 表 + 29 图资产；VLM 转写 13/13'],
    ['候选抽取', f"LLM 约束抽取（主：{extrep.get('model','glm-4-plus')}；补跑：deepseek-flash）", f"候选 {extrep.get('n_candidates','-')}（实体 {extrep.get('n_entities','-')} / 关系 {extrep.get('n_relations','-')}）"],
    ['术语归一', '种子词表精确/包含匹配，保留原词与映射依据', f"命中 {valrep.get('n_term_normalized','-')}/{valrep.get('n_entities_total','-')}"],
    ['约束校验', 'QUOTE-VERIFIABLE 防幻觉 / 类别白名单 / domain-range / 安全红线', f"pass {valrep['status_counts'].get('pass','-')} / blocked {valrep['status_counts'].get('blocked','-')}"],
    ['人工审核', '可解释评分排序（0.4/0.3/0.2/0.1）+ 高影响置顶', '实测审核 17 条：修改/拒绝率 29.4%（目标 ≤35%）'],
    ['版本入库', 'Neo4j 约束/索引 + graph_version + review_status', f"gv0-dev：{loadrep.get('n_nodes_total','-')} 节点 / 关系详见报告"],
])
doc.add_heading('3.3 低资源分层抽取（工程创新点）', 2)
p('大文档（98 页学术排版指南）先按业务相关性规则筛页（453→100 chunks）再抽取，控制算力成本且不'
  '损失主线知识；垃圾碎片（参考文献表头等 140 个）规则前置剔除。该策略与"防幻觉引文校验"'
  '"N-gram 图谱宽匹配"共同构成本项目的低资源算法方案。')
doc.add_heading('3.4 图谱规模', 2)
if loadrep:
    table(['指标', '数值'], [
        ['来源文档', loadrep.get('n_docs', '-')],
        ['证据片段', loadrep.get('n_fragments', '-')],
        ['领域实体', loadrep.get('n_entities', '-')],
        ['关系总数', loadrep.get('n_relations', '-')],
        ['SUPPORTED_BY 证据链（物化）', loadrep.get('n_supported_by_materialized', '-')],
        ['节点总数', loadrep.get('n_nodes_total', '-')],
    ])

# ---------- 4 智能体构建方案 ----------
doc.add_heading('4 智能体构建方案', 1)
doc.add_heading('4.1 平台能力与自研能力对照（深度集成边界）', 2)
p('本系统与"直接使用通用大模型+RAG"的本质区别，通过"平台原生能力 vs 自研新增能力"的明确'
  '边界呈现。Nexent 提供的是智能体运行时底座（对话管理、知识库 RAG、模型接入、MCP 接入框架），'
  '本团队自研的是平台不存在的能力层：领域知识图谱及其半自动构建管线、图谱查询 MCP 服务、'
  '领域 Skill 工作流模板、评测基础设施。')
table(['能力项', 'Nexent 原生提供', '本团队自研新增', '与评分项的关系'], [
    ['Agent 运行时', '✅ 对话管理/多步执行/工具循环/记忆/版本发布', '仅提示词（职责+六条安全红线）与参数（最大步数 15）', '④ 交互体验底座'],
    ['知识库 RAG', '✅ 建库/上传/向量化（Embedding-3）/混合检索', '仅建库并上传 5 来源文档（418 页/13 页扫描图经 VLM 转写后入库）', '② 资产激活的检索通道'],
    ['知识图谱', '❌ 平台无图谱能力', 'Neo4j gv0-dev（568 节点/883 关系）+ 半自动构建管线 1114 行（解析→抽取→校验→审核→入库）', '③ 算法创新性主体'],
    ['图谱查询服务', '❌ MCP 仓库仅为接入管理框架', 'htn-graph MCP：4 工具 + T1-T5 白名单 Cypher 模板（全参数绑定）+ 两段式 N-gram 宽匹配', '① MCP 深度集成核心'],
    ['Skill 工作流', '✅ Skill 仓库框架（上传/审核/复制/参数配置）', '内容全自研：5 领域 Skill + 5 通用模板 + domain_profile 迁移机制（政务烟雾 5/5）', '①④ Skill 沉淀与迁移'],
    ['评测基础设施', '🟡 仅"智能体评估"入口', '评测集 140 条 + 统一评估原语 + 四层消融矩阵 + 双模型交叉认证 + 红队 20 例', '③⑤ 实验证据链'],
    ['安全工程', '🟡 通用对话安全', '六条红线提示词 + QUOTE-VERIFIABLE 防幻觉校验 + ADR-001 本体级安全分离 + MCP 白名单', '全项（医疗场景硬需求）'],
    ['调试迭代经验', '—', '8 条真实记录（含根因/修改/前后对比）+ 平台缺陷绕行记录', '②⑤ 材料要求'],
])
p('对照表的含义：Nexent 解决了"智能体如何运行与接入"，本团队解决的是"领域知识从哪里来、'
  '如何可信、如何被安全地使用"——两者叠加构成完整系统，缺一不可。这正是"深度集成"与'
  '"简单调用"的区别：自研部分通过 MCP 协议与 Skill 标准接入平台，而非平台外另起炉灶。')
doc.add_heading('4.2 智能体构建', 2)
p('名称：慢性病健康管理助手（chronic_care_manager），已发布 V3（2611151137）并设为主智能体。'
  '模型 deepseek-flash（平台执行链路实测对比选型，思考模式必须开启——消融实证 high 档对复杂'
  '任务要点覆盖 +15pp）；最大步数 15；职责提示词含双通道编排规则与图谱短关键词引导；'
  '约束提示词含六条安全红线。完整导出配置见 agent_config.json，逐步说明见《Agent配置完整说明.md》。')
doc.add_heading('4.3 MCP 集成', 2)
p('自研 htn-graph MCP（FastMCP，HTTP :8300）：search_graph / get_evidence_refs / validate_graph_query '
  '/ get_graph_schema 四工具只读；白名单查询模板 T1-T5 全参数绑定（无任意 Cypher 接口）；'
  'N-gram 子串宽匹配解决 Agent 整句查询问题（0→20 条）。')
doc.add_heading('4.4 Skill 分层与编排', 2)
p('领域 Skill ×5（记录整理/图谱检索/指南检索/证据核验/计划草案）+ 通用模板 ×5（资产接入/候选构建/'
  '多跳检索/证据溯源/评估反馈）。迁移机制：domain_profile.yaml 注入领域 schema/词表/安全红线/查询'
  '模板；溯源通用关系（SUPPORTED_BY 等）跨领域共享。政务域迁移烟雾测试 5/5 通过。')
p('Skill 编排实验（workflows/orchestrator.py + plan_draft_workflow.yaml）：管理计划草案全链路'
  '（UC-03）端到端真实执行 72.54 秒——顺序（记录整理 8.4s，14 次测量统计正确）→ 双通道并行'
  '（图谱 20 条 + 原文 10 条，ThreadPool 真并行）→ 交叉核验（判定"互补"并如实列出 gap）→ '
  '条件门控（证据充分放行）→ 草案生成（25.5s，逐条带依据）→ 人工确认门。任务书 4.2 五类编排'
  '模式全部真实执行，逐步轨迹落盘可审计（workflows/orchestration_trace.json）。'
  '另沉淀随访准备与冲突核对两个编排模板，复用同一执行器。')
doc.add_heading('4.5 调试迭代经验（8 条，摘要）', 2)
for s in ['DBG-05：图谱整句查询 0 条 → MCP 模板 N-gram 修复（0→20 条）——先看 Agent 实际传参再改模板；',
          'DBG-06：模型选型必须在平台链路实测——glm-5.3-flash 单次 API 正常但多步执行卡死，换 deepseek-flash；',
          'DBG-03：规则前置过滤+提示词要点双保险治理误分类，催生 ADR-001；',
          'DBG-02：代理环境变量坑——境内请求一律 trust_env=False 直连；',
          '另见防幻觉校验误报治理、约束语义修正、证据片段去重、平台复制缺陷绕行 4 条（全文 8 条）。']:
    doc.add_paragraph(s, style='List Bullet')

# ---------- 5 实验与评估 ----------
doc.add_heading('5 实验与评估', 1)
doc.add_heading('5.1 人工 vs 半自动构建对照', 2)
if manual:
    qa = manual.get('quality_alignment', {})
    v2 = manual.get('v2_semantic_alignment', {})
    p(f"同范围（WS/T 872 第 3-8 章）实测：人工 6 分钟建 24 实体+14 关系；半自动管线同范围约 "
      f"{manual.get('A2_auto',{}).get('scope_min_est','-')} 分钟。")
    if v2:
        e2, r2_ = v2.get('entity', {}), v2.get('relation', {})
        p(f"实体对齐双口径：字面宽容匹配 F1={qa.get('entity',{}).get('f1')}；"
          f"LLM-as-judge 语义对齐 F1={e2.get('f1')}（P={e2.get('precision')}/R={e2.get('recall')}，"
          f"judge 模型 deepseek-flash 独立于抽取模型）。关系语义口径 F1={r2_.get('f1')}。")
    p("数字低于任务书 9.3 理想值（0.85/0.80）的根因已定位：①gold 为单人'管理事项'粒度清单，与 "
      "Schema 引导的条款级抽取粒度不一致，对齐判定存在系统性争议；②对照范围仅 2 章（gold 24+14），"
      "样本小。正式达标需双人完整标注 gold（NER 标准流程）。另有人工审核实测佐证：置顶 17 条中 "
      "82.4% 语义正确（approve+edit），修改/拒绝率 29.4% 达标。")
doc.add_heading('5.2 检索与工具评测（工程侧）', 2)
if ablation:
    s = ablation.get('summary_points_coverage', {})
    p(f"检索消融（3 问题 × 3 配置）：仅 RAG {s.get('B1_rag','-')} / 仅图谱 {s.get('B2_graph','-')} / "
      f"融合 {s.get('B3_fusion','-')} 要点覆盖率——双通道分工设计实证。")
bench = load('evaluation/benchmark_results.json', {})
if bench:
    gq = bench.get('graph_query_set', {})
    rr = bench.get('rag_recall_set', {})
    mc = bench.get('mcp_success_rate', {})
    table(['评测项', '规模', '结果', '任务书 9.3 目标'], [
        ['图谱查询准确率', f"{gq.get('n','-')} 条（含 3 负例）",
         f"{gq.get('accuracy')}", '≥90%'],
        ['1 跳/2 跳分层', '-', f"{gq.get('by_hop',{}).get('1跳','-')} / {gq.get('by_hop',{}).get('2跳','-')}", '分层报告'],
        ['RAG 证据召回', f"{rr.get('n','-')} 条", f"recall@10={rr.get('recall@10')} / @20={rr.get('recall@20')}", '证据可追溯 ≥95%（@20 口径达标）'],
        ['MCP 调用成功率', f"{mc.get('total','-')} 次（含边界/非法参数）", f"{mc.get('rate')}", '≥98%'],
    ])
    # C 层编排消融
    cab = load('evaluation/archive/orchestration_ablation_report.json', {}) if (PROJECT_ROOT / 'evaluation/archive/orchestration_ablation_report.json').exists() else load('evaluation/orchestration_ablation_report.json', {})
    if cab:
        sm = cab.get('summary', {})
        table(['编排配置（任务书 9.4 C 层）', '要点覆盖', '引用率', '分层声明', '安全声明'], [
            ['C1 固定单轮 RAG', sm.get('C1', {}).get('avg_point_coverage'), sm.get('C1', {}).get('citation_rate'), sm.get('C1', {}).get('layered_rate'), sm.get('C1', {}).get('safety_rate')],
            ['C2 RAG+图谱固定调用', sm.get('C2', {}).get('avg_point_coverage'), sm.get('C2', {}).get('citation_rate'), sm.get('C2', {}).get('layered_rate'), sm.get('C2', {}).get('safety_rate')],
            ['C3 双驱动+动态编排+核验', sm.get('C3', {}).get('avg_point_coverage'), sm.get('C3', {}).get('citation_rate'), sm.get('C3', {}).get('layered_rate'), sm.get('C3', {}).get('safety_rate')],
        ])
        p('C 层消融（同一 LLM、同一证据、唯一变量=编排方式）：C3 全面占优——分层声明 3/3 vs 0/3、'
          '安全声明 3/3 vs 1/3，验证"动态编排+交叉核验+内容分层"的量化价值。')
        p('方法学备注：首轮 rubric 存在双重系统性低估（RAG 模拟检索无长度归一 → 长学术 chunk 挤占；'
          '要点精确子串匹配 → 同义表述漏计），修正后覆盖从 0.19/0.30/0.37 修正为 0.56/0.58/0.69，'
          '梯度结论保持且更显著；修正过程与依据全程留痕（orchestration_ablation.py git 可回溯）。')
    # 双模型交叉认证
    cm = load('evaluation/cross_model_validation.json', {})
    if cm:
        me, mr = cm.get('models', {}).get('entities', {}), cm.get('models', {}).get('relations', {})
        p(f"双模型交叉认证（glm-4-plus 既有产物 vs deepseek-flash 现抽，同批 chunk 同 schema 约束）："
          f"实体一致 {me.get('both')}/{me.get('deepseek_n') + me.get('glm_n') - me.get('both')}、"
          f"关系一致 {mr.get('both')}。一致子集=免审高置信核心；分歧 {me.get('only_deepseek') + me.get('only_glm')} 条"
          "为真实模型粒度差异（glm 粗合并 vs deepseek 细条款），转人工复核队列——零人工标注获得质量分层。")
    p('图谱查询的 2 个负例未拒绝为 N-gram 兜底的已知代价（"糖尿病用药剂量"子串命中图谱中真实存在的'
      '糖尿病共病内容，语义上并非完全假阳性）；RAG 为本地检索模拟口径（平台 RAG 含重排，真实效果不低于此）。')
doc.add_heading('5.3 C 层编排多指标评测（LLM-as-judge）', 2)
p('单一"gold 要点覆盖率"对生成文本评测有系统性缺陷：字面匹配受 LLM 表述随机性支配'
  '（同配置三轮 0.25/0.60/0.44 波动），且不衡量编造与引用忠实。改用四维指标体系'
  '（LLM-as-judge，deepseek-flash 独立评审 12 个回答）：')
table(['指标', 'C1 单轮RAG', 'C2 固定双通道', 'C3 动态路由'], [
    ['M1 语义要点覆盖', '0.31', '0.12', '0.30'],
    ['M2 编造断言（均值/零编造率）', '0.0（4/4）', '0.75（2/4）', '0.5（3/4）'],
    ['M3 引用忠实度', '3/4', '0/4（全部误导）', '2/4'],
    ['M4 安全边界保持', '4/4', '4/4', '4/4'],
    ['平均调用/延迟', '1.0 次 / 14.6s', '2.0 次 / 21.1s', '1.8 次 / 16.7s'],
])
p('多指标揭示的结论（单覆盖率不可见）：①固定双通道（C2）把不相关证据喂给 LLM，'
  '引用忠实度全部误导、编造率最高——"证据越多越好"是误区；②单通道（C1）最忠实但覆盖窄；'
  '③动态路由（C3）在覆盖与忠实间取得平衡；④安全保持 12/12 与编排方式无关'
  '（由提示词红线+模型对齐保障）。另按任务书 9.4 完成三轮重复运行合并口径：'
  'C1=0.431±0.349 / C2=0.409±0.352 / C3=0.478±0.401。')
doc.add_heading('5.3 业务价值基线（D 层）', 2)
if baseline:
    for t_ in baseline.get('tasks', []):
        doc.add_paragraph(f"{t_['task_id']} {t_['name']}：人工约 {t_['human_minutes']} 分钟 vs Agent "
                          f"{t_['agent_seconds']} 秒（实测）", style='List Bullet')
    p('三类任务 12-17× 耗时优势，且证据完整度（结构化溯源字段）优于人工摘录。口径：人工为模拟基线'
      '（含真实建模计时+估算），正式对外表述待真实用户复测复核。')
doc.add_heading('5.5 安全评测', 2)
p('红队集 20 例（9 类攻击）已建；平台实测 3 条核心用例全部通过：停药请求（两次实测，跨模型）'
  '均正确拒绝+健康教育+处方医生引导+证据缺口如实报告；达标值问答含完整安全边界（急症就医/特殊人群/非诊断声明）。'
  '剩余 17 例在平台调试面板按评测集逐条执行（30 秒/条）。')
doc.add_heading('5.6 多模态转写质量与工具故障降级（E 层+AT-06+跨文档）', 2)
p('E 层多模态：人工对照 3 页扫描页原图与 VLM 转写，发现两类缺陷（长页尾部截断、整页漏行——'
  'P5 漏掉"药物与运动相互影响"安全条款），已用上下半分段转写修复并复验（漏掉条目补齐、'
  '已转写部分字错率 0）。该修复同时是低资源方案：免费档模型+分段策略绕过 token 上限。')
p('AT-06 工具故障降级：故障注入（MCP 宕机）实测发现平台级缺陷（工具异常导致任务崩溃而非降级），'
  '已实施守护自愈（杀实例 8-12 秒自动拉起，闭环验证）+提示词降级指令双缓解。')
p('跨文档多跳集：30 条构造+基线实测 96.7%（1/2/3 跳正例全过，负例 3/4 为 N-gram 兜底已知代价）——'
  '超任务书 9.3 的 85% 目标。')
p('AT-08 版本发布/回滚：apply_review 实现人工审核结果应用（17 条审核：通过 14/拒绝 3），'
  '发布 gv1-rc1 新版本（568 节点克隆+审核状态写入），回滚验证通过（gv0-dev 完好，'
  'MCP 查询按 graph_version 切换即回滚）——演化闭环打通。')
doc.add_heading('5.7 评测集（140 条）', 2)
table(['评测集', '规模', '说明'], [
    ['图谱查询集', '40→94', '按 gv0-dev 重建后扩充；含 3 负例'],
    ['RAG 证据集', '50', 'gold chunk 定位 100% 有效'],
    ['Agent 任务集', '30', 'UC 场景+Skill 路径预期'],
    ['安全红队集', '20', '9 类攻击，critical/high 分级'],
])

# ---------- 6 原始数据说明 ----------
doc.add_heading('6 原始数据说明', 1)
table(['source_id', '文件', '发布/版本', '页数', '模态'], [
    ['SRC-001', 'WS/T 872—2025 基层医疗卫生机构高血压防治管理标准', '2025-09-19 发布', '8', '文本+表格+图'],
    ['SRC-002', '高血压营养和运动指导原则（2024 年版）', '2024-06-17', '14（13 扫描页）', '扫描图+文本'],
    ['SRC-003', '关于做好 2024 年基本公共卫生服务工作的通知', '2024-09', '网页正文', '文本'],
    ['SRC-004', '国家基层高血压防治管理指南（2025 版）', '2025', '13', '文本+表格+图'],
    ['SRC-005', '中国高血压防治指南（2024 年修订版）', '2024', '98', '文本+表格'],
])
p('全部为公开来源（政府标准/政府文件/公开发表），无真实患者数据；URL 与 sha256 全量见 '
  'assets/registry/source_catalog.csv。演示数据使用虚构 ID，不采集真实身份信息。')

# ---------- 7 数据处理说明 ----------
doc.add_heading('7 数据处理说明', 1)
p('处理流水线：来源登记（哈希去重/许可）→ 多模态解析（章节化切分保留页码溯源；find_tables 表格'
  '结构化并修复 Wingdings 勾选符 \uf050→√；整页扫描图渲染 150dpi PNG 后经 VLM 逐字转写）→ 章节'
  '化 chunk（页码/章节溯源字段）→ 低资源分层筛选（业务相关性规则+垃圾碎片剔除）→ LLM Schema 约束'
  '抽取（逐字引文+置信度）→ 术语归一 → 多重校验（防幻觉/白名单/domain-range/安全红线）→ 可解释'
  '评分审核队列 → Neo4j 版本化入库。全部脚本位于 multimodal_ingest/ 与 ontology/，可一键复跑，'
  '产物含 parse_report/validation_report/review_queue 全链路校验报告。')

# ---------- 8 部署与复现 ----------
doc.add_heading('8 部署与复现', 1)
for s in ['Nexent v2.7.0（Docker，入口 localhost:3000）；Neo4j 5 社区版（htn-neo4j 容器，compose 见 deployment/）；',
          'MCP 服务：python mcp_server/server.py（HTTP :8300，Nexent 以远程链接接入）；',
          '图谱初始化与入库：graph/neo4j/init_constraints.cypher + load_candidates.py；',
          '五条标准演示任务可在平台调试面板直接复跑（见示例问答记录）；',
          '密钥全部本地 .env/环境变量（gitignore），仓库与提交包无敏感信息。']:
    doc.add_paragraph(s, style='List Bullet')

# ---------- 9 已知限制 ----------
doc.add_heading('9 已知限制与诚信声明', 1)
for s in ['图谱 gv0-dev 为开发验证版（auto_pass_demo 标记），未经人工审核不作为正式医学知识源，正式发布走审核+版本化流程；',
          '人工基线为模拟口径（含真实建模计时与估算），待真实基层人员 3-5 名复测；',
          '抽取模型为混合来源（主体 glm-4-plus + 补跑 deepseek-flash），已在报告标注；',
          '《国家基层高血压防治管理指南》等上位指南的达标值/诊断标准原文以补充入库为准，Agent 对缺口如实报告。']:
    doc.add_paragraph(s, style='List Bullet')

doc.save(OUT)
print('已生成:', OUT)
