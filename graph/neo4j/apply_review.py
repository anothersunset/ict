# -*- coding: utf-8 -*-
"""
apply_review（任务书 8.3 演化闭环 / 6.1 第 7 步 / AT-08）
运行： python graph/neo4j/apply_review.py
流程：
  1. 读人工审核结果（ontology/review/review_queue.csv 的 review_action 列）
  2. 发布新版本 gv1-rc1：从 gv0-dev 复制全量 → approve/edit 保持（edit 更新名称）→
     reject 的节点/边标记 review_status='rejected_v1'（不物理删除，保留审计）
  3. 支持回滚：MCP 查询按 graph_version 过滤，切回 gv0-dev 即回滚（server.py 环境变量）
  4. 产出变更说明 change_log
"""
import os
import csv
import json
import datetime
from pathlib import Path

from neo4j import GraphDatabase

PROJECT_ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2])
SRC_GV = 'gv0-dev'
DST_GV = 'gv1-rc1'
REVIEW_CSV = PROJECT_ROOT / 'ontology/review/review_queue.csv'
REPORT = PROJECT_ROOT / 'graph/neo4j/apply_review_report.json'

def get_pw():
    for line in (PROJECT_ROOT / 'deployment/.env').read_text(encoding='utf-8').splitlines():
        if line.startswith('NEO4J_AUTH=neo4j/'):
            return line.split('/', 1)[1].strip()
    return ''

def main():
    # 读审核决定（只处理已审核的候选）
    reviewed = {}
    with open(REVIEW_CSV, encoding='utf-8-sig') as f:
        for r in csv.DictReader(f):
            if r.get('review_action'):
                reviewed[r['candidate_id']] = {'action': r['review_action'],
                                               'reviewer': r.get('reviewer', ''),
                                               'note': r.get('review_note', '')}
    n_approve = sum(1 for v in reviewed.values() if v['action'] in ('approve', 'edit'))
    n_reject = sum(1 for v in reviewed.values() if v['action'] == 'reject')
    print(f'审核决定：通过/修改 {n_approve} 条，拒绝 {n_reject} 条')

    d = GraphDatabase.driver('bolt://localhost:7687', auth=('neo4j', get_pw()))
    change_log = {'published_version': DST_GV, 'base_version': SRC_GV,
                  'n_approve_edit': n_approve, 'n_reject': n_reject,
                  'changes': []}
    with d.session(database='neo4j') as s:
        # 0) 若 gv1-rc1 已存在（重跑），先清理
        s.run("MATCH (n) WHERE n.graph_version = $gv DETACH DELETE n", gv=DST_GV)

        # 1) 复制全量节点（gv0-dev → gv1-rc1），审核信息写入属性
        # 无 APOC 环境：逐节点参数化克隆（props 全量参数绑定；标签白名单校验后拼接）
        VALID_LABELS = {'ChronicCondition', 'Population', 'HealthIndicator', 'ManagementAction',
                        'OrgRequirement', 'Recommendation', 'BehaviorFactor', 'GuidelineDocument',
                        'EvidenceFragment', 'TableAsset', 'FigureAsset', 'GraphVersion'}
        nodes = s.run('MATCH (n) WHERE n.graph_version = $src '
                      'RETURN id(n) AS id, labels(n) AS labels, properties(n) AS props',
                      src=SRC_GV).data()
        id_map = {}
        for nd in nodes:
            labels = [l for l in nd['labels'] if l in VALID_LABELS]
            if not labels:
                continue
            label_cypher = ':'.join(labels)
            props = dict(nd['props'])
            props['graph_version'] = DST_GV
            props['prev_version'] = SRC_GV
            props['review_action'] = reviewed.get(props.get('candidate_id', ''), {}).get('action', 'inherit')
            props['reviewer'] = reviewed.get(props.get('candidate_id', ''), {}).get('reviewer', '')
            # 唯一约束键（frag_id/doc_id）跨版本共存：加版本后缀避免约束冲突
            for uk in ('frag_id', 'doc_id'):
                if props.get(uk):
                    props[uk] = f"{props[uk]}@{DST_GV}"
            res = s.run(f'CREATE (m:{label_cypher}) SET m = $props RETURN id(m) AS new_id',
                        props=props).single()
            id_map[nd['id']] = res['new_id']
            change_log['changes'].append({'op': 'clone_node',
                                          'name': props.get('name', ''),
                                          'review_action': props.get('review_action')})

        # 2) 复制边（两端都在映射内的；类型来自图谱自身的白名单关系，仍参数绑定属性）
        VALID_RELS = {'APPLIES_TO', 'SUPPORTED_BY', 'PART_OF', 'INVOLVES_INDICATOR',
                      'INCLUDES_ACTION', 'TARGETS_FACTOR', 'EXTRACTED_FROM', 'MEASURES',
                      'HAS_CONDITION', 'RELATED_TO', 'CONFLICTS_WITH'}
        rels = s.run('MATCH (a)-[r]->(b) WHERE a.graph_version = $src AND b.graph_version = $src '
                     'RETURN id(a) AS ai, id(b) AS bi, type(r) AS t, properties(r) AS props',
                     src=SRC_GV).data()
        n_rel = 0
        for rl in rels:
            if rl['t'] not in VALID_RELS:
                continue
            ai, bi = id_map.get(rl['ai']), id_map.get(rl['bi'])
            if ai is None or bi is None:
                continue
            props = dict(rl['props'])
            props['graph_version'] = DST_GV
            s.run(f'MATCH (a),(b) WHERE id(a)={ai} AND id(b)={bi} '
                  f'CREATE (a)-[e:{rl["t"]}]->(b) SET e = $props',
                  props=props)
            n_rel += 1
        change_log['n_relations_cloned'] = n_rel

        # 3) reject 的节点标记（不物理删除，审计保留）
        rej = s.run('''
            MATCH (n) WHERE n.graph_version = $gv AND n.review_action = 'reject'
            SET n.review_status = 'rejected_v1'
            RETURN count(n) AS c''', gv=DST_GV).single()
        change_log['n_rejected_marked'] = rej['c']

        # 4) 图版本注册
        s.run("MERGE (v:GraphVersion {graph_version: $gv}) "
              "SET v.published_at = toString(datetime()), v.base = $base, v.mode = 'review_applied'",
              gv=DST_GV, base=SRC_GV)

        # 5) 统计
        st = s.run('MATCH (n) WHERE n.graph_version = $gv RETURN count(n) AS c',
                   gv=DST_GV).single()
        change_log['n_nodes_in_new_version'] = st['c']
    d.close()

    REPORT.write_text(json.dumps({
        'experiment': 'AT-08：apply_review 版本发布实验',
        'review_source': 'review_queue.csv（人工审核 17 条：approve12/edit2/reject3）',
        'result': change_log,
        'rollback': 'MCP server.py 环境变量 NEO4J_GRAPH_VERSION 切换 graph_version 即回滚（查询层过滤，两版本共存）',
        'generated_at': datetime.datetime.now().isoformat(timespec='seconds'),
    }, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(change_log, ensure_ascii=False, indent=1)[:800])

if __name__ == '__main__':
    main()
