# -*- coding: utf-8 -*-
"""
Label Studio 审核结果回流脚本（方案 W4 退出条件）
用途：把 Label Studio 导出的审核标注 JSON 回流到 review_queue.csv 的审核列
     （review_action/reviewer/review_note），不触碰其他列（沿用既有"同 candidate_id
     继承历史审核"机制，不覆盖未回流字段）。

用法：
  python labelstudio_reflow.py <labelstudio_export.json> [--dry-run]
  python labelstudio_reflow.py labelstudio_export.json --dry-run   # 只解析报告，不写盘

支持的 LS 导出形态：
  1) 任务+标注导出（list[task]），task.annotations[].result[] 内含审核选择；
  2) 兜底：仅任务无标注时，报告"未发现审核标注"，不写盘。

审核动作映射（LS 标注 → CSV review_action）：
  choices 含 "通过/approve" → approve；含 "修改/edit" → edit；含 "拒绝/reject" → reject；
  若 LS result 里带自由文本（textarea）→ 记入 review_note。
reviewer 取 LS 标注的 completed_by（id 或邮箱，原样记录）。
"""
import csv
import json
import re
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
QUEUE_CSV = HERE / 'review_queue.csv'
AUDIT_LOG = HERE / 'reflow_log.jsonl'

ACTION_MAP = [
    (('通过', 'approve'), 'approve'),
    (('修改', 'edit'), 'edit'),
    (('拒绝', 'reject'), 'reject'),
]


def norm_action(text):
    t = (text or '').lower()
    for keys, act in ACTION_MAP:
        if any(k.lower() in t for k in keys):
            return act
    return None


def extract_cid(*texts):
    """从任意文本里提取 CAND-xxxx 形式的候选 ID。"""
    for t in texts:
        if not t:
            continue
        m = re.search(r'CAND-[A-Za-z0-9\-_]+', str(t))
        if m:
            return m.group(0)
    return None


def parse_export(path):
    """解析 LS 导出 JSON → [(candidate_id, action, reviewer, note)]。"""
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    if isinstance(data, dict):
        data = data.get('tasks') or data.get('items') or [data]
    out, scanned = [], 0
    for task in data:
        scanned += 1
        d = task.get('data', {}) if isinstance(task, dict) else {}
        texts = [json.dumps(d, ensure_ascii=False)]
        anns = task.get('annotations') or task.get('annotations_results') or []
        if not anns:
            # 可能是"仅预测/无标注"导出，跳过
            continue
        for ann in anns:
            reviewer = str(ann.get('completed_by', ann.get('created_by', '')))
            note_parts = []
            action = None
            for r in ann.get('result', []) or []:
                v = r.get('value', {}) or {}
                choices = v.get('choices') or v.get('single_labels') or []
                for c in choices:
                    action = action or norm_action(c)
                ta = v.get('text')
                if ta:
                    note_parts.append(str(ta))
                # 兜底：从 result 结构文本里找动作
                if not action:
                    action = norm_action(json.dumps(v, ensure_ascii=False))
            cid = extract_cid(d.get('meta2'), d.get('meta'), d.get('quote'),
                              json.dumps(d, ensure_ascii=False))
            if cid and action:
                out.append({'candidate_id': cid, 'review_action': action,
                            'reviewer': reviewer,
                            'review_note': ' | '.join(note_parts)[:200]})
    return out, scanned


def reflow(records, dry_run=True):
    """按 candidate_id 更新队列 CSV 的三个审核列；返回变更清单。"""
    by_cid = {r['candidate_id']: r for r in records}
    rows = list(csv.DictReader(QUEUE_CSV.open(encoding='utf-8-sig')))
    changed = []
    for row in rows:
        cid = row.get('candidate_id', '')
        if cid in by_cid and not (row.get('review_action') or '').strip():
            rec = by_cid[cid]
            row['review_action'] = rec['review_action']
            row['reviewer'] = rec['reviewer'] or 'labelstudio'
            row['review_note'] = rec['review_note'] or ('reflow from Label Studio %s'
                                                        % datetime.now().strftime('%Y-%m-%d'))
            changed.append({'candidate_id': cid, 'action': rec['review_action']})
    if not dry_run and changed:
        cols = list(rows[0].keys())
        with QUEUE_CSV.open('w', encoding='utf-8-sig', newline='') as f:
            w = csv.DictWriter(f, fieldnames=cols)
            w.writeheader()
            w.writerows(rows)
        with AUDIT_LOG.open('a', encoding='utf-8') as f:
            f.write(json.dumps({'ts': datetime.now().isoformat(timespec='seconds'),
                                'source': 'labelstudio_reflow',
                                'changed': len(changed)}, ensure_ascii=False) + '\n')
    return changed


def main():
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    dry = '--dry-run' in sys.argv
    if not args:
        print('用法: python labelstudio_reflow.py <labelstudio_export.json> [--dry-run]')
        sys.exit(1)
    records, scanned = parse_export(args[0])
    print('扫描 LS 任务:', scanned, '| 解析出审核记录:', len(records))
    if not records:
        print('未发现审核标注（导出可能不含 annotations）——不写盘。')
        return
    changed = reflow(records, dry_run=dry)
    print(('DRY-RUN ' if dry else '') + '匹配到队列未审核行并回流:', len(changed), '条')
    for c in changed[:10]:
        print(' ', c['candidate_id'], '→', c['action'])


if __name__ == '__main__':
    main()
