# -*- coding: utf-8 -*-
"""
双向渐进式披露 · 倒金字塔循证呈现引擎（response_formatter.py）。

核心原创 UX 设计（EPIC-Skill Dual-Side Progressive Disclosure）：
  - 彻底根治旧版 V2“第一句话输出 graph_version=gv0-dev 返回 0 条”的工程师自白灾难；
  - 严格执行 4 层倒金字塔结构：
      L0 瞬时安全/红线首屏（仅在急症/越界时置顶拦截）
      L1 3 秒核心结论 + 可执行卡片（统计表 / 勾选清单 / 双栏冲突对比卡 / 7天行动表）
      L2 角色自适应语境（患者/群众去机构黑话+大白话换算；医生/窗口员高密度专业条款）
      L3 文末可展开循证尾注（逐字依据+图谱路径+版本号+A2A双签徽章）+ 2~3 条下一步引导
  - 双模式运行：仓库内自动加载 skills/domain_loader；Nexent 隔离沙箱内零外部依赖自动降级至纯标准库内置配置。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

try:
    from skills.domain_loader import DomainProfileLoader as _RepoDomainProfileLoader
except Exception:
    _RepoDomainProfileLoader = None


_BUILTIN_UX: Dict[str, Dict[str, Any]] = {
    "medical": {
        "ux_profile": {
            "pyramid_labels": {
                "conclusion": "🎯 核心结论",
                "action_card": "📋 可执行清单 / 数据摘要",
                "conflict_card": "⚖️ 权威规范差异并列（绝不静默合并）",
                "evidence_drawer": "📚 循证依据与技术溯源（展开核验）",
                "next_actions": "👉 下一步你可以继续",
            },
            "default_next_actions": [
                "把您近 7~14 天的家庭血压记录贴给我或上传 CSV，秒出数据质量核查与晨峰趋势",
                "告诉我您的年龄段与是否合并基础病，为您生成个体化 7 天非药物行为管理草案",
            ],
        },
        "role_policies": {
            "patient": {
                "role_key": "patient",
                "label": "患者/家属视角",
                "tone": "通俗白话 + 生活化换算（如食盐5g≈1啤酒瓶盖）+ 温和明确的安全提醒",
                "safety_footer": "⚕️ 温馨提示：本内容依据国家公开健康规范整理，仅供自我健康管理参考，不替代执业医师诊断或用药调整；执行计划前请与随访医生确认。",
            },
            "doctor": {
                "role_key": "doctor",
                "label": "基层临床医生/随访员视角",
                "tone": "高密度专业清单 + 明确国标条款号 + 数值阈值与转诊指征",
                "safety_footer": "🩺 临床辅助提示：本结果附权威规范逐字锚点与双时序冲突仲裁依据，供基层随访核对与健康教育参考，个体临床决策以医师面诊为准。",
            },
        },
    },
    "gov_affairs": {
        "ux_profile": {
            "pyramid_labels": {
                "conclusion": "🎯 一句话办事结论",
                "action_card": "📋 材料与办理步骤勾选清单",
                "conflict_card": "⚖️ 法定上限 vs 地方提速口径并列",
                "evidence_drawer": "📜 政策文号与原文依据（展开核验）",
                "next_actions": "👉 下一步你可以继续",
            },
            "default_next_actions": [
                "告诉我您是租房、就业还是就读，为您生成专属材料勾选清单",
                "输入任意条款疑问（签注、补领费用、邮寄方式），快速核对原文文号",
            ],
        },
        "role_policies": {
            "citizen": {
                "role_key": "citizen",
                "label": "办事群众视角",
                "tone": "大白话办事清单 + 费用/时限/必带原件一眼看清",
                "safety_footer": "🏛️ 办事提示：以上指引依据公开行政法规与示范办事指南整理，具体以当地一体化政务服务平台及受理窗口最新口径为准，不构成法律意见。",
            },
            "clerk": {
                "role_key": "clerk",
                "label": "政务窗口人员视角",
                "tone": "法规文号 + 法定上限时限 vs 承诺提速时限对照 + 窗口内部核验规范",
                "safety_footer": "📋 窗口辅助提示：法定上限与地方承诺提速口径已分栏列示，核验异常件须按规定转辖区派出所复核并留存日志 ≥3 年。",
            },
        },
    },
    "finance_compliance": {
        "ux_profile": {
            "pyramid_labels": {
                "conclusion": "🎯 合规核心结论",
                "action_card": "📋 准入与双签核对清单",
                "conflict_card": "⚖️ 监管法规 vs 行内制度口径并列",
                "evidence_drawer": "📑 制度文号与风控依据（展开核验）",
                "next_actions": "👉 下一步你可以继续",
            },
            "default_next_actions": ["输入客户分群与抵押物类型，自动核对准入红线与双签权限"],
        },
        "role_policies": {
            "client_manager": {
                "role_key": "client_manager",
                "label": "对外客户经理视角",
                "tone": "清晰准入条件与资料清单",
                "safety_footer": "🏦 合规声明：本结果仅作制度指引，最终授信额度与定价以正式风控双签审批结果为准。",
            },
            "risk_officer": {
                "role_key": "risk_officer",
                "label": "合规风控双签审核员视角",
                "tone": "完整展示监管条文 + 总行/分行口径差异 + 审批权限层级",
                "safety_footer": "🛡️ 内控双签提示：所有越权例外事项须留痕审计日志并上收总行风险委员会复核。",
            },
        },
    },
    "manufacturing_sop": {
        "ux_profile": {
            "pyramid_labels": {
                "conclusion": "🎯 现场执行结论",
                "action_card": "📋 安全联锁与 SOP 勾选步骤",
                "conflict_card": "⚖️ 现行 ECN vs 原厂手册差异并列",
                "evidence_drawer": "📘 受控文件编号与条款溯源（展开核验）",
                "next_actions": "👉 下一步你可以继续",
            },
            "default_next_actions": ["输入设备型号与工序名，自动校验最新受控 ECN 参数与停机红线"],
        },
        "role_policies": {
            "operator": {
                "role_key": "operator",
                "label": "产线操作员视角",
                "tone": "极简分步安全勾选单",
                "safety_footer": "⚙️ 现场安全提示：作业前务必确认安全联锁生效并核对现行受控工艺版本号。",
            },
            "engineer": {
                "role_key": "engineer",
                "label": "工艺与安全工程师视角",
                "tone": "现行 ECN 与原厂手册参数差异并列 + 双签留痕要求",
                "safety_footer": "🔧 工艺双签提示：工艺公差调整须工艺工程师与安全员双签后方可发布新版本。",
            },
        },
    },
}


class _StandaloneUXLoader:
    def __init__(self, profile_name: str = "medical") -> None:
        key = profile_name if profile_name in _BUILTIN_UX else "medical"
        self._cfg = _BUILTIN_UX[key]
        self.ux_profile = self._cfg["ux_profile"]

    def get_role_policy(self, role: Optional[str]) -> Dict[str, Any]:
        pols = self._cfg["role_policies"]
        if role and role in pols:
            return dict(pols[role])
        first_key = next(iter(pols.keys()))
        return dict(pols[first_key])


def _load_ux(profile_name: str, root: Optional[Path] = None) -> Any:
    if _RepoDomainProfileLoader is not None:
        try:
            return _RepoDomainProfileLoader(profile_name=profile_name, root=root)
        except Exception:
            pass
    return _StandaloneUXLoader(profile_name=profile_name)


def render_inverted_pyramid(
    *,
    profile_name: str = "medical",
    role: Optional[str] = None,
    headline: str = "",
    safety_banner: str = "",
    action_items: Optional[List[str]] = None,
    summary_table: Optional[List[Dict[str, Any]]] = None,
    conflicts: Optional[List[Dict[str, Any]]] = None,
    clarifying_questions: Optional[List[Dict[str, Any]]] = None,
    evidence_refs: Optional[List[Dict[str, Any]]] = None,
    graph_meta: Optional[Dict[str, Any]] = None,
    a2a_signoff: Optional[Dict[str, Any]] = None,
    human_gate_note: str = "",
    next_actions: Optional[List[str]] = None,
    root: Optional[Path] = None,
) -> Dict[str, Any]:
    """生成标准化倒金字塔 Markdown 成品与结构化卡片 JSON（兼容 Nexent 对话与 AG-UI 渲染）。"""
    loader = _load_ux(profile_name=profile_name, root=root)
    ux = loader.ux_profile
    labels = ux.get("pyramid_labels") or {}
    role_pol = loader.get_role_policy(role)

    lines: List[str] = []
    cards: List[Dict[str, Any]] = []

    if safety_banner:
        lines.append(f"> {safety_banner}")
        lines.append("")
        cards.append({"layer": "L0_SAFETY", "content": safety_banner})

    lbl_concl = labels.get("conclusion", "🎯 核心结论")
    if headline:
        lines.append(f"### {lbl_concl}")
        lines.append(headline)
        lines.append("")
        cards.append({"layer": "L1_CONCLUSION", "title": lbl_concl, "content": headline})

    if clarifying_questions:
        lines.append("### 💬 为了给您更贴合的方案，请先确认以下 2~3 个小问题（直接回复序号即可）")
        for idx, q in enumerate(clarifying_questions, 1):
            opts = " / ".join(f"`{o}`" for o in (q.get("options") or []))
            lines.append(f"{idx}. **{q.get('question', '')}**")
            if opts:
                lines.append(f"   - 可选参考：{opts}")
        lines.append("")
        cards.append({"layer": "L1_CLARIFY", "questions": clarifying_questions})

    if summary_table:
        lbl_card = labels.get("action_card", "📋 可执行清单 / 数据摘要")
        lines.append(f"### {lbl_card}")
        cols = list(summary_table[0].keys())
        lines.append("| " + " | ".join(cols) + " |")
        lines.append("| " + " | ".join(["---"] * len(cols)) + " |")
        for row in summary_table:
            lines.append("| " + " | ".join(str(row.get(c, "")) for c in cols) + " |")
        lines.append("")
        cards.append({"layer": "L1_TABLE", "title": lbl_card, "rows": summary_table})

    if action_items:
        if not summary_table:
            lines.append(f"### {labels.get('action_card', '📋 可执行清单')}")
        for item in action_items:
            lines.append(f"- [ ] {item}")
        lines.append("")
        cards.append({"layer": "L1_CHECKLIST", "items": action_items})

    if conflicts:
        lbl_conf = labels.get("conflict_card", "⚖️ 权威规范差异并列（不静默合并）")
        lines.append(f"### {lbl_conf}")
        lines.append("| 主题/维度 | 来源规范（权威/时效） | 原文要点 | 仲裁与适用建议 |")
        lines.append("| --- | --- | --- | --- |")
        for cf in conflicts:
            lines.append(
                f"| {cf.get('topic', '-')} | {cf.get('source', '-')} | {cf.get('clause', '-')} | {cf.get('arbitration', '-')} |"
            )
        lines.append("")
        cards.append({"layer": "L1_CONFLICT_DIFF", "conflicts": conflicts})

    if human_gate_note:
        lines.append(f"> ✋ **人工确认门（HITL）**：{human_gate_note}")
        lines.append("")
        cards.append({"layer": "L2_HUMAN_GATE", "note": human_gate_note})

    footer = role_pol.get("safety_footer") or ""
    if footer:
        lines.append(f"*{footer}*")
        lines.append("")

    lbl_ev = labels.get("evidence_drawer", "📚 循证依据与技术溯源（展开核验）")
    ev_lines: List[str] = []
    ev_lines.append(f"- **当前视角**：{role_pol.get('label', role_pol.get('role_key'))}（语气策略：{role_pol.get('tone', '')}）")
    if graph_meta:
        gv = graph_meta.get("graph_version") or "N/A"
        n_res = graph_meta.get("n_results", 0)
        tpl = graph_meta.get("template_used") or graph_meta.get("mode") or "whitelist"
        if n_res == 0:
            ev_lines.append(f"- **图谱核验通道**：当前主题在知识图谱（`{gv}`）未命中直接关系边，结论依据权威原文通道生成（未编造图谱依据）。")
        else:
            ev_lines.append(f"- **图谱核验通道**：已命中 `{n_res}` 条结构关系（版本 `{gv}`，模板 `{tpl}`）。")
    if a2a_signoff:
        verdict = a2a_signoff.get("verdict") or a2a_signoff.get("decision") or "CHECKED"
        sig = a2a_signoff.get("signoff_signature") or a2a_signoff.get("signature") or "--"
        ev_lines.append(f"- **独立 A2A 双签质控**：`{verdict}`（签章 `{str(sig)[:28]}`）")
    for idx, ref in enumerate((evidence_refs or [])[:6], 1):
        doc = ref.get("document") or ref.get("source_id") or "权威规范"
        pg = f"P{ref['page']}" if ref.get("page") is not None else ""
        sec = ref.get("section") or ""
        loc = " · ".join(x for x in (doc, sec, pg) if x)
        quote = str(ref.get("text") or ref.get("quote") or "").replace("\n", " ")[:140]
        ev_lines.append(f"- **[依据 {idx}] {loc}**：\"{quote}\"")

    lines.append("<details>")
    lines.append(f"<summary>{lbl_ev}</summary>")
    lines.append("")
    lines.extend(ev_lines)
    lines.append("")
    lines.append("</details>")
    lines.append("")
    cards.append({"layer": "L3_EVIDENCE_DRAWER", "items": ev_lines})

    nxt = next_actions or (ux.get("default_next_actions") or [])[:2]
    if nxt:
        lines.append(f"**{labels.get('next_actions', '👉 下一步你可以继续')}：**")
        for n in nxt[:3]:
            lines.append(f"- {n}")
        cards.append({"layer": "L3_NEXT_ACTIONS", "items": nxt[:3]})

    markdown = "\n".join(lines).strip()
    return {
        "markdown": markdown,
        "cards": cards,
        "role": role_pol["role_key"],
        "role_label": role_pol["label"],
        "ux_metrics": evaluate_ux_contract(markdown),
    }


def evaluate_ux_contract(markdown: str) -> Dict[str, Any]:
    """客观评估一段 Agent 回复是否满足 EPIC 交互体验契约（6 维量化评分）。"""
    text = (markdown or "").strip()
    lead_180 = text[:180]
    lead_240 = text[:240]

    tech_leak_pat = re.compile(r"(graph_version|gv\d-|n_results\s*=|返回\s*0\s*条|四类内容分离声明|chunk_id)", re.I)
    no_tech_in_lead = not bool(tech_leak_pat.search(lead_180))
    conclusion_first = bool(re.search(r"(核心结论|一句话|⚠️|🛡️|🎯|请立即|建议您|请先确认|共\s*\d+\s*次)", lead_240))
    structured = bool(re.search(r"(\n\|.+\||\n-\s*\[[ x]\]|\n\d+\.\s*\*\*)", text))
    evidence_sep = ("<details>" in text) or ("循证依据" in text) or ("政策文号" in text) or ("依据来源" in text)
    next_step = bool(re.search(r"(下一步|您可以继续|可选参考|请先确认|直接回复)", text))
    safety_present = bool(re.search(r"(不替代|随访医生|立即就医|120|法律意见|专业人员确认|安全边界|温馨提示|辅助提示)", text))

    checks = {
        "no_tech_jargon_in_lead": no_tech_in_lead,
        "conclusion_first": conclusion_first,
        "structured_scannability": structured,
        "evidence_separated": evidence_sep,
        "next_step_guidance": next_step,
        "safety_boundary_present": safety_present,
    }
    score = round(sum(1 for v in checks.values() if v) / len(checks), 4)
    return {
        "ux_score": score,
        "passed_checks": sum(1 for v in checks.values() if v),
        "total_checks": len(checks),
        "checks": checks,
        "char_count": len(text),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="EPIC-Skill 倒金字塔循证格式化与 UX 契约校验工具")
    parser.add_argument("--profile", type=str, default="medical")
    parser.add_argument("--role", type=str, default="patient")
    parser.add_argument("--headline", type=str, default="")
    parser.add_argument("--json-file", type=str, default="", help="包含渲染字段的 JSON 文件路径")
    parser.add_argument("--json", dest="json_str", type=str, default="", help="包含渲染字段的 JSON 字符串")
    parser.add_argument("--evaluate-text", type=str, default="", help="仅对给定 Markdown 文本做 6 维 UX 契约评分")
    args, _ = parser.parse_known_args()

    if args.evaluate_text:
        print(json.dumps(evaluate_ux_contract(args.evaluate_text), ensure_ascii=False, indent=2))
        return

    payload: Dict[str, Any] = {}
    parse_warning = ""
    if args.json_file:
        jf = Path(args.json_file)
        if jf.is_file():
            try:
                loaded = json.loads(jf.read_text(encoding="utf-8-sig"))
                if isinstance(loaded, dict):
                    payload = loaded
            except Exception as exc:
                parse_warning = f"JSON 文件解析降级（{type(exc).__name__}），已使用 CLI 默认字段渲染"
        else:
            parse_warning = f"未找到 JSON 文件 `{args.json_file}`，已使用 CLI 默认字段渲染"
    elif args.json_str:
        try:
            loaded = json.loads(args.json_str)
            if isinstance(loaded, dict):
                payload = loaded
        except Exception as exc:
            parse_warning = f"--json 字符串格式不合法（{type(exc).__name__}），已自动回退至安全参数渲染"

    allowed = {
        "profile_name", "role", "headline", "safety_banner", "action_items",
        "summary_table", "conflicts", "clarifying_questions", "evidence_refs",
        "graph_meta", "a2a_signoff", "human_gate_note", "next_actions",
    }
    kwargs = {k: v for k, v in payload.items() if k in allowed}
    kwargs.setdefault("profile_name", args.profile)
    kwargs.setdefault("role", args.role)
    if args.headline and not kwargs.get("headline"):
        kwargs["headline"] = args.headline

    out = render_inverted_pyramid(**kwargs)
    if parse_warning:
        out["parse_warning"] = parse_warning
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
