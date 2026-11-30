# -*- coding: utf-8 -*-
"""
模型文件收尾 v2：等 12 子段全部到位 → 精确拼装 → 总长校验。
拼装序：prefix(58155700) + 每段已有部分(part_X 截到子段起点) + 各子段。
运行： python finish_model_v2.py   （纯标准库，循环等待）
"""
import os
from pathlib import Path
import sys
import time

DIR = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2]) / "experiment_ingest/models/chinese-clip"
FINAL = DIR / "pytorch_model.bin"
TOTAL = 399744175
PREFIX = 58155700

# 段结构：(part文件, part已有字节数(=子段起点-段起点-1+1), [(sub文件, 期望大小), ...])
PLAN = [
    ("part_0.bin", 57636972, [("sub_part_0.bin_0.bin", 9253382), ("sub_part_0.bin_1.bin", 9253382), ("sub_part_0.bin_2.bin", 9253382)]),
    ("part_1.bin", 47687974, [("sub_part_1.bin_0.bin", 12569714), ("sub_part_1.bin_1.bin", 12569714), ("sub_part_1.bin_2.bin", 12569716)]),
    ("part_2.bin", 45802410, [("sub_part_2.bin_0.bin", 13198235), ("sub_part_2.bin_1.bin", 13198235), ("sub_part_2.bin_2.bin", 13198237)]),
    ("part_3.bin", 47870394, [("sub_part_3.bin_0.bin", 12508908), ("sub_part_3.bin_1.bin", 12508908), ("sub_part_3.bin_2.bin", 12508910)]),
]


def progress():
    got = PREFIX
    parts_ok = True
    for part, have, subs in PLAN:
        p = DIR / part
        got += min(p.stat().st_size if p.exists() else 0, have)
        for sub, exp in subs:
            sp = DIR / sub
            sz = sp.stat().st_size if sp.exists() else 0
            got += min(sz, exp)
            if sz < exp:
                parts_ok = False
    return got, parts_ok


def main():
    deadline = time.time() + 20 * 60
    while time.time() < deadline:
        got, ok = progress()
        print(f"[{time.strftime('%H:%M:%S')}] {got}/{TOTAL}", flush=True)
        if ok and got >= TOTAL - 16:  # 允许极小误差（16 字节内视为齐）
            break
        time.sleep(30)
    else:
        print("超时"); sys.exit(2)

    print("全部子段到位，拼装...")
    expect_total = PREFIX + sum(h + sum(e for _, e in subs) for _, h, subs in PLAN)
    with open(FINAL, "r+b") as out:
        out.seek(PREFIX)
        for part, have, subs in PLAN:
            with open(DIR / part, "rb") as f:
                out.write(f.read(have))
            for sub, exp in subs:
                with open(DIR / sub, "rb") as f:
                    data = f.read()
                out.write(data[:exp])
    final_size = FINAL.stat().st_size
    print(f"拼装完成: {final_size} / 期望 {expect_total}")
    if final_size == TOTAL:
        for part, _, subs in PLAN:
            (DIR / part).unlink(missing_ok=True)
            for sub, _ in subs:
                (DIR / sub).unlink(missing_ok=True)
        print(f"OK: 模型就绪 {FINAL}（校验通过，临时文件已清）")
    else:
        print("WARN: 总长不匹配，保留临时文件待排查")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
