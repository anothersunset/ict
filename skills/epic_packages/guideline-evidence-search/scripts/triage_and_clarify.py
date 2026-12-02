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
import json
import re
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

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
