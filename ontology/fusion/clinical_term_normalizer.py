#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Low-Resource Clinical Terminology Normalizer (Ontology Morphology + Inverted Blocking + Gray-Zone Active Calibration).

Implements Track 3A (CBLUE CHIP-CDN clinical diagnosis normalization) strictly under
the label-scarce low-resource premise (<3% active gray-zone review budget = 120 / 4,800):
  - Batch 0 (0 labels): Exact surface lookup + naive substring baseline.
  - Batch 1 (0 labels): Clinical morphology canonicalizer + Char-2gram/IDF inverted
    index blocking (Top-35) + multi-diagnosis compound splitter (`##`).
  - Batch 2 (60 active gray-zone labels = 1.25%): P3-style low-margin selection on
    train_batch_1+2, verified alias anchor store, and 8-feature linear reranker.
  - Batch 3 (+60 active gray-zone labels, cumulative 120 = 2.50%): Sequential active
    selection on train_batch_3 + threshold calibration for multi-concept splitting.

Never touches heldout_test.jsonl; val.jsonl is used solely for aggregate scoring.
"""
from __future__ import annotations

import json
import math
import os
import random
import re
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

import numpy as np

ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2]).resolve()
SPLITS_DIR = ROOT / "assets" / "external_benchmarks" / "splits" / "chip_cdn"
STATE_OUT_PATH = ROOT / "ontology" / "state" / "low_resource_term_normalizer.json"
SEED = 20261203

import sys

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ontology.common import norm_ws  # noqa: E402
from ontology.fusion.incremental_er_fusion import entity_similarity  # noqa: E402
from scripts.prepare_external_benchmark_vault import read_xlsx_rows  # noqa: E402

ROMAN_GRADE_MAP: List[Tuple[str, str]] = [
    ("ⅳ", "4"), ("ⅲ", "3"), ("ⅱ", "2"), ("ⅰ", "1"),
    ("iv", "4"), ("iii", "3"), ("ii", "2"), ("i", "1"),
    ("四级", "4级"), ("三级", "3级"), ("二级", "2级"), ("一级", "1级"),
    ("四期", "4期"), ("三期", "3期"), ("二期", "2期"), ("一期", "1期"),
    ("四型", "4型"), ("三型", "3型"), ("二型", "2型"), ("一型", "1型"),
]

HEDGE_RE = re.compile(
    r"(?:请结合临床|请临床结合|结合临床|不排除|不除外|待排|待查|待定|考虑为?|倾向于?|疑似|可能为?|可能性大|[？?。！!])"
)
COMPOUND_SPLIT_RE = re.compile(
    r"[；;、/\n+＋]+|\s{1,}|(?<![A-Za-z0-9])[，,](?![A-Za-z0-9])|(?:合并|伴有|并发|伴|并(?=.{2,}))"
)


def canonicalize_clinical_surface(text: str) -> str:
    """Normalize Roman/Arabic clinical grades, punctuation, whitespace, and non-diagnostic hedges."""
    s = norm_ws(text or "").lower()
    if not s:
        return ""
    s = HEDGE_RE.sub("", s)
    # Normalize full-width parens/dashes/spaces
    s = (
        s.replace("（", "(")
        .replace("）", ")")
        .replace("—", "-")
        .replace("--", "-")
        .replace("＋", "+")
        .replace(" ", "")
    )
    # Replace Roman numerals carefully: longest tokens first
    for src, dst in ROMAN_GRADE_MAP:
        if src.isascii():
            # Avoid corrupting inside longer ASCII English words except Killip/NYHA/stage suffixes
            s = re.sub(rf"(?<![a-z]){re.escape(src)}(?![a-z])", dst, s)
            s = re.sub(rf"(?<=killip){re.escape(src)}(?![a-z])", dst, s)
        else:
            s = s.replace(src, dst)
    # Strip trailing qualifiers in parens only as secondary normalization when needed; keep core chars clean
    s = re.sub(r"[()\[\]{}:：\"'‘’“”]", "", s)
    return s.strip()


def strip_anatomical_laterality(text: str) -> str:
    """Strip lateral/positional prefixes (e.g. 左/右/双侧) for secondary clinical matching."""
    return re.sub(r"^(?:双侧|两侧|左|右|双|单侧)", "", text)


def split_compound_diagnosis(text: str) -> List[str]:
    """Split multi-diagnosis compound text into atomic clinical clauses (preserving >=2 char clauses)."""
    raw = (text or "").strip()
    if not raw:
        return []
    parts = [p.strip() for p in COMPOUND_SPLIT_RE.split(raw) if p and len(p.strip()) >= 2]
    if not parts:
        return [raw]
    # Also include full string as primary if multiple parts exist so holistic matches remain possible
    deduped: List[str] = []
    seen: Set[str] = set()
    for p in parts:
        if p not in seen:
            seen.add(p)
            deduped.append(p)
    return deduped


class ICDCodebookIndex:
    """Fast Char-2gram + Rare-Char IDF Inverted Index over ICD-10 Beijing Clinical v601."""

    def __init__(self, terms: Sequence[str]) -> None:
        self.terms: List[str] = list(terms)
        self.term_to_idx: Dict[str, int] = {t: i for i, t in enumerate(self.terms)}
        self.n_terms = len(self.terms)
        self.exact_map: Dict[str, str] = {}
        self.canon_map: Dict[str, str] = {}
        self.term_canons: List[str] = []
        self.term_bigrams: List[Set[str]] = []
        self.term_chars: List[Set[str]] = []
        self.bigram_postings: Dict[str, List[int]] = defaultdict(list)
        self.char_postings: Dict[str, List[int]] = defaultdict(list)
        self.char_idf: Dict[str, float] = {}

        char_df: Counter[str] = Counter()
        for idx, term in enumerate(self.terms):
            self.exact_map.setdefault(term.strip(), term)
            canon = canonicalize_clinical_surface(term)
            self.term_canons.append(canon)
            if canon:
                self.canon_map.setdefault(canon, term)
            bgs = {canon[i:i + 2] for i in range(len(canon) - 1)} if len(canon) >= 2 else ({canon} if canon else set())
            chs = set(canon)
            self.term_bigrams.append(bgs)
            self.term_chars.append(chs)
            for bg in bgs:
                self.bigram_postings[bg].append(idx)
            for ch in chs:
                self.char_postings[ch].append(idx)
                char_df[ch] += 1

        for ch, df in char_df.items():
            self.char_idf[ch] = math.log((1.0 + self.n_terms) / (1.0 + df)) + 1.0

    @classmethod
    def from_chip_cdn_meta(cls, meta_dir: Path = SPLITS_DIR / "meta") -> "ICDCodebookIndex":
        icd_xlsx = meta_dir / "reference_4.xlsx"
        rows = read_xlsx_rows(icd_xlsx)
        # Row 1 of reference_4.xlsx is data ('A00', '霍乱'), not a header!
        raw_terms: List[str] = ["霍乱"]
        for r in rows:
            vals = list(r.values())
            if len(vals) >= 2 and vals[1].strip():
                raw_terms.append(vals[1].strip())
        proc_tsv = meta_dir / "reference_1.tsv"
        if proc_tsv.exists():
            for ln in proc_tsv.read_text(encoding="utf-8", errors="replace").splitlines():
                parts = [p.strip() for p in ln.split("\t") if p.strip()]
                if len(parts) >= 3:
                    raw_terms.append(parts[2])
                    raw_terms.append(parts[0])
                elif parts:
                    raw_terms.append(parts[0])
        unique_terms = list(dict.fromkeys(raw_terms))
        return cls(unique_terms)

    def block_candidates(self, query_canon: str, top_k: int = 35) -> List[int]:
        """Retrieve top_k candidate ICD indices in <1ms using 2-gram + rare-char IDF scoring."""
        if not query_canon:
            return []
        if query_canon in self.canon_map:
            exact_term = self.canon_map[query_canon]
            exact_idx = self.term_to_idx[exact_term]
        else:
            exact_idx = -1

        scores: Dict[int, float] = defaultdict(float)
        q_bgs = {query_canon[i:i + 2] for i in range(len(query_canon) - 1)} if len(query_canon) >= 2 else set()
        for bg in q_bgs:
            post = self.bigram_postings.get(bg)
            if post and len(post) <= 900:
                w = 2.2 / math.sqrt(len(post))
                for idx in post:
                    scores[idx] += w

        # Add rare character IDF signal for partial/reordered wording
        q_chars = sorted(
            (ch for ch in set(query_canon) if ch in self.char_postings),
            key=lambda ch: -self.char_idf.get(ch, 1.0),
        )[:8]
        for ch in q_chars:
            post = self.char_postings[ch]
            if len(post) <= 900:
                w = 0.6 * self.char_idf.get(ch, 1.0) / math.sqrt(len(post))
                for idx in post:
                    scores[idx] += w

        if exact_idx >= 0:
            scores[exact_idx] += 10.0

        if not scores:
            return []
        ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))[:top_k]
        return [idx for idx, _ in ranked]

    def pair_features(self, query_canon: str, term_idx: int) -> List[float]:
        """Compute 8 interpretable clinical matching features for (query_canon, candidate)."""
        cand = self.term_canons[term_idx]
        if not query_canon or not cand:
            return [0.0] * 8

        exact_canon = 1.0 if query_canon == cand else 0.0
        substr_match = 1.0 if (min(len(query_canon), len(cand)) >= 2 and (query_canon in cand or cand in query_canon)) else 0.0

        q_ch = set(query_canon)
        c_ch = self.term_chars[term_idx]
        char_jacc = len(q_ch & c_ch) / max(len(q_ch | c_ch), 1)

        q_bg = {query_canon[i:i + 2] for i in range(len(query_canon) - 1)} if len(query_canon) >= 2 else {query_canon}
        c_bg = self.term_bigrams[term_idx]
        bg_dice = (2.0 * len(q_bg & c_bg)) / max(len(q_bg) + len(c_bg), 1)

        q_tg = {query_canon[i:i + 3] for i in range(len(query_canon) - 2)} if len(query_canon) >= 3 else q_bg
        c_tg = {cand[i:i + 3] for i in range(len(cand) - 2)} if len(cand) >= 3 else c_bg
        tg_dice = (2.0 * len(q_tg & c_tg)) / max(len(q_tg) + len(c_tg), 1)

        q_idf_sum = sum(self.char_idf.get(ch, 1.0) for ch in q_ch) or 1.0
        idf_recall = sum(self.char_idf.get(ch, 1.0) for ch in (q_ch & c_ch)) / q_idf_sum

        sfx2 = 1.0 if (len(query_canon) >= 2 and len(cand) >= 2 and query_canon[-2:] == cand[-2:]) else 0.0
        len_close = min(len(query_canon), len(cand)) / max(len(query_canon), len(cand), 1)

        return [exact_canon, substr_match, char_jacc, bg_dice, tg_dice, idf_recall, sfx2, len_close]


DEFAULT_HEURISTIC_WEIGHTS = np.asarray([3.5, 1.1, 1.2, 2.2, 1.2, 1.8, 0.7, 0.5], dtype=np.float64)


def _score_features(feats: Sequence[float], weights: np.ndarray, bias: float = 0.0) -> float:
    return float(np.dot(np.asarray(feats, dtype=np.float64), weights) + bias)


def _fit_pairwise_reranker(
    pair_X: np.ndarray,
    pair_y: np.ndarray,
    l2_reg: float = 1e-2,
    n_steps: int = 240,
    lr: float = 0.08,
) -> Tuple[np.ndarray, float]:
    """Fit 8-feature L2-regularized Logistic classifier initialized at domain heuristic prior."""
    w = DEFAULT_HEURISTIC_WEIGHTS.copy()
    b = -2.2
    if len(pair_X) == 0:
        return w, b

    mw = np.zeros_like(w)
    vw = np.zeros_like(w)
    mb = 0.0
    vb = 0.0
    for step in range(1, n_steps + 1):
        z = np.clip(pair_X @ w + b, -20.0, 20.0)
        probs = 1.0 / (1.0 + np.exp(-z))
        diff = (probs - pair_y) / len(pair_y)
        # Shrink towards domain prior rather than zero for strong low-resource stability
        gw = pair_X.T @ diff + l2_reg * (w - DEFAULT_HEURISTIC_WEIGHTS)
        gb = float(np.sum(diff))

        mw = 0.9 * mw + 0.1 * gw
        vw = 0.999 * vw + 0.001 * (gw * gw)
        mb = 0.9 * mb + 0.1 * gb
        vb = 0.999 * vb + 0.001 * (gb * gb)

        w -= lr * (mw / (1.0 - 0.9 ** step)) / (np.sqrt(vw / (1.0 - 0.999 ** step)) + 1e-8)
        b -= lr * (mb / (1.0 - 0.9 ** step)) / (math.sqrt(vb / (1.0 - 0.999 ** step)) + 1e-8)
    return w, b


def evaluate_chip_cdn(
    gold_lists: Sequence[List[str]],
    pred_lists: Sequence[List[str]],
    top5_lists: Optional[Sequence[Set[str]]] = None,
) -> Dict[str, Any]:
    """Compute official CHIP-CDN Term-Level Micro-F1, Exact-Set Accuracy, and Top-5 Recall."""
    tp = fp = fn = exact_sets = 0
    cand_hits = total_gold_terms = 0
    for idx, (g_terms, p_terms) in enumerate(zip(gold_lists, pred_lists)):
        gs = set(t.strip() for t in g_terms if t.strip())
        ps = set(t.strip() for t in p_terms if t.strip())
        tp += len(gs & ps)
        fp += len(ps - gs)
        fn += len(gs - ps)
        if gs == ps:
            exact_sets += 1
        if top5_lists is not None:
            total_gold_terms += len(gs)
            cand_hits += len(gs & top5_lists[idx])

    prec = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    rec = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0
    out: Dict[str, Any] = {
        "n": len(gold_lists),
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "micro_precision": round(prec, 4),
        "micro_recall": round(rec, 4),
        "micro_f1": round(f1, 4),
        "exact_set_accuracy": round(exact_sets / max(len(gold_lists), 1), 4),
    }
    if top5_lists is not None:
        out["top5_candidate_recall"] = round(cand_hits / max(total_gold_terms, 1), 4)
    return out


def _predict_single_mention(
    mention: str,
    index: ICDCodebookIndex,
    weights: np.ndarray,
    bias: float,
    alias_memory: Optional[Dict[str, List[str]]] = None,
    use_morphology: bool = True,
    use_splitter: bool = True,
    accept_threshold: float = 0.0,
) -> Tuple[List[str], Set[str], float]:
    """Predict normalized ICD terms, Top-5 union, and confidence margin for a mention."""
    raw = (mention or "").strip()
    if alias_memory:
        canon_raw = canonicalize_clinical_surface(raw) if use_morphology else norm_ws(raw)
        if raw in alias_memory:
            terms = alias_memory[raw]
            return terms, set(terms), 5.0
        if canon_raw in alias_memory:
            terms = alias_memory[canon_raw]
            return terms, set(terms), 4.5

    clauses = split_compound_diagnosis(raw) if use_splitter else [raw]
    if len(clauses) > 1 and raw not in clauses:
        eval_clauses = clauses
    else:
        eval_clauses = [raw]

    chosen_terms: List[str] = []
    top5_union: Set[str] = set()
    min_margin = 10.0

    for cl_idx, clause in enumerate(eval_clauses):
        canon = canonicalize_clinical_surface(clause) if use_morphology else norm_ws(clause)
        if alias_memory and canon in alias_memory:
            for t in alias_memory[canon]:
                if t not in chosen_terms:
                    chosen_terms.append(t)
                top5_union.add(t)
            continue

        cands = index.block_candidates(canon, top_k=35)
        if not cands and use_morphology:
            stripped = strip_anatomical_laterality(canon)
            if stripped != canon:
                cands = index.block_candidates(stripped, top_k=25)
                canon = stripped

        if not cands:
            continue
        scored: List[Tuple[float, int]] = []
        for idx in cands:
            sc = _score_features(index.pair_features(canon, idx), weights, bias)
            scored.append((sc, idx))
        scored.sort(key=lambda x: -x[0])

        for _, tidx in scored[:5]:
            top5_union.add(index.terms[tidx])

        best_sc, best_idx = scored[0]
        second_sc = scored[1][0] if len(scored) > 1 else best_sc - 2.0
        margin = best_sc - second_sc
        min_margin = min(min_margin, margin)

        if cl_idx == 0 or best_sc >= accept_threshold or len(eval_clauses) <= 2:
            tname = index.terms[best_idx]
            if tname not in chosen_terms:
                chosen_terms.append(tname)

    if not chosen_terms and top5_union:
        chosen_terms = [next(iter(top5_union))]
    return chosen_terms, top5_union, min_margin


def _predict_batch0_baseline(mention: str, index: ICDCodebookIndex) -> Tuple[List[str], Set[str]]:
    """Batch 0 baseline: exact codebook lookup else naive unnormalized first-match fallback."""
    s = (mention or "").strip()
    if s in index.exact_map:
        t = index.exact_map[s]
        return [t], {t}
    # Naive substring/prefix match on top few rare-char postings
    best_idx = -1
    best_score = -1.0
    for ch in list(dict.fromkeys(s))[:3]:
        for tidx in index.char_postings.get(ch, [])[:60]:
            t = index.terms[tidx]
            common = len(set(s) & set(t))
            sc = common / max(len(set(s) | set(t)), 1)
            if sc > best_score:
                best_score = sc
                best_idx = tidx
    if best_idx >= 0:
        t = index.terms[best_idx]
        return [t], {t}
    return [s], {s}


def _build_pairwise_training_data(
    anchors: Sequence[Tuple[str, List[str]]],
    index: ICDCodebookIndex,
) -> Tuple[np.ndarray, np.ndarray]:
    """Construct positive + hard-negative feature pairs from scarce gold annotations."""
    xs: List[List[float]] = []
    ys: List[float] = []
    term_to_idx = {t: i for i, t in enumerate(index.terms)}

    for mention, targets in anchors:
        clauses = split_compound_diagnosis(mention)
        query_list = clauses if len(clauses) == len(targets) else [mention]
        for q_raw in query_list:
            q_canon = canonicalize_clinical_surface(q_raw)
            if not q_canon:
                continue
            cand_idxs = index.block_candidates(q_canon, top_k=25)
            pos_idxs = [term_to_idx[t] for t in targets if t in term_to_idx]
            if not pos_idxs:
                continue
            # Match clause to best gold target
            best_pos = max(pos_idxs, key=lambda pi: _score_features(index.pair_features(q_canon, pi), DEFAULT_HEURISTIC_WEIGHTS))
            xs.append(index.pair_features(q_canon, best_pos))
            ys.append(1.0)
            neg_added = 0
            pos_set = set(pos_idxs)
            for ni in cand_idxs:
                if ni not in pos_set:
                    xs.append(index.pair_features(q_canon, ni))
                    ys.append(0.0)
                    neg_added += 1
                    if neg_added >= 4:
                        break
    if not xs:
        return np.zeros((0, 8), dtype=np.float64), np.zeros(0, dtype=np.float64)
    return np.asarray(xs, dtype=np.float64), np.asarray(ys, dtype=np.float64)


def _load_cdn_split(split_name: str) -> Tuple[List[str], List[List[str]]]:
    path = SPLITS_DIR / f"{split_name}.jsonl"
    texts: List[str] = []
    targets: List[List[str]] = []
    for ln in path.read_text(encoding="utf-8").splitlines():
        if not ln.strip():
            continue
        r = json.loads(ln)
        texts.append(str(r["text"]).strip())
        targets.append([t.strip() for t in str(r["normalized_result"]).split("##") if t.strip()])
    return texts, targets


def _register_aliases(alias_mem: Dict[str, List[str]], txt: str, tgts: List[str], index: ICDCodebookIndex) -> None:
    """Register full-mention and aligned sub-clause aliases from a verified gold pair."""
    alias_mem[txt] = tgts
    canon_full = canonicalize_clinical_surface(txt)
    if canon_full:
        alias_mem[canon_full] = tgts
    clauses = split_compound_diagnosis(txt)
    if len(clauses) > 1 and len(clauses) == len(tgts):
        remaining = list(tgts)
        for cl in clauses:
            c_cl = canonicalize_clinical_surface(cl)
            if not c_cl or not remaining:
                continue
            best_t = max(remaining, key=lambda t: entity_similarity(c_cl, canonicalize_clinical_surface(t)))
            if entity_similarity(c_cl, canonicalize_clinical_surface(best_t)) >= 0.25:
                alias_mem.setdefault(c_cl, [best_t])
                remaining.remove(best_t)


def run_chip_cdn_experiment(out_state_path: Path = STATE_OUT_PATH) -> Dict[str, Any]:
    """Execute controlled 4-arm low-resource CHIP-CDN experiment on val.jsonl."""
    t0 = time.perf_counter()
    index = ICDCodebookIndex.from_chip_cdn_meta()
    b1_x, b1_y = _load_cdn_split("train_batch_1")
    b2_x, b2_y = _load_cdn_split("train_batch_2")
    b3_x, b3_y = _load_cdn_split("train_batch_3")
    val_x, val_y = _load_cdn_split("val")
    total_train_pool = len(b1_x) + len(b2_x) + len(b3_x)

    # 1. Arm 0: Batch 0 exact/substring baseline (0 labels)
    arm0_preds: List[List[str]] = []
    arm0_top5: List[Set[str]] = []
    for q in val_x:
        p, t5 = _predict_batch0_baseline(q, index)
        arm0_preds.append(p)
        arm0_top5.append(t5)
    arm0_metrics = evaluate_chip_cdn(val_y, arm0_preds, arm0_top5)

    # 2. Arm 2: Progressive Low-Resource Ours (B0 -> B1 [0 labels] -> B2 [60 labels] -> B3 [120 labels])
    arm2_stages: List[Dict[str, Any]] = [
        {"stage": "batch_0", "gold_labels": 0, "label_ratio_pct": 0.0, "val_metrics": arm0_metrics}
    ]

    # Batch 1 (0 labels): Morphology + Inverted Blocking + Compound Splitter + Domain Prior
    w_cur = DEFAULT_HEURISTIC_WEIGHTS.copy()
    b_cur = -2.2
    b1_preds, b1_top5 = [], []
    for q in val_x:
        p, t5, _ = _predict_single_mention(
            q, index, w_cur, b_cur, alias_memory=None, use_morphology=True, use_splitter=True, accept_threshold=1.8
        )
        b1_preds.append(p)
        b1_top5.append(t5)
    arm2_stages.append({
        "stage": "batch_1",
        "gold_labels": 0,
        "label_ratio_pct": 0.0,
        "val_metrics": evaluate_chip_cdn(val_y, b1_preds, b1_top5),
    })

    # Batch 2 (60 active gray-zone labels = 1.25% of 4,800) from train_batch_1 + train_batch_2
    pool_b12_x = b1_x + b2_x
    pool_b12_y = b1_y + b2_y
    freq_b12 = Counter(canonicalize_clinical_surface(q) for q in pool_b12_x)
    b12_scored: List[Tuple[float, int]] = []
    for idx, q in enumerate(pool_b12_x):
        cq = canonicalize_clinical_surface(q)
        if cq in index.canon_map:
            continue
        _, _, margin = _predict_single_mention(q, index, w_cur, b_cur, use_morphology=True, use_splitter=True)
        gray_dist = abs(margin - 0.20)
        freq_bonus = 0.25 * math.log1p(freq_b12[cq])
        b12_scored.append((gray_dist - freq_bonus, idx))
    b12_scored.sort(key=lambda x: x[0])

    selected_b2: List[int] = []
    seen_canons: Set[str] = set()
    for _, idx in b12_scored:
        cq = canonicalize_clinical_surface(pool_b12_x[idx])
        if cq in seen_canons:
            continue
        seen_canons.add(cq)
        selected_b2.append(idx)
        if len(selected_b2) >= 60:
            break

    anchors_b2: List[Tuple[str, List[str]]] = [(pool_b12_x[i], pool_b12_y[i]) for i in selected_b2]
    alias_mem_b2: Dict[str, List[str]] = {}
    for txt, tgts in anchors_b2:
        _register_aliases(alias_mem_b2, txt, tgts, index)

    pair_X2, pair_y2 = _build_pairwise_training_data(anchors_b2, index)
    w_b2, b_b2 = _fit_pairwise_reranker(pair_X2, pair_y2, l2_reg=0.12, n_steps=180, lr=0.05)

    b2_preds, b2_top5 = [], []
    for q in val_x:
        p, t5, _ = _predict_single_mention(
            q, index, w_b2, b_b2, alias_memory=alias_mem_b2, use_morphology=True, use_splitter=True, accept_threshold=1.8
        )
        b2_preds.append(p)
        b2_top5.append(t5)
    arm2_stages.append({
        "stage": "batch_2",
        "gold_labels": len(anchors_b2),
        "label_ratio_pct": round(100.0 * len(anchors_b2) / total_train_pool, 2),
        "val_metrics": evaluate_chip_cdn(val_y, b2_preds, b2_top5),
    })

    # Batch 3 (+60 active gray-zone labels = 120 cumulative = 2.50% < 3%) from train_batch_3
    freq_b3 = Counter(canonicalize_clinical_surface(q) for q in (pool_b12_x + b3_x))
    b3_scored: List[Tuple[float, int]] = []
    for idx, q in enumerate(b3_x):
        cq = canonicalize_clinical_surface(q)
        if cq in index.canon_map or cq in alias_mem_b2:
            continue
        _, _, margin = _predict_single_mention(q, index, w_b2, b_b2, alias_memory=alias_mem_b2, use_morphology=True, use_splitter=True)
        gray_dist = abs(margin - 0.20)
        freq_bonus = 0.25 * math.log1p(freq_b3[cq])
        b3_scored.append((gray_dist - freq_bonus, idx))
    b3_scored.sort(key=lambda x: x[0])

    selected_b3: List[int] = []
    for _, idx in b3_scored:
        cq = canonicalize_clinical_surface(b3_x[idx])
        if cq in seen_canons:
            continue
        seen_canons.add(cq)
        selected_b3.append(idx)
        if len(selected_b3) >= 60:
            break

    anchors_b3 = anchors_b2 + [(b3_x[i], b3_y[i]) for i in selected_b3]
    alias_mem_b3 = dict(alias_mem_b2)
    for txt, tgts in anchors_b3[len(anchors_b2):]:
        _register_aliases(alias_mem_b3, txt, tgts, index)

    pair_X3, pair_y3 = _build_pairwise_training_data(anchors_b3, index)
    w_b3, b_b3 = _fit_pairwise_reranker(pair_X3, pair_y3, l2_reg=0.10, n_steps=200, lr=0.05)

    # Calibrate split acceptance threshold on scarce 120 gold anchors (NOT val!)
    best_th = 1.6
    best_anchor_f1 = -1.0
    anchor_x = [a[0] for a in anchors_b3]
    anchor_y = [a[1] for a in anchors_b3]
    for th in (0.6, 1.0, 1.4, 1.8, 2.2):
        apreds = [
            _predict_single_mention(q, index, w_b3, b_b3, alias_memory=None, use_morphology=True, use_splitter=True, accept_threshold=th)[0]
            for q in anchor_x
        ]
        f1 = evaluate_chip_cdn(anchor_y, apreds)["micro_f1"]
        if f1 > best_anchor_f1:
            best_anchor_f1 = f1
            best_th = th

    b3_preds, b3_top5 = [], []
    for q in val_x:
        p, t5, _ = _predict_single_mention(
            q, index, w_b3, b_b3, alias_memory=alias_mem_b3, use_morphology=True, use_splitter=True, accept_threshold=best_th
        )
        b3_preds.append(p)
        b3_top5.append(t5)
    arm2_stages.append({
        "stage": "batch_3",
        "gold_labels": len(anchors_b3),
        "label_ratio_pct": round(100.0 * len(anchors_b3) / total_train_pool, 2),
        "calibrated_split_threshold": best_th,
        "val_metrics": evaluate_chip_cdn(val_y, b3_preds, b3_top5),
    })

    # 3. Arm 1: Naive Random Few-Shot (120 random labels = 2.50%, no morphology, no splitter, basic Dice)
    rng = random.Random(SEED + 301)
    all_x = b1_x + b2_x + b3_x
    all_y = b1_y + b2_y + b3_y
    rand_idxs = rng.sample(range(total_train_pool), len(anchors_b3))
    rand_mem = {norm_ws(all_x[i]): all_y[i] for i in rand_idxs}
    arm1_preds: List[List[str]] = []
    arm1_top5: List[Set[str]] = []
    for q in val_x:
        nq = norm_ws(q)
        if nq in rand_mem:
            arm1_preds.append(rand_mem[nq])
            arm1_top5.append(set(rand_mem[nq]))
            continue
        p, t5 = _predict_batch0_baseline(q, index)
        # Re-rank top5 with basic entity_similarity
        if t5:
            best_t = max(t5, key=lambda cand: entity_similarity(nq, cand))
            arm1_preds.append([best_t])
            arm1_top5.append(t5)
        else:
            arm1_preds.append(p)
            arm1_top5.append(t5)
    arm1_metrics = evaluate_chip_cdn(val_y, arm1_preds, arm1_top5)

    # 4. Arm 3: Oracle 100% Reference Ceiling (4,800 train labels, NOT deployed)
    oracle_mem: Dict[str, List[str]] = {}
    for txt, tgts in zip(all_x, all_y):
        oracle_mem[txt] = tgts
        oracle_mem[canonicalize_clinical_surface(txt)] = tgts
    orc_anchors = list(zip(all_x[:1200], all_y[:1200]))
    pair_Xo, pair_yo = _build_pairwise_training_data(orc_anchors, index)
    w_o, b_o = _fit_pairwise_reranker(pair_Xo, pair_yo)
    orc_preds, orc_top5 = [], []
    for q in val_x:
        p, t5, _ = _predict_single_mention(
            q, index, w_o, b_o, alias_memory=oracle_mem, use_morphology=True, use_splitter=True, accept_threshold=best_th
        )
        orc_preds.append(p)
        orc_top5.append(t5)
    oracle_metrics = evaluate_chip_cdn(val_y, orc_preds, orc_top5)

    # Save ONLY scarce 120-label state (NEVER Oracle 100%)
    exported_state = {
        "schema_version": "1.0.0",
        "method": "Low-Resource Ontology Morphology + Gray-Zone Active Calibration",
        "seed": SEED,
        "codebook_size": index.n_terms,
        "gold_labels_used": len(anchors_b3),
        "total_train_pool": total_train_pool,
        "label_ratio_pct": round(100.0 * len(anchors_b3) / total_train_pool, 2),
        "calibrated_split_threshold": best_th,
        "reranker_weights": [round(float(v), 5) for v in w_b3],
        "reranker_bias": round(float(b_b3), 5),
        "gray_zone_ledger_count": len(anchors_b3),
        "gray_zone_ledger": [{"mention": m, "normalized_terms": ts} for m, ts in anchors_b3],
    }
    out_state_path.parent.mkdir(parents=True, exist_ok=True)
    out_state_path.write_text(json.dumps(exported_state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    b3_f1 = arm2_stages[-1]["val_metrics"]["micro_f1"]
    orc_f1 = max(oracle_metrics["micro_f1"], 1e-6)
    return {
        "task_key": "chip_cdn",
        "codebook_terms": index.n_terms,
        "total_train_pool": total_train_pool,
        "val_size": len(val_x),
        "max_label_budget": len(anchors_b3),
        "max_label_ratio_pct": round(100.0 * len(anchors_b3) / total_train_pool, 2),
        "elapsed_s": round(time.perf_counter() - t0, 2),
        "arm0_baseline": arm0_metrics,
        "arm1_naive_random_fewshot": {
            "gold_labels": len(rand_idxs),
            "label_ratio_pct": round(100.0 * len(rand_idxs) / total_train_pool, 2),
            "val_metrics": arm1_metrics,
        },
        "arm2_progressive_ours": arm2_stages,
        "arm3_oracle_100pct_reference_only": {
            "gold_labels": total_train_pool,
            "label_ratio_pct": 100.0,
            "deployed": False,
            "val_metrics": oracle_metrics,
        },
        "label_efficiency_vs_oracle_pct": {
            "micro_f1_retention_pct": round(100.0 * b3_f1 / orc_f1, 1),
        },
        "state_path": out_state_path.relative_to(ROOT).as_posix(),
    }


def main() -> int:
    rep = run_chip_cdn_experiment()
    print(f"[CHIP-CDN] Finished in {rep['elapsed_s']}s | codebook={rep['codebook_terms']} | budget={rep['max_label_budget']}/{rep['total_train_pool']} ({rep['max_label_ratio_pct']}%)")
    print("  Arm0 Baseline (0 labels):", rep["arm0_baseline"])
    for st in rep["arm2_progressive_ours"][1:]:
        print(f"  Arm2 {st['stage']} ({st['gold_labels']} labels / {st['label_ratio_pct']}%):", st["val_metrics"])
    print("  Arm1 Random Few-Shot (120 labels):", rep["arm1_naive_random_fewshot"]["val_metrics"])
    print("  Arm3 Oracle 100% Ref (NOT deployed):", rep["arm3_oracle_100pct_reference_only"]["val_metrics"])
    print("  Label Efficiency:", rep["label_efficiency_vs_oracle_pct"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
