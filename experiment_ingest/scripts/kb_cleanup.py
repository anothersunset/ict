# -*- coding: utf-8 -*-
"""
KB-B 旧代 chunk 清理（delete_by_query，不自动运行）：
删除含旧版溯源标题【溯源 但不含 E2M-v2 版本号标记的 chunk（即 v1 代）。
用法（人工确认后执行）：
  python experiment_ingest/scripts/kb_cleanup.py 30-7df8... --apply   # 加 --apply 才真删，缺省仅预览计数
"""
import os
from pathlib import Path
import sys
import requests

ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2])


def auth():
    env = {}
    for line in (ROOT / "deployment" / ".env").read_text(encoding="utf-8", errors="ignore").splitlines():
        if "=" in line and not line.startswith("#"):
            k, _, v = line.partition("=")
            env[k.strip()] = v.strip()
    return (env.get("ELASTIC_USER", "elastic"), env.get("ELASTIC_PASSWORD", ""))


def main():
    index = sys.argv[1]
    apply = "--apply" in sys.argv
    body = {"query": {"bool": {
        "must": [{"match_phrase": {"content": "【溯源 "}}],
        "must_not": [{"match_phrase": {"content": "E2M-v2"}}]}}}
    r = requests.post(f"http://localhost:9210/{index}/_count", json=body, auth=auth(), timeout=30)
    print("待删除 v1 代 chunks:", r.json().get("count"))
    if apply:
        r2 = requests.post(f"http://localhost:9210/{index}/_delete_by_query?conflicts=proceed&refresh=true",
                           json=body, auth=auth(), timeout=120)
        print("删除结果:", r2.status_code, r2.json().get("deleted"))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
