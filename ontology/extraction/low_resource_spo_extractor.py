#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Track 4B: Low-Resource 53-Schema Biomedical SPO Relation Extractor (CBLUE CMeIE-V2).

Strict low-resource & anti-leakage design:
  - Layer 1 (Full-Scale 2,868 val.jsonl): Ontology 53-schema + ICD disease codebook +
    active rare-schema sampling (<= 300 / 11,471 = 2.62% labels, < 3%) vs Arm 0 baseline,
    Arm 1 same-budget random few-shot, and undeployed Oracle 100% ceiling.
  - Layer 2 (Live Zero-Finetuning KGGen LLM + Verbatim Gate on 60 stratified val docs):
    Bare 0-shot LLM vs 53-Schema 0-shot + Verbatim Anti-Hallucination Gate vs Active
    Low-Resource Dynamic Exemplar Retrieval (<= 150 / 11,471 = 1.31% active bank).
  - Never prints val.jsonl sample texts; never touches heldout_test.jsonl.
"""
from __future__ import annotations

import json
import math
import os
import random
import re
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2]).resolve()
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ontology.common import (  # noqa: E402
    DEFAULT_PRICE_PER_1M_INPUT_CNY,
    DEFAULT_PRICE_PER_1M_OUTPUT_CNY,
    norm_ws,
)
from ontology.extraction.clinical_decision_tree_extractor import (  # noqa: E402
    ThreadSafeDeepSeekClient,
    _recover_verbatim_span,
)
from scripts.prepare_external_benchmark_vault import SPLITS_DIR, read_xlsx_rows  # noqa: E402

SEED = 20261203
STATE_OUT_PATH = ROOT / "ontology" / "state" / "low_resource_spo_extractor.json"
SCHEMAS_PATH = SPLITS_DIR / "cmeie_v2" / "meta" / "53_schemas.json"

# Biomedical sentence-level predicate cue triggers (zero-label domain ontology priors)
PREDICATE_CUE_PATTERNS: Dict[str, re.Pattern[str]] = {
    "临床表现": re.compile(r"(临床表现|主要表现|常见症状|症状|体征|表现为|可出现|可见|伴有|多见)"),
    "病因": re.compile(r"(病因|致病|病原体|病原菌|由.{1,10}引起|原因|发病原因)"),
    "发病机制": re.compile(r"(发病机制|机制|病理生理|机理)"),
    "病理分型": re.compile(r"(分型|类型|分为|可分为|分类|亚型|病理类型)"),
    "药物治疗": re.compile(r"(药物治疗|药物|口服|静脉|注射|静滴|肌注|用药|应用|选用|给予|抗生素|激素|制剂)"),
    "手术治疗": re.compile(r"(手术|切除|吻合|造瘘|修补|移植|引流|清创|截肢|支架|成形术|根治术)"),
    "辅助治疗": re.compile(r"(辅助治疗|支持治疗|理疗|康复|营养支持|氧疗|吸氧|对症治疗|饮食|休息|透析|护理)"),
    "化疗": re.compile(r"(化疗|化学治疗|化疗方案)"),
    "放射治疗": re.compile(r"(放疗|放射治疗|照射)"),
    "实验室检查": re.compile(r"(实验室检查|血常规|尿常规|生化|血清|血浆|抗体|培养|涂片|酶学|检测|化验|指标)"),
    "影像学检查": re.compile(r"(影像学|CT|MRI|X线|超声|B超|彩超|造影|核磁|胸片|摄片|平片|PET|心电图)"),
    "内窥镜检查": re.compile(r"(内镜|胃镜|肠镜|支气管镜|宫腔镜|腹腔镜|膀胱镜|喉镜|关节镜|内窥镜)"),
    "组织学检查": re.compile(r"(活检|病理检查|组织学|切片|穿刺活检|骨髓穿刺)"),
    "辅助检查": re.compile(r"(辅助检查|检查|测定|监测|试验|评估)"),
    "鉴别诊断": re.compile(r"(鉴别诊断|鉴别|应与|需与|相鉴别)"),
    "并发症": re.compile(r"(并发|并发症|合并|继发)"),
    "相关（导致）": re.compile(r"(导致|引起|诱发|造成|致使|引发|可致|易致)"),
    "相关（转化）": re.compile(r"(转化|恶变|进展为|演变为|发展为|转变为)"),
    "相关（症状）": re.compile(r"(伴发|合并症状|相关症状)"),
    "发病部位": re.compile(r"(发病部位|好发于|多发于|累及|侵犯|位于|发生在)"),
    "转移部位": re.compile(r"(转移至|转移到|远处转移|淋巴结转移|骨转移|肝转移|肺转移|脑转移)"),
    "外侵部位": re.compile(r"(侵犯|侵及|浸润|累及周围)"),
    "多发群体": re.compile(r"(多见于|好发于|多发群体|高发人群|易感人群|老年人|儿童|青壮年|婴幼儿|新生儿|女性|男性)"),
    "发病年龄": re.compile(r"(发病年龄|岁|年龄|好发年龄|青春期|中年|老年)"),
    "发病性别倾向": re.compile(r"(男女|男性多于|女性多于|性别|男多于女|女多于男)"),
    "发病率": re.compile(r"(发病率|患病率|占|%|万分之|千分之)"),
    "死亡率": re.compile(r"(死亡率|病死率)"),
    "预后状况": re.compile(r"(预后|治愈|复发|缓解|病程|自限性)"),
    "预后生存率": re.compile(r"(生存率|5年生存|存活率)"),
    "高危因素": re.compile(r"(高危因素|危险因素|诱因|易患因素|吸烟|酗酒|肥胖|高血压|糖尿病)"),
    "遗传因素": re.compile(r"(遗传|常染色体|基因突变|家族史|显性遗传|隐性遗传)"),
    "病史": re.compile(r"(病史|既往史|家族史|接触史|外伤史|手术史)"),
    "预防": re.compile(r"(预防|疫苗|接种|避免|卫生|隔离|戒烟)"),
    "传播途径": re.compile(r"(传播|飞沫|接触传播|血液传播|母婴|粪-口|呼吸道传播)"),
    "多发季节": re.compile(r"(季节|冬春|夏秋|冬季|夏季|春季|秋季)"),
    "就诊科室": re.compile(r"(科室|内科|外科|儿科|妇科|皮肤科|急诊科|神经内科|心内科)"),
    "阶段": re.compile(r"(分期|Ⅰ期|Ⅱ期|Ⅲ期|Ⅳ期|早期|中期|晚期|急性期|慢性期|恢复期)"),
    "同义词": re.compile(r"(又称|简称|亦称|俗称|即|[（(][A-Za-z][A-Za-z0-9\-/]{1,14}[)）])"),
}

_SYNONYM_PAREN_RE = re.compile(
    r"([\u4e00-\u9fa5]{2,14})\s*[（(]\s*(?:简称|又称|即)?\s*([A-Za-z][A-Za-z0-9\-]{1,12}|[\u4e00-\u9fa5]{2,12})\s*[)）]"
)
_DISEASE_SUFFIX_RE = re.compile(
    r"[\u4e00-\u9fa5A-Za-z0-9]{2,12}(?:综合征|病|症|炎|癌|瘤|衰竭|梗死|出血|感染|结石|骨折|溃疡|硬化|贫血|囊肿|积液|中毒|损伤|障碍|休克|水肿|血栓|狭窄|畸形)"
)
_SENT_SPLIT_RE = re.compile(r"[。！？；;\n]+")
_CLAUSE_SPLIT_RE = re.compile(r"[，,、；;：:。！？\n]+")


def _load_jsonl(path: Path) -> List[Dict[str, Any]]:
    return [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]


def load_cmeie_53_schemas(schema_path: Path = SCHEMAS_PATH) -> List[Dict[str, str]]:
    """Load all 53 official CMeIE-V2 relation schemas."""
    raw = "\n".join(
        ln for ln in schema_path.read_text(encoding="utf-8").splitlines()
        if not ln.strip().startswith("#")
    )
    items = json.loads(raw)
    return [
        {
            "subject_type": str(it["subject_type"]).strip(),
            "predicate": str(it["predicate"]).strip(),
            "object_type": str(it["object_type"]).strip(),
            "direction": str(it.get("direction", "1")).strip(),
        }
        for it in items
    ]


def apply_schema_and_verbatim_gate(
    raw_spos: Any,
    source_text: str,
    valid_predicates: Set[str],
    apply_schema_gate: bool = True,
    apply_verbatim_gate: bool = True,
) -> Tuple[List[Tuple[str, str, str]], Dict[str, int]]:
    """Enforce 53-schema predicate whitelist and exact verbatim subject/object grounding."""
    stats = {
        "raw_spos": 0,
        "kept_spos": 0,
        "non_verbatim_rejected": 0,
        "invalid_schema_rejected": 0,
    }
    if not isinstance(raw_spos, list):
        return [], stats

    seen: Set[Tuple[str, str, str]] = set()
    kept: List[Tuple[str, str, str]] = []
    for item in raw_spos:
        if isinstance(item, dict):
            s_raw = str(item.get("subject") or item.get("s") or "").strip()
            p_raw = str(item.get("predicate") or item.get("p") or "").strip()
            o_val = item.get("object") if "object" in item else item.get("o")
            if isinstance(o_val, dict):
                o_raw = str(o_val.get("@value") or "").strip()
            else:
                o_raw = str(o_val or "").strip()
        elif isinstance(item, (list, tuple)) and len(item) >= 3:
            s_raw, p_raw, o_raw = str(item[0] or "").strip(), str(item[1] or "").strip(), str(item[2] or "").strip()
        else:
            continue

        if not s_raw or not p_raw or not o_raw:
            continue
        stats["raw_spos"] += 1

        if apply_schema_gate and p_raw not in valid_predicates:
            stats["invalid_schema_rejected"] += 1
            continue

        if apply_verbatim_gate:
            rec_s = _recover_verbatim_span(s_raw, source_text)
            rec_o = _recover_verbatim_span(o_raw, source_text)
            if rec_s is None or rec_o is None:
                stats["non_verbatim_rejected"] += 1
                continue
            s_clean, o_clean = rec_s, rec_o
        else:
            s_clean, o_clean = s_raw, o_raw

        if s_clean == o_clean:
            continue
        triple = (s_clean, p_raw, o_clean)
        if triple not in seen:
            seen.add(triple)
            kept.append(triple)
            stats["kept_spos"] += 1

    return kept, stats


def _gold_spo_set(doc: Dict[str, Any]) -> Set[Tuple[str, str, str]]:
    out: Set[Tuple[str, str, str]] = set()
    for spo in doc.get("spo_list") or []:
        s = str(spo.get("subject") or "").strip()
        p = str(spo.get("predicate") or "").strip()
        o_dict = spo.get("object")
        o = str(o_dict.get("@value") if isinstance(o_dict, dict) else (o_dict or "")).strip()
        if s and p and o:
            out.add((s, p, o))
    return out


def _char_overlap_ratio(a: str, b: str) -> float:
    sa, sb = set(norm_ws(a)), set(norm_ws(b))
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / max(len(sa | sb), 1)


def _f1(tp: int, fp: int, fn: int) -> Tuple[float, float, float]:
    p = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    r = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = (2 * p * r / (p + r)) if (p + r) > 0 else 0.0
    return round(p, 4), round(r, 4), round(f1, 4)


def evaluate_spo_predictions(
    gold_docs: Sequence[Dict[str, Any]],
    pred_lists: Sequence[Sequence[Tuple[str, str, str]]],
    valid_predicates: Set[str],
) -> Dict[str, Any]:
    """Compute strict SPO micro-F1, relaxed span-overlap F1, schema compliance, and verbatim grounding."""
    tp = fp = fn = 0
    r_tp = r_fp = r_fn = 0
    pred_total = 0
    pred_schema_ok = 0
    pred_verbatim_ok = 0
    recalled_predicates: Set[str] = set()
    gold_predicates: Set[str] = set()

    for doc, preds in zip(gold_docs, pred_lists):
        src = str(doc.get("text") or "")
        gold_set = _gold_spo_set(doc)
        pred_set = set(preds)
        for _, p, _ in gold_set:
            gold_predicates.add(p)

        for s, p, o in pred_set:
            pred_total += 1
            if p in valid_predicates:
                pred_schema_ok += 1
            if (s in src or norm_ws(s) in norm_ws(src)) and (o in src or norm_ws(o) in norm_ws(src)):
                pred_verbatim_ok += 1

        inter = gold_set & pred_set
        for _, p, _ in inter:
            recalled_predicates.add(p)
        tp += len(inter)
        fp += len(pred_set - gold_set)
        fn += len(gold_set - pred_set)

        # Relaxed span matching (same predicate + >=0.5 char Jaccard or substring containment on s & o)
        matched_g: Set[int] = set()
        g_list = list(gold_set)
        doc_rtp = 0
        for ps, pp, po in pred_set:
            hit_idx = -1
            for gi, (gs, gp, go) in enumerate(g_list):
                if gi in matched_g or pp != gp:
                    continue
                s_ok = (ps in gs or gs in ps or _char_overlap_ratio(ps, gs) >= 0.5)
                o_ok = (po in go or go in po or _char_overlap_ratio(po, go) >= 0.5)
                if s_ok and o_ok:
                    hit_idx = gi
                    break
            if hit_idx >= 0:
                matched_g.add(hit_idx)
                doc_rtp += 1
        r_tp += doc_rtp
        r_fp += len(pred_set) - doc_rtp
        r_fn += len(g_list) - doc_rtp

    sp, sr, sf1 = _f1(tp, fp, fn)
    rp, rr, rf1 = _f1(r_tp, r_fp, r_fn)
    return {
        "n_val_docs": len(gold_docs),
        "strict_spo_precision": sp,
        "strict_spo_recall": sr,
        "strict_spo_f1": sf1,
        "relaxed_span_precision": rp,
        "relaxed_span_recall": rr,
        "relaxed_span_f1": rf1,
        "schema_compliance_rate": round(pred_schema_ok / max(pred_total, 1), 4),
        "verbatim_grounding_rate": round(pred_verbatim_ok / max(pred_total, 1), 4),
        "distinct_predicates_recalled": len(recalled_predicates),
        "distinct_predicates_in_val": len(gold_predicates),
        "predicted_spos_total": pred_total,
    }


def _select_active_schema_coverage_docs(
    train_pool: Sequence[Dict[str, Any]],
    budget: int,
) -> List[Dict[str, Any]]:
    """Active low-resource sampler maximizing schema cue diversity & entity density without val peeking."""
    selected: List[Dict[str, Any]] = []
    used_ids: Set[str] = set()
    cue_counts: Counter[str] = Counter()

    # Precompute cue hits for every training document using text ONLY (no gold labels used in scoring!)
    doc_cues: List[Tuple[int, Set[str], int]] = []
    for idx, doc in enumerate(train_pool):
        txt = str(doc.get("text") or "")
        hits = {p for p, rx in PREDICATE_CUE_PATTERNS.items() if rx.search(txt)}
        density = len(_DISEASE_SUFFIX_RE.findall(txt)) + len(_SYNONYM_PAREN_RE.findall(txt))
        doc_cues.append((idx, hits, min(density, 12)))

    # Greedy active coverage: prioritize rare/uncovered schema cues + dense multi-relation passages
    while len(selected) < budget:
        best_idx = -1
        best_score = -1.0
        for idx, hits, density in doc_cues:
            vid = str(train_pool[idx].get("_vault_id") or "")
            if vid in used_ids or not hits:
                continue
            novelty = sum(1.0 / (1.0 + cue_counts[p]) for p in hits)
            score = novelty * 3.0 + 0.15 * density + 0.05 * len(hits)
            if score > best_score:
                best_score = score
                best_idx = idx
        if best_idx < 0:
            break
        doc = train_pool[best_idx]
        used_ids.add(str(doc.get("_vault_id") or ""))
        selected.append(doc)
        for p in doc_cues[best_idx][1]:
            cue_counts[p] += 1

    return selected


class LocalOntologySPOExtractor:
    """Fast local low-resource ontology-guided SPO extractor for full 2,868-doc benchmarking."""

    def __init__(self, valid_predicates: Set[str], disease_vocab: Set[str]):
        self.valid_predicates = valid_predicates
        # Index disease terms by 2-char prefix for O(L) fast scan over 2,868 docs
        self.disease_by_prefix: Dict[str, List[str]] = defaultdict(list)
        for term in disease_vocab:
            t = term.strip()
            if 2 <= len(t) <= 14:
                self.disease_by_prefix[t[:2]].append(t)
        for k in self.disease_by_prefix:
            self.disease_by_prefix[k].sort(key=len, reverse=True)

        self.obj_by_prefix: Dict[str, List[Tuple[str, str, float]]] = defaultdict(list)
        self.pair_by_subj: Dict[str, List[Tuple[str, str, float]]] = defaultdict(list)
        self.subj_prior: Counter[str] = Counter()
        self.pred_obj_freq: Dict[str, Counter[str]] = defaultdict(Counter)

    def fit_labeled_docs(self, labeled_docs: Sequence[Dict[str, Any]], min_obj_len: int = 2) -> None:
        """Induce typed (predicate, object) lexicons and high-confidence (s, p, o) priors."""
        obj_pred_counts: Dict[str, Counter[str]] = defaultdict(Counter)
        pair_counts: Counter[Tuple[str, str, str]] = Counter()
        subj_doc_counts: Counter[str] = Counter()
        obj_doc_counts: Counter[str] = Counter()

        for doc in labeled_docs:
            txt = str(doc.get("text") or "")
            seen_s: Set[str] = set()
            seen_o: Set[str] = set()
            for s, p, o in _gold_spo_set(doc):
                if p not in self.valid_predicates:
                    continue
                if len(s) >= 2 and s in txt:
                    seen_s.add(s)
                    self.subj_prior[s] += 1
                    if len(s) <= 14:
                        self.disease_by_prefix[s[:2]].append(s)
                if len(o) >= min_obj_len and len(o) <= 18 and o in txt:
                    seen_o.add(o)
                    obj_pred_counts[o][p] += 1
                    self.pred_obj_freq[p][o] += 1
                    pair_counts[(s, p, o)] += 1
            for s in seen_s:
                subj_doc_counts[s] += 1
            for o in seen_o:
                obj_doc_counts[o] += 1

        # Deduplicate disease_by_prefix
        for k, vals in self.disease_by_prefix.items():
            self.disease_by_prefix[k] = sorted(set(vals), key=len, reverse=True)

        # Build fast prefix-indexed typed object lexicon
        self.obj_by_prefix.clear()
        for o, p_cnts in obj_pred_counts.items():
            tot = sum(p_cnts.values())
            for p, cnt in p_cnts.most_common(2):
                if p == "同义词":
                    continue
                conf = cnt / max(tot, 1)
                if conf >= 0.45 and (cnt >= 1):
                    self.obj_by_prefix[o[:2]].append((o, p, round(conf * (1.0 + math.log1p(cnt)), 3)))
        for k in self.obj_by_prefix:
            self.obj_by_prefix[k].sort(key=lambda x: (-len(x[0]), -x[2]))

        # Store direct verified (s, p, o) templates
        self.pair_by_subj.clear()
        for (s, p, o), cnt in pair_counts.items():
            self.pair_by_subj[s].append((p, o, float(cnt)))

    def _find_topic_subjects(self, text: str) -> List[str]:
        """Identify primary disease/topic subject(s) verbatim in text."""
        hits: Counter[str] = Counter()
        first_pos: Dict[str, int] = {}
        n = len(text)
        # 1. Fast prefix scan against learned subjects + ICD disease codebook
        for i in range(max(0, n - 1)):
            cands = self.disease_by_prefix.get(text[i : i + 2])
            if not cands:
                continue
            for term in cands:
                if text.startswith(term, i):
                    hits[term] += 1
                    first_pos.setdefault(term, i)
                    break

        # 2. Suffix regex fallback for biomedical disease terms
        for m in _DISEASE_SUFFIX_RE.finditer(text):
            t = m.group(0).strip()
            if 2 <= len(t) <= 12:
                hits[t] += 1
                first_pos.setdefault(t, m.start())

        # 3. Parenthetical acronym aliases (e.g., 慢性阻塞性肺疾病（COPD）)
        for m in _SYNONYM_PAREN_RE.finditer(text):
            g1, g2 = m.group(1).strip(), m.group(2).strip()
            if len(g1) >= 2:
                hits[g1] += 2
                first_pos.setdefault(g1, m.start(1))
            if re.fullmatch(r"[A-Za-z][A-Za-z0-9\-]{1,10}", g2):
                hits[g2] += 2
                first_pos.setdefault(g2, m.start(2))

        if not hits:
            return []

        def _score(t: str) -> float:
            pos_bonus = 2.5 if first_pos.get(t, 999) < 30 else (1.0 if first_pos.get(t, 999) < 80 else 0.2)
            prior_bonus = 2.0 * math.log1p(self.subj_prior.get(t, 0))
            return hits[t] * 1.4 + pos_bonus + prior_bonus + 0.1 * min(len(t), 8)

        ranked = sorted(hits.keys(), key=_score, reverse=True)
        # Prune strict substrings of higher-scoring longer subjects unless acronym
        chosen: List[str] = []
        for cand in ranked:
            if any(cand in prev and cand != prev for prev in chosen):
                continue
            chosen.append(cand)
            if len(chosen) >= 2:
                break
        return chosen

    def predict(
        self,
        text: str,
        enable_ontology_rules: bool = True,
        enable_learned_lexicon: bool = True,
    ) -> List[Tuple[str, str, str]]:
        """Extract schema-compliant verbatim SPO triples from a passage."""
        preds: Set[Tuple[str, str, str]] = set()

        # 1. Zero-label parenthetical synonym extraction (high-precision biomedical pattern)
        if enable_ontology_rules:
            for m in _SYNONYM_PAREN_RE.finditer(text):
                g1, g2 = m.group(1).strip(), m.group(2).strip()
                if g1 and g2 and g1 != g2:
                    preds.add((g1, "同义词", g2))

        subjects = self._find_topic_subjects(text)
        if not subjects:
            return sorted(preds)
        primary_subj = subjects[0]

        # 2. Direct learned (s, p, o) recall when both s and o occur verbatim in text
        if enable_learned_lexicon:
            for s in subjects:
                for p, o, _ in self.pair_by_subj.get(s, ()):
                    if o in text and s != o:
                        preds.add((s, p, o))

        # 3. Cue-gated typed object scanning across sentences
        if enable_learned_lexicon and self.obj_by_prefix:
            for sent in _SENT_SPLIT_RE.split(text):
                sent = sent.strip()
                if len(sent) < 4:
                    continue
                sent_cues = {p for p, rx in PREDICATE_CUE_PATTERNS.items() if rx.search(sent)}
                sent_subj = next((s for s in subjects if s in sent), primary_subj)
                n_s = len(sent)
                i = 0
                while i < n_s - 1:
                    cands = self.obj_by_prefix.get(sent[i : i + 2])
                    matched_len = 0
                    if cands:
                        for obj_t, pred_name, score in cands:
                            if sent.startswith(obj_t, i) and obj_t != sent_subj:
                                if (pred_name in sent_cues) or (score >= 1.85 and len(obj_t) >= 3):
                                    preds.add((sent_subj, pred_name, obj_t))
                                    matched_len = len(obj_t)
                                    break
                    i += max(matched_len, 1)

        # 4. Zero-label cue-window rule extraction for core biomedical relations
        if enable_ontology_rules:
            for sent in _SENT_SPLIT_RE.split(text):
                sent = sent.strip()
                if len(sent) < 6:
                    continue
                sent_subj = next((s for s in subjects if s in sent), primary_subj)
                # Extract short verbatim spans right after explicit cue markers
                for pred_name, cue_pat in (
                    ("临床表现", r"(?:临床表现(?:为|有|包括)?|主要症状(?:为|有)?|表现为)[：:是为]?\s*([^。；\n]{2,36})"),
                    ("并发症", r"(?:常见并发症(?:有|为|包括)?|可并发|易并发)[：:是为]?\s*([^。；\n]{2,30})"),
                    ("影像学检查", r"(?:影像学检查(?:可见|包括|显示)?|行)(CT|MRI|X线|超声|B超|彩超|胸部CT|头颅CT|核磁共振)"),
                ):
                    for m in re.finditer(cue_pat, sent):
                        frag = m.group(1).strip()
                        for piece in re.split(r"[、，,及和与]", frag)[:4]:
                            tok = piece.strip("等。；，：:（）() ")
                            if 2 <= len(tok) <= 10 and tok in text and tok != sent_subj:
                                preds.add((sent_subj, pred_name, tok))

        gated, _ = apply_schema_and_verbatim_gate(
            list(preds),
            source_text=text,
            valid_predicates=self.valid_predicates,
            apply_schema_gate=True,
            apply_verbatim_gate=True,
        )
        return gated


def _predict_naive_random_memorizer(
    train_subset: Sequence[Dict[str, Any]],
    val_docs: Sequence[Dict[str, Any]],
    valid_predicates: Set[str],
) -> List[List[Tuple[str, str, str]]]:
    """Arm 1 baseline: flat (s, p, o) memorization from random subset without ontology rules/cues."""
    pairs_by_subj: Dict[str, List[Tuple[str, str]]] = defaultdict(list)
    for doc in train_subset:
        for s, p, o in _gold_spo_set(doc):
            if len(s) >= 2 and len(o) >= 2 and p in valid_predicates:
                pairs_by_subj[s].append((p, o))
    # Index subjects by 2-char prefix for fast scan
    subj_by_pref: Dict[str, List[str]] = defaultdict(list)
    for s in pairs_by_subj:
        subj_by_pref[s[:2]].append(s)

    outputs: List[List[Tuple[str, str, str]]] = []
    for doc in val_docs:
        txt = str(doc.get("text") or "")
        found: Set[Tuple[str, str, str]] = set()
        for i in range(max(0, len(txt) - 1)):
            for s in subj_by_pref.get(txt[i : i + 2], ()):
                if txt.startswith(s, i):
                    for p, o in pairs_by_subj[s]:
                        if o in txt and s != o:
                            found.add((s, p, o))
        outputs.append(sorted(found))
    return outputs


def _char_bigrams(text: str) -> Set[str]:
    clean = norm_ws(text)
    return {clean[i : i + 2] for i in range(max(0, len(clean) - 1))}


def _retrieve_top_exemplars(
    query_text: str,
    bank_entries: Sequence[Tuple[Dict[str, Any], Set[str], Set[str]]],
    top_k: int = 3,
) -> List[Dict[str, Any]]:
    q_bg = _char_bigrams(query_text)
    q_cues = {p for p, rx in PREDICATE_CUE_PATTERNS.items() if rx.search(query_text)}
    scored: List[Tuple[float, Dict[str, Any]]] = []
    for doc, b_bg, b_cues in bank_entries:
        jac = len(q_bg & b_bg) / max(len(q_bg | b_bg), 1)
        cue_ov = len(q_cues & b_cues) / max(len(q_cues | b_cues), 1)
        scored.append((0.6 * cue_ov + 0.4 * jac, doc))
    scored.sort(key=lambda x: -x[0])
    return [d for _, d in scored[:top_k]]


def _run_llm_cmeie_layer(
    val_docs: Sequence[Dict[str, Any]],
    active_bank: Sequence[Dict[str, Any]],
    schemas: Sequence[Dict[str, str]],
    valid_predicates: Set[str],
    sample_size: int = 60,
    llm_provider: str = "deepseek",
    max_workers: int = 8,
) -> Dict[str, Any]:
    """Layer 2: Live Zero-Finetuning KGGen LLM SPO extraction + Verbatim Anti-Hallucination Gate."""
    t0 = time.perf_counter()
    # Deterministic stratified 60-doc slice of val.jsonl covering diverse primary predicates
    by_pred: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for d in val_docs:
        first_p = str(((d.get("spo_list") or [{}])[0]).get("predicate") or "other")
        by_pred[first_p].append(d)
    rng = random.Random(SEED)
    ordered_preds = sorted(by_pred.keys())
    rng.shuffle(ordered_preds)
    val_slice: List[Dict[str, Any]] = []
    cursors = {p: 0 for p in ordered_preds}
    for p in ordered_preds:
        rng.shuffle(by_pred[p])
    while len(val_slice) < min(sample_size, len(val_docs)):
        added = False
        for p in ordered_preds:
            if cursors[p] < len(by_pred[p]):
                val_slice.append(by_pred[p][cursors[p]])
                cursors[p] += 1
                added = True
                if len(val_slice) >= sample_size:
                    break
        if not added:
            break

    client = ThreadSafeDeepSeekClient(ROOT, provider=llm_provider)
    pred_list_str = "、".join(sorted(valid_predicates))

    bare_sys = (
        "你是医学知识图谱关系抽取助手。请从输入医学文本中抽取所有 (subject, predicate, object) 关系三元组，"
        '仅输出 JSON：{"spos": [{"subject": "...", "predicate": "...", "object": "..."}]}，不得包含其他解释。'
    )
    schema_sys = (
        "你是严格遵循 CBLUE CMeIE-V2 53 类本体 Schema 的医学知识图谱抽取引擎。\n"
        f"1. 合法关系谓语（predicate）必须严格属于以下词表：{pred_list_str}。\n"
        "2. 逐字防幻觉红线：subject 与 object 必须严格逐字截取自输入原文，严禁自行改写、概括或虚构原文没有的片段。\n"
        "3. 尽量保持实体颗粒度紧凑（如疾病名、具体症状、具体检查、具体药物），避免整句拷贝。\n"
        '仅输出 JSON：{"spos": [{"subject": "...", "predicate": "...", "object": "..."}]}。'
    )

    bank_indexed = [
        (
            d,
            _char_bigrams(str(d.get("text") or "")),
            {p for p, rx in PREDICATE_CUE_PATTERNS.items() if rx.search(str(d.get("text") or ""))},
        )
        for d in active_bank
    ]

    def _eval_llm_mode(mode: str) -> Dict[str, Any]:
        m_t0 = time.perf_counter()
        before_pt, before_ct, before_calls = client.prompt_tokens, client.completion_tokens, client.calls

        def _one(doc: Dict[str, Any]) -> Tuple[List[Tuple[str, str, str]], Dict[str, int]]:
            txt = str(doc.get("text") or "")
            if mode == "bare_0shot":
                parsed = client.chat_json(bare_sys, f"医学文本：\n{txt}", max_tokens=1800)
                raw_spos = parsed.get("spos") if isinstance(parsed, dict) else parsed
                return apply_schema_and_verbatim_gate(
                    raw_spos, txt, valid_predicates, apply_schema_gate=False, apply_verbatim_gate=False
                )
            elif mode == "schema_0shot_gated":
                parsed = client.chat_json(schema_sys, f"医学文本：\n{txt}", max_tokens=1800)
                raw_spos = parsed.get("spos") if isinstance(parsed, dict) else parsed
                return apply_schema_and_verbatim_gate(
                    raw_spos, txt, valid_predicates, apply_schema_gate=True, apply_verbatim_gate=True
                )
            else:
                exs = _retrieve_top_exemplars(txt, bank_indexed, top_k=3)
                ex_blocks = []
                for idx, ex in enumerate(exs, 1):
                    ex_spos = [
                        {"subject": s, "predicate": p, "object": o}
                        for s, p, o in sorted(_gold_spo_set(ex))[:12]
                    ]
                    ex_blocks.append(
                        f"参考样例{idx} 原文：{ex['text'][:280]}\n"
                        f"参考样例{idx} 输出：{json.dumps({'spos': ex_spos}, ensure_ascii=False)}"
                    )
                user_prompt = "\n".join(ex_blocks) + f"\n\n请按相同Schema与原文截取粒度抽取以下医学文本：\n{txt}"
                parsed = client.chat_json(schema_sys, user_prompt, max_tokens=1800)
                raw_spos = parsed.get("spos") if isinstance(parsed, dict) else parsed
                return apply_schema_and_verbatim_gate(
                    raw_spos, txt, valid_predicates, apply_schema_gate=True, apply_verbatim_gate=True
                )

        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            res = list(pool.map(_one, val_slice))

        pred_lists = [r[0] for r in res]
        gate_agg: Counter[str] = Counter()
        for _, g in res:
            for k, v in g.items():
                gate_agg[k] += int(v)
        metrics = evaluate_spo_predictions(val_slice, pred_lists, valid_predicates)
        pt_d = client.prompt_tokens - before_pt
        ct_d = client.completion_tokens - before_ct
        cost_d = (pt_d * client.price_in + ct_d * client.price_out) / 1_000_000.0
        metrics["elapsed_s"] = round(time.perf_counter() - m_t0, 2)
        metrics["llm_calls"] = client.calls - before_calls
        metrics["estimated_cost_cny"] = round(cost_d, 4)
        metrics["gate_stats"] = dict(gate_agg)
        return metrics

    m_bare = _eval_llm_mode("bare_0shot")
    m_schema = _eval_llm_mode("schema_0shot_gated")
    m_active = _eval_llm_mode("active_low_resource_gated")

    return {
        "val_slice_size": len(val_slice),
        "active_bank_size": len(active_bank),
        "elapsed_s": round(time.perf_counter() - t0, 2),
        "usage": client.usage_summary(),
        "bare_0shot": m_bare,
        "schema_0shot_gated": m_schema,
        "active_low_resource_gated": m_active,
    }


def run_cmeie_v2_experiment(
    run_live_llm: bool = True,
    llm_provider: str = "deepseek",
    max_workers: int = 8,
) -> Dict[str, Any]:
    """Run Layer 1 (full 2,868 val) + Layer 2 (live 60-doc KGGen LLM) CMeIE-V2 experiments."""
    t0 = time.perf_counter()
    ds_dir = SPLITS_DIR / "cmeie_v2"
    b1 = _load_jsonl(ds_dir / "train_batch_1.jsonl")
    b2 = _load_jsonl(ds_dir / "train_batch_2.jsonl")
    b3 = _load_jsonl(ds_dir / "train_batch_3.jsonl")
    val_docs = _load_jsonl(ds_dir / "val.jsonl")
    total_train_pool = len(b1) + len(b2) + len(b3)

    schemas = load_cmeie_53_schemas()
    valid_predicates = {s["predicate"] for s in schemas}

    # Zero-label disease vocabulary from ICD codebook + repo terminology seed
    codebook_terms: Set[str] = set()
    icd_xlsx = SPLITS_DIR / "chip_cdn" / "meta" / "reference_4.xlsx"
    if icd_xlsx.exists():
        codebook_terms.add("霍乱")
        for r in read_xlsx_rows(icd_xlsx):
            vals = list(r.values())
            if len(vals) >= 2:
                term = str(vals[1] or "").strip()
                if 2 <= len(term) <= 14:
                    codebook_terms.add(term)
    seed_csv = ROOT / "ontology" / "schema" / "terminology_seed_v2.csv"
    if seed_csv.exists():
        for ln in seed_csv.read_text(encoding="utf-8-sig").splitlines()[1:]:
            parts = [p.strip() for p in ln.split(",") if p.strip()]
            for tok in parts[:2]:
                if 2 <= len(tok) <= 14:
                    codebook_terms.add(tok)

    # Layer 1: Full-Scale 2,868 val benchmark (<= 300 / 11,471 = 2.62% active labels)
    # Arm 0: Bare cue baseline (0 labels, no codebook/synonym rules)
    ext_arm0 = LocalOntologySPOExtractor(valid_predicates, disease_vocab=set())
    arm0_preds = [ext_arm0.predict(d["text"], enable_ontology_rules=False, enable_learned_lexicon=False) for d in val_docs]
    # Add minimal naive cue extraction for Arm 0 so it's a real non-trivial baseline
    naive_preds: List[List[Tuple[str, str, str]]] = []
    for d in val_docs:
        txt = str(d.get("text") or "")
        dis = _DISEASE_SUFFIX_RE.findall(txt)
        p_set: Set[Tuple[str, str, str]] = set()
        if dis:
            s0 = dis[0]
            for m in re.finditer(r"表现为[：:]?\s*([^。；，,\n]{2,10})", txt):
                o = m.group(1).strip()
                if o in txt and o != s0:
                    p_set.add((s0, "临床表现", o))
        naive_preds.append(sorted(p_set))
    arm0_m = evaluate_spo_predictions(val_docs, naive_preds, valid_predicates)

    # Arm 1: Naive random 300 docs (2.62%) flat memorization
    rng = random.Random(SEED)
    all_train = list(b1 + b2 + b3)
    rng.shuffle(all_train)
    rand_300 = all_train[:300]
    arm1_preds = _predict_naive_random_memorizer(rand_300, val_docs, valid_predicates)
    arm1_m = evaluate_spo_predictions(val_docs, arm1_preds, valid_predicates)

    # Arm 2 Progressive Ours: Batch 1 (0 labels) -> Batch 2 (150 active = 1.31%) -> Batch 3 (300 active = 2.62%)
    ext_b1 = LocalOntologySPOExtractor(valid_predicates, disease_vocab=codebook_terms)
    b1_preds = [ext_b1.predict(d["text"], enable_ontology_rules=True, enable_learned_lexicon=False) for d in val_docs]
    b1_m = evaluate_spo_predictions(val_docs, b1_preds, valid_predicates)

    active_150 = _select_active_schema_coverage_docs(b1 + b2, budget=150)
    ext_b2 = LocalOntologySPOExtractor(valid_predicates, disease_vocab=codebook_terms)
    ext_b2.fit_labeled_docs(active_150)
    b2_preds = [ext_b2.predict(d["text"], enable_ontology_rules=True, enable_learned_lexicon=True) for d in val_docs]
    b2_m = evaluate_spo_predictions(val_docs, b2_preds, valid_predicates)

    active_300 = _select_active_schema_coverage_docs(b1 + b2 + b3, budget=300)
    ext_b3 = LocalOntologySPOExtractor(valid_predicates, disease_vocab=codebook_terms)
    ext_b3.fit_labeled_docs(active_300)
    b3_preds = [ext_b3.predict(d["text"], enable_ontology_rules=True, enable_learned_lexicon=True) for d in val_docs]
    b3_m = evaluate_spo_predictions(val_docs, b3_preds, valid_predicates)

    # Arm 3: Oracle 100% Reference Ceiling (undeployed)
    ext_orc = LocalOntologySPOExtractor(valid_predicates, disease_vocab=codebook_terms)
    ext_orc.fit_labeled_docs(b1 + b2 + b3)
    orc_preds = [ext_orc.predict(d["text"], enable_ontology_rules=True, enable_learned_lexicon=True) for d in val_docs]
    orc_m = evaluate_spo_predictions(val_docs, orc_preds, valid_predicates)

    # Persist low-resource SPO state (strictly <= 300 gold docs, zero val data)
    STATE_OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    state_payload = {
        "schema_version": "1.0.0",
        "task_key": "cmeie_v2",
        "schema_count": len(schemas),
        "distinct_predicates": len(valid_predicates),
        "total_train_pool": total_train_pool,
        "gold_labels_used": len(active_300),
        "label_ratio_pct": round(100.0 * len(active_300) / max(total_train_pool, 1), 2),
        "active_gold_vault_ids": [d["_vault_id"] for d in active_300],
        "induced_predicate_vocab_sizes": {
            p: len(cnts) for p, cnts in sorted(ext_b3.pred_obj_freq.items())
        },
    }
    STATE_OUT_PATH.write_text(json.dumps(state_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # Layer 2: Live Zero-Finetuning KGGen LLM + Verbatim Gate (150 active docs = 1.31% retrieval bank)
    live_llm_rep: Dict[str, Any] = {"skipped": True, "reason": "run_live_llm=False"}
    if run_live_llm:
        live_llm_rep = _run_llm_cmeie_layer(
            val_docs=val_docs,
            active_bank=active_150,
            schemas=schemas,
            valid_predicates=valid_predicates,
            sample_size=60,
            llm_provider=llm_provider,
            max_workers=max_workers,
        )

    eff_strict = round(100.0 * b3_m["strict_spo_f1"] / max(orc_m["strict_spo_f1"], 1e-6), 1)
    eff_relaxed = round(100.0 * b3_m["relaxed_span_f1"] / max(orc_m["relaxed_span_f1"], 1e-6), 1)
    return {
        "task_key": "cmeie_v2",
        "schema_count": len(schemas),
        "distinct_predicates": len(valid_predicates),
        "total_train_pool": total_train_pool,
        "val_size": len(val_docs),
        "max_label_budget": len(active_300),
        "max_label_ratio_pct": round(100.0 * len(active_300) / max(total_train_pool, 1), 2),
        "elapsed_s": round(time.perf_counter() - t0, 2),
        "layer1_full_val_local": {
            "arm0_baseline": arm0_m,
            "arm1_naive_random_fewshot": {
                "gold_labels": len(rand_300),
                "label_ratio_pct": round(100.0 * len(rand_300) / max(total_train_pool, 1), 2),
                "val_metrics": arm1_m,
            },
            "arm2_progressive_ours": [
                {"stage": "batch_0", "gold_labels": 0, "label_ratio_pct": 0.0, "val_metrics": arm0_m},
                {"stage": "batch_1", "gold_labels": 0, "label_ratio_pct": 0.0, "val_metrics": b1_m},
                {
                    "stage": "batch_2",
                    "gold_labels": len(active_150),
                    "label_ratio_pct": round(100.0 * len(active_150) / max(total_train_pool, 1), 2),
                    "val_metrics": b2_m,
                },
                {
                    "stage": "batch_3",
                    "gold_labels": len(active_300),
                    "label_ratio_pct": round(100.0 * len(active_300) / max(total_train_pool, 1), 2),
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
                "strict_spo_f1_retention_pct": eff_strict,
                "relaxed_span_f1_retention_pct": eff_relaxed,
            },
        },
        "layer2_live_kggen_llm_gated": live_llm_rep,
        "state_path": STATE_OUT_PATH.relative_to(ROOT).as_posix(),
    }


if __name__ == "__main__":
    rep = run_cmeie_v2_experiment(run_live_llm=False)
    l1 = rep["layer1_full_val_local"]
    print(json.dumps({
        "arm0_f1": l1["arm0_baseline"]["strict_spo_f1"],
        "arm1_rand_f1": l1["arm1_naive_random_fewshot"]["val_metrics"]["strict_spo_f1"],
        "arm2_b1_f1": l1["arm2_progressive_ours"][1]["val_metrics"]["strict_spo_f1"],
        "arm2_b2_f1": l1["arm2_progressive_ours"][2]["val_metrics"]["strict_spo_f1"],
        "arm2_b3_f1": l1["arm2_progressive_ours"][3]["val_metrics"]["strict_spo_f1"],
        "oracle_f1": l1["arm3_oracle_100pct_reference_only"]["val_metrics"]["strict_spo_f1"],
        "retention": l1["label_efficiency_vs_oracle_pct"],
        "elapsed_s": rep["elapsed_s"],
    }, ensure_ascii=False, indent=2))
