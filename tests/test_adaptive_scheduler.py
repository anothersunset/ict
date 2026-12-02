# -*- coding: utf-8 -*-
"""
OS-MemRAG 核心组件确定性单元测试（离线零 LLM 费用，秒级验证安全/熔断/幂等/标签合成不变式）。
运行：python3 tests/test_adaptive_scheduler.py
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from adaptive_scheduler.config import SchedulerConfig
from adaptive_scheduler.hot_cold_promoter import HotColdPromoter
from adaptive_scheduler.label_synthesizer import load_e0e2e3_40q_scores
from adaptive_scheduler.ontology_slot_gate import (
    BudgetCircuitBreaker,
    classify_query_prototype,
    is_garbled_query,
)


class TestOSMemRAGUnit(unittest.TestCase):
    def test_garbled_query_pre_flight_block(self):
        ok, reason = is_garbled_query("图中关于「*18/.4M-B.-@-1/*41%」的要点是怎么说明的？")
        self.assertTrue(ok, f"应拦截乱码废题，实际未拦截: {reason}")
        ok2, _ = is_garbled_query("表格中「肉类等量交换表」对应的数值是多少？")
        self.assertFalse(ok2, "正常表格题不应被误拦")

    def test_prototype_classification(self):
        self.assertEqual(classify_query_prototype("家庭血压监测的频次和时间有什么要求？"), "MEASUREMENT_PROTOCOL")
        self.assertEqual(classify_query_prototype("指南正文中关于「若双上臂收缩压测量值差异超过20mmHg」的规定？"), "THRESHOLD_ACTION")
        self.assertEqual(classify_query_prototype("表格中「肉类等量交换表」对应的数值（含单位）是多少？"), "TABLE_LOOKUP")
        self.assertEqual(classify_query_prototype("流程图中出现「肌无力」这一情形时下一步应进入哪个环节？"), "FLOWCHART_BRANCH")
        self.assertEqual(classify_query_prototype("指南中关于「静息最大左心室流出道压差>25mmHg」的运动禁忌？"), "CONTRAINDICATION_SAFETY")

    def test_budget_circuit_breaker_invariants(self):
        br = BudgetCircuitBreaker(max_l3_pages=2, min_clip_score=0.25, max_zero_gain_reads=1)
        # 低 CLIP 且无 PTE 命中 → 直接熔断
        allow, reason = br.allow_next_read(clip_score=0.18, pte_score=0.0)
        self.assertFalse(allow)
        self.assertIn("LOW_CLIP_SIMILARITY", reason)

        # 连续零增益早停
        br2 = BudgetCircuitBreaker(max_l3_pages=2, min_clip_score=0.25, max_zero_gain_reads=1)
        self.assertTrue(br2.allow_next_read(0.40)[0])
        br2.record_read(slot_gain=0, garbled=False)
        allow2, reason2 = br2.allow_next_read(0.45)
        self.assertFalse(allow2)
        self.assertIn("ZERO_GAIN_EARLY_STOP", reason2)

        # 触达最大读页上限
        br3 = BudgetCircuitBreaker(max_l3_pages=2, min_clip_score=0.25, max_zero_gain_reads=2)
        br3.record_read(slot_gain=1)
        br3.record_read(slot_gain=1)
        allow3, reason3 = br3.allow_next_read(0.50)
        self.assertFalse(allow3)
        self.assertIn("MAX_PAGES_BUDGET_REACHED", reason3)

    def test_hot_cold_promoter_idempotency_and_garble_guard(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = SchedulerConfig(state_dir=Path(td))
            promo = HotColdPromoter(cfg)
            # 1) 乱码页禁止晋升且记为 BLOCKED_GARBLED
            bad = promo.promote_page(
                {"source_id": "SRC-009", "page": 27, "text": "*18/.4M-B.-@-1", "zh_ratio": 0.1, "n_digits": 5, "garbled_blocked": True},
                {"page_matches_query": False, "slot_gain": 0},
                "综合指南知识型",
                "测试乱码",
            )
            self.assertFalse(bad["promoted"])
            # 2) 有效页首次晋升 + 再次晋升幂等合并槽位
            page_ok = {
                "source_id": "SRC-002", "page": 9,
                "text": "四、肉类等量交换表（每份提供 90kcal 能量）\n畜禽肉类 40～60g，鱼类 60～90g，蛋类 50～70g。",
                "zh_ratio": 0.65, "n_digits": 16, "garbled_blocked": False,
            }
            p1 = promo.promote_page(page_ok, {"page_matches_query": True, "slot_gain": 2, "filled_slots": ["exact_table_identity", "exact_numeric_value"]}, "表格与量化数值查询型", "肉类交换表")
            self.assertTrue(p1["promoted"])
            self.assertEqual(p1["hot_pool_size"], 1)
            p2 = promo.promote_page(page_ok, {"page_matches_query": True, "slot_gain": 1, "filled_slots": ["baseline_scope"]}, "表格与量化数值查询型", "肉类能量")
            self.assertTrue(p2["promoted"])
            self.assertEqual(p2["hot_pool_size"], 1, "同一物理页重复晋升应幂等不翻倍")
            # 确认三槽位合并落盘
            saved = json.loads(promo.hot_store_path.read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(set(saved["covered_slots"]), {"exact_table_identity", "exact_numeric_value", "baseline_scope"})

    def test_hot_pool_lru_capacity_eviction_and_touch_refresh(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = SchedulerConfig(state_dir=Path(td), max_hot_pages=2, hot_eviction_policy="lru")
            promo = HotColdPromoter(cfg)

            def _make_page(pno: int) -> dict:
                return {
                    "source_id": "SRC-002",
                    "page": pno,
                    "text": f"第{pno}页权威高血压膳食与运动指导条款完整正文内容，包含足够长度的临床说明、定量边界数值与随访要求。",
                    "zh_ratio": 0.72,
                    "n_digits": 6,
                    "garbled_blocked": False,
                }

            ver_ok = {"page_matches_query": True, "slot_gain": 1, "filled_slots": ["exact_numeric_value"]}
            r1 = promo.promote_page(_make_page(1), ver_ok, "表格型", "q1")
            r2 = promo.promote_page(_make_page(2), ver_ok, "表格型", "q2")
            self.assertTrue(r1["promoted"])
            self.assertTrue(r2["promoted"])
            # 读路径命中 P1：刷新 P1 LRU 序号与 hit_count（因此最冷页变为 P2 而非 P1）
            touched = promo.touch_hot_pages(["HOT-SRC-002_P001"])
            self.assertEqual(touched, 1)

            r3 = promo.promote_page(_make_page(3), ver_ok, "表格型", "q3")
            self.assertEqual(r3["hot_pool_size"], 2)
            self.assertEqual(r3["evicted_pages"], ["HOT-SRC-002_P002"])

            st = promo.stats()
            self.assertEqual(st["hot_promoted_pages"], 2)
            self.assertEqual(st["hot_page_ids"], ["HOT-SRC-002_P001", "HOT-SRC-002_P003"])

            e4 = json.loads(promo.e4_v2_path.read_text(encoding="utf-8"))
            self.assertEqual(e4["SRC-002_P002"]["status"], "EVICTED_TO_COLD_L3")
            self.assertEqual(e4["SRC-002_P002"]["eviction_count"], 1)
            self.assertEqual(e4["SRC-002_P001"]["status"], "HOT_PROMOTED_L2")

            # 校验 P1 hit_count 已因 touch_hot_pages 增至 2
            hot_rows = {
                json.loads(ln)["chunk_id"]: json.loads(ln)
                for ln in promo.hot_store_path.read_text(encoding="utf-8").splitlines()
                if ln.strip()
            }
            self.assertEqual(hot_rows["HOT-SRC-002_P001"]["hit_count"], 2)

    def test_40q_label_alignment(self):
        ds = load_e0e2e3_40q_scores(ROOT)
        self.assertEqual(len(ds), 40)
        e0_avg = sum(x["scores"]["E0"] for x in ds) / 40
        e2_avg = sum(x["scores"]["E2"] for x in ds) / 40
        e3_avg = sum(x["scores"]["E3"] for x in ds) / 40
        # 严格校验口径与定稿一致：0.591 / 0.910 / 0.951
        self.assertAlmostEqual(e0_avg, 0.591, places=2)
        self.assertAlmostEqual(e2_avg, 0.910, places=2)
        self.assertAlmostEqual(e3_avg, 0.951, places=2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
