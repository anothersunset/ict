# -*- coding: utf-8 -*-
"""WP-2.2 最小实测：北向 chat/run 单条调用，验证 SSE 流与 final_answer 增量协议（v2.7.0 口径）。"""
import json
import os
import time
from collections import Counter
from pathlib import Path

import requests

PROJECT_ROOT = Path(os.environ.get('HTN_AGENT_ROOT') or Path(__file__).resolve().parents[4])
KEY = os.environ.get('NEXENT_NB_API_KEY', '').strip()
if not KEY and (PROJECT_ROOT / 'deployment/.env').exists():
    for line in (PROJECT_ROOT / 'deployment/.env').read_text(encoding='utf-8').splitlines():
        if line.startswith('NEXENT_NB_API_KEY='):
            KEY = line.split('=', 1)[1].strip().strip('"').strip('\r')

s = requests.Session()
s.trust_env = False  # 境内直连，不走代理
t0 = time.time()
r = s.post(
    'http://localhost:5013/nb/v1/chat/run',
    headers={'Authorization': 'Bearer ' + KEY, 'Content-Type': 'application/json; charset=utf-8'},
    json={'agent_name': 'chronic_care_manager', 'query': '请只回复两个字：成功，不要调用任何工具'},
    stream=True, timeout=100,
)
print('状态码:', r.status_code)
if r.status_code != 200:
    print('响应:', r.text[:300])
    raise SystemExit(1)

events = []
final_parts = []
for line in r.iter_lines(decode_unicode=True):
    if not line or not line.startswith('data:'):
        continue
    try:
        ev = json.loads(line[5:].strip())
    except Exception:
        continue
    events.append(ev.get('type'))
    if ev.get('type') == 'final_answer':
        final_parts.append(ev.get('content') or '')
    if time.time() - t0 > 95:
        print('超时保护触发')
        break

elapsed = time.time() - t0
joined = ''.join(final_parts)
dist = dict(Counter(events))
print(f'耗时 {elapsed:.1f}s, 事件总数 {len(events)}')
print('事件分布:', dist)
print(f'final_answer 事件数: {dist.get("final_answer", 0)}（>1 即增量协议实锤）')
print(f'拼接结果({len(joined)}字): {joined[:120]}')
Path(__file__).parent.joinpath('chat_run_python_probe.txt').write_text(
    f'时间: {time.strftime("%Y-%m-%d %H:%M:%S")}\n耗时: {elapsed:.1f}s\n事件分布: {dist}\n拼接结果: {joined}\n',
    encoding='utf-8')
