#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
增量扩展 Chinese-CLIP 跨模态视觉页向量库（scripts/expand_clip_cat4_cat6_pages.py）。

在完整保留现有 90 页索引基础上，为第 4 类（恶性肿瘤）与第 6 类（神经与精神疾病）
权威 PDF 的核心流程图/筛查表格/量表与血压评估页补充 ViT-B/16 图像嵌入，
并现场验证图文跨模态检索召回。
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

CAT46_CLIP_JOBS: List[Tuple[str, Path, List[int]]] = [
    ("SRC-050", ROOT / "assets/raw/原发性肺癌诊疗指南_2022.pdf", [1, 2]),
    ("SRC-051", ROOT / "assets/raw/中国肺癌免疫治疗规范化应用指南_2024.pdf", [1, 6]),
    ("SRC-056", ROOT / "assets/raw/原发性肝癌诊疗指南_2024.pdf", [1, 4]),
    ("SRC-057", ROOT / "assets/raw/恶性肿瘤患者营养治疗指南_2024.pdf", [1, 22, 34]),
    ("SRC-058", ROOT / "assets/raw/中国消化道肿瘤免疫治疗不良反应专家共识_2023.pdf", [1, 4]),
    ("SRC-061", ROOT / "assets/raw/阿尔茨海默病源性轻度认知障碍诊疗中国专家共识_2024.pdf", [1, 3]),
    ("SRC-062", ROOT / "assets/raw/中国帕金森病治疗指南_第五版.pdf", [1, 4]),
    ("SRC-063", ROOT / "assets/raw/帕金森病血压管理专家共识_第二版.pdf", [1, 3]),
    ("SRC-066", ROOT / "assets/raw/抑郁症基层诊疗指南_2021.pdf", [1, 4]),
    ("SRC-068", ROOT / "assets/raw/精神障碍诊疗规范_2020.pdf", [1, 12]),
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
    for doc_id, pdf_path, pages in CAT46_CLIP_JOBS:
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
    print(f"CLIP_EXPAND_CAT46_OK: base={base_n} added={added} total={len(metas)}", flush=True)

    vnorm = mat / (np.linalg.norm(mat, axis=1, keepdims=True) + 1e-9)
    for q in (
        "原发性肝癌诊疗指南 2024",
        "恶性肿瘤患者营养治疗指南 CSCO",
        "帕金森病血压管理 专家共识",
        "阿尔茨海默病 轻度认知障碍 2024",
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
