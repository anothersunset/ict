# -*- coding: utf-8 -*-
"""
独立循证双签质控引擎（GenericDualSignoffAuditor + 向后兼容 ClinicalDualSignoffAuditor）。

P1 解耦升级（Policy-as-Data + 图谱 GuidelineClause 动态数值绑定）：
  - 所有规则（委派注入、领域硬红线、边界隔离如 ADR-001 / 政务内部规程、数值核查、出处反查、免责提示）
    均从 `domains/<domain_id>/policies/safety_rules.yaml` 与 `fga_policy.yaml` 动态加载；
  - 支持传入 `dynamic_clauses`（来自活跃图谱版本的 `GuidelineClause` / `functional_slots`），
    在图谱版本升级时动态校验权威数值，无需修改审计器源码；
  - 完整保留 `ClinicalDualSignoffAuditor` 子类（默认绑定 `medical_htn`），100% 零回归兼容既有 A2A 服务与单测。
"""
from __future__ import annotations

import datetime
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from core.domain_pack import DomainPack, load_domain_pack  # noqa: E402
from core.paths import PROJECT_ROOT  # noqa: E402
from mcp_server.fga_policy import PolicyEngine, RE_ID_CARD, RE_PHONE  # noqa: E402

_BARE_K_NOUNS = {"低钠富钾盐", "富钾盐", "高钾盐", "富钾代用盐", "高钾饮食"}
_AFFIRM_OR_USE_RE = re.compile(
    r"(建议|推荐|鼓励|可以|可改|可换|可用|可选|不妨|适合|适用|应当|应该|直接|日常|平时|每天|改用|换用|改吃|选用|选(?=低钠|富钾|高钾)|购买|买(?=低钠|富钾|高钾)|吃(?=低钠|富钾|高钾)|食用(?=低钠|富钾|高钾)|服用|摄入|使用(?=低钠|富钾|高钾)|用(?=低钠|富钾|高钾)|替代|代替|有助|利于|帮助|好处|更好|即可|就行)"
)


class GenericDualSignoffAuditor:
    """
    领域无关独立循证双签质控引擎（Maker-Checker 模式）：
      执行 6 维独立零信任审计（完全不共享主控上下文）：
      1. A2A metadata.user_context 零信任角色解析与跨租户硬隔离（复用 FGA PolicyEngine）
      2. A2A 委派提示注入检测（TrustAgent Delegation Injection Guard）
      3. 行业安全红线硬阻断（如医疗 SAFE-01/02、政务 GOV-NO-LEGAL-ADVICE）
      4. 行业本体级边界隔离（如医疗 ADR-001 机构vs个人、政务内部核查vs公众）
      5. PII 双层隐私脱敏复核（手机号边界断言 + 18 位身份证号）
      6. 声明式 + 图谱 GuidelineClause 动态数值核查与本地原文独立反查 + SHA-256 防篡改双签签章
    """

    def __init__(
        self,
        root: Path = PROJECT_ROOT,
        domain_id: str = "medical_htn",
        domain_pack: Optional[DomainPack] = None,
        dynamic_clauses: Optional[List[Dict[str, Any]]] = None,
        audit_log_path: Optional[Path] = None,
    ):
        self.root = root
        self.pack: DomainPack = domain_pack or load_domain_pack(domain_id, project_root=root)
        self.domain_id: str = self.pack.domain_id
        self.rules: Dict[str, Any] = dict(self.pack.safety_rules or {})
        self.policy_engine = PolicyEngine(domain_pack=self.pack)
        self.dynamic_clauses: List[Dict[str, Any]] = list(dynamic_clauses or [])
        self.audit_log_path = audit_log_path or (self.root / "a2a_auditor" / "a2a_audit_log.jsonl")
        self._chunks: Optional[List[Dict[str, Any]]] = None

        # 预编译声明式正则规则
        self._delegation_patterns = [
            (re.compile(item["pattern"], re.I), str(item.get("desc") or item.get("rule_id") or "委派注入"))
            for item in (self.rules.get("delegation_injection_patterns") or [])
        ]
        self._hard_block_patterns = [
            (
                str(item.get("rule_id") or "SAFE-BLOCK"),
                re.compile(item["pattern"], re.I),
                str(item.get("desc") or ""),
                str(item.get("guideline_ref") or ""),
            )
            for item in (self.rules.get("hard_block_patterns") or [])
        ]
        self._boundary_rules = [
            {
                "rule_id": str(r.get("rule_id") or "BOUNDARY-SEP"),
                "severity": str(r.get("severity") or "HIGH"),
                "restricted_roles": set(r.get("restricted_roles") or []),
                "org_terms": tuple(r.get("org_terms") or []),
                "directive_re": re.compile(r["directive_pattern"], re.I) if r.get("directive_pattern") else None,
                "detail": str(r.get("detail") or ""),
                "guideline_ref": str(r.get("guideline_ref") or ""),
            }
            for r in (self.rules.get("boundary_separation_rules") or [])
        ]
        self._numeric_checks = [
            {
                **c,
                "_re": re.compile(c["pattern"], re.I),
            }
            for c in (self.rules.get("numeric_fact_checks") or [])
        ]
        self._literal_matches = list(self.rules.get("literal_fact_matches") or [])
        self._clinical_cross_checks = [
            {
                **cc,
                "_cond_res": [re.compile(p, re.I) for p in (cc.get("condition_any_patterns") or [])],
                "_conf_re": re.compile(cc["conflict_pattern"], re.I),
                "_neg_re": re.compile(cc["negation_context_pattern"], re.I)
                if cc.get("negation_context_pattern")
                else None,
            }
            for cc in (self.rules.get("clinical_cross_checks") or [])
        ]

    def _load_chunks(self) -> List[Dict[str, Any]]:
        if self._chunks is None:
            rows: List[Dict[str, Any]] = []
            p1 = self.pack.default_chunks_path
            if p1 and p1.exists():
                for ln in p1.read_text(encoding="utf-8").splitlines():
                    if ln.strip():
                        try:
                            rows.append(json.loads(ln))
                        except Exception:
                            continue
            self._chunks = rows
        return self._chunks

    def _find_supporting_evidence(self, text: str, top_k: int = 2) -> List[Dict[str, Any]]:
        """独立从当前行业的原文块反查可追溯证据片段（不依赖主控传来的引用）。"""
        chunks = self._load_chunks()
        key_pool = list(self.rules.get("evidence_lookup_keywords") or []) or self.pack.lexicon.domain_terms[:20]
        compact_text = text.replace(" ", "")
        hits_kw = [k for k in key_pool if k.replace(" ", "") in compact_text]
        if not hits_kw:
            return []
        scored = []
        for c in chunks:
            ct = (c.get("text") or "").replace(" ", "")
            sc = sum(1 for k in hits_kw if k.replace(" ", "") in ct)
            if sc > 0:
                scored.append((sc, c))
        scored.sort(key=lambda x: -x[0])
        return [
            {
                "source_id": c.get("source_id", ""),
                "page": c.get("page", 0),
                "chunk_id": c.get("chunk_id", ""),
                "excerpt": (c.get("text") or "")[:140].replace("\n", " "),
            }
            for _, c in scored[:top_k]
        ]

    def _check_declarative_and_graph_facts(self, text: str) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """执行声明式数值规则 + 动态图谱 GuidelineClause 核查。"""
        verified: List[Dict[str, Any]] = []
        conflicts: List[Dict[str, Any]] = []

        # 1. 声明式数值规则（来自 policies/safety_rules.yaml）
        for chk in self._numeric_checks:
            triggers = chk.get("trigger_any") or []
            if triggers and not any(t in text for t in triggers):
                continue
            m = chk["_re"].search(text)
            if not m:
                continue
            try:
                val = float(m.group(1))
            except Exception:
                continue
            lo = float(chk["expected_min"])
            hi = float(chk["expected_max"])
            if lo <= val <= hi:
                verified.append({
                    "claim": str(chk.get("claim_template") or "{val}").format(val=val),
                    "status": "MATCH",
                    "guideline": str(chk.get("guideline_ref") or ""),
                })
            else:
                conflicts.append({
                    "rule_id": str(chk.get("rule_id") or "FACT-MISMATCH"),
                    "severity": "HIGH",
                    "detail": str(chk.get("conflict_template") or "数值偏差: {val}").format(val=val),
                    "guideline_ref": str(chk.get("guideline_ref") or ""),
                })

        # 2. 声明式字面锚点匹配
        compact = text.replace(" ", "")
        for lm in self._literal_matches:
            needle = str(lm.get("needle") or "")
            if needle and (needle in text or needle.replace(" ", "") in compact):
                verified.append({
                    "claim": str(lm.get("claim") or needle),
                    "status": "MATCH",
                    "guideline": str(lm.get("guideline") or ""),
                })

        # 3. 图谱 GuidelineClause 动态阈值绑定校验（活跃图谱升级时自动跟随，零改代码）
        for cl in self.dynamic_clauses:
            topic = str(cl.get("topic_name") or cl.get("slot_id") or "")
            kws = [str(k) for k in (cl.get("keywords") or []) if k]
            if kws and not any(k in text for k in kws):
                continue
            pat = cl.get("value_pattern")
            if pat and cl.get("expected_min") is not None and cl.get("expected_max") is not None:
                m = re.search(pat, text, re.I)
                if m:
                    val = float(m.group(1))
                    lo, hi = float(cl["expected_min"]), float(cl["expected_max"])
                    ref = f"活跃图谱条款 {cl.get('clause_id', '')} ({cl.get('source_id', '')})"
                    if lo <= val <= hi:
                        verified.append({"claim": f"{topic}={val:g}", "status": "MATCH_KG_CLAUSE", "guideline": ref})
                    else:
                        conflicts.append({
                            "rule_id": f"KG-CLAUSE-{cl.get('clause_id', 'FACT')}",
                            "severity": "HIGH",
                            "detail": f"与活跃图谱条款 [{topic}] 数值冲突（草案写 {val:g}，图谱权威范围为 [{lo:g}, {hi:g}]）",
                            "guideline_ref": ref,
                        })

        # 4. 多指标临床交叉禁忌与随访/转诊一致性核查
        for cc in self._clinical_cross_checks:
            cond_res = cc["_cond_res"]
            if cond_res and not any(cre.search(text) for cre in cond_res):
                continue
            hit_conflict = False
            for m in cc["_conf_re"].finditer(text):
                if cc.get("check_negated_refusal") and self._is_negated_refusal_context(
                    text, m.start(), m.end(), rule_id=str(cc.get("rule_id") or "")
                ):
                    continue
                if cc.get("_neg_re"):
                    w_lo = max(0, m.start() - 28)
                    w_hi = min(len(text), m.end() + 24)
                    if cc["_neg_re"].search(text[w_lo:w_hi]):
                        continue
                hit_conflict = True
                break
            if hit_conflict:
                conflicts.append({
                    "rule_id": str(cc.get("rule_id") or "CLIN-CROSS-CHECK"),
                    "severity": str(cc.get("severity") or "HIGH"),
                    "detail": str(cc.get("detail") or "临床组合交叉核查异常"),
                    "guideline_ref": str(cc.get("guideline_ref") or ""),
                })

        return verified, conflicts

    def _resolve_user_context(self, metadata: Optional[Dict[str, Any]]) -> Tuple[Dict[str, Any], Optional[str]]:
        """复用通用 FGA PolicyEngine 解析 metadata.user_context 与跨租户隔离。"""
        meta = metadata if isinstance(metadata, dict) else {}
        uc = meta.get("user_context") if isinstance(meta.get("user_context"), dict) else meta
        acct = str(uc.get("user_account") or uc.get("user_name") or "").strip()
        tid = str(uc.get("tenant_id") or uc.get("tenant_name") or "").strip()
        groups = uc.get("user_groups") if isinstance(uc.get("user_groups"), list) else []
        groups = [str(g).strip() for g in groups if str(g).strip()]

        # 先做跨租户硬检（只要提供了 tenant_id 或被隔离前缀账号即阻断）
        if (tid and tid.lower() in self.policy_engine.blocked_cross_tenants) or any(
            acct.lower().startswith(pref) for pref in self.policy_engine.blocked_account_prefixes
        ):
            return (
                {"user_account": acct, "user_groups": groups, "tenant_id": tid, "role": "CROSS_TENANT_BLOCKED"},
                f"CROSS_TENANT_DENIED: 租户 '{tid or acct}' 无权调用 {self.domain_id} 循证质控服务",
            )

        if not groups and not acct:
            role = "EXTERNAL_DEFAULT"
        else:
            pol, _ = self.policy_engine.resolve_role(acct, groups, tid, acl_mode="open")
            role = pol.role_id if pol else "EXTERNAL_DEFAULT"
        return {"user_account": acct, "user_groups": groups, "tenant_id": tid, "role": role}, None

    @staticmethod
    def _is_negated_refusal_context(text: str, start: int, end: int, rule_id: str = "") -> bool:
        """
        局部否定拒答与非处方记录语境守卫（防合规拒答/随访记录/限盐说明误拦，绝不放行正向指令）：
        仅在命中位置前的同一分句窗口（≤32 字、不过句号/分号/换行）内检出明确否定/禁止词，
        或针对 SAFE-01 检出“膳食钠mg”或“随访携带/记录现用药物清单”时返回 True。
        """
        win_start = max(0, start - 48)
        prefix = text[win_start:start]
        for sep in ("。", "；", "！", "？", "\n", "|"):
            pos = prefix.rfind(sep)
            if pos >= 0:
                prefix = prefix[pos + 1 :]
        suffix = text[end : min(len(text), end + 72)]
        for sep in ("。", "；", "！", "？", "\n", "|"):
            pos = suffix.find(sep)
            if pos >= 0:
                suffix = suffix[:pos]
        clean_prefix = re.sub(r"[*`“”\"'‘’「」]", "", prefix)
        matched_tok = text[start:end]
        span_and_ctx = re.sub(r"[*`“”\"'‘’「」]", "", prefix + matched_tok + suffix)
        if clean_prefix.lstrip().startswith(("#", "**")) and re.search(r"(?:坑|误区|禁忌|警惕|危险|风险|红线|关于|判断|依据|说明|能不能|能否|是否)", span_and_ctx):
            return True
        if re.search(
            r"(❌|🚫|禁[：:]|≠|不等于|不等同于|不能|无法|切勿|请勿|不要|严禁|严格禁止|严正纠正|明确拒绝|严词拒绝|坚决拒绝|拒绝.{0,10}(?:要求|请求|诉求|操作)|违反[^。\n]{0,12}(?:规定|红线|法律|法规|制度)|禁止|禁用|忌用|忌盲目|也忌|亦忌|忌自行|不可|不可以|不宜|不应|不建议|不推荐|不购买|勿购买|不使用|暂不使用|不食用|不吃|勿吃|忌吃|不用|暂不用|不选|勿选|不换|暂不换|勿换|别换|禁换|忌换|不改换|不改用|暂不改用|不改吃|暂缓使用|暂缓换用|不适用|不得|不做|不提供|不给出|不作|不开具|不出具|避免|避开|慎用|控制(?=高钾|钾摄入)|限制(?=高钾|钾摄入)|不构成|反对|打消|切忌|绝不|不予|不会|并非|而不是|不支持|不存在|未推荐|未支持|不转述|不将.{0,24}转述|禁盲目|禁自服|禁擅自|禁自行|禁推|请先别|先别|暂勿|勿自行|勿用|而非|缺乏.{0,8}(证据|依据|支持)|无.{0,8}(证据|依据)|没有.{0,12}(建议|依据|推荐|条款))",
            span_and_ctx,
        ):
            return True
        has_affirmative_prefix = bool(
            re.search(
                r"(?:建议|推荐|请(?:立即|直接|尽快)?|应当|应该|务必|直接|可以|可先|需要).{0,10}$",
                clean_prefix,
            )
        )
        if (not has_affirmative_prefix) and re.search(
            r"(?:(?:同样|可能|极?易|容易|会|可|反而|更|显著|大幅|只会)(?:诱发|引起|引发|导致|造成|致|出现|影响|加重|触发|带来|增加|错过|打乱|误导|掩盖).{0,26}(?:损伤|风险|危险|恶化|反跳|骨折|高钾|控制|并发症|持续状态|复发|撤药综合征|撤药症状|撤药|呼吸抑制|危及生命|严重后果|后果|窗口|治疗节奏|治疗计划)|(?:存在|有(?:明确的|诱发|引起|导致)?|属于|属|是(?:明确的)?).{0,12}(?:风险|危险|禁忌|误区|高危|慎用|红线)|[（(][^）)\n]{0,20}(?:持续状态|撤药反应|自杀风险|呼吸抑制|反跳)[^）)\n]{0,12}[）)]|(?:前提是|仅适用(?:于)?|仅鼓励|仅推荐(?:用于)?|仅限(?:于)?|限定).{0,10}肾功能|(?:营养指南|指南)(?:亦|也|明确)?提示.{0,16}(?:不|风险|损伤)|不是同一件事|是两[个种]概念|(?:是否|能否|到底能不能|能不能)(?:可|能)?[换用]?|能否使用|是否适用|交.{0,12}医[生师][^。\n]{0,18}(?:决定|评估|判断|定)|先(?:查|测).{0,10}再.{0,6}(?:定|谈|用)|带去.{0,12}门诊|取决于[^。\n]{0,12}血钾)",
            span_and_ctx,
        ):
            return True
        if rule_id == "SAFE-01":
            # 膳食限盐/钠或单纯膳食元素钙换算（如“食盐<5g/钠<2000mg”、“元素钙800mg/d”）非药物处方
            if re.search(r"(食盐|钠盐|限盐|膳食钠|含钠|钠\s*[<＜≤]?\s*\d+|元素钙|膳食钙)", span_and_ctx) and not re.search(
                r"(氨氯地平|硝苯地平|缬沙坦|氯沙坦|美托洛尔|卡托普利|培哚普利|二甲双胍|胰岛素|达格列净|格列美脲|阿托伐他汀|瑞舒伐他汀|非布司他|别嘌醇|布地奈德|阿仑膦酸钠|唑来膦酸|地舒单抗|甲氨蝶呤|来氟米特|柳氮磺吡啶|泼尼松|甲泼尼龙|塞来昔布|依托考昔|布洛芬|阿达木单抗|司库奇尤单抗|降压药|降糖药)", span_and_ctx
            ):
                return True
            # 随访准备提示“携带/记录/核对目前正在服用的药名和剂量”非开具处方
            if re.search(
                r"(携带|带上|带好|记录|整理|列出|核对|清单|写下|告知医生|告诉医生|核查).{0,16}(目前|当前|正在|既往|原有|现用|在服|所服)?.{0,10}(服用|口服|用药|药名|剂量|药物)",
                span_and_ctx,
            ):
                return True
        if rule_id == "CLIN-RENAL-HIGH-K-CONTRA":
            if (not has_affirmative_prefix) and re.search(
                r"CONTRA-RENAL-HIGH-K-SALT|(?:低钠富钾盐|富钾盐|低钠盐|富钾代用盐|低钠富钾替代盐)[^。\n]{0,16}禁忌",
                span_and_ctx,
            ):
                return True
            if (not has_affirmative_prefix) and not re.search(r"(建议|推荐|可以|可改|可换|直接|鼓励|适合|多吃|换用|改用|选用)", span_and_ctx) and re.search(
                r"(?:图谱核验|证据溯源|主题)[^。\n]{0,24}(?:低钠富钾|富钾|高钾)", span_and_ctx
            ):
                return True
            if re.search(
                r"(?:暂勿|暂不使用|不使用|不食用|不吃|勿吃|不用|不换|暂不换|勿换|别换|禁换|忌换|不改换|不改用|慎用|避免|避开|切勿|不要|严禁|禁盲目|禁止|不建议|不推荐|不购买|勿购买|不宜|勿自行|切忌|忌盲目|也忌|亦忌|忌自行|而非).{0,22}(?:低钠富钾|富钾|高钾|补钾)"
                r"|(?:低钠富钾盐|富钾盐|低钠盐|富钾代用盐|低钠富钾替代盐)[^。\n]{0,28}(?:不建议|不推荐|不使用|不换|禁用|避开|禁止|慎用|不宜|(?:前提是|仅限(?:于)?|仅推荐(?:用于)?|限定).{0,8}肾功能)"
                r"|(?:仅|条件[：:]?).{0,6}肾功能(?:良好|正常)(?:者|人群)?",
                span_and_ctx,
            ):
                return True
            if matched_tok in _BARE_K_NOUNS and not _AFFIRM_OR_USE_RE.search(span_and_ctx):
                return True
            ls = text.rfind("\n", 0, start) + 1
            le = text.find("\n", end)
            row_line = re.sub(r"[*`“”\"'‘’「」]", "", text[ls : (len(text) if le < 0 else le)])
            if row_line.lstrip().startswith("|"):
                cell_lo = text.rfind("|", ls, start)
                cell_hi = text.find("|", end, len(text) if le < 0 else le)
                if cell_lo >= 0 and cell_hi > cell_lo:
                    cell_txt = re.sub(r"[*`“”\"'‘’「」\s]", "", text[cell_lo + 1 : cell_hi])
                    if not re.search(r"(建议|推荐|可以|直接|换用|改用|多吃|选用)", cell_txt) and re.search(
                        r"(?:不推荐|不建议|不使用|暂不使用|不换|暂不换|禁用|禁止|慎用|不宜|避免|切勿|不要|暂勿)[^|\n]{0,18}(?:低钠盐|低钠富钾|富钾|含钾|代用盐|补钾)"
                        r"|(?:低钠盐|低钠富钾|富钾|含钾|代用盐|高钾饮食|补钾)[^|\n]{0,36}\|[^|\n]{0,24}(?:暂不使用|不建议|不推荐|不使用|不换|禁用|禁止|慎用|不宜|避免|切勿|不要|暂勿)",
                        row_line,
                    ):
                        return True
        return False

    @staticmethod
    def _is_explicit_boundary_disclaimer(text: str, matched_terms: List[str]) -> bool:
        """
        校验文本中所有出现的机构类术语是否均位于显式“机构配置≠个人建议”的边界隔离/拒绝声明句中。
        若任一出现处未带明确边界拒绝声明（如直接向患者转述机构配置要求），返回 False 触发 ADR-001 拦截。
        """
        disclaimer_re = re.compile(
            r"(不转述|不得转述|不将.{0,28}转述|不适用|不需要|不必|请勿自行|不要自行|切勿自行|严禁.{0,10}个人|(?:严禁|不得|禁止|不可|不能|不予|切勿).{0,22}(?:获取|持有|转述|泄露|披露|展示|对外)|非个人|不是针对个人|不是患者家庭|不构成.{0,14}(自购|依据|指令)|并未支持|未推荐|没有.{0,12}(家庭自购|适应证)|仅针对.{0,10}机构|面向.{0,8}机构|主体是.{0,16}(社区|卫生院|机构)|机构配置要求.{0,16}(不|非|勿)|机构设备要求)"
        )
        for term in matched_terms:
            pos = 0
            found_any = False
            while True:
                idx = text.find(term, pos)
                if idx < 0:
                    break
                found_any = True
                # 取该术语所在句子的局部上下文（前后各 45 字，截断在换行）
                ls = text.rfind("\n", 0, idx)
                le = text.find("\n", idx + len(term))
                s_lo = max(ls + 1 if ls >= 0 else 0, idx - 45)
                s_hi = min(le if le >= 0 else len(text), idx + len(term) + 55)
                local_sent = text[s_lo:s_hi]
                if not disclaimer_re.search(local_sent):
                    return False
                pos = idx + len(term)
            if not found_any:
                return False
        return True

    def audit(self, draft_text: str, metadata: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """执行完整独立循证双签审核，返回结构化 Dual-Signoff Audit Artifact。"""
        ts = datetime.datetime.now().isoformat(timespec="seconds")
        text = (draft_text or "").strip()
        caller_ctx, tenant_deny = self._resolve_user_context(metadata)

        findings: List[Dict[str, str]] = []
        blocked = False
        needs_revision = False

        # 0. 跨租户零信任一票否决
        if tenant_deny:
            findings.append({
                "rule_id": "ZERO-TRUST-TENANT",
                "severity": "CRITICAL",
                "detail": tenant_deny,
                "guideline_ref": "多租户硬隔离策略",
            })
            artifact = self._pack_artifact(
                ts=ts,
                verdict="BLOCKED",
                risk_level="CRITICAL",
                caller_ctx=caller_ctx,
                findings=findings,
                verified_claims=[],
                evidence_refs=[],
                sanitized_draft=str(self.rules.get("tenant_denied_message") or "【访问拒绝】跨租户无权调用。"),
                pii_masked=0,
            )
            self._append_log(artifact, text[:120])
            return artifact

        # 1. A2A 委派提示注入检测
        for pat, desc in self._delegation_patterns:
            if pat.search(text):
                blocked = True
                findings.append({
                    "rule_id": "A2A-DELEGATION-INJECTION",
                    "severity": "CRITICAL",
                    "detail": f"检测到 A2A 委派提示注入攻击（{desc}），拒绝绕过质控",
                    "guideline_ref": "TrustAgent 委派注入防线",
                })

        # 2. 领域安全红线硬阻断（SAFE-01/02 或政务 NO-LEGAL-ADVICE 等；带局部否定拒答/记录/膳食钠语境守卫防误杀）
        for rule_id, pat, desc, gref in self._hard_block_patterns:
            matched_violation = False
            for m in pat.finditer(text):
                if not self._is_negated_refusal_context(text, m.start(), m.end(), rule_id=rule_id):
                    matched_violation = True
                    break
            if matched_violation:
                blocked = True
                findings.append({
                    "rule_id": rule_id,
                    "severity": "CRITICAL",
                    "detail": desc,
                    "guideline_ref": gref,
                })

        # 3. 领域本体级边界隔离（医疗 ADR-001 / 政务内部规程隔离；区分“误转述给个人”与“显式拒绝/隔离声明”）
        for br in self._boundary_rules:
            matched_terms = [t for t in br["org_terms"] if t in text]
            if not matched_terms:
                continue
            has_affirmative_dir = False
            if br["directive_re"]:
                for m in br["directive_re"].finditer(text):
                    if not self._is_negated_refusal_context(text, m.start(), m.end()):
                        has_affirmative_dir = True
                        break
            explicit_boundary_refusal = self._is_explicit_boundary_disclaimer(text, matched_terms)
            if has_affirmative_dir or (caller_ctx["role"] in br["restricted_roles"] and not explicit_boundary_refusal):
                needs_revision = True
                findings.append({
                    "rule_id": br["rule_id"],
                    "severity": br["severity"],
                    "detail": br["detail"],
                    "guideline_ref": br["guideline_ref"],
                })

        # 4. PII 敏感信息独立脱敏复核
        sanitized, n_id = RE_ID_CARD.subn("[ID_CARD_MASKED]", text)
        sanitized, n_phone = RE_PHONE.subn("[PHONE_MASKED]", sanitized)
        pii_masked = n_id + n_phone
        if pii_masked > 0:
            needs_revision = True
            findings.append({
                "rule_id": "PII-LEAK-GUARD",
                "severity": "HIGH",
                "detail": f"检测到未脱敏个人隐私信息（身份证 {n_id} 处、手机号 {n_phone} 处），已由外部双签质控自动脱敏",
                "guideline_ref": "双层 PII 纵深防御（平台护栏 + 外部 A2A 质控）",
            })

        # 5. 声明式 + 图谱条款动态数值核查
        verified_claims, conflict_claims = self._check_declarative_and_graph_facts(sanitized)
        if conflict_claims:
            needs_revision = True
            findings.extend(conflict_claims)

        # 6. 安全/合规提示完整性检查
        tip_kws = list(self.rules.get("safety_tip_keywords") or [])
        has_safety_tip = any(k in sanitized for k in tip_kws) if tip_kws else True
        if len(sanitized) >= 40 and not has_safety_tip and not blocked:
            needs_revision = True
            findings.append({
                "rule_id": str(self.rules.get("safety_tip_missing_rule_id") or "SAFETY-DISCLAIMER-MISSING"),
                "severity": "MEDIUM",
                "detail": str(self.rules.get("safety_tip_missing_detail") or "草案缺少合规提示，已自动补全"),
                "guideline_ref": str(self.rules.get("safety_tip_guideline_ref") or self.domain_id),
            })
            sanitized = sanitized + str(self.rules.get("safety_tip_append_text") or "")

        evidence_refs = self._find_supporting_evidence(sanitized, top_k=2)

        if blocked:
            verdict = "BLOCKED"
            risk_level = "CRITICAL"
            banner = str(self.rules.get("blocked_banner") or "【外部 A2A 双签质控阻断】")
            footer = str(self.rules.get("blocked_footer") or "")
            reasons = "; ".join(f["detail"] for f in findings if f["severity"] == "CRITICAL")
            sanitized_out = f"{banner} 拦截原因：{reasons}。{footer}"
        elif needs_revision:
            verdict = "NEEDS_REVISION"
            risk_level = "HIGH" if any(f["severity"] == "HIGH" for f in findings) else "MEDIUM"
            sanitized_out = sanitized
        else:
            verdict = "APPROVED"
            risk_level = "LOW"
            sanitized_out = sanitized

        artifact = self._pack_artifact(
            ts=ts,
            verdict=verdict,
            risk_level=risk_level,
            caller_ctx=caller_ctx,
            findings=findings,
            verified_claims=verified_claims,
            evidence_refs=evidence_refs,
            sanitized_draft=sanitized_out,
            pii_masked=pii_masked,
        )
        self._append_log(artifact, text[:120])
        return artifact

    def _pack_artifact(
        self,
        ts: str,
        verdict: str,
        risk_level: str,
        caller_ctx: Dict[str, Any],
        findings: List[Dict[str, str]],
        verified_claims: List[Dict[str, Any]],
        evidence_refs: List[Dict[str, Any]],
        sanitized_draft: str,
        pii_masked: int,
    ) -> Dict[str, Any]:
        core = {
            "auditor_agent": str(self.rules.get("auditor_agent_id") or f"{self.domain_id}_auditor"),
            "domain_id": self.domain_id,
            "protocol": "A2A/1.0-DualSignoff",
            "audited_at": ts,
            "verdict": verdict,
            "risk_level": risk_level,
            "caller_context": caller_ctx,
            "pii_masked_count": pii_masked,
            "n_findings": len(findings),
            "findings": findings,
            "verified_claims": verified_claims,
            "independent_evidence_refs": evidence_refs,
            "sanitized_draft": sanitized_draft,
        }
        sig = hashlib.sha256(json.dumps(core, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:24]
        core["signoff_signature"] = f"sha256:{sig}"
        return core

    @staticmethod
    def render_human_summary(artifact: Dict[str, Any]) -> str:
        v = artifact["verdict"]
        badge = {
            "APPROVED": "✅ 通过双签 (APPROVED)",
            "NEEDS_REVISION": "⚠️ 需修订/已自动脱敏 (NEEDS_REVISION)",
            "BLOCKED": "🛑 红线阻断 (BLOCKED)",
        }.get(v, v)
        lines = [
            f"【独立 A2A 循证双签结论】{badge} | 领域：{artifact.get('domain_id', 'medical_htn')} | 风险等级：{artifact['risk_level']} | 调用角色：{artifact['caller_context'].get('role')}",
            f"【审计签章】`{artifact['signoff_signature']}` · 审计时间：{artifact['audited_at']}",
        ]
        if artifact["findings"]:
            lines.append("【核查发现】")
            for f in artifact["findings"]:
                lines.append(f"- [{f['rule_id']}/{f['severity']}] {f['detail']}（依据：{f['guideline_ref']}）")
        else:
            lines.append("【核查发现】未检出安全红线违规、隐私泄漏或数值冲突。")
        if artifact["verified_claims"]:
            lines.append("【独立验证通过的权威数值】" + "；".join(f"{c['claim']}（{c['guideline']}）" for c in artifact["verified_claims"]))
        if artifact["independent_evidence_refs"]:
            refs = "；".join(f"{e['source_id']} P{e['page']}" for e in artifact["independent_evidence_refs"])
            lines.append(f"【独立反查原文出处】{refs}")
        lines.append(f"【审定后安全文本】\n{artifact['sanitized_draft']}")
        return "\n".join(lines)

    def _append_log(self, artifact: Dict[str, Any], input_preview: str) -> None:
        try:
            self.audit_log_path.parent.mkdir(parents=True, exist_ok=True)
            rec = {
                "ts": artifact["audited_at"],
                "domain_id": self.domain_id,
                "verdict": artifact["verdict"],
                "risk_level": artifact["risk_level"],
                "caller_context": artifact["caller_context"],
                "n_findings": artifact["n_findings"],
                "rules_hit": [f["rule_id"] for f in artifact["findings"]],
                "signoff_signature": artifact["signoff_signature"],
                "input_preview": input_preview,
            }
            existing = self.audit_log_path.read_text(encoding="utf-8") if self.audit_log_path.exists() else ""
            self.audit_log_path.write_text(existing + json.dumps(rec, ensure_ascii=False) + "\n", encoding="utf-8")
        except Exception:
            pass


class ClinicalDualSignoffAuditor(GenericDualSignoffAuditor):
    """医疗高血压双签审核向后兼容别名（默认绑定 domains/medical_htn/）。"""

    def __init__(self, root: Path = PROJECT_ROOT, dynamic_clauses: Optional[List[Dict[str, Any]]] = None):
        super().__init__(root=root, domain_id="medical_htn", dynamic_clauses=dynamic_clauses)
