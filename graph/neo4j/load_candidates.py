# -*- coding: utf-8 -*-
"""
候选入库脚本（W4，任务书 6.1 第 7 步的 demo 替代版）
运行： python load_candidates.py
输入： ontology/extraction/validated_candidates.jsonl
动作： status=pass 的候选写入 Neo4j 开发验证图谱（graph_version=gv0-dev）
安全边界（重要）：
  - 当前无人工审核条件，入库图谱标记 review_status='auto_pass_demo'，是【开发验证版】，
    不是任务书定义的"正式图谱"；人工审核具备后走 apply_review 正式发布流程（另建版本）。
  - 所有 Cypher 值一律参数绑定（$param）；标签名只允许 schema 白名单内的类（校验后拼接，
    Cypher 语法不支持标签参数化——这是 Neo4j 官方导入的标准做法）。
  - 连接凭据从环境变量 NEO4J_PASSWORD 读取，不落盘（.env 文件仅本地保存，已 gitignore）。
"""
import datetime
import hashlib
import json
import os
import sys
from pathlib import Path

import yaml
from neo4j import GraphDatabase

PROJECT_ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2])
PATHS = {
    'in': PROJECT_ROOT / 'ontology/extraction/validated_candidates.jsonl',
    'schema': PROJECT_ROOT / 'ontology/schema/ontology_schema.yaml',
    'init': PROJECT_ROOT / 'graph/neo4j/init_constraints.cypher',
    'report': PROJECT_ROOT / 'graph/neo4j/load_report.json',
}
GRAPH_VERSION = 'gv0-dev'
NEO4J_URI = 'bolt://localhost:7687'
NEO4J_USER = 'neo4j'

def get_password():
    pw = os.environ.get('NEO4J_PASSWORD')
    if not pw:
        # 从 deployment/.env 读取（仅本地开发用，文件已 gitignore）
        env_file = PROJECT_ROOT / 'deployment/.env'
        if env_file.exists():
            for line in env_file.read_text(encoding='utf-8').splitlines():
                if line.startswith('NEO4J_AUTH=neo4j/'):
                    pw = line.split('/', 1)[1]
    if not pw:
        print('错误：NEO4J_PASSWORD 未设置且 deployment/.env 无 NEO4J_AUTH'); sys.exit(2)
    return pw

def run_init(session):
    """执行约束/索引初始化（cypher 文件按分号拆句逐条执行）"""
    stmts = [s.strip() for s in PATHS['init'].read_text(encoding='utf-8').split(';') if s.strip()]
    for st in stmts:
        session.run(st)

def main():
    schema = yaml.safe_load(PATHS['schema'].read_text(encoding='utf-8'))
    valid_classes = set(schema['classes'].keys())
    rows = [json.loads(l) for l in PATHS['in'].read_text(encoding='utf-8').splitlines() if l.strip()]
    pass_rows = [r for r in rows if r['status'] == 'pass']
    print(f'候选 {len(rows)} 条，pass {len(pass_rows)} 条 → {GRAPH_VERSION}')

    driver = GraphDatabase.driver(NEO4J_URI, auth=(NEO4J_USER, get_password()))
    driver.verify_connectivity()
    print('Neo4j 连接成功')

    n_doc = 0; n_frag = 0; n_ent = 0; n_rel = 0; n_bad = 0
    with driver.session(database='neo4j') as session:
        run_init(session)

        # ---- 来源文档（本批全部来自 SRC-001） ----
        for src_id in sorted({r['source_id'] for r in pass_rows}):
            session.run(
                'MERGE (d:GuidelineDocument {doc_id: $doc_id}) '
                'SET d.title = $title, d.graph_version = $gv, d.review_status = $rs',
                doc_id=src_id,
                title='基层医疗卫生机构高血压防治管理标准（WS/T 872—2025）',
                gv=GRAPH_VERSION, rs='auto_pass_demo')
            n_doc += 1

        # ---- 证据片段 + PART_OF ----
        # chunk_id → frag_id 映射：同一 chunk 的多条候选共享一个证据片段节点
        # （避免按 chunk_id MERGE 失败导致碎片翻倍）
        chunk_frag = {}
        for r in pass_rows:
            q = (r.get('quote') or '').strip()
            if not q:
                continue
            ck = r.get('chunk_id')
            if ck in chunk_frag:
                continue  # 该 chunk 的代表片段已建
            # 稳定哈希：Python 内置 hash() 跨进程随机化会导致 frag_id 漂移（MERGE 防不住→翻倍），
            # 必须用 md5（同 quote 永远同 ID，重跑幂等）
            fid = f"{ck}-F{hashlib.md5(q.encode('utf-8')).hexdigest()[:10]}"
            chunk_frag[ck] = fid
            session.run(
                'MERGE (f:EvidenceFragment {frag_id: $fid}) '
                'SET f.text = $text, f.page = $page, f.section_no = $sec, f.chunk_id = $chunk, '
                '    f.source_id = $src, f.graph_version = $gv, f.review_status = $rs '
                'MERGE (d:GuidelineDocument {doc_id: $src}) '
                'MERGE (f)-[:PART_OF {graph_version: $gv}]->(d)',
                fid=fid, text=q, page=r.get('page'), sec=r.get('section_no'),
                chunk=ck, src=r.get('source_id'), gv=GRAPH_VERSION, rs='auto_pass_demo')
            n_frag += 1

        # ---- 领域实体节点（标签白名单校验；属性参数绑定） ----
        # name+cls 去重：同批同名同类合并为一个节点，保留首个 candidate_id
        seen = {}
        ent_rows = [r for r in pass_rows if r['kind'] == 'entity']
        for r in ent_rows:
            cls = r.get('cls')
            if cls not in valid_classes:
                n_bad += 1
                continue
            key = (cls, (r.get('name') or '').strip())
            if key in seen:
                continue
            seen[key] = r
            session.run(
                f'MERGE (n:{cls} {{name: $name}}) '   # 标签来自白名单 valid_classes 校验
                'SET n.canonical_id = $cid, n.candidate_id = $cand, '
                '    n.confidence = $conf, n.graph_version = $gv, n.review_status = $rs, '
                '    n.props_json = $props '
                'WITH n '
                'MERGE (f:EvidenceFragment {frag_id: $fid}) '
                'MERGE (n)-[:EXTRACTED_FROM {graph_version: $gv}]->(f)',
                name=key[1], cid=r.get('canonical_id') or '', cand=r['candidate_id'],
                conf=float(r.get('confidence', 0.5)), gv=GRAPH_VERSION, rs='auto_pass_demo',
                props=json.dumps(r.get('props') or {}, ensure_ascii=False),
                fid=chunk_frag.get(r.get('chunk_id'), ''))
            n_ent += 1

        # ---- 领域关系边（两端按 name+cls 匹配已建节点；类型白名单校验） ----
        for r in pass_rows:
            if r['kind'] != 'relation':
                continue
            rt = r.get('rel_type')
            if rt not in schema['relations']:
                n_bad += 1
                continue
            d_def = schema['relations'][rt]
            if '__any__' in d_def['domain'] or '__any__' in d_def['range']:
                continue  # RELATED_TO 泛关系 v0 不入库（防滥用，任务书 6.3）
            f_cls = [c for c in d_def['domain'] if c in valid_classes]
            t_cls = [c for c in d_def['range'] if c in valid_classes]
            if not f_cls or not t_cls:
                continue
            # 尝试按白名单类匹配两端（多类任一命中即可）
            created = False
            for fc in f_cls:
                if created: break
                for tc in t_cls:
                    if created: break
                    # 关系候选的 from/to 是实体名；按 类标签+name 匹配本批已建节点
                    res = session.run(
                        f'MATCH (a:{fc} {{name: $fname}}) '            # 标签白名单校验
                        f'MATCH (b:{tc} {{name: $tname}}) '           # 标签白名单校验
                        'MERGE (a)-[e:' + rt + ' {graph_version: $gv}]->(b) '
                        'SET e.condition_note = $cond, e.quote = $q, '
                        '    e.confidence = $conf, e.review_status = $rs '
                        'RETURN e.graph_version AS gv LIMIT 1',
                        fname=(r.get('from') or '').strip(),
                        tname=(r.get('to') or '').strip(),
                        gv=GRAPH_VERSION, cond=r.get('condition_note') or '',
                        q=(r.get('quote') or ''), conf=float(r.get('confidence', 0.5)),
                        rs='auto_pass_demo')
                    if res.single() is not None:
                        created = True
            if created:
                n_rel += 1

        # ---- SUPPORTED_BY 物化（任务书 6.3 语义对齐） ----
        # LLM 候选几乎只产 EXTRACTED_FROM；对建议/行为/机构要求类实体，
        # 依据其已连证据片段物化 SUPPORTED_BY（幂等 MERGE）
        mat = session.run(
            'MATCH (n) WHERE n.graph_version = $gv '
            'AND (n:Recommendation OR n:ManagementAction OR n:OrgRequirement) '
            'MATCH (n)-[:EXTRACTED_FROM]->(f:EvidenceFragment) '
            'MERGE (n)-[e:SUPPORTED_BY {graph_version: $gv}]->(f) '
            'RETURN count(e) AS c', gv=GRAPH_VERSION)
        n_supported = mat.single()['c']

        counts = session.run(
            'MATCH (n) WHERE n.graph_version = $gv RETURN count(n) AS total', gv=GRAPH_VERSION)
        total = counts.single()['total']

    driver.close()
    report = {
        'graph_version': GRAPH_VERSION,
        'mode': 'dev_demo_auto_pass（无人工审核条件的开发验证版）',
        'n_pass_candidates': len(pass_rows),
        'n_docs': n_doc, 'n_fragments': n_frag,
        'n_entities': n_ent, 'n_relations': n_rel,
        'n_supported_by_materialized': n_supported,
        'n_rejected_this_batch': n_bad,
        'n_nodes_total': total,
        'loaded_at': datetime.datetime.now().isoformat(timespec='seconds'),
    }
    PATHS['report'].write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2))

if __name__ == '__main__':
    main()
