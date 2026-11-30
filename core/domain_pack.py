# -*- coding: utf-8 -*-
"""
core.domain_pack — 自包含多行业配置包（Domain Pack）加载器、校验器与运行时编译器。

架构目标（消除医疗硬编码，实现新行业“零改内核代码”热插拔）：
  将原先散落在 config.py / memory_hierarchy.py / ontology_slot_gate.py /
  fga_policy.py / server.py / auditor_core.py / orchestrator.py 中的行业配置，
  收敛为统一目录结构 domains/<domain_id>/：
    - manifest.yaml          行业元数据、权威层级、来源注册表、默认检索源、KPI
    - schema/                本体 Schema（引用或内嵌）+ 术语表 CSV + 标准码 CSV
    - slots/slot_profiles.yaml 题型原型规则 + 必需槽位定义（驱动缺页中断闸门）
    - policies/fga_policy.yaml 零信任角色权限、实体类/文档域隔离、租户隔离、免责声明
    - policies/safety_rules.yaml 委派注入、红线正则、边界隔离(如ADR-001)、声明式数值/事实校验规则
    - prompts/signatures.yaml  领域人设、分层输出规范、安全提醒与 Few-shot 示范（支持离线编译覆盖）
    - workflows/*.yaml       行业声明式工作流图
    - eval_seeds/*.jsonl     种子评测集（用于自动合成路由标签、离线 Prompt 校准与 CI 门禁）
"""
from __future__ import annotations

import csv
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import yaml

from .llm_gateway import PromptSignature
from .paths import PROJECT_ROOT

UNIVERSAL_META_CLASSES = {
    "EvidenceFragment",
    "GuidelineDocument",
    "GuidelineClause",
    "TableAsset",
    "FigureAsset",
    "GraphVersion",
}
UNIVERSAL_TRACE_RELATIONS = {"SUPPORTED_BY", "PART_OF", "EXTRACTED_FROM", "CONFLICTS_WITH", "SUPERSEDES", "COMPLEMENTS"}


@dataclass
class CompiledLexicon:
    """从 Domain Pack 的 terminology_seed CSV 自动编译出的运行时词表与同义扩展表。"""
    canonical_terms: List[str] = field(default_factory=list)
    alias_to_canonical: Dict[str, str] = field(default_factory=dict)
    synonym_expand: Dict[str, str] = field(default_factory=dict)
    term_to_class: Dict[str, str] = field(default_factory=dict)
    extra_keywords: List[str] = field(default_factory=list)

    @property
    def domain_terms(self) -> List[str]:
        seen: Set[str] = set()
        out: List[str] = []
        for t in list(self.canonical_terms) + list(self.alias_to_canonical.keys()) + list(self.extra_keywords):
            t = (t or "").strip()
            if len(t) >= 2 and t not in seen:
                seen.add(t)
                out.append(t)
        return out


@dataclass
class DomainPack:
    domain_id: str
    pack_dir: Path
    project_root: Path
    manifest: Dict[str, Any]
    schema: Dict[str, Any]
    lexicon: CompiledLexicon
    slot_profiles: Dict[str, Any]
    fga_policy: Dict[str, Any]
    safety_rules: Dict[str, Any]
    prompts: Dict[str, Any]
    compiled_prompts: Dict[str, Any] = field(default_factory=dict)

    @property
    def domain_name(self) -> str:
        return str(self.manifest.get("domain_name") or self.domain_id)

    @property
    def industry(self) -> str:
        return str(self.manifest.get("industry") or "通用")

    @property
    def core_classes(self) -> Set[str]:
        classes_obj = self.schema.get("classes") or {}
        if isinstance(classes_obj, dict):
            return set(classes_obj.keys())
        return set(self.manifest.get("core_classes") or [])

    @property
    def core_relations(self) -> Set[str]:
        rels_obj = self.schema.get("relations") or {}
        if isinstance(rels_obj, dict):
            return set(rels_obj.keys())
        return set(self.manifest.get("core_relations") or [])

    @property
    def allowed_node_labels(self) -> Set[str]:
        return self.core_classes | UNIVERSAL_META_CLASSES

    @property
    def allowed_rel_types(self) -> Set[str]:
        return self.core_relations | UNIVERSAL_TRACE_RELATIONS

    @property
    def source_titles(self) -> Dict[str, str]:
        out: Dict[str, str] = {}
        for sid, meta in (self.manifest.get("sources") or {}).items():
            if isinstance(meta, dict):
                out[sid] = str(meta.get("title") or sid)
            else:
                out[sid] = str(meta)
        return out

    @property
    def doc_to_parse_source(self) -> Dict[str, str]:
        return dict(self.manifest.get("doc_to_parse_source") or {})

    @property
    def default_chunks_path(self) -> Optional[Path]:
        rel = self.manifest.get("chunks_file")
        if not rel:
            return None
        p = Path(rel)
        if p.is_absolute():
            return p
        cand_pack = self.pack_dir / p
        if cand_pack.exists():
            return cand_pack
        return self.project_root / p

    def get_slot_profile(self, prototype: str) -> Dict[str, Any]:
        profiles = self.slot_profiles.get("profiles") or {}
        default_key = self.slot_profiles.get("default_prototype") or "GENERAL_GUIDELINE"
        return profiles.get(prototype) or profiles.get(default_key) or next(iter(profiles.values()), {})

    def classify_query_prototype(self, query: str) -> str:
        """
        领域无关的规则优先原型分类器（全部匹配规则声明在 slot_profiles.yaml）。
        若所有显式规则都未命中，返回 default_prototype（可在运行时叠加大模型免训练兜底）。
        """
        q = query or ""
        rules = self.slot_profiles.get("classification_rules") or []
        for rule in rules:
            proto = rule.get("prototype")
            any_kw = rule.get("any_keywords") or []
            exclude_kw = rule.get("exclude_keywords") or []
            if any_kw and any(k in q for k in any_kw):
                if exclude_kw and any(ek in q for ek in exclude_kw):
                    continue
                return str(proto)
        return str(self.slot_profiles.get("default_prototype") or "GENERAL_GUIDELINE")

    def extract_query_terms(self, query: str, max_terms: int = 12) -> List[str]:
        """领域无关查询词抽取：引号锚点 + 领域计量数值 + DomainPack 编译词典 + 同义扩展。"""
        terms: List[str] = []
        q = query or ""
        # 1. 引号锚点
        for m in re.findall(r"[「“\"]([^」”\"]+)[」”\"]", q):
            cleaned = m.strip()
            if cleaned:
                terms.append(cleaned)
                for seg in re.split(r"[|｜,，、；;\s]+", cleaned):
                    if len(seg) >= 2:
                        terms.append(seg)
        # 2. 行业计量数值（从 manifest 可配置，默认覆盖医疗/政务/金融通用单位）
        units = self.manifest.get("measurement_units") or [
            "mmHg", "kcal", "mg", "ml", "mL", "g", "cm", "次", "分钟", "小时", "工作日", "天", "日", "元", "%"
        ]
        unit_pat = "|".join(re.escape(u) for u in units)
        for num in re.findall(rf"\d+(?:[/~\-～]\d+)?\s*(?:{unit_pat})", q, re.I):
            terms.append(num.replace(" ", ""))
        # 3. Domain Pack 编译词典命中
        for w in self.lexicon.domain_terms:
            if w in q:
                terms.append(w)
                canon = self.lexicon.alias_to_canonical.get(w)
                if canon and canon != w:
                    terms.append(canon)
        # 4. 同义/口语扩展
        for src_w, dst_w in self.lexicon.synonym_expand.items():
            if src_w in q:
                terms.append(dst_w)
        # 5. 去重 + 停用词过滤
        stop = set(self.manifest.get("stopwords") or [
            "指南", "正文", "关于", "规定", "要求", "什么", "表格", "这一项", "对应", "数值", "单位", "多少", "怎么", "说明", "要点"
        ])
        out: List[str] = []
        seen: Set[str] = set()
        for t in terms:
            t = t.strip()
            if len(t) < 2 or t in stop or t in seen:
                continue
            seen.add(t)
            out.append(t)
        if not out:
            for seg in re.findall(r"[\u4e00-\u9fff]{2,8}", q):
                if seg not in stop and seg not in seen:
                    seen.add(seg)
                    out.append(seg)
        return out[:max_terms]

    def build_signature(self, sig_name: str, fallback_instructions: str = "") -> PromptSignature:
        """基于 signatures.yaml + 离线编译结果（compiled_prompts.json）构建声明式 PromptSignature。"""
        base_sigs = (self.prompts.get("signatures") or {})
        raw = dict(base_sigs.get(sig_name) or {})
        compiled = dict((self.compiled_prompts.get("signatures") or {}).get(sig_name) or {})
        persona = str(raw.get("domain_persona") or self.prompts.get("domain_persona") or "")
        safety_notes = list(raw.get("safety_rules") or self.prompts.get("safety_rules") or [])
        few_shots = list(compiled.get("few_shot_examples") or raw.get("few_shot_examples") or [])
        instructions = str(compiled.get("instructions") or raw.get("instructions") or fallback_instructions)
        return PromptSignature(
            name=f"{self.domain_id}.{sig_name}",
            instructions=instructions,
            input_fields=list(raw.get("input_fields") or []),
            output_schema_hint=str(raw.get("output_schema_hint") or ""),
            domain_persona=persona,
            safety_rules=safety_notes,
            few_shot_examples=few_shots,
        )

    def resolve_workflow_path(self, workflow_name: str) -> Path:
        p = Path(workflow_name)
        if p.exists():
            return p
        cand1 = self.pack_dir / "workflows" / workflow_name
        if cand1.exists():
            return cand1
        cand2 = self.pack_dir / "workflows" / f"{workflow_name}.yaml"
        if cand2.exists():
            return cand2
        cand3 = self.project_root / "workflows" / workflow_name
        if cand3.exists():
            return cand3
        cand4 = self.project_root / "workflows" / f"{workflow_name}.yaml"
        if cand4.exists():
            return cand4
        raise FileNotFoundError(f"Workflow '{workflow_name}' not found in DomainPack '{self.domain_id}' or workflows/")

    def validate(self) -> Tuple[bool, List[str]]:
        """对 Domain Pack 做静态契约校验（CI 门禁前置）。"""
        errors: List[str] = []
        if not self.domain_id:
            errors.append("manifest.domain_id 缺失")
        if not self.core_classes:
            errors.append("schema.classes 为空")
        if not self.core_relations:
            errors.append("schema.relations 为空")
        if not (self.slot_profiles.get("profiles") or {}):
            errors.append("slot_profiles.profiles 为空")
        # 校验槽位关联的实体类均在白名单中
        allowed = self.allowed_node_labels
        for pname, pdef in (self.slot_profiles.get("profiles") or {}).items():
            for cls in (pdef.get("ontology_classes") or []):
                if cls not in allowed:
                    errors.append(f"slot_profile '{pname}' 引用未声明类 '{cls}'")
            if not (pdef.get("required_slots") or []):
                errors.append(f"slot_profile '{pname}' 缺少 required_slots")
        # 校验 FGA 策略声明的角色实体类均合法
        for rid, rdef in (self.fga_policy.get("roles") or {}).items():
            for cls in (rdef.get("allowed_entity_classes") or []):
                if cls not in allowed:
                    errors.append(f"fga_policy role '{rid}' allowed_entity_classes 包含非法类 '{cls}'")
            for cls in (rdef.get("denied_entity_classes") or []):
                if cls not in allowed:
                    errors.append(f"fga_policy role '{rid}' denied_entity_classes 包含非法类 '{cls}'")
        # 校验安全正则均可正常编译
        for sec_key in ("delegation_injection_patterns", "hard_block_patterns"):
            for item in (self.safety_rules.get(sec_key) or []):
                try:
                    re.compile(item["pattern"])
                except Exception as exc:
                    errors.append(f"safety_rules.{sec_key} 正则无效 ({item.get('rule_id')}): {exc}")
        return len(errors) == 0, errors


def _load_yaml_optional(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def _resolve_ref_path(raw_path: str, pack_dir: Path, project_root: Path) -> Path:
    p = Path(raw_path)
    if p.is_absolute():
        return p
    cand_pack = pack_dir / p
    if cand_pack.exists():
        return cand_pack
    return project_root / p


def _compile_lexicon(
    terms_path: Optional[Path],
    extra_keywords: List[str],
    synonym_expand: Dict[str, str],
) -> CompiledLexicon:
    lex = CompiledLexicon(
        synonym_expand=dict(synonym_expand or {}),
        extra_keywords=list(extra_keywords or []),
    )
    if terms_path and terms_path.exists():
        lines = terms_path.read_text(encoding="utf-8-sig").splitlines()
        reader = csv.DictReader(lines)
        for row in reader:
            canon = (row.get("canonical_zh") or "").strip()
            cls = (row.get("class") or "").strip()
            if canon:
                lex.canonical_terms.append(canon)
                lex.alias_to_canonical[canon] = canon
                if cls:
                    lex.term_to_class[canon] = cls
            aliases_raw = (row.get("aliases") or "").strip()
            for al in re.split(r"[;；,，|]", aliases_raw):
                al = al.strip()
                if al and canon:
                    lex.alias_to_canonical[al] = canon
                    if cls:
                        lex.term_to_class[al] = cls
    return lex


def list_domain_packs(project_root: Path = PROJECT_ROOT) -> List[str]:
    base = project_root / "domains"
    if not base.exists():
        return []
    return sorted(p.name for p in base.iterdir() if p.is_dir() and (p / "manifest.yaml").exists())


def load_domain_pack(domain_id: str = "medical_htn", project_root: Path = PROJECT_ROOT) -> DomainPack:
    """加载并编译指定行业的自包含 Domain Pack。兼容别名 'medical' -> 'medical_htn'。"""
    alias_map = {"medical": "medical_htn", "htn": "medical_htn", "gov": "gov_affairs"}
    resolved_id = alias_map.get(domain_id, domain_id)
    pack_dir = project_root / "domains" / resolved_id
    manifest_path = pack_dir / "manifest.yaml"
    if not manifest_path.exists():
        raise FileNotFoundError(f"DomainPack '{domain_id}' (resolved: '{resolved_id}') not found at {manifest_path}")

    manifest = _load_yaml_optional(manifest_path)

    # 加载本体 Schema（支持 manifest.schema_file 指向共享 ontology/schema/ 或包内文件）
    schema_ref = manifest.get("schema_file") or "schema/ontology_schema.yaml"
    schema_path = _resolve_ref_path(schema_ref, pack_dir, project_root)
    schema = _load_yaml_optional(schema_path)

    # 编译术语词表
    terms_ref = manifest.get("terminology_seed") or "schema/terminology_seed.csv"
    terms_path = _resolve_ref_path(terms_ref, pack_dir, project_root)
    lexicon = _compile_lexicon(
        terms_path=terms_path,
        extra_keywords=list(manifest.get("extra_domain_keywords") or []),
        synonym_expand=dict(manifest.get("synonym_expand") or {}),
    )

    slot_profiles = _load_yaml_optional(pack_dir / "slots" / "slot_profiles.yaml")
    fga_policy = _load_yaml_optional(pack_dir / "policies" / "fga_policy.yaml")
    safety_rules = _load_yaml_optional(pack_dir / "policies" / "safety_rules.yaml")
    prompts = _load_yaml_optional(pack_dir / "prompts" / "signatures.yaml")

    compiled_path = pack_dir / "prompts" / "compiled_prompts.json"
    compiled_prompts: Dict[str, Any] = {}
    if compiled_path.exists():
        try:
            compiled_prompts = json.loads(compiled_path.read_text(encoding="utf-8"))
        except Exception:
            compiled_prompts = {}

    return DomainPack(
        domain_id=str(manifest.get("domain_id") or resolved_id),
        pack_dir=pack_dir,
        project_root=project_root,
        manifest=manifest,
        schema=schema,
        lexicon=lexicon,
        slot_profiles=slot_profiles,
        fga_policy=fga_policy,
        safety_rules=safety_rules,
        prompts=prompts,
        compiled_prompts=compiled_prompts,
    )
