# 外部公开医疗评测基准仓库（Zero-Leakage 5-Way Vault）

- **随机种子**：`20261203`
- **生成时间**：`2026-12-04T05:39:55Z`
- **目录策略**：原始压缩包（`raw/`）与切分后数据集（`splits/`）已纳入 `.gitignore`，本说明与 [vault_manifest.json](vault_manifest.json) 留仓跟踪 SHA-256 与规模台账。

## 防泄漏数据访问铁律

1. **`train_batch_1` → `train_batch_2` → `train_batch_3`**：严格按批次顺序解锁用于轻量模型训练与词表/阈值归纳。
2. **`val`**：每轮仅查看整体指标（Accuracy/Macro-F1/Recall/错漏率），**严禁人工或脚本读取样本正文并针对性抄写规则**。
3. **`heldout_test`**：全程 SHA-256 封存，留到封版前只执行**唯一一次**最终泛化评测。

## 数据集与五分切分台账

| 数据集 Key | 任务方向 | 总样本 | Batch 1 | Batch 2 | Batch 3 | Val | Held-out Test |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `kuake_qic` | `medical_query_intent_classification` | 8886 | 1848 | 1848 | 1848 | 1387 | 1955 |
| `chip_cdn` | `clinical_diagnosis_terminology_normalization` | 8000 | 1600 | 1600 | 1600 | 1200 | 2000 |
| `kuake_qtr` | `query_title_retrieval_relevance` | 27087 | 6447 | 6446 | 6446 | 4835 | 2913 |
| `kuake_qqr` | `query_query_semantic_equivalence` | 16600 | 4000 | 4000 | 4000 | 3000 | 1600 |
| `cmeie_v2` | `medical_relation_spo_extraction` | 17924 | 3824 | 3824 | 3823 | 2868 | 3585 |
| `cmeee_v2` | `medical_named_entity_recognition` | 20000 | 4000 | 4000 | 4000 | 3000 | 5000 |
| `text2dt` | `clinical_guideline_decision_tree_extraction` | 400 | 80 | 80 | 80 | 60 | 100 |
| `imcs_v2_dac` | `dialogue_act_and_symptom_intent` | 3305 | 659 | 659 | 659 | 495 | 833 |
| `cn_diabetes_qc` | `diabetes_question_intent_classification` | 7000 | 1600 | 1600 | 1600 | 1200 | 1000 |
| `cmdd_lab_ocr` | `real_medical_lab_sheet_ocr_table_structure` | 238 | 50 | 49 | 49 | 38 | 52 |
| `chronic_patients_20k` | `chronic_disease_physiological_table_and_anomaly_audit` | 20000 | 4000 | 4000 | 4000 | 4000 | 4000 |
| `cardio_bp_70k` | `cardiovascular_bp_lipid_glucose_anomaly_and_crisis_audit` | 70000 | 14000 | 14000 | 14000 | 14000 | 14000 |
| `ccks2021_insurance_pdf` | `real_insurance_pdf_low_resource_hierarchy_and_clause_ie` | 101 | 15 | 14 | 14 | 11 | 47 |
| `tianchi_mfg_quality` | `tft_lcd_multi_station_manufacturing_quality_and_anomaly` | 1064 | 204 | 204 | 204 | 153 | 299 |

## 校验命令

```bash
python3 scripts/prepare_external_benchmark_vault.py --verify-vault
```
