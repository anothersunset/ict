# -*- coding: utf-8 -*-
"""
平台评估集 v2（分轮版）：
修复 v1 三问题：①引用标记[637]/数字残留混入锚点；②answer 列含废话前缀；③40 题单轮触发模型请求限制。
改动：锚点清洗后重拼问句；answer 列结构化（关键事实｜来源页）；拆 4 轮×10 题（按类型自然分组）。
运行： python experiment_ingest/scripts/build_platform_eval_v2.py
输出： experiment_ingest/platform_eval/r1.xlsx ~ r4.xlsx + 轮次构成说明
"""
import os
from pathlib import Path
import json
import csv
import re
import sys

from openpyxl import Workbook

ING = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2]) / "experiment_ingest"
OUT = ING / "platform_eval"

NUM_PAT = re.compile(r"(\d+[~～\-—到]\d*\s*(?:mmHg|g|mg|mL|次|分钟|小时|周|%|个|杯)?|\d+\s*(?:mmHg|g|mg|mL|%|次|分钟|周))")
CN_PAT = re.compile(r"[\u4e00-\u9fa5]{3,10}")


def clean_text(t):
    """去掉引用标记[数字]与空白。"""
    return re.sub(r"\[\d+\]", "", re.sub(r"\s+", "", t or ""))


def clean_anchor(ctx):
    """锚点上下文清洗：截除首尾数字/符号残留，去引用标记。"""
    ctx = re.sub(r"\[\d+\]", "", ctx)
    ctx = re.sub(r"[，。；：、（）()（）%℃]", "", ctx)
    # 首尾数字/字母残渣截除
    ctx = re.sub(r"^[0-9A-Za-z~～\-—到]+", "", ctx)
    ctx = re.sub(r"[0-9A-Za-z~～\-—到]+$", "", ctx)
    return ctx.strip()


def pick_facts(text, boiler, k=2):
    """返回清洗后的锚点列表。数值锚点窗口对齐标点边界（避免词中截断）。"""
    t = clean_text(text)
    anchors = []
    for m in NUM_PAT.finditer(t):
        num = m.group(1)
        if len(num) < 3 or re.fullmatch(r"[0-9~～\-—到]+", num):
            continue
        raw = t[max(0, m.start() - 18):m.start()]
        # 从最近标点后取起（自然词边界）
        cut = max(raw.rfind("，"), raw.rfind("。"), raw.rfind("；"), raw.rfind("、"), raw.rfind("："))
        ctx = raw[cut + 1:] if cut >= 0 else raw
        ctx = clean_anchor(ctx)
        if len(ctx) >= 4:
            anchors.append(f"{ctx}{num}")
        elif len(num) >= 4:
            anchors.append(num)
        if len(anchors) >= k:
            break
    if not anchors:
        for m in CN_PAT.finditer(t):
            w = m.group(0)
            if w in boiler or t.count(w) != 1:
                continue
            anchors.append(w)
            if len(anchors) >= k:
                break
    return anchors


TYPE_Q = {
    "text_scan": "指南正文中关于「{fact}」的规定或要求是什么？",
    "table": "表格中「{fact}」这一项对应的数值（含单位）是多少？",
    "flowchart": "流程图中出现「{fact}」这一情形时，按图中路径下一步应进入哪个环节？",
    "infographic": "图中关于「{fact}」的要点是怎么说明的？",
    "chart": "统计表中「{fact}」对应的数值或特征是什么？",
}


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    pages = {p["asset_id"]: p for p in
             (json.loads(l) for l in (ING / "page_texts.jsonl").read_text(encoding="utf-8").splitlines() if l.strip())}
    qs = list(csv.DictReader((ING / "question_set_gold_draft.csv").open(encoding="utf-8-sig")))

    # 跨页高频词（页眉页脚）
    from collections import Counter
    word_pages = Counter()
    for p in pages.values():
        for w in set(re.findall(r"[\u4e00-\u9fa5]{3,10}", p.get("text", ""))):
            word_pages[w] += 1
    n_pages = len(pages)
    boiler = {w for w, c in word_pages.items() if c > n_pages * 0.4}
    boiler.update({"中国循环杂志", "总第", "基层医疗卫生机构"})

    rows = []
    for i, q in enumerate(qs, 1):
        a = pages.get(q["bind_asset_id"], {})
        t = clean_text(a.get("text", ""))
        anchors = pick_facts(t, boiler)
        fact = anchors[0] if anchors else re.sub(r"（锚点：.*?）", "", q["question_text"])[:10]
        atype = q["q_type"]
        query = TYPE_Q.get(atype, TYPE_Q["text_scan"]).format(fact=fact)
        # answer 列：单个最强锚点 + 来源页（评估器判定依据，干净最重要）
        answer = f"关键事实：{fact}｜来源：{q['gold_doc_id']} P{q['gold_page']}"
        rows.append({"query": query, "answer": answer, "q_type": atype,
                     "bind_asset_id": q["bind_asset_id"], "round": (i - 1) // 10 + 1,
                     "gold_page": q["gold_page"]})

    # 拆 4 轮
    for r in range(1, 5):
        subset = [x for x in rows if x["round"] == r]
        wb = Workbook()
        ws = wb.active
        ws.title = "评测集"
        ws.append(["query", "answer"])
        for x in subset:
            ws.append([x["query"], x["answer"]])
        out = OUT / f"r{r}.xlsx"
        wb.save(str(out))
        types = {}
        for x in subset:
            types[x["q_type"]] = types.get(x["q_type"], 0) + 1
        print(f"r{r}.xlsx: {len(subset)} 题  类型构成={types}  -> {out}")
    # 轮次构成表
    with (OUT / "rounds_index.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["round", "question_no", "q_type", "bind_asset_id", "gold_page", "query"])
        w.writeheader()
        for x in rows:
            w.writerow({"round": x["round"], "question_no": "", "q_type": x["q_type"],
                        "bind_asset_id": x["bind_asset_id"], "gold_page": x["gold_page"], "query": x["query"]})
    print("[完成] 4 轮×10 题 -> platform_eval/（rounds_index.csv 为轮次-页码对照）")
    print("样例:")
    for x in rows[:3]:
        print("  ", x["query"][:60], "||", x["answer"][:60])


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
