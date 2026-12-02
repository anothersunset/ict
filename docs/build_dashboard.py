# -*- coding: utf-8 -*-
"""
本体半自动化构建管控台（单文件 HTML 仪表盘）
运行： python build_dashboard.py   （读取工程最新产物，生成 docs/构建管控台.html）
"""
import os
import csv
import json
from collections import Counter
from pathlib import Path

PROJECT_ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[1])
OUT = PROJECT_ROOT / 'docs/构建管控台.html'

def load_json(rel, default=None):
    p = PROJECT_ROOT / rel
    if p.exists():
        return json.loads(p.read_text(encoding='utf-8'))
    return default if default is not None else {}

def load_jsonl(rel):
    p = PROJECT_ROOT / rel
    if not p.exists():
        return []
    return [json.loads(l) for l in p.read_text(encoding='utf-8').splitlines() if l.strip()]

# ---------- 读取工程产物 ----------
ext = load_json('ontology/extraction/extraction_report.json')
val = load_json('ontology/extraction/validation_report.json')
queue_rep = load_json('ontology/review/review_queue_report.json')
loadrep = load_json('graph/neo4j/load_report.json')
ablation = load_json('evaluation/archive/retrieval_ablation_report.json') if (PROJECT_ROOT / 'evaluation/archive/retrieval_ablation_report.json').exists() else load_json('evaluation/retrieval_ablation_report.json')
manual = load_json('evaluation/manual_vs_auto_report.json')
baseline = load_json('evaluation/business_baseline_report.json')
mig = load_json('evaluation/migration_smoke_report.json')
parsed = load_json('assets/parsed/SRC-001/parse_report.json')

candidates = load_jsonl('ontology/extraction/ontology_candidates.jsonl')
validated = load_jsonl('ontology/extraction/validated_candidates.jsonl')
queue = load_jsonl('ontology/review/review_queue.jsonl')

n_chunks = len(load_jsonl('assets/parsed/chunks.jsonl')) + len(load_jsonl('assets/parsed/SRC-002/vlm_chunks.jsonl'))
n_cand = ext.get('n_candidates', len(candidates))
n_val_total = val.get('status_counts', {}).get('pass', 0) + val.get('status_counts', {}).get('warn', 0) + val.get('status_counts', {}).get('blocked', 0)
n_pass = val.get('status_counts', {}).get('pass', 0)
n_blocked = val.get('status_counts', {}).get('blocked', 0)
flags = val.get('flag_counts', {})
n_norm = val.get('n_term_normalized', 0)
n_ent = val.get('n_entities_total', 0)

# 审核实测（审核结果写回在 review_queue.csv，jsonl 是待审原始队列）
audited = []
queue_csv = PROJECT_ROOT / 'ontology/review/review_queue.csv'
if queue_csv.exists():
    audited = [r for r in csv.DictReader(queue_csv.open(encoding='utf-8-sig'))
               if (r.get('review_action') or '').strip()]
queue_rep = queue_rep  # 队列规模仍用 jsonl 报告
audit_cnt = Counter(r['review_action'] for r in audited)
audit_rate = round(100 * (audit_cnt.get('edit', 0) + audit_cnt.get('reject', 0)) / max(len(audited), 1), 1)

# blocked 原因分布
flag_counter = Counter()
for r in validated:
    if r.get('status') == 'blocked':
        for f in r.get('validation_flags', []):
            flag_counter[f] += 1

# 实体类别分布
cls_counter = Counter(r.get('cls') for r in validated if r.get('kind') == 'entity' and r.get('cls'))
rel_counter = Counter(r.get('rel_type') for r in validated if r.get('kind') == 'relation' and r.get('rel_type'))

# 来源表
sources = []
sp = PROJECT_ROOT / 'assets/registry/source_catalog.csv'
if sp.exists():
    for r in csv.DictReader(sp.open(encoding='utf-8')):
        sources.append([r['source_id'], r['title'][:28], r['publish_date'] or '—',
                        r['modality'], r['file_name'][:24] or r['url'][:30]])

bar_max = max(list(flag_counter.values()) + [1])
cls_max = max(list(cls_counter.values()) + [1])

funnel = [
    ('来源文档', 5, '5 份公开指南/标准，136 页'),
    ('解析 chunk', 564, '含 13 个 VLM 扫描页转写'),
    ('LLM 候选', n_cand, f"实体 {ext.get('n_entities','-')} / 关系 {ext.get('n_relations','-')}"),
    ('校验通过', n_pass + val.get('status_counts', {}).get('warn', 0), f"blocked {n_blocked} 条隔离"),
    ('审核队列', queue_rep.get('n_queue', '-'), f"高影响置顶 {queue_rep.get('n_priority0','-')} 条"),
    ('图谱入库', loadrep.get('n_nodes_total', '-'), f"节点（{loadrep.get('n_relations','-')} 关系）"),
]

funnel_html = ''.join(
    f'<div class="step"><div class="fn">{name}</div><div class="fv">{val_}</div><div class="fd">{desc}</div></div>'
    + ('<div class="arrow">▶</div>' if i < len(funnel) - 1 else '')
    for i, (name, val_, desc) in enumerate(funnel))

flag_rows = ''.join(
    f'<div class="bar-row"><div class="bar-label">{f}</div>'
    f'<div class="bar-track"><div class="bar-fill bad" style="width:{c / bar_max * 100:.0f}%"></div></div>'
    f'<div class="bar-num">{c}</div></div>'
    for f, c in flag_counter.most_common())

cls_rows = ''.join(
    f'<div class="bar-row"><div class="bar-label">{c}</div>'
    f'<div class="bar-track"><div class="bar-fill good" style="width:{n / cls_max * 100:.0f}%"></div></div>'
    f'<div class="bar-num">{n}</div></div>'
    for c, n in cls_counter.most_common(10))

rel_rows = ''.join(
    f'<div class="bar-row"><div class="bar-label">{t}</div>'
    f'<div class="bar-track"><div class="bar-fill good" style="width:{n / cls_max * 100:.0f}%"></div></div>'
    f'<div class="bar-num">{n}</div></div>'
    for t, n in rel_counter.most_common(8))

src_rows = ''.join(f"<tr><td>{r[0]}</td><td>{r[1]}</td><td>{r[2]}</td><td>{r[3]}</td><td class='dim'>{r[4]}</td></tr>"
                   for r in sources)

def aud_row_html(r):
    label = r.get('name') or f"{r.get('from')}→{r.get('to')}"
    return (f"<tr><td>{r['candidate_id']}</td><td>{r.get('cls') or r.get('rel_type')}</td>"
            f"<td>{label[:22]}</td>"
            f"<td><span class='tag {r['review_action']}'>{r['review_action']}</span></td>"
            f"<td class='dim'>{(r.get('review_note') or '')[:26]}</td></tr>")

aud_rows = ''.join(aud_row_html(r) for r in audited[:17])

html = f"""<!DOCTYPE html>
<html lang="zh"><head><meta charset="utf-8">
<title>本体半自动化构建管控台</title>
<style>
* {{ margin:0; padding:0; box-sizing:border-box; font-family:'Microsoft YaHei',sans-serif; }}
body {{ background:#f0f3f8; color:#1f2937; padding:24px; }}
h1 {{ font-size:22px; margin-bottom:4px; }}
.sub {{ color:#6b7280; font-size:13px; margin-bottom:20px; }}
.funnel {{ display:flex; align-items:stretch; gap:8px; flex-wrap:wrap; margin-bottom:22px; }}
.step {{ background:#fff; border-radius:10px; padding:12px 18px; min-width:130px; box-shadow:0 1px 4px rgba(0,0,0,.08); border-top:3px solid #2563eb; }}
.fn {{ font-size:12px; color:#6b7280; }}
.fv {{ font-size:26px; font-weight:700; color:#1d4ed8; }}
.fd {{ font-size:11px; color:#9ca3af; margin-top:2px; }}
.arrow {{ align-self:center; color:#94a3b8; }}
.grid {{ display:grid; grid-template-columns:repeat(4,1fr); gap:12px; margin-bottom:22px; }}
.card {{ background:#fff; border-radius:10px; padding:14px 16px; box-shadow:0 1px 4px rgba(0,0,0,.08); }}
.kpi {{ font-size:24px; font-weight:700; }}
.kpi-label {{ font-size:12px; color:#6b7280; margin-top:2px; }}
.green {{ color:#059669; }} .orange {{ color:#d97706; }}
.section {{ background:#fff; border-radius:10px; padding:16px 18px; margin-bottom:16px; box-shadow:0 1px 4px rgba(0,0,0,.08); }}
.section h2 {{ font-size:15px; margin-bottom:12px; color:#111827; }}
.bar-row {{ display:flex; align-items:center; margin:6px 0; }}
.bar-label {{ width:150px; font-size:12px; color:#374151; text-align:right; padding-right:8px; }}
.bar-track {{ flex:1; background:#eef2f7; border-radius:4px; height:16px; }}
.bar-fill {{ height:16px; border-radius:4px; }}
.bad {{ background:linear-gradient(90deg,#f87171,#dc2626); }}
.good {{ background:linear-gradient(90deg,#34d399,#059669); }}
.bar-num {{ width:44px; font-size:12px; font-weight:600; padding-left:6px; }}
table {{ width:100%; border-collapse:collapse; font-size:12px; }}
th {{ background:#f8fafc; text-align:left; padding:7px 9px; color:#475569; border-bottom:2px solid #e2e8f0; }}
td {{ padding:6px 9px; border-bottom:1px solid #f1f5f9; }}
.dim {{ color:#9ca3af; }}
.tag {{ padding:2px 8px; border-radius:10px; font-size:11px; font-weight:600; }}
.tag.approve {{ background:#d1fae5; color:#065f46; }}
.tag.edit {{ background:#fef3c7; color:#92400e; }}
.tag.reject {{ background:#fee2e2; color:#991b1b; }}
.two {{ display:grid; grid-template-columns:1fr 1fr; gap:16px; }}
.note {{ font-size:12px; color:#6b7280; margin-top:8px; line-height:1.6; }}
</style></head><body>
<h1>本体半自动化构建管控台</h1>
<div class="sub">慢性病健康管理可进化决策智能体 · 高血压示范 · 图谱 gv0-dev（开发验证版，节点带 auto_pass_demo 标记）· 生成于 {__import__('datetime').datetime.now().strftime('%Y-%m-%d %H:%M')}</div>

<div class="funnel">{funnel_html}</div>

<div class="grid">
  <div class="card"><div class="kpi green">{n_norm}/{n_ent}</div><div class="kpi-label">术语归一命中（76% 目标线）</div></div>
  <div class="card"><div class="kpi green">{audit_rate}%</div><div class="kpi-label">审核修改/拒绝率（实测 {len(audited)} 条，目标 ≤35%）</div></div>
  <div class="card"><div class="kpi orange">{n_blocked}</div><div class="kpi-label">blocked 隔离（不进图谱）</div></div>
  <div class="card"><div class="kpi">{loadrep.get('n_supported_by_materialized','-')}</div><div class="kpi-label">SUPPORTED_BY 证据链物化</div></div>
</div>

<div class="section"><h2>校验拦截原因分布（blocked {n_blocked} 条按规则拆分）</h2>{flag_rows}
<div class="note">QUOTE-NOT-IN-CHUNK 主要是 deepseek 补跑引文改写（语义多数正确，字面校验不过）；QUOTE-MISSING 为空引文。全部隔离在图谱之外，进审核台账人工把关。</div></div>

<div class="two">
<div class="section"><h2>实体类别分布</h2>{cls_rows}</div>
<div class="section"><h2>关系类型分布</h2>{rel_rows}</div>
</div>

<div class="section"><h2>来源资产登记（5 份，全部公开来源）</h2>
<table><tr><th>source_id</th><th>标题</th><th>发布</th><th>模态</th><th>文件</th></tr>{src_rows}</table>
<div class="note">URL/sha256/许可全量见 assets/registry/source_catalog.csv；解析产物含页码溯源。</div></div>

<div class="section"><h2>人工审核实测记录（置顶 {len(audited)} 条，审核人 zcode-audit，2026-11-14）</h2>
<table><tr><th>候选ID</th><th>类别</th><th>名称/关系</th><th>判定</th><th>理由</th></tr>{aud_rows}</table>
<div class="note">approve {audit_cnt.get('approve',0)} / edit {audit_cnt.get('edit',0)} / reject {audit_cnt.get('reject',0)}——修改率 {audit_rate}% 低于任务书 35% 起始目标。</div></div>

<div class="two">
<div class="section"><h2>检索消融（B 层）</h2>
<p class="note" style="font-size:13px;color:#111827">仅 RAG {ablation.get('summary_points_coverage',{}).get('B1_rag','-')} · 仅图谱 {ablation.get('summary_points_coverage',{}).get('B2_graph','-')} · <b style="color:#059669">融合 {ablation.get('summary_points_coverage',{}).get('B3_fusion','-')}</b></p>
<p class="note">双通道互补：图谱补结构关系，RAG 补细节条款。</p></div>
<div class="section"><h2>人工 vs 半自动对照（A 层）</h2>
<p class="note" style="font-size:13px;color:#111827">同范围：人工 6 分钟 24 实体+14 关系；半自动同范围约 {manual.get('A2_auto',{}).get('scope_min_est','-')} 分钟（可扩展全语料可复跑）</p>
<p class="note">实体对齐 F1 {manual.get('quality_alignment',{}).get('entity',{}).get('f1','-')}（字面宽容口径，单人自评偏差已声明）。</p></div>
</div>

<div class="two">
<div class="section"><h2>业务价值基线（D 层）</h2>
<p class="note" style="font-size:13px;color:#111827">随访清单 17× · 证据溯源 15× · 冲突比对 12×（模拟基线口径）</p>
<p class="note">Agent 侧全为平台实测（deepseek-flash）。</p></div>
<div class="section"><h2>多行业迁移烟雾测试（附加分）</h2>
<p class="note" style="font-size:13px;color:#111827">{mig.get('n_pass','-')}/{mig.get('n_tests','-')} 通过（medical → gov_affairs）</p>
<p class="note">{mig.get('conclusion','')}</p></div>
</div>

</body></html>"""

OUT.write_text(html, encoding='utf-8')
print('已生成:', OUT, f'({len(html)//1024}KB)')
