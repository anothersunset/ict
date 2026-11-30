# -*- coding: utf-8 -*-
"""
完全串行评估队列：等当前 r2(id23) 完成 → 依次 重建r1(set5) → r3(set7) → r4(set8)，一次只跑一个。
运行： python eval_serial.py   （超时 150 分钟）
"""
import os
import json
import sys
import time
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from platform_uploader import login, BASE

LOG = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2]) / "experiment_ingest/runs/eval_serial.log"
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
    deadline = time.time() + 150 * 60

    def all_tasks():
        r = s.get(BASE + '/api/agent-evaluations?page=1&page_size=40', timeout=30)
        d = r.json()
        return {t['agent_evaluation_id']: t for t in (d.get('data') or [])}

    def wait_eval(eval_id, tag):
        while time.time() < deadline:
            st = all_tasks().get(eval_id, {})
            log(f"  {tag} id={eval_id}: {st.get('status')} {st.get('progress_done')}/{st.get('progress_total')} score={st.get('score_overall')}")
            if st.get('status') in ('COMPLETED', 'FAILED'):
                return st.get('status'), st.get('score_overall')
            time.sleep(60)
        return 'TIMEOUT', None

    # 阶段 0：等当前 r2(id23) 完成
    log("阶段 0：等待 r2(id23) 完成")
    st, score = wait_eval(23, 'r2')
    log(f"r2 结果: {st} score={score}")

    # 阶段 1-3：串行 重建r1(set5) → r3(set7) → r4(set8)
    results = {'r2': (st, score)}
    for tag, set_id in [('r1-rebuild', 5), ('r3', 7), ('r4', 8)]:
        if time.time() >= deadline:
            log(f"{tag} 超时未跑")
            results[tag] = ('TIMEOUT', None)
            continue
        body = {
            'agent_id': 24, 'agent_version_no': 1, 'evaluation_set_id': set_id, 'judge_model_id': 14,
            'evaluator_config': {'language': 'zh', 'evaluator_ids': [5, 2, 1], 'field_mappings': FIELD_MAPPINGS}
        }
        r = s.post(BASE + '/api/agent-evaluations', json=body, timeout=60)
        d = r.json().get('data', {})
        eval_id = d.get('agent_evaluation_id')
        log(f"创建 {tag} 任务 id={eval_id}")
        st, score = wait_eval(eval_id, tag)
        log(f"{tag} 结果: {st} score={score}")
        results[tag] = (st, score)

    log("=== 全部完成 === " + json.dumps(results, ensure_ascii=False))
    print("SERIAL-DONE", results)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
