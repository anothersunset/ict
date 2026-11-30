# -*- coding: utf-8 -*-
"""
V2 语义指纹审核账本（ontology/review/review_ledger.py）。

职责（对应 Hofer 2024 需求 ②/④ 与 T7 质量保证）：
  1. 彻底替换 v0 按递增序号 candidate_id 继承审核的脆弱机制，改为基于内容语义指纹
     content_fingerprint（一级精确匹配）+ soft_semantic_key（二级跨抽取器宽松匹配）继承历史人工决策；
  2. 一键从现有 ontology/review/review_queue.csv 迁移已有 17 条真实人工审核记录至 review_ledger.jsonl；
  3. 支持从 Label Studio 导出 JSON（含 V2 决策包）幂等回流审核决策至账本。
"""
from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ontology.common import (
    PROJECT_ROOT,
    content_fingerprint,
    now_iso,
    read_jsonl,
    safe_write_jsonl,
    sanitize_candidate,
    soft_semantic_key,
)

ACTION_NORMALIZE = [
    (("通过", "approve", "accept", "merge", "confirm"), "approve"),
    (("修改", "edit", "modify"), "edit"),
    (("拒绝", "reject", "split", "deny"), "reject"),
    (("暂缓", "defer", "skip"), "defer"),
]


def normalize_review_action(raw: Any) -> str:
    t = str(raw or "").strip().lower()
    if not t:
        return ""
    for keys, norm in ACTION_NORMALIZE:
        if any(k in t for k in keys):
            return norm
    return ""


def load_ledger(ledger_path: Path) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    """加载账本，返回 (exact_by_fp, soft_by_key) 两级索引（兼容原始词形与规范名双键）。"""
    exact: Dict[str, Dict[str, Any]] = {}
    soft: Dict[str, Dict[str, Any]] = {}
    for row in read_jsonl(ledger_path):
        fp = row.get("content_fingerprint") or ""
        sk = row.get("soft_semantic_key") or ""
        rk = row.get("raw_semantic_key") or ""
        if fp:
            exact[fp] = row
        if sk:
            soft[sk] = row
        if rk:
            soft[rk] = row
    return exact, soft


def _raw_semantic_key(rec: Dict[str, Any]) -> str:
    from ontology.common import norm_ws
    kind = (rec.get("kind") or "entity").strip().lower()
    cid = norm_ws(rec.get("chunk_id") or "")
    if kind == "relation":
        return f"R|{cid}|{norm_ws(rec.get('rel_type') or '')}|{norm_ws(rec.get('from') or '')}|{norm_ws(rec.get('to') or '')}"
    return f"E|{cid}|{norm_ws(rec.get('cls') or '')}|{norm_ws(rec.get('name') or '')}"


def bootstrap_ledger_from_csv(
    root: Path = PROJECT_ROOT,
    csv_path: Optional[Path] = None,
    ledger_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """将旧版 review_queue.csv 中已有的人工审核记录幂等迁移入语义指纹账本。"""
    src_csv = csv_path or (root / "ontology" / "review" / "review_queue.csv")
    dst_ledger = ledger_path or (root / "ontology" / "review" / "review_ledger.jsonl")

    existing_exact, _ = load_ledger(dst_ledger)
    merged: Dict[str, Dict[str, Any]] = dict(existing_exact)
    imported = 0

    if src_csv.exists():
        with src_csv.open(encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                act = normalize_review_action(r.get("review_action"))
                if not act:
                    continue
                san = sanitize_candidate(r)
                fp = content_fingerprint(san)
                sk = soft_semantic_key(san)
                rk = _raw_semantic_key(san)
                entry = {
                    "content_fingerprint": fp,
                    "soft_semantic_key": sk,
                    "raw_semantic_key": rk,
                    "legacy_candidate_id": san.get("candidate_id", ""),
                    "kind": san.get("kind", "entity"),
                    "cls": san.get("cls", ""),
                    "rel_type": san.get("rel_type", ""),
                    "name": san.get("name", ""),
                    "canonical_name": san.get("canonical_name", ""),
                    "from": san.get("from", ""),
                    "to": san.get("to", ""),
                    "chunk_id": san.get("chunk_id", ""),
                    "quote": san.get("quote", ""),
                    "review_action": act,
                    "reviewer": san.get("reviewer") or "legacy_csv",
                    "review_note": san.get("review_note", ""),
                    "recorded_at": now_iso(),
                    "source": "bootstrap_review_queue_csv",
                }
                if fp not in merged:
                    imported += 1
                merged[fp] = entry

    safe_write_jsonl(dst_ledger, list(merged.values()))
    return {
        "ledger_path": str(dst_ledger),
        "total_records": len(merged),
        "newly_imported": imported,
    }


def inherit_reviews(
    candidates: List[Dict[str, Any]],
    ledger_path: Path,
) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    """
    对新批次候选执行两级语义审核继承（完全独立于 candidate_id）：
      1. 一级精确命中 content_fingerprint；
      2. 二级宽松命中 soft_semantic_key 或 raw_semantic_key（跨抽取器引文/归一变更时仍可继承）。
    """
    exact, soft = load_ledger(ledger_path)
    out: List[Dict[str, Any]] = []
    stats = {"total": len(candidates), "inherited_exact": 0, "inherited_soft": 0, "unreviewed": 0}

    for raw in candidates:
        row = sanitize_candidate(raw)
        if row.get("review_action"):
            out.append(row)
            continue
        fp = content_fingerprint(row)
        sk = soft_semantic_key(row)
        rk = _raw_semantic_key(row)
        row["content_fingerprint"] = fp
        row["soft_semantic_key"] = sk
        hit = exact.get(fp)
        via = "exact_fingerprint"
        if not hit:
            hit = soft.get(sk) or soft.get(rk)
            via = "soft_semantic_key"
        if hit:
            row["review_action"] = hit["review_action"]
            row["reviewer"] = hit.get("reviewer", "")
            row["review_note"] = hit.get("review_note", "")
            row["inherited_via"] = via
            if via == "exact_fingerprint":
                stats["inherited_exact"] += 1
            else:
                stats["inherited_soft"] += 1
        else:
            row["inherited_via"] = ""
            stats["unreviewed"] += 1
        out.append(row)

    return out, stats


def ingest_labelstudio_decisions(
    ls_export_path: Path,
    ledger_path: Path,
) -> Dict[str, Any]:
    """将 Label Studio 导出的标注 JSON（支持传统候选任务与 V2 决策包任务）幂等回流写入账本。"""
    data = json.loads(ls_export_path.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        data = data.get("tasks") or data.get("items") or [data]

    existing_exact, _ = load_ledger(ledger_path)
    merged = dict(existing_exact)
    applied = 0

    for task in data:
        if not isinstance(task, dict):
            continue
        d = task.get("data") or {}
        anns = task.get("annotations") or task.get("annotations_results") or []
        if not anns:
            continue
        for ann in anns:
            reviewer = str(ann.get("completed_by") or ann.get("created_by") or "labelstudio")
            act = ""
            notes: List[str] = []
            for r in (ann.get("result") or []):
                v = r.get("value") or {}
                for c in (v.get("choices") or v.get("single_labels") or []):
                    act = act or normalize_review_action(c)
                if v.get("text"):
                    txt = v["text"]
                    notes.append(" ".join(txt) if isinstance(txt, list) else str(txt))
            if not act:
                continue
            fp = str(d.get("content_fingerprint") or d.get("pack_id") or "")
            if not fp:
                fp = content_fingerprint(d)
            entry = {
                "content_fingerprint": fp,
                "soft_semantic_key": str(d.get("soft_semantic_key") or soft_semantic_key(d)),
                "pack_type": str(d.get("pack_type") or "LEGACY_CANDIDATE"),
                "legacy_candidate_id": str(d.get("candidate_id") or ""),
                "kind": str(d.get("kind") or "entity"),
                "cls": str(d.get("cls") or ""),
                "name": str(d.get("name") or d.get("title") or ""),
                "chunk_id": str(d.get("chunk_id") or ""),
                "quote": str(d.get("quote") or ""),
                "review_action": act,
                "reviewer": reviewer,
                "review_note": " | ".join(notes)[:300],
                "recorded_at": now_iso(),
                "source": "labelstudio_reflow_v2",
            }
            merged[fp] = entry
            applied += 1

    safe_write_jsonl(ledger_path, list(merged.values()))
    return {"applied": applied, "total_records": len(merged), "ledger_path": str(ledger_path)}
