# WP-2.0 北向权限探针 + WP-2.2 最小实测（2026-11-18，zcode-sess-B，已亲验）

## 一、权限探针结果（GET，key=NEXENT_NB_API_KEY 从 deployment/.env 读取，未显值）

| 接口 | 无 key | 有 key | 结论 |
| --- | --- | --- | --- |
| /nb/v1/models | 401 | **200** | 认证层正常 |
| /nb/v1/conversations | 401 | **200** | 对话历史可读（首条 conversation_id=27） |
| /nb/v1/knowledge/indices | 401 | **403** `restricted to asset administrators` | **403 根因确认：仅 knowledge 资源管理类端点限 asset-administrator 角色** |
| /nb/v1/agents | 401 | **200** | Agent 发现可用，主 Agent 变量名 `chronic_care_manager` |

**结论**：与 HANDOFF.md 的"file/upload 管线 forward 阶段 ES 403（internal_jwt 租户校验）"互相印证——403 是资源管理面的角色/租户限制，**chat/对话/Agent 发现类端点全部可用**。入库自动化继续走 ES 直写通道（既有方案不变）；chat 集成线畅通。

## 二、chat/run 最小实测（chat_run_probe.py，已亲验）

- `POST /nb/v1/chat/run` `{"agent_name":"chronic_care_manager","query":"请只回复两个字：成功，不要调用任何工具"}`
- **200，43.2s，返回"成功"**；事件分布：conversation_created×1 / agent_new_run×2 / step_count×1 / model_attempt_control×2 / model_output_thinking×1 / token_count×1 / final_answer×1
- **增量协议说明**：本条短回答 final_answer 仅 1 事件，v2.7.0 的增量分片行为未在本样本触发；客户端按"拼接 final_answer content"实现向下兼容（单事件拼接=全文），与文档 diff 结论（本地无 final_answer_mode 参数）一致。**长回答样本的分片拼接待后续复测。**

## 三、踩坑记录

1. **Git Bash 命令行传中文 JSON 必挂**：`curl -d '{"...中文..."}'` → 400 `There was an error parsing the body`（命令行编码 GBK）。**中文请求体一律走 Python requests 或 UTF-8 文件**（`-d @file.json`）。
2. Python f-string 内嵌 `__import__('time')` 单引号嵌套语法错——内联脚本复杂逻辑一律落盘为 .py 再跑。

## 四、后续（移交正式实施）

- [ ] WP-2.2 正式：管控台(:8400)加问答面板，流式渲染 + conversation_id 复用（agent_name=chronic_care_manager）
- [ ] 长回答 final_answer 分片复测（确认拼接逻辑）
- [ ] WP-2.1 A2A 发布（改主 Agent 配置，需在 SESSION_COORDINATION.md 平台操作预告登记后做）
