# -*- coding: utf-8 -*-
"""F1 同口径重测（2026-11-20）：字面匹配在【去重集】上的基线，修复 v2 语义口径的对比混淆。

背景：
  - 字面口径（v1, 2026-11-14）：46 条未去重候选，实体 F1=0.543；
  - 语义口径（v2 LLM-as-judge, 2026-11-14）：16 条去重候选，实体 F1=0.35；
  - 两者分母不同（46 vs 16），直接对比有混淆。
本脚本：在同一 16 条去重集上按 v1 的 match_rule（name 归一相等或 canonical_name 命中）
重算字面基线 → 与语义判定（7 对齐）做苹果对苹果对比，写回报告 v2_same_set 字段。
"""
import os
import json
import re
import datetime
from pathlib import Path

PROJECT_ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[1])

def norm(s):
    return re.sub(r'[\s（）()【】\[\]·\-—_]', '', (s or '')).lower()

def main():
    gold = json.loads((PROJECT_ROOT / 'evaluation/gold_manual_src001.json').read_text(encoding='utf-8'))
    auto = [json.loads(l) for l in
            (PROJECT_ROOT / 'ontology/extraction/validated_candidates.jsonl').read_text(encoding='utf-8').splitlines()]
    scope = [a for a in auto if a.get('source_id') == 'SRC-001'
             and str(a.get('section_no', '')).startswith(('5', '8')) and a.get('status') == 'pass']
    seen, uniq = set(), []
    for a in scope:
        key = (a['kind'], a.get('cls') or a.get('rel_type'),
               (a.get('canonical_name') or a.get('name') or '').strip(),
               (a.get('from') or '', a.get('to') or ''))
        if key in seen:
            continue
        seen.add(key)
        uniq.append(a)

    gold_ents = [g for g in gold.get('entities', gold.get('entities_src001', []))]
    if not gold_ents:
        # 兼容不同结构
        gold_ents = gold.get('entity', []) or gold.get('entities_list', [])
    ents = [a for a in uniq if a['kind'] == 'entity']
    rels = [a for a in uniq if a['kind'] == 'relation']

    def name_of(a):
        return (a.get('canonical_name') or a.get('name') or '').strip()

    def gname_of(g):
        return (g.get('canonical_name') or g.get('name') or '').strip() if isinstance(g, dict) else str(g)

    # 字面匹配（v1 规则）：归一相等，或 canonical_name 相互包含（v1 "命中"的宽松读法）
    lit_pairs = set()
    for a in ents:
        an = norm(name_of(a))
        if not an:
            continue
        for g in gold_ents:
            gn = norm(gname_of(g))
            if not gn:
                continue
            if an == gn or (an and gn and (an in gn or gn in an)):
                lit_pairs.add((id(a), gname_of(g)))
    p = len(lit_pairs) / max(len(ents), 1)
    r = len({gn for _, gn in lit_pairs}) / max(len(gold_ents), 1)
    f1 = 2 * p * r / max(p + r, 1e-9)

    rep_path = PROJECT_ROOT / 'evaluation/manual_vs_auto_report.json'
    rep = json.loads(rep_path.read_text(encoding='utf-8'))
    sem = rep.get('v2_semantic_alignment', {}).get('entity', {})
    rep['v2_same_set_literal'] = {
        'method': 'v1 字面规则（归一相等/互相包含）在【同一 16 条去重集】上的基线，与 v2_semantic_alignment 分母一致',
        'entity': {'precision': round(p, 3), 'recall': round(r, 3), 'f1': round(f1, 3),
                   'auto_dedup': len(ents), 'matched_literal': len(lit_pairs)},
        'comparison': {
            'literal_same_set_f1': round(f1, 3),
            'semantic_judge_f1': sem.get('f1'),
            'semantic_matched': sem.get('matched_candidates'),
            'note': '同分母下字面 vs 语义的口径差 = 命名粒度容忍度的真实差异',
        },
        'recomputed_at': datetime.datetime.now().isoformat(timespec='seconds'),
    }
    rep_path.write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(rep['v2_same_set_literal'], ensure_ascii=False, indent=1))

if __name__ == '__main__':
    import sys
    sys.stdout.reconfigure(encoding='utf-8')
    main()
