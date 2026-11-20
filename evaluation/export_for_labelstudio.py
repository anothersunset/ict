# -*- coding: utf-8 -*-
"""
review_queue.csv → Label Studio 导入（v3：PDF 断行清洗 + 分层排版审核界面）
运行： python export_for_labelstudio.py
输出： labelstudio_import.json + labelstudio_label_config.xml
"""
import csv
import json
import re
from pathlib import Path

from neo4j import GraphDatabase

PROJECT_ROOT = Path('D:/htn-agent')
IN_CSV = PROJECT_ROOT / 'ontology/review/review_queue.csv'
OUT_JSON = PROJECT_ROOT / 'labelstudio_import.json'
CFG_XML = PROJECT_ROOT / 'labelstudio_label_config.xml'
LIMIT = 40

LABEL_CONFIG = """<View className="root" style="maxWidth:720px; fontSize:14px; lineHeight:1.8">
  <Header value="本体候选审核" style="fontSize:20px; fontWeight:bold; marginBottom:2px"/>
  <Text name="meta" value="$meta" style="fontSize:16px; fontWeight:600; color:#1d4ed8; marginBottom:2px"/>
  <Text name="meta2" value="$meta2" style="color:#6b7280; fontSize:12px; marginBottom:6px"/>
  <Header value="① 引文（逐字）" style="fontSize:13px; color:#6b7280; marginTop:8px"/>
  <Text name="quote" value="$quote" style="background:#fffbeb; border:1px solid #f59e0b; borderRadius:6px; padding:10px; color:#78350f"/>
  <Header value="② 上下文（前文 / 后文）" style="fontSize:13px; color:#6b7280; marginTop:10px"/>
  <Text name="ctx1" value="前：$context_before" style="background:#f8fafc; borderRadius:6px; padding:8px; color:#475569; fontSize:13px"/>
  <Text name="ctx2" value="后：$context_after" style="background:#f8fafc; borderRadius:6px; padding:8px; color:#475569; fontSize:13px"/>
  <Header value="③ 图谱查重" style="fontSize:13px; color:#6b7280; marginTop:10px"/>
  <Text name="graph_dup" value="$graph_dup" style="background:#fef3c7; borderRadius:6px; padding:8px; color:#92400e"/>
  <Header value="④ 属性" style="fontSize:13px; color:#6b7280; marginTop:10px"/>
  <Text name="props" value="$props" style="color:#6b7280; fontSize:13px"/>
  <Header value="⑤ 审核判定" style="fontSize:13px; color:#6b7280; marginTop:12px"/>
  <Choices name="action" toName="meta" choice="single-radio" required="true">
    <Choice value="approve">approve 通过</Choice>
    <Choice value="edit">edit 修改后通过</Choice>
    <Choice value="reject">reject 拒绝</Choice>
    <Choice value="defer">defer 暂缓</Choice>
  </Choices>
  <TextArea name="note" toName="meta" placeholder="审核理由（reject/edit 必填）" maxRows="3"/>
</View>"""

def clean_pdf_text(s, limit=None):
    """PDF 断行清洗：连字符断词合并（polypep-\\ntide→polypeptide）、换行转空格、压连续空格"""
    if not s:
        return ''
    t = s.replace('-\n', '').replace('\n', ' ')
    t = re.sub(r' {2,}', ' ', t).strip()
    if limit and len(t) > limit:
        t = t[:limit] + '…'
    return t

def load_chunk_map():
    chunk_map = {}
    parsed_dir = PROJECT_ROOT / 'assets/parsed'
    files = [parsed_dir / 'chunks.jsonl']
    for d in parsed_dir.iterdir():
        if d.is_dir():
            for n in ('chunks.jsonl', 'vlm_chunks.jsonl', 'table_chunks.jsonl'):
                f = d / n
                if f.exists():
                    files.append(f)
    for f in files:
        if not f.exists():
            continue
        cl = [json.loads(l) for l in f.read_text(encoding='utf-8').splitlines() if l.strip()]
        for i, c in enumerate(cl):
            chunk_map[c['chunk_id']] = {
                'before': cl[i - 1]['text'] if i > 0 else '（首块）',
                'after': cl[i + 1]['text'] if i + 1 < len(cl) else '（末块）',
            }
    return chunk_map

def main():
    rows = list(csv.DictReader(IN_CSV.open(encoding='utf-8-sig')))
    pending = [r for r in rows if not (r.get('review_action') or '').strip()]
    pending.sort(key=lambda r: (int(r.get('priority') or 1), float(r.get('review_score') or 1)))
    picked = pending[:LIMIT]
    print(f'待审 {len(pending)} 条（置顶高影响优先）')

    chunk_map = load_chunk_map()
    driver = GraphDatabase.driver('bolt://localhost:7687', auth=('neo4j', 'htn-demo-2026'))

    def graph_dup(name):
        if not (name or '').strip():
            return '（关系候选：按两端实体名称核对）'
        with driver.session(database='neo4j', default_access_mode='READ') as s:
            rec = s.run("MATCH (n {name: $nm, graph_version: 'gv0-dev'}) RETURN labels(n)[0] AS l LIMIT 1",
                        nm=name).single()
        return f"⚠ 图谱已存在同名节点（{rec['l']}）——可能是重复候选" if rec else '图谱无同名（新实体）'

    tasks = []
    for r in picked:
        kind_label = r.get('cls') or r.get('rel_type') or ''
        name_label = r.get('name') or f"{r.get('from')} → {r.get('to')}"
        ck = r.get('chunk_id') or ''
        nb = chunk_map.get(ck, {})
        flags = (r.get('validation_flags') or '').strip() or '全部通过'
        props_raw = r.get('props')
        props_txt = '（无额外属性）' if not props_raw or props_raw == '{}' else str(props_raw)[:180]
        tasks.append({
            'data': {
                'meta': f"[{kind_label}] {name_label}　|　置信度 {r.get('confidence', '')}",
                'meta2': (f"位置: {r.get('source_id', '')} 第{r.get('page', '')}页 "
                          f"{r.get('section_no', '')}　|　校验: {flags}　|　ID: {r['candidate_id']}"),
                'quote': clean_pdf_text(r.get('quote'), 260) or '（无引文）',
                'context_before': clean_pdf_text(nb.get('before', ''), 150) or '（无）',
                'context_after': clean_pdf_text(nb.get('after', ''), 150) or '（无）',
                'graph_dup': graph_dup(r.get('name')),
                'props': props_txt,
                'candidate_id': r['candidate_id'],
            }
        })
    driver.close()

    OUT_JSON.write_text(json.dumps(tasks, ensure_ascii=False, indent=1), encoding='utf-8')
    CFG_XML.write_text(LABEL_CONFIG, encoding='utf-8')
    print(f'导出 {len(tasks)} 条 → {OUT_JSON}')
    print(f'标注配置 → {CFG_XML}')

if __name__ == '__main__':
    main()
