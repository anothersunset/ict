# -*- coding: utf-8 -*-
"""
按页数拆分（平台 990104：大文档分片聚合 300s 超时——98 页必超，15 页 10s 过）：
DOC-001(98页)/DOC-009(73页)/DOC-010(27页) 拆成 ≤12 页/卷，页码映射落盘。
运行： python experiment_ingest/scripts/split_pdf_pages.py
输出： experiment_ingest/split_volumes/<doc_id>_vNN.pdf + page_map_pages.json
"""
import os
from pathlib import Path
import json
import sys

import pymupdf

ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2])
OUT = ROOT / "experiment_ingest" / "split_volumes"
MAX_PAGES = 12

JOBS = [
    ("DOC-001", ROOT / "assets/raw/中国高血压防治指南_2024年修订版.pdf"),
    ("DOC-009", ROOT / "assets/raw/成人高血压食养指南_2023年版_卫健委发布.pdf"),
    ("DOC-010", ROOT / "assets/raw/中国高血压患者教育指南_2014_中华医学会.pdf"),
]


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    page_map = {}
    for doc_id, src in JOBS:
        doc = pymupdf.open(str(src))
        n = len(doc)
        vols = []
        vol_no = 0
        start = 1
        while start <= n:
            end = min(start + MAX_PAGES - 1, n)
            vol_no += 1
            out_pdf = OUT / f"{doc_id}_v{vol_no:02d}.pdf"
            new = pymupdf.open()
            new.insert_pdf(doc, from_page=start - 1, to_page=end - 1)
            new.save(str(out_pdf), deflate=True)
            new.close()
            vols.append({"vol": vol_no, "file": str(out_pdf), "pages": [start, end],
                         "size_mb": round(out_pdf.stat().st_size / 1024 / 1024, 2)})
            start = end + 1
        doc.close()
        page_map[doc_id] = {"source": str(src), "total_pages": n, "volumes": vols}
        print(f"{doc_id}: {n}页 -> {len(vols)}卷", [f"p{v['pages'][0]}-{v['pages'][1]}({v['size_mb']}MB)" for v in vols])

    (OUT / "page_map_pages.json").write_text(json.dumps(page_map, ensure_ascii=False, indent=2), encoding="utf-8")
    for doc_id, info in page_map.items():
        s = sum(v["pages"][1] - v["pages"][0] + 1 for v in info["volumes"])
        assert s == info["total_pages"], doc_id
    print("[校验通过] 页数守恒 -> page_map_pages.json")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
