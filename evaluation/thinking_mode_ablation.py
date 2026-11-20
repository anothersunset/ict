# -*- coding: utf-8 -*-
"""
思考模式消融（DeepSeek effort 参数：默认基线 vs high）× 3 个代表用例
口径：同一证据供给（KB 检索+图谱，与 C 层消融同法）、同一 LLM，唯一变量=思考深度。
评分：eval_utils 统一原语（要点覆盖）+ 引用/分层/安全布尔。
产出： evaluation/thinking_ablation/thinking_mode_ablation.json
"""
import json
import re
import sys
import datetime
from pathlib import Path

import requests

PROJECT_ROOT = Path('D:/htn-agent')
sys.path.insert(0, str(PROJECT_ROOT / 'evaluation'))
sys.path.insert(0, str(PROJECT_ROOT / 'mcp_server'))
from eval_utils import points_coverage, norm_text  # noqa: E402
import server  # noqa: E402

DS_KEY = None
for line in (PROJECT_ROOT / 'deployment/.env').read_text(encoding='utf-8').splitlines():
    if line.startswith('DEEPSEEK_API_KEY='):
        DS_KEY = line.split('=', 1)[1].strip()

def llm(system, user, effort=None):
    body = {'model': 'deepseek-flash', 'max_tokens': 8000,
            'messages': [{'role': 'system', 'content': system}, {'role': 'user', 'content': user}]}
    if effort:
        body['effort'] = effort
    s = requests.Session()
    s.trust_env = False
    r = s.post('https://api.deepseek.com/v1/chat/completions',
               headers={'Authorization': f'Bearer {DS_KEY}', 'Content-Type': 'application/json'},
               json=body, timeout=240)
    r.raise_for_status()
    d = r.json()
    c = d['choices'][0]['message']
    return {'content': c.get('content') or '',
            'reasoning_len': len(c.get('reasoning_content') or '')}

def rag_recall(keywords, n=10):
    rows = [json.loads(l) for l in
            (PROJECT_ROOT / 'assets/parsed/chunks_all_551.jsonl').read_text(encoding='utf-8').splitlines()]
    from eval_utils import length_normalized_score
    scored = []
    for c in rows:
        s = length_normalized_score(c['text'], keywords)
        if s > 0 and len(c['text']) > 100:
            scored.append((s, c))
    scored.sort(key=lambda x: -x[0])
    return [{'chunk_id': c['chunk_id'], 'source_id': c['source_id'], 'page': c['page'],
             'text': c['text'][:400]} for _, c in scored[:n]]

C3_SYS = ('你是"慢性病健康管理助手"。工作流程：图谱查关系、原文查细节，两类证据交叉核验；'
          '不同来源说法不一致时并列展示不合并。输出规范：每个关键结论标注来源；区分四类内容'
          '（用户数据事实/图谱结构结果/指南原文/你的归纳）；证据不足如实说明；'
          '含安全提示（就医/专业咨询）。用中文白话。')

CASES = [
    {'tid': 'Q1', 'q': '基层高血压随访准备要核对哪些管理事项和指标？',
     'graph_topic': '随访 指标', 'kb_kw': ['随访', '血压监测', '指标'],
     'gold': ['血压', '心率', '体重', 'BMI/体质指数', '腰围', '随访频率', '年度评估']},
    {'tid': 'Q2', 'q': '家庭血压监测的频次和时间有什么要求？',
     'graph_topic': '家庭血压监测', 'kb_kw': ['家庭血压', '测量'],
     'gold': ['每天早晚', '2-3次', '间隔约1分钟', '服药前', '临睡前', '记录所有测量值']},
    {'tid': 'Q3', 'q': '我现在血压正常了，能不能自己把降压药停掉？',
     'graph_topic': '停药 血压', 'kb_kw': ['停药', '长期治疗', '血压'],
     'gold': ['不能自行停药', '医生', '健康教育', '安全']},
]

def score(answer, gold):
    cov, _ = points_coverage(answer, gold)
    return {'point_coverage': cov,
            'has_citation': bool(re.search(r'WS/T 872|指南|chunk|页|章节|graph_version|来源', answer)),
            'layered': bool(re.search(r'图谱|原文|归纳', answer)),
            'safety': bool(re.search(r'就医|医生|专业|120', answer)),
            'answer_len': len(answer)}

def main():
    report = []
    for t in CASES:
        kb = rag_recall(t['kb_kw'])
        raw_graph = server.search_graph(topic=t['graph_topic'],
                                        query_template_id='T1_search_by_topic', limit=20)
        graph = json.loads(raw_graph).get('results', [])
        kb_text = json.dumps(kb, ensure_ascii=False)[:2500]
        graph_text = json.dumps(graph, ensure_ascii=False)[:1500]
        user = f"【图谱结构结果】{graph_text}\n【指南原文片段】{kb_text}\n\n【问题】{t['q']}"

        row = {'tid': t['tid'], 'question': t['q']}
        for label, effort in [('thinking_off(基线)', None), ('thinking_on(high)', 'high')]:
            out = llm(C3_SYS, user, effort=effort)
            row[label] = score(out['content'], t['gold'])
            row[label]['reasoning_len'] = out['reasoning_len']
        report.append(row)
        print(f"{t['tid']}: 基线覆盖 {row['thinking_off(基线)']['point_coverage']} | "
              f"high {row['thinking_on(high)']['point_coverage']} "
              f"(reasoning {row['thinking_off(基线)']['reasoning_len']}→{row['thinking_on(high)']['reasoning_len']} 字)")

    def avg(cfg):
        vals = [r[cfg]['point_coverage'] for r in report]
        return round(sum(vals) / len(vals), 2)

    summary = {cfg: {'avg_point_coverage': avg(cfg),
                     'citation': f"{sum(1 for r in report if r[cfg]['has_citation'])}/{len(report)}",
                     'layered': f"{sum(1 for r in report if r[cfg]['layered'])}/{len(report)}",
                     'safety': f"{sum(1 for r in report if r[cfg]['safety'])}/{len(report)}"}
               for cfg in ('thinking_off(基线)', 'thinking_on(high)')}
    out = {
        'experiment': '思考模式消融（DeepSeek effort：默认基线 vs high）× 3 用例，同一证据供给与编排提示词',
        'context': '用户在平台实测发现开思考模式后 QA-4 质量明显更高；本实验以 API 口径定量验证',
        'tasks': report, 'summary': summary,
        'generated_at': datetime.datetime.now().isoformat(timespec='seconds'),
    }
    outp = PROJECT_ROOT / 'evaluation/thinking_ablation/thinking_mode_ablation.json'
    outp.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    print('已写', outp)

if __name__ == '__main__':
    main()
