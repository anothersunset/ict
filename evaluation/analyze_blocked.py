# -*- coding: utf-8 -*-
"""量化 blocked 的 QUOTE-NOT-IN-CHUNK 里：误拦（引文在语料其他位置存在）vs 真拦（全语料找不到）"""
import os
import json
import re
from pathlib import Path
from collections import Counter

PROJECT_ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[1])
PUNCT = '，。；：、（）""''（）,.;:()[]【】《》-—·"\' \t'

def norm(s):
    return re.sub('[' + re.escape(PUNCT) + '\\s]', '', s or '')

rows = [json.loads(l) for l in
        (PROJECT_ROOT / 'ontology/extraction/validated_candidates.jsonl').read_text(encoding='utf-8').splitlines()]
blocked = [r for r in rows if r['status'] == 'blocked']

corpus_parts = []
main = PROJECT_ROOT / 'assets/parsed/chunks.jsonl'
if main.exists():
    corpus_parts += [json.loads(l)['text'] for l in main.read_text(encoding='utf-8').splitlines()]
for sd in (PROJECT_ROOT / 'assets/parsed').iterdir():
    if sd.is_dir():
        for name in ('chunks.jsonl', 'vlm_chunks.jsonl', 'table_chunks.jsonl'):
            p = sd / name
            if p.exists():
                corpus_parts += [json.loads(l)['text'] for l in p.read_text(encoding='utf-8').splitlines()]
corpus_n = norm('\n'.join(corpus_parts))

found_else, not_found, short = 0, 0, 0
ex_else, ex_nf = [], []
by_flag = Counter()
for r in blocked:
    flags = r.get('validation_flags') or []
    if 'QUOTE-NOT-IN-CHUNK' not in flags and 'QUOTE-MISSING' not in flags:
        continue
    q = norm(r.get('quote'))
    if not q or len(q) < 6:
        short += 1
        continue
    if q in corpus_n:
        found_else += 1
        if len(ex_else) < 4:
            ex_else.append((r['candidate_id'], (r.get('quote') or '')[:44]))
    else:
        not_found += 1
        if len(ex_nf) < 6:
            ex_nf.append((r['candidate_id'], (r.get('quote') or '')[:44], r.get('validation_flags')))
        main_flag = 'QUOTE-MISSING' if 'QUOTE-MISSING' in flags else 'QUOTE-NOT-IN-CHUNK'
        by_flag[main_flag] += 1

print(f'blocked 中引文类拦截合计抽查：其他位置找到={found_else}，全语料找不到={not_found}，引文过短/空={short}')
print()
print('—— 误拦实例（引文真实存在，归属判定错或跨段）——')
for cid, q in ex_else:
    print(f'  {cid}: {q}')
print()
print('—— 真拦实例（全语料不存在该文本）——')
for cid, q, flags in ex_nf:
    print(f'  {cid}: {q} | {flags}')
