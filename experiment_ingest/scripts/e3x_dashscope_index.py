# -*- coding: utf-8 -*-
"""
E3-X 修复版（DashScope 路线）：整页扫描图/流程图页 → multimodal-embedding-v1 图向量 → 本地 npz
→ 文本 query 同模型编码 → cosine 跨模态检索。
前置：适配器 127.0.0.1:8321 存活；deployment/.env 有 DASHSCOPE_API_KEY。
运行： python experiment_ingest/scripts/e3x_dashscope_index.py
输出： experiment_ingest/e3x_index/dash_index.npz + dash_meta.json；并自动跑 4 query 自测
"""
import os
from pathlib import Path
import base64
import io
import json
import sys
import time
import datetime

import numpy as np
import fitz
import requests
from PIL import Image

ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2])
OUT = ROOT / "experiment_ingest" / "e3x_index"
ADAPTER = "http://127.0.0.1:8321/v1/embeddings"  # 白名单：仅本机适配器
DPI = 100

JOBS = [
    ("DOC-002", ROOT / "assets/raw/国家基层高血压防治管理指南_2025版.pdf", None),
    ("DOC-004", ROOT / "assets/raw/高血压营养和运动指导原则_2024年版.pdf", [1, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14]),
    ("DOC-005S", ROOT / "assets/raw/synthetic_scan/synthetic_scan_基层指南2025_扫描版.pdf", [4, 5, 6]),
    ("DOC-009", ROOT / "assets/raw/成人高血压食养指南_2023年版_卫健委发布.pdf", [6, 19, 20, 21]),
]

CASES = [
    ("扫描文字", "基层高血压管理流程对血压测量仪器和测量方式有什么要求？", "DOC-002", 2),
    ("表格", "高血压患者抗阻训练的频率和每组次数是多少？", "DOC-004", 4),
    ("流程图", "难治性高血压的治疗路径应该怎么走？", "DOC-002", 8),
    ("信息图", "成人高血压患者食养原则的五条要点是什么？", "DOC-009", 6),
]


def read_env():
    env = {}
    for line in (ROOT / "deployment" / ".env").read_text(encoding="utf-8", errors="ignore").splitlines():
        if "=" in line and not line.startswith("#"):
            k, _, v = line.partition("=")
            env[k.strip()] = v.strip()
    return env


def embed(contents, env):
    """经适配器批量向量化（contents: [{"image": dataURI} | {"text": str}]）。"""
    s = requests.Session()
    s.trust_env = False
    r = s.post(ADAPTER,
               headers={"Authorization": f"Bearer {env.get('DASHSCOPE_API_KEY', '')}",
                        "Content-Type": "application/json"},
               json={"model": "multimodal-embedding-v1", "input": contents},
               timeout=120)
    r.raise_for_status()
    return [d["embedding"] for d in r.json()["data"]]


def page_data_uri(pdf, page_no, dpi=DPI):
    doc = fitz.open(str(pdf))
    pix = doc[page_no - 1].get_pixmap(dpi=dpi)
    img = Image.open(io.BytesIO(pix.tobytes("jpeg"))).convert("RGB")
    # 适配器侧 DashScope 图片大小限制：长边压缩到 ~1280
    w, h = img.size
    scale = min(1.0, 1280 / max(w, h))
    if scale < 1.0:
        img = img.resize((int(w * scale), int(h * scale)))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=75)
    doc.close()
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    env = read_env()
    assert env.get("DASHSCOPE_API_KEY"), ".env 缺 DASHSCOPE_API_KEY"

    npz, meta_p = OUT / "dash_index.npz", OUT / "dash_meta.json"
    vecs, metas = [], []
    if npz.exists() and meta_p.exists():
        vecs = list(np.load(npz)["vecs"])
        metas = json.loads(meta_p.read_text(encoding="utf-8"))
        print(f"已有索引 {len(metas)} 页（增量模式）")

    done = {(m["doc_id"], m["page_no"]) for m in metas}
    todo = []
    for doc_id, src, pages in JOBS:
        doc = fitz.open(str(src))
        n = len(doc)
        page_list = pages if pages else list(range(1, n + 1))
        doc.close()
        for pg in page_list:
            if (doc_id, pg) not in done:
                todo.append((doc_id, src, pg))

    print(f"待索引 {len(todo)} 页（已索引 {len(metas)}）", flush=True)
    for doc_id, src, pg in todo:
        try:
            uri = page_data_uri(src, pg)
        except Exception as e:
            print(f"  渲染失败 {doc_id} P{pg}: {str(e)[:60]}", flush=True)
            continue
        try:
            embs = embed([{"image": uri}], env)  # DashScope 图像 batch 仅允许 1
            v = np.array(embs[0], dtype="float32")
            vecs.append(v)
            metas.append({"doc_id": doc_id, "page_no": pg})
            print(f"  indexed {doc_id} P{pg}", flush=True)
            np.savez_compressed(npz, vecs=np.stack(vecs))
            meta_p.write_text(json.dumps(metas, ensure_ascii=False, indent=1), encoding="utf-8")
            time.sleep(1)
        except Exception as e:
            print(f"  向量化失败 {doc_id} P{pg}: {str(e)[:80]}", flush=True)
            time.sleep(5)

    if not vecs:
        print("无向量"); return

    # 自测
    mat = np.stack(vecs)
    mat = mat / (np.linalg.norm(mat, axis=1, keepdims=True) + 1e-9)
    hit = 0
    print("\n=== 自测（4 query 跨模态召回）===")
    for tag, query, doc, page in CASES:
        qv = np.array(embed([{"text": query}], env)[0], dtype="float32")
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
    print(f"\nE3-X(DashScope) 试点召回: {hit}/{len(CASES)} | 索引共 {len(metas)} 页")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
