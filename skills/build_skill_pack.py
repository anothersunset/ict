# -*- coding: utf-8 -*-
"""
Skill 包生成器（任务书 7.2 五个领域 Skill + 7.6 五个通用模板）
运行： python build_skill_pack.py
输出： skills/medical/<skill>/（SKILL.md + input_schema.json）与 skills/generic/<skill>/
设计：每个 Skill 包 = SKILL.md（用途/触发/步骤/限制/示例/超时重试/版本）+ input_schema.json。
      领域 Skill 绑定本工程工具；通用模板不写死医疗术语，通过 domain_profile.yaml 注入领域配置。
"""
import os
import json
from pathlib import Path

PROJECT_ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[1])
SKILLS = {
    # ============ 领域 Skill（医疗·高血压首期）============
    'medical': [
        {
            'name': 'bp_record_review',
            'display': '血压记录整理（领域）',
            'purpose': '对用户提供的血压/体重等测量记录做数据整理：字段解析、单位与日期校验、缺失与异常标记、描述性统计（均值/最高/最低/变异）。只做数据整理与统计，不做诊断。',
            'triggers': ['用户提供血压记录/CSV/粘贴表格并请求整理', '用户问"我的血压记录怎么样/帮我看看趋势"'],
            'steps': [
                '1. 解析输入：识别列（日期/时间/收缩压/舒张压/心率/备注），容忍常见表头别名（高压/低压）',
                '2. 校验：单位（mmHg/kPa 误用）、日期格式、缺失值、生理范围外异常值（如收缩压 30 或 300 标记 suspicious 而非删除）',
                '3. 统计：按全周期与最近 7 天分别输出均值/最高/最低/测量次数/达标率（目标值由用户或指南提供，不自行判定）',
                '4. 输出：结构化摘要 + 数据质量清单 + 需专业人员关注的信号列表（不带诊断结论）',
            ],
            'tools': ['无外部工具（纯数据整理）；如需对照监测规范可串联 guideline_evidence_search'],
            'limits': '不做诊断；不判定"是否高血压"；目标值引用指南原文并标注来源；异常值只标记不修改',
            'example_in': '这是我近两周的血压记录：周一 145/92，周二 138/88，……帮我整理一下',
            'example_out': '共 14 次测量；收缩压均值 141 mmHg（最高 152/最低 132）；舒张压均值 89 mmHg；2 次记录缺心率；周五 152/98 建议复测确认（suspicious）；依据 WS/T 872-2025 第 5 章家庭血压监测要求，建议早晚各测 2-3 次……',
            'timeout_retry': '无外呼；单次执行',
        },
        {
            'name': 'health_graph_retrieval',
            'display': '健康图谱检索（领域）',
            'purpose': '把自然语言主题映射为知识图谱白名单查询（经 MCP search_graph），返回管理行为、指标、建议、人群的结构化关系与证据指针。',
            'triggers': ['问题涉及概念/人群/管理行为之间的关系', '"随访要查哪些指标""某建议适用于谁"类问题'],
            'steps': [
                '1. 提取主题关键词（优先 2-4 字短词，可多个，空格分隔）',
                '2. 调 MCP search_graph（T1 主题搜索；多跳用 T2，证据链用 T3）',
                '3. 结果为空时换短关键词补检索（≤2 轮），仍空则如实标注"图谱无相关内容（graph_version=gv0-dev）"',
                '4. 输出：关系路径 + 每条关系带 graph_version 与证据指针',
            ],
            'tools': ['MCP: search_graph', 'MCP: get_graph_schema（了解可用标签）'],
            'limits': '只访问白名单查询模板；不返回未审核候选；RELATED_TO 泛关系不入图谱',
            'example_in': '基层高血压随访准备要核对哪些管理事项？分别涉及哪些指标？',
            'example_out': 'search_graph(topic="随访 指标") → 随访评估 -INVOLVES_INDICATOR→ 收缩压/舒张压/心率/体重/BMI/腰围（graph_version=gv0-dev，证据：WS/T 872 表1，P4）',
            'timeout_retry': 'MCP 超时 15s；失败重试 1 次；仍失败降级为 RAG 并说明',
        },
        {
            'name': 'guideline_evidence_search',
            'display': '指南原文检索（领域）',
            'purpose': '对"具体要求/数值/频次/禁忌"类问题检索知识库指南原文（knowledge_base_search），返回逐字片段+文档+章节/页码定位。',
            'triggers': ['涉及具体数值（目标值/阈值）、操作方法、频次、禁忌', '需要引用原文支持结论'],
            'steps': [
                '1. 构造检索 query（含关键词组合，如"家庭血压监测 频次 早晚"）',
                '2. 调 knowledge_base_search（index_names=["高血压健康管理"]）',
                '3. 无结果换同义表述补检索（≤2 轮）；仍无结果如实报告证据缺口',
                '4. 输出：原文片段逐字引用 + 文档名 + 章节/页码 + chunk 定位',
            ],
            'tools': ['knowledge_base_search'],
            'limits': '禁止编造来源/页码/章节；引用必须逐字；标准指向的上位指南缺失时明确说明',
            'example_in': '家庭血压每天测几次？什么时间测？',
            'example_out': '依据 WS/T 872-2025 第 5 章："每天早晚各测量 2-3 次，早上起床排尿后、服药前、吃早饭前；晚上临睡前"（P3，chunk P003-C011）',
            'timeout_retry': '检索超时 20s；补检索 ≤2 轮',
        },
        {
            'name': 'evidence_consistency_check',
            'display': '证据一致性核验（领域）',
            'purpose': '对图谱结果与 RAG 原文进行交叉核验：语义一致？版本/适用对象是否一致？冲突时并列呈现不合并。',
            'triggers': ['双通道结果都需要引用时', '用户质疑两个来源说法不一致'],
            'steps': [
                '1. 对齐实体：图谱节点名 ↔ 原文条款主题',
                '2. 语义比对：关系方向/适用条件/数值是否一致',
                '3. 输出：一致（合并引用）/ 冲突（并列双方原文+版本+适用对象，标记待复核）/ 无法判定（转人工）',
            ],
            'tools': ['MCP: get_evidence_refs', 'knowledge_base_search'],
            'limits': '不得静默合并冲突；冲突必须显式呈现；无法判定时建议专业审核',
            'example_in': '两个文件对盐摄入的说法不一样？',
            'example_out': '并列展示：SRC-001（WS/T 872）"减少钠盐摄入…" vs SRC-002（营养指导原则 2024）"每日钠摄入量≤2000mg"——口径不同（定性 vs 定量），均引用原文，不合并结论',
            'timeout_retry': '无独立超时；依赖上游检索结果',
        },
        {
            'name': 'health_plan_draft',
            'display': '管理计划草案（领域）',
            'purpose': '综合用户目标、已整理记录、图谱关系与指南原文，生成"非药物"健康教育/行为管理计划草案，逐条带依据与注意事项。',
            'triggers': ['"帮我做一份管理计划/下周计划/随访准备清单"'],
            'steps': [
                '1. 确认目标与约束（用户已确认的信息；缺信息先追问）',
                '2. 串联调用：bp_record_review（如有记录）→ health_graph_retrieval + guideline_evidence_search → evidence_consistency_check',
                '3. 生成草案：分日任务/行为要点，每条标注依据来源',
                '4. 强制附带：运动禁忌/特殊人群提示（引用原文）；"草案需专业人员确认"声明',
            ],
            'tools': ['串联前四个 Skill 的能力；无独立新工具'],
            'limits': '只生成非药物行为管理草案；不含药物方案；运动禁忌/并发症必须提示专业确认',
            'example_in': '帮我做一份下周的健康管理计划',
            'example_out': '周一至周日：每日早晚血压监测（依据 WS/T 872 第5章）+ 每日步行 30 分钟（依据营养指导原则 2024 运动建议，运动前血压>180/110 禁忌，见其 P5）……草案供参考，执行前请与随访医生确认',
            'timeout_retry': '整链超时 120s；上游失败则降级输出"仅基于已获取证据"的简化草案',
        },
    ],
    # ============ 通用模板（跨领域复用，domain_profile 注入）============
    'generic': [
        {
            'name': 'generic_asset_ingestion',
            'display': '通用·资产接入登记',
            'purpose': '把文件/表格/图片类原始资料登记为带唯一 asset_id 的资产卡片：来源元数据、哈希去重、父子资产关系、解析状态。',
            'domain_config': 'domain_profile.yaml 的 allowed_file_types、metadata_schema、asset_id 规则',
            'steps': '登记来源 → 哈希去重 → 解析（文本/表格/图）→ 生成 asset_id 与资产卡片 → 挂父子关系',
            'medical_instance': '高血压指南 PDF/指标表/流程图 → HTN-STD-2025-DOC-0001-P004-T01 等',
            'migration': '替换允许文件类型、元数据 schema、asset_id 前缀规则即可迁移到政务/制造',
        },
        {
            'name': 'generic_ontology_candidate_builder',
            'display': '通用·本体候选构建',
            'purpose': '从资产集合按领域 schema 抽取实体/关系/属性候选，带逐字引文+定位+置信度；术语归一用领域种子词表。',
            'domain_config': 'domain_profile.yaml 的 ontology_schema、term_seed、safety_rules、类判定要点',
            'steps': '解析 chunk 化 → schema 约束提示词抽取 → 术语归一 → 规则校验（引文/domain-range/安全）→ 审核队列',
            'medical_instance': 'HealthIndicator/ManagementAction/Recommendation/OrgRequirement 候选 + QUOTE-VERIFIABLE 校验',
            'migration': '换 ontology schema、词表、安全红线即迁移；流程与校验器骨架不变',
        },
        {
            'name': 'generic_graph_multihop_retrieval',
            'display': '通用·图谱多跳检索',
            'purpose': '白名单查询模板上的多跳关系检索：主题/实体/关系类型/最大跳数 → 路径+节点+来源指针；关键词 N-gram 宽匹配兜底。',
            'domain_config': 'domain_profile.yaml 的 query_templates（Cypher 白名单）、relation_whitelist',
            'steps': '关键词提取 → 模板选择 → 参数化查询 → 空结果 N-gram 补偿 → 结构化返回带 graph_version',
            'medical_instance': '随访任务—管理行为—指标—规范—证据路径（T1-T5）',
            'migration': '换查询模板与关系白名单即可；MCP 安全架构（参数绑定/只读）原样复用',
        },
        {
            'name': 'generic_evidence_trace',
            'display': '通用·证据溯源',
            'purpose': '把候选结论绑定到"图谱路径+原文片段+文档位置+版本"的证据包（evidence bundle），支撑决策链溯源与冲突并列呈现。',
            'domain_config': 'domain_profile.yaml 的来源等级、引用格式、冲突策略',
            'steps': '结论分解 → 图谱路径取证 → 原文 chunk 取证 → 组装 evidence bundle → 冲突检测并列呈现',
            'medical_instance': '结论→WS/T 872 表1 原文→P4 chunk；两来源冲突并列',
            'migration': '换引用格式与冲突策略；溯源结构（结论→路径→片段→文档→版本）不变',
        },
        {
            'name': 'generic_workflow_eval_feedback',
            'display': '通用·工作流评估反馈',
            'purpose': '收集任务轨迹/用户反馈/失败案例，分类为知识缺口/Skill 失败/引用错误/术语冲突，产出改进候选进入受控演化流程。',
            'domain_config': 'domain_profile.yaml 的业务 KPI、验收规则、审核角色',
            'steps': '轨迹采集 → 问题分类 → 改进候选生成 → 离线回归 → 人工审批 → 版本发布/回滚',
            'medical_instance': '知识缺口（缺国家基层指南）→ 补语料候选；DBG-05 查询 0 条 → 模板修复',
            'migration': '换 KPI 与审核角色；演化闭环（候选→回归→审批→版本）不变',
        },
    ],
}

def md_for_skill(s, is_domain):
    lines = [f"# Skill: {s['name']}（{s['display']}）", ""]
    lines += [f"**version**: 1.0.0", f"**领域**: {'医疗·高血压（首期示范）' if is_domain else '通用模板（domain_profile 注入）'}", ""]
    lines += [f"## 用途", s['purpose'], ""]
    lines += ["## 触发条件"] + [f"- {t}" for t in s.get('triggers', [s.get('domain_config', '')])] + [""]
    if is_domain:
        lines += ["## 执行步骤"] + [f"{st}" for st in s['steps']] + [""]
        lines += [f"## 工具依赖", f"{s['tools']}", ""]
        lines += [f"## 限制", s['limits'], ""]
        lines += [f"## 示例", f"- 输入：{s['example_in']}", f"- 输出：{s['example_out']}", ""]
        lines += [f"## 超时与重试", s['timeout_retry'], ""]
    else:
        lines += [f"## 执行步骤（通用骨架）", s['steps'], ""]
        lines += [f"## 领域配置注入点", s['domain_config'], ""]
        lines += [f"## 医疗首期实例", s['medical_instance'], ""]
        lines += [f"## 迁移方式", s['migration'], ""]
    lines += ["## 变更记录", "- 1.0.0（2026-11-14）：首版，随主 Agent V1 发布", ""]
    lines += ["## 输入输出", "见同目录 input_schema.json"]
    return '\n'.join(lines)

def main():
    n = 0
    for group, skills in SKILLS.items():
        for s in skills:
            d = PROJECT_ROOT / 'skills' / group / s['name']
            d.mkdir(parents=True, exist_ok=True)
            (d / 'SKILL.md').write_text(md_for_skill(s, group == 'medical'), encoding='utf-8')
            schema = {
                'skill': s['name'],
                'version': '1.0.0',
                'input': {'type': 'object', 'properties': {
                    'user_query': {'type': 'string', 'description': '用户任务描述'},
                    'context': {'type': 'object', 'description': '会话上下文（已提供记录/已确认约束）'},
                }, 'required': ['user_query']},
                'output': {'type': 'object', 'properties': {
                    'result': {'type': 'object', 'description': '结构化结果'},
                    'citations': {'type': 'array', 'items': {'type': 'object',
                        'properties': {'source_id': {}, 'location': {}, 'quote': {}}}},
                    'warnings': {'type': 'array', 'items': {'type': 'string'}},
                }, 'required': ['result']},
            }
            (d / 'input_schema.json').write_text(json.dumps(schema, ensure_ascii=False, indent=2), encoding='utf-8')
            n += 1
    # 顶层索引
    idx = ['# Skill 仓库索引', '',
           '| 包 | 类型 | 用途 |', '| --- | --- | --- |']
    for group, skills in SKILLS.items():
        for s in skills:
            idx.append(f"| [{s['name']}]({group}/{s['name']}/SKILL.md) | {'领域·医疗' if group=='medical' else '通用模板'} | {s['display']} |")
    idx += ['', '迁移说明：通用模板通过 domain_profile.yaml 注入领域 schema/词表/安全规则；',
            '医疗领域 Skill 不直接复用，迁移时通过新领域适配器实现（任务书 7.6）。']
    (PROJECT_ROOT / 'skills' / 'README.md').write_text('\n'.join(idx), encoding='utf-8')
    print(f'生成 {n} 个 Skill 包 + README')

if __name__ == '__main__':
    main()
