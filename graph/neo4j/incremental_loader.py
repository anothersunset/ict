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
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from graph.neo4j.bitemporal_evolution import (
    AUTHORITY_MAP,
    CLONE_BATCH_SIZE,
    DELETE_BATCH_SIZE,
    PROTECTED_VERSIONS,
    Neo4jHttpClient,
    VALID_NODE_LABELS,
    VALID_REL_TYPES,
    batched_delete_version,
    chunked_rows,
    ensure_neo4j_indexes,
    load_source_catalog,
)
from ontology.common import PROJECT_ROOT, norm_ws, now_iso, safe_write_json, sha256_text

CORE_DOMAIN_LABELS = {
    "ChronicCondition",
    "Population",
    "HealthIndicator",
    "ManagementAction",
    "OrgRequirement",
    "Recommendation",
    "BehaviorFactor",
}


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
    db_override: Optional[Any] = None,
    batch_size: int = CLONE_BATCH_SIZE,
) -> Dict[str, Any]:
    """
    从 base_gv 派生隔离候选版本 target_gv 并通过 UNWIND + elementId O(1) 批处理
    叠加 V2 增量实体、关系、标准编码与自动发现的冲突仲裁边。
    """
    if target_gv in PROTECTED_VERSIONS or target_gv == base_gv:
        raise ValueError(f"安全保护：禁止直接覆盖受保护版本 {target_gv}")

    t0 = time.time()
    ingested_at = now_iso()
    db = db_override if db_override is not None else Neo4jHttpClient(root)
    catalog = load_source_catalog(root)
    ensure_neo4j_indexes(db)

    # 0) 幂等分批清理目标候选版本
    batched_delete_version(db, target_gv, batch_size=DELETE_BATCH_SIZE)

    # 1) 继承基线节点（按标签序列分组 UNWIND 批量创建）
    base_nodes = db.run(
        "MATCH (n) WHERE n.graph_version = $src "
        "RETURN elementId(n) AS eid, labels(n) AS labels, properties(n) AS props",
        {"src": base_gv},
    )
    node_groups: Dict[Tuple[str, ...], List[Dict[str, Any]]] = {}
    meta_by_src_eid: Dict[str, Tuple[str, str, bool, str]] = {}
    dep_chunks = set(deprecated_chunk_ids or [])
    n_deprecated_marked = 0

    for nd in base_nodes:
        labels = [lb for lb in nd["labels"] if lb in VALID_NODE_LABELS]
        if not labels:
            continue
        if replace_clauses_with_auto and "GuidelineClause" in labels:
            continue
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

        node_name = str(props.get("name") or "").strip()
        is_doc = ("GuidelineDocument" in labels)
        is_domain = any(lb in CORE_DOMAIN_LABELS for lb in labels)
        meta_by_src_eid[nd["eid"]] = (orig_src, node_name, is_doc, "domain" if is_domain else "other")
        node_groups.setdefault(tuple(labels), []).append({"src_eid": nd["eid"], "props": props})

    eid_map: Dict[str, str] = {}
    doc_eid_by_src: Dict[str, str] = {}
    node_eid_by_name: Dict[str, str] = {}
    for ltuple, rows in node_groups.items():
        for lb in ltuple:
            assert lb in VALID_NODE_LABELS
        label_expr = ":".join(ltuple)
        for batch in chunked_rows(rows, batch_size):
            created = db.run(
                f"UNWIND $rows AS row CREATE (m:{label_expr}) SET m = row.props "
                f"RETURN row.src_eid AS src_eid, elementId(m) AS new_eid",
                {"rows": batch},
            )
            for cr in created:
                seid = cr["src_eid"]
                neid = cr["new_eid"]
                eid_map[seid] = neid
                orig_src, node_name, is_doc, tier = meta_by_src_eid[seid]
                if is_doc and orig_src:
                    doc_eid_by_src[orig_src] = neid
                if node_name:
                    if tier == "domain":
                        node_eid_by_name[node_name] = neid
                    else:
                        node_eid_by_name.setdefault(node_name, neid)

    # 2) 按关系类型 UNWIND + elementId 继承基线边
    base_rels = db.run(
        "MATCH (a)-[r]->(b) WHERE a.graph_version = $src AND b.graph_version = $src "
        "RETURN elementId(a) AS ae, elementId(b) AS be, type(r) AS rt, properties(r) AS props",
        {"src": base_gv},
    )
    rel_groups: Dict[str, List[Dict[str, Any]]] = {}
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
        rel_groups.setdefault(rt, []).append({"na": na, "nb": nb, "props": rprops})
        n_base_rels += 1

    for rt, rrows in rel_groups.items():
        assert rt in VALID_REL_TYPES
        for batch in chunked_rows(rrows, batch_size):
            db.run(
                f"UNWIND $rows AS row "
                f"MATCH (a) WHERE elementId(a) = row.na "
                f"MATCH (b) WHERE elementId(b) = row.nb "
                f"CREATE (a)-[e:{rt}]->(b) SET e = row.props",
                {"rows": batch},
            )

    # 2.5) UNWIND 批量创建新增外部来源的 GuidelineDocument 节点
    all_new_sids = {
        str(c.get("source_id") or "").strip()
        for c in (list(completed_candidates) + [cl for tb in (discovered_topics or []) for cl in (tb.get("clauses") or [])])
        if str(c.get("source_id") or "").strip()
    }
    doc_create_rows: List[Dict[str, Any]] = []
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
        doc_create_rows.append({"sid": sid, "props": d_props})

    for batch in chunked_rows(doc_create_rows, batch_size):
        res_docs = db.run(
            "UNWIND $rows AS row CREATE (d:GuidelineDocument) SET d = row.props "
            "RETURN row.sid AS sid, elementId(d) AS new_eid",
            {"rows": batch},
        )
        for item in res_docs:
            doc_eid_by_src[item["sid"]] = item["new_eid"]

    # 3) UNWIND 增量 MERGE 新实体 + EvidenceFragment + EXTRACTED_FROM / SUPPORTED_BY / PART_OF
    entities = [c for c in completed_candidates if c.get("kind") == "entity" and c.get("status", "pass") != "blocked"]
    relations = [c for c in completed_candidates if c.get("kind") == "relation" and c.get("status", "pass") != "blocked"]

    n_ent_merged = 0
    n_frags_merged = 0
    n_rel_merged = 0

    ent_by_cls_name: Dict[Tuple[str, str], Dict[str, Any]] = {}
    frags_by_fid: Dict[str, Dict[str, Any]] = {}
    provenance_links: List[Tuple[str, str, str, str]] = []

    for ent in entities:
        cls = (ent.get("cls") or "").strip()
        if cls not in VALID_NODE_LABELS:
            continue
        nm = (ent.get("resolved_name") or ent.get("canonical_name") or ent.get("name") or "").strip()
        if not nm:
            continue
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

        key = (cls, nm)
        if key not in ent_by_cls_name:
            ent_by_cls_name[key] = {
                "name": nm,
                "props": set_props,
                "cid": set_props["cluster_id"],
                "std_code": set_props.get("std_code"),
                "unit": set_props.get("unit"),
            }
        else:
            existing_row = ent_by_cls_name[key]
            if not existing_row["cid"] and set_props["cluster_id"]:
                existing_row["cid"] = set_props["cluster_id"]
            if existing_row["std_code"] is None and set_props.get("std_code") is not None:
                existing_row["std_code"] = set_props.get("std_code")
            if existing_row["unit"] is None and set_props.get("unit") is not None:
                existing_row["unit"] = set_props.get("unit")
        n_ent_merged += 1

        chunk_id = (ent.get("chunk_id") or "").strip()
        quote = (ent.get("quote") or "").strip()
        sid = (ent.get("source_id") or "").strip()
        if chunk_id and quote:
            raw_fid = f"FRAG-V2-{sha256_text(chunk_id + '|' + quote[:80], 10)}"
            fid = f"{raw_fid}@{target_gv}"
            n_frags_merged += 1
            if fid not in frags_by_fid:
                frags_by_fid[fid] = {
                    "fid": fid,
                    "cid": chunk_id,
                    "quote": quote,
                    "page": int(ent.get("page") or 0),
                    "sid": sid,
                }
            provenance_links.append((cls, nm, fid, sid))

    ent_groups_by_cls: Dict[str, List[Dict[str, Any]]] = {}
    for (cls, _nm), row in ent_by_cls_name.items():
        ent_groups_by_cls.setdefault(cls, []).append(row)

    ent_eid_by_cls_name: Dict[Tuple[str, str], str] = {}
    for cls, erows in ent_groups_by_cls.items():
        assert cls in VALID_NODE_LABELS
        for batch in chunked_rows(erows, batch_size):
            res_ents = db.run(
                f"UNWIND $rows AS row "
                f"MERGE (n:{cls} {{name: row.name, graph_version: $gv}}) "
                f"ON CREATE SET n += row.props "
                f"ON MATCH SET n.cluster_id = coalesce(n.cluster_id, row.cid), "
                f"n.std_code = coalesce(n.std_code, row.std_code), "
                f"n.unit = coalesce(n.unit, row.unit) "
                f"RETURN row.name AS name, elementId(n) AS eid",
                {"rows": batch, "gv": target_gv},
            )
            for item in res_ents:
                ename = item["name"]
                eeid = item["eid"]
                ent_eid_by_cls_name[(cls, ename)] = eeid
                node_eid_by_name[ename] = eeid

    frag_eid_by_fid: Dict[str, str] = {}
    for batch in chunked_rows(list(frags_by_fid.values()), batch_size):
        res_frags = db.run(
            "UNWIND $rows AS row "
            "MERGE (f:EvidenceFragment {frag_id: row.fid}) "
            "ON CREATE SET f.chunk_id = row.cid, f.text = row.quote, f.page = row.page, "
            "f.source_id = row.sid, f.graph_version = $gv, f.introduced_in = $gv, f.deprecated_in = '' "
            "RETURN row.fid AS fid, elementId(f) AS eid",
            {"rows": batch, "gv": target_gv},
        )
        for item in res_frags:
            frag_eid_by_fid[item["fid"]] = item["eid"]

    ext_pairs_seen = set()
    sup_pairs_seen = set()
    part_pairs_seen = set()
    ext_rows: List[Dict[str, str]] = []
    sup_rows: List[Dict[str, str]] = []
    part_rows: List[Dict[str, str]] = []

    for cls, nm, fid, sid in provenance_links:
        eeid = ent_eid_by_cls_name.get((cls, nm))
        feid = frag_eid_by_fid.get(fid)
        if eeid and feid:
            if (eeid, feid) not in ext_pairs_seen:
                ext_pairs_seen.add((eeid, feid))
                ext_rows.append({"na": eeid, "nb": feid})
            if cls in ("Recommendation", "OrgRequirement", "ManagementAction") and (eeid, feid) not in sup_pairs_seen:
                sup_pairs_seen.add((eeid, feid))
                sup_rows.append({"na": eeid, "nb": feid})
        deid = doc_eid_by_src.get(sid)
        if feid and deid and (feid, deid) not in part_pairs_seen:
            part_pairs_seen.add((feid, deid))
            part_rows.append({"na": feid, "nb": deid})

    for batch in chunked_rows(ext_rows, batch_size):
        db.run(
            "UNWIND $rows AS row MATCH (a) WHERE elementId(a) = row.na "
            "MATCH (b) WHERE elementId(b) = row.nb "
            "MERGE (a)-[r:EXTRACTED_FROM]->(b) ON CREATE SET r.graph_version = $gv, r.introduced_in = $gv",
            {"rows": batch, "gv": target_gv},
        )
    for batch in chunked_rows(sup_rows, batch_size):
        db.run(
            "UNWIND $rows AS row MATCH (a) WHERE elementId(a) = row.na "
            "MATCH (b) WHERE elementId(b) = row.nb "
            "MERGE (a)-[r:SUPPORTED_BY]->(b) ON CREATE SET r.graph_version = $gv, r.introduced_in = $gv",
            {"rows": batch, "gv": target_gv},
        )
    for batch in chunked_rows(part_rows, batch_size):
        db.run(
            "UNWIND $rows AS row MATCH (a) WHERE elementId(a) = row.na "
            "MATCH (b) WHERE elementId(b) = row.nb "
            "MERGE (a)-[r:PART_OF]->(b) ON CREATE SET r.graph_version = $gv",
            {"rows": batch, "gv": target_gv},
        )

    # 4) UNWIND 增量 MERGE 关系边
    delta_rel_groups: Dict[str, List[Dict[str, Any]]] = {}
    delta_rel_seen: Dict[Tuple[str, str, str], bool] = {}
    for rel in relations:
        rt = (rel.get("rel_type") or "").strip()
        if rt not in VALID_REL_TYPES:
            continue
        fr = (rel.get("from") or "").strip()
        to = (rel.get("to") or "").strip()
        if not fr or not to or norm_ws(fr) == norm_ws(to):
            continue
        n_rel_merged += 1
        na = node_eid_by_name.get(fr)
        nb = node_eid_by_name.get(to)
        if not na or not nb:
            continue
        rk = (rt, na, nb)
        if rk in delta_rel_seen:
            continue
        delta_rel_seen[rk] = True
        delta_rel_groups.setdefault(rt, []).append({
            "na": na,
            "nb": nb,
            "cnote": rel.get("condition_note", ""),
            "quote": (rel.get("quote") or "")[:200],
        })

    for rt, rrows in delta_rel_groups.items():
        assert rt in VALID_REL_TYPES
        for batch in chunked_rows(rrows, batch_size):
            db.run(
                f"UNWIND $rows AS row "
                f"MATCH (a) WHERE elementId(a) = row.na "
                f"MATCH (b) WHERE elementId(b) = row.nb "
                f"MERGE (a)-[r:{rt}]->(b) "
                f"ON CREATE SET r.graph_version = $gv, r.introduced_in = $gv, r.deprecated_in = '', "
                f"r.condition_note = row.cnote, r.quote = row.quote",
                {"rows": batch, "gv": target_gv},
            )

    # 5) UNWIND 批量物化 T5 自动发现的跨指南双时序条款与冲突/互补边
    n_auto_clauses = 0
    n_auto_cross_rels = 0
    if discovered_topics:
        existing_tids = set()
        if not replace_clauses_with_auto:
            ex_rows = db.run(
                "MATCH (c:GuidelineClause {graph_version: $gv}) RETURN DISTINCT c.topic_id AS tid",
                {"gv": target_gv},
            )
            existing_tids = {str(r.get("tid") or "") for r in ex_rows if r.get("tid")}

        auto_clause_rows: List[Dict[str, Any]] = []
        auto_cross_specs: List[Tuple[str, str, str, str]] = []
        for topic in discovered_topics:
            tid = topic["topic_id"]
            if tid in existing_tids:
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
                auto_clause_rows.append({"clause_id": c_props["clause_id"], "sid": sid, "props": c_props})
                n_auto_clauses += 1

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
                auto_cross_specs.append((rt, f"{r['from_clause']}@{target_gv}", f"{r['to_clause']}@{target_gv}", r.get("diff_note", "")))
                n_auto_cross_rels += 1

        auto_clause_eid: Dict[str, str] = {}
        for batch in chunked_rows(auto_clause_rows, batch_size):
            res_ac = db.run(
                "UNWIND $rows AS row CREATE (c:GuidelineClause) SET c = row.props "
                "RETURN row.clause_id AS cid, elementId(c) AS eid",
                {"rows": batch},
            )
            for item in res_ac:
                auto_clause_eid[item["cid"]] = item["eid"]

        auto_part_rows = [
            {"na": auto_clause_eid[r["clause_id"]], "nb": doc_eid_by_src[r["sid"]]}
            for r in auto_clause_rows
            if r["clause_id"] in auto_clause_eid and r["sid"] in doc_eid_by_src
        ]
        for batch in chunked_rows(auto_part_rows, batch_size):
            db.run(
                "UNWIND $rows AS row MATCH (c) WHERE elementId(c) = row.na "
                "MATCH (d) WHERE elementId(d) = row.nb "
                "MERGE (c)-[r:PART_OF]->(d) ON CREATE SET r.graph_version = $gv",
                {"rows": batch, "gv": target_gv},
            )

        auto_cross_groups: Dict[str, List[Dict[str, Any]]] = {}
        for rt, fc, tc, note in auto_cross_specs:
            na, nb = auto_clause_eid.get(fc), auto_clause_eid.get(tc)
            if na and nb:
                auto_cross_groups.setdefault(rt, []).append({"na": na, "nb": nb, "note": note})

        for rt, crows in auto_cross_groups.items():
            assert rt in ("CONFLICTS_WITH", "SUPERSEDES", "COMPLEMENTS")
            for batch in chunked_rows(crows, batch_size):
                db.run(
                    f"UNWIND $rows AS row "
                    f"MATCH (a) WHERE elementId(a) = row.na "
                    f"MATCH (b) WHERE elementId(b) = row.nb "
                    f"MERGE (a)-[e:{rt}]->(b) "
                    f"ON CREATE SET e.graph_version = $gv, e.diff_note = row.note, e.auto_discovered = true, e.introduced_in = $gv",
                    {"rows": batch, "gv": target_gv},
                )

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
        "db_calls": getattr(db, "query_count", 0),
        "runtime_s": round(time.time() - t0, 3),
    }
    if out_path is not None:
        safe_write_json(out_path, report)
    return report
