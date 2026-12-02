#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
将第 4 类（恶性肿瘤，SRC-050..058）与第 6 类（神经与精神疾病，SRC-059..069）
20 份真实权威医学指南高信噪原文块向量化（智谱 Embedding-3）并增量写入现役 Nexent ES KB：
  - 目标索引：27-9b1f891640274c178a66adb66b6c8f13
  - 文档前缀：real_cat46_{source_id}_{idx:04d}（幂等覆盖，绝不破坏已有 1,369 条语料）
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
CHUNKS_PATH = ROOT / "assets" / "parsed_ext" / "cat4_cat6_guidelines_chunks.jsonl"
ENV_PATH = ROOT / "deployment" / ".env"

ES_BASE = os.environ.get("HTN_ES_URL", "http://127.0.0.1:9210").rstrip("/")
KB_INDEX = "27-9b1f891640274c178a66adb66b6c8f13"
EMBED_URL = "https://open.bigmodel.cn/api/paas/v4/embeddings"

CORE_CAT46_RE = re.compile(
    r"(?:肺癌|非小细胞肺癌|小细胞肺癌|肝癌|原发性肝癌|胃癌|结直肠癌|乳腺癌|恶性肿瘤|"
    r"免疫检查点|PD-?1|PD-?L1|免疫相关|不良反应|肺炎|LDCT|低剂量螺旋CT|AFP|甲胎蛋白|CNLC|ECOG|"
    r"营养风险|NRS\s*2002|PG-SGA|蛋白质|能量|恶液质|"
    r"阿尔茨海默|轻度认知障碍|MCI|MMSE|MoCA|AT\(N\)|疾病修饰|DMT|多奈哌齐|"
    r"帕金森|体位性低血压|卧位高血压|多巴丝肼|左旋多巴|呛咳|防跌倒|"
    r"癫痫|抗癫痫|癫痫持续状态|撤药|骤停|不得停药|抑郁|广泛性焦虑|PHQ-?9|GAD-?7|NDDI-?E|自杀风险|"
    r"筛查|分期|随访|转诊|推荐意见)"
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

    per_doc_cap = {
        "SRC-050": 32,
        "SRC-051": 36,
        "SRC-052": 28,
        "SRC-053": 28,
        "SRC-054": 30,
        "SRC-055": 35,
        "SRC-056": 38,
        "SRC-057": 30,
        "SRC-058": 36,
        "SRC-059": 12,
        "SRC-060": 26,
        "SRC-061": 28,
        "SRC-062": 32,
        "SRC-063": 30,
        "SRC-064": 28,
        "SRC-065": 10,
        "SRC-066": 30,
        "SRC-067": 27,
        "SRC-068": 50,
        "SRC-069": 15,
    }

    selected: List[Dict[str, Any]] = []
    for sid in sorted(by_sid.keys()):
        group = by_sid[sid]
        cap = per_doc_cap.get(sid, 30)
        if len(group) <= cap:
            selected.extend(group)
            continue

        scored = []
        for idx, c in enumerate(group):
            txt = c["text"]
            score = 0
            hits = len(CORE_CAT46_RE.findall(txt))
            score += min(hits, 6) * 3
            if re.search(r"\d+(?:\.\d+)?\s*(?:mmol/L|mmHg|ng/mL|g/kg|kcal|%|分|岁|个月|周|年)", txt):
                score += 3
            if any(w in txt for w in ("推荐", "建议", "禁忌", "警惕", "停药", "骤停", "转诊", "筛查", "表", "评分", "分级")):
                score += 3
            if sid == "SRC-068":
                # 兼顾阿尔茨海默病、抑郁、焦虑、癫痫、帕金森核心章节
                if any(w in txt for w in ("阿尔茨海默", "抑郁", "焦虑", "癫痫", "帕金森", "MMSE", "PHQ-9", "GAD-7")):
                    score += 6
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
    print(f"Selected {len(selected)}/{len(raw_rows)} high-signal Cat 4 & 6 chunks across 20 PDFs for ES indexing", flush=True)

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
            doc_id = f"real_cat46_{c['source_id']}_{i + idx_in_b + 1:04d}"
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
                        "embedding": vec,
                        "source_id": c["source_id"],
                        "asset_id": c["asset_id"],
                        "page": c["page"],
                        "modality": c.get("modality", "native_text"),
                        "indexed_at": now_iso,
                    },
                    ensure_ascii=False,
                )
            )
        bulk_body = ("\n".join(ndjson_lines) + "\n").encode("utf-8")
        r = s.post(
            f"{ES_BASE}/{KB_INDEX}/_bulk",
            auth=("elastic", es_pw),
            headers={"Content-Type": "application/x-ndjson; charset=utf-8"},
            data=bulk_body,
            timeout=60,
        )
        r.raise_for_status()
        res_j = r.json()
        if res_j.get("errors"):
            raise RuntimeError(f"ES bulk error: {str(res_j)[:400]}")
        indexed += len(batch)
        if indexed % 96 == 0 or indexed == len(selected):
            print(f"  [ES] upserted {indexed}/{len(selected)}", flush=True)

    s.post(f"{ES_BASE}/{KB_INDEX}/_refresh", auth=("elastic", es_pw), timeout=30).raise_for_status()
    cnt_r = s.get(f"{ES_BASE}/{KB_INDEX}/_count", auth=("elastic", es_pw), timeout=15).json()
    print(f"ES_INDEX_OK: total_docs_in_{KB_INDEX}={cnt_r.get('count')} (cat46_upserted={indexed})", flush=True)

    for q in (
        "PD-1 免疫检查点抑制剂 免疫相关性肺炎 irAE",
        "原发性肝癌 2024 甲胎蛋白 AFP CNLC",
        "阿尔茨海默病 轻度认知障碍 MMSE MoCA AT(N)",
        "抑郁症 基层诊疗 PHQ-9 维持治疗 停药",
        "帕金森病 体位性低血压 抗癫痫药",
    ):
        qr = s.post(
            f"{ES_BASE}/{KB_INDEX}/_search",
            auth=("elastic", es_pw),
            json={"size": 3, "query": {"match": {"content": q}}, "_source": ["filename", "title", "page", "source_id"]},
            timeout=15,
        ).json()
        hits = qr.get("hits", {}).get("hits", [])
        top = [f"{h['_source'].get('source_id', h['_source'].get('filename'))}#P{h['_source'].get('page', '?')}" for h in hits]
        print(f"  ES_QUERY[{q}] -> {top}", flush=True)


if __name__ == "__main__":
    main()
