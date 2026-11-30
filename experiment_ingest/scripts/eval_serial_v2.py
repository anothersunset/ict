# -*- coding: utf-8 -*-
"""
E3 评估串行队列 v2（v3 Judge 补丁部署后）：依次创建并等待 r1(set5)→r2(set6)→r3(set7)→r4(set8)。
一次只跑一个任务；每个任务完成即打印分数。超时 240 分钟。
运行： python eval_serial_v2.py
"""
import os
import json
import sys
import time
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from platform_uploader import login, BASE

LOG = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2]) / "experiment_ingest/runs/eval_serial_v2.log"
FIELD_MAPPINGS = {
    '1': {'query': 'case.inputs.query', 'actual': 'agent_output', 'expected': 'case.label.answer'},
    '2': {'query': 'case.inputs.query', 'actual': 'agent_output', 'expected': 'case.label.answer'},
    '5': {'query': 'case.inputs.query', 'actual': 'agent_output'},
}


def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def main():
    s = login()
    deadline = time.time() + 240 * 60
    results = {}
    for tag, set_id in [('r1', 5), ('r2', 6), ('r3', 7), ('r4', 8)]:
        body = {
            'agent_id': 24, 'agent_version_no': 2, 'evaluation_set_id': set_id, 'judge_model_id': 14,
            'evaluator_config': {'language': 'zh', 'evaluator_ids': [5, 2, 1], 'field_mappings': FIELD_MAPPINGS}
        }
        r = s.post(BASE + '/api/agent-evaluations', json=body, timeout=60)
        d = r.json().get('data', {})
        eval_id = d.get('agent_evaluation_id')
        log(f"创建 {tag} 任务 id={eval_id}")
        while time.time() < deadline:
            time.sleep(60)
            rr = s.get(BASE + f'/api/agent-evaluations/{eval_id}', timeout=30)
            t = (rr.json().get('data') or {})
            st = t.get('status')
            log(f"  {tag} id={eval_id}: {st} {t.get('progress_done')}/{t.get('progress_total')} score={t.get('score_overall')}")
            if st in ('COMPLETED', 'FAILED'):
                results[tag] = {'status': st, 'score': t.get('score_overall')}
                break
        if time.time() >= deadline:
            log("总超时退出"); sys.exit(2)

    log("=== 四任务全部完成 === " + json.dumps(results, ensure_ascii=False))
    print("SERIAL-V2-DONE", json.dumps(results, ensure_ascii=False))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
