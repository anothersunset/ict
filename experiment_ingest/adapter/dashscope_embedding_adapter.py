# -*- coding: utf-8 -*-
"""
DashScope 多模态向量适配器：把 OpenAI 兼容的 /v1/embeddings 请求翻译成
DashScope 原生 multimodal-embedding 调用，供 Nexent（只会 OpenAI 兼容）接入
multimodal-embedding-v1（该模型被阿里云排除在 compatible-mode 之外，实测 2026-11-17）。

用法： python dashscope_embedding_adapter.py
      （API Key 由调用方 Authorization 头透传，适配器不存密钥）
监听： 127.0.0.1:8321（固定端口即单实例锁，重复启动会端口冲突退出）
接口： POST /v1/embeddings 或 /embeddings
      入参 {"model":"multimodal-embedding-v1","input": "文本" | ["文本"| "data:image/...;base64,..." , ...]}
      出参 OpenAI 格式 {"object":"list","data":[{"object":"embedding","index":i,"embedding":[...]}]}
      GET  /v1/models -> 模型列表（供连通性探测）
日志： 同目录 adapter.log（pathlib 追加写）
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import sys
import urllib.request
from pathlib import Path
from datetime import datetime

LISTEN = ("127.0.0.1", 8321)
UPSTREAM = "https://dashscope.aliyuncs.com/api/v1/services/embeddings/multimodal-embedding/multimodal-embedding"
DEFAULT_MODEL = "multimodal-embedding-v1"
LOG = Path(__file__).resolve().parent / "adapter.log"

# 境内直连：禁用环境代理（等价 requests 的 trust_env=False）
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def log(msg):
    line = f"[{datetime.now().strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    try:
        with LOG.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def call_upstream(auth_header, contents, model):
    """调 DashScope 原生多模态向量端点，返回 (dict|None, err_str|None)。"""
    body = json.dumps({"model": model, "input": {"contents": contents}}).encode("utf-8")
    req = urllib.request.Request(UPSTREAM, data=body, method="POST")
    req.add_header("Authorization", auth_header or "")
    req.add_header("Content-Type", "application/json")
    try:
        with OPENER.open(req, timeout=60) as resp:
            return json.loads(resp.read().decode("utf-8")), None
    except urllib.error.HTTPError as e:
        try:
            detail = e.read().decode("utf-8")[:300]
        except Exception:
            detail = ""
        return None, f"upstream HTTP {e.code}: {detail}"
    except Exception as e:
        return None, f"upstream error: {e}"


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, payload):
        data = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt, *args):  # 静默默认 stderr 行，统一走 log()
        pass

    def do_GET(self):
        if "/models" in self.path:
            self._send(200, {"object": "list", "data": [
                {"id": DEFAULT_MODEL, "object": "model", "owned_by": "dashscope"}]})
        else:
            self._send(200, {"status": "ok", "service": "dashscope-embedding-adapter"})

    def _read_body(self):
        """读请求体：兼容 Content-Length 与 chunked 两种传输（httpx/openai SDK 常用 chunked）。"""
        te = (self.headers.get("Transfer-Encoding") or "").lower()
        if "chunked" in te:
            data = b""
            while True:
                size_line = self.rfile.readline().strip()
                size = int(size_line.split(b";")[0], 16)
                if size == 0:
                    self.rfile.readline()
                    break
                data += self.rfile.read(size)
                self.rfile.read(2)
            return data
        length = int(self.headers.get("Content-Length", 0) or 0)
        return self.rfile.read(length) if length else b""

    def do_POST(self):
        # 探活：POST /v1 或根路径直接 200（Nexent 连通性检测会打 base 路径）
        if not self.path.endswith("/embeddings"):
            log(f"POST probe path {self.path} -> 200")
            self._send(200, {"object": "list", "data": [], "probe": True})
            return
        raw = b""
        try:
            raw = self._read_body()
            req = json.loads(raw.decode("utf-8"))
        except Exception as e:
            log(f"POST bad body ({len(raw)} bytes): {e}")
            self._send(400, {"error": {"message": f"bad json: {e}"}})
            return

        model = req.get("model") or DEFAULT_MODEL
        inp = req.get("input")
        if isinstance(inp, str):
            items = [inp]
        elif isinstance(inp, list):
            items = inp
        else:
            log(f"POST bad input type={type(inp).__name__} model={model}")
            self._send(400, {"error": {"message": "input must be string or array"}})
            return

        # 一次 contents 调用可带多条；兼容字符串与 OpenAI 多模态 dict 两种元素格式
        contents = []
        for item in items:
            text_part = None
            image_part = None
            if isinstance(item, str):
                if item.startswith("data:image/"):
                    image_part = item
                else:
                    text_part = item
            elif isinstance(item, dict):
                # 兼容 {"image"/"image"/"url": dataURI}、{"image_url":{"url":...}}、{"text":...}、{"type":...}
                img = item.get("image") or item.get("url")
                iu = item.get("image_url")
                if isinstance(iu, dict):
                    img = img or iu.get("url")
                text_part = item.get("text")
                if isinstance(img, str) and img:
                    image_part = img
                    text_part = None if not text_part else text_part
            else:
                log(f"POST bad input item type={type(item).__name__}")
                self._send(400, {"error": {"message": "unsupported input item"}})
                return
            if image_part:
                contents.append({"image": image_part})
                if text_part:
                    contents.append({"text": text_part})
            elif text_part:
                contents.append({"text": text_part})
            else:
                log(f"POST input item with no text/image field: {str(item)[:80]}")
                self._send(400, {"error": {"message": "input item has no text/image"}})
                return

        auth = self.headers.get("Authorization", "")
        result, err = call_upstream(auth, contents, model)
        if err:
            log(f"FAIL model={model} n={len(contents)} err={err}")
            self._send(502, {"error": {"message": err}})
            return

        embeddings = result.get("output", {}).get("embeddings", [])
        data = []
        for i, item in enumerate(embeddings):
            data.append({"object": "embedding", "index": i,
                         "embedding": item.get("embedding", [])})
        usage = result.get("usage", {})
        log(f"OK model={model} n={len(contents)} dims={len(data[0]['embedding']) if data else 0}")
        self._send(200, {"object": "list", "model": model, "data": data, "usage": usage})


def main():
    srv = ThreadingHTTPServer(LISTEN, Handler)
    log(f"adapter listening on http://{LISTEN[0]}:{LISTEN[1]}  upstream={UPSTREAM}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
