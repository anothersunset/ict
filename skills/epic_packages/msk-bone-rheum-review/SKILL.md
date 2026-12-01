---
name: msk-bone-rheum-review
description: 面向骨质疏松症、骨关节炎（OA）、类风湿关节炎（RA）与强直性脊柱炎（AS）的多模态体检与风湿随访解读技能。必须先在断网沙箱运行 scripts/msk_bone_rheum_analyzer.py 确定性计算 OSTA 指数、WHO 骨密度 T 值分层、25-(OH)D 单位换算(nmol/L÷2.5)、DAS28-ESR/CRP 活动度及 eGFR<35 肾损禁忌，再调用原生 MCP 补全双指南对照与 A2A 安全双签。
tags:
  - medical
  - osteoporosis
  - rheumatology
  - das28
  - epic-skill
---

# 骨骼与风湿免疫慢病体检随访解读 (`msk-bone-rheum-review`)

> **体系版本**：EPIC-Skill v2.0（双向渐进式披露 · Nexent v2.7.0 原生合规包） | **分组**：`medical` | **类型**：`agent_skill`

## 一、EPIC 交互体验契约（Interaction Contract）
- **安全覆写（Safety Override）**：发现马尾综合征(剧烈腰背痛+下肢无力/大小便障碍)、单关节红肿热痛+高热、血钙>3.0 mmol/L 危象时首行急症覆写并严禁推拿运动。
- **缺参前置分诊（Clarify-First）**：若用户仅咨询“骨密度怎么样/风湿指标怎么看”且未传图、文件或数值，先返 3 题轻追问引导补全 T值、血钙/25-(OH)D、RF/抗CCP/ESR。
- **分级人工确认门（HITL Gate）**：只做评分计算、规范查漏与跨病种禁忌提示，不做诊断或开药；重点核对甲氨蝶呤每周1次红线、地舒单抗禁擅停及 eGFR<35 禁双膦酸盐/口服NSAIDs。
- **倒金字塔呈现规范**：严禁在正文首行输出 `graph_version` 或 `返回 0 条` 等后台日志；按「🎯 核心结论 → 📋 结构化表格/勾选卡 → ⚖️ 冲突并列（如有）→ 📚 文末循证依据（纯 Markdown 区块） → 👉 下一步引导」组织回复。
- **尖括号标签禁令**：严禁在回复中使用任何尖括号 HTML 标签排版，循证依据一律写入文末「### 📚 循证依据与技术溯源」纯 Markdown 区块（平台输出协议会拦截尖括号标签）。

## 二、核心执行步骤
1. 多模态双轨预处理：若为 DXA 骨密度/化验单拍照图片，先调 `analyze_image` 原文提取 T值/Z值、25-(OH)D、血钙、肌酐/eGFR、身高缩短、体重年龄；若为 CSV/Excel 随访表，先调 `download_from_s3` 落盘工作区。
2. 确定性计算（必跑）：调用 `run_skill_script` 运行 `scripts/msk_bone_rheum_analyzer.py`（传 `--text` 或 `--file`）精确计算 OSTA、DAS28-ESR/CRP、25-(OH)D 换算与 `CONTRA-CKD-NSAID-BISPHOS` 交叉禁忌。
3. 跨指南证据补全：调用原生 MCP `retrieve_htn_evidence_bundle`（或 `compare_guideline_versions`）取回骨松 25-(OH)D（≥20 vs ≥30 ng/mL）与筛查年龄（女65/男70 vs ≥50岁OSTA≤-1）对照依据，严禁向患者泄漏机构骨密度仪配置条款（ADR-001）。
4. A2A 独立双签与纯 Markdown 输出：核验不包含甲氨蝶呤每日误服、地舒单抗擅停及肾损推口服止痛药后输出四层结构。

## 三、确定性捆绑脚本与调用方式
<use_script path="scripts/msk_bone_rheum_analyzer.py" />
<use_script path="scripts/response_formatter.py" />

<code>
# 1) 沙箱内确定性计算 OSTA、T值分级、25-(OH)D 换算与 eGFR 禁忌：
msk_res = run_skill_script(
    skill_name="msk-bone-rheum-review",
    script_path="scripts/msk_bone_rheum_analyzer.py",
    params='--text "绝经后女68岁，体重48kg，腰椎T值-2.9，25(OH)D 14.2 ng/mL，肌酐176" --role patient'
)
print(msk_res)
# 2) 原生 MCP 检索骨骼风湿多跳管理动作与跨指南冲突对照：
ev = retrieve_htn_evidence_bundle(topic="骨质疏松 维生素D 筛查 肾损", condition_name="骨质疏松症", limit=6)
</code>

## 四、下一步业务承接建议
- 依据骨密度与关节受累情况输出安全防跌倒/非负重康复运动清单
- 携 OSTA/DAS28 摘要与肾功禁忌核对表至骨松或风湿专科复诊

## 五、按需加载详细示例（Layer 3 Progressive Disclosure）
<reference path="references/examples.md" />
