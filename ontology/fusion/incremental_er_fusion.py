# -*- coding: utf-8 -*-
"""
V2 阶段 S4（T5 核心创新）：持久化跨文档增量 ER + 元数据驱动自动跨指南冲突检测与融合
（ontology/fusion/incremental_er_fusion.py）。

理论依据（Hofer et al. 2024 第 4.5 节 ER & Fusion）：
  1. 持久化增量实体消解（Incremental ER）：
     - 保留历史相似度图（sim_edges）与聚类结构（entity_clusters.json），而不只留融合后代表；
     - 轻量 Blocking（同 cls + 字符/2-gram/词干 Top-5）避开 O(N^2) 比较开销；
     - 灰区成对三分类（EQUIVALENT / SUBCONCEPT_OF / DISTINCT），低置信度对输出 P3 灰区决策卡；
     - 支持 n-depth 局部重聚类纠偏（recluster_ndepth）：发现历史错并时仅重算受影响簇的 n-hop 邻域，实现拆簇纠错。
  2. 元数据驱动自动跨指南冲突检测与融合（消除 bitemporal_evolution.py 的硬编码 CROSS_GUIDELINE_TOPICS）：
     - 按 ontology_schema.yaml 中的 functional_slots（函数性单值阈值槽位）与 non_functional_slots（集合互补）分桶；
     - 自动提取跨指南数值阈值特征（血压目标、管理年龄、家庭测压、限盐腰围、运动红线、危象转诊）；
     - 对同桶跨来源条款对执行成对关系分类（CONFLICTS_WITH / SUPERSEDES / COMPLEMENTS）；
     - 结合 TrustYourFriends（authority_rank）× KeepUpToDate（valid_from / publish_year）自动生成仲裁草案与 P1 冲突审核卡。
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import yaml

from ontology.common import (
    PROJECT_ROOT,
    content_fingerprint,
    norm_ws,
    now_iso,
    safe_write_json,
    safe_write_jsonl,
    sanitize_candidate,
    sha256_text,
)

ER_PAIRWISE_SYSTEM = """你是医学知识图谱实体消解（ER）专家，执行 Hofer (2024) 增量 ER 的【成对实体关系判定】。
给定一个新抽取的临床实体与图谱中已有聚类簇的代表实体（同类别），判定三选一关系：
1. EQUIVALENT：严格指向同一真实临床概念（如“居家自测血压”与“家庭血压监测”），应并入该簇；
2. SUBCONCEPT_OF：新实体是已有簇的【独立临床下位子概念】（如“动态血压监测”之于“血压测量”，“妊娠期高血压患者”之于“成人高血压患者”），绝不可塌缩合并，应独立建簇并记录上下位关系；
3. DISTINCT：两个不同的独立临床概念，各自独立建簇。

只输出合法 JSON：
{"relation": "EQUIVALENT|SUBCONCEPT_OF|DISTINCT", "confidence": 0.9, "reason": "简短医学依据"}"""

CONFLICT_PAIRWISE_SYSTEM = """你是临床医学循证指南仲裁专家，执行【跨指南条款冲突与演进关系判定】。
给定同一临床主题下来自不同权威指南的两条原文条款（均带来源、权威层级、生效时间与逐字引文），判定两者关系：
1. CONFLICTS_WITH：同一适用人群/场景下存在明确数值门槛、达标策略或口径边界差异（如 <130/80 一步达标 vs 先 <140/90 后 <130/80 分步达标；或管理年龄 ≥18周岁 vs ≥35岁公卫口径差异）；
2. SUPERSEDES：高权威或新版指南明确更新/替代旧版同条款口径；
3. COMPLEMENTS：两份指南覆盖不同场景、不同指标或不同操作子步骤，属于多源互补而非冲突（如日常测压频次 vs 确诊连续7天测压；或运动处方 vs 运动暂缓血压红线）。

注意：两份条款若同时存在“口径差异”且新版更新了旧版，主关系请优先输出 CONFLICTS_WITH 并在 also_supersedes 标为 true。
只输出合法 JSON：
{"relation": "CONFLICTS_WITH|SUPERSEDES|COMPLEMENTS", "also_supersedes": false, "diff_note": "30~80字精准差异或互补说明", "confidence": 0.9}"""


def load_cluster_store(path: Path) -> Dict[str, Any]:
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and "clusters" in data:
                return data
        except Exception:
            pass
    return {
        "schema_version": "2.0",
        "updated_at": now_iso(),
        "clusters": [],
    }


def save_cluster_store(path: Path, store: Dict[str, Any]) -> Path:
    store["updated_at"] = now_iso()
    return safe_write_json(path, store)


def entity_similarity(a: str, b: str) -> float:
    """轻量中文临床概念相似度（2-gram Dice + 字符 Jaccard + 包含/尾词干信号）。"""
    na, nb = norm_ws(a), norm_ws(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    sa, sb = set(na), set(nb)
    jacc = len(sa & sb) / max(len(sa | sb), 1)
    ba = {na[i:i + 2] for i in range(len(na) - 1)} if len(na) >= 2 else {na}
    bb = {nb[i:i + 2] for i in range(len(nb) - 1)} if len(nb) >= 2 else {nb}
    dice = (2.0 * len(ba & bb)) / max(len(ba) + len(bb), 1)
    score = 0.45 * jacc + 0.55 * dice
    if (na in nb or nb in na) and min(len(na), len(nb)) >= 2:
        score = min(1.0, score + 0.12)
    return round(score, 4)


def _heuristic_er_judge(new_name: str, cluster_name: str, sim: float) -> Dict[str, Any]:
    """离线确定性 ER 灰区判定器（严格遵循防塌缩原则）。"""
    na, nb = norm_ws(new_name), norm_ws(cluster_name)
    # 明确互斥前缀/修饰词绝不合并（防塌缩红线）
    distinct_pairs = [
        ("家庭", "诊室"), ("家庭", "动态"), ("诊室", "动态"),
        ("达标", "未达标"), ("初诊", "随访"), ("首次", "年度"),
        ("随访", "年度"), ("收缩压", "舒张压"), ("有氧", "抗阻"),
    ]
    for x, y in distinct_pairs:
        if (x in na and y in nb) or (y in na and x in nb):
            return {"relation": "DISTINCT", "confidence": 0.92, "reason": f"临床场景/修饰词互斥（{x} vs {y}），严禁合并"}

    # 子串修饰更长 → 细分下位概念（如 “妊娠期高血压患者” vs “高血压患者”，“动态血压监测” vs “血压监测”）
    if len(na) >= len(nb) + 2 and nb in na:
        return {"relation": "SUBCONCEPT_OF", "confidence": 0.86, "reason": f"“{new_name}”含额外临床限定，属“{cluster_name}”的下位独立子概念"}
    if len(nb) >= len(na) + 2 and na in nb:
        return {"relation": "DISTINCT", "confidence": 0.80, "reason": "粒度存在上下位差异，保持独立不合并"}

    if sim >= 0.84:
        return {"relation": "EQUIVALENT", "confidence": 0.85, "reason": f"同类别高相似等价表述（sim={sim:.2f}）"}
    if sim >= 0.65:
        # 故意落入低置信灰区，生成 P3 审核卡供专家定夺
        return {"relation": "EQUIVALENT", "confidence": 0.70, "reason": f"灰区疑似同义概念（sim={sim:.2f}），需人工复核确认"}
    return {"relation": "DISTINCT", "confidence": 0.82, "reason": f"相似度不足（sim={sim:.2f}），独立建簇"}


def run_incremental_er(
    candidates: List[Dict[str, Any]],
    cluster_store: Dict[str, Any],
    exact_terms: Optional[Dict[str, Tuple[str, str, str]]] = None,
    gray_low: float = 0.60,
    gray_high: float = 0.92,
    use_llm: bool = False,
    root: Path = PROJECT_ROOT,
    model: str = "deepseek-flash",
) -> Dict[str, Any]:
    """
    对增量候选执行持久化跨文档实体消解（Blocking → Tiered Matching → Incremental Clustering）。
    返回更新后的 candidates、cluster_store、er_gray_cards 与统计指标。
    """
    clusters: List[Dict[str, Any]] = list(cluster_store.get("clusters") or [])
    by_id: Dict[str, Dict[str, Any]] = {c["cluster_id"]: c for c in clusters}
    by_cls_exact: Dict[Tuple[str, str], str] = {}
    for c in clusters:
        cls = c["cls"]
        for nm in [c["canonical_name"]] + list(c.get("aliases") or []):
            if norm_ws(nm):
                by_cls_exact[(cls, norm_ws(nm))] = c["cluster_id"]

    # 预热术语表中的稳定种子簇（确保已知规范词有一致 cluster_id）
    if exact_terms:
        seen_cid = set()
        for _k, (tid, czh, tcls) in exact_terms.items():
            if tid in seen_cid:
                continue
            seen_cid.add(tid)
            if (tcls, norm_ws(czh)) not in by_cls_exact:
                clu_id = f"CLU-{tid}"
                if clu_id not in by_id:
                    clu = {
                        "cluster_id": clu_id,
                        "cls": tcls,
                        "canonical_name": czh,
                        "parent_cluster_id": "",
                        "aliases": [],
                        "members": [],
                        "sim_edges": [],
                        "seed_id": tid,
                    }
                    clusters.append(clu)
                    by_id[clu_id] = clu
                by_cls_exact[(tcls, norm_ws(czh))] = clu_id

    client = None
    if use_llm:
        from ontology.extraction.kggen_v2_extractor import DeepSeekExtractorClient
        client = DeepSeekExtractorClient(root=root, model=model)

    er_gray_cards: List[Dict[str, Any]] = []
    name_remap: Dict[Tuple[str, str], str] = {}  # (cls, norm_old) -> canonical_name
    stats = {
        "entities_processed": 0,
        "exact_attached": 0,
        "auto_merged": 0,
        "subconcept_created": 0,
        "new_clusters_created": 0,
        "gray_cards_emitted": 0,
        "llm_calls": 0,
        "prompt_tokens": 0,
        "completion_tokens": 0,
    }

    resolved_rows: List[Dict[str, Any]] = []
    entity_rows = [sanitize_candidate(c) for c in candidates if c.get("kind") == "entity" and c.get("status", "pass") != "blocked"]
    rel_rows = [sanitize_candidate(c) for c in candidates if c.get("kind") == "relation" and c.get("status", "pass") != "blocked"]

    for ent in entity_rows:
        stats["entities_processed"] += 1
        cls = ent.get("cls") or ""
        eff_name = (ent.get("canonical_name") or ent.get("name") or "").strip()
        fp = ent.get("content_fingerprint") or content_fingerprint(ent)
        if not cls or not eff_name:
            resolved_rows.append(ent)
            continue

        # 1) 精确命中现有簇（0 LLM 成本）
        hit_cid = by_cls_exact.get((cls, norm_ws(eff_name)))
        if hit_cid and hit_cid in by_id:
            clu = by_id[hit_cid]
            _attach_member(clu, ent, fp)
            ent["cluster_id"] = hit_cid
            ent["resolved_name"] = clu["canonical_name"]
            stats["exact_attached"] += 1
            resolved_rows.append(ent)
            continue

        # 2) Blocking：同 cls 内 Top-5 候选簇
        same_cls_clus = [c for c in clusters if c["cls"] == cls]
        scored_clus: List[Tuple[float, Dict[str, Any]]] = []
        for clu in same_cls_clus:
            names = [clu["canonical_name"]] + list(clu.get("aliases") or [])
            best = max((entity_similarity(eff_name, nm) for nm in names if nm), default=0.0)
            if best >= gray_low:
                scored_clus.append((best, clu))
        scored_clus.sort(key=lambda x: (-x[0], x[1]["cluster_id"]))
        top_cands = scored_clus[:5]

        # Recommendation 逐条条款差异细微，仅超高相似（>=0.82）才触发 ER 合并，避免误合并不同规范条款
        eff_gray_low = 0.82 if cls == "Recommendation" else gray_low
        top_cands = [(s, c) for s, c in top_cands if s >= eff_gray_low]

        if not top_cands:
            clu = _create_cluster(clusters, by_id, by_cls_exact, ent, fp, parent_cluster_id="")
            ent["cluster_id"] = clu["cluster_id"]
            ent["resolved_name"] = clu["canonical_name"]
            stats["new_clusters_created"] += 1
            resolved_rows.append(ent)
            continue

        best_sim, best_clu = top_cands[0]
        if best_sim >= gray_high:
            verdict = {"relation": "EQUIVALENT", "confidence": 0.95, "reason": f"超高相似度自动归簇(sim={best_sim:.2f})"}
        elif client is not None:
            user_p = (
                f"【新抽取实体】cls={cls}, name={eff_name}, source={ent.get('source_id','')}, quote={(ent.get('quote') or '')[:90]}\n"
                f"【已有图谱簇代表】cluster_id={best_clu['cluster_id']}, canonical_name={best_clu['canonical_name']}, "
                f"aliases={best_clu.get('aliases', [])[:5]}, 字符相似度={best_sim:.2f}"
            )
            try:
                verdict = client.chat_json(ER_PAIRWISE_SYSTEM, user_p, max_tokens=1536, temperature=0.0)
            except Exception:
                verdict = _heuristic_er_judge(eff_name, best_clu["canonical_name"], best_sim)
        else:
            verdict = _heuristic_er_judge(eff_name, best_clu["canonical_name"], best_sim)

        rel_kind = (verdict.get("relation") or "DISTINCT").upper()
        conf = float(verdict.get("confidence") or 0.75)

        if rel_kind == "EQUIVALENT" and conf >= 0.80:
            _attach_member(best_clu, ent, fp)
            if eff_name not in best_clu["aliases"] and norm_ws(eff_name) != norm_ws(best_clu["canonical_name"]):
                best_clu["aliases"].append(eff_name)
                by_cls_exact[(cls, norm_ws(eff_name))] = best_clu["cluster_id"]
            best_clu["sim_edges"].append({
                "u": fp,
                "v": best_clu["cluster_id"],
                "u_name": eff_name,
                "v_name": best_clu["canonical_name"],
                "sim": best_sim,
                "judge": "EQUIVALENT",
                "confidence": conf,
                "reason": verdict.get("reason", ""),
                "verified_by": "auto_llm" if client else "auto_rule",
            })
            ent["cluster_id"] = best_clu["cluster_id"]
            ent["resolved_name"] = best_clu["canonical_name"]
            name_remap[(cls, norm_ws(eff_name))] = best_clu["canonical_name"]
            stats["auto_merged"] += 1
        elif rel_kind == "EQUIVALENT" and conf < 0.80:
            # 灰区低置信度 → 暂独立建簇 + 记跨簇相似边 + 发 P3 灰区审核卡
            clu = _create_cluster(clusters, by_id, by_cls_exact, ent, fp, parent_cluster_id="")
            clu["sim_edges"].append({
                "u": clu["cluster_id"],
                "v": best_clu["cluster_id"],
                "u_name": eff_name,
                "v_name": best_clu["canonical_name"],
                "sim": best_sim,
                "judge": "GRAY_CANDIDATE",
                "confidence": conf,
                "reason": verdict.get("reason", ""),
                "verified_by": "pending_human",
            })
            ent["cluster_id"] = clu["cluster_id"]
            ent["resolved_name"] = clu["canonical_name"]
            er_gray_cards.append({
                "pack_id": f"PACK-ER-{sha256_text(clu['cluster_id'] + '|' + best_clu['cluster_id'], 8).upper()}",
                "pack_type": "P3_ER_GRAY_ZONE",
                "cls": cls,
                "entity_a": {"cluster_id": clu["cluster_id"], "name": eff_name, "source_id": ent.get("source_id", ""), "quote": ent.get("quote", "")},
                "entity_b": {"cluster_id": best_clu["cluster_id"], "name": best_clu["canonical_name"], "aliases": best_clu.get("aliases", [])[:5]},
                "similarity": best_sim,
                "auto_suggestion": "MERGE_OR_KEEP_SEPARATE",
                "confidence": conf,
                "reason": verdict.get("reason", ""),
                "content_fingerprint": fp,
            })
            stats["gray_cards_emitted"] += 1
        elif rel_kind == "SUBCONCEPT_OF":
            clu = _create_cluster(clusters, by_id, by_cls_exact, ent, fp, parent_cluster_id=best_clu["cluster_id"])
            clu["sim_edges"].append({
                "u": clu["cluster_id"],
                "v": best_clu["cluster_id"],
                "u_name": eff_name,
                "v_name": best_clu["canonical_name"],
                "sim": best_sim,
                "judge": "SUBCONCEPT_OF",
                "confidence": conf,
                "reason": verdict.get("reason", ""),
                "verified_by": "auto_llm" if client else "auto_rule",
            })
            ent["cluster_id"] = clu["cluster_id"]
            ent["resolved_name"] = clu["canonical_name"]
            stats["subconcept_created"] += 1
        else:
            clu = _create_cluster(clusters, by_id, by_cls_exact, ent, fp, parent_cluster_id="")
            ent["cluster_id"] = clu["cluster_id"]
            ent["resolved_name"] = clu["canonical_name"]
            stats["new_clusters_created"] += 1

        resolved_rows.append(ent)

    # 同步重写关系端点名称，保持图谱连贯
    flat_remap = {k[1]: v for k, v in name_remap.items()}
    for rel in rel_rows:
        fr = (rel.get("from") or "").strip()
        to = (rel.get("to") or "").strip()
        if norm_ws(fr) in flat_remap:
            rel["from"] = flat_remap[norm_ws(fr)]
        if norm_ws(to) in flat_remap:
            rel["to"] = flat_remap[norm_ws(to)]
        resolved_rows.append(rel)

    if client is not None:
        stats["llm_calls"] = client.total_calls
        stats["prompt_tokens"] = client.prompt_tokens
        stats["completion_tokens"] = client.completion_tokens

    new_store = {
        "schema_version": "2.0",
        "updated_at": now_iso(),
        "n_clusters": len(clusters),
        "clusters": clusters,
    }
    return {
        "resolved_candidates": resolved_rows,
        "cluster_store": new_store,
        "er_gray_cards": er_gray_cards,
        "stats": stats,
    }


def _attach_member(clu: Dict[str, Any], ent: Dict[str, Any], fp: str) -> None:
    if any(m.get("fingerprint") == fp for m in clu["members"]):
        return
    clu["members"].append({
        "fingerprint": fp,
        "surface_name": ent.get("name", ""),
        "source_id": ent.get("source_id", ""),
        "chunk_id": ent.get("chunk_id", ""),
        "modality": ent.get("modality", "text"),
        "quote": (ent.get("quote") or "")[:120],
    })


def _create_cluster(
    clusters: List[Dict[str, Any]],
    by_id: Dict[str, Dict[str, Any]],
    by_cls_exact: Dict[Tuple[str, str], str],
    ent: Dict[str, Any],
    fp: str,
    parent_cluster_id: str = "",
) -> Dict[str, Any]:
    cls = ent.get("cls") or "Entity"
    nm = (ent.get("canonical_name") or ent.get("name") or "").strip()
    clu_id = f"CLU-{cls[:3].upper()}-{sha256_text(cls + '|' + norm_ws(nm), 8).upper()}"
    if clu_id in by_id:
        _attach_member(by_id[clu_id], ent, fp)
        return by_id[clu_id]
    clu = {
        "cluster_id": clu_id,
        "cls": cls,
        "canonical_name": nm,
        "parent_cluster_id": parent_cluster_id,
        "aliases": [],
        "members": [],
        "sim_edges": [],
        "seed_id": ent.get("canonical_id", ""),
    }
    _attach_member(clu, ent, fp)
    clusters.append(clu)
    by_id[clu_id] = clu
    by_cls_exact[(cls, norm_ws(nm))] = clu_id
    return clu


def recluster_ndepth(
    cluster_store: Dict[str, Any],
    target_cluster_id: str,
    split_surface_names: List[str],
    depth: int = 1,
) -> Dict[str, Any]:
    """
    Hofer (2024) 4.5 节 n-depth 增量局部重聚类纠偏：
      - 当新证据或人工审核发现 target_cluster_id 内存在错并成员（如把“动态血压监测”错并进“家庭血压监测”）时，
        仅锁定该簇及其 depth 跳相似邻域，移除错误相似边并将被拆成员独立成新簇，绝不触碰图谱其余簇。
    """
    clusters = list(cluster_store.get("clusters") or [])
    by_id = {c["cluster_id"]: c for c in clusters}
    if target_cluster_id not in by_id:
        return {"reclustered": False, "reason": "cluster_not_found", "cluster_store": cluster_store}

    # 收集 depth 跳内受影响邻域簇 ID（用于范围审计）
    visited: Set[str] = {target_cluster_id}
    frontier: Set[str] = {target_cluster_id}
    for _ in range(max(depth, 0)):
        nxt: Set[str] = set()
        for cid in frontier:
            c = by_id.get(cid)
            if not c:
                continue
            for edge in c.get("sim_edges") or []:
                for ep in (edge.get("u"), edge.get("v")):
                    if ep in by_id and ep not in visited:
                        nxt.add(ep)
            if c.get("parent_cluster_id") in by_id and c["parent_cluster_id"] not in visited:
                nxt.add(c["parent_cluster_id"])
        visited |= nxt
        frontier = nxt

    split_norms = {norm_ws(x) for x in split_surface_names if norm_ws(x)}
    target = by_id[target_cluster_id]

    kept_members = []
    moved_members = []
    for m in target.get("members") or []:
        if norm_ws(m.get("surface_name", "")) in split_norms:
            moved_members.append(m)
        else:
            kept_members.append(m)

    if not moved_members:
        return {
            "reclustered": False,
            "reason": "no_matching_members_to_split",
            "neighborhood_touched": sorted(visited),
            "cluster_store": cluster_store,
        }

    # 更新原簇：移除被拆成员、别名和错误等价边
    target["members"] = kept_members
    target["aliases"] = [a for a in (target.get("aliases") or []) if norm_ws(a) not in split_norms]
    target["sim_edges"] = [
        e for e in (target.get("sim_edges") or [])
        if norm_ws(e.get("u_name", "")) not in split_norms and norm_ws(e.get("v_name", "")) not in split_norms
    ]

    # 按 surface_name 聚合创建独立新簇，并记录 human_split 负边防止下次再误并
    new_clusters_created = []
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for m in moved_members:
        grouped.setdefault(norm_ws(m["surface_name"]), []).append(m)

    for _kn, mlist in grouped.items():
        canon_nm = mlist[0]["surface_name"]
        new_cid = f"CLU-{target['cls'][:3].upper()}-{sha256_text(target['cls'] + '|' + norm_ws(canon_nm) + '|split', 8).upper()}"
        new_clu = {
            "cluster_id": new_cid,
            "cls": target["cls"],
            "canonical_name": canon_nm,
            "parent_cluster_id": target.get("parent_cluster_id") or "",
            "aliases": [],
            "members": mlist,
            "sim_edges": [{
                "u": new_cid,
                "v": target_cluster_id,
                "u_name": canon_nm,
                "v_name": target["canonical_name"],
                "sim": entity_similarity(canon_nm, target["canonical_name"]),
                "judge": "MUST_NOT_LINK",
                "confidence": 1.0,
                "reason": "n-depth 局部重聚类纠偏拆簇",
                "verified_by": "human_recluster",
            }],
            "seed_id": "",
        }
        clusters.append(new_clu)
        new_clusters_created.append(new_cid)

    updated_store = {
        "schema_version": "2.0",
        "updated_at": now_iso(),
        "n_clusters": len(clusters),
        "clusters": clusters,
    }
    return {
        "reclustered": True,
        "depth": depth,
        "neighborhood_touched": sorted(visited),
        "untouched_clusters": len(clusters) - len(visited) - len(new_clusters_created),
        "split_from": target_cluster_id,
        "new_clusters_created": new_clusters_created,
        "moved_member_count": len(moved_members),
        "cluster_store": updated_store,
    }


# ------------------------------------------------------------------
# Part B：元数据驱动的自动跨指南冲突检测与融合（消除硬编码 CROSS_GUIDELINE_TOPICS）
# ------------------------------------------------------------------
RE_BP_VAL = re.compile(r"\d{2,3}\s*/\s*\d{2,3}\s*(?:mmHg)?", re.I)
RE_AGE_VAL = re.compile(r"(?:[≥>=＜<]\s*)?\d{2}\s*(?:周岁|岁)")
RE_SALT_VAL = re.compile(r"(?:[＜<]\s*)?\d+(?:\.\d+)?\s*(?:g|克|mg|毫克)", re.I)
RE_WAIST_VAL = re.compile(r"(?:[＜<]\s*)?\d{2,3}\s*cm", re.I)


def extract_threshold_signatures(text: str) -> Dict[str, List[str]]:
    """提取临床规范条款中的结构化数值阈值签名（先去 PDF 断行空白，防 18\\n周岁 漏提）。"""
    t = norm_ws(text or "")
    return {
        "bp": sorted({m.group(0).replace("mmhg", "mmHg") for m in RE_BP_VAL.finditer(t)}),
        "age": sorted({m.group(0) for m in RE_AGE_VAL.finditer(t)}),
        "salt": sorted({m.group(0) for m in RE_SALT_VAL.finditer(t)}),
        "waist": sorted({m.group(0) for m in RE_WAIST_VAL.finditer(t)}),
    }


def _score_slot_match(text: str, slot: Dict[str, Any]) -> int:
    t = norm_ws(text or "")
    hits = 0
    for raw_kw in (slot.get("keywords") or []):
        kw = norm_ws(str(raw_kw or ""))
        if kw and kw in t:
            hits += 1
    return hits


def _extract_focused_snippet(full_text: str, keywords: List[Any], max_len: int = 380) -> str:
    """在长文本块中滑窗挑选【槽位关键词 + 临床数值阈值密度最高】的原文窗口，精准聚焦核心规范句。"""
    txt = (full_text or "").strip()
    if len(txt) <= max_len:
        return txt
    kws = [norm_ws(str(k or "")) for k in keywords if norm_ws(str(k or ""))]
    best_score = -1
    best_start = 0
    step = 80
    for start in range(0, max(1, len(txt) - max_len + 1), step):
        win = txt[start:start + max_len]
        wn = norm_ws(win)
        kw_hits = sum(1 for k in kws if k in wn)
        sigs = extract_threshold_signatures(win)
        sig_hits = sum(len(v) for v in sigs.values())
        score = kw_hits * 4 + min(sig_hits, 5) * 3
        if score > best_score:
            best_score = score
            best_start = start
    return txt[best_start:best_start + max_len].strip()


def _heuristic_conflict_judge(
    slot: Dict[str, Any],
    ca: Dict[str, Any],
    cb: Dict[str, Any],
) -> Dict[str, Any]:
    """离线确定性跨指南冲突判定器（依据聚焦原文中的主次阈值顺序与数值集合差异）。"""
    val_type = slot.get("value_type", "")
    qa = norm_ws(ca["quote"] + " " + ca.get("stance", ""))
    qb = norm_ws(cb["quote"] + " " + cb.get("stance", ""))
    sa = extract_threshold_signatures(qa)
    sb = extract_threshold_signatures(qb)

    if val_type == "bp_threshold":
        stepwise_a = bool(re.search(r"140/90.{0,24}(?:耐受|进一步|可降至).{0,16}130/80", qa))
        stepwise_b = bool(re.search(r"140/90.{0,24}(?:耐受|进一步|可降至).{0,16}130/80", qb))
        direct_a = ("130/80" in qa) and not stepwise_a
        direct_b = ("130/80" in qb) and not stepwise_b
        if (direct_a and stepwise_b) or (direct_b and stepwise_a):
            return {
                "relation": "CONFLICTS_WITH",
                "also_supersedes": True,
                "diff_note": "口径收紧差异：一方对一般/<80岁患者直接一步推荐<130/80 mmHg，另一方采取先<140/90再耐受降至<130/80的分步策略",
                "confidence": 0.90,
            }
        return {
            "relation": "COMPLEMENTS",
            "also_supersedes": False,
            "diff_note": "两份指南在降压目标原则或分龄段细则上互为补充引用",
            "confidence": 0.85,
        }

    if val_type == "age_threshold":
        has_18_a, has_35_a = ("18周岁" in qa or "18岁" in qa), ("35岁" in qa)
        has_18_b, has_35_b = ("18周岁" in qb or "18岁" in qb), ("35岁" in qb)
        if (has_18_a and not has_35_a and has_35_b) or (has_18_b and not has_35_b and has_35_a):
            return {
                "relation": "CONFLICTS_WITH",
                "also_supersedes": False,
                "diff_note": "管理年龄口径差异：临床卫生行业标准/基层指南覆盖≥18周岁成人，基本公卫考核口径聚焦≥35岁患者",
                "confidence": 0.92,
            }
        return {
            "relation": "COMPLEMENTS",
            "also_supersedes": False,
            "diff_note": "两份文档对筛查与管理年龄范围口径一致并互为补充",
            "confidence": 0.86,
        }

    return {
        "relation": "COMPLEMENTS",
        "also_supersedes": False,
        "diff_note": f"两份来源在“{slot.get('topic_name', '')}”主题下数值一致或场景互补",
        "confidence": 0.84,
    }


def detect_cross_guideline_conflicts(
    clauses_or_candidates: List[Dict[str, Any]],
    root: Path = PROJECT_ROOT,
    manifest: Optional[Dict[str, Any]] = None,
    schema_path: Optional[Path] = None,
    use_llm: bool = False,
    model: str = "deepseek-flash",
    out_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    元数据驱动的自动跨指南冲突检测与融合（替代手工硬编码 CROSS_GUIDELINE_TOPICS）：
      1. 消费 ontology_schema.yaml 中的 functional_slots 定义；
      2. 自动按槽位对多来源条款分桶（Blocking），筛出 >=2 份不同来源的跨源主题桶；
      3. 成对判定 CONFLICTS_WITH / SUPERSEDES / COMPLEMENTS；
      4. 按 TrustYourFriends(authority_rank) × KeepUpToDate(valid_from/publish_year) 自动生成仲裁草案与 P1 冲突审核卡。
    """
    sp = schema_path or (root / "ontology" / "schema" / "ontology_schema.yaml")
    schema = yaml.safe_load(sp.read_text(encoding="utf-8"))
    slots = ((schema.get("fusion_policy") or {}).get("functional_slots") or [])

    # 加载信源权威度与双时序元数据
    src_meta: Dict[str, Dict[str, Any]] = {}
    if manifest and manifest.get("sources"):
        src_meta = dict(manifest["sources"])
    else:
        prof = yaml.safe_load((root / "skills" / "domain_profile.yaml").read_text(encoding="utf-8")).get("medical", {})
        for sid, ainfo in (prof.get("authority_levels") or {}).items():
            src_meta[sid] = dict(ainfo, source_id=sid, title=sid)

    # 将输入统一规整为候选条款视图（支持直接传抽取候选，也支持传文本 chunk）
    normalized_items: List[Dict[str, Any]] = []
    for raw in clauses_or_candidates:
        if raw.get("kind") == "relation":
            continue
        if raw.get("status") == "blocked":
            continue
        quote = (raw.get("quote") or raw.get("text") or "").strip()
        if len(quote) < 12:
            continue
        sid = (raw.get("source_id") or "").strip()
        if not sid:
            continue
        stance = (raw.get("stance") or raw.get("name") or (raw.get("props") or {}).get("text") or quote[:80]).strip()
        normalized_items.append({
            "source_id": sid,
            "chunk_id": raw.get("chunk_id") or "",
            "page": int(raw.get("page") or 0),
            "stance": stance,
            "full_text": quote,
            "quote": quote[:450],
            "population": (raw.get("population") or (raw.get("props") or {}).get("condition") or "适用人群见原文").strip(),
            "modality": raw.get("modality", "text"),
            "content_fingerprint": raw.get("content_fingerprint") or content_fingerprint(raw),
        })

    client = None
    if use_llm:
        from ontology.extraction.kggen_v2_extractor import DeepSeekExtractorClient
        client = DeepSeekExtractorClient(root=root, model=model)

    discovered_topics: List[Dict[str, Any]] = []
    conflict_cards: List[Dict[str, Any]] = []

    for slot in slots:
        slot_id = slot["id"]
        topic_id = slot_id.replace("SLOT-", "TOPIC-")
        topic_name = slot["topic_name"]

        # 按来源挑出该槽位相关度最高（且含关键数值信号优先）的代表条款
        best_by_source: Dict[str, Tuple[int, Dict[str, Any]]] = {}
        for item in normalized_items:
            combined = f"{item['stance']} {item['full_text']}"
            hits = _score_slot_match(combined, slot)
            if hits < 2:
                continue
            sigs = extract_threshold_signatures(combined)
            sig_bonus = sum(len(v) for v in sigs.values())
            score = hits * 3 + min(sig_bonus, 4)
            sid = item["source_id"]
            if sid not in best_by_source or score > best_by_source[sid][0]:
                best_by_source[sid] = (score, item)

        if len(best_by_source) < 2:
            continue

        # 按权威等级 + 生效时间排序（TrustYourFriends × KeepUpToDate）
        clauses: List[Dict[str, Any]] = []
        for sid, (_sc, item) in best_by_source.items():
            sm = src_meta.get(sid, {})
            arank = int(sm.get("authority_rank", 4))
            vfrom = str(sm.get("valid_from") or sm.get("effective_date") or sm.get("publish_date") or "2024-01-01")
            pyear = int(sm.get("publish_year") or (int(vfrom[:4]) if vfrom[:4].isdigit() else 2024))
            cid_short = f"AUTO-{topic_id.replace('TOPIC-', '')}-{sid}"
            focused_q = _extract_focused_snippet(item["full_text"], slot.get("keywords") or [], max_len=380)
            clauses.append({
                "clause_id": cid_short,
                "source_id": sid,
                "document_title": sm.get("title") or sid,
                "authority_rank": arank,
                "authority_label": sm.get("authority_label") or f"权威级{arank}",
                "valid_from": vfrom,
                "publish_year": pyear,
                "page": item["page"],
                "chunk_id": item["chunk_id"],
                "population": item["population"],
                "stance": item["stance"],
                "quote": focused_q,
                "thresholds": extract_threshold_signatures(focused_q),
            })

        clauses.sort(key=lambda c: (c["authority_rank"], -c["publish_year"], c["source_id"]))

        # 成对跨源关系判定（最高权威条款与其他来源配对，以及次权威对间比对，保持线性小开销）
        relations: List[Dict[str, Any]] = []
        for i in range(len(clauses)):
            for j in range(i + 1, len(clauses)):
                ca, cb = clauses[i], clauses[j]
                if client is not None:
                    user_p = (
                        f"【临床主题】{topic_name}（槽位类型：{slot.get('value_type')}）\n"
                        f"【条款 A】{ca['source_id']} ({ca['authority_label']}, valid_from={ca['valid_from']})\n"
                        f"立场：{ca['stance']}\n原文：{ca['quote'][:450]}\n\n"
                        f"【条款 B】{cb['source_id']} ({cb['authority_label']}, valid_from={cb['valid_from']})\n"
                        f"立场：{cb['stance']}\n原文：{cb['quote'][:450]}"
                    )
                    try:
                        res = client.chat_json(CONFLICT_PAIRWISE_SYSTEM, user_p, max_tokens=2048, temperature=0.0)
                    except Exception:
                        res = _heuristic_conflict_judge(slot, ca, cb)
                else:
                    res = _heuristic_conflict_judge(slot, ca, cb)

                rel_t = (res.get("relation") or "COMPLEMENTS").upper()
                if rel_t not in ("CONFLICTS_WITH", "SUPERSEDES", "COMPLEMENTS"):
                    rel_t = "COMPLEMENTS"
                diff_note = str(res.get("diff_note") or "").strip()
                conf = float(res.get("confidence") or 0.85)
                relations.append({
                    "from_clause": ca["clause_id"],
                    "relation": rel_t,
                    "to_clause": cb["clause_id"],
                    "diff_note": diff_note,
                    "confidence": conf,
                })
                if res.get("also_supersedes") and rel_t == "CONFLICTS_WITH":
                    # 较新/较高权威方 SUPERSEDES 较旧方
                    newer, older = (ca, cb) if (ca["publish_year"], -ca["authority_rank"]) >= (cb["publish_year"], -cb["authority_rank"]) else (cb, ca)
                    relations.append({
                        "from_clause": newer["clause_id"],
                        "relation": "SUPERSEDES",
                        "to_clause": older["clause_id"],
                        "diff_note": f"双时序更新：{newer['source_id']}({newer['publish_year']}) 在时间与权威维度更新 {older['source_id']}({older['publish_year']})",
                        "confidence": conf,
                    })

        has_conflict = any(r["relation"] == "CONFLICTS_WITH" for r in relations)
        top_c = clauses[0]
        if has_conflict:
            conflict_notes = "；".join(r["diff_note"] for r in relations if r["relation"] == "CONFLICTS_WITH" and r["diff_note"])
            arb_rule = (
                f"【自动元数据仲裁草案】依据权威层级优先（{top_c['source_id']} {top_c['authority_label']}, "
                f"rank={top_c['authority_rank']}, valid_from={top_c['valid_from']}）× 时效性原则优先采纳高位标准；"
                f"检出跨指南口径差异：{conflict_notes}。"
            )
        else:
            arb_rule = (
                f"【自动元数据融合草案】{len(clauses)} 份权威文档核心口径一致或场景互补，以最高权威来源 "
                f"{top_c['source_id']} ({top_c['authority_label']}) 为主干联合互补呈现。"
            )

        topic_obj = {
            "topic_id": topic_id,
            "slot_id": slot_id,
            "topic_name": topic_name,
            "keywords": slot.get("keywords") or [],
            "n_sources": len(clauses),
            "highest_authority_source": f"{top_c['source_id']} ({top_c['authority_label']})",
            "has_explicit_conflict": has_conflict,
            "arbitration_rule": arb_rule,
            "clauses": clauses,
            "relations": relations,
            "auto_discovered": True,
        }
        discovered_topics.append(topic_obj)

        # 生成 P1 冲突仲裁审核卡（冲突类置顶，互补类降级或供快速确认）
        conflict_cards.append({
            "pack_id": f"PACK-CONF-{topic_id}",
            "pack_type": "P1_CONFLICT_ARBITRATION",
            "priority": 0 if has_conflict else 1,
            "topic_id": topic_id,
            "topic_name": topic_name,
            "has_explicit_conflict": has_conflict,
            "n_sources": len(clauses),
            "highest_authority_source": topic_obj["highest_authority_source"],
            "auto_arbitration_draft": arb_rule,
            "clauses": [
                {
                    "clause_id": c["clause_id"],
                    "source_id": c["source_id"],
                    "authority_rank": c["authority_rank"],
                    "valid_from": c["valid_from"],
                    "page": c["page"],
                    "chunk_id": c["chunk_id"],
                    "quote": c["quote"][:220],
                }
                for c in clauses
            ],
            "relations": relations,
            "content_fingerprint": "fp_" + sha256_text(topic_id + "|" + "|".join(c["chunk_id"] for c in clauses), 16),
        })

    conflict_cards.sort(key=lambda x: (x["priority"], x["topic_id"]))
    summary = {
        "n_slots_defined": len(slots),
        "n_topics_discovered": len(discovered_topics),
        "n_explicit_conflicts": sum(1 for t in discovered_topics if t["has_explicit_conflict"]),
        "n_complements_only": sum(1 for t in discovered_topics if not t["has_explicit_conflict"]),
        "n_conflict_cards": len(conflict_cards),
        "llm_calls": client.total_calls if client else 0,
        "prompt_tokens": client.prompt_tokens if client else 0,
        "completion_tokens": client.completion_tokens if client else 0,
        "generated_at": now_iso(),
    }

    if out_dir is not None:
        safe_write_json(out_dir / "discovered_topics.json", {"summary": summary, "topics": discovered_topics})
        safe_write_jsonl(out_dir / "conflict_cards.jsonl", conflict_cards)

    return {
        "topics": discovered_topics,
        "conflict_cards": conflict_cards,
        "summary": summary,
    }
