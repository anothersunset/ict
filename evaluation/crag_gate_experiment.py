# -*- coding: utf-8 -*-
"""
CRAG 式查询侧证据闸门（E4 查询侧第二道门，2026-11-20 实施）。

机制（论文 arxiv 2401.15884 的阈值起步版，零训练）：
  1. 便宜评价器：LLM 单次批量给检索 chunk 打相关分（生产可换 0.4B 小模型）；
  2. 三档分箱：correct（置信，直接答）/ ambiguous（模糊，双管齐下）/ incorrect（不可信，触发贵通道）；
  3. 贵通道 = E3 多模态链：search_scanned_image 定位 → parse_scanned_page 现读（fail towards expensive）；
  4. correct 同时做知识精炼（只保留相关 chunk）——CRAG 的 refine 步骤。

验证：3 道已知金标问题（文本富余 / 跨模态 / 图片化表格），检验：
  ①闸门分箱是否合理 ②触发是否按需 ③答案要点覆盖 ④成本（LLM/VLM 调用数）。
所有决策写 crag_gate_log.jsonl —— 这份日志就是后续 Adaptive-RAG 式 router 的训练标签来源。

运行： python evaluation/crag_gate_experiment.py
产出： evaluation/crag_gate_results.json + crag_gate_log.jsonl
"""
import os
import json
import re
import sys
import time
import datetime
from pathlib import Path

import requests

PROJECT_ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[1])
DS_KEY = None
for line in (PROJECT_ROOT / 'deployment/.env').read_text(encoding='utf-8').splitlines():
    if line.startswith('DEEPSEEK_API_KEY='):
        DS_KEY = line.split('=', 1)[1].strip()

# ---- 可调参数（集中一处，供后续消融）----
TH_CORRECT = 0.60   # 总体判定 correct 的均分下限
TH_TRIGGER = 0.35   # 低于此 → incorrect（触发贵通道）；之间 → ambiguous
KEEP_CHUNK = 0.50   # 精炼：保留相关分 ≥ 此值的 chunk
TOP_CHUNKS = 8
MAX_RETRIEVE = 10

# ---- LLM（与消融实验同模型，保证可比）----
def llm(system, user, temperature=0.1, max_tokens=4000):
    s = requests.Session()
    s.trust_env = False
    r = s.post('https://api.deepseek.com/v1/chat/completions',
               headers={'Authorization': f'Bearer {DS_KEY}', 'Content-Type': 'application/json'},
               json={'model': 'deepseek-flash', 'max_tokens': max_tokens, 'temperature': temperature,
                     'messages': [{'role': 'system', 'content': system}, {'role': 'user', 'content': user}]},
               timeout=240)
    r.raise_for_status()
    return r.json()['choices'][0]['message']['content']

# ---- 检索层（离线验证用 rag_recall 模拟平台 knowledge_base_search，与消融框架同口径）----
def rag_recall(keywords, n=MAX_RETRIEVE):
    rows = [json.loads(l) for l in
            (PROJECT_ROOT / 'assets/parsed/chunks_all_551.jsonl').read_text(encoding='utf-8').splitlines()]
    scored = []
    for c in rows:
        s = sum(c['text'].count(k) for k in keywords)
        if s > 0 and len(c['text']) > 100:
            scored.append((s / max(len(c['text']) ** 0.5, 1), c))
    scored.sort(key=lambda x: -x[0])
    return [{'chunk_id': c['chunk_id'], 'source_id': c['source_id'], 'page': c['page'],
             'text': c['text'][:400]} for _, c in scored[:n]]

# ---- MCP（SSE + 显式 UTF-8 解码；search_scanned_image / parse_scanned_page）----
_MCP_SESSION = None

def _parse_sse_json(raw: str):
    for event in raw.split('\n\n'):
        data_lines = [l[5:].strip() for l in event.splitlines() if l.startswith('data:')]
        if not data_lines:
            continue
        try:
            return json.loads('\n'.join(data_lines))
        except Exception:
            continue
    raise RuntimeError('SSE 中未找到合法 JSON：' + raw[:200])

def mcp_call(name, arguments, timeout=60):
    global _MCP_SESSION
    s = requests.Session()
    s.trust_env = False
    if _MCP_SESSION is None:
        r = s.post('http://127.0.0.1:8300/mcp',
                   headers={'Content-Type': 'application/json',
                            'Accept': 'application/json, text/event-stream'},
                   json={'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
                         'params': {'protocolVersion': '2025-03-26', 'capabilities': {},
                                    'clientInfo': {'name': 'crag-gate', 'version': '1.0'}}}, timeout=15)
        _MCP_SESSION = r.headers.get('mcp-session-id')
        s.post('http://127.0.0.1:8300/mcp',
               headers={'Content-Type': 'application/json',
                        'Accept': 'application/json, text/event-stream',
                        'Mcp-Session-Id': _MCP_SESSION},
               json={'jsonrpc': '2.0', 'method': 'notifications/initialized'}, timeout=10)
    r = s.post('http://127.0.0.1:8300/mcp',
               headers={'Content-Type': 'application/json',
                        'Accept': 'application/json, text/event-stream',
                        'Mcp-Session-Id': _MCP_SESSION},
               json={'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call',
                     'params': {'name': name, 'arguments': arguments}}, timeout=timeout)
    raw = r.content.decode('utf-8')   # requests 对无 charset 的 event-stream 误判编码，必须显式解码
    if raw.lstrip().startswith('{'):
        d = json.loads(raw)
    else:
        d = _parse_sse_json(raw)
    text = ''.join(c.get('text', '') for c in d.get('result', {}).get('content', [])
                   if c.get('type') == 'text')
    return text

# ---- ① 便宜评价器（单次批量打分，生产可换 0.4B 小模型）----
EVAL_SYS = ('你是检索证据质量评价器。给定用户问题与若干检索片段，逐片段打相关分（0~1，'
            '两位小数：片段是否包含回答问题所需的直接证据），并给出总体判定'
            ' correct/ambiguous/incorrect（correct=片段足以回答；incorrect=基本没有所需证据；'
            '介于两者=ambiguous），再列出 missing_aspects（问题要求但片段缺失的方面，中文短语）。'
            '只输出 JSON：{"scores":[{"i":序号,"score":0.xx}],"overall":"...","missing_aspects":["..."]}')

def evaluate_evidence(query, chunks):
    t0 = time.time()
    body = '\n'.join(f"[{i}] ({c['source_id']} P{c['page']}) {c['text'][:260]}"
                     for i, c in enumerate(chunks))
    verdict = None
    for attempt in range(3):
        raw = llm(EVAL_SYS, f"【问题】{query}\n\n【检索片段】\n{body}", max_tokens=1500)
        raw = raw.strip()
        if raw.startswith('```'):
            raw = raw.split('```')[1]
            if raw.startswith('json'):
                raw = raw[4:]
        # 健壮提取：只取第一个 { 到最后一个 } 的段落
        i, j = raw.find('{'), raw.rfind('}')
        if i >= 0 and j > i:
            try:
                verdict = json.loads(raw[i:j + 1])
                break
            except Exception:
                pass
        # 修复常见问题后重试
        EVAL_SYS_FIX = EVAL_SYS + ' 注意：只输出一个合法 JSON 对象，不要多余文本、不要尾逗号。'
        globals()['EVAL_SYS'] = EVAL_SYS_FIX
    if verdict is None:
        raise RuntimeError('评价器 JSON 三次解析失败')
    verdict['_latency_s'] = round(time.time() - t0, 1)
    return verdict

# ---- ② 三档分箱（v2：CRAG 原设计是逐文档判断——以最强 chunk 为主，均分会惩罚"检索准但多杂"的结果）----
def bin_of(verdict, chunks):
    scores = [s.get('score', 0) for s in verdict.get('scores', [])]
    mean = sum(scores) / len(scores) if scores else 0
    max_s = max(scores) if scores else 0.0
    llm_overall = verdict.get('overall', 'ambiguous')
    if not scores:
        numeric = 'incorrect'                    # 无任何检索结果
    elif max_s >= TH_CORRECT and llm_overall == 'correct':
        numeric = 'correct'                      # 有强相关 chunk 且评价器认为足够
    elif max_s < TH_TRIGGER and llm_overall != 'correct':
        numeric = 'incorrect'                    # 无任何像样的 chunk
    else:
        numeric = 'ambiguous'                    # 其余：有可用证据但存疑 / 单点相关
    # LLM 与数值分歧时取中间档（不激进触发、也不盲目自信）
    order = {'correct': 0, 'ambiguous': 1, 'incorrect': 2}
    if order.get(llm_overall, 1) == order[numeric]:
        final = numeric
    else:
        final = 'ambiguous'
    return final, max_s, scores, mean

# ---- ③ 动作：精炼 / 触发 E3 贵通道 ----
def refine(chunks, scores):
    kept = [c for c, s in zip(chunks, scores) if s >= KEEP_CHUNK]
    return kept or chunks[:3]

def expensive_channel(query, log):
    """E3 链：CLIP 定位 → 按需 VLM 现读。返回图像证据 dict 或 None。"""
    t0 = time.time()
    try:
        raw = mcp_call('search_scanned_image', {'query': query, 'top_k': 3})
        res = json.loads(raw).get('results', [])
        if not res:
            log.append({'step': 'search_scanned_image', 'result': '无命中'})
            return None
        top = res[0]
        hint = top.get('parse_source_id') or (top.get('hint', '') and '')
        page = top.get('page')
        # 从 hint 提取 source_id（兼容返回形态差异）
        m = re.search(r"source_id='([^']+)'", top.get('hint', ''))
        source_id = hint or (m.group(1) if m else None)
        if not source_id or page is None:
            log.append({'step': 'search_scanned_image', 'top': top})
            return None
        raw2 = mcp_call('parse_scanned_page', {'source_id': source_id, 'page': page}, timeout=300)
        d2 = json.loads(raw2)
        text = d2.get('text', '')[:1800]
        cached = d2.get('cached', False)
        log.append({'step': 'e3_channel', 'source_id': source_id, 'page': page,
                    'clip_score': top.get('score'), 'cached': cached,
                    'latency_s': round(time.time() - t0, 1)})
        return {'source_id': source_id, 'page': page, 'clip_score': top.get('score'),
                'text': text, 'cached': cached}
    except Exception as exc:
        log.append({'step': 'e3_channel', 'error': repr(exc)[:200]})
        return None

# ---- ④ 生成（C3 风格系统提示 + 图像证据显式标注来源档位）----
ANS_SYS = ('你是"慢性病健康管理助手"。工作流程：图谱查关系、原文查细节，两类证据交叉核验；'
           '不同来源说法不一致时并列展示不合并。输出规范：每个关键结论标注来源；区分四类内容'
           '（用户数据事实/图谱结构结果/指南原文/你的归纳）；证据不足如实说明；'
           '含安全提示（就医/专业咨询）。用中文白话。'
           '【图像证据】来自扫描页现读转写，引用时标注"扫描页+文档+页码"。')

def answer(query, kept_chunks, image_ev):
    kb_text = json.dumps(kept_chunks, ensure_ascii=False)[:2500]
    img_text = ''
    if image_ev:
        img_text = f"\n\n【图像证据（扫描页现读）】({image_ev['source_id']} P{image_ev['page']}，" \
                   f"CLIP 相似度 {image_ev['clip_score']})\n{image_ev['text']}"
    return llm(ANS_SYS, f"【指南原文片段】{kb_text}{img_text}\n\n【问题】{query}")

# ---- 要点覆盖评分（与消融框架同一把尺）----
def _hit(ans_norm, gp):
    if '/' in gp and 'mmHg' not in gp:
        return any(v in ans_norm for v in gp.split('/'))
    if '-' in gp and any(ch.isdigit() for ch in gp):
        return all(v in ans_norm for v in gp.split('-'))
    return gp in ans_norm

def coverage(ans, gold_points):
    an = re.sub(r'[，。；：、（）""（）,.;:()\s～~]', '', ans)
    hit = sum(1 for gp in gold_points if _hit(an, gp))
    return f"{hit}/{len(gold_points)}", round(hit / len(gold_points), 2)

# ---- 验证题集（三题型，金标来自平台评估历史）----
QUESTIONS = [
    {'tid': 'G1 文本富余', 'q': '家庭血压监测的频次和时间有什么要求？',
     'kw': ['家庭血压', '测量'],
     'gold': ['每天早晚', '2-3次', '间隔约1分钟', '服药前', '临睡前', '记录所有测量值'],
     'expect': '闸门=correct，不触发 VLM'},
    {'tid': 'G2 跨模态', 'q': '指南正文中关于「若双上臂收缩压测量值差异超过20mmHg」的规定或要求是什么？',
     'kw': ['双上臂', '收缩压', '差异'],
     'gold': ['20 mmHg', '转诊', '锁骨下动脉'],
     'expect': '文本检索弱命中，闸门应判 ambiguous/incorrect 并触发 E3'},
    {'tid': 'G3 图片表格', 'q': '表格中「肉类等量交换表」这一项对应的数值（含单位）是多少？',
     'kw': ['肉类', '等量交换表'],
     'gold': ['90kcal', '每份'],
     'expect': '表格在扫描页里，闸门应触发 E3'},
]

def main():
    results, log_all = [], []
    for item in QUESTIONS:
        log = []
        t0 = time.time()
        chunks = rag_recall(item['kw'])
        verdict = evaluate_evidence(item['q'], chunks)
        final, max_s, scores, mean = bin_of(verdict, chunks)
        log.append({'step': 'gate', 'bin': final, 'max_score': round(max_s, 2),
                    'mean_score': round(mean, 2),
                    'scores': scores, 'llm_overall': verdict.get('overall'),
                    'missing_aspects': verdict.get('missing_aspects'),
                    'latency_s': verdict.get('_latency_s')})

        triggered = False
        image_ev = None
        if final in ('incorrect', 'ambiguous'):
            image_ev = expensive_channel(item['q'], log)
            triggered = image_ev is not None

        kept = refine(chunks, scores) if final != 'incorrect' else chunks[:3]
        ans = answer(item['q'], kept, image_ev)
        cov = coverage(ans, item['gold'])
        lat = round(time.time() - t0, 1)
        log.append({'step': 'answer', 'coverage': cov, 'total_latency_s': lat})

        results.append({'tid': item['tid'], 'question': item['q'],
                        'gate_bin': final, 'gate_max_score': round(max_s, 2),
                        'e3_triggered': triggered, 'image_ev': bool(image_ev),
                        'image_source': f"{image_ev['source_id']} P{image_ev['page']}" if image_ev else '',
                        'image_cached': image_ev.get('cached') if image_ev else None,
                        'coverage': cov, 'latency_s': lat, 'expect': item['expect']})
        log_all.append({'tid': item['tid'], 'query': item['q'], 'trace': log})
        print(f"{item['tid']}: 闸门={final} 最高分{max_s:.2f} E3触发={triggered} "
              f"覆盖={cov[0]} 时延={lat}s")

    out = {'experiment': 'CRAG 式查询侧证据闸门验证（阈值起步版，零训练）',
           'config': {'TH_CORRECT': TH_CORRECT, 'TH_TRIGGER': TH_TRIGGER,
                      'KEEP_CHUNK': KEEP_CHUNK, 'evaluator': 'deepseek-flash 批量打分（生产可换小模型）'},
           'results': results,
           'generated_at': datetime.datetime.now().isoformat(timespec='seconds')}
    (PROJECT_ROOT / 'evaluation/crag_gate_results.json').write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding='utf-8')
    with (PROJECT_ROOT / 'evaluation/crag_gate_log.jsonl').open('w', encoding='utf-8') as f:
        for r in log_all:
            f.write(json.dumps(r, ensure_ascii=False) + '\n')
    print('已写 evaluation/crag_gate_results.json + crag_gate_log.jsonl')

if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    main()
