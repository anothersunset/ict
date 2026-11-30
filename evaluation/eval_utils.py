# -*- coding: utf-8 -*-
"""
统一评估原语（所有实验的评估器共用，修一次全局生效）
问题背景（v1 教训）：
  - 精确子串匹配漏计同义表述（"2-3次" vs "2～3 遍"、"180-110" vs "180 mmHg 和/或 110"）
  - 长文档关键词计数无长度归一（学术长 chunk 压过短准条款）
  - 实体对齐未用术语表 canonical（"血压监测" vs "血压测量" 判为不同）
"""
import os
import csv
import math
import re
from pathlib import Path

PROJECT_ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[1])

# 全角→半角 + 常见标点/空白归一
_TRANS = str.maketrans({'～': '~', '（': '(', '）': ')', '，': ',', '。': '.', '；': ';',
                        '：': ':', '、': ',', '“': '"', '”': '"', '‘': "'", '’': "'",
                        '＋': '+', '－': '-', '×': 'x', '≥': '>=', '≤': '<=', '／': '/'})

def norm_text(s):
    """文本归一：全角转半角、去空白与标点（保留数字/字母/汉字核心）"""
    s = (s or '').translate(_TRANS)
    return re.sub(r'[\s,.;:()\[\]{}"\'《》【】·—\-]', '', s)

def point_hit(ans_norm, gold_point):
    """要点命中判定：
    - '/' 分隔 = 同义变体，任一命中即可
    - '-' 且含数字 = 数值对，需全部命中（如 180-110 → 180 和 110 都要出现）
    - 普通词 = 归一后包含"""
    gp = norm_text(gold_point)
    if not gp:
        return False
    if '-' in gp and any(ch.isdigit() for ch in gp):
        parts = [p for p in gp.split('-') if p]
        return all(p in ans_norm for p in parts)
    if '/' in gp:
        return any(norm_text(v) in ans_norm for v in gp.split('/') if norm_text(v))
    return gp in ans_norm

def points_coverage(answer, gold_points):
    """要点覆盖率：返回 (coverage, hits_detail)"""
    ans_norm = norm_text(answer)
    hits = [gp for gp in gold_points if point_hit(ans_norm, gp)]
    return round(len(hits) / max(len(gold_points), 1), 2), hits

def length_normalized_score(chunk_text, keywords):
    """长度归一的关键词命中密度（RAG 模拟检索排序用）"""
    raw = sum(chunk_text.count(k) for k in keywords)
    if raw == 0:
        return 0.0
    return raw / max(math.sqrt(len(chunk_text)), 1)

def load_term_normalize():
    """术语表 alias→canonical_zh 归一映射（实体名对齐用）"""
    mapping = {}
    seed = PROJECT_ROOT / 'ontology/schema/terminology_seed.csv'
    if not seed.exists():
        return mapping
    for r in csv.DictReader(seed.open(encoding='utf-8')):
        names = [r.get('canonical_zh', '')] + \
                [a.strip() for a in (r.get('aliases') or '').split(';') if a.strip()]
        for n in names:
            key = norm_text(n)
            if key and key not in mapping:
                mapping[key] = norm_text(r.get('canonical_zh', ''))
    return mapping

_TERM_MAP = None

def term_canonical(name):
    """实体名 → 术语表规范名（无命中返回归一原名）"""
    global _TERM_MAP
    if _TERM_MAP is None:
        _TERM_MAP = load_term_normalize()
    key = norm_text(name)
    return _TERM_MAP.get(key, key)
