# -*- coding: utf-8 -*-
"""
统一配置、跨平台路径解析、OS 层级代价模型与临床本体槽位 Schema 定义。
严守工程规范：
  - 密钥仅从环境变量或 deployment/.env 读取，不硬编码；
  - 写盘统一使用 pathlib.Path.write_text；
  - 境内 API 与本机服务调用一律 trust_env=False。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List


def resolve_project_root() -> Path:
    """自动兼容 Windows (D:/htn-agent)、WSL (/mnt/d/htn-agent) 与任意克隆目录。"""
    env_root = os.environ.get("HTN_AGENT_ROOT")
    if env_root and Path(env_root).exists():
        return Path(env_root)
    here = Path(__file__).resolve().parent.parent
    if (here / "deployment").exists() and (here / "assets").exists():
        return here
    for candidate in (Path("/mnt/d/htn-agent"), Path("D:/htn-agent"), Path("/root/htn-agent")):
        if candidate.exists():
            return candidate
    return here


PROJECT_ROOT = resolve_project_root()


def read_env_value(key: str, root: Path = PROJECT_ROOT) -> str:
    """优先读环境变量，回退读 deployment/.env（严禁把密钥落入代码或日志）。"""
    val = os.environ.get(key)
    if val:
        return val.strip()
    env_path = root / "deployment" / ".env"
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() == key:
                return v.strip().strip('"').strip("'")
    return ""


# ------------------------------------------------------------------
# 双副本影子映射（来自 E3 实测教训：同页双副本归一到唯一物理页，治双副本影子效应）
# ------------------------------------------------------------------
DOC_TO_PARSE_SOURCE: Dict[str, str] = {
    "DOC-004": "SRC-002",
    "DOC-002": "SRC-004",
    "DOC-005S": "SRC-004",  # DOC-005S 为 DOC-002 扫描副本，同物理页归一
    "DOC-003": "SRC-007",
    "DOC-003S": "SRC-007",  # DOC-003S 为 DOC-003 扫描副本，同物理页归一
    "DOC-009": "SRC-008",
    "DOC-010": "SRC-009",
    "DOC-001": "SRC-010",
    "DOC-006": "SRC-011",
}

SOURCE_TITLES: Dict[str, str] = {
    "SRC-001": "基层医疗卫生机构高血压防治管理标准（WS/T 872—2025）",
    "SRC-002": "高血压营养和运动指导原则（2024年版）",
    "SRC-003": "关于做好2024年基本公共卫生服务工作的通知",
    "SRC-004": "国家基层高血压防治管理指南（2025版）",
    "SRC-005": "中国高血压防治指南（2024年修订版）",
    "SRC-006": "新民會報 1942.07.20（分布外扫描样本）",
    "SRC-007": "基层医疗卫生机构高血压防治管理标准 WS/T 872（扫描版）",
    "SRC-008": "成人高血压食养指南（2023年版）",
    "SRC-009": "中国高血压患者教育指南（2014）",
    "SRC-010": "中国高血压防治指南（2024年修订版）",
    "SRC-011": "界首市高血压服药研究（ChinaXiv）",
}

# ------------------------------------------------------------------
# 临床本体槽位原型（对齐 ontology/schema/ontology_schema.yaml 7 大领域类）
# 专治普通 CRAG 仅靠 chunk 相关分导致的“虚假置信”和“过度触发”
# ------------------------------------------------------------------
ONTOLOGY_SLOT_PROFILES: Dict[str, Dict] = {
    "THRESHOLD_ACTION": {
        "name_zh": "阈值与临床处置型",
        "ontology_classes": ["HealthIndicator", "ManagementAction", "Recommendation"],
        "required_slots": [
            {"id": "threshold_condition", "label": "触发数值/临床条件", "desc": "明确血压数值、压差或指标触发条件"},
            {"id": "clinical_action", "label": "规定处置动作/转诊要求", "desc": "达到该条件后指南明确要求做什么（如转诊、复测、暂缓运动等）"},
            {"id": "clinical_rationale_or_target", "label": "排查目标/限制前提", "desc": "为何做此处置或需除外何种疾病/适用何种人群（如除外锁骨下动脉狭窄、伴急性症状等）"},
        ],
    },
    "MEASUREMENT_PROTOCOL": {
        "name_zh": "测量与随访规范型",
        "ontology_classes": ["ManagementAction", "HealthIndicator", "Recommendation"],
        "required_slots": [
            {"id": "frequency_timing", "label": "频次与时间节点", "desc": "每天/每周测几次、早晚/服药前/睡前等具体时机"},
            {"id": "operation_detail", "label": "操作要点与记录要求", "desc": "每次测几遍、间隔时间、坐位/袖带或记录所有值等核心要求"},
        ],
    },
    "TABLE_LOOKUP": {
        "name_zh": "表格与量化数值查询型",
        "ontology_classes": ["TableAsset", "HealthIndicator", "BehaviorFactor"],
        "required_slots": [
            {"id": "exact_table_identity", "label": "目标表格/条目精确匹配", "desc": "必须命中题目所问的具体表格名称与目标行/项（严禁拿蔬菜表等其他表张冠李戴）"},
            {"id": "exact_numeric_value", "label": "精确数值与计量单位", "desc": "表格中对应的具体数值区间、能量/克数/毫升/频率及单位"},
            {"id": "baseline_scope", "label": "基准份量或适用口径", "desc": "每份基准（如每份90kcal / 5g盐 / 15g酒精）或细分食物类别"},
        ],
    },
    "FLOWCHART_BRANCH": {
        "name_zh": "流程图决策分支型",
        "ontology_classes": ["FigureAsset", "ManagementAction", "Recommendation"],
        "required_slots": [
            {"id": "trigger_node", "label": "流程图当前条件节点", "desc": "图中对应的判断框/症状/指标情形"},
            {"id": "next_step_branch", "label": "下一步决策分支", "desc": "箭头指向的下一步具体环节、检查或处置步骤"},
        ],
    },
    "CONTRAINDICATION_SAFETY": {
        "name_zh": "禁忌证与安全红线型",
        "ontology_classes": ["Recommendation", "BehaviorFactor", "Population"],
        "required_slots": [
            {"id": "risk_or_contraindication", "label": "具体禁忌证/危险阈值", "desc": "明确哪些疾病、压差或血压上限属于禁忌或高危"},
            {"id": "safety_guidance", "label": "安全处置与注意事项", "desc": "明确禁忌下的替代建议、运动前后防护或遵医嘱/就医要求"},
        ],
    },
    "GENERAL_GUIDELINE": {
        "name_zh": "综合指南知识型",
        "ontology_classes": ["ChronicCondition", "Recommendation", "Population"],
        "required_slots": [
            {"id": "core_guideline_fact", "label": "指南核心原则/规定", "desc": "覆盖问题涉及的核心指南要点与适用人群"},
            {"id": "evidence_trace", "label": "来源文档依据", "desc": "有明确指南原文或图谱证据支撑"},
        ],
    },
}

# 实测全系统平台查询时延参照（来自 docs/experiment/时间对比分析_E0E2E3.md）
PLATFORM_LATENCY_REF_S: Dict[str, float] = {
    "E0": 195.0,  # 3.3 min/题（找不到的反复检索反而更慢）
    "E2": 120.0,  # 2.0 min/题（帕累托默认项）
    "E3": 426.0,  # 7.1 min/题（多模态全链路，含冷页转写与多轮编排）
}


@dataclass
class SchedulerConfig:
    """OS-MemRAG 调度引擎与预算熔断器配置。"""
    project_root: Path = field(default_factory=lambda: PROJECT_ROOT)
    mcp_url: str = "http://127.0.0.1:8300/mcp"
    clip_url: str = "http://127.0.0.1:8322/search"
    es_url: str = "http://127.0.0.1:9210"
    es_index: str = "27-9b1f891640274c178a66adb66b6c8f13"
    deepseek_url: str = "https://api.deepseek.com/v1/chat/completions"
    llm_model: str = "deepseek-flash"

    # L2 检索模式: "local_bench"（与原 CRAG 严格同口径对照 + 晋升热池）| "es_live"（直连 Nexent ES 只读检索）
    l2_backend: str = "local_bench"
    l2_top_k: int = 8
    l1_limit: int = 8

    # 槽位门控阈值（Ontology-Guided Page-Fault Gate）
    th_hit_chunk_score: float = 0.65      # 无缺页时最高分下限
    keep_chunk_score: float = 0.45        # CRAG 精炼保留阈值
    fail_towards_expensive: bool = True   # Adaptive-RAG 原则：不确定时偏向触发贵通道

    # 探索预算熔断器（BudgetCircuitBreaker，治 69 分钟 77 次检索与 17 分钟乱码空转）
    max_l3_pages: int = 2                 # 单题最多触发细读 2 个物理页
    clip_top_k: int = 8                   # CLIP 初筛拉取候选数（先去重再 IDF-PTE 融合重排）
    min_clip_score: float = 0.25          # 低于此阈值视为无关页，直接熔断不浪费 VLM
    max_zero_gain_reads: int = 2          # 最多容忍连续 2 页无槽位增益即熔断（允许错页自纠一次，严守 ≤max_l3_pages 硬上限）
    max_explore_budget_s: float = 90.0    # 单题探索硬时间上限（秒）
    garbage_zh_text: float = 0.25         # E4 v1.1 文本页乱码熔断线
    garbage_zh_table: float = 0.18        # E4 v1.1 表格/数字页乱码熔断线
    garbage_min_digits_table: int = 15    # 表格页数字保真门槛

    # 冷热自进化（Promote-on-Read）
    enable_promotion: bool = True
    state_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "adaptive_scheduler" / "state")

    def ensure_dirs(self) -> None:
        self.state_dir.mkdir(parents=True, exist_ok=True)
