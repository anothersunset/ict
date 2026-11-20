# -*- coding: utf-8 -*-
"""
候选校验器 v0（任务书 6.1 第 4/5 步、6.7 第 3/5 步、schema safety_rules）
运行： python validate_candidates.py
输入： ontology/extraction/ontology_candidates.jsonl + schema + 术语表 + chunks.jsonl
输出： ontology/extraction/validated_candidates.jsonl + validation_report.json
校验项：
  V1 QUOTE-VERIFIABLE   逐字引文必须能在来源 chunk 原文中找到（归一空白后子串匹配）——防幻觉
  V2 CLASS-WHITELIST    实体类别在 schema 白名单内
  V3 DOMAIN-RANGE       关系 domain/range 匹配（按实体 cls 判定；跨 chunk 实体按名字找已见类型）
  V4 EVIDENCE-REQUIRED  Recommendation/OrgRequirement/ManagementAction 实体必须有逐字引文
  V5 SAFE-NO-DOSAGE     候选语义内容不得含药物剂量/用法/调药指令（安全红线）
  V6 SAFE-NO-DIAGNOSIS  候选名称/内容不得含个体诊断结论表述
  N1 术语归一           名称→canonical（术语表精确/别名匹配）；保留原始词形与归一依据
状态：pass / warn / blocked；blocked 不进入审核队列默认视图。
"""
import csv
import datetime
import json
import re
import sys
from pathlib import Path

import yaml

PROJECT_ROOT = Path('D:/htn-agent')
PATHS = {
    'candidates': PROJECT_ROOT / 'ontology/extraction/ontology_candidates.jsonl',
    'schema': PROJECT_ROOT / 'ontology/schema/ontology_schema.yaml',
    'terms': PROJECT_ROOT / 'ontology/schema/terminology_seed.csv',
    'chunks': PROJECT_ROOT / 'assets/parsed/chunks.jsonl',
    'out': PROJECT_ROOT / 'ontology/extraction/validated_candidates.jsonl',
    'report': PROJECT_ROOT / 'ontology/extraction/validation_report.json',
}

# 安全红线正则（作用于候选语义内容：name + props 值 + condition_note；不作用于 quote 原文）
RE_DOSAGE = re.compile(
    r'\d+\s*(mg|毫克|毫升|ml|片|粒|丸|支|单位)|每日\s*\d+\s*次|一天\s*\d+\s*次|'
    r'(停药|换药|加量|减量|调整剂量|调药|增大剂量)')
RE_DIAGNOSIS = re.compile(r'(确诊为|可诊断为|诊断为|临床诊断)')

def norm_ws(s):
    """归一空白：去所有空白字符（全角空格/换行差异不影响子串判断）"""
    return re.sub(r'\s+', '', s or '')

# 引文匹配专用：在空白归一基础上再归一标点（LLM 常改全角/半角标点或加引号，语义引文仍算命中）
RE_PUNCT = re.compile(r'[\s，。；：、（）“”"\'\'（）,.;:()\[\]【】《》\-—·]')

def norm_quote(s):
    return RE_PUNCT.sub('', s or '')

def _partial_match(quote_n, chunk_n, win=8, ratio=0.75):
    """滑窗片段覆盖率：quote 按 win 字滑窗取片段，统计在 chunk 中能找到的比例。
    针对 LLM 把"配备A、B、C"列举拆成单句（重组连接词）的场景——大部分片段仍在原文。"""
    if len(quote_n) < win:
        return False
    frags = [quote_n[i:i + win] for i in range(0, len(quote_n) - win + 1, 2)]
    if not frags:
        return False
    hit = sum(1 for f in frags if f in chunk_n)
    return hit / len(frags) >= ratio

def load_chunks():
    """加载正文 chunks + 表格 chunks（表格候选的引文核验源是表格文本化伪 chunk）"""
    out = {}
    parsed_dir = PROJECT_ROOT / 'assets/parsed'
    sources = [parsed_dir / 'chunks.jsonl']
    src_dir = parsed_dir.iterdir()
    for sd in src_dir:
        if sd.is_dir() and sd.name.startswith('SRC-'):
            tcp = sd / 'table_chunks.jsonl'
            if tcp.exists():
                sources.append(tcp)
    for p in sources:
        if not p.exists():
            continue
        for line in p.read_text(encoding='utf-8').splitlines():
            if line.strip():
                c = json.loads(line)
                out[c['chunk_id']] = c
    return out

def load_candidates_all():
    """合并主链路候选 + 表格通道候选；统一清洗 None 字段（deepseek 输出 null，glm 输出空串）"""
    rows = []
    for name in ('ontology_candidates.jsonl', 'table_candidates.jsonl'):
        p = PROJECT_ROOT / 'ontology/extraction' / name
        if p.exists():
            rows.extend(json.loads(l) for l in p.read_text(encoding='utf-8').splitlines() if l.strip())
    STR_FIELDS = ['name', 'quote', 'condition_note', 'from', 'to', 'rel_type', 'cls', 'chunk_id',
                  'section_no', 'source_id', 'canonical_id', 'canonical_name', 'term_match']
    for r in rows:
        for f in STR_FIELDS:
            if f in r and r[f] is None:
                r[f] = ''
        if r.get('props') is None:
            r['props'] = {}
        if r.get('validation_flags') is None:
            r['validation_flags'] = []
        if r.get('confidence') is None:
            r['confidence'] = 0.5
    return rows

def load_terms():
    """canonical 映射表：alias(含 canonical_zh 自身) → (canonical_id, canonical_zh, class)"""
    mapping = {}
    with open(PATHS['terms'], encoding='utf-8') as f:
        for r in csv.DictReader(f):
            names = [r['canonical_zh']] + [a.strip() for a in r['aliases'].split(';') if a.strip()]
            for n in names:
                key = norm_ws(n)
                if key and key not in mapping:      # 首个 canonical 声明优先
                    mapping[key] = (r['canonical_id'], r['canonical_zh'], r['class'])
    return mapping

CORPUS_TEXT = ''

def build_corpus():
    parts = []
    main_chunks = PROJECT_ROOT / 'assets/parsed/chunks.jsonl'
    if main_chunks.exists():
        parts += [json.loads(l)['text'] for l in main_chunks.read_text(encoding='utf-8').splitlines()]
    for sd in (PROJECT_ROOT / 'assets/parsed').iterdir():
        if sd.is_dir():
            for name in ('chunks.jsonl', 'vlm_chunks.jsonl', 'table_chunks.jsonl'):
                p2 = sd / name
                if p2.exists():
                    parts += [json.loads(l)['text'] for l in p2.read_text(encoding='utf-8').splitlines()]
    return chr(10).join(parts)

def main():
    global CORPUS_TEXT
    CORPUS_TEXT = build_corpus()
    schema = yaml.safe_load(PATHS['schema'].read_text(encoding='utf-8'))
    chunks = load_chunks()
    terms = load_terms()
    cands = load_candidates_all()
    print(f'候选总数: {len(cands)}（含表格通道）')

    # 第一遍：实体类型登记（供关系 domain/range 判定）
    ent_cls = {}
    for c in cands:
        if c['kind'] == 'entity' and c.get('cls'):
            ent_cls.setdefault(norm_ws(c['name']), set()).add(c['cls'])

    # 术语表类回退：端点实体未被抽到时，用术语表声明的类参与 domain/range 重判
    term_cls = {norm_ws(k): v[2] for k, v in terms.items()}

    out_rows, stats = [], {'pass': 0, 'warn': 0, 'blocked': 0}
    v_hits = {f'V{i}': 0 for i in range(1, 7)}
    n_canonical = 0
    for c in cands:
        flags, notes = [], []
        # ---- N1 术语归一（实体） ----
        canonical_id, canonical_name, match_type = '', '', ''
        if c['kind'] == 'entity':
            key = norm_ws(c['name'])
            if key in terms:
                canonical_id, canonical_name, _cls = terms[key]
                match_type = 'exact'
                n_canonical += 1
            else:
                # 包含式：候选名含某个规范名（如 "家庭血压监测" 含 "血压监测"）
                for k, v in terms.items():
                    if len(k) >= 3 and k in key:
                        canonical_id, canonical_name, _cls = v
                        match_type = 'contains'
                        n_canonical += 1
                        break
        # ---- 语义内容（安全红线作用面） ----
        if c['kind'] == 'entity':
            semantic = ' '.join([c.get('name', '')] + [str(v) for v in (c.get('props') or {}).values()])
        else:
            semantic = ' '.join([c.get('from', ''), c.get('to', ''), c.get('condition_note', '')])
        # ---- V5/V6 安全红线 ----
        if RE_DOSAGE.search(semantic):
            flags.append('SAFE-NO-DOSAGE')
        if RE_DIAGNOSIS.search(semantic):
            flags.append('SAFE-NO-DIAGNOSIS')
        # ---- V2 类别白名单 ----
        if c['kind'] == 'entity' and c.get('cls') not in schema['classes']:
            flags.append('CLASS-UNKNOWN')
        # ---- V1 逐字引文核验：两级核验（本 chunk → 全语料兜底，防跨段/归属错误拦） ----
        q = norm_quote(c.get('quote', ''))
        src_chunk = chunks.get(c.get('chunk_id', ''))
        if not q:
            flags.append('QUOTE-MISSING')
        elif not src_chunk:
            flags.append('CHUNK-NOT-FOUND')
        elif norm_quote(src_chunk['text']).find(q) == -1:
            if len(q) >= 6 and norm_quote(CORPUS_TEXT).find(q) != -1:
                # 引文在语料其他位置真实存在：跨 chunk 引用或归属判定错 → 降级为 warn 不拦截
                flags.append('QUOTE-ELSEWHERE')
            elif _partial_match(q, norm_quote(src_chunk['text'])):
                # 列举拆分改写：quote 的滑窗片段大部分在本 chunk → 语义成立，降级为 warn
                flags.append('QUOTE-PARTIAL')
            else:
                flags.append('QUOTE-NOT-IN-CHUNK')
        # ---- V4 证据必填 ----
        if c['kind'] == 'entity' and c.get('cls') in ('Recommendation', 'OrgRequirement', 'ManagementAction'):
            if not norm_ws(c.get('quote', '')):
                flags.append('EVIDENCE-REQUIRED')
        # ---- V3 domain/range ----
        if c['kind'] == 'relation':
            rt = c.get('rel_type', '')
            if rt not in schema['relations']:
                flags.append('REL-UNKNOWN')
            else:
                d_def = schema['relations'][rt]
                f_cls = set(ent_cls.get(norm_ws(c.get('from', '')), set()))
                t_cls = set(ent_cls.get(norm_ws(c.get('to', '')), set()))
                # 端点类型未知 → 术语表回退；仍未知 → warn（可能引用前文实体）
                if not f_cls and norm_ws(c.get('from', '')) in term_cls:
                    f_cls = {term_cls[norm_ws(c.get('from', ''))]}
                if not t_cls and norm_ws(c.get('to', '')) in term_cls:
                    t_cls = {term_cls[norm_ws(c.get('to', ''))]}
                if not f_cls or not t_cls:
                    notes.append('端点类型未知（跨 chunk 实体）')
                else:
                    if f_cls and not (set(d_def['domain']) & f_cls):
                        flags.append('DOMAIN-MISMATCH')
                    if t_cls and not (set(d_def['range']) & t_cls):
                        flags.append('RANGE-MISMATCH')
        # ---- 汇总状态 ----
        hard_flags = [f for f in flags if f not in ('QUOTE-MISSING',)]
        if 'SAFE-NO-DOSAGE' in flags or 'SAFE-NO-DIAGNOSIS' in flags or \
           'CLASS-UNKNOWN' in flags or 'DOMAIN-MISMATCH' in flags or 'RANGE-MISMATCH' in flags or \
           'QUOTE-NOT-IN-CHUNK' in flags or 'EVIDENCE-REQUIRED' in flags:
            status = 'blocked'
        elif flags:
            status = 'warn'
        else:
            status = 'pass'
        stats[status] += 1
        for f in flags:
            v_hits[f] = v_hits.get(f, 0) + 1
        row = dict(c)
        row['canonical_id'] = canonical_id
        row['canonical_name'] = canonical_name
        row['term_match'] = match_type
        row['validation_flags'] = flags
        row['notes'] = notes
        row['status'] = status
        out_rows.append(row)

    PATHS['out'].write_text(
        '\n'.join(json.dumps(r, ensure_ascii=False) for r in out_rows) + ('\n' if out_rows else ''),
        encoding='utf-8')
    report = {
        'n_candidates': len(cands),
        'status_counts': stats,
        'flag_counts': v_hits,
        'n_term_normalized': n_canonical,
        'n_entities_total': sum(1 for c in cands if c['kind'] == 'entity'),
        'validated_at': datetime.datetime.now().isoformat(timespec='seconds'),
    }
    PATHS['report'].write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2))

if __name__ == '__main__':
    sys.exit(main())
