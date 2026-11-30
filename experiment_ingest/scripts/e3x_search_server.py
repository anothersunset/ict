# -*- coding: utf-8 -*-
"""
E3-X 跨模态检索服务（CLIP 本地版）：中文 query → ChineseCLIP 文本向量 → 与页图向量 cosine → 页码定位。
模型：Chinese-CLIP ViT-B/16 本地目录（experiment_ingest/models/chinese-clip/，加载验证通过）
索引：experiment_ingest/e3x_index/clip_index.npz + clip_meta.json（35 页，e3x_clip_index.py 生成）
端点：POST /search {query, top_k} → {results:[{doc_id,page_no,score}]}；GET /health
监听 127.0.0.1:8322（端口即单实例锁）。启动： e3x_venv/Scripts/python.exe e3x_search_server.py
"""
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import sys
import numpy as np
import torch
import warnings
from transformers import ChineseCLIPModel, ChineseCLIPProcessor, BertTokenizer
from pathlib import Path

warnings.filterwarnings("ignore")
ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2])
INDEX = ROOT / "experiment_ingest" / "e3x_index"
MODEL_DIR = ROOT / "experiment_ingest" / "models" / "chinese-clip"
LISTEN = ("127.0.0.1", 8322)


def main():
    model = ChineseCLIPModel.from_pretrained(str(MODEL_DIR))
    model.eval()
    processor = ChineseCLIPProcessor.from_pretrained(str(MODEL_DIR))
    tok = BertTokenizer(vocab_file=str(MODEL_DIR / "vocab.txt"), do_lower_case=True)
    data = np.load(INDEX / "clip_index.npz")
    vecs = data["vecs"]
    metas = json.loads((INDEX / "clip_meta.json").read_text(encoding="utf-8"))
    vmat = vecs / (np.linalg.norm(vecs, axis=1, keepdims=True) + 1e-9)
    print(f"E3-X(CLIP) 索引 {len(metas)} 页 | {vecs.shape[1]} 维", flush=True)

    class H(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def _send(self, code, obj):
            b = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            self._send(200, {"status": "ok", "engine": "chinese-clip-vit-base-16", "pages": len(metas)})

        def do_POST(self):
            if "/search" not in self.path:
                self._send(404, {"error": "path"})
                return
            try:
                n = int(self.headers.get("Content-Length", 0))
                req = json.loads(self.rfile.read(n).decode("utf-8"))
            except Exception as e:
                self._send(400, {"error": str(e)})
                return
            query = (req.get("query") or "").strip()
            top_k = int(req.get("top_k", 5))
            if not query:
                self._send(400, {"error": "empty query"})
                return
            with torch.no_grad():
                inputs = tok(query, return_tensors="pt", padding=True)
                inputs.pop("token_type_ids", None)
                qv = model.get_text_features(**inputs)[0].numpy().astype("float32")
            qv /= (np.linalg.norm(qv) + 1e-9)
            scores = vmat @ qv
            order = np.argsort(-scores)[:top_k]
            self._send(200, {"query": query,
                             "results": [{"doc_id": metas[i]["doc_id"], "page_no": metas[i]["page_no"],
                                          "score": round(float(scores[i]), 4)} for i in order]})

    srv = ThreadingHTTPServer(LISTEN, H)
    print(f"E3-X(CLIP) search server on http://{LISTEN[0]}:{LISTEN[1]}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
