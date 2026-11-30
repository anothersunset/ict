# -*- coding: utf-8 -*-
"""
E3-X CLIP 版索引：E3 组目标页逐页渲染 → ChineseCLIP 图向量 → e3x_index/clip_index.npz
+ 自测 4 query 跨模态召回（与 DashScope 版同题对比）。
运行： e3x_venv/Scripts/python.exe experiment_ingest/scripts/e3x_clip_index.py
"""
import os
from pathlib import Path
import io
import json
import sys
import numpy as np
import fitz
import torch
import warnings
from PIL import Image

warnings.filterwarnings("ignore")
ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2])
OUT = ROOT / "experiment_ingest" / "e3x_index"
MODEL_DIR = ROOT / "experiment_ingest" / "models" / "chinese-clip"
DPI = 100

JOBS = [
    ("DOC-002", ROOT / "assets/raw/国家基层高血压防治管理指南_2025版.pdf", None),
    ("DOC-004", ROOT / "assets/raw/高血压营养和运动指导原则_2024年版.pdf", [1, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14]),
    ("DOC-005S", ROOT / "assets/raw/synthetic_scan/synthetic_scan_基层指南2025_扫描版.pdf", [2, 4, 5, 6, 8, 9, 10, 13]),
    ("DOC-009", ROOT / "assets/raw/成人高血压食养指南_2023年版_卫健委发布.pdf", [6, 19, 20, 21, 23, 24, 25]),
    # 2026-11-19 公平性补齐：评测集 40 页全覆盖（此前仅 35 页，缺 21 页）
    ("DOC-003S", ROOT / "assets/raw/synthetic_scan/synthetic_scan_WS_T_872_扫描版.pdf", [3, 4, 5, 6]),
    ("DOC-001", ROOT / "assets/raw/中国高血压防治指南_2024年修订版.pdf", [9, 11, 14, 24, 29, 53, 68]),
    ("DOC-003", ROOT / "assets/raw/WS_T_872-2025_基层医疗卫生机构高血压防治管理标准.pdf", [4, 6]),
    ("DOC-010", ROOT / "assets/raw/中国高血压患者教育指南_2014_中华医学会.pdf", [10, 27]),
    ("DOC-006", ROOT / "assets/raw/真实样本_界首市高血压服药研究_ChinaXiv.pdf", [6]),
]
CASES = [
    ("扫描文字", "基层高血压管理流程对血压测量仪器和测量方式有什么要求？", "DOC-002", 2),
    ("表格", "高血压患者抗阻训练的频率和每组次数是多少？", "DOC-004", 4),
    ("流程图", "难治性高血压的治疗路径应该怎么走？", "DOC-002", 8),
    ("信息图", "成人高血压患者食养原则的五条要点是什么？", "DOC-009", 6),
]


def main():
    from transformers import ChineseCLIPModel, ChineseCLIPProcessor, BertTokenizer
    model = ChineseCLIPModel.from_pretrained(str(MODEL_DIR))
    model.eval()
    processor = ChineseCLIPProcessor.from_pretrained(str(MODEL_DIR))
    tok = BertTokenizer(vocab_file=str(MODEL_DIR / "vocab.txt"), do_lower_case=True)

    npz, meta_p = OUT / "clip_index.npz", OUT / "clip_meta.json"
    vecs, metas = [], []
    if npz.exists() and meta_p.exists():
        vecs = list(np.load(npz)["vecs"])
        metas = json.loads(meta_p.read_text(encoding="utf-8"))
        print(f"已有索引 {len(metas)} 页")

    done = {(m["doc_id"], m["page_no"]) for m in metas}
    for doc_id, src, pages in JOBS:
        doc = fitz.open(str(src))
        n = len(doc)
        page_list = pages if pages else list(range(1, n + 1))
        doc.close()
        for pg in page_list:
            if (doc_id, pg) in done:
                continue
            doc = fitz.open(str(src))
            pix = doc[pg - 1].get_pixmap(dpi=DPI)
            doc.close()
            img = Image.open(io.BytesIO(pix.tobytes("jpeg"))).convert("RGB")
            with torch.no_grad():
                inputs = processor(images=img, return_tensors="pt")
                v = model.get_image_features(**inputs)[0].numpy().astype("float32")
                v /= (np.linalg.norm(v) + 1e-9)
            vecs.append(v)
            metas.append({"doc_id": doc_id, "page_no": pg})
            print(f"  indexed {doc_id} P{pg}", flush=True)
            if len(vecs) % 8 == 0:
                np.savez_compressed(npz, vecs=np.stack(vecs))
                meta_p.write_text(json.dumps(metas, ensure_ascii=False, indent=1), encoding="utf-8")

    np.savez_compressed(npz, vecs=np.stack(vecs))
    meta_p.write_text(json.dumps(metas, ensure_ascii=False, indent=1), encoding="utf-8")
    mat = np.stack(vecs)
    mat = mat / (np.linalg.norm(mat, axis=1, keepdims=True) + 1e-9)

    hit = 0
    print("\n=== 自测（4 query，与 DashScope 版同题）===")
    for tag, query, doc, page in CASES:
        with torch.no_grad():
            inputs = tok(query, return_tensors="pt", padding=True)
            inputs.pop("token_type_ids", None)
            qv = model.get_text_features(**inputs)[0].numpy().astype("float32")
        qv /= (np.linalg.norm(qv) + 1e-9)
        scores = mat @ qv
        order = np.argsort(-scores)[:5]
        rank = 0
        detail = []
        for k, idx in enumerate(order):
            m = metas[idx]
            is_hit = m["doc_id"] == doc and m["page_no"] == page
            detail.append(f"{k+1}:{m['doc_id']}P{m['page_no']}({scores[idx]:.3f}){'HIT' if is_hit else ''}")
            if is_hit and not rank:
                rank = k + 1
        if rank:
            hit += 1
        print(f"[{'OK' if rank else 'MISS'}] {tag} gold={doc}#P{page} rank={rank}  {' '.join(detail)}", flush=True)
    print(f"\nE3-X(CLIP) 试点召回: {hit}/{len(CASES)} | 索引 {len(metas)} 页 | 对比 DashScope 版 1/4")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
