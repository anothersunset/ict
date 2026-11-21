# -*- coding: utf-8 -*-
"""MCP 性能修复端到端回归（2026-11-22）——对应用户会话 68 十八分钟慢查询的四项工程修复：
  ① T2_multihop_from_condition 必空修复（template_compiler.py：精确名 OR 关键词包含双入口，全参数绑定）；
  ② 回包瘦身（server.py wrap：caller_identity 只回显 effective_role/security_alerts，全量身份仍落盘审计）；
  ③ T1 证据占位行默认过滤（to_cls=EvidenceFragment 无正文，需证据指针时显式 include_frag_edges=True）；
  ④ retrieve_htn_evidence_bundle 复合检索包（T1/T2/T7/ES 四通道 ThreadPool 并发，单包 ~4800 字符硬预算）。
运行（容器内，直连真实 Neo4j/ES）：
  docker run --rm --network nexent_network -v "D:\\htn-agent:/workspace" -w /workspace \\
    -e HTN_AGENT_ROOT=/workspace -e NEO4J_URI=bolt://htn-neo4j:7687 -e HTN_MCP_ACL_MODE=open \\
    -e HTN_ES_URL=http://nexent-elasticsearch:9200 \\
    -e PYTHONPATH="/workspace:/home/appuser/.local/lib/python3.12/site-packages:/app/.venv/lib/python3.12/site-packages" \\
    deployment-mcp:latest python -u evaluation/mcp_perf_fix_e2e.py
全部用例只读。报告落盘 evaluation/mcp_perf_fix_e2e_report.json。
"""
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'mcp_server'))

import server  # noqa: E402


def tool_fn(t):
    return getattr(t, 'fn', t)


search_graph = tool_fn(server.search_graph)
bundle_tool = tool_fn(server.retrieve_htn_evidence_bundle)
compare_tool = tool_fn(server.compare_guideline_versions)

CASES = []          # (name, passed, detail)
T_START = time.time()


def check(name, cond, detail=''):
    CASES.append({'name': name, 'passed': bool(cond), 'detail': str(detail)})
    print(f"[{'PASS' if cond else 'FAIL'}] {name} {detail}")


# ── ① T2 必空修复 ─────────────────────────────────────────────
r = json.loads(search_graph(topic='高血压', query_template_id='T2_multihop_from_condition', limit=10))
check('T2 精确名 高血压 有结果（旧行为回归）', (r.get('n_results') or 0) > 0, f"n={r.get('n_results')} err={r.get('error')}")

r2 = json.loads(search_graph(topic='血压 危象', query_template_id='T2_multihop_from_condition', limit=10))
check('T2 含条件名短词 血压 危象 有结果（原版必空）', (r2.get('n_results') or 0) > 0, f"n={r2.get('n_results')}")

r9 = json.loads(search_graph(topic='随访 指标 转诊', query_template_id='T2_multihop_from_condition', limit=5))
check('T2 主题词传参不崩、可读零结果', r9.get('error') in (None, ''), f"err={r9.get('error')}")

# ── ② 回包瘦身 ────────────────────────────────────────────────
r3 = json.loads(search_graph(topic='随访 指标', limit=20))
ci = (r3.get('caller_identity') or {})
check('caller_identity 瘦身只剩 effective_role/security_alerts 两键',
      set(ci.keys()) <= {'effective_role', 'security_alerts'}, f"keys={sorted(ci.keys())}")

# ── ③ T1 证据占位行过滤 ───────────────────────────────────────
rows3 = r3.get('results') or []
no_frag = all(x.get('to_cls') != 'EvidenceFragment' for x in rows3)
check('T1 默认无 EvidenceFragment 占位行', no_frag and len(rows3) > 0, f"n={len(rows3)}")

r4 = json.loads(search_graph(topic='随访 指标', limit=50, include_frag_edges=True))
rows4 = r4.get('results') or []
check('include_frag_edges=True 正常返回且不少于默认', (r4.get('error') in (None, '')) and len(rows4) >= len(rows3),
      f"n={len(rows4)}")

# ── ④ 复合证据包 ──────────────────────────────────────────────
t0 = time.time()
r6 = json.loads(bundle_tool(topic='高血压 随访 管理事项', limit=8))
b6 = r6.get('results') or {}
ch = b6.get('channels') or {}
n = {k: len(ch.get(k) or []) for k in ('graph_relations', 'condition_multihop', 'version_conflicts', 'guideline_excerpts')}
print(f"    bundle elapsed={b6.get('elapsed_s')}s timings={b6.get('timings_s')} counts={n}")
print(f"    fga_receipt={b6.get('fga_receipt')} gaps={b6.get('evidence_gaps')}")
check('复合包 graph_relations 命中', n['graph_relations'] > 0)
check('复合包 condition_multihop 命中', n['condition_multihop'] > 0)
check('复合包 version_conflicts 命中', n['version_conflicts'] > 0)
check('复合包耗时 <2s（多轮 ReAct 压缩为一轮）', time.time() - t0 < 2.0, f"{round(time.time() - t0, 2)}s")
raw6 = bundle_tool(topic='高血压 随访 管理事项', limit=8)
check('复合包 ≤4800 字符硬预算', len(raw6) <= 4800, f"chars={len(raw6)}")

r7 = json.loads(bundle_tool(topic='限盐 饮酒', limit=8))
ch7 = ((r7.get('results') or {}).get('channels')) or {}
check('复合包 ES 原文摘录通道命中', len(ch7.get('guideline_excerpts') or []) > 0,
      f"kb={len(ch7.get('guideline_excerpts') or [])}")

# ── T7 聚合助手抽取回归 ───────────────────────────────────────
r8 = json.loads(compare_tool(topic='血压 目标'))
check('compare_guideline_versions 回归通过', (r8.get('n_results') or 0) > 0, f"n={r8.get('n_results')}")

n_pass = sum(1 for c in CASES if c['passed'])
n_fail = len(CASES) - n_pass
report = {
    'script': 'evaluation/mcp_perf_fix_e2e.py',
    'run_at': time.strftime('%Y-%m-%d %H:%M:%S'),
    'env': {'neo4j_uri': server.NEO4J_URI, 'graph_version': server.get_active_graph_version(),
            'acl_mode': server._ACL_MODE},
    'cases_total': len(CASES), 'passed': n_pass, 'failed': n_fail,
    'cases': CASES,
    'elapsed_s': round(time.time() - T_START, 3),
    'note': '①~④ 对应会话68慢查询四项修复；HTTP 真容器 E2E（8300/8309 双身份）由 e2e 阶段另行验证，本报告为镜像内直连用例。',
}
out = ROOT / 'evaluation' / 'mcp_perf_fix_e2e_report.json'
out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding='utf-8')
print(f"\nTOTAL {n_pass}/{len(CASES)} PASS, failed={n_fail}; report -> {out}")
sys.exit(1 if n_fail else 0)
