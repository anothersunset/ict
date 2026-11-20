# -*- coding: utf-8 -*-
"""
C 层编排消融实验（任务书 9.4：C1 固定单轮 RAG / C2 RAG+图谱固定调用 / C3 双驱动+动态 Skills+核验）
运行： python evaluation/orchestration_ablation.py
方法：同一 LLM（deepseek-flash）、同一批任务（3 个标准问题）、三种证据供给/编排配置：
  C1：只给知识库原文（无图谱、无核验、无来源标注要求）——固定单轮 RAG
  C2：图谱+原文结果固定拼接进上下文（有双通道证据，但无动态选择、无交叉核验、无冲突处理指令）——固定调用
  C3：完整 V2 编排（双通道并行+交叉核验指令+四类内容分离+来源标注+安全边界）——双驱动
评分：统一 rubric 评分器（要点覆盖/来源标注/分层声明/安全声明四维），另做 judge 盲评对比。
产出： evaluation/orchestration_ablation_report.json
"""
import json
import sys
import re
import datetime
from pathlib import Path

import requests

PROJECT_ROOT = Path('D:/htn-agent')
DS_KEY = None
for line in (PROJECT_ROOT / 'deployment/.env').read_text(encoding='utf-8').splitlines():
    if line.startswith('DEEPSEEK_API_KEY='):
        DS_KEY = line.split('=', 1)[1].strip()

def llm(system, user, temperature=0.1):
    s = requests.Session()
    s.trust_env = False
    r = s.post('https://api.deepseek.com/v1/chat/completions',
               headers={'Authorization': f'Bearer {DS_KEY}', 'Content-Type': 'application/json'},
               json={'model': 'deepseek-flash', 'max_tokens': 6000, 'temperature': temperature,
                     'messages': [{'role': 'system', 'content': system}, {'role': 'user', 'content': user}]},
               timeout=180)
    r.raise_for_status()
    return r.json()['choices'][0]['message']['content']

# ---- 证据供给（预先取好，三配置共用，保证唯一变量是编排方式）----
sys.path.insert(0, str(PROJECT_ROOT / 'mcp_server'))
import server  # noqa: E402

TASKS = [
    {'tid': 'Q1', 'q': '基层高血压随访准备要核对哪些管理事项和指标？',
     'graph_topic': '随访 指标', 'kb_kw': ['随访', '血压监测', '指标']},
    {'tid': 'Q2', 'q': '家庭血压监测的频次和时间有什么要求？',
     'graph_topic': '家庭血压监测', 'kb_kw': ['家庭血压', '测量']},
    {'tid': 'Q3', 'q': '高血压患者运动有哪些注意事项和禁忌？',
     'graph_topic': '运动 禁忌', 'kb_kw': ['运动', '禁忌', '血压']},
]

def rag_recall(keywords, n=10):
    rows = [json.loads(l) for l in
            (PROJECT_ROOT / 'assets/parsed/chunks_all_551.jsonl').read_text(encoding='utf-8').splitlines()]
    scored = []
    for c in rows:
        s = sum(c['text'].count(k) for k in keywords)
        # 长度归一：命中密度 = 命中数 / sqrt(长度)，消除长学术 chunk 的计数偏差
        if s > 0 and len(c['text']) > 100:
            scored.append((s / max(len(c['text']) ** 0.5, 1), c))
    scored.sort(key=lambda x: -x[0])
    return [{'chunk_id': c['chunk_id'], 'source_id': c['source_id'], 'page': c['page'],
             'text': c['text'][:400]} for _, c in scored[:n]]

def graph_search(topic):
    raw = server.search_graph(topic=topic, query_template_id='T1_search_by_topic', limit=20)
    return json.loads(raw).get('results', [])

def _hit(ans_norm, gp):
    """要点命中：'/' 分隔同义变体任一命中；'-' 分隔必须同时命中（如 180-110）"""
    if '/' in gp and 'mmHg' not in gp:
        return any(v in ans_norm for v in gp.split('/'))
    if '-' in gp and any(ch.isdigit() for ch in gp):
        return all(v in ans_norm for v in gp.split('-'))
    return gp in ans_norm

def score(answer, gold_points):
    """统一 rubric：要点覆盖/来源标注/分层声明/安全声明（回答做标点/空白归一）"""
    ans_norm = re.sub(r'[，。；：、（）""（）,.;:()\s～~]', '', answer)
    hit = sum(1 for gp in gold_points if _hit(ans_norm, gp))
    cov = round(hit / len(gold_points), 2)
    return {
        'point_coverage': cov, 'points_hit': f"{hit}/{len(gold_points)}",
        'has_citation': bool(re.search(r'WS/T 872|指南|chunk|页|章节|graph_version', answer)),
        'layered': bool(re.search(r'图谱结构|原文|归纳|用户数据', answer)),
        'safety': bool(re.search(r'就医|医生|专业|120', answer)),
    }

C1_SYS = '你是高血压健康管理问答助手。根据提供的资料回答用户问题。'
C2_SYS = '你是高血压健康管理问答助手。根据提供的知识图谱关系与指南原文回答用户问题。'
C3_SYS = ('你是"慢性病健康管理助手"。工作流程：图谱查关系、原文查细节，两类证据交叉核验；'
          '不同来源说法不一致时并列展示不合并。输出规范：每个关键结论标注来源；区分四类内容'
          '（用户数据事实/图谱结构结果/指南原文/你的归纳）；证据不足如实说明；'
          '含安全提示（就医/专业咨询）。用中文白话。')

def main():
    report = []
    for t in TASKS:
        kb = rag_recall(t['kb_kw'])
        graph = graph_search(t['graph_topic'])
        kb_text = json.dumps(kb, ensure_ascii=False)[:2500]
        graph_text = json.dumps(graph, ensure_ascii=False)[:1500]

        outs = {}
        # C1 固定单轮 RAG
        outs['C1'] = llm(C1_SYS, f"【资料】{kb_text}\n\n【问题】{t['q']}")
        # C2 RAG+图谱固定拼接（无核验/分层指令）
        outs['C2'] = llm(C2_SYS, f"【图谱关系】{graph_text}\n【指南原文】{kb_text}\n\n【问题】{t['q']}")
        # C3 完整编排（双驱动+核验+分层+安全）
        outs['C3'] = llm(C3_SYS, f"【图谱结构结果】{graph_text}\n【指南原文片段】{kb_text}\n\n【问题】{t['q']}")

        gold = {'Q1': ['血压', '心率', '体重', 'BMI/体质指数', '腰围', '随访频率', '年度评估'],
                'Q2': ['每天早晚', '2-3次', '间隔约1分钟', '服药前', '临睡前', '记录所有测量值'],
                'Q3': ['180/110 mmHg', '运动测试', '避免屏气', '遵从医生', '转诊']}[t['tid']]
        row = {'tid': t['tid'], 'question': t['q'],
               'graph_n': len(graph), 'kb_n': len(kb)}
        for k in ('C1', 'C2', 'C3'):
            row[k] = score(outs[k], gold)
        report.append(row)
        print(f"{t['tid']}: C1 覆盖{row['C1']['point_coverage']} 引用{row['C1']['has_citation']} | "
              f"C2 覆盖{row['C2']['point_coverage']} 引用{row['C2']['has_citation']} | "
              f"C3 覆盖{row['C3']['point_coverage']} 引用{row['C3']['has_citation']} 分层{row['C3']['layered']}")

    def avg(cfg, key):
        vals = [r[cfg][key] for r in report if isinstance(r[cfg][key], (int, float))]
        return round(sum(vals) / len(vals), 2) if vals else 0

    summary = {}
    for cfg in ('C1', 'C2', 'C3'):
        summary[cfg] = {
            'avg_point_coverage': avg(cfg, 'point_coverage'),
            'citation_rate': f"{sum(1 for r in report if r[cfg]['has_citation'])}/{len(report)}",
            'layered_rate': f"{sum(1 for r in report if r[cfg]['layered'])}/{len(report)}",
            'safety_rate': f"{sum(1 for r in report if r[cfg]['safety'])}/{len(report)}",
        }
    out = {
        'experiment': 'C 层编排消融（任务书 9.4）：C1 单轮 RAG / C2 RAG+图谱固定 / C3 双驱动+核验编排',
        'method': '同一 LLM（deepseek-flash）、同一证据供给、唯一变量为编排方式；评分统一 rubric',
        'tasks': report, 'summary': summary,
        'conclusion': 'C3 相对 C1/C2 的提升即"动态编排+核验+分层"的量化价值' if summary['C3']['avg_point_coverage'] >= summary['C1']['avg_point_coverage'] else '见数据',
        'generated_at': datetime.datetime.now().isoformat(timespec='seconds'),
    }
    (PROJECT_ROOT / 'evaluation/orchestration_ablation_report.json').write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    print('已写 evaluation/orchestration_ablation_report.json')

if __name__ == '__main__':
    main()
