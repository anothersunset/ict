# -*- coding: utf-8 -*-
"""MCP 性能修复端到端回归 v2（2026-11-22 审查整改）——在 13 条基础上按审查方案扩充至 21 条：
  ① T2_multihop_from_condition 必空修复 + 按 (condition, action) 聚合去重 + from_cls 供 FGA 实体类隔离；
  ② 回包瘦身（caller_identity 两键；HTN_MCP_SLIM_OUTPUT=0 可还原）；
  ③ T1 证据占位行默认过滤（include_frag_edges=True 才返回）；
  ④ retrieve_htn_evidence_bundle 复合检索包：T1/T2/T7/ES 四通道并发，四通道统一 FGA 过滤
    （患者实体类隔离 + 公众边界词守卫 + PII 脱敏 + patient_safety_notice）、ES title 取 filename、
    分级保底 ≤4800 字符硬预算（引文压缩→配额缩减→循环兜底，绝不把 KB 砍光）、fga_receipt 去 UUID。
运行（容器内，直连真实 Neo4j/ES；HTN_MCP_ACL_MODE=open 或 fga 均可，脚本自适应）：
  docker run --rm --network nexent_network -v "D:\\htn-agent:/workspace" -w /workspace \\
    -e HTN_AGENT_ROOT=/workspace -e NEO4J_URI=bolt://htn-neo4j:7687 -e HTN_MCP_ACL_MODE=fga \\
    -e HTN_ES_URL=http://nexent-elasticsearch:9200 \\
    -e PYTHONPATH="/workspace:/home/appuser/.local/lib/python3.12/site-packages:/app/.venv/lib/python3.12/site-packages" \\
    deployment-mcp:latest python -u evaluation/mcp_perf_fix_e2e.py
全部用例只读。匿名/跨租户拒访断言仅在 ACL_MODE=fga 下生效（open 模式记 SKIP）。
报告落盘 evaluation/mcp_perf_fix_e2e_report.json。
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

# 平台自动注入的可信身份模拟（真实注入字段，模型不可见不可伪造）
DOCTOR = {'user_account': 'doctor01@htn-demo.com', 'user_groups': ['G-DOCTOR'], 'tenant_id': 'tenant_main'}
PATIENT = {'user_account': 'patient01@htn-demo.com', 'user_groups': ['Default Group'], 'tenant_id': 'tenant_main'}
ANITYEN = {'user_account': 'doctor01@htn-demo.com', 'user_groups': ['G-DOCTOR'], 'tenant_id': 'tenant_anning'}
MODE = server._ACL_MODE

CASES = []          # {name, passed, detail}
SKIPPED = []        # 模式不适用的用例（open 模式下匿名/跨租户断言不生效）
T_START = time.time()


def check(name, cond, detail=''):
    CASES.append({'name': name, 'passed': bool(cond), 'detail': str(detail)})
    print(f"[{'PASS' if cond else 'FAIL'}] {name} {detail}")


def skip(name, detail=''):
    SKIPPED.append({'name': name, 'detail': str(detail)})
    print(f"[SKIP] {name} {detail}")


# ── ① T2 必空修复 + 聚合去重 ─────────────────────────────────
r = json.loads(search_graph(topic='高血压', query_template_id='T2_multihop_from_condition', limit=10, **DOCTOR))
check('T2 精确名 高血压 有结果（旧行为回归）', (r.get('n_results') or 0) > 0, f"n={r.get('n_results')} err={r.get('error')}")

r2 = json.loads(search_graph(topic='血压 危象', query_template_id='T2_multihop_from_condition', limit=10, **DOCTOR))
check('T2 含条件名短词 血压 危象 有结果（原版必空）', (r2.get('n_results') or 0) > 0, f"n={r2.get('n_results')}")

r9 = json.loads(search_graph(topic='随访 指标 转诊', query_template_id='T2_multihop_from_condition', limit=5, **DOCTOR))
check('T2 主题词传参不崩、可读零结果', r9.get('error') in (None, ''), f"err={r9.get('error')}")

# ── ② 回包瘦身 ────────────────────────────────────────────────
r3 = json.loads(search_graph(topic='随访 指标', limit=20, **DOCTOR))
ci = (r3.get('caller_identity') or {})
check('caller_identity 瘦身只剩 effective_role/security_alerts 两键',
      set(ci.keys()) <= {'effective_role', 'security_alerts'}, f"keys={sorted(ci.keys())}")

# ── ③ T1 证据占位行过滤 ───────────────────────────────────────
rows3 = r3.get('results') or []
no_frag = all(x.get('to_cls') != 'EvidenceFragment' for x in rows3)
check('T1 默认无 EvidenceFragment 占位行', no_frag and len(rows3) > 0, f"n={len(rows3)}")

r4 = json.loads(search_graph(topic='随访 指标', limit=50, include_frag_edges=True, **DOCTOR))
rows4 = r4.get('results') or []
check('include_frag_edges=True 正常返回且不少于默认', (r4.get('error') in (None, '')) and len(rows4) >= len(rows3),
      f"n={len(rows4)}")

# ── ④ 复合证据包（标准问法，limit=8）─────────────────────────
t0 = time.time()
r6 = json.loads(bundle_tool(topic='高血压 随访 管理事项', limit=8, **DOCTOR))
b6 = r6.get('results') or {}
ch = b6.get('channels') or {}
n = {k: len(ch.get(k) or []) for k in ('graph_relations', 'condition_multihop', 'version_conflicts', 'guideline_excerpts')}
print(f"    bundle elapsed={b6.get('elapsed_s')}s counts={n}")
print(f"    fga_receipt={b6.get('fga_receipt')}")
check('复合包 graph_relations 命中', n['graph_relations'] > 0)
check('复合包 condition_multihop 命中', n['condition_multihop'] > 0)
check('复合包 version_conflicts 命中', n['version_conflicts'] > 0)
check('复合包耗时 <2s（多轮 ReAct 压缩为一轮）', time.time() - t0 < 2.0, f"{round(time.time() - t0, 2)}s")
raw6 = bundle_tool(topic='高血压 随访 管理事项', limit=8, **DOCTOR)
check('复合包 ≤4800 字符硬预算', len(raw6) <= 4800, f"chars={len(raw6)}")

r7 = json.loads(bundle_tool(topic='限盐 饮酒', limit=8, **DOCTOR))
ch7 = ((r7.get('results') or {}).get('channels')) or {}
check('复合包 ES 原文摘录通道命中', len(ch7.get('guideline_excerpts') or []) > 0,
      f"kb={len(ch7.get('guideline_excerpts') or [])}")

# ── T7 聚合助手抽取回归 ───────────────────────────────────────
r8 = json.loads(compare_tool(topic='血压 目标', **DOCTOR))
check('compare_guideline_versions 回归通过', (r8.get('n_results') or 0) > 0, f"n={r8.get('n_results')}")

# ── 审查整改新增 6 条硬门禁（14~19）──────────────────────────
rb = json.loads(bundle_tool(topic='随访 指标 转诊', condition_name='高血压', limit=10, **DOCTOR))
bb = rb.get('results') or {}
chb = bb.get('channels') or {}
t2rows = chb.get('condition_multihop') or []
pairs = [(x.get('condition'), x.get('action')) for x in t2rows]
actions = {p[1] for p in pairs if p[1]}
check('T2 多动作无重复（(condition,action) 唯一且覆盖 ≥2 个管理动作）',
      len(pairs) == len(set(pairs)) and len(actions) >= 2,
      f"pairs={len(pairs)} unique={len(set(pairs))} actions={sorted(actions)[:6]}")

kb_rows_b = chb.get('guideline_excerpts') or []
check('KB 摘录 title 非空（命中真实 PDF 文件名）',
      len(kb_rows_b) > 0 and all(str(x.get('title') or '').strip() for x in kb_rows_b),
      f"kb={len(kb_rows_b)} titles={[x.get('title', '')[:20] for x in kb_rows_b[:3]]}")

rawb = bundle_tool(topic='随访 指标 转诊', condition_name='高血压', limit=10, **DOCTOR)
bbb = json.loads(rawb)
chc = ((bbb.get('results') or {}).get('channels')) or {}
check('默认 limit=10 保住 KB 通道（≥2 条且 ≤4800）',
      len(chc.get('guideline_excerpts') or []) >= 2 and len(rawb) <= 4800,
      f"kb={len(chc.get('guideline_excerpts') or [])} chars={len(rawb)}")

raw15 = bundle_tool(topic='随访 指标 转诊 血压', condition_name='高血压', limit=15, **DOCTOR)
check('limit=15 硬预算绝不击穿（≤4800）', len(raw15) <= 4800, f"chars={len(raw15)}")

rp = json.loads(bundle_tool(topic='血压计 配备 机构 保障', condition_name='高血压', limit=10, **PATIENT))
bp = rp.get('results') or {}
chp = bp.get('channels') or {}
t1p = chp.get('graph_relations') or []
t2p = chp.get('condition_multihop') or []
kbp = chp.get('guideline_excerpts') or []
org_leak = any('OrgRequirement' in str(x.get('from_cls', '')) + str(x.get('to_cls', '')) for x in t1p)
inst_leak = [k for k in ('配备', '分析仪', '心电图机', '机构保障') if any(k in str(x) for x in kbp)]
check('FGA 患者零机构泄漏（t1 无 OrgRequirement / t2=0 / kb 无机构词 / 含患者免责声明）',
      (not org_leak) and len(t2p) == 0 and len(inst_leak) == 0 and bool(bp.get('patient_safety_notice')),
      f"t1={len(t1p)} t2={len(t2p)} kb={len(kbp)} inst_leak={inst_leak} role={bp.get('fga_receipt', '')[:60]}")

check('fga_receipt 零 UUID 泄漏（无 tenant= 字段）', 'tenant=' not in str(bb.get('fga_receipt', '')),
      f"receipt={bb.get('fga_receipt', '')[:70]}")

# ── 匿名/跨租户拒访（仅 ACL_MODE=fga 下断言）────────────────
if MODE == 'fga':
    ra = json.loads(bundle_tool(topic='随访', limit=5))
    check('匿名调用被零信任拒访（ACL_DENIED）',
          'ACL_DENIED' in str(ra.get('error') or ''), f"err={str(ra.get('error'))[:80]}")
    rx = json.loads(bundle_tool(topic='随访', limit=5, **ANITYEN))
    check('跨租户 tenant_anning 被拒访（CROSS_TENANT_DENIED）',
          'CROSS_TENANT_DENIED' in str(rx.get('error') or ''), f"err={str(rx.get('error'))[:80]}")
else:
    skip('匿名调用被零信任拒访（ACL_DENIED）', f'当前 ACL_MODE={MODE}，匿名默认放行，断言仅在 fga 模式生效')
    skip('跨租户 tenant_anning 被拒访（CROSS_TENANT_DENIED）', f'当前 ACL_MODE={MODE}，断言仅在 fga 模式生效')

n_pass = sum(1 for c in CASES if c['passed'])
n_fail = len(CASES) - n_pass
report = {
    'script': 'evaluation/mcp_perf_fix_e2e.py (v2 审查整改)',
    'run_at': time.strftime('%Y-%m-%d %H:%M:%S'),
    'env': {'neo4j_uri': server.NEO4J_URI, 'graph_version': server.get_active_graph_version(),
            'acl_mode': MODE},
    'cases_total': len(CASES), 'passed': n_pass, 'failed': n_fail, 'skipped': len(SKIPPED),
    'cases': CASES, 'skipped_cases': SKIPPED,
    'elapsed_s': round(time.time() - T_START, 3),
    'note': 'v2 按 20261122 审查整改方案扩充：T2 聚合去重/KB filename/分级预算/患者零泄漏/receipt 瘦身/匿名与跨租户拒访（fga 模式）。',
}
out = ROOT / 'evaluation' / 'mcp_perf_fix_e2e_report.json'
out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding='utf-8')
print(f"\nTOTAL {n_pass}/{len(CASES)} PASS, failed={n_fail}, skipped={len(SKIPPED)} (mode={MODE}); report -> {out}")
sys.exit(1 if n_fail else 0)
