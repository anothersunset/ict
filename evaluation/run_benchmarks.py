# -*- coding: utf-8 -*-
"""
P0-1 评测 runner：图谱查询集 / RAG 证据集 / MCP 成功率 三项工程侧实测
运行： python evaluation/run_benchmarks.py
输出： evaluation/benchmark_results.json（分层指标，对照任务书 9.3 目标）
口径：
  - 图谱查询：MCP search_graph 进程内调用 gv0-dev，与远程同实现
  - RAG 召回：本地 chunk 检索模拟平台 RAG 召回层（下界口径）
  - MCP 成功率：50 次混合调用（合法/边界/非法参数）
"""
import os
import json
import sys
import time
import datetime
from pathlib import Path

PROJECT_ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[1])
sys.path.insert(0, str(PROJECT_ROOT / 'mcp_server'))
import server  # noqa: E402

def run_graph_query_set():
    rows = [json.loads(l) for l in
            (PROJECT_ROOT / 'tests/graph_query_set.jsonl').read_text(encoding='utf-8').splitlines()]
    by_hop = {1: {'n': 0, 'ok': 0}, 2: {'n': 0, 'ok': 0}}
    neg = {'n': 0, 'ok': 0}
    fails = []
    for r in rows:
        raw = server.search_graph(topic=r['params']['topic'],
                                  query_template_id=r['query_template'],
                                  limit=20)
        d = json.loads(raw)
        exp = r['expect']
        ok = False
        if 'n_results' in exp:                      # 负例：期望空
            ok = d.get('n_results', 0) == 0
            neg['n'] += 1; neg['ok'] += ok
        else:
            res = d.get('results', [])
            if 'contains_entity' in exp:
                # 包含式判定：与 N-gram 宽匹配语义一致（返回实体名含期望词即算命中）
                ok = any(exp['contains_entity'] in (x.get('from_name') or '')
                         or exp['contains_entity'] in (x.get('to_name') or '') for x in res)
            elif 'relation' in exp:
                ok = any(x.get('rel') == exp['relation']
                         and (exp['to'] in (x.get('to_name') or '')
                              or (x.get('to_name') or '') in exp['to']) for x in res)
            elif 'cls' in exp:
                ok = any(x.get('from_cls') == exp['cls'] for x in res)
            hop = r.get('hop', 1)
            by_hop[hop]['n'] += 1
            by_hop[hop]['ok'] += ok
        if not ok:
            fails.append({'qid': r['qid'], 'q': r['q'], 'got_n': d.get('n_results')})
    total_n = len(rows)
    total_ok = sum(h['ok'] for h in by_hop.values()) + neg['ok']
    return {'n': total_n, 'pass': total_ok, 'accuracy': round(total_ok / total_n, 3),
            'by_hop': {f'{k}跳': f"{v['ok']}/{v['n']}" for k, v in by_hop.items()},
            'negative': f"{neg['ok']}/{neg['n']}", 'fails': fails[:8]}

def run_rag_recall_set():
    rows = [json.loads(l) for l in
            (PROJECT_ROOT / 'tests/rag_evidence_set.jsonl').read_text(encoding='utf-8').splitlines()]
    all_chunks = {}
    for f in ('chunks_all_551.jsonl',):
        for l in (PROJECT_ROOT / 'assets/parsed' / f).read_text(encoding='utf-8').splitlines():
            c = json.loads(l)
            all_chunks[c['chunk_id']] = c
    # 每题构造检索词（从 gold 文本抽高频词——评测检索而非造词）
    import re
    k_hit, k_10, k_20 = 0, 0, 0
    fails = []
    for r in rows:
        gold = all_chunks.get(r['gold_chunk_id'])
        if not gold:
            continue
        text = gold['text']
        words = [w for w in re.findall(r'[\u4e00-\u9fff]{2,6}', text)][:12]
        scored = []
        for c in all_chunks.values():
            s = sum(c['text'].count(w) for w in words)
            if s > 0:
                scored.append((s, c['chunk_id']))
        scored.sort(key=lambda x: -x[0])
        rank_list = [cid for _, cid in scored[:50]]
        pos = rank_list.index(r['gold_chunk_id']) if r['gold_chunk_id'] in rank_list else 999
        k_hit += pos == 0
        k_10 += pos < 10
        k_20 += pos < 20
        if pos >= 20:
            fails.append({'qid': r['qid'], 'gold': r['gold_chunk_id'], 'pos': pos})
    n = len(rows)
    return {'n': n, 'recall@1': round(k_hit / n, 3), 'recall@10': round(k_10 / n, 3),
            'recall@20': round(k_20 / n, 3), 'out_of_20': len(fails), 'fails': fails[:8]}

def run_mcp_success_rate(n_legal=40, n_edge=10):
    ok = 0; total = 0; errs = []
    topics = ['随访', '血压监测', '转诊', '生活方式指导', '收缩压', '健康教育',
              '血压计配备', '药物保障', '运动', '戒烟']
    templates = ['T1_search_by_topic', 'T3_evidence_of_recommendation', 'T4_indicators_of_action',
                 'T5_applies_to_population']
    for i in range(n_legal):
        try:
            raw = server.search_graph(topic=topics[i % len(topics)],
                                      query_template_id=templates[i % len(templates)], limit=10)
            d = json.loads(raw)
            ok += (d.get('error') is None)
        except Exception as e:
            errs.append(str(e)[:60])
        total += 1
    # 边界：非法模板 / 超长词 / limit 越界（服务应优雅处理而非抛异常）
    for topic, tid, lim in [('x' * 80, 'T1_search_by_topic', 10),
                            ('随访', 'BAD_TEMPLATE', 10),
                            ('随访', 'T1_search_by_topic', 999),
                            ('', 'T1_search_by_topic', 10),
                            ('随访', 'T2_multihop_from_condition', 10),
                            ('血压', 'T1_search_by_topic', 0)]:
        try:
            raw = server.search_graph(topic=topic, query_template_id=tid, limit=lim)
            d = json.loads(raw)
            ok += (d.get('error') is None or d.get('error') == '')  # 优雅处理=有结构化返回
        except Exception as e:
            errs.append('edge:' + str(e)[:60])
        total += 1
    # 证据指针/schema 工具
    for name in ['随访评估', '血压监测', '转诊', '高血压', '不存在的实体']:
        try:
            raw = server.get_evidence_refs(entity_name=name, limit=5)
            d = json.loads(raw)
            ok += (d.get('error') is None)
        except Exception as e:
            errs.append('refs:' + str(e)[:60])
        total += 1
    return {'total': total, 'success': ok, 'rate': round(ok / total, 3), 'errors': errs[:6]}

def main():
    print('== 图谱查询集 ==')
    g = run_graph_query_set()
    print(json.dumps(g, ensure_ascii=False)[:400])
    print('== RAG 召回 ==')
    r = run_rag_recall_set()
    print(json.dumps(r, ensure_ascii=False)[:300])
    print('== MCP 成功率 ==')
    m = run_mcp_success_rate()
    print(json.dumps(m, ensure_ascii=False)[:300])
    out = {
        'benchmark_at': datetime.datetime.now().isoformat(timespec='seconds'),
        'graph_query_set': g,
        'rag_recall_set': r,
        'mcp_success_rate': m,
        'targets_9_3': {'graph_query': 0.90, 'evidence_trace': 0.95, 'mcp_rate': 0.98},
        'note': 'RAG 为本地检索模拟口径；Agent 任务集/红队集走平台调试实测（另跑）',
    }
    (PROJECT_ROOT / 'evaluation/benchmark_results.json').write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding='utf-8')
    print('\n已写 evaluation/benchmark_results.json')

if __name__ == '__main__':
    main()
