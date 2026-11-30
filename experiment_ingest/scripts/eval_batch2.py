# -*- coding: utf-8 -*-
"""
评估批次 2 自动化：等 r1(id19)/r2(id23) 完成 → 自动创建 r3(set7)/r4(set8) → 退出。
运行： python eval_batch2.py   （platform_uploader 登录，轮询 60s，超时 90 分钟）
"""
import os
from pathlib import Path
import sys
import time

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from platform_uploader import login, BASE

LOG = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2]) / "experiment_ingest/runs/eval_batch2.log"


def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def main():
    s = login()
    deadline = time.time() + 90 * 60

    def status(ids):
        r = s.get(BASE + '/api/agent-evaluations?page=1&page_size=30', timeout=30)
        d = r.json()
        arr = d.get('data', d.get('items', []))
        return {t['agent_evaluation_id']: (t['status'], t['evaluation_set_name'], t.get('score_overall')) for t in arr}

    while time.time() < deadline:
        st = status([19, 23])
        s19, s23 = st.get(19, ('?', '?', None)), st.get(23, ('?', '?', None))
        log(f"r1={s19[0]}({s19[1]}) r2={s23[0]}({s23[1]})")
        if s19[0] in ('COMPLETED', 'FAILED') and s23[0] in ('COMPLETED', 'FAILED'):
            break
        time.sleep(60)
    else:
        log("超时退出"); sys.exit(2)

    log("批次 1 完成，创建批次 2（r3=set7, r4=set8）")
    new_ids = []
    for set_id in [7, 8]:
        body = {
            'agent_id': 24, 'agent_version_no': 1, 'evaluation_set_id': set_id, 'judge_model_id': 14,
            'evaluator_config': {'language': 'zh', 'evaluator_ids': [5, 2, 1], 'field_mappings': {
                '1': {'query': 'case.inputs.query', 'actual': 'agent_output', 'expected': 'case.label.answer'},
                '2': {'query': 'case.inputs.query', 'actual': 'agent_output', 'expected': 'case.label.answer'},
                '5': {'query': 'case.inputs.query', 'actual': 'agent_output'}}}
        }
        r = s.post(BASE + '/api/agent-evaluations', json=body, timeout=60)
        d = r.json().get('data', {})
        new_ids.append(d.get('agent_evaluation_id'))
        log(f"set{set_id} -> 任务 id={d.get('agent_evaluation_id')} ({d.get('status')})")
        time.sleep(2)

    # 等批次 2 完成
    while time.time() < deadline:
        st = status(new_ids)
        states = [st.get(i, ('?',))[0] for i in new_ids]
        log(f"r3/r4 状态: {states}")
        if all(x in ('COMPLETED', 'FAILED') for x in states):
            log("批次 2 完成")
            for i in new_ids:
                t = st.get(i, ('?', '?', None))
                log(f"任务 {i}: {t[0]} set={t[1]} score={t[2]}")
            break
        time.sleep(60)
    print("BATCH-DONE", new_ids)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
