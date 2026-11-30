# -*- coding: utf-8 -*-
"""
CLIP 拼装：4 段按序合并为 pytorch_model.bin + 总长校验。
运行： e3x_venv/Scripts/python.exe experiment_ingest/scripts/clip_assemble.py
"""
import os
from pathlib import Path
import sys
import json
import hashlib

DIR = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2]) / "experiment_ingest/models/chinese-clip"
TOTAL = 753177983
FINAL_PATH = DIR / "pytorch_model.bin"
PART_FILES = {
    0: DIR / "clip_part_0.bin",
    1: DIR / "clip_part_1.bin",
    2: DIR / "clip_part_2.bin",
    3: DIR / "clip_part_3.bin",
}


def main():
    sizes = {i: PART_FILES[i].stat().st_size for i in range(4)}
    print("各段:", sizes, "合计:", sum(sizes.values()))
    if sum(sizes.values()) != TOTAL:
        print("段大小不齐，终止")
        sys.exit(3)
    digests = {}
    with FINAL_PATH.open("wb") as out:
        for i in range(4):
            data = PART_FILES[i].read_bytes()
            digests[f"part_{i}"] = hashlib.sha256(data).hexdigest()
            out.write(data)
    final = FINAL_PATH.stat().st_size
    print(f"拼装完成: {final} bytes（期望 {TOTAL}）")
    report = {"final_size": final, "digests": digests}
    (DIR / "assemble_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1),
                                              encoding="utf-8")
    print("段 sha256:", json.dumps(digests, ensure_ascii=False))
    if final != TOTAL:
        sys.exit(3)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
