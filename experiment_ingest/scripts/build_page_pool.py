# -*- coding: utf-8 -*-
"""
页级特征统计：对 assets/raw 下全部资料逐页提取特征，生成 40 页候选池 page_pool.csv。
特征：文本字符数、图片对象数、图片面积占比、表格探测数、启发式类别、真实性标签。
运行： python experiment_ingest/scripts/build_page_pool.py
输出： experiment_ingest/page_pool.csv
说明：启发式初筛仅供人工选页参考，最终类别以人工确认为准。
"""
import os
from pathlib import Path
import csv
import sys

import pymupdf

ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2])
RAW = ROOT / "assets" / "raw"
OUT = ROOT / "experiment_ingest" / "page_pool.csv"

# doc_id -> (文件名, 真实性标签, 备注)
DOCS = {
    "DOC-001": ("中国高血压防治指南_2024年修订版.pdf", "native_text", "指南2024，表格/流程图富集"),
    "DOC-002": ("国家基层高血压防治管理指南_2025版.pdf", "native_text", "基层指南2025，流程图"),
    "DOC-003": ("WS_T_872-2025_基层医疗卫生机构高血压防治管理标准.pdf", "native_text", "行业标准，表格"),
    "DOC-003S": ("synthetic_scan/synthetic_scan_WS_T_872_扫描版.pdf", "synthetic_scan", "DOC-003 合成扫描版"),
    "DOC-004": ("高血压营养和运动指导原则_2024年版.pdf", "mixed", "13 个真实图片型页（已知）"),
    "DOC-005S": ("synthetic_scan/synthetic_scan_基层指南2025_扫描版.pdf", "synthetic_scan", "DOC-002 合成扫描版"),
    "DOC-006": ("真实样本_界首市高血压服药研究_ChinaXiv.pdf", "native_text", "学术论文，统计图"),
    "DOC-007": ("真实扫描件_新民会报1942_未见样本.pdf", "real_scanned", "边界样本，非医学"),
    "DOC-008": ("真实扫描件_潮州采购公告_4008283.pdf", "real_scanned", "边界样本，非医学"),
    "DOC-009": ("成人高血压食养指南_2023年版_卫健委发布.pdf", "native_text", "卫健委食养指南：p6 五角星食养原则信息图、附录食谱示例图文页"),
    "DOC-010": ("中国高血压患者教育指南_2014_中华医学会.pdf", "native_text", "中华医学会患者教育指南"),
}


def classify(text_chars, n_images, img_ratio, n_tables):
    """启发式初筛类别（仅供人工选页参考）。"""
    if n_tables >= 1 and text_chars >= 200:
        return "table候选"
    if text_chars < 80 and img_ratio > 0.5:
        return "image_page候选"  # 图片型页：扫描文字/流程图/信息图需人工看图定类
    if text_chars < 300 and n_images >= 1 and img_ratio > 0.25:
        return "图文混排候选"
    if text_chars >= 300:
        return "text候选"
    return "待人工判"


def main():
    rows = []
    for doc_id, (fname, origin, note) in DOCS.items():
        path = RAW / fname
        if not path.exists():
            print(f"[跳过] 找不到 {path}")
            continue
        size_mb = path.stat().st_size / 1024 / 1024
        flag = "" if size_mb <= 20 else "  <<< 超20MB上传限制，需拆分"
        print(f"{doc_id}  {size_mb:6.2f} MB  {fname}{flag}")
        try:
            doc = pymupdf.open(str(path))
        except Exception as e:
            print(f"  [错误] 打开失败: {e}")
            continue
        for pno in range(len(doc)):
            page = doc[pno]
            text = page.get_text("text") or ""
            text_chars = len(text.replace("\n", "").replace(" ", ""))
            n_images = 0
            img_area = 0.0
            try:
                for info in page.get_image_info():
                    bbox = info.get("bbox")
                    if bbox and (bbox[2] - bbox[0]) > 20 and (bbox[3] - bbox[1]) > 20:
                        n_images += 1
                        img_area += (bbox[2] - bbox[0]) * (bbox[3] - bbox[1])
            except Exception:
                pass
            page_area = abs(page.rect)
            img_ratio = round(min(img_area / page_area, 1.0), 3) if page_area else 0.0
            n_tables = 0
            try:
                n_tables = len(page.find_tables().tables)
            except Exception:
                pass
            rows.append({
                "doc_id": doc_id,
                "file": fname,
                "page_no": pno + 1,  # 1 基页码
                "size_mb": round(size_mb, 2),
                "text_chars": text_chars,
                "n_images": n_images,
                "img_area_ratio": img_ratio,
                "n_tables": n_tables,
                "sample_origin": origin,
                "heuristic_class": classify(text_chars, n_images, img_ratio, n_tables),
                "note": note,
            })
        doc.close()

    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    print(f"\n[完成] {len(rows)} 行 -> {OUT}")

    # 汇总
    from collections import Counter
    per_doc = Counter(r["doc_id"] for r in rows)
    print("\n各文档页数:", dict(per_doc))
    img_pages = [r for r in rows if r["heuristic_class"] == "image_page候选"]
    print(f"图片型页候选（无文本层+高图占比）: {len(img_pages)} 页")
    for r in img_pages[:40]:
        print(f"  {r['doc_id']} p{r['page_no']} chars={r['text_chars']} img_ratio={r['img_area_ratio']}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
