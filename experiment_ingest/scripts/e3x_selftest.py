# -*- coding: utf-8 -*-
"""
E3-X 自测（进程内版）：4 个试点 query 验证跨模态召回，逻辑与检索服务一致。
运行： e3x_venv/Scripts/python.exe experiment_ingest/scripts/e3x_selftest.py
"""
import os
from pathlib import Path
import json
import sys

import numpy as np
import torch
from transformers import CLIPModel, CLIPProcessor

ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2])
INDEX = ROOT / "experiment_ingest" / "e3x_index"

CASES = [
    ("扫描文字", "基层高血压管理流程对血压测量仪器和测量方式有什么要求？", "DOC-002", 2),
    ("表格", "高血压患者抗阻训练的频率和每组次数是多少？", "DOC-004", 4),
    ("流程图", "难治性高血压的治疗路径应该怎么走？", "DOC-002", 8),
    ("信息图", "成人高血压患者食养原则的五条要点是什么？", "DOC-009", 6),
]


def main():
    model = CLIPModel.from_pretrained("OFA-Sys/chinese-clip-vit-base-patch16")
    processor = CLIPProcessor.from_pretrained("OFA-Sys/chinese-clip-vit-base-patch16")
    model.eval()
    data = np.load(INDEX / "image_index.npz")
    vecs = data["vecs"]
    metas = json.loads((INDEX / "meta.json").read_text(encoding="utf-8"))["metas"]
    vmat = vecs / (np.linalg.norm(vecs, axis=1, keepdims=True) + 1e-9)

    hit = 0
    for tag, query, doc, page in CASES:
        with torch.no_grad():
            inputs = processor(text=query, return_tensors="pt", padding=True)
            feats = model.get_text_features(**inputs)
            qv = feats[0].cpu().numpy().astype("float32")
        qv /= (np.linalg.norm(qv) + 1e-9)
        scores = vmat @ qv
        order = np.argsort(-scores)[:5]
        rank = 0
        detail = []
        for i, idx in enumerate(order):
            m = metas[idx]
            is_hit = m["doc_id"] == doc and m["page_no"] == page
            detail.append(f"{i+1}:{m['doc_id']}P{m['page_no']}({scores[idx]:.3f}){'HIT' if is_hit else ''}")
            if is_hit and not rank:
                rank = i + 1
        status = "✓" if rank else "✗"
        if rank:
            hit += 1
        print(f"[{status}] {tag} gold={doc}#P{page} hit_rank={rank}  {' '.join(detail)}", flush=True)
    print(f"E3-X 试点跨模态召回：{hit}/{len(CASES)}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
