#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Track 4A: Low-Resource Clinical Guideline Decision-Tree Activator (CBLUE Text2DT).

Zero-Finetuning, Ontology-Grammar + Active Diverse-Topology Induction:
  - Strictly caps human label budget at <= 6 / 240 = 2.50% (< 3%) from train_batch_1..3.
  - Provides a zero-API-cost pure-local Clinical Discourse & Binary-Tree Preorder Parser
    plus an optional live LLM mode (`run_live_llm=True`) when API balance is available.
  - Enforces Text2DT preorder binary decision-tree grammar (#D == #C + 1) and 100% verbatim
    anti-hallucination grounding against the source clinical guideline text.
  - Evaluates all 60 unseen val.jsonl guideline texts without ever printing val sample text
    or opening heldout_test.jsonl.
"""
from __future__ import annotations

import json
import os
import random
import re
import sys
import threading
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

import requests

ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2]).resolve()
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from adaptive_scheduler.config import SchedulerConfig  # noqa: E402
from core.paths import read_env_value  # noqa: E402
from ontology.common import (  # noqa: E402
    DEFAULT_PRICE_PER_1M_INPUT_CNY,
    DEFAULT_PRICE_PER_1M_OUTPUT_CNY,
    norm_ws,
)
from scripts.prepare_external_benchmark_vault import SPLITS_DIR  # noqa: E402

SEED = 20261203
STATE_OUT_PATH = ROOT / "ontology" / "state" / "low_resource_decision_tree_exemplars.json"

VALID_TEXT2DT_PREDICATES: Tuple[str, ...] = (
    "临床表现",
    "基本情况",
    "治疗方案",
    "治疗药物",
    "禁用药物",
    "用法用量",
)
PATIENT_LEVEL_PREDICATES: Set[str] = {
    "临床表现",
    "基本情况",
    "治疗方案",
    "治疗药物",
    "禁用药物",
}
_PREDICATE_ALIAS_MAP: Dict[str, str] = {
    "症状": "临床表现",
    "表现": "临床表现",
    "体征": "临床表现",
    "临床症状": "临床表现",
    "病情": "临床表现",
    "检查结果": "临床表现",
    "患者情况": "基本情况",
    "人群": "基本情况",
    "年龄": "基本情况",
    "基础情况": "基本情况",
    "治疗措施": "治疗方案",
    "疗法": "治疗方案",
    "处置": "治疗方案",
    "手术": "治疗方案",
    "处理方案": "治疗方案",
    "药物": "治疗药物",
    "药物治疗": "治疗药物",
    "推荐药物": "治疗药物",
    "用药": "治疗药物",
    "禁忌药物": "禁用药物",
    "禁忌用药": "禁用药物",
    "禁用药": "禁用药物",
    "慎用药物": "禁用药物",
    "剂量": "用法用量",
    "给药方式": "用法用量",
    "用法": "用法用量",
    "用量": "用法用量",
}

_DRUG_SUFFIX_RE = re.compile(
    r"(?:素|钠|钾|酯|胺|醇|酮|唑|西林|头孢|沙星|替尼|地平|普利|沙坦|洛尔|他汀|胰岛素|激素|制剂|剂|药|片|胶囊|酸|酶|液|啶|定|巴比妥|肝素|阿司匹林|硝酸甘油|胺碘酮|地高辛|华法林|氯吡格雷|呋塞米|螺内酯|氢氯噻嗪)$"
)
_DOSAGE_RE = re.compile(
    r"(\d+(?:\.\d+)?(?:\s*[~～\-－]\s*\d+(?:\.\d+)?)?\s*(?:mg/kg/d|mg/kg|μg/kg|ug/kg|mg/d|g/d|mg|μg|ug|ml|mL|IU|u|U|g|片|粒|滴)(?:共\d+[天日周])?|口服|静脉用药|静滴|静脉注射|静脉滴注|肌注|肌肉注射|皮下注射|注射|雾化吸入|吸入|外用|含服|每日\d+次|bid|tid|qd|q\d+h)"
)
_DEMOGRAPHIC_RE = re.compile(
    r"(新生儿|婴幼儿|婴儿|幼儿|儿童|小儿|未成年|成人|老年人|老年|孕妇|妊娠|哺乳期|男性|女性|体重\s*[<>≤≥]\s*\d+|[<>≤≥]\s*\d+\s*岁|\d+\s*[~～\-]\s*\d+\s*岁|年龄)"
)
_FORBID_RE = re.compile(r"(?:禁用|忌用|禁忌使用|避免使用|不宜使用)([^，,。；;\n]{2,18})")
_INVERTED_APPLY_RE = re.compile(
    r"^(.{2,30}?)(?:适用于|主要用于治疗|主要用于缓解|主要用于|可用于治疗|可用于|用于治疗|用于缓解|适合于|是治疗)(.{2,60}?)(?:的主要药物|的主要方法|效果较好|有效|患者|患儿|者)?$"
)
_FORWARD_SPLIT_RE = re.compile(
    r"^(.{2,55}?)(?:的患者|的患儿|患者|患儿|者|时)?[，,\s]*(?:应暂时|应立即|应该立即|应严格|应注意|应该|应当|应|需立即行|需立即|需|须|可考虑|可使用|可应用|可采用|可改用|可选用|可用|可|宜|酌用|选用|优选|首选|采用|应用|给予|使用|改用|建议|为)(.+)$"
)
_ESCALATION_RE = re.compile(r"(无效|不耐受|失败|无法控制|不能控制|仍无缓解|复发|加重)")


def _load_jsonl(path: Path) -> List[Dict[str, Any]]:
    return [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]


def is_valid_binary_decision_tree(tree: Sequence[Dict[str, Any]]) -> bool:
    """Verify exact preorder DFS binary decision-tree invariant (#D == #C + 1, valid prefix balance)."""
    if not tree:
        return False
    open_slots = 1
    for node in tree:
        if open_slots <= 0:
            return False
        role = str(node.get("role") or "").strip().upper()
        if role == "C":
            open_slots += 1
        elif role == "D":
            open_slots -= 1
        else:
            return False
    return open_slots == 0


def _recover_verbatim_span(span: str, source_text: str) -> Optional[str]:
    """Return exact substring in source_text if grounded verbatim (allowing minor whitespace diffs)."""
    s = str(span or "").strip()
    if not s:
        return None
    if s in source_text:
        return s
    ns = norm_ws(s)
    if not ns:
        return None
    chars: List[str] = []
    orig_idx: List[int] = []
    for idx, ch in enumerate(source_text):
        nch = norm_ws(ch)
        if nch:
            chars.append(nch)
            orig_idx.append(idx)
    joined = "".join(chars)
    pos = joined.find(ns)
    if pos >= 0:
        end_pos = pos + len(ns) - 1
        return source_text[orig_idx[pos] : orig_idx[end_pos] + 1].strip()
    return None


def _normalize_predicate(raw_pred: str) -> Optional[str]:
    p = str(raw_pred or "").strip()
    if p in VALID_TEXT2DT_PREDICATES:
        return p
    return _PREDICATE_ALIAS_MAP.get(p)


def validate_and_repair_decision_tree(
    raw_tree: Any,
    source_text: str,
    apply_verbatim_gate: bool = True,
    apply_structural_repair: bool = True,
) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    """Validate and repair predicted Text2DT binary decision tree with verbatim grounding."""
    stats = {
        "raw_triples": 0,
        "kept_triples": 0,
        "hallucinations_dropped": 0,
        "invalid_predicates_dropped": 0,
        "structural_repairs": 0,
    }
    patient_subject = source_text.split("@", 1)[0].strip() if "@" in source_text else ""
    clause_body = source_text.split("@", 1)[1] if "@" in source_text else source_text

    if not isinstance(raw_tree, list):
        raw_tree = []

    cleaned_nodes: List[Dict[str, Any]] = []
    for raw_node in raw_tree:
        if not isinstance(raw_node, dict):
            continue
        role = str(raw_node.get("role") or "").strip().upper()
        if role not in ("C", "D"):
            role = "D" if not raw_node.get("triples") else "C"
            stats["structural_repairs"] += 1

        raw_triples = raw_node.get("triples")
        if not isinstance(raw_triples, list):
            raw_triples = []

        valid_triples: List[List[str]] = []
        seen_tr: Set[Tuple[str, str, str]] = set()
        node_drugs: List[str] = []

        for tr in raw_triples:
            if not isinstance(tr, (list, tuple)) or len(tr) != 3:
                continue
            stats["raw_triples"] += 1
            s_raw, p_raw, o_raw = str(tr[0] or "").strip(), str(tr[1] or "").strip(), str(tr[2] or "").strip()
            pred = _normalize_predicate(p_raw) if apply_structural_repair else (p_raw if p_raw in VALID_TEXT2DT_PREDICATES else None)
            if pred is None:
                stats["invalid_predicates_dropped"] += 1
                continue

            if apply_verbatim_gate:
                rec_o = _recover_verbatim_span(o_raw, clause_body) or _recover_verbatim_span(o_raw, source_text)
                if rec_o is None:
                    stats["hallucinations_dropped"] += 1
                    continue
                obj = rec_o
            else:
                obj = o_raw
                if not obj:
                    continue

            if pred in PATIENT_LEVEL_PREDICATES and patient_subject and apply_structural_repair:
                subj = patient_subject
            elif pred == "用法用量":
                rec_s = _recover_verbatim_span(s_raw, clause_body) if apply_verbatim_gate else s_raw
                if rec_s:
                    subj = rec_s
                elif node_drugs and apply_structural_repair:
                    subj = node_drugs[-1]
                else:
                    subj = s_raw or patient_subject
            else:
                subj = s_raw or patient_subject

            if pred in ("治疗药物", "禁用药物"):
                node_drugs.append(obj)

            key = (subj, pred, obj)
            if key not in seen_tr:
                seen_tr.add(key)
                valid_triples.append([subj, pred, obj])
                stats["kept_triples"] += 1

        raw_rel = str(raw_node.get("logical_rel") or "null").strip().lower()
        if apply_structural_repair:
            if len(valid_triples) <= 1:
                logical_rel = "null"
            elif raw_rel in ("and", "or"):
                logical_rel = raw_rel
            else:
                logical_rel = "and"
        else:
            logical_rel = raw_rel if raw_rel in ("and", "or", "null") else "null"

        cleaned_nodes.append({
            "role": role,
            "triples": valid_triples,
            "logical_rel": logical_rel,
        })

    if not apply_structural_repair:
        return cleaned_nodes, stats

    if not cleaned_nodes:
        stats["structural_repairs"] += 1
        return [{"role": "D", "triples": [], "logical_rel": "null"}], stats

    repaired: List[Dict[str, Any]] = []
    open_slots = 1
    for node in cleaned_nodes:
        if open_slots <= 0:
            stats["structural_repairs"] += 1
            break
        repaired.append(node)
        if node["role"] == "C":
            open_slots += 1
        else:
            open_slots -= 1

    while open_slots > 0:
        repaired.append({"role": "D", "triples": [], "logical_rel": "null"})
        open_slots -= 1
        stats["structural_repairs"] += 1

    return repaired, stats


def _extract_tree_paths(tree: Sequence[Dict[str, Any]]) -> List[Tuple[Tuple[str, ...], Tuple[str, ...]]]:
    if not is_valid_binary_decision_tree(tree):
        return []
    paths: List[Tuple[Tuple[str, ...], Tuple[str, ...]]] = []

    def _node_sig(node: Dict[str, Any]) -> str:
        trs = sorted(tuple(str(x) for x in t) for t in (node.get("triples") or []) if len(t) == 3)
        return f"{node.get('role')}|{node.get('logical_rel')}|{json.dumps(trs, ensure_ascii=False)}"

    def _walk(idx: int, cond_chain: Tuple[str, ...]) -> int:
        node = tree[idx]
        if node["role"] == "D":
            if node.get("triples"):
                paths.append((cond_chain, (_node_sig(node),)))
            return idx + 1
        sig = _node_sig(node)
        next_idx = _walk(idx + 1, cond_chain + (f"T:{sig}",))
        next_idx = _walk(next_idx, cond_chain + (f"F:{sig}",))
        return next_idx

    _walk(0, ())
    return paths


def _f1(tp: int, fp: int, fn: int) -> Tuple[float, float, float]:
    p = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    r = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = (2 * p * r / (p + r)) if (p + r) > 0 else 0.0
    return round(p, 4), round(r, 4), round(f1, 4)


def _canonical_node_key(node: Dict[str, Any]) -> Tuple[str, str, Tuple[Tuple[str, str, str], ...]]:
    trs = tuple(sorted((str(t[0]), str(t[1]), str(t[2])) for t in (node.get("triples") or []) if len(t) == 3))
    return (str(node.get("role") or ""), str(node.get("logical_rel") or "null"), trs)


def evaluate_text2dt_predictions(
    gold_docs: Sequence[Dict[str, Any]],
    pred_trees: Sequence[List[Dict[str, Any]]],
) -> Dict[str, Any]:
    """Compute official-aligned Text2DT structural, triple, node, relaxed-triple, path, and verbatim metrics."""
    n = len(gold_docs)
    valid_trees = 0
    exact_trees = 0
    tr_tp = tr_fp = tr_fn = 0
    rtr_tp = rtr_fp = rtr_fn = 0
    nd_tp = nd_fp = nd_fn = 0
    path_tp = path_fp = path_fn = 0
    pred_obj_total = 0
    pred_obj_verbatim = 0

    for doc, p_tree in zip(gold_docs, pred_trees):
        src = str(doc.get("text") or "")
        body = src.split("@", 1)[1] if "@" in src else src
        g_tree = doc.get("tree") or []

        if is_valid_binary_decision_tree(p_tree):
            valid_trees += 1

        g_nodes_canon = [_canonical_node_key(nd) for nd in g_tree]
        p_nodes_canon = [_canonical_node_key(nd) for nd in p_tree]
        if g_nodes_canon == p_nodes_canon:
            exact_trees += 1

        g_tr = Counter(
            (str(t[0]), str(t[1]), str(t[2]))
            for nd in g_tree
            for t in (nd.get("triples") or [])
            if len(t) == 3
        )
        p_tr = Counter(
            (str(t[0]), str(t[1]), str(t[2]))
            for nd in p_tree
            for t in (nd.get("triples") or [])
            if len(t) == 3
        )
        for (_, _, obj), cnt in p_tr.items():
            pred_obj_total += cnt
            if obj and (obj in body or obj in src or norm_ws(obj) in norm_ws(src)):
                pred_obj_verbatim += cnt

        inter_tr = sum((g_tr & p_tr).values())
        tr_tp += inter_tr
        tr_fp += sum(p_tr.values()) - inter_tr
        tr_fn += sum(g_tr.values()) - inter_tr

        # Relaxed triple matching (exact predicate + overlapping/substring object)
        g_list = list(g_tr.elements())
        p_list = list(p_tr.elements())
        used_g: Set[int] = set()
        doc_r = 0
        for ps, pp, po in p_list:
            hit = -1
            for gi, (gs, gp, go) in enumerate(g_list):
                if gi in used_g or pp != gp:
                    continue
                if po == go or (len(po) >= 2 and (po in go or go in po)):
                    hit = gi
                    break
            if hit >= 0:
                used_g.add(hit)
                doc_r += 1
        rtr_tp += doc_r
        rtr_fp += len(p_list) - doc_r
        rtr_fn += len(g_list) - doc_r

        g_nd = Counter(k for k in g_nodes_canon if k[2])
        p_nd = Counter(k for k in p_nodes_canon if k[2])
        inter_nd = sum((g_nd & p_nd).values())
        nd_tp += inter_nd
        nd_fp += sum(p_nd.values()) - inter_nd
        nd_fn += sum(g_nd.values()) - inter_nd

        g_paths = Counter(_extract_tree_paths(g_tree))
        p_paths = Counter(_extract_tree_paths(p_tree))
        inter_pt = sum((g_paths & p_paths).values())
        path_tp += inter_pt
        path_fp += sum(p_paths.values()) - inter_pt
        path_fn += sum(g_paths.values()) - inter_pt

    tr_p, tr_r, tr_f1 = _f1(tr_tp, tr_fp, tr_fn)
    rtr_p, rtr_r, rtr_f1 = _f1(rtr_tp, rtr_fp, rtr_fn)
    nd_p, nd_r, nd_f1 = _f1(nd_tp, nd_fp, nd_fn)
    pt_p, pt_r, pt_f1 = _f1(path_tp, path_fp, path_fn)
    return {
        "n_val_docs": n,
        "tree_structural_validity_rate": round(valid_trees / max(n, 1), 4),
        "tree_exact_match": round(exact_trees / max(n, 1), 4),
        "triple_precision": tr_p,
        "triple_recall": tr_r,
        "triple_f1": tr_f1,
        "relaxed_triple_f1": rtr_f1,
        "node_precision": nd_p,
        "node_recall": nd_r,
        "node_f1": nd_f1,
        "decision_path_precision": pt_p,
        "decision_path_recall": pt_r,
        "decision_path_f1": pt_f1,
        "verbatim_grounding_rate": round(pred_obj_verbatim / max(pred_obj_total, 1), 4),
        "predicted_triples_total": pred_obj_total,
    }


def select_active_text2dt_exemplars(
    train_pool: Sequence[Dict[str, Any]],
    budget: int = 6,
) -> List[Dict[str, Any]]:
    """Select <= budget structurally & predicate-diverse exemplars from training pool only."""
    selected: List[Dict[str, Any]] = []
    used_ids: Set[str] = set()
    covered_shapes: Set[Tuple[str, ...]] = set()
    covered_preds: Set[str] = set()
    covered_rels: Set[str] = set()

    target_shapes = [
        ("C", "D", "D"),
        ("C", "D", "C", "D", "D"),
        ("C", "C", "D", "D", "D"),
        ("C", "D", "C", "D", "C", "D", "D"),
    ]

    def _doc_features(doc: Dict[str, Any]) -> Tuple[Tuple[str, ...], Set[str], Set[str]]:
        tree = doc.get("tree") or []
        shape = tuple(str(n.get("role") or "") for n in tree)
        preds = {str(t[1]) for n in tree for t in (n.get("triples") or []) if len(t) == 3}
        rels = {str(n.get("logical_rel") or "null") for n in tree} - {"null"}
        return shape, preds, rels

    for t_shape in target_shapes:
        if len(selected) >= budget:
            break
        best_doc = None
        best_score = -1
        for doc in train_pool:
            vid = str(doc.get("_vault_id") or "")
            if vid in used_ids:
                continue
            shape, preds, rels = _doc_features(doc)
            if shape != t_shape:
                continue
            score = len(preds - covered_preds) * 10 + len(rels - covered_rels) * 5 + len(preds)
            if score > best_score:
                best_score = score
                best_doc = doc
        if best_doc is not None:
            shape, preds, rels = _doc_features(best_doc)
            used_ids.add(str(best_doc.get("_vault_id") or ""))
            covered_shapes.add(shape)
            covered_preds |= preds
            covered_rels |= rels
            selected.append(best_doc)

    while len(selected) < budget:
        best_doc = None
        best_score = -1
        for doc in train_pool:
            vid = str(doc.get("_vault_id") or "")
            if vid in used_ids:
                continue
            shape, preds, rels = _doc_features(doc)
            score = (
                len(preds - covered_preds) * 15
                + (12 if shape not in covered_shapes else 0)
                + len(rels - covered_rels) * 6
                + (4 if "禁用药物" in preds or "基本情况" in preds or "用法用量" in preds else 0)
            )
            if score > best_score:
                best_score = score
                best_doc = doc
        if best_doc is None:
            break
        shape, preds, rels = _doc_features(best_doc)
        used_ids.add(str(best_doc.get("_vault_id") or ""))
        covered_shapes.add(shape)
        covered_preds |= preds
        covered_rels |= rels
        selected.append(best_doc)

    return selected


class LocalClinicalDecisionTreeParser:
    """Zero-API-cost, ontology-grammar + low-resource clinical discourse decision-tree parser."""

    def __init__(self) -> None:
        self.pred_lexicon: Dict[str, Set[str]] = defaultdict(set)
        self.drug_vocab: Set[str] = set()
        self.plan_vocab: Set[str] = set()
        self.demo_vocab: Set[str] = set()

    def fit_exemplars(self, docs: Sequence[Dict[str, Any]]) -> None:
        """Induce predicate/entity priors strictly from labeled training exemplars."""
        for d in docs:
            for nd in d.get("tree") or []:
                for s, p, o in nd.get("triples") or []:
                    if len(o) >= 2:
                        self.pred_lexicon[p].add(o)
                    if p == "治疗药物":
                        self.drug_vocab.add(o)
                    elif p == "治疗方案":
                        self.plan_vocab.add(o)
                    elif p == "基本情况":
                        self.demo_vocab.add(o)
                    elif p == "用法用量" and len(s) >= 2:
                        self.drug_vocab.add(s)

    @staticmethod
    def _clean_cond_span(raw: str, body: str) -> Optional[str]:
        s = raw.strip(" ，,。；;：:()（）的")
        s = re.sub(r"^(?:若有明显|若有|若|如有|如|对于|对|当|如果|凡|患本病的|合并|伴有|且伴有|且|或|但对|对缓解)", "", s)
        s = re.sub(r"(?:的患者|的患儿|患者|患儿|者|时|症状|发生|引起)$", "", s)
        s = s.strip(" ，,。；;：:的")
        if len(s) < 2:
            return None
        return _recover_verbatim_span(s, body)

    @staticmethod
    def _clean_dec_span(raw: str, body: str) -> Optional[str]:
        s = raw.strip(" ，,。；;：:()（）的")
        s = re.sub(r"^(?:应暂时|应立即|应该立即|应严格|应|应该|应当|需立即行|需立即|需|须|可考虑|可使用|可应用|可采用|可改用|可选用|可用|可|宜|酌用|选用|优选|首选|采用|应用|给予|使用|改用|建议|或|和|与|及|暂时|立即行|立即|行)", "", s)
        s = re.sub(r"(?:治疗|维持|有肯定疗效|效果较好|有效)$", "", s)
        s = s.strip(" ，,。；;：:的")
        if len(s) < 2:
            return None
        return _recover_verbatim_span(s, body)

    def _classify_cond_pred(self, span: str, enable_predicate_rules: bool) -> str:
        if not enable_predicate_rules:
            return "临床表现"
        if span in self.demo_vocab or _DEMOGRAPHIC_RE.search(span):
            return "基本情况"
        if span in self.plan_vocab:
            return "治疗方案"
        return "临床表现"

    def _extract_dec_triples(
        self,
        dec_clause: str,
        patient_subj: str,
        body: str,
        enable_predicate_rules: bool,
        inherited_drug: Optional[str] = None,
    ) -> Tuple[List[List[str]], str, Optional[str]]:
        triples: List[List[str]] = []
        last_drug = inherited_drug

        # 1. Explicit contraindicated drugs (禁用药物)
        rem = dec_clause
        if enable_predicate_rules:
            for m in _FORBID_RE.finditer(dec_clause):
                f_obj = _recover_verbatim_span(m.group(1).strip(" ，,。；;"), body)
                if f_obj:
                    triples.append([patient_subj, "禁用药物", f_obj])
            rem = _FORBID_RE.sub("", rem)

        has_or = bool(re.search(r"(?:或者|或)", rem))
        pieces = [p.strip() for p in re.split(r"[、，,；;]|或者|或|和|与|及", rem) if p.strip()]
        for piece in pieces:
            dosage_match = _DOSAGE_RE.search(piece) if enable_predicate_rules else None
            if dosage_match:
                d_val = _recover_verbatim_span(dosage_match.group(1), body)
                left_right = (piece[: dosage_match.start()] + piece[dosage_match.end() :]).strip()
                drug_cand = self._clean_dec_span(left_right, body) if left_right else None
                if drug_cand and len(drug_cand) >= 2:
                    triples.append([patient_subj, "治疗药物", drug_cand])
                    last_drug = drug_cand
                if d_val and last_drug:
                    triples.append([last_drug, "用法用量", d_val])
                continue

            span = self._clean_dec_span(piece, body)
            if not span:
                continue
            if not enable_predicate_rules:
                pred = "治疗方案"
            elif span in self.drug_vocab or (_DRUG_SUFFIX_RE.search(span) and span not in self.plan_vocab):
                pred = "治疗药物"
                last_drug = span
            else:
                pred = "治疗方案"
            triples.append([patient_subj, pred, span])

        rel = "null" if len(triples) <= 1 else ("or" if has_or else "and")
        return triples, rel, last_drug

    def _split_cond_triples(
        self,
        cond_clause: str,
        patient_subj: str,
        body: str,
        enable_predicate_rules: bool,
    ) -> Tuple[List[List[str]], str]:
        has_or = bool(re.search(r"(?:或者|或)", cond_clause))
        raw_parts = [p.strip() for p in re.split(r"[、，,；;]|或者|或|且伴有|且|伴有|伴|合并|和|与|及", cond_clause) if p.strip()]
        triples: List[List[str]] = []
        for rp in raw_parts:
            sp = self._clean_cond_span(rp, body)
            if sp:
                triples.append([patient_subj, self._classify_cond_pred(sp, enable_predicate_rules), sp])
        rel = "null" if len(triples) <= 1 else ("or" if has_or else "and")
        return triples, rel

    def predict(
        self,
        source_text: str,
        enable_discourse_grammar: bool = True,
        enable_predicate_rules: bool = True,
        enable_nested_escalation: bool = True,
        apply_structural_repair: bool = True,
    ) -> List[Dict[str, Any]]:
        patient_subj = source_text.split("@", 1)[0].strip() if "@" in source_text else "患者"
        body = source_text.split("@", 1)[1].strip() if "@" in source_text else source_text.strip()

        if not enable_discourse_grammar:
            # Arm 0 naive baseline: split on first comma only, no inverted rules, no repair
            parts = [p.strip() for p in re.split(r"[，,。；;]", body) if p.strip()]
            raw_tree: List[Dict[str, Any]] = []
            if len(parts) >= 2:
                c_sp = _recover_verbatim_span(parts[0], body)
                d_sp = _recover_verbatim_span(parts[1], body)
                if c_sp:
                    raw_tree.append({"role": "C", "triples": [[patient_subj, "临床表现", c_sp]], "logical_rel": "null"})
                if d_sp:
                    raw_tree.append({"role": "D", "triples": [[patient_subj, "治疗方案", d_sp]], "logical_rel": "null"})
            repaired, _ = validate_and_repair_decision_tree(
                raw_tree, source_text, apply_verbatim_gate=True, apply_structural_repair=apply_structural_repair
            )
            return repaired

        # Check leading drug header like "纳洛酮剂量：<5岁...为0.1mg/kg,≥5岁...为2mg"
        inherited_drug: Optional[str] = None
        m_hdr = re.match(r"^([\u4e00-\u9fa5A-Za-z0-9]{2,12})(?:剂量|用法|用量)[：:]\s*(.+)$", body)
        work_body = body
        if m_hdr:
            inherited_drug = _recover_verbatim_span(m_hdr.group(1), body)
            work_body = m_hdr.group(2).strip()

        # Split into candidate rule sentences
        raw_sents = [s.strip() for s in re.split(r"[。！？；;]+", work_body) if s.strip()]
        # Also split multi-rule comma chains like "对活动期患者可用泼尼松1mg/kg/d,病情稳定,5~10mg/d维持"
        rule_clauses: List[str] = []
        for s in raw_sents:
            sub = re.split(r"[，,](?=(?:对|对于|若|如|当|病情|≥|<|>|≤|≥|急诊|保守|严重|重度|轻度|中度|慢性|急性))", s)
            if len(sub) >= 2 and all(len(x.strip()) >= 4 for x in sub):
                rule_clauses.extend(x.strip() for x in sub if x.strip())
            else:
                rule_clauses.append(s)

        branch_pairs: List[Tuple[List[List[str]], str, List[List[str]], str, str]] = []
        for cl in rule_clauses:
            # Pattern B: inverted "决策 适用于 条件"
            m_inv = _INVERTED_APPLY_RE.match(cl)
            if m_inv:
                dec_raw, cond_raw = m_inv.group(1).strip(), m_inv.group(2).strip()
                c_trs, c_rel = self._split_cond_triples(cond_raw, patient_subj, body, enable_predicate_rules)
                d_trs, d_rel, inherited_drug = self._extract_dec_triples(
                    dec_raw, patient_subj, body, enable_predicate_rules, inherited_drug
                )
                if c_trs or d_trs:
                    branch_pairs.append((c_trs, c_rel, d_trs, d_rel, cl))
                continue

            # Pattern A: forward "条件 -> 应/可/用 -> 决策"
            m_fwd = _FORWARD_SPLIT_RE.match(cl)
            if m_fwd:
                cond_raw, dec_raw = m_fwd.group(1).strip(), m_fwd.group(2).strip()
                c_trs, c_rel = self._split_cond_triples(cond_raw, patient_subj, body, enable_predicate_rules)
                d_trs, d_rel, inherited_drug = self._extract_dec_triples(
                    dec_raw, patient_subj, body, enable_predicate_rules, inherited_drug
                )
                if c_trs or d_trs:
                    branch_pairs.append((c_trs, c_rel, d_trs, d_rel, cl))
                continue

            # Fallback comma split inside clause
            if "，" in cl or "," in cl:
                p0, p1 = re.split(r"[，,]", cl, maxsplit=1)
                c_trs, c_rel = self._split_cond_triples(p0, patient_subj, body, enable_predicate_rules)
                d_trs, d_rel, inherited_drug = self._extract_dec_triples(
                    p1, patient_subj, body, enable_predicate_rules, inherited_drug
                )
                if c_trs or d_trs:
                    branch_pairs.append((c_trs, c_rel, d_trs, d_rel, cl))

        # Assemble binary decision tree in preorder DFS
        tree: List[Dict[str, Any]] = []
        if (
            enable_nested_escalation
            and len(branch_pairs) == 2
            and _ESCALATION_RE.search(branch_pairs[1][4])
            and not _ESCALATION_RE.search(branch_pairs[0][4])
        ):
            # Nested escalation topology: C1 -> (C2 -> D2_escalated else D1_primary) else []
            c1, cr1, d1, dr1, _ = branch_pairs[0]
            c2, cr2, d2, dr2, _ = branch_pairs[1]
            tree = [
                {"role": "C", "triples": c1, "logical_rel": cr1},
                {"role": "C", "triples": c2, "logical_rel": cr2},
                {"role": "D", "triples": d2, "logical_rel": dr2},
                {"role": "D", "triples": d1, "logical_rel": dr1},
                {"role": "D", "triples": [], "logical_rel": "null"},
            ]
        else:
            for c_trs, c_rel, d_trs, d_rel, _ in branch_pairs[:4]:
                tree.append({"role": "C", "triples": c_trs, "logical_rel": c_rel})
                tree.append({"role": "D", "triples": d_trs, "logical_rel": d_rel})
            tree.append({"role": "D", "triples": [], "logical_rel": "null"})

        repaired, _ = validate_and_repair_decision_tree(
            tree,
            source_text=source_text,
            apply_verbatim_gate=True,
            apply_structural_repair=apply_structural_repair,
        )
        return repaired


class ThreadSafeDeepSeekClient:
    """Thread-safe metered domestic LLM client (trust_env=False) supporting deepseek & dashscope."""

    def __init__(self, root: Path = ROOT, provider: str = "deepseek", model_override: Optional[str] = None):
        self.provider = (provider or "deepseek").strip().lower()
        if self.provider == "dashscope":
            self.url = "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"
            self.model = model_override or "qwen3.8-flash"
            self.api_key = read_env_value("DASHSCOPE_API_KEY", root)
            self.price_in = 0.15
            self.price_out = 1.5
            if not self.api_key:
                raise RuntimeError("DASHSCOPE_API_KEY is not configured in environment or deployment/.env")
        else:
            cfg = SchedulerConfig()
            self.url = cfg.deepseek_url
            self.model = model_override or cfg.llm_model
            self.api_key = read_env_value("DEEPSEEK_API_KEY", root)
            self.price_in = DEFAULT_PRICE_PER_1M_INPUT_CNY
            self.price_out = DEFAULT_PRICE_PER_1M_OUTPUT_CNY
            if not self.api_key:
                raise RuntimeError("DEEPSEEK_API_KEY is not configured in environment or deployment/.env")
        self._tls = threading.local()
        self._lock = threading.Lock()
        self.calls = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0

    def _session(self) -> requests.Session:
        sess = getattr(self._tls, "session", None)
        if sess is None:
            sess = requests.Session()
            sess.trust_env = False
            self._tls.session = sess
        return sess

    def chat_text(self, system: str, user: str, max_tokens: int = 2048, temperature: float = 0.0) -> str:
        s = self._session()
        for attempt in range(3):
            try:
                payload: Dict[str, Any] = {
                    "model": self.model,
                    "temperature": temperature,
                    "max_tokens": max(int(max_tokens), 1600),
                    "messages": [
                        {"role": "system", "content": system},
                        {"role": "user", "content": user},
                    ],
                }
                if self.provider == "dashscope":
                    payload["enable_thinking"] = False
                else:
                    payload["reasoning_effort"] = "low"
                r = s.post(
                    self.url,
                    headers={
                        "Authorization": f"Bearer {self.api_key}",
                        "Content-Type": "application/json",
                    },
                    json=payload,
                    timeout=120,
                )
                r.raise_for_status()
                data = r.json()
                usage = data.get("usage") or {}
                with self._lock:
                    self.calls += 1
                    self.prompt_tokens += int(usage.get("prompt_tokens") or 0)
                    self.completion_tokens += int(usage.get("completion_tokens") or 0)
                return (data["choices"][0]["message"].get("content") or "").strip()
            except requests.HTTPError as exc:
                if exc.response is not None and exc.response.status_code in (401, 402, 403):
                    raise
                time.sleep(1.0 + attempt * 1.5)
            except Exception:
                time.sleep(1.0 + attempt * 1.5)
        return ""

    def chat_json(self, system: str, user: str, max_tokens: int = 2048) -> Any:
        for attempt in range(2):
            content = self.chat_text(system, user, max_tokens=max_tokens, temperature=0.0)
            parsed = _parse_json_payload(content)
            if parsed is not None:
                return parsed
            time.sleep(0.5 + attempt * 0.5)
        return None

    def usage_summary(self) -> Dict[str, Any]:
        with self._lock:
            cost = (
                self.prompt_tokens * self.price_in
                + self.completion_tokens * self.price_out
            ) / 1_000_000.0
            return {
                "provider": self.provider,
                "model": self.model,
                "calls": self.calls,
                "prompt_tokens": self.prompt_tokens,
                "completion_tokens": self.completion_tokens,
                "estimated_cost_cny": round(cost, 4),
            }


def _parse_json_payload(content: str) -> Any:
    txt = (content or "").strip()
    if not txt:
        return None
    if "```" in txt:
        for seg in txt.split("```"):
            s = seg.strip()
            if s.lower().startswith("json"):
                s = s[4:].strip()
            if s.startswith("{") or s.startswith("["):
                try:
                    return json.loads(s)
                except Exception:
                    pass
    try:
        return json.loads(txt)
    except Exception:
        pass
    for opener, closer in (("{", "}"), ("[", "]")):
        lo = txt.find(opener)
        hi = txt.rfind(closer)
        if lo >= 0 and hi > lo:
            try:
                return json.loads(txt[lo : hi + 1])
            except Exception:
                pass
    return None


def _run_llm_text2dt_layer(
    val_docs: Sequence[Dict[str, Any]],
    active_exemplars: Sequence[Dict[str, Any]],
    llm_provider: str = "deepseek",
    max_workers: int = 8,
) -> Dict[str, Any]:
    """Optional Live Zero-Finetuning LLM Text2DT layer on all 60 unseen val docs."""
    t0 = time.perf_counter()
    client = ThreadSafeDeepSeekClient(ROOT, provider=llm_provider)

    bare_sys = (
        "你是临床指南决策树抽取助手。请将输入临床诊疗文本抽取为 JSON 列表 {\"tree\": [{\"role\": \"C\"|\"D\", "
        "\"triples\": [[subject, predicate, object], ...], \"logical_rel\": \"and\"|\"or\"|\"null\"}, ...]}。"
        "仅输出 JSON，不得包含额外说明。"
    )
    grammar_sys = (
        "你是严格遵守 CBLUE Text2DT 二叉先序决策树本体的医学知识抽取器：\n"
        "1. 输出 JSON：{\"tree\": [{\"role\": \"C\"|\"D\", \"triples\": [[s,p,o],...], \"logical_rel\": \"and\"|\"or\"|\"null\"}]}。\n"
        "2. 结构红线：严格按先序遍历输出二叉树，每个条件分支节点 C 有真/假两条子分支，叶子决策节点 D 数量必满足 #D == #C + 1。\n"
        "3. 允许关系谓语仅限 6 类：临床表现、基本情况、治疗方案、治疗药物、禁用药物、用法用量。\n"
        "4. 主语规则：除“用法用量”的主语必须是具体药名外，其余 5 类谓语的主语必须严格等于输入文本 `@` 符号前的主体名。\n"
        "5. 逐字防幻觉：每个 triple[2]（客体 span）必须逐字截取自输入原文 `@` 之后的正文，严禁改写或概括。"
    )

    ex_blocks = []
    for idx, ex in enumerate(active_exemplars[:4], 1):
        ex_blocks.append(
            f"参考样例{idx} 原文：{ex['text']}\n"
            f"参考样例{idx} 输出：{json.dumps({'tree': ex['tree']}, ensure_ascii=False)}"
        )
    exemplars_str = "\n\n".join(ex_blocks)

    def _eval_mode(mode: str) -> Dict[str, Any]:
        m_t0 = time.perf_counter()
        before_pt, before_ct, before_calls = client.prompt_tokens, client.completion_tokens, client.calls

        def _one(doc: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
            src = str(doc.get("text") or "")
            if mode == "bare_0shot":
                parsed = client.chat_json(bare_sys, f"临床文本：\n{src}", max_tokens=2000)
                raw = parsed.get("tree") if isinstance(parsed, dict) else parsed
                return validate_and_repair_decision_tree(
                    raw, src, apply_verbatim_gate=False, apply_structural_repair=False
                )
            elif mode == "grammar_0shot_gated":
                parsed = client.chat_json(grammar_sys, f"请严格按二叉树先序遍历抽取以下临床文本：\n{src}", max_tokens=2200)
                raw = parsed.get("tree") if isinstance(parsed, dict) else parsed
                return validate_and_repair_decision_tree(
                    raw, src, apply_verbatim_gate=True, apply_structural_repair=True
                )
            else:
                prompt = exemplars_str + f"\n\n请参考以上少数高覆盖树形样例抽取下述文本：\n{src}"
                parsed = client.chat_json(grammar_sys, prompt, max_tokens=2400)
                raw = parsed.get("tree") if isinstance(parsed, dict) else parsed
                return validate_and_repair_decision_tree(
                    raw, src, apply_verbatim_gate=True, apply_structural_repair=True
                )

        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            outs = list(pool.map(_one, val_docs))

        pred_trees = [o[0] for o in outs]
        gate_agg: Counter[str] = Counter()
        for _, st in outs:
            for k, v in st.items():
                gate_agg[k] += int(v)
        metrics = evaluate_text2dt_predictions(val_docs, pred_trees)
        pt_d = client.prompt_tokens - before_pt
        ct_d = client.completion_tokens - before_ct
        cost_d = (pt_d * client.price_in + ct_d * client.price_out) / 1_000_000.0
        metrics["elapsed_s"] = round(time.perf_counter() - m_t0, 2)
        metrics["llm_calls"] = client.calls - before_calls
        metrics["estimated_cost_cny"] = round(cost_d, 4)
        metrics["gate_stats"] = dict(gate_agg)
        return metrics

    m_bare = _eval_mode("bare_0shot")
    m_gram = _eval_mode("grammar_0shot_gated")
    m_active = _eval_mode("active_low_resource_gated")
    return {
        "skipped": False,
        "provider": client.provider,
        "model": client.model,
        "val_docs_evaluated": len(val_docs),
        "active_exemplars_used": len(active_exemplars[:4]),
        "active_pool_size": len(active_exemplars),
        "elapsed_s": round(time.perf_counter() - t0, 2),
        "usage": client.usage_summary(),
        "bare_0shot": m_bare,
        "grammar_0shot_gated": m_gram,
        "active_low_resource_gated": m_active,
    }


def run_text2dt_experiment(
    run_live_llm: bool = False,
    llm_provider: str = "deepseek",
    max_workers: int = 8,
) -> Dict[str, Any]:
    """Run full low-resource 4-arm evaluation on all 60 unseen text2dt/val.jsonl docs."""
    t0 = time.perf_counter()
    ds_dir = SPLITS_DIR / "text2dt"
    b1 = _load_jsonl(ds_dir / "train_batch_1.jsonl")
    b2 = _load_jsonl(ds_dir / "train_batch_2.jsonl")
    b3 = _load_jsonl(ds_dir / "train_batch_3.jsonl")
    val_docs = _load_jsonl(ds_dir / "val.jsonl")
    total_train_pool = len(b1) + len(b2) + len(b3)

    ex_b2 = select_active_text2dt_exemplars(b1 + b2, budget=3)
    ex_b3 = select_active_text2dt_exemplars(b1 + b2 + b3, budget=6)

    rng = random.Random(SEED)
    all_train = list(b1 + b2 + b3)
    rng.shuffle(all_train)
    rand_ex = all_train[:6]

    STATE_OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    state_payload = {
        "schema_version": "1.0.0",
        "task_key": "text2dt",
        "total_train_pool": total_train_pool,
        "gold_labels_used": len(ex_b3),
        "label_ratio_pct": round(100.0 * len(ex_b3) / max(total_train_pool, 1), 2),
        "valid_predicates": list(VALID_TEXT2DT_PREDICATES),
        "active_exemplars": [
            {
                "vault_id": d["_vault_id"],
                "shape": [n["role"] for n in d["tree"]],
                "text": d["text"],
                "tree": d["tree"],
            }
            for d in ex_b3
        ],
    }
    STATE_OUT_PATH.write_text(json.dumps(state_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # Arm 0: Naive comma splitter (0 labels, no clinical discourse grammar, no structural repair)
    p0 = LocalClinicalDecisionTreeParser()
    arm0_m = evaluate_text2dt_predictions(
        val_docs,
        [
            p0.predict(
                d["text"],
                enable_discourse_grammar=False,
                enable_predicate_rules=False,
                enable_nested_escalation=False,
                apply_structural_repair=False,
            )
            for d in val_docs
        ],
    )

    # Arm 1: Naive random 6 exemplars (2.50%, lexicon only, no discourse grammar or repair)
    p1 = LocalClinicalDecisionTreeParser()
    p1.fit_exemplars(rand_ex)
    arm1_m = evaluate_text2dt_predictions(
        val_docs,
        [
            p1.predict(
                d["text"],
                enable_discourse_grammar=False,
                enable_predicate_rules=True,
                enable_nested_escalation=False,
                apply_structural_repair=False,
            )
            for d in val_docs
        ],
    )

    # Arm 2 Progressive Ours: Batch 1 (0%) -> Batch 2 (1.25%, 3 active) -> Batch 3 (2.50%, 6 active)
    pb1 = LocalClinicalDecisionTreeParser()
    b1_m = evaluate_text2dt_predictions(
        val_docs,
        [
            pb1.predict(
                d["text"],
                enable_discourse_grammar=True,
                enable_predicate_rules=False,
                enable_nested_escalation=False,
                apply_structural_repair=True,
            )
            for d in val_docs
        ],
    )

    pb2 = LocalClinicalDecisionTreeParser()
    pb2.fit_exemplars(ex_b2)
    b2_m = evaluate_text2dt_predictions(
        val_docs,
        [
            pb2.predict(
                d["text"],
                enable_discourse_grammar=True,
                enable_predicate_rules=True,
                enable_nested_escalation=False,
                apply_structural_repair=True,
            )
            for d in val_docs
        ],
    )

    pb3 = LocalClinicalDecisionTreeParser()
    pb3.fit_exemplars(ex_b3)
    b3_m = evaluate_text2dt_predictions(
        val_docs,
        [
            pb3.predict(
                d["text"],
                enable_discourse_grammar=True,
                enable_predicate_rules=True,
                enable_nested_escalation=True,
                apply_structural_repair=True,
            )
            for d in val_docs
        ],
    )

    # Arm 3: Oracle 100% Reference Ceiling (all 240 train docs, undeployed)
    porc = LocalClinicalDecisionTreeParser()
    porc.fit_exemplars(b1 + b2 + b3)
    orc_m = evaluate_text2dt_predictions(
        val_docs,
        [
            porc.predict(
                d["text"],
                enable_discourse_grammar=True,
                enable_predicate_rules=True,
                enable_nested_escalation=True,
                apply_structural_repair=True,
            )
            for d in val_docs
        ],
    )

    ret_tr = round(100.0 * b3_m["triple_f1"] / max(orc_m["triple_f1"], 1e-6), 1)
    ret_nd = round(100.0 * b3_m["node_f1"] / max(orc_m["node_f1"], 1e-6), 1)

    live_llm_rep: Dict[str, Any] = {"skipped": True, "reason": "run_live_llm=False"}
    if run_live_llm:
        live_llm_rep = _run_llm_text2dt_layer(
            val_docs=val_docs,
            active_exemplars=ex_b3,
            llm_provider=llm_provider,
            max_workers=max_workers,
        )

    return {
        "task_key": "text2dt",
        "execution_mode": "zero_cost_local_and_live_llm" if run_live_llm else "zero_cost_local_ontology_discourse_parser",
        "live_llm_note": (
            f"live_llm_completed ({live_llm_rep.get('provider')}/{live_llm_rep.get('model')}, "
            f"calls={live_llm_rep.get('usage', {}).get('calls')}, "
            f"cost=¥{live_llm_rep.get('usage', {}).get('estimated_cost_cny')})"
            if run_live_llm
            else "Local deterministic benchmark executed at ¥0.00 API cost (pass --live-llm for live LLM layer)."
        ),
        "layer2_live_llm_gated": live_llm_rep,
        "total_train_pool": total_train_pool,
        "val_size": len(val_docs),
        "max_label_budget": len(ex_b3),
        "max_label_ratio_pct": round(100.0 * len(ex_b3) / max(total_train_pool, 1), 2),
        "elapsed_s": round(time.perf_counter() - t0, 3),
        "arm0_baseline": arm0_m,
        "arm1_naive_random_fewshot": {
            "gold_labels": len(rand_ex),
            "label_ratio_pct": round(100.0 * len(rand_ex) / max(total_train_pool, 1), 2),
            "val_metrics": arm1_m,
        },
        "arm2_progressive_ours": [
            {"stage": "batch_0", "gold_labels": 0, "label_ratio_pct": 0.0, "val_metrics": arm0_m},
            {"stage": "batch_1", "gold_labels": 0, "label_ratio_pct": 0.0, "val_metrics": b1_m},
            {
                "stage": "batch_2",
                "gold_labels": len(ex_b2),
                "label_ratio_pct": round(100.0 * len(ex_b2) / max(total_train_pool, 1), 2),
                "val_metrics": b2_m,
            },
            {
                "stage": "batch_3",
                "gold_labels": len(ex_b3),
                "label_ratio_pct": round(100.0 * len(ex_b3) / max(total_train_pool, 1), 2),
                "val_metrics": b3_m,
            },
        ],
        "arm3_oracle_100pct_reference_only": {
            "gold_labels": total_train_pool,
            "label_ratio_pct": 100.0,
            "deployed": False,
            "val_metrics": orc_m,
        },
        "label_efficiency_vs_oracle_pct": {
            "triple_f1_retention_pct": ret_tr,
            "node_f1_retention_pct": ret_nd,
        },
        "state_path": STATE_OUT_PATH.relative_to(ROOT).as_posix(),
    }


if __name__ == "__main__":
    rep = run_text2dt_experiment(run_live_llm=False)
    print(json.dumps({
        "arm0": rep["arm0_baseline"],
        "arm1_rand": rep["arm1_naive_random_fewshot"]["val_metrics"],
        "arm2_b1": rep["arm2_progressive_ours"][1]["val_metrics"],
        "arm2_b2": rep["arm2_progressive_ours"][2]["val_metrics"],
        "arm2_b3": rep["arm2_progressive_ours"][3]["val_metrics"],
        "oracle": rep["arm3_oracle_100pct_reference_only"]["val_metrics"],
        "retention": rep["label_efficiency_vs_oracle_pct"],
    }, ensure_ascii=False, indent=2))
