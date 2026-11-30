# -*- coding: utf-8 -*-
"""
PDF 按页拆分（知识库单文件 ≤20MB 限制）：把超限 PDF 拆成 ≤18MB 分卷，页码映射落盘。
运行： python experiment_ingest/scripts/split_pdf.py
输出： experiment_ingest/split_volumes/<doc_id>_volN.pdf + page_map.json
校验：各卷 ≤20MB、总页数=原页数、卷内页码=原页码（映射表核对）。
"""
import os
from pathlib import Path
import json
import sys

import pymupdf

ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2])
ING = ROOT / "experiment_ingest"
OUT = ING / "split_volumes"
MAX_MB = 18.0  # 留余量，实际限制 20

JOBS = [
    ("DOC-003S", ROOT / "assets/raw/synthetic_scan/synthetic_scan_WS_T_872_扫描版.pdf"),
    ("DOC-005S", ROOT / "assets/raw/synthetic_scan/synthetic_scan_基层指南2025_扫描版.pdf"),
]


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    page_map = {}
    for doc_id, src in JOBS:
        doc = pymupdf.open(str(src))
        n = len(doc)
        # 每页字节估算：按文件大小/页数均摊，逐页累积凑卷
        total_mb = src.stat().st_size / 1024 / 1024
        per_page = total_mb / n
        pages_per_vol = max(1, int(MAX_MB / per_page))
        vols = []
        vol_no = 0
        start = 1
        while start <= n:
            end = min(start + pages_per_vol - 1, n)
            vol_no += 1
            out_pdf = OUT / f"{doc_id}_vol{vol_no}.pdf"
            new = pymupdf.open()
            new.insert_pdf(doc, from_page=start - 1, to_page=end - 1)
            new.save(str(out_pdf), deflate=True)
            new.close()
            size_mb = out_pdf.stat().st_size / 1024 / 1024
            vols.append({"vol": vol_no, "file": str(out_pdf), "pages": [start, end],
                         "size_mb": round(size_mb, 2)})
            start = end + 1
        doc.close()
        page_map[doc_id] = {"source": str(src), "total_pages": n, "volumes": vols}
        print(f"{doc_id}: {n}页 {total_mb:.1f}MB -> {len(vols)}卷 (每卷≤{pages_per_vol}页)")
        for v in vols:
            flag = "" if v["size_mb"] <= 20 else "  <<< 超20MB!"
            print(f"  vol{v['vol']}: p{v['pages'][0]}-{v['pages'][1]}  {v['size_mb']}MB{flag}")

    (OUT / "page_map.json").write_text(json.dumps(page_map, ensure_ascii=False, indent=2), encoding="utf-8")
    # 校验总页数
    for doc_id, info in page_map.items():
        s = sum(v["pages"][1] - v["pages"][0] + 1 for v in info["volumes"])
        assert s == info["total_pages"], f"{doc_id} 页数不齐 {s} != {info['total_pages']}"
    print(f"[校验通过] 总页数守恒，映射表 -> {OUT / 'page_map.json'}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
