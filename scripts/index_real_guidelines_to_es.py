#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
将 26 份真实权威慢性病指南解析块向量化（智谱 Embedding-3 2048维）并增量写入现役 Nexent ES KB：
  - 目标索引：27-9b1f891640274c178a66adb66b6c8f13（与原有 407 条文档同构 schema）
  - 高信噪筛选：对 60~138 页的食养菜谱/公卫大册保留临床原则、慢病管理章、表格与红线段落，
    滤除纯食谱食材罗列页与非慢病无关章节，全库均衡控制在 ~550~700 条高质量真实语料增量。
"""
from __future__ import annotations

import datetime
import json
import os
import re
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List

import requests

ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parent.parent)
CHUNKS_PATH = ROOT / "assets" / "parsed_ext" / "real_chronic_guidelines_chunks.jsonl"
ENV_PATH = ROOT / "deployment" / ".env"

ES_BASE = os.environ.get("HTN_ES_URL", "http://127.0.0.1:9210").rstrip("/")
KB_INDEX = "27-9b1f891640274c178a66adb66b6c8f13"
EMBED_URL = "https://open.bigmodel.cn/api/paas/v4/embeddings"

RECIPE_NOISE_RE = re.compile(r"(?:早餐|午餐|晚餐|加餐|食谱示例|克[、，]\s*\S+?\d+\s*克|克\s+\S+\s+\d+\s*克)")
CORE_CLUSTERS_RE = re.compile(
    r"(?:高血压|糖尿病|血糖|糖化血红蛋白|HbA1c|血脂|胆固醇|LDL-C|ASCVD|慢阻肺|哮喘|FEV1|"
    r"肾脏病|eGFR|UACR|肌酐|脂肪肝|MAFLD|骨质疏松|骨密度|DXA|OSTA|维生素D|类风湿|强直性脊柱炎|DAS28|"
    r"高尿酸|痛风|食养原则|随访|转诊|危险因素|老年|健康管理|患者健康管理服务规范|配备|血压计)"
)


def _read_elastic_pw() -> str:
    env_pw = os.environ.get("ELASTIC_PASSWORD", "").strip()
    if env_pw:
        return env_pw
    for ln in ENV_PATH.read_text(encoding="utf-8", errors="ignore").splitlines():
        if "=" in ln and not ln.lstrip().startswith("#"):
            k, _, v = ln.partition("=")
            if k.strip() == "ELASTIC_PASSWORD":
                return v.strip().strip('"').strip("'")
    raise RuntimeError("Missing ELASTIC_PASSWORD")


def _select_high_signal_chunks(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    by_sid: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_sid[r["source_id"]].append(r)

    selected: List[Dict[str, Any]] = []
    per_doc_cap = {
        "SRC-030": 40,  # 高尿酸食养指南
        "SRC-032": 60,  # 中国糖尿病防治指南 2024 (124p)
        "SRC-035": 40,  # 糖尿病食养指南
        "SRC-036": 40,  # 高脂血症食养指南
        "SRC-041": 40,  # CKD食养指南
        "SRC-042": 55,  # 基本公卫第三版 (138p)
    }

    for sid in sorted(by_sid.keys()):
        group = by_sid[sid]
        cap = per_doc_cap.get(sid)
        if cap is None and len(group) <= 60:
            selected.extend(group)
            continue
        cap = cap or 55

        scored = []
        for idx, c in enumerate(group):
            txt = c["text"]
            score = 0
            if CORE_CLUSTERS_RE.search(txt):
                score += 4
            if re.search(r"\d+(?:\.\d+)?\s*(?:mmol/L|mg/dL|ng/mL|nmol/L|g/d|g/kg|mmHg|%|IU/mL|岁|周|个月)", txt):
                score += 3
            if "推荐意见" in txt or "原则" in txt or "禁忌" in txt or "转诊" in txt or "随访" in txt or "［表格］" in txt or "[表格]" in txt:
                score += 3
            if c.get("page", 99) <= 22:
                score += 2
            if sid in ("SRC-030", "SRC-035", "SRC-036", "SRC-041") and len(RECIPE_NOISE_RE.findall(txt)) >= 2:
                score -= 5
            if sid == "SRC-042" and not re.search(r"(?:高血压|糖尿病|老年人|健康教育|居民健康档案|随访|转诊|血压计)", txt):
                score -= 3
            scored.append((-score, idx, c))
        scored.sort(key=lambda x: (x[0], x[1]))
        picked = sorted([x[2] for x in scored[:cap]], key=lambda c: (c["page"], c["chunk_id"]))
        selected.extend(picked)

    return selected


def _embed_batch(s: requests.Session, api_key: str, texts: List[str]) -> List[List[float]]:
    last_err: Exception | None = None
    for attempt in range(4):
        try:
            r = s.post(
                EMBED_URL,
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json={"model": "embedding-3", "input": texts},
                timeout=60,
            )
            if r.status_code in (401, 402):
                raise RuntimeError(f"FATAL_EMBED_AUTH:{r.status_code}:{r.text[:160]}")
            if r.status_code == 429 or r.status_code >= 500:
                last_err = RuntimeError(f"HTTP_{r.status_code}")
                time.sleep(2.0 * (attempt + 1))
                continue
            r.raise_for_status()
            data = sorted(r.json()["data"], key=lambda x: x["index"])
            return [item["embedding"] for item in data]
        except Exception as exc:
            last_err = exc
            if "FATAL_EMBED_AUTH" in str(exc):
                raise
            time.sleep(2.0 * (attempt + 1))
    raise RuntimeError(f"Embedding batch failed: {last_err}")


def main() -> None:
    zkey = os.environ.get("ZHIPU_API_KEY", "").strip()
    if not zkey:
        raise RuntimeError("Missing ZHIPU_API_KEY env var for Embedding-3")
    es_pw = _read_elastic_pw()

    raw_rows = [json.loads(ln) for ln in CHUNKS_PATH.read_text(encoding="utf-8").splitlines() if ln.strip()]
    selected = _select_high_signal_chunks(raw_rows)
    print(f"Selected {len(selected)}/{len(raw_rows)} high-signal chunks across 26 PDFs for ES indexing", flush=True)

    s = requests.Session()
    s.trust_env = False
    now_iso = datetime.datetime.now().isoformat(timespec="seconds")

    batch_size = 24
    indexed = 0
    for i in range(0, len(selected), batch_size):
        batch = selected[i : i + batch_size]
        texts = [
            f"[{c['doc_title']} P{c['page']} {c.get('section_title', '').strip()}] {c['text']}".strip()
            for c in batch
        ]
        vecs = _embed_batch(s, zkey, texts)
        ndjson_lines: List[str] = []
        for idx_in_b, (c, vec, content_str) in enumerate(zip(batch, vecs, texts)):
            doc_id = f"real_gdl_{c['source_id']}_{i + idx_in_b + 1:04d}"
            ndjson_lines.append(json.dumps({"index": {"_index": KB_INDEX, "_id": doc_id}}, ensure_ascii=False))
            ndjson_lines.append(
                json.dumps(
                    {
                        "id": doc_id,
                        "title": c["doc_title"],
                        "filename": c["file_name"],
                        "path_or_url": f"assets/raw/{c['file_name']}#page={c['page']}",
                        "source_type": "minio",
                        "content": content_str,
                        "process_source": f"Real-Corpus-{c['modality']}",
                        "create_time": now_iso,
                        "embedding_model_name": "Embedding-3",
                        "embedding": vec,
                    },
                    ensure_ascii=False,
                )
            )
        resp = s.post(
            f"{ES_BASE}/_bulk?refresh=true",
            auth=("elastic", es_pw),
            headers={"Content-Type": "application/x-ndjson; charset=utf-8"},
            data=("\n".join(ndjson_lines) + "\n").encode("utf-8"),
            timeout=60,
        )
        if resp.status_code >= 400:
            raise RuntimeError(f"ES bulk HTTP {resp.status_code} at batch {i}: {resp.text[:500]}")
        rj = resp.json()
        if rj.get("errors"):
            raise RuntimeError(f"ES bulk errors at batch {i}: {str(rj)[:400]}")
        indexed += len(batch)
        if indexed % 120 == 0 or i + batch_size >= len(selected):
            print(f"  ES indexed {indexed}/{len(selected)}", flush=True)

    cnt = s.get(f"{ES_BASE}/{KB_INDEX}/_count", auth=("elastic", es_pw), timeout=15).json()
    print(f"ES_REAL_INGEST_OK: added={indexed} total_docs={cnt.get('count')}", flush=True)


if __name__ == "__main__":
    main()
