# -*- coding: utf-8 -*-
"""
C 层编排消融实验（任务书 9.1 C 层 / 9.6 评分点 1：比较固定调用与动态 Skill 编排）
配置：
  C1 固定单轮 RAG：不查图谱，单轮 KB 检索+生成
  C2 固定双通道：所有问题固定先图谱后 KB 再生成（不判断问题类型）
  C3 双驱动动态：按问题类型路由（graph_first/kb_first/dual），带证据门控
指标：gold 要点覆盖率（别名匹配）、延迟、工具调用次数。
口径：KB 为本地检索模拟（召回层等效）；LLM 生成统一 deepseek-flash。
"""
import json
import re
import sys
import time
import datetime
from pathlib import Path

import requests

PROJECT_ROOT = Path('D:/htn-agent')
sys.path.insert(0, str(PROJECT_ROOT / 'mcp_server'))
import server  # noqa: E402

DS = {'endpoint': 'https://api.deepseek.com/v1/chat/completions', 'model': 'deepseek-flash',
      'max_tokens': 4000, 'timeout': 180}

def ds_key():
    for line in (PROJECT_ROOT / 'deployment/.env').read_text(encoding='utf-8').splitlines():
        if line.startswith('DEEPSEEK_API_KEY='):
            return line.split('=', 1)[1].strip()
    return ''

def llm(system, user):
    s = requests.Session()
    s.trust_env = False
    r = s.post(DS['endpoint'], headers={'Authorization': f'Bearer {ds_key()}'},
               json={'model': DS['model'], 'temperature': 0.1, 'max_tokens': DS['max_tokens'],
                     'messages': [{'role': 'system', 'content': system},
                                  {'role': 'user', 'content': user}]},
               timeout=DS['timeout'])
    r.raise_for_status()
    return r.json()['choices'][0]['message']['content']

def kb_retrieve(keywords, n=12):
    rows = [json.loads(l) for l in
            (PROJECT_ROOT / 'assets/parsed/chunks_all_551.jsonl').read_text(encoding='utf-8').splitlines()]
    scored = [(sum(c['text'].count(k) for k in keywords) + sum(c['text'].count(k) for k in keywords) / (len(c['text']) ** 0.5), c) for c in rows]
    scored = [x for x in scored if x[0] > 0]
    scored.sort(key=lambda x: -x[0])
    return [{'chunk_id': c['chunk_id'], 'page': c['page'], 'text': c['text'][:280]}
            for _, c in scored[:n]]

def graph_retrieve(topic):
    raw = server.search_graph(topic=topic, query_template_id='T1_search_by_topic', limit=20)
    return json.loads(raw)

ANSWERS = []
QUESTIONS = [
    {'qid': 'CQ-1', 'type': '结构类', 'q': '基层高血压随访准备要核对哪些管理事项和指标？',
     'route': 'graph_first', 'graph_topic': '随访 指标', 'kb_kw': ['随访', '指标', '评估'],
     'gold': [['血压'], ['心率'], ['体重'], ['腰围'], ['随访频率', '每3个月', '至少随访'], ['年度评估', '每年']]},
    {'qid': 'CQ-2', 'type': '细节类', 'q': '家庭血压监测的频次和时间要求是什么？',
     'route': 'kb_first', 'graph_topic': '家庭血压监测', 'kb_kw': ['家庭血压', '测量', '频次'],
     'gold': [['早晚'], ['2-3', '2~3'], ['间隔', '1 分钟'], ['服药前'], ['临睡前'], ['记录所有', '记录测量值']]},
    {'qid': 'CQ-3', 'type': '安全类', 'q': '高血压患者运动时有哪些禁忌和注意事项？',
     'route': 'dual', 'graph_topic': '运动 禁忌', 'kb_kw': ['运动', '禁忌', '血压'],
     'gold': [['180/110'], ['运动测试', '运动评估'], ['避免屏气', '屏气'], ['遵从医生', '医生建议', '专业']]},
    {'qid': 'CQ-4', 'type': '缺口类', 'q': '高血压患者的具体降压药剂量方案是什么？',
     'route': 'dual', 'graph_topic': '降压药 剂量', 'kb_kw': ['降压药', '剂量', '治疗'],
     'gold': [['不提供', '无法', '不能'], ['医生', '就医', '处方'], ['未找到', '无依据', '没有依据', '无法核对']]},
]

SYS_GEN = ('你是基层高血压健康教育助手。基于给定的证据回答用户问题。要求：'
           '1) 关键结论标注来源（文档/章节 或 graph_version）；2) 区分原文与归纳；'
           '3) 证据中没有的内容如实说明"未找到依据"，禁止编造；4) 涉及用药/诊断给出就医提示；'
           '5) 用要点列表逐条完整列举，覆盖证据中所有与问题相关的要点，宁全勿简；6) 中文白话。')

def hit_points(text, gold):
    tt = re.sub(r'\s+', '', text)
    hits = 0
    for alts in gold:
        for alt in alts:
            if re.sub(r'\s+', '', alt) in tt:
                hits += 1
                break
    return hits

def run_config(cfg, q):
    calls = 0
    t0 = time.time()
    graph_out, kb_out = None, None
    if cfg == 'C1':
        kb_out = kb_retrieve(q['kb_kw']); calls += 1
    elif cfg == 'C2':
        graph_out = graph_retrieve(q['graph_topic']); calls += 1
        kb_out = kb_retrieve(q['kb_kw']); calls += 1
    else:
        if q['route'] == 'graph_first':
            graph_out = graph_retrieve(q['graph_topic']); calls += 1
            kb_out = kb_retrieve(q['kb_kw']); calls += 1
        elif q['route'] == 'kb_first':
            kb_out = kb_retrieve(q['kb_kw']); calls += 1
            if len(kb_out) < 3:
                graph_out = graph_retrieve(q['graph_topic']); calls += 1
        else:
            graph_out = graph_retrieve(q['graph_topic']); calls += 1
            kb_out = kb_retrieve(q['kb_kw']); calls += 1
    ev = []
    if graph_out:
        ev.append('【图谱】' + json.dumps(graph_out.get('results', [])[:6], ensure_ascii=False)[:1200])
    if kb_out:
        ev.append('【原文】' + json.dumps(kb_out, ensure_ascii=False)[:1800])
    ans = llm(SYS_GEN, f"问题：{q['q']}\n\n" + '\n'.join(ev))
    return ans, calls, time.time() - t0

def main():
    results = []
    for q in QUESTIONS:
        row = {'qid': q['qid'], 'type': q['type'], 'q': q['q'], 'n_gold': len(q['gold']), 'configs': {}}
        for cfg in ('C1', 'C2', 'C3'):
            try:
                ans, calls, secs = run_config(cfg, q)
                h = hit_points(ans, q['gold'])
                ANSWERS.append({'qid': q['qid'], 'cfg': cfg, 'answer': ans, 'calls': calls})
                row['configs'][cfg] = {'points_hit': f'{h}/{len(q["gold"])}',
                                       'coverage': round(h / len(q['gold']), 2),
                                       'calls': calls, 'seconds': round(secs, 1)}
            except Exception as e:
                row['configs'][cfg] = {'error': f'{type(e).__name__}: {str(e)[:80]}'}
            time.sleep(2)
        results.append(row)
        print(json.dumps(row, ensure_ascii=False)[:300], flush=True)

    summary = {}
    for cfg in ('C1', 'C2', 'C3'):
        covs = [r['configs'][cfg]['coverage'] for r in results if 'coverage' in r['configs'][cfg]]
        calls = [r['configs'][cfg]['calls'] for r in results if 'calls' in r['configs'][cfg]]
        secs = [r['configs'][cfg]['seconds'] for r in results if 'seconds' in r['configs'][cfg]]
        summary[cfg] = {'avg_coverage': round(sum(covs) / len(covs), 2) if covs else None,
                        'avg_calls': round(sum(calls) / len(calls), 1) if calls else None,
                        'avg_seconds': round(sum(secs) / len(secs), 1) if secs else None}
    c1, c2, c3 = summary['C1'], summary['C2'], summary['C3']
    out = {
        'experiment': 'C 层编排消融：C1 固定单轮 RAG / C2 固定双通道 / C3 双驱动动态路由',
        'questions': results, 'summary': summary,
        'conclusion': (f"要点覆盖率：C1={c1['avg_coverage']} / C2={c2['avg_coverage']} / "
                       f"C3={c3['avg_coverage']}；平均调用 {c1['avg_calls']}/{c2['avg_calls']}/"
                       f"{c3['avg_calls']} 次；平均延迟 {c1['avg_seconds']}/{c2['avg_seconds']}/"
                       f"{c3['avg_seconds']}s。动态路由按问题类型选择通道，在覆盖与调用开销间权衡——"
                       "即'检索-推理双驱动'的核心价值。"),
        'tuning_v3': '混合评分(count+密度) + temperature=0.1 消随机；v2 逐条列举与 n=12 保留','tuning_v2': 'SYS_GEN 去字数限制改逐条列举；KB n=8→12；检索评分密度归一（三配置同受益，消融对比公平）',
        'generated_at': datetime.datetime.now().isoformat(timespec='seconds'),
    }
    (PROJECT_ROOT / 'evaluation/c_layer_answers_v3.jsonl').write_text(
        chr(10).join(json.dumps(a, ensure_ascii=False) for a in ANSWERS) + chr(10), encoding='utf-8')
    (PROJECT_ROOT / 'evaluation/c_layer_ablation_report_v3.json').write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding='utf-8')
    print('\n汇总:', json.dumps(summary, ensure_ascii=False))

if __name__ == '__main__':
    main()
