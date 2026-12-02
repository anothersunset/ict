# -*- coding: utf-8 -*-
"""
统一领域配置总线（DomainProfileLoader）。

设计职责（解耦通用引擎与具体行业）：
  - 单点加载 skills/domain_profile.yaml 中的指定行业配置（medical / gov_affairs / 任意扩展行业）；
  - 统一提供：安全红线正则判定、槽位缺省检测、权威等级排序、语料加载、角色权限与 UX 呈现策略；
  - 任何工作流执行器、分诊脚本、呈现引擎均通过本模块读取行业知识，彻底消除业务逻辑中的医疗硬编码。
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml


def resolve_project_root(root: Optional[Path] = None) -> Path:
    if root is not None:
        return Path(root).resolve()
    env_r = os.environ.get("HTN_AGENT_ROOT", "").strip()
    if env_r and Path(env_r).exists():
        return Path(env_r).resolve()
    here = Path(__file__).resolve().parent.parent
    if (here / "skills" / "domain_profile.yaml").exists():
        return here
    for cand in (Path("/workspace"), Path("/app"), Path("/root/htn-agent")):
        if (cand / "skills" / "domain_profile.yaml").exists():
            return cand
    return here


_PROFILE_TO_PACK_ID = {
    "medical": "medical_htn",
    "gov_affairs": "gov_affairs",
}


class DomainProfileLoader:
    """声明式领域配置加载器与通用策略适配器（优先桥接 domains/<domain_id>/manifest.yaml）。"""

    def __init__(self, profile_name: str = "medical", root: Optional[Path] = None):
        self.root = resolve_project_root(root)
        self.profile_path = self.root / "skills" / "domain_profile.yaml"
        self.ux_overlay_path = self.root / "skills" / "epic_ux_profiles.yaml"
        base_profiles: Dict[str, Any] = yaml.safe_load(
            self.profile_path.read_text(encoding="utf-8")
        ) or {}
        ux_overlays: Dict[str, Any] = {}
        if self.ux_overlay_path.exists():
            ux_overlays = yaml.safe_load(
                self.ux_overlay_path.read_text(encoding="utf-8")
            ) or {}
        merged: Dict[str, Any] = {}
        for k in list(base_profiles.keys()) + [k for k in ux_overlays.keys() if k not in base_profiles]:
            bp = dict(base_profiles.get(k) or {})
            # 优先桥接 domains/<domain_id>/manifest.yaml 中的领域元数据，缺省回退至 domain_profile.yaml
            pack_id = _PROFILE_TO_PACK_ID.get(k, k)
            manifest_path = self.root / "domains" / pack_id / "manifest.yaml"
            if manifest_path.exists():
                manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8")) or {}
                if isinstance(manifest, dict):
                    bp["manifest_bridged"] = True
                    bp["domain_pack_id"] = str(manifest.get("domain_id") or pack_id)
                    for mk in (
                        "domain_name",
                        "industry",
                        "terminology_seed",
                        "default_graph_version",
                        "extension_graph_versions",
                        "catalog_file",
                    ):
                        if manifest.get(mk):
                            bp[mk] = manifest[mk]
                    if manifest.get("version"):
                        bp["domain_pack_version"] = str(manifest["version"])
                    if isinstance(manifest.get("sources"), dict) and manifest["sources"]:
                        auth = dict(bp.get("authority_levels") or {})
                        for sid, smeta in manifest["sources"].items():
                            if isinstance(smeta, dict) and sid not in auth:
                                auth[sid] = {
                                    "authority_rank": smeta.get("authority_rank", 4),
                                    "authority_label": smeta.get("authority_label") or smeta.get("title") or sid,
                                    "valid_from": smeta.get("valid_from", ""),
                                    "publish_year": smeta.get("publish_year", 2024),
                                }
                        bp["authority_levels"] = auth
            ov = dict(ux_overlays.get(k) or {})
            # 叠加层字段注入，不破坏 domain_profile.yaml 与 manifest.yaml 基础本体字段
            bp.update(ov)
            merged[k] = bp
        self.all_profiles = merged
        if profile_name not in self.all_profiles:
            raise ValueError(
                f"Unknown domain_profile '{profile_name}'. Available: {sorted(self.all_profiles.keys())}"
            )
        self.profile_name = profile_name
        self.profile: Dict[str, Any] = self.all_profiles[profile_name]

    @classmethod
    def list_profiles(cls, root: Optional[Path] = None) -> List[str]:
        r = resolve_project_root(root)
        data = yaml.safe_load((r / "skills" / "domain_profile.yaml").read_text(encoding="utf-8")) or {}
        return list(data.keys())

    @property
    def domain_name(self) -> str:
        return str(self.profile.get("domain_name") or self.profile_name)

    @property
    def industry(self) -> str:
        return str(self.profile.get("industry") or "")

    @property
    def ux_profile(self) -> Dict[str, Any]:
        return dict(self.profile.get("ux_profile") or {})

    @property
    def triage_rules(self) -> Dict[str, Any]:
        return dict(self.profile.get("triage_rules") or {})

    @property
    def authority_levels(self) -> Dict[str, Dict[str, Any]]:
        return dict(self.profile.get("authority_levels") or {})

    def get_role_policy(self, role: Optional[str] = None) -> Dict[str, Any]:
        policies = self.profile.get("role_policies") or {}
        if not policies:
            return {
                "role_key": role or "default",
                "label": "通用视角",
                "tone": "清晰简明",
                "hide_internal_classes": [],
                "show_technical_meta_inline": False,
                "safety_footer": "",
            }
        # 兼容跨领域角色别名（如用 doctor/patient 别名调用政务域时自动映射）
        alias_map = {
            "doctor": "clerk" if "clerk" in policies and "doctor" not in policies else "doctor",
            "clinician": "doctor" if "doctor" in policies else "clerk",
            "nurse": "doctor" if "doctor" in policies else "clerk",
            "patient": "citizen" if "citizen" in policies and "patient" not in policies else "patient",
            "public": "patient" if "patient" in policies else "citizen",
        }
        chosen = alias_map.get((role or "").lower(), role)
        if chosen not in policies:
            chosen = next(iter(policies.keys()))
        res = dict(policies[chosen])
        res["role_key"] = chosen
        return res

    def check_safety_intercept(self, text: str) -> Optional[Dict[str, Any]]:
        """
        声明式安全红线前置检测（急症覆写 Safety Override 优先于常规边界拦截）。
        直接驱动自 domain_profile.yaml 的 safety_patterns，跨行业零硬编码。
        """
        raw = (text or "").strip()
        if not raw:
            return None
        patterns_cfg = self.profile.get("safety_patterns") or {}
        for category in ("emergency", "boundary"):
            for rule in (patterns_cfg.get(category) or []):
                pat = rule.get("pattern") or ""
                if not pat:
                    continue
                if re.search(pat, raw, flags=re.IGNORECASE):
                    return {
                        "intercepted": True,
                        "category": category,
                        "rule_id": rule.get("id", "UNKNOWN"),
                        "severity": rule.get("severity", "high"),
                        "action": rule.get("action", "FAST_SAFETY_INTERCEPT"),
                        "headline": rule.get("headline", ""),
                        "guidance": rule.get("guidance", ""),
                    }
        return None

    def load_corpus_chunks(self, include_extended: bool = False) -> List[Dict[str, Any]]:
        """加载当前领域配置声明的本地检索语料（默认主语料；include_extended=True 时叠加 extra_corpus_paths）。"""
        paths: List[Path] = []
        rel = self.profile.get("corpus_path")
        if rel:
            paths.append(self.root / rel)
        if include_extended:
            for extra_rel in (self.profile.get("extra_corpus_paths") or []):
                if extra_rel:
                    paths.append(self.root / str(extra_rel))
        chunks: List[Dict[str, Any]] = []
        seen_ids = set()
        for p in paths:
            if not p.exists():
                continue
            for ln in p.read_text(encoding="utf-8", errors="ignore").splitlines():
                ln = ln.strip()
                if not ln:
                    continue
                try:
                    obj = json.loads(ln)
                except Exception:
                    continue
                cid = obj.get("chunk_id")
                if cid and cid in seen_ids:
                    continue
                if cid:
                    seen_ids.add(cid)
                chunks.append(obj)
        return chunks

    def search_corpus(
        self,
        keywords: List[str],
        limit: int = 8,
        role: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """
        领域无关的轻量长度归一关键词检索（含角色可见性裁剪 + 权威等级附加）。
        """
        chunks = self.load_corpus_chunks()
        if not chunks:
            return []
        role_pol = self.get_role_policy(role)
        hide_internal = bool(role_pol.get("hide_internal_classes"))
        kws = [k.strip() for k in (keywords or []) if k and k.strip()]
        if not kws:
            return []

        scored = []
        for ch in chunks:
            text = str(ch.get("text") or "")
            sec = str(ch.get("section") or ch.get("section_title") or "")
            # 公众/群众/患者视角隐藏明确标注“仅供工作人员/机构内部”的条款
            if hide_internal and ("仅供工作人员" in sec or "内部核验规范" in sec):
                continue
            if len(text) < int((self.profile.get("ingest_rules") or {}).get("min_chunk_chars", 15)):
                continue
            hits = sum(1 for k in kws if k in text or k in sec)
            tf = sum(text.count(k) for k in kws)
            if hits <= 0:
                continue
            # 覆盖词数优先 + 适度长度归一，防长文本霸榜
            score = hits * 3.0 + min(tf, 6) / (1.0 + len(text) / 600.0)
            src_id = str(ch.get("source_id") or "")
            auth = self.authority_levels.get(src_id, {})
            scored.append((
                score,
                {
                    "chunk_id": ch.get("chunk_id", ""),
                    "source_id": src_id,
                    "document": ch.get("document") or auth.get("authority_label") or src_id,
                    "authority_rank": ch.get("authority_rank") or auth.get("authority_rank", 9),
                    "valid_from": ch.get("valid_from") or auth.get("valid_from", ""),
                    "page": ch.get("page"),
                    "section": sec,
                    "text": text[:420],
                    "score": round(score, 3),
                },
            ))
        scored.sort(key=lambda x: (-x[0], x[1]["authority_rank"]))
        return [item for _, item in scored[:limit]]

    def summary(self) -> Dict[str, Any]:
        """返回供 UI/API 对比展示的结构化领域配置摘要。"""
        ux = self.ux_profile
        ont = self.profile.get("ontology") or {}
        return {
            "profile_name": self.profile_name,
            "domain_name": self.domain_name,
            "industry": self.industry,
            "core_classes": ont.get("core_classes") or [],
            "core_relations": ont.get("core_relations") or [],
            "functional_slots": self.profile.get("functional_slots") or [],
            "safety_rules": self.profile.get("safety_rules") or {},
            "query_templates": self.profile.get("query_templates") or [],
            "review_roles": self.profile.get("review_roles") or [],
            "roles": list((self.profile.get("role_policies") or {}).keys()),
            "agent_display_name": ux.get("agent_display_name", ""),
            "greeting_message": ux.get("greeting_message", ""),
            "example_questions": ux.get("example_questions") or [],
            "corpus_path": self.profile.get("corpus_path", ""),
            "extra_corpus_paths": self.profile.get("extra_corpus_paths") or [],
            "manifest_bridged": bool(self.profile.get("manifest_bridged", False)),
            "domain_pack_id": self.profile.get("domain_pack_id", ""),
        }
