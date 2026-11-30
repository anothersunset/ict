# -*- coding: utf-8 -*-
"""
表格专项抽取通道（任务书 6.7 第 1/2 步的多模态部分、ASSET-05）
运行： python table_extract.py
输入： assets/parsed/SRC-*/table_assets.jsonl（解析器产出的结构化表格数据）
输出： 各 SRC 目录 table_chunks.jsonl（表格文本化，供引文核验）
       ontology/extraction/table_candidates.jsonl（表格语义候选）
设计：
  - 勾选矩阵（表1）语义 = "某类评估应检查某项"；提示词定制解释该语义，产出与主 schema 一致的候选
  - 表格先文本化为 markdown 伪 chunk（chunk_id=TBL-xxx），候选 quote 指向它，QUOTE 校验复用主链路
  - 主力抽取模型与主链路一致（glm-4-plus），安全红线同样生效
"""
import datetime
import json
import os
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

import requests
import yaml

PROJECT_ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[1])
ALLOWED_API_HOSTS = {'open.bigmodel.cn'}
LLM = {
    'endpoint': 'https://open.bigmodel.cn/api/paas/v4/chat/completions',
    'model': 'glm-4-plus',
    'temperature': 0.1,
    'timeout': 90,
    'max_tokens': 3000,
}

SCHEMA_HINT = """输出 JSON 格式（与主本体 schema 一致）：
{"entities": [{"cls": "ManagementAction|HealthIndicator|Recommendation", "name": "规范名", "props": {}, "quote": "表格中的原行文字", "confidence": 0.9}],
 "relations": [{"type": "INVOLVES_INDICATOR|APPLIES_TO|INCLUDES_ACTION", "from": "实体名", "to": "实体名", "condition_note": "勾选列名（如 首次评估/每次随访评估/年度评估）", "quote": "表格中的原行文字", "confidence": 0.9}]}
勾选矩阵语义约定：行=检查/管理项目，列=评估类型，√ 表示该评估类型应包含该项目。
例如行"血压"在列"每次随访评估"打勾 → 实体 ManagementAction(随访评估) 与 HealthIndicator(血压) 的 INVOLVES_INDICATOR 关系。
只抽取表格明确表达的内容；√/空格以外的不确定标记不要猜。"""

SYSTEM_PROMPT = """你是严谨的医学知识工程助手，从健康管理标准表格中抽取结构化本体候选。
铁律：
1. 只抽取表格明确表达的知识（勾选/文字），禁止凭常识补充。
2. quote 必须逐字摘自给出的表格文本。
3. 实体命名用规范名（如 血压→收缩压/舒张压 需拆分时按表格原文，表格只写"血压"则用"血压"）。
4. 涉及药物剂量、个体诊疗结论的内容一律不抽。
5. 只输出 JSON。"""

def check_url(url):
    p = urlparse(url)
    if p.scheme != 'https' or p.hostname not in ALLOWED_API_HOSTS:
        raise ValueError(f'外呼地址不在白名单：{url}')
    return url

def table_to_markdown(tab):
    rows = tab.get('data') or []
    lines = []
    for r in rows:
        cells = [(str(c) if c is not None else '') for c in r]
        lines.append(' | '.join(cells))
    return '\n'.join(lines)

def call_llm(prompt):
    s = requests.Session()
    s.trust_env = False   # 智谱境内直连（忽略环境代理）
    resp = s.post(check_url(LLM['endpoint']),
                  headers={'Content-Type': 'application/json; charset=utf-8',
                           'Authorization': f"Bearer {os.environ['GLM_API_KEY']}"},
                  json={'model': LLM['model'], 'temperature': LLM['temperature'],
                        'max_tokens': LLM['max_tokens'],
                        'messages': [{'role': 'system', 'content': SYSTEM_PROMPT},
                                     {'role': 'user', 'content': prompt}]},
                  timeout=LLM['timeout'], allow_redirects=False)
    resp.raise_for_status()
    t = resp.json()['choices'][0]['message']['content'].strip()
    if t.startswith('```'):
        t = t.split('```')[1]
        if t.startswith('json'):
            t = t[4:]
    return json.loads(t.strip())

def main():
    if not os.environ.get('GLM_API_KEY'):
        print('错误：GLM_API_KEY 未设置', flush=True); sys.exit(2)
    parsed_dir = PROJECT_ROOT / 'assets/parsed'
    src_dirs = [d for d in parsed_dir.iterdir() if d.is_dir() and d.name.startswith('SRC-')]
    all_chunks, all_cands = [], []
    for sd in src_dirs:
        tab_path = sd / 'table_assets.jsonl'
        if not tab_path.exists():
            continue
        tabs = [json.loads(l) for l in tab_path.read_text(encoding='utf-8').splitlines() if l.strip()]
        for tab in tabs:
            md = table_to_markdown(tab)
            if len(md.strip()) < 10:
                continue
            chunk = {
                'chunk_id': f"{tab['asset_id']}-TBL",
                'source_id': tab['source_id'], 'asset_id': tab['asset_id'],
                'page': tab['page'], 'section_no': '表格', 'section_title': tab.get('caption', ''),
                'text': f"{tab.get('caption', '')}\n{md}\n（注：√ 表示对应评估类型包含该项目）",
            }
            all_chunks.append(chunk)
            try:
                data = call_llm(f"【表格】（asset_id={tab['asset_id']}，page={tab['page']}）\n{chunk['text']}\n\n{SCHEMA_HINT}")
            except Exception as e:
                print(f"[{tab['asset_id']}] 抽取失败: {str(e)[:80]}", flush=True)
                continue
            n_e = 0
            for ent in data.get('entities', []):
                n_e += 1
                all_cands.append({
                    'candidate_id': f"TBL-E{n_e:03d}-{tab['asset_id'][-8:]}",
                    'kind': 'entity', 'cls': ent.get('cls', ''),
                    'name': ent.get('name', ''), 'props': ent.get('props', {}),
                    'quote': ent.get('quote', ''),
                    'chunk_id': chunk['chunk_id'], 'page': tab['page'],
                    'section_no': '表格', 'source_id': tab['source_id'],
                    'confidence': ent.get('confidence', 0.5),
                    'model': LLM['model'], 'channel': 'table',
                })
            n_r = 0
            for rel in data.get('relations', []):
                n_r += 1
                all_cands.append({
                    'candidate_id': f"TBL-R{n_r:03d}-{tab['asset_id'][-8:]}",
                    'kind': 'relation', 'rel_type': rel.get('type', ''),
                    'from': rel.get('from', ''), 'to': rel.get('to', ''),
                    'condition_note': rel.get('condition_note', ''),
                    'quote': rel.get('quote', ''),
                    'chunk_id': chunk['chunk_id'], 'page': tab['page'],
                    'section_no': '表格', 'source_id': tab['source_id'],
                    'confidence': rel.get('confidence', 0.5),
                    'model': LLM['model'], 'channel': 'table',
                })
            print(f"[{tab['asset_id']}] 实体:{n_e} 关系:{n_r}", flush=True)
            time.sleep(0.5)

    # 落盘：table chunks（分 SRC）+ 合并候选
    for c in all_chunks:
        sd = parsed_dir / c['source_id']
        existing = []
        p = sd / 'table_chunks.jsonl'
        if p.exists():
            existing = [json.loads(l) for l in p.read_text(encoding='utf-8').splitlines() if l.strip()]
        existing = [e for e in existing if e['chunk_id'] != c['chunk_id']] + [c]
        p.write_text('\n'.join(json.dumps(e, ensure_ascii=False) for e in existing) + '\n',
                     encoding='utf-8')
    out = PROJECT_ROOT / 'ontology/extraction/table_candidates.jsonl'
    out.write_text('\n'.join(json.dumps(c, ensure_ascii=False) for c in all_cands) + ('\n' if all_cands else ''),
                   encoding='utf-8')
    report = {'n_table_chunks': len(all_chunks), 'n_candidates': len(all_cands),
              'model': LLM['model'],
              'ran_at': datetime.datetime.now().isoformat(timespec='seconds')}
    (PROJECT_ROOT / 'ontology/extraction/table_extract_report.json').write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2))

if __name__ == '__main__':
    main()
