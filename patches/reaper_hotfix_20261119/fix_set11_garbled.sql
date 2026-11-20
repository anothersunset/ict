-- 修复评测集11的乱码题（与 xlsx 修复同步）
SELECT evaluation_set_case_id, case_id, inputs::text, label::text
FROM nexent.evaluation_set_case_t
WHERE evaluation_set_id = 11 AND delete_flag <> '1';

UPDATE nexent.evaluation_set_case_t
SET inputs = '{"query": "图中「高血压初步诊断评估简易流程图」依次包含哪四个环节？"}'::jsonb,
    label  = '{"answer": "关键事实：详细了解病史、体格检查、实验室检查、评估靶器官损害｜来源：DOC-001 P9"}'::jsonb,
    update_time = NOW()
WHERE evaluation_set_id = 11 AND delete_flag <> '1';

SELECT evaluation_set_case_id, case_id, inputs::text, label::text
FROM nexent.evaluation_set_case_t
WHERE evaluation_set_id = 11 AND delete_flag <> '1';
