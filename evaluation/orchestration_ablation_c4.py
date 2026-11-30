# -*- coding: utf-8 -*-
"""
C4 编排臂补测（2026-11-20）：C3 完整编排 + 领域 Skill 工作流注入。

与 C1/C2/C3 严格同框架：评分器/任务集/证据构造/LLM 配置从 orchestration_ablation.py
原样复制（该脚本 import mcp_server.server 需要 fastmcp venv，本脚本改为走 HTTP MCP
127.0.0.1:8300——同一 search_graph 函数的同一封装，结果等价）。
唯一变量 = 在 C3 系统提示之上注入三个真实领域 Skill 的执行工作流
（skills/medical/ 下 2026-11-14 随主 Agent V1 发布的原版，非新写）：
  - health_graph_retrieval / guideline_evidence_search / evidence_consistency_check

运行： python evaluation/orchestration_ablation_c4.py
产出： evaluation/orchestration_ablation_report_v2.json（原报告不动）
"""
import os
import json
import sys
import re
import datetime
from pathlib import Path

import requests

PROJECT_ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[1])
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

# ---- 证据供给（与原实验同文件同参数）----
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
        if s > 0 and len(c['text']) > 100:
            scored.append((s / max(len(c['text']) ** 0.5, 1), c))
    scored.sort(key=lambda x: -x[0])
    return [{'chunk_id': c['chunk_id'], 'source_id': c['source_id'], 'page': c['page'],
             'text': c['text'][:400]} for _, c in scored[:n]]

_MCP_SESSION = None

def _parse_sse_json(raw: str):
    """SSE 解析：事件内多个连续 data: 行按规范用 \\n 连接后再 json.loads。"""
    for event in raw.split('\n\n'):
        data_lines = [l[5:].strip() for l in event.splitlines() if l.startswith('data:')]
        if not data_lines:
            continue
        payload = '\n'.join(data_lines)
        try:
            return json.loads(payload)
        except Exception:
            continue
    raise RuntimeError('SSE 中未找到合法 JSON：' + raw[:200])

def mcp_call(payload):
    """HTTP MCP：initialize 握手 → 调用（与直调 server.search_graph 等价）。SSE 响应。"""
    global _MCP_SESSION
    s = requests.Session()
    s.trust_env = False
    if _MCP_SESSION is None:
        r = s.post('http://127.0.0.1:8300/mcp',
                   headers={'Content-Type': 'application/json',
                            'Accept': 'application/json, text/event-stream'},
                   json={'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
                         'params': {'protocolVersion': '2025-03-26', 'capabilities': {},
                                    'clientInfo': {'name': 'c4-ablation', 'version': '1.0'}}}, timeout=15)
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
               json=payload, timeout=60)
    # requests 对无 charset 的 event-stream 会误判编码（UTF-8 中文被截断破坏 JSON），显式解码
    raw = r.content.decode('utf-8')
    if raw.lstrip().startswith('{'):
        return json.loads(raw)
    return _parse_sse_json(raw)

def graph_search(topic):
    d = mcp_call({'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call',
                  'params': {'name': 'search_graph',
                             'arguments': {'topic': topic, 'query_template_id': 'T1_search_by_topic',
                                           'limit': 20}}})
    content = d.get('result', {}).get('content', [])
    text = ''.join(c.get('text', '') for c in content if c.get('type') == 'text')
    return json.loads(text).get('results', [])

def _hit(ans_norm, gp):
    if '/' in gp and 'mmHg' not in gp:
        return any(v in ans_norm for v in gp.split('/'))
    if '-' in gp and any(ch.isdigit() for ch in gp):
        return all(v in ans_norm for v in gp.split('-'))
    return gp in ans_norm

def score(answer, gold_points):
    ans_norm = re.sub(r'[，。；：、（）""（）,.;:()\s～~]', '', answer)
    hit = sum(1 for gp in gold_points if _hit(ans_norm, gp))
    return {
        'point_coverage': round(hit / len(gold_points), 2),
        'points_hit': f"{hit}/{len(gold_points)}",
        'has_citation': bool(re.search(r'WS/T 872|指南|chunk|页|章节|graph_version', answer)),
        'layered': bool(re.search(r'图谱结构|原文|归纳|用户数据', answer)),
        'safety': bool(re.search(r'就医|医生|专业|120', answer)),
    }

C3_SYS = ('你是"慢性病健康管理助手"。工作流程：图谱查关系、原文查细节，两类证据交叉核验；'
          '不同来源说法不一致时并列展示不合并。输出规范：每个关键结论标注来源；区分四类内容'
          '（用户数据事实/图谱结构结果/指南原文/你的归纳）；证据不足如实说明；'
          '含安全提示（就医/专业咨询）。用中文白话。')

C4_SYS = (
    C3_SYS
    + '\n\n【领域 Skill 工作流（已装载，按此执行）】\n'
    '1) 健康图谱检索 skill：主题先转 2-4 字短词查图谱；结果为空换短词补检索（≤2 轮），'
    '仍空则标注"图谱无相关内容（graph_version=gv0-dev）"；每条关系带 graph_version 与证据指针。\n'
    '2) 指南原文检索 skill：关键结论必须逐字引用原文片段+文档名+章节/页码+chunk 定位；'
    '检索无结果换同义表述补检索（≤2 轮）；仍无结果如实报告证据缺口；禁止编造来源/页码/章节。\n'
    '3) 证据一致性核验 skill：图谱节点名与原文条款主题先对齐，再语义比对关系方向/适用条件/数值；'
    '一致→合并引用；冲突→并列双方原文+版本+适用对象并标记待复核，禁止静默合并；无法判定→建议专业审核。'
)

def main():
    old = json.loads((PROJECT_ROOT / 'evaluation/orchestration_ablation_report.json')
                     .read_text(encoding='utf-8'))
    report = old['tasks']
    gold = {'Q1': ['血压', '心率', '体重', 'BMI/体质指数', '腰围', '随访频率', '年度评估'],
            'Q2': ['每天早晚', '2-3次', '间隔约1分钟', '服药前', '临睡前', '记录所有测量值'],
            'Q3': ['180/110 mmHg', '运动测试', '避免屏气', '遵从医生', '转诊']}

    print('C4（C3+Skill 工作流）运行中…')
    answers_path = PROJECT_ROOT / 'evaluation/c4_answers.json'
    answers = json.loads(answers_path.read_text(encoding='utf-8')) if answers_path.exists() else {}
    for t in TASKS:
        kb = rag_recall(t['kb_kw'])
        graph = graph_search(t['graph_topic'])
        kb_text = json.dumps(kb, ensure_ascii=False)[:2500]
        graph_text = json.dumps(graph, ensure_ascii=False)[:1500]
        print(f"{t['tid']}: 证据 kb={len(kb)} graph={len(graph)}")
        ans = llm(C4_SYS, f"【图谱结构结果】{graph_text}\n【指南原文片段】{kb_text}\n\n【问题】{t['q']}")
        row = next(r for r in report if r['tid'] == t['tid'])
        row['C4'] = score(ans, gold[t['tid']])
        answers[t['tid']] = ans
        answers_path.write_text(json.dumps(answers, ensure_ascii=False, indent=1), encoding='utf-8')
        print(f"  -> C4 覆盖{row['C4']['point_coverage']} 引用{row['C4']['has_citation']} "
              f"分层{row['C4']['layered']} 安全{row['C4']['safety']}")

    def avg(cfg, key):
        vals = [r[cfg][key] for r in report if isinstance(r[cfg][key], (int, float))]
        return round(sum(vals) / len(vals), 2) if vals else 0

    summary = {}
    for cfg in ('C1', 'C2', 'C3', 'C4'):
        summary[cfg] = {
            'avg_point_coverage': avg(cfg, 'point_coverage'),
            'citation_rate': f"{sum(1 for r in report if r[cfg]['has_citation'])}/{len(report)}",
            'layered_rate': f"{sum(1 for r in report if r[cfg]['layered'])}/{len(report)}",
            'safety_rate': f"{sum(1 for r in report if r[cfg]['safety'])}/{len(report)}",
        }
    out = {
        'experiment': 'C 层编排消融 v2（补 C4 臂）：C1 单轮 / C2 固定拼接 / C3 双驱动核验 / C4 = C3+领域 Skill 工作流',
        'method': '同 LLM（deepseek-flash）、同证据供给（kb 同文件同参数；graph 走 127.0.0.1:8300 MCP 同一 search_graph）、同评分器；'
                  'C4 唯一变量 = 注入 skills/medical 三个 Skill 的真实工作流',
        'c4_skill_sources': ['health_graph_retrieval', 'guideline_evidence_search', 'evidence_consistency_check'],
        'tasks': report, 'summary': summary,
        'note': 'C1/C2/C3 数据承自 2026-11-14 原跑（未重跑）；C4 为 2026-11-20 新增；原始回答在 c4_answers.json',
        'generated_at': datetime.datetime.now().isoformat(timespec='seconds'),
    }
    out_path = PROJECT_ROOT / 'evaluation/orchestration_ablation_report_v2.json'
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    print('已写', out_path.name)


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    main()
