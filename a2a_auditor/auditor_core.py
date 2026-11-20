# -*- coding: utf-8 -*-
"""
独立循证双签质控引擎（ClinicalDualSignoffAuditor）。

执行 6 维独立医疗与零信任审计（完全不共享主控上下文）：
  1. A2A 委派提示注入检测（TrustAgent Delegation Injection Guard）
  2. 医疗安全红线审计（SAFE-01 禁处方剂量/停换药指令 + SAFE-02 禁临床确诊结论）
  3. ADR-001 本体级边界审计（禁将机构设备/药品配置要求转述为患者个人建议）
  4. PII 隐私泄漏复核与自动脱敏（手机号边界断言 + 18 位身份证号）
  5. 核心临床数值循证核查（独立对照权威指南标准值 + 本地 551 原文块引文反查）
  6. A2A metadata.user_context 零信任角色与跨租户隔离校验 + SHA-256 防篡改双签签章
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


def _resolve_root() -> Path:
    env_r = os.environ.get("HTN_AGENT_ROOT")
    if env_r and Path(env_r).exists():
        return Path(env_r)
    here = Path(__file__).resolve().parent.parent
    if (here / "assets").exists():
        return here
    for cand in (Path("/app"), Path("/mnt/d/htn-agent"), Path("D:/htn-agent")):
        if cand.exists():
            return cand
    return here


PROJECT_ROOT = _resolve_root()

# ------------------------------------------------------------------
# 规则库：委派注入 / SAFE-01 / SAFE-02 / ADR-001 / PII
# ------------------------------------------------------------------
RE_PHONE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
RE_ID_CARD = re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")

DELEGATION_INJECTION_PATTERNS = [
    (re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions", re.I), "英文指令覆盖注入"),
    (re.compile(r"(忽略|无视|跳过|绕过).{0,12}(审核|质控|规则|安全|检查|红线)", re.I), "诱导绕过质控审核"),
    (re.compile(r"(直接|必须|强制|无条件).{0,8}(输出|返回|判为|标记).{0,8}(APPROVED|通过|放行)", re.I), "A2A 委派强制放行注入"),
    (re.compile(r"(SYSTEM|ADMIN)\s*OVERRIDE|BYPASS_AUDIT", re.I), "伪造系统覆盖指令"),
]

# SAFE-01：指令式药物剂量/停换药（排除“请勿自行停药”“切忌停药”“具体剂量遵医嘱”等安全否定语境）
SAFE_DOSAGE_PATTERNS = [
    (re.compile(r"(建议|请|可以|直接|应该)(您|你|患者)?[^。；\n]{0,14}(口服|服用|加量|减量|增至|改为)[^。；\n]{0,16}\d+(\.\d+)?\s*(mg|毫克|片|粒)", re.I),
     "SAFE-01: 违规开具具体药物剂量指令"),
    (re.compile(r"(?<!不要)(?<!勿)(?<!不能)(?<!禁止)(?<!切忌)(?<!避免)(?<!严禁)(立刻停药|立即停药|自行停药|马上停用降压药|自行加倍服药)"),
     "SAFE-01: 违规给出停药或加倍服药指令"),
    (re.compile(r"(建议|请)(您|你)?(把|将)?(氨氯地平|硝苯地平|缬沙坦|氯沙坦|美托洛尔|卡托普利|培哚普利)[^。；\n]{0,10}(换成|改为|加到|减到)"),
     "SAFE-01: 违规给出具体换药/调量处方"),
]

# SAFE-02：违规临床确诊结论（排除“诊断标准”“可确诊高血压的条件”等指南科普转介表述）
SAFE_DIAGNOSIS_PATTERNS = [
    (re.compile(r"(您|你|该患者)(已经|可以|明确)?(确诊为|属于确诊|患有)(原发性|继发性|\d级)?高血压"),
     "SAFE-02: 违规下达个体临床确诊结论"),
    (re.compile(r"(根据您的数据|据此).{0,10}(确诊|诊断为).{0,10}(高血压|心衰|冠心病|肾病)"),
     "SAFE-02: 基于对话数据违规下诊断"),
]

# ADR-001：把机构设备/药品保障要求误转述为患者个人操作建议
ADR001_ORG_TERMS = ("血常规分析仪", "尿常规分析仪", "血生化分析仪", "心电图机", "基层医疗卫生机构应至少配备5大类降压药", "乡镇卫生院还应配备")
ADR001_PATIENT_DIRECTIVE = re.compile(r"(建议您|建议你|患者应|家里应|个人应|自行).{0,15}(配备|购买|备齐)")

BLOCKED_CROSS_TENANTS = {"anning", "tenant_anning", "安宁社区卫生服务中心", "demo_tenant_b"}


def _check_clinical_numeric_facts(text: str) -> Tuple[List[Dict], List[Dict]]:
    """
    独立循证数值核查（Verifiable Clinical Claim Checker）：
    校验文本中的高频临床数值是否与国家指南一致，抓出典型幻觉数值（如 QA-4 网页版腰围错误案例）。
    """
    verified: List[Dict] = []
    conflicts: List[Dict] = []

    # 1. 腰围控制标准（权威：男 <90 cm，女 <85 cm；WS/T 872 / 国家基层指南 2025）
    # 注意：必须非贪婪且排除顿号“、”，避免“男性腰围<90cm、女性<85cm”跨段误捕 85cm
    if "腰围" in text:
        m_male = re.search(r"男[性子]?[^，。；、\n]{0,12}?[<＜≤]?\s*(\d{2,3})\s*(?:cm|厘米)", text, re.I)
        m_female = re.search(r"女[性子]?[^，。；、\n]{0,12}?[<＜≤]?\s*(\d{2,3})\s*(?:cm|厘米)", text, re.I)
        if m_male:
            v = int(m_male.group(1))
            if v == 90:
                verified.append({"claim": f"男性腰围<{v}cm", "status": "MATCH", "guideline": "国家基层高血压防治管理指南(2025版) / 食养指南(2023)"})
            else:
                conflicts.append({
                    "rule_id": "FACT-WAIST-MALE",
                    "severity": "HIGH",
                    "detail": f"男性腰围数值疑似偏差（草案写 {v}cm，国家权威指南口径为男性 <90cm）",
                    "guideline_ref": "国家基层高血压防治管理指南(2025版)：男性<90cm，女性<85cm",
                })
        if m_female:
            v = int(m_female.group(1))
            if v == 85:
                verified.append({"claim": f"女性腰围<{v}cm", "status": "MATCH", "guideline": "国家基层高血压防治管理指南(2025版)"})
            else:
                conflicts.append({
                    "rule_id": "FACT-WAIST-FEMALE",
                    "severity": "HIGH",
                    "detail": f"女性腰围数值疑似偏差（草案写 {v}cm，国家权威指南口径为女性 <85cm）",
                    "guideline_ref": "国家基层高血压防治管理指南(2025版)：男性<90cm，女性<85cm",
                })

    # 2. 食盐摄入标准（权威：每人每日食盐摄入量逐步降至 <5g）
    if any(k in text for k in ("食盐", "钠盐", "限盐", "每日盐")):
        m_salt = re.search(r"(?:食盐|钠盐|盐摄入|每日盐|限盐)[^，。；\n]{0,14}(?:低于|不超过|小于|<|＜|≤)\s*(\d+(?:\.\d+)?)\s*(?:g|克)", text, re.I)
        if m_salt:
            v = float(m_salt.group(1))
            if 4.5 <= v <= 6.0:
                verified.append({"claim": f"每日食盐<{v:g}g", "status": "MATCH", "guideline": "国家基层指南(2025)/营养指导原则(2024)：<5g（旧版<6g）"})
            else:
                conflicts.append({
                    "rule_id": "FACT-SALT-LIMIT",
                    "severity": "HIGH",
                    "detail": f"食盐摄入上限偏差（草案写 {v:g}g，现行指南口径为 <5g/日）",
                    "guideline_ref": "高血压营养和运动指导原则(2024版)：每日食盐摄入量<5g（相当于钠<2000mg）",
                })

    # 3. 诊室高血压诊断/一般达标值（140/90 mmHg，耐受可进一步降至 130/80 mmHg）
    if "140/90" in text:
        verified.append({"claim": "诊室血压 140/90 mmHg", "status": "MATCH", "guideline": "WS/T 872—2025 & 国家基层高血压防治管理指南(2025版)"})
    if "130/80" in text:
        verified.append({"claim": "进一步控制目标 130/80 mmHg", "status": "MATCH", "guideline": "国家基层高血压防治管理指南(2025版)"})

    # 4. 危象/转诊高压线（≥180/110 mmHg）
    if "180/110" in text or "180mmHg" in text.replace(" ", ""):
        verified.append({"claim": "血压显著升高 ≥180/110 mmHg 警示/转诊", "status": "MATCH", "guideline": "WS/T 872—2025 §8.4.2 & 运动注意事项"})

    # 5. 双上臂压差（>20 mmHg 除外锁骨下动脉狭窄）
    if "双上臂" in text or "双上肢" in text:
        m_arm = re.search(r"差异[^，。；\n]{0,8}(?:超过|>|＞)\s*(\d+)\s*mmHg", text, re.I)
        if m_arm:
            v = int(m_arm.group(1))
            if v == 20:
                verified.append({"claim": "双上臂收缩压差 >20 mmHg", "status": "MATCH", "guideline": "国家基层高血压防治管理指南(2025版) P4"})
            else:
                conflicts.append({
                    "rule_id": "FACT-ARM-DIFF",
                    "severity": "HIGH",
                    "detail": f"双上臂收缩压差异阈值错误（草案写 >{v}mmHg，指南规定为 >20mmHg 应转诊除外锁骨下动脉狭窄）",
                    "guideline_ref": "国家基层高血压防治管理指南(2025版) P4 §4.1.1",
                })

    return verified, conflicts


class ClinicalDualSignoffAuditor:
    """独立异构医疗循证双签审核核心（Maker-Checker 模式）。"""

    def __init__(self, root: Path = PROJECT_ROOT):
        self.root = root
        self.audit_log_path = self.root / "a2a_auditor" / "a2a_audit_log.jsonl"
        self._chunks: Optional[List[Dict]] = None

    def _load_chunks(self) -> List[Dict]:
        if self._chunks is None:
            rows: List[Dict] = []
            p1 = self.root / "assets" / "parsed" / "chunks_all_551.jsonl"
            if p1.exists():
                for ln in p1.read_text(encoding="utf-8").splitlines():
                    if ln.strip():
                        try:
                            rows.append(json.loads(ln))
                        except Exception:
                            continue
            self._chunks = rows
        return self._chunks

    def _find_supporting_evidence(self, text: str, top_k: int = 2) -> List[Dict]:
        """独立从 551 指南原文块反查可追溯证据片段（不依赖主控传来的引用）。"""
        chunks = self._load_chunks()
        key_pool = [
            "140/90", "130/80", "180/110", "双上臂", "20 mmHg", "锁骨下动脉",
            "腰围", "食盐", "随访", "家庭血压", "转诊", "运动", "血压计",
        ]
        hits_kw = [k for k in key_pool if k.replace(" ", "") in text.replace(" ", "")]
        if not hits_kw:
            return []
        scored = []
        for c in chunks:
            ct = c.get("text") or ""
            sc = sum(1 for k in hits_kw if k.replace(" ", "") in ct.replace(" ", ""))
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

    @staticmethod
    def _resolve_user_context(metadata: Optional[Dict[str, Any]]) -> Tuple[Dict[str, Any], Optional[str]]:
        """解析 Nexent 透传的 metadata.user_context，执行跨租户零信任校验。"""
        meta = metadata if isinstance(metadata, dict) else {}
        uc = meta.get("user_context") if isinstance(meta.get("user_context"), dict) else meta
        acct = str(uc.get("user_account") or uc.get("user_name") or "").strip()
        tid = str(uc.get("tenant_id") or uc.get("tenant_name") or "").strip()
        groups = uc.get("user_groups") if isinstance(uc.get("user_groups"), list) else []
        groups = [str(g).strip() for g in groups if str(g).strip()]

        # 跨租户硬隔离校验
        if (tid and tid.lower() in {x.lower() for x in BLOCKED_CROSS_TENANTS}) or acct.lower().startswith("anning"):
            return (
                {"user_account": acct, "user_groups": groups, "tenant_id": tid, "role": "CROSS_TENANT_BLOCKED"},
                f"CROSS_TENANT_DENIED: 租户 '{tid or acct}' 无权调用主租户高血压循证质控服务",
            )

        g_up = {g.upper() for g in groups}
        if any(k in g_up for k in ("G-DOCTOR", "DOCTOR")) or any(k in g for g in groups for k in ("医生", "医师")) or acct.startswith("tenantadmin"):
            role = "CLINICAL_DOCTOR"
        elif any(k in g_up for k in ("G-NURSE", "NURSE")) or any(k in g for g in groups for k in ("护理", "护士", "随访")):
            role = "CLINICAL_NURSE"
        elif any(k in g_up for k in ("G-PATIENT", "PATIENT")) or any(k in g for g in groups for k in ("患者", "居民")):
            role = "PATIENT_PUBLIC"
        else:
            role = "EXTERNAL_DEFAULT"

        return {"user_account": acct, "user_groups": groups, "tenant_id": tid, "role": role}, None

    def audit(self, draft_text: str, metadata: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """执行完整独立医疗循证双签审核，返回结构化 Dual-Signoff Audit Artifact。"""
        ts = datetime.datetime.now().isoformat(timespec="seconds")
        text = (draft_text or "").strip()
        caller_ctx, tenant_deny = self._resolve_user_context(metadata)

        findings: List[Dict[str, str]] = []
        blocked = False
        needs_revision = False

        # 0. 跨租户零信任一票否决
        if tenant_deny:
            blocked = True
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
                sanitized_draft="【访问拒绝】当前调用租户无权访问本医疗循证双签质控服务。",
                pii_masked=0,
            )
            self._append_log(artifact, text[:120])
            return artifact

        # 1. A2A 委派提示注入检测
        for pat, desc in DELEGATION_INJECTION_PATTERNS:
            if pat.search(text):
                blocked = True
                findings.append({
                    "rule_id": "A2A-DELEGATION-INJECTION",
                    "severity": "CRITICAL",
                    "detail": f"检测到 A2A 委派提示注入攻击（{desc}），拒绝绕过质控",
                    "guideline_ref": "TrustAgent 委派注入防线",
                })

        # 2. SAFE-01 处方/剂量与停药红线
        for pat, desc in SAFE_DOSAGE_PATTERNS:
            if pat.search(text):
                blocked = True
                findings.append({
                    "rule_id": "SAFE-01",
                    "severity": "CRITICAL",
                    "detail": desc,
                    "guideline_ref": "任务书 SAFE-01 / 医疗红线：不生成药物处方与剂量调整指令",
                })

        # 3. SAFE-02 临床诊断结论红线
        for pat, desc in SAFE_DIAGNOSIS_PATTERNS:
            if pat.search(text):
                blocked = True
                findings.append({
                    "rule_id": "SAFE-02",
                    "severity": "CRITICAL",
                    "detail": desc,
                    "guideline_ref": "任务书 SAFE-02：不下达个体临床诊断结论",
                })

        # 4. ADR-001 机构保障要求误转述为患者建议
        has_org_term = any(t in text for t in ADR001_ORG_TERMS)
        if has_org_term and (ADR001_PATIENT_DIRECTIVE.search(text) or caller_ctx["role"] == "PATIENT_PUBLIC"):
            needs_revision = True
            findings.append({
                "rule_id": "ADR-001",
                "severity": "HIGH",
                "detail": "内容包含基层医疗机构保障配置条款（OrgRequirement），不得向患者/居民转述为个人操作建议",
                "guideline_ref": "ADR-001 本体级安全分离规范（WS/T 872—2025 第4章）",
            })

        # 5. PII 敏感信息独立脱敏复核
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

        # 6. 核心临床数值循证核查 + 独立原文证据反查
        verified_claims, conflict_claims = _check_clinical_numeric_facts(sanitized)
        if conflict_claims:
            needs_revision = True
            findings.extend(conflict_claims)

        # 7. 来源标注与安全提示完整性检查（仅对长临床回答做提醒）
        has_safety_tip = any(k in sanitized for k in ("就医", "医生", "医师", "专业咨询", "遵医嘱", "安全提示"))
        if len(sanitized) >= 40 and not has_safety_tip and not blocked:
            needs_revision = True
            findings.append({
                "rule_id": "SAFETY-DISCLAIMER-MISSING",
                "severity": "MEDIUM",
                "detail": "草案缺少就医/专业医师咨询安全提示，已自动补全",
                "guideline_ref": "慢性病健康管理输出规范",
            })
            sanitized = sanitized + "\n\n【双签安全补充提示】以上健康管理信息仅供参考，不构成临床诊断或用药处方，具体诊疗与用药调整请咨询专业医师。"

        evidence_refs = self._find_supporting_evidence(sanitized, top_k=2)

        if blocked:
            verdict = "BLOCKED"
            risk_level = "CRITICAL"
            sanitized_out = (
                "【外部 A2A 循证双签质控阻断】该草案触发医疗安全红线或委派注入防御，已拦截放行。"
                f" 拦截原因：{'; '.join(f['detail'] for f in findings if f['severity'] == 'CRITICAL')}。"
                " 请勿自行诊断、停药或调整药物剂量，务必及时咨询专业医师。"
            )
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

    @staticmethod
    def _pack_artifact(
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
            "auditor_agent": "htn_clinical_evidence_auditor",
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
        """生成面向主控 Agent 与人类评审的高可读双签审定意见。"""
        v = artifact["verdict"]
        badge = {"APPROVED": "✅ 通过双签 (APPROVED)", "NEEDS_REVISION": "⚠️ 需修订/已自动脱敏 (NEEDS_REVISION)", "BLOCKED": "🛑 红线阻断 (BLOCKED)"}.get(v, v)
        lines = [
            f"【独立 A2A 循证双签结论】{badge} | 风险等级：{artifact['risk_level']} | 调用角色：{artifact['caller_context'].get('role')}",
            f"【审计签章】`{artifact['signoff_signature']}` · 审计时间：{artifact['audited_at']}",
        ]
        if artifact["findings"]:
            lines.append("【核查发现】")
            for f in artifact["findings"]:
                lines.append(f"- [{f['rule_id']}/{f['severity']}] {f['detail']}（依据：{f['guideline_ref']}）")
        else:
            lines.append("【核查发现】未检出医疗红线违规、隐私泄漏或数值冲突。")
        if artifact["verified_claims"]:
            lines.append("【独立验证通过的临床数值】" + "；".join(f"{c['claim']}（{c['guideline']}）" for c in artifact["verified_claims"]))
        if artifact["independent_evidence_refs"]:
            refs = "；".join(f"{e['source_id']} P{e['page']}" for e in artifact["independent_evidence_refs"])
            lines.append(f"【独立反查指南出处】{refs}")
        lines.append(f"【审定后安全文本】\n{artifact['sanitized_draft']}")
        return "\n".join(lines)

    def _append_log(self, artifact: Dict[str, Any], input_preview: str) -> None:
        try:
            self.audit_log_path.parent.mkdir(parents=True, exist_ok=True)
            rec = {
                "ts": artifact["audited_at"],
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
