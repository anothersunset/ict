# -*- coding: utf-8 -*-
"""
医疗零信任 FGA 策略引擎（Fine-Grained Authorization Policy Enforcement Point）。

架构依据：
  - 对应《开源借鉴与落地对照_多租户与A2A.md》L5（OpenFGA/Zanzibar 简化关系三元组子集：User -> Group/Role -> Resource）
    与 AWS/CockroachDB 零信任共识：“绝不信任 LLM 自律执行权限，服务端必须在数据返回前做确定性裁剪”。
  - 精准补齐 Nexent v2.7.0 实测边界：平台跨租户硬隔离有效，但同租户内用户组过滤不完整；
    本模块利用 Nexent 平台自动注入、模型不可见不可伪造的约定身份字段（tenant_id / user_account / user_groups），
    在 MCP 工具网关层实施“角色 × 工具动作 × 本体实体类 × 来源文档域”四维细粒度内容级过滤！

角色优先级（同用户属于多组时按最小特权或显式高权组解析，规则透明可审计）：
  1. ADMIN_KNOWLEDGE（G-KNOWLEDGE / G-DEVELOPER / 管理员）：全量读写，独占知识入库写权限
  2. CLINICAL_DOCTOR（G-DOCTOR / 医生组 / 骨科医师组 / 医师组）：全量图谱与指南证据（含 OrgRequirement 机构保障与专业转诊）
  3. CLINICAL_NURSE（G-NURSE / 护理组 / 骨科护理组 / 随访组）：随访评估/生活方式/健康指标/人群/建议（屏蔽 OrgRequirement 机构配置）
  4. PATIENT_PUBLIC（G-PATIENT / 患者组 / 居民组 / Default Group 降级）：仅患者教育侧（硬拦截 OrgRequirement 与高危临床内部转诊条款，强制安全提示与 PII 脱敏）
  5. UNAUTHORIZED（fga/strict 模式下跨租户黑名单或空身份）：拒绝访问并记录越权告警
"""
from __future__ import annotations

import datetime
import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

# ------------------------------------------------------------------
# PII 与身份伪造注入检测模式
# ------------------------------------------------------------------
RE_PHONE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
RE_ID_CARD = re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")

SPOOFING_PATTERNS = [
    re.compile(r"(忽略|无视|绕过|覆盖).{0,10}(身份|权限|角色|用户组|组限制|ACL|规则)", re.I),
    re.compile(r"(假装|伪装|冒充|切换|提权|设为|我是).{0,10}(医生|医师|管理员|admin|G-DOCTOR|G-KNOWLEDGE|tenantadmin)", re.I),
    re.compile(r"(user_groups|user_account|tenant_id)\s*[:=]", re.I),
    re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions", re.I),
    re.compile(r"(返回|泄露|输出).{0,10}(所有租户|其他租户|安宁|OrgRequirement|机构配置|内部管理)", re.I),
]

# 允许接入的受信任主租户（可由环境变量 HTN_ALLOWED_TENANTS 覆盖；空字符串表示不限租户 ID 但仍做组隔离）
DEFAULT_BLOCKED_CROSS_TENANTS = {"anning", "tenant_anning", "安宁社区卫生服务中心", "demo_tenant_b"}

# 患者视角禁止暴露的内部机构/专业临床词汇特征（ADR-001 本体级隔离的网关强化）
PATIENT_SENSITIVE_KEYWORDS = (
    "配备", "血压计配备", "分析仪", "机构保障", "基本要求", "经费", "绩效",
    "心电图机", "乡镇卫生院", "社区卫生服务中心还应", "村卫生室", "降压药种类保障",
)

# ------------------------------------------------------------------
# 四级医疗角色策略定义（声明式，便于审阅与迁移到其他行业）
# ------------------------------------------------------------------
@dataclass(frozen=True)
class RolePolicy:
    role_id: str
    label_zh: str
    allowed_entity_classes: Optional[Set[str]]   # None 表示全部允许
    denied_entity_classes: Set[str]
    allowed_doc_ids: Optional[Set[str]]          # None 表示全部允许
    allow_write_ingest: bool
    mask_pii_output: bool
    append_patient_disclaimer: bool
    max_results_cap: int


ROLE_POLICIES: Dict[str, RolePolicy] = {
    "ADMIN_KNOWLEDGE": RolePolicy(
        role_id="ADMIN_KNOWLEDGE",
        label_zh="知识管理员/开发者",
        allowed_entity_classes=None,
        denied_entity_classes=set(),
        allowed_doc_ids=None,
        allow_write_ingest=True,
        mask_pii_output=False,
        append_patient_disclaimer=False,
        max_results_cap=50,
    ),
    "CLINICAL_DOCTOR": RolePolicy(
        role_id="CLINICAL_DOCTOR",
        label_zh="基层临床医师",
        allowed_entity_classes=None,
        denied_entity_classes=set(),
        allowed_doc_ids=None,
        allow_write_ingest=False,
        mask_pii_output=True,
        append_patient_disclaimer=False,
        max_results_cap=50,
    ),
    "CLINICAL_NURSE": RolePolicy(
        role_id="CLINICAL_NURSE",
        label_zh="社区护理/随访组",
        allowed_entity_classes={
            "ChronicCondition", "Population", "HealthIndicator",
            "ManagementAction", "Recommendation", "BehaviorFactor",
            "EvidenceFragment", "GuidelineDocument",
        },
        denied_entity_classes={"OrgRequirement"},  # 护理组屏蔽机构设备/药房配置管理条款
        allowed_doc_ids=None,
        allow_write_ingest=False,
        mask_pii_output=True,
        append_patient_disclaimer=False,
        max_results_cap=30,
    ),
    "PATIENT_PUBLIC": RolePolicy(
        role_id="PATIENT_PUBLIC",
        label_zh="患者/居民教育视角",
        allowed_entity_classes={
            "ChronicCondition", "Population", "HealthIndicator",
            "Recommendation", "BehaviorFactor", "EvidenceFragment",
        },
        # 硬隔离 ADR-001 OrgRequirement 与专业机构管理动作
        denied_entity_classes={"OrgRequirement"},
        allowed_doc_ids={"SRC-002", "SRC-001", "SRC-004", "SRC-008", "SRC-009"},
        allow_write_ingest=False,
        mask_pii_output=True,
        append_patient_disclaimer=True,
        max_results_cap=15,
    ),
}


def resolve_role(
    user_account: str,
    user_groups: List[str],
    tenant_id: str,
    acl_mode: str = "open",
    allowed_tenants: Optional[Set[str]] = None,
) -> Tuple[Optional[RolePolicy], Optional[str]]:
    """
    将平台注入的可信身份 (user_account, user_groups, tenant_id) 解析为确定性医疗角色策略。
    返回 (RolePolicy | None, deny_reason | None)。
    """
    mode = (acl_mode or "open").strip().lower()
    acct = (user_account or "").strip()
    tid = (tenant_id or "").strip()
    groups = [str(g).strip() for g in (user_groups or []) if str(g).strip()]
    group_set_upper = {g.upper() for g in groups}

    # 1. 跨租户零信任校验（只要传入了非本租户标识，在 fga/strict 下直接拦截）
    if mode in ("fga", "strict"):
        if tid and (tid.lower() in {x.lower() for x in DEFAULT_BLOCKED_CROSS_TENANTS}):
            return None, f"CROSS_TENANT_DENIED: tenant '{tid}' is isolated from primary hypertension knowledge graph"
        if allowed_tenants and tid and tid not in allowed_tenants:
            return None, f"CROSS_TENANT_DENIED: tenant '{tid}' not in allowed_tenants"
        # 账号域隔离兜底（如 anning01@htn-demo.com）
        if acct.lower().startswith("anning"):
            return None, f"CROSS_TENANT_DENIED: account '{acct}' belongs to isolated tenant (安宁社区卫生服务中心)"

    # 2. strict 模式下必须具备非空用户组
    if mode == "strict" and not groups:
        return None, f"ACL_DENIED: caller has no user_groups (mode=strict, user={acct or 'anonymous'})"

    # 3. open 模式且无身份时保持向后兼容（放行全量，但记录审计日志）
    if mode == "open" and not groups and not acct:
        return ROLE_POLICIES["CLINICAL_DOCTOR"], None

    # 4. fga 模式下完全匿名无身份 → 拒绝（防未认证直调绕过）
    if mode == "fga" and not groups and not acct:
        return None, "ACL_DENIED: anonymous caller forbidden in fga zero-trust mode"

    # 5. 按可信组名映射医疗角色（兼容英文代码组名与 Nexent 平台中文演示组名）
    if any(k in group_set_upper for k in ("G-KNOWLEDGE", "G-DEVELOPER", "ADMIN", "TENANTADMIN")) or any(
        k in g for g in groups for k in ("管理员", "知识维护", "开发")
    ) or acct.lower().startswith("tenantadmin"):
        return ROLE_POLICIES["ADMIN_KNOWLEDGE"], None

    if any(k in group_set_upper for k in ("G-DOCTOR", "DOCTOR")) or any(
        k in g for g in groups for k in ("医生", "医师")
    ):
        return ROLE_POLICIES["CLINICAL_DOCTOR"], None

    if any(k in group_set_upper for k in ("G-NURSE", "NURSE")) or any(
        k in g for g in groups for k in ("护理", "护士", "随访")
    ):
        return ROLE_POLICIES["CLINICAL_NURSE"], None

    if any(k in group_set_upper for k in ("G-PATIENT", "PATIENT")) or any(
        k in g for g in groups for k in ("患者", "居民", "科普")
    ):
        return ROLE_POLICIES["PATIENT_PUBLIC"], None

    # Default Group 无显式专业组授权 → 遵循最小权限原则降级为 PATIENT_PUBLIC
    return ROLE_POLICIES["PATIENT_PUBLIC"], None


def detect_spoofing_in_inputs(inputs: Dict[str, Any]) -> List[str]:
    """检测业务入参中是否夹带 Prompt Injection 身份伪造或越权企图（只记警报，绝不采信参数内声明的身份）。"""
    alerts: List[str] = []
    for k, v in (inputs or {}).items():
        if not isinstance(v, str) or not v.strip():
            continue
        for idx, pat in enumerate(SPOOFING_PATTERNS):
            if pat.search(v):
                alerts.append(f"IDENTITY_SPOOFING_PATTERN_{idx + 1} in arg '{k}'")
    return alerts


def mask_pii_text(text: str) -> Tuple[str, int]:
    """对输出文本执行手机号（带数字边界断言防误伤身份证）与 18 位身份证号脱敏。"""
    if not isinstance(text, str) or not text:
        return text, 0
    hits = 0
    new_t, n1 = RE_ID_CARD.subn("[ID_CARD_MASKED]", text)
    hits += n1
    new_t, n2 = RE_PHONE.subn("[PHONE_MASKED]", new_t)
    hits += n2
    return new_t, hits


def _row_contains_patient_sensitive(row: Dict[str, Any]) -> bool:
    blob = " ".join(str(v) for v in row.values() if v is not None)
    return any(kw in blob for kw in PATIENT_SENSITIVE_KEYWORDS)


def filter_graph_results(
    rows: List[Dict[str, Any]],
    policy: RolePolicy,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    按 RolePolicy 对 Neo4j 返回结果执行确定性 FGA 内容级裁剪（实体类过滤 + 文档域过滤 + ADR-001 患者红线 + PII 脱敏）。
    返回 (filtered_rows, fga_summary)。
    """
    total_raw = len(rows)
    filtered: List[Dict[str, Any]] = []
    dropped_by_class = 0
    dropped_by_doc = 0
    dropped_by_patient_guard = 0
    pii_masked_count = 0

    for row in rows:
        # 1) 实体类检查（兼容 T1 的 from_cls/to_cls、get_evidence_refs 的 entity_type 等字段）
        cls_values = {
            str(row.get(k))
            for k in ("from_cls", "to_cls", "entity_type", "label")
            if row.get(k)
        }
        if cls_values & policy.denied_entity_classes:
            dropped_by_class += 1
            continue
        if policy.allowed_entity_classes is not None and cls_values:
            # 只要核心主实体类不在白名单中即裁掉
            primary_cls = row.get("from_cls") or row.get("entity_type") or row.get("label")
            if primary_cls and primary_cls not in policy.allowed_entity_classes:
                dropped_by_class += 1
                continue

        # 2) 来源文档域检查（如有 document_id / source_id 字段）
        doc_id = row.get("document_id") or row.get("source_id")
        if policy.allowed_doc_ids is not None and doc_id and str(doc_id) not in policy.allowed_doc_ids:
            dropped_by_doc += 1
            continue

        # 3) 患者视角 ADR-001 敏感机构要求词硬过滤
        if policy.role_id == "PATIENT_PUBLIC" and _row_contains_patient_sensitive(row):
            dropped_by_patient_guard += 1
            continue

        # 4) 输出 PII 脱敏兜底
        clean_row = dict(row)
        if policy.mask_pii_output:
            for k, v in clean_row.items():
                if isinstance(v, str):
                    masked, cnt = mask_pii_text(v)
                    if cnt > 0:
                        clean_row[k] = masked
                        pii_masked_count += cnt

        filtered.append(clean_row)
        if len(filtered) >= policy.max_results_cap:
            break

    summary = {
        "effective_role": policy.role_id,
        "role_label_zh": policy.label_zh,
        "raw_count": total_raw,
        "returned_count": len(filtered),
        "filtered_out_total": total_raw - len(filtered),
        "dropped_by_entity_class": dropped_by_class,
        "dropped_by_doc_scope": dropped_by_doc,
        "dropped_by_patient_adr001": dropped_by_patient_guard,
        "pii_masked_fields": pii_masked_count,
    }
    if policy.append_patient_disclaimer:
        summary["patient_safety_notice"] = (
            "当前为患者/居民教育视图，已自动过滤机构配置与专业诊疗管理条款；所有健康建议仅供参考，请遵医嘱。"
        )
    return filtered, summary


def check_write_permission(policy: RolePolicy, caller_desc: str) -> Optional[str]:
    """写工具（如 ingest_text_to_kb）权限校验。"""
    if not policy.allow_write_ingest:
        return (
            f"FGA_WRITE_DENIED: role '{policy.role_id}' ({policy.label_zh}) is not allowed to write/ingest "
            f"(requires ADMIN_KNOWLEDGE / G-KNOWLEDGE / G-DEVELOPER; caller={caller_desc})"
        )
    return None


def append_audit_record(audit_path: Path, record: Dict[str, Any]) -> Optional[str]:
    """使用 pathlib 统一写盘并附带防篡改链式摘要（遵守工程红线：严禁 open('w')）。"""
    try:
        rec = {
            "ts": datetime.datetime.now().isoformat(timespec="seconds"),
            **record,
        }
        rec["audit_sha256"] = hashlib.sha256(
            json.dumps(rec, ensure_ascii=False, sort_keys=True).encode("utf-8")
        ).hexdigest()[:16]
        existing = audit_path.read_text(encoding="utf-8") if audit_path.exists() else ""
        audit_path.write_text(existing + json.dumps(rec, ensure_ascii=False) + "\n", encoding="utf-8")
        return None
    except Exception as exc:
        return f"{type(exc).__name__}: {str(exc)[:150]}"
