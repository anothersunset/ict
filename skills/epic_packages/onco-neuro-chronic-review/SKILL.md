---
name: onco-neuro-chronic-review
description: 面向第4类恶性肿瘤（肺癌/肝癌/胃癌/结直肠癌/乳腺癌慢病化随访、LDCT/AFP早筛、PD-1免疫相关性肺炎irAE及肿瘤营养）与第6类神经精神疾病（阿尔茨海默病MMSE/MoCA、帕金森病卧立位血压差、癫痫与抑郁焦虑PHQ-9/GAD-7）的确定性解读技能。必须先在断网沙箱运行 scripts/onco_neuro_analyzer.py 计算包年、体重下降%、PHQ-9/GAD-7/MMSE/MoCA分层与卧立位血压差，并严格落实PD-1肺炎急症红旗及抗癫痫/抗抑郁/免疫药严禁自行停药防线。
tags:
  - medical
  - oncology
  - neuro-psych
  - irae
  - epic-skill
---

# 恶性肿瘤慢病随访与神经精神量表照护解析 (`onco-neuro-chronic-review`)

> **体系版本**：EPIC-Skill v2.0（双向渐进式披露 · Nexent v2.7.0 原生合规包） | **分组**：`medical` | **类型**：`agent_skill`

## 一、EPIC 交互体验契约（Interaction Contract）
- **安全覆写（Safety Override）**：发现PD-1/免疫治疗期间新发干咳气促低热(疑似irAE肺炎)、自杀自伤倾向、或癫痫持续状态(≥5分钟/未清醒)时首行急症覆写并严禁建议在家观察等待。
- **缺参前置分诊（Clarify-First）**：若仅泛问肿瘤筛查或情绪记忆不佳且缺少数值，先返 3 题轻追问引导补全吸烟史/AFP/量表或卧立位血压。
- **分级人工确认门（HITL Gate）**：只做量表分值换算、体位性低血压计算、照护安全核对与双指南对比，不做癌症或精神疾病确诊，严禁建议自行停用抗癫痫药、抗抑郁药或免疫针。
- **倒金字塔呈现规范**：严禁在正文首行输出 `graph_version` 或 `返回 0 条` 等后台日志；按「🎯 核心结论 → 📋 结构化表格/勾选卡 → ⚖️ 冲突并列（如有）→ 📚 文末循证依据（纯 Markdown 区块） → 👉 下一步引导」组织回复。
- **尖括号标签禁令**：严禁在回复中使用任何尖括号 HTML 标签排版，循证依据一律写入文末「### 📚 循证依据与技术溯源」纯 Markdown 区块（平台输出协议会拦截尖括号标签）。

## 二、核心执行步骤
1. 多模态/文本预处理：若含检查单/量表图片先调 `analyze_image` 原文提取，若为 CSV/Excel 随访表先调 `download_from_s3` 落盘工作区。
2. 确定性计算（必跑）：调用 `run_skill_script` 运行 `scripts/onco_neuro_analyzer.py`（传 `--text` 或 `--file`）精确计算吸烟包年、PHQ-9/GAD-7、MMSE（分学历切点）、MoCA（≤12年+1分）与帕金森卧立位收缩压/舒张压降幅。
3. 双通道循证与版本对比：调用原生 `knowledge_base_search` 与 MCP `retrieve_htn_evidence_bundle` / `compare_guideline_versions` 补全肝癌 2022 vs 2024、肺癌免疫 irAE、AD-MCI 2021 vs 2024 演进依据；严禁向患者泄漏 `SRC-069`《严重精神障碍管理治疗工作规范》机构管理条文。
4. A2A 独立双签与纯 Markdown 输出：核验不存在延误 irAE 就医、擅停抗癫痫/抗抑郁药后输出四层倒金字塔结构。

## 三、确定性捆绑脚本与调用方式
<use_script path="scripts/onco_neuro_analyzer.py" />
<use_script path="scripts/response_formatter.py" />

<code>
# 1) 沙箱内确定性计算肺癌包年/irAE、PHQ-9/MMSE与帕金森卧立位血压差：
res = run_skill_script(
    skill_name="onco-neuro-chronic-review",
    script_path="scripts/onco_neuro_analyzer.py",
    params='--text "PHQ-9 16分，MMSE 19分（小学），卧位血压148/88 mmHg，立位118/72 mmHg，帕金森病伴呛咳走失" --role patient'
)
print(res)
# 2) 原生 MCP 检索肿瘤或神经精神多跳规范与双版本对比：
ev = compare_guideline_versions(topic="原发性肝癌 2022 2024 筛查")
</code>

## 四、下一步业务承接建议
- 生成带肿瘤/神经精神随访重点及禁擅停红线的一页式复诊准备清单
- 针对肿瘤高蛋白与非透析CKD限蛋白冲突预约肿瘤+肾内+营养MDT联合评估

## 五、按需加载详细示例（Layer 3 Progressive Disclosure）
<reference path="references/examples.md" />
