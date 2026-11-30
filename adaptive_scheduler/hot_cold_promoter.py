# -*- coding: utf-8 -*-
"""
模块 4：“读后晋升（Promote-on-Read）”冷热自进化引擎（E4 v2 运行时动态路由回流）。

核心创新（直接回应赛题“可进化决策智能体”，在三层记忆挂起期间提供更硬核的系统级自进化闭环）：
  - 当冷存储（L3）中的扫描页/表格页因缺页中断被按需 VLM 细读，并经本体槽位核验器证实带来正向增益
    （page_matches_query=True, slot_gain>0）且通过 E4 v1.1 防乱码门禁后：
    1. 自动为其合成 Anthropic Contextual Retrieval 风格上下文头（来源文档/页码/题型/已实证槽位），
       幂等写入 L2 动态热池（hot_promoted_store.jsonl），使冷页“晋升”为 L2 热页；
    2. 动态更新 E4 v2 运行时路由状态表（e4_v2_runtime_routes.json），实现运行时争议页与热点页自动学习；
    3. 全量轨迹追加至 routing_feedback_log.jsonl，为下一代 Adaptive-RAG 路由器持续沉淀真实标签。
  - 工程纪律：全部写盘使用 pathlib.Path.write_text，绝不污染现役 Nexent ES 知识库索引。
"""
from __future__ import annotations

import datetime
import json
from pathlib import Path
from typing import Dict, List, Optional

from .config import SOURCE_TITLES, SchedulerConfig


def _now_iso() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


class HotColdPromoter:
    """管理 L3→L2 读后晋升热池与 E4 v2 运行时路由反馈表。"""

    def __init__(self, cfg: SchedulerConfig, source_titles: Optional[Dict[str, str]] = None):
        self.cfg = cfg
        self.cfg.ensure_dirs()
        self.source_titles: Dict[str, str] = dict(source_titles or SOURCE_TITLES)
        self.hot_store_path: Path = cfg.state_dir / "hot_promoted_store.jsonl"
        self.e4_v2_path: Path = cfg.state_dir / "e4_v2_runtime_routes.json"
        self.feedback_log_path: Path = cfg.state_dir / "routing_feedback_log.jsonl"

    def reset_sandbox(self) -> None:
        """用于可复现的 Cold Pass → Warm Pass 实验初始化（只清空本模块沙箱状态，不动主库）。"""
        for p in (self.hot_store_path, self.e4_v2_path, self.feedback_log_path):
            if p.exists():
                p.unlink()

    def _load_hot_map(self) -> Dict[str, Dict]:
        hot_map: Dict[str, Dict] = {}
        if self.hot_store_path.exists():
            for ln in self.hot_store_path.read_text(encoding="utf-8").splitlines():
                if not ln.strip():
                    continue
                try:
                    rec = json.loads(ln)
                    hot_map[rec["chunk_id"]] = rec
                except Exception:
                    continue
        return hot_map

    def _save_hot_map(self, hot_map: Dict[str, Dict]) -> None:
        lines = [json.dumps(v, ensure_ascii=False) for v in hot_map.values()]
        self.hot_store_path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")

    def _load_e4_v2(self) -> Dict[str, Dict]:
        if self.e4_v2_path.exists():
            try:
                return json.loads(self.e4_v2_path.read_text(encoding="utf-8"))
            except Exception:
                return {}
        return {}

    def _save_e4_v2(self, state: Dict[str, Dict]) -> None:
        self.e4_v2_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

    def promote_page(
        self,
        page_read: Dict,
        verify_res: Dict,
        prototype_zh: str,
        trigger_query: str,
    ) -> Dict:
        """
        执行 L3 → L2 读后晋升（带三道门禁：非乱码、真实槽位增益、有效文本长度）。
        返回晋升动作审计记录。
        """
        sid = page_read["source_id"]
        page = int(page_read["page"])
        page_key = f"{sid}_P{page:03d}"
        title = page_read.get("title") or self.source_titles.get(sid, sid)

        # 更新 E4 v2 运行时状态表
        e4_state = self._load_e4_v2()
        rec_e4 = e4_state.get(page_key, {
            "source_id": sid,
            "title": title,
            "page": page,
            "fault_count": 0,
            "promotion_count": 0,
            "status": "COLD_L3",
            "zh_ratio": page_read.get("zh_ratio", 0.0),
            "n_digits": page_read.get("n_digits", 0),
            "filled_slots_history": [],
            "last_updated": _now_iso(),
        })
        rec_e4["fault_count"] += 1
        rec_e4["zh_ratio"] = page_read.get("zh_ratio", rec_e4["zh_ratio"])
        rec_e4["n_digits"] = page_read.get("n_digits", rec_e4["n_digits"])
        rec_e4["last_updated"] = _now_iso()

        # 门禁 1：乱码页严禁晋升，直接标为 RUNTIME_BLOCKED
        if page_read.get("garbled_blocked"):
            rec_e4["status"] = "BLOCKED_GARBLED"
            e4_state[page_key] = rec_e4
            self._save_e4_v2(e4_state)
            return {"promoted": False, "page_key": page_key, "reason": "乱码质检拦截，已标记 BLOCKED_GARBLED"}

        # 门禁 2：必须真实命中且产生正向槽位增益
        if not verify_res.get("page_matches_query") or verify_res.get("slot_gain", 0) <= 0:
            e4_state[page_key] = rec_e4
            self._save_e4_v2(e4_state)
            return {"promoted": False, "page_key": page_key, "reason": "本页无正向槽位增益，不晋升"}

        full_text = (page_read.get("text") or "").strip()
        if len(full_text) < 40:
            e4_state[page_key] = rec_e4
            self._save_e4_v2(e4_state)
            return {"promoted": False, "page_key": page_key, "reason": "文本过短(<40字)，不晋升"}

        # 合成 Anthropic Contextual Retrieval 风格上下文头（把出处/页码/题型/槽位锚死进内容）
        filled = verify_res.get("filled_slots") or []
        ctx_header = (
            f"[热晋升页 | 来源:{sid}《{title}》 | 页码:第{page}页 | 题型:{prototype_zh} "
            f"| 覆盖槽位:{','.join(filled)}]"
        )

        # 幂等写入 L2 晋升热池
        hot_map = self._load_hot_map()
        chunk_id = f"HOT-{page_key}"
        existing = hot_map.get(chunk_id)
        if existing:
            prev_slots = set(existing.get("covered_slots") or [])
            merged_slots = sorted(prev_slots | set(filled))
            existing["covered_slots"] = merged_slots
            existing["promote_hits"] = int(existing.get("promote_hits", 1)) + 1
            existing["contextual_header"] = (
                f"[热晋升页 | 来源:{sid}《{title}》 | 页码:第{page}页 | 题型:{prototype_zh} "
                f"| 覆盖槽位:{','.join(merged_slots)}]"
            )
            existing["updated_at"] = _now_iso()
            hot_map[chunk_id] = existing
            action = "updated_existing_hot_page"
        else:
            hot_map[chunk_id] = {
                "chunk_id": chunk_id,
                "source_id": sid,
                "title": title,
                "page": page,
                "is_promoted_hot": True,
                "contextual_header": ctx_header,
                "text": f"{ctx_header}\n{full_text}",
                "covered_slots": filled,
                "trigger_query": trigger_query[:120],
                "zh_ratio": page_read.get("zh_ratio", 0.0),
                "n_digits": page_read.get("n_digits", 0),
                "promote_hits": 1,
                "promoted_at": _now_iso(),
                "updated_at": _now_iso(),
            }
            action = "promoted_cold_to_hot_l2"

        self._save_hot_map(hot_map)

        # 回流更新 E4 v2 运行时路由表
        rec_e4["promotion_count"] += 1
        rec_e4["status"] = "HOT_PROMOTED_L2"
        rec_e4["filled_slots_history"] = sorted(set(rec_e4.get("filled_slots_history", [])) | set(filled))
        e4_state[page_key] = rec_e4
        self._save_e4_v2(e4_state)

        return {
            "promoted": True,
            "action": action,
            "chunk_id": chunk_id,
            "page_key": page_key,
            "contextual_header": ctx_header,
            "hot_pool_size": len(hot_map),
        }

    def append_feedback_log(self, entry: Dict) -> None:
        """追加运行时路由反馈日志（使用 pathlib.write_text，绝不用 open('w')）。"""
        existing = self.feedback_log_path.read_text(encoding="utf-8") if self.feedback_log_path.exists() else ""
        line = json.dumps({"ts": _now_iso(), **entry}, ensure_ascii=False)
        self.feedback_log_path.write_text(existing + line + "\n", encoding="utf-8")

    def stats(self) -> Dict:
        hot_map = self._load_hot_map()
        e4 = self._load_e4_v2()
        return {
            "hot_promoted_pages": len(hot_map),
            "hot_page_ids": sorted(hot_map.keys()),
            "e4_v2_tracked_pages": len(e4),
            "e4_v2_status_counts": {
                st: sum(1 for v in e4.values() if v.get("status") == st)
                for st in sorted({v.get("status", "") for v in e4.values()})
            },
        }
