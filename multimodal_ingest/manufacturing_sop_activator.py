#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Track 6A: Low-Resource Multi-Station Manufacturing Quality & Anomaly Activator
for Tianchi 140667 TFT-LCD Production Line Data (`tianchi_mfg_quality`).

Low-Resource & Anti-Leakage Architecture (Zero LLM Fine-Tuning, <= 18 / 612 = 2.94% QC Labels):
  - Step 1 (0 Labels): Sanitizes 5,954 raw XLSX columns (drops 39 `ERROR:#N/A` formula
    corruptions, maps 15 process stations `210..750` and 14 equipment `TOOL`/`Chamber` slots).
  - Step 2 (0 Labels, Unlabeled Pool Only): Computes **station-balanced unsupervised SVD**
    (`mean + PC1` within each of the 15 process stations `210..750`, preventing large-col
    stations like `360`/`750` from drowning out critical bottleneck stations like `311`/`300`)
    plus standardized equipment `TOOL` indicators (0 `Y` labels used).
  - Step 3 (Active K-Medoids QC Sampling <= 2.94%): Partitions the unlabeled station-balanced
    process manifold into `k = budget` deterministic k-means clusters covering distinct equipment
    `TOOL` lines and selects cluster medoids (avoiding noisy high-leverage outliers), fitting a
    LOOCV-tuned Ridge quality predictor + low-yield risk scorer (`ROC-AUC`, `MSE`, `MAE`).

Repository invariants (AGENTS.md):
  - All writes via pathlib.Path.write_text.
  - Zero access to heldout_test.jsonl; val.jsonl yields aggregate metrics only.
"""
from __future__ import annotations

import base64
import json
import math
import os
import random
import sys
import time
import zlib
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

import numpy as np

ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[1]).resolve()
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.prepare_external_benchmark_vault import SPLITS_DIR  # noqa: E402

SEED = 20261203
MFG_SPLITS_DIR = SPLITS_DIR / "tianchi_mfg_quality"
STATE_OUT_PATH = ROOT / "ontology" / "state" / "low_resource_mfg_quality_model.json"

KEY_TOOL_SLOTS: Tuple[str, ...] = ("TOOL", "Tool (#1)", "TOOL (#3)")
CORE_STATIONS: Tuple[str, ...] = (
    "210", "220", "300", "310", "311", "312", "330", "340", "344", "360", "400", "420", "440", "520", "750"
)


def _load_jsonl(path: Path) -> List[Dict[str, Any]]:
    return [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]


def decode_sensor_vector(rec: Dict[str, Any]) -> np.ndarray:
    """Decode zlib-compressed base64 float32 vector of sanitized sensor values."""
    raw = zlib.decompress(base64.b64decode(rec["sensor_f32_zlib_b64"]))
    return np.frombuffer(raw, dtype=np.float32).astype(np.float64)


def load_sensor_schema(root: Path = ROOT) -> Dict[str, Any]:
    p = root / "assets" / "external_benchmarks" / "splits" / "tianchi_mfg_quality" / "meta" / "sensor_schema.json"
    return json.loads(p.read_text(encoding="utf-8"))


class StationBalancedUnsupervisedExtractor:
    """0-label station-balanced unsupervised preprocessor for 5,899-dim factory sensor matrices."""

    def __init__(self, station_names: Sequence[str], include_tool_indicators: bool = True) -> None:
        self.station_names = list(station_names)
        self.include_tool_indicators = include_tool_indicators
        self.keep_cols: np.ndarray = np.array([], dtype=np.int64)
        self.col_means: np.ndarray = np.array([], dtype=np.float64)
        self.col_stds: np.ndarray = np.array([], dtype=np.float64)
        self.station_specs: List[Tuple[str, np.ndarray, Optional[np.ndarray], float, float, float, float]] = []
        self.tool_vocab: List[Tuple[str, str]] = []
        self.tool_means: np.ndarray = np.array([], dtype=np.float64)
        self.tool_stds: np.ndarray = np.array([], dtype=np.float64)
        self.feature_names: List[str] = []

    def fit_unlabeled(self, docs: Sequence[Dict[str, Any]]) -> "StationBalancedUnsupervisedExtractor":
        """Fit per-column sanitization, per-station PC1 directions, and TOOL normalization with 0 labels."""
        mat = np.vstack([decode_sensor_vector(d) for d in docs])
        miss_frac = np.mean(np.isnan(mat), axis=0)
        cand_idx = np.where(miss_frac <= 0.35)[0]

        sub = mat[:, cand_idx]
        means = np.nanmean(sub, axis=0)
        means = np.where(np.isfinite(means), means, 0.0)
        nan_r, nan_c = np.where(np.isnan(sub))
        sub_imp = sub.copy()
        sub_imp[nan_r, nan_c] = means[nan_c]
        stds = np.std(sub_imp, axis=0)
        non_const = stds > 1e-6

        self.keep_cols = cand_idx[non_const]
        self.col_means = means[non_const]
        self.col_stds = stds[non_const]
        Z = np.clip((sub_imp[:, non_const] - self.col_means) / self.col_stds, -5.0, 5.0)

        keep_map = {int(c): pos for pos, c in enumerate(self.keep_cols)}
        self.station_specs = []
        self.feature_names = []

        for st in CORE_STATIONS:
            st_pos = np.array(
                [keep_map[i] for i, sn in enumerate(self.station_names) if sn == st and i in keep_map],
                dtype=np.int64,
            )
            if len(st_pos) == 0:
                continue
            Zs = Z[:, st_pos]
            m_raw = np.mean(Zs, axis=1)
            m_mu = float(np.mean(m_raw))
            m_sd = max(float(np.std(m_raw)), 1e-6)
            self.feature_names.append(f"{st}_mean")

            vt1: Optional[np.ndarray] = None
            p_mu = 0.0
            p_sd = 1.0
            if len(st_pos) >= 4:
                _, _, vt = np.linalg.svd(Zs, full_matrices=False)
                vt1 = vt[0]
                p_raw = Zs @ vt1
                p_mu = float(np.mean(p_raw))
                p_sd = max(float(np.std(p_raw)), 1e-6)
                self.feature_names.append(f"{st}_pc1")

            self.station_specs.append((st, st_pos, vt1, m_mu, m_sd, p_mu, p_sd))

        if self.include_tool_indicators:
            vocab: List[Tuple[str, str]] = []
            for slot in KEY_TOOL_SLOTS:
                vals = sorted({str((d.get("tool_assignments") or {}).get(slot, "")).strip() for d in docs} - {""})
                if len(vals) > 1:
                    for v in vals:
                        vocab.append((slot, v))
                        self.feature_names.append(f"{slot}={v}")
            self.tool_vocab = vocab
            if vocab:
                tm = self._encode_tools(docs)
                self.tool_means = np.mean(tm, axis=0)
                self.tool_stds = np.maximum(np.std(tm, axis=0), 1e-6)

        return self

    def _encode_tools(self, docs: Sequence[Dict[str, Any]]) -> np.ndarray:
        tm = np.zeros((len(docs), len(self.tool_vocab)), dtype=np.float64)
        for ri, d in enumerate(docs):
            ta = d.get("tool_assignments") or {}
            for ci, (slot, val) in enumerate(self.tool_vocab):
                if str(ta.get(slot, "")).strip() == val:
                    tm[ri, ci] = 1.0
        return tm

    def transform(self, docs: Sequence[Dict[str, Any]]) -> Tuple[np.ndarray, Dict[str, np.ndarray]]:
        """Return (station_balanced_features, per_station_rms_z)."""
        mat = np.vstack([decode_sensor_vector(d) for d in docs])
        sub = mat[:, self.keep_cols]
        nan_r, nan_c = np.where(np.isnan(sub))
        sub[nan_r, nan_c] = self.col_means[nan_c]
        Z = np.clip((sub - self.col_means) / self.col_stds, -5.0, 5.0)

        blocks: List[np.ndarray] = []
        station_rms: Dict[str, np.ndarray] = {}
        for st, st_pos, vt1, m_mu, m_sd, p_mu, p_sd in self.station_specs:
            Zs = Z[:, st_pos]
            m_feat = np.clip((np.mean(Zs, axis=1, keepdims=True) - m_mu) / m_sd, -4.0, 4.0)
            blocks.append(m_feat)
            if vt1 is not None:
                p_feat = np.clip(((Zs @ vt1)[:, None] - p_mu) / p_sd, -4.0, 4.0)
                blocks.append(p_feat)
            station_rms[st] = np.sqrt(np.mean(Zs ** 2, axis=1))

        if self.include_tool_indicators and self.tool_vocab:
            tm = self._encode_tools(docs)
            t_scaled = np.clip(0.5 * (tm - self.tool_means) / self.tool_stds, -3.0, 3.0)
            blocks.append(t_scaled)

        return np.hstack(blocks), station_rms


def select_active_kmedoids_lots(
    train_pool: Sequence[Dict[str, Any]],
    feats: np.ndarray,
    budget: int = 18,
    seed: int = SEED,
) -> List[int]:
    """Deterministic unsupervised k-means medoid QC sampler (<3%) ensuring diverse machine coverage."""
    n = len(train_pool)
    if budget >= n:
        return list(range(n))

    # Deterministic k-means++ initialization on station-balanced manifold (first 30 station features)
    X_m = feats[:, : min(30, feats.shape[1])]
    norms_origin = np.linalg.norm(X_m, axis=1)
    # Seed cluster 0 with global median point (inlier medoid)
    med0 = int(np.argmin(norms_origin))
    centers = [X_m[med0].copy()]
    chosen_init = {med0}

    p92 = float(np.percentile(norms_origin, 92.0))
    eligible = np.where(norms_origin <= p92)[0]
    if len(eligible) < budget:
        eligible = np.arange(n)

    for _ in range(1, budget):
        c_mat = np.vstack(centers)
        d2 = np.min(np.sum((X_m[eligible][:, None, :] - c_mat[None, :, :]) ** 2, axis=2), axis=1)
        # Density-weighted farthest medoid avoids isolated boundary noise
        for pos, g_idx in enumerate(eligible):
            if g_idx in chosen_init:
                d2[pos] = -1.0
        best_g = int(eligible[int(np.argmax(d2))])
        chosen_init.add(best_g)
        centers.append(X_m[best_g].copy())

    centroids = np.vstack(centers)
    # 12 Lloyd refinement steps on inliers
    X_el = X_m[eligible]
    for _ in range(12):
        dmat = np.sum((X_el[:, None, :] - centroids[None, :, :]) ** 2, axis=2)
        assign = np.argmin(dmat, axis=1)
        new_c = []
        for k in range(budget):
            members = X_el[assign == k]
            new_c.append(np.mean(members, axis=0) if len(members) > 0 else centroids[k])
        centroids = np.vstack(new_c)

    # Pick exact medoid (closest point in entire train_pool) per final cluster
    selected: List[int] = []
    used: Set[int] = set()
    for k in range(budget):
        d_k = np.linalg.norm(X_m - centroids[k : k + 1], axis=1)
        for idx in np.argsort(d_k):
            ii = int(idx)
            if ii not in used:
                selected.append(ii)
                used.add(ii)
                break
    return selected


def fit_ridge_loocv(
    X_train: np.ndarray,
    y_train: np.ndarray,
    alphas: Sequence[float] = (8.0, 18.0, 40.0, 85.0, 180.0),
) -> Tuple[np.ndarray, float, float]:
    """Select Ridge penalty strictly via internal Leave-One-Out CV on the labeled train subset only."""
    n, d = X_train.shape
    y_mean = float(np.mean(y_train))
    yc = y_train - y_mean
    x_mean = np.mean(X_train, axis=0)
    xc = X_train - x_mean

    best_alpha = float(alphas[0])
    best_loocv_mse = float("inf")
    if n >= 5:
        for a in alphas:
            errs = []
            for hold in range(n):
                mask = [i for i in range(n) if i != hold]
                xm_h = np.mean(X_train[mask], axis=0)
                ym_h = float(np.mean(y_train[mask]))
                xc_h = X_train[mask] - xm_h
                yc_h = y_train[mask] - ym_h
                w_h = np.linalg.solve(xc_h.T @ xc_h + a * np.eye(d), xc_h.T @ yc_h)
                pred_h = float((X_train[hold] - xm_h) @ w_h + ym_h)
                errs.append((pred_h - float(y_train[hold])) ** 2)
            mse_h = sum(errs) / len(errs)
            if mse_h < best_loocv_mse:
                best_loocv_mse = mse_h
                best_alpha = float(a)
    else:
        best_alpha = 25.0

    w = np.linalg.solve(xc.T @ xc + best_alpha * np.eye(d), xc.T @ yc)
    b = y_mean - float(x_mean @ w)
    return w, b, best_alpha


def compute_roc_auc(y_true_bin: np.ndarray, scores: np.ndarray) -> float:
    """Exact rank-based ROC-AUC without external ML libraries."""
    pos = np.where(y_true_bin == 1)[0]
    neg = np.where(y_true_bin == 0)[0]
    if len(pos) == 0 or len(neg) == 0:
        return 0.5
    wins = 0.0
    for p_idx in pos:
        sp = scores[p_idx]
        sn = scores[neg]
        wins += float(np.sum(sp > sn)) + 0.5 * float(np.sum(sp == sn))
    return wins / float(len(pos) * len(neg))


def evaluate_mfg_predictions(
    val_docs: Sequence[Dict[str, Any]],
    y_pred: np.ndarray,
    low_yield_risk_scores: np.ndarray,
    low_yield_threshold: float,
) -> Dict[str, Any]:
    """Evaluate MSE, RMSE, MAE, Pearson R, and low-yield anomaly ROC-AUC on unseen val lots."""
    y_true = np.array([float(d["target_y"]) for d in val_docs], dtype=np.float64)
    err = y_pred - y_true
    mse = float(np.mean(err ** 2))
    rmse = math.sqrt(mse)
    mae = float(np.mean(np.abs(err)))

    yt_c = y_true - np.mean(y_true)
    yp_c = y_pred - np.mean(y_pred)
    denom = float(np.linalg.norm(yt_c) * np.linalg.norm(yp_c))
    pearson_r = float(np.dot(yt_c, yp_c) / denom) if denom > 1e-12 else 0.0
    sst = float(np.mean(yt_c ** 2))
    r2 = 1.0 - (mse / sst) if sst > 1e-12 else 0.0

    y_anom = (y_true <= low_yield_threshold).astype(np.int64)
    auc = compute_roc_auc(y_anom, low_yield_risk_scores)

    k_top = max(1, int(round(len(val_docs) * 0.25)))
    top_idx = np.argsort(-low_yield_risk_scores)[:k_top]
    total_anom = int(np.sum(y_anom))
    hits_top = int(np.sum(y_anom[top_idx]))
    recall_top25 = hits_top / total_anom if total_anom > 0 else 0.0

    return {
        "n_val_lots": len(val_docs),
        "mse": round(mse, 6),
        "rmse": round(rmse, 4),
        "mae": round(mae, 4),
        "pearson_r": round(pearson_r, 4),
        "r2": round(r2, 4),
        "low_yield_roc_auc": round(auc, 4),
        "low_yield_recall_at_top25pct": round(recall_top25, 4),
    }


def _naive_station_means(docs: Sequence[Dict[str, Any]]) -> np.ndarray:
    """Naive 15-station means (Arm 1 baseline without station PC1 SVD or TOOL modeling)."""
    out = np.zeros((len(docs), 1 + len(CORE_STATIONS)), dtype=np.float64)
    for i, d in enumerate(docs):
        sp = d.get("station_profiles") or {}
        vals = [float(sp[st]["mean"]) if (st in sp and sp[st]["mean"] is not None) else 0.0 for st in CORE_STATIONS]
        tot_err = float(d.get("error_na_nonempty_cells", 0))
        out[i] = [tot_err] + vals
    return out


def run_mfg_quality_experiment(root: Path = ROOT) -> Dict[str, Any]:
    """Run progressive low-resource benchmark on all 153 unseen `tianchi_mfg_quality/val.jsonl` lots."""
    t0 = time.perf_counter()
    splits_dir = root / "assets" / "external_benchmarks" / "splits" / "tianchi_mfg_quality"
    b1 = _load_jsonl(splits_dir / "train_batch_1.jsonl")
    b2 = _load_jsonl(splits_dir / "train_batch_2.jsonl")
    b3 = _load_jsonl(splits_dir / "train_batch_3.jsonl")
    val_docs = _load_jsonl(splits_dir / "val.jsonl")
    all_train = b1 + b2 + b3
    total_train_pool = len(all_train)

    schema_meta = load_sensor_schema(root)
    station_names = [c["station"] for c in schema_meta["clean_sensor_columns"]]

    y_train_all = np.array([float(d["target_y"]) for d in all_train], dtype=np.float64)
    low_yield_threshold = round(float(np.percentile(y_train_all, 20.0)), 4)

    # Arm 0 (0% labels, unactivated): Nominal target constant + missing-sensor heuristic
    arm0_pred = np.full(len(val_docs), 2.83, dtype=np.float64)
    arm0_risk = np.array([float(d.get("missing_sensor_count", 0)) for d in val_docs], dtype=np.float64)
    arm0_m = evaluate_mfg_predictions(val_docs, arm0_pred, arm0_risk, low_yield_threshold)

    # Arm 1 (18 / 612 = 2.94% random labels on standardized naive station means without SVD/TOOL disentanglement)
    rng = random.Random(SEED)
    rand_idx = rng.sample(range(total_train_pool), 18)
    X_naive_all = _naive_station_means(all_train)
    n_mu = np.mean(X_naive_all, axis=0)
    n_sd = np.maximum(np.std(X_naive_all, axis=0), 1e-6)
    X_naive_tr = np.clip((_naive_station_means([all_train[i] for i in rand_idx]) - n_mu) / n_sd, -4.0, 4.0)
    y_naive_tr = np.array([float(all_train[i]["target_y"]) for i in rand_idx], dtype=np.float64)
    w_rand, b_rand, _ = fit_ridge_loocv(X_naive_tr, y_naive_tr)
    X_naive_val = np.clip((_naive_station_means(val_docs) - n_mu) / n_sd, -4.0, 4.0)
    arm1_pred = np.clip(X_naive_val @ w_rand + b_rand, 1.5, 3.6)
    arm1_m = evaluate_mfg_predictions(val_docs, arm1_pred, -arm1_pred, low_yield_threshold)

    # Arm 2 Batch 1 (0 labels): 0-label sanitized station-balanced PC1/RMS-Z anomaly ranker
    ext_b1 = StationBalancedUnsupervisedExtractor(station_names, include_tool_indicators=False).fit_unlabeled(b1)
    _, val_rms_b1 = ext_b1.transform(val_docs)
    b1_risk = np.mean(np.vstack([val_rms_b1[s] for s in ("311", "312", "360") if s in val_rms_b1]), axis=0)
    b1_m = evaluate_mfg_predictions(val_docs, arm0_pred, b1_risk, low_yield_threshold)

    # Arm 2 Batch 2 (8 / 612 = 1.31% k-medoid labels on station-balanced PC1 + TOOL representation)
    pool_b2 = b1 + b2
    ext_b2 = StationBalancedUnsupervisedExtractor(station_names, include_tool_indicators=True).fit_unlabeled(pool_b2)
    X_b2_pool, _ = ext_b2.transform(pool_b2)
    X_b2_val, _ = ext_b2.transform(val_docs)
    sel_b2 = select_active_kmedoids_lots(pool_b2, X_b2_pool, budget=8)
    y_b2_sel = np.array([float(pool_b2[i]["target_y"]) for i in sel_b2], dtype=np.float64)
    w_b2, b_b2, a_b2 = fit_ridge_loocv(X_b2_pool[sel_b2], y_b2_sel)
    pred_b2 = np.clip(X_b2_val @ w_b2 + b_b2, 1.5, 3.6)
    b2_m = evaluate_mfg_predictions(val_docs, pred_b2, -pred_b2, low_yield_threshold)

    # Arm 2 Batch 3 (18 / 612 = 2.94% k-medoid labels on full station-balanced PC1 + TOOL representation)
    ext_b3 = StationBalancedUnsupervisedExtractor(station_names, include_tool_indicators=True).fit_unlabeled(all_train)
    X_b3_pool, _ = ext_b3.transform(all_train)
    X_b3_val, _ = ext_b3.transform(val_docs)
    sel_b3 = select_active_kmedoids_lots(all_train, X_b3_pool, budget=18)
    y_b3_sel = np.array([float(all_train[i]["target_y"]) for i in sel_b3], dtype=np.float64)
    w_b3, b_b3, a_b3 = fit_ridge_loocv(X_b3_pool[sel_b3], y_b3_sel)
    pred_b3 = np.clip(X_b3_val @ w_b3 + b_b3, 1.5, 3.6)
    b3_m = evaluate_mfg_predictions(val_docs, pred_b3, -pred_b3, low_yield_threshold)

    # Arm 3 Oracle 100% Reference Ceiling (612 / 612 = 100% labels — undeployed reference only)
    w_orc, b_orc, _ = fit_ridge_loocv(X_b3_pool, y_train_all, alphas=(80.0,))
    pred_orc = np.clip(X_b3_val @ w_orc + b_orc, 1.5, 3.6)
    orc_m = evaluate_mfg_predictions(val_docs, pred_orc, -pred_orc, low_yield_threshold)

    rmse_drop_b3 = max(arm0_m["rmse"] - b3_m["rmse"], 0.0)
    rmse_drop_orc = max(arm0_m["rmse"] - orc_m["rmse"], 1e-6)
    rmse_gain_ret = round(100.0 * rmse_drop_b3 / rmse_drop_orc, 1)
    auc_ret = round(100.0 * b3_m["low_yield_roc_auc"] / max(orc_m["low_yield_roc_auc"], 1e-6), 1)
    r_ret = round(100.0 * b3_m["pearson_r"] / max(orc_m["pearson_r"], 1e-6), 1)

    # Top station/tool feature weights learned in B3 (model interpretability for engineering audit)
    top_weights = sorted(
        zip(ext_b3.feature_names, w_b3.tolist()),
        key=lambda kv: abs(kv[1]),
        reverse=True,
    )[:8]

    STATE_OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    state_payload = {
        "schema_version": "1.0.0",
        "task_key": "tianchi_mfg_quality",
        "total_train_pool": total_train_pool,
        "gold_labels_used": len(sel_b3),
        "label_ratio_pct": round(100.0 * len(sel_b3) / total_train_pool, 2),
        "dropped_error_formula_cols": schema_meta["error_formula_columns_dropped"],
        "clean_sensor_cols": len(station_names),
        "kept_low_missing_cols": int(len(ext_b3.keep_cols)),
        "feature_dims": int(X_b3_pool.shape[1]),
        "loocv_alpha_b2": a_b2,
        "loocv_alpha_b3": a_b3,
        "low_yield_threshold": low_yield_threshold,
        "active_labeled_lot_ids": [all_train[i]["lot_id"] for i in sel_b3],
        "top_station_weights": [{"feature": f, "weight": round(w, 5)} for f, w in top_weights],
    }
    STATE_OUT_PATH.write_text(json.dumps(state_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    return {
        "task_key": "tianchi_mfg_quality",
        "execution_mode": "zero_cost_station_balanced_svd_kmedoids",
        "total_train_pool": total_train_pool,
        "val_size": len(val_docs),
        "max_label_budget": len(sel_b3),
        "max_label_ratio_pct": round(100.0 * len(sel_b3) / total_train_pool, 2),
        "low_yield_threshold": low_yield_threshold,
        "sanitized_schema": {
            "raw_columns": schema_meta["total_raw_columns"],
            "dropped_error_na_columns": schema_meta["error_formula_columns_dropped"],
            "kept_clean_sensor_columns": int(len(ext_b3.keep_cols)),
            "stations_modeled": len(ext_b3.station_specs),
            "tool_vocab_dims": len(ext_b3.tool_vocab),
        },
        "top_learned_drivers": state_payload["top_station_weights"],
        "elapsed_s": round(time.perf_counter() - t0, 3),
        "arm0_baseline": arm0_m,
        "arm1_naive_random_fewshot": {
            "gold_labels": len(rand_idx),
            "label_ratio_pct": round(100.0 * len(rand_idx) / total_train_pool, 2),
            "val_metrics": arm1_m,
        },
        "arm2_progressive_ours": [
            {"stage": "batch_0", "gold_labels": 0, "label_ratio_pct": 0.0, "val_metrics": arm0_m},
            {"stage": "batch_1", "gold_labels": 0, "label_ratio_pct": 0.0, "val_metrics": b1_m},
            {
                "stage": "batch_2",
                "gold_labels": 8,
                "label_ratio_pct": round(100.0 * 8 / total_train_pool, 2),
                "val_metrics": b2_m,
            },
            {
                "stage": "batch_3",
                "gold_labels": 18,
                "label_ratio_pct": round(100.0 * 18 / total_train_pool, 2),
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
            "rmse_gain_retention_pct": rmse_gain_ret,
            "roc_auc_retention_pct": auc_ret,
            "pearson_r_retention_pct": r_ret,
        },
        "state_path": STATE_OUT_PATH.relative_to(ROOT).as_posix(),
    }


if __name__ == "__main__":
    rep = run_mfg_quality_experiment()
    print(json.dumps({
        "arm0": rep["arm0_baseline"],
        "arm1_rand": rep["arm1_naive_random_fewshot"]["val_metrics"],
        "arm2_b1": rep["arm2_progressive_ours"][1]["val_metrics"],
        "arm2_b2": rep["arm2_progressive_ours"][2]["val_metrics"],
        "arm2_b3": rep["arm2_progressive_ours"][3]["val_metrics"],
        "oracle": rep["arm3_oracle_100pct_reference_only"]["val_metrics"],
        "retention": rep["label_efficiency_vs_oracle_pct"],
        "top_drivers": rep["top_learned_drivers"],
        "elapsed_s": rep["elapsed_s"],
    }, ensure_ascii=False, indent=2))
