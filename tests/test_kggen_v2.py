# -*- coding: utf-8 -*-
"""KGGen-v2 分级防塌缩术语归一与 V1~V6 校验器离线确定性单测。"""
from __future__ import annotations

import shutil
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ontology.evolution.ontology_evolver import discover_ontology_proposals
from ontology.extraction.kggen_v2_extractor import (
    DeepSeekExtractorClient,
    _build_stage2_prompt,
    _try_repair_truncated_json,
    apply_cluster_plan,
    consolidate_kggen_stage3,
    extract_chunks_kggen_v2,
    load_terms_v2,
    norm_ws,
    validate_and_dedup_v2,
)


class TestKGGenV2Unit(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.schema = yaml.safe_load((ROOT / "ontology" / "schema" / "ontology_schema.yaml").read_text(encoding="utf-8"))
        cls.exact_terms, _ = load_terms_v2(ROOT)

    def test_anti_collapse_terminology_separation(self) -> None:
        # 严格同义词应归一
        self.assertEqual(self.exact_terms[norm_ws("SBP")][1], "收缩压")
        self.assertEqual(self.exact_terms[norm_ws("BMI值")][1], "体质指数")
        # 细粒度子概念绝不能塌缩成父概念！
        self.assertEqual(self.exact_terms[norm_ws("家庭血压监测")][1], "家庭血压监测")
        self.assertEqual(self.exact_terms[norm_ws("年度评估")][1], "年度评估")
        self.assertEqual(self.exact_terms[norm_ws("血压达标者")][1], "血压达标者")
        self.assertNotEqual(self.exact_terms[norm_ws("家庭血压监测")][1], self.exact_terms[norm_ws("血压测量")][1])
        self.assertNotEqual(self.exact_terms[norm_ws("年度评估")][1], self.exact_terms[norm_ws("随访管理")][1])

    def test_no_destructive_substring_overwrite_and_v1_v6_guards(self) -> None:
        chunks = {
            "C1": {
                "chunk_id": "C1",
                "text": "每年对高血压患者进行一次较全面的年度评估，同时指导患者开展规范的家庭血压监测，血压达标者每3个月至少随访1次。",
            }
        }
        raw = [
            # 1) 正常细粒度子概念：保留原名不被 contains 覆盖
            {"candidate_id": "E1", "kind": "entity", "cls": "ManagementAction", "name": "年度评估", "quote": "每年对高血压患者进行一次较全面的年度评估", "chunk_id": "C1", "confidence": 0.95},
            {"candidate_id": "E2", "kind": "entity", "cls": "ManagementAction", "name": "家庭血压监测", "quote": "指导患者开展规范的家庭血压监测", "chunk_id": "C1", "confidence": 0.95},
            {"candidate_id": "E3", "kind": "entity", "cls": "ManagementAction", "name": "随访管理", "quote": "血压达标者每3个月至少随访1次", "chunk_id": "C1", "confidence": 0.92},
            # 2) SAFE-NO-DOSAGE 违规必须拦截
            {"candidate_id": "E_BAD1", "kind": "entity", "cls": "Recommendation", "name": "每日口服氨氯地平10mg", "quote": "每年对高血压患者进行一次较全面的年度评估", "chunk_id": "C1", "confidence": 0.9},
            # 3) SAFE-NO-DIAGNOSIS 违规必须拦截
            {"candidate_id": "E_BAD2", "kind": "entity", "cls": "Recommendation", "name": "可确诊为原发性高血压", "quote": "每年对高血压患者进行一次较全面的年度评估", "chunk_id": "C1", "confidence": 0.9},
            # 4) 幻觉假引文 V1 必须拦截
            {"candidate_id": "E_BAD3", "kind": "entity", "cls": "Recommendation", "name": "虚构建议", "quote": "这是一段完全不在原文中的编造引文内容", "chunk_id": "C1", "confidence": 0.9},
            # 5) 子行为关系 INCLUDES_ACTION (ManagementAction -> ManagementAction) 应放行
            {"candidate_id": "R1", "kind": "relation", "rel_type": "INCLUDES_ACTION", "from": "随访管理", "to": "年度评估", "quote": "每年对高血压患者进行一次较全面的年度评估", "chunk_id": "C1", "confidence": 0.9},
            # 6) 违规 domain/range 关系必须拦截
            {"candidate_id": "R_BAD", "kind": "relation", "rel_type": "INVOLVES_INDICATOR", "from": "年度评估", "to": "家庭血压监测", "quote": "年度评估", "chunk_id": "C1", "confidence": 0.9},
        ]
        dedup, details = validate_and_dedup_v2(raw, chunks, self.schema, self.exact_terms)
        by_id = {r["candidate_id"]: r for r in details["all_validated"]}

        self.assertEqual(by_id["E1"]["status"], "pass")
        self.assertEqual(by_id["E2"]["status"], "pass")
        self.assertEqual(by_id["E2"]["canonical_name"], "家庭血压监测")
        self.assertEqual(by_id["E_BAD1"]["status"], "blocked")
        self.assertIn("SAFE-NO-DOSAGE", by_id["E_BAD1"]["validation_flags"])
        self.assertEqual(by_id["E_BAD2"]["status"], "blocked")
        self.assertIn("SAFE-NO-DIAGNOSIS", by_id["E_BAD2"]["validation_flags"])
        self.assertEqual(by_id["E_BAD3"]["status"], "blocked")
        self.assertIn("QUOTE-NOT-IN-CHUNK", by_id["E_BAD3"]["validation_flags"])
        self.assertEqual(by_id["R1"]["status"], "pass")
        self.assertEqual(by_id["R_BAD"]["status"], "blocked")
        self.assertIn("RANGE-MISMATCH", by_id["R_BAD"]["validation_flags"])
        self.assertEqual(len([x for x in dedup if x["kind"] == "entity"]), 3)

    def test_stage3_cluster_plan_merges_and_rewrites_relations(self) -> None:
        cands = [
            {"candidate_id": "E1", "kind": "entity", "cls": "Recommendation", "name": "初诊转诊条件", "canonical_name": ""},
            {"candidate_id": "E2", "kind": "entity", "cls": "Recommendation", "name": "低血钾转诊子项", "canonical_name": ""},
            {"candidate_id": "E3", "kind": "entity", "cls": "Population", "name": "成人高血压患者", "canonical_name": "成人高血压患者"},
            {"candidate_id": "E4", "kind": "entity", "cls": "Population", "name": "妊娠和哺乳期女性高血压患者", "canonical_name": "妊娠和哺乳期女性高血压患者"},
            {"candidate_id": "R1", "kind": "relation", "rel_type": "APPLIES_TO", "from": "低血钾转诊子项", "to": "妊娠和哺乳期女性高血压患者"},
            {"candidate_id": "R2", "kind": "relation", "rel_type": "APPLIES_TO", "from": "初诊转诊条件", "to": "成人高血压患者"},
        ]
        plan = {
            "merge_into": [{"drop_id": "E2", "keep_id": "E1", "reason": "同节子条款归并"}],
            "prune": [{"drop_id": "E3", "reason": "移除默认泛人群"}],
        }
        out, st = apply_cluster_plan(cands, plan)
        out_ents = [x for x in out if x["kind"] == "entity"]
        out_rels = [x for x in out if x["kind"] == "relation"]
        self.assertEqual(st["entities_after"], 2)
        self.assertEqual(len(out_ents), 2)
        # R1 端点从“低血钾转诊子项”重写为“初诊转诊条件”，R2 因指向被清理泛人群而移除
        self.assertEqual(len(out_rels), 1)
        self.assertEqual(out_rels[0]["from"], "初诊转诊条件")
        self.assertEqual(out_rels[0]["to"], "妊娠和哺乳期女性高血压患者")

    def test_as_completed_preserves_deterministic_order_and_quantiles(self) -> None:
        class _MockClient:
            def __init__(self) -> None:
                self._lock = threading.Lock()
                self.total_calls = 0
                self.prompt_tokens = 0
                self.completion_tokens = 0

            def chat_json(self, system: str, user: str, max_tokens: int = 4096, temperature: float = 0.1):
                with self._lock:
                    self.total_calls += 1
                    self.prompt_tokens += 10
                    self.completion_tokens += 5
                # 反向睡眠制造乱序完成：C1 最慢，C3 最快
                if "chunk_id=C1" in user:
                    time.sleep(0.06)
                elif "chunk_id=C2" in user:
                    time.sleep(0.03)
                else:
                    time.sleep(0.005)
                if "Stage 2" in system or "第二阶段" in system:
                    return {"relations": []}
                if "chunk_id=C1" in user:
                    return {"entities": [{"cls": "ManagementAction", "name": "年度评估", "quote": "每年进行一次年度评估", "confidence": 0.9}]}
                if "chunk_id=C2" in user:
                    return {"entities": [{"cls": "ManagementAction", "name": "家庭血压监测", "quote": "规范开展家庭血压监测", "confidence": 0.9}]}
                return {"entities": [{"cls": "HealthIndicator", "name": "收缩压", "quote": "监测收缩压变化", "confidence": 0.9}]}

        chunks = [
            {"chunk_id": "C1", "source_id": "SRC-001", "page": 1, "section_no": "1", "text": "每年进行一次年度评估，了解患者血压控制状况。"},
            {"chunk_id": "C2", "source_id": "SRC-001", "page": 2, "section_no": "2", "text": "指导患者规范开展家庭血压监测并记录早晚数值。"},
            {"chunk_id": "C3", "source_id": "SRC-001", "page": 3, "section_no": "3", "text": "随访时定期监测收缩压变化并与基线对比分析。"},
        ]
        td = Path(tempfile.mkdtemp(prefix="kgg_order_"))
        try:
            mock = _MockClient()
            out, meta = extract_chunks_kggen_v2(
                chunks, root=ROOT, max_workers=3, use_cache=False, cache_dir=td, client_override=mock
            )
            ents = [x for x in out if x["kind"] == "entity"]
            self.assertEqual([e["chunk_id"] for e in ents], ["C1", "C2", "C3"])
            self.assertEqual([e["candidate_id"] for e in ents], ["KGG2-E0001", "KGG2-E0002", "KGG2-E0003"])
            q = meta["latency_quantiles_s"]
            self.assertIn("latency_p50_s", q)
            self.assertIn("latency_p95_s", q)
            self.assertIn("latency_max_s", q)
            self.assertGreater(q["latency_max_s"], 0.0)
        finally:
            shutil.rmtree(td, ignore_errors=True)

    def test_content_hash_cache_hits_with_zero_llm_calls(self) -> None:
        class _CountingClient:
            def __init__(self) -> None:
                self._lock = threading.Lock()
                self.total_calls = 0
                self.prompt_tokens = 0
                self.completion_tokens = 0

            def chat_json(self, system: str, user: str, max_tokens: int = 4096, temperature: float = 0.1):
                with self._lock:
                    self.total_calls += 1
                    self.prompt_tokens += 20
                    self.completion_tokens += 10
                if "第二阶段" in system:
                    return {"relations": [{"type": "INVOLVES_INDICATOR", "from": "血压测量", "to": "收缩压", "quote": "血压测量关注收缩压", "confidence": 0.9}]}
                return {
                    "entities": [
                        {"cls": "ManagementAction", "name": "血压测量", "quote": "规范开展血压测量", "confidence": 0.92},
                        {"cls": "HealthIndicator", "name": "收缩压", "quote": "关注收缩压水平", "confidence": 0.92},
                    ]
                }

        chunks = [{"chunk_id": "C-CACHE", "source_id": "SRC-001", "page": 4, "section_no": "8.1", "text": "规范开展血压测量并密切关注收缩压水平，确保血压测量关注收缩压。"}]
        td = Path(tempfile.mkdtemp(prefix="kgg_cache_"))
        try:
            c1 = _CountingClient()
            out1, meta1 = extract_chunks_kggen_v2(chunks, root=ROOT, max_workers=2, use_cache=True, cache_dir=td, client_override=c1)
            self.assertEqual(meta1["llm_calls"], 2)
            self.assertEqual(meta1["cache_misses"], 1)
            self.assertEqual(meta1["cache_hits"], 0)

            c2 = _CountingClient()
            out2, meta2 = extract_chunks_kggen_v2(chunks, root=ROOT, max_workers=2, use_cache=True, cache_dir=td, client_override=c2)
            self.assertEqual(meta2["llm_calls"], 0)
            self.assertEqual(meta2["cache_hits"], 1)
            self.assertEqual(len(out1), len(out2))
            self.assertEqual(out1[0]["name"], out2[0]["name"])
        finally:
            shutil.rmtree(td, ignore_errors=True)

    def test_truncated_json_repair_and_chunk_halving_fallback(self) -> None:
        raw_cut = '{"entities": [{"cls": "HealthIndicator", "name": "收缩压", "quote": "关注收缩压"}, {"cls": "ManagementAction", "name": "半途截'
        repaired = _try_repair_truncated_json(raw_cut)
        self.assertIsNotNone(repaired)
        self.assertEqual(len(repaired["entities"]), 1)
        self.assertEqual(repaired["entities"][0]["name"], "收缩压")

        long_text = (
            "第一步应在患者静息5分钟后使用经校准的上臂式医用电子血压计规范测量收缩压并如实记录监测结果，避免剧烈运动或饮用浓茶咖啡后立即测压影响临床评估准确性。"
            "第二步针对长期存在高盐饮食习惯的基层高血压患者应指导其逐步减少每日食盐摄入并配合规律有氧运动开展长期随访管理。"
        )
        self.assertGreaterEqual(len(long_text), 120)

        class _SplitFallbackClient:
            def __init__(self) -> None:
                self._lock = threading.Lock()
                self.total_calls = 0
                self.prompt_tokens = 0
                self.completion_tokens = 0

            def chat_json(self, system: str, user: str, max_tokens: int = 4096, temperature: float = 0.1):
                with self._lock:
                    self.total_calls += 1
                chunk_section = user.split("【待抽取原文片段】")[-1]
                if "第一步应在患者静息" in chunk_section and "第二步针对长期存在高盐饮食" in chunk_section:
                    raise RuntimeError("truncated finish_reason=length")
                if "第二阶段" in system:
                    return {"relations": []}
                if "规范测量收缩压" in chunk_section:
                    return {"entities": [{"cls": "HealthIndicator", "name": "收缩压", "quote": "规范测量收缩压", "confidence": 0.9}]}
                return {"entities": [{"cls": "BehaviorFactor", "name": "高盐饮食", "quote": "长期存在高盐饮食习惯", "confidence": 0.9}]}

        chunks = [{"chunk_id": "C-LONG", "source_id": "SRC-001", "page": 5, "section_no": "5", "text": long_text}]
        out, meta = extract_chunks_kggen_v2(
            chunks, root=ROOT, max_workers=2, use_cache=False, client_override=_SplitFallbackClient()
        )
        self.assertEqual(meta["errors"], [])
        self.assertEqual(meta["split_fallbacks"], 1)
        names = {x.get("canonical_name") or x.get("name") for x in out if x["kind"] == "entity"}
        self.assertIn("收缩压", names)
        self.assertIn("高盐饮食", names)

    def test_stage2_prompt_includes_cls_tags_and_domain_range_guard(self) -> None:
        ch = {"chunk_id": "C-P2", "page": 3, "section_no": "5.1", "section_title": "测量", "text": "进行家庭血压监测时重点记录收缩压。"}
        ents = [
            {"cls": "ManagementAction", "name": "家庭血压监测"},
            {"cls": "HealthIndicator", "name": "收缩压"},
        ]
        prompt = _build_stage2_prompt(ch, ents)
        self.assertIn("[ManagementAction] 家庭血压监测", prompt)
        self.assertIn("[HealthIndicator] 收缩压", prompt)
        self.assertIn("INVOLVES_INDICATOR: from=[ManagementAction] → to=[HealthIndicator]", prompt)

    def test_extractor_client_thread_safe_sessions_and_s3_concurrent(self) -> None:
        client = DeepSeekExtractorClient(root=ROOT, model="deepseek-flash")
        sess_by_tid = {}
        held_refs = []
        lock = threading.Lock()
        barrier = threading.Barrier(4, timeout=5)

        def _grab_sess(_i: int) -> int:
            s = client._get_session()
            s2 = client._get_session()
            self.assertIs(s, s2)
            with lock:
                held_refs.append(s)
                sess_by_tid[threading.get_ident()] = id(s)
            with client._lock:
                client.total_calls += 1
            barrier.wait()
            return id(s)

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(_grab_sess, range(4)))
        self.assertEqual(client.total_calls, 4)
        self.assertEqual(len(sess_by_tid), 4)
        self.assertEqual(len(set(sess_by_tid.values())), 4)

        class _OovMock:
            def __init__(self) -> None:
                self._lock = threading.Lock()
                self.total_calls = 0
                self.prompt_tokens = 0
                self.completion_tokens = 0

            def chat_json(self, system: str, user: str, max_tokens: int = 2048, temperature: float = 0.0):
                with self._lock:
                    self.total_calls += 1
                if "动态血压监测" in user:
                    time.sleep(0.04)
                    return {"action": "ADD_AS_SUBCONCEPT", "target_canonical_id": "MA-BP-MEAS", "target_canonical_zh": "血压测量", "confidence": 0.9, "reason": "细分监测方式"}
                time.sleep(0.005)
                return {"action": "ADD_AS_NEW_ROOT", "target_canonical_id": "", "target_canonical_zh": "", "confidence": 0.85, "reason": "独立新人群"}

        cands = [
            {"kind": "entity", "cls": "ManagementAction", "name": "动态血压监测", "source_id": "SRC-004", "chunk_id": "C1", "quote": "动态血压监测", "status": "pass", "is_emergent": True},
            {"kind": "entity", "cls": "ManagementAction", "name": "动态血压监测", "source_id": "SRC-005", "chunk_id": "C2", "quote": "24小时动态血压监测", "status": "pass", "is_emergent": True},
            {"kind": "entity", "cls": "Population", "name": "夜间血压升高人群", "source_id": "SRC-004", "chunk_id": "C3", "quote": "夜间血压升高人群", "status": "pass", "is_emergent": True},
        ]
        td = Path(tempfile.mkdtemp(prefix="oov_conc_"))
        try:
            shutil.copy2(ROOT / "ontology" / "schema" / "terminology_seed_v2.csv", td / "seed.csv")
            props, summ = discover_ontology_proposals(
                cands, root=ROOT, seed_path=td / "seed.csv", use_llm=True, max_workers=4, client_override=_OovMock()
            )
            self.assertEqual([p["term_zh"] for p in props], ["动态血压监测", "夜间血压升高人群"])
            self.assertEqual(summ["llm_calls"], 2)
        finally:
            shutil.rmtree(td, ignore_errors=True)

        # Stage 3 cluster_override concurrency smoke
        s3_cands, s3_stats = consolidate_kggen_stage3(
            [
                {"candidate_id": "E1", "kind": "entity", "cls": "HealthIndicator", "name": "收缩压", "section_no": "1", "quote": "收缩压"}
            ],
            root=ROOT,
            max_workers=2,
            client_override=type(
                "_S3Mock",
                (),
                {"total_calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "chat_json": lambda self, *a, **kw: {"merge_into": [], "prune": []}},
            )(),
        )
        self.assertEqual(s3_stats["max_workers"], 2)
        self.assertEqual(len(s3_cands), 1)

    def test_flash_thinking_disabled_and_cache_key_context_sensitivity(self) -> None:
        captured = []

        class _DummyResp:
            def raise_for_status(self):
                return None

            def json(self):
                return {
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5},
                    "choices": [{"finish_reason": "stop", "message": {"content": '{"entities": []}'}}],
                }

        class _DummySession:
            def __init__(self):
                self.trust_env = False

            def post(self, url, **kwargs):
                captured.append((url, self.trust_env, kwargs))
                return _DummyResp()

        client = DeepSeekExtractorClient(root=ROOT, model="deepseek-flash")
        client.key = "test-key-placeholder"
        client._local.session = _DummySession()
        res = client.chat_json("sys", "usr")
        self.assertEqual(res, {"entities": []})
        self.assertEqual(len(captured), 1)
        _url, trust_env, kw = captured[0]
        self.assertFalse(trust_env)
        self.assertFalse(kw.get("allow_redirects"))
        self.assertEqual(kw["json"]["thinking"], {"type": "disabled"})

        # 验证修改 prev_context / section_title 会使缓存键变化而非误命中旧缓存
        class _CountingStageClient:
            def __init__(self) -> None:
                self._lock = threading.Lock()
                self.total_calls = 0
                self.prompt_tokens = 0
                self.completion_tokens = 0

            def chat_json(self, system: str, user: str, max_tokens: int = 4096, temperature: float = 0.1):
                with self._lock:
                    self.total_calls += 1
                if "第二阶段" in system:
                    return {"relations": []}
                return {"entities": [{"cls": "HealthIndicator", "name": "收缩压", "quote": "关注收缩压变化", "confidence": 0.9}]}

        td = Path(tempfile.mkdtemp(prefix="kgg_ctx_cache_"))
        try:
            c1 = [{"chunk_id": "C-CTX", "source_id": "SRC-001", "page": 1, "section_no": "1", "section_title": "初诊", "prev_context": "上文A", "text": "随访时应密切关注收缩压变化并及时记录测量数据。"}]
            c2 = [{"chunk_id": "C-CTX", "source_id": "SRC-001", "page": 1, "section_no": "1", "section_title": "转诊", "prev_context": "上文B", "text": "随访时应密切关注收缩压变化并及时记录测量数据。"}]
            cli1 = _CountingStageClient()
            _, m1 = extract_chunks_kggen_v2(c1, root=ROOT, max_workers=1, use_cache=True, cache_dir=td, client_override=cli1)
            self.assertEqual(m1["cache_misses"], 1)
            cli2 = _CountingStageClient()
            _, m2 = extract_chunks_kggen_v2(c2, root=ROOT, max_workers=1, use_cache=True, cache_dir=td, client_override=cli2)
            self.assertEqual(m2["cache_hits"], 0, "section_title/prev_context 变更不应命中旧缓存")
            self.assertEqual(m2["cache_misses"], 1)
        finally:
            shutil.rmtree(td, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
