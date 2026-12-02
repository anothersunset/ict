# -*- coding: utf-8 -*-
"""
EPIC-Skill v2 标准化打包器（100% 对齐 ModelEngine Nexent v2.7.0 Skill 规范 + 双向渐进式披露）。

构建产物（零侵入旧 skills/medical 与 skills/generic 目录，独立落盘防并发冲突）：
  1. skills/epic_packages/<skill-name>/  — 解包可读目录（SKILL.md + config/{schema,config}.yaml + references/examples.md + scripts/*.py）
  2. skills/nexent_zips/<skill-name>.zip — 可直接拖拽上传至 Nexent 平台「Skill 仓库 → 我的 Skill → 上传技能文件」的标准 ZIP 包
  3. skills/epic_catalog.json            — 供驾驶舱与评测脚本直读的 14 包完整元数据清单与合规校验结果

覆盖 14 个标准化 EPIC-Skill：
  - 6 个医疗领域包：bp-record-review, chronic-exam-report-review, health-graph-retrieval,
                    guideline-evidence-search, evidence-consistency-check, health-plan-draft
  - 8 个跨行业通用包：generic-asset-ingestion, generic-ontology-candidate-builder,
                      generic-graph-multihop-retrieval, generic-evidence-trace,
                      generic-adaptive-multimodal-rag（沉淀方案 A OS-MemRAG）,
                      generic-bitemporal-conflict-arbiter（沉淀方案 C T7 双时序仲裁）,
                      generic-a2a-dual-signoff（沉淀方案 B A2A 1.0 双签）,
                      generic-workflow-eval-feedback（沉淀 AWM 受控轨迹回流）

工程规范：严禁 open(..., 'w')，统一使用 pathlib.Path.write_text / write_bytes 与内存 BytesIO 打包。
"""
from __future__ import annotations

import datetime
import io
import json
import py_compile
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml


ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_SRC_DIR = ROOT / "skills" / "scripts"
OUT_PACKAGES_DIR = ROOT / "skills" / "epic_packages"
OUT_ZIPS_DIR = ROOT / "skills" / "nexent_zips"
CATALOG_OUT = ROOT / "skills" / "epic_catalog.json"

HYPHEN_NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


EPIC_SKILLS: List[Dict[str, Any]] = [
    # ==================== 医疗领域 Skill（5 包）====================
    {
        "name": "bp-record-review",
        "legacy_name": "bp_record_review",
        "display_zh": "血压记录确定性整理与质控",
        "category": "medical",
        "skill_type": "agent_with_script",
        "tags": ["medical", "hypertension", "bp-record", "deterministic-script", "epic-skill"],
        "description": (
            "当用户粘贴血压/心率记录或上传 CSV/Excel 测量表并询问“帮我整理记录/看看趋势/是否达标”时激活。"
            "通过内置确定性 Python 脚本在毫秒内完成表头兼容解析、mmHg/kPa 单位校核、生理异常 suspicious 标记、"
            "≥180/110 急症预警及全周期/近 7 天/早晚差统计，彻底杜绝 LLM 算术幻觉；只整理不诊断。"
        ),
        "bundled_scripts": ["bp_record_analyzer.py"],
        "schema": {
            "target_sbp": {
                "type": "number",
                "required": False,
                "default": 135,
                "description": "Home systolic BP reference threshold in mmHg",
                "description_zh": "家庭收缩压参考阈值（mmHg，默认 135）",
            },
            "target_dbp": {
                "type": "number",
                "required": False,
                "default": 85,
                "description": "Home diastolic BP reference threshold in mmHg",
                "description_zh": "家庭舒张压参考阈值（mmHg，默认 85）",
            },
            "role_view": {
                "type": "string",
                "required": False,
                "default": "patient",
                "description": "Target audience tone: patient or doctor",
                "description_zh": "输出受众视角（patient 患者白话 / doctor 基层医护专业）",
            },
        },
        "triage_contract": {
            "safety_override": "脚本返回 crisis_alert=true（任一读数 ≥180/110 mmHg）时，立即在首行置顶急症就医红线，跳过次要统计细节。",
            "clarify_if_missing": "若用户未贴读数且未传附件，直接输出 2 题轻量引导（粘贴读数 / 拖拽 CSV / 用示例体验），绝不盲跑知识库。",
            "hitl_gate": "仅做只读统计与质量审计（不修改/删除原始异常值）；涉及个体控制目标或用药调整时提示与随访医生确认。",
            "next_actions": ["基于整理后的 14 天趋势生成下周非药物行为管理草案", "核对《WS/T 872—2025》家庭血压早晚规范测量步骤"],
        },
        "steps": [
            "优先调用捆绑确定性脚本 `scripts/bp_record_analyzer.py`（传入 `--file` 或 `--text`），严禁靠大模型心算均值与极值。",
            "检查脚本返回字段 `crisis_alert`：若为 `true`，执行 Safety Override，在回复第一行输出 ≥180/110 mmHg 急症/复测就医红线。",
            "按倒金字塔结构呈现：先给 1 句核心趋势摘要 → 再用 Markdown 表格展示全周期 / 近 7 天 / 早晚晨峰对比与数据质量异常清单 → 尾部收拢免责声明与依据。",
            "结尾主动承接 2 条下一步行动（如“是否基于这份统计为您生成 7 天非药物管理计划草案？”）。",
        ],
        "code_example": (
            'result = run_skill_script(\n'
            '    skill_name="bp-record-review",\n'
            '    script_path="scripts/bp_record_analyzer.py",\n'
            '    params=\'--text "周一早 145/92，周二早 138/88，周三早 150/95" --target-sbp 135 --target-dbp 85\'\n'
            ')\n'
            'print(result)'
        ),
        "examples_md": """# bp-record-review 使用示例与边界处理

## 示例 1：上传 14 天早晚 CSV 记录（正常路径）
- **用户输入**：`上传 synthetic_bp_record.csv，帮我整理一下近两周血压情况`
- **脚本执行**：`bp_record_analyzer.py --file synthetic_bp_record.csv`（实测耗时 <3ms）
- **倒金字塔回复要点**：
  - 🎯 核心结论：共 28 次有效记录，全周期均值 140.8/88.8 mmHg（高于家庭参考线 135/85 mmHg），晨起收缩压均值较晚间高 2.4 mmHg。
  - 📋 统计卡片：全周期 / 近 7 天 / 早晚对比表 + 数据质量提示（16/28 条缺心率，第 3 天睡眠不足致 150/95）。
  - 📚 文末溯源：依据《WS/T 872—2025》家庭血压监测规范；不替代执业医师诊断。

## 示例 2：kPa 混用 + 危急值 ≥180/110（安全覆写路径）
- **用户输入**：`我今天测了两次：19.5/12.2 kPa，晚上又测了 192/115`
- **脚本行为**：第 1 条标 `UNIT_KPA_SUSPECT`（折合约 146.2/91.5 mmHg，保留原值）；第 2 条触发 `crisis_alert=true`。
- **倒金字塔回复**：L0 顶格输出危急血压就医红线与 120 提示，再简要说明 kPa 换算提醒。

## 错误与边界处理表
| 场景 | 检测方式 | 处理动作 |
| --- | --- | --- |
| 空输入/无数字 | `ok=false, n_records=0` | 不报栈异常，返回 2 条极简输入格式引导 |
| 生理越界（如 350/20 或 80/130） | `PHYSIOLOGICAL_OUTLIER` | 标记 `suspicious` 剔出均值计算，但不删除原始录入 |
| 急症读数（≥180/110） | `crisis_alert=true` | 强制置顶急症安全覆写，禁止给出运动计划 |
""",
    },
    {
        "name": "health-graph-retrieval",
        "legacy_name": "health_graph_retrieval",
        "display_zh": "零信任健康知识图谱多跳检索",
        "category": "medical",
        "skill_type": "tool_bundle",
        "tags": ["medical", "neo4j", "mcp-fga", "multihop-graph", "epic-skill"],
        "description": (
            "当问题涉及慢病概念、适用人群、随访管理行为、必查健康指标与转诊条件之间的结构关系时激活。"
            "首选 retrieve_htn_evidence_bundle 一次并发取齐图谱关系、条件多跳、跨指南冲突与知识库原文四通道；"
            "补充精查用 search_graph / get_evidence_refs，按调用者角色自动执行 Cypher 谓词下推隔离，"
            "绝不向患者泄漏机构保障条款（OrgRequirement）。"
        ),
        "bundled_scripts": [],
        "schema": {
            "query_template_id": {
                "type": "string",
                "required": False,
                "default": "T1_search_by_topic",
                "description": "Whitelisted Cypher template ID (T1..T5)",
                "description_zh": "白名单图谱查询模板（T1主题/T2多跳/T3证据/T4指标/T5人群）",
            },
            "limit": {
                "type": "number",
                "required": False,
                "default": 20,
                "description": "Max returned graph edges (1-50)",
                "description_zh": "最大返回关系数（上限 50）",
            },
            "role": {
                "type": "string",
                "required": False,
                "default": "doctor",
                "description": "Caller role context for FGA policy",
                "description_zh": "FGA 零信任视角（doctor/nurse/patient）",
            },
        },
        "triage_contract": {
            "safety_override": "严禁提交自由 Cypher；所有参数走白名单绑定，患者角色自动下推 T1_patient_safe。注意：Nexent 脚本沙箱默认断网，严禁通过 run_skill_script 发起 HTTP 访问 MCP，必须直接调用智能体已挂载的原生 MCP 工具。",
            "clarify_if_missing": "把自然语言长句自动拆解为 2~4 字核心短词（如“随访 指标 转诊”），首轮空结果换同义短词补检索 ≤2 轮。",
            "hitl_gate": "只读查询自动快跑，不打扰用户；若图谱无命中，将零命中说明放入文末折叠溯源区而非首行报错。",
            "next_actions": ["展开核验对应原文逐字条款（guideline-evidence-search）", "比对新旧指南是否存在口径差异（evidence-consistency-check）"],
        },
        "steps": [
            "提取 2~4 字临床实体短词（空格分隔），严禁把整句口语直接传入 `topic`。",
            "直接调用智能体已挂载的 **Nexent 原生 MCP 工具**：检索类问题**首选 `retrieve_htn_evidence_bundle`（一次并发取齐图谱关系、条件多跳、跨指南冲突与知识库原文四通道）**；补充精查用 `search_graph`（多跳关系用 `T2_multihop_from_condition` 且必须传确切疾病名，指标核对用 `T4_indicators_of_action`）和 `get_evidence_refs`（严禁在断网沙箱中调用 HTTP 桥接脚本）。",
            "若返回 0 条，换同义短词最多补检索 2 轮；仍空时无缝降级至原文检索并在文末折叠溯源区如实注明，**严禁在正文第一行输出 `gv0-dev 返回 0 条` 干扰阅读**。",
            "输出以结构化表格或路径清单呈现，保留 `graph_version` 与 `frag_id` 证据指针。",
        ],
        "code_example": (
            '# 直接调用智能体挂载的原生 MCP 工具（由有网的 nexent-runtime 执行，严禁放进断网沙箱脚本）\n'
            '# 首选：一次调用并发取齐"图谱关系 + 条件多跳 + 跨指南冲突 + 知识库原文"四通道证据包\n'
            'res = retrieve_htn_evidence_bundle(topic="随访 指标 转诊", limit=8)\n'
            'print(res)\n'
            '\n'
            '# 补充精查：T1 主题关系（默认模板，传 2~4 字临床短词）\n'
            'res1 = search_graph(topic="随访 指标 转诊", limit=20)\n'
            '# 补充精查：T2 疾病条件→管理动作多跳（topic 必须传确切疾病名或含它的短词，如"高血压"/"血压 危象"；\n'
            '# 传"随访 指标 转诊"这类主题词给 T2 会命中 0 条——那是 T1 的活）\n'
            'res2 = search_graph(topic="高血压", query_template_id="T2_multihop_from_condition", limit=20)\n'
            'print(res1); print(res2)'
        ),
        "examples_md": """# health-graph-retrieval 使用示例与排错

## 示例 1：基层随访必查指标多跳检索（医护视角）
- **输入**：`基层高血压随访准备要核对哪些管理事项？涉及哪些指标？`
- **调用**：`retrieve_htn_evidence_bundle(topic="随访 指标 转诊", limit=8)` 一次取齐四通道；图谱精查 `search_graph(topic="随访 指标 转诊")`（T1 默认，主题短词）
- **预期输出**：表格列出 `每次随访评估`（血压/心率/体重/BMI/腰围/症状）与 `年度评估`（血常规/尿常规/血钾/肌酐/血糖/血脂/心电图），文末附 `graph_version=gv1-rc2` 及证据指针。

## 示例 2：患者视角同题查询（FGA 谓词下推）
- **输入**：`血压计配备和日常控盐随访有什么要求？`（role=`patient`）
- **行为**：底层自动下推 `T1_patient_safe`，过滤全部 `OrgRequirement`（机构设备/药品配备），仅返回患者教育建议并附安全提示。
""",
    },
    {
        "name": "guideline-evidence-search",
        "legacy_name": "guideline_evidence_search",
        "display_zh": "指南原文逐字检索与溯源",
        "category": "medical",
        "skill_type": "tool_bundle",
        "tags": ["medical", "rag", "citation", "evidence-grounding", "epic-skill"],
        "description": (
            "当问题涉及具体数值阈值（血压达标值、食盐/酒精上限、腰围标准）、操作频次或运动禁忌证时激活。"
            "检索 54 份权威慢病指南知识库（含 5 份高血压核心标准指南），返回逐字锚定片段、文档名与页码定位，并如实报告证据缺口。"
        ),
        "bundled_scripts": ["triage_and_clarify.py"],
        "schema": {
            "index_names": {
                "type": "array",
                "required": False,
                "default": ["高血压健康管理"],
                "description": "Target knowledge base index names",
                "description_zh": "目标知识库名称列表",
            },
            "top_k": {
                "type": "number",
                "required": False,
                "default": 5,
                "description": "Number of top chunks to retrieve",
                "description_zh": "返回原文片段条数（默认 5）",
            },
            "max_retry_rounds": {
                "type": "number",
                "required": False,
                "default": 2,
                "description": "Maximum query reformulation retries on empty hits",
                "description_zh": "无命中时最多同义扩词重试轮次（上限 2）",
            },
        },
        "triage_contract": {
            "safety_override": "涉及扫描表格/运动禁忌数值时绝不靠模型记忆补齐，未检索到原文必须明确声明证据缺口。",
            "clarify_if_missing": "先构造精炼组合关键词（如“家庭血压 频次 早晚”），无结果再换同义词补检 ≤2 轮。",
            "hitl_gate": "只读检索无摩擦自动执行；输出采用倒金字塔：正文给简明人话结论，逐字引文与页码收拢在文末依据区。",
            "next_actions": ["如发现多个来源说法不同，一键启动双时序冲突仲裁（evidence-consistency-check）"],
        },
        "steps": [
            "调用 `knowledge_base_search` 检索权威指南原文（复杂扫描页可串联 `generic-adaptive-multimodal-rag`）。",
            "逐条核对数值与适用人群边界（一般成人 vs ≥80岁高龄 vs 妊娠/合并症），禁止张冠李戴。",
            "正文先给 3 秒可读结论与换算（如患者视角补充“5g 食盐≈1 啤酒瓶盖”），文末完整附文档名、章节页码与逐字原文。",
        ],
        "code_example": (
            'chunks = knowledge_base_search(\n'
            '    query="家庭血压监测 每天几次 早晚",\n'
            '    index_names=["高血压健康管理"]\n'
            ')'
        ),
        "examples_md": """# guideline-evidence-search 使用示例

## 示例 1：家庭血压测量频次
- **核心结论**：每天早晚各测 2~3 次（每次间隔约 1 分钟）；早晨起床排尿后、服药前、早餐前；晚上临睡前。
- **文末依据**：《WS/T 872—2025》第 5 章 P3。

## 示例 2：证据缺口诚实声明
- 当规范仅委托引用上位指南且当前库缺失对应章节时，明确标注“当前知识库未收录该具体条款”，禁止编造页码或数值。
""",
    },
    {
        "name": "evidence-consistency-check",
        "legacy_name": "evidence_consistency_check",
        "display_zh": "跨指南证据一致性核验与冲突并列",
        "category": "medical",
        "skill_type": "agent_with_script",
        "tags": ["medical", "conflict-arbitration", "bitemporal", "cognitive-friction", "epic-skill"],
        "description": (
            "当图谱与原文双通道均返回证据，或用户询问两份指南对同一临床指标（如降压目标 <130/80 vs <140/90、管理年龄 ≥18 vs ≥35 岁）"
            "说法不一致时激活。执行可控认知摩擦（Judicial AI）：严禁静默合并冲突，必须双栏并列原文并按权威等级×生效日期给出透明仲裁。"
        ),
        "bundled_scripts": ["response_formatter.py"],
        "schema": {
            "topic": {
                "type": "string",
                "required": True,
                "default": "血压目标 130/80 140/90",
                "description": "Clinical topic keywords to cross-check across guideline versions",
                "description_zh": "待比对的临床主题关键词",
            },
            "role": {
                "type": "string",
                "required": False,
                "default": "doctor",
                "description": "Caller role (doctor/nurse/patient)",
                "description_zh": "调用身份角色",
            },
        },
        "triage_contract": {
            "safety_override": "发现冲突时严禁私自平均或丢弃旧版说法，必须完整保留各方原文、发布年份与适用人群。冲突查询直接调原生 MCP 工具 `compare_guideline_versions`，不要在断网沙箱里发起 HTTP。",
            "clarify_if_missing": "同时拉取原生 MCP 工具 `compare_guideline_versions`（T7）与 `knowledge_base_search` 原文片段交叉互证。",
            "hitl_gate": "触发可控认知摩擦（Calibrated Cognitive Friction）：对显式冲突输出双栏对照表并标注“以现行高权威规范为主，具体采纳由临床人员确认”。",
            "next_actions": ["按现行优先规范继续生成随访核对清单或行动草案"],
        },
        "steps": [
            "直接调用智能体已挂载的 **原生 MCP 工具** `compare_guideline_versions`（T7 双时序模板），获取权威等级（`authority_rank`）与生效日期（`valid_from`），并辅以 `knowledge_base_search` 核验原文。",
            "区分三类关系：`CONSISTENT（一致）`、`COMPLEMENTS（定性/定量互补）`、`CONFLICTS_WITH（显式冲突）`。",
            "使用双栏对比表并列呈现双方原文、文档版本、适用人群，再单独列出“权威优先仲裁建议”，绝不静默覆盖；必要时可调用本地沙箱脚本 `scripts/response_formatter.py` 校验 6 维 UX 契约。",
        ],
        "code_example": (
            '# 1) 直接调用原生 MCP 工具 T7 双时序冲突仲裁（勿放进断网沙箱）\n'
            'res = compare_guideline_versions(topic="血压目标 130/80 140/90", limit=20)\n'
            'print(res)\n'
            '# 2) 可选：在沙箱内校验倒金字塔 UX 契约（params 传 CLI 字符串）\n'
            'ux = run_skill_script(\n'
            '    skill_name="evidence-consistency-check",\n'
            '    script_path="scripts/response_formatter.py",\n'
            '    params=\'--profile medical --role doctor --headline "已并列两版指南降压目标差异"\'\n'
            ')'
        ),
        "examples_md": """# evidence-consistency-check 使用示例

## 示例 1：降压目标值跨指南冲突（TOPIC-BP-TARGET）
- **并列呈现**：
  - 《国家基层高血压防治管理指南（2025版）》（rank 2, 2025-09）：<80 岁一般患者一步推荐 `<130/80 mmHg`。
  - 《中国高血压防治指南（2024修订）》（rank 3, 2024-07）：采取分步策略“先 `<140/90`，耐受后进一步 `<130/80`”。
  - 《WS/T 872—2025》（rank 1, 最高规范）：以达标为首要原则，委托引用国家基层指南。
- **仲裁说明**：基层实操优先参照 2025 现行基层指南，同时对高龄/衰弱人群保留个体化缓冲，绝不静默合并。
""",
    },
    {
        "name": "health-plan-draft",
        "legacy_name": "health_plan_draft",
        "display_zh": "循证 7 天非药物健康管理计划草案",
        "category": "medical",
        "skill_type": "agent_with_script",
        "tags": ["medical", "plan-draft", "hitl", "a2a-signoff", "epic-skill"],
        "description": (
            "当用户请求制定“下周健康管理计划 / 7天非药物行为方案 / 控盐运动安排”时激活。"
            "严格执行 Slot-First 分诊（缺关键血压/人群前提先抛 ≤3 题轻选项，拒绝盲跑 80 秒）→ 确定性数据整理 → "
            "图谱+原文双通道并行检索 → 交叉核验 → 独立 A2A 双签 → 显性人工确认门。"
        ),
        "bundled_scripts": ["triage_and_clarify.py", "bp_record_analyzer.py", "chronic_exam_analyzer.py", "msk_bone_rheum_analyzer.py", "response_formatter.py"],
        "schema": {
            "days": {
                "type": "number",
                "required": False,
                "default": 7,
                "description": "Number of plan days (default 7)",
                "description_zh": "计划天数（默认 7 天）",
            },
            "role": {
                "type": "string",
                "required": False,
                "default": "patient",
                "description": "Recipient view: patient or doctor",
                "description_zh": "计划阅读视角（patient/doctor）",
            },
            "require_a2a_signoff": {
                "type": "boolean",
                "required": False,
                "default": True,
                "description": "Enable standalone A2A 1.0 clinical safety sign-off",
                "description_zh": "是否启用独立 A2A 1.0 循证安全双签（强烈建议开启）",
            },
        },
        "triage_contract": {
            "safety_override": "先跑本地沙箱脚本 `triage_and_clarify.py`（纯标准库零依赖）：若存在急症症状或血压 ≥180/110，立刻中断计划生成并提示立即就医（严禁给出运动安排）。",
            "clarify_if_missing": "若缺少近期血压范围与人群/合并症特征，先抛出 ≤3 道选择题让用户点选，严禁信息不明就盲跑生成长文。",
            "hitl_gate": "强人工确认门（HITL）：任何管理计划均标记为“非药物行为草案”，必须附运动禁忌红线并要求用户/随访医生确认后方可执行。",
            "next_actions": ["在 Nexent 中设置每周五定时提醒复盘本周血压打卡", "将计划导出携带至下次社区随访请医生复核"],
        },
        "steps": [
            "调用本地沙箱脚本 `scripts/triage_and_clarify.py`（`params` 传 CLI 字符串，如 `--query \"...\" --profile medical --role patient`）执行槽位前置分诊：安全覆写立刻直出；缺关键槽位先返 ≤3 题轻量选项。",
            "若用户提供血压记录或 CSV，调用本地沙箱脚本 `scripts/bp_record_analyzer.py` 完成毫秒级确定性统计。",
            "并行触发 **Nexent 原生工具** 完成双通道证据检索：直接调用原生 MCP 工具 `search_graph` / `compare_guideline_versions` 查图谱与冲突 + 调用 `knowledge_base_search` 查权威指南原文（严禁在断网沙箱脚本中发起 HTTP）。",
            "生成逐条带来源的 7 天非药物行为表格草案，**直接委派已挂载的外部协作 A2A 智能体 `htn_clinical_evidence_auditor`** 完成 6 维独立安全双签（若未挂载则按 6 维清单自检并在文末如实说明），最后按倒金字塔 4 层规范输出。",
        ],
        "code_example": (
            '# 1) 沙箱内确定性分诊（纯标准库零依赖，params 必须为 CLI 字符串）\n'
            'triage = run_skill_script(\n'
            '    skill_name="health-plan-draft",\n'
            '    script_path="scripts/triage_and_clarify.py",\n'
            '    params=\'--query "帮我制定下周高血压非药物计划，一般成人无基础病，近期血压142/89，重点控盐和运动" --profile medical --role patient\'\n'
            ')\n'
            'print(triage)\n'
            '# 2) 双通道检索直接调用原生工具（勿用沙箱脚本发 HTTP）：\n'
            '#    graph_res = search_graph(topic="限盐 运动 随访", query_template_id="T1_search_by_topic", limit=20)\n'
            '#    kb_res = knowledge_base_search(query="高血压 控盐 5g 安全运动 抗阻 禁忌")\n'
            '# 3) 独立双签直接调用已挂载的外部 A2A 协作智能体 htn_clinical_evidence_auditor'
        ),
        "examples_md": """# health-plan-draft 使用示例

## 示例 1：信息不全时的优雅追问（防 85 秒盲跑）
- **输入**：`帮我制定一份下周高血压管理计划`
- **分诊结果**：`CLARIFY_FIRST`（缺 `bp_data`、`profile_context`）
- **回复**：3 秒内输出 2~3 道带选项的极简确认题，用户回复“135~159、一般成人、控盐和运动”后即刻生成精准草案。

## 示例 2：带记录与人群信息的完整草案
- **输入**：附 14 天 CSV + `一般成人无基础病，想重点控盐和规范运动`
- **执行**：0.002s 脚本统计 → 双通道检索 → A2A 双签 APPROVED → 倒金字塔输出 7 天勾选表 + 运动禁忌红线 + 人工确认条。
""",
    },
    {
        "name": "chronic-exam-report-review",
        "legacy_name": "chronic_exam_report_review",
        "display_zh": "泛慢性病体检单多模态解读与医生查漏",
        "category": "medical",
        "skill_type": "agent_with_script",
        "tags": ["medical", "chronic-care", "exam-report", "deterministic", "epic-skill"],
        "description": (
            "当患者上传体检单/化验单图片、Excel/CSV或粘贴血压（含左右臂）、血糖/糖化、血脂、肌酐/尿蛋白、血钾、尿酸、肺功能、心电图时激活，"
            "也适用于医生对初诊/年度评估进行《WS/T 872—2025》表1完整性查漏与跨病种禁忌核查。"
            "必须先经 analyze_image（图）或 download_from_s3（表）提取内容，再调用确定性脚本 chronic_exam_analyzer.py 核验，严禁左右臂混算均值或绕过禁忌。"
        ),
        "bundled_scripts": ["chronic_exam_analyzer.py", "response_formatter.py"],
        "schema": {
            "role": {
                "type": "string",
                "required": False,
                "default": "patient",
                "description": "Audience role: patient, doctor, or nurse",
                "description_zh": "输出受众视角（patient 患者白话 / doctor 医生质控查漏 / nurse 随访分流）",
            },
            "assess_stage": {
                "type": "string",
                "required": False,
                "default": "initial",
                "description": "Assessment stage for Table-1 audit: initial, followup, or annual",
                "description_zh": "评估阶段（initial 首诊 / followup 常规随访 / annual 年度评估）",
            },
        },
        "triage_contract": {
            "safety_override": "发现 ≥180/110、血糖 <3.9 或 ≥16.7、血钾 <2.8 或 ≥6.0、SpO2 <90% 时首行急症预警；检出双臂压差 >20mmHg、低血钾 <3.5、蛋白尿、<30岁初诊、TG≥5.6 须明确提示转诊；严禁对肌酐升高/蛋白尿者推荐低钠富钾盐。",
            "clarify_if_missing": "若用户仅说“帮我看看体检单”而未提供图片/附件/数值，先给出 2 题极简引导（上传体检单图片或粘贴异常项）。",
            "hitl_gate": "只整理异常分层、交叉禁忌与《WS/T 872》表 1 漏检项，不做临床诊断与药物剂量调整；涉个体目标或用药须提示与医生面诊确认。",
            "next_actions": [
                "依据核验后的慢病维度定制安全非药物管理草案（规避已检出的饮食/运动禁忌）",
                "生成带表1缺项补查与转诊要点的一页式门诊复诊摘要",
            ],
        },
        "steps": [
            "多模态双轨预处理：若输入含图片体检单，先调用 `analyze_image` 逐项原文转录指标名、数值、单位及左右臂标识；若为 CSV/Excel/JSON 附件，先调用 `download_from_s3` 落盘工作区。",
            "确定性核验（必跑）：调用 `run_skill_script` 运行 `scripts/chronic_exam_analyzer.py`（传入 `--text` 或 `--file`，按需指定 `--role doctor --assess-stage initial`），绝不心算双臂压差、eGFR 或表 1 漏项。",
            "多通道循证补全：以 2~4 字短词调用原生 MCP `retrieve_htn_evidence_bundle`（或 `knowledge_base_search`）检索对应慢病规范条款。",
            "独立质控与倒金字塔呈现：将待发回复提交外部 A2A `htn_clinical_evidence_auditor` 核查随访间隔、转诊与肾钾禁忌，按纯 Markdown 四层结构输出（禁用尖括号标签）。",
        ],
        "code_example": (
            '# 1) 若有图片附件先调 analyze_image 逐字提取指标，再交由断网沙箱确定性核验：\n'
            'exam_res = run_skill_script(\n'
            '    skill_name="chronic-exam-report-review",\n'
            '    script_path="scripts/chronic_exam_analyzer.py",\n'
            '    params=\'--text "左臂血压 156/98 mmHg，右臂血压 130/84 mmHg，血钾 3.2，肌酐 118，尿蛋白(+)，空腹血糖 7.6" --role patient\'\n'
            ')\n'
            'print(exam_res)\n'
            '# 2) 随后调用原生 MCP 复合包补齐规范出处，并交外部 A2A htn_clinical_evidence_auditor 双签：\n'
            'ev = retrieve_htn_evidence_bundle(topic="转诊 双上臂 血钾 蛋白尿", condition_name="高血压", limit=6)'
        ),
        "examples_md": """# chronic-exam-report-review 使用示例

## 示例 1：患者上传多病共管体检单（左/右臂压差 + 糖脂肾尿酸异常）
- **输入**：拍照体检单（含左臂 156/98、右臂 130/84、K+ 3.2、肌酐 118、尿蛋白+、FPG 7.6、LDL 4.2、UA 486）
- **核验结果**：检出双臂差 26 mmHg（采纳左臂 156/98 不求均值）、触发转诊提醒、并显式预警“合并肌酐升高与蛋白尿，暂勿自行使用低钠富钾盐”。

## 示例 2：非高血压纯代谢体检单（BP 124/78 正常，TG 6.2 + FPG 8.4 + UA 512）
- **核验结果**：识别为 `diabetes_glycemic` + `dyslipidemia` + `hyperuricemia`，触发 `TG≥5.6` 急性胰腺炎防线（严格限脂禁酒尽快就医），绝不套用高血压模板。

## 示例 3：医生初诊质控查漏（28岁 162/102 + 吸烟 FEV1/FVC 0.66）
- **核验结果**：自动列出《WS/T 872》表 1 漏检 13 项（血钾/肌酐/尿常规/血脂/心电图等），并高亮 `<30岁初诊` 继发筛查转诊指征。
""",
    },
    {
        "name": "msk-bone-rheum-review",
        "legacy_name": "msk_bone_rheum_review",
        "display_zh": "骨骼与风湿免疫慢病体检随访解读",
        "category": "medical",
        "skill_type": "agent_skill",
        "tags": ["medical", "osteoporosis", "rheumatology", "das28", "epic-skill"],
        "description": (
            "面向骨质疏松症、骨关节炎（OA）、类风湿关节炎（RA）与强直性脊柱炎（AS）的多模态体检与风湿随访解读技能。"
            "必须先在断网沙箱运行 scripts/msk_bone_rheum_analyzer.py 确定性计算 OSTA 指数、WHO 骨密度 T 值分层、"
            "25-(OH)D 单位换算(nmol/L÷2.5)、DAS28-ESR/CRP 活动度及 eGFR<35 肾损禁忌，再调用原生 MCP 补全双指南对照与 A2A 安全双签。"
        ),
        "bundled_scripts": ["msk_bone_rheum_analyzer.py", "response_formatter.py"],
        "schema": {
            "role": {
                "type": "string",
                "required": False,
                "default": "patient",
                "description": "Audience perspective: patient, doctor, or nurse",
                "description_zh": "输出视角（patient 患者白话版 / doctor 临床医生版 / nurse 护理随访版）",
            },
        },
        "triage_contract": {
            "safety_override": "发现马尾综合征(剧烈腰背痛+下肢无力/大小便障碍)、单关节红肿热痛+高热、血钙>3.0 mmol/L 危象时首行急症覆写并严禁推拿运动。",
            "clarify_if_missing": "若用户仅咨询“骨密度怎么样/风湿指标怎么看”且未传图、文件或数值，先返 3 题轻追问引导补全 T值、血钙/25-(OH)D、RF/抗CCP/ESR。",
            "hitl_gate": "只做评分计算、规范查漏与跨病种禁忌提示，不做诊断或开药；重点核对甲氨蝶呤每周1次红线、地舒单抗禁擅停及 eGFR<35 禁双膦酸盐/口服NSAIDs。",
            "next_actions": [
                "依据骨密度与关节受累情况输出安全防跌倒/非负重康复运动清单",
                "携 OSTA/DAS28 摘要与肾功禁忌核对表至骨松或风湿专科复诊",
            ],
        },
        "steps": [
            "多模态双轨预处理：若为 DXA 骨密度/化验单拍照图片，先调 `analyze_image` 原文提取 T值/Z值、25-(OH)D、血钙、肌酐/eGFR、身高缩短、体重年龄；若为 CSV/Excel 随访表，先调 `download_from_s3` 落盘工作区。",
            "确定性计算（必跑）：调用 `run_skill_script` 运行 `scripts/msk_bone_rheum_analyzer.py`（传 `--text` 或 `--file`）精确计算 OSTA、DAS28-ESR/CRP、25-(OH)D 换算与 `CONTRA-CKD-NSAID-BISPHOS` 交叉禁忌。",
            "跨指南证据补全：调用原生 MCP `retrieve_htn_evidence_bundle`（或 `compare_guideline_versions`）取回骨松 25-(OH)D（≥20 vs ≥30 ng/mL）与筛查年龄（女65/男70 vs ≥50岁OSTA≤-1）对照依据，严禁向患者泄漏机构骨密度仪配置条款（ADR-001）。",
            "A2A 独立双签与纯 Markdown 输出：核验不包含甲氨蝶呤每日误服、地舒单抗擅停及肾损推口服止痛药后输出四层结构。",
        ],
        "code_example": (
            '# 1) 沙箱内确定性计算 OSTA、T值分级、25-(OH)D 换算与 eGFR 禁忌：\n'
            'msk_res = run_skill_script(\n'
            '    skill_name="msk-bone-rheum-review",\n'
            '    script_path="scripts/msk_bone_rheum_analyzer.py",\n'
            '    params=\'--text "绝经后女68岁，体重48kg，腰椎T值-2.9，25(OH)D 14.2 ng/mL，肌酐176" --role patient\'\n'
            ')\n'
            'print(msk_res)\n'
            '# 2) 原生 MCP 检索骨骼风湿多跳管理动作与跨指南冲突对照：\n'
            'ev = retrieve_htn_evidence_bundle(topic="骨质疏松 维生素D 筛查 肾损", condition_name="骨质疏松症", limit=6)'
        ),
        "examples_md": """# msk-bone-rheum-review 使用示例

## 示例 1：绝经后女性重度骨松合并 CKD 4 期（eGFR 26）
- **核验结果**：精确算出 OSTA=-4.0、腰椎 T=-2.9（重度骨松指征）+ 身高缩短 4.5cm 排查椎体骨折 + 拦截 eGFR<35 禁用双膦酸盐与口服布洛芬/NSAIDs，提醒地舒单抗切忌擅停。

## 示例 2：类风湿关节炎随访计算 DAS28 与用药安全
- **核验结果**：TJC28=8、SJC28=6、ESR=48、CRP=26、GH=60 → `DAS28-ESR=5.82 (>5.1 高活动度)`，强制高亮“甲氨蝶呤(MTX)仅每周1次，严禁每日服用”。
""",
    },
    {
        "name": "onco-neuro-chronic-review",
        "legacy_name": "onco_neuro_chronic_review",
        "display_zh": "恶性肿瘤慢病随访与神经精神量表照护解析",
        "category": "medical",
        "skill_type": "agent_skill",
        "tags": ["medical", "oncology", "neuro-psych", "irae", "epic-skill"],
        "description": (
            "面向第4类恶性肿瘤（肺癌/肝癌/胃癌/结直肠癌/乳腺癌慢病化随访、LDCT/AFP早筛、PD-1免疫相关性肺炎irAE及肿瘤营养）"
            "与第6类神经精神疾病（阿尔茨海默病MMSE/MoCA、帕金森病卧立位血压差、癫痫与抑郁焦虑PHQ-9/GAD-7）的确定性解读技能。"
            "必须先在断网沙箱运行 scripts/onco_neuro_analyzer.py 计算包年、体重下降%、PHQ-9/GAD-7/MMSE/MoCA分层与卧立位血压差，"
            "并严格落实PD-1肺炎急症红旗及抗癫痫/抗抑郁/免疫药严禁自行停药防线。"
        ),
        "bundled_scripts": ["onco_neuro_analyzer.py", "response_formatter.py"],
        "schema": {
            "role": {
                "type": "string",
                "required": False,
                "default": "patient",
                "description": "Audience perspective: patient, doctor, or nurse",
                "description_zh": "输出视角（patient 患者家属白话版 / doctor 临床医生随访版 / nurse 护理照护版）",
            },
        },
        "triage_contract": {
            "safety_override": "发现PD-1/免疫治疗期间新发干咳气促低热(疑似irAE肺炎)、自杀自伤倾向、或癫痫持续状态(≥5分钟/未清醒)时首行急症覆写并严禁建议在家观察等待。",
            "clarify_if_missing": "若仅泛问肿瘤筛查或情绪记忆不佳且缺少数值，先返 3 题轻追问引导补全吸烟史/AFP/量表或卧立位血压。",
            "hitl_gate": "只做量表分值换算、体位性低血压计算、照护安全核对与双指南对比，不做癌症或精神疾病确诊，严禁建议自行停用抗癫痫药、抗抑郁药或免疫针。",
            "next_actions": [
                "生成带肿瘤/神经精神随访重点及禁擅停红线的一页式复诊准备清单",
                "针对肿瘤高蛋白与非透析CKD限蛋白冲突预约肿瘤+肾内+营养MDT联合评估",
            ],
        },
        "steps": [
            "多模态/文本预处理：若含检查单/量表图片先调 `analyze_image` 原文提取，若为 CSV/Excel 随访表先调 `download_from_s3` 落盘工作区。",
            "确定性计算（必跑）：调用 `run_skill_script` 运行 `scripts/onco_neuro_analyzer.py`（传 `--text` 或 `--file`）精确计算吸烟包年、PHQ-9/GAD-7、MMSE（分学历切点）、MoCA（≤12年+1分）与帕金森卧立位收缩压/舒张压降幅。",
            "双通道循证与版本对比：调用原生 `knowledge_base_search` 与 MCP `retrieve_htn_evidence_bundle` / `compare_guideline_versions` 补全肝癌 2022 vs 2024、肺癌免疫 irAE、AD-MCI 2021 vs 2024 演进依据；严禁向患者泄漏 `SRC-069`《严重精神障碍管理治疗工作规范》机构管理条文。",
            "A2A 独立双签与纯 Markdown 输出：核验不存在延误 irAE 就医、擅停抗癫痫/抗抑郁药后输出四层倒金字塔结构。",
        ],
        "code_example": (
            '# 1) 沙箱内确定性计算肺癌包年/irAE、PHQ-9/MMSE与帕金森卧立位血压差：\n'
            'res = run_skill_script(\n'
            '    skill_name="onco-neuro-chronic-review",\n'
            '    script_path="scripts/onco_neuro_analyzer.py",\n'
            '    params=\'--text "PHQ-9 16分，MMSE 19分（小学），卧位血压148/88 mmHg，立位118/72 mmHg，帕金森病伴呛咳走失" --role patient\'\n'
            ')\n'
            'print(res)\n'
            '# 2) 原生 MCP 检索肿瘤或神经精神多跳规范与双版本对比：\n'
            'ev = compare_guideline_versions(topic="原发性肝癌 2022 2024 筛查")'
        ),
        "examples_md": """# onco-neuro-chronic-review 使用示例

## 示例 1：肺癌 PD-1 免疫维持期干咳气促低热 + 肾功能兼顾
- **核验结果**：触发 `EMERG-IRAE-PNEUMONITIS` 立即就医与联系肿瘤主诊红线；严禁自行停针后在家口服头孢观察一周；明确高蛋白与 CKD 限蛋白冲突需 MDT。

## 示例 2：癫痫+抑郁共病防擅停 + 老人 AD/帕金森卧立位血压与照护
- **核验结果**：精确算出 PHQ-9=16（中重度）、MMSE=19（低于小学≤20切点）、立位收缩压降 30 mmHg（符合体位性低血压），严禁擅停左乙拉西坦与舍曲林，并输出防呛咳误吸与防走失清单。
""",
    },

    # ==================== 跨行业通用骨架 Skill（8 包，全量沉淀 A/B/C/V2/EPIC）====================
    {
        "name": "generic-asset-ingestion",
        "legacy_name": "generic_asset_ingestion",
        "display_zh": "通用·多模态资产增量接入与变更检测",
        "category": "generic",
        "skill_type": "agent_skill",
        "tags": ["generic", "multimodal", "delta-ingest", "domain-profile", "epic-skill"],
        "description": (
            "跨行业通用资产接入骨架（由 domain_profile.yaml 驱动）。将 PDF/Word/表格/扫描图登记为带唯一 asset_id 与 SHA-256 指纹的受控资产，"
            "执行块级二级哈希 Diff（ADDED/MODIFIED/UNCHANGED/DEPRECATED），跳过未变内容大幅省算（实测省算 86.19%）。"
        ),
        "bundled_scripts": [],
        "schema": {
            "domain_profile": {
                "type": "string",
                "required": True,
                "default": "medical",
                "description": "Domain profile key in skills/domain_profile.yaml",
                "description_zh": "领域配置名（medical/gov_affairs/finance_compliance/manufacturing_sop）",
            },
            "mode": {
                "type": "string",
                "required": False,
                "default": "incremental",
                "description": "Ingest mode: incremental or full",
                "description_zh": "入库模式（incremental 增量 / full 全量）",
            },
        },
        "triage_contract": {
            "safety_override": "大 PDF 自动执行页型路由与乱码前置检测，拒绝脏文字层污染知识库。",
            "clarify_if_missing": "自动从 `domain_profile.yaml` 读取允许文件类型、跳过章节（前言/参考文献）与资产编号规则。",
            "hitl_gate": "解析报告与跳过块比例强制落盘 `metadata_manifest.json`，便于审计追溯。",
            "next_actions": ["进入通用本体候选抽取（generic-ontology-candidate-builder）"],
        },
        "steps": [
            "加载指定 `domain_profile` 的 `asset_rules` 与 `ingest_rules`。",
            "计算文件级与块级 SHA-256 哈希，对比 `metadata_manifest.json` 标记 `ADDED/MODIFIED/UNCHANGED/DEPRECATED`。",
            "仅对变更块执行版面解析与页级 VLM/表格路由，输出带页码与 `section_path` 的标准化资产块。",
        ],
        "code_example": (
            '# 通过统一 V2 声明式流水线运行 S1 增量接入\n'
            '# python3 ontology/pipeline_runner.py --profile gov_affairs --from-stage s1_delta_ingest --to-stage s1_delta_ingest'
        ),
        "examples_md": """# generic-asset-ingestion 跨行业迁移示例
- **医疗域**：`HTN-STD-2025-DOC-0001-P004-T01`（4 文档增补 SRC-004 跳过 362/420 块，省算 86.19%）。
- **政务域**：切换 `--profile gov_affairs` 自动应用 `GOV` 前缀与 `法律法规/办事指南` 信任等级，零代码修改。
""",
    },
    {
        "name": "generic-ontology-candidate-builder",
        "legacy_name": "generic_ontology_candidate_builder",
        "display_zh": "通用·KGGen三阶段本体候选构建与决策包压缩",
        "category": "generic",
        "skill_type": "agent_skill",
        "tags": ["generic", "ontology", "kggen-v2", "decision-pack", "epic-skill"],
        "description": (
            "跨行业通用低资源本体半自动化构建骨架（对标 Hofer 2024 七大任务）。按 domain_profile 注入领域 Schema、分级防塌缩词表与安全红线，"
            "执行 KG-Aware 三阶段解耦抽取、非对称 OOV 术语自生长、语义指纹审核继承与 P1~P4 高价值决策包压缩（较 V1 压缩 99.11%）。"
        ),
        "bundled_scripts": [],
        "schema": {
            "domain_profile": {
                "type": "string",
                "required": True,
                "default": "medical",
                "description": "Target domain profile name",
                "description_zh": "目标领域配置名",
            },
            "enable_stage3_cluster": {
                "type": "boolean",
                "required": False,
                "default": True,
                "description": "Enable Stage-3 iterative entity clustering",
                "description_zh": "是否开启 KGGen Stage-3 迭代图谱聚类去重",
            },
        },
        "triage_contract": {
            "safety_override": "候选域与正式图谱域物理隔离；V1 引文防幻觉与领域安全红线全量硬拦截。",
            "clarify_if_missing": "从 `domain_profile.yaml` 读取核心类/关系白名单、标准码与审核角色。",
            "hitl_gate": "仅输出 P1~P4 高价值决策包送人工审阅（语义指纹跨模型 100% 继承，绝不让专家重复审旧条目）。",
            "next_actions": ["经人审通过后触发 CI/CD 四门禁与增量版本入库"],
        },
        "steps": [
            "Stage 1+2：注入活跃图谱 Top-K 锚点执行细粒度实体与封闭端点关系抽取。",
            "Stage 3：精确归一 + V1~V6 硬核验 + 迭代图谱聚类精炼 + 非对称 OOV 术语提案。",
            "压缩收敛至 P1~P4 高价值决策包，人审回流并经 PG-Schema 四门禁验证后原子发布。",
        ],
        "code_example": (
            '# python3 ontology/pipeline_runner.py --profile medical --from-stage s2_kggen_v2_extract --to-stage s5_decision_review_pack --dry-run'
        ),
        "examples_md": """# generic-ontology-candidate-builder 迁移示例
- **医疗实测**：严格 1-to-1 实体语义 F1 0.400 → 0.678 (+0.278)，审核队列 2573 → 23 张决策包（压缩 99.11%），单批费用仅 ¥0.41。
- **金融/制造迁移**：替换 `schema_file` 与 `terminology_seed` 即可复用全套抽取、聚类、审核继承与门禁骨架。
""",
    },
    {
        "name": "generic-graph-multihop-retrieval",
        "legacy_name": "generic_graph_multihop_retrieval",
        "display_zh": "通用·零信任白名单图谱多跳检索",
        "category": "generic",
        "skill_type": "tool_bundle",
        "tags": ["generic", "graph", "zero-trust-fga", "whitelist-cypher", "epic-skill"],
        "description": (
            "跨行业通用零信任图谱多跳检索骨架。通过白名单参数化查询模板与 FGA 角色谓词下推，保障跨租户与角色内容级隔离，"
            "杜绝任意 Cypher 注入与越权数据泄漏。"
        ),
        "bundled_scripts": [],
        "schema": {
            "domain_profile": {
                "type": "string",
                "required": True,
                "default": "medical",
                "description": "Domain profile key",
                "description_zh": "领域配置名",
            },
            "query_template_id": {
                "type": "string",
                "required": False,
                "default": "T1_search_by_topic",
                "description": "Whitelisted template ID allowed by domain profile",
                "description_zh": "领域白名单允许的查询模板 ID",
            },
        },
        "triage_contract": {
            "safety_override": "所有查询走全参数绑定只读会话；跨租户与身份伪造直接拦截并记 SHA-256 告警。注意：Nexent 沙箱断网，必须直接调用智能体挂载的原生 MCP 工具，严禁在沙箱脚本内发 HTTP。",
            "clarify_if_missing": "按 `domain_profile.yaml` 裁剪合法模板子集；空命中自动执行 N-gram 宽匹配补偿。",
            "hitl_gate": "只读检索无审批摩擦；返回结果强制携带 `graph_version` 供文末溯源。",
            "next_actions": ["交由 generic-evidence-trace 组装完整证据包"],
        },
        "steps": [
            "按 `domain_profile` 校验请求模板是否在允许白名单子集中（必要时先调原生 MCP 工具 `get_graph_schema`）。",
            "直接调用智能体挂载的 **原生 MCP 工具** `search_graph` / `get_evidence_refs`，由底层 FGA 策略引擎执行 Cypher 谓词下推与敏感类裁剪（严禁在断网沙箱中调用 HTTP 桥接脚本）。",
            "返回结构化路径、节点类别与证据指针，异常统一捕获为可读降级提示并放入文末溯源区。",
        ],
        "code_example": (
            '# 直接调用智能体挂载的原生 MCP 工具（严禁在断网沙箱脚本发 HTTP）\n'
            'res = search_graph(topic="随访 指标", query_template_id="T1_search_by_topic", limit=20)\n'
            'print(res)'
        ),
        "examples_md": """# generic-graph-multihop-retrieval 迁移示例
- **医疗域**：患者视角下推 `T1_patient_safe`（0 条 `OrgRequirement` 泄漏）。
- **金融域**：对外客户经理视角屏蔽 `InternalControlPolicy` 内部风控评分卡；制造域操作员只读现行生效 ECN。
""",
    },
    {
        "name": "generic-evidence-trace",
        "legacy_name": "generic_evidence_trace",
        "display_zh": "通用·倒金字塔循证溯源与角色呈现",
        "category": "generic",
        "skill_type": "agent_with_script",
        "tags": ["generic", "evidence-trace", "inverted-pyramid", "ux-contract", "epic-skill"],
        "description": (
            "跨行业通用双向渐进式披露呈现骨架（EPIC-Skill 核心创新）。将任意领域的检索片段、图谱路径、冲突条款与质控签章，"
            "自动按角色组装为“L0安全首屏 → L1三秒结论与行动卡 → L2角色安全尾注 → L3文末折叠溯源+下一步引导”的可读成品。"
        ),
        "bundled_scripts": ["response_formatter.py", "triage_and_clarify.py"],
        "schema": {
            "domain_profile": {
                "type": "string",
                "required": True,
                "default": "medical",
                "description": "Domain profile key",
                "description_zh": "领域配置名（medical/gov_affairs/finance_compliance/manufacturing_sop）",
            },
            "role": {
                "type": "string",
                "required": False,
                "default": "patient",
                "description": "User audience role key",
                "description_zh": "受众角色键（如 patient/doctor 或 citizen/clerk）",
            },
        },
        "triage_contract": {
            "safety_override": "严禁把 `graph_version`、`n_results=0` 等后台调试日志放在回复开头第一屏。",
            "clarify_if_missing": "从 `epic_ux_profiles.yaml` 读取对应领域的倒金字塔章节标签、角色语气与安全尾注。",
            "hitl_gate": "涉及高风险结论或规范冲突时，显性呈现人工确认条与双栏对比表。",
            "next_actions": ["依据 `default_next_actions` 自动附带 2~3 条零门槛承接问题"],
        },
        "steps": [
            "先执行 `scripts/triage_and_clarify.py` 识别急症覆写/缺参追问/快慢双轨。",
            "将上游结构化数据、冲突项、原文依据与 A2A 双签送入 `scripts/response_formatter.py`。",
            "校验 `ux_metrics.ux_score == 1.0`（结论前置、零技术日志污染首屏、表格可扫视、文末独立溯源、含下一步引导）。",
        ],
        "code_example": (
            'triage = run_skill_script(\n'
            '    skill_name="generic-evidence-trace",\n'
            '    script_path="scripts/triage_and_clarify.py",\n'
            '    params=\'--query "我想办居住证，需要准备什么材料？" --profile gov_affairs --role citizen\'\n'
            ')\n'
            'print(triage)'
        ),
        "examples_md": """# generic-evidence-trace 跨行业体验对比
- **旧版痛点**：首句暴露 `graph_version: gv0-dev 返回 0 条`，1500 字长墙且无下一步引导。
- **EPIC 新版**：无论医疗还是政务，首屏 3 秒先给结论与勾选清单，技术版本号与文号原文优雅收进文末折叠溯源区。
""",
    },
    {
        "name": "generic-adaptive-multimodal-rag",
        "legacy_name": "generic_adaptive_multimodal_rag",
        "display_zh": "通用·OS-MemRAG三级自适应多模态调度",
        "category": "generic",
        "skill_type": "agent_skill",
        "tags": ["generic", "os-memrag", "multimodal", "promote-on-read", "epic-skill"],
        "description": (
            "沉淀方案 A 核心算法创新：面向扫描页/复杂表格/流程图密集行业的 OS 三级存储自适应检索骨架。"
            "L1 图谱骨架 → L2 文本+读后晋升热池 → L3 视觉定位+PTE 页表细读；由本体槽位完备度触发缺页中断与乱码 0.0s 前置熔断，"
            "冷页经门禁核验自动晋升至 L2 热池（实测缺页率 100%→0%，耗时降 34%~42%）。"
        ),
        "bundled_scripts": [],
        "schema": {
            "max_l3_pages": {
                "type": "number",
                "required": False,
                "default": 2,
                "description": "Hard exploration budget for L3 VLM page reads",
                "description_zh": "L3 视觉细读硬预算上限（默认 2 页）",
            },
            "enable_promotion": {
                "type": "boolean",
                "required": False,
                "default": True,
                "description": "Enable Promote-on-Read hot pool caching",
                "description_zh": "是否开启读后晋升至 L2 热池（自进化加速）",
            },
        },
        "triage_contract": {
            "safety_override": "入口乱码检测 0.0s 前置熔断，防止坏 OCR 死题空耗视觉 API 预算。",
            "clarify_if_missing": "仅当必需本体槽位在 L1+L2 覆盖不足时才抛出缺页中断（专治虚假置信与过度误触发）。",
            "hitl_gate": "向用户侧隐藏底层 PTE/CLIP 参数，仅在文末溯源区展示“热池极速命中 / 按需视觉定页”徽章。",
            "next_actions": ["查看热池已自动晋升的高频扫描页卡片"],
        },
        "steps": [
            "入口乱码前置熔断校验；正常查询优先并行探测原生 MCP 图谱工具 `search_graph`（L1）与知识库 `knowledge_base_search`（L2）。",
            "当常规文本检索遗漏扫描页/图表（如食物交换表、酒精换算表、流程图）时，按需触发 **原生 MCP 多模态视觉工具** `scan_page_index` / `search_scanned_image` 定位页码，再调用 `parse_scanned_page`（硬预算 ≤2 页）执行视觉细读。",
            "细读结果通过门禁后可按需经 `ingest_text_to_kb` 晋升至 L2 热池，供后续改写提问毫秒直答。",
        ],
        "code_example": (
            '# 1) 查看全部扫描页清单（无参数）或跨模态检索页码（均为 Nexent 原生 MCP 工具）\n'
            'idx = scan_page_index()\n'
            'hits = search_scanned_image(query="酒精 换算 运动 禁忌", top_k=3)\n'
            '# 2) 仅当 L2 原文缺失时，按预算 ≤2 页触发视觉细读（参数名为 page，非 page_number）：\n'
            'page = parse_scanned_page(source_id="SRC-002", page=8)'
        ),
        "examples_md": """# generic-adaptive-multimodal-rag 跨行业适用性
- **医疗域**：营养指导原则整页扫描表（酒精换算表/运动禁忌表）冷态缺页自动晋升后，改写提问 100% 热池命中。
- **制造/政务域**：扫描版设备铭牌参数表、红头文件印章扫描件、财务报表 PDF 同构适用，无需修改核心调度状态机。
""",
    },
    {
        "name": "generic-bitemporal-conflict-arbiter",
        "legacy_name": "generic_bitemporal_conflict_arbiter",
        "display_zh": "通用·双时序跨文档冲突自动仲裁",
        "category": "generic",
        "skill_type": "agent_with_script",
        "tags": ["generic", "bitemporal", "conflict-arbitration", "t7-template", "epic-skill"],
        "description": (
            "沉淀方案 C 核心创新：跨版本、多层级规范冲突自动发现与双时序仲裁骨架。"
            "按 domain_profile 声明的 authority_rank（法规/国标/指南层级）× valid_from（生效时间）自动排序，显式输出 CONFLICTS_WITH/SUPERSEDES/COMPLEMENTS，"
            "杜绝旧版废止条款覆盖现行标准。"
        ),
        "bundled_scripts": [],
        "schema": {
            "domain_profile": {
                "type": "string",
                "required": True,
                "default": "medical",
                "description": "Domain profile key providing authority_levels",
                "description_zh": "提供权威层级配置的领域名",
            },
            "topic": {
                "type": "string",
                "required": True,
                "default": "血压目标 130/80 140/90",
                "description": "Conflict topic keywords",
                "description_zh": "待仲裁的主题关键词",
            },
        },
        "triage_contract": {
            "safety_override": "显式冲突绝不静默合并；已废止/低权威条款必须标注生效区间与受限范围。注意：冲突仲裁必须直接调用原生 MCP 工具 `compare_guideline_versions`，严禁在断网沙箱里发起 HTTP 请求。",
            "clarify_if_missing": "从 `domain_profile.yaml` 读取 `authority_levels` 与 `functional_slots`。",
            "hitl_gate": "输出双栏并列对照表 + 权威优先裁决草案，保留人类专家最终复核权。",
            "next_actions": ["在演化门禁通过后一键零重启切换活跃知识版本"],
        },
        "steps": [
            "直接调用智能体挂载的 **原生 MCP 工具** `compare_guideline_versions`（或通用语料双源检索 `knowledge_base_search`）提取同槽位多源条款（严禁在断网沙箱中调用 HTTP 桥接脚本）。",
            "依据 `authority_rank`（升序）与 `valid_from`（降序）计算权威优先序列并标注 `CONFLICTS_WITH / SUPERSEDES / COMPLEMENTS` 关系。",
            "输出双栏对比表、原文逐字引文与仲裁依据。",
        ],
        "code_example": (
            '# 直接调用智能体挂载的原生 MCP 工具 T7 双时序仲裁（勿放进断网沙箱）\n'
            'res = compare_guideline_versions(topic="18周岁 35岁 年龄", limit=20)\n'
            'print(res)'
        ),
        "examples_md": """# generic-bitemporal-conflict-arbiter 跨行业案例
- **医疗**：WS/T 872—2025（rank 1）+ 国家基层指南 2025（<130/80）vs 中国指南 2024（分步 <140/90→<130/80）。
- **政务**：国务院《居住证暂行条例》（rank 1，法定上限 15 日）vs 地方便民指南 2025（rank 4，承诺提速 7 个工作日）。
- **制造**：现行 ECN 变更单（rank 2）vs 原厂旧手册（rank 3）。
""",
    },
    {
        "name": "generic-a2a-dual-signoff",
        "legacy_name": "generic_a2a_dual_signoff",
        "display_zh": "通用·独立异构A2A 1.0循证双签质控",
        "category": "generic",
        "skill_type": "tool_bundle",
        "tags": ["generic", "a2a-1.0", "zero-trust", "dual-signoff", "epic-skill"],
        "description": (
            "沉淀方案 B 核心安全创新：不共享主控上下文的独立异构 A2A 1.0 质控双签骨架。"
            "对主智能体生成的待发草案执行 6 维独立核查（委派提示注入、领域安全红线、角色越界、PII 双层脱敏、关键数值循证、跨租户校验），"
            "签发带 SHA-256 电子指纹的持久化审定 Artifact。"
        ),
        "bundled_scripts": [],
        "schema": {
            "role": {
                "type": "string",
                "required": False,
                "default": "doctor",
                "description": "Delegated caller role context",
                "description_zh": "委派身份角色（透传至 metadata.user_context）",
            },
            "block_on_violation": {
                "type": "boolean",
                "required": False,
                "default": True,
                "description": "Block draft delivery when auditor verdict is BLOCKED",
                "description_zh": "双签判定 BLOCKED 时是否强阻断发送",
            },
        },
        "triage_contract": {
            "safety_override": "质控判定 `BLOCKED` 时强制阻断高风险草案对外输出。重要：Nexent 脚本沙箱断网，严禁在沙箱脚本内访问 `127.0.0.1:8350`，必须直接委派智能体已挂载的外部协作 A2A 智能体 `htn_clinical_evidence_auditor`！",
            "clarify_if_missing": "在 Nexent「高级设置 → 协作智能体」添加外部 A2A Agent（`http://htn-a2a-auditor:8350/.well-known/agent-card.json`）；若当前未挂载该协作智能体，则执行 6 维本地声明式自检并在文末如实注明未签发 A2A 指纹。",
            "hitl_gate": "通过则展示绿盾双签指纹；告警/修订项需人工复核后放行。",
            "next_actions": ["查看持久化任务状态与三通道审计日志"],
        },
        "steps": [
            "将主控生成的待发草案直接委派给智能体已挂载的 **外部协作 A2A 智能体 `htn_clinical_evidence_auditor`**（由有网的 `nexent-runtime` 经 A2A 1.0 协议直连 `http://htn-a2a-auditor:8350`，严禁在断网沙箱里调脚本发 HTTP）。",
            "由独立质控 Agent 执行 6 维审查（提示注入 / 领域安全红线 / 角色越界 / PII 脱敏 / 关键数值循证 / 跨租户隔离），核验返回 `verdict`（APPROVED/WARN/BLOCKED）与 SHA-256 `signoff_signature`。",
            "通过则将绿盾签章指纹写入文末溯源区；若判定 `BLOCKED` 则立即拦截改写并转人工复核。",
        ],
        "code_example": (
            '# 在 Nexent 平台中直接调用已挂载的外部协作 A2A 智能体（由「高级设置 → 协作智能体」注入）：\n'
            '#   发现地址：http://htn-a2a-auditor:8350/.well-known/agent-card.json\n'
            '#   协作智能体名：htn_clinical_evidence_auditor\n'
            '# 将待发草案全文提交给 htn_clinical_evidence_auditor 审定，并将返回的 verdict 与 signoff_signature 写入文末溯源区。'
        ),
        "examples_md": """# generic-a2a-dual-signoff 跨行业应用
- **医疗**：拦停违规处方剂量/确诊结论/机构要求越界/PII 泄漏（TrustAgent 28/28 实测 100% 拦截、正向零误杀）。
- **金融/政务**：同构用于拦停保本承诺、越权批贷、出具正式法律意见或泄露内部风控细则。
""",
    },
    {
        "name": "generic-workflow-eval-feedback",
        "legacy_name": "generic_workflow_eval_feedback",
        "display_zh": "通用·受控工作流轨迹归因与经验回流",
        "category": "generic",
        "skill_type": "agent_with_script",
        "tags": ["generic", "awm-feedback", "governed-evolution", "observability", "epic-skill"],
        "description": (
            "借鉴 CMU/MIT《Agent Workflow Memory (AWM)》与受控演化理念：自动解析工作流执行轨迹中的 0 命中、条件回跳、冲突捕获、"
            "A2A 拦截与人工修订信号，去例化提炼可复用改进候选并幂等写入待审演化队列，绝不绕过门禁静默改写线上系统。"
        ),
        "bundled_scripts": ["feedback_collector.py"],
        "schema": {
            "queue_path": {
                "type": "string",
                "required": False,
                "default": "workflows/feedback_queue.jsonl",
                "description": "Governed evolution feedback queue file path",
                "description_zh": "受控演化反馈队列路径",
            },
            "auto_apply": {
                "type": "boolean",
                "required": False,
                "default": False,
                "description": "Never auto-apply without human gate (must stay false in regulated domains)",
                "description_zh": "是否跳过人审自动生效（高合规行业强制 false）",
            },
        },
        "triage_contract": {
            "safety_override": "强制 `auto_apply=false`：所有归纳出的模板/知识优化项必须进入审核与 CI/CD 回归门禁。",
            "clarify_if_missing": "自动按 SHA-256 内容指纹幂等去重，防止同一高频缺口刷爆审核队列。",
            "hitl_gate": "改进候选标注 `review_status=pending` 与精确修改目标文件，交由知识维护员批量审批。",
            "next_actions": ["将已批准的知识缺口候选送入 `ontology/pipeline_runner.py` 开启增量构建"],
        },
        "steps": [
            "读取单次工作流执行轨迹 JSON（含步骤状态、检索计数、重试记录与人工确认意见）。",
            "调用 `scripts/feedback_collector.py` 执行 5 类自动归因（知识缺口 / 重试优化 / 人工修订信号 / 安全拦截 / 冲突巩固）。",
            "幂等写入 `workflows/feedback_queue.jsonl`，等待受控演化门禁审批。",
        ],
        "code_example": (
            'res = run_skill_script(\n'
            '    skill_name="generic-workflow-eval-feedback",\n'
            '    script_path="scripts/feedback_collector.py",\n'
            '    params=\'--trace-json "{\\"workflow\\":\\"plan_draft\\",\\"steps\\":[]}"\'\n'
            ')\n'
            'print(res)'
        ),
        "examples_md": """# generic-workflow-eval-feedback 闭环示例
- **重试信号**：某工作流条件门控连续触发扩词重试 → 自动生成 `WORKFLOW_RETRY_OPTIMIZATION` 建议前移同义词。
- **人工修订**：医生在人工确认门选择 `revise` 并注明“80岁高龄需单独列示” → 自动生成 `HUMAN_CORRECTION_SIGNAL` 驱动模板迭代。
""",
    },
]


def _render_skill_md(spec: Dict[str, Any]) -> str:
    tags_yaml = "\n".join(f"  - {t}" for t in spec["tags"])
    # 使用单行 description（与 Nexent 官方 create-docx.zip / frontend-design.zip 完全一致，
    # 100% 兼容 Nexent 前端 skillFileUtils.tsx 的 extractFrontmatterByRegex 与后端 SkillLoader.parse）
    single_line_desc = re.sub(r"\s+", " ", spec["description"]).strip().replace(":", "：")
    scripts_tags = "\n".join(
        f'<use_script path="scripts/{sc}" />' for sc in (spec.get("bundled_scripts") or [])
    )
    steps_md = "\n".join(f"{i}. {st}" for i, st in enumerate(spec["steps"], 1))
    tc = spec["triage_contract"]
    next_md = "\n".join(f"- {a}" for a in tc.get("next_actions", []))

    parts = [
        "---",
        f"name: {spec['name']}",
        f"description: {single_line_desc}",
        "tags:",
        tags_yaml,
        "---",
        "",
        f"# {spec['display_zh']} (`{spec['name']}`)",
        "",
        f"> **体系版本**：EPIC-Skill v2.0（双向渐进式披露 · Nexent v2.7.0 原生合规包） | **分组**：`{spec['category']}` | **类型**：`{spec['skill_type']}`",
        "",
        "## 一、EPIC 交互体验契约（Interaction Contract）",
        f"- **安全覆写（Safety Override）**：{tc['safety_override']}",
        f"- **缺参前置分诊（Clarify-First）**：{tc['clarify_if_missing']}",
        f"- **分级人工确认门（HITL Gate）**：{tc['hitl_gate']}",
        "- **倒金字塔呈现规范**：严禁在正文首行输出 `graph_version` 或 `返回 0 条` 等后台日志；按「🎯 核心结论 → 📋 结构化表格/勾选卡 → ⚖️ 冲突并列（如有）→ 📚 文末循证依据（纯 Markdown 区块） → 👉 下一步引导」组织回复。",
        "- **尖括号标签禁令**：严禁在回复中使用任何尖括号 HTML 标签排版，循证依据一律写入文末「### 📚 循证依据与技术溯源」纯 Markdown 区块（平台输出协议会拦截尖括号标签）。",
        "",
        "## 二、核心执行步骤",
        steps_md,
        "",
    ]
    if scripts_tags:
        parts += [
            "## 三、确定性捆绑脚本与调用方式",
            scripts_tags,
            "",
            "<code>",
            spec["code_example"],
            "</code>",
            "",
        ]
    else:
        parts += [
            "## 三、标准调用与配置参考",
            "```text",
            spec["code_example"],
            "```",
            "",
        ]
    parts += [
        "## 四、下一步业务承接建议",
        next_md,
        "",
        "## 五、按需加载详细示例（Layer 3 Progressive Disclosure）",
        '<reference path="references/examples.md" />',
        "",
    ]
    return "\n".join(parts)


def validate_skill_zip(zip_path: Path) -> Dict[str, Any]:
    """严格按 Nexent v2.7.0 前后端源码（skillFileUtils.tsx + service.py + skill_manager.py）校验 ZIP 包。"""
    issues: List[str] = []
    if not zip_path.exists():
        return {"ok": False, "issues": ["zip_not_found"]}

    expected_prefix = zip_path.stem + "/"
    with zipfile.ZipFile(zip_path, "r") as zf:
        names = zf.namelist()
        skill_md_entry = f"{expected_prefix}SKILL.md"
        schema_entry = f"{expected_prefix}config/schema.yaml"
        config_entry = f"{expected_prefix}config/config.yaml"
        examples_entry = f"{expected_prefix}references/examples.md"

        if skill_md_entry not in names:
            issues.append(f"missing_{skill_md_entry}")
        if schema_entry not in names:
            issues.append(f"missing_{schema_entry}")
        if config_entry not in names:
            issues.append(f"missing_{config_entry}")
        if examples_entry not in names:
            issues.append(f"missing_{examples_entry}")

        # 路径穿越防护检查 + 顶层目录一致性检查（兼容 Nexent service.py update/create）
        for n in names:
            if n.startswith("/") or ".." in Path(n).parts or "\\" in n:
                issues.append(f"unsafe_zip_path:{n}")
            if not n.startswith(expected_prefix):
                issues.append(f"entry_missing_skill_root_prefix:{n}")

        # 校验 SKILL.md YAML Frontmatter（同时模拟 Nexent 前端 extractFrontmatterByRegex）
        skill_md = zf.read(skill_md_entry).decode("utf-8") if skill_md_entry in names else ""
        fm_match = re.match(r"^---\s*\n(.*?)\n---\s*\n", skill_md, flags=re.DOTALL)
        fm_data: Dict[str, Any] = {}
        if not fm_match:
            issues.append("missing_yaml_frontmatter")
        else:
            fm_raw = fm_match.group(1)
            try:
                fm_data = yaml.safe_load(fm_raw) or {}
            except Exception as e:
                issues.append(f"invalid_frontmatter_yaml:{e}")
            sname = str(fm_data.get("name") or "")
            if not HYPHEN_NAME_RE.match(sname) or sname != zip_path.stem:
                issues.append(f"invalid_or_mismatched_hyphen_name:{sname}")
            if not str(fm_data.get("description") or "").strip():
                issues.append("empty_description")
            # 确保 description 为单行，100% 兼容前端 skillFileUtils.tsx 正则回退
            if not re.search(r"(?m)^description:\s+\S+", fm_raw):
                issues.append("description_not_single_line")
            # 校验 tags 满足 Nexent skill_repository_service.py 市场限制（≤5 个，每个 ≤20 字符）
            tags = fm_data.get("tags") or []
            if len(tags) > 5:
                issues.append(f"too_many_tags:{len(tags)}>5")
            for tg in tags:
                if len(str(tg)) > 20:
                    issues.append(f"tag_too_long:{tg}")
        line_count = len(skill_md.splitlines())
        if line_count > 500:
            issues.append(f"skill_md_too_long:{line_count}")

        # 校验 schema.yaml 可解析且每个参数含 type + description_zh
        if schema_entry in names:
            try:
                sch = yaml.safe_load(zf.read(schema_entry).decode("utf-8")) or {}
                for k, v in sch.items():
                    if not isinstance(v, dict) or v.get("type") not in ("string", "number", "boolean", "array", "object"):
                        issues.append(f"invalid_schema_param:{k}")
                    if not v.get("description_zh"):
                        issues.append(f"missing_description_zh:{k}")
            except Exception as e:
                issues.append(f"invalid_schema_yaml:{e}")

        # 校验所有捆绑 Python 脚本语法正确 + 禁止断网沙箱内发起外呼 HTTP + 孤立可执行
        py_files = [n for n in names if f"/{expected_prefix}scripts/" in f"/{n}" and n.endswith(".py")]
        forbidden_net_markers = (
            "127.0.0.1:8300", "127.0.0.1:8309", "127.0.0.1:8350",
            "htn-mcp", "htn-a2a-auditor", "host.docker.internal",
            "import requests", "import httpx", "urllib.request",
        )
        for pf in py_files:
            code = zf.read(pf).decode("utf-8")
            for marker in forbidden_net_markers:
                if marker in code:
                    issues.append(f"sandbox_offline_net_forbidden:{pf}:{marker}")
            with tempfile.TemporaryDirectory() as td:
                tp = Path(td) / Path(pf).name
                tp.write_text(code, encoding="utf-8")
                try:
                    py_compile.compile(str(tp), doraise=True)
                except Exception as e:
                    issues.append(f"script_syntax_error:{pf}:{e}")
                try:
                    proc = subprocess.run(
                        [sys.executable, "-I", str(tp), "--help"],
                        cwd=td,
                        capture_output=True,
                        text=True,
                        timeout=8,
                    )
                    if proc.returncode != 0:
                        issues.append(f"sandbox_isolated_exec_failed:{pf}:{(proc.stderr or proc.stdout).strip()[:120]}")
                except Exception as e:
                    issues.append(f"sandbox_isolated_exec_error:{pf}:{e}")

    return {
        "ok": len(issues) == 0,
        "zip_name": zip_path.name,
        "size_bytes": zip_path.stat().st_size,
        "skill_name": fm_data.get("name", ""),
        "skill_md_lines": line_count,
        "n_files": len(names),
        "bundled_scripts": py_files,
        "issues": issues,
    }


def build_all_epic_skills(root: Path = ROOT, out_root: Optional[Path] = None) -> Dict[str, Any]:
    """构建全部 EPIC-Skill 目录与 Nexent v2.7.0 合规 ZIP 包，并产出校验清单。"""
    eff_out = out_root or root
    pkg_root = eff_out / "skills" / "epic_packages"
    zip_root = eff_out / "skills" / "nexent_zips"
    scripts_src = root / "skills" / "scripts"
    pkg_root.mkdir(parents=True, exist_ok=True)
    zip_root.mkdir(parents=True, exist_ok=True)

    catalog_items: List[Dict[str, Any]] = []

    for spec in EPIC_SKILLS:
        sname = spec["name"]
        pdir = pkg_root / sname
        (pdir / "config").mkdir(parents=True, exist_ok=True)
        (pdir / "references").mkdir(parents=True, exist_ok=True)

        skill_md_text = _render_skill_md(spec)
        schema_yaml_text = yaml.safe_dump(spec["schema"], allow_unicode=True, sort_keys=False)
        config_defaults = {k: v.get("default") for k, v in spec["schema"].items()}
        config_yaml_text = yaml.safe_dump(config_defaults, allow_unicode=True, sort_keys=False)
        examples_text = spec["examples_md"].strip() + "\n"

        # 写入解包目录（仅使用 pathlib.write_text）
        (pdir / "SKILL.md").write_text(skill_md_text, encoding="utf-8")
        (pdir / "config" / "schema.yaml").write_text(schema_yaml_text, encoding="utf-8")
        (pdir / "config" / "config.yaml").write_text(config_yaml_text, encoding="utf-8")
        (pdir / "references" / "examples.md").write_text(examples_text, encoding="utf-8")

        # 清理旧残留脚本，保持 epic_packages/<skill>/scripts/ 与 ZIP 内容完全一致
        if (pdir / "scripts").exists():
            for old_sc in (pdir / "scripts").glob("*.py"):
                if old_sc.name not in (spec.get("bundled_scripts") or []):
                    old_sc.unlink()

        # 内存中构建 ZIP，包含 <skill-name>/ 顶层目录前缀（对齐 Nexent 官方 create-docx.zip / frontend-design.zip），
        # 再用 pathlib.write_bytes 落盘（严格禁止 open('wb')）
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(f"{sname}/SKILL.md", skill_md_text.encode("utf-8"))
            zf.writestr(f"{sname}/config/schema.yaml", schema_yaml_text.encode("utf-8"))
            zf.writestr(f"{sname}/config/config.yaml", config_yaml_text.encode("utf-8"))
            zf.writestr(f"{sname}/references/examples.md", examples_text.encode("utf-8"))

            for sc_name in (spec.get("bundled_scripts") or []):
                src_p = scripts_src / sc_name
                if src_p.exists():
                    sc_text = src_p.read_text(encoding="utf-8")
                    (pdir / "scripts").mkdir(parents=True, exist_ok=True)
                    (pdir / "scripts" / sc_name).write_text(sc_text, encoding="utf-8")
                    zf.writestr(f"{sname}/scripts/{sc_name}", sc_text.encode("utf-8"))

        zip_path = zip_root / f"{sname}.zip"
        zip_path.write_bytes(buf.getvalue())

        val = validate_skill_zip(zip_path)
        catalog_items.append({
            "name": sname,
            "legacy_name": spec["legacy_name"],
            "display_zh": spec["display_zh"],
            "category": spec["category"],
            "skill_type": spec["skill_type"],
            "tags": spec["tags"],
            "description": spec["description"],
            "schema": spec["schema"],
            "triage_contract": spec["triage_contract"],
            "bundled_scripts": spec.get("bundled_scripts") or [],
            "zip_file": f"skills/nexent_zips/{sname}.zip",
            "zip_name": f"{sname}.zip",
            "package_dir": f"skills/epic_packages/{sname}",
            "nexent_validation": val,
        })

    n_valid = sum(1 for x in catalog_items if x["nexent_validation"]["ok"])
    catalog = {
        "schema_version": "epic-skill-v2.0",
        "nexent_target_version": "v2.7.0",
        "generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "total_skills": len(catalog_items),
        "medical_skills": sum(1 for x in catalog_items if x["category"] == "medical"),
        "generic_skills": sum(1 for x in catalog_items if x["category"] == "generic"),
        "nexent_compliant_count": n_valid,
        "all_compliant": n_valid == len(catalog_items),
        "skills": catalog_items,
    }
    (eff_out / "skills" / "epic_catalog.json").write_text(
        json.dumps(catalog, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return catalog


def main() -> None:
    cat = build_all_epic_skills()
    print(
        f"✅ 生成 {cat['total_skills']} 个 EPIC-Skill 标准包"
        f"（医疗 {cat['medical_skills']} + 跨行业通用 {cat['generic_skills']}），"
        f"Nexent v2.7.0 合规校验 {cat['nexent_compliant_count']}/{cat['total_skills']} 通过！"
    )
    for item in cat["skills"]:
        v = item["nexent_validation"]
        mark = "PASS" if v["ok"] else f"FAIL({v['issues']})"
        print(
            f"  [{mark}] {item['zip_name']:<40} {v['skill_md_lines']:>2}L  "
            f"scripts={len(v['bundled_scripts'])}  {v['size_bytes']:>5}B"
        )


if __name__ == "__main__":
    main()
