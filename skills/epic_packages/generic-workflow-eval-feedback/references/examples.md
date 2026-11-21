# generic-workflow-eval-feedback 闭环示例
- **重试信号**：某工作流条件门控连续触发扩词重试 → 自动生成 `WORKFLOW_RETRY_OPTIMIZATION` 建议前移同义词。
- **人工修订**：医生在人工确认门选择 `revise` 并注明“80岁高龄需单独列示” → 自动生成 `HUMAN_CORRECTION_SIGNAL` 驱动模板迭代。
