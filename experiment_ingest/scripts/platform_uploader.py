# -*- coding: utf-8 -*-
"""
平台知识库上传模块：requests 会话登录 → /api/file/upload → /api/file/process。
复用工程 kb_auto_ingest.py 验证过的 API 路径；trust_env=False（境内直连）。
凭据从 deployment/.env 读取（PLATFORM_EMAIL / PLATFORM_PASSWORD），不入源码。
供 e2_pipeline / 批量上传脚本 import 使用。
"""
import os
import time
from pathlib import Path

import requests

ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2])
BASE = "http://localhost:3000"

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PDF_MIME = "application/pdf"


def _read_env():
    env = {}
    p = ROOT / "deployment" / ".env"
    for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if "=" in line and not line.startswith("#"):
            k, _, v = line.partition("=")
            env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def login():
    env = _read_env()
    email = env.get("PLATFORM_EMAIL", "tenantadmin@nexent.com")
    pwd = env.get("PLATFORM_PASSWORD", "")
    if not pwd:
        raise RuntimeError("deployment/.env 缺 PLATFORM_PASSWORD，拒绝使用硬编码凭据")
    s = requests.Session()
    s.trust_env = False
    r = s.post(BASE + "/api/user/signin", json={"email": email, "password": pwd}, timeout=30)
    r.raise_for_status()
    return s


def upload_and_process(files, index_name, chunking="basic"):
    """files: [Path]；返回每文件上传与处理触发结果。"""
    s = login()
    out = []
    for f in files:
        f = Path(f)
        mime = DOCX_MIME if f.suffix.lower() == ".docx" else PDF_MIME
        r = s.post(BASE + "/api/file/upload",
                   files=[("file", (f.name, f.read_bytes(), mime))],
                   data={"destination": "minio", "folder": "knowledge_base", "index_name": index_name},
                   timeout=300)
        up_ok = r.status_code == 200
        try:
            payload = r.json()
        except Exception:
            payload = {"raw": r.text[:200]}
        rec = (payload.get("file_records") or [{}])[0]
        path_or_url = rec.get("object_name") or rec.get("path_or_url") or \
            (payload.get("uploaded_file_paths") or [""])[0]
        proc = {"triggered": False, "status": None}
        if up_ok and path_or_url:
            tok = next((c.value for c in s.cookies if c.name == "nexent_access_token"), "")
            try:
                pr = s.post(BASE + "/api/file/process",
                            json={"files": [{"path_or_url": path_or_url, "filename": f.name}],
                                  "index_name": index_name, "destination": "minio",
                                  "chunking_strategy": chunking},
                            headers={"Authorization": "Bearer " + tok}, timeout=300)
                proc = {"triggered": pr.status_code == 200, "status": pr.status_code,
                        "resp": pr.text[:200]}
            except Exception as e:
                proc = {"triggered": False, "err": str(e)[:120]}
            time.sleep(1)
        out.append({"file": f.name, "upload_ok": up_ok, "http": r.status_code,
                    "path_or_url": path_or_url, "process": proc})
    return out


def poll_index_ready(index_name, expect_files, max_wait=900, es_auth=("elastic", "nexent@2025")):
    """轮询 ES：chunk 总数稳定且 filename 去重数达标。注意 ES 密码同样从 .env 读。"""
    env = _read_env()
    auth = (env.get("ELASTIC_USER", "elastic"), env.get("ELASTIC_PASSWORD", ""))
    deadline = time.time() + max_wait
    last_count = -1
    stable = 0
    while time.time() < deadline:
        r = requests.get(f"http://localhost:9210/{index_name}/_search",
                         params={"size": 0}, auth=auth, timeout=15)
        r.raise_for_status()
        total = r.json()["hits"]["total"]["value"]
        if total == last_count and total > 0:
            stable += 1
        else:
            stable = 0
        last_count = total
        r2 = requests.post(f"http://localhost:9210/{index_name}/_search",
                           json={"size": 0, "aggs": {"fs": {"cardinality": {"field": "filename"}}}},
                           auth=auth, timeout=15)
        n_files = r2.json()["aggregations"]["fs"]["value"] if r2.status_code == 200 else -1
        if stable >= 2 and n_files >= expect_files:
            return {"ready": True, "chunks": total, "files": n_files}
        time.sleep(10)
    return {"ready": False, "chunks": last_count, "files": -1}
