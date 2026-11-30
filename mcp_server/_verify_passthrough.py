# -*- coding: utf-8 -*-
"""L5 透传链验证脚本：initialize → tools/list → tools/call（带模拟身份）→ 断言。"""
import json
import os
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding='utf-8')
PROJECT_ROOT = Path(os.environ.get('HTN_AGENT_ROOT') or Path(__file__).resolve().parents[1])

import requests

BASE = 'http://localhost:8300/mcp'
s = requests.Session()
s.trust_env = False


def rpc(method, params=None, session_id=None):
    headers = {'Content-Type': 'application/json', 'Accept': 'application/json, text/event-stream'}
    if session_id:
        headers['mcp-session-id'] = session_id
    payload = {'jsonrpc': '2.0', 'id': 1, 'method': method}
    if params is not None:
        payload['params'] = params
    r = s.post(BASE, json=payload, headers=headers, timeout=60)
    sid = r.headers.get('mcp-session-id', session_id)
    # 标准 SSE 解析：按空行分块，块内多个 data: 行拼接（大 JSON 分行）
    text = r.text
    body = None
    if 'data:' in text:
        chunk = []
        for line in text.splitlines() + ['']:
            if line.startswith('data:'):
                chunk.append(line[5:].lstrip())
            elif chunk:
                try:
                    body = json.loads('\n'.join(chunk))
                except Exception:
                    pass
                chunk = []
    else:
        try:
            body = json.loads(text)
        except Exception:
            pass
    return body, sid


# 1. initialize
init, sid = rpc('initialize', {
    'protocolVersion': '2024-11-05',
    'capabilities': {},
    'clientInfo': {'name': 'htn-verify', 'version': '1.0'},
})
print('1) initialize:', 'ok' if init else 'FAIL', '| session:', (sid or '')[:12])

# 1.5 initialized 通知（MCP 协议要求）
if sid:
    s.post(BASE, json={'jsonrpc': '2.0', 'method': 'notifications/initialized'},
           headers={'Content-Type': 'application/json', 'Accept': 'application/json, text/event-stream',
                    'mcp-session-id': sid}, timeout=30)

# 2) tools/list —— 确认透传字段进 schema
lst, _ = rpc('tools/list', {}, sid)
tools = {t['name']: t for t in (lst.get('result', {}).get('tools') or [])}
sg = tools.get('search_graph', {})
schema_props = list((sg.get('inputSchema') or {}).get('properties', {}).keys())
print('2) tools/list:', len(tools), '个工具 | search_graph schema 字段:', schema_props)
has_pt = all(k in schema_props for k in ('user_account', 'user_groups', 'tenant_id'))
print('   透传字段进 schema:', '✅' if has_pt else '❌')

# 3) tools/call 带模拟身份（模拟平台注入）
call, _ = rpc('tools/call', {
    'name': 'search_graph',
    'arguments': {
        'topic': '血压',
        'user_account': 'nurse01@htn-demo.com',
        'user_groups': ['Default Group', '骨科护理组'],
        'tenant_id': 'tenant_huakang',
    },
}, sid)
content = call.get('result', {}).get('content', [])
text = content[0].get('text', '') if content else ''
d = json.loads(text) if text else {}
print('3) tools/call: n_results =', d.get('n_results'), '| error =', d.get('error'))
ci = d.get('caller_identity', {})
print('   caller_identity 回显:', json.dumps(ci, ensure_ascii=False))
ok_echo = ci.get('user_account') == 'nurse01@htn-demo.com' and '骨科护理组' in ci.get('user_groups', [])
print('   身份回显正确:', '✅' if ok_echo else '❌')

# 4) 审计日志落盘
log = (PROJECT_ROOT / 'mcp_server/audit_log.jsonl').read_text(encoding='utf-8').strip().splitlines()
last = json.loads(log[-1]) if log else {}
print('4) 审计日志:', len(log), '行 | 最后一条 tool =', last.get('tool'), '| user =', last.get('user_account'))
