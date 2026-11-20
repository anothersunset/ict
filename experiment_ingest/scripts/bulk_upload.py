# -*- coding: utf-8 -*-
"""
批量上传：向指定知识库索引上传一组文件并触发处理。
运行： python experiment_ingest/scripts/bulk_upload.py <index_name> <file1> [file2 ...]
输出： 每文件上传/处理触发结果 JSON（stdout），供日志留存。
"""
from pathlib import Path
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from platform_uploader import upload_and_process


def main():
    index_name = sys.argv[1]
    files = [Path(p) for p in sys.argv[2:]]
    for f in files:
        if not f.exists():
            print(json.dumps({"file": str(f), "error": "not-found"}, ensure_ascii=False))
            sys.exit(2)
    res = upload_and_process(files, index_name)
    print(json.dumps(res, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
