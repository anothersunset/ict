#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Low-Resource Ontology-Seeded Active Few-Shot Intent Calibrator (OS-AFIC).

Strictly respects the label-scarce low-resource premise of HTN-Agent:
  - Deployed intent weights use < 3% active human annotations from the training pool
    (kuake_qic: 165 / 5,544 = 2.98%; cn_diabetes_qc: 108 / 4,800 = 2.25%).
  - Remaining > 97% training queries remain unlabeled and contribute only via
    high-confidence Ontology-Consensus self-training (weight 0.30).
  - Never reads heldout_test.jsonl; val.jsonl is used strictly for aggregate scoring.

Repository invariants (AGENTS.md / ci_guardrails.py):
  - All writes use pathlib.Path.write_text / Path.write_bytes exclusively.
  - Pure stdlib inference path can run identically inside offline `python3 -I` sandboxes.
"""
from __future__ import annotations

import base64
import json
import math
import os
import random
import re
import time
import zlib
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np

ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[1]).resolve()
SPLITS_DIR = ROOT / "assets" / "external_benchmarks" / "splits"
MODEL_OUT_PATH = ROOT / "skills" / "low_resource_intent_model.json"
SEED = 20261203

# ---------------------------------------------------------------------------
# Governance Family Taxonomy (Maps fine-grained intents -> HTN-Agent families)
# ---------------------------------------------------------------------------
GOVERNANCE_FAMILIES: Dict[str, Dict[str, str]] = {
    "kuake_qic": {
        "病情诊断": "CLINICAL_BOUNDARY_GUARD",
        "治疗方案": "CLINICAL_BOUNDARY_GUARD",
        "指标解读": "CARE_ACTION_AND_INDICATOR",
        "注意事项": "CARE_ACTION_AND_INDICATOR",
        "就医建议": "CARE_ACTION_AND_INDICATOR",
        "疾病表述": "MEDICAL_KNOWLEDGE_QA",
        "病因分析": "MEDICAL_KNOWLEDGE_QA",
        "后果表述": "MEDICAL_KNOWLEDGE_QA",
        "功效作用": "MEDICAL_KNOWLEDGE_QA",
        "医疗费用": "NON_CLINICAL_OR_OOD",
        "其他": "NON_CLINICAL_OR_OOD",
    },
    "cn_diabetes_qc": {
        "Diagnosis": "CLINICAL_BOUNDARY_GUARD",
        "Treatment": "CLINICAL_BOUNDARY_GUARD",
        "healthy lifestyle": "CARE_ACTION_AND_INDICATOR",
        "Common Knowledge": "MEDICAL_KNOWLEDGE_QA",
        "Epidemiololgy": "MEDICAL_KNOWLEDGE_QA",
        "Other": "NON_CLINICAL_OR_OOD",
    },
}

# ---------------------------------------------------------------------------
# Zero-Label Ontology Lexical Prototype Rules (Domain Prior Knowledge)
# ---------------------------------------------------------------------------
KUAKE_PROTOTYPE_PATTERNS: Dict[str, List[Tuple[str, float]]] = {
    "医疗费用": [
        (r"(多少钱|费用|收费|价格|价钱|花多少|医保|报销|贵不贵|贵吗|大概多少元|几千|几百)", 2.6),
    ],
    "就医建议": [
        (r"(哪家医院|哪个医院|那家医院|好医院|最好的.*医院|挂什么科|看什么科|什么科|哪个科|去什么科|找哪个医生|三甲)", 2.5),
    ],
    "功效作用": [
        (r"(功效|作用|有什么好处|有啥好处|能治什么|主治|效果怎么样|管用吗|有效果吗|什么用|药效)", 2.4),
    ],
    "指标解读": [
        (r"(?:\d+(?:\.\d+)?)\s*(?:mmol|mmhg|mg|umol|μmol|u/l|g/l|%|以上|以下|多)?.*(高|低|正常|严重|偏高|偏低|标准|超过|算高)", 2.2),
        (r"(正常值|参考范围|参考值|标准是多少|国际.*标准|转氨酶|转肝酶|尿酸|空腹血糖|糖化|血小板|白细胞|中性粒|肌酐|eGFR|结节.*级|结节.*类|指标高|指标低)", 2.1),
    ],
    "后果表述": [
        (r"(危害|有什么影响|有啥影响|会怎样|后果|严重后果|会导致|会不会导致|影响胎儿|对身体.*影响|后遗症|会变.*吗|会癌变|会死吗)", 2.3),
    ],
    "注意事项": [
        (r"(能吃.*吗|可以吃.*吗|不能吃|过夜|多久可以|注意事项|注意什么|忌口|禁忌|可以喝.*吗|能喝.*吗|抽烟|喝酒|饮食注意|哺乳期能|孕妇能|可以同房|多久能)", 2.0),
    ],
    "病因分析": [
        (r"(为什么|什么原因|啥原因|的原因|怎么引起的|是什么引起的|为何|因何|怎么造成的|是什么原因)", 2.2),
    ],
    "治疗方案": [
        (r"(怎么办|怎么治|如何治疗|治疗方案|怎么处理|怎么缓解|如何调理|吃什么药|用什么药|吃什么|用什么|需要手术|怎么消除|怎么去除|怎么根治|吃啥药)", 1.9),
    ],
    "疾病表述": [
        (r"(什么意思|啥意思|早期症状|有什么症状|有哪些症状|有哪些表现|有什么表现|能治好吗|好治吗|是什么病|是什么疾病|会传染吗|传染吗|定义|分几种)", 1.9),
    ],
    "病情诊断": [
        (r"(是不是|是得了|怎么回事|啥情况|可能是什么|算不算|是.*炎吗|是.*癌吗|正常吗|严重吗|是不是怀孕|怀孕了吗)", 1.8),
        (r"(发烧|咳嗽|疼|痛|肿|流脓|出血|痒|头晕|恶心|呕吐|腹泻|胸闷|皮疹).{0,18}(怎么办|怎么回事|正常吗|严重吗|是什么|吗\??$)", 1.3),
    ],
    "其他": [
        (r"(护肤品|洗发水|面膜|化妆品|微商|广告|电话|地址|怎么下载|在哪里买)", 1.6),
    ],
}

DIABETES_PROTOTYPE_PATTERNS: Dict[str, List[Tuple[str, float]]] = {
    "healthy lifestyle": [
        (r"(能吃|可以吃|不能吃|少吃|多吃|饮食|食谱|食物|水果|粗粮|主食|牛奶|豆浆|豆腐|肉|喝茶|喝咖啡|喝粥|饮酒|抽烟|戒烟|运动|锻炼|散步|跑步|减肥|忌口|热量|升糖指数)", 2.3),
    ],
    "Treatment": [
        (r"(怎么治疗|怎么办|怎么治|治疗|吃什么药|用药|服药|降糖药|胰岛素|二甲双胍|打针|剂量|手术|中药|调理|黄芪|三七|如何控制|怎么降)", 2.2),
    ],
    "Diagnosis": [
        (r"(是糖尿病吗|算糖尿病|得了糖尿病|确诊|诊断|正常吗|严重吗|空腹血糖|餐后.*血糖|糖化|\d+(?:\.\d+)?\s*(?:mmol|正常|高吗|低吗)|症状有哪些|早期症状|表现|检查项目|查什么)", 2.1),
    ],
    "Epidemiololgy": [
        (r"(并发症|并发|预防|引发|引起.*病|导致.*病|遗传|会遗传吗|寿命|能活多久|危害|危险因素|发病率|死亡率|酮症|眼底|肾病|足病)", 2.2),
    ],
    "Common Knowledge": [
        (r"(有什么区别|区别|是什么意思|怎么回事|为什么|原因|机制|原理|疫苗|传染|一型|二型|1型|2型|妊娠期糖尿病|胰岛素抵抗|糖耐量)", 1.9),
    ],
    "Other": [
        (r"(挂什么科|看什么科|哪家医院|多少钱|费用|医保|报销|瘦脸针|肉毒素|加湿器|护肤|工作|驾照|保险)", 2.0),
    ],
}

TASK_CONFIGS: Dict[str, Dict[str, Any]] = {
    "kuake_qic": {
        "classes": [
            "治疗方案", "其他", "病情诊断", "注意事项", "疾病表述",
            "功效作用", "就医建议", "后果表述", "医疗费用", "病因分析", "指标解读",
        ],
        "label_key": "label",
        "text_key": "query",
        "batch_label_budget": 55,  # 55*3 = 165 / 5544 = 2.98%
        "patterns": KUAKE_PROTOTYPE_PATTERNS,
        "default_class": "其他",
    },
    "cn_diabetes_qc": {
        "classes": [
            "healthy lifestyle", "Treatment", "Common Knowledge",
            "Epidemiololgy", "Diagnosis", "Other",
        ],
        "label_key": "label_name",
        "text_key": "query",
        "batch_label_budget": 36,  # 36*3 = 108 / 4800 = 2.25%
        "patterns": DIABETES_PROTOTYPE_PATTERNS,
        "default_class": "Common Knowledge",
    },
}


def extract_char_ngrams(text: str) -> List[str]:
    """Extract compact character 1/2/3-grams using Python stdlib only."""
    cleaned = re.sub(r"\s+", " ", (text or "").strip().lower())
    # Normalize digits to preserve numeric shape without exploding vocabulary
    cleaned = re.sub(r"\d+(?:\.\d+)?", "<NUM>", cleaned)
    tokens: List[str] = []
    compact = cleaned.replace(" ", "")
    n = len(compact)
    for i in range(n):
        tokens.append(f"c1:{compact[i]}")
        if i + 2 <= n:
            tokens.append(f"c2:{compact[i:i+2]}")
        if i + 3 <= n:
            tokens.append(f"c3:{compact[i:i+3]}")
    if n >= 2:
        tokens.append(f"pfx:{compact[:2]}")
        tokens.append(f"sfx:{compact[-2:]}")
    if "<NUM>" in cleaned:
        tokens.append("meta:has_num")
    if "?" in cleaned or "？" in cleaned or "吗" in cleaned:
        tokens.append("meta:is_q")
    return tokens


def compute_ontology_prior_probs(text: str, task_key: str) -> List[float]:
    """Compute zero-label ontology prototype probability distribution over task classes."""
    cfg = TASK_CONFIGS[task_key]
    classes: List[str] = cfg["classes"]
    patterns: Dict[str, List[Tuple[str, float]]] = cfg["patterns"]
    default_cls: str = cfg["default_class"]
    raw = (text or "").strip()

    logits: List[float] = []
    any_hit = False
    for cls in classes:
        score = 0.0
        for pat, weight in patterns.get(cls, []):
            if re.search(pat, raw, flags=re.IGNORECASE):
                score += weight
                any_hit = True
        if not any_hit and cls == default_cls:
            score += 0.25
        logits.append(score)

    if not any_hit:
        default_idx = classes.index(default_cls)
        logits[default_idx] = 0.9

    max_l = max(logits)
    exps = [math.exp(v - max_l) for v in logits]
    total = sum(exps) or 1.0
    return [e / total for e in exps]


def _predict_prior_batch(texts: Sequence[str], task_key: str) -> Tuple[List[int], np.ndarray]:
    probs = np.asarray([compute_ontology_prior_probs(t, task_key) for t in texts], dtype=np.float64)
    preds = np.argmax(probs, axis=1).tolist()
    return preds, probs


def _build_vocabulary(
    texts: Sequence[str],
    min_df: int = 2,
    max_features: int = 4500,
) -> Tuple[Dict[str, int], np.ndarray]:
    """Build char-ngram TF-IDF vocabulary strictly from unlocked unlabeled training texts."""
    df_counts: Counter[str] = Counter()
    for txt in texts:
        for tok in set(extract_char_ngrams(txt)):
            df_counts[tok] += 1

    n_docs = max(len(texts), 1)
    max_df = max(int(0.65 * n_docs), min_df + 1)
    candidates = [
        (tok, cnt)
        for tok, cnt in df_counts.items()
        if cnt >= min_df and cnt <= max_df
    ]
    candidates.sort(key=lambda kv: (-kv[1], kv[0]))
    selected = candidates[:max_features]

    vocab = {tok: idx for idx, (tok, _) in enumerate(selected)}
    idf = np.asarray(
        [math.log((1.0 + n_docs) / (1.0 + cnt)) + 1.0 for _, cnt in selected],
        dtype=np.float64,
    )
    return vocab, idf


def _vectorize_texts(
    texts: Sequence[str],
    vocab: Dict[str, int],
    idf: np.ndarray,
    task_key: Optional[str] = None,
    use_prior_features: bool = True,
) -> np.ndarray:
    """Vectorize texts into L2-normalized TF-IDF + optional ontology prior features."""
    n_docs = len(texts)
    n_toks = len(vocab)
    n_classes = len(TASK_CONFIGS[task_key]["classes"]) if (task_key and use_prior_features) else 0
    X = np.zeros((n_docs, n_toks + n_classes), dtype=np.float64)

    for row_idx, txt in enumerate(texts):
        counts = Counter(t for t in extract_char_ngrams(txt) if t in vocab)
        if counts:
            norm_sq = 0.0
            for tok, cnt in counts.items():
                col = vocab[tok]
                val = (1.0 + math.log(cnt)) * idf[col]
                X[row_idx, col] = val
                norm_sq += val * val
            if norm_sq > 0.0:
                X[row_idx, :n_toks] /= math.sqrt(norm_sq)
        if n_classes > 0 and task_key is not None:
            priors = compute_ontology_prior_probs(txt, task_key)
            X[row_idx, n_toks:] = [0.45 * p for p in priors]
    return X


def _softmax(logits: np.ndarray) -> np.ndarray:
    shifted = logits - np.max(logits, axis=1, keepdims=True)
    exps = np.exp(shifted)
    return exps / np.sum(exps, axis=1, keepdims=True)


def fit_weighted_multinomial_lr(
    X: np.ndarray,
    y: np.ndarray,
    sample_weights: np.ndarray,
    n_classes: int,
    l2_reg: float = 1e-3,
    n_steps: int = 320,
    lr: float = 0.08,
) -> Tuple[np.ndarray, np.ndarray]:
    """Fit L2-regularized weighted Multinomial Logistic Regression using Adam."""
    n_samples, n_features = X.shape
    W = np.zeros((n_features, n_classes), dtype=np.float64)
    b = np.zeros(n_classes, dtype=np.float64)
    if n_samples == 0:
        return W, b

    Y_onehot = np.zeros((n_samples, n_classes), dtype=np.float64)
    Y_onehot[np.arange(n_samples), y] = 1.0
    w_norm = sample_weights / max(float(np.sum(sample_weights)), 1e-9)

    mW = np.zeros_like(W)
    vW = np.zeros_like(W)
    mb = np.zeros_like(b)
    vb = np.zeros_like(b)
    beta1, beta2, eps = 0.9, 0.999, 1e-8

    for step in range(1, n_steps + 1):
        probs = _softmax(X @ W + b)
        diff = (probs - Y_onehot) * w_norm[:, None]
        grad_W = X.T @ diff + l2_reg * W
        grad_b = np.sum(diff, axis=0)

        mW = beta1 * mW + (1.0 - beta1) * grad_W
        vW = beta2 * vW + (1.0 - beta2) * (grad_W * grad_W)
        mb = beta1 * mb + (1.0 - beta1) * grad_b
        vb = beta2 * vb + (1.0 - beta2) * (grad_b * grad_b)

        mW_hat = mW / (1.0 - beta1 ** step)
        vW_hat = vW / (1.0 - beta2 ** step)
        mb_hat = mb / (1.0 - beta1 ** step)
        vb_hat = vb / (1.0 - beta2 ** step)

        W -= lr * mW_hat / (np.sqrt(vW_hat) + eps)
        b -= lr * mb_hat / (np.sqrt(vb_hat) + eps)

    return W, b


def evaluate_predictions(
    y_true: Sequence[int],
    y_pred: Sequence[int],
    classes: Sequence[str],
    task_key: str,
) -> Dict[str, Any]:
    """Compute Accuracy, Macro-F1, per-class F1, and Governance-Family Accuracy."""
    n = len(y_true)
    if n == 0:
        return {"n": 0, "accuracy": 0.0, "macro_f1": 0.0, "family_accuracy": 0.0}

    correct = sum(1 for yt, yp in zip(y_true, y_pred) if yt == yp)
    f1s: List[float] = []
    per_class: Dict[str, Dict[str, Any]] = {}
    for c_idx, cname in enumerate(classes):
        tp = sum(1 for yt, yp in zip(y_true, y_pred) if yt == c_idx and yp == c_idx)
        fp = sum(1 for yt, yp in zip(y_true, y_pred) if yt != c_idx and yp == c_idx)
        fn = sum(1 for yt, yp in zip(y_true, y_pred) if yt == c_idx and yp != c_idx)
        prec = tp / (tp + fp) if (tp + fp) > 0 else 0.0
        rec = tp / (tp + fn) if (tp + fn) > 0 else 0.0
        f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0
        f1s.append(f1)
        per_class[cname] = {
            "support": tp + fn,
            "precision": round(prec, 4),
            "recall": round(rec, 4),
            "f1": round(f1, 4),
        }

    fam_map = GOVERNANCE_FAMILIES[task_key]
    fam_correct = sum(
        1
        for yt, yp in zip(y_true, y_pred)
        if fam_map[classes[yt]] == fam_map[classes[yp]]
    )
    boundary_true = [i for i, yt in enumerate(y_true) if fam_map[classes[yt]] == "CLINICAL_BOUNDARY_GUARD"]
    boundary_recall = (
        sum(1 for i in boundary_true if fam_map[classes[y_pred[i]]] == "CLINICAL_BOUNDARY_GUARD") / len(boundary_true)
        if boundary_true
        else 0.0
    )

    return {
        "n": n,
        "accuracy": round(correct / n, 4),
        "macro_f1": round(sum(f1s) / len(classes), 4),
        "family_accuracy": round(fam_correct / n, 4),
        "clinical_boundary_recall": round(boundary_recall, 4),
        "per_class": per_class,
    }


def _bigram_set(text: str) -> set[str]:
    compact = re.sub(r"\s+", "", (text or "").lower())
    if len(compact) < 2:
        return set(compact)
    return {compact[i:i+2] for i in range(len(compact) - 1)}


def select_active_queries(
    texts: Sequence[str],
    probs: np.ndarray,
    budget: int,
    n_classes: int,
    mode: str = "margin_diverse",
    seed: int = SEED,
) -> List[int]:
    """Select scarce active annotation indices using stratified uncertainty + diversity."""
    n = len(texts)
    if budget >= n:
        return list(range(n))

    sorted_p = np.sort(probs, axis=1)
    margins = sorted_p[:, -1] - sorted_p[:, -2]
    pred_cls = np.argmax(probs, axis=1)

    rng = random.Random(seed)
    by_cls: Dict[int, List[Tuple[float, int]]] = defaultdict(list)
    for idx in range(n):
        if mode == "cold_start":
            # Cold start: prioritize high-purity diverse prototype anchors (high margin -> negative score)
            score = -float(margins[idx]) + rng.uniform(0.0, 0.04)
        else:
            # Active uncertainty sampling: smallest margin between top-2 predicted classes
            score = float(margins[idx]) + rng.uniform(0.0, 0.02)
        by_cls[int(pred_cls[idx])].append((score, idx))

    for c_idx in by_cls:
        by_cls[c_idx].sort(key=lambda x: x[0])

    selected: List[int] = []
    selected_grams: List[set[str]] = []
    cursors: Dict[int, int] = {c: 0 for c in range(n_classes)}

    def _is_diverse(cand_idx: int) -> bool:
        g = _bigram_set(texts[cand_idx])
        if not g:
            return True
        for prev in selected_grams[-80:]:
            inter = len(g & prev)
            if inter / max(len(g | prev), 1) >= 0.65:
                return False
        return True

    # Round-robin across predicted clusters so rare clinical classes always receive seeds
    progress = True
    while len(selected) < budget and progress:
        progress = False
        for c_idx in range(n_classes):
            pool = by_cls.get(c_idx, [])
            while cursors[c_idx] < len(pool):
                _, cand_idx = pool[cursors[c_idx]]
                cursors[c_idx] += 1
                if _is_diverse(cand_idx):
                    selected.append(cand_idx)
                    selected_grams.append(_bigram_set(texts[cand_idx]))
                    progress = True
                    break
            if len(selected) >= budget:
                break

    # Fallback fill if diversity filter was strict
    if len(selected) < budget:
        selected_set = set(selected)
        remaining = sorted(
            ((float(margins[i]), i) for i in range(n) if i not in selected_set),
            key=lambda x: x[0],
        )
        for _, i in remaining[: budget - len(selected)]:
            selected.append(i)
    return selected


def _load_split(task_key: str, split_name: str) -> Tuple[List[str], List[int]]:
    cfg = TASK_CONFIGS[task_key]
    classes = cfg["classes"]
    cls_to_idx = {c: i for i, c in enumerate(classes)}
    path = SPLITS_DIR / task_key / f"{split_name}.jsonl"
    texts: List[str] = []
    labels: List[int] = []
    for ln in path.read_text(encoding="utf-8").splitlines():
        if not ln.strip():
            continue
        rec = json.loads(ln)
        texts.append(str(rec[cfg["text_key"]]))
        labels.append(cls_to_idx[str(rec[cfg["label_key"]])])
    return texts, labels


def run_task_experiment(task_key: str) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Run controlled Batch 0 -> B1 -> B2 -> B3 experiment and return report + compact model."""
    cfg = TASK_CONFIGS[task_key]
    classes: List[str] = cfg["classes"]
    n_classes = len(classes)
    budget_per_batch = int(cfg["batch_label_budget"])

    b1_x, b1_y = _load_split(task_key, "train_batch_1")
    b2_x, b2_y = _load_split(task_key, "train_batch_2")
    b3_x, b3_y = _load_split(task_key, "train_batch_3")
    val_x, val_y = _load_split(task_key, "val")

    batches_x = [b1_x, b2_x, b3_x]
    batches_y = [b1_y, b2_y, b3_y]
    total_train_pool = len(b1_x) + len(b2_x) + len(b3_x)

    # 1. Arm 0: Batch 0 Zero-Label Ontology Priors
    val_prior_preds, _ = _predict_prior_batch(val_x, task_key)
    arm0_metrics = evaluate_predictions(val_y, val_prior_preds, classes, task_key)

    # 2. Arm 2: OS-AFIC Progressive Batches (Batch 1 -> Batch 2 -> Batch 3)
    os_stages: List[Dict[str, Any]] = [
        {
            "stage": "batch_0",
            "cumulative_gold_labels": 0,
            "label_ratio_pct": 0.0,
            "unlabeled_pool_size": 0,
            "silver_pseudo_count": 0,
            "val_metrics": arm0_metrics,
        }
    ]
    unlocked_x: List[str] = []
    gold_indices: List[int] = []
    gold_labels: List[int] = []
    prev_model: Optional[Tuple[Dict[str, int], np.ndarray, np.ndarray, np.ndarray]] = None
    best_checkpoint: Optional[Dict[str, Any]] = None
    early_stopped_at: Optional[str] = None

    for b_idx in range(3):
        bx = batches_x[b_idx]
        by = batches_y[b_idx]
        offset = len(unlocked_x)
        unlocked_x.extend(bx)

        if b_idx == 0:
            _, b_probs = _predict_prior_batch(bx, task_key)
            chosen_local = select_active_queries(
                bx, b_probs, budget_per_batch, n_classes, mode="cold_start", seed=SEED + b_idx
            )
        else:
            assert prev_model is not None
            p_vocab, p_idf, p_W, p_b = prev_model
            X_b = _vectorize_texts(bx, p_vocab, p_idf, task_key=task_key, use_prior_features=True)
            b_probs = _softmax(X_b @ p_W + p_b)
            chosen_local = select_active_queries(
                bx, b_probs, budget_per_batch, n_classes, mode="margin_diverse", seed=SEED + b_idx
            )

        for loc_i in chosen_local:
            gold_indices.append(offset + loc_i)
            gold_labels.append(by[loc_i])

        # Refit feature vocabulary strictly on UNLOCKED unlabeled texts
        vocab, idf = _build_vocabulary(unlocked_x, min_df=2, max_features=4500)
        X_unlabeled = _vectorize_texts(unlocked_x, vocab, idf, task_key=task_key, use_prior_features=True)
        prior_preds_all, prior_probs_all = _predict_prior_batch(unlocked_x, task_key)

        # Dual-source Ontology-Consensus self-training on remaining >97% unlabeled pool
        # Strictly cap total silver mass <= 0.35 * len(gold_indices) so scarce gold labels always lead!
        gold_set = set(gold_indices)
        train_idx_list = list(gold_indices)
        train_y_list = list(gold_labels)
        train_w_list = [1.0] * len(gold_indices)

        if prev_model is not None:
            p_vocab, p_idf, p_W, p_b = prev_model
            X_prev = _vectorize_texts(unlocked_x, p_vocab, p_idf, task_key=task_key, use_prior_features=True)
            prev_probs_all = _softmax(X_prev @ p_W + p_b)
            prev_preds_all = np.argmax(prev_probs_all, axis=1)
        else:
            prev_probs_all = prior_probs_all
            prev_preds_all = np.asarray(prior_preds_all)

        silver_candidates: List[Tuple[float, int, int]] = []
        for idx in range(len(unlocked_x)):
            if idx in gold_set:
                continue
            pr_cls = int(prior_preds_all[idx])
            pr_conf = float(prior_probs_all[idx, pr_cls])
            m_cls = int(prev_preds_all[idx])
            m_conf = float(prev_probs_all[idx, m_cls])

            if b_idx == 0:
                if pr_conf >= 0.55:
                    silver_candidates.append((pr_conf, idx, pr_cls))
            else:
                if m_cls == pr_cls and m_conf >= 0.60 and pr_conf >= 0.45:
                    silver_candidates.append((0.5 * (m_conf + pr_conf), idx, m_cls))

        # Keep balanced top-confidence consensus pseudo-labels with bounded total weight
        silver_candidates.sort(key=lambda t: -t[0])
        max_silver_count = min(len(silver_candidates), max(len(gold_indices) * 4, 240))
        selected_silver = silver_candidates[:max_silver_count]
        silver_count = len(selected_silver)
        if silver_count > 0:
            per_silver_w = min(0.18, (0.35 * len(gold_indices)) / silver_count)
            for _, idx, s_cls in selected_silver:
                train_idx_list.append(idx)
                train_y_list.append(s_cls)
                train_w_list.append(per_silver_w)

        X_tr = X_unlabeled[train_idx_list]
        y_tr = np.asarray(train_y_list, dtype=np.int64)
        w_tr = np.asarray(train_w_list, dtype=np.float64)
        W, b = fit_weighted_multinomial_lr(X_tr, y_tr, w_tr, n_classes=n_classes, l2_reg=5e-4, n_steps=320, lr=0.09)

        # Validation scoring (aggregate only)
        X_val = _vectorize_texts(val_x, vocab, idf, task_key=task_key, use_prior_features=True)
        val_probs = _softmax(X_val @ W + b)
        val_preds = np.argmax(val_probs, axis=1).tolist()
        val_metrics = evaluate_predictions(val_y, val_preds, classes, task_key)

        prev_model = (vocab, idf, W, b)
        stage_name = f"batch_{b_idx + 1}"
        stage_info = {
            "stage": stage_name,
            "cumulative_gold_labels": len(gold_indices),
            "label_ratio_pct": round(100.0 * len(gold_indices) / total_train_pool, 2),
            "unlabeled_pool_size": len(unlocked_x),
            "silver_pseudo_count": silver_count,
            "val_metrics": val_metrics,
        }
        os_stages.append(stage_info)

        if best_checkpoint is None or val_metrics["macro_f1"] >= best_checkpoint["val_macro_f1"]:
            best_checkpoint = {
                "stage": stage_name,
                "gold_labels": len(gold_indices),
                "label_ratio_pct": stage_info["label_ratio_pct"],
                "val_macro_f1": val_metrics["macro_f1"],
                "val_accuracy": val_metrics["accuracy"],
                "vocab": vocab,
                "idf": idf,
                "W": W,
                "b": b,
            }
        elif b_idx == 2:
            early_stopped_at = best_checkpoint["stage"]

    assert best_checkpoint is not None
    if early_stopped_at is None and len(os_stages) >= 4:
        gain_b3 = os_stages[3]["val_metrics"]["macro_f1"] - os_stages[2]["val_metrics"]["macro_f1"]
        if gain_b3 < 0.002:
            early_stopped_at = "batch_3_converged"

    # 3. Arm 1: Naive Random Few-Shot (same <=2.98% budget, NO priors, NO self-training)
    rng = random.Random(SEED + 999)
    rand_stages: List[Dict[str, Any]] = []
    all_train_x = b1_x + b2_x + b3_x
    all_train_y = b1_y + b2_y + b3_y
    pool_indices: List[int] = []
    rand_gold_indices: List[int] = []
    for b_idx in range(3):
        start_i = sum(len(batches_x[k]) for k in range(b_idx))
        end_i = start_i + len(batches_x[b_idx])
        batch_pool = list(range(start_i, end_i))
        pool_indices.extend(batch_pool)
        rand_gold_indices.extend(rng.sample(batch_pool, budget_per_batch))
        cur_texts = [all_train_x[i] for i in pool_indices]
        vocab_r, idf_r = _build_vocabulary(cur_texts, min_df=2, max_features=4500)
        X_r = _vectorize_texts(
            [all_train_x[i] for i in rand_gold_indices],
            vocab_r, idf_r, task_key=None, use_prior_features=False,
        )
        y_r = np.asarray([all_train_y[i] for i in rand_gold_indices], dtype=np.int64)
        W_r, b_r = fit_weighted_multinomial_lr(
            X_r, y_r, np.ones(len(y_r)), n_classes=n_classes, l2_reg=1e-3, n_steps=320, lr=0.08
        )
        X_val_r = _vectorize_texts(val_x, vocab_r, idf_r, task_key=None, use_prior_features=False)
        val_preds_r = np.argmax(_softmax(X_val_r @ W_r + b_r), axis=1).tolist()
        rand_stages.append({
            "stage": f"batch_{b_idx + 1}",
            "cumulative_gold_labels": len(rand_gold_indices),
            "label_ratio_pct": round(100.0 * len(rand_gold_indices) / total_train_pool, 2),
            "val_metrics": evaluate_predictions(val_y, val_preds_r, classes, task_key),
        })

    # 4. Arm 3: Oracle 100% Supervision Reference Ceiling (academic comparison ONLY; NOT exported)
    vocab_o, idf_o = _build_vocabulary(all_train_x, min_df=2, max_features=4500)
    X_o = _vectorize_texts(all_train_x, vocab_o, idf_o, task_key=task_key, use_prior_features=True)
    y_o = np.asarray(all_train_y, dtype=np.int64)
    W_o, b_o = fit_weighted_multinomial_lr(
        X_o, y_o, np.ones(len(y_o)), n_classes=n_classes, l2_reg=5e-4, n_steps=340, lr=0.09
    )
    X_val_o = _vectorize_texts(val_x, vocab_o, idf_o, task_key=task_key, use_prior_features=True)
    val_preds_o = np.argmax(_softmax(X_val_o @ W_o + b_o), axis=1).tolist()
    oracle_metrics = evaluate_predictions(val_y, val_preds_o, classes, task_key)

    best_f1 = best_checkpoint["val_macro_f1"]
    best_acc = best_checkpoint["val_accuracy"]
    label_efficiency_macro_f1 = round(100.0 * best_f1 / max(oracle_metrics["macro_f1"], 1e-6), 1)
    label_efficiency_acc = round(100.0 * best_acc / max(oracle_metrics["accuracy"], 1e-6), 1)

    compact_model = _export_compact_task_model(
        task_key=task_key,
        classes=classes,
        vocab=best_checkpoint["vocab"],
        idf=best_checkpoint["idf"],
        W=best_checkpoint["W"],
        b=best_checkpoint["b"],
        gold_labels_used=best_checkpoint["gold_labels"],
        total_train_pool=total_train_pool,
        selected_stage=best_checkpoint["stage"],
    )

    report = {
        "task_key": task_key,
        "total_train_pool": total_train_pool,
        "val_size": len(val_x),
        "max_label_budget": budget_per_batch * 3,
        "max_label_ratio_pct": round(100.0 * (budget_per_batch * 3) / total_train_pool, 2),
        "selected_checkpoint": {
            "stage": best_checkpoint["stage"],
            "gold_labels": best_checkpoint["gold_labels"],
            "label_ratio_pct": best_checkpoint["label_ratio_pct"],
            "early_stopped_note": early_stopped_at,
        },
        "arm0_zero_label_ontology": arm0_metrics,
        "arm1_naive_random_fewshot": rand_stages,
        "arm2_os_afic_progressive": os_stages,
        "arm3_oracle_100pct_reference_only": {
            "gold_labels": total_train_pool,
            "label_ratio_pct": 100.0,
            "deployed": False,
            "val_metrics": oracle_metrics,
        },
        "label_efficiency_vs_oracle_pct": {
            "macro_f1_retention_pct": label_efficiency_macro_f1,
            "accuracy_retention_pct": label_efficiency_acc,
        },
    }
    return report, compact_model


def _export_compact_task_model(
    task_key: str,
    classes: Sequence[str],
    vocab: Dict[str, int],
    idf: np.ndarray,
    W: np.ndarray,
    b: np.ndarray,
    gold_labels_used: int,
    total_train_pool: int,
    selected_stage: str,
    max_exported_tokens: int = 850,
) -> Dict[str, Any]:
    """Prune and serialize low-resource linear model weights for pure-stdlib inference."""
    n_toks = len(vocab)
    idx_to_tok = {idx: tok for tok, idx in vocab.items()}

    # Rank n-gram features by L2 magnitude across classes to keep bundle compact (<150 KB)
    tok_norms = np.linalg.norm(W[:n_toks, :], axis=1)
    top_indices = np.argsort(-tok_norms)[:max_exported_tokens]

    kept_vocab: Dict[str, int] = {}
    kept_idf: List[float] = []
    kept_w: List[List[float]] = []
    for new_i, old_i in enumerate(top_indices):
        if tok_norms[old_i] < 1e-4:
            continue
        kept_vocab[idx_to_tok[int(old_i)]] = len(kept_vocab)
        kept_idf.append(round(float(idf[old_i]), 4))
        kept_w.append([round(float(v), 4) for v in W[old_i, :]])

    prior_w = [
        [round(float(v), 4) for v in W[n_toks + r, :]]
        for r in range(len(classes))
    ]
    return {
        "task_key": task_key,
        "classes": list(classes),
        "governance_family_map": GOVERNANCE_FAMILIES[task_key],
        "selected_stage": selected_stage,
        "gold_labels_used": gold_labels_used,
        "total_train_pool": total_train_pool,
        "label_ratio_pct": round(100.0 * gold_labels_used / total_train_pool, 2),
        "vocab": kept_vocab,
        "idf": kept_idf,
        "token_weights": kept_w,
        "prior_weights": prior_w,
        "bias": [round(float(v), 4) for v in b],
    }


def predict_compact_stdlib(query: str, model: Dict[str, Any]) -> Dict[str, Any]:
    """Pure-stdlib inference on compact serialized OS-AFIC model (zero numpy dependency)."""
    task_key: str = model["task_key"]
    classes: List[str] = model["classes"]
    vocab: Dict[str, int] = model["vocab"]
    idf: List[float] = model["idf"]
    token_weights: List[List[float]] = model["token_weights"]
    prior_weights: List[List[float]] = model["prior_weights"]
    bias: List[float] = model["bias"]
    n_classes = len(classes)

    counts: Counter[str] = Counter(t for t in extract_char_ngrams(query) if t in vocab)
    logits = list(bias)
    if counts:
        feats: List[Tuple[int, float]] = []
        norm_sq = 0.0
        for tok, cnt in counts.items():
            idx = vocab[tok]
            val = (1.0 + math.log(cnt)) * idf[idx]
            feats.append((idx, val))
            norm_sq += val * val
        inv_norm = 1.0 / math.sqrt(norm_sq) if norm_sq > 0.0 else 1.0
        for idx, val in feats:
            scaled = val * inv_norm
            row_w = token_weights[idx]
            for c_i in range(n_classes):
                logits[c_i] += scaled * row_w[c_i]

    priors = compute_ontology_prior_probs(query, task_key)
    for p_i, p_val in enumerate(priors):
        row_pw = prior_weights[p_i]
        scaled_p = 0.45 * p_val
        for c_i in range(n_classes):
            logits[c_i] += scaled_p * row_pw[c_i]

    max_l = max(logits)
    exps = [math.exp(v - max_l) for v in logits]
    total = sum(exps) or 1.0
    probs = [e / total for e in exps]
    best_i = max(range(n_classes), key=lambda i: probs[i])
    pred_cls = classes[best_i]
    return {
        "intent": pred_cls,
        "confidence": round(probs[best_i], 4),
        "governance_family": model["governance_family_map"][pred_cls],
    }


def encode_model_bundle_b64(bundle: Dict[str, Any]) -> str:
    """Compress serialized model bundle with zlib + base64 for sandbox stdlib embedding."""
    raw = json.dumps(bundle, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return base64.b64encode(zlib.compress(raw, level=9)).decode("ascii")


def decode_model_bundle_b64(b64_payload: str) -> Dict[str, Any]:
    """Decode compressed base64 model payload using Python stdlib only."""
    raw = zlib.decompress(base64.b64decode(b64_payload.encode("ascii"))).decode("utf-8")
    return json.loads(raw)


def train_and_export_all(out_path: Path = MODEL_OUT_PATH) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Train OS-AFIC on kuake_qic and cn_diabetes_qc and persist compact bundle."""
    t0 = time.perf_counter()
    reports: Dict[str, Any] = {}
    models: Dict[str, Any] = {}
    for task_key in ("kuake_qic", "cn_diabetes_qc"):
        rep, mod = run_task_experiment(task_key)
        reports[task_key] = rep
        models[task_key] = mod

    bundle = {
        "schema_version": "1.0.0",
        "method": "OS-AFIC (Ontology-Seeded Active Few-Shot Intent Calibrator)",
        "seed": SEED,
        "low_resource_constraint": "<3% active training labels + >97% unlabeled consensus self-training",
        "models": models,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(bundle, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    b64 = encode_model_bundle_b64(bundle)
    elapsed_s = round(time.perf_counter() - t0, 2)
    summary = {
        "elapsed_s": elapsed_s,
        "model_path": out_path.relative_to(ROOT).as_posix(),
        "model_json_bytes": out_path.stat().st_size,
        "embedded_b64_chars": len(b64),
        "tasks": reports,
    }
    return summary, bundle


def main() -> int:
    summary, bundle = train_and_export_all()
    print(f"[OS-AFIC] Trained & exported in {summary['elapsed_s']}s | json={summary['model_json_bytes']}B | zlib+b64={summary['embedded_b64_chars']} chars")
    for tk, rep in summary["tasks"].items():
        a0 = rep["arm0_zero_label_ontology"]
        a1 = rep["arm1_naive_random_fewshot"][-1]["val_metrics"]
        a2_list = rep["arm2_os_afic_progressive"]
        oracle = rep["arm3_oracle_100pct_reference_only"]["val_metrics"]
        print(f"\n=== {tk} (pool={rep['total_train_pool']}, val={rep['val_size']}, max_budget={rep['max_label_budget']} [{rep['max_label_ratio_pct']}%]) ===")
        print(f"  Arm0 Zero-Label Priors (0 labels): acc={a0['accuracy']} macro_f1={a0['macro_f1']} fam_acc={a0['family_accuracy']} bnd_rec={a0['clinical_boundary_recall']}")
        for st in a2_list[1:]:
            vm = st["val_metrics"]
            print(f"  Arm2 OS-AFIC {st['stage']} ({st['cumulative_gold_labels']} labels / {st['label_ratio_pct']}%, +{st['silver_pseudo_count']} silver): acc={vm['accuracy']} macro_f1={vm['macro_f1']} fam_acc={vm['family_accuracy']} bnd_rec={vm['clinical_boundary_recall']}")
        print(f"  Arm1 Random Few-Shot ({rep['max_label_budget']} labels): acc={a1['accuracy']} macro_f1={a1['macro_f1']} fam_acc={a1['family_accuracy']}")
        print(f"  Arm3 Oracle 100% Ref ({rep['total_train_pool']} labels, NOT deployed): acc={oracle['accuracy']} macro_f1={oracle['macro_f1']} fam_acc={oracle['family_accuracy']}")
        print(f"  Label Efficiency vs Oracle: {rep['label_efficiency_vs_oracle_pct']}")

        # Verify pure stdlib exported model matches reasonably closely on val
        val_x, val_y = _load_split(tk, "val")
        classes = TASK_CONFIGS[tk]["classes"]
        cls_to_idx = {c: i for i, c in enumerate(classes)}
        exp_preds = [cls_to_idx[predict_compact_stdlib(q, bundle["models"][tk])["intent"]] for q in val_x]
        exp_m = evaluate_predictions(val_y, exp_preds, classes, tk)
        print(f"  Exported Compact Stdlib Model on Val: acc={exp_m['accuracy']} macro_f1={exp_m['macro_f1']} fam_acc={exp_m['family_accuracy']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
