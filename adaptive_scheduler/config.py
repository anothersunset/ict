# -*- coding: utf-8 -*-
"""
统一配置、跨平台路径解析、OS 层级代价模型与领域本体槽位加载（P1 DomainPack 驱动）。
严守工程规范：
  - 密钥仅从环境变量或 deployment/.env 读取，不硬编码；
  - 写盘统一使用 pathlib.Path.write_text；
  - 境内 API 与本机服务调用一律 trust_env=False。
"""
from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from core.domain_pack import DomainPack, load_domain_pack  # noqa: E402
from core.paths import PROJECT_ROOT, read_env_value, resolve_project_root  # noqa: E402

# 默认从自包含医疗 Domain Pack 加载（保持 100% 向后兼容；切行业时传入 domain_id 即可）
_DEFAULT_MEDICAL_PACK: DomainPack = load_domain_pack("medical_htn", project_root=PROJECT_ROOT)

DOC_TO_PARSE_SOURCE: Dict[str, str] = _DEFAULT_MEDICAL_PACK.doc_to_parse_source
SOURCE_TITLES: Dict[str, str] = _DEFAULT_MEDICAL_PACK.source_titles
ONTOLOGY_SLOT_PROFILES: Dict[str, Dict] = dict(_DEFAULT_MEDICAL_PACK.slot_profiles.get("profiles") or {})

# 实测全系统平台查询时延参照（来自 docs/experiment/时间对比分析_E0E2E3.md）
PLATFORM_LATENCY_REF_S: Dict[str, float] = {
    "E0": 195.0,  # 3.3 min/题（找不到的反复检索反而更慢）
    "E2": 120.0,  # 2.0 min/题（帕累托默认项）
    "E3": 426.0,  # 7.1 min/题（多模态全链路，含冷页转写与多轮编排）
}


@dataclass
class SchedulerConfig:
    """OS-MemRAG 调度引擎与预算熔断器配置（领域无关，支持通过 domain_id 热插拔行业包）。"""
    domain_id: str = "medical_htn"
    project_root: Path = field(default_factory=lambda: PROJECT_ROOT)
    mcp_url: str = "http://127.0.0.1:8300/mcp"
    clip_url: str = "http://127.0.0.1:8322/search"
    es_url: str = "http://127.0.0.1:9210"
    es_index: str = "27-9b1f891640274c178a66adb66b6c8f13"
    deepseek_url: str = "https://api.deepseek.com/v1/chat/completions"
    llm_model: str = "deepseek-flash"

    # L2 检索模式: "local_bench"（本地块+热池）| "es_live"（直连 Nexent ES 只读检索）
    l2_backend: str = "local_bench"
    l2_top_k: int = 8
    l1_limit: int = 8

    # 槽位门控阈值（Ontology-Guided Page-Fault Gate）
    th_hit_chunk_score: float = 0.65      # 无缺页时最高分下限
    keep_chunk_score: float = 0.45        # CRAG 精炼保留阈值
    fail_towards_expensive: bool = True   # Adaptive-RAG 原则：不确定时偏向触发贵通道

    # 探索预算熔断器（BudgetCircuitBreaker）
    max_l3_pages: int = 2                 # 单题最多触发细读 2 个物理页
    clip_top_k: int = 8                   # CLIP 初筛拉取候选数（先去重再 IDF-PTE 融合重排）
    min_clip_score: float = 0.25          # 低于此阈值视为无关页，直接熔断不浪费 VLM
    max_zero_gain_reads: int = 2          # 最多容忍连续 2 页无槽位增益即熔断
    max_explore_budget_s: float = 90.0    # 单题探索硬时间上限（秒）
    garbage_zh_text: float = 0.25         # E4 v1.1 文本页乱码熔断线
    garbage_zh_table: float = 0.18        # E4 v1.1 表格/数字页乱码熔断线
    garbage_min_digits_table: int = 15    # 表格页数字保真门槛

    # 冷热自进化（Promote-on-Read）与 P2 增强开关
    enable_promotion: bool = True
    max_hot_pages: int = 200              # L2 热池容量上限（超容按 LRU/LFU-LRU 淘汰回冷态 L3）
    hot_eviction_policy: str = "lru"      # "lru" | "lfu_lru"
    async_promotion: bool = False         # P2: 开启后通过 EventBus 后台异步晋升，不阻塞主回答时延
    enable_a2a_audit: bool = False        # P1: 开启后自动调用对应行业 GenericDualSignoffAuditor 双签
    enable_ppr: bool = False              # P2: 开启后叠加 HippoRAG 轻量 CPU PPR 多跳图扩散
    state_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "adaptive_scheduler" / "state")

    def ensure_dirs(self) -> None:
        self.state_dir.mkdir(parents=True, exist_ok=True)
