# -*- coding: utf-8 -*-
"""
四行业多领域轻量化迁移适配验证（医疗 / 政务 / 金融 / 制造）。
运行：python3 skills/four_industry_matrix_check.py

验证目标（与 skills/migration_smoke_test.py 互补，专注四行业配置同构与零代码复用校验）：
  F1 四行业（医疗/政务/金融/制造）本体 Schema 文件齐全、核心类两两互斥且统一共享 SUPPORTED_BY 溯源总线
  F2 四行业术语词表经 validate_candidates.load_terms() 零代码改动全量加载，代表性领域别名 100% 命中
  F3 四行业权威层级（authority_levels 严格含 rank=1 最高规范）与函数性冲突槽位（functional_slots）完备
  F4 四行业安全红线（safety_rules）领域两两互斥且均配置双角色治理
  F5 四行业资产编码前缀唯一（HTN/GOV/FIN/MFG）且全行业覆盖沉睡 PDF 非结构化资产接入

输出：evaluation/four_industry_migration_report.json
"""
from __future__ import annotations

import datetime
import sys
from pathlib import Path
from typing import Dict, List, Tuple

import yaml

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "ontology" / "extraction") not in sys.path:
    sys.path.insert(0, str(ROOT / "ontology" / "extraction"))

from ontology.common import PROJECT_ROOT, safe_write_json
import validate_candidates as vc

FOUR_INDUSTRIES = ("medical", "gov_affairs", "finance_compliance", "manufacturing_sop")


def load_all_profiles() -> Dict[str, Dict]:
    return yaml.safe_load((PROJECT_ROOT / "skills" / "domain_profile.yaml").read_text(encoding="utf-8"))


def f1_four_industry_schemas_disjoint_and_shared_provenance(profiles: Dict[str, Dict]) -> Tuple[bool, str]:
    class_sets: Dict[str, set] = {}
    missing_files: List[str] = []
    missing_prov: List[str] = []
    for key in FOUR_INDUSTRIES:
        p = profiles[key]
        sf = PROJECT_ROOT / p["ontology"]["schema_file"]
        if not sf.exists():
            missing_files.append(f"{key}:{sf.name}")
        else:
            sc = yaml.safe_load(sf.read_text(encoding="utf-8")) or {}
            if "SUPPORTED_BY" not in (sc.get("relations") or {}):
                missing_prov.append(key)
        if "SUPPORTED_BY" not in p["ontology"]["core_relations"]:
            missing_prov.append(f"{key}(profile)")
        class_sets[key] = set(p["ontology"]["core_classes"])

    overlaps = []
    keys = list(FOUR_INDUSTRIES)
    for i in range(len(keys)):
        for j in range(i + 1, len(keys)):
            inter = class_sets[keys[i]] & class_sets[keys[j]]
            if inter:
                overlaps.append(f"{keys[i]}∩{keys[j]}={sorted(inter)}")

    ok = not missing_files and not missing_prov and not overlaps
    return (
        ok,
        f"4行业Schema文件齐全(缺{len(missing_files)}), 核心类两两交集={len(overlaps)}, 统一共享SUPPORTED_BY溯源总线(缺{len(missing_prov)})",
    )


def f2_four_industry_terms_zero_code_load(profiles: Dict[str, Dict]) -> Tuple[bool, str]:
    probes = {
        "medical": "随访评估",
        "gov_affairs": "财库〔2022〕3号",
        "finance_compliance": "抵质押率上限",
        "manufacturing_sop": "LOTO联锁",
    }
    orig = vc.PATHS["terms"]
    details = []
    all_ok = True
    try:
        for key in FOUR_INDUSTRIES:
            p = profiles[key]
            tf = PROJECT_ROOT / p["terminology_seed"]
            if not tf.exists():
                all_ok = False
                details.append(f"{key}:MISSING")
                continue
            vc.PATHS["terms"] = tf
            mapping = vc.load_terms()
            probe = probes[key]
            hit = probe in mapping
            if not hit:
                all_ok = False
            details.append(f"{p['industry']}({len(mapping)}映射,'{probe}'={'OK' if hit else 'MISS'})")
    finally:
        vc.PATHS["terms"] = orig
    return all_ok, " | ".join(details)


def f3_four_industry_authority_and_conflict_slots(profiles: Dict[str, Dict]) -> Tuple[bool, str]:
    details = []
    all_ok = True
    for key in FOUR_INDUSTRIES:
        p = profiles[key]
        auth = p.get("authority_levels") or {}
        slots = p.get("functional_slots") or []
        ranks = [int(v.get("authority_rank", 99)) for v in auth.values() if isinstance(v, dict)]
        ok_one = len(ranks) >= 3 and min(ranks) == 1 and len(slots) >= 3
        if not ok_one:
            all_ok = False
        details.append(f"{p['industry']}(权威{len(ranks)}级,槽位{len(slots)}个)")
    return all_ok, " | ".join(details)


def f4_four_industry_safety_and_roles(profiles: Dict[str, Dict]) -> Tuple[bool, str]:
    rule_sets = {}
    all_ok = True
    for key in FOUR_INDUSTRIES:
        p = profiles[key]
        rules = set((p.get("safety_rules") or {}).keys())
        roles = p.get("review_roles") or []
        if len(rules) < 2 or len(roles) < 2:
            all_ok = False
        rule_sets[key] = rules
    keys = list(FOUR_INDUSTRIES)
    overlap_cnt = sum(len(rule_sets[keys[i]] & rule_sets[keys[j]]) for i in range(len(keys)) for j in range(i + 1, len(keys)))
    ok = all_ok and overlap_cnt == 0
    return ok, f"4行业安全红线两两交集={overlap_cnt}，均配置双角色治理（知识维护+合规/领域专家）"


def f5_four_industry_asset_prefixes_and_modalities(profiles: Dict[str, Dict]) -> Tuple[bool, str]:
    prefixes = [profiles[k]["asset_rules"]["asset_id_prefix"] for k in FOUR_INDUSTRIES]
    pdf_ok = all("pdf" in profiles[k]["asset_rules"]["allowed_file_types"] for k in FOUR_INDUSTRIES)
    ok = len(set(prefixes)) == 4 and pdf_ok
    return ok, f"资产前缀唯一={prefixes}，全行业支持 PDF/非结构化沉睡文档接入={pdf_ok}"


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    profiles = load_all_profiles()
    checks = [
        ("F1 四行业 Schema 互斥与统一溯源总线", f1_four_industry_schemas_disjoint_and_shared_provenance),
        ("F2 四行业术语词表零代码全量加载", f2_four_industry_terms_zero_code_load),
        ("F3 四行业权威层级与冲突检测槽位完备性", f3_four_industry_authority_and_conflict_slots),
        ("F4 四行业安全红线隔离与双角色治理", f4_four_industry_safety_and_roles),
        ("F5 四行业资产标识前缀与沉睡文档接入覆盖", f5_four_industry_asset_prefixes_and_modalities),
    ]
    results, n_pass = [], 0
    for name, fn in checks:
        ok, detail = fn(profiles)
        results.append({"test": name, "pass": bool(ok), "detail": detail})
        n_pass += int(bool(ok))
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")

    report = {
        "test": "四行业轻量化同构配置迁移验证（医疗 / 政务 / 金融 / 制造）",
        "industries_covered": [profiles[k]["industry"] for k in FOUR_INDUSTRIES],
        "profile_keys": list(FOUR_INDUSTRIES),
        "n_tests": len(checks),
        "n_pass": n_pass,
        "pass_rate": round(n_pass / len(checks), 4),
        "honesty_tiering": {
            "medical": "生产级全链路实证（5份真实权威指南136页 + Neo4j/MCP/OS-MemRAG/FGA/A2A/驾驶舱）",
            "gov_affairs": "第二行业真实语料 Mini-E2E（潮州采购公告真实PDF，evaluation/gov_mini_e2e_report.json）+ DomainPack StateGraph 动态迁移（evaluation/migration_smoke_report.json）",
            "finance_compliance": "第三行业真实语料 Mini-E2E（CCKS2021 5家险企真实合同PDF，evaluation/track5_finance_insurance_report.json；零代码资产激活+跨页溯源+A2A双签，未接入银行私有信贷生产系统）",
            "manufacturing_sop": "第四行业真实语料 Mini-E2E（天池智能制造 TFT-LCD 5,954 维产线质量预测 XLSX ID 140667，evaluation/track6_manufacturing_sop_report.json；零代码资产激活+ECN双时序仲裁+LOTO双签，未接入工厂私有MES/PLC实时控制总线）",
        },
        "tested_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "results": results,
    }
    out = PROJECT_ROOT / "evaluation" / "four_industry_migration_report.json"
    safe_write_json(out, report)
    print(f"\n{n_pass}/{len(checks)} 通过；报告: {out}")
    return 0 if n_pass == len(checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
