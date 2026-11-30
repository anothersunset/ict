# -*- coding: utf-8 -*-
"""
尾部段收尾 v2（resume 模式）：等 12 个 .resume 补齐 → 追加回 tail_X.bin → 合并进主文件 → 校验。
运行： python finish_tail_v2.py
"""
import os
from pathlib import Path
import sys
import time

DIR = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2]) / "experiment_ingest/models/chinese-clip"
FINAL = DIR / "pytorch_model.bin"
CL = 753177983
HAVE = 399744173
SUB = 353433810 // 12  # 29452817
SEG = [(HAVE + i * SUB, (CL - 1) if i == 11 else (HAVE + (i + 1) * SUB - 1)) for i in range(12)]


def seg_state(i):
    a, b = SEG[i]
    expected = b - a + 1
    tf = DIR / f"tail_{i}.bin"
    base = tf.stat().st_size if tf.exists() else 0
    rf = DIR / f"tail_{i}.bin.resume"
    rsize = rf.stat().st_size if rf.exists() else 0
    return base, rsize, expected


def main():
    deadline = time.time() + 40 * 60
    # 阶段1：等 .resume 补齐并追加回 tail
    merged = set()
    while time.time() < deadline:
        all_done = True
        for i in range(12):
            if i in merged:
                continue
            a, b = SEG[i]
            base, rsize, expected = seg_state(i)
            need = expected - base
            if rsize >= need:
                with open(DIR / f"tail_{i}.bin.resume", "rb") as f:
                    data = f.read(need)
                with open(DIR / f"tail_{i}.bin", "ab") as f:
                    f.write(data)
                (DIR / f"tail_{i}.bin.resume").unlink(missing_ok=True)
                merged.add(i)
                print(f"tail_{i} 补齐（{expected} bytes）", flush=True)
            else:
                all_done = False
        if all_done:
            break
        time.sleep(30)
    else:
        print("等待 .resume 超时"); sys.exit(2)

    # 阶段2：合并进主文件
    total_tail = 0
    with open(FINAL, "ab") as out:
        for i in range(12):
            a, b = SEG[i]
            expected = b - a + 1
            p = DIR / f"tail_{i}.bin"
            actual = p.stat().st_size
            if actual != expected:
                print(f"WARN tail_{i}: {actual} != {expected}（按实际写入，总长校验兜底）")
            data = p.read_bytes()
            out.write(data[:expected])
            total_tail += expected
    final_size = FINAL.stat().st_size
    print(f"合并完成: {final_size} / {CL}")
    if final_size == CL:
        for i in range(12):
            (DIR / f"tail_{i}.bin").unlink(missing_ok=True)
        print("OK: 753MB 模型就绪（总长精确校验通过，临时段已清）")
    else:
        print("WARN: 总长不符，保留现场"); sys.exit(3)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
