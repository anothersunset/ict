---
name: bp-record-review
description: 当用户粘贴血压/心率记录或上传 CSV/Excel 测量表并询问“帮我整理记录/看看趋势/是否达标”时激活。通过内置确定性 Python 脚本在毫秒内完成表头兼容解析、mmHg/kPa 单位校核、生理异常 suspicious 标记、≥180/110 急症预警及全周期/近 7 天/早晚差统计，彻底杜绝 LLM 算术幻觉；只整理不诊断。
tags:
  - medical
  - hypertension
  - bp-record
  - deterministic-script
  - epic-skill
---

# 血压记录确定性整理与质控 (`bp-record-review`)

> **体系版本**：EPIC-Skill v2.0（双向渐进式披露 · Nexent v2.7.0 原生合规包） | **分组**：`medical` | **类型**：`agent_with_script`

## 一、EPIC 交互体验契约（Interaction Contract）
- **安全覆写（Safety Override）**：脚本返回 crisis_alert=true（任一读数 ≥180/110 mmHg）时，立即在首行置顶急症就医红线，跳过次要统计细节。
- **缺参前置分诊（Clarify-First）**：若用户未贴读数且未传附件，直接输出 2 题轻量引导（粘贴读数 / 拖拽 CSV / 用示例体验），绝不盲跑知识库。
- **分级人工确认门（HITL Gate）**：仅做只读统计与质量审计（不修改/删除原始异常值）；涉及个体控制目标或用药调整时提示与随访医生确认。
- **倒金字塔呈现规范**：严禁在正文首行输出 `graph_version` 或 `返回 0 条` 等后台日志；按「🎯 核心结论 → 📋 结构化表格/勾选卡 → ⚖️ 冲突并列（如有）→ 📚 文末循证依据（纯 Markdown 区块） → 👉 下一步引导」组织回复。
- **尖括号标签禁令**：严禁在回复中使用任何尖括号 HTML 标签排版，循证依据一律写入文末「### 📚 循证依据与技术溯源」纯 Markdown 区块（平台输出协议会拦截尖括号标签）。

## 二、核心执行步骤
1. 优先调用捆绑确定性脚本 `scripts/bp_record_analyzer.py`（传入 `--file` 或 `--text`），严禁靠大模型心算均值与极值。
2. 检查脚本返回字段 `crisis_alert`：若为 `true`，执行 Safety Override，在回复第一行输出 ≥180/110 mmHg 急症/复测就医红线。
3. 按倒金字塔结构呈现：先给 1 句核心趋势摘要 → 再用 Markdown 表格展示全周期 / 近 7 天 / 早晚晨峰对比与数据质量异常清单 → 尾部收拢免责声明与依据。
4. 结尾主动承接 2 条下一步行动（如“是否基于这份统计为您生成 7 天非药物管理计划草案？”）。

## 三、确定性捆绑脚本与调用方式
<use_script path="scripts/bp_record_analyzer.py" />

<code>
result = run_skill_script(
    skill_name="bp-record-review",
    script_path="scripts/bp_record_analyzer.py",
    params='--text "周一早 145/92，周二早 138/88，周三早 150/95" --target-sbp 135 --target-dbp 85'
)
print(result)
</code>

## 四、下一步业务承接建议
- 基于整理后的 14 天趋势生成下周非药物行为管理草案
- 核对《WS/T 872—2025》家庭血压早晚规范测量步骤

## 五、按需加载详细示例（Layer 3 Progressive Disclosure）
<reference path="references/examples.md" />
