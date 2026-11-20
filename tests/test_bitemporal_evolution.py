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
    delete_graph_version,
    load_source_catalog,
    verify_clause_grounding,
)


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

    def test_cannot_delete_gv0_dev_baseline(self):
        with self.assertRaises(ValueError):
            delete_graph_version("gv0-dev", ROOT)


if __name__ == "__main__":
    unittest.main(verbosity=2)
