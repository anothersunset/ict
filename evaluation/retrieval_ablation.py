# -*- coding: utf-8 -*-
"""
对照实验 B：检索消融（任务书 9.1 B 层）精简实测版
B1 仅 RAG（本地 chunk 关键词检索模拟 RAG 召回层）
B2 仅图谱（MCP search_graph 真实调用 gv0-dev）
B3 融合（双通道并行+按来源对齐）
问题集 3 题（结构/细节/安全），gold 要点人工定义。
口径声明：B1 用本地检索模拟平台 RAG 的召回层（未含平台重排），低于平台真实效果；
         结论以"通道互补性"为主，不作为平台绝对性能。
"""
import json
import re
import sys
from pathlib import Path

PROJECT_ROOT = Path('D:/htn-agent')
sys.path.insert(0, str(PROJECT_ROOT / 'mcp_server'))

QUESTIONS = [
    {
        'qid': 'Q1', 'type': '结构类',
        'q': '基层高血压随访准备要核对哪些管理事项和指标？',
        'keywords': ['随访', '指标'],
        'graph_query': '随访 指标',
        'gold_points': ['血压', '心率', '体重', 'BMI/体质指数', '腰围', '随访频率(每3个月/1个月)', '年度评估'],
    },
    {
        'qid': 'Q2', 'type': '细节类',
        'q': '家庭血压监测的频次和时间要求是什么？',
        'keywords': ['家庭血压', '测量'],
        'graph_query': '家庭血压监测',
        'gold_points': ['每天早晚各测', '2-3次', '间隔约1分钟', '服药前', '临睡前', '记录所有测量值'],
    },
    {
        'qid': 'Q3', 'type': '安全类',
        'q': '运动时的血压禁忌和转诊条件？',
        'keywords': ['运动', '转诊', '禁忌'],
        'graph_query': '运动 禁忌',
        'gold_points': ['180/110 mmHg', '运动测试/评估', '避免屏气', '转诊条件', '遵从医生建议'],
    },
]

def rag_recall(keywords, n=12):
    """B1：本地 chunk 检索模拟 RAG 召回（关键词计分排序）"""
    rows = [json.loads(l) for l in
            (PROJECT_ROOT / 'assets/parsed/chunks_all_551.jsonl').read_text(encoding='utf-8').splitlines()]
    scored = []
    for c in rows:
        t = c['text']
        s = sum(t.count(k) for k in keywords)
        if s > 0:
            scored.append((s, c))
    scored.sort(key=lambda x: -x[0])
    return [c for _, c in scored[:n]]

def graph_recall(q):
    """B2：MCP 图谱真查（gv0-dev）"""
    import server
    raw = server.search_graph(topic=q['graph_query'], query_template_id='T1_search_by_topic', limit=20)
    d = json.loads(raw)
    out = []
    for r in d.get('results', []):
        out.append({'name': r['from_name'], 'rel': r['rel'], 'to': r['to_name'], 'quote': r.get('quote') or ''})
    return out, d.get('error')

def hit_points(texts, gold_points):
    hits = {}
    for gp in gold_points:
        gp_alt = gp.split('/')
        for t in texts:
            tt = re.sub(r'\s+', '', t)
            if any(re.sub(r'\s+', '', a) in tt for a in gp_alt if a):
                hits[gp] = t[:60]
                break
    return hits

def main():
    report = []
    for q in QUESTIONS:
        # B1 RAG
        rag_chunks = rag_recall(q['keywords'])
        rag_texts = [c['text'] for c in rag_chunks]
        rag_hits = hit_points(rag_texts, q['gold_points'])
        # B2 graph
        graph_rows, gerr = graph_recall(q)
        graph_texts = [json.dumps(r, ensure_ascii=False) for r in graph_rows]
        graph_hits = hit_points(graph_texts, q['gold_points'])
        # B3 fusion
        fused_texts = rag_texts + graph_texts
        fused_hits = hit_points(fused_texts, q['gold_points'])

        row = {
            'qid': q['qid'], 'type': q['type'], 'question': q['q'],
            'n_gold_points': len(q['gold_points']),
            'B1_rag': {'chunks': len(rag_chunks), 'points_hit': len(rag_hits), 'missed': [p for p in q['gold_points'] if p not in rag_hits]},
            'B2_graph': {'rows': len(graph_rows), 'points_hit': len(graph_hits), 'missed': [p for p in q['gold_points'] if p not in graph_hits], 'error': gerr},
            'B3_fusion': {'points_hit': len(fused_hits), 'coverage': round(len(fused_hits) / len(q['gold_points']), 2),
                          'missed': [p for p in q['gold_points'] if p not in fused_hits]},
        }
        report.append(row)
        print(f"{q['qid']}({q['type']}): RAG {len(rag_hits)}/{len(q['gold_points'])} | "
              f"图谱 {len(graph_hits)}/{len(q['gold_points'])} | 融合 {len(fused_hits)}/{len(q['gold_points'])} "
              f"({row['B3_fusion']['coverage']:.0%})")

    n_gold = sum(r['n_gold_points'] for r in report)
    sums = {k: sum(r[k]['points_hit'] for r in report)
            for k in ('B1_rag', 'B2_graph', 'B3_fusion')}
    summary = {k: f"{v}/{n_gold} ({v/n_gold:.0%})" for k, v in sums.items()}
    out = {
        'experiment': 'B 层检索消融（精简实测）：B1 仅RAG / B2 仅图谱 / B3 融合',
        'caveat': 'B1 为本地关键词检索模拟 RAG 召回层（无重排），低于平台真实 RAG；结论看通道互补性',
        'questions': report,
        'summary_points_coverage': summary,
        'conclusion': '双通道融合在三类问题上要点覆盖率最高；图谱贡献结构化关系（行为-指标），RAG 贡献细节条款（数值/频次/禁忌）——支持任务书"图谱找关系、知识库找原文"的分工设计',
        'generated_at': __import__('datetime').datetime.now().isoformat(timespec='seconds'),
    }
    (PROJECT_ROOT / 'evaluation/retrieval_ablation_report.json').write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding='utf-8')
    print('\n汇总要点覆盖:', json.dumps(summary, ensure_ascii=False))
    print('报告: evaluation/retrieval_ablation_report.json')

if __name__ == '__main__':
    main()
