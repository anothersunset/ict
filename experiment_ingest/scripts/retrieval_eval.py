# -*- coding: utf-8 -*-
"""
检索评测：40 题 × 3 库（KB-A 原生 / KB-B 转写 / E3 多模态），调平台 hybrid search，
chunk→页 映射后算 Recall@5 / MRR（gold = manifest 的 doc+page）。
前置：三库入库完成。
运行： python experiment_ingest/scripts/retrieval_eval.py
输出： experiment_ingest/retrieval_eval.csv + 汇总 JSON
映射策略：
  E3 图像 chunk：content JSON 的 page_number + source_file(doc) 直接映射；
  KB-B：chunk 文本里的【溯源 IMG-... DOC-xxx PNN】标记；
  兜底：chunk 文本对该页转写文本的 50 字探针匹配。
"""
import os
from pathlib import Path
import json
import csv
import re
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from platform_uploader import login, BASE

ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2])
ING = ROOT / "experiment_ingest"

INDEXES = {
    "E0-E1(KB-A原生)": "29-279d52ef8ede4c81b63ba1bed8764263",
    "E2(KB-B转写)": "30-7df8baa940a7460388db98fa9fe1cbc5",
    "E3(多模态)": "28-139178a63a6e4447a77915c76795e344",
}
TOPK = 5


def norm(s):
    return re.sub(r"\s+", "", s or "")


def load_pages():
    return {p["asset_id"]: p for p in
            (json.loads(l) for l in (ING / "page_texts.jsonl").read_text(encoding="utf-8").splitlines() if l.strip())}


def build_page_probes(pages):
    """asset_id -> [探针片段]（页中部与尾部 50 字规范化）。"""
    probes = {}
    for aid, p in pages.items():
        t = norm(p.get("text", ""))
        if len(t) >= 120:
            probes[aid] = [t[20:70], t[len(t)//2:len(t)//2+50], t[-60:]]
        elif len(t) >= 60:
            probes[aid] = [t[:50], t[-50:]]
        elif t:
            probes[aid] = [t[:50]]
        else:
            probes[aid] = []
    return probes


def map_chunk_to_page(chunk, probes, gold_asset_only=True):
    """把一个 chunk 映射回 asset_id（若无法定位返回 None）。"""
    content = chunk.get("content", "") or ""
    # 1) E3 图像 chunk：JSON 元数据
    if content.strip().startswith("{"):
        try:
            meta = json.loads(content)
            pg = meta.get("position", {}).get("page_number")
            sf = meta.get("source_file", "")
            if pg:
                return f"{sf}#P{pg}"
        except Exception:
            pass
    # 2) KB-B 溯源标记
    m = re.search(r"【溯源 (IMG-[^】]+?)\s+(DOC-\S+)\s+P(\d+)】", content)
    if m:
        return f"{m.group(2)}#P{m.group(3)}"
    # 3) 探针匹配（任一探针被 chunk 包含 → 该页）
    ct = norm(content)
    for aid, prs in probes.items():
        if prs and any(pr in ct for pr in prs):
            return aid
    return None


def gold_key(asset_id, pages):
    p = pages.get(asset_id, {})
    return f"{p.get('doc_id')}#P{p.get('page_no')}"


# 试点期专用别名：test 文件第 1 页的嵌入图即 DOC-004 P4 渲染图（正式放量用真实文件后删除）
PILOT_ALIASES = {"test_multimodal.pdf#P1": "DOC-004#P4"}


def same_page(mapped, gold):
    mapped = PILOT_ALIASES.get(mapped, mapped)
    if not mapped or not gold:
        return False
    if mapped == gold:
        return True
    md, mp = mapped.split("#", 1)
    gd, gp = gold.split("#", 1)
    return md == gd and mp.lstrip("P") == gp.lstrip("P")


def main():
    s = login()
    pages = load_pages()
    probes = build_page_probes(pages)
    manifest = list(csv.DictReader((ING / "assets_manifest_v1.csv").open(encoding="utf-8-sig")))
    gold_by_asset = {m["asset_id"]: gold_key(m["asset_id"], pages) for m in manifest}

    qfile = ING / "question_set_v0.csv"
    if "--questions" in sys.argv:
        qfile = Path(sys.argv[sys.argv.index("--questions") + 1])
    qs = list(csv.DictReader(qfile.open(encoding="utf-8-sig")))
    page_qs = [q for q in qs if q["cross_page"] == "否"]  # 跨页题不计入检索指标

    rows = []
    summary = {}
    only = None
    if "--only" in sys.argv:
        only = set(sys.argv[sys.argv.index("--only") + 1].split(","))
    for gname, idx in INDEXES.items():
        if only and gname not in only:
            continue
        hits, rr, n_ok = 0, 0.0, 0
        for q in page_qs:
            gold_asset = q["bind_asset_id"]
            gold = gold_by_asset.get(gold_asset)
            if not gold:
                continue
            query = re.sub(r"（关键词：.*?）$", "", q["question_text"]).strip()
            latency_ms = ""
            try:
                t0 = time.time()
                r = s.post(BASE + "/api/indices/search/hybrid",
                           json={"query": query, "index_names": [idx], "top_k": TOPK},
                           timeout=90)
                data = r.json()
                results = data.get("results", [])
                latency_ms = data.get("query_time_ms") or round((time.time() - t0) * 1000)
            except Exception:
                results = []
            rank_hit = 0
            for i, c in enumerate(results[:TOPK]):
                mapped = map_chunk_to_page(c, probes)
                # 归一：探针命中返回 asset_id（IMG-xxx），翻译成 doc#P 格式再比较
                if mapped and mapped.startswith("IMG-"):
                    mapped = gold_by_asset.get(mapped, mapped)
                if mapped and same_page(mapped, gold):
                    rank_hit = i + 1
                    break
            n_ok += 1
            hit = 1 if rank_hit else 0
            hits += hit
            rr += (1.0 / rank_hit) if rank_hit else 0.0
            print(f"  {gname[:3]} {q['question_id']} rank={rank_hit} lat={latency_ms}", flush=True)
            rows.append({"group": gname, "question_id": q["question_id"], "gold_asset": gold_asset,
                         "gold": gold, "hit_rank": rank_hit, "recall_at_5": hit,
                         "mrr_contrib": (1.0 / rank_hit) if rank_hit else 0.0,
                         "latency_ms": latency_ms,
                         "query": query[:60]})
        recall = hits / max(n_ok, 1)
        mrr = rr / max(n_ok, 1)
        summary[gname] = {"n": n_ok, "recall_at_5": round(recall, 4), "mrr": round(mrr, 4)}
        print(f"{gname}: Recall@5={recall*100:.1f}%  MRR={mrr:.3f}  (n={n_ok})")

    with (ING / "retrieval_eval.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    (ING / "retrieval_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[完成] 明细 -> retrieval_eval.csv；汇总 -> retrieval_summary.json")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
