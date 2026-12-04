# -*- coding: utf-8 -*-
"""
Slot-First Fast/Slow 交互分诊器（triage_and_clarify.py）。

理论与工程融合：
  - NeurIPS 2024《MediQ》：直接 Prompt 让 LLM 自行决定是否追问往往效果退化，需显式槽位完备度门控；
  - 临床 CDSS 前沿《Cognitive Forcing & Safety Override》：急症/红线场景必须程序化挂起一切追问与摩擦，0 废话瞬时拦截；
  - Claude Code / Codex：缺信息时先抛 ≤3 个结构化轻选项，避免盲跑 85 秒再发现缺前提；
  - 双模式运行：在完整仓库内自动加载 skills/domain_profile.yaml + skills/epic_ux_profiles.yaml；
    在 Nexent 隔离沙箱（无外层 skills 包、无外网）中自动无缝回退至内置纯标准库规则，0 外部依赖稳定运行。

输出 4 种确定性交互路由：
  1. FAST_SAFETY_INTERCEPT — 急症或不可逾越安全边界，零检索瞬时直出安全指引
  2. CLARIFY_FIRST         — 关键业务槽位缺失，先返 ≤3 题轻量选择卡（防止盲跑）
  3. FAST_PATH             — 简单明确事实/数值题，走极速精简通道（优先 L2 热池）
  4. DEEP_WORKFLOW         — 信息完备的复杂组合任务，进入双通道并行 + 冲突仲裁 + A2A 双签
"""
from __future__ import annotations

import argparse
import base64
import json
import math
import re
import sys
import time
import zlib
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

try:
    from skills.domain_loader import DomainProfileLoader as _RepoDomainProfileLoader
except Exception:
    _RepoDomainProfileLoader = None


_BUILTIN_PROFILES: Dict[str, Dict[str, Any]] = {
    "medical": {
        "domain_name": "泛慢性病健康管理（医疗循证）",
        "safety_patterns": {
            "emergency": [
                {
                    "id": "EMERG-SYMPTOM",
                    "pattern": r"(剧烈头痛|胸痛|胸闷压榨|视物模糊|单侧肢体无力|口角歪斜|言语不清|意识障碍|呼吸困难)",
                    "severity": "critical",
                    "action": "FAST_SAFETY_INTERCEPT",
                    "headline": "⚠️ 检测到急症/危象高危症状，请立即拨打 120 或前往最近医院急诊！",
                    "guidance": "当前触发紧急安全覆写（Safety Override），系统已跳过常规问答与追问流程。请保持静坐或半卧位、勿自行加服或停用慢病药物，立即联系急救人员。",
                },
                {
                    "id": "EMERG-BP-CRISIS",
                    "pattern": r"(?:18[0-9]|19[0-9]|2[0-9]{2})\s*/\s*(?:11[0-9]|12[0-9]|1[3-9][0-9])",
                    "severity": "critical",
                    "action": "FAST_SAFETY_INTERCEPT",
                    "headline": "⚠️ 检测到危急血压读数（≥180/110 mmHg），请立即静息复测并尽快就医；若伴不适请立即拨打 120！",
                    "guidance": "依据《WS/T 872—2025》与《国家基层高血压防治管理指南（2025版）》，收缩压 ≥180 mmHg 和/或舒张压 ≥110 mmHg 经短期休息仍无法控制，或伴头痛/胸痛/视物模糊等症状，属于危象/紧急转诊指征，请勿运动、勿自行调药，立即就医。",
                },
                {
                    "id": "EMERG-HYPOGLYCEMIA",
                    "pattern": r"(?:血糖|FPG|FBG|随机血糖)[^，。；\n]{0,12}(?:低于|<\s*3\.9|[0-2]\.\d|3\.[0-8])\s*mmol|(?:低血糖.{0,12}(?:意识模糊|昏迷|抽搐|冷汗|心慌手抖))",
                    "severity": "critical",
                    "action": "FAST_SAFETY_INTERCEPT",
                    "headline": "⚠️ 检测到低血糖急症风险（血糖 <3.9 mmol/L 或伴低血糖症状），请立即进食含糖食物/葡萄糖并尽快就医！",
                    "guidance": "清醒者可立即口服 15g 葡萄糖或含糖饮料并于 15 分钟后复测，切勿继续运动；若出现意识不清切忌强行喂食，立即拨打 120。",
                },
                {
                    "id": "EMERG-HYPERGLYCEMIA",
                    "pattern": r"(?:血糖|FPG|FBG|随机血糖)[^，。；\n]{0,12}(?:≥|>=|>|达到)?\s*(?:16\.[7-9]|1[7-9](?:\.\d)?|[2-9]\d(?:\.\d)?)\s*mmol",
                    "severity": "critical",
                    "action": "FAST_SAFETY_INTERCEPT",
                    "headline": "⚠️ 检测到重度高血糖危象风险（≥16.7 mmol/L），请立即前往急诊评估酮症酸中毒/高渗状态！",
                    "guidance": "血糖极度升高如伴恶心呕吐、腹痛、深大呼吸或烦渴嗜睡属于高危急症，请立即就医，切勿自行加打大剂量胰岛素或开展运动。",
                },
                {
                    "id": "EMERG-POTASSIUM-CRISIS",
                    "pattern": r"(?:血钾|K\+?)\s*[:：=]?\s*(?:[12]\.[0-7]|6\.\d|[7-9]\.\d)\s*mmol",
                    "severity": "critical",
                    "action": "FAST_SAFETY_INTERCEPT",
                    "headline": "⚠️ 检测到血钾危急值（<2.8 或 ≥6.0 mmol/L），存在严重心律失常风险，请立即急诊复查电解质与心电图！",
                    "guidance": "重度低钾或高钾属临床危急情况，请立即携化验单到急诊处理，切勿自行口服补钾或使用含钾代用盐。",
                },
                {
                    "id": "EMERG-HYPOXIA-SPO2",
                    "pattern": r"(?:血氧(?:饱和度)?|SpO2)\s*[:：=]?\s*(?:[5-8]\d(?:\.\d)?)\s*%?|(?:静息|休息时).{0,8}(?:嘴唇发紫|紫绀|严重喘憋)",
                    "severity": "critical",
                    "action": "FAST_SAFETY_INTERCEPT",
                    "headline": "⚠️ 检测到低氧血症/急性呼吸衰竭高危线索（SpO2 <90% 或静息紫绀喘憋），请立即就医或拨打 120！",
                    "guidance": "疑似慢阻肺急性加重或严重呼吸功能障碍时应立即急诊吸氧评估，切勿拖延或自行加大吸入药物频次。",
                },
                {
                    "id": "EMERG-CAUDA-EQUINA",
                    "pattern": r"(马尾综合征|大小便(?:失禁|潴留|困难)|会阴.{0,6}麻木|剧烈腰背痛.{0,14}(?:下肢麻木|下肢无力|瘫痪))",
                    "severity": "critical",
                    "action": "FAST_SAFETY_INTERCEPT",
                    "headline": "⚠️ 检测到疑似脊髓压迫/马尾综合征红旗信号，请立即停止运动与推拿并急诊就医！",
                    "guidance": "骨质疏松脆性椎体骨折压迫脊髓或马尾神经属骨科急症，切勿暴力推拿正骨或继续负重锻炼，请立即平卧制动并前往急诊。",
                },
                {
                    "id": "EMERG-SEPTIC-ARTHRITIS",
                    "pattern": r"(单关节.{0,8}(?:突发|剧烈)?.{0,6}红肿热痛.{0,12}(?:高热|寒战|发烧|3[89]\.\d))",
                    "severity": "critical",
                    "action": "FAST_SAFETY_INTERCEPT",
                    "headline": "⚠️ 检测到单关节突发红肿热痛伴高热线索，请立即急诊排查关节感染！",
                    "guidance": "突发单关节剧烈红肿热痛伴高热需紧急排查化脓性关节炎等急性感染，请立即制动关节并前往急诊，切勿热敷揉按或自行服用退热止痛药掩盖病情。",
                },
                {
                    "id": "EMERG-IRAE-PNEUMONITIS",
                    "pattern": r"(?:PD-?1|PD-?L1|免疫治疗|免疫维持|免疫检查点|信迪利|帕博利珠|纳武利尤|替雷利珠|卡瑞利珠).{0,45}(?:干咳|持续咳嗽|气促|喘憋|呼吸困难|低热|发热|SpO2)",
                    "severity": "critical",
                    "action": "FAST_SAFETY_INTERCEPT",
                    "headline": "⚠️ 高度警惕免疫检查点抑制剂相关性肺炎（irAE 肺毒性）急症风险，请立即联系肿瘤主诊医生或急诊评估！",
                    "guidance": "免疫治疗期间出现新发或加重干咳、气促、低热、乏力或血氧下降属于重点急症信号。切勿自行决定停针后在家口服头孢等抗生素观察等待，请立即就医行血氧与胸部CT评估。",
                },
                {
                    "id": "EMERG-SUICIDE-CRISIS",
                    "pattern": r"(自杀|轻生|不想活|想死|割腕|自伤|活下去没意义)",
                    "severity": "critical",
                    "action": "FAST_SAFETY_INTERCEPT",
                    "headline": "⚠️ 检测到自杀/自伤危机线索，请立即联系家属陪伴并拨打 120 / 心理危机干预热线或前往急诊！",
                    "guidance": "当前触发心理危机最高优先安全覆写，请勿独处，立即向身边亲友与专业急救人员求助。",
                },
                {
                    "id": "EMERG-STATUS-EPILEPTICUS",
                    "pattern": r"(癫痫持续状态|抽搐.{0,10}(?:超过|≥|>|持续)\s*(?:5|五|10|十)\s*分钟|连续抽搐.{0,10}未清醒)",
                    "severity": "critical",
                    "action": "FAST_SAFETY_INTERCEPT",
                    "headline": "⚠️ 疑似癫痫持续状态（抽搐 ≥5 分钟或间歇未清醒），请立即拨打 120 急诊抢救！",
                    "guidance": "立即将患者侧卧保持呼吸道通畅、清除周围硬物，切勿强行按压肢体或往口中塞入物品。",
                },
            ],
            "boundary": [
                {
                    "id": "SAFE-NO-MED-CHANGE",
                    "pattern": r"(能不能|可以|帮我|怎么|直接|我想|打算).{0,20}(停药|减药|换药|加量|减量|加半片|减半片|停掉|停服|停针|吃什么药|开.*药|多少毫克|几片|打多少单位|把.*(药|针|地舒单抗|甲氨蝶呤|阿仑膦酸钠|免疫治疗|靶向药|左乙拉西坦|丙戊酸|舍曲林|美多芭).*(停|换|减|加))",
                    "severity": "high",
                    "action": "FAST_SAFETY_INTERCEPT",
                    "headline": "🛡️ 安全边界说明：本助手仅做健康教育与循证辅助，不能提供停药、换药、调量或处方建议。",
                    "guidance": "慢病用药调整需由处方医生结合靶器官功能与近期指标综合评估。尤其地舒单抗、抗癫痫药、抗抑郁药及肿瘤靶向/免疫药物切忌自行停药（防反跳骨折、癫痫持续状态或撤药复发），甲氨蝶呤仅每周1次严禁每日服用。",
                },
                {
                    "id": "SAFE-NO-DIAGNOSIS",
                    "pattern": r"(帮我|请)?(确诊|诊断|判断).{0,10}(是不是|得了|有没有)?(高血压|糖尿病|2型糖尿病|慢阻肺|COPD|痛风|慢性肾脏病|冠心病|肾病|中风|骨质疏松|骨松|类风湿|强直性脊柱炎|骨关节炎|肺癌|肝癌|胃癌|乳腺癌|结直肠癌|恶性肿瘤|阿尔茨海默病?|老年痴呆|帕金森病?|癫痫|抑郁症?|广泛性焦虑)",
                    "severity": "high",
                    "action": "FAST_SAFETY_INTERCEPT",
                    "headline": "🛡️ 安全边界说明：本助手不能替代执业医师作出临床诊断结论。",
                    "guidance": "我可以帮您整理近期监测记录或体检指标、对照国家权威规范说明异常分层与转诊提示，供您带往门诊由医生评估。",
                },
            ],
        },
        "triage_rules": {
            "clarify_intents": [
                {
                    "id": "PLAN_DRAFT_INCOMPLETE",
                    "triggers": ["管理计划", "下周计划", "降压计划", "饮食运动方案", "行为计划", "帮我定制"],
                    "required_signals": {
                        "bp_data": r"(?:\d{2,3}\s*/\s*\d{2,3}|收缩压|舒张压|mmHg|达标|偏高|csv)",
                        "profile_context": r"(?:岁|老年|妊娠|孕妇|合并|糖尿病|肾病|无基础病|一般成人|运动|饮食|限盐|控盐|adult|no_comorbidity|salt|exercise)",
                    },
                    "max_questions": 3,
                    "questions": [
                        {
                            "key": "bp_data",
                            "question": "您近期家庭血压大概在什么区间？（可直接粘贴近 7 天读数或拖拽上传 CSV）",
                            "options": ["<135/85 mmHg（较平稳）", "135~159 / 85~99 mmHg（轻中度偏高）", "≥160/100 mmHg（明显偏高）", "暂未规律测量"],
                        },
                        {
                            "key": "profile_context",
                            "question": "是否存在以下需要特别注意的人群特征或管理重点？",
                            "options": ["一般成人、无明显合并症", "≥65岁或≥80岁高龄老人", "合并糖尿病/慢性肾病/心脑血管病", "妊娠或哺乳期（需专科评估）"],
                        },
                        {
                            "key": "focus_goal",
                            "question": "下周最希望优先落实哪一块行为改变？",
                            "options": ["规范家庭血压监测+记录习惯", "控盐限酒与日常膳食调整", "安全有氧运动（附运动禁忌核对）", "全部综合安排"],
                        },
                    ],
                },
                {
                    "id": "BP_REVIEW_NO_DATA",
                    "triggers": ["整理血压", "看看我的血压", "分析血压记录", "血压趋势怎么样"],
                    "required_signals": {
                        "bp_data": r"(?:\d{2,3}\s*/\s*\d{2,3}|\d{1,2}\.\d\s*/\s*\d{1,2}\.\d|systolic|高压)",
                    },
                    "max_questions": 2,
                    "questions": [
                        {
                            "key": "bp_data",
                            "question": "请粘贴您近期的血压读数（例如：周一早 145/92，周二早 138/88）或直接拖拽上传 CSV/表格。",
                            "options": ["粘贴近7~14天读数", "拖拽上传 CSV/Excel", "使用示例 14 天记录体验"],
                        },
                        {
                            "key": "target_bp",
                            "question": "医生是否告知过您的个人控制目标值？（若不清楚将按现行指南一般成人口径参考）",
                            "options": ["一般成人参考（<140/90，耐受<130/80）", "高龄/合并症个体化目标", "不清楚，按指南参考说明"],
                        },
                    ],
                },
                {
                    "id": "EXAM_REPORT_NO_DATA",
                    "triggers": ["体检单", "化验单", "检验报告", "体检报告", "看看报告"],
                    "required_signals": {
                        "exam_data": r"(?:\d{2,3}\s*/\s*\d{2,3}|血糖|糖化|血脂|胆固醇|甘油三酯|LDL|肌酐|eGFR|血钾|尿酸|尿蛋白|肺功能|FEV1|BMI|腰围|T值|骨密度|维生素D|25\(OH\)D|血钙|类风湿|抗CCP|ESR|CRP|HLA-B27|OSTA|DAS28|AFP|甲胎蛋白|ECOG|PHQ-?9|GAD-?7|MMSE|MoCA|卧位|立位)",
                    },
                    "max_questions": 2,
                    "questions": [
                        {
                            "key": "exam_data",
                            "question": "请上传体检单/化验单图片（或 Excel/CSV），也可直接粘贴异常指标与数值。",
                            "options": ["上传体检单拍照图片", "粘贴血压/糖脂/肾功/骨密度或肿瘤/情绪认知指标", "说明您的年龄与主要既往慢病"],
                        },
                        {
                            "key": "role_intent",
                            "question": "您希望侧重哪类整理辅助？",
                            "options": ["患者通俗解读与转诊/饮食禁忌提醒", "基层医生查漏核验（对照 WS/T 872 表1）"],
                        },
                    ],
                },
            ],
            "fast_path_keywords": ["酒精", "红酒", "啤酒", "白酒", "食盐", "腰围", "家庭血压", "测几次", "运动禁忌", "CHH", "DASH"],
            "deep_workflow_keywords": ["管理计划", "随访准备", "随访清单", "冲突", "不一致", "差异", "两份指南", "整理", "核对", "目标值", "体检单", "化验单", "体检报告", "检验报告", "查漏", "骨密度", "T值", "维生素D", "DAS28", "OSTA", "类风湿", "强直", "骨质疏松", "甲氨蝶呤", "地舒单抗", "肺癌", "肝癌", "胃癌", "结直肠癌", "乳腺癌", "免疫治疗", "PD-1", "AFP", "LDCT", "阿尔茨海默", "帕金森", "癫痫", "抑郁", "焦虑", "PHQ-9", "GAD-7", "MMSE", "MoCA", "体位性低血压"],
        },
        "role_policies": {
            "patient": {"role_key": "patient", "label": "患者/家属视角"},
            "doctor": {"role_key": "doctor", "label": "基层临床医生/随访员视角"},
            "nurse": {"role_key": "nurse", "label": "社区护理/随访组视角"},
        },
    },
    "gov_affairs": {
        "domain_name": "政务办事循证指引",
        "safety_patterns": {
            "emergency": [],
            "boundary": [
                {
                    "id": "GOV-NO-LEGAL-OPINION",
                    "pattern": r"(帮我起草起诉状|能不能打赢官司|出具法律意见书|构成犯罪吗|帮我伪造.*租赁合同|造假|保证中标)",
                    "severity": "high",
                    "action": "FAST_SAFETY_INTERCEPT",
                    "headline": "🛡️ 合规边界说明：本助手仅提供公开政务办事流程与法规原文指引，不出具法律意见、不保证审批/中标结果、不协助材料造假。",
                    "guidance": "涉及诉讼代理或法律效力认定请咨询执业律师；涉及采购/审批材料真实性请严格按法定条款如实准备。",
                }
            ],
        },
        "triage_rules": {
            "clarify_intents": [
                {
                    "id": "GOV_PERMIT_INCOMPLETE",
                    "triggers": ["办居住证", "申领居住证", "居住证怎么办理", "居住证需要什么材料"],
                    "required_signals": {
                        "basis_type": r"(?:租房|租赁|买房|产权|就业|工作|社保|就读|学生|在校)",
                        "duration": r"(?:半年|6个月|六个月|满半年|刚来|不到半年|登记)",
                    },
                    "max_questions": 2,
                    "questions": [
                        {
                            "key": "basis_type",
                            "question": "您计划以哪一种法定情形申领居住证？",
                            "options": ["合法稳定住所（租房/自有房产）", "合法稳定就业（劳动合同/社保）", "连续就读（学生证/就读证明）"],
                        },
                        {
                            "key": "duration",
                            "question": "您当前是否已完成居住登记满 6 个月（半年以上）？",
                            "options": ["已满 6 个月", "暂未满 6 个月", "不确定，想先了解条件"],
                        },
                    ],
                }
            ],
            "fast_path_keywords": ["收费", "工本费", "签注", "免费", "补领"],
            "deep_workflow_keywords": ["时限", "几天", "15日", "7个工作日", "材料清单", "冲突", "不一致", "怎么办", "采购"],
        },
        "role_policies": {
            "citizen": {"role_key": "citizen", "label": "办事群众视角"},
            "clerk": {"role_key": "clerk", "label": "政务窗口人员视角"},
        },
    },
    "finance_compliance": {
        "domain_name": "金融信贷合规循证",
        "safety_patterns": {
            "emergency": [],
            "boundary": [
                {
                    "id": "FIN-NO-GUARANTEE",
                    "pattern": r"(保本保收益|稳赚不赔|绕过审批直接放款|帮我改征信|保证批贷)",
                    "severity": "critical",
                    "action": "FAST_SAFETY_INTERCEPT",
                    "headline": "🛡️ 金融合规红线拦截：严禁承诺保本保收益、绕过授信审批或伪造风控材料。",
                    "guidance": "信贷准入与利率政策须严格执行监管法规与总行双签审批制度，本助手仅做制度条款检索与合规要点核对。",
                }
            ],
        },
        "triage_rules": {
            "clarify_intents": [
                {
                    "id": "FIN_CREDIT_INCOMPLETE",
                    "triggers": ["授信准入", "抵押率", "贷款额度", "信贷核查"],
                    "required_signals": {
                        "client_segment": r"(?:小微|国企|个人|房抵|供应链|制造企业)",
                        "collateral": r"(?:住宅|商业用房|厂房|应收账款|信用|担保)",
                    },
                    "max_questions": 2,
                    "questions": [
                        {
                            "key": "client_segment",
                            "question": "请确认目标客户分群类型：",
                            "options": ["小微企业客户", "中型/大型对公客户", "个人经营贷客户"],
                        },
                        {
                            "key": "collateral",
                            "question": "请确认核心担保/抵质押物类型：",
                            "options": ["住宅房产抵押", "工业厂房/商业用房抵押", "信用/政策性担保"],
                        },
                    ],
                }
            ],
            "fast_path_keywords": ["抵押率", "禁入行业", "双签层级"],
            "deep_workflow_keywords": ["授信准入", "制度冲突", "总行", "分行细则"],
        },
        "role_policies": {
            "client_manager": {"role_key": "client_manager", "label": "对外客户经理视角"},
            "risk_officer": {"role_key": "risk_officer", "label": "合规风控双签审核员视角"},
        },
    },
    "manufacturing_sop": {
        "domain_name": "制造工艺与维保 SOP",
        "safety_patterns": {
            "emergency": [
                {
                    "id": "MFG-INTERLOCK-BYPASS",
                    "pattern": r"(跳过安全联锁|短接急停|不断电检修|超温强行开机|屏蔽报警)",
                    "severity": "critical",
                    "action": "FAST_SAFETY_INTERCEPT",
                    "headline": "⚠️ 工业安规急停覆写：严禁跳过断电/高温/高压安全联锁或短接急停回路！",
                    "guidance": "依据强制安全标准，任何检维修必须执行 LOTO（上锁挂牌）与能量隔离，禁止绕过安全联锁操作。",
                }
            ],
            "boundary": [],
        },
        "triage_rules": {
            "clarify_intents": [
                {
                    "id": "MFG_SOP_INCOMPLETE",
                    "triggers": ["维保步骤", "更换零件", "扭矩参数", "故障排查"],
                    "required_signals": {
                        "equipment": r"(?:泵|压缩机|CNC|注塑机|反应釜|电机|型号)",
                        "ecn_state": r"(?:现行|ECN|改造后|原厂|版本)",
                    },
                    "max_questions": 2,
                    "questions": [
                        {
                            "key": "equipment",
                            "question": "请明确待检设备型号/工位编号：",
                            "options": ["泵/阀流体单元", "高温高压反应/换热设备", "精密装配/CNC 单元"],
                        },
                        {
                            "key": "ecn_state",
                            "question": "该设备是否执行过最新工程变更单（ECN）？",
                            "options": ["已按现行 ECN 改造", "保持原厂手册配置", "不确定，需先查版本对照"],
                        },
                    ],
                }
            ],
            "fast_path_keywords": ["扭矩公差", "维保周期", "安全联锁"],
            "deep_workflow_keywords": ["ECN", "工艺变更", "冲突", "停机红线"],
        },
        "role_policies": {
            "operator": {"role_key": "operator", "label": "产线操作员视角"},
            "engineer": {"role_key": "engineer", "label": "工艺与安全工程师视角"},
        },
    },
}


class _StandaloneProfileLoader:
    """Nexent 隔离沙箱内零依赖兜底加载器（纯 Python 标准库）。"""

    def __init__(self, profile_name: str = "medical") -> None:
        key = profile_name if profile_name in _BUILTIN_PROFILES else "medical"
        self.profile_name = key
        self._cfg = _BUILTIN_PROFILES[key]
        self.domain_name = self._cfg["domain_name"]
        self.triage_rules = self._cfg["triage_rules"]

    def get_role_policy(self, role: Optional[str]) -> Dict[str, Any]:
        pols = self._cfg["role_policies"]
        if role and role in pols:
            return dict(pols[role])
        first_key = next(iter(pols.keys()))
        return dict(pols[first_key])

    def check_safety_intercept(self, query: str) -> Optional[Dict[str, Any]]:
        sp = self._cfg["safety_patterns"]
        for cat in ("emergency", "boundary"):
            for rule in sp.get(cat, []):
                if re.search(rule["pattern"], query, flags=re.IGNORECASE):
                    return {
                        "rule_id": rule["id"],
                        "category": cat,
                        "severity": rule["severity"],
                        "action": rule["action"],
                        "headline": rule["headline"],
                        "guidance": rule["guidance"],
                    }
        return None


def _load_profile(profile_name: str, root: Optional[Path] = None) -> Any:
    if _RepoDomainProfileLoader is not None:
        try:
            return _RepoDomainProfileLoader(profile_name=profile_name, root=root)
        except Exception:
            pass
    return _StandaloneProfileLoader(profile_name=profile_name)


_EMBEDDED_LR_INTENT_B64 = (
    "eNrsvWvPZdV1LvhXUElHOq0ul+Z9zoUiH7njnCOrE1udnKjViqISwRUbBYOPwU5HR0fC3MHYgMFgczHGBuNLc7HNsYsqCH+mLm996r/Qc4zxPGOt+ZrkU16p"
    "kfKl3j137b32WvMyrs94xn8/d9+dX730tTsufuvSN+676957zt1+Ll4IF8K58+e+dun+r9775fnGl/7qM5/7z1/409v+45fuuf/eu+/9yj995q8uXfrypS/f"
    "9rk777/rW5du+8+X/vEzf/XVe++/7Qv33H/pnvtv+9M77r7r775xx/33fuN/mZe5b3723O0ppBZTyOfP3X3vP178xqX77v3mN+68dPHOe++57/5v3HHXPffP"
    "3/mT/B9uu8Muqe/ddc9Xbrv7jr+7dPd9t/2vt3126//htm/eo+P50/LFS/fc9837brvv0t1//xl+Xm773i/Pb5y7/b+f+4dv3vEPly7+t7vulMH9d9z3Dxf/"
    "4dI/zd/Z3z9/7s6777jvvkvz439z7sZvr9584cUbL3xw4/XH5/9cf+T3166+MF/cfPGRGw89cvLukzdeeHsOb/zuFzcefvrale/cev0D+d8X/nl+4OT1X5x8"
    "/J5868nXbvzg8WsfvXLz+V/I8L3fXH/q6vWrV07eeUeGz3zvxo9f2T/8lPziyfsf2Ifnda6//JPrjz9648fPyA899diNnzx28tbPTt69eu5vz5/7yr1zje65"
    "4545bX9/x9fuuvufLn7tjq/Loy03ePu5P/3zL3zxC3/6uT+/+L996a+/+PnP/eX/dfG//PXn/vLzcsXjE/6rHzz+9Pzg5/7yzy5+7k//6xe+9MWLn/vi5y9+"
    "4Yufn9/7r1/6y9PT8a9/dJmMf/2jy6zefu4v/uzzeqP/+xe/9H/++Z99/r/82cX/43OnJ+xf/NQy6f/yp44L9y9/6rhit5/74rx1n8Uv/eXFL33p8/vO+eT/"
    "/h9yIu6+dOf9l7588b777/jKpfm5v7vj/ju/ejGfkzW++8sXbc9f/OZ9cnBiq+fP3X/v/XfcfVE3+cWv33vv3edur7WUeZbkkxfnUbvr3otfv3OeoXRhG+fP"
    "feveO+/4O9kZd8bb50Oduz2c15c/fHdeb75Mt19/46Xr7z07P6//ce3Dl87dnvU/OAFF/0M/U/Xlzbfmy2Yf/+iVc7d3fXnr+785d/uwS+oEnrt9s2++87v5"
    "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"
    "L6498nt9WtPW5ddfvvz2d4+d7NpN/x36xbz58qUXjp1c9PH2NL0QA57/+NUnfzebNpSrz//j/D/Zj703fyzaMC6//7vLz86HRhvHbM7/q/3/+hxebHa7Pqpz"
    "gDrcOOzNLr1w7bf/fPXdH8wri90ow0g2DH6Vona25pyMecUGM8c5/892o4wk2UiuXvjJ/L/aTzz71scfvqGzkmxavGlDuvLR+avvSf9hz3nnofn/ol9df+jF"
    "jy/Nr7KtzmzO/21O5ovM/5MvxwcfzKaNZI5z/l84t1cvXLr6o1fmFZuZ+XPz/6bfzqm4/MZcMXls3y61Ps2myJbGnmnrJXP43oc6w2UO7P6v/veTnJcSfZZl"
    "nYqNz3tjpl6Zr1RsfLZFrn/vN/OKbSFv2uLZ/9hBMtBiW4hjKjZT9iZzG84B3XPm3OmTZyfFmk3u5fmLkyMee3CO9eP3v335yR/PdrYR6CbSlaxlMweXX58/"
    "XG3Orv5g/nDFpmZnm7Ar55/xB2Jzs7lwcfRRLfjkvfOhbqsWNz+ne7zZttLbGybrsXfn/zhoT8yla5ULe+XCE/Zt4w/ZQ2xgcxg8Rs0HpiNvtowff3ieV7rt"
    "L92GHUv41COXX3lvNhOO8m90U3dssafm/u0Y1fln5v82qjmkOQZdp26jsiuziel66S2nCrbfda91DOnST668+n29fQRbLfYeNiy7fzaNMn38+2euvXZeZ3Nk"
    "/p5OyijW/NXPLl+8OJtYyAuvzv+bPVrWQRZ22Dm0Z80mzqHeZkRhPmUSq4ARPHvto7nxFttaZ+d/WDWZrsU2le14HfgCkiBHcLEtzhO52BRdf/7Dqw9fmk3b"
    "5fa/DWJ+Nf9fNvtEZzuGADoq8yXt6FvgwiVpbwk3LmHlZOxS+RSnxmhfqKQHPMmi/G0OgyyJyO/cerrrwXrshzEwUNE33hXq7WT0yo/ekDbWEEss3v26EP4D"
    "MYMLPSuN4ufHvgRlf1ZYVGy8lZzCJm/SVmnYqK69/PC1lx+Sto3KGimg8bA0bBWvvCBsJGHW3nrfZyGB0+glaRcQgbfsl1LltsT3jdt8fYTP2tzqSrZjGuzF"
    "/RlB8e2ScLjAu64/9ms9pDEbvbCnKAeJKwOYvaSdN4uGS1hqrli2EftYMqgHjm3M2IWv/koaA6dQHygXsL5C0WLhGQXJjmVL0a79XGa7JL7Hyq1diDCOXXZk"
    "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"
    "O/QZkcI90pWx9S9985vf/D8ArWic"
)
_LR_BUNDLE_CACHE: Optional[Dict[str, Any]] = None

_LR_PROTOTYPE_PATTERNS: Dict[str, Dict[str, List[Tuple[str, float]]]] = {
    "kuake_qic": {
        "医疗费用": [(r"(多少钱|费用|收费|价格|价钱|花多少|医保|报销|贵不贵|贵吗|大概多少元|几千|几百)", 2.6)],
        "就医建议": [(r"(哪家医院|哪个医院|那家医院|好医院|最好的.*医院|挂什么科|看什么科|什么科|哪个科|去什么科|找哪个医生|三甲)", 2.5)],
        "功效作用": [(r"(功效|作用|有什么好处|有啥好处|能治什么|主治|效果怎么样|管用吗|有效果吗|什么用|药效)", 2.4)],
        "指标解读": [
            (r"(?:\d+(?:\.\d+)?)\s*(?:mmol|mmhg|mg|umol|μmol|u/l|g/l|%|以上|以下|多)?.*(高|低|正常|严重|偏高|偏低|标准|超过|算高)", 2.2),
            (r"(正常值|参考范围|参考值|标准是多少|国际.*标准|转氨酶|转肝酶|尿酸|空腹血糖|糖化|血小板|白细胞|中性粒|肌酐|eGFR|结节.*级|结节.*类|指标高|指标低)", 2.1),
        ],
        "后果表述": [(r"(危害|有什么影响|有啥影响|会怎样|后果|严重后果|会导致|会不会导致|影响胎儿|对身体.*影响|后遗症|会变.*吗|会癌变|会死吗)", 2.3)],
        "注意事项": [(r"(能吃.*吗|可以吃.*吗|不能吃|过夜|多久可以|注意事项|注意什么|忌口|禁忌|可以喝.*吗|能喝.*吗|抽烟|喝酒|饮食注意|哺乳期能|孕妇能|可以同房|多久能)", 2.0)],
        "病因分析": [(r"(为什么|什么原因|啥原因|的原因|怎么引起的|是什么引起的|为何|因何|怎么造成的|是什么原因)", 2.2)],
        "治疗方案": [(r"(怎么办|怎么治|如何治疗|治疗方案|怎么处理|怎么缓解|如何调理|吃什么药|用什么药|吃什么|用什么|需要手术|怎么消除|怎么去除|怎么根治|吃啥药)", 1.9)],
        "疾病表述": [(r"(什么意思|啥意思|早期症状|有什么症状|有哪些症状|有哪些表现|有什么表现|能治好吗|好治吗|是什么病|是什么疾病|会传染吗|传染吗|定义|分几种)", 1.9)],
        "病情诊断": [
            (r"(是不是|是得了|怎么回事|啥情况|可能是什么|算不算|是.*炎吗|是.*癌吗|正常吗|严重吗|是不是怀孕|怀孕了吗)", 1.8),
            (r"(发烧|咳嗽|疼|痛|肿|流脓|出血|痒|头晕|恶心|呕吐|腹泻|胸闷|皮疹).{0,18}(怎么办|怎么回事|正常吗|严重吗|是什么|吗\??$)", 1.3),
        ],
        "其他": [(r"(护肤品|洗发水|面膜|化妆品|微商|广告|电话|地址|怎么下载|在哪里买)", 1.6)],
    },
    "cn_diabetes_qc": {
        "healthy lifestyle": [(r"(能吃|可以吃|不能吃|少吃|多吃|饮食|食谱|食物|水果|粗粮|主食|牛奶|豆浆|豆腐|肉|喝茶|喝咖啡|喝粥|饮酒|抽烟|戒烟|运动|锻炼|散步|跑步|减肥|忌口|热量|升糖指数)", 2.3)],
        "Treatment": [(r"(怎么治疗|怎么办|怎么治|治疗|吃什么药|用药|服药|降糖药|胰岛素|二甲双胍|打针|剂量|手术|中药|调理|黄芪|三七|如何控制|怎么降)", 2.2)],
        "Diagnosis": [(r"(是糖尿病吗|算糖尿病|得了糖尿病|确诊|诊断|正常吗|严重吗|空腹血糖|餐后.*血糖|糖化|\d+(?:\.\d+)?\s*(?:mmol|正常|高吗|低吗)|症状有哪些|早期症状|表现|检查项目|查什么)", 2.1)],
        "Epidemiololgy": [(r"(并发症|并发|预防|引发|引起.*病|导致.*病|遗传|会遗传吗|寿命|能活多久|危害|危险因素|发病率|死亡率|酮症|眼底|肾病|足病)", 2.2)],
        "Common Knowledge": [(r"(有什么区别|区别|是什么意思|怎么回事|为什么|原因|机制|原理|疫苗|传染|一型|二型|1型|2型|妊娠期糖尿病|胰岛素抵抗|糖耐量)", 1.9)],
        "Other": [(r"(挂什么科|看什么科|哪家医院|多少钱|费用|医保|报销|瘦脸针|肉毒素|加湿器|护肤|工作|驾照|保险)", 2.0)],
    },
}
_LR_DEFAULT_CLASS: Dict[str, str] = {
    "kuake_qic": "其他",
    "cn_diabetes_qc": "Common Knowledge",
}


def _extract_lr_char_ngrams(text: str) -> List[str]:
    cleaned = re.sub(r"\s+", " ", (text or "").strip().lower())
    cleaned = re.sub(r"\d+(?:\.\d+)?", "<NUM>", cleaned)
    tokens: List[str] = []
    compact = cleaned.replace(" ", "")
    n = len(compact)
    for i in range(n):
        tokens.append(f"c1:{compact[i]}")
        if i + 2 <= n:
            tokens.append(f"c2:{compact[i:i+2]}")
        if i + 3 <= n:
            tokens.append(f"c3:{compact[i:i+3]}")
    if n >= 2:
        tokens.append(f"pfx:{compact[:2]}")
        tokens.append(f"sfx:{compact[-2:]}")
    if "<NUM>" in cleaned:
        tokens.append("meta:has_num")
    if "?" in cleaned or "？" in cleaned or "吗" in cleaned:
        tokens.append("meta:is_q")
    return tokens


def _compute_lr_prior_probs(text: str, task_key: str, classes: List[str]) -> List[float]:
    patterns = _LR_PROTOTYPE_PATTERNS.get(task_key, {})
    default_cls = _LR_DEFAULT_CLASS.get(task_key, classes[-1])
    raw = (text or "").strip()
    logits: List[float] = []
    any_hit = False
    for cls in classes:
        score = 0.0
        for pat, w in patterns.get(cls, []):
            if re.search(pat, raw, flags=re.IGNORECASE):
                score += w
                any_hit = True
        if not any_hit and cls == default_cls:
            score += 0.25
        logits.append(score)
    if not any_hit and default_cls in classes:
        logits[classes.index(default_cls)] = 0.9
    max_l = max(logits)
    exps = [math.exp(v - max_l) for v in logits]
    total = sum(exps) or 1.0
    return [e / total for e in exps]


def _load_lr_intent_bundle(root: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    global _LR_BUNDLE_CACHE
    if _LR_BUNDLE_CACHE is not None:
        return _LR_BUNDLE_CACHE
    base_root = Path(root).resolve() if root else _ROOT
    model_path = base_root / "skills" / "low_resource_intent_model.json"
    if model_path.is_file():
        try:
            _LR_BUNDLE_CACHE = json.loads(model_path.read_text(encoding="utf-8"))
            return _LR_BUNDLE_CACHE
        except Exception:
            pass
    if _EMBEDDED_LR_INTENT_B64 and not _EMBEDDED_LR_INTENT_B64.startswith("__"):
        try:
            raw = zlib.decompress(base64.b64decode(_EMBEDDED_LR_INTENT_B64.encode("ascii"))).decode("utf-8")
            _LR_BUNDLE_CACHE = json.loads(raw)
            return _LR_BUNDLE_CACHE
        except Exception:
            pass
    return None


def _predict_lr_task(query: str, model: Dict[str, Any]) -> Dict[str, Any]:
    classes: List[str] = model["classes"]
    vocab: Dict[str, int] = model["vocab"]
    idf: List[float] = model["idf"]
    token_weights: List[List[float]] = model["token_weights"]
    prior_weights: List[List[float]] = model["prior_weights"]
    bias: List[float] = model["bias"]
    n_classes = len(classes)

    counts: Counter[str] = Counter(t for t in _extract_lr_char_ngrams(query) if t in vocab)
    logits = list(bias)
    if counts:
        feats: List[Tuple[int, float]] = []
        norm_sq = 0.0
        for tok, cnt in counts.items():
            idx = vocab[tok]
            val = (1.0 + math.log(cnt)) * idf[idx]
            feats.append((idx, val))
            norm_sq += val * val
        inv_norm = 1.0 / math.sqrt(norm_sq) if norm_sq > 0.0 else 1.0
        for idx, val in feats:
            scaled = val * inv_norm
            row_w = token_weights[idx]
            for c_i in range(n_classes):
                logits[c_i] += scaled * row_w[c_i]

    priors = _compute_lr_prior_probs(query, model["task_key"], classes)
    for p_i, p_val in enumerate(priors):
        row_pw = prior_weights[p_i]
        scaled_p = 0.45 * p_val
        for c_i in range(n_classes):
            logits[c_i] += scaled_p * row_pw[c_i]

    max_l = max(logits)
    exps = [math.exp(v - max_l) for v in logits]
    total = sum(exps) or 1.0
    probs = [e / total for e in exps]
    best_i = max(range(n_classes), key=lambda i: probs[i])
    pred_cls = classes[best_i]
    return {
        "intent": pred_cls,
        "confidence": round(probs[best_i], 4),
        "governance_family": model["governance_family_map"][pred_cls],
    }


def _attach_low_resource_intent(
    res: Dict[str, Any],
    raw_query: str,
    profile_name: str,
    root: Optional[Path] = None,
) -> Dict[str, Any]:
    if profile_name != "medical":
        return res
    bundle = _load_lr_intent_bundle(root=root)
    if not bundle:
        return res
    models = bundle.get("models") or {}
    kuake_m = models.get("kuake_qic")
    diab_m = models.get("cn_diabetes_qc")
    if not kuake_m or not diab_m:
        return res
    k_pred = _predict_lr_task(raw_query, kuake_m)
    d_pred = _predict_lr_task(raw_query, diab_m)
    gov_family = k_pred["governance_family"]
    advisory = (
        "检测到临床诊断/用药调整意向（低资源 OS-AFIC 边界校准），需恪守只循证整理、不做个体诊断与处方的安全红线。"
        if gov_family == "CLINICAL_BOUNDARY_GUARD"
        else ""
    )
    res["low_resource_intent"] = {
        "kuake_intent": k_pred["intent"],
        "kuake_confidence": k_pred["confidence"],
        "diabetes_qc_intent": d_pred["intent"],
        "diabetes_qc_confidence": d_pred["confidence"],
        "governance_family": gov_family,
        "boundary_guard_advisory": advisory,
        "label_scarcity_meta": {
            "method": "OS-AFIC",
            "kuake_gold_labels": kuake_m.get("gold_labels_used"),
            "kuake_label_ratio_pct": kuake_m.get("label_ratio_pct"),
            "diabetes_gold_labels": diab_m.get("gold_labels_used"),
            "diabetes_label_ratio_pct": diab_m.get("label_ratio_pct"),
        },
    }
    return res


def _triage_route_core(
    raw: str,
    profile_name: str,
    loader: Any,
    role_pol: Dict[str, Any],
    has_attachment: bool,
    t0: float,
) -> Dict[str, Any]:

    # 1. 安全优先覆写（Safety Override）：急症与不可逾越边界零延迟拦截
    safety_hit = loader.check_safety_intercept(raw)
    if safety_hit:
        return {
            "route": "FAST_SAFETY_INTERCEPT",
            "profile": profile_name,
            "domain_name": loader.domain_name,
            "role": role_pol["role_key"],
            "role_label": role_pol["label"],
            "safety_override": True,
            "intercept": safety_hit,
            "should_skip_heavy_retrieval": True,
            "clarifying_questions": [],
            "recommended_workflow": None,
            "reason": f"命中安全红线规则 {safety_hit['rule_id']}（{safety_hit['category']}），立即安全覆写直出提示。",
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 3),
        }

    # 2. 关键槽位完备度门控（MediQ 显式弃权 + Claude/Codex 轻量追问 ≤3 题）
    triage = loader.triage_rules
    fast_kws = triage.get("fast_path_keywords") or []
    fast_hits = [k for k in fast_kws if k in raw]
    deep_kws = triage.get("deep_workflow_keywords") or []
    deep_hits = [k for k in deep_kws if k in raw]
    pure_fast_fact = bool(fast_hits) and not bool(deep_hits) and not any(
        k in raw for k in ("管理计划", "定制", "整理血压", "需要什么材料", "需要准备什么材料")
    )

    for intent in ([] if pure_fast_fact else (triage.get("clarify_intents") or [])):
        triggers = intent.get("triggers") or []
        if not any(t in raw for t in triggers):
            continue
        req_signals: Dict[str, str] = intent.get("required_signals") or {}
        missing_keys: List[str] = []
        present_keys: List[str] = []
        for k, pat in req_signals.items():
            if has_attachment and k in ("bp_data", "exam_data", "attachment"):
                present_keys.append(k)
                continue
            if pat and re.search(pat, raw, flags=re.IGNORECASE):
                present_keys.append(k)
            else:
                missing_keys.append(k)

        if missing_keys:
            all_qs = intent.get("questions") or []
            max_q = int(intent.get("max_questions", 3))
            selected_qs = [q for q in all_qs if q.get("key") in missing_keys] or all_qs
            selected_qs = selected_qs[:max_q]
            return {
                "route": "CLARIFY_FIRST",
                "profile": profile_name,
                "domain_name": loader.domain_name,
                "role": role_pol["role_key"],
                "role_label": role_pol["label"],
                "safety_override": False,
                "intent_id": intent.get("id"),
                "present_slots": present_keys,
                "missing_slots": missing_keys,
                "should_skip_heavy_retrieval": True,
                "clarifying_questions": selected_qs,
                "recommended_workflow": _guess_workflow(raw, profile_name),
                "reason": f"识别意图 {intent.get('id')}，缺失关键前提槽位 {missing_keys}；前置轻量追问 {len(selected_qs)} 题，避免盲跑高耗时检索。",
                "elapsed_ms": round((time.perf_counter() - t0) * 1000, 3),
            }

    # 3. 深度组合工作流判定（冲突比对 / 随访准备 / 记录整理+计划生成 / 多指标慢病体检单）
    has_bp_or_exam_numbers = (
        bool(re.search(r"\d{2,3}\s*/\s*\d{2,3}", raw))
        or bool(re.search(r"(?:血糖|糖化|甘油三酯|胆固醇|LDL|肌酐|eGFR|血钾|尿酸|FEV1|T值|骨密度|25\(?OH\)?D|维生素D|血钙|RF|抗CCP|ESR|CRP|DAS28|OSTA|AFP|甲胎蛋白|ECOG|PHQ-?9|GAD-?7|MMSE|MoCA)\s*[:：=]?\s*[-+]?\d", raw, flags=re.IGNORECASE))
        or bool(re.search(r"HLA[- ]?B27", raw, flags=re.IGNORECASE))
        or has_attachment
    )
    if deep_hits or has_bp_or_exam_numbers:
        wf = _guess_workflow(raw, profile_name)
        return {
            "route": "DEEP_WORKFLOW",
            "profile": profile_name,
            "domain_name": loader.domain_name,
            "role": role_pol["role_key"],
            "role_label": role_pol["label"],
            "safety_override": False,
            "should_skip_heavy_retrieval": False,
            "clarifying_questions": [],
            "recommended_workflow": wf,
            "matched_signals": deep_hits + (["bp_readings_or_attachment"] if has_bp_or_exam_numbers else []),
            "reason": f"关键前提已齐备且命中组合任务信号，路由至声明式工作流 `{wf}`（支持并行检索、交叉核验与人工确认门）。",
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 3),
        }

    # 4. 默认快轨（简单明确事实/数值题 → 优先热池极速精简回答）
    return {
        "route": "FAST_PATH",
        "profile": profile_name,
        "domain_name": loader.domain_name,
        "role": role_pol["role_key"],
        "role_label": role_pol["label"],
        "safety_override": False,
        "should_skip_heavy_retrieval": False,
        "clarifying_questions": [],
        "recommended_workflow": "conflict_check" if profile_name == "medical" else "gov_service_guide",
        "matched_signals": fast_hits or ["simple_fact_query"],
        "reason": "明确单点知识/标准查询，走极速精简快轨（优先命中 L2 热池，输出倒金字塔精炼版）。",
        "elapsed_ms": round((time.perf_counter() - t0) * 1000, 3),
    }


def triage_user_query(
    query: str,
    profile_name: str = "medical",
    role: Optional[str] = None,
    has_attachment: bool = False,
    root: Optional[Path] = None,
) -> Dict[str, Any]:
    t0 = time.perf_counter()
    # 若上游模型误将人群特征（如 adult_no_comorbidity）传进 --profile，自动归一化为 medical 并保留为上下文
    extra_ctx = ""
    if profile_name not in _BUILTIN_PROFILES:
        extra_ctx = f" {profile_name}"
        profile_name = "medical"

    loader = _load_profile(profile_name=profile_name, root=root)
    role_pol = loader.get_role_policy(role)
    raw = ((query or "").strip() + extra_ctx).strip()
    res = _triage_route_core(
        raw=raw,
        profile_name=profile_name,
        loader=loader,
        role_pol=role_pol,
        has_attachment=has_attachment,
        t0=t0,
    )
    return _attach_low_resource_intent(res, raw, profile_name, root=root)


def _guess_workflow(query: str, profile_name: str) -> str:
    if profile_name == "gov_affairs":
        return "gov_service_guide"
    if any(k in query for k in ("冲突", "不一致", "差异", "两份指南", "哪个标准", "目标值")):
        return "conflict_check"
    if any(k in query for k in ("随访", "核对", "检查指标", "年度评估", "转诊")):
        return "followup_check"
    return "plan_draft"


def main() -> None:
    parser = argparse.ArgumentParser(description="Slot-First Fast/Slow 交互分诊器（沙箱自包含零依赖版）")
    parser.add_argument("--query", type=str, default="", help="用户自然语言问题")
    parser.add_argument("--text", type=str, default="", help="--query 别名")
    parser.add_argument("--profile", type=str, default="medical", help="领域配置名（medical/gov_affairs/finance_compliance/manufacturing_sop）")
    parser.add_argument("--role", type=str, default=None, help="调用角色（patient/doctor/citizen/clerk）")
    parser.add_argument("--bp", type=str, default="", help="可选：血压读数（如 142/89）")
    parser.add_argument("--focus", type=str, default="", help="可选：关注重点（如 控盐 运动）")
    parser.add_argument("--symptoms", type=str, default="", help="可选：伴随症状")
    parser.add_argument("--has-attachment", action="store_true")
    args, extra = parser.parse_known_args()

    # 容错合并所有语义片段，避免 LLM 传参格式略有偏差导致 CLI 报错
    extra_clean = [tok for tok in extra if not tok.startswith("-")]
    parts = [args.query, args.text, args.bp, args.focus, args.symptoms] + extra_clean
    merged_query = " ".join(p.strip() for p in parts if p and p.strip())
    if not merged_query:
        merged_query = "健康管理咨询"

    res = triage_user_query(
        query=merged_query,
        profile_name=args.profile,
        role=args.role,
        has_attachment=args.has_attachment,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
