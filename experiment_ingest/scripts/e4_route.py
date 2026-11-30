# -*- coding: utf-8 -*-
"""
E4 自适应路由脚本 v1（V1.1 方案 5.3/5.4 实现；v0 → v1 变更见下）。

v0 → v1 变更（2026-11-20）：
  1. Q 特征从静态猜测（native=0.9 / 图片=0.5）升级为**实测回填**：
     - 有 VLM 转写文本的页（page_texts.jsonl）用中文占比作为转写置信度；
     - 乱码页（如 DOC-010 P27，中文占比 ~0.1）被自动识别。
  2. 新增 BLOCK 路由：中文占比 < 0.25 的页判为乱码/死页，禁止入库与出题
     （来源：r4-Q9 乱码死题事故——agent 探索 17 分钟空手而归）。
  3. 扩展到 280 页全池（routes_pool.csv）：未转写扫描页按版面特征预估并标记"待试转写回填"。
  4. 保留 v0 的 L/V/T 与优先级、三档审核预算（方案 5.4），预算对象排除 BLOCK 页。

规则（方案 5.3 + v1 修订）：
  转写实测中文占比 < 0.25              -> BLOCK 拦截（乱码/死页，转人工）
  L高且关键含义依赖空间布局            -> E3 图像 chunk
  Q低 V高                              -> 重新解析/人工审核队列
  Q低 V低 多次失败                     -> 暂缓入库
  其余（Q高L低 或 Q中可表达）          -> E2 转写（Q中进抽样审核）
优先级（方案 5.4）：Priority = (V * L * dQ) / max(T, 0.1)

运行： python experiment_ingest/scripts/e4_route.py
"""
import os
from pathlib import Path
import csv
import json
import re
import sys
from collections import Counter

ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2])
ING = ROOT / "experiment_ingest"

L_BY_TYPE = {"flowchart": 0.8, "table": 0.5, "text_scan": 0.2, "chart": 0.6, "infographic": 0.6}
T_BY_TYPE = {"text_scan": 5, "chart": 10, "infographic": 10, "table": 15, "flowchart": 20}
V_BY_IMPORTANCE = {"high": 0.9, "important": 0.6, "normal": 0.3}

ZH_BLOCK_TEXT = 0.25    # v1.1：文字类页（text_scan/flowchart 扫描件）乱码阈值
ZH_BLOCK_TABLE = 0.20   # v1.1：表格/图表类页乱码阈值（数字为主，中文占比天然偏低）
TABLE_FAMILY = {"table", "chart", "infographic"}
DIGIT_EVIDENCE = 15     # v1.1：转写含 ≥15 个数字即视作表格结构保真的证据


def zh_ratio(text: str) -> float:
    """中文占非空白字符比例。"""
    t = re.sub(r"\s+", "", text or "")
    if not t:
        return 0.0
    zh = sum(1 for ch in t if "\u4e00" <= ch <= "\u9fff")
    return zh / len(t)


def load_transcribed() -> dict:
    """page_texts.jsonl → {(doc_id, page_no): (中文占比, 数字个数)}（仅已转写页）。"""
    out = {}
    src = ING / "page_texts.jsonl"
    if src.exists():
        for line in src.read_text(encoding="utf-8").splitlines():
            try:
                d = json.loads(line)
                t = d.get("text", "") or ""
                digits = sum(1 for ch in t if ch.isdigit())
                out[(d["doc_id"], int(d["page_no"]))] = (zh_ratio(t), digits)
            except Exception:
                continue
    return out


def q_of(row, measured: tuple | None):
    """v1.1：优先用实测特征（中文占比+数字证据）；native_text=0.9；未转写图片页=0.5。"""
    if row.get("q_override"):
        return float(row["q_override"]), "人工覆盖"
    if measured is not None:
        zh, digits = measured
        if row["asset_type"] in TABLE_FAMILY:
            # v1.1：表格/图表类页——数字为主是正常形态，数字个数是结构保真证据
            conf = max(zh, min(0.9, digits / DIGIT_EVIDENCE * 0.9))
            return round(max(conf, 0.1), 2), f"实测(中文{zh:.2f}/数字{digits})"
        return max(round(zh, 2), 0.1), "实测中文占比回填"
    if row["sample_origin"] == "native_text":
        return 0.9, "文本层启发"
    return 0.5, "未转写启发(待试转写回填)"


def l_of(row):
    if row.get("l_override"):
        return float(row["l_override"])
    return L_BY_TYPE.get(row["asset_type"], 0.5)


def v_of(row):
    return V_BY_IMPORTANCE.get((row.get("importance") or "").strip().lower(), 0.5)


def route_of(row, q, l, v, measured):
    zh = measured[0] if measured else None
    is_table_family = row["asset_type"] in TABLE_FAMILY
    is_native_text = row["sample_origin"] == "native_text"
    # v1.1 BLOCK：类型感知乱码阈值（表格类页数字为主，阈值放宽）
    if zh is not None:
        limit = ZH_BLOCK_TABLE if is_table_family else ZH_BLOCK_TEXT
        if zh < limit:
            return "BLOCK", f"转写中文占比 {zh:.2f} < {limit}，疑似乱码/死页，禁入出题"
    # v1.1：原生文本层页不走 E3——文字轨已有内容（肌无力案例 6 胜 1 负实证）
    if is_native_text:
        extra = "；Q 中等进抽样审核" if q < 0.75 else ""
        return "E2", f"文本层 {row.get('asset_type','')} 内容可文本表达，转写/文本轨{extra}"
    if l >= 0.7:                      # 扫描件的关键视觉结构 -> E3
        return "E3", f"L={l:.1f} 高（{row['asset_type']}），保留图像检索"
    if is_table_family and (zh or 0) >= 0.25:
        return "E2", f"表格类转写可表达(中文 {zh:.2f})，转写入库"
    if q < 0.5 and v >= 0.6:          # Q低V高 -> 重解析/人工审核
        return "REVIEW", f"Q={q:.1f} 低 且 V={v:.1f} 高，转重解析/人工审核"
    if q < 0.5 and v < 0.6:
        return "HOLD", f"Q={q:.1f} 低 且 V={v:.1f} 低，暂缓入库"
    extra = "；Q 中等进抽样审核" if q < 0.75 else ""
    return "E2", f"L={l:.1f} 可文本表达，转写入库{extra}"


def build_rows(rows, measured_map):
    out_rows = []
    for r in rows:
        key = (r["doc_id"], int(r["page_no"]))
        measured = measured_map.get(key)
        q, q_src = q_of(r, measured)
        l, v = l_of(r), v_of(r)
        t = T_BY_TYPE.get(r["asset_type"], 10)
        dq = 0.5                      # 预期审核增益初值，后续用真实审核日志回填
        route, reason = route_of(r, q, l, v, measured)
        priority = (v * l * dq) / max(t, 0.1)
        out_rows.append({
            "asset_id": r.get("asset_id", ""), "doc_id": r["doc_id"], "page_no": r["page_no"],
            "asset_type": r.get("asset_type", ""), "sample_origin": r["sample_origin"],
            "Q": round(q, 2), "Q来源": q_src, "L": round(l, 2), "V": round(v, 2), "T_min": t,
            "route": route, "priority": round(priority, 4), "reason": reason,
            "budget_25": "", "budget_50": "", "budget_100": "",
        })
    return out_rows


def assign_budget(out_rows):
    """三档预算贪心选取（预算 = 可审核页时间总和的 25/50/100%，排除 BLOCK/HOLD）。"""
    eligible = [x for x in out_rows if x["route"] in ("E2", "E3", "REVIEW")]
    total_t = sum(x["T_min"] for x in eligible)
    for frac, col in [(0.25, "budget_25"), (0.5, "budget_50"), (1.0, "budget_100")]:
        budget = total_t * frac
        acc = 0
        for x in sorted(eligible, key=lambda y: -y["priority"]):
            if acc + x["T_min"] <= budget:
                x[col] = "审"
                acc += x["T_min"]
        print(f"预算 {int(frac*100)}%（{budget:.0f} 分钟）：入选 {sum(1 for x in eligible if x[col]=='审')} 页")


def main():
    measured_map = load_transcribed()
    print(f"已转写页实测置信度：{len(measured_map)} 页")

    # —— 40 页精选池（正式路由）——
    src = ING / "assets_manifest_v1.csv"
    if not src.exists():
        src = ING / "assets_manifest_v0.csv"
        print(f"[提示] manifest_v1 不存在，先用 {src.name}（结果仅示意）")
    rows = list(csv.DictReader(src.open(encoding="utf-8-sig")))
    rows = [r for r in rows if (r.get("selected") or "selected") == "selected"]
    out_rows = build_rows(rows, measured_map)
    assign_budget(out_rows)
    out_rows.sort(key=lambda x: -x["priority"])
    out = ING / "routes_v1.csv"
    with out.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(out_rows[0].keys()))
        w.writeheader()
        w.writerows(out_rows)
    print(f"[精选池] {len(out_rows)} 页路由 -> {out.name}")
    print("路由分布:", dict(Counter(x["route"] for x in out_rows)))
    for x in out_rows:
        if x["route"] in ("BLOCK", "REVIEW", "HOLD"):
            print(f"  [{x['route']}] {x['doc_id']} P{x['page_no']} {x['asset_type']} Q={x['Q']} —— {x['reason']}")

    # —— 280 页全池（扩展扫描，标记待回填）——
    pool = list(csv.DictReader((ING / "page_pool.csv").open(encoding="utf-8-sig")))
    pool_rows = []
    for r in pool:
        key = (r["doc_id"], int(r["page_no"]))
        m = measured_map.get(key)
        zh = m[0] if m else None
        native_chars = int(r.get("text_chars") or 0)
        if native_chars >= 200:
            route, q = "NATIVE", 0.9
        elif zh is not None and zh < ZH_BLOCK_TABLE:
            route, q = "BLOCK", round(max(zh, 0.1), 2)
        elif zh is not None:
            route, q = "E2", round(max(zh, 0.1), 2)
        else:
            route, q = "PENDING", 0.5   # 未转写扫描页：待试转写回填后二次路由
        pool_rows.append({"doc_id": r["doc_id"], "page_no": r["page_no"],
                          "route": route, "Q": q,
                          "text_chars": native_chars, "n_tables": r.get("n_tables", "")})
    pool_out = ING / "routes_pool.csv"
    with pool_out.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(pool_rows[0].keys()))
        w.writeheader()
        w.writerows(pool_rows)
    print(f"[全池] {len(pool_rows)} 页 -> {pool_out.name}")
    print("全池分布:", dict(Counter(x["route"] for x in pool_rows)))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
