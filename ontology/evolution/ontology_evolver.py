# -*- coding: utf-8 -*-
"""
V2 阶段 S3（T3）：非对称本体与词表自生长演化器（ontology/evolution/ontology_evolver.py）。

理论依据（Hofer et al. 2024 第 4.3 节 本体管理）：
  1. 非对称合并（Asymmetric Merge）：冻结稳定核心顶层 Schema（7 核心类 + ADR-001 机构/个人安全隔离），
     绝不推倒重构；只按需从新来源增量吸收经专家确认的新同义词、新下位子概念与外挂扩展类；
  2. LLM 成对判断优于多选题（论文 4.3 实证）：对每个未登录高频临床概念（OOV），先召回同类别 Top-3 种子词，
     逐对判定 MERGE_AS_ALIAS / ADD_AS_SUBCONCEPT(parent_id) / ADD_AS_NEW_ROOT；
  3. 局部重抽定位（DBpedia-Live 思路）：批准的新术语/新类自动反查命中的历史 chunk 列表，仅触发局部重抽。
"""
from __future__ import annotations

import csv
import io
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ontology.common import (
    PROJECT_ROOT,
    norm_ws,
    now_iso,
    read_jsonl,
    safe_write_json,
    safe_write_jsonl,
    safe_write_text,
    sha256_text,
)

# 冻结的核心顶层本体类（非对称合并硬保护红线，绝不允许提案删除或篡改其语义）
PROTECTED_CORE_CLASSES = {
    "ChronicCondition",
    "Population",
    "HealthIndicator",
    "ManagementAction",
    "OrgRequirement",
    "Recommendation",
    "BehaviorFactor",
}

# ADR-001 严禁混入 Recommendation 的机构保障关键词
ADR001_ORG_KEYWORDS = ("配备", "配置", "采购", "经费", "基本药物保障", "设备校准制度")

OOV_PAIRWISE_SYSTEM = """你是临床医学本体管理专家，执行 Hofer (2024) 非对称本体演化中的【成对术语归类判定】。
给定一个从新指南中涌现的未登录临床概念（OOV）和同类别的 Top-3 现有规范种子词，判定三选一动作：
1. MERGE_AS_ALIAS：与某个种子词是【严格等价同义词】（如“居家自测血压”=“家庭血压监测”），应追加为别名；
2. ADD_AS_SUBCONCEPT：是某个种子词的【独立临床下位子概念】（如“动态血压监测”是“血压测量”的独立子概念、“难治性高血压患者”是“成人高血压患者”的独立细分人群），严禁塌缩合并，应独立新增并挂接 parent_id；
3. ADD_AS_NEW_ROOT：与所有候选种子词均无等价或上下位关系，应作为同类别新独立基础概念新增。

严守防塌缩原则：只要临床含义、测量方式、适用人群条件或管理场景有实质细分差异，必须选 ADD_AS_SUBCONCEPT 而非 MERGE_AS_ALIAS！
只输出合法 JSON：
{"action": "MERGE_AS_ALIAS|ADD_AS_SUBCONCEPT|ADD_AS_NEW_ROOT", "target_canonical_id": "匹配种子ID或空", "target_canonical_zh": "匹配种子名或空", "confidence": 0.9, "reason": "简短临床依据"}"""


def load_seed_v2_rows(seed_path: Path) -> List[Dict[str, str]]:
    if not seed_path.exists():
        return []
    return [dict(r) for r in csv.DictReader(seed_path.read_text(encoding="utf-8-sig").splitlines())]


def _bigram_sim(a: str, b: str) -> float:
    na, nb = norm_ws(a), norm_ws(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    ba = {na[i:i + 2] for i in range(len(na) - 1)} if len(na) >= 2 else {na}
    bb = {nb[i:i + 2] for i in range(len(nb) - 1)} if len(nb) >= 2 else {nb}
    dice = (2.0 * len(ba & bb)) / max(len(ba) + len(bb), 1)
    # 尾部核心词干加成（如 “动态血压监测” vs “血压监测”/“家庭血压监测”，“首诊高血压患者” vs “成人高血压患者”）
    suffix_bonus = 0.0
    if len(na) >= 3 and len(nb) >= 3 and na[-2:] == nb[-2:]:
        suffix_bonus += 0.25
    if (nb in na or na in nb) and min(len(na), len(nb)) >= 2:
        suffix_bonus += 0.2
    return min(round(dice + suffix_bonus, 4), 1.0)


def _rank_seed_candidates(
    oov_name: str,
    cls: str,
    seed_rows: List[Dict[str, str]],
    top_k: int = 3,
) -> List[Tuple[float, Dict[str, str]]]:
    same_cls = [r for r in seed_rows if (r.get("class") or "").strip() == cls]
    scored: List[Tuple[float, Dict[str, str]]] = []
    for r in same_cls:
        names = [r.get("canonical_zh", "")] + [x.strip() for x in (r.get("aliases") or "").split(";") if x.strip()]
        best = max((_bigram_sim(oov_name, nm) for nm in names if nm), default=0.0)
        # 父级根词（parent_id 为空）在相似时略优先作为上位挂接点
        if not (r.get("parent_id") or "").strip() and best >= 0.35:
            best = min(best + 0.08, 1.0)
        scored.append((best, r))
    scored.sort(key=lambda x: (-x[0], x[1].get("canonical_id", "")))
    return scored[:top_k]


def _heuristic_classify_oov(
    oov_name: str,
    cls: str,
    top_seeds: List[Tuple[float, Dict[str, str]]],
    seed_by_id: Optional[Dict[str, Dict[str, str]]] = None,
) -> Dict[str, Any]:
    """离线确定性回退分类器（严格遵守防塌缩与兄弟概念上溯父节点原则）。"""
    if not top_seeds or top_seeds[0][0] < 0.30:
        return {
            "action": "ADD_AS_NEW_ROOT",
            "target_canonical_id": "",
            "target_canonical_zh": "",
            "confidence": 0.78,
            "reason": "与同类别现有种子词重叠度低，建议作为独立基础概念新增",
        }

    best_sim, best_seed = top_seeds[0]
    root_match = next(((s, r) for s, r in top_seeds if not (r.get("parent_id") or "").strip() and s >= 0.32), None)
    nm = norm_ws(oov_name)
    seed_nm = norm_ws(best_seed.get("canonical_zh", ""))

    # 仅在极高度字面等价（无新增临床限定前缀/后缀）时判为同义词
    if best_sim >= 0.90 and abs(len(nm) - len(seed_nm)) <= 1:
        return {
            "action": "MERGE_AS_ALIAS",
            "target_canonical_id": best_seed["canonical_id"],
            "target_canonical_zh": best_seed["canonical_zh"],
            "confidence": 0.85,
            "reason": f"与现有规范词“{best_seed['canonical_zh']}”字面高度等价，建议归为别名",
        }

    # 若最相近种子本身是子概念（存在 parent_id），且新词并非对其直接扩展（如“动态血压监测”与“家庭血压监测”互为兄弟），
    # 应自动上溯挂接到其父节点（MA-BP-MEAS“血压测量”）
    best_pid = (best_seed.get("parent_id") or "").strip()
    if best_pid and seed_by_id and best_pid in seed_by_id and seed_nm not in nm:
        parent_seed = seed_by_id[best_pid]
    elif root_match:
        parent_seed = root_match[1]
    else:
        parent_seed = best_seed

    return {
        "action": "ADD_AS_SUBCONCEPT",
        "target_canonical_id": parent_seed["canonical_id"],
        "target_canonical_zh": parent_seed["canonical_zh"],
        "confidence": round(min(0.65 + best_sim * 0.3, 0.92), 3),
        "reason": f"属于“{parent_seed['canonical_zh']}”({cls})下的细分临床概念，按防塌缩原则独立保留并挂接 parent_id",
    }


def _gen_canonical_id(cls: str, name: str, existing_ids: set) -> str:
    prefix_map = {
        "HealthIndicator": "IND",
        "ManagementAction": "MA",
        "BehaviorFactor": "BF",
        "Population": "POP",
        "ChronicCondition": "CC",
        "OrgRequirement": "ORG",
    }
    pref = prefix_map.get(cls, "TERM")
    base = f"{pref}-AUTO-{sha256_text(cls + '|' + norm_ws(name), 6).upper()}"
    cid = base
    idx = 1
    while cid in existing_ids:
        idx += 1
        cid = f"{base}-{idx}"
    return cid


def discover_ontology_proposals(
    candidates: List[Dict[str, Any]],
    root: Path = PROJECT_ROOT,
    seed_path: Optional[Path] = None,
    min_oov_freq: int = 2,
    include_emergent: bool = True,
    use_llm: bool = False,
    model: str = "deepseek-flash",
    max_proposals: int = 25,
    out_path: Optional[Path] = None,
    max_workers: Optional[int] = None,
    client_override: Optional[Any] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    从抽取候选与校验记录中发现非对称本体/术语演化提案：
      - Layer 1: 高频或 emergent 的 OOV 术语 → MERGE_AS_ALIAS / ADD_AS_SUBCONCEPT / ADD_AS_NEW_ROOT；
      - Layer 2: CLASS-UNKNOWN / RELATED_TO 高频模式 → Schema 非对称扩展提案（冻结核心 7 类与 ADR-001）。
    """
    sp = seed_path or (root / "ontology" / "schema" / "terminology_seed_v2.csv")
    seed_rows = load_seed_v2_rows(sp)
    known_names = set()
    existing_ids = set()
    for r in seed_rows:
        existing_ids.add(r.get("canonical_id", ""))
        for nm in [r.get("canonical_zh", "")] + [x.strip() for x in (r.get("aliases") or "").split(";") if x.strip()]:
            if norm_ws(nm):
                known_names.add(norm_ws(nm))

    # 聚合 OOV 术语候选（跳过长句子式的 Recommendation，聚焦核心本体概念类）
    oov_groups: Dict[Tuple[str, str], Dict[str, Any]] = {}
    unknown_cls_groups: Dict[str, List[Dict[str, Any]]] = {}

    for c in candidates:
        if c.get("kind") != "entity":
            continue
        cls = (c.get("cls") or "").strip()
        nm = (c.get("name") or "").strip()
        status = (c.get("status") or "pass").strip()
        flags = c.get("validation_flags") or []

        if "CLASS-UNKNOWN" in flags and cls and cls not in PROTECTED_CORE_CLASSES:
            unknown_cls_groups.setdefault(cls, []).append(c)
            continue

        if status != "pass" or cls == "Recommendation" or cls not in PROTECTED_CORE_CLASSES:
            continue
        if not nm or len(nm) < 2 or len(nm) > 20:
            continue
        if c.get("canonical_id") or norm_ws(nm) in known_names:
            continue

        key = (cls, norm_ws(nm))
        g = oov_groups.setdefault(key, {
            "cls": cls,
            "name": nm,
            "count": 0,
            "emergent_hits": 0,
            "sources": set(),
            "chunk_ids": [],
            "quotes": [],
        })
        g["count"] += 1
        if c.get("is_emergent"):
            g["emergent_hits"] += 1
        if c.get("source_id"):
            g["sources"].add(c["source_id"])
        cid = c.get("chunk_id") or ""
        if cid and cid not in g["chunk_ids"]:
            g["chunk_ids"].append(cid)
        q = (c.get("quote") or "").strip()
        if q and len(g["quotes"]) < 3 and q not in g["quotes"]:
            g["quotes"].append(q)

    # 筛选达到频次或 emergent 阈值的 OOV
    qualified = [
        g for g in oov_groups.values()
        if g["count"] >= min_oov_freq or (include_emergent and g["emergent_hits"] > 0)
    ]
    qualified.sort(key=lambda g: (-g["count"], -len(g["sources"]), g["cls"], g["name"]))
    qualified = qualified[:max_proposals]

    client = None
    llm_calls = 0
    prompt_tokens = 0
    completion_tokens = 0
    eff_workers = 1
    if use_llm and qualified:
        from ontology.extraction.kggen_v2_extractor import DeepSeekExtractorClient, resolve_max_workers
        client = client_override if client_override is not None else DeepSeekExtractorClient(root=root, model=model)
        eff_workers = resolve_max_workers(max_workers)

    seed_by_id = {r["canonical_id"]: r for r in seed_rows if r.get("canonical_id")}
    top_seeds_list = [_rank_seed_candidates(g["name"], g["cls"], seed_rows, top_k=3) for g in qualified]
    verdicts: List[Optional[Dict[str, Any]]] = [None] * len(qualified)

    if client is not None and qualified:
        def _classify_item(item_g: Dict[str, Any], t_seeds: List[Tuple[float, Dict[str, str]]]) -> Dict[str, Any]:
            cand_desc = [
                {
                    "canonical_id": r["canonical_id"],
                    "canonical_zh": r["canonical_zh"],
                    "parent_id": r.get("parent_id", ""),
                    "aliases": r.get("aliases", ""),
                    "sim": sim,
                }
                for sim, r in t_seeds
            ]
            user_p = (
                f"【涌现 OOV 临床概念】name={item_g['name']}, cls={item_g['cls']}, 出现频次={item_g['count']}, 来源={sorted(item_g['sources'])}\n"
                f"【原文示例引文】{json.dumps(item_g['quotes'][:2], ensure_ascii=False)}\n"
                f"【同类别 Top-3 现有规范种子词】{json.dumps(cand_desc, ensure_ascii=False)}"
            )
            try:
                return client.chat_json(OOV_PAIRWISE_SYSTEM, user_p, max_tokens=2048, temperature=0.0)
            except Exception:
                return _heuristic_classify_oov(item_g["name"], item_g["cls"], t_seeds, seed_by_id=seed_by_id)

        with ThreadPoolExecutor(max_workers=eff_workers) as pool:
            fut_to_idx = {
                pool.submit(_classify_item, g, top_seeds_list[i]): i
                for i, g in enumerate(qualified)
            }
            for fut in as_completed(fut_to_idx):
                verdicts[fut_to_idx[fut]] = fut.result()

    proposals: List[Dict[str, Any]] = []
    for idx, g in enumerate(qualified):
        top_seeds = top_seeds_list[idx]
        verdict = verdicts[idx] if verdicts[idx] is not None else _heuristic_classify_oov(
            g["name"], g["cls"], top_seeds, seed_by_id=seed_by_id
        )

        action = verdict.get("action") or "ADD_AS_NEW_ROOT"
        if action not in ("MERGE_AS_ALIAS", "ADD_AS_SUBCONCEPT", "ADD_AS_NEW_ROOT"):
            action = "ADD_AS_NEW_ROOT"

        # 安全守卫：防止把机构保障要求词误归入非 OrgRequirement
        adr001_warning = ""
        if g["cls"] != "OrgRequirement" and any(k in g["name"] for k in ADR001_ORG_KEYWORDS):
            adr001_warning = "ADR-001 提示：名称含机构保障关键词，请确认类别是否应为 OrgRequirement"

        prop_id = f"PROP-TERM-{sha256_text(g['cls'] + '|' + g['name'], 8).upper()}"
        proposed_cid = ""
        if action != "MERGE_AS_ALIAS":
            proposed_cid = _gen_canonical_id(g["cls"], g["name"], existing_ids)
            existing_ids.add(proposed_cid)
        proposals.append({
            "proposal_id": prop_id,
            "layer": "terminology_v2",
            "asymmetric_safe": True,
            "action": action,
            "cls": g["cls"],
            "term_zh": g["name"],
            "proposed_canonical_id": proposed_cid,
            "target_canonical_id": verdict.get("target_canonical_id") or "",
            "target_canonical_zh": verdict.get("target_canonical_zh") or "",
            "confidence": float(verdict.get("confidence") or 0.8),
            "reason": verdict.get("reason") or "",
            "adr001_warning": adr001_warning,
            "evidence_freq": g["count"],
            "sources": sorted(g["sources"]),
            "affected_chunk_ids": g["chunk_ids"],
            "sample_quotes": g["quotes"],
            "review_status": "pending",
            "created_at": now_iso(),
        })

    # Layer 2: Schema 非对称扩展提案（针对跨 chunk 出现的未知类）
    for ucls, items in unknown_cls_groups.items():
        if len(items) < 2:
            continue
        proposals.append({
            "proposal_id": f"PROP-SCHEMA-{sha256_text(ucls, 8).upper()}",
            "layer": "schema_extension",
            "asymmetric_safe": ucls not in PROTECTED_CORE_CLASSES,
            "action": "PROPOSE_NEW_CLASS",
            "cls": ucls,
            "term_zh": ucls,
            "reason": f"未定义概念类 {ucls} 在语料中出现 {len(items)} 次，建议按非对称合并原则评审是否新增外挂扩展类（不改动核心 7 类与 ADR-001）",
            "evidence_freq": len(items),
            "sources": sorted({x.get("source_id", "") for x in items if x.get("source_id")}),
            "affected_chunk_ids": sorted({x.get("chunk_id", "") for x in items if x.get("chunk_id")}),
            "sample_quotes": [x.get("quote", "") for x in items[:3] if x.get("quote")],
            "review_status": "pending",
            "created_at": now_iso(),
        })

    if client is not None:
        llm_calls = client.total_calls
        prompt_tokens = client.prompt_tokens
        completion_tokens = client.completion_tokens

    summary = {
        "n_oov_groups_scanned": len(oov_groups),
        "n_proposals": len(proposals),
        "by_action": {
            act: sum(1 for p in proposals if p["action"] == act)
            for act in ("MERGE_AS_ALIAS", "ADD_AS_SUBCONCEPT", "ADD_AS_NEW_ROOT", "PROPOSE_NEW_CLASS")
        },
        "core_classes_protected": True,
        "llm_calls": llm_calls,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "generated_at": now_iso(),
    }

    if out_path is not None:
        safe_write_jsonl(out_path, proposals)

    return proposals, summary


def apply_approved_proposals(
    proposals: List[Dict[str, Any]],
    seed_path: Path,
    changelog_path: Path,
    historical_chunks: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    将人工批准（review_status == 'approved'）的非对称术语提案原子合入术语表，
    并反查受影响的历史 chunk（用于局部重归一或局部重抽，绝不重跑全库）。
    """
    rows = load_seed_v2_rows(seed_path)
    if not rows:
        fieldnames = ["canonical_id", "canonical_zh", "canonical_en", "class", "parent_id", "aliases", "unit", "notes"]
    else:
        fieldnames = list(rows[0].keys())

    by_id = {r["canonical_id"]: r for r in rows if r.get("canonical_id")}
    by_norm_name = {norm_ws(r["canonical_zh"]): r for r in rows if r.get("canonical_zh")}
    applied: List[Dict[str, Any]] = []
    new_terms_for_scan: List[str] = []

    for p in proposals:
        if p.get("review_status") != "approved" or p.get("layer") != "terminology_v2":
            continue
        act = p.get("action")
        term_zh = (p.get("term_zh") or "").strip()
        cls = (p.get("cls") or "").strip()
        if not term_zh or cls not in PROTECTED_CORE_CLASSES:
            continue

        if act == "MERGE_AS_ALIAS":
            target = by_id.get(p.get("target_canonical_id", ""))
            if target is None:
                continue
            cur_aliases = [x.strip() for x in (target.get("aliases") or "").split(";") if x.strip()]
            if norm_ws(term_zh) not in {norm_ws(a) for a in cur_aliases} and norm_ws(term_zh) != norm_ws(target["canonical_zh"]):
                cur_aliases.append(term_zh)
                target["aliases"] = ";".join(cur_aliases)
                applied.append({"proposal_id": p["proposal_id"], "op": "MERGE_AS_ALIAS", "term": term_zh, "into": target["canonical_id"]})
                new_terms_for_scan.append(term_zh)

        elif act in ("ADD_AS_SUBCONCEPT", "ADD_AS_NEW_ROOT"):
            if norm_ws(term_zh) in by_norm_name:
                continue
            cid = p.get("proposed_canonical_id") or _gen_canonical_id(cls, term_zh, set(by_id.keys()))
            parent_id = (p.get("target_canonical_id") or "") if act == "ADD_AS_SUBCONCEPT" else ""
            if parent_id and parent_id not in by_id:
                parent_id = ""
            new_row = {
                "canonical_id": cid,
                "canonical_zh": term_zh,
                "canonical_en": "",
                "class": cls,
                "parent_id": parent_id,
                "aliases": "",
                "unit": "",
                "notes": f"V2非对称演化批准({p.get('proposal_id', '')})",
            }
            rows.append(new_row)
            by_id[cid] = new_row
            by_norm_name[norm_ws(term_zh)] = new_row
            applied.append({"proposal_id": p["proposal_id"], "op": act, "term": term_zh, "canonical_id": cid, "parent_id": parent_id})
            new_terms_for_scan.append(term_zh)

    if applied:
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=fieldnames, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
        safe_write_text(seed_path, buf.getvalue(), encoding="utf-8")

        old_log = read_jsonl(changelog_path)
        old_log.append({
            "ts": now_iso(),
            "seed_path": str(seed_path),
            "applied_count": len(applied),
            "changes": applied,
        })
        safe_write_jsonl(changelog_path, old_log)

    # 局部重抽定位：找出历史 chunk 中包含新批准词项的子集
    affected_chunks: List[str] = []
    if historical_chunks and new_terms_for_scan:
        norm_terms = [norm_ws(t) for t in new_terms_for_scan if len(norm_ws(t)) >= 2]
        for ch in historical_chunks:
            txt_n = norm_ws(ch.get("text") or "")
            if any(nt in txt_n for nt in norm_terms):
                affected_chunks.append(ch["chunk_id"])

    return {
        "applied_count": len(applied),
        "changes": applied,
        "total_terms_after": len(rows),
        "affected_historical_chunks": affected_chunks,
    }
