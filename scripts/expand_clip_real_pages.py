#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
增量扩展 Chinese-CLIP 跨模态视觉页向量库（scripts/expand_clip_real_pages.py）。

在完整保留现有 59 页索引基础上，为 26 份真实扩展 PDF 的关键流程图/红头扫描件/核心图表页
补充 ViT-B/16 图像嵌入至 experiment_ingest/e3x_index/clip_index.npz + clip_meta.json，
并现场自测图文跨模态检索召回。
"""
from __future__ import annotations

import io
import json
import os
import sys
import warnings
from pathlib import Path
from typing import List, Tuple

import fitz
import numpy as np
import torch
from PIL import Image

warnings.filterwarnings("ignore")

ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parent.parent)
OUT = ROOT / "experiment_ingest" / "e3x_index"
MODEL_DIR = ROOT / "experiment_ingest" / "models" / "chinese-clip"
DPI = 100

REAL_CLIP_JOBS: List[Tuple[str, Path, List[int]]] = [
    ("SRC-034", ROOT / "assets/raw/中国血脂管理指南基层版_2024.pdf", list(range(1, 9))),
    ("SRC-024", ROOT / "assets/raw/原发性骨质疏松症诊疗指南_2022.pdf", [1, 6, 8, 16, 18]),
    ("SRC-045", ROOT / "assets/raw/代谢相关非酒精性脂肪性肝病防治指南_2024.pdf", list(range(1, 9))),
    ("SRC-048", ROOT / "assets/raw/地方基本公卫慢病考核方案_通化县_2023.pdf", [1, 7]),
    ("SRC-049", ROOT / "assets/raw/地方基本公卫慢病考核_通许县_2023.pdf", [1, 2]),
    ("SRC-037", ROOT / "assets/raw/慢性阻塞性肺疾病基层诊疗与管理指南_2024.pdf", [3, 5]),
    ("SRC-046", ROOT / "assets/raw/中国慢性肾脏病早期评价与管理指南_2023.pdf", [4, 6]),
    ("SRC-032", ROOT / "assets/raw/中国糖尿病防治指南_2024.pdf", [12, 20]),
]


def main() -> None:
    from transformers import BertTokenizer, ChineseCLIPModel, ChineseCLIPProcessor

    model = ChineseCLIPModel.from_pretrained(str(MODEL_DIR))
    model.eval()
    processor = ChineseCLIPProcessor.from_pretrained(str(MODEL_DIR))
    tok = BertTokenizer(vocab_file=str(MODEL_DIR / "vocab.txt"), do_lower_case=True)

    npz, meta_p = OUT / "clip_index.npz", OUT / "clip_meta.json"
    vecs = list(np.load(npz)["vecs"]) if npz.exists() else []
    metas = json.loads(meta_p.read_text(encoding="utf-8")) if meta_p.exists() else []
    base_n = len(metas)
    print(f"Loaded existing CLIP index: {base_n} pages", flush=True)

    done = {(m["doc_id"], int(m["page_no"])) for m in metas}
    added = 0
    for doc_id, pdf_path, pages in REAL_CLIP_JOBS:
        if not pdf_path.exists():
            raise FileNotFoundError(f"Missing PDF for CLIP: {pdf_path}")
        doc = fitz.open(str(pdf_path))
        for pg in pages:
            if pg < 1 or pg > len(doc):
                continue
            if (doc_id, pg) in done:
                continue
            pix = doc[pg - 1].get_pixmap(dpi=DPI)
            img = Image.open(io.BytesIO(pix.tobytes("jpeg"))).convert("RGB")
            with torch.no_grad():
                inputs = processor(images=img, return_tensors="pt")
                v = model.get_image_features(**inputs)[0].numpy().astype("float32")
                v /= float(np.linalg.norm(v)) + 1e-9
            vecs.append(v)
            metas.append({"doc_id": doc_id, "page_no": pg})
            done.add((doc_id, pg))
            added += 1
            print(f"  indexed {doc_id} P{pg}", flush=True)
        doc.close()

    mat = np.stack(vecs)
    np.savez_compressed(str(npz), vecs=mat)
    meta_p.write_text(json.dumps(metas, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"CLIP_EXPAND_OK: base={base_n} added={added} total={len(metas)}", flush=True)

    vnorm = mat / (np.linalg.norm(mat, axis=1, keepdims=True) + 1e-9)
    for q in (
        "ASCVD 风险评估流程图 血脂基层版",
        "代谢相关脂肪性肝病防治指南 流程图",
        "原发性骨质疏松症诊疗指南 2022 骨折筛查",
    ):
        with torch.no_grad():
            inputs = tok(q, return_tensors="pt", padding=True)
            inputs.pop("token_type_ids", None)
            qv = model.get_text_features(**inputs)[0].numpy().astype("float32")
        qv /= float(np.linalg.norm(qv)) + 1e-9
        scores = vnorm @ qv
        top5 = np.argsort(-scores)[:5]
        hits = [f"{metas[i]['doc_id']}#P{metas[i]['page_no']}({scores[i]:.3f})" for i in top5]
        print(f"  QUERY[{q}] -> {' '.join(hits)}", flush=True)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    main()
