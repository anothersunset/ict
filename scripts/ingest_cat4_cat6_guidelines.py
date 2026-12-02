#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
第 4 类（恶性肿瘤，SRC-050..058）与第 6 类（神经与精神疾病，SRC-059..069）
20 份真实权威医学指南 PDF 双轨多模态解析流水线：
  - Track A（19 份原生文字层 PDF）：PyMuPDF 提取正文与表格 + 噪声清洗 + 尾端参考文献剔除 → 语义分块；
  - Track B（1 份纯图像扫描件 SRC-057《CSCO 恶性肿瘤患者营养治疗指南 2024》）：
    渲染 150dpi 上下两半切图（5% 重叠）→ 调用智谱 glm-4v-flash 转写核心目录/营养筛查/能量蛋白与三阶梯治疗页。

输出：
  - assets/parsed_ext/cat4_cat6_guidelines_chunks.jsonl
  - assets/parsed_ext/cat4_cat6_ingestion_stats.json
"""
from __future__ import annotations

import base64
import csv
import datetime
import io
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import fitz
import requests
from PIL import Image

ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parent.parent)
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.ingest_real_chronic_guidelines import (
    _clean_page_text,
    _cjk_count,
    _detect_section_title,
    _is_reference_page,
    _split_chunks,
)

RAW_DIR = ROOT / "assets" / "raw"
CATALOG_PATH = ROOT / "assets" / "registry" / "source_catalog.csv"
VLM_CACHE_DIR = ROOT / "assets" / "parsed_ext" / "vlm_cache"
OUT_CHUNKS = ROOT / "assets" / "parsed_ext" / "cat4_cat6_guidelines_chunks.jsonl"
OUT_STATS = ROOT / "assets" / "parsed_ext" / "cat4_cat6_ingestion_stats.json"

ZHIPU_CHAT_URL = "https://open.bigmodel.cn/api/paas/v4/chat/completions"
VLM_MODEL = os.environ.get("HTN_VLM_MODEL", "glm-4v-flash")

# SRC-057（纯图像版 CSCO 恶性肿瘤患者营养治疗指南 2024）高信噪核心页（1-based）：
# 涵盖前言、目录、术语定义、NRS2002/PG-SGA 营养筛查与评估、三阶梯营养治疗、能量/蛋白质目标推荐
VLM_TARGET_PAGES: Dict[str, List[int]] = {
    "SRC-057": [12, 15, 16, 18, 19, 22, 23, 24, 25, 26, 28, 34, 35, 36],
}


def _call_vlm_half_hi(api_key: str, img_b64: str, prompt: str) -> str:
    s = requests.Session()
    s.trust_env = False
    last_err: Optional[Exception] = None
    for attempt in range(4):
        try:
            resp = s.post(
                ZHIPU_CHAT_URL,
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json={
                    "model": VLM_MODEL,
                    "max_tokens": 1024,
                    "temperature": 0.05,
                    "messages": [
                        {
                            "role": "user",
                            "content": [
                                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{img_b64}"}},
                                {"type": "text", "text": prompt},
                            ],
                        }
                    ],
                },
                timeout=90,
            )
            if resp.status_code in (401, 402):
                raise RuntimeError(f"FATAL_AUTH_BILLING:{resp.status_code}:{resp.text[:160]}")
            if resp.status_code == 429 or resp.status_code >= 500:
                last_err = RuntimeError(f"HTTP_{resp.status_code}:{resp.text[:160]}")
                time.sleep(2.5 * (attempt + 1))
                continue
            resp.raise_for_status()
            data = resp.json()
            content = (data.get("choices") or [{}])[0].get("message", {}).get("content", "")
            return str(content).strip()
        except Exception as exc:
            last_err = exc
            if "FATAL_AUTH_BILLING" in str(exc):
                raise
            time.sleep(2.0 * (attempt + 1))
    raise RuntimeError(f"VLM call failed after retries: {last_err}")


def _transcribe_page_vlm_hi(
    source_id: str,
    pdf_path: Path,
    page_no: int,
    doc_title: str,
    api_key: str,
) -> Dict[str, Any]:
    VLM_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_path = VLM_CACHE_DIR / f"{source_id}_P{page_no:03d}.json"
    if cache_path.exists():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            txt = cached.get("text") or ""
            if len(txt) >= 60 and "图片过于模糊" not in txt and "未显示完整" not in txt and _cjk_count(txt) >= 40:
                return cached
        except Exception:
            pass

    doc = fitz.open(str(pdf_path))
    pix = doc[page_no - 1].get_pixmap(dpi=120)
    doc.close()
    img = Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB")
    w, h = img.size

    halves = [
        ("上半页", img.crop((0, 0, w, int(h * 0.54)))),
        ("下半页", img.crop((0, int(h * 0.46), w, h))),
    ]
    parts: List[str] = []
    for half_label, crop_img in halves:
        buf = io.BytesIO()
        crop_img.save(buf, format="JPEG", quality=85)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        prompt = (
            f"这是临床医学指南《{doc_title}》第{page_no}页（{half_label}）。"
            "请一字不漏地准确转写可见中文标题、条文正文、推荐等级、以及表格内容与数值（表格用 | 分隔列）。"
            "只输出转写原文与表格，不要编造或添加无关解释。"
        )
        txt = _call_vlm_half_hi(api_key, b64, prompt)
        if txt:
            parts.append(txt)

    merged = "\n\n".join(parts).strip()
    cjk = _cjk_count(merged)
    cjk_ratio = round(cjk / max(len(merged), 1), 3)
    if len(merged) < 40 or cjk < 20:
        raise RuntimeError(f"VLM output too short for {source_id} P{page_no}: len={len(merged)} cjk={cjk}")

    rec = {
        "source_id": source_id,
        "page": page_no,
        "char_len": len(merged),
        "cjk_count": cjk,
        "cjk_ratio": cjk_ratio,
        "text": merged,
    }
    cache_path.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
    return rec


def _extract_native_pdf_fast(row: Dict[str, str], pdf_path: Path) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    sid = row["source_id"]
    aid = row["asset_id"]
    title = row["title"]
    fn = row["file_name"]

    doc = fitz.open(str(pdf_path))
    total_pages = len(doc)
    chunks: List[Dict[str, Any]] = []
    parsed_pages = 0
    skipped_ref_pages = 0
    seq = 0
    # 对于接近 500 页的超长综合规范（如 SRC-068），仅对前 40 页或含“表”字页跑 find_tables 以保证秒级完成
    check_tables_all = total_pages <= 160

    for idx in range(total_pages):
        pg = idx + 1
        page = doc[idx]
        raw_txt = page.get_text("text") or ""
        cleaned = _clean_page_text(raw_txt, is_web_print=False)
        if not cleaned or len(cleaned) < 35:
            continue
        if _is_reference_page(cleaned, pg, total_pages):
            skipped_ref_pages += 1
            continue

        if check_tables_all or ("表" in cleaned and pg <= 80):
            tables_md: List[str] = []
            try:
                tf = page.find_tables()
                for t in (tf.tables if tf else []):
                    rows_t = t.extract()
                    if rows_t and len(rows_t) >= 2:
                        t_lines = [
                            "| " + " | ".join("" if c is None else str(c).replace("\n", " ").strip() for c in r) + " |"
                            for r in rows_t[:25]
                        ]
                        tables_md.append("\n".join(t_lines))
            except Exception:
                pass
            if tables_md:
                cleaned = cleaned + "\n\n[表格]\n" + "\n\n".join(tables_md)

        parsed_pages += 1
        sec_title = _detect_section_title(cleaned)
        for piece in _split_chunks(cleaned, max_chars=820, overlap=60):
            seq += 1
            chunks.append(
                {
                    "chunk_id": f"{aid}-P{pg:03d}-C{seq:04d}",
                    "source_id": sid,
                    "asset_id": aid,
                    "doc_title": title,
                    "file_name": fn,
                    "page": pg,
                    "section_no": "",
                    "section_title": sec_title,
                    "modality": "native_text",
                    "text": piece,
                }
            )
    doc.close()
    stat = {
        "source_id": sid,
        "file_name": fn,
        "track": "native",
        "total_pages": total_pages,
        "parsed_pages": parsed_pages,
        "skipped_ref_pages": skipped_ref_pages,
        "chunks": len(chunks),
    }
    return chunks, stat


def run_ingestion() -> Dict[str, Any]:
    api_key = os.environ.get("ZHIPU_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("Missing ZHIPU_API_KEY env var for SRC-057 VLM transcription")

    rows = [
        r for r in csv.DictReader(CATALOG_PATH.read_text(encoding="utf-8-sig").splitlines())
        if r.get("source_id", "").startswith("SRC-") and 50 <= int(r["source_id"].split("-")[1]) <= 69
    ]
    assert len(rows) == 20, f"Expected 20 Cat 4 & 6 sources SRC-050..069, got {len(rows)}"

    all_chunks: List[Dict[str, Any]] = []
    stats_list: List[Dict[str, Any]] = []
    vlm_rows: List[Dict[str, str]] = []

    for r in rows:
        sid = r["source_id"]
        pdf_path = RAW_DIR / r["file_name"]
        if not pdf_path.exists():
            raise FileNotFoundError(f"Missing PDF: {pdf_path}")
        if sid in VLM_TARGET_PAGES:
            vlm_rows.append(r)
        else:
            ch, st = _extract_native_pdf_fast(r, pdf_path)
            all_chunks.extend(ch)
            stats_list.append(st)
            print(
                f"[NATIVE] {sid} ({st['total_pages']}p -> {st['parsed_pages']}p, skip_ref={st['skipped_ref_pages']}) -> {st['chunks']} chunks",
                flush=True,
            )

    vlm_jobs: List[Tuple[Dict[str, str], int]] = [
        (r, pg) for r in vlm_rows for pg in VLM_TARGET_PAGES[r["source_id"]]
    ]
    print(f"[VLM] Starting {len(vlm_jobs)} scan pages for SRC-057 with {VLM_MODEL}...", flush=True)
    vlm_results: Dict[Tuple[str, int], Dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=3) as ex:
        futs = {
            ex.submit(_transcribe_page_vlm_hi, r["source_id"], RAW_DIR / r["file_name"], pg, r["title"], api_key): (r["source_id"], pg)
            for r, pg in vlm_jobs
        }
        for fut in as_completed(futs):
            sid, pg = futs[fut]
            rec = fut.result()
            vlm_results[(sid, pg)] = rec
            print(f"  [VLM_OK] {sid} P{pg:02d} chars={rec['char_len']} cjk={rec['cjk_count']}", flush=True)

    for r in vlm_rows:
        sid = r["source_id"]
        aid = r["asset_id"]
        title = r["title"]
        fn = r["file_name"]
        doc = fitz.open(str(RAW_DIR / fn))
        total_pages = len(doc)
        doc.close()
        seq = 0
        vlm_chunks_n = 0
        for pg in VLM_TARGET_PAGES[sid]:
            rec = vlm_results[(sid, pg)]
            txt = rec["text"]
            sec_title = _detect_section_title(txt)
            for piece in _split_chunks(txt, max_chars=820, overlap=60):
                seq += 1
                vlm_chunks_n += 1
                all_chunks.append(
                    {
                        "chunk_id": f"{aid}-P{pg:03d}-C{seq:04d}",
                        "source_id": sid,
                        "asset_id": aid,
                        "doc_title": title,
                        "file_name": fn,
                        "page": pg,
                        "section_no": "",
                        "section_title": sec_title,
                        "modality": "vlm_ocr",
                        "text": piece,
                    }
                )
        st = {
            "source_id": sid,
            "file_name": fn,
            "track": "vlm_glm4v_flash",
            "total_pages": total_pages,
            "parsed_pages": len(VLM_TARGET_PAGES[sid]),
            "skipped_ref_pages": 0,
            "chunks": vlm_chunks_n,
        }
        stats_list.append(st)
        print(f"[VLM_DOC] {sid} ({st['parsed_pages']}/{st['total_pages']}p transcribed) -> {vlm_chunks_n} chunks", flush=True)

    OUT_CHUNKS.parent.mkdir(parents=True, exist_ok=True)
    OUT_CHUNKS.write_text(
        "\n".join(json.dumps(c, ensure_ascii=False) for c in all_chunks) + "\n",
        encoding="utf-8",
    )
    summary = {
        "generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "total_docs": len(stats_list),
        "native_docs": sum(1 for s in stats_list if s["track"] == "native"),
        "vlm_docs": sum(1 for s in stats_list if s["track"] != "native"),
        "total_chunks": len(all_chunks),
        "native_chunks": sum(s["chunks"] for s in stats_list if s["track"] == "native"),
        "vlm_chunks": sum(s["chunks"] for s in stats_list if s["track"] != "native"),
        "docs": sorted(stats_list, key=lambda x: x["source_id"]),
    }
    OUT_STATS.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"INGESTION_COMPLETE: docs={summary['total_docs']} chunks={summary['total_chunks']} (native={summary['native_chunks']}, vlm={summary['vlm_chunks']})")
    return summary


if __name__ == "__main__":
    run_ingestion()
