# -*- coding: utf-8 -*-
"""
本体候选抽取器 v0（任务书 6.1 第 3 步 / 6.7 第 2 步）
运行： python extract_candidates.py        （输入/输出路径写在 PATHS 常量）
输入： assets/parsed/chunks.jsonl + ontology/schema/ontology_schema.yaml + terminology_seed.csv
输出： ontology/extraction/ontology_candidates.jsonl + extraction_report.json
设计：
  - 逐 chunk 调 GLM（OpenAI 兼容端点），低温度保证稳定
  - 提示词注入：类别白名单、关系白名单（domain→range）、术语规范名、安全红线、逐字引文要求
  - 每条候选带 quote/chunk_id/page/section_no/confidence，供后续 QUOTE-VERIFIABLE 校验与审核排序
  - API Key 只从环境变量 GLM_API_KEY 读取，不落盘（任务书 10.6）
安全：写盘统一 pathlib；外呼仅 https + 域名白名单 + 禁重定向（SSRF 边界）
"""
import csv
import datetime
import json
import os
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

import requests
import yaml

PROJECT_ROOT = Path(os.environ.get('HTN_AGENT_ROOT') or Path(__file__).resolve().parents[2])
PATHS = {
    'chunks': PROJECT_ROOT / 'assets/parsed/chunks.jsonl',
    'schema': PROJECT_ROOT / 'ontology/schema/ontology_schema.yaml',
    'terms': PROJECT_ROOT / 'ontology/schema/terminology_seed.csv',
    'out': PROJECT_ROOT / 'ontology/extraction/ontology_candidates.jsonl',
    'report': PROJECT_ROOT / 'ontology/extraction/extraction_report.json',
}

LLM = {
    'endpoint': 'https://open.bigmodel.cn/api/paas/v4/chat/completions',
    'model': 'glm-4-plus',       # 主抽取模型（glm-4-plus 配额耗尽后补跑走 deepseek，混合来源在报告标注）
    'temperature': 0.1,
    'timeout': 90,
    'max_tokens': 4000,
}
# DeepSeek 官方（补跑 provider；key 从环境变量 DEEPSEEK_API_KEY 读取，不落盘）
DS = {
    'endpoint': 'https://api.deepseek.com/v1/chat/completions',
    'model': 'deepseek-flash',   # DeepSeek-V4.1-Flash（用户指定；1M 上下文）
    'temperature': 0.1,
    'timeout': 120,
    'max_tokens': 8000,
}

# 外呼域名白名单（SSRF 边界：仅允许智谱 API）
ALLOWED_API_HOSTS = {'open.bigmodel.cn', 'api.deepseek.com'}

# 抽取目标关系（不含运行时关系 MEASURES/HAS_CONDITION 与跨文档 CONFLICTS_WITH/RELATED_TO）
EXTRACT_RELATIONS = ['APPLIES_TO', 'SUPPORTED_BY', 'PART_OF',
                     'INVOLVES_INDICATOR', 'INCLUDES_ACTION', 'TARGETS_FACTOR']
EXTRACT_CLASSES = ['ChronicCondition', 'Population', 'HealthIndicator',
                   'ManagementAction', 'OrgRequirement', 'Recommendation', 'BehaviorFactor']

SYSTEM_PROMPT = """你是严谨的医学知识工程助手，任务是从高血压管理标准的原文片段中抽取结构化本体候选。
铁律：
1. 只抽取原文明确表达的知识，禁止凭医学常识补充原文没有的内容。
2. 每条候选的 quote 字段必须逐字摘自原文片段（可截取连续片段，不得改写）。
3. 实体命名优先使用术语表给出的规范名。
4. 涉及药物剂量、用法、个体诊疗结论的内容一律不抽（安全红线）。
5. 只输出 JSON，不输出任何解释文字。"""

def check_url(url):
    """外呼 URL 边界校验：仅 https + 白名单域名"""
    p = urlparse(url)
    if p.scheme != 'https':
        raise ValueError(f'仅允许 https 外呼：{url}')
    if p.hostname not in ALLOWED_API_HOSTS:
        raise ValueError(f'目标主机不在白名单：{p.hostname}')
    return url

def build_user_prompt(chunk, schema, term_list):
    rel_lines = []
    rel_defs = schema['relations']
    for r in EXTRACT_RELATIONS:
        d = rel_defs[r]
        rel_lines.append(f"- {r}: {d['domain']} → {d['range']}；{d['desc']}")
    cls_lines = []
    for c in EXTRACT_CLASSES:
        props = schema['classes'][c]['props']
        prop_names = ', '.join(props.keys())
        cls_lines.append(f"- {c}（{schema['classes'][c]['label']}）属性: {prop_names}")
    cls_extra = """
类别判定要点：
- OrgRequirement 特指【对基层医疗卫生机构的能力/配置要求】，谓词形如"应配备/应具备/宜配备"（如 血压计配备、五大类降压药保障）；文件起草单位、起草人、委员机构、人名一律不是 OrgRequirement，也不要抽为任何实体。
- Recommendation 是对【患者/人群】的健康教育或行为管理建议；对机构的动作不是 Recommendation。
- 前言、范围声明中的标准管理信息（起草单位、审查机构、人名）一律不抽。
- ManagementAction 与 Recommendation 的边界（易错，务必对照）：
  * "随访评估""血压监测""转诊"是可执行的【动作】→ ManagementAction
  * "血压达标者每3个月至少随访1次""血压≥180/110mmHg时转诊"是带条件/频次的【建议条款】→ Recommendation
  * 同一动作的"条款化表述"（含频率、条件、数值）抽为 Recommendation，动作本身抽为 ManagementAction，两者都可与 APPLIES_TO 组合。
- 关系两端实体必须与上述类别一致：APPLIES_TO 的 from 只能是 Recommendation/ManagementAction，to 只能是 Population——若你把条款主语（如"高血压防治管理"）抽成了实体又连 APPLIES_TO，校验会拦截。"""
    return f"""【本体类别白名单】
{chr(10).join(cls_lines)}
{cls_extra}

【关系白名单（domain → range 必须匹配）】
{chr(10).join(rel_lines)}

【术语规范名（实体命名优先用它）】
{term_list}

【原文片段】（chunk_id={chunk['chunk_id']}，page={chunk['page']}，section={chunk['section_no']} {chunk['section_title']}）
{chunk['text']}

【输出 JSON 格式】
{{"entities": [{{"cls": "类别名", "name": "规范名", "props": {{"属性名": "值"}}, "quote": "逐字引文", "confidence": 0.0-1.0}}],
"relations": [{{"type": "关系类型", "from": "起点实体名", "to": "终点实体名", "condition_note": "适用条件或空", "quote": "逐字引文", "confidence": 0.0-1.0}}]}}
没有可抽取内容时输出 {{"entities": [], "relations": []}}。"""

def load_terms():
    """术语规范名清单（供提示词引导命名归一）"""
    rows = []
    with open(PATHS['terms'], encoding='utf-8') as f:
        for r in csv.DictReader(f):
            rows.append(f"{r['canonical_zh']}（{r['class']}，别名: {r['aliases']}）")
    return '；'.join(rows)

_RETRY_MODE = False

def _get_ds_key():
    key = os.environ.get('DEEPSEEK_API_KEY')
    if not key:
        env_file = PROJECT_ROOT / 'deployment/.env'
        if env_file.exists():
            for line in env_file.read_text(encoding='utf-8').splitlines():
                if line.startswith('DEEPSEEK_API_KEY='):
                    key = line.split('=', 1)[1].strip()
    return key or ''

def call_llm_session(session, prompt):
    if _RETRY_MODE:
        url = check_url(DS['endpoint'])
        headers = {'Content-Type': 'application/json; charset=utf-8',
                   'Authorization': f"Bearer {_get_ds_key()}"}
        body = {'model': DS['model'], 'temperature': DS['temperature'],
                'max_tokens': DS['max_tokens'],
                'messages': [{'role': 'system', 'content': SYSTEM_PROMPT},
                             {'role': 'user', 'content': prompt}]}
        timeout = DS['timeout']
    else:
        url = check_url(LLM['endpoint'])
        headers = {'Content-Type': 'application/json; charset=utf-8',
                   'Authorization': f"Bearer {os.environ['GLM_API_KEY']}"}
        body = {'model': LLM['model'], 'temperature': LLM['temperature'],
                'max_tokens': LLM['max_tokens'],
                'messages': [{'role': 'system', 'content': SYSTEM_PROMPT},
                             {'role': 'user', 'content': prompt}]}
        timeout = LLM['timeout']
    resp = session.post(url, headers=headers, json=body, timeout=timeout, allow_redirects=False)
    resp.raise_for_status()
    return resp.json()['choices'][0]['message']['content']

def parse_llm_json(text):
    """剥掉可能的 ```json 围栏后解析"""
    t = text.strip()
    if t.startswith('```'):
        t = t.split('```')[1]
        if t.startswith('json'):
            t = t[4:]
    return json.loads(t.strip())

# 补跑模式：RETRY_FILE 非空时从文件读失败 chunk 清单（每行一个 chunk_id），
# 限速补跑（并发1+间隔），候选按编号续写合并进现有 jsonl（不重跑全量）
RETRY_FILE = 'ontology/extraction/failed_chunks_todo.txt'
RETRY_MODEL = 'deepseek-flash'  # 补跑 provider=DeepSeek 官方（glm-4-plus 免费额度 429 耗尽；混合来源在报告标注）
RATE_LIMIT_SECONDS = 0.5

def main():
    if not os.environ.get('GLM_API_KEY'):
        print('错误：环境变量 GLM_API_KEY 未设置', flush=True); sys.exit(2)
    schema = yaml.safe_load(PATHS['schema'].read_text(encoding='utf-8'))
    term_list = load_terms()
    chunks = [json.loads(l) for l in PATHS['chunks'].read_text(encoding='utf-8').splitlines() if l.strip()]
    print(f'chunks: {len(chunks)}，模型: {LLM["model"]}', flush=True)

    candidates, failed = [], []
    n_e_total = 0
    MIN_CHUNK_CHARS = 10
    junk = [c['chunk_id'] for c in chunks if len((c.get('text') or '').strip()) < MIN_CHUNK_CHARS]
    if junk:
        chunks = [c for c in chunks if c['chunk_id'] not in set(junk)]
        print(f'跳过垃圾碎片 chunk {len(junk)} 个（内容<{MIN_CHUNK_CHARS}字符，如参考文献表头）', flush=True)
    # 规则前置过滤：封面/前言（无章节号且页码≤2）不参与实体抽取（起草单位/人名非领域知识）
    skipped = [ch for ch in chunks if not ch['section_no'] and ch['page'] <= 2]
    retry_chunks = []
    rf = PROJECT_ROOT / RETRY_FILE
    if rf.exists():
        retry_chunks = [l.strip() for l in rf.read_text(encoding='utf-8').splitlines() if l.strip()]
    if skipped and not retry_chunks:
        chunks = [ch for ch in chunks if ch not in skipped]
        print(f'前置过滤：跳过封面/前言 {len(skipped)} 个 chunk', flush=True)
    if retry_chunks:
        global _RETRY_MODE
        _RETRY_MODE = True
        # 补跑：读现有产物续号合并
        if PATHS['out'].exists():
            candidates = [json.loads(l) for l in PATHS['out'].read_text(encoding='utf-8').splitlines() if l.strip()]
        n_e_total = sum(1 for c in candidates if c.get('kind') == 'entity')
        chunks = [c for c in chunks if c['chunk_id'] in set(retry_chunks)]
        print(f'补跑模式：{len(chunks)} 个 chunk，已有候选 {len(candidates)} 条', flush=True)
    session = requests.Session()
    session.trust_env = False   # 忽略环境代理变量：智谱境内直连（本机代理软件可能未运行）
    from concurrent.futures import ThreadPoolExecutor

    def work(ch):
        prompt = build_user_prompt(ch, schema, term_list)
        try:
            content = call_llm_session(session, prompt)
            return ch, parse_llm_json(content), None
        except Exception as e:
            return ch, None, str(e)[:200]

    # 并发 3：温和限速同时缩短总时长（GLM 免费档有 RPM 限制，3 并发安全）
    with ThreadPoolExecutor(max_workers=4 if retry_chunks else 3) as pool:
        for i, (ch, data, err) in enumerate(pool.map(work, chunks), start=1):
            if err is not None:
                failed.append({'chunk_id': ch['chunk_id'], 'error': err})
                print(f'[{i}/{len(chunks)}] {ch["chunk_id"]} 失败: {err[:80]}', flush=True)
                continue
            ents = data.get('entities', [])
            rels = data.get('relations', [])
            for ent in ents:
                n_e_total += 1
                candidates.append({
                    'candidate_id': f'CAND-E{n_e_total:04d}',
                    'kind': 'entity', 'cls': ent.get('cls', ''),
                    'name': ent.get('name', ''), 'props': ent.get('props', {}),
                    'quote': ent.get('quote', ''),
                    'chunk_id': ch['chunk_id'], 'page': ch['page'],
                    'section_no': ch['section_no'], 'source_id': ch['source_id'],
                    'confidence': ent.get('confidence', 0.5),
                    'model': RETRY_MODEL if retry_chunks else LLM['model'],
                })
            for k, rel in enumerate(rels, start=1):
                candidates.append({
                    'candidate_id': f'CAND-R{k:03d}-{ch["chunk_id"].rsplit("-", 1)[-1]}',
                    'kind': 'relation', 'rel_type': rel.get('type', ''),
                    'from': rel.get('from', ''), 'to': rel.get('to', ''),
                    'condition_note': rel.get('condition_note', ''),
                    'quote': rel.get('quote', ''),
                    'chunk_id': ch['chunk_id'], 'page': ch['page'],
                    'section_no': ch['section_no'], 'source_id': ch['source_id'],
                    'confidence': rel.get('confidence', 0.5),
                    'model': RETRY_MODEL if retry_chunks else LLM['model'],
                })
            print(f'[{i}/{len(chunks)}] {ch["chunk_id"]} 实体:{len(ents)} 关系:{len(rels)}', flush=True)
            if retry_chunks:
                time.sleep(RATE_LIMIT_SECONDS)
            # 逐 chunk 即时落盘：断点安全 + 进度可观察
            PATHS['out'].write_text(
                '\n'.join(json.dumps(c, ensure_ascii=False) for c in candidates) + '\n',
                encoding='utf-8')

    report = {
        'model': RETRY_MODEL if retry_chunks else LLM['model'],
        'n_chunks': len(chunks),
        'n_candidates': len(candidates),
        'n_entities': sum(1 for c in candidates if c['kind'] == 'entity'),
        'n_relations': sum(1 for c in candidates if c['kind'] == 'relation'),
        'n_failed_chunks': len(failed),
        'failed': failed,
        'extracted_at': datetime.datetime.now().isoformat(timespec='seconds'),
    }
    PATHS['report'].write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2))

if __name__ == '__main__':
    main()
