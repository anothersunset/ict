# -*- coding: utf-8 -*-
"""
E3-X 图像索引构建：E3 组目标页逐页渲染 → Chinese-CLIP 图像向量 → 本地索引（npz+json）。
一页一图一元数据（doc_id/page_no/源文件），支持增量（已索引页跳过）。
运行： e3x_venv/Scripts/python.exe experiment_ingest/scripts/build_image_index.py
输出： experiment_ingest/e3x_index/image_index.npz + meta.json
"""
import os
from pathlib import Path
import io
import json
import sys
import datetime

import numpy as np
import fitz
import torch
from PIL import Image
from transformers import CLIPModel, CLIPProcessor

ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2])
OUT = ROOT / "experiment_ingest" / "e3x_index"
DPI = 100
# 模型本地目录（hf-mirror 手动下载，绕开 HF 客户端通道问题）
LOCAL_MODEL = ROOT / "experiment_ingest" / "models" / "chinese-clip"

# E3 组目标页（与 rasterize 同口径：整页扫描图/流程图/信息图页）
JOBS = [
    ("DOC-002", ROOT / "assets/raw/国家基层高血压防治管理指南_2025版.pdf", None),
    ("DOC-004", ROOT / "assets/raw/高血压营养和运动指导原则_2024年版.pdf", [1, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14]),
    ("DOC-005S", ROOT / "assets/raw/synthetic_scan/synthetic_scan_基层指南2025_扫描版.pdf", [4, 5, 6]),
    ("DOC-009", ROOT / "assets/raw/成人高血压食养指南_2023年版_卫健委发布.pdf", [6, 19, 20, 21]),
]


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    print("加载 Chinese-CLIP（本地目录）...", flush=True)
    model = CLIPModel.from_pretrained(str(LOCAL_MODEL))
    processor = CLIPProcessor.from_pretrained(str(LOCAL_MODEL))
    model.eval()

    # 增量：读旧索引
    vecs, metas = [], []
    npz, meta_p = OUT / "image_index.npz", OUT / "meta.json"
    done = set()
    if npz.exists() and meta_p.exists():
        old = np.load(npz)  # 纯 float32 数组，无对象类型，安全
        old_meta = json.loads(meta_p.read_text(encoding="utf-8"))
        vecs = list(old["vecs"])
        metas = old_meta
        done = {(m["doc_id"], m["page_no"]) for m in metas}
        print(f"已有索引 {len(metas)} 页")

    for doc_id, src, pages in JOBS:
        doc = fitz.open(str(src))
        n = len(doc)
        page_list = pages if pages else list(range(1, n + 1))
        for pg in page_list:
            if (doc_id, pg) in done:
                continue
            pix = doc[pg - 1].get_pixmap(dpi=DPI)
            img = Image.open(io.BytesIO(pix.tobytes("jpeg"))).convert("RGB")
            with torch.no_grad():
                inputs = processor(images=img, return_tensors="pt")
                feats = model.get_image_features(**inputs)
                v = feats[0].cpu().numpy().astype("float32")
                v = v / (np.linalg.norm(v) + 1e-9)  # 归一化，cosine=dot
            vecs.append(v)
            metas.append({"doc_id": doc_id, "page_no": pg, "source": str(src)})
            print(f"  indexed {doc_id} P{pg}", flush=True)
        doc.close()

    if not vecs:
        print("无新增页"); return
    np.savez_compressed(npz, vecs=np.stack(vecs))
    meta_p.write_text(json.dumps({
        "metas": metas,
        "model": "OFA-Sys/chinese-clip-vit-base-patch16",
        "built_at": datetime.datetime.now().isoformat(timespec="seconds"),
    }, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[完成] 索引 {len(metas)} 页向量（{vecs[0].shape[0]} 维） -> {npz}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
