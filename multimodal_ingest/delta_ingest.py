# -*- coding: utf-8 -*-
"""
V2 阶段 S1（T1 + T2）：统一元数据仓与块级变更检测器（multimodal_ingest/delta_ingest.py）。

职责（对应 Hofer 2024 需求 ①/② 与 T1/T2）：
  1. 维护轻量统一元数据库 ontology/state/metadata_manifest.json（收口文档权威度、生效时间、文件哈希与块级内容哈希）；
  2. 执行二级增量变更检测（文件 SHA-256 + 块级 content_hash），输出 ADDED / MODIFIED / UNCHANGED / DEPRECATED；
  3. 依据 domain_profile.yaml 的声明式 ingest_rules 过滤封面/前言/参考文献碎片，不再硬编码 WS/T 872 特定逻辑；
  4. 为每个保留 chunk 附加 section_path 与 prev_context（前文首句摘要），支撑 T4 KGGen-v2 跨段共指消解。
"""
from __future__ import annotations

import csv
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

from ontology.common import (
    PROJECT_ROOT,
    chunk_content_hash,
    now_iso,
    read_jsonl,
    safe_write_json,
    safe_write_jsonl,
)


def load_domain_profile(root: Path = PROJECT_ROOT, profile_name: str = "medical") -> Dict[str, Any]:
    p = root / "skills" / "domain_profile.yaml"
    data = yaml.safe_load(p.read_text(encoding="utf-8"))
    if profile_name not in data:
        raise ValueError(f"Unknown domain_profile: {profile_name}")
    return data[profile_name]


def load_source_catalog(root: Path = PROJECT_ROOT) -> Dict[str, Dict[str, Any]]:
    p = root / "assets" / "registry" / "source_catalog.csv"
    out: Dict[str, Dict[str, Any]] = {}
    if not p.exists():
        return out
    for r in csv.DictReader(p.read_text(encoding="utf-8-sig").splitlines()):
        sid = (r.get("source_id") or "").strip()
        if sid:
            out[sid] = dict(r)
    return out


def load_manifest(manifest_path: Path) -> Dict[str, Any]:
    if manifest_path.exists():
        try:
            return json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {
        "schema_version": "0.2.0",
        "active_graph_version": "gv1-rc2",
        "updated_at": now_iso(),
        "sources": {},
        "runs": [],
    }


def load_all_parsed_chunks(root: Path = PROJECT_ROOT) -> List[Dict[str, Any]]:
    """合并加载文本块 + 表格伪块 + VLM 扫描块，并标记 modality 字段。"""
    parsed_dir = root / "assets" / "parsed"
    by_id: Dict[str, Dict[str, Any]] = {}

    main_p = parsed_dir / "chunks.jsonl"
    for ch in read_jsonl(main_p):
        cid = ch.get("chunk_id") or ""
        if not cid:
            continue
        row = dict(ch)
        if not row.get("modality"):
            row["modality"] = "vlm_scan" if ("VLM" in cid or "SCAN" in cid) else "text"
        by_id[cid] = row

    if parsed_dir.exists():
        for sd in sorted(parsed_dir.iterdir()):
            if not sd.is_dir() or not sd.name.startswith("SRC-"):
                continue
            for fn, mod in (("table_chunks.jsonl", "table"), ("vlm_chunks.jsonl", "vlm_scan")):
                fp = sd / fn
                for ch in read_jsonl(fp):
                    cid = ch.get("chunk_id") or ""
                    if not cid or cid in by_id:
                        continue
                    row = dict(ch)
                    row["modality"] = mod
                    by_id[cid] = row

    return list(by_id.values())


def _enrich_chunk_context(
    chunks: List[Dict[str, Any]],
    ingest_rules: Dict[str, Any],
) -> Tuple[List[Dict[str, Any]], int]:
    """按声明式清洗规则过滤低质碎片，并附加 section_path、prev_context、content_hash。"""
    min_chars = int(ingest_rules.get("min_chunk_chars", 15))
    skip_secs = set(ingest_rules.get("skip_sections") or [])
    header_res = [re.compile(pat) for pat in (ingest_rules.get("header_patterns") or [])]

    # 按文档与页码/块 ID 稳定排序，便于构造前文摘要与章节路径
    sorted_chunks = sorted(
        chunks,
        key=lambda c: (str(c.get("source_id") or ""), int(c.get("page") or 0), str(c.get("chunk_id") or "")),
    )

    enriched: List[Dict[str, Any]] = []
    skipped = 0
    prev_by_src: Dict[str, str] = {}
    sec_stack_by_src: Dict[str, Dict[int, str]] = {}

    for raw in sorted_chunks:
        ch = dict(raw)
        text = str(ch.get("text") or "").strip()
        # 声明式页眉剥离
        if header_res and text:
            lines = [ln for ln in text.splitlines() if not any(rx.match(ln.strip()) for rx in header_res)]
            text = "\n".join(lines).strip()
        sec_title = str(ch.get("section_title") or "").strip()
        if len(text) < min_chars or sec_title in skip_secs:
            skipped += 1
            continue

        sid = str(ch.get("source_id") or "UNKNOWN")
        sec_no = str(ch.get("section_no") or "").strip()
        depth = len([p for p in sec_no.split(".") if p]) if sec_no else 0
        stack = sec_stack_by_src.setdefault(sid, {})
        if depth > 0:
            label = f"{sec_no} {sec_title}".strip()
            stack[depth] = label
            for d in list(stack.keys()):
                if d > depth:
                    del stack[d]
        sec_path = " > ".join(stack[d] for d in sorted(stack.keys())) if stack else sec_title

        ch["text"] = text
        ch["section_path"] = sec_path
        ch["prev_context"] = prev_by_src.get(sid, "")[:120]
        ch["content_hash"] = chunk_content_hash(text)
        if not ch.get("modality"):
            cid = str(ch.get("chunk_id") or "")
            ch["modality"] = "table" if "TBL" in cid else ("vlm_scan" if ("VLM" in cid or "SCAN" in cid) else "text")
        prev_by_src[sid] = re.sub(r"\s+", " ", text)[:140]
        enriched.append(ch)

    return enriched, skipped


def run_delta_ingest(
    root: Path = PROJECT_ROOT,
    manifest_path: Optional[Path] = None,
    out_dir: Optional[Path] = None,
    mode: str = "incremental",
    profile_name: str = "medical",
    chunks_override: Optional[List[Dict[str, Any]]] = None,
    source_filter: Optional[List[str]] = None,
    commit_manifest: bool = False,
) -> Dict[str, Any]:
    """
    执行块级增量变更检测：
      - mode='full': 全部有效 chunk 标记为 ADDED（或按原状态输出待抽集合）；
      - mode='incremental': 仅将 ADDED / MODIFIED 写入 delta_chunks，UNCHANGED 100% 跳过。
    """
    manifest_p = manifest_path or (root / "ontology" / "state" / "metadata_manifest.json")
    manifest = load_manifest(manifest_p)
    profile = load_domain_profile(root, profile_name)
    catalog = load_source_catalog(root)
    auth_map = profile.get("authority_levels") or {}
    ingest_rules = profile.get("ingest_rules") or {}

    raw_chunks = list(chunks_override) if chunks_override is not None else load_all_parsed_chunks(root)
    if source_filter:
        sf = set(source_filter)
        raw_chunks = [c for c in raw_chunks if c.get("source_id") in sf]

    enriched, n_skipped_low_quality = _enrich_chunk_context(raw_chunks, ingest_rules)

    # 收集历史 manifest 中的 chunk_hashes
    old_hashes_by_src: Dict[str, Dict[str, str]] = {}
    for sid, sinfo in (manifest.get("sources") or {}).items():
        if source_filter and sid not in set(source_filter):
            continue
        old_hashes_by_src[sid] = dict(sinfo.get("chunk_hashes") or {})

    new_hashes_by_src: Dict[str, Dict[str, str]] = {}
    added: List[Dict[str, Any]] = []
    modified: List[Dict[str, Any]] = []
    unchanged: List[Dict[str, Any]] = []
    deprecated: List[Dict[str, Any]] = []

    for ch in enriched:
        sid = str(ch.get("source_id") or "UNKNOWN")
        cid = ch["chunk_id"]
        h = ch["content_hash"]
        new_hashes_by_src.setdefault(sid, {})[cid] = h
        old_h = old_hashes_by_src.get(sid, {}).get(cid)
        if old_h is None:
            ch["diff_op"] = "ADDED"
            added.append(ch)
        elif old_h != h:
            ch["diff_op"] = "MODIFIED"
            modified.append(ch)
        else:
            ch["diff_op"] = "UNCHANGED"
            unchanged.append(ch)

    for sid, old_map in old_hashes_by_src.items():
        cur_map = new_hashes_by_src.get(sid, {})
        for cid, old_h in old_map.items():
            if cid not in cur_map:
                deprecated.append({
                    "chunk_id": cid,
                    "source_id": sid,
                    "old_content_hash": old_h,
                    "diff_op": "DEPRECATED",
                })

    active_delta = (added + modified) if mode == "incremental" else (added + modified + unchanged)

    # 构建更新后的 manifest 对象
    updated_manifest = json.loads(json.dumps(manifest, ensure_ascii=False))
    updated_manifest["updated_at"] = now_iso()
    sources_sec = updated_manifest.setdefault("sources", {})
    for sid, cmap in new_hashes_by_src.items():
        cat = catalog.get(sid, {})
        auth = auth_map.get(sid, {})
        sources_sec[sid] = {
            "source_id": sid,
            "doc_no": cat.get("doc_no", ""),
            "title": cat.get("title", sid),
            "publisher": cat.get("publisher", ""),
            "publish_date": cat.get("publish_date", ""),
            "effective_date": cat.get("effective_date", ""),
            "sha256": cat.get("sha256", ""),
            "authority_rank": auth.get("authority_rank", 4),
            "authority_label": auth.get("authority_label", "参考来源"),
            "valid_from": auth.get("valid_from", cat.get("effective_date") or cat.get("publish_date") or ""),
            "publish_year": auth.get("publish_year", 2024),
            "lifecycle": "active",
            "n_chunks": len(cmap),
            "chunk_hashes": cmap,
        }

    total_valid = len(enriched)
    skip_ratio = round(len(unchanged) / total_valid, 4) if total_valid else 0.0
    report = {
        "mode": mode,
        "profile": profile_name,
        "generated_at": now_iso(),
        "total_valid_chunks": total_valid,
        "skipped_low_quality": n_skipped_low_quality,
        "counts": {
            "ADDED": len(added),
            "MODIFIED": len(modified),
            "UNCHANGED": len(unchanged),
            "DEPRECATED": len(deprecated),
        },
        "delta_to_process": len(active_delta),
        "compute_saved_ratio": skip_ratio if mode == "incremental" else 0.0,
        "sources_seen": sorted(new_hashes_by_src.keys()),
    }

    if out_dir is not None:
        safe_write_jsonl(out_dir / "delta_chunks.jsonl", active_delta)
        safe_write_jsonl(out_dir / "deprecated_chunks.jsonl", deprecated)
        safe_write_json(out_dir / "ingest_diff_report.json", report)
    if commit_manifest:
        safe_write_json(manifest_p, updated_manifest)

    return {
        "delta_chunks": active_delta,
        "all_chunks": enriched,
        "deprecated_chunks": deprecated,
        "report": report,
        "updated_manifest": updated_manifest,
    }
