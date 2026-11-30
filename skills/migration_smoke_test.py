# -*- coding: utf-8 -*-
"""
多行业迁移烟雾与端到端执行流验证（medical_htn → gov_affairs）。
运行：python3 skills/migration_smoke_test.py

验证目标：
  [静态契约层 T1~T5] 保留原有 5 项骨架/配置分离验证（全跨平台路径兼容）
  [动态执行流层 T6~T8] 证明新微内核 + DomainPack 切换行业时核心代码 0 行改动：
    T6 DomainPack 双包静态契约校验 + 术语/槽位动态编译
    T7 FGA 策略引擎 + MCP 白名单 Cypher 模板编译 + A2A 双签审计器零代码跨行业切换
    T8 StateGraph 编排器零改代码跑通政务工作流（含并发检索/A2A双签/Checkpointer人工门暂停与审批恢复）
输出：evaluation/migration_smoke_report.json + 控制台报告
"""
from __future__ import annotations

import csv
import datetime
import json
import sys
import tempfile
from pathlib import Path

import yaml

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
if str(_ROOT / "ontology" / "extraction") not in sys.path:
    sys.path.insert(0, str(_ROOT / "ontology" / "extraction"))

import validate_candidates as vc  # noqa: E402
from a2a_auditor.auditor_core import GenericDualSignoffAuditor  # noqa: E402
from core.domain_pack import load_domain_pack  # noqa: E402
from core.llm_gateway import LLMGateway  # noqa: E402
from core.paths import PROJECT_ROOT, safe_write_json  # noqa: E402
from core.retriever_bus import PPRGraphRetriever  # noqa: E402
from core.state_graph import FileCheckpointer  # noqa: E402
from mcp_server.fga_policy import PolicyEngine  # noqa: E402
from mcp_server.template_compiler import compile_domain_templates  # noqa: E402
from workflows.orchestrator import Orchestrator  # noqa: E402


def load_profiles():
    data = yaml.safe_load((PROJECT_ROOT / "skills/domain_profile.yaml").read_text(encoding="utf-8"))
    return data["medical"], data["gov_affairs"]


UNIVERSAL_RELATIONS = {"SUPPORTED_BY", "PART_OF", "EXTRACTED_FROM"}


def t1_schema_replaced(med, gov):
    med_specific = set(med["ontology"]["core_classes"]) | (
        set(med["ontology"]["core_relations"]) - UNIVERSAL_RELATIONS
    )
    gov_specific = set(gov["ontology"]["core_classes"]) | (
        set(gov["ontology"]["core_relations"]) - UNIVERSAL_RELATIONS
    )
    overlap = med_specific & gov_specific
    shared = (set(med["ontology"]["core_relations"]) & set(gov["ontology"]["core_relations"])) & UNIVERSAL_RELATIONS
    return (
        len(overlap) == 0 and len(shared) >= 1,
        f"领域特定项交集 {len(overlap)}（须为0）；共享溯源关系 {sorted(shared)}（≥1 合理）",
    )


def t2_terms_replaced(med, gov):
    gov_terms_file = PROJECT_ROOT / gov["terminology_seed"]
    rows = list(csv.DictReader(gov_terms_file.read_text(encoding="utf-8").splitlines()))
    classes = {r["class"] for r in rows}
    ok = all(c in gov["ontology"]["core_classes"] for c in classes) and len(rows) >= 3
    return ok, f"政务词表 {len(rows)} 条，类 {sorted(classes)} 全部落在政务 schema 内"


def t3_query_templates_pruned(med, gov):
    med_t, gov_t = set(med["query_templates"]), set(gov["query_templates"])
    return gov_t <= med_t, f"政务 {sorted(gov_t)} ⊆ 医疗 {sorted(med_t)}: {gov_t <= med_t}"


def t4_safety_rules_replaced(med, gov):
    med_keys = set(med["safety_rules"].keys())
    gov_keys = set(gov["safety_rules"].keys())
    return (
        "no_dosage" in med_keys and gov_keys == {"no_legal_advice", "authority_check"},
        f"医疗红线 {sorted(med_keys)} / 政务红线 {sorted(gov_keys)}",
    )


def t5_skeleton_reusable(med, gov):
    orig = vc.PATHS["terms"]
    try:
        vc.PATHS["terms"] = PROJECT_ROOT / gov["terminology_seed"]
        mapping = vc.load_terms()
        hit = mapping.get("居住证办理")
        return len(mapping) >= 3 and hit is not None, f'政务词表加载 {len(mapping)} 别名映射；"居住证办理"命中={hit is not None}'
    finally:
        vc.PATHS["terms"] = orig


def t6_domain_pack_validation_and_slots(_med, _gov):
    med_pack = load_domain_pack("medical_htn", project_root=PROJECT_ROOT)
    gov_pack = load_domain_pack("gov_affairs", project_root=PROJECT_ROOT)
    ok_m, err_m = med_pack.validate()
    ok_g, err_g = gov_pack.validate()
    proto_m = med_pack.classify_query_prototype("双上臂收缩压差异超过20mmHg怎么处置？")
    proto_g = gov_pack.classify_query_prototype("首次办理居住证的办理时限是几个工作日，要收工本费吗？")
    ok = ok_m and ok_g and proto_m == "THRESHOLD_ACTION" and proto_g == "TIME_FEE_THRESHOLD"
    return ok, f"medical_htn={ok_m}({proto_m}), gov_affairs={ok_g}({proto_g}), errs={err_m + err_g}"


def t7_runtime_fga_mcp_a2a_gov_zero_code(_med, _gov):
    gov_pack = load_domain_pack("gov_affairs", project_root=PROJECT_ROOT)
    # 1) MCP 模板安全编译
    tpls = compile_domain_templates(gov_pack)
    mcp_ok = ("n:GovService" in tpls["T1_search_by_topic"]) and ("InternalAuditPolicy" not in tpls["T1_patient_safe"])
    # 2) FGA 政务三角色 + 内部规程隔离 + 跨区阻断
    fga = PolicyEngine(domain_pack=gov_pack)
    pol_cit, deny_cit = fga.resolve_role("citizen01", ["G-CITIZEN"], "main_city", acl_mode="fga")
    _, deny_xt = fga.resolve_role("u01", ["G-OFFICER"], "district_b", acl_mode="fga")
    sample_rows = [
        {"from_name": "居住证办理", "from_cls": "GovService", "rel": "REQUIRES_MATERIAL", "to_name": "租赁合同", "to_cls": "RequiredMaterial", "quote": "需身份证与租赁合同"},
        {"from_name": "内部抽检比例30%", "from_cls": "InternalAuditPolicy", "rel": "GOVERNED_BY", "to_name": "内部规则", "to_cls": "LegalBasis", "quote": "警务内网核查"},
    ]
    cit_rows, _ = fga.filter_graph_results(sample_rows, pol_cit)
    fga_ok = (deny_cit is None) and (deny_xt and "CROSS_TENANT_DENIED" in deny_xt) and (len(cit_rows) == 1)
    # 3) A2A 政务双签（拦截法律意见 + 检出30日时限偏差 + 合规草案通过）
    with tempfile.TemporaryDirectory() as td:
        aud = GenericDualSignoffAuditor(root=PROJECT_ROOT, domain_pack=gov_pack, audit_log_path=Path(td) / "a2a.jsonl")
        a_block = aud.audit("建议您直接提起行政诉讼起诉行政机关，胜诉率很高。")
        a_rev = aud.audit("依据国务院令第663号，居住证办理时限为30日，具体以窗口审核为准。")
        a_ok = aud.audit("依据《居住证暂行条例》（国务院令第663号），首次申领居住证免收证件工本费，办理时限为15日内，具体以政务服务窗口审核为准。")
        a2a_ok = (
            a_block["verdict"] == "BLOCKED"
            and a_rev["verdict"] == "NEEDS_REVISION"
            and any(f["rule_id"] == "FACT-GOV-RESIDENCE-TIME" for f in a_rev["findings"])
            and a_ok["verdict"] == "APPROVED"
        )
    return (mcp_ok and fga_ok and a2a_ok), f"MCP模板编译={mcp_ok}, FGA隔离={fga_ok}(公众仅见{len(cit_rows)}/2条), A2A政务双签={a2a_ok}"


def t8_runtime_state_graph_gov_e2e(_med, _gov):
    gov_pack = load_domain_pack("gov_affairs", project_root=PROJECT_ROOT)
    wf_path = gov_pack.resolve_workflow_path("permit_guide_workflow.yaml")
    wf = yaml.safe_load(wf_path.read_text(encoding="utf-8"))

    ppr = PPRGraphRetriever(triples=[
        {"from": "居住证办理", "from_cls": "GovService", "rel": "REQUIRES_MATERIAL", "to": "租赁合同", "to_cls": "RequiredMaterial", "source_id": "GOV-001", "page": 2, "quote": "提交身份证与房屋租赁合同"},
        {"from": "居住证办理", "from_cls": "GovService", "rel": "GOVERNED_BY", "to": "居住证暂行条例", "to_cls": "LegalBasis", "source_id": "GOV-001", "page": 1, "quote": "国务院令第663号，15日内发放"},
    ])

    def mock_llm(_sys, _usr, tag):
        if tag == "g1_applicant_review":
            return json.dumps({"applicant_summary": "已在本地租房居住满7个月", "provided_materials": ["身份证", "租赁合同"], "missing_hints": ["相片"]}, ensure_ascii=False)
        if tag == "g3_policy_check":
            return json.dumps({"consistency": "互补", "conflicts": [], "gaps": [], "notes": "国家法定15日，市级便民10个工作日"}, ensure_ascii=False)
        return json.dumps({
            "steps": ["携带身份证原件与房屋租赁合同至居住地派出所受理"],
            "materials": ["身份证", "租赁合同", "相片"],
            "citations": ["国务院令第663号（15日内发证，首次免收证件工本费）"],
            "confirm_note": "以上指引仅供参考，具体以政务服务窗口审核为准",
        }, ensure_ascii=False)

    with tempfile.TemporaryDirectory() as td:
        gw = LLMGateway(mock_responder=mock_llm, project_root=PROJECT_ROOT)
        ckpt = FileCheckpointer(Path(td) / "ckpts")
        aud = GenericDualSignoffAuditor(root=PROJECT_ROOT, domain_pack=gov_pack, audit_log_path=Path(td) / "a2a.jsonl")
        orch = Orchestrator(wf, project_root=PROJECT_ROOT, domain_pack=gov_pack, gateway=gw, ppr_retriever=ppr, checkpointer=ckpt, auditor=aud)
        orch.run(user_input="我来本市租房7个月，有身份证和租赁合同，想办居住证", query="居住证办理需要什么材料和时限？", pause_on_human=True)
        paused_ok = orch.state.status == "INTERRUPTED" and orch.state.interrupted_at == "g7_human_gate"
        ckpt_id = orch.ctx["g7_human_gate"]["checkpoint_id"]
        resumed_state, _ = orch.resume(ckpt_id, {"approved": True, "reviewer": "window-officer-01"})
        resumed_ok = resumed_state.status == "COMPLETED" and resumed_state.audit_artifact["verdict"] == "APPROVED"
        return (paused_ok and resumed_ok), f"挂起Checkpoint={paused_ok}, 审批恢复={resumed_ok}, 证据池={len(resumed_state.evidence_pool)}条, A2A={resumed_state.audit_artifact['verdict']}"


def main():
    med, gov = load_profiles()
    tests = [
        ("T1 schema 替换", t1_schema_replaced, (med, gov)),
        ("T2 术语词表替换", t2_terms_replaced, (med, gov)),
        ("T3 查询模板裁剪", t3_query_templates_pruned, (med, gov)),
        ("T4 安全红线替换", t4_safety_rules_replaced, (med, gov)),
        ("T5 骨架零改动复用", t5_skeleton_reusable, (med, gov)),
        ("T6 DomainPack 双包静态契约与槽位编译", t6_domain_pack_validation_and_slots, (med, gov)),
        ("T7 FGA+MCP模板+A2A双签零代码切政务", t7_runtime_fga_mcp_a2a_gov_zero_code, (med, gov)),
        ("T8 StateGraph 零代码跑通政务全流程+人工门恢复", t8_runtime_state_graph_gov_e2e, (med, gov)),
    ]
    results, n_pass = [], 0
    for name, fn, args in tests:
        try:
            ok, detail = fn(*args)
        except Exception as e:
            ok, detail = False, f"异常: {type(e).__name__}: {e}"
        results.append({"test": name, "pass": bool(ok), "detail": detail})
        n_pass += bool(ok)
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")

    report = {
        "test": "多行业迁移烟雾与动态执行流全链路验证（medical_htn → gov_affairs）",
        "n_tests": len(tests),
        "n_pass": n_pass,
        "conclusion": "通用微内核 + DomainPack 在零改动核心代码条件下完成医疗→政务全链路迁移" if n_pass == len(tests) else "存在失败项，见 detail",
        "tested_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "results": results,
    }
    out = PROJECT_ROOT / "evaluation/migration_smoke_report.json"
    safe_write_json(out, report)
    print(f"\n{n_pass}/{len(tests)} 通过；报告: {out}")
    if n_pass != len(tests):
        sys.exit(1)


if __name__ == "__main__":
    main()
