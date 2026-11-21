# -*- coding: utf-8 -*-
"""
mcp_server.template_compiler — 纯标准库 + DomainPack 的白名单 Cypher 模板与来源注册表编译器。

无 fastmcp / neo4j 强依赖，宿主机与容器均可独立做单元测试与静态安全校验：
  - 所有实体标签与关系类型经 DomainPack 白名单 + 安全标识符正则双重断言；
  - 所有业务入参严格使用 $param 绑定，零 Cypher 注入面。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any, Dict

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from core.domain_pack import DomainPack  # noqa: E402

_SAFE_CYPHER_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _assert_safe_label(label: str, allowed: set) -> str:
    if label not in allowed or not _SAFE_CYPHER_IDENT.match(label):
        raise ValueError(f"Unsafe or undeclared Cypher label: {label!r}")
    return label


def _assert_safe_rel(rel: str, allowed: set) -> str:
    if rel not in allowed or not _SAFE_CYPHER_IDENT.match(rel):
        raise ValueError(f"Unsafe or undeclared Cypher relation: {rel!r}")
    return rel


def build_vlm_sources_from_pack(pack: DomainPack) -> Dict[str, Dict[str, Any]]:
    """从 DomainPack.manifest.sources 动态构建扫描页来源映射（替代硬编码）。"""
    out: Dict[str, Dict[str, Any]] = {}
    for sid, meta in (pack.manifest.get("sources") or {}).items():
        if isinstance(meta, dict) and meta.get("path") and meta.get("n_pages"):
            out[sid] = {
                "title": str(meta.get("title") or sid),
                "path": str(meta["path"]),
                "n_pages": int(meta["n_pages"]),
                "scanned_hint": str(meta.get("scanned_hint") or ""),
            }
    return out


def compile_domain_templates(pack: DomainPack) -> Dict[str, str]:
    """基于 DomainPack 合法 Schema 白名单编译安全 Cypher 查询模板（T1~T7 + T1_patient_safe）。"""
    cfg = pack.manifest.get("graph_template_config") or {}
    allowed_lbl = pack.allowed_node_labels
    allowed_rel = pack.allowed_rel_types

    topic_classes = [
        _assert_safe_label(c, allowed_lbl)
        for c in (cfg.get("topic_search_classes") or list(pack.core_classes)[:3])
    ]
    safe_classes = [
        _assert_safe_label(c, allowed_lbl)
        for c in (cfg.get("safe_public_classes") or topic_classes[:1])
    ]
    root_cls = _assert_safe_label(cfg.get("root_entity_class") or topic_classes[0], allowed_lbl)
    act_cls = _assert_safe_label(cfg.get("action_class") or topic_classes[0], allowed_lbl)
    act_rel = _assert_safe_rel(cfg.get("action_rel") or next(iter(pack.core_relations)), allowed_rel)
    ind_cls = _assert_safe_label(cfg.get("indicator_class") or topic_classes[-1], allowed_lbl)
    ind_rel = _assert_safe_rel(cfg.get("indicator_rel") or act_rel, allowed_rel)
    ev_cls = _assert_safe_label(cfg.get("evidence_target_class") or safe_classes[0], allowed_lbl)
    pop_cls = _assert_safe_label(cfg.get("population_class") or topic_classes[-1], allowed_lbl)
    pop_rel = _assert_safe_rel(cfg.get("population_rel") or act_rel, allowed_rel)

    topic_pred = " OR ".join(f"n:{c}" for c in topic_classes)
    safe_pred = " OR ".join(f"n:{c}" for c in safe_classes)

    return {
        "T1_search_by_topic": (
            f"MATCH (n)-[r]->(m) "
            f"WHERE ({topic_pred}) "
            "AND n.graph_version = $gv "
            "AND coalesce(n.review_status, '') <> 'rejected_v1' "
            "AND any(kw IN $keywords WHERE n.name CONTAINS kw) "
            "RETURN n.name AS from_name, labels(n)[0] AS from_cls, type(r) AS rel, "
            "       coalesce(m.name, '[证据片段] ' + left(m.frag_id, 24)) AS to_name, "
            "       labels(m)[0] AS to_cls, "
            "       r.condition_note AS condition, r.quote AS quote "
            "LIMIT $limit"
        ),
        "T1_patient_safe": (
            f"MATCH (n)-[r]->(m) "
            f"WHERE ({safe_pred}) "
            "AND n.graph_version = $gv "
            "AND coalesce(n.review_status, '') <> 'rejected_v1' "
            "AND any(kw IN $keywords WHERE n.name CONTAINS kw) "
            "RETURN n.name AS from_name, labels(n)[0] AS from_cls, type(r) AS rel, "
            "       coalesce(m.name, '[证据片段] ' + left(m.frag_id, 24)) AS to_name, "
            "       labels(m)[0] AS to_cls, "
            "       r.condition_note AS condition, r.quote AS quote "
            "LIMIT $limit"
        ),
        # T2 修复（2026-11-22 v2 审查整改）：①精确名 OR 关键词包含双入口根治主题词必空；
        # ②按 (condition, action) 聚合指标与代表性证据，根治双 OPTIONAL MATCH 笛卡尔重复行挤爆预算；
        # ③显式返回 from_cls=labels(m)[0] 供 FGA 策略引擎按实体类隔离（患者角色自动拦截内部管理动作）；
        # ④保留 indicators[0] AS indicator 兼容旧单值键的下游消费。
        "T2_multihop_from_condition": (
            f"MATCH (c:{root_cls}) "
            "WHERE c.graph_version = $gv "
            "AND (c.name = $condition_name "
            "     OR ($keywords <> [] AND any(kw IN $keywords WHERE c.name CONTAINS kw))) "
            f"MATCH (c)-[:{act_rel}*1..2]-(m:{act_cls}) "
            "WHERE m.graph_version = $gv "
            "AND coalesce(m.review_status, '') <> 'rejected_v1' "
            f"OPTIONAL MATCH (m)-[:{ind_rel}]->(i:{ind_cls}) "
            "OPTIONAL MATCH (m)-[:SUPPORTED_BY]->(f:EvidenceFragment) "
            "WITH c.name AS condition, m.name AS action, labels(m)[0] AS from_cls, "
            "     collect(DISTINCT i.name)[0..8] AS indicators, "
            "     [x IN collect(DISTINCT {text: f.text, page: f.page, section: f.section_no}) "
            "      WHERE x.text IS NOT NULL][0] AS ev "
            "RETURN condition, action, from_cls, indicators, indicators[0] AS indicator, "
            "       ev.text AS evidence, ev.page AS page, ev.section AS section "
            "ORDER BY action ASC LIMIT $limit"
        ),
        "T3_evidence_of_recommendation": (
            f"MATCH (r:{ev_cls}) WHERE r.name CONTAINS $keyword AND r.graph_version = $gv "
            "AND coalesce(r.review_status, '') <> 'rejected_v1' "
            "OPTIONAL MATCH (r)-[:SUPPORTED_BY|EXTRACTED_FROM]->(f:EvidenceFragment) "
            "OPTIONAL MATCH (f)-[:PART_OF]->(d:GuidelineDocument) "
            "RETURN r.name AS recommendation, r.condition_note AS condition, "
            "       f.text AS evidence, f.page AS page, f.section_no AS section, "
            "       d.doc_id AS document_id, d.title AS document_title LIMIT $limit"
        ),
        "T4_indicators_of_action": (
            f"MATCH (m:{act_cls})-[:{ind_rel}]->(i:{ind_cls}) "
            "WHERE m.name CONTAINS $keyword AND m.graph_version = $gv "
            "RETURN m.name AS action, i.name AS indicator, i.unit AS unit LIMIT $limit"
        ),
        "T5_applies_to_population": (
            f"MATCH (r:{ev_cls})-[:{pop_rel}]->(p:{pop_cls}) "
            "WHERE r.graph_version = $gv AND ($keyword = \"\" OR r.name CONTAINS $keyword) "
            "RETURN r.name AS recommendation, p.name AS population, r.condition_note AS condition "
            "LIMIT $limit"
        ),
        "T6_graph_overview": (
            "MATCH (n) WHERE n.graph_version = $gv "
            "RETURN labels(n)[0] AS label, count(*) AS cnt ORDER BY cnt DESC"
        ),
        "T7_compare_guideline_versions": (
            "MATCH (c:GuidelineClause) WHERE c.graph_version = $gv "
            "AND (any(kw IN $keywords WHERE c.topic_name CONTAINS kw OR c.stance CONTAINS kw OR c.quote CONTAINS kw) "
            "     OR any(kw IN $keywords WHERE any(tk IN c.keywords WHERE tk CONTAINS kw OR kw CONTAINS tk))) "
            "OPTIONAL MATCH (c)-[rel:CONFLICTS_WITH|SUPERSEDES|COMPLEMENTS]->(other:GuidelineClause {graph_version: $gv}) "
            "RETURN c.topic_id AS topic_id, c.topic_name AS topic_name, c.arbitration_rule AS arbitration_rule, "
            "       c.keywords AS topic_keywords, "
            "       c.raw_clause_id AS clause_id, c.source_id AS source_id, c.document_title AS document_title, "
            "       c.page AS page, c.chunk_id AS chunk_id, c.population AS population, c.stance AS stance, "
            "       c.quote AS quote, c.authority_rank AS authority_rank, c.authority_label AS authority_label, "
            "       c.valid_from AS valid_from, c.publish_year AS publish_year, "
            "       type(rel) AS cross_rel, other.raw_clause_id AS target_clause, rel.diff_note AS diff_note "
            "ORDER BY c.topic_id ASC, c.authority_rank ASC, c.valid_from DESC LIMIT $limit"
        ),
    }
