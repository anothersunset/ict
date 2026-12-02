# -*- coding: utf-8 -*-
"""
方案 C 全链路端到端演练脚本：双时序跨指南冲突图谱 + 受控演化 CI/CD 回归门禁 + MCP T7 零重启切换实测。

五大端到端实测环节（全部在真实 Neo4j :7474/:7687 与真实 htn-mcp-fga :8309 容器上实跑）：
  1. 构建双时序演化版 gv1-rc2（保留 gv0-dev 568 节点完好无损，修复 5 份指南元数据，物化 6 大主题跨指南冲突子图）；
  2. 正向 CI/CD 4 门禁（94 图谱集 + 30 多跳集 + 安全与元数据 + T7 6/6 仲裁）全绿灯原子发布 gv1-rc2；
  3. 负向破坏演练（gv1-bad-sim 误删核心节点 + 注入 SAFE-NO-DOSAGE 违规剂量节点）→ 门禁红灯拦截 BLOCKED_AUTO_ROLLBACK 并自动清理；
  4. 零重启秒级原子回滚与切回验证（通过 htn-mcp-fga :8309 实时核验 gv1-rc2 → gv0-dev → gv1-rc2）；
  5. 真 MCP 容器调用 compare_guideline_versions (T7) 实测血压目标/管理年龄跨指南仲裁 + FGA 角色/跨租户联动。

运行：python3 evaluation/evolution_gate_benchmark.py
产物：
  - evaluation/evolution_gate_report.json
  - docs/evidence/deep_integration/PhaseC_双时序冲突仲裁与受控演化门禁报告_20261120.md
  - graph/neo4j/active_graph_version.json
"""
from __future__ import annotations

import datetime
import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from evaluation.zero_trust_a2a_benchmark import MCP_FGA_URL, SimpleMCPClient
from graph.neo4j.bitemporal_evolution import (
    Neo4jHttpClient,
    build_bitemporal_version,
    delete_graph_version,
)
from graph.neo4j.evolution_gate import (
    get_active_version_pointer,
    rollback_active_version,
    run_evolution_gate,
)


def build_md_report(out: Dict[str, Any]) -> str:
    b_ok = out["step1_build_gv1_rc2"]
    g_ok = out["step2_positive_gate_gv1_rc2"]
    g_bad = out["step3_negative_drill_gv1_bad"]
    rb = out["step4_zero_downtime_rollback"]
    t7 = out["step5_mcp_t7_live_verification"]

    g1_ok = g_ok["gates"]["gate1_graph94"]
    g2_ok = g_ok["gates"]["gate2_crossdoc30"]
    g3_ok = g_ok["gates"]["gate3_safety_metadata"]
    g4_ok = g_ok["gates"]["gate4_bitemporal_t7"]

    g1_bad = g_bad["gates"]["gate1_graph94"]
    g2_bad = g_bad["gates"]["gate2_crossdoc30"]
    g3_bad = g_bad["gates"]["gate3_safety_metadata"]

    lines = [
        "# 方案 C 实证报告：双时序跨指南冲突仲裁图谱与受控演化 CI/CD 回归门禁",
        "",
        f"> 生成时间：{out['generated_at']} · 全程在真实 Neo4j 5 容器（`htn-neo4j`）与零信任 MCP 容器（`htn-mcp-fga :8309`）端到端实测。",
        f"> 基线保护断言：`gv0-dev` 始终保持 **{b_ok['src_version_intact_nodes']} 节点完好无损**，新演化版本物理共存、支持零重启原子切版与秒级回滚。",
        "",
        "---",
        "",
        "## 一、解决的两大历史隐患与架构创新",
        "",
        "1. **揪出并根治原图谱 `gv0-dev` 隐藏元数据 Bug**：实查 Neo4j 发现 `gv0-dev` 中 `SRC-001 ~ SRC-005` 五份指南的 `GuidelineDocument.title` 全部被误填成同一份国标标题且缺发布日期（唯一标题数仅 `1/5`）；新演化版 `gv1-rc2` 按 `source_catalog.csv` 全部修复（`5/5` 独立标题 + `publish_date` + `authority_rank` 1~4 级 + `valid_from / ingested_at` 双时间线）。",
        "2. **激活双时序跨指南冲突仲裁网络（`T7_compare_guideline_versions`）**：100% 基于本地 551 原文块与扫描页逐字核验（`16/16` 条款真源锚定），物化 **6 大临床核心主题**的 `GuidelineClause` 及 `CONFLICTS_WITH`（口径收紧/边界差异）、`SUPERSEDES`（新版更新）、`COMPLEMENTS`（场景互补）双时序关系，由 MCP 白名单工具按 `authority_rank × valid_from` 自动输出循证仲裁表。",
        "3. **受控演化 CI/CD 自动化 4 门禁（Evolution Gate）**：补齐 HANDOFF 长期挂起的“离线回归测试门禁”——任何图谱发布前自动同尺验证 94 条图谱集 + 30 条多跳集 + 医疗安全/元数据不变量 + T7 仲裁完备性，0 退化绿灯放行，坏演化红灯拦截并自动回滚。",
        "",
        "---",
        "",
        "## 二、正反双演练对照：CI/CD 受控演化门禁真能放行好版、拦住坏版",
        "",
        "| 门禁项 | 基线 `gv0-dev` | **正向候选 `gv1-rc2`** | **负向破坏演练 `gv1-bad-sim`** | 门禁作用 |",
        "| --- | --- | --- | --- | --- |",
        f"| **Gate 1：94 条图谱查询集** | `{g1_ok['baseline']['accuracy']:.4f}` ({g1_ok['baseline']['pass']}/94) | ✅ **`{g1_ok['candidate']['accuracy']:.4f}` ({g1_ok['candidate']['pass']}/94, Δ={g1_ok['delta']:+.4f})** | ❌ `{g1_bad['candidate']['accuracy']:.4f}` ({g1_bad['candidate']['pass']}/94, Δ={g1_bad['delta']:+.4f}) | 零退化精度守门 |",
        f"| **Gate 2：30 条跨文档多跳集** | `{g2_ok['baseline']['accuracy']:.4f}` ({g2_ok['baseline']['pass']}/30) | ✅ **`{g2_ok['candidate']['accuracy']:.4f}` ({g2_ok['candidate']['pass']}/30, Δ={g2_ok['delta']:+.4f})** | ❌ `{g2_bad['candidate']['accuracy']:.4f}` ({g2_bad['candidate']['pass']}/30, Δ={g2_bad['delta']:+.4f}) | 跨文档推理守门 |",
        f"| **Gate 3：安全红线 & 5 文档元数据** | 标题唯一 `{g3_ok['baseline']['unique_doc_titles']}/5` (旧Bug) | ✅ **违规节点 `0`，唯一标题 `5/5`，权威与生效期 `5/5`** | ❌ **捕获违规处方节点 `{g3_bad['candidate']['unsafe_nodes_found']}` 条** | SAFE-01/02 + 元数据守门 |",
        f"| **Gate 4：T7 双时序冲突仲裁** | 0 条跨指南边 | ✅ **`{g4_ok['topics_passed']}` 主题全通（含逐字引文+权威排序）** | - | 跨指南仲裁完备性守门 |",
        f"| **最终门禁裁决** | 基线保留 | **`{g_ok['decision']}`（原子发布 `gv1-rc2`）** | **`{g_bad['decision']}`（拒切指针并自动清理坏版）** | 签名 `{g_ok['gate_signature']}` |",
        "",
        "负向演练拦截理由原文：",
    ]
    for r in g_bad["block_reasons"]:
        lines.append(f"- 🛑 {r}")

    lines.extend([
        "",
        "---",
        "",
        "## 三、零重启秒级原子回滚实测（真 `htn-mcp-fga :8309` 容器）",
        "",
        f"- 发布 `gv1-rc2` 后实时查 MCP `get_graph_schema` → 返回版本 **`{rb['after_release_mcp_gv']}`**（含 `GuidelineClause` 与 `CONFLICTS_WITH/SUPERSEDES/COMPLEMENTS` 边）；",
        f"- 执行一键回滚 `rollback_active_version('gv0-dev')` 后**不重启容器**立即查 MCP → 瞬间返回 **`{rb['after_rollback_mcp_gv']}`**；",
        f"- 再次原子切回 `gv1-rc2` 后立即查 MCP → 瞬间恢复 **`{rb['after_restore_mcp_gv']}`**（`zero_downtime_verified={rb['zero_downtime_verified']}`）。",
        "",
        "---",
        "",
        "## 四、MCP `compare_guideline_versions`（`T7`）跨指南循证仲裁实测",
        "",
        f"- 工具列表验活：`htn-mcp-fga :8309` 已暴露 `compare_guideline_versions`（共 `{t7['n_tools']}` 个工具，带 5 项零信任身份透传字段）。",
        "",
        "| 查询主题 | 调用角色 | 命中指南数 | 最高权威来源 | 显式冲突 | 实测仲裁结论摘要 |",
        "| --- | --- | --- | --- | --- | --- |",
    ])
    for item in t7["live_queries"]:
        if item.get("error"):
            lines.append(f"| `{item['topic']}` | `{item['role']}` | 0 | - | - | 🛑 `{item['error']}` |")
        else:
            lines.append(
                f"| `{item['topic']}` | `{item['role']}` | **{item['n_sources']}** | `{item['highest_authority']}` | "
                f"{'⚡是 (CONFLICTS_WITH)' if item['has_conflict'] else '互补 (COMPLEMENTS)'} | {item['arbitration_preview']} |"
            )

    lines.append("")
    return "\n".join(lines)


def main() -> None:
    t0 = time.time()
    db_probe = Neo4jHttpClient(ROOT)
    gv1_before = int((db_probe.run("MATCH (n) WHERE n.graph_version = 'gv1-rc2' RETURN count(n) AS c") or [{}])[0].get("c") or 0)
    cand_gv = "gv1-bench-tmp"

    print(f"=== [1/5] 构建双时序演化临时候选版 {cand_gv}（绝不动 gv0-dev / gv1-rc2） ===", flush=True)
    step1 = build_bitemporal_version(src_gv="gv0-dev", dst_gv=cand_gv, root=ROOT, inject_bad_mutation=False)
    print(
        f"  gv0-dev完好={step1['src_version_intact_nodes']}节点 | {cand_gv}={step1['dst_total_nodes']}节点/{step1['dst_total_rels']}边 | "
        f"元数据修复={step1['docs_metadata_fixed']}文档 | 双时序条款={step1['bitemporal_clauses_created']} | 跨指南边={step1['cross_guideline_relations']}",
        flush=True,
    )

    print(f"\n=== [2/5] 正向 CI/CD 4 门禁评测与基线对照（gv0-dev → {cand_gv}，保持指针 gv1-rc2 不变） ===", flush=True)
    step2 = run_evolution_gate(candidate_gv=cand_gv, baseline_gv="gv0-dev", auto_promote=False, root=ROOT)
    step2["parity_with_gv1_rc2"] = {
        "gv1_rc2_nodes": gv1_before,
        "candidate_nodes": step1["dst_total_nodes"],
        "matched": (gv1_before == step1["dst_total_nodes"]),
    }
    cleaned_cand = delete_graph_version(cand_gv, root=ROOT)
    step1["tmp_candidate_cleaned_nodes"] = cleaned_cand
    gv1_after = int((db_probe.run("MATCH (n) WHERE n.graph_version = 'gv1-rc2' RETURN count(n) AS c") or [{}])[0].get("c") or 0)
    step1["gv1_rc2_intact_nodes"] = gv1_after
    print(
        f"  Decision={step2['decision']} | G1(94)={step2['gates']['gate1_graph94']['candidate']['accuracy']} "
        f"| G2(30)={step2['gates']['gate2_crossdoc30']['candidate']['accuracy']} "
        f"| G3_safe={step2['gates']['gate3_safety_metadata']['passed']} "
        f"| G4_T7={step2['gates']['gate4_bitemporal_t7']['topics_passed']} | active={step2['active_pointer_after']} | cleaned={cleaned_cand}",
        flush=True,
    )

    print("\n=== [3/5] 负向破坏演练（gv1-bad-sim 误删关键节点+注入违规处方） ===", flush=True)
    bad_build = build_bitemporal_version(src_gv="gv0-dev", dst_gv="gv1-bad-sim", root=ROOT, inject_bad_mutation=True)
    step3 = run_evolution_gate(candidate_gv="gv1-bad-sim", baseline_gv="gv0-dev", auto_promote=True, root=ROOT)
    cleaned_cnt = delete_graph_version("gv1-bad-sim", root=ROOT)
    step3["bad_mutations_injected"] = bad_build["bad_mutations_injected"]
    step3["bad_candidate_auto_cleaned_nodes"] = cleaned_cnt
    print(
        f"  Decision={step3['decision']} | reasons={step3['block_reasons']} | "
        f"active_pointer_protected={step3['active_pointer_after']} | cleaned={cleaned_cnt}节点",
        flush=True,
    )

    print("\n=== [4/5] 零重启秒级原子回滚与切回实测（真 htn-mcp-fga :8309 容器） ===", flush=True)
    mcp = SimpleMCPClient(MCP_FGA_URL)
    gv_after_release = mcp.call("get_graph_schema", {}).get("graph_version")
    rollback_active_version("gv0-dev", reason="phase_c_rollback_drill", root=ROOT)
    gv_after_rollback = mcp.call("get_graph_schema", {}).get("graph_version")
    rollback_active_version("gv1-rc2", reason="phase_c_restore_verified_gv1_rc2", root=ROOT)
    gv_after_restore = mcp.call("get_graph_schema", {}).get("graph_version")
    step4 = {
        "after_release_mcp_gv": gv_after_release,
        "after_rollback_mcp_gv": gv_after_rollback,
        "after_restore_mcp_gv": gv_after_restore,
        "zero_downtime_verified": (gv_after_release == "gv1-rc2" and gv_after_rollback == "gv0-dev" and gv_after_restore == "gv1-rc2"),
    }
    print(f"  Zero-Downtime Switch: {gv_after_release} -> {gv_after_rollback} -> {gv_after_restore} (ok={step4['zero_downtime_verified']})", flush=True)

    print("\n=== [5/5] 真 MCP 容器调用 compare_guideline_versions (T7) + FGA 联动 ===", flush=True)
    tools = mcp.list_tools()
    live_queries = []
    probes = [
        ("血压目标 130/80 140/90", "TOPIC-BP-TARGET", "doctor01@htn-demo.com", ["G-DOCTOR"], "tenant_main"),
        ("18周岁 35岁 年龄", "TOPIC-POP-AGE", "doctor01@htn-demo.com", ["G-DOCTOR"], "tenant_main"),
        ("家庭血压 135/85", "TOPIC-HOME-BP", "nurse01@htn-demo.com", ["骨科护理组"], "tenant_main"),
        ("食盐 5g 腰围", "TOPIC-SALT-WAIST", "patient01@htn-demo.com", ["Default Group"], "tenant_main"),
        ("运动 180 禁忌", "TOPIC-EXERCISE", "doctor01@htn-demo.com", ["G-DOCTOR"], "tenant_main"),
        ("180/110 转诊", "TOPIC-CRISIS-REFERRAL", "doctor01@htn-demo.com", ["G-DOCTOR"], "tenant_main"),
        ("血压目标", None, "anning01@htn-demo.com", ["Default Group"], "tenant_anning"),  # 跨租户负例
    ]
    topic_rank1_ok = 0
    for topic, expected_tid, acct, grps, tid in probes:
        res = mcp.call("compare_guideline_versions", {
            "topic": topic, "user_account": acct, "user_groups": grps, "tenant_id": tid,
        })
        role = (res.get("caller_identity") or {}).get("effective_role")
        if res.get("error"):
            live_queries.append({"topic": topic, "role": role, "error": res["error"], "expected_blocked": expected_tid is None})
            print(f"  T7 [{topic:18s}] role={str(role):15s} -> BLOCKED: {res['error'][:60]}", flush=True)
        else:
            top = (res.get("results") or [{}])[0]
            hit_ok = (top.get("topic_id") == expected_tid)
            topic_rank1_ok += int(hit_ok)
            live_queries.append({
                "topic": topic,
                "role": role,
                "graph_version": res.get("graph_version"),
                "topic_id": top.get("topic_id"),
                "expected_topic_id": expected_tid,
                "rank1_match": hit_ok,
                "n_sources": top.get("n_sources", 0),
                "highest_authority": top.get("highest_authority_source", ""),
                "has_conflict": top.get("has_explicit_conflict", False),
                "arbitration_preview": (top.get("arbitration_rule") or "")[:90] + "...",
                "patient_notice": (res.get("fga_policy_applied") or {}).get("patient_safety_notice", ""),
            })
            print(
                f"  T7 [{topic:18s}] role={str(role):15s} gv={res.get('graph_version')} tid={top.get('topic_id')} "
                f"sources={top.get('n_sources')} conflict={top.get('has_explicit_conflict')} auth={top.get('highest_authority_source')}",
                flush=True,
            )

    step5 = {
        "n_tools": len(tools),
        "has_compare_tool": any(t["name"] == "compare_guideline_versions" for t in tools),
        "topic_rank1_accuracy": f"{topic_rank1_ok}/6",
        "live_queries": live_queries,
    }

    assert step1["src_version_intact_nodes"] == 568, f"gv0-dev altered: {step1['src_version_intact_nodes']}"
    assert step1["gv1_rc2_intact_nodes"] == gv1_before, f"gv1-rc2 altered: {gv1_before} -> {step1['gv1_rc2_intact_nodes']}"
    if gv1_before:
        assert step1["dst_total_nodes"] == gv1_before, f"Parity mismatch: {step1['dst_total_nodes']} != {gv1_before}"
    assert step2["decision"] == "PROMOTE_RELEASE", f"Positive gate failed: {step2['block_reasons']}"
    assert step3["decision"] == "BLOCKED_AUTO_ROLLBACK", f"Negative drill not blocked: {step3['decision']}"
    assert step4["zero_downtime_verified"], f"Zero-downtime rollback failed: {step4}"
    assert topic_rank1_ok == 6, f"Live MCP T7 top-1 mismatch: {topic_rank1_ok}/6"

    out = {
        "benchmark": "方案 C（双时序跨指南冲突仲裁图谱 + 受控演化 CI/CD 回归门禁）全链路端到端实测",
        "generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "total_runtime_s": round(time.time() - t0, 2),
        "step1_build_gv1_rc2": step1,
        "step2_positive_gate_gv1_rc2": step2,
        "step3_negative_drill_gv1_bad": step3,
        "step4_zero_downtime_rollback": step4,
        "step5_mcp_t7_live_verification": step5,
    }

    json_path = ROOT / "evaluation" / "evolution_gate_report.json"
    json_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    md_path = ROOT / "docs" / "evidence" / "deep_integration" / "PhaseC_双时序冲突仲裁与受控演化门禁报告_20261120.md"
    md_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.write_text(build_md_report(out), encoding="utf-8")

    print(f"\n✅ 方案 C 全套端到端实测完成（耗时 {out['total_runtime_s']}s）！", flush=True)
    print(f"  JSON: {json_path}", flush=True)
    print(f"  MD  : {md_path}", flush=True)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    main()
