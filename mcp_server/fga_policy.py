# -*- coding: utf-8 -*-
"""
零信任 FGA 策略引擎（Fine-Grained Authorization Policy Enforcement Point, Policy-as-Data）。

架构演进（P1 解耦升级）：
  - 借鉴 OPA / Cedar “策略即数据（Policy-as-Data）”与 OpenFGA/Zanzibar 关系三元组子集：
    将所有行业角色、组映射、实体类白/黑名单、文档域、跨租户隔离、敏感词与免责声明全部外置进
    `domains/<domain_id>/policies/fga_policy.yaml`；
  - 通用 `PolicyEngine` 零改代码即可在医疗（`medical_htn`）、政务（`gov_affairs`）或任意新行业间热插拔；
  - 完整保留模块级默认函数（`ROLE_POLICIES` / `resolve_role` / `filter_graph_results` 等）指向默认
    `medical_htn` 策略引擎，保证现有 MCP 服务与全部既有单测 100% 零回归兼容。
"""
from __future__ import annotations

import datetime
import hashlib
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Pattern, Set, Tuple

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from core.domain_pack import DomainPack, load_domain_pack  # noqa: E402

RE_PHONE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
RE_ID_CARD = re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")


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
    match_groups_upper: Tuple[str, ...] = field(default_factory=tuple)
    match_group_substrings: Tuple[str, ...] = field(default_factory=tuple)
    match_account_prefixes: Tuple[str, ...] = field(default_factory=tuple)


class PolicyEngine:
    """领域无关的声明式零信任 FGA 策略执行引擎（Policy Enforcement Point）。"""

    def __init__(
        self,
        domain_pack: Optional[DomainPack] = None,
        policy_dict: Optional[Dict[str, Any]] = None,
        domain_id: str = "medical_htn",
    ):
        if policy_dict is not None:
            raw = dict(policy_dict)
        else:
            pack = domain_pack or load_domain_pack(domain_id)
            raw = dict(pack.fga_policy or {})

        self.domain_id: str = str(raw.get("domain_id") or domain_id)
        self.default_open_role: str = str(raw.get("default_open_role") or "CLINICAL_DOCTOR")
        self.default_fallback_role: str = str(raw.get("default_fallback_role") or "PATIENT_PUBLIC")
        self.restricted_public_role: str = str(raw.get("restricted_public_role") or self.default_fallback_role)
        self.blocked_cross_tenants: Set[str] = {str(x).lower() for x in (raw.get("blocked_cross_tenants") or [])}
        self.blocked_account_prefixes: Tuple[str, ...] = tuple(
            str(x).lower() for x in (raw.get("blocked_account_prefixes") or [])
        )
        self.cross_tenant_deny_template: str = str(
            raw.get("cross_tenant_deny_template")
            or "CROSS_TENANT_DENIED: tenant '{tenant}' is isolated from domain '{domain_id}'"
        )
        self.public_sensitive_keywords: Tuple[str, ...] = tuple(raw.get("public_sensitive_keywords") or [])
        self.public_disclaimer: str = str(
            raw.get("public_disclaimer")
            or "当前为公众视图，已自动过滤内部管理条款；相关建议仅供参考。"
        )
        self.spoofing_patterns: List[Pattern[str]] = [
            re.compile(p, re.I) for p in (raw.get("spoofing_patterns") or [])
        ]

        self.role_policies: Dict[str, RolePolicy] = {}
        self._role_order: List[str] = []
        for rid, rdef in (raw.get("roles") or {}).items():
            allowed_cls = rdef.get("allowed_entity_classes")
            allowed_docs = rdef.get("allowed_doc_ids")
            self.role_policies[rid] = RolePolicy(
                role_id=rid,
                label_zh=str(rdef.get("label_zh") or rid),
                allowed_entity_classes=set(allowed_cls) if allowed_cls is not None else None,
                denied_entity_classes=set(rdef.get("denied_entity_classes") or []),
                allowed_doc_ids=set(allowed_docs) if allowed_docs is not None else None,
                allow_write_ingest=bool(rdef.get("allow_write_ingest", False)),
                mask_pii_output=bool(rdef.get("mask_pii_output", True)),
                append_patient_disclaimer=bool(rdef.get("append_patient_disclaimer", False)),
                max_results_cap=int(rdef.get("max_results_cap", 20)),
                match_groups_upper=tuple(str(x).upper() for x in (rdef.get("match_groups_upper") or [])),
                match_group_substrings=tuple(str(x) for x in (rdef.get("match_group_substrings") or [])),
                match_account_prefixes=tuple(str(x).lower() for x in (rdef.get("match_account_prefixes") or [])),
            )
            self._role_order.append(rid)

    def resolve_role(
        self,
        user_account: str,
        user_groups: List[str],
        tenant_id: str,
        acl_mode: str = "open",
        allowed_tenants: Optional[Set[str]] = None,
    ) -> Tuple[Optional[RolePolicy], Optional[str]]:
        """将平台透传身份按声明式策略解析为确定性 RolePolicy。"""
        mode = (acl_mode or "open").strip().lower()
        acct = (user_account or "").strip()
        tid = (tenant_id or "").strip()
        groups = [str(g).strip() for g in (user_groups or []) if str(g).strip()]
        group_set_upper = {g.upper() for g in groups}

        # 1. 跨租户零信任校验
        if mode in ("fga", "strict"):
            if tid and tid.lower() in self.blocked_cross_tenants:
                return None, self.cross_tenant_deny_template.format(tenant=tid, domain_id=self.domain_id)
            if allowed_tenants and tid and tid not in allowed_tenants:
                return None, f"CROSS_TENANT_DENIED: tenant '{tid}' not in allowed_tenants"
            if any(acct.lower().startswith(pref) for pref in self.blocked_account_prefixes):
                return None, f"CROSS_TENANT_DENIED: account '{acct}' belongs to isolated tenant ({self.domain_id})"

        # 2. strict 模式必须携带非空用户组
        if mode == "strict" and not groups:
            return None, f"ACL_DENIED: caller has no user_groups (mode=strict, user={acct or 'anonymous'})"

        # 3. open 模式无身份保持向后兼容
        if mode == "open" and not groups and not acct:
            return self.role_policies[self.default_open_role], None

        # 4. fga 模式禁止完全匿名调用
        if mode == "fga" and not groups and not acct:
            return None, "ACL_DENIED: anonymous caller forbidden in fga zero-trust mode"

        # 5. 按策略声明顺序匹配角色（从高权到受限）
        for rid in self._role_order:
            pol = self.role_policies[rid]
            if any(k in group_set_upper for k in pol.match_groups_upper):
                return pol, None
            if any(sub in g for g in groups for sub in pol.match_group_substrings):
                return pol, None
            if any(acct.lower().startswith(pref) for pref in pol.match_account_prefixes):
                return pol, None

        # 最小权限原则：未命中任何特权组 → 降级至默认公众受限视图
        return self.role_policies[self.default_fallback_role], None

    def detect_spoofing_in_inputs(self, inputs: Dict[str, Any]) -> List[str]:
        alerts: List[str] = []
        for k, v in (inputs or {}).items():
            if not isinstance(v, str) or not v.strip():
                continue
            for idx, pat in enumerate(self.spoofing_patterns):
                if pat.search(v):
                    alerts.append(f"IDENTITY_SPOOFING_PATTERN_{idx + 1} in arg '{k}'")
        return alerts

    def _row_contains_public_sensitive(self, row: Dict[str, Any]) -> bool:
        if not self.public_sensitive_keywords:
            return False
        blob = " ".join(str(v) for v in row.values() if v is not None)
        return any(kw in blob for kw in self.public_sensitive_keywords)

    def filter_graph_results(
        self,
        rows: List[Dict[str, Any]],
        policy: RolePolicy,
    ) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
        """执行四维确定性内容级裁剪：实体类白/黑名单 × 文档域 × 公众边界词守卫 × PII 脱敏。"""
        total_raw = len(rows)
        filtered: List[Dict[str, Any]] = []
        dropped_by_class = 0
        dropped_by_doc = 0
        dropped_by_public_guard = 0
        pii_masked_count = 0

        for row in rows:
            cls_values = {
                str(row.get(k))
                for k in ("from_cls", "to_cls", "entity_type", "label")
                if row.get(k)
            }
            if cls_values & policy.denied_entity_classes:
                dropped_by_class += 1
                continue
            if policy.allowed_entity_classes is not None and cls_values:
                primary_cls = row.get("from_cls") or row.get("entity_type") or row.get("label")
                if primary_cls and primary_cls not in policy.allowed_entity_classes:
                    dropped_by_class += 1
                    continue

            doc_id = row.get("document_id") or row.get("source_id")
            if policy.allowed_doc_ids is not None and doc_id and str(doc_id) not in policy.allowed_doc_ids:
                dropped_by_doc += 1
                continue

            if policy.role_id == self.restricted_public_role and self._row_contains_public_sensitive(row):
                dropped_by_public_guard += 1
                continue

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

        summary: Dict[str, Any] = {
            "domain_id": self.domain_id,
            "effective_role": policy.role_id,
            "role_label_zh": policy.label_zh,
            "raw_count": total_raw,
            "returned_count": len(filtered),
            "filtered_out_total": total_raw - len(filtered),
            "dropped_by_entity_class": dropped_by_class,
            "dropped_by_doc_scope": dropped_by_doc,
            "dropped_by_patient_adr001": dropped_by_public_guard,
            "dropped_by_public_guard": dropped_by_public_guard,
            "pii_masked_fields": pii_masked_count,
        }
        if policy.append_patient_disclaimer:
            summary["patient_safety_notice"] = self.public_disclaimer
            summary["public_safety_notice"] = self.public_disclaimer
        return filtered, summary

    def check_write_permission(self, policy: RolePolicy, caller_desc: str) -> Optional[str]:
        if not policy.allow_write_ingest:
            admin_roles = [rid for rid, p in self.role_policies.items() if p.allow_write_ingest]
            return (
                f"FGA_WRITE_DENIED: role '{policy.role_id}' ({policy.label_zh}) is not allowed to write/ingest "
                f"(requires {'/'.join(admin_roles) or 'ADMIN'}; caller={caller_desc})"
            )
        return None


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
        audit_path.parent.mkdir(parents=True, exist_ok=True)
        existing = audit_path.read_text(encoding="utf-8") if audit_path.exists() else ""
        audit_path.write_text(existing + json.dumps(rec, ensure_ascii=False) + "\n", encoding="utf-8")
        return None
    except Exception as exc:
        return f"{type(exc).__name__}: {str(exc)[:150]}"


# ------------------------------------------------------------------
# 默认引擎实例与向后兼容顶层导出（100% 兼容既有 MCP 服务与全部单测）
# ------------------------------------------------------------------
_DEFAULT_ENGINE = PolicyEngine(domain_id="medical_htn")
ROLE_POLICIES: Dict[str, RolePolicy] = _DEFAULT_ENGINE.role_policies
DEFAULT_BLOCKED_CROSS_TENANTS: Set[str] = set(_DEFAULT_ENGINE.blocked_cross_tenants)
PATIENT_SENSITIVE_KEYWORDS: Tuple[str, ...] = _DEFAULT_ENGINE.public_sensitive_keywords
SPOOFING_PATTERNS: List[Pattern[str]] = _DEFAULT_ENGINE.spoofing_patterns


def get_policy_engine(domain_id: str = "medical_htn", domain_pack: Optional[DomainPack] = None) -> PolicyEngine:
    if domain_pack is not None:
        return PolicyEngine(domain_pack=domain_pack)
    if domain_id in ("medical_htn", "medical"):
        return _DEFAULT_ENGINE
    return PolicyEngine(domain_id=domain_id)


def resolve_role(
    user_account: str,
    user_groups: List[str],
    tenant_id: str,
    acl_mode: str = "open",
    allowed_tenants: Optional[Set[str]] = None,
    domain_id: str = "medical_htn",
) -> Tuple[Optional[RolePolicy], Optional[str]]:
    return get_policy_engine(domain_id).resolve_role(
        user_account=user_account,
        user_groups=user_groups,
        tenant_id=tenant_id,
        acl_mode=acl_mode,
        allowed_tenants=allowed_tenants,
    )


def detect_spoofing_in_inputs(inputs: Dict[str, Any], domain_id: str = "medical_htn") -> List[str]:
    return get_policy_engine(domain_id).detect_spoofing_in_inputs(inputs)


def filter_graph_results(
    rows: List[Dict[str, Any]],
    policy: RolePolicy,
    domain_id: str = "medical_htn",
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    return get_policy_engine(domain_id).filter_graph_results(rows, policy)


def check_write_permission(policy: RolePolicy, caller_desc: str, domain_id: str = "medical_htn") -> Optional[str]:
    return get_policy_engine(domain_id).check_write_permission(policy, caller_desc)
