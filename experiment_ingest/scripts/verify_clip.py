# -*- coding: utf-8 -*-
"""
CLIP 验证：ChineseCLIPModel 加载 + 语义区分度测试（下载完成后运行）。
前置：experiment_ingest/models/chinese-clip/ 下 4 段已拼装为 pytorch_model.bin（见 clip_assemble.py）。
运行： e3x_venv/Scripts/python.exe experiment_ingest/scripts/verify_clip.py
输出： experiment_ingest/runs/clip_verify.json + 控制台结论
"""
import os
from pathlib import Path
import sys
import json
import hashlib

DIR = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2]) / "experiment_ingest/models/chinese-clip"
RUNS_DIR = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2]) / "experiment_ingest/runs"


def main():
    import warnings
    warnings.filterwarnings("ignore")
    import torch
    import numpy as np
    from transformers import ChineseCLIPModel, ChineseCLIPProcessor, BertTokenizer

    model, info = ChineseCLIPModel.from_pretrained(str(DIR), output_loading_info=True)
    model.eval()
    core_missing = [k for k in info["missing_keys"]
                    if any(x in k for x in ("vision_model", "text_model", "text_projection", "visual_projection"))]
    print(f"加载: missing={len(info['missing_keys'])} unexpected={len(info['unexpected_keys'])} 核心缺失={len(core_missing)}")
    if core_missing:
        print(f"核心权重缺失样例: {core_missing[:3]}")

    tok = BertTokenizer(vocab_file=str(DIR / "vocab.txt"), do_lower_case=True)
    proc = ChineseCLIPProcessor.from_pretrained(str(DIR))
    img_proc = proc.image_processor

    def encode_text(t):
        with torch.no_grad():
            inputs = tok(t, return_tensors="pt", padding=True)
            inputs.pop("token_type_ids", None)
            v = model.get_text_features(**inputs)[0].numpy().astype("float32")
            return v / (np.linalg.norm(v) + 1e-9)

    a = encode_text("高血压 血压测量 血压计")
    b = encode_text("血压测量仪器和测量方式的要求")
    c = encode_text("美食 烹饪 菜谱")
    sim_ab = float(np.dot(a, b))
    sim_ac = float(np.dot(a, c))
    semantic_ok = sim_ab > sim_ac + 0.02
    print(f"语义区分度: 相关={sim_ab:.4f} 无关={sim_ac:.4f} → {'OK' if semantic_ok else 'BAD'}")

    verdict = {"loading_ok": not core_missing, "semantic_ok": semantic_ok,
               "missing_core": len(core_missing), "sim_related": sim_ab, "sim_unrelated": sim_ac}
    (RUNS_DIR / "clip_verify.json").write_text(json.dumps(verdict, ensure_ascii=False, indent=1),
                                               encoding="utf-8")
    print("结论 -> runs/clip_verify.json :", json.dumps(verdict, ensure_ascii=False))
    if not verdict["loading_ok"]:
        sys.exit(3)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
