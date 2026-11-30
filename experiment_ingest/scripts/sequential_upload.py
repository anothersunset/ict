# -*- coding: utf-8 -*-
"""
串行上传 v2（设计审查后修复版）：
修复1：落地判定改为"按 filename 计数"（旧版用 ES 总数增量，混合队列下误判）；
修复2：幂等——filename 已在该索引有 chunks 则跳过（防重复上传）；
修复3：触发失败自动重试 1 次；
其余：一次一个文件、轮询到落地或超时（420s）、全程日志。
运行： python experiment_ingest/scripts/sequential_upload.py <index> <清单json>
清单： [{"file": 路径, "expect_min_chunks": 1}, ...]
日志： experiment_ingest/sequential_upload.log（追加）
"""
import os
from pathlib import Path
import json
import sys
import time
import datetime

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from platform_uploader import login, BASE, upload_and_process

ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2])
LOG = ROOT / "experiment_ingest" / "sequential_upload.log"


def log(msg):
    line = f"[{datetime.datetime.now().strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def _auth():
    env = {}
    for line in (ROOT / "deployment" / ".env").read_text(encoding="utf-8", errors="ignore").splitlines():
        if "=" in line and not line.startswith("#"):
            k, _, v = line.partition("=")
            env[k.strip()] = v.strip()
    return (env.get("ELASTIC_USER", "elastic"), env.get("ELASTIC_PASSWORD", ""))


def file_chunk_count(index, filename, auth):
    """按 filename 精确计数（落地判定的唯一依据）。"""
    r = requests.post(f"http://localhost:9210/{index}/_count",
                      json={"query": {"term": {"filename": filename}}},
                      auth=auth, timeout=20)
    if r.status_code != 200:
        return -1
    return r.json()["count"]


def main():
    index = sys.argv[1]
    plan = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
    auth = _auth()
    s = None

    log(f"=== 串行上传 v2 {index}：{len(plan)} 个文件 ===")
    results = []
    for item in plan:
        f = Path(item["file"])
        expect = int(item.get("expect_min_chunks", 1))
        before = file_chunk_count(index, f.name, auth)
        if before >= expect:
            log(f"-- {f.name} 已有 {before} chunks，跳过（幂等）")
            results.append({"file": f.name, "skipped": True, "landed": True, "chunks": before})
            continue
        log(f"-- {f.name}（当前 {max(before,0)} chunks）")
        ok_trigger = False
        for attempt in range(2):  # 触发重试 1 次
            if s is None:
                s = login()
            res = upload_and_process([f], index)
            r0 = res[0]
            ok_trigger = r0["upload_ok"] and (r0["process"].get("status") in (200, 201))
            log(f"   attempt{attempt+1} upload={r0['http']} proc={r0['process'].get('status')}")
            if ok_trigger:
                break
            time.sleep(5)
        deadline = time.time() + 420
        after = max(before, 0)
        landed = False
        while time.time() < deadline:
            time.sleep(15)
            after = file_chunk_count(index, f.name, auth)
            if after >= expect:
                landed = True
                break
        note = ""
        if not landed and expect == 1 and after == 0:
            note = "（0 chunks：若为纯图片型文件属预期=E0缺口；否则为处理失败）"
        log(f"   落地={'是' if landed else '否'} {f.name} chunks={after}{note}")
        results.append({"file": f.name, "skipped": False, "triggered": ok_trigger,
                        "landed": landed, "chunks": after, "note": note.strip()})
    ok = sum(1 for r in results if r["landed"])
    log(f"=== 完成：{ok}/{len(results)} 落地 ===")
    print(json.dumps(results, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
