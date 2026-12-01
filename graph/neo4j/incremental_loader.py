# -*- coding: utf-8 -*-
"""
V2 阶段 S6（T1 + T5 + T6）：增量图谱版本写入器（graph/neo4j/incremental_loader.py）。

设计要点：
  1. 绝不触碰基线 gv0-dev 或现役稳定版 gv1-rc2（硬保护断言）；
  2. 支持基于基线版本增量叠加 V2 候选实体/关系（带 cluster_id、std_code、content_fingerprint、
     introduced_in / deprecated_in 生命周期版本区间属性）；
  3. 支持消费 T5 自动发现的跨指南主题与冲突仲裁边（discovered_topics），物化为 GuidelineClause +
     CONFLICTS_WITH / SUPERSEDES / COMPLEMENTS（消除硬编码，且防同对条款写入矛盾边）；
  4. 全部值走 $param 参数绑定，节点标签与关系类型严格经白名单断言校验。
"""
from __future__ import annotations

import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from graph.neo4j.bitemporal_evolution import (
    AUTHORITY_MAP,
    Neo4jHttpClient,
    VALID_NODE_LABELS,
    VALID_REL_TYPES,
    load_source_catalog,
)
from ontology.common import PROJECT_ROOT, norm_ws, now_iso, safe_write_json, sha256_text

PROTECTED_VERSIONS = {"gv0-dev", "gv1-rc2"}


def _strip_ver_suffix(val: str) -> str:
    s = str(val or "")
    return s.split("@", 1)[0] if "@" in s else s


def apply_v2_delta_to_neo4j(
    base_gv: str,
    target_gv: str,
    completed_candidates: List[Dict[str, Any]],
    discovered_topics: Optional[List[Dict[str, Any]]] = None,
    deprecated_chunk_ids: Optional[List[str]] = None,
    replace_clauses_with_auto: bool = False,
    root: Path = PROJECT_ROOT,
    out_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    从 base_gv 派生隔离候选版本 target_gv 并叠加 V2 增量实体、关系、标准编码与自动发现的冲突仲裁边。
    """
    if target_gv in PROTECTED_VERSIONS or target_gv == base_gv:
        raise ValueError(f"安全保护：禁止直接覆盖受保护版本 {target_gv}")

    ingested_at = now_iso()
    db = Neo4jHttpClient(root)
    catalog = load_source_catalog(root)

    # 0) 幂等清理目标候选版本
    db.run("MATCH (n) WHERE n.graph_version = $gv DETACH DELETE n", {"gv": target_gv})

    # 1) 继承基线节点（仅保留非被替换项），附加版本区间属性 introduced_in / deprecated_in
    base_nodes = db.run(
        "MATCH (n) WHERE n.graph_version = $src "
        "RETURN elementId(n) AS eid, labels(n) AS labels, properties(n) AS props",
        {"src": base_gv},
    )
    eid_map: Dict[str, str] = {}
    doc_eid_by_src: Dict[str, str] = {}
    dep_chunks = set(deprecated_chunk_ids or [])
    n_deprecated_marked = 0

    for nd in base_nodes:
        labels = [lb for lb in nd["labels"] if lb in VALID_NODE_LABELS]
        if not labels:
            continue
        if replace_clauses_with_auto and "GuidelineClause" in labels:
            continue
        label_expr = ":".join(labels)
        props = dict(nd["props"])
        props["graph_version"] = target_gv
        props["prev_version"] = base_gv
        props["ingested_at"] = ingested_at
        props.setdefault("introduced_in", base_gv)
        props.setdefault("deprecated_in", "")

        if props.get("chunk_id") in dep_chunks:
            props["deprecated_in"] = target_gv
            n_deprecated_marked += 1

        orig_src = _strip_ver_suffix(props.get("source_id") or props.get("doc_id") or "")
        for uk in ("frag_id", "doc_id"):
            if props.get(uk):
                props[uk] = f"{_strip_ver_suffix(props[uk])}@{target_gv}"

        created = db.run(
            f"CREATE (m:{label_expr}) SET m = $props RETURN elementId(m) AS new_eid",
            {"props": props},
        )
        new_eid = created[0]["new_eid"]
        eid_map[nd["eid"]] = new_eid
        if "GuidelineDocument" in labels and orig_src:
            doc_eid_by_src[orig_src] = new_eid

    # 2) 继承基线边
    base_rels = db.run(
        "MATCH (a)-[r]->(b) WHERE a.graph_version = $src AND b.graph_version = $src "
        "RETURN elementId(a) AS ae, elementId(b) AS be, type(r) AS rt, properties(r) AS props",
        {"src": base_gv},
    )
    n_base_rels = 0
    for rl in base_rels:
        rt = rl["rt"]
        if rt not in VALID_REL_TYPES:
            continue
        na, nb = eid_map.get(rl["ae"]), eid_map.get(rl["be"])
        if not na or not nb:
            continue
        rprops = dict(rl["props"])
        rprops["graph_version"] = target_gv
        rprops.setdefault("introduced_in", base_gv)
        rprops.setdefault("deprecated_in", "")
        db.run(
            f"MATCH (a), (b) WHERE elementId(a) = $na AND elementId(b) = $nb "
            f"CREATE (a)-[e:{rt}]->(b) SET e = $props",
            {"na": na, "nb": nb, "props": rprops},
        )
        n_base_rels += 1

    # 2.5) 为新增外部来源（如 SRC-021..023 骨松风湿指南）创建目标版本内的 GuidelineDocument 节点
    all_new_sids = {
        str(c.get("source_id") or "").strip()
        for c in (list(completed_candidates) + [cl for tb in (discovered_topics or []) for cl in (tb.get("clauses") or [])])
        if str(c.get("source_id") or "").strip()
    }
    for sid in sorted(all_new_sids):
        if sid in doc_eid_by_src:
            continue
        cat = catalog.get(sid, {})
        auth = AUTHORITY_MAP.get(sid, {})
        d_props = {
            "doc_id": f"{sid}@{target_gv}",
            "source_id": sid,
            "title": str(cat.get("title") or sid),
            "doc_no": str(cat.get("doc_no") or ""),
            "publisher": str(cat.get("publisher") or ""),
            "publish_date": str(cat.get("publish_date") or auth.get("valid_from") or "2024-01-01"),
            "effective_date": str(cat.get("effective_date") or auth.get("valid_from") or "2024-01-01"),
            "authority_rank": int(auth.get("authority_rank") or 3),
            "authority_label": str(auth.get("authority_label") or "领域临床指南"),
            "valid_from": str(auth.get("valid_from") or cat.get("effective_date") or "2024-01-01"),
            "publish_year": int(auth.get("publish_year") or 2024),
            "graph_version": target_gv,
            "introduced_in": target_gv,
            "deprecated_in": "",
            "ingested_at": ingested_at,
        }
        created_doc = db.run(
            "CREATE (d:GuidelineDocument) SET d = $props RETURN elementId(d) AS new_eid",
            {"props": d_props},
        )
        doc_eid_by_src[sid] = created_doc[0]["new_eid"]

    # 3) 增量 MERGE 新实体 + EvidenceFragment + EXTRACTED_FROM / SUPPORTED_BY
    entities = [c for c in completed_candidates if c.get("kind") == "entity" and c.get("status", "pass") != "blocked"]
    relations = [c for c in completed_candidates if c.get("kind") == "relation" and c.get("status", "pass") != "blocked"]

    n_ent_merged = 0
    n_frags_merged = 0
    n_rel_merged = 0
    entity_cls_by_name: Dict[str, str] = {}

    for ent in entities:
        cls = (ent.get("cls") or "").strip()
        if cls not in VALID_NODE_LABELS:
            continue
        nm = (ent.get("resolved_name") or ent.get("canonical_name") or ent.get("name") or "").strip()
        if not nm:
            continue
        entity_cls_by_name[norm_ws(nm)] = cls
        props = dict(ent.get("props") or {})
        set_props = {
            "name": nm,
            "graph_version": target_gv,
            "introduced_in": target_gv,
            "deprecated_in": "",
            "ingested_at": ingested_at,
            "cluster_id": ent.get("cluster_id", ""),
            "content_fingerprint": ent.get("content_fingerprint", ""),
            "modality": ent.get("modality", "text"),
            "review_action": ent.get("review_action") or "auto_pass_v2",
            "source_id": ent.get("source_id", ""),
        }
        if props.get("unit"):
            set_props["unit"] = str(props["unit"])
        if props.get("std_code"):
            set_props["std_code"] = str(props["std_code"])
            set_props["std_code_system"] = str(props.get("std_code_system") or "")
        if ent.get("review_action") == "reject":
            set_props["review_status"] = "rejected_v1"

        db.run(
            f"MERGE (n:{cls} {{name: $name, graph_version: $gv}}) "
            f"ON CREATE SET n += $props "
            f"ON MATCH SET n.cluster_id = coalesce(n.cluster_id, $cid), "
            f"n.std_code = coalesce(n.std_code, $std_code), "
            f"n.unit = coalesce(n.unit, $unit)",
            {
                "name": nm,
                "gv": target_gv,
                "props": set_props,
                "cid": set_props["cluster_id"],
                "std_code": set_props.get("std_code"),
                "unit": set_props.get("unit"),
            },
        )
        n_ent_merged += 1

        # 挂载证据片段（事实级溯源）
        chunk_id = (ent.get("chunk_id") or "").strip()
        quote = (ent.get("quote") or "").strip()
        sid = (ent.get("source_id") or "").strip()
        if chunk_id and quote:
            raw_fid = f"FRAG-V2-{sha256_text(chunk_id + '|' + quote[:80], 10)}"
            fid = f"{raw_fid}@{target_gv}"
            db.run(
                "MERGE (f:EvidenceFragment {frag_id: $fid}) "
                "ON CREATE SET f.chunk_id = $cid, f.text = $quote, f.page = $page, "
                "f.source_id = $sid, f.graph_version = $gv, f.introduced_in = $gv, f.deprecated_in = ''",
                {"fid": fid, "cid": chunk_id, "quote": quote, "page": int(ent.get("page") or 0), "sid": sid, "gv": target_gv},
            )
            n_frags_merged += 1
            db.run(
                f"MATCH (n:{cls} {{name: $name, graph_version: $gv}}), (f:EvidenceFragment {{frag_id: $fid}}) "
                f"MERGE (n)-[r:EXTRACTED_FROM]->(f) ON CREATE SET r.graph_version = $gv, r.introduced_in = $gv",
                {"name": nm, "gv": target_gv, "fid": fid},
            )
            if cls in ("Recommendation", "OrgRequirement", "ManagementAction"):
                db.run(
                    f"MATCH (n:{cls} {{name: $name, graph_version: $gv}}), (f:EvidenceFragment {{frag_id: $fid}}) "
                    f"MERGE (n)-[r:SUPPORTED_BY]->(f) ON CREATE SET r.graph_version = $gv, r.introduced_in = $gv",
                    {"name": nm, "gv": target_gv, "fid": fid},
                )
            if sid in doc_eid_by_src:
                db.run(
                    "MATCH (f:EvidenceFragment {frag_id: $fid}), (d) WHERE elementId(d) = $deid "
                    "MERGE (f)-[r:PART_OF]->(d) ON CREATE SET r.graph_version = $gv",
                    {"fid": fid, "deid": doc_eid_by_src[sid], "gv": target_gv},
                )

    # 4) 增量 MERGE 关系边
    for rel in relations:
        rt = (rel.get("rel_type") or "").strip()
        if rt not in VALID_REL_TYPES:
            continue
        fr = (rel.get("from") or "").strip()
        to = (rel.get("to") or "").strip()
        if not fr or not to or norm_ws(fr) == norm_ws(to):
            continue
        db.run(
            f"MATCH (a {{name: $fr, graph_version: $gv}}), (b {{name: $to, graph_version: $gv}}) "
            f"WITH a, b LIMIT 1 "
            f"MERGE (a)-[r:{rt}]->(b) "
            f"ON CREATE SET r.graph_version = $gv, r.introduced_in = $gv, r.deprecated_in = '', "
            f"r.condition_note = $cnote, r.quote = $quote",
            {
                "fr": fr,
                "to": to,
                "gv": target_gv,
                "cnote": rel.get("condition_note", ""),
                "quote": (rel.get("quote") or "")[:200],
            },
        )
        n_rel_merged += 1

    # 5) 物化 T5 自动发现的跨指南双时序条款与冲突/互补边（如 replace_clauses_with_auto=True 或追加新主题）
    n_auto_clauses = 0
    n_auto_cross_rels = 0
    if discovered_topics:
        for topic in discovered_topics:
            tid = topic["topic_id"]
            if not replace_clauses_with_auto:
                # 若基线已存在该 topic_id 的条款则跳过避免重复叠加冲突边
                ex = db.run(
                    "MATCH (c:GuidelineClause {graph_version: $gv, topic_id: $tid}) RETURN count(c) AS n",
                    {"gv": target_gv, "tid": tid},
                )
                if ex and int(ex[0].get("n") or 0) > 0:
                    continue
            for cl in (topic.get("clauses") or []):
                sid = cl["source_id"]
                cat = catalog.get(sid, {})
                auth = AUTHORITY_MAP.get(sid, {"authority_rank": cl.get("authority_rank", 4), "authority_label": cl.get("authority_label", ""), "valid_from": cl.get("valid_from", ""), "publish_year": cl.get("publish_year", 2024)})
                c_props = {
                    "clause_id": f"{cl['clause_id']}@{target_gv}",
                    "raw_clause_id": cl["clause_id"],
                    "topic_id": tid,
                    "topic_name": topic["topic_name"],
                    "keywords": topic.get("keywords") or [],
                    "arbitration_rule": topic.get("arbitration_rule", ""),
                    "source_id": sid,
                    "document_title": cat.get("title") or cl.get("document_title") or sid,
                    "authority_rank": int(cl.get("authority_rank") or auth["authority_rank"]),
                    "authority_label": cl.get("authority_label") or auth["authority_label"],
                    "valid_from": cl.get("valid_from") or auth["valid_from"],
                    "publish_year": int(cl.get("publish_year") or auth["publish_year"]),
                    "page": int(cl.get("page") or 0),
                    "chunk_id": cl.get("chunk_id", ""),
                    "population": cl.get("population", ""),
                    "stance": cl.get("stance", ""),
                    "quote": cl.get("quote", ""),
                    "auto_discovered": True,
                    "graph_version": target_gv,
                    "introduced_in": target_gv,
                    "deprecated_in": "",
                    "ingested_at": ingested_at,
                }
                db.run("CREATE (c:GuidelineClause) SET c = $props", {"props": c_props})
                n_auto_clauses += 1
                if sid in doc_eid_by_src:
                    db.run(
                        "MATCH (c:GuidelineClause {clause_id: $cid}), (d) WHERE elementId(d) = $deid "
                        "MERGE (c)-[r:PART_OF]->(d) ON CREATE SET r.graph_version = $gv",
                        {"cid": c_props["clause_id"], "deid": doc_eid_by_src[sid], "gv": target_gv},
                    )
            # 写入跨指南边（严格防同对条款同时写入 CONFLICTS_WITH 与 COMPLEMENTS）
            pair_has_conflict = set()
            for r in (topic.get("relations") or []):
                if r.get("relation") == "CONFLICTS_WITH":
                    pair_has_conflict.add(tuple(sorted([r["from_clause"], r["to_clause"]])))
            for r in (topic.get("relations") or []):
                rt = r.get("relation", "")
                if rt not in ("CONFLICTS_WITH", "SUPERSEDES", "COMPLEMENTS"):
                    continue
                pair_k = tuple(sorted([r["from_clause"], r["to_clause"]]))
                if rt == "COMPLEMENTS" and pair_k in pair_has_conflict:
                    continue
                db.run(
                    f"MATCH (a:GuidelineClause {{clause_id: $fa}}), (b:GuidelineClause {{clause_id: $fb}}) "
                    f"MERGE (a)-[e:{rt}]->(b) "
                    f"ON CREATE SET e.graph_version = $gv, e.diff_note = $note, e.auto_discovered = true, e.introduced_in = $gv",
                    {
                        "fa": f"{r['from_clause']}@{target_gv}",
                        "fb": f"{r['to_clause']}@{target_gv}",
                        "gv": target_gv,
                        "note": r.get("diff_note", ""),
                    },
                )
                n_auto_cross_rels += 1

    # 6) 登记 GraphVersion 元节点
    db.run(
        "MERGE (gv:GraphVersion {graph_version: $gv}) "
        "SET gv.prev_version = $prev, gv.created_at = $ts, gv.mode = 'v2_incremental_delta'",
        {"gv": target_gv, "prev": base_gv, "ts": ingested_at},
    )

    counts = db.run(
        "MATCH (n {graph_version: $gv}) RETURN count(n) AS n_nodes",
        {"gv": target_gv},
    )
    rel_counts = db.run(
        "MATCH (a {graph_version: $gv})-[r]->(b {graph_version: $gv}) RETURN count(r) AS n_rels",
        {"gv": target_gv},
    )
    report = {
        "base_version": base_gv,
        "target_version": target_gv,
        "ingested_at": ingested_at,
        "base_nodes_inherited": len(eid_map),
        "base_rels_inherited": n_base_rels,
        "delta_entities_merged": n_ent_merged,
        "delta_fragments_merged": n_frags_merged,
        "delta_relations_merged": n_rel_merged,
        "deprecated_nodes_marked": n_deprecated_marked,
        "auto_clauses_materialized": n_auto_clauses,
        "auto_cross_rels_materialized": n_auto_cross_rels,
        "total_nodes_in_target": int((counts[0] if counts else {}).get("n_nodes") or 0),
        "total_rels_in_target": int((rel_counts[0] if rel_counts else {}).get("n_rels") or 0),
    }
    if out_path is not None:
        safe_write_json(out_path, report)
    return report
