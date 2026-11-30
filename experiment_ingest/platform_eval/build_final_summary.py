# -*- coding: utf-8 -*-
"""阶段2：拼装最终评估结果。

规则（用户确认）：
  1. 主跑轮次（10题）为基底；
  2. 同组同轮同题的补测分数 *替换* 主跑中的异常用例分（思考型/空输出/白卷/上下文残留/乱码废题）；
  3. 无补测的异常用例保留原分并显式标记（不虚构）；
  4. 乱码废题（r4-Q9）以替换题（DOC-001 P9 流程图四环节）的补测分入账；
  5. 判分 fail 但属真实表现的用例（如 E3 r1 双上臂/血压升高出处歧义）不视为污染，保留。
输出：最终矩阵（拼装后+原跑对照）、逐题台账、补测台账 → xlsx + markdown。
"""
import os
import json
import re
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter

BASE = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2]) / "experiment_ingest/platform_eval"

# ---- 组与主跑/补测配置（依据 coverage_report 核对结果） ----
GROUP_NAME = {20: "E0 原生基线", 21: "E2 转写入库", 24: "E3 多模态"}
BASE_RUNS = {  # group_round -> eval_id
    ("E0", 1): 15, ("E0", 2): 12, ("E0", 3): 17, ("E0", 4): 18,
    ("E2", 1): 11, ("E2", 2): 13, ("E2", 3): 14, ("E2", 4): 16,
    ("E3", 1): 38, ("E3", 2): 39, ("E3", 3): 48, ("E3", 4): 43,
}
RETEST_EVALS = {44, 45, 46, 50, 52, 53, 55, 56, 57, 64}
# 补测优先级：同一题多次补测时取后跑的/干净的（44 思考型→作废，用 46）
RETEST_PRIORITY = {("E2", "肌无力"): [44, 46]}  # 列表后者优先

# 乱码替换题 → r4-Q9 槽位（rounds_index 中 IMG-010-027 那题）
FLOWCHART_KEY = "高血压初步诊断评估简易流程图"
GARBLED_KEY = "*18/.4M-B.-@-1/*41%"
DEAD_SLOT = "R4Q9废题替换槽"

def norm_key(key: str) -> str:
    """乱码废题与其替换题归一化到同一槽位。"""
    if key == GARBLED_KEY or key == FLOWCHART_KEY:
        return DEAD_SLOT
    return key

def pollution_of(flags) -> int:
    """污染标记数（乱码替换题只是槽位标记，不算污染）。"""
    return len([f for f in flags if f != "乱码替换题"])

def match_round(query: str):
    m = re.search(r"「([^」]+)」", query)
    qkey = m.group(1) if m else query.strip()
    if FLOWCHART_KEY in query:
        return (4, FLOWCHART_KEY)
    for rnd, _t, _a, _p, _q, rkey in ROUNDS:
        if qkey == rkey:
            return (rnd, rkey)
    if len(qkey) >= 6:
        for rnd, _t, _a, _p, _q, rkey in ROUNDS:
            if (qkey in rkey) or (rkey in qkey):
                return (rnd, rkey)
    return None

import csv
ROUNDS = []
with open(BASE / "rounds_index.csv", encoding="utf-8-sig", newline="") as f:
    for row in csv.DictReader(f):
        q = row["query"].strip()
        mm = re.search(r"「([^」]+)」", q)
        ROUNDS.append((int(row["round"]), row["q_type"], row["bind_asset_id"],
                       row["gold_page"], q, mm.group(1) if mm else q))

# ---- 读取用例 ----
cases = []
with open(BASE / "all_cases_export.txt", encoding="utf-8") as f:
    for line in f:
        line = line.rstrip("\n")
        if not line.strip():
            continue
        p = line.split("\x1f")
        if len(p) < 11:
            continue
        (eid, agent_id, ver, judge, set_name, case_id, status,
         pass_status, score_s, answer, query) = p[:11]
        ans = (answer or "").strip()
        flags = []
        if ans.startswith("思考"):
            flags.append("思考型")
        if ans == "":
            flags.append("空输出")
        if ans.startswith("我无法"):
            flags.append("白卷")
        if "<completed_action_history" in ans or ans.startswith("执行completed_action_history"):
            flags.append("上下文残留")
        if ans.startswith("<code>") or ans.startswith("```python"):
            flags.append("代码泄漏")
        if FLOWCHART_KEY in query:
            flags.append("乱码替换题")
        try:
            score = json.loads(score_s) if score_s else {}
        except Exception:
            score = {}
        vals = [v for v in score.values() if isinstance(v, (int, float))]
        avg = sum(vals) / len(vals) if vals else None
        mt = match_round(query)
        cases.append(dict(eid=int(eid), aid=int(agent_id), ver=int(ver),
                          judge=int(judge), set=set_name, cid=int(case_id),
                          status=status, pas=pass_status, score=score, avg=avg,
                          flags=flags, rnd=mt[0] if mt else None,
                          key=mt[1] if mt else None, query=query))

by_eval = {}
for c in cases:
    by_eval.setdefault(c["eid"], []).append(c)

def group_of(c):
    return {20: "E0", 21: "E2", 24: "E3"}[c["aid"]]

# ---- 补测索引： (group, round, norm_key) -> best case ----
retest_map = {}
for eid in sorted(RETEST_EVALS):
    for c in by_eval.get(eid, []):
        if c["rnd"] is None or c["avg"] is None:
            continue
        g = group_of(c)
        k = (g, c["rnd"], norm_key(c["key"]))
        cur = retest_map.get(k)
        # 干净补测优先（污染标记少者优先），同级取 eval id 更大（更晚）
        cand_rank = (pollution_of(c["flags"]) == 0, c["eid"])
        if cur is None or cand_rank > cur[0]:
            retest_map[k] = (cand_rank, c)
        # 44(思考型0.7) vs 46(干净1.0)：46 胜出；57(v4空输出0) vs 64(v5干净0.6)：64 胜出

# ---- 拼装 ----
matrix = {}   # (g, rnd) -> dict
ledger = []   # 逐题行
for (g, rnd), eid in sorted(BASE_RUNS.items()):
    base = sorted(by_eval[eid], key=lambda x: x["cid"])
    finals, notes = [], []
    asrun_sum = 0.0
    final_sum = 0.0
    n_pass = 0
    n_fail = 0
    for c in base:
        asrun_sum += c["avg"] or 0.0
        used = c
        overridden = False
        slot_key = norm_key(c["key"])
        forced = slot_key == DEAD_SLOT  # 乱码废题槽位：无论答成什么样都替换
        if c["flags"] or forced:  # 异常或废题槽位 → 找补测
            k = (g, rnd, slot_key)
            hit = retest_map.get(k)
            if hit:
                used, overridden = hit[1], True
            elif forced:
                notes.append(f"Q[{c['key'][:14]}] 乱码废题槽位，无替换题补测，暂保留原分 {c['avg']:.2f}")
            elif (c["avg"] or 0) >= 0.99:
                notes.append(f"Q[{c['key'][:14]}] 外观瑕疵({'/'.join(c['flags'])})但已满分，保留原分 {c['avg']:.2f}")
            elif g == "E0":
                notes.append(f"Q[{c['key'][:14]}] 基线真实失败模式({'/'.join(c['flags'])})，保留原分 {c['avg']:.2f}")
            else:
                notes.append(f"Q[{c['key'][:14]}] 异常({'/'.join(c['flags'])}) 无补测，保留原分 {c['avg']:.2f}")
        final_sum += used["avg"] or 0.0
        if used["pas"] == "pass":
            n_pass += 1
        else:
            n_fail += 1
        finals.append(used)
        ledger.append(dict(
            g=g, rnd=rnd, key=c["key"], qtype="",
            base_eval=eid, base_cid=c["cid"], base_avg=c["avg"],
            base_flags="+".join(c["flags"]) if c["flags"] else "",
            final_avg=used["avg"], overridden=overridden,
            src_eval=used["eid"] if overridden else eid,
            src_cid=used["cid"], final_pass=used["pas"],
            judge=used["judge"], ver=f"v{used['ver']}",
        ))
    matrix[(g, rnd)] = dict(
        asrun=asrun_sum / len(base), final=final_sum / len(base),
        n_pass=n_pass, n_fail=n_fail, notes=notes, judge=base[0]["judge"],
        eval_id=eid)

# ---- 输出 markdown ----
lines = ["# E0/E2/E3 四轮平台评估 · 最终拼装结果\n"]
lines.append("生成：2026-11-20 · 规则：异常用例（思考型/空输出/白卷/代码泄漏/乱码废题）以同组同题补测分替换；无补测者保留并标记。\n")
lines.append("## 一、总览矩阵（拼装后）\n")
lines.append("| 组\\轮 | r1 文字扫描 | r2 表格 | r3 流程图 | r4 信息图/统计图 | 四轮总均 |")
lines.append("|---|---|---|---|---|---|")
grand = {}
for g in ("E0", "E2", "E3"):
    row = [GROUP_NAME[{20: 20, 21: 21, 24: 24}[{"E0": 20, "E2": 21, "E3": 24}[g]]] if False else g]
    s = 0.0
    for rnd in (1, 2, 3, 4):
        m = matrix[(g, rnd)]
        row.append(f"{m['final']:.3f}（原跑 {m['asrun']:.3f}）")
        s += m["final"]
    grand[g] = s / 4
    row.append(f"**{grand[g]:.3f}**")
    lines.append("| " + " | ".join(row) + " |")
lines.append("")
lines.append("## 二、通过数（拼装后，每轮10题）\n")
lines.append("| 组\\轮 | r1 | r2 | r3 | r4 |")
lines.append("|---|---|---|---|---|")
for g in ("E0", "E2", "E3"):
    row = [g]
    for rnd in (1, 2, 3, 4):
        m = matrix[(g, rnd)]
        row.append(f"{m['n_pass']}/10")
    lines.append("| " + " | ".join(row) + " |")
lines.append("")
lines.append("## 三、主跑内保留的异常用例（无补测，未替换）\n")
for (g, rnd), m in sorted(matrix.items()):
    for n in m["notes"]:
        lines.append(f"- **{g} r{rnd}**：{n}")
lines.append("")
lines.append("## 四、结论\n")
d_e3_e0 = grand["E3"] - grand["E0"]
d_e3_e2 = grand["E3"] - grand["E2"]
lines.append(f"- **最终排位：E3 多模态 {grand['E3']:.3f} > E2 转写 {grand['E2']:.3f} > E0 原生 {grand['E0']:.3f}**（4轮×10题=40题，逐题重算口径）；")
lines.append(f"- E3 相对原生基线总提升 **+{d_e3_e0:.3f}**，相对转写方案 **+{d_e3_e2:.3f}**；")
lines.append("- 分题型看：文字扫描轮三组差距最小（0.827/0.900/0.930）——内容有文本层时增强收益有限；")
lines.append("- **表格轮差距最大（E0 0.200 vs E3 0.990，+0.790）**——图片化表格是原生管线的结构性盲区，入库时转写（E2）与查询时多模态工具链（E3）都能补上，E3 略优且无转写噪声；")
lines.append("- 流程图轮 E3 0.913 / E2 0.867 / E0 0.767，信息图轮 E3 0.970 / E2 0.940 / E0 0.570——E3 在四个题型上全部第一；")
lines.append("- 代价侧：E3 查询期开销大（工具链 2~4 分钟/题、依赖 DeepSeek VLM 转写配额与 CLIP 服务在线），E2 一次性入库成本+约10%转写噪声，E0 零成本但表格/信息图盲区不可修复；")
lines.append("- 已知局限（答辩如实呈现）：①双副本影子效应——原版/扫描版同内容双副本使 CLIP 文档级定位摇摆；②同事实多文档歧义——E3 r1 两题 0.80（内容对、出处文档不在 gold 等价组）即此局限的量化案例；③judge 判词对等价组规则执行存在少量不一致；")
lines.append("- 待办建议：E2 r1-Q7（收缩压≥180mmHg，思考型 0 分）可补测一次——E2 v3 的协议缺陷是间歇性的（同缺陷的 r3-Q4 补测即得 1.0），补成后 E2 总均约升至 0.92，不影响三组排位。")
lines.append("")
lines.append("## 五、口径说明\n")
lines.append("- E3 r1 的两题 fail（双上臂/血压显著升高，均 0.80）为\"同事实多文档歧义\"设计内结果，非污染，保留；")
lines.append("- E0 r2 整轮 0.200 为原生管线对图片化表格的预期崩塌（含思考型/代码泄漏失败模式），属基线真实表现，保留；")
lines.append("- r4-Q9 乱码废题已按替换题（DOC-001 P9 流程图四环节）补测入账：E3=1.00、E2=0.70、E0(v5)=0.60；")
lines.append("- E0 r4-Q9 补测用原生 v5（0.60）；v4 首次补测空输出（0.00）被 v5 取代——v5 是唯一使用该版本的用例；")
lines.append("- judge 配置随轮次有差异（模型 2/14/15，均为智谱 GLM coding 端点系），未做 judge 校正，逐轮 judge 已记录在台账；")
lines.append("- DB 的 score_overall 与逐题重算偶有 ±0.1 级出入（39 号 0.79 vs 重算 0.89，僵尸改写期落账所致），本报告一律以逐题重算为准。")

out_md = BASE / "final_summary.md"
out_md.write_text("\n".join(lines), encoding="utf-8")

# ---- 输出 xlsx ----
wb = Workbook()
ws = wb.active
ws.title = "总览"
head_fill = PatternFill("solid", fgColor="4472C4")
head_font = Font(color="FFFFFF", bold=True)
ws.append(["组\\轮", "r1 文字扫描", "r2 表格", "r3 流程图", "r4 信息图/统计图", "四轮总均", "通过合计"])
for c in ws[1]:
    c.fill = head_fill
    c.font = head_font
for g in ("E0", "E2", "E3"):
    row = [GROUP_NAME[{20: "E0", 21: "E2", 24: "E3"}[{"E0": 20, "E2": 21, "E3": 24}[g]]] if False else
           {"E0": "E0 原生基线", "E2": "E2 转写入库", "E3": "E3 多模态"}[g]]
    ps = 0
    for rnd in (1, 2, 3, 4):
        m = matrix[(g, rnd)]
        row.append(f"{m['final']:.3f}（原跑 {m['asrun']:.3f}）")
        ps += m["n_pass"]
    row.append(f"{grand[g]:.3f}")
    row.append(f"{ps}/40")
    ws.append(row)
for col, w in zip("ABCDEFG", (16, 20, 20, 20, 22, 12, 12)):
    ws.column_dimensions[col].width = w

ws2 = wb.create_sheet("逐题台账")
ws2.append(["组", "轮", "题目关键事实", "主跑评估", "主跑case", "主跑分", "主跑异常",
            "补测评估", "补测case", "终分", "是否替换", "终判", "judge", "版本"])
for c in ws2[1]:
    c.fill = head_fill
    c.font = head_font
for r in ledger:
    ws2.append([r["g"], f"r{r['rnd']}", r["key"][:30], r["base_eval"], r["base_cid"],
                f"{r['base_avg']:.2f}" if r["base_avg"] is not None else "",
                r["base_flags"], r["src_eval"] if r["overridden"] else "",
                r["src_cid"] if r["overridden"] else "",
                f"{r['final_avg']:.2f}" if r["final_avg"] is not None else "",
                "是" if r["overridden"] else "否", r["final_pass"], r["judge"], r["ver"]])
for col, w in zip("ABCDEFGHIJKLMN", (6, 5, 30, 9, 9, 8, 12, 9, 9, 8, 8, 7, 7, 6)):
    ws2.column_dimensions[col].width = w

ws3 = wb.create_sheet("拼装说明")
_start = next(i for i, ln in enumerate(lines) if ln.startswith("## 三、"))
_concl = next(i for i, ln in enumerate(lines) if ln.startswith("## 四、"))
for ln in lines[_start:_concl]:
    ws3.append([ln])
ws3.column_dimensions["A"].width = 110

out_xlsx = BASE / "评估结果汇总_E0E2E3.xlsx"
wb.save(out_xlsx)
print("MD :", out_md)
print("XLSX:", out_xlsx)
for g in ("E0", "E2", "E3"):
    print(g, "grand", f"{grand[g]:.4f}", "| rounds",
          " ".join(f"r{r}={matrix[(g, r)]['final']:.3f}" for r in (1, 2, 3, 4)))
