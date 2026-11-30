# -*- coding: utf-8 -*-
"""
光栅化预处理（E3 修复管线）：把 E3 组文档的目标页渲染成"带白边的图片型 PDF"分卷。
目的：
  1) 整页扫描图覆盖率 100% 被 UniversalImageExtractor 当背景跳过 → 缩小加白边（~84%）破解；
  2) 矢量流程图页无光栅图 → 渲染转光栅；
  3) 分卷 ≤4 页/卷 + JPEG 压缩 → 控制单任务内存峰值（OOM 缓解）。
运行： python experiment_ingest/scripts/rasterize_pages.py
输出： experiment_ingest/raster_volumes/<doc>_rN.pdf + raster_map.json
"""
import os
from pathlib import Path
import json
import sys

import fitz

ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2])
OUT = ROOT / "experiment_ingest" / "raster_volumes"
MAX_PAGES = 4
DPI = 110
JPEG_QUALITY = 70

JOBS = [
    ("DOC-002", ROOT / "assets/raw/国家基层高血压防治管理指南_2025版.pdf", None),   # 全部 15 页（矢量流程图）
    ("DOC-004", ROOT / "assets/raw/高血压营养和运动指导原则_2024年版.pdf", [1, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14]),  # 13 图片页
    ("DOC-005S", ROOT / "assets/raw/synthetic_scan/synthetic_scan_基层指南2025_扫描版.pdf", [4, 5, 6]),  # 试点扫描页
    ("DOC-009", ROOT / "assets/raw/成人高血压食养指南_2023年版_卫健委发布.pdf", [6, 19, 20, 21]),  # 信息图+食谱页
]


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    raster_map = {}
    for doc_id, src, pages in JOBS:
        src_doc = fitz.open(str(src))
        n = len(src_doc)
        page_list = pages if pages else list(range(1, n + 1))
        vols = []
        vol_no = 0
        for i in range(0, len(page_list), MAX_PAGES):
            chunk = page_list[i:i + MAX_PAGES]
            vol_no += 1
            out_pdf = OUT / f"{doc_id}_r{vol_no}.pdf"
            new = fitz.open()
            for pg in chunk:
                pix = src_doc[pg - 1].get_pixmap(dpi=DPI)
                img_bytes = pix.tobytes("jpeg", jpg_quality=JPEG_QUALITY)
                # 页面略大于图，四周留白边：图占约 84%（破解整页背景判定）
                page = new.new_page(width=595, height=842)
                page.insert_image(fitz.Rect(30, 30, 565, 812), stream=img_bytes)
            new.save(str(out_pdf), deflate=False, garbage=3)  # JPEG 已压缩，不再 deflate
            new.close()
            size_mb = round(out_pdf.stat().st_size / 1024 / 1024, 2)
            vols.append({"vol": vol_no, "file": str(out_pdf), "pages": chunk, "size_mb": size_mb})
            print(f"{doc_id} r{vol_no}: {chunk} {size_mb}MB")
        src_doc.close()
        raster_map[doc_id] = {"source": str(src), "raster_pages": page_list, "volumes": vols}

    (OUT / "raster_map.json").write_text(json.dumps(raster_map, ensure_ascii=False, indent=2), encoding="utf-8")
    total = sum(len(v["volumes"]) for v in raster_map.values())
    for doc_id, info in raster_map.items():
        covered = [p for v in info["volumes"] for p in v["pages"]]
        assert covered == info["raster_pages"], doc_id
    print(f"[完成] {total} 卷 -> raster_volumes/（页数守恒校验通过）")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
