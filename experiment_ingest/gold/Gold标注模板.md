# Gold Standard 标注模板（V1.1 方案 3.5 节落地）

> 使用方法：按 `assets_manifest_v1.csv`（人工确认后的最终 40 页）逐页填写对应类型的 Gold 记录。
> 一页一份记录文件或一行记录均可，字段名保持一致，便于后续指标脚本直接读取。
> Gold 是评估参照，不是任何实验组的输出；医学语义由医学背景审核者确认。

## 通用字段（所有类型必填）

| 字段 | 说明 |
| --- | --- |
| asset_id | 与资产清单一致（如 IMG-005S-002） |
| doc_id / page_no | 原文档与 1 基页码 |
| asset_type | text_scan / table / flowchart / infographic / chart |
| sample_origin | real_scanned / synthetic_scan / real_image_page / native_text |
| difficulty / importance | easy·medium·hard / normal·important·high（人工标注，E4 路由要用） |
| annotator / review_status | 标注人代号 / 待复核·已复核·有争议 |
| dispute_note | 分歧点与最终裁定（无则空） |

## 按类型的 Gold 内容字段

### text_scan（扫描文字）
- `gold_text`：人工校对的完整转写（保留标题、段落、数字、单位、脚注、阅读顺序）
- `key_fields`：关键字段清单（术语/数值/单位，供关键字段准确率计算）

### table（表格）
- `gold_cells`：逐单元格内容（JSON：行×列矩阵）
- `gold_structure`：表头、行列数、合并单元格关系、单位、脚注关联
- `key_fields`：核心字段清单（供"核心表格字段准确率≥90%"门槛计算）

### flowchart（流程图）
- `gold_nodes`：节点清单（id、文字、类型：起止/判断/操作）
- `gold_edges`：有向边清单（from、to、条件标签）
- `endpoints`：起点与终点

### infographic / chart（信息图/统计图）
- `gold_facts`：关键事实清单（数据、单位、图例、适用条件、图文映射）
- `axes_units`：坐标轴/单位/统计口径（统计图必填）

## 证据定位

每条 Gold 事实必须带：`doc_id + page_no (+ 页内区域描述，可选)`。

## 抽样复核

- 至少 20% 页面（≥8 页）做第二次独立复核，记录复核人与分歧。
- 单专家审核时，报告必须注明"单专家审核局限"。
