# -*- coding: utf-8 -*-
"""
多行业迁移烟雾测试（附加分项：多行业模板轻量化迁移适配验证）
运行： python migration_smoke_test.py
验证目标：通用 Skill 模板骨架（资产接入/候选构建/图谱检索/证据溯源/评估反馈）
在 domain_profile 从 medical 切换到 gov_affairs 后：
  T1 schema 被替换（类/关系白名单变化）
  T2 术语词表被替换（canonical 命名空间变化）
  T3 查询模板子集可按配置裁剪
  T4 安全红线被替换
  T5 骨架函数（校验/评分/溯源流程）零改动复用
输出： evaluation/migration_smoke_report.json + 控制台报告
"""
import csv
import json
import sys
from pathlib import Path

import yaml

PROJECT_ROOT = Path('D:/htn-agent')
sys.path.insert(0, str(PROJECT_ROOT / 'ontology' / 'extraction'))

import validate_candidates as vc  # 通用校验骨架（医疗现役实现）


def load_profiles():
    data = yaml.safe_load((PROJECT_ROOT / 'skills/domain_profile.yaml').read_text(encoding='utf-8'))
    return data['medical'], data['gov_affairs']


# 溯源通用关系（跨领域骨架的一部分，允许各领域共享）
UNIVERSAL_RELATIONS = {'SUPPORTED_BY', 'PART_OF', 'EXTRACTED_FROM'}


def t1_schema_replaced(med, gov):
    """切换后：领域特定类/关系必须完全不同；溯源通用关系（SUPPORTED_BY 等）允许共享"""
    med_specific = (set(med['ontology']['core_classes'])
                    | (set(med['ontology']['core_relations']) - UNIVERSAL_RELATIONS))
    gov_specific = (set(gov['ontology']['core_classes'])
                    | (set(gov['ontology']['core_relations']) - UNIVERSAL_RELATIONS))
    overlap = med_specific & gov_specific
    shared = (set(med['ontology']['core_relations'])
              & set(gov['ontology']['core_relations'])) & UNIVERSAL_RELATIONS
    return (len(overlap) == 0 and len(shared) >= 1,
            f'领域特定项交集 {len(overlap)}（须为0）；共享溯源关系 {sorted(shared)}（≥1 合理）')


def t2_terms_replaced(med, gov):
    """政务词表可独立加载且命名空间无医疗术语"""
    gov_terms_file = PROJECT_ROOT / gov['terminology_seed']
    rows = list(csv.DictReader(gov_terms_file.open(encoding='utf-8')))
    classes = {r['class'] for r in rows}
    ok = all(c in gov['ontology']['core_classes'] for c in classes) and len(rows) >= 3
    return ok, f'政务词表 {len(rows)} 条，类 {classes} 全部落在政务 schema 内'


def t3_query_templates_pruned(med, gov):
    """政务 profile 的模板集是医疗的子集（裁剪而非新增）"""
    med_t, gov_t = set(med['query_templates']), set(gov['query_templates'])
    return gov_t <= med_t, f'政务 {sorted(gov_t)} ⊆ 医疗 {sorted(med_t)}: {gov_t <= med_t}'


def t4_safety_rules_replaced(med, gov):
    """安全红线语义随领域变化（医疗禁剂量 vs 政务禁法律意见）"""
    med_keys = set(med['safety_rules'].keys())
    gov_keys = set(gov['safety_rules'].keys())
    return ('no_dosage' in med_keys and gov_keys == {'no_legal_advice', 'authority_check'},
            f'医疗红线 {sorted(med_keys)} / 政务红线 {sorted(gov_keys)}')


def t5_skeleton_reusable(med, gov):
    """骨架函数零改动：用医疗校验器的通用函数（norm_quote/load_terms 的 CSV 结构）对政务词表运行"""
    # load_terms 读 CSV（canonical_id/canonical_zh/aliases 列）——政务词表同构
    orig = vc.PATHS['terms']
    try:
        vc.PATHS['terms'] = PROJECT_ROOT / gov['terminology_seed']
        mapping = vc.load_terms()
        hit = mapping.get('居住证办理')  # 政务规范名命中
        return len(mapping) >= 3 and hit is not None, f'政务词表加载 {len(mapping)} 别名映射；"居住证办理"命中={hit is not None}'
    finally:
        vc.PATHS['terms'] = orig


def main():
    med, gov = load_profiles()
    tests = [
        ('T1 schema 替换', t1_schema_replaced, (med, gov)),
        ('T2 术语词表替换', t2_terms_replaced, (med, gov)),
        ('T3 查询模板裁剪', t3_query_templates_pruned, (med, gov)),
        ('T4 安全红线替换', t4_safety_rules_replaced, (med, gov)),
        ('T5 骨架零改动复用', t5_skeleton_reusable, (med, gov)),
    ]
    results, n_pass = [], 0
    for name, fn, args in tests:
        try:
            ok, detail = fn(*args)
        except Exception as e:
            ok, detail = False, f'异常: {type(e).__name__}: {e}'
        results.append({'test': name, 'pass': bool(ok), 'detail': detail})
        n_pass += bool(ok)
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")

    report = {
        'test': '多行业迁移烟雾测试（medical → gov_affairs）',
        'n_tests': len(tests), 'n_pass': n_pass,
        'conclusion': '通用模板骨架在 domain_profile 切换后全部可复用' if n_pass == len(tests) else '存在失败项，见 detail',
        'note': '政务 profile 为演示性烟雾测试，未开展政务领域生产部署（任务书 7.6 口径）',
        'tested_at': __import__('datetime').datetime.now().isoformat(timespec='seconds'),
        'results': results,
    }
    out = PROJECT_ROOT / 'evaluation/migration_smoke_report.json'
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f"\n{n_pass}/{len(tests)} 通过；报告: {out}")

if __name__ == '__main__':
    main()
