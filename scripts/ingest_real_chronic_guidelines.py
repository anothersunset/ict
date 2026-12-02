#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
26 份真实权威慢性病指南 PDF（SRC-024..049）双轨多模态解析与入库预处理流水线：
  - Track A（21 份原生文字层 PDF）：PyMuPDF 提取正文与表格 + 网页/Iconfont 噪声清洗 + 尾端纯参考文献页剔除 → 语义分块；
  - Track B（5 份扫描件/坏 CMap PDF：SRC-024/034/045/048/049）：渲染 120dpi 上下两半图（5% 重叠）→ 调用智谱 glm-4v-flash 真实视觉转写（每页缓存防重跑）。

输出：
  - assets/parsed_ext/real_chronic_guidelines_chunks.jsonl
  - assets/parsed_ext/real_ingestion_stats.json

工程规范：
  - 全部文件写入采用 pathlib.Path.write_text；
  - 境内直连 API 强制 trust_env=False；
  - API Key 仅通过环境变量 ZHIPU_API_KEY 在内存读取，绝不落盘或打印。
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

ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2 - 1])
RAW_DIR = ROOT / "assets" / "raw"
CATALOG_PATH = ROOT / "assets" / "registry" / "source_catalog.csv"
VLM_CACHE_DIR = ROOT / "assets" / "parsed_ext" / "vlm_cache"
OUT_CHUNKS = ROOT / "assets" / "parsed_ext" / "real_chronic_guidelines_chunks.jsonl"
OUT_STATS = ROOT / "assets" / "parsed_ext" / "real_ingestion_stats.json"

ZHIPU_CHAT_URL = "https://open.bigmodel.cn/api/paas/v4/chat/completions"
VLM_MODEL = os.environ.get("HTN_VLM_MODEL", "glm-4v-flash")

# 5 份扫描件/坏CMap文档及目标核心临床/考核页码（1-based）
VLM_TARGET_PAGES: Dict[str, List[int]] = {
    "SRC-034": list(range(1, 9)),  # 中国血脂管理指南基层版_2024.pdf（全8页，含ASCVD流程图）
    "SRC-045": list(range(1, 13)),  # 代谢相关非酒精性脂肪性肝病防治指南_2024.pdf（P1~P12核心指南正文）
    "SRC-024": [1, 2, 5, 6, 7, 8, 9, 10, 11, 12, 15, 16, 17, 18, 19, 20, 21, 22],  # 骨松2022坏文字层核心18页
    "SRC-048": [1, 2, 6, 7, 8, 9, 10],  # 通化县公卫考核红头扫描件关键7页
    "SRC-049": [1, 2, 3, 4, 5, 6],  # 通许县公卫考核红头扫描件关键6页
}

RE_PUA = re.compile(r"[\ue000-\uf8ff]+")
RE_WEB_NOISE = re.compile(
    r"^(?:高级检\s*索|输入检索词|本刊\s*$|Email-?Alert|EN\s*$|登\s*录|IP\s*登\s*录|注\s*册|"
    r"期刊首页|当期目录|过刊浏览|优先出版|专题集锦|作者服务|关于本刊|作者及单位信息|"
    r"展开阅读|引文位置|Google\s*Scholar|百\s*度|下载PDF|收藏|分享).*$"
)
RE_SECTION_HEAD = re.compile(
    r"^(?:[一二三四五六七八九十]+、|（[一二三四五六七八九十]+）|\d+\.\d*\s+|【[^】]{2,20}】|要点\s*\d+|推荐意见\s*\d*)"
)


def _cjk_count(text: str) -> int:
    return sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")


def _clean_page_text(raw: str, is_web_print: bool = False) -> str:
    txt = RE_PUA.sub(" ", raw or "").replace("\r", "\n")
    lines = []
    for ln in txt.splitlines():
        s = re.sub(r"\s+", " ", ln).strip()
        if not s:
            continue
        if is_web_print and RE_WEB_NOISE.match(s):
            continue
        # 跳过纯页码行
        if re.fullmatch(r"[—\-·\s]*\d{1,4}[—\-·\s]*", s):
            continue
        lines.append(s)
    return "\n".join(lines).strip()


def _is_reference_page(text: str, page_no: int, total_pages: int) -> bool:
    if page_no < max(4, int(total_pages * 0.65)):
        return False
    ref_hits = len(re.findall(r"(?:^|\n)\[\d{1,3}\]\s+", text))
    doi_hits = len(re.findall(r"DOI\s*:|et\s+al\.|Chin\s+J|J\s+Clin", text, re.I))
    if ("参考文献" in text or "References" in text) and (ref_hits >= 2 or doi_hits >= 3):
        return True
    if ref_hits >= 5 or doi_hits >= 6:
        return True
    return False


def _detect_section_title(text: str) -> str:
    for ln in text.splitlines()[:4]:
        s = ln.strip()
        if RE_SECTION_HEAD.match(s) and len(s) <= 45:
            return s[:45]
    return ""


def _split_chunks(text: str, max_chars: int = 800, overlap: int = 60) -> List[str]:
    clean = text.strip()
    if len(clean) <= max_chars:
        return [clean] if len(clean) >= 40 else []
    chunks: List[str] = []
    start = 0
    n = len(clean)
    while start < n:
        end = min(n, start + max_chars)
        if end < n:
            cut = max(
                clean.rfind("\n", start + max_chars // 2, end),
                clean.rfind("。", start + max_chars // 2, end),
                clean.rfind("；", start + max_chars // 2, end),
            )
            if cut > start + 200:
                end = cut + 1
        piece = clean[start:end].strip()
        if len(piece) >= 40:
            chunks.append(piece)
        if end >= n:
            break
        next_start = end - overlap
        if next_start <= start:
            next_start = end
        start = next_start
    return chunks


def _call_vlm_half(api_key: str, img_b64: str, prompt: str) -> str:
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


def _transcribe_page_vlm(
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
            if cached.get("text") and len(cached["text"]) >= 25:
                return cached
        except Exception:
            pass

    doc = fitz.open(str(pdf_path))
    pix = doc[page_no - 1].get_pixmap(dpi=120)
    doc.close()
    img = Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB")
    w, h = img.size

    # 上下两半切图（5% 重叠），兼顾双栏医学期刊文字清晰度与流程图细节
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
            f"这是医学指南或公卫文件《{doc_title}》第{page_no}页（{half_label}）。"
            "请按原文结构完整、准确地转写图中可见的中文标题、正文、流程图节点与箭头关系、以及表格数值（表格请用 | 分隔列）。"
            "只输出转写原文与客观图表文字，不要添加解释或总结；若该半页仅为空白页眉页脚则简要略过。"
        )
        txt = _call_vlm_half(api_key, b64, prompt)
        if txt:
            parts.append(txt)

    merged = "\n\n".join(parts).strip()
    cjk = _cjk_count(merged)
    cjk_ratio = round(cjk / max(len(merged), 1), 3)
    min_chars = 25 if page_no == 1 else 60
    if len(merged) < min_chars or cjk < 15:
        raise RuntimeError(f"VLM output quality check failed for {source_id} P{page_no}: len={len(merged)} cjk={cjk}")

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


def _extract_native_pdf(row: Dict[str, str], pdf_path: Path) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    sid = row["source_id"]
    aid = row["asset_id"]
    title = row["title"]
    fn = row["file_name"]
    is_web_print = sid == "SRC-044"

    doc = fitz.open(str(pdf_path))
    total_pages = len(doc)
    chunks: List[Dict[str, Any]] = []
    parsed_pages = 0
    skipped_ref_pages = 0
    seq = 0

    for idx in range(total_pages):
        pg = idx + 1
        page = doc[idx]
        raw_txt = page.get_text("text") or ""
        cleaned = _clean_page_text(raw_txt, is_web_print=is_web_print)
        if not cleaned or len(cleaned) < 35:
            continue
        if _is_reference_page(cleaned, pg, total_pages):
            skipped_ref_pages += 1
            continue

        # 提取原生表格 Markdown（长指南跳过耗时过多页面异常）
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
        raise RuntimeError("Missing ZHIPU_API_KEY env var for VLM transcription")

    with CATALOG_PATH.open(encoding="utf-8-sig") as f:
        rows = [
            r for r in csv.DictReader(f)
            if r.get("source_id", "").startswith("SRC-") and 24 <= int(r["source_id"].split("-")[1]) <= 49
        ]
    assert len(rows) == 26, f"Expected 26 real sources SRC-024..049, got {len(rows)}"

    all_chunks: List[Dict[str, Any]] = []
    stats_list: List[Dict[str, Any]] = []

    # 先执行 Track A（21 份原生文字层 PDF）
    vlm_rows: List[Dict[str, str]] = []
    for r in rows:
        sid = r["source_id"]
        pdf_path = RAW_DIR / r["file_name"]
        if not pdf_path.exists():
            raise FileNotFoundError(f"Missing PDF: {pdf_path}")
        if sid in VLM_TARGET_PAGES:
            vlm_rows.append(r)
        else:
            ch, st = _extract_native_pdf(r, pdf_path)
            all_chunks.extend(ch)
            stats_list.append(st)
            print(f"[NATIVE] {sid} ({st['total_pages']}p -> {st['parsed_pages']}p, skip_ref={st['skipped_ref_pages']}) -> {st['chunks']} chunks", flush=True)

    # 再并发执行 Track B（5 份扫描/坏 CMap PDF 真实 VLM 转写）
    vlm_jobs: List[Tuple[Dict[str, str], int]] = []
    for r in vlm_rows:
        for pg in VLM_TARGET_PAGES[r["source_id"]]:
            vlm_jobs.append((r, pg))

    print(f"[VLM] Starting {len(vlm_jobs)} scan/bad-CMap pages across {len(vlm_rows)} PDFs with {VLM_MODEL}...", flush=True)
    vlm_results: Dict[Tuple[str, int], Dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=3) as ex:
        futs = {
            ex.submit(_transcribe_page_vlm, r["source_id"], RAW_DIR / r["file_name"], pg, r["title"], api_key): (r["source_id"], pg)
            for r, pg in vlm_jobs
        }
        for fut in as_completed(futs):
            sid, pg = futs[fut]
            rec = fut.result()
            vlm_results[(sid, pg)] = rec
            print(f"  [VLM_OK] {sid} P{pg:02d} chars={rec['char_len']} cjk_ratio={rec['cjk_ratio']}", flush=True)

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
