# -*- coding: utf-8 -*-
"""
模块 2：本体槽位驱动的“缺页中断”闸门（Ontology-Guided Page-Fault Gate）+ 探索预算熔断器。

算法差异化创新（直接修复原版 CRAG v1 在 crag_gate_experiment.py 中暴露的两大核心缺陷）：
  1. 治“虚假置信（False Confidence）”（原版 G2：chunk 命中 1.0 被放行，但覆盖仅 1/3）：
     - 不再依赖单一 relevance score 或 LLM 笼统 overall；
     - 将查询映射到临床本体 Schema（ontology_schema.yaml）定义的必需槽位清单，逐槽核验
       L1 图谱 + L2 文本的实证覆盖率（slot_coverage）；
     - 即使 max_chunk_score = 1.0，只要任一必需临床槽位缺失（如命中“20mmHg”却缺“锁骨下动脉狭窄”
       或“转诊动作”），确定性状态机立刻捕获 false_confidence_caught=True 并抛出 PARTIAL_FAULT 缺页中断！
  2. 治“过度误触发（False Alarm）”（原版 G1：家庭血压监测文本已齐备 5/6，却因评价器编造题外需求误触 E3）：
     - 约束核验器只针对当前题型必需槽位做闭合检查，不引入题干未问的衍生项；
     - 全部必需槽位已实证且最高分达标 → 直接 PAGE_HIT 走 L2 精炼生成，零 VLM 开销。
  3. 治“探索无上界（69 分钟 77 次 CLIP / 17 分钟乱码空转）”：
     - 内置 BudgetCircuitBreaker 探索预算熔断器（乱码前置阻断 + max_l3_pages + min_clip_score
       + 连续零增益早停 + 槽位齐备早停 + 时延硬上限）。
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import requests

from .config import ONTOLOGY_SLOT_PROFILES, SchedulerConfig, read_env_value


def is_garbled_query(query: str) -> Tuple[bool, str]:
    """
    复用 E4 v1.1 乱码拦截线（前置到查询入口，避免对乱码死题空转 17 分钟）：
    检查引号内核心锚点的有效中文/正常数字词占比。
    """
    m = re.search(r"[「“\"]([^」”\"]+)[」”\"]", query)
    anchor = m.group(1).strip() if m else query.strip()
    if not anchor:
        return True, "空查询"
    # 检测连续异常符号串（如 *18/.4M-B.-@-1/*41% 坏 OCR/坏文字层特征）
    weird = sum(1 for ch in anchor if ch in "*@#\\^$`~")
    zh = sum(1 for ch in anchor if "\u4e00" <= ch <= "\u9fff")
    non_space = len(re.sub(r"\s+", "", anchor))
    if non_space >= 6 and weird >= 2 and (zh / non_space) < 0.15:
        return True, f"核心锚点疑似乱码坏文本（中文占比 {zh/non_space:.2f}，异常符号 {weird} 个）"
    return False, ""


def classify_query_prototype(query: str) -> str:
    """将慢病问题映射到临床本体槽位原型（对齐 ontology_schema.yaml 领域类）。"""
    q = query or ""
    if any(k in q for k in ("表格", "等量交换表", "食物交换表", "统计表", "每份", "数值（含单位）")):
        return "TABLE_LOOKUP"
    if any(k in q for k in ("流程图", "下一步", "进入哪个环节", "按图中路径")):
        return "FLOWCHART_BRANCH"
    if any(k in q for k in ("禁忌", "注意事项", "禁止", "不能运动", "流出道压差")):
        return "CONTRAINDICATION_SAFETY"
    if any(k in q for k in ("监测", "测量", "频次", "频率", "时间", "随访")) and not any(
        k in q for k in ("差异超过", "超过20", "≥180", "180/110", ">25")
    ):
        return "MEASUREMENT_PROTOCOL"
    if any(k in q for k in ("mmHg", "超过", "≥", "≤", ">", "<", "差异", "显著升高", "转诊")):
        return "THRESHOLD_ACTION"
    return "GENERAL_GUIDELINE"


class DeepSeekClient:
    """境内直连 DeepSeek 客户端（trust_env=False + 健壮 JSON 解析 + None 字段防御）。"""

    def __init__(self, cfg: SchedulerConfig):
        self.cfg = cfg
        self.api_key = read_env_value("DEEPSEEK_API_KEY", cfg.project_root)
        self.http = requests.Session()
        self.http.trust_env = False
        self.total_calls = 0
        self.total_latency_s = 0.0

    def chat(self, system: str, user: str, temperature: float = 0.05, max_tokens: int = 4500) -> str:
        """境内直连调用；内置 deepseek-flash 思考 token 耗尽截断自愈（finish=length 且正文空时自动扩配额重试）。"""
        mt = max(int(max_tokens), 3200)
        for attempt in range(2):
            t0 = time.time()
            r = self.http.post(
                self.cfg.deepseek_url,
                headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
                json={
                    "model": self.cfg.llm_model,
                    "temperature": temperature,
                    "max_tokens": mt,
                    "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                },
                timeout=240,
            )
            r.raise_for_status()
            self.total_calls += 1
            self.total_latency_s += time.time() - t0
            choice = r.json()["choices"][0]
            content = (choice["message"].get("content") or "").strip()
            if content or choice.get("finish_reason") != "length" or attempt == 1:
                return content
            # reasoning_tokens 耗尽导致正文空：自动扩配额重试
            mt = min(mt * 2, 8192)
        return ""

    def chat_json(self, system: str, user: str, max_tokens: int = 3500) -> Dict:
        sys_prompt = system
        for attempt in range(3):
            raw = self.chat(sys_prompt, user, temperature=0.0, max_tokens=max(max_tokens, 3500))
            txt = raw.strip()
            if txt.startswith("```"):
                parts = txt.split("```")
                if len(parts) >= 2:
                    txt = parts[1]
                    if txt.startswith("json"):
                        txt = txt[4:]
            i, j = txt.find("{"), txt.rfind("}")
            if i >= 0 and j > i:
                try:
                    return json.loads(txt[i : j + 1])
                except Exception:
                    pass
            sys_prompt = system + "\n严格要求：只输出一个合法 JSON 对象，禁止 Markdown 包裹、禁止尾逗号、禁止额外解释。"
        raise RuntimeError("LLM JSON 三次解析失败")


@dataclass
class BudgetCircuitBreaker:
    """探索预算熔断器：防止无限换词重试与乱码空转（硬上限保障时延有界）。"""
    max_l3_pages: int = 2
    min_clip_score: float = 0.25
    max_zero_gain_reads: int = 1
    max_explore_budget_s: float = 90.0
    started_at: float = field(default_factory=time.time)
    pages_read: int = 0
    zero_gain_streak: int = 0
    stop_reason: str = ""
    tripped: bool = False

    def allow_next_read(self, clip_score: float, pte_score: float = 0.0) -> Tuple[bool, str]:
        elapsed = time.time() - self.started_at
        if self.pages_read >= self.max_l3_pages:
            self.tripped = True
            self.stop_reason = f"MAX_PAGES_BUDGET_REACHED ({self.pages_read}/{self.max_l3_pages})"
            return False, self.stop_reason
        if elapsed >= self.max_explore_budget_s:
            self.tripped = True
            self.stop_reason = f"LATENCY_BUDGET_EXCEEDED ({elapsed:.1f}s >= {self.max_explore_budget_s}s)"
            return False, self.stop_reason
        if self.zero_gain_streak >= self.max_zero_gain_reads:
            self.tripped = True
            self.stop_reason = f"ZERO_GAIN_EARLY_STOP (连续 {self.zero_gain_streak} 页无槽位增益)"
            return False, self.stop_reason
        # 若 CLIP 分过低且无 PTE 表头命中，熔断防无关读图
        if clip_score < self.min_clip_score and pte_score <= 0.0:
            self.tripped = True
            self.stop_reason = f"LOW_CLIP_SIMILARITY_CIRCUIT_BREAK (clip={clip_score:.3f} < {self.min_clip_score})"
            return False, self.stop_reason
        return True, "OK"

    def record_read(self, slot_gain: int, garbled: bool = False) -> None:
        self.pages_read += 1
        if garbled or slot_gain <= 0:
            self.zero_gain_streak += 1
        else:
            self.zero_gain_streak = 0

    def summary(self) -> Dict:
        return {
            "pages_read": self.pages_read,
            "max_l3_pages": self.max_l3_pages,
            "zero_gain_streak": self.zero_gain_streak,
            "tripped": self.tripped,
            "stop_reason": self.stop_reason or "COMPLETED_WITHIN_BUDGET",
            "elapsed_s": round(time.time() - self.started_at, 2),
        }


SLOT_GATE_SYS = """你是慢性病循证系统的【本体槽位完备性核验器（Ontology-Guided Slot Gate）】。
任务：严格依据给定的【检索片段】和【L1图谱骨架】，完成两项判定：
1. 给每个检索片段打相关分（0.00~1.00，两位小数）。
2. 逐个核验【必需临床槽位】是否已被【检索片段】直接、明确地实证支撑：
   - 严苛防虚假置信原则：
     * 如果片段只提及条件名（如仅列出“双上肢收缩压差异>20mmHg”为转诊条目），却未给出排查原因/病因（如“锁骨下动脉狭窄”），则“排查目标/限制前提”槽位必须判 supported=false！
     * 如果是表格数值查询（如“肉类等量交换表”），片段若只出现其他表格（如蔬菜/谷薯表）而未包含题目指定的目标表名称与具体数值，则“目标表格精确匹配”和“精确数值”槽位必须判 supported=false！
     * 如果是流程图分支题，必须明确给出箭头指向的下一步具体环节，否则 supported=false！
   - 反过度触发原则：
     * 只核验与用户问题直接相关的槽位！如果模板中的某个槽位与当前题干本身无关（例如用户只问“随访频率”，并未询问“如何操作测量血压的袖带/静坐细节”），必须将该槽位标记 `"not_applicable": true`（不计入缺失分母），严禁生造题外需求导致过度触发；
     * 每个判为 supported=true 的槽位必须引用至少一个真实片段编号及简短原文依据。

严格只输出合法 JSON：
{
  "chunk_scores": [{"i": 0, "score": 0.85}],
  "slots": [
    {"id": "槽位id", "supported": true, "not_applicable": false, "confidence": 0.90, "chunk_ids": [0], "evidence": "简短原文依据或缺失原因"}
  ],
  "missing_slot_queries": ["针对缺失槽位生成的精炼补查关键词短语（无缺失则为空数组）"]
}"""


L3_VERIFY_SYS = """你是慢性病循证系统的【L3 扫描页槽位核验与精炼器（CRAG Decompose-then-Recompose）】。
给定用户问题、此前缺失的临床槽位清单、以及刚通过按需 VLM 细读得到的扫描页原文，请严格核验：
1. 该扫描页是否真正命中了题目所问的对象（严防蔬菜表冒充肉类表等错页情况！）？
2. 此前缺失的每个槽位中，有哪些已被本页原文直接实证填补？
3. 将本页中回答问题所需的精确原文条文/表格行提炼出来（保留全部关键数字、单位、病因与处置条款，去掉无关段落）。

严格只输出合法 JSON：
{
  "page_matches_query": true,
  "filled_slots": ["已填补的槽位id"],
  "still_missing_slots": ["仍缺失的槽位id"],
  "refined_evidence": "精炼后的高保真原文摘录（保留关键表头、数字、单位和条款，≤900字）",
  "reason": "一句简短判定说明"
}"""


class OntologySlotGate:
    """本体槽位驱动的缺页中断闸门。"""

    def __init__(self, cfg: SchedulerConfig, llm: DeepSeekClient):
        self.cfg = cfg
        self.llm = llm

    def evaluate_l2(
        self,
        query: str,
        prototype: str,
        l1_result: Dict,
        l2_result: Dict,
    ) -> Dict:
        t0 = time.time()
        profile = ONTOLOGY_SLOT_PROFILES.get(prototype, ONTOLOGY_SLOT_PROFILES["GENERAL_GUIDELINE"])
        req_slots = profile["required_slots"]
        chunks = l2_result.get("chunks", [])
        triples = l1_result.get("triples", [])

        # 若 L2 检索完全为空，零 LLM 浪费，直接确定性抛出 FULL_FAULT！
        if not chunks:
            return {
                "prototype": prototype,
                "prototype_zh": profile["name_zh"],
                "page_fault_state": "FULL_FAULT",
                "trigger_l3": True,
                "false_confidence_caught": False,
                "slot_coverage": 0.0,
                "max_chunk_score": 0.0,
                "mean_chunk_score": 0.0,
                "chunk_scores": [],
                "slots": [
                    {"id": s["id"], "label": s["label"], "supported": False, "confidence": 0.0, "evidence": "L2检索为空"}
                    for s in req_slots
                ],
                "missing_slots": [s["id"] for s in req_slots],
                "missing_slot_queries": [query],
                "kept_chunks": [],
                "latency_s": round(time.time() - t0, 3),
                "llm_skipped": True,
            }

        slot_desc = "\n".join(f"- {s['id']}（{s['label']}）：{s['desc']}" for s in req_slots)
        # 关键修复：热晋升页（is_promoted_hot=True）保留完整 1400 字（严禁腰斩表格后半段！），普通块截 380 字
        chunk_body = "\n".join(
            f"[{i}] ({c.get('source_id','?')} P{c.get('page',0)}{'·热晋升页' if c.get('is_promoted_hot') else ''}) "
            f"{(c.get('text') or '')[:(1400 if c.get('is_promoted_hot') else 380)]}"
            for i, c in enumerate(chunks)
        )
        l1_body = (
            "\n".join(
                f"- ({t['from']}:{t['from_cls']}) -[{t['rel']}]-> ({t['to']}:{t['to_cls']}) {t['quote'][:80]}"
                for t in triples[:5]
            )
            if triples
            else "（无直接 L1 图谱命中）"
        )
        user_msg = (
            f"【用户问题】{query}\n"
            f"【题型原型】{profile['name_zh']}（关联本体类：{', '.join(profile['ontology_classes'])}）\n\n"
            f"【必需临床槽位清单】\n{slot_desc}\n\n"
            f"【L1 图谱骨架】\n{l1_body}\n\n"
            f"【L2 检索片段】\n{chunk_body}"
        )

        verdict = self.llm.chat_json(SLOT_GATE_SYS, user_msg, max_tokens=1600)

        # 解析每块得分（None 安全防御）
        score_map = {}
        for item in verdict.get("chunk_scores") or []:
            if isinstance(item, dict) and item.get("i") is not None:
                try:
                    score_map[int(item["i"])] = float(item.get("score") or 0.0)
                except Exception:
                    pass
        scores = [round(score_map.get(i, 0.0), 2) for i in range(len(chunks))]
        max_s = max(scores) if scores else 0.0
        mean_s = round(sum(scores) / len(scores), 3) if scores else 0.0

        # 逐必需槽位确定性统计（防止 LLM 漏填某个必需槽位导致误判为 100%）
        slot_by_id = {}
        for s in verdict.get("slots") or []:
            if isinstance(s, dict) and s.get("id"):
                slot_by_id[s["id"]] = s

        checked_slots = []
        applicable_cnt = 0
        supported_cnt = 0
        missing_slots: List[str] = []
        for req in req_slots:
            sid = req["id"]
            got = slot_by_id.get(sid, {})
            not_app = bool(got.get("not_applicable", False))
            # 必须 supported=True 且给出真实 chunk 支撑或高置信证据
            cids = got.get("chunk_ids") or []
            conf = float(got.get("confidence") or 0.0)
            is_sup = bool(got.get("supported")) and (len(cids) > 0 or conf >= 0.75)
            if not not_app:
                applicable_cnt += 1
                if is_sup:
                    supported_cnt += 1
                else:
                    missing_slots.append(sid)
            checked_slots.append({
                "id": sid,
                "label": req["label"],
                "not_applicable": not_app,
                "supported": is_sup,
                "confidence": round(conf, 2),
                "chunk_ids": cids,
                "evidence": (got.get("evidence") or "")[:140],
            })

        # 若全部标为 not_applicable，退回严格计数防逃逸
        denom = applicable_cnt if applicable_cnt > 0 else len(req_slots)
        slot_coverage = round(supported_cnt / max(denom, 1), 3)
        # 确定性 OS 缺页中断状态机
        false_confidence_caught = (max_s >= 0.70) and (slot_coverage < 1.0)
        if slot_coverage >= 1.0 and max_s >= self.cfg.th_hit_chunk_score:
            fault_state = "PAGE_HIT"
            trigger_l3 = False
        elif slot_coverage == 0.0:
            fault_state = "FULL_FAULT"
            trigger_l3 = True
        else:
            fault_state = "PARTIAL_FAULT"
            trigger_l3 = True if self.cfg.fail_towards_expensive else (slot_coverage < 0.5)

        # CRAG Refine：仅保留高相关片段，避免无关碎片干扰生成
        kept_chunks = [c for c, sc in zip(chunks, scores) if sc >= self.cfg.keep_chunk_score]
        if not kept_chunks and fault_state != "FULL_FAULT":
            kept_chunks = chunks[:2]

        missing_queries = [
            str(q).strip() for q in (verdict.get("missing_slot_queries") or []) if str(q).strip()
        ]
        if missing_slots and not missing_queries:
            missing_queries = [f"{s['label']}" for s in checked_slots if not s["supported"]]

        return {
            "prototype": prototype,
            "prototype_zh": profile["name_zh"],
            "page_fault_state": fault_state,
            "trigger_l3": trigger_l3,
            "false_confidence_caught": false_confidence_caught,
            "slot_coverage": slot_coverage,
            "max_chunk_score": round(max_s, 2),
            "mean_chunk_score": mean_s,
            "chunk_scores": scores,
            "slots": checked_slots,
            "missing_slots": missing_slots,
            "missing_slot_queries": missing_queries,
            "kept_chunks": kept_chunks,
            "latency_s": round(time.time() - t0, 3),
            "llm_skipped": False,
        }

    def verify_l3_page(
        self,
        query: str,
        prototype: str,
        missing_slots: List[str],
        page_read: Dict,
    ) -> Dict:
        """核验刚细读的 L3 扫描页是否真正填补缺失槽位，并执行 CRAG 精炼提取。"""
        t0 = time.time()
        profile = ONTOLOGY_SLOT_PROFILES.get(prototype, ONTOLOGY_SLOT_PROFILES["GENERAL_GUIDELINE"])
        req_map = {s["id"]: f"{s['label']}（{s['desc']}）" for s in profile["required_slots"]}
        miss_desc = "\n".join(f"- {sid}: {req_map.get(sid, sid)}" for sid in missing_slots)

        user_msg = (
            f"【用户问题】{query}\n"
            f"【此前缺失槽位】\n{miss_desc}\n\n"
            f"【L3 扫描页来源】{page_read['source_id']}《{page_read['title']}》第 {page_read['page']} 页\n"
            f"【扫描页原文】\n{(page_read.get('text') or '')[:3200]}"
        )
        verdict = self.llm.chat_json(L3_VERIFY_SYS, user_msg, max_tokens=1500)
        filled = [s for s in (verdict.get("filled_slots") or []) if s in missing_slots]
        still_missing = [s for s in missing_slots if s not in filled]
        matches = bool(verdict.get("page_matches_query")) and len(filled) > 0
        refined = (verdict.get("refined_evidence") or "").strip()
        if matches and not refined:
            refined = (page_read.get("text") or "")[:1200]
        return {
            "page_matches_query": matches,
            "filled_slots": filled,
            "still_missing_slots": still_missing,
            "slot_gain": len(filled),
            "refined_evidence": refined,
            "reason": (verdict.get("reason") or "")[:160],
            "latency_s": round(time.time() - t0, 3),
        }
