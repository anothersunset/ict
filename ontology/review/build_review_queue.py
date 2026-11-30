# -*- coding: utf-8 -*-
"""
审核队列生成器 v0（任务书 6.1 第 6 步、6.7 第 6 步、ONT-04）
运行： python build_review_queue.py
输入： ontology/extraction/validated_candidates.jsonl
输出： ontology/review/ 下 review_queue.csv（人工审核用，Excel/WPS 可直接打开）、
       review_queue.jsonl（机器可读）、blocked_candidates.jsonl（拦截台账）、review_queue_report.json
评分排序（任务书 6.7 可解释评分，评分只决定审核顺序，不替代审核入库闸门）：
  Score = w1×模型置信度 + w2×规则一致性 + w3×证据定位完整度 + w4×跨模态一致性
  v0 权重：w1=0.4 w2=0.3 w3=0.2 w4=0.1（跨模态 v0 仅文本模态恒 1.0；表格/图对齐后启用）
排序：低分先审（低置信/高影响优先）；Recommendation/OrgRequirement 高影响置顶。
审核动作约定：approve=通过 / edit=修改 / reject=拒绝 / defer=暂缓；审核人+理由必填（ONT-04）。
"""
import os
import csv
import datetime
import io
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(os.environ.get("HTN_AGENT_ROOT") or Path(__file__).resolve().parents[2])
PATHS = {
    'in': PROJECT_ROOT / 'ontology/extraction/validated_candidates.jsonl',
    'out_csv': PROJECT_ROOT / 'ontology/review/review_queue.csv',
    'review_jsonl': PROJECT_ROOT / 'ontology/review/review_queue.jsonl',
    'blocked': PROJECT_ROOT / 'ontology/review/blocked_candidates.jsonl',
    'report': PROJECT_ROOT / 'ontology/review/review_queue_report.json',
}
W1, W2, W3, W4 = 0.4, 0.3, 0.2, 0.1
HIGH_IMPACT_KINDS = {'Recommendation', 'OrgRequirement'}

def rule_consistency(row):
    if row['status'] == 'pass':
        return 1.0
    if row['status'] == 'blocked':
        return 0.0
    return max(1.0 - 0.25 * len(row.get('validation_flags', []), ), 0.0)

def evidence_completeness(row):
    score = 0.0
    if (row.get('quote') or '').strip():
        score += 0.5
    if row.get('chunk_id'):
        score += 0.25
    if row.get('page'):
        score += 0.25
    return score

def main():
    rows = [json.loads(l) for l in PATHS['in'].read_text(encoding='utf-8').splitlines() if l.strip()]
    queue, blocked = [], []
    for r in rows:
        score = (W1 * float(r.get('confidence', 0.5))
                 + W2 * rule_consistency(r)
                 + W3 * evidence_completeness(r)
                 + W4 * 1.0)
        r['review_score'] = round(score, 3)
        cls = r.get('cls') or ''
        r['priority'] = 0 if cls in HIGH_IMPACT_KINDS else 1
        if r['status'] == 'blocked':
            blocked.append(r)
        else:
            queue.append(r)
    queue.sort(key=lambda r: (r['priority'], r['review_score']))

    cols = ['priority', 'review_score', 'candidate_id', 'kind', 'cls', 'rel_type', 'name', 'from', 'to',
            'canonical_name', 'condition_note', 'quote', 'chunk_id', 'page', 'section_no',
            'confidence', 'status', 'validation_flags',
            'review_action', 'reviewer', 'review_note']
    # 审核结果合并保留：重新生成队列时，同 candidate_id 的历史审核（approve/edit/reject/defer）
    # 从旧 CSV 继承，避免人工审核被覆盖丢失（ONT-04 审核留痕要求）
    old_reviews = {}
    old_csv = PATHS['out_csv']
    if old_csv.exists():
        for r in csv.DictReader(old_csv.open(encoding='utf-8-sig')):
            act = (r.get('review_action') or '').strip()
            if act:
                old_reviews[r['candidate_id']] = {
                    'review_action': act,
                    'reviewer': r.get('reviewer', ''),
                    'review_note': r.get('review_note', ''),
                }
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=cols, extrasaction='ignore')
    w.writeheader()
    n_inherited = 0
    for r in queue:
        old = old_reviews.get(r['candidate_id'])
        if old:
            r.update(old)
            n_inherited += 1
        w.writerow({c: r.get(c, '') for c in cols})
    PATHS['out_csv'].write_text(buf.getvalue(), encoding='utf-8-sig')  # BOM 便于 Excel 识别中文
    if n_inherited:
        print(f'已继承历史审核 {n_inherited} 条')

    PATHS['review_jsonl'].write_text(
        '\n'.join(json.dumps(r, ensure_ascii=False) for r in queue) + ('\n' if queue else ''),
        encoding='utf-8')
    PATHS['blocked'].write_text(
        '\n'.join(json.dumps(r, ensure_ascii=False) for r in blocked) + ('\n' if blocked else ''),
        encoding='utf-8')
    report = {
        'n_queue': len(queue),
        'n_blocked': len(blocked),
        'n_priority0': sum(1 for r in queue if r['priority'] == 0),
        'generated_at': datetime.datetime.now().isoformat(timespec='seconds'),
    }
    PATHS['report'].write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2))

if __name__ == '__main__':
    sys.exit(main())
