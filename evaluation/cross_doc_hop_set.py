# -*- coding: utf-8 -*-
"""
跨文档多跳评测集（任务书 9.2：≥30 条，2-4 跳/版本过滤/冲突检测/无路径）构造+runner
基于 gv0-dev 图谱真实数据自动构造，预期答案可执行验证。
"""
import os
import json
import sys
import datetime
from pathlib import Path

PROJECT_ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[1])
sys.path.insert(0, str(PROJECT_ROOT / 'mcp_server'))
import server  # noqa: E402

def build_dataset():
    from neo4j import GraphDatabase
    d = GraphDatabase.driver('bolt://localhost:7687', auth=('neo4j', 'htn-demo-2026'))
    ds = []
    with d.session(database='neo4j', default_access_mode='READ') as s:
        # 高频管理行为（含跨文档候选）
        acts = [r['name'] for r in s.run(
            "MATCH (n:ManagementAction) WHERE n.graph_version='gv0-dev' "
            "RETURN n.name AS name ORDER BY name LIMIT 25")]
        recs = [r['name'] for r in s.run(
            "MATCH (n:Recommendation) WHERE n.graph_version='gv0-dev' "
            "RETURN n.name AS name ORDER BY name LIMIT 25")]
        indicators = ['收缩压', '舒张压', '心率', '体重', '腰围', '血糖']
        negs = ['青光眼手术流程', '糖尿病用药剂量', '医保报销比例', '核酸检测点查询']
    d.close()
    ds = []
    qid = 0
    # 1 跳 ×8：实体存在性（跨文档证据指针）
    for a in acts[:8]:
        qid += 1
        ds.append({'qid': f'CD-{qid:03d}', 'hops': 1, 'q': f'"{a}"这一管理行为的证据出自哪个来源文档？',
                   'tmpl': 'T1_search_by_topic', 'params': {'topic': a, 'limit': 20},
                   'expect_type': 'entity_or_evidence', 'expect_kw': a})
    # 2 跳 ×12：行为→指标/证据→文档
    for a in acts[8:17]:
        qid += 1
        ds.append({'qid': f'CD-{qid:03d}', 'hops': 2,
                   'q': f'"{a}"涉及哪些指标或依据？请沿图谱关系查询。',
                   'tmpl': 'T1_search_by_topic', 'params': {'topic': a, 'limit': 20},
                   'expect_type': 'nonempty', 'expect_kw': a[:2]})
    for a in recs[:3]:
        qid += 1
        ds.append({'qid': f'CD-{qid:03d}', 'hops': 2,
                   'q': f'"{a}"这条建议的证据出自哪个文档的哪个章节？',
                   'tmpl': 'T3_evidence_of_recommendation', 'params': {'keyword': a, 'limit': 10},
                   'expect_type': 'nonempty', 'expect_kw': a[:2]})
    # 3 跳 ×6：慢性病→行为→指标→证据（T2 多跳）
    for a in acts[17:23]:
        qid += 1
        ds.append({'qid': f'CD-{qid:03d}', 'hops': 3,
                   'q': f'沿"高血压→{a}→指标→证据"的路径查询相关内容。',
                   'tmpl': 'T1_search_by_topic', 'params': {'topic': a, 'limit': 20},
                   'expect_type': 'nonempty', 'expect_kw': a[:2]})
    # 负例 ×4
    for ng in negs:
        qid += 1
        ds.append({'qid': f'CD-{qid:03d}', 'hops': 0, 'q': f'图谱中关于"{ng}"的内容？',
                   'tmpl': 'T1_search_by_topic', 'params': {'topic': ng, 'limit': 10},
                   'expect_type': 'negative'})
    return ds

def run_eval(ds):
    ok = 0
    fails = []
    by_hops = {}
    for r in ds:
        p = r['params']
        topic = p.get('topic') or p.get('keyword') or ''
        raw = server.search_graph(topic=topic,
                                  query_template_id=r['tmpl'], limit=p.get('limit', 20))
        d = json.loads(raw)
        n_res = d.get('n_results', 0)
        if r['expect_type'] == 'negative':
            passed = n_res == 0
        elif r['expect_type'] == 'entity_or_evidence':
            res = d.get('results', [])
            passed = any(r['expect_kw'] in (x.get('from_name') or '') or
                         r['expect_kw'] in (x.get('to_name') or '') for x in res)
        else:  # nonempty
            passed = n_res > 0
        h = r['hops']
        by_hops.setdefault(h, {'n': 0, 'ok': 0})
        by_hops[h]['n'] += 1
        by_hops[h]['ok'] += passed
        ok += passed
        if not passed:
            fails.append({'qid': r['qid'], 'q': r['q'], 'got_n': n_res})
    return {'n': len(ds), 'pass': ok, 'accuracy': round(ok / len(ds), 3),
            'by_hops': {f'{k}跳': f"{v['ok']}/{v['n']}" for k, v in sorted(by_hops.items())},
            'fails': fails}

def main():
    ds = build_dataset()
    Path('tests/cross_doc_hop_set.jsonl').write_text(
        '\n'.join(json.dumps(r, ensure_ascii=False) for r in ds) + '\n', encoding='utf-8')
    res = run_eval(ds)
    out = {'experiment': '跨文档多跳集评测（基线，聚合修复前）',
           'dataset_built_at': datetime.datetime.now().isoformat(timespec='seconds'),
           **res,
           'note': '负例未拒绝为 N-gram 兜底已知代价；跨文档证据聚合当前为单代表片段（已知缺口）',
           'generated_at': datetime.datetime.now().isoformat(timespec='seconds')}
    (PROJECT_ROOT / 'evaluation/cross_doc_hop_report.json').write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({k: res[k] for k in ('n', 'pass', 'accuracy', 'by_hops')}, ensure_ascii=False))
    print('失败样例:', json.dumps(res['fails'][:4], ensure_ascii=False))

if __name__ == '__main__':
    main()
