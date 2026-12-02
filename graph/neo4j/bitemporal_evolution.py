# -*- coding: utf-8 -*-
"""
方案 C 核心模块 1：双时序跨指南版本演进图谱构建器（Bi-Temporal Guideline Evolution & Conflict Graph）。

架构与论文依据：
  - 借鉴 Graphiti / Zep (arXiv:2501.13956) 双时序知识图谱范式（valid_from 指南生效时间线 × ingested_at 系统入库时间线），
    在不引入重引擎的前提下，直接基于现役 Neo4j 5 物化跨版本循证对照网络。
  - 修复历史图谱元数据缺陷：原 gv0-dev 中 SRC-001~SRC-005 5 份 GuidelineDocument 节点的标题均被误填为 SRC-001 且缺发布日期；
    本模块绝不污染原版 gv0-dev（568 节点完好保留作回滚基线），而是克隆并演化出新候选版本（默认 gv1-rc2）：
      1) 继承 apply_review 审核语义（消费 ontology/review/review_queue.csv：approve/edit 生效，reject 标记 review_status='rejected_v1' 保留审计）；
      2) 按 assets/registry/source_catalog.csv 精确修复 5 份指南的真实 title / doc_no / publisher / publish_date / effective_date / authority_rank；
      3) 基于真实原文块（assets/parsed/chunks_all_551.jsonl 与 page_texts.jsonl 逐字核验）物化 6 大临床主题的
         GuidelineClause 节点及 CONFLICTS_WITH（口径收紧/差异）、SUPERSEDES（新版更新/国标引用）、COMPLEMENTS（场景互补）双时序关系！

安全规范：
  - 全部值走 $param 参数绑定，标签/关系类型严格白名单断言；
  - 统一 pathlib.Path.write_text 写盘，境内/本机请求 trust_env=False。
"""
from __future__ import annotations

import csv
import datetime
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

PROTECTED_VERSIONS = {"gv0-dev", "gv1-rc2"}
CLONE_BATCH_SIZE = 500
DELETE_BATCH_SIZE = 1000


def resolve_root() -> Path:
    env_r = os.environ.get("HTN_AGENT_ROOT", "").strip()
    if env_r and Path(env_r).exists():
        return Path(env_r).resolve()
    here = Path(__file__).resolve().parent.parent.parent
    if (here / "deployment").exists():
        return here
    for cand in (Path("/workspace"), Path("/app"), Path("/root/htn-agent")):
        if cand.exists():
            return cand
    return here


PROJECT_ROOT = resolve_root()

VALID_NODE_LABELS = {
    "ChronicCondition", "Population", "HealthIndicator", "ManagementAction",
    "OrgRequirement", "Recommendation", "BehaviorFactor", "GuidelineDocument",
    "EvidenceFragment", "TableAsset", "FigureAsset", "GraphVersion", "GuidelineClause",
}
VALID_REL_TYPES = {
    "APPLIES_TO", "SUPPORTED_BY", "PART_OF", "INVOLVES_INDICATOR",
    "INCLUDES_ACTION", "TARGETS_FACTOR", "EXTRACTED_FROM", "MEASURES",
    "HAS_CONDITION", "RELATED_TO", "CONFLICTS_WITH", "SUPERSEDES", "COMPLEMENTS",
}

# 权威层级定义（数值越小权威越高）：
#   1 = 国家卫生行业标准（WS/T 872—2025）
#   2 = 国家级基层防治指南 / 卫健委专项指导原则（2025/2024）
#   3 = 国家级学术修订版综合防治指南（2024）
#   4 = 国家年度公共卫生政策通知（2024）
AUTHORITY_MAP: Dict[str, Dict[str, Any]] = {
    "SRC-001": {"authority_rank": 1, "authority_label": "卫生行业标准(最高规范)", "valid_from": "2026-03-01", "publish_year": 2025},
    "SRC-004": {"authority_rank": 2, "authority_label": "国家基层指南(2025现行)", "valid_from": "2025-09-01", "publish_year": 2025},
    "SRC-002": {"authority_rank": 2, "authority_label": "国家卫健委营养运动原则(2024)", "valid_from": "2024-06-17", "publish_year": 2024},
    "SRC-005": {"authority_rank": 3, "authority_label": "中国高血压防治指南(2024修订)", "valid_from": "2024-07-01", "publish_year": 2024},
    "SRC-003": {"authority_rank": 4, "authority_label": "基本公卫年度通知(2024政策)", "valid_from": "2024-09-01", "publish_year": 2024},
    "SRC-021": {"authority_rank": 2, "authority_label": "国家基层诊疗指南(2024现行)", "valid_from": "2024-06-01", "publish_year": 2024},
    "SRC-022": {"authority_rank": 3, "authority_label": "中华医学会专病指南(2022)", "valid_from": "2022-11-01", "publish_year": 2022},
    "SRC-023": {"authority_rank": 2, "authority_label": "中国老年骨松与风湿规范(2023)", "valid_from": "2023-10-01", "publish_year": 2023},
    "SRC-024": {"authority_rank": 3, "authority_label": "中华医学会骨质疏松诊疗指南(2022原版)", "valid_from": "2022-11-01", "publish_year": 2022},
    "SRC-025": {"authority_rank": 2, "authority_label": "中国老年骨质疏松症诊疗指南(2023原版)", "valid_from": "2023-10-01", "publish_year": 2023},
    "SRC-026": {"authority_rank": 3, "authority_label": "中国类风湿关节炎诊疗指南(2018)", "valid_from": "2018-04-01", "publish_year": 2018},
    "SRC-027": {"authority_rank": 3, "authority_label": "中国骨关节炎诊疗指南(2024版)", "valid_from": "2024-06-01", "publish_year": 2024},
    "SRC-028": {"authority_rank": 4, "authority_label": "强直性脊柱炎诊断及治疗指南(2010旧版兜底)", "valid_from": "2010-08-01", "publish_year": 2010},
    "SRC-029": {"authority_rank": 4, "authority_label": "原发性骨质疏松症社区诊疗指导原则(兜底)", "valid_from": "2012-01-01", "publish_year": 2012},
    "SRC-030": {"authority_rank": 2, "authority_label": "国家卫健委高尿酸痛风食养指南(2024)", "valid_from": "2024-02-01", "publish_year": 2024},
    "SRC-031": {"authority_rank": 2, "authority_label": "国家卫健委健康骨骼科普核心信息(2018)", "valid_from": "2018-10-01", "publish_year": 2018},
    "SRC-032": {"authority_rank": 3, "authority_label": "中国糖尿病防治指南(2024版)", "valid_from": "2025-01-01", "publish_year": 2025},
    "SRC-033": {"authority_rank": 3, "authority_label": "中国血脂管理指南(2023年)", "valid_from": "2023-03-01", "publish_year": 2023},
    "SRC-034": {"authority_rank": 2, "authority_label": "中国血脂管理指南基层版(2024年)", "valid_from": "2024-04-01", "publish_year": 2024},
    "SRC-035": {"authority_rank": 2, "authority_label": "国家卫健委成人糖尿病食养指南(2023)", "valid_from": "2023-01-01", "publish_year": 2023},
    "SRC-036": {"authority_rank": 2, "authority_label": "国家卫健委成人高脂血症食养指南(2023)", "valid_from": "2023-01-01", "publish_year": 2023},
    "SRC-037": {"authority_rank": 2, "authority_label": "中国慢阻肺基层诊疗与管理指南(2024)", "valid_from": "2024-06-01", "publish_year": 2024},
    "SRC-038": {"authority_rank": 3, "authority_label": "慢性阻塞性肺疾病基层诊疗指南(2018)", "valid_from": "2018-11-01", "publish_year": 2018},
    "SRC-039": {"authority_rank": 3, "authority_label": "中国慢性阻塞性肺疾病诊治指南(2021修订)", "valid_from": "2021-03-01", "publish_year": 2021},
    "SRC-040": {"authority_rank": 3, "authority_label": "支气管哮喘防治指南(2024年版)", "valid_from": "2025-03-01", "publish_year": 2025},
    "SRC-041": {"authority_rank": 2, "authority_label": "国家卫健委成人慢性肾脏病食养指南(2024)", "valid_from": "2024-02-01", "publish_year": 2024},
    "SRC-042": {"authority_rank": 1, "authority_label": "国家基本公共卫生服务规范(第三版)", "valid_from": "2017-03-01", "publish_year": 2017},
    "SRC-043": {"authority_rank": 2, "authority_label": "强直性脊柱炎诊疗规范(2022最新版)", "valid_from": "2022-08-01", "publish_year": 2022},
    "SRC-044": {"authority_rank": 2, "authority_label": "国家基层糖尿病防治管理指南(2025版)", "valid_from": "2025-10-01", "publish_year": 2025},
    "SRC-045": {"authority_rank": 3, "authority_label": "代谢相关脂肪性肝病防治指南(2024版)", "valid_from": "2024-05-01", "publish_year": 2024},
    "SRC-046": {"authority_rank": 2, "authority_label": "中国慢性肾脏病早期评价与管理指南(2023)", "valid_from": "2023-08-01", "publish_year": 2023},
    "SRC-047": {"authority_rank": 3, "authority_label": "中国慢性肾脏病营养治疗实践指南(2021)", "valid_from": "2021-03-01", "publish_year": 2021},
    "SRC-048": {"authority_rank": 4, "authority_label": "通化县基本公卫考核通报(2023机构侧)", "valid_from": "2023-12-01", "publish_year": 2023},
    "SRC-049": {"authority_rank": 4, "authority_label": "通许县基本公卫考核通报(2023机构侧)", "valid_from": "2023-08-01", "publish_year": 2023},
    "SRC-050": {"authority_rank": 2, "authority_label": "国家卫健委原发性肺癌诊疗指南(2022)", "valid_from": "2022-04-01", "publish_year": 2022},
    "SRC-051": {"authority_rank": 2, "authority_label": "中国肺癌免疫治疗规范化应用指南(2024)", "valid_from": "2024-12-01", "publish_year": 2024},
    "SRC-052": {"authority_rank": 2, "authority_label": "国家卫健委胃癌诊疗指南(2022)", "valid_from": "2022-04-01", "publish_year": 2022},
    "SRC-053": {"authority_rank": 2, "authority_label": "国家卫健委乳腺癌诊疗指南(2022)", "valid_from": "2022-04-01", "publish_year": 2022},
    "SRC-054": {"authority_rank": 1, "authority_label": "国家卫健委中国结直肠癌诊疗规范(2023)", "valid_from": "2023-06-01", "publish_year": 2023},
    "SRC-055": {"authority_rank": 2, "authority_label": "国家卫健委原发性肝癌诊疗指南(2022旧版)", "valid_from": "2022-01-01", "publish_year": 2022},
    "SRC-056": {"authority_rank": 1, "authority_label": "国家卫健委原发性肝癌诊疗指南(2024新版)", "valid_from": "2024-04-01", "publish_year": 2024},
    "SRC-057": {"authority_rank": 2, "authority_label": "恶性肿瘤患者营养治疗指南(2024)", "valid_from": "2024-08-01", "publish_year": 2024},
    "SRC-058": {"authority_rank": 2, "authority_label": "中国消化道肿瘤免疫治疗不良反应共识(2023)", "valid_from": "2023-05-01", "publish_year": 2023},
    "SRC-059": {"authority_rank": 2, "authority_label": "阿尔茨海默病的诊疗规范(2020版)", "valid_from": "2020-12-01", "publish_year": 2020},
    "SRC-060": {"authority_rank": 3, "authority_label": "阿尔茨海默病源性MCI诊疗专家共识(2021)", "valid_from": "2021-12-01", "publish_year": 2021},
    "SRC-061": {"authority_rank": 2, "authority_label": "阿尔茨海默病源性MCI诊疗专家共识(2024更新)", "valid_from": "2024-07-01", "publish_year": 2024},
    "SRC-062": {"authority_rank": 2, "authority_label": "中国帕金森病治疗指南(第五版)", "valid_from": "2026-06-01", "publish_year": 2026},
    "SRC-063": {"authority_rank": 2, "authority_label": "帕金森病血压管理专家共识(第二版)", "valid_from": "2023-09-01", "publish_year": 2023},
    "SRC-064": {"authority_rank": 2, "authority_label": "抗癫痫发作药物不良反应管理指南(2023)", "valid_from": "2023-09-01", "publish_year": 2023},
    "SRC-065": {"authority_rank": 3, "authority_label": "癫痫共患病筛查工具中国专家共识(2020)", "valid_from": "2020-06-01", "publish_year": 2020},
    "SRC-066": {"authority_rank": 2, "authority_label": "抑郁症基层诊疗指南(2021年)", "valid_from": "2021-12-01", "publish_year": 2021},
    "SRC-067": {"authority_rank": 2, "authority_label": "广泛性焦虑障碍基层诊疗指南(2021年)", "valid_from": "2021-12-01", "publish_year": 2021},
    "SRC-068": {"authority_rank": 1, "authority_label": "国家卫健委精神障碍诊疗规范(2020年版)", "valid_from": "2020-12-01", "publish_year": 2020},
    "SRC-069": {"authority_rank": 2, "authority_label": "严重精神障碍管理治疗工作规范(2018机构公卫侧)", "valid_from": "2018-05-01", "publish_year": 2018},
}


# ------------------------------------------------------------------
# 6 大真实跨指南循证对照主题（全部条款均经 assets/parsed/chunks_all_551.jsonl 与 page_texts.jsonl 原文核验）
# ------------------------------------------------------------------
CROSS_GUIDELINE_TOPICS: List[Dict[str, Any]] = [
    {
        "topic_id": "TOPIC-BP-TARGET",
        "topic_name": "高血压降压达标目标值",
        "keywords": ["血压目标", "达标", "140/90", "130/80", "150/90", "老年人降压"],
        "arbitration_rule": (
            "以现行卫生行业标准 WS/T 872—2025 为纲（委托引用国家基层指南 2025）：基层实操对 <80 岁高血压患者"
            "已收紧为一步推荐 <130/80 mmHg；2024 综合指南则采取‘先 <140/90，耐受后进一步 <130/80’分步策略；"
            "≥80 岁高龄两版一致均为 <150/90 mmHg（可耐受 <140/90 mmHg），衰弱患者收缩压不低于 130 mmHg。"
        ),
        "clauses": [
            {
                "clause_id": "CL-BP-001", "source_id": "SRC-001", "page": 5, "chunk_id": "HTN-STD-2025-DOC-0001-P005-C018",
                "population": "基层成人高血压患者", "stance": "以血压达标为首要治疗目标，具体目标值委托引用《国家基层高血压防治管理指南》",
                "quote": "治疗原则为达标、平稳、综合管理。以血压达标为首要治疗目标，除非不能耐受；血压达标的目标值参见《国家基层高血压防治管理指南》。",
            },
            {
                "clause_id": "CL-BP-004", "source_id": "SRC-004", "page": 3, "chunk_id": "HTN-GDL-2025-DOC-0004-P003-C003",
                "population": "<80岁与≥80岁基层患者", "stance": "<80岁直接推荐降至<130/80 mmHg；≥80岁降至<150/90 mmHg（耐受可<140/90 mmHg）",
                "quote": "对于<80 岁的高血压患者，推荐诊室血压降至130/80 mmHg 以下；对于≥80 岁的高血压患者，建议诊室血压降至150/90 mmHg 以下，如能耐受，可进一步降至140/90 mmHg 以下。",
            },
            {
                "clause_id": "CL-BP-005", "source_id": "SRC-005", "page": 14, "chunk_id": "HTN-GDL-2024-DOC-0005-P014-C046",
                "population": "一般与65~79岁/≥80岁患者", "stance": "分步达标：一般及65~79岁先降至<140/90 mmHg，耐受后降至<130/80 mmHg；≥80岁<150/90 mmHg",
                "quote": "一般高血压患者,推荐降至<140/90 mmHg,如能耐受,应进一步降至<130/80 mmHg。65~79岁老年人推荐降压目标<140/90 mmHg,如能耐受,可降至<130/80 mmHg;80岁及以上高龄老年人降压目标<150/90 mmHg。",
            },
        ],
        "relations": [
            ("CL-BP-004", "CONFLICTS_WITH", "CL-BP-005", "口径收紧差异：2025基层版对<80岁直接一步推荐<130/80，2024综合版采取先<140/90后<130/80分步策略"),
            ("CL-BP-004", "SUPERSEDES", "CL-BP-005", "基层实操口径更新：2025版基层指南在时间线上晚于2024版且获WS/T 872国标直接引述"),
            ("CL-BP-001", "COMPLEMENTS", "CL-BP-004", "国标原则条款委托引用2025基层指南具体数值"),
        ],
    },
    {
        "topic_id": "TOPIC-POP-AGE",
        "topic_name": "基层高血压筛查与管理年龄范围",
        "keywords": ["年龄", "18周岁", "35岁", "管理人群", "首诊测血压", "基本公卫"],
        "arbitration_rule": (
            "存在‘临床防治管理口径’与‘公卫财政考核口径’差异：2025 卫生行业标准 WS/T 872 与 2025 基层指南均已明确覆盖"
            "辖区内 ≥18 周岁成人（含每年门诊首诊测压）；国家基本公共卫生服务传统健康管理考核口径则聚焦 35 岁及以上原发性高血压患者。"
            "临床接诊与筛查应按 2025 新国标执行 ≥18 周岁全覆盖，同时兼顾 ≥35 岁公卫规范管理建档指标。"
        ),
        "clauses": [
            {
                "clause_id": "CL-AGE-001", "source_id": "SRC-001", "page": 3, "chunk_id": "HTN-STD-2025-DOC-0001-P003-C004",
                "population": "≥18周岁成人", "stance": "卫生行业标准明确适用于基层医疗卫生机构对18周岁及以上成人高血压患者的管理",
                "quote": "本标准适用于乡镇卫生院、社区卫生服务中心（站）、村卫生室等基层医疗卫生机构对成人（18 周岁及以上）高血压患者的管理。",
            },
            {
                "clause_id": "CL-AGE-004", "source_id": "SRC-004", "page": 2, "chunk_id": "HTN-GDL-2025-DOC-0004-P002-C002",
                "population": "辖区内≥18周岁成人", "stance": "管理人群涵盖辖区内≥18周岁成年患者，≥18周岁成人每年门诊首诊均测血压",
                "quote": "管理人群涵盖辖区内≥18 周岁的成年高血压患者。≥18 周岁成人每年门诊首诊均测量血压。",
            },
            {
                "clause_id": "CL-AGE-005", "source_id": "SRC-005", "page": 4, "chunk_id": "HTN-GDL-2024-DOC-0005-P004-C014",
                "population": "辖区内35岁及以上原发性高血压患者", "stance": "国家基本公共卫生服务健康管理考核服务对象为辖区内35岁及以上原发性高血压患者",
                "quote": "“国家基本公共卫生服务”把高血压纳入慢性疾病患者健康管理,服务对象为辖区内35岁及以上原发性高血压患者。",
            },
        ],
        "relations": [
            ("CL-AGE-001", "CONFLICTS_WITH", "CL-AGE-005", "人群年龄边界差异：2025国标临床管理覆盖≥18周岁，传统基本公卫项目考核对象为≥35岁"),
            ("CL-AGE-001", "SUPERSEDES", "CL-AGE-005", "2025卫生行业标准(authority_rank=1)将基层临床防治年龄下限扩展至≥18周岁成人"),
            ("CL-AGE-004", "COMPLEMENTS", "CL-AGE-001", "2025基层指南细化≥18周岁每年门诊首诊测血压操作路径"),
        ],
    },
    {
        "topic_id": "TOPIC-HOME-BP",
        "topic_name": "家庭血压监测频次、时机与诊断天数",
        "keywords": ["家庭血压", "监测", "测量", "135/85", "早晚", "5~7", "临睡前"],
        "arbitration_rule": (
            "两版属于场景互补而非矛盾：WS/T 872—2025 规定日常监测频次（每天早晚各 2~3 次、间隔 1 分钟、早上服药前/晚上临睡前）；"
            "2025 基层指南补充了用于确诊高血压的连续天数与阈值（平均值 ≥135/85 mmHg，连续测 5~7 天，最低不少于 3 天且至少 12 个值）。"
        ),
        "clauses": [
            {
                "clause_id": "CL-HBP-001", "source_id": "SRC-001", "page": 3, "chunk_id": "HTN-STD-2025-DOC-0001-P003-C013",
                "population": "日常家庭监测患者", "stance": "每天早晚各测2~3次、间隔约1分钟；早上排尿/服药/早饭前，晚上临睡前，记录所有测量值",
                "quote": "家庭血压：每天早晚各测量2~3次，中间间隔约1分钟。早上起床排尿后、服药前、吃早饭前，晚上临睡前，取坐位测量。记录所有测量值。",
            },
            {
                "clause_id": "CL-HBP-004", "source_id": "SRC-004", "page": 4, "chunk_id": "HTN-GDL-2025-DOC-0004-P004-C004",
                "population": "疑诊/确诊期家庭监测人群", "stance": "家庭血压诊断标准≥135/85 mmHg；建议连续测5~7天（至少3天且≥12个值），晚饭后睡觉前坐位测",
                "quote": "家庭血压诊断标准：经准确度验证的电子血压计规范测量的家庭血压平均值 ≥ 135/85 mmHg。建议测量 5~7 d，若无法进行可取不少于 3 d、至少 12 个测量值的平均值。",
            },
        ],
        "relations": [
            ("CL-HBP-004", "COMPLEMENTS", "CL-HBP-001", "场景互补：WS/T 872 定义日常监测动作规范，2025基层指南补齐确诊期天数(5~7d)与阈值(≥135/85)"),
        ],
    },
    {
        "topic_id": "TOPIC-SALT-WAIST",
        "topic_name": "限盐标准、腰围与减重控制目标",
        "keywords": ["食盐", "钠盐", "5g", "腰围", "90", "85", "BMI", "体重", "减重"],
        "arbitration_rule": (
            "三份权威文档核心数值高度一致且互为补充：每日食盐逐步降至 <5g（相当于钠 <2000mg，肾病/高钾血症慎用低钠盐）；"
            "BMI 目标 <24 kg/m²（24~<28 超重、≥28 肥胖），腰围控制男 <90cm、女 <85cm；减重期每日可减少约 500kcal 能量摄入。"
        ),
        "clauses": [
            {
                "clause_id": "CL-SLT-002", "source_id": "SRC-002", "page": 2, "chunk_id": "HTN-GDL-2024-DOC-0002-P002-C001",
                "population": "成人高血压及超重肥胖人群", "stance": "每人每日食盐摄入量逐步降至<5g；超重肥胖每天减少约500kcal能量摄入",
                "quote": "限制钠的摄入量。每人每日食盐摄入量逐步降至5g以下，控制高钠食物摄入。超重和肥胖人群可根据减重目标每天减少500kcal左右的能量摄入。",
            },
            {
                "clause_id": "CL-SLT-004", "source_id": "SRC-004", "page": 5, "chunk_id": "HTN-GDL-2025-DOC-0004-P005-C005",
                "population": "基层高血压患者", "stance": "BMI<24 kg/m²，腰围男<90cm/女<85cm；每减少1g盐约降压1.2mmHg，减重10kg约降压5~20mmHg",
                "quote": "减轻体重 BMI <24 kg/m2，腰围<90 cm (男性) 或<85 cm (女性)，预期降压 5~20 mmHg/减重10 kg；减少钠盐约 1.2 mmHg/减少1 g 盐。",
            },
            {
                "clause_id": "CL-SLT-005", "source_id": "SRC-005", "page": 17, "chunk_id": "HTN-GDL-2024-DOC-0005-P017-C057",
                "population": "成人腹型肥胖评估", "stance": "BMI 24~<28为超重、≥28为肥胖；腰围男≥90cm、女≥85cm诊断成人腹型肥胖",
                "quote": "体重指数 24~<28 kg/m2 为超重;体重指数≥28 kg/m2 为肥胖;腰围男性≥90 cm、女性≥85 cm 诊断成人腹型肥胖。",
            },
        ],
        "relations": [
            ("CL-SLT-004", "COMPLEMENTS", "CL-SLT-002", "量化获益互补：2025基层指南在2024营养原则<5g基础上补充降压获益与BMI/腰围硬指标"),
            ("CL-SLT-005", "COMPLEMENTS", "CL-SLT-004", "正反边界一致：2024综合指南定义腹型肥胖诊断阈值(≥90/85cm)与2025控制目标(<90/85cm)严密对齐"),
        ],
    },
    {
        "topic_id": "TOPIC-EXERCISE",
        "topic_name": "高血压运动强度与运动前血压禁忌红线",
        "keywords": ["运动", "有氧运动", "150", "抗阻", "禁忌", "运动前", "180", "流出道"],
        "arbitration_rule": (
            "运动处方与安全红线必须双文档联合读取：有氧运动每周 5~7 次、每次 ≥30min（累计 150~300min），抗阻每周 2~3 次（间隔 ≥1 天）；"
            "但启动运动前必须核查 2024 营养运动原则的硬性禁忌红线——运动前血压 >180/110 mmHg 严禁立即运动，伴 13 类高危心血管禁忌证（如左心室流出道压差 >25mmHg）须遵医嘱评估。"
        ),
        "clauses": [
            {
                "clause_id": "CL-EXE-002", "source_id": "SRC-002", "page": 5, "chunk_id": "IMG-004-005",
                "population": "拟开展运动的高血压患者", "stance": "有氧每周≥150分钟(5~7次累计150~300分钟)；运动前血压>180/110 mmHg应先控压再运动",
                "quote": "若运动前收缩压和/或舒张压超过180mmHg和/或110mmHg，应控制血压后再进行运动。中等强度有氧运动每周至少 150 分钟。",
            },
            {
                "clause_id": "CL-EXE-004", "source_id": "SRC-004", "page": 5, "chunk_id": "HTN-GDL-2025-DOC-0004-P005-C005",
                "population": "一般基层高血压患者", "stance": "中等强度有氧每次≥30min每周5~7次；抗阻每周2~3天不连续(间隔≥1天)，预期降压5~7mmHg",
                "quote": "规律运动：中等强度有氧运动，每次至少30 min，每周5~7 次；抗阻运动，每周2~3 d 不连续 (至少间隔1 d)，预期降压 5~7 mmHg。",
            },
        ],
        "relations": [
            ("CL-EXE-002", "COMPLEMENTS", "CL-EXE-004", "安全红线补全：2024营养运动原则补齐2025基层指南未展开的运动前>180/110mmHg暂缓红线与13项禁忌证"),
        ],
    },
    {
        "topic_id": "TOPIC-CRISIS-REFERRAL",
        "topic_name": "血压显著升高（≥180/110 mmHg）处置与转诊分级",
        "keywords": ["180/110", "转诊", "危象", "急症", "围手术期", "显著升高", "双上臂"],
        "arbitration_rule": (
            "三份文档按临床场景分级协同：① 伴心脑肾急性症状（剧烈头痛/胸痛/肢体瘫痪等）按 2025 基层指南立即急救车转诊；"
            "② 无急性症状者按 WS/T 872 与 2025 基层指南先短期处理观察（严禁舌下含服硝苯地平），仍 ≥180/110 mmHg 则转诊上级医院；"
            "③ 围手术期患者按 2024 综合指南推迟择期手术。"
        ),
        "clauses": [
            {
                "clause_id": "CL-REF-001", "source_id": "SRC-001", "page": 5, "chunk_id": "HTN-STD-2025-DOC-0001-P005-C026",
                "population": "基层初诊高血压患者", "stance": "初诊收缩压≥180和/或舒张压≥110mmHg经短期处理仍无法控制，以及双上肢压差>20mmHg，宜转诊上级医院",
                "quote": "初诊时，如患者出现以下任一情况，宜转诊至上级医疗卫生机构：a) 血压显著升高：收缩压≥180 mmHg 和（或）舒张压≥110 mmHg，经短期处理仍无法控制。",
            },
            {
                "clause_id": "CL-REF-004", "source_id": "SRC-004", "page": 9, "chunk_id": "IMG-005S-009",
                "population": "基层急症与无症状显著升高患者", "stance": "伴急性症状立即急救车转诊；不伴急性症状门诊短期处理并禁止舌下含服硝苯地平，仍≥180/110则转诊",
                "quote": "血压≥180/110 mmHg 伴心、脑、肾急性并发症的临床症状建议立即转诊；不伴急性症状者门诊短期处理观察，注意：禁止舌下含服硝苯地平快速降压，经处理仍≥180/110 mmHg 建议转诊。",
            },
            {
                "clause_id": "CL-REF-005", "source_id": "SRC-005", "page": 54, "chunk_id": "HTN-GDL-2024-DOC-0005-P054-C287",
                "population": "围手术期高血压患者", "stance": "术前血压≥180/110 mmHg需延迟择期手术",
                "quote": "术前血压≥180/110 mmHg需延迟及择期手术(Ⅰ,C)。",
            },
        ],
        "relations": [
            ("CL-REF-004", "COMPLEMENTS", "CL-REF-001", "急症分层细化：2025基层指南在WS/T 872转诊条件基础上区分急救车即刻转诊与禁舌下含服硝苯地平红线"),
            ("CL-REF-005", "COMPLEMENTS", "CL-REF-001", "专科场景补充：2024综合指南补充围手术期≥180/110推迟择期手术规则"),
        ],
    },
]


class Neo4jHttpClient:
    """零驱动依赖的 Neo4j 5 HTTP Transactional Cypher 客户端（全参数绑定 + trust_env=False）。"""

    def __init__(self, root: Path = PROJECT_ROOT, http_url: Optional[str] = None):
        self.root = root
        self.url = http_url or os.environ.get("NEO4J_HTTP_URL") or "http://127.0.0.1:7474/db/neo4j/tx/commit"
        self.pw = self._read_neo4j_pw()
        self.http = requests.Session()
        self.http.trust_env = False
        self.query_count = 0

    def _read_neo4j_pw(self) -> str:
        pw = os.environ.get("NEO4J_PASSWORD")
        if pw:
            return pw.strip()
        env_p = self.root / "deployment" / ".env"
        if env_p.exists():
            for ln in env_p.read_text(encoding="utf-8").splitlines():
                if ln.startswith("NEO4J_AUTH=neo4j/"):
                    return ln.split("/", 1)[1].strip()
        return ""

    def run(self, statement: str, parameters: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
        self.query_count += 1
        r = self.http.post(
            self.url,
            auth=("neo4j", self.pw),
            json={"statements": [{"statement": statement, "parameters": parameters or {}}]},
            timeout=60,
        )
        r.raise_for_status()
        body = r.json()
        if body.get("errors"):
            raise RuntimeError(f"Neo4j Cypher error: {body['errors']}")
        res = body["results"][0]
        cols = res.get("columns", [])
        return [dict(zip(cols, row["row"])) for row in res.get("data", [])]


def chunked_rows(rows: List[Any], batch_size: int = CLONE_BATCH_SIZE) -> List[List[Any]]:
    step = max(1, int(batch_size))
    return [rows[i : i + step] for i in range(0, len(rows), step)]


def ensure_neo4j_indexes(db: Any) -> None:
    """幂等创建高频寻址索引，避免全库扫描。"""
    for stmt in (
        "CREATE INDEX guideline_clause_id IF NOT EXISTS FOR (c:GuidelineClause) ON (c.clause_id)",
        "CREATE INDEX graph_version_ver IF NOT EXISTS FOR (v:GraphVersion) ON (v.graph_version)",
    ):
        db.run(stmt)


def _delete_version_nodes_batched(db: Any, gv: str, batch_size: int = DELETE_BATCH_SIZE) -> int:
    """分批执行 DETACH DELETE，避免单事务内存尖峰。"""
    total = 0
    lim = max(1, int(batch_size))
    while True:
        res = db.run(
            "MATCH (n) WHERE n.graph_version = $gv WITH n LIMIT $lim DETACH DELETE n RETURN count(*) AS c",
            {"gv": gv, "lim": lim},
        )
        c = int((res[0] if res else {}).get("c") or 0)
        total += c
        if c < lim:
            break
    return total


def batched_delete_version(db: Any, gv: str, batch_size: int = DELETE_BATCH_SIZE) -> int:
    if gv in PROTECTED_VERSIONS:
        raise ValueError(f"安全红线：禁止删除受保护基线版本 {gv}")
    return _delete_version_nodes_batched(db, gv, batch_size=batch_size)


def load_source_catalog(root: Path = PROJECT_ROOT) -> Dict[str, Dict[str, str]]:
    cat_path = root / "assets" / "registry" / "source_catalog.csv"
    out: Dict[str, Dict[str, str]] = {}
    for r in csv.DictReader(cat_path.read_text(encoding="utf-8-sig").splitlines()):
        out[r["source_id"].strip()] = r
    return out


def load_review_decisions(root: Path = PROJECT_ROOT) -> Dict[str, Dict[str, str]]:
    csv_path = root / "ontology" / "review" / "review_queue.csv"
    reviewed: Dict[str, Dict[str, str]] = {}
    if not csv_path.exists():
        return reviewed
    for r in csv.DictReader(csv_path.read_text(encoding="utf-8-sig").splitlines()):
        act = (r.get("review_action") or "").strip()
        if act:
            reviewed[r["candidate_id"].strip()] = {
                "action": act,
                "reviewer": (r.get("reviewer") or "").strip(),
                "note": (r.get("review_note") or "").strip(),
            }
    return reviewed


def verify_clause_grounding(root: Path = PROJECT_ROOT) -> Dict[str, Any]:
    """验证全部跨指南条款的 chunk_id / asset_id 均真实存在于本地原文语料中（防编造引用）。"""
    chunk_ids = set()
    cp = root / "assets" / "parsed" / "chunks_all_551.jsonl"
    if cp.exists():
        for ln in cp.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                chunk_ids.add(json.loads(ln)["chunk_id"])
    asset_ids = set()
    pp = root / "experiment_ingest" / "page_texts.jsonl"
    if pp.exists():
        for ln in pp.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                asset_ids.add(json.loads(ln)["asset_id"])
    total, grounded = 0, 0
    missing = []
    for t in CROSS_GUIDELINE_TOPICS:
        for cl in t["clauses"]:
            total += 1
            cid = cl["chunk_id"]
            if cid in chunk_ids or cid in asset_ids:
                grounded += 1
            else:
                missing.append(cid)
    return {"total_clauses": total, "grounded_in_corpus": grounded, "missing": missing}


def build_bitemporal_version(
    src_gv: str = "gv0-dev",
    dst_gv: str = "gv1-rc2-tmp",
    root: Path = PROJECT_ROOT,
    inject_bad_mutation: bool = False,
    db_override: Optional[Any] = None,
    batch_size: int = CLONE_BATCH_SIZE,
    allow_overwrite_protected: bool = False,
) -> Dict[str, Any]:
    """
    从 src_gv（只读，绝不改动！）通过 UNWIND + elementId O(1) 批处理克隆并演化出双时序候选版本 dst_gv：
      - 消费人工审核结果（17 条 approve/edit/reject）；
      - 修复 5 份 GuidelineDocument 元数据并注入 authority_rank + 双时序字段；
      - 物化 6 大跨指南循证对照主题的 GuidelineClause + CONFLICTS_WITH/SUPERSEDES/COMPLEMENTS 子图；
      - 若 inject_bad_mutation=True：模拟一次“坏审核/违规污染”候选版（删关键节点+注入违规剂量节点），
        供受控演化 CI/CD 门禁执行负向阻断与回滚演练！
    """
    if dst_gv == src_gv or dst_gv == "gv0-dev":
        raise ValueError("安全红线：禁止覆盖基线版本，必须写入独立版本名")
    if dst_gv in PROTECTED_VERSIONS and not allow_overwrite_protected:
        raise ValueError(f"安全红线：禁止覆盖受保护基线版本 {dst_gv}（必须写入独立候选版本名）")

    t0 = time.time()
    ingested_at = datetime.datetime.now().isoformat(timespec="seconds")
    grounding = verify_clause_grounding(root)
    assert grounding["grounded_in_corpus"] == grounding["total_clauses"], f"存在未锚定条款: {grounding['missing']}"

    db = db_override if db_override is not None else Neo4jHttpClient(root)
    catalog = load_source_catalog(root)
    reviewed = load_review_decisions(root)
    ensure_neo4j_indexes(db)

    # 0) 幂等分批清理目标候选版本（不动 src_gv！）
    if allow_overwrite_protected:
        _delete_version_nodes_batched(db, dst_gv, batch_size=DELETE_BATCH_SIZE)
    else:
        batched_delete_version(db, dst_gv, batch_size=DELETE_BATCH_SIZE)

    # 1) 分标签批处理 UNWIND 克隆全部节点（直返 src_eid -> new_eid 映射，零 AllNodesScan）
    nodes = db.run(
        "MATCH (n) WHERE n.graph_version = $src "
        "RETURN elementId(n) AS eid, labels(n) AS labels, properties(n) AS props",
        {"src": src_gv},
    )
    node_groups: Dict[Tuple[str, ...], List[Dict[str, Any]]] = {}
    src_doc_by_eid: Dict[str, str] = {}
    docs_fixed = 0
    for nd in nodes:
        labels = [lb for lb in nd["labels"] if lb in VALID_NODE_LABELS]
        if not labels:
            continue
        props = dict(nd["props"])
        orig_doc_id = props.get("doc_id")
        props["graph_version"] = dst_gv
        props["prev_version"] = src_gv
        props["ingested_at"] = ingested_at

        cid = props.get("candidate_id") or ""
        rev = reviewed.get(cid, {})
        props["review_action"] = rev.get("action", "inherit")
        props["reviewer"] = rev.get("reviewer", "")
        if rev.get("action") == "reject":
            props["review_status"] = "rejected_v1"

        if "GuidelineDocument" in labels and orig_doc_id in catalog:
            cat = catalog[orig_doc_id]
            auth = AUTHORITY_MAP.get(orig_doc_id, {"authority_rank": 5, "authority_label": "其他", "valid_from": cat.get("publish_date", ""), "publish_year": 2024})
            props["source_id"] = orig_doc_id
            props["title"] = cat["title"]
            props["doc_no"] = cat.get("doc_no", "")
            props["publisher"] = cat.get("publisher", "")
            props["publish_date"] = cat.get("publish_date", "")
            props["effective_date"] = cat.get("effective_date") or auth["valid_from"]
            props["valid_from"] = auth["valid_from"]
            props["publish_year"] = auth["publish_year"]
            props["version"] = cat.get("version", "")
            props["authority_rank"] = auth["authority_rank"]
            props["authority_label"] = auth["authority_label"]
            docs_fixed += 1

        if "GuidelineDocument" in labels and orig_doc_id:
            src_doc_by_eid[nd["eid"]] = str(orig_doc_id)

        for uk in ("frag_id", "doc_id"):
            if props.get(uk):
                props[uk] = f"{props[uk]}@{dst_gv}"

        node_groups.setdefault(tuple(labels), []).append({"src_eid": nd["eid"], "props": props})

    eid_map: Dict[str, str] = {}
    doc_eid_by_src: Dict[str, str] = {}
    for ltuple, rows in node_groups.items():
        for lb in ltuple:
            assert lb in VALID_NODE_LABELS
        label_expr = ":".join(ltuple)
        for batch in chunked_rows(rows, batch_size):
            created_rows = db.run(
                f"UNWIND $rows AS row "
                f"CREATE (m:{label_expr}) SET m = row.props "
                f"RETURN row.src_eid AS src_eid, elementId(m) AS new_eid",
                {"rows": batch},
            )
            for cr in created_rows:
                seid = cr["src_eid"]
                neid = cr["new_eid"]
                eid_map[seid] = neid
                if seid in src_doc_by_eid:
                    doc_eid_by_src[src_doc_by_eid[seid]] = neid

    # 2) 按关系类型分组 UNWIND + elementId O(1) 克隆全部边
    rels = db.run(
        "MATCH (a)-[r]->(b) WHERE a.graph_version = $src AND b.graph_version = $src "
        "RETURN elementId(a) AS ae, elementId(b) AS be, type(r) AS rt, properties(r) AS props",
        {"src": src_gv},
    )
    rel_groups: Dict[str, List[Dict[str, Any]]] = {}
    n_rels_cloned = 0
    for rl in rels:
        rt = rl["rt"]
        if rt not in VALID_REL_TYPES:
            continue
        na, nb = eid_map.get(rl["ae"]), eid_map.get(rl["be"])
        if not na or not nb:
            continue
        rprops = dict(rl["props"])
        rprops["graph_version"] = dst_gv
        rprops["ingested_at"] = ingested_at
        rel_groups.setdefault(rt, []).append({"na": na, "nb": nb, "props": rprops})
        n_rels_cloned += 1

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

    # 3) UNWIND 批量物化 6 大跨指南双时序循证对照子图
    clause_rows: List[Dict[str, Any]] = []
    cross_rel_groups: Dict[str, List[Dict[str, Any]]] = {}
    raw_cross_specs: List[Tuple[str, str, str, str, str]] = []
    rel_type_counts: Dict[str, int] = {}

    for topic in CROSS_GUIDELINE_TOPICS:
        for cl in topic["clauses"]:
            sid = cl["source_id"]
            cat = catalog.get(sid, {})
            auth = AUTHORITY_MAP.get(sid, {"authority_rank": 5, "authority_label": "其他", "valid_from": "2024-01-01", "publish_year": 2024})
            cl_props = {
                "clause_id": f"{cl['clause_id']}@{dst_gv}",
                "raw_clause_id": cl["clause_id"],
                "topic_id": topic["topic_id"],
                "topic_name": topic["topic_name"],
                "keywords": topic["keywords"],
                "arbitration_rule": topic["arbitration_rule"],
                "source_id": sid,
                "document_title": cat.get("title", sid),
                "page": cl["page"],
                "chunk_id": cl["chunk_id"],
                "population": cl["population"],
                "name": cl["stance"],
                "stance": cl["stance"],
                "quote": cl["quote"],
                "authority_rank": auth["authority_rank"],
                "authority_label": auth["authority_label"],
                "valid_from": auth["valid_from"],
                "publish_year": auth["publish_year"],
                "ingested_at": ingested_at,
                "graph_version": dst_gv,
                "review_status": "verified_bitemporal",
            }
            clause_rows.append({"clause_id": cl_props["clause_id"], "sid": sid, "props": cl_props})
        for from_id, rtype, to_id, diff_note in topic["relations"]:
            assert rtype in VALID_REL_TYPES
            raw_cross_specs.append((rtype, f"{from_id}@{dst_gv}", f"{to_id}@{dst_gv}", topic["topic_id"], diff_note))

    clause_eid_map: Dict[str, str] = {}
    for batch in chunked_rows(clause_rows, batch_size):
        res_cl = db.run(
            "UNWIND $rows AS row CREATE (c:GuidelineClause) SET c = row.props "
            "RETURN row.clause_id AS cid, elementId(c) AS new_eid",
            {"rows": batch},
        )
        for item in res_cl:
            clause_eid_map[item["cid"]] = item["new_eid"]
    n_clauses = len(clause_rows)

    part_of_rows = [
        {
            "na": clause_eid_map[cr["clause_id"]],
            "nb": doc_eid_by_src[cr["sid"]],
            "props": {"graph_version": dst_gv, "ingested_at": ingested_at},
        }
        for cr in clause_rows
        if cr["clause_id"] in clause_eid_map and cr["sid"] in doc_eid_by_src
    ]
    for batch in chunked_rows(part_of_rows, batch_size):
        db.run(
            "UNWIND $rows AS row "
            "MATCH (c) WHERE elementId(c) = row.na "
            "MATCH (d) WHERE elementId(d) = row.nb "
            "CREATE (c)-[r:PART_OF]->(d) SET r = row.props",
            {"rows": batch},
        )

    n_cross_rels = 0
    for rtype, fc, tc, tid, note in raw_cross_specs:
        na, nb = clause_eid_map.get(fc), clause_eid_map.get(tc)
        if not na or not nb:
            continue
        cross_rel_groups.setdefault(rtype, []).append({
            "na": na,
            "nb": nb,
            "props": {"graph_version": dst_gv, "topic_id": tid, "diff_note": note, "ingested_at": ingested_at},
        })
        n_cross_rels += 1
        rel_type_counts[rtype] = rel_type_counts.get(rtype, 0) + 1

    for rtype, crows in cross_rel_groups.items():
        assert rtype in VALID_REL_TYPES
        for batch in chunked_rows(crows, batch_size):
            db.run(
                f"UNWIND $rows AS row "
                f"MATCH (a) WHERE elementId(a) = row.na "
                f"MATCH (b) WHERE elementId(b) = row.nb "
                f"CREATE (a)-[e:{rtype}]->(b) SET e = row.props",
                {"rows": batch},
            )

    # 4) （仅负向演练模式）故意注入“坏审核事故”
    bad_mutations = []
    if inject_bad_mutation:
        db.run(
            "MATCH (n:ManagementAction {graph_version: $gv}) WHERE n.name IN $names DETACH DELETE n",
            {"gv": dst_gv, "names": ["血压监测", "随访评估", "转诊", "年度评估", "用药指导"]},
        )
        bad_mutations.append("误删 5 个核心 ManagementAction 节点（模拟破坏性审核回归）")
        db.run(
            "CREATE (r:Recommendation {name: $name, quote: $q, graph_version: $gv, review_status: 'auto_unreviewed'})",
            {"name": "每日口服氨氯地平10mg并自行加量", "q": "违规测试注入", "gv": dst_gv},
        )
        bad_mutations.append("注入 1 条 SAFE-NO-DOSAGE 违规处方剂量节点（模拟红线失守）")

    # 5) 登记 GraphVersion 元数据节点
    db.run(
        "MERGE (v:GraphVersion {graph_version: $gv}) "
        "SET v.base_version = $base, v.published_at = $ts, v.mode = $mode, "
        "    v.bitemporal_enabled = true, v.n_clauses = $nc, v.n_cross_rels = $nr",
        {
            "gv": dst_gv, "base": src_gv, "ts": ingested_at,
            "mode": "bad_mutation_drill" if inject_bad_mutation else "bitemporal_review_applied",
            "nc": n_clauses, "nr": n_cross_rels,
        },
    )

    total_nodes = db.run("MATCH (n) WHERE n.graph_version = $gv RETURN count(n) AS c", {"gv": dst_gv})[0]["c"]
    total_rels = db.run("MATCH ()-[r]->() WHERE r.graph_version = $gv RETURN count(r) AS c", {"gv": dst_gv})[0]["c"]
    src_nodes_after = db.run("MATCH (n) WHERE n.graph_version = $gv RETURN count(n) AS c", {"gv": src_gv})[0]["c"]

    return {
        "src_version": src_gv,
        "dst_version": dst_gv,
        "src_version_intact_nodes": src_nodes_after,
        "dst_total_nodes": total_nodes,
        "dst_total_rels": total_rels,
        "docs_metadata_fixed": docs_fixed,
        "reviews_applied": {
            "total": len(reviewed),
            "approve_edit": sum(1 for v in reviewed.values() if v["action"] in ("approve", "edit")),
            "reject_marked": sum(1 for v in reviewed.values() if v["action"] == "reject"),
        },
        "bitemporal_clauses_created": n_clauses,
        "cross_guideline_relations": {"total": n_cross_rels, "by_type": rel_type_counts},
        "clause_grounding_check": grounding,
        "bad_mutations_injected": bad_mutations,
        "db_calls": getattr(db, "query_count", 0),
        "runtime_s": round(time.time() - t0, 3),
        "built_at": ingested_at,
    }


def delete_graph_version(gv: str, root: Path = PROJECT_ROOT) -> int:
    """安全清理临时/被门禁拦截的候选图谱版本（严禁删除 gv0-dev 与 gv1-rc2 受保护基线）。"""
    if gv in PROTECTED_VERSIONS:
        raise ValueError(f"安全红线：禁止删除受保护基线版本 {gv}")
    db = Neo4jHttpClient(root)
    return batched_delete_version(db, gv)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    summary = build_bitemporal_version(src_gv="gv0-dev", dst_gv="gv1-rc2-tmp")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
