# -*- coding: utf-8 -*-
"""
高血压健康管理图谱 MCP 服务（W4，任务书 7.3 / MCP-01~03）
运行： python server.py           （stdio 传输；Nexent 外部 MCP 配置 command 指向本脚本）
安全设计（Mimosa/任务书双要求）：
  - 只暴露白名单查询模板（query_template_id → 固定 Cypher），不提供任意 Cypher 执行。
  - 所有值一律参数绑定（$param）， Cypher 文本不含任何 f-string 拼接的用户输入。
  - 标签/关系类型白名单校验后才可进入查询条件（作为参数匹配 properties，不拼标签）。
  - 只读会话（默认只读）；返回统一 JSON，含 graph_version，区分空结果/错误。
"""
import datetime
import json
import os
import re
import sys
from pathlib import Path

from fastmcp import FastMCP
from neo4j import GraphDatabase

# 工程根：容器内用环境变量 HTN_AGENT_ROOT 覆盖（容器化部署），本机默认自动兼容 Windows/WSL
_DEFAULT_ROOT = Path(__file__).resolve().parent.parent
PROJECT_ROOT = Path(os.environ.get('HTN_AGENT_ROOT', str(_DEFAULT_ROOT)))
GRAPH_VERSION = os.environ.get('NEO4J_GRAPH_VERSION', 'gv0-dev')
NEO4J_URI = os.environ.get('NEO4J_URI', 'bolt://localhost:7687')
NEO4J_USER = 'neo4j'


def get_active_graph_version() -> str:
    """动态读取当前活跃图谱版本指针（支持受控演化门禁原子发布与零重启秒级回滚）。"""
    env_gv = os.environ.get('NEO4J_GRAPH_VERSION', '').strip()
    if env_gv:
        return env_gv
    ptr = PROJECT_ROOT / 'graph/neo4j/active_graph_version.json'
    if ptr.exists():
        try:
            gv = (json.loads(ptr.read_text(encoding='utf-8')).get('active_version') or '').strip()
            if gv:
                return gv
        except Exception:
            pass
    return GRAPH_VERSION

# 引入零信任 FGA 策略引擎（兼容脚本直跑与模块导入）
_THIS_DIR = str(Path(__file__).resolve().parent)
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)
import fga_policy  # noqa: E402

def get_password():
    pw = os.environ.get('NEO4J_PASSWORD')
    if not pw:
        env_file = PROJECT_ROOT / 'deployment/.env'
        if env_file.exists():
            for line in env_file.read_text(encoding='utf-8').splitlines():
                if line.startswith('NEO4J_AUTH=neo4j/'):
                    pw = line.split('/', 1)[1]
    return pw or ''

def _read_env(name):
    """环境变量优先，回退本地 deployment/.env（不落盘到仓库）"""
    v = os.environ.get(name)
    if v:
        return v
    env_file = PROJECT_ROOT / 'deployment/.env'
    if env_file.exists():
        for line in env_file.read_text(encoding='utf-8').splitlines():
            if line.startswith(name + '='):
                return line.split('=', 1)[1].strip()
    return None

# 含扫描页的来源映射（parse_scanned_page 工具用；新增来源在此登记）
VLM_SOURCES = {
    'SRC-002': {'title': '高血压营养和运动指导原则（2024年版）',
                'path': 'assets/raw/高血压营养和运动指导原则_2024年版.pdf',
                'n_pages': 14, 'scanned_hint': 'P1/P3-P13 为整页扫描图（食物交换表/运动建议/禁忌证等）'},
    'SRC-004': {'title': '国家基层高血压防治管理指南（2025版）',
                'path': 'assets/raw/国家基层高血压防治管理指南_2025版.pdf',
                'n_pages': 15, 'scanned_hint': '含表格与图页（P2/P8 为流程图）'},
    'SRC-006': {'title': '新民會報 1942.07.20（真实历史扫描件，未见样本）',
                'path': 'assets/raw/真实扫描件_新民会报1942_未见样本.pdf',
                'n_pages': 10, 'scanned_hint': '10 页全部为真实历史报纸扫描，无文本层，分布外测试样本'},
    # 2026-11-19 公平性补齐：评测集 40 页全覆盖（此前仅 3 来源）
    'SRC-007': {'title': '基层医疗卫生机构高血压防治管理标准 WS/T 872（扫描版）',
                'path': 'assets/raw/synthetic_scan/synthetic_scan_WS_T_872_扫描版.pdf',
                'n_pages': 8, 'scanned_hint': '8 页全部为扫描图（P3-P5 术语与测量要求，P7 管理流程框图）'},
    'SRC-008': {'title': '成人高血压食养指南（2023年版）',
                'path': 'assets/raw/成人高血压食养指南_2023年版_卫健委发布.pdf',
                'n_pages': 73, 'scanned_hint': 'P6 五角星食养原则信息图，P19-P33 各地区食谱示例'},
    'SRC-009': {'title': '中国高血压患者教育指南（2014）',
                'path': 'assets/raw/中国高血压患者教育指南_2014_中华医学会.pdf',
                'n_pages': 27, 'scanned_hint': 'P10 含诊断思路流程图'},
    'SRC-010': {'title': '中国高血压防治指南（2024年修订版）',
                'path': 'assets/raw/中国高血压防治指南_2024年修订版.pdf',
                'n_pages': 98, 'scanned_hint': 'P9/P11/P14 流行病学图表与干预策略矩阵，P29/P53/P68 流程图'},
    'SRC-011': {'title': '界首市高血压服药研究（ChinaXiv）',
                'path': 'assets/raw/真实样本_界首市高血压服药研究_ChinaXiv.pdf',
                'n_pages': 8, 'scanned_hint': 'P6 基线特征统计表页'},
}

mcp = FastMCP('htn-graph')

_driver = None

def driver():
    global _driver
    if _driver is None:
        _driver = GraphDatabase.driver(NEO4J_URI, auth=('neo4j', get_password()))
    return _driver

def rows_to_json(records):
    return [dict(r) for r in records]

def wrap(data, template_id, error=None, caller=None, fga_summary=None, graph_version=None):
    payload = {
        'request_schema_version': '1.0',
        'query_template_id': template_id,
        'graph_version': graph_version or get_active_graph_version(),
        'n_results': len(data) if isinstance(data, list) else (1 if data else 0),
        'results': data,
        'error': error,
    }
    if caller is not None:
        payload['caller_identity'] = caller   # B-3 平台注入身份回显（透传证据）
    if fga_summary is not None:
        payload['fga_policy_applied'] = fga_summary  # 方案 B 零信任 FGA 内容过滤回执
    return json.dumps(payload, ensure_ascii=False)


# ------------------------------------------------------------------
# B-3 + 方案 B：零信任身份透传与 FGA 三元组内容过滤（2026-11-20 升级）
# 平台对 inputSchema 中声明的 user_account/user_name/user_groups/tenant_id/tenant_name
# 约定字段自动注入登录者可信身份（模型不可见不可伪造）。工具端职责：
#   1) 角色解析 + 跨租户硬阻断；2) 参数防伪造注入检测；
#   3) 实体类×文档域×ADR-001×PII 细粒度内容级过滤；4) pathlib 防篡改审计落盘。
# ACL 模式由环境变量 HTN_MCP_ACL_MODE 控制：
#   open（兼容旧脚本：无身份放行，有身份则执行 FGA 内容过滤）/
#   fga（推荐零信任：匿名与跨租户拒访 + 全量四维内容级过滤）/
#   strict（无用户组即拒访 + 全量四维内容级过滤）。
# ------------------------------------------------------------------
_ACL_MODE = os.environ.get('HTN_MCP_ACL_MODE', 'open').strip().lower()
_AUDIT_LOG = Path(os.environ.get('HTN_MCP_AUDIT_LOG', str(Path(__file__).resolve().parent / 'audit_log.jsonl')))
_ALLOWED_TENANTS = {
    t.strip() for t in os.environ.get('HTN_ALLOWED_TENANTS', '').split(',') if t.strip()
} or None


def _evaluate_caller(tool_name, user_account='', user_groups=None, tenant_id='',
                     user_name='', tenant_name='', business_inputs=None):
    """解析平台透传可信身份、检测入参伪造企图、执行角色策略解析并落盘防篡改审计日志。"""
    groups = user_groups if isinstance(user_groups, list) else []
    acct = (user_account or user_name or '').strip()
    tid = (tenant_id or tenant_name or '').strip()
    alerts = fga_policy.detect_spoofing_in_inputs(business_inputs or {})
    policy, deny = fga_policy.resolve_role(
        user_account=acct,
        user_groups=groups,
        tenant_id=tid,
        acl_mode=_ACL_MODE,
        allowed_tenants=_ALLOWED_TENANTS,
    )
    caller = {
        'user_account': acct,
        'user_groups': groups,
        'tenant_id': tid,
        'acl_mode': _ACL_MODE,
        'effective_role': policy.role_id if policy else 'DENIED',
        'role_label_zh': policy.label_zh if policy else '拒绝访问',
        'security_alerts': alerts,
    }
    audit_err = fga_policy.append_audit_record(_AUDIT_LOG, {
        'tool': tool_name,
        'user_account': acct,
        'user_groups': groups,
        'tenant_id': tid,
        'acl_mode': _ACL_MODE,
        'effective_role': caller['effective_role'],
        'decision': 'DENY' if deny else 'ALLOW',
        'deny_reason': deny or '',
        'security_alerts': alerts,
    })
    if audit_err:
        caller['audit_error'] = audit_err
    return caller, policy, deny

# ------------------------------------------------------------------
# 白名单查询模板（Cypher 全部参数化；模板由服务端硬编码，Agent 只能选 ID + 传参数）
# ------------------------------------------------------------------
TEMPLATES = {
    # T1 按主题搜管理行为/建议及其 1~2 跳关联（topic 支持空格分词 OR 匹配，任一词命中即返回）
    'T1_search_by_topic': (
        'MATCH (n)-[r]->(m) '
        'WHERE (n:ManagementAction OR n:Recommendation OR n:OrgRequirement) '
        'AND n.graph_version = $gv '
        'AND coalesce(n.review_status, \'\') <> \'rejected_v1\' '
        'AND any(kw IN $keywords WHERE n.name CONTAINS kw) '
        'RETURN n.name AS from_name, labels(n)[0] AS from_cls, type(r) AS rel, '
        '       coalesce(m.name, \'[证据片段] \' + left(m.frag_id, 24)) AS to_name, '
        '       labels(m)[0] AS to_cls, '
        '       r.condition_note AS condition, r.quote AS quote '
        'LIMIT $limit'),
    # T1_patient_safe（方案 B：FGA 谓词下推——患者视角在 Cypher 层直接限定仅查 Recommendation，零扫描 OrgRequirement）
    'T1_patient_safe': (
        'MATCH (n:Recommendation)-[r]->(m) '
        'WHERE n.graph_version = $gv '
        'AND coalesce(n.review_status, \'\') <> \'rejected_v1\' '
        'AND any(kw IN $keywords WHERE n.name CONTAINS kw) '
        'RETURN n.name AS from_name, labels(n)[0] AS from_cls, type(r) AS rel, '
        '       coalesce(m.name, \'[证据片段] \' + left(m.frag_id, 24)) AS to_name, '
        '       labels(m)[0] AS to_cls, '
        '       r.condition_note AS condition, r.quote AS quote '
        'LIMIT $limit'),
    # T2 多跳路径：慢性病主题 → 管理行为 → 指标/证据（随访准备主链路）
    'T2_multihop_from_condition': (
        'MATCH path = (c:ChronicCondition {name: $condition_name})-[:INCLUDES_ACTION*1..2]-(m:ManagementAction) '
        'WHERE c.graph_version = $gv '
        'OPTIONAL MATCH (m)-[:INVOLVES_INDICATOR]->(i:HealthIndicator) '
        'OPTIONAL MATCH (m)-[:SUPPORTED_BY]->(f:EvidenceFragment) '
        'RETURN m.name AS action, i.name AS indicator, f.text AS evidence, '
        '       f.page AS page, f.section_no AS section LIMIT $limit'),
    # T3 建议的证据链（溯源：建议 → 证据片段 → 文档）
    'T3_evidence_of_recommendation': (
        'MATCH (r:Recommendation) WHERE r.name CONTAINS $keyword AND r.graph_version = $gv '
        'AND coalesce(r.review_status, \'\') <> \'rejected_v1\' '
        'OPTIONAL MATCH (r)-[:SUPPORTED_BY|EXTRACTED_FROM]->(f:EvidenceFragment) '
        'OPTIONAL MATCH (f)-[:PART_OF]->(d:GuidelineDocument) '
        'RETURN r.name AS recommendation, r.condition_note AS condition, '
        '       f.text AS evidence, f.page AS page, f.section_no AS section, '
        '       d.doc_id AS document_id, d.title AS document_title LIMIT $limit'),
    # T4 管理行为涉及的指标
    'T4_indicators_of_action': (
        'MATCH (m:ManagementAction)-[:INVOLVES_INDICATOR]->(i:HealthIndicator) '
        'WHERE m.name CONTAINS $keyword AND m.graph_version = $gv '
        'RETURN m.name AS action, i.name AS indicator, i.unit AS unit LIMIT $limit'),
    # T5 建议适用人群
    'T5_applies_to_population': (
        'MATCH (r:Recommendation)-[:APPLIES_TO]->(p:Population) '
        'WHERE r.graph_version = $gv AND ($keyword = "" OR r.name CONTAINS $keyword) '
        'RETURN r.name AS recommendation, p.name AS population, r.condition_note AS condition '
        'LIMIT $limit'),
    # T6 图谱规模概览
    'T6_graph_overview': (
        'MATCH (n) WHERE n.graph_version = $gv '
        'RETURN labels(n)[0] AS label, count(*) AS cnt ORDER BY cnt DESC'),
    # T7 双时序跨指南冲突与版本演进仲裁（方案 C：按权威等级 authority_rank × 生效时间 valid_from 排序）
    'T7_compare_guideline_versions': (
        'MATCH (c:GuidelineClause) WHERE c.graph_version = $gv '
        'AND (any(kw IN $keywords WHERE c.topic_name CONTAINS kw OR c.stance CONTAINS kw OR c.quote CONTAINS kw) '
        '     OR any(kw IN $keywords WHERE any(tk IN c.keywords WHERE tk CONTAINS kw OR kw CONTAINS tk))) '
        'OPTIONAL MATCH (c)-[rel:CONFLICTS_WITH|SUPERSEDES|COMPLEMENTS]->(other:GuidelineClause {graph_version: $gv}) '
        'RETURN c.topic_id AS topic_id, c.topic_name AS topic_name, c.arbitration_rule AS arbitration_rule, '
        '       c.keywords AS topic_keywords, '
        '       c.raw_clause_id AS clause_id, c.source_id AS source_id, c.document_title AS document_title, '
        '       c.page AS page, c.chunk_id AS chunk_id, c.population AS population, c.stance AS stance, '
        '       c.quote AS quote, c.authority_rank AS authority_rank, c.authority_label AS authority_label, '
        '       c.valid_from AS valid_from, c.publish_year AS publish_year, '
        '       type(rel) AS cross_rel, other.raw_clause_id AS target_clause, rel.diff_note AS diff_note '
        'ORDER BY c.topic_id ASC, c.authority_rank ASC, c.valid_from DESC LIMIT $limit'),
}
VALID_TEMPLATE_IDS = set(TEMPLATES.keys())

def run_template(template_id, params):
    """执行白名单模板：Cypher 固定文本 + 全参数绑定。
    T1 两段式：先完整词精确/前缀匹配（正例排序与负例拒绝），空结果才 N-gram 宽匹配兜底。"""
    cypher = TEMPLATES[template_id]
    params = dict(params)
    params.setdefault('gv', get_active_graph_version())
    if template_id == 'T7_compare_guideline_versions':
        topic = (params.get('keyword') or '').strip()
        words = [w for w in topic.replace('，', ' ').replace(',', ' ').replace('、', ' ').split() if len(w) >= 2]
        params['keywords'] = words or ([topic] if topic else ['血压'])
        with driver().session(database='neo4j', default_access_mode='READ') as session:
            return rows_to_json(session.run(cypher, params))
    if template_id in ('T1_search_by_topic', 'T1_patient_safe'):
        topic = (params.get('keyword') or '').strip()
        words = [w for w in topic.replace('，', ' ').replace(',', ' ').split() if len(w) >= 2]
        exact_params = dict(params)
        exact_params['keywords'] = [w for w in words if len(w) >= 2] or [topic]
        with driver().session(database='neo4j', default_access_mode='READ') as session:
            res = session.run(cypher, exact_params)
            rows = rows_to_json(res)
        if rows:
            return rows
        # 第二段：N-gram 子串宽匹配兜底（Agent 传复合词/整句时）；
        # 子串最短 3 字（2 字泛词如"手术"会造成负例假阳性）
        kws = set()
        for w in words:
            for i in range(len(w)):
                for j in range(i + 3, len(w) + 1):
                    kws.add(w[i:j])
        # 完整词本身（≥2 字）保留，供精确段漏网的短词
        kws |= {w for w in words if len(w) >= 2}
        params['keywords'] = sorted(kws) or [topic]
        with driver().session(database='neo4j', default_access_mode='READ') as session:
            res = session.run(cypher, params)
            return rows_to_json(res)
    with driver().session(database='neo4j', default_access_mode='READ') as session:
        res = session.run(cypher, params)
        return rows_to_json(res)

# ------------------------------------------------------------------
# MCP 工具（任务书 7.3 建议最小集合）
# ------------------------------------------------------------------
@mcp.tool
def search_graph(topic: str, max_hops: int = 2, limit: int = 20,
                 query_template_id: str = 'T1_search_by_topic',
                 user_account: str = '', user_groups: list = [], tenant_id: str = '',
                 user_name: str = '', tenant_name: str = '') -> str:
    """按主题关键词搜索图谱节点与关系（白名单模板：T1/T2/T3/T4/T5，仅返回已审核开发版图谱内容）。
    user_account/user_name/user_groups/tenant_id/tenant_name 为平台自动注入的可信身份（模型不可见），
    由零信任 FGA 引擎执行跨租户阻断与角色×实体类×文档域细粒度内容过滤。"""
    caller, policy, deny = _evaluate_caller(
        'search_graph', user_account, user_groups, tenant_id, user_name, tenant_name,
        business_inputs={'topic': topic, 'query_template_id': query_template_id},
    )
    if deny:
        return wrap([], query_template_id, error=deny, caller=caller)
    try:
        if query_template_id not in VALID_TEMPLATE_IDS:
            return wrap([], query_template_id, error=f'unknown template_id, valid: {sorted(VALID_TEMPLATE_IDS)}', caller=caller)
        max_hops = max(1, min(int(max_hops), 3))   # 跳数上限 3（任务书 7.4）
        limit = max(1, min(int(limit), 50))
        # 先查充足原始行，再由 FGA 引擎按角色确定性裁剪；
        # 患者视角使用 FGA 谓词下推（T1_patient_safe），在 Cypher 层直接跳过 OrgRequirement 与内部管理动作
        fetch_limit = min(50, max(limit, 30)) if policy.role_id != 'ADMIN_KNOWLEDGE' else limit
        effective_tpl = query_template_id
        if query_template_id == 'T1_search_by_topic' and policy.role_id == 'PATIENT_PUBLIC':
            effective_tpl = 'T1_patient_safe'
        if effective_tpl == 'T2_multihop_from_condition':
            raw_data = run_template(effective_tpl, {'condition_name': topic, 'limit': fetch_limit})
        else:
            raw_data = run_template(effective_tpl, {'keyword': topic, 'limit': fetch_limit})
        filtered, fga_summary = fga_policy.filter_graph_results(raw_data, policy)
        fga_summary['predicate_pushdown_template'] = effective_tpl
        filtered = filtered[:limit]
        fga_summary['returned_count'] = len(filtered)
        return wrap(filtered, query_template_id, caller=caller, fga_summary=fga_summary)
    except Exception as e:
        return wrap([], query_template_id, error=f'{type(e).__name__}: {str(e)[:200]}', caller=caller)

@mcp.tool
def get_evidence_refs(entity_name: str, limit: int = 10,
                      user_account: str = '', user_groups: list = [], tenant_id: str = '',
                      user_name: str = '', tenant_name: str = '') -> str:
    """把图谱实体映射到原文证据指针（source_id/page/section/quote/document）。
    user_account/user_groups/tenant_id 等为平台自动注入的可信身份（模型不可见），执行零信任 FGA 内容过滤。"""
    caller, policy, deny = _evaluate_caller(
        'get_evidence_refs', user_account, user_groups, tenant_id, user_name, tenant_name,
        business_inputs={'entity_name': entity_name},
    )
    if deny:
        return wrap([], 'get_evidence_refs', error=deny, caller=caller)
    try:
        limit = max(1, min(int(limit), 30))
        cypher = ('MATCH (n {name: $name, graph_version: $gv}) '
                  '-[:SUPPORTED_BY|EXTRACTED_FROM]->(f:EvidenceFragment) '
                  'OPTIONAL MATCH (f)-[:PART_OF]->(d:GuidelineDocument) '
                  'RETURN n.name AS entity, labels(n)[0] AS entity_type, '
                  '       f.source_id AS source_id, f.chunk_id AS chunk_id, '
                  '       f.page AS page, f.section_no AS section, f.text AS quote, '
                  '       d.doc_id AS document_id, d.title AS document_title LIMIT $limit')
        gv = get_active_graph_version()
        with driver().session(database='neo4j', default_access_mode='READ') as session:
            raw_data = rows_to_json(session.run(cypher, {'name': entity_name, 'gv': gv, 'limit': min(30, max(limit, 20))}))
        filtered, fga_summary = fga_policy.filter_graph_results(raw_data, policy)
        filtered = filtered[:limit]
        fga_summary['returned_count'] = len(filtered)
        return wrap(filtered, 'get_evidence_refs', caller=caller, fga_summary=fga_summary, graph_version=gv)
    except Exception as e:
        return wrap([], 'get_evidence_refs', error=f'{type(e).__name__}: {str(e)[:200]}', caller=caller)

@mcp.tool
def validate_graph_query(query_template_id: str, keyword: str = '', limit: int = 20,
                         user_account: str = '', user_groups: list = [], tenant_id: str = '',
                         user_name: str = '', tenant_name: str = '') -> str:
    """校验查询模板与参数是否合法（预检；不执行真正的检索）。
    user_account/user_groups/tenant_id 为平台自动注入的调用者身份（模型不可见），用于审计与 FGA。"""
    caller, policy, deny = _evaluate_caller(
        'validate_graph_query', user_account, user_groups, tenant_id, user_name, tenant_name,
        business_inputs={'query_template_id': query_template_id, 'keyword': keyword},
    )
    if deny:
        return json.dumps({'valid': False, 'matched_count': 0, 'warnings': [],
                           'errors': [deny], 'caller_identity': caller}, ensure_ascii=False)
    valid = query_template_id in VALID_TEMPLATE_IDS
    warnings = []
    if not valid:
        warnings.append(f'template_id 不在白名单：可用 {sorted(VALID_TEMPLATE_IDS)}')
    if keyword and len(keyword) > 50:
        warnings.append('keyword 过长（>50 字符），建议用规范术语')
    try:
        limit = int(limit)
        if not (1 <= limit <= 50):
            warnings.append('limit 超出 [1,50]，将按边界截断')
    except ValueError:
        valid = False
        warnings.append('limit 必须是整数')
    return json.dumps({'valid': valid, 'matched_count': len(VALID_TEMPLATE_IDS),
                       'warnings': warnings, 'errors': [] if valid else ['template_id 非法'],
                       'caller_identity': caller},
                      ensure_ascii=False)

@mcp.tool
def compare_guideline_versions(topic: str, limit: int = 30,
                               user_account: str = '', user_groups: list = [], tenant_id: str = '',
                               user_name: str = '', tenant_name: str = '') -> str:
    """跨指南双时序版本演进与冲突仲裁（T7 白名单模板）：
    针对血压目标/管理年龄/家庭测压/限盐腰围/运动禁忌/危象转诊等主题，返回按权威等级(WS/T国标>基层指南>综合指南)
    与生效时间线(valid_from)排序的多源指南逐字对照表、CONFLICTS_WITH/SUPERSEDES/COMPLEMENTS 边及循证仲裁规则。
    支持平台零信任身份透传与审计。"""
    caller, policy, deny = _evaluate_caller(
        'compare_guideline_versions', user_account, user_groups, tenant_id, user_name, tenant_name,
        business_inputs={'topic': topic},
    )
    if deny:
        return wrap([], 'T7_compare_guideline_versions', error=deny, caller=caller)
    try:
        gv = get_active_graph_version()
        limit = max(1, min(int(limit), 50))
        q_words = [w for w in re.split(r'[\s,，、；;]+', (topic or '').strip()) if len(w) >= 2]
        if not q_words and (topic or '').strip():
            q_words = [(topic or '').strip()]
        rows = run_template('T7_compare_guideline_versions', {'keyword': topic, 'limit': max(limit, 50), 'gv': gv})
        # 按主题聚合为结构化仲裁表，并按查询关键词命中相关度排序（避免多主题命中时按字母序误排）
        by_topic = {}
        for r in rows:
            tid = r.get('topic_id')
            tb = by_topic.setdefault(tid, {
                'topic_id': tid,
                'topic_name': r.get('topic_name'),
                'arbitration_rule': r.get('arbitration_rule'),
                'topic_keywords': r.get('topic_keywords') or [],
                'clauses': {},
                'cross_relations': [],
            })
            cid = r.get('clause_id')
            if cid and cid not in tb['clauses']:
                tb['clauses'][cid] = {
                    'clause_id': cid,
                    'source_id': r.get('source_id'),
                    'document_title': r.get('document_title'),
                    'page': r.get('page'),
                    'chunk_id': r.get('chunk_id'),
                    'population': r.get('population'),
                    'stance': r.get('stance'),
                    'quote': r.get('quote'),
                    'authority_rank': r.get('authority_rank'),
                    'authority_label': r.get('authority_label'),
                    'valid_from': r.get('valid_from'),
                    'publish_year': r.get('publish_year'),
                }
            if r.get('cross_rel') and r.get('target_clause'):
                rel_obj = {
                    'from_clause': cid,
                    'relation': r.get('cross_rel'),
                    'to_clause': r.get('target_clause'),
                    'diff_note': r.get('diff_note'),
                }
                if rel_obj not in tb['cross_relations']:
                    tb['cross_relations'].append(rel_obj)
        scored_topics = []
        for tb in by_topic.values():
            cl_list = sorted(tb['clauses'].values(), key=lambda x: (x.get('authority_rank') or 9, -(x.get('publish_year') or 0)))
            t_name = tb.get('topic_name') or ''
            t_kws = [str(k) for k in (tb.get('topic_keywords') or [])]
            t_body = ' '.join([(c.get('stance') or '') + ' ' + (c.get('quote') or '') for c in cl_list])
            distinct_hits = 0
            weighted_score = 0
            for kw in q_words:
                in_name = kw in t_name
                in_tkw = any((kw in tk or tk in kw) for tk in t_kws)
                in_body = kw in t_body
                if in_name or in_tkw or in_body:
                    distinct_hits += 1
                    weighted_score += (3 if in_name else 0) + (2 if in_tkw else 0) + (1 if in_body else 0)
            scored_topics.append((
                -distinct_hits, -weighted_score, tb['topic_id'],
                {
                    'topic_id': tb['topic_id'],
                    'topic_name': tb['topic_name'],
                    'n_sources': len(cl_list),
                    'highest_authority_source': f"{cl_list[0]['source_id']} ({cl_list[0]['authority_label']})" if cl_list else '',
                    'has_explicit_conflict': any(x['relation'] == 'CONFLICTS_WITH' for x in tb['cross_relations']),
                    'arbitration_rule': tb['arbitration_rule'],
                    'clauses': cl_list,
                    'cross_relations': tb['cross_relations'],
                },
            ))
        scored_topics.sort(key=lambda x: (x[0], x[1], x[2]))
        topics_out = [item[3] for item in scored_topics[:limit]]
        fga_note = {'effective_role': policy.role_id, 'role_label_zh': policy.label_zh, 'returned_topics': len(topics_out)}
        if policy.append_patient_disclaimer:
            fga_note['patient_safety_notice'] = '以上为跨指南循证口径对照，个体降压目标与转诊判断请遵从主治医师意见。'
        return wrap(topics_out, 'T7_compare_guideline_versions', caller=caller, fga_summary=fga_note, graph_version=gv)
    except Exception as e:
        return wrap([], 'T7_compare_guideline_versions', error=f'{type(e).__name__}: {str(e)[:200]}', caller=caller)

@mcp.tool
def get_graph_schema() -> str:
    """返回当前活跃图谱版本的标签分布、关系类型与白名单模板信息（供 Agent 了解本体结构）"""
    try:
        gv = get_active_graph_version()
        with driver().session(database='neo4j', default_access_mode='READ') as session:
            labels = rows_to_json(session.run(TEMPLATES['T6_graph_overview'], {'gv': gv}))
            rels = rows_to_json(session.run(
                'MATCH ()-[r]->() WHERE r.graph_version = $gv '
                'RETURN type(r) AS rel_type, count(*) AS cnt ORDER BY cnt DESC', {'gv': gv}))
        return json.dumps({'graph_version': gv,
                           'mode': 'bitemporal_governed_evolution' if gv != 'gv0-dev' else 'dev_demo_auto_pass',
                           'node_labels': labels, 'relation_types': rels,
                           'query_templates': sorted(VALID_TEMPLATE_IDS)},
                          ensure_ascii=False)
    except Exception as e:
        return json.dumps({'error': f'{type(e).__name__}: {str(e)[:200]}'}, ensure_ascii=False)

def _build_page_index():
    """离线：为每个扫描页生成轻量摘要（主题+关键词），构成页级目录"""
    import base64
    import fitz
    import requests as rq
    ds_key = _read_env('DEEPSEEK_API_KEY')
    index = {}
    idx_path = PROJECT_ROOT / 'multimodal_ingest/page_index.json'
    index = None
    if idx_path.exists():
        index = json.loads(idx_path.read_text(encoding='utf-8'))
        # 重试占位符页（上次网络/解析失败的）
        retry = [(sid, pno) for sid, v in index.items()
                 for pno, meta in v['pages'].items()
                 if meta.get('topic', '').startswith('第') and meta.get('topic') == f'第{pno}页']
        if not retry:
            return index
        print(f'重试失败页 {len(retry)} 个', flush=True)
    s = rq.Session()
    s.trust_env = False
    if index is None:
        index = {sid: {'title': src['title'], 'pages': {}} for sid, src in VLM_SOURCES.items()}
    retry_set = {(sid, pno) for sid, pno in retry} if index else set()
    for sid, src in VLM_SOURCES.items():
        doc = fitz.open(str(PROJECT_ROOT / src['path']))
        if sid not in index:
            index[sid] = {'title': src['title'], 'pages': {}}
        for pno in range(1, len(doc) + 1):
            if retry_set and (sid, str(pno)) not in retry_set and str(pno) in index[sid]['pages']:
                continue
            pix = doc[pno - 1].get_pixmap(dpi=100)
            img_b64 = base64.b64encode(pix.tobytes('png')).decode('ascii')
            try:
                r = s.post('https://api.deepseek.com/v1/chat/completions',
                           headers={'Authorization': f'Bearer {ds_key}',
                                    'Content-Type': 'application/json'},
                           json={'model': 'deepseek-flash', 'max_tokens': 500, 'effort': 'low',
                                 'messages': [{'role': 'user', 'content': [
                                     {'type': 'image_url',
                                      'image_url': {'url': f'data:image/jpeg;base64,{img_b64}'}},
                                     {'type': 'text',
                                      'text': '用一行 JSON 概括这页：{"topic": "页面主题(15字内)", '
                                              '"keywords": ["关键词1", "关键词2", "关键词3"]}，只输出 JSON'}]}]},
                           timeout=120, allow_redirects=False)
                r.raise_for_status()
                c = r.json()['choices'][0]['message']['content'].strip()
                if c.startswith('```'):
                    c = c.split('```')[1]
                    if c.startswith('json'):
                        c = c[4:]
                meta = json.loads(c.strip())
            except Exception:
                meta = {'topic': f'第{pno}页', 'keywords': []}
            index[sid]['pages'][str(pno)] = meta
            print(f'  [{sid}] P{pno}: {meta.get("topic")}', flush=True)
        doc.close()
    idx_path.write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding='utf-8')
    return index

@mcp.tool
def scan_page_index() -> str:
    """扫描页页级目录：每个扫描页的主题与关键词索引。知识库检索无结果时，先查此目录定位
    内容可能在哪一页，再用 parse_scanned_page(source_id, page) 转写全文。"""
    try:
        idx = _build_page_index()
        return json.dumps({'request_schema_version': '1.0', 'index': idx,
                           'usage': '按 keywords/topic 匹配问题主题 → 得到 source_id+页码 → 调 parse_scanned_page'},
                          ensure_ascii=False)
    except Exception as e:
        return json.dumps({'error': f'{type(e).__name__}: {str(e)[:200]}'}, ensure_ascii=False)

@mcp.tool
def parse_scanned_page(source_id: str, page: int) -> str:
    """按需 VLM 解析扫描页：知识库原文检索无结果且内容可能在扫描页 PDF 中时使用。
    输入来源编号（如 SRC-002）与页码；返回该页逐字转写文本（带缓存，解析过一次直接复用）。
    可用来源：SRC-002（高血压营养和运动指导原则2024，14页含13个扫描页）、SRC-004（基层指南2025）。"""
    try:
        import base64
        import fitz
        import requests as rq

        if source_id not in VLM_SOURCES:
            return json.dumps({'error': f'unknown source_id, valid: {sorted(VLM_SOURCES)}',
                               'request_schema_version': '1.0'}, ensure_ascii=False)
        src = VLM_SOURCES[source_id]
        page = max(1, min(int(page), src['n_pages']))
        cache = PROJECT_ROOT / 'multimodal_ingest/vlm_page_cache' / f'{source_id}_P{page:03d}.json'
        if cache.exists():
            data = json.loads(cache.read_text(encoding='utf-8'))
            return json.dumps({'request_schema_version': '1.0', 'source_id': source_id,
                               'page': page, 'cached': True, 'text': data.get('text', ''),
                               'note': '该页此前已解析，返回缓存转写文本'}, ensure_ascii=False)
        # 视觉模型用智谱 glm-4v-plus（key 从环境/本地env读取）
        ds_key = _read_env('DEEPSEEK_API_KEY')
        if not ds_key:
            return json.dumps({'error': 'DEEPSEEK_API_KEY 未配置', 'request_schema_version': '1.0'},
                              ensure_ascii=False)
        doc = fitz.open(str(PROJECT_ROOT / src['path']))
        # 自适应 DPI + JPEG：整版报纸/大版面页在 150dpi+PNG 下会超 API 图片限制
        # 多轮重试：大版面历史扫描件存在思考失控波动（reasoning 耗尽 token 致正文空），
        # 每轮失败自动降 DPI 重试（最多 3 轮），成功即止
        text = ''
        finish_note = ''
        for attempt, dpi in enumerate((100, 110, 90)):
            pix = doc[page - 1].get_pixmap(dpi=dpi)
            img_b64 = base64.b64encode(pix.tobytes('jpeg')).decode('ascii')
            s = rq.Session()
            s.trust_env = False
            resp = s.post('https://api.deepseek.com/v1/chat/completions',
                          headers={'Authorization': f'Bearer {ds_key}',
                                   'Content-Type': 'application/json; charset=utf-8'},
                          json={'model': 'deepseek-flash', 'max_tokens': 16000, 'effort': 'low',
                                'messages': [{'role': 'user', 'content': [
                                    {'type': 'image_url',
                                     'image_url': {'url': f'data:image/jpeg;base64,{img_b64}'}},
                                    {'type': 'text',
                                     'text': '请完整转写图片中的所有文字内容（标题、正文、表格、图注），'
                                             '按原文结构用中文输出。表格用行名列出。不要添加任何解释。'}]}]},
                          timeout=240, allow_redirects=False)
            resp.raise_for_status()
            choice = resp.json()['choices'][0]
            text = choice['message']['content'] or ''
            finish_note = f"attempt{attempt+1} dpi{dpi} finish={choice.get('finish_reason')}"
            if text.strip():
                break
        doc.close()
        if text.strip():
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps({'text': text, 'cached_at': str(datetime.datetime.now())},
                                        ensure_ascii=False), encoding='utf-8')
            return json.dumps({'request_schema_version': '1.0', 'source_id': source_id,
                               'page': page, 'cached': False, 'text': text,
                               'finish': finish_note,
                               'note': 'VLM 实时转写成功，已缓存'}, ensure_ascii=False)
        return json.dumps({'request_schema_version': '1.0', 'source_id': source_id,
                           'page': page, 'text': '', 'finish': finish_note,
                           'error': 'VLM 转写 3 轮尝试均为空（大版面历史扫描件思考失控），建议降 DPI 或换页重试'},
                          ensure_ascii=False)
    except Exception as e:
        return json.dumps({'error': f'{type(e).__name__}: {str(e)[:200]}',
                           'request_schema_version': '1.0'}, ensure_ascii=False)

@mcp.tool
def search_scanned_image(query: str, top_k: int = 3) -> str:
    """跨模态检索扫描页/流程图页（E3-X 本地 CLIP 轨）：知识库原文检索无结果且内容可能在整页扫描图或
    流程图页面中时，用自然语言描述内容在本工具定位页码，再用 parse_scanned_page 转写全文。
    输入中文内容描述（如"酒精等量交换表"、"难治性高血压治疗路径"）；返回最相关的页码列表（Chinese-CLIP 跨模态检索）。"""
    import requests as rq
    allowed = {'http://127.0.0.1:8322/search'}
    url = 'http://127.0.0.1:8322/search'
    if url not in allowed:
        return json.dumps({'error': 'url not allowed', 'request_schema_version': '1.0'}, ensure_ascii=False)
    try:
        s = rq.Session()
        s.trust_env = False
        r = s.post(url, json={'query': query, 'top_k': max(1, min(int(top_k), 10))}, timeout=30)
        r.raise_for_status()
        data = r.json()
        hits = data.get('results', [])
        doc_src = {'DOC-004': 'SRC-002', 'DOC-002': 'SRC-004',
                   'DOC-003S': 'SRC-007', 'DOC-009': 'SRC-008', 'DOC-010': 'SRC-009',
                   'DOC-001': 'SRC-010', 'DOC-006': 'SRC-011',
                   # 扫描副本映射到原生版细读来源（同页配对，内容等价）
                   'DOC-005S': 'SRC-004', 'DOC-003': 'SRC-007'}
        out = []
        for h in hits:
            d = h.get('doc_id', '')
            out.append({'doc_id': d, 'page': h.get('page_no'), 'score': h.get('score'),
                        'parse_source_id': doc_src.get(d),
                        'hint': (f"可调 parse_scanned_page(source_id='{doc_src[d]}', page={h.get('page_no')}) 转写全文"
                                 if d in doc_src else '该文档暂无扫描转写来源')})
        return json.dumps({'request_schema_version': '1.0', 'query': query,
                           'engine': 'chinese-clip-vit-base-16', 'results': out,
                           'note': 'E3-X 本地 CLIP 跨模态检索，score 为 cosine 相似度'},
                          ensure_ascii=False)
    except Exception as e:
        return json.dumps({'error': f'{type(e).__name__}: {str(e)[:200]}',
                           'request_schema_version': '1.0'}, ensure_ascii=False)


@mcp.tool
def list_scanned_sources() -> str:
    """列出含扫描页的可用来源及其页数（供 Agent 判断何时调用 parse_scanned_page）"""
    try:
        data = [{'source_id': k, 'title': v['title'], 'n_pages': v['n_pages'],
                 'scanned_pages_hint': v.get('scanned_hint', '')} for k, v in VLM_SOURCES.items()]
        return json.dumps({'request_schema_version': '1.0', 'sources': data}, ensure_ascii=False)
    except Exception as e:
        return json.dumps({'error': f'{type(e).__name__}: {str(e)[:200]}'}, ensure_ascii=False)

KB_INDEX_NAME = '27-9b1f891640274c178a66adb66b6c8f13'  # 高血压健康管理知识库（ES 索引）

@mcp.tool
def ingest_text_to_kb(title: str, text: str,
                      user_account: str = '', user_groups: list = [], tenant_id: str = '',
                      user_name: str = '', tenant_name: str = '') -> str:
    """把文本内容（如扫描页 VLM 转写文本、整理结果）直接向量化后存入高血压健康管理知识库
    的 ES 索引，使其可被 RAG 检索（入库回流：解析过一次，永久可检索）。
    title 建议含来源与页码。实现：智谱 embedding-3 向量化（2048 维）+ ES 直写。
    user_account/user_groups/tenant_id 为平台自动注入的调用者身份（模型不可见）。
    写操作 FGA：仅 ADMIN_KNOWLEDGE（G-KNOWLEDGE/G-DEVELOPER/管理员）可入库。"""
    caller, policy, deny = _evaluate_caller(
        'ingest_text_to_kb', user_account, user_groups, tenant_id, user_name, tenant_name,
        business_inputs={'title': title, 'text': text[:200]},
    )
    if not deny and (_ACL_MODE in ('fga', 'strict') or caller['user_groups'] or caller['user_account']):
        deny = fga_policy.check_write_permission(policy, f"{caller['user_account'] or 'anonymous'}:{caller['user_groups']}")
    if deny:
        return json.dumps({'error': deny, 'request_schema_version': '1.0',
                           'caller_identity': caller}, ensure_ascii=False)
    try:
        import requests as rq
        glm_key = _read_env('GLM_API_KEY')
        if not glm_key:
            return json.dumps({'error': 'GLM_API_KEY 未配置（embedding 需要）',
                               'request_schema_version': '1.0'}, ensure_ascii=False)
        if len(text.strip()) < 20:
            return json.dumps({'error': 'text 过短（<20 字符），拒绝入库',
                               'request_schema_version': '1.0'}, ensure_ascii=False)
        s = rq.Session()
        s.trust_env = False
        # 1) embedding-3 向量化（2048 维，与索引 mapping 匹配）
        r = s.post('https://open.bigmodel.cn/api/paas/v4/embeddings',
                   headers={'Authorization': f'Bearer {glm_key}'},
                   json={'model': 'embedding-3', 'input': text}, timeout=60)
        r.raise_for_status()
        vec = r.json()['data'][0]['embedding']
        # 2) ES 直写（容器内 localhost:9200，elastic 凭证来自容器 env）
        es_pw = _read_env('ELASTIC_PASSWORD') or _read_env('ES_PW')
        if not es_pw:
            # data-process 容器 env 有 ES 凭证（es-vars 共享段）
            es_pw = os.environ.get('ELASTIC_PASSWORD', '')
        es = rq.Session()
        es.trust_env = False
        doc_id = f"ingest_{int(datetime.datetime.now().timestamp())}"
        doc = {
            'title': title, 'filename': f'{title}.md',
            'path_or_url': f'ingest/{doc_id}.md', 'source_type': 'minio',
            'content': text, 'process_source': 'MCP-ingest-pipeline',
            'create_time': datetime.datetime.now().strftime('%Y-%m-%dT%H:%M:%S'),
            'embedding_model_name': 'Embedding-3', 'embedding': vec,
            'id': doc_id,
        }
        r2 = es.post(f'http://localhost:9210/{KB_INDEX_NAME}/_doc/{doc_id}?refresh=true',
                     json=doc, auth=('elastic', es_pw), timeout=60)
        r2.raise_for_status()
        return json.dumps({'request_schema_version': '1.0', 'status': 'ingested',
                           'title': title, 'index_name': KB_INDEX_NAME,
                           'doc_id': doc_id, 'chars': len(text),
                           'caller_identity': caller,
                           'note': '已向量化入库，RAG 可检索'}, ensure_ascii=False)
    except Exception as e:
        return json.dumps({'error': f'{type(e).__name__}: {str(e)[:200]}',
                           'request_schema_version': '1.0'}, ensure_ascii=False)

if __name__ == '__main__':
    # HTTP 传输（Nexent"远程 MCP"接入方式）：默认监听 0.0.0.0:8300（可通过 HTN_MCP_PORT 覆盖供测试）
    # Nexent 容器经 http://host.docker.internal:8300/mcp 或 http://htn-mcp:8300/mcp 访问
    _port = int(os.environ.get('HTN_MCP_PORT', '8300'))
    mcp.run(transport='http', host='0.0.0.0', port=_port)
