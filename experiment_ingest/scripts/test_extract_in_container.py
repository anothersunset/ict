# -*- coding: utf-8 -*-
"""
容器内对照实验：同一 partition 调用对不同卷的真实行为（终极定性）。
在容器内运行： python /tmp/test_extract.py
输出：r1（成功卷）/r3a（失败卷）/r3b（成功卷）各自的元素统计。
"""
import sys
import time

sys.path.insert(0, "/opt/backend")
sys.stdout.reconfigure(encoding="utf-8")
from unstructured.partition.auto import partition

for tag, path in [("r1(成功卷)", "/tmp/r1.pdf"),
                  ("r3a(失败卷)", "/tmp/r3a.pdf"),
                  ("r3b(成功卷)", "/tmp/r3b.pdf")]:
    t0 = time.time()
    try:
        elements = partition(filename=path, strategy="hi_res",
                             extract_images_in_pdf=True, extract_image_block_to_payload=True)
        n_img = sum(1 for el in elements if getattr(el.metadata, "image_base64", None))
        types = {}
        for el in elements:
            t = getattr(el, "category", None) or type(el).__name__
            types[t] = types.get(t, 0) + 1
        print(f"{tag}: elements={len(elements)} with_image_b64={n_img} types={types} took={time.time()-t0:.1f}s",
              flush=True)
    except Exception as e:
        print(f"{tag}: EXC {type(e).__name__}: {str(e)[:150]}", flush=True)
