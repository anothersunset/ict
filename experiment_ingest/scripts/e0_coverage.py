# -*- coding: utf-8 -*-
"""
E0 页面级有效解析覆盖率统计（方案 6.1 / M4 四档口径）：
对 manifest_v1 的 40 页，逐页在 KB-A（原生基线索引）的 chunk 中找该页的文本痕迹。
判定：该页的规范化文本存在一个 ≥30 字的片段被任一 chunk 包含 → 有效解析；
     否则该页为图片型（无文本层）→ 入库成功但页面无有效文本；
运行： python experiment_ingest/scripts/e0_coverage.py <kb_a_index>
输出： experiment_ingest/e0_coverage.csv + 控制台汇总
"""
import os
from pathlib import Path
import json
import csv
import sys
import re

import requests

ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2])
ING = ROOT / "experiment_ingest"


def norm(s):
    return re.sub(r"\s+", "", s or "")


def es_all_chunks(index, auth, size=2000):
    chunks = []
    r = requests.post(f"http://localhost:9210/{index}/_search",
                      json={"size": size, "query": {"match_all": {}},
                            "_source": ["filename", "content"]},
                      auth=auth, timeout=60)
    r.raise_for_status()
    for h in r.json()["hits"]["hits"]:
        chunks.append(h["_source"])
    return chunks


def main():
    index = sys.argv[1] if len(sys.argv) > 1 else "29-279d52ef8ede4c81b63ba1bed8764263"
    env = {}
    for line in (ROOT / "deployment" / ".env").read_text(encoding="utf-8", errors="ignore").splitlines():
        if "=" in line and not line.startswith("#"):
            k, _, v = line.partition("=")
            env[k.strip()] = v.strip()
    auth = (env.get("ELASTIC_USER", "elastic"), env.get("ELASTIC_PASSWORD", ""))

    chunks = es_all_chunks(index, auth)
    chunk_texts = [norm(c.get("content", "")) for c in chunks]
    print(f"KB-A chunks: {len(chunks)}")

    pages = [json.loads(l) for l in (ING / "page_texts.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    by_asset = {p["asset_id"]: p for p in pages}

    # 文档级入库状态（显式登记表：doc_id → 在库文件名模式）+ 分卷页码覆盖 + 偏移归因索引
    from collections import defaultdict
    doc_chunks = defaultdict(int)
    for c in chunks:
        doc_chunks[c.get("filename", "")] += 1

    DOC_FILE_PATTERNS = {
        "DOC-001": ["中国高血压防治指南", "DOC-001_v"],
        "DOC-002": ["国家基层高血压防治管理指南"],
        "DOC-003": ["WS_T_872"],
        "DOC-003S": ["DOC-003S_vol"],
        "DOC-004": ["高血压营养和运动指导原则"],
        "DOC-005S": ["DOC-005S_vol"],
        "DOC-006": ["界首市高血压服药研究"],
        "DOC-009": ["成人高血压食养指南", "DOC-009_v"],
        "DOC-010": ["中国高血压患者教育指南", "DOC-010_v"],
    }
    # 分卷页码覆盖表：从 page_map*.json 重建 (doc_id, page_no) -> 分卷文件名
    vol_map = {}
    for pm in ("page_map.json", "page_map_pages.json"):
        p = ING / "split_volumes" / pm
        if p.exists():
            for doc_id, info in json.loads(p.read_text(encoding="utf-8")).items():
                for v in info["volumes"]:
                    for pg in range(v["pages"][0], v["pages"][1] + 1):
                        vol_map[(doc_id, pg)] = v["file"].split("/")[-1].split("\\")[-1]

    def page_ingested(doc_id, page_no):
        """页级入库判定：该页所属文件（分卷或原文件）在库且有 chunks。分卷映射存在时优先查分卷，同时兜底查原文件名。"""
        vol = vol_map.get((doc_id, page_no))
        cands = ([vol] if vol else []) + DOC_FILE_PATTERNS.get(doc_id, [])
        for pat in cands:
            if pat and any(pat in fn and n > 0 for fn, n in doc_chunks.items()):
                return True
        return False

    doc_concat = {}   # doc_id -> (concat_text, [(page_no, start, end)])
    for p in pages:
        d = p["doc_id"]
        t = norm(p.get("text", ""))
        if d not in doc_concat:
            doc_concat[d] = ["", []]
        start = len(doc_concat[d][0])
        doc_concat[d][0] += t
        doc_concat[d][1].append((p["page_no"], start, start + len(t)))

    def offset_attrib(doc_id, chunk_text):
        """偏移归因 v2：chunk 头尾在拼接文本中定位，多重出现用跨度≈chunk长度消歧。"""
        if doc_id not in doc_concat:
            return None
        concat, spans = doc_concat[doc_id]
        head, tail = chunk_text[:60], chunk_text[-60:]
        if not head:
            return None

        def occurrences(s):
            out, start = [], 0
            while True:
                i = concat.find(s, start)
                if i < 0:
                    return out
                out.append(i)
                start = i + 1

        hp = occurrences(head)
        if not hp:  # 头部逐步缩短
            for L in (40, 30, 20):
                hp = occurrences(chunk_text[:L])
                if hp:
                    head = chunk_text[:L]
                    break
        if not hp:
            return None
        tp = occurrences(tail) if tail else []
        target_len = len(chunk_text)
        pos = None
        if len(hp) == 1:
            pos = hp[0]
        elif hp and tp:
            best = min(((h, t) for h in hp for t in tp if t >= h),
                       key=lambda ht: abs((ht[1] + len(tail) - ht[0]) - target_len), default=None)
            if best and abs((best[1] + len(tail) - best[0]) - target_len) <= 300:
                pos = best[0]
        if pos is None:
            pos = hp[0]  # 单头出现或多重无法消歧时取首个（保守）
        for pno, s2, e2 in spans:
            if s2 <= pos < e2:
                return f"{doc_id}#P{pno}"
        return None

    # 原生页命中判定：偏移归因（优先，精确）∪ 探针归因（兜底，容忍抽取顺序差异）
    attr_by_page = defaultdict(list)
    probe_attrib = defaultdict(list)
    for c in chunks:
        ct = norm(c.get("content", ""))
        if not ct:
            continue
        fn = c.get("filename", "")
        for doc_id in DOC_FILE_PATTERNS:
            pats = DOC_FILE_PATTERNS[doc_id]
            if any(pat in fn for pat in pats):
                a = offset_attrib(doc_id, ct)
                if a:
                    attr_by_page[a].append(fn)
                break
    # 探针兜底：每页探针在任一 chunk 命中 ≥2（短页 ≥1）→ 该页有内容痕迹
    for p in pages:
        t = norm(p.get("text", ""))
        if len(t) >= 120:
            prs, need = [t[20:70], t[len(t)//2:len(t)//2+50], t[-60:]], 2
        elif len(t) >= 60:
            prs, need = [t[:50], t[-50:]], 1
        elif t:
            prs, need = [t[:50]], 1
        else:
            continue
        gold = f"{p['doc_id']}#P{p['page_no']}"
        if gold in attr_by_page:
            continue  # 已有更精确的偏移归因
        for ct, c in zip(chunk_texts, chunks):
            if sum(1 for pr in prs if pr and pr in ct) >= need:
                probe_attrib[gold].append(c.get("filename", ""))
                break

    manifest = list(csv.DictReader((ING / "assets_manifest_v1.csv").open(encoding="utf-8-sig")))
    rows = []
    for m in manifest:
        asset = m["asset_id"]
        p = by_asset.get(asset)
        text = norm(p["text"]) if p else ""
        gold = f"{m['doc_id']}#P{m['page_no']}"
        origin = m["sample_origin"]
        ingested = page_ingested(m["doc_id"], int(m["page_no"]))
        hit_files = attr_by_page.get(gold) or probe_attrib.get(gold) or []
        hit = bool(hit_files)
        hit_file = hit_files[0] if hit_files else ""
        if origin == "native_text":
            if hit:
                status = "有效解析"
            elif not ingested:
                status = "文档未入库（试点范围外）"
            else:
                status = "入库成功但页面无有效文本"
        else:
            status = "入库成功但页面无有效文本" if ingested else "文档未入库（试点范围外）"
        rows.append({"asset_id": asset, "doc_id": m["doc_id"], "page_no": m["page_no"],
                     "asset_type": m["asset_type"], "sample_origin": origin,
                     "page_chars": len(text), "doc_ingested": ingested, "e0_hit": hit,
                     "e0_offset_attr": "", "e0_status": status, "chunk_file": hit_file})

    out = ING / "e0_coverage.csv"
    with out.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    native_in = [r for r in rows if r["sample_origin"] == "native_text" and r["doc_ingested"]]
    n_hit = sum(1 for r in native_in if r["e0_hit"])
    print(f"[完成] {out}")
    print(f"已入库文档的原生文本页 {len(native_in)} 页中 E0 有效解析 {n_hit} 页"
          f"（覆盖率 {n_hit/max(len(native_in),1)*100:.1f}%）")
    print(f"未入库文档的原生页 {len([r for r in rows if r['sample_origin']=='native_text' and not r['doc_ingested']])} 页（不计入覆盖率先分母）")
    print(f"图片型页 {len([r for r in rows if r['sample_origin']!='native_text'])} 页（无文本层）")
    for r in native_in:
        if not r["e0_hit"]:
            print(f"  未命中: {r['asset_id']} [{r['e0_status']}]")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
