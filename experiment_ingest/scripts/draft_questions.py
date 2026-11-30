# -*- coding: utf-8 -*-
"""
起草 40 题检索查询（机器起草 v0，需人工复核）：从每页转写文本中抽取特征词，
按 asset_type 套问题模板，写入 question_set_v0.csv 的 question_text 列。
问题不含答案原句整句；gold 绑定 = manifest 的 asset_id（doc+page）。
运行： python experiment_ingest/scripts/draft_questions.py
"""
import os
from pathlib import Path
import json
import csv
import re
import sys
from collections import Counter

ING = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2]) / "experiment_ingest"

STOP = set("的了和与或及在为对是从被把按照依据有关相关进行可以应当应当同时以及其中如下以下根据使用使用说明本标准本指南本文件患者高血压管理基层防治控制治疗监测随访人群居民社区机构医疗卫生服务提供目标要求内容方法步骤措施原则建议参照适用范围定义术语编号附录附表见表图表图所示情况数据结果比较分析研究报告中国指南年版修订版文件第页共页目录章节条款项".split())


def keywords(text, k=6):
    words = re.findall(r"[\u4e00-\u9fa5]{2,6}", text or "")
    words = [w for w in words if w not in STOP and len(w) >= 2]
    stop2 = Counter()
    out = []
    for w in words:
        if stop2[w]:
            continue
        out.append(w)
        stop2[w] = 1
        if len(out) >= k:
            break
    return out


def first_phrase(text, n=14):
    t = re.sub(r"\s+", "", text or "")
    return t[:n]


TEMPLATES = {
    "text_scan": "指南中关于{kw1}的管理要求具体有哪些内容？",
    "table": "表格中{kw1}对应的数值和单位分别是多少？",
    "flowchart": "按照流程图，出现{kw1}情况时下一步应进入哪个环节？",
    "infographic": "图中列出的{kw1}要点具体包括哪些内容？",
    "chart": "统计表中研究对象的{kw1}基线特征是什么？",
}


def main():
    pages = {p["asset_id"]: p for p in
             (json.loads(l) for l in (ING / "page_texts.jsonl").read_text(encoding="utf-8").splitlines() if l.strip())}
    manifest = list(csv.DictReader((ING / "assets_manifest_v1.csv").open(encoding="utf-8-sig")))

    # 页眉/页脚过滤：同文档内 >50% 页面都出现的词视为版式词
    from collections import defaultdict
    doc_pages = defaultdict(list)
    for p in pages.values():
        doc_pages[p["doc_id"]].append(re.findall(r"[\u4e00-\u9fa5]{2,6}", p.get("text", "")))
    boiler = set()
    for doc_id, wordlists in doc_pages.items():
        n_p = len(wordlists)
        cnt = Counter(w for wl in wordlists for w in set(wl))
        for w, c in cnt.items():
            if c > n_p * 0.5 and w not in ("高血压", "随访", "血压"):
                boiler.add(w)
    boiler.update({"中国循环杂志", "Chinese", "Circulation", "Journal", "总第", "基层医疗卫生机构",
                   "防治管理标准", "WS", "中华", "高血压防治管理指南", "国家基层"})

    out = []
    n = 0
    for m in manifest:
        a = m["asset_id"]
        p = pages.get(a, {})
        text = p.get("text", "")
        words = [w for w in keywords(text, 14) if w not in boiler]
        kws = words[:4] if words else [m["asset_type"], "高血压"]
        q = TEMPLATES.get(m["asset_type"], TEMPLATES["text_scan"]).format(
            kw1=kws[0], kw2=kws[1] if len(kws) > 1 else kws[0])
        n += 1
        out.append({
            "question_id": f"Q{n:03d}", "q_type": m["asset_type"], "bind_asset_id": a,
            "gold_doc_id": m["doc_id"], "gold_page": m["page_no"],
            "structure_question": "是" if m["asset_type"] == "flowchart" else "待定",
            "cross_page": "否", "question_text": q + "（关键词：" + " ".join(kws[:3]) + "）",
            "expected_answer": "", "gold_evidence": f"{m['doc_id']} P{m['page_no']}",
            "scorer": "", "score": "", "error_type": "",
        })
    # 3 道跨页示例保留
    for docs, desc in [
        ("DOC-002 p2 + DOC-002 p4", "管理流程图出口对应的管理要求表格"),
        ("DOC-001 p29 + DOC-001 p24", "风险分层流程对应的分层标准表格"),
        ("DOC-004 p4 + DOC-004 p14", "运动建议表与运动禁忌证清单的组合"),
    ]:
        n += 1
        out.append({"question_id": f"Q{n:03d}", "q_type": "跨页组合", "bind_asset_id": docs,
                    "gold_doc_id": docs, "gold_page": "", "structure_question": "是", "cross_page": "是",
                    "question_text": f"（跨页示例）{desc}：请结合两页内容回答。（机器起草，Gold 时改写）",
                    "expected_answer": "", "gold_evidence": docs, "scorer": "", "score": "", "error_type": ""})

    fieldnames = list(out[0].keys())
    with (ING / "question_set_v0.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(out)
    print(f"[完成] {len(out)} 题（40 页各 1 题 + 3 跨页示例）-> question_set_v0.csv")
    print("样例:")
    for r in out[:3]:
        print(" ", r["question_id"], r["question_text"][:60])


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
