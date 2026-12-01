---
name: chronic-exam-report-review
description: 当患者上传体检单/化验单图片、Excel/CSV或粘贴血压（含左右臂）、血糖/糖化、血脂、肌酐/尿蛋白、血钾、尿酸、肺功能、心电图时激活，也适用于医生对初诊/年度评估进行《WS/T 872—2025》表1完整性查漏与跨病种禁忌核查。必须先经 analyze_image（图）或 download_from_s3（表）提取内容，再调用确定性脚本 chronic_exam_analyzer.py 核验，严禁左右臂混算均值或绕过禁忌。
tags:
  - medical
  - chronic-care
  - exam-report
  - deterministic
  - epic-skill
---

# 泛慢性病体检单多模态解读与医生查漏 (`chronic-exam-report-review`)

> **体系版本**：EPIC-Skill v2.0（双向渐进式披露 · Nexent v2.7.0 原生合规包） | **分组**：`medical` | **类型**：`agent_with_script`

## 一、EPIC 交互体验契约（Interaction Contract）
- **安全覆写（Safety Override）**：发现 ≥180/110、血糖 <3.9 或 ≥16.7、血钾 <2.8 或 ≥6.0、SpO2 <90% 时首行急症预警；检出双臂压差 >20mmHg、低血钾 <3.5、蛋白尿、<30岁初诊、TG≥5.6 须明确提示转诊；严禁对肌酐升高/蛋白尿者推荐低钠富钾盐。
- **缺参前置分诊（Clarify-First）**：若用户仅说“帮我看看体检单”而未提供图片/附件/数值，先给出 2 题极简引导（上传体检单图片或粘贴异常项）。
- **分级人工确认门（HITL Gate）**：只整理异常分层、交叉禁忌与《WS/T 872》表 1 漏检项，不做临床诊断与药物剂量调整；涉个体目标或用药须提示与医生面诊确认。
- **倒金字塔呈现规范**：严禁在正文首行输出 `graph_version` 或 `返回 0 条` 等后台日志；按「🎯 核心结论 → 📋 结构化表格/勾选卡 → ⚖️ 冲突并列（如有）→ 📚 文末循证依据（纯 Markdown 区块） → 👉 下一步引导」组织回复。
- **尖括号标签禁令**：严禁在回复中使用任何尖括号 HTML 标签排版，循证依据一律写入文末「### 📚 循证依据与技术溯源」纯 Markdown 区块（平台输出协议会拦截尖括号标签）。

## 二、核心执行步骤
1. 多模态双轨预处理：若输入含图片体检单，先调用 `analyze_image` 逐项原文转录指标名、数值、单位及左右臂标识；若为 CSV/Excel/JSON 附件，先调用 `download_from_s3` 落盘工作区。
2. 确定性核验（必跑）：调用 `run_skill_script` 运行 `scripts/chronic_exam_analyzer.py`（传入 `--text` 或 `--file`，按需指定 `--role doctor --assess-stage initial`），绝不心算双臂压差、eGFR 或表 1 漏项。
3. 多通道循证补全：以 2~4 字短词调用原生 MCP `retrieve_htn_evidence_bundle`（或 `knowledge_base_search`）检索对应慢病规范条款。
4. 独立质控与倒金字塔呈现：将待发回复提交外部 A2A `htn_clinical_evidence_auditor` 核查随访间隔、转诊与肾钾禁忌，按纯 Markdown 四层结构输出（禁用尖括号标签）。

## 三、确定性捆绑脚本与调用方式
<use_script path="scripts/chronic_exam_analyzer.py" />
<use_script path="scripts/response_formatter.py" />

<code>
# 1) 若有图片附件先调 analyze_image 逐字提取指标，再交由断网沙箱确定性核验：
exam_res = run_skill_script(
    skill_name="chronic-exam-report-review",
    script_path="scripts/chronic_exam_analyzer.py",
    params='--text "左臂血压 156/98 mmHg，右臂血压 130/84 mmHg，血钾 3.2，肌酐 118，尿蛋白(+)，空腹血糖 7.6" --role patient'
)
print(exam_res)
# 2) 随后调用原生 MCP 复合包补齐规范出处，并交外部 A2A htn_clinical_evidence_auditor 双签：
ev = retrieve_htn_evidence_bundle(topic="转诊 双上臂 血钾 蛋白尿", condition_name="高血压", limit=6)
</code>

## 四、下一步业务承接建议
- 依据核验后的慢病维度定制安全非药物管理草案（规避已检出的饮食/运动禁忌）
- 生成带表1缺项补查与转诊要点的一页式门诊复诊摘要

## 五、按需加载详细示例（Layer 3 Progressive Disclosure）
<reference path="references/examples.md" />
