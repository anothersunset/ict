# -*- coding: utf-8 -*-
"""
尾部段收尾：等 12 个 tail 段全部到位 → 追加合并到 pytorch_model.bin → 总长校验。
运行： python finish_tail.py
"""
import os
from pathlib import Path
import sys
import time

DIR = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2]) / "experiment_ingest/models/chinese-clip"
FINAL = DIR / "pytorch_model.bin"
CL = 753177983
HAVE = 399744173
SPAN = CL - HAVE  # 353433810
N = 12
SUB = SPAN // N  # 29452817

EXP = [(HAVE + i * SUB, (CL - 1) if i == N - 1 else (HAVE + (i + 1) * SUB - 1)) for i in range(N)]


def main():
    deadline = time.time() + 30 * 60
    while time.time() < deadline:
        total = 0
        ok = True
        for i, (a, b) in enumerate(EXP):
            p = DIR / f"tail_{i}.bin"
            sz = p.stat().st_size if p.exists() else 0
            total += min(sz, b - a + 1)
            if sz < b - a + 1:
                ok = False
        print(f"[{time.strftime('%H:%M:%S')}] {total}/{SPAN} ({total*100//SPAN}%)", flush=True)
        if ok:
            break
        time.sleep(30)
    else:
        print("超时"); sys.exit(2)

    # 追加合并（各段按精确期望长度写入）
    with open(FINAL, "ab") as out:
        for i, (a, b) in enumerate(EXP):
            data = (DIR / f"tail_{i}.bin").read_bytes()
            out.write(data[: b - a + 1])
    final_size = FINAL.stat().st_size
    print(f"合并完成: {final_size} / {CL}")
    if final_size == CL:
        for i in range(N):
            (DIR / f"tail_{i}.bin").unlink(missing_ok=True)
        print("OK: 753MB 模型就绪（总长校验通过，临时段已清）")
    else:
        print("WARN: 总长不符"); sys.exit(3)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
