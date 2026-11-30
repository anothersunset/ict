# -*- coding: utf-8 -*-
"""
模型文件收尾：监控 4 段并行下载完成 → 校验各段大小 → 合并 → 校验总大小。
循环等待直到全部段到位（或 90 分钟超时）。
运行： python finish_model_download.py   （任意 python 即可，纯标准库）
"""
from pathlib import Path
import sys
import time
import os

DIR = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2]) / "experiment_ingest/models/chinese-clip"
FINAL = DIR / "pytorch_model.bin"
TOTAL = 399744175
# 段边界（与启动时一致：CUR=58155700, 每 85397118）
SEGMENTS = [
    (58155700, 143552817, "part_0.bin"),
    (143552818, 228949935, "part_1.bin"),
    (228949936, 314347053, "part_2.bin"),
    (314347054, TOTAL - 1, "part_3.bin"),
]


def main():
    deadline = time.time() + 90 * 60
    while time.time() < deadline:
        sizes = []
        ok = True
        for s, e, name in SEGMENTS:
            p = DIR / name
            sz = p.stat().st_size if p.exists() else 0
            sizes.append((name, sz, e - s + 1))
            if sz < e - s + 1:
                ok = False
        status = " ".join(f"{n}:{sz}/{exp}" for n, sz, exp in sizes)
        print(f"[{time.strftime('%H:%M:%S')}] {status}", flush=True)
        if ok:
            break
        time.sleep(60)
    else:
        print("超时退出"); sys.exit(2)

    # 合并：已有前缀 + 4 段（按序追加）
    base = SEGMENTS[0][0]  # 58155700（断点前已下载的字节数）
    with open(FINAL, "r+b") as out:
        out.seek(base)
        for s, e, name in SEGMENTS:
            p = DIR / name
            expected = e - s + 1
            actual = p.stat().st_size
            if actual != expected:
                # 尾段可能多下 1-2 字节或 HTTP 截断，按实际写入但告警
                print(f"WARN {name}: {actual} != {expected}")
            data = p.read_bytes()
            out.write(data[:expected] if actual >= expected else data)
    final_size = FINAL.stat().st_size
    print(f"合并完成: {final_size} / {TOTAL}")
    if final_size >= TOTAL:
        # 截断到精确大小（若尾部冗余）
        if final_size > TOTAL:
            with open(FINAL, "r+b") as f:
                f.truncate(TOTAL)
        for _, _, name in SEGMENTS:
            (DIR / name).unlink()
        print("OK: 模型文件就绪", FINAL)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
