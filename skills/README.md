# Skill 仓库索引

| 包 | 类型 | 用途 |
| --- | --- | --- |
| [bp_record_review](medical/bp_record_review/SKILL.md) | 领域·医疗 | 血压记录整理（领域） |
| [health_graph_retrieval](medical/health_graph_retrieval/SKILL.md) | 领域·医疗 | 健康图谱检索（领域） |
| [guideline_evidence_search](medical/guideline_evidence_search/SKILL.md) | 领域·医疗 | 指南原文检索（领域） |
| [evidence_consistency_check](medical/evidence_consistency_check/SKILL.md) | 领域·医疗 | 证据一致性核验（领域） |
| [health_plan_draft](medical/health_plan_draft/SKILL.md) | 领域·医疗 | 管理计划草案（领域） |
| [generic_asset_ingestion](generic/generic_asset_ingestion/SKILL.md) | 通用模板 | 通用·资产接入登记 |
| [generic_ontology_candidate_builder](generic/generic_ontology_candidate_builder/SKILL.md) | 通用模板 | 通用·本体候选构建 |
| [generic_graph_multihop_retrieval](generic/generic_graph_multihop_retrieval/SKILL.md) | 通用模板 | 通用·图谱多跳检索 |
| [generic_evidence_trace](generic/generic_evidence_trace/SKILL.md) | 通用模板 | 通用·证据溯源 |
| [generic_workflow_eval_feedback](generic/generic_workflow_eval_feedback/SKILL.md) | 通用模板 | 通用·工作流评估反馈 |

迁移说明：通用模板通过 domain_profile.yaml 注入领域 schema/词表/安全规则；
医疗领域 Skill 不直接复用，迁移时通过新领域适配器实现（任务书 7.6）。