# -*- coding: utf-8 -*-
"""解析 38 号评估两个 fail 用例的导出数据，解码 unicode 转义，输出可读报告。"""
import os
import json
from pathlib import Path

BASE = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2]) / "experiment_ingest"
raw = (BASE / ".e38_raw.txt").read_text(encoding="utf-8")
lines_out = []

for line in raw.splitlines():
    line = line.strip()
    if "§" not in line:
        continue
    parts = line.split("§", 4)
    if len(parts) < 5:
        continue
    cid, score, label, predict, reason = parts
    lines_out.append(f"## 用例 {cid}\n")
    lines_out.append(f"得分: {score}\n")
    for name, field in (("gold", label), ("judge原因", reason)):
        try:
            obj = json.loads(field)
            lines_out.append(f"### {name}")
            if isinstance(obj, dict):
                for k, v in obj.items():
                    lines_out.append(f"- **{k}**: {v}")
            else:
                lines_out.append(str(obj))
        except Exception as exc:
            lines_out.append(f"### {name}（解析失败 {exc}）")
            lines_out.append(field[:600])
    lines_out.append(f"### 智能体回答（前400字）")
    lines_out.append(predict[:400])
    lines_out.append("---")

(BASE / "e38_readable_report.md").write_text("\n".join(lines_out), encoding="utf-8")
print("done")
