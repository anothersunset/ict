# -*- coding: utf-8 -*-
"""
CLIP 模型下载（4 段并行 + 断点续传 + 双源交替）。
运行： e3x_venv/Scripts/python.exe experiment_ingest/scripts/clip_fetch.py
输出： experiment_ingest/models/chinese-clip/{config.json,preprocessor_config.json,vocab.txt,clip_part_0..3.bin}
"""
import os
from pathlib import Path
import sys
import time
import requests

DIR = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2]) / "experiment_ingest/models/chinese-clip"
RUNS_DIR = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2]) / "experiment_ingest/runs"
TOTAL = 753177983
N_SEG = 4
ALLOWED_HOSTS = {"hf-mirror.com", "huggingface.co"}
MODEL_URL_TEMPLATE = "https://{host}/OFA-Sys/chinese-clip-vit-base-patch16/resolve/main/pytorch_model.bin"
PART_FILES = {
    0: DIR / "clip_part_0.bin",
    1: DIR / "clip_part_1.bin",
    2: DIR / "clip_part_2.bin",
    3: DIR / "clip_part_3.bin",
}
SMALL_FILES = ["config.json", "preprocessor_config.json", "vocab.txt"]


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def check_url(url):
    from urllib.parse import urlparse
    p = urlparse(url)
    if p.scheme != "https" or p.hostname not in ALLOWED_HOSTS:
        raise ValueError(f"外呼地址不在白名单：{url}")
    return url


def fetch_range(i, start, end, host, use_proxy):
    url = MODEL_URL_TEMPLATE.format(host=host)
    check_url(url)
    out_path = PART_FILES[i]
    have = out_path.stat().st_size if out_path.exists() else 0
    headers = {"Range": f"bytes={start + have}-{end}"}
    sess = requests.Session()
    sess.trust_env = False
    if use_proxy:
        sess.proxies = {"http": "http://127.0.0.1:7890", "https": "http://127.0.0.1:7890"}
    with sess.get(url, headers=headers, stream=True, timeout=(20, 120),
                  allow_redirects=True) as r:
        r.raise_for_status()
        with out_path.open("ab") as f:
            for chunk in r.iter_content(chunk_size=1 << 18):
                if chunk:
                    f.write(chunk)
    return out_path.stat().st_size - have


def seg_range(i):
    per = TOTAL // N_SEG
    start = i * per
    end = TOTAL - 1 if i == N_SEG - 1 else start + per - 1
    return start, end


def main():
    DIR.mkdir(parents=True, exist_ok=True)
    for fn in SMALL_FILES:
        out = DIR / fn
        if not out.exists() or out.stat().st_size < 20:
            url = check_url(f"https://hf-mirror.com/OFA-Sys/chinese-clip-vit-base-patch16/resolve/main/{fn}")
            sess = requests.Session()
            sess.trust_env = False
            r = sess.get(url, timeout=60)
            if r.status_code == 200 and len(r.content) > 20:
                out.write_bytes(r.content)
    log("小文件就绪: " + ", ".join(f"{fn}={(DIR / fn).stat().st_size}B" for fn in SMALL_FILES))

    deadline = time.time() + 60 * 60
    use_proxy = False
    while time.time() < deadline:
        pending = []
        for i in range(N_SEG):
            a, b = seg_range(i)
            part = PART_FILES[i]
            have = part.stat().st_size if part.exists() else 0
            if have < b - a + 1:
                pending.append(i)
        if not pending:
            break
        host = "huggingface.co" if use_proxy else "hf-mirror.com"
        log(f"待下段 {pending}（源：{host}）")
        for i in pending:
            a, b = seg_range(i)
            try:
                got = fetch_range(i, a, b, host, use_proxy)
                log(f"  段{i} +{got}B")
            except Exception as e:
                log(f"  段{i} 失败: {str(e)[:100]}")
        time.sleep(5)
        use_proxy = not use_proxy
    else:
        log("下载超时 60 分钟")
        sys.exit(2)

    total = sum(PART_FILES[i].stat().st_size for i in range(N_SEG))
    log(f"4 段合计 {total}/{TOTAL}")
    if total != TOTAL:
        log("段大小不齐")
        sys.exit(3)
    log("下载完成（拼装与验证见 verify_clip.py）")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
