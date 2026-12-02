# -*- coding: utf-8 -*-
"""
方案 C（双时序跨指南冲突图谱 + 受控演化 CI/CD 门禁）离线确定性单元测试。
运行：python3 tests/test_bitemporal_evolution.py
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from graph.neo4j.bitemporal_evolution import (
    AUTHORITY_MAP,
    CROSS_GUIDELINE_TOPICS,
    VALID_NODE_LABELS,
    VALID_REL_TYPES,
    build_bitemporal_version,
    chunked_rows,
    delete_graph_version,
    load_source_catalog,
    verify_clause_grounding,
)
from graph.neo4j.incremental_loader import apply_v2_delta_to_neo4j


class _MockNeo4jDb:
    def __init__(self, fake_nodes, fake_rels):
        self.fake_nodes = fake_nodes
        self.fake_rels = fake_rels
        self.calls = []
        self.query_count = 0
        self._seq = 0

    def run(self, statement: str, parameters=None):
        self.query_count += 1
        params = parameters or {}
        self.calls.append((statement, params))
        if "RETURN count(*) AS c" in statement:
            return [{"c": 0}]
        if "RETURN elementId(n) AS eid" in statement:
            return list(self.fake_nodes)
        if "RETURN elementId(a) AS ae" in statement:
            return list(self.fake_rels)
        if "RETURN row.src_eid AS src_eid" in statement:
            out = []
            for r in params.get("rows", []):
                self._seq += 1
                out.append({"src_eid": r["src_eid"], "new_eid": f"4:mock:{self._seq}"})
            return out
        if "RETURN row.clause_id AS cid" in statement:
            out = []
            for r in params.get("rows", []):
                self._seq += 1
                out.append({"cid": r["clause_id"], "new_eid": f"4:mockcl:{self._seq}", "eid": f"4:mockcl:{self._seq}"})
            return out
        if "RETURN row.sid AS sid" in statement:
            out = []
            for r in params.get("rows", []):
                self._seq += 1
                out.append({"sid": r["sid"], "new_eid": f"4:mockdoc:{self._seq}"})
            return out
        if "RETURN row.name AS name" in statement:
            out = []
            for r in params.get("rows", []):
                self._seq += 1
                out.append({"name": r["name"], "eid": f"4:mockent:{self._seq}"})
            return out
        if "RETURN row.fid AS fid" in statement:
            out = []
            for r in params.get("rows", []):
                self._seq += 1
                out.append({"fid": r["fid"], "eid": f"4:mockfrag:{self._seq}"})
            return out
        if "RETURN DISTINCT c.topic_id AS tid" in statement:
            return []
        if "RETURN count(n) AS n_nodes" in statement:
            return [{"n_nodes": self._seq}]
        if "RETURN count(r) AS n_rels" in statement:
            return [{"n_rels": len(self.fake_rels)}]
        if "RETURN count(n) AS c" in statement:
            return [{"c": self._seq}]
        if "RETURN count(r) AS c" in statement:
            return [{"c": len(self.fake_rels)}]
        return []


class TestBitemporalEvolutionUnit(unittest.TestCase):
    def test_all_clauses_grounded_in_local_corpus(self):
        g = verify_clause_grounding(ROOT)
        self.assertGreaterEqual(g["total_clauses"], 15)
        self.assertEqual(g["grounded_in_corpus"], g["total_clauses"], f"未锚定条款: {g['missing']}")

    def test_source_catalog_and_authority_hierarchy(self):
        cat = load_source_catalog(ROOT)
        for sid in ("SRC-001", "SRC-002", "SRC-003", "SRC-004", "SRC-005"):
            self.assertIn(sid, cat)
            self.assertIn(sid, AUTHORITY_MAP)
            self.assertTrue(len(cat[sid]["title"]) >= 6)
        # 卫生行业标准 WS/T 872 权威等级必须最高 (rank=1)
        self.assertEqual(AUTHORITY_MAP["SRC-001"]["authority_rank"], 1)
        self.assertLess(AUTHORITY_MAP["SRC-001"]["authority_rank"], AUTHORITY_MAP["SRC-005"]["authority_rank"])

    def test_cross_guideline_relations_in_whitelist(self):
        self.assertIn("GuidelineClause", VALID_NODE_LABELS)
        for rel_t in ("CONFLICTS_WITH", "SUPERSEDES", "COMPLEMENTS"):
            self.assertIn(rel_t, VALID_REL_TYPES)
        for topic in CROSS_GUIDELINE_TOPICS:
            cids = {c["clause_id"] for c in topic["clauses"]}
            for a, rtype, b, note in topic["relations"]:
                self.assertIn(a, cids)
                self.assertIn(b, cids)
                self.assertIn(rtype, VALID_REL_TYPES)
                self.assertTrue(len(note) >= 10)

    def test_cannot_delete_protected_baselines(self):
        with self.assertRaises(ValueError):
            delete_graph_version("gv0-dev", ROOT)
        with self.assertRaises(ValueError):
            delete_graph_version("gv1-rc2", ROOT)

    def test_build_bitemporal_protects_gv1_rc2_and_filters_unsafe_labels(self):
        mock_db = _MockNeo4jDb([], [])
        with self.assertRaises(ValueError):
            build_bitemporal_version(src_gv="gv0-dev", dst_gv="gv1-rc2", root=ROOT, db_override=mock_db)
        with self.assertRaises(ValueError):
            build_bitemporal_version(src_gv="gv1-rc2", dst_gv="gv0-dev", root=ROOT, db_override=mock_db)
        self.assertEqual(mock_db.query_count, 0, "保护断言应在发起任何 DB 查询前拦截")

        batches = chunked_rows(list(range(5)), batch_size=2)
        self.assertEqual([len(b) for b in batches], [2, 2, 1])

        fake_nodes = [
            {"eid": "n:ok", "labels": ["HealthIndicator"], "props": {"name": "收缩压"}},
            {"eid": "n:bad", "labels": ["InjectedEvilLabel"], "props": {"name": "bad"}},
        ]
        fake_rels = [
            {"ae": "n:ok", "be": "n:ok", "rt": "EVIL_REL", "props": {}},
        ]
        mock_db2 = _MockNeo4jDb(fake_nodes, fake_rels)
        build_bitemporal_version(src_gv="gv0-dev", dst_gv="gv-safe-tmp", root=ROOT, db_override=mock_db2)
        stmts = [s for s, _ in mock_db2.calls]
        self.assertFalse(any("InjectedEvilLabel" in s for s in stmts))
        self.assertFalse(any("EVIL_REL" in s for s in stmts))

    def test_build_bitemporal_uses_unwind_batching_with_element_id(self):
        fake_nodes = [
            {"eid": f"s:{i}", "labels": ["GuidelineDocument"], "props": {"doc_id": f"SRC-00{i}", "name": f"doc{i}"}}
            for i in range(1, 6)
        ] + [
            {"eid": f"e:{i}", "labels": ["HealthIndicator"], "props": {"name": f"指标{i}"}}
            for i in range(7)
        ]
        fake_rels = [
            {"ae": "e:0", "be": f"e:{i}", "rt": "RELATED_TO", "props": {}}
            for i in range(1, 7)
        ] + [
            {"ae": "e:1", "be": "s:1", "rt": "PART_OF", "props": {}}
            for _ in range(4)
        ]
        mock_db = _MockNeo4jDb(fake_nodes, fake_rels)
        res = build_bitemporal_version(
            src_gv="gv0-dev",
            dst_gv="gv-unit-tmp",
            root=ROOT,
            db_override=mock_db,
            batch_size=5,
        )
        stmts = [s for s, _p in mock_db.calls]
        unwind_stmts = [s for s in stmts if s.startswith("UNWIND $rows")]
        self.assertGreaterEqual(len(unwind_stmts), 6)
        self.assertTrue(any("elementId(a) = row.na" in s for s in unwind_stmts))
        self.assertFalse(any("clone_src_uid" in s for s in stmts))
        self.assertLessEqual(res["db_calls"], 28)

    def test_incremental_loader_uses_unwind_and_protects_baselines(self):
        with self.assertRaises(ValueError):
            apply_v2_delta_to_neo4j("gv0-dev", "gv1-rc2", [], root=ROOT)
        with self.assertRaises(ValueError):
            apply_v2_delta_to_neo4j("gv1-rc2", "gv0-dev", [], root=ROOT)

        fake_nodes = [
            {"eid": "b:0", "labels": ["GuidelineDocument"], "props": {"doc_id": "SRC-001@gv1-rc2", "source_id": "SRC-001", "name": "国标"}},
            {"eid": "b:1", "labels": ["ChronicCondition"], "props": {"name": "高血压"}},
        ]
        fake_rels = [
            {"ae": "b:1", "be": "b:0", "rt": "PART_OF", "props": {}},
        ]
        mock_db = _MockNeo4jDb(fake_nodes, fake_rels)
        delta_cands = [
            {"kind": "entity", "cls": "ManagementAction", "name": f"管理动作{i}", "chunk_id": f"C{i}", "quote": f"原文引文{i}", "source_id": "SRC-004", "page": i, "status": "pass"}
            for i in range(5)
        ] + [
            {"kind": "entity", "cls": "HealthIndicator", "name": "收缩压", "chunk_id": "C9", "quote": "收缩压引文", "source_id": "SRC-004", "page": 9, "status": "pass"},
            {"kind": "relation", "rel_type": "INVOLVES_INDICATOR", "from": "管理动作0", "to": "收缩压", "quote": "管理动作0测收缩压", "status": "pass"},
        ]
        rep = apply_v2_delta_to_neo4j(
            base_gv="gv1-rc2",
            target_gv="gv-inc-unit-tmp",
            completed_candidates=delta_cands,
            root=ROOT,
            db_override=mock_db,
            batch_size=3,
        )
        stmts = [s for s, _p in mock_db.calls]
        unwind_stmts = [s for s in stmts if s.startswith("UNWIND $rows")]
        self.assertGreaterEqual(len(unwind_stmts), 7)
        self.assertTrue(any("MERGE (n:ManagementAction" in s and s.startswith("UNWIND $rows") for s in unwind_stmts))
        self.assertFalse(any("clone_src_uid" in s for s in stmts))
        self.assertEqual(rep["delta_entities_merged"], 6)
        self.assertEqual(rep["delta_relations_merged"], 1)
        self.assertLessEqual(rep["db_calls"], 30)


if __name__ == "__main__":
    unittest.main(verbosity=2)
