# -*- coding: utf-8 -*-
"""
P0-2：人工 vs 半自动对照的语义对齐重算（LLM-as-judge）
方法：deepseek-flash 判定 gold 实体/关系与半自动候选的语义对齐（同一概念/同一关系）。
输出：evaluation/manual_vs_auto_report.json 更新（v2 增加语义口径），字面口径保留对比。
诚实声明：judge 模型与抽取模型不同（deepseek-flash），判定 prompt 要求独立判断；单人 gold 偏差仍在。
"""
import json
import time
import datetime
from pathlib import Path

import requests

PROJECT_ROOT = Path('D:/htn-agent')
DS_KEY = None
for line in (PROJECT_ROOT / 'deployment/.env').read_text(encoding='utf-8').splitlines():
    if line.startswith('DEEPSEEK_API_KEY='):
        DS_KEY = line.split('=', 1)[1].strip()

def llm_json(system, user, tries=3):
    s = requests.Session()
    s.trust_env = False
    for k in range(tries):
        r = s.post('https://api.deepseek.com/v1/chat/completions',
                   headers={'Authorization': f'Bearer {DS_KEY}', 'Content-Type': 'application/json'},
                   json={'model': 'deepseek-flash', 'max_tokens': 8000,
                         'messages': [{'role': 'system', 'content': system},
                                      {'role': 'user', 'content': user}]},
                   timeout=180)
        r.raise_for_status()
        t = r.json()['choices'][0]['message']['content'].strip()
        if t.startswith('```'):
            t = t.split('```')[1]
            if t.startswith('json'):
                t = t[4:]
        try:
            return json.loads(t.strip())
        except Exception:
            if k == tries - 1:
                raise
            time.sleep(3)

def load():
    gold = json.loads((PROJECT_ROOT / 'evaluation/gold_manual_src001.json').read_text(encoding='utf-8'))
    auto = [json.loads(l) for l in
            (PROJECT_ROOT / 'ontology/extraction/validated_candidates.jsonl').read_text(encoding='utf-8').splitlines()]
    scope = [a for a in auto if a.get('source_id') == 'SRC-001'
             and str(a.get('section_no', '')).startswith(('5', '8')) and a.get('status') == 'pass']
    # 去重口径：与入库一致（入库按 name+cls 合并）。评测必须在去重集合上做，
    # 否则同一概念在多 chunk 的重复候选会稀释 Precision（v1 教训：48 个含大量重复）
    seen = set()
    uniq = []
    for a in scope:
        key = (a['kind'], a.get('cls') or a.get('rel_type'),
               (a.get('canonical_name') or a.get('name') or '').strip(),
               (a.get('from') or '', a.get('to') or ''))
        if key in seen:
            continue
        seen.add(key)
        uniq.append(a)
    return gold, uniq

def judge_entities(gold_ents, auto_ents):
    """一次调用：让 judge 输出 gold→auto 对齐映射（多对一允许）"""
    g_list = [{'gid': i, 'name': g['name'], 'cls': g['cls']} for i, g in enumerate(gold_ents)]
    a_list = [{'aid': a['candidate_id'], 'name': a.get('name'), 'cls': a.get('cls'),
               'canon': a.get('canonical_name') or ''} for a in auto_ents]
    sys_p = ('你是本体对齐评审。判断半自动抽取的实体与人工 gold 实体是否指同一概念'
             '（命名粒度可以不同，如"诊室血压测量规范"≈"血压测量两次取平均"；类别需兼容：'
             '指标≈指标、行为/建议可互跨判同一管理事项）。只输出 JSON：'
             '{"align": [{"gid": int, "aid": "候选ID"}], "notes": str}。'
             '一个 gid 可对多个 aid（同概念多表述）；不确定就不对。')
    user = (f"【gold 实体】{json.dumps(g_list, ensure_ascii=False)}\n"
            f"【半自动实体】{json.dumps(a_list, ensure_ascii=False)}")
    return llm_json(sys_p, user)

def judge_relations(gold_rels, auto_rels, gold_ents, ent_align_pairs):
    """关系对齐：judge 判断语义等价（端点经实体对齐映射后同向）"""
    g_list = [{'gid': i, 'rel': g['rel'], 'from': g['from'], 'to': g['to']} for i, g in enumerate(gold_rels)]
    a_list = [{'aid': a['candidate_id'], 'rel': a.get('rel_type'), 'from': a.get('from'),
               'to': a.get('to')} for a in auto_rels]
    sys_p = ('你是本体对齐评审。判断关系候选与 gold 关系是否表达同一语义关系'
             '（端点命名粒度可不同但须指同一事物；关系类型语义需一致，如 INVOLVES_INDICATOR='
             '"某行为涉及某指标"）。只输出 JSON：{"align": [{"gid": int, "aid": "候选ID"}]}')
    user = (f"【gold 关系】{json.dumps(g_list, ensure_ascii=False)}\n"
            f"【关系候选】{json.dumps(a_list, ensure_ascii=False)}\n"
            f"【实体对齐参考（可辅助判断端点同指）】{json.dumps(ent_align_pairs, ensure_ascii=False)}")
    return llm_json(sys_p, user)

def main():
    gold, scope = load()
    gold_ents, gold_rels = gold['entities'], gold['relations']
    auto_ents = [a for a in scope if a['kind'] == 'entity']
    auto_rels = [a for a in scope if a['kind'] == 'relation']

    # ---- 实体语义对齐 ----
    ej = judge_entities(gold_ents, auto_ents)
    align_pairs = ej.get('align', [])
    matched_aids = {p['aid'] for p in align_pairs}
    matched_gids = {p['gid'] for p in align_pairs}
    p_e = len(matched_aids) / max(len(auto_ents), 1)
    r_e = len(matched_gids) / max(len(gold_ents), 1)
    f1_e = 2 * p_e * r_e / max(p_e + r_e, 1e-9)

    # ---- 关系语义对齐 ----
    rj = judge_relations(gold_rels, auto_rels, gold_ents, align_pairs)
    r_align = rj.get('align', [])
    matched_raids = {p['aid'] for p in r_align}
    matched_rgids = {p['gid'] for p in r_align}
    p_r = len(matched_raids) / max(len(auto_rels), 1)
    r_r = len(matched_rgids) / max(len(gold_rels), 1)
    f1_r = 2 * p_r * r_r / max(p_r + r_r, 1e-9)

    # 读取旧报告合并 v2 口径
    old = json.loads((PROJECT_ROOT / 'evaluation/manual_vs_auto_report.json').read_text(encoding='utf-8'))
    old['v2_semantic_alignment'] = {
        'method': 'LLM-as-judge（deepseek-flash 独立判定 gold↔候选语义对齐；judge≠抽取模型）',
        'entity': {'precision': round(p_e, 3), 'recall': round(r_e, 3), 'f1': round(f1_e, 3),
                   'auto_pass': len(auto_ents), 'matched_candidates': len(matched_aids),
                   'gold_covered': f'{len(matched_gids)}/{len(gold_ents)}'},
        'relation': {'precision': round(p_r, 3), 'recall': round(r_r, 3), 'f1': round(f1_r, 3),
                     'auto_pass': len(auto_rels), 'matched_candidates': len(matched_raids),
                     'gold_covered': f'{len(matched_rgids)}/{len(gold_rels)}'},
        'vs_literal': {
            'entity_f1_literal': old.get('quality_alignment', {}).get('entity', {}).get('f1'),
            'entity_f1_semantic': round(f1_e, 3),
            'note': '字面口径低估真实对齐（命名粒度差异）；语义口径为方法学改进非粉饰'},
        'judge_notes': ej.get('notes', ''),
        'judged_at': datetime.datetime.now().isoformat(timespec='seconds'),
    }
    (PROJECT_ROOT / 'evaluation/manual_vs_auto_report.json').write_text(
        json.dumps(old, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(old['v2_semantic_alignment'], ensure_ascii=False, indent=1))

if __name__ == '__main__':
    main()
