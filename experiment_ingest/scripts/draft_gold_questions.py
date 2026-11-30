# -*- coding: utf-8 -*-
"""
Gold 题目起草 v1（机器起草·事实锚定版，供人工复核升级为 Gold）：
从每页转写文本中抽取"事实锚点"（数值/条件/专有短语），生成有区分度的具体问句。
对比 v0 模板句：v1 问句包含页面特有的数值或术语，避免全库泛匹配。
运行： python experiment_ingest/scripts/draft_gold_questions.py
输出： experiment_ingest/question_set_gold_draft.csv
"""
import os
from pathlib import Path
import json
import csv
import re
import sys

ING = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2]) / "experiment_ingest"

# 数值/单位模式（事实锚点首选）
NUM_PAT = re.compile(r"(\d+[~～\-—到]\d*\s*(?:mmHg|g|mg|mL|次|分钟|小时|周|%|个|张|杯)?|\d+\s*(?:mmHg|g|mg|mL|%|次|分钟|周))")
# 页面特有短语（排除跨页高频词由调用方传入）
SPEC_PAT = re.compile(r"[\u4e00-\u9fa5]{3,10}")


def pick_facts(text, boiler, k=3):
    """返回 (数值+上下文锚点列表, 短语锚点列表)。数值锚点带前后文（数值单独太泛）。"""
    t = re.sub(r"\s+", "", text or "")
    nums = []
    for m in NUM_PAT.finditer(t):
        s = m.group(1)
        if len(s) < 3 or re.fullmatch(r"[0-9~～\-—到]+", s):
            continue
        # 数值 + 前后 12 字上下文（提升区分度）
        ctx = t[max(0, m.start() - 12):m.start()] or t[m.end():m.end() + 12]
        ctx = re.sub(r"[，。；：、（）\(\)]", "", ctx)[:12]
        anchor = f"{ctx}{s}" if ctx else s
        if anchor not in nums:
            nums.append(anchor)
        if len(nums) >= k:
            break
    phrases = []
    for m in SPEC_PAT.finditer(t):
        w = m.group(0)
        if w in boiler or w in nums:
            continue
        if t.count(w) == 1:
            phrases.append(w)
        if len(phrases) >= k:
            break
    return nums, phrases


def main():
    pages = [json.loads(l) for l in (ING / "page_texts.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    manifest = {m["asset_id"]: m for m in
                csv.DictReader((ING / "assets_manifest_v1.csv").open(encoding="utf-8-sig"))}

    # 跨页高频词 = 页眉页脚类
    from collections import Counter
    word_pages = Counter()
    for p in pages:
        for w in set(re.findall(r"[\u4e00-\u9fa5]{3,10}", p.get("text", ""))):
            word_pages[w] += 1
    n_pages = len(pages)
    boiler = {w for w, c in word_pages.items() if c > n_pages * 0.4}

    TYPE_Q = {
        "text_scan": "指南中关于{fact}的规定/要求是什么？",
        "table": "表格中{fact}这一项的数值（含单位）是多少？",
        "flowchart": "流程图中出现{fact}这一情形时，按图中路径下一步应做什么？",
        "infographic": "图中关于{fact}的要点是怎么说明的？",
        "chart": "统计表中{fact}对应的数值是多少？",
    }

    out = []
    n = 0
    for p in pages:
        m = manifest.get(p["asset_id"])
        if not m:
            continue
        nums, phrases = pick_facts(p.get("text", ""), boiler)
        fact = (nums[0] if nums else (phrases[0] if phrases else first_short(p.get("text", ""))))
        fact2 = (phrases[0] if phrases else (nums[0] if nums else ""))
        q = TYPE_Q.get(m["asset_type"], TYPE_Q["text_scan"]).format(fact=fact)
        n += 1
        out.append({
            "question_id": f"GQ{n:03d}", "q_type": m["asset_type"], "bind_asset_id": p["asset_id"],
            "gold_doc_id": p["doc_id"], "gold_page": p["page_no"],
            "cross_page": "否", "structure_question": "是" if m["asset_type"] == "flowchart" else "否",
            "question_text": q + f"（锚点：{fact}{'；' + fact2 if fact2 else ''}）",
            "expected_answer": "", "gold_evidence": f"{p['doc_id']} P{p['page_no']}",
            "draft_note": "机器起草v1事实锚定版——人工复核后方可作为Gold",
            "scorer": "", "score": "", "error_type": "",
        })

    with (ING / "question_set_gold_draft.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(out[0].keys()))
        w.writeheader()
        w.writerows(out)
    print(f"[完成] {len(out)} 题 -> question_set_gold_draft.csv")
    for r in out[:5]:
        print(" ", r["question_id"], r["question_text"][:70])


def first_short(text):
    t = re.sub(r"\s+", "", text or "")
    return t[:8] if t else "高血压"


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
