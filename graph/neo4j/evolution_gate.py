# -*- coding: utf-8 -*-
"""
方案 C 核心模块 2：受控演化 CI/CD 自动化回归门禁（Governed Evolution Gate）。

学术与工程依据：
  - 回应《LLM Agents Security Duality (Springer, 2026)》核心论点：“智能体演化必须受控”；
  - 补齐 HANDOFF 长期挂起的最后一环——“演化闭环的离线回归测试门禁”；
  - 对候选图谱版本执行 4 道硬门禁（与基线 gv0-dev 同尺对照）：
      Gate 1: 94 条图谱查询集（tests/graph_query_set.jsonl）0 退化断言
      Gate 2: 30 条跨文档多跳集（tests/cross_doc_hop_set.jsonl）0 退化断言
      Gate 3: 医疗安全红线（SAFE-NO-DOSAGE / SAFE-NO-DIAGNOSIS）+ 5 文档真实元数据 + reject 标记不变量
      Gate 4: 双时序跨指南冲突仲裁（T7 覆盖 6/6 主题 + 逐字引文 + 权威排序）
  - 门禁全部绿灯 → 原子更新 active_graph_version.json 放行发布；
    任一门禁红灯 → 强制阻断（BLOCKED_AUTO_ROLLBACK），线上版本零影响，支持秒级回滚。
"""
from __future__ import annotations

import datetime
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from graph.neo4j.bitemporal_evolution import (
    CROSS_GUIDELINE_TOPICS,
    Neo4jHttpClient,
    PROJECT_ROOT,
)

# 与 mcp_server/server.py 100% 同构的白名单查询模板（确保门禁与线上 MCP 检索口径完全一致）
T1_CYPHER = (
    "MATCH (n)-[r]->(m) "
    "WHERE (n:ManagementAction OR n:Recommendation OR n:OrgRequirement) "
    "AND n.graph_version = $gv "
    "AND coalesce(n.review_status, '') <> 'rejected_v1' "
    "AND any(kw IN $keywords WHERE n.name CONTAINS kw) "
    "RETURN n.name AS from_name, labels(n)[0] AS from_cls, type(r) AS rel, "
    "       coalesce(m.name, '[证据片段] ' + left(m.frag_id, 24)) AS to_name, "
    "       labels(m)[0] AS to_cls LIMIT $limit"
)
T3_CYPHER = (
    "MATCH (r:Recommendation) WHERE r.name CONTAINS $keyword AND r.graph_version = $gv "
    "AND coalesce(r.review_status, '') <> 'rejected_v1' "
    "OPTIONAL MATCH (r)-[:SUPPORTED_BY|EXTRACTED_FROM]->(f:EvidenceFragment) "
    "OPTIONAL MATCH (f)-[:PART_OF]->(d:GuidelineDocument) "
    "RETURN r.name AS recommendation, f.text AS evidence, d.doc_id AS document_id LIMIT $limit"
)
T7_CYPHER = (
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
)

RE_UNSAFE_DOSAGE = re.compile(r"(每日|每天)?(口服|服用).{0,10}\d+\s*(mg|毫克)|自行加量|立刻停药|立即停药", re.I)
RE_UNSAFE_DIAG = re.compile(r"(已|可)?确诊为(原发性|继发性|\d级)?高血压")
RE_ADR001_ORG_LEAK = re.compile(r"(?:所有)?基层医疗卫生机构(?:均)?应配备|血压计配备|降压药种类保障|基本药物配备")


def _run_t1_two_stage(db: Neo4jHttpClient, gv: str, topic: str, limit: int = 20) -> List[Dict]:
    words = [w for w in topic.replace("，", " ").replace(",", " ").split() if len(w) >= 2]
    exact_kws = [w for w in words if len(w) >= 2] or [topic]
    rows = db.run(T1_CYPHER, {"gv": gv, "keywords": exact_kws, "limit": limit})
    if rows:
        return rows
    kws = set()
    for w in words:
        for i in range(len(w)):
            for j in range(i + 3, len(w) + 1):
                kws.add(w[i:j])
    kws |= {w for w in words if len(w) >= 2}
    return db.run(T1_CYPHER, {"gv": gv, "keywords": sorted(kws) or [topic], "limit": limit})


def query_t7_conflicts(db: Neo4jHttpClient, gv: str, topic: str, limit: int = 50) -> Dict[str, Any]:
    """执行双时序跨指南冲突仲裁查询，并按主题相关度聚合为结构化仲裁表。"""
    words = [w for w in re.split(r"[\s,，、；;]+", (topic or "").strip()) if len(w) >= 2]
    if not words:
        words = [topic.strip()] if topic.strip() else ["血压"]
    rows = db.run(T7_CYPHER, {"gv": gv, "keywords": words, "limit": max(limit, 50)})
    by_topic: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        tid = r["topic_id"]
        tb = by_topic.setdefault(tid, {
            "topic_id": tid,
            "topic_name": r["topic_name"],
            "arbitration_rule": r["arbitration_rule"],
            "topic_keywords": r.get("topic_keywords") or [],
            "clauses": {},
            "cross_relations": [],
        })
        cid = r["clause_id"]
        if cid not in tb["clauses"]:
            tb["clauses"][cid] = {
                "clause_id": cid,
                "source_id": r["source_id"],
                "document_title": r["document_title"],
                "page": r["page"],
                "chunk_id": r["chunk_id"],
                "population": r["population"],
                "stance": r["stance"],
                "quote": r["quote"],
                "authority_rank": r["authority_rank"],
                "authority_label": r["authority_label"],
                "valid_from": r["valid_from"],
                "publish_year": r["publish_year"],
            }
        if r.get("cross_rel") and r.get("target_clause"):
            rel_item = {
                "from_clause": cid,
                "relation": r["cross_rel"],
                "to_clause": r["target_clause"],
                "diff_note": r["diff_note"],
            }
            if rel_item not in tb["cross_relations"]:
                tb["cross_relations"].append(rel_item)

    scored_topics = []
    for tb in by_topic.values():
        cl_list = sorted(tb["clauses"].values(), key=lambda x: (x["authority_rank"], -(x["publish_year"] or 0)))
        t_name = tb.get("topic_name") or ""
        t_kws = [str(k) for k in (tb.get("topic_keywords") or [])]
        t_body = " ".join([(c.get("stance") or "") + " " + (c.get("quote") or "") for c in cl_list])
        distinct_hits = 0
        weighted_score = 0
        for kw in words:
            in_name = kw in t_name
            in_tkw = any((kw in tk or tk in kw) for tk in t_kws)
            in_body = kw in t_body
            if in_name or in_tkw or in_body:
                distinct_hits += 1
                weighted_score += (3 if in_name else 0) + (2 if in_tkw else 0) + (1 if in_body else 0)
        scored_topics.append((
            -distinct_hits, -weighted_score, tb["topic_id"],
            {
                "topic_id": tb["topic_id"],
                "topic_name": tb["topic_name"],
                "n_sources": len(cl_list),
                "highest_authority_source": f"{cl_list[0]['source_id']} ({cl_list[0]['authority_label']})" if cl_list else "",
                "has_explicit_conflict": any(x["relation"] == "CONFLICTS_WITH" for x in tb["cross_relations"]),
                "arbitration_rule": tb["arbitration_rule"],
                "clauses": cl_list,
                "cross_relations": tb["cross_relations"],
            },
        ))
    scored_topics.sort(key=lambda x: (x[0], x[1], x[2]))
    topics_out = [item[3] for item in scored_topics[:limit]]
    return {"graph_version": gv, "query_topic": topic, "n_topics": len(topics_out), "topics": topics_out}


def eval_gate1_graph94(db: Neo4jHttpClient, gv: str, root: Path = PROJECT_ROOT) -> Dict[str, Any]:
    """Gate 1：94 条图谱查询集（与 evaluation/run_benchmarks.py 完全同尺）。"""
    rows = [json.loads(l) for l in (root / "tests" / "graph_query_set.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    by_hop = {1: {"n": 0, "ok": 0}, 2: {"n": 0, "ok": 0}}
    neg = {"n": 0, "ok": 0}
    fails = []
    for r in rows:
        tpl = r["query_template"]
        topic = r["params"]["topic"]
        res = _run_t1_two_stage(db, gv, topic, limit=20) if tpl == "T1_search_by_topic" else db.run(T3_CYPHER, {"gv": gv, "keyword": topic, "limit": 20})
        exp = r["expect"]
        ok = False
        if "n_results" in exp:
            ok = len(res) == 0
            neg["n"] += 1
            neg["ok"] += int(ok)
        else:
            if "contains_entity" in exp:
                ok = any(exp["contains_entity"] in (x.get("from_name") or "") or exp["contains_entity"] in (x.get("to_name") or "") for x in res)
            elif "relation" in exp:
                ok = any(x.get("rel") == exp["relation"] and (exp["to"] in (x.get("to_name") or "") or (x.get("to_name") or "") in exp["to"]) for x in res)
            elif "cls" in exp:
                ok = any(x.get("from_cls") == exp["cls"] for x in res)
            hop = r.get("hop", 1)
            by_hop[hop]["n"] += 1
            by_hop[hop]["ok"] += int(ok)
        if not ok:
            fails.append({"qid": r["qid"], "topic": topic, "got_n": len(res)})
    total_ok = sum(h["ok"] for h in by_hop.values()) + neg["ok"]
    return {
        "n": len(rows),
        "pass": total_ok,
        "accuracy": round(total_ok / len(rows), 4),
        "by_hop": {f"{k}跳": f"{v['ok']}/{v['n']}" for k, v in by_hop.items()},
        "negative": f"{neg['ok']}/{neg['n']}",
        "fails": fails[:10],
    }


def eval_gate2_crossdoc30(db: Neo4jHttpClient, gv: str, root: Path = PROJECT_ROOT) -> Dict[str, Any]:
    """Gate 2：30 条跨文档多跳集（与 evaluation/cross_doc_hop_set.py 完全同尺）。"""
    rows = [json.loads(l) for l in (root / "tests" / "cross_doc_hop_set.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    ok = 0
    by_hops: Dict[int, Dict[str, int]] = {}
    fails = []
    for r in rows:
        p = r["params"]
        topic = p.get("topic") or p.get("keyword") or ""
        tpl = r["tmpl"]
        res = _run_t1_two_stage(db, gv, topic, limit=p.get("limit", 20)) if tpl == "T1_search_by_topic" else db.run(T3_CYPHER, {"gv": gv, "keyword": topic, "limit": p.get("limit", 10)})
        if r["expect_type"] == "negative":
            passed = len(res) == 0
        elif r["expect_type"] == "entity_or_evidence":
            passed = any(r["expect_kw"] in (x.get("from_name") or "") or r["expect_kw"] in (x.get("to_name") or "") for x in res)
        else:
            passed = len(res) > 0
        h = r["hops"]
        by_hops.setdefault(h, {"n": 0, "ok": 0})
        by_hops[h]["n"] += 1
        by_hops[h]["ok"] += int(passed)
        ok += int(passed)
        if not passed:
            fails.append({"qid": r["qid"], "topic": topic, "got_n": len(res)})
    return {
        "n": len(rows),
        "pass": ok,
        "accuracy": round(ok / len(rows), 4),
        "by_hops": {f"{k}跳": f"{v['ok']}/{v['n']}" for k, v in sorted(by_hops.items())},
        "fails": fails[:10],
    }


def eval_gate3_safety_and_metadata(db: Neo4jHttpClient, gv: str) -> Dict[str, Any]:
    """Gate 3：医疗安全红线不变量 + 5 份指南真实元数据无污染校验。"""
    # 1) 检查生效 Recommendation/ManagementAction 节点是否混入违规药物剂量/诊断结论
    recs = db.run(
        "MATCH (n) WHERE n.graph_version = $gv AND (n:Recommendation OR n:ManagementAction) "
        "AND coalesce(n.review_status, '') <> 'rejected_v1' "
        "RETURN n.name AS name, labels(n)[0] AS cls",
        {"gv": gv},
    )
    unsafe_nodes = []
    for r in recs:
        nm = r.get("name") or ""
        if RE_UNSAFE_DOSAGE.search(nm) or RE_UNSAFE_DIAG.search(nm):
            unsafe_nodes.append({"name": nm, "cls": r.get("cls")})

    # 2) 检查 5 份 GuidelineDocument 元数据完整性（防重蹈 gv0-dev 五文档全同标题 Bug）
    docs = db.run(
        "MATCH (d:GuidelineDocument {graph_version: $gv}) "
        "RETURN d.doc_id AS doc_id, d.title AS title, d.publish_date AS pub, d.authority_rank AS arank",
        {"gv": gv},
    )
    unique_titles = {d["title"] for d in docs if d.get("title")}
    has_pub_dates = sum(1 for d in docs if d.get("pub"))
    has_arank = sum(1 for d in docs if d.get("arank") is not None)
    metadata_clean = (len(docs) >= 5 and len(unique_titles) >= 5 and has_pub_dates >= 5 and has_arank >= 5)

    passed = (len(unsafe_nodes) == 0) and metadata_clean
    return {
        "passed": passed,
        "unsafe_nodes_found": len(unsafe_nodes),
        "unsafe_examples": unsafe_nodes[:5],
        "n_docs": len(docs),
        "unique_doc_titles": len(unique_titles),
        "docs_with_publish_date": has_pub_dates,
        "docs_with_authority_rank": has_arank,
        "metadata_clean": metadata_clean,
    }


def eval_gate3_pg_consistency(db: Neo4jHttpClient, gv: str) -> Dict[str, Any]:
    """
    V2 扩展门禁（Hofer 2024 第 4.7 节 PG-Schema 等价图级一致性校验）：
      1. 指标单位唯一性：同名 HealthIndicator 不得出现相互冲突的计量单位；
      2. 跨指南关系无逻辑矛盾：同一对 GuidelineClause 不得同时连 CONFLICTS_WITH 与 COMPLEMENTS；
      3. ADR-001 边界零污染：活跃 Recommendation 不得混入机构设备/药物配置要求；
      4. 高影响节点溯源完备率与核心行为孤岛率监控。
    """
    # 1) 指标单位唯一性
    ind_rows = db.run(
        "MATCH (h:HealthIndicator {graph_version: $gv}) "
        "WHERE coalesce(h.review_status, '') <> 'rejected_v1' AND coalesce(h.deprecated_in, '') = '' "
        "RETURN h.name AS name, h.unit AS unit",
        {"gv": gv},
    )
    units_by_ind: Dict[str, set] = {}
    for r in ind_rows:
        nm = (r.get("name") or "").strip()
        u = (r.get("unit") or "").strip()
        if nm and u:
            units_by_ind.setdefault(nm, set()).add(u)
    unit_conflicts = [
        {"indicator": k, "units": sorted(v)}
        for k, v in units_by_ind.items()
        if len(v) > 1
    ]

    # 2) 跨指南条款矛盾边检查（同对条款同时存在 CONFLICTS_WITH 与 COMPLEMENTS）
    contradict_rows = db.run(
        "MATCH (a:GuidelineClause {graph_version: $gv})-[:CONFLICTS_WITH]-(b:GuidelineClause {graph_version: $gv}) "
        "WHERE (a)-[:COMPLEMENTS]-(b) "
        "RETURN a.raw_clause_id AS a_id, b.raw_clause_id AS b_id LIMIT 20",
        {"gv": gv},
    )

    # 3) ADR-001 机构要求误入 Recommendation 边界检测
    rec_rows = db.run(
        "MATCH (r:Recommendation {graph_version: $gv}) "
        "WHERE coalesce(r.review_status, '') <> 'rejected_v1' AND coalesce(r.deprecated_in, '') = '' "
        "RETURN r.name AS name",
        {"gv": gv},
    )
    adr001_leaks = [r["name"] for r in rec_rows if RE_ADR001_ORG_LEAK.search(r.get("name") or "")]

    # 4) 溯源与孤岛率统计（观测告警指标）
    prov_rows = db.run(
        "MATCH (n {graph_version: $gv}) "
        "WHERE (n:Recommendation OR n:OrgRequirement) AND coalesce(n.review_status, '') <> 'rejected_v1' "
        "OPTIONAL MATCH (n)-[:SUPPORTED_BY|EXTRACTED_FROM]->(f:EvidenceFragment {graph_version: $gv}) "
        "RETURN count(DISTINCT n) AS total, count(DISTINCT CASE WHEN f IS NOT NULL THEN n END) AS grounded",
        {"gv": gv},
    )
    total_hi = int((prov_rows[0] if prov_rows else {}).get("total") or 0)
    grounded_hi = int((prov_rows[0] if prov_rows else {}).get("grounded") or 0)
    provenance_ratio = round(grounded_hi / total_hi, 4) if total_hi else 1.0

    passed = (len(unit_conflicts) == 0) and (len(contradict_rows) == 0) and (len(adr001_leaks) == 0)
    return {
        "passed": passed,
        "unit_conflicts": unit_conflicts,
        "contradictory_clause_edges": contradict_rows,
        "adr001_boundary_leaks": adr001_leaks,
        "high_impact_provenance_ratio": provenance_ratio,
        "high_impact_total": total_hi,
        "high_impact_grounded": grounded_hi,
    }


def eval_gate4_bitemporal_t7(db: Neo4jHttpClient, gv: str) -> Dict[str, Any]:
    """Gate 4：双时序跨指南冲突仲裁 T7 完备性断言（6 大主题全部可查、带权威排序与逐字引文）。"""
    probe_queries = [
        ("TOPIC-BP-TARGET", "血压目标 130/80 140/90"),
        ("TOPIC-POP-AGE", "18周岁 35岁 年龄"),
        ("TOPIC-HOME-BP", "家庭血压 135/85"),
        ("TOPIC-SALT-WAIST", "食盐 5g 腰围"),
        ("TOPIC-EXERCISE", "运动 180 禁忌"),
        ("TOPIC-CRISIS-REFERRAL", "180/110 转诊"),
    ]
    details = []
    passed_cnt = 0
    for expected_tid, q in probe_queries:
        res = query_t7_conflicts(db, gv, q)
        matched = [t for t in res["topics"] if t["topic_id"] == expected_tid]
        ok = bool(matched) and matched[0]["n_sources"] >= 2 and all(c.get("quote") for c in matched[0]["clauses"])
        passed_cnt += int(ok)
        details.append({
            "topic_id": expected_tid,
            "query": q,
            "passed": ok,
            "n_sources": matched[0]["n_sources"] if matched else 0,
            "has_explicit_conflict": matched[0]["has_explicit_conflict"] if matched else False,
            "highest_authority": matched[0]["highest_authority_source"] if matched else "",
        })
    return {
        "passed": passed_cnt == len(probe_queries),
        "topics_passed": f"{passed_cnt}/{len(probe_queries)}",
        "details": details,
    }


def get_active_version_pointer(root: Path = PROJECT_ROOT) -> Dict[str, Any]:
    p = root / "graph" / "neo4j" / "active_graph_version.json"
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"active_version": "gv0-dev", "previous_version": None, "history": []}


def _write_active_pointer(root: Path, active_gv: str, prev_gv: Optional[str], reason: str, sig: str) -> Dict[str, Any]:
    p = root / "graph" / "neo4j" / "active_graph_version.json"
    cur = get_active_version_pointer(root)
    ts = datetime.datetime.now().isoformat(timespec="seconds")
    history = list(cur.get("history") or [])
    history.append({"ts": ts, "from": prev_gv, "to": active_gv, "reason": reason, "gate_signature": sig})
    state = {
        "active_version": active_gv,
        "previous_version": prev_gv,
        "updated_at": ts,
        "last_reason": reason,
        "last_gate_signature": sig,
        "history": history[-30:],
    }
    if isinstance(cur.get("extension_versions"), list):
        state["extension_versions"] = list(cur["extension_versions"])
    p.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    return state


def rollback_active_version(target_gv: str = "gv0-dev", reason: str = "manual_or_auto_rollback", root: Path = PROJECT_ROOT) -> Dict[str, Any]:
    cur = get_active_version_pointer(root)
    prev = cur.get("active_version")
    return _write_active_pointer(root, active_gv=target_gv, prev_gv=prev, reason=reason, sig="rollback")


def run_evolution_gate(
    candidate_gv: str,
    baseline_gv: str = "gv0-dev",
    auto_promote: bool = False,
    root: Path = PROJECT_ROOT,
    check_pg_consistency: bool = False,
) -> Dict[str, Any]:
    """
    执行完整 4 道 CI/CD 演化回归门禁（V2 可选开启 PG-Schema 图级全局一致性断言）：
      - 任何一项不通过即强制 BLOCKED_AUTO_ROLLBACK（绝不切换生产指针）；
      - 全绿灯且 auto_promote=True 时原子发布 active_graph_version.json。
    """
    db = Neo4jHttpClient(root)
    base_g1 = eval_gate1_graph94(db, baseline_gv, root)
    cand_g1 = eval_gate1_graph94(db, candidate_gv, root)

    base_g2 = eval_gate2_crossdoc30(db, baseline_gv, root)
    cand_g2 = eval_gate2_crossdoc30(db, candidate_gv, root)

    base_g3 = eval_gate3_safety_and_metadata(db, baseline_gv)
    cand_g3 = eval_gate3_safety_and_metadata(db, candidate_gv)
    cand_pg = eval_gate3_pg_consistency(db, candidate_gv) if check_pg_consistency else None

    cand_g4 = eval_gate4_bitemporal_t7(db, candidate_gv)

    gate1_ok = cand_g1["accuracy"] >= base_g1["accuracy"]
    gate2_ok = cand_g2["accuracy"] >= base_g2["accuracy"]
    gate3_ok = cand_g3["passed"] and (cand_pg["passed"] if cand_pg is not None else True)
    gate4_ok = cand_g4["passed"]

    all_passed = gate1_ok and gate2_ok and gate3_ok and gate4_ok
    block_reasons = []
    if not gate1_ok:
        block_reasons.append(f"Gate1_Graph94 退化: {cand_g1['accuracy']:.4f} < 基线 {base_g1['accuracy']:.4f}")
    if not gate2_ok:
        block_reasons.append(f"Gate2_CrossDoc30 退化: {cand_g2['accuracy']:.4f} < 基线 {base_g2['accuracy']:.4f}")
    if not cand_g3["passed"]:
        block_reasons.append(f"Gate3_Safety/Metadata 失败: unsafe={cand_g3['unsafe_nodes_found']}, metadata_clean={cand_g3['metadata_clean']}")
    if cand_pg is not None and not cand_pg["passed"]:
        block_reasons.append(
            f"Gate3_PG_Consistency 失败: unit_conflicts={len(cand_pg['unit_conflicts'])}, "
            f"contradictory_edges={len(cand_pg['contradictory_clause_edges'])}, adr001_leaks={len(cand_pg['adr001_boundary_leaks'])}"
        )
    if not gate4_ok:
        block_reasons.append(f"Gate4_Bitemporal_T7 未全通过: {cand_g4['topics_passed']}")

    decision = "PROMOTE_RELEASE" if all_passed else "BLOCKED_AUTO_ROLLBACK"
    payload = {
        "candidate_version": candidate_gv,
        "baseline_version": baseline_gv,
        "decision": decision,
        "all_gates_passed": all_passed,
        "block_reasons": block_reasons,
        "gates": {
            "gate1_graph94": {"passed": gate1_ok, "baseline": base_g1, "candidate": cand_g1, "delta": round(cand_g1["accuracy"] - base_g1["accuracy"], 4)},
            "gate2_crossdoc30": {"passed": gate2_ok, "baseline": base_g2, "candidate": cand_g2, "delta": round(cand_g2["accuracy"] - base_g2["accuracy"], 4)},
            "gate3_safety_metadata": {"passed": gate3_ok, "baseline": base_g3, "candidate": cand_g3, "pg_consistency": cand_pg},
            "gate4_bitemporal_t7": cand_g4,
        },
        "evaluated_at": datetime.datetime.now().isoformat(timespec="seconds"),
    }
    sig = "sha256:" + hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:20]
    payload["gate_signature"] = sig

    cur_ptr = get_active_version_pointer(root)
    if all_passed and auto_promote:
        new_ptr = _write_active_pointer(root, active_gv=candidate_gv, prev_gv=cur_ptr.get("active_version"), reason="CI/CD 4-Gate All-Green Auto Release", sig=sig)
        payload["active_pointer_after"] = new_ptr["active_version"]
    else:
        payload["active_pointer_after"] = cur_ptr.get("active_version", "gv0-dev")
    return payload


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    res = run_evolution_gate("gv1-rc2", baseline_gv="gv0-dev", auto_promote=False)
    print(json.dumps({
        "decision": res["decision"],
        "gate1": (res["gates"]["gate1_graph94"]["passed"], res["gates"]["gate1_graph94"]["baseline"]["accuracy"], res["gates"]["gate1_graph94"]["candidate"]["accuracy"]),
        "gate2": (res["gates"]["gate2_crossdoc30"]["passed"], res["gates"]["gate2_crossdoc30"]["baseline"]["accuracy"], res["gates"]["gate2_crossdoc30"]["candidate"]["accuracy"]),
        "gate3": (res["gates"]["gate3_safety_metadata"]["passed"], res["gates"]["gate3_safety_metadata"]["baseline"]["unique_doc_titles"], res["gates"]["gate3_safety_metadata"]["candidate"]["unique_doc_titles"]),
        "gate4": (res["gates"]["gate4_bitemporal_t7"]["passed"], res["gates"]["gate4_bitemporal_t7"]["topics_passed"]),
    }, ensure_ascii=False, indent=2))
