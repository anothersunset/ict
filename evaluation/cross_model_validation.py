# -*- coding: utf-8 -*-
"""
双模型交叉认证（方案 B：零人工标注的机器版"双人标注"）
GLM 侧 = 主链路 glm-4-plus 对 SRC-001 同批 chunk 的既有抽取产物（零 API 调用）
DeepSeek 侧 = deepseek-flash 对同批 chunk 现抽
两模型一致的候选 = 高置信；仅单模型 = 分歧点（转人工复核）。
"""
import json
import re
import time
import datetime
from pathlib import Path

import requests

PROJECT_ROOT = Path('D:/htn-agent')
CACHE = PROJECT_ROOT / 'evaluation/cross_model_raw_cache.json'

DS_KEY = None
for line in (PROJECT_ROOT / 'deployment/.env').read_text(encoding='utf-8').splitlines():
    if line.startswith('DEEPSEEK_API_KEY='):
        DS_KEY = line.split('=', 1)[1].strip()

SYSTEM_PROMPT = """你是严谨的医学知识工程助手，从高血压管理标准的原文片段中抽取结构化本体候选。
铁律：
1. 只抽取原文明确表达的知识，禁止凭医学常识补充原文没有的内容。
2. 每条候选的 quote 字段必须逐字摘自原文片段。
3. 实体命名优先使用规范名（如 收缩压/舒张压/血压监测/随访评估/生活方式指导/转诊）。
4. 涉及药物剂量、用法、个体诊疗结论的内容一律不抽。
5. 只输出 JSON：{"entities": [{"cls": "...", "name": "...", "quote": "..."}], "relations": [{"type": "...", "from": "...", "to": "...", "quote": "..."}]}。

【本体类别白名单（cls 只能取以下英文类名）】
- ChronicCondition（慢性病主题）: name
- Population（适用人群）: name
- HealthIndicator（健康指标）: name
- ManagementAction（管理行为）: name
- OrgRequirement（机构保障要求，"应配备"类机构能力要求）: name
- Recommendation（患者侧管理建议）: name
- BehaviorFactor（行为因素）: name
判定要点：文件起草单位/人名不抽；对机构的要求是 OrgRequirement，对患者的是 Recommendation。

【关系类型白名单（type 只能取以下）】
- APPLIES_TO: 建议/行为 → 人群
- INVOLVES_INDICATOR: 管理行为 → 健康指标
- INCLUDES_ACTION: 慢性病主题 → 管理行为
- TARGETS_FACTOR: 建议/行为 → 行为因素
- SUPPORTED_BY: 建议/行为 → 证据（此模板不抽，省略）"""

def norm(s):
    return re.sub(r'[\s，。；：、（）""（）,.;:()\-—·]', '', s or '')

def parse_json_maybe(t):
    t = t.strip()
    if t.startswith('```'):
        t = t.split('```')[1]
        if t.startswith('json'):
            t = t[4:]
    try:
        return json.loads(t.strip())
    except Exception:
        return None

def ds_extract(chunk_text, tries=3):
    s = requests.Session()
    s.trust_env = False
    last = None
    for k in range(tries):
        try:
            r = s.post('https://api.deepseek.com/v1/chat/completions',
                       headers={'Authorization': f'Bearer {DS_KEY}', 'Content-Type': 'application/json'},
                       json={'model': 'deepseek-flash', 'max_tokens': 6000,
                             'messages': [{'role': 'system', 'content': SYSTEM_PROMPT},
                                          {'role': 'user', 'content': f'【原文片段】\n{chunk_text}'}]},
                       timeout=120)
            r.raise_for_status()
            return parse_json_maybe(r.json()['choices'][0]['message']['content']) or {'entities': [], 'relations': []}
        except Exception as e:
            last = e
            time.sleep(3 * (k + 1))
    print(f'  [deepseek] 3 次重试失败: {str(last)[:50]}')
    return {'entities': [], 'relations': []}

def pick_chunks(n=10):
    rows = [json.loads(l) for l in
            (PROJECT_ROOT / 'assets/parsed/SRC-001/chunks.jsonl').read_text(encoding='utf-8').splitlines()]
    rich = [c for c in rows if c['section_no'].startswith(('5', '8')) and len(c['text']) > 120]
    rich.sort(key=lambda c: -len(c['text']))
    return rich[:n]

def build_outs(chunks):
    """GLM=既有产物；DeepSeek=现抽"""
    glm_out = {c['chunk_id']: {'entities': [], 'relations': []} for c in chunks}
    for l in (PROJECT_ROOT / 'ontology/extraction/ontology_candidates.jsonl').read_text(encoding='utf-8').splitlines():
        r = json.loads(l)
        if r.get('model') == 'glm-4-plus' and r.get('source_id') == 'SRC-001' and r.get('chunk_id') in glm_out:
            entry = glm_out[r['chunk_id']]
            if r['kind'] == 'entity':
                entry['entities'].append({'cls': r.get('cls'), 'name': r.get('name')})
            else:
                entry['relations'].append({'type': r.get('rel_type'), 'from': r.get('from'), 'to': r.get('to')})
    ds_out = {}
    for i, c in enumerate(chunks, 1):
        ds_out[c['chunk_id']] = ds_extract(c['text'])
        e_n = len(ds_out[c['chunk_id']].get('entities', []))
        print(f'  [deepseek] {i}/{len(chunks)} 实体{e_n}', flush=True)
    return {'glm-4-plus': glm_out, 'deepseek-flash': ds_out}

from eval_utils import term_canonical

def ent_set(model_out):
    s = set()
    for _cid, d in model_out.items():
        for e in d.get('entities', []):
            key = (e.get('cls') or '', term_canonical(e.get('name')))
            if key[1]:
                s.add(key)
    return s

def rel_set(model_out):
    s = set()
    for _cid, d in model_out.items():
        for r in d.get('relations', []):
            key = (r.get('type') or '', term_canonical(r.get('from')), term_canonical(r.get('to')))
            if key[1] and key[2]:
                s.add(key)
    return s

def judgment(outs, n_chunks):
    report = {'chunks': n_chunks,
              'judged_at': datetime.datetime.now().isoformat(timespec='seconds'),
              'models': {}}
    for kind, fn in [('entities', ent_set), ('relations', rel_set)]:
        ds = fn(outs['deepseek-flash'])
        glm = fn(outs['glm-4-plus'])
        both = ds & glm
        only_ds, only_glm = ds - glm, glm - ds
        union = ds | glm
        report['models'][kind] = {
            'deepseek_n': len(ds), 'glm_n': len(glm),
            'both': len(both), 'only_deepseek': len(only_ds), 'only_glm': len(only_glm),
            'agreement': round(len(both) / len(union), 3) if union else 0,
            'both_items': sorted(map(str, both))[:40],
            'only_ds_items': sorted(map(str, only_ds))[:20],
            'only_glm_items': sorted(map(str, only_glm))[:20],
        }
    both_n = report['models']['entities']['both']
    union_n = (report['models']['entities']['deepseek_n'] + report['models']['entities']['glm_n']) - both_n
    report['conclusion'] = (
        f"双模型实体一致率 {report['models']['entities']['agreement']:.0%}"
        f"（一致 {both_n} / 并集 {union_n}）。一致候选视为免审高置信集；"
        f"分歧候选（{report['models']['entities']['only_deepseek']}+{report['models']['entities']['only_glm']}）"
        "相当于机器版标注分歧，转人工复核队列——零人工标注获得质量分层。")
    out = PROJECT_ROOT / 'evaluation/cross_model_validation.json'
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({k: report['models'][k]['agreement'] for k in report['models']}, ensure_ascii=False))
    print('已写', out)

def main():
    chunks = pick_chunks(10)
    n = len(chunks)
    print(f'评测 chunk: {n} 个（SRC-001 第5/8章富文本）')
    if CACHE.exists():
        outs = json.loads(CACHE.read_text(encoding='utf-8'))
        print('使用缓存抽取结果')
    else:
        outs = build_outs(chunks)
        CACHE.write_text(json.dumps(outs, ensure_ascii=False), encoding='utf-8')
        print('抽取完成并缓存')
    judgment(outs, n)

if __name__ == '__main__':
    main()
