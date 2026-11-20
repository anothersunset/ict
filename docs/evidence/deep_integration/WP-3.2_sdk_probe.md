# WP-3.2 SDK 安装可行性探测（2026-11-18，zcode-sess-B，已亲验）

## 探测环境

- 隔离目录 `D:\nexent-sdk-probe\`（工程外，防污染项目目录规范），uv venv + UV_CACHE_DIR=D:\uv-cache
- 安装：**PyPI 直装被代理坑拦截**（uv 默认走 127.0.0.1:7890 时代理关闭→tunnel refused）→ 改清华镜像直连成功：`uv pip install --index-url https://pypi.tuna.tsinghua.edu.cn/simple nexent`

## 核心结论

| 项 | 实测 | 影响 |
| --- | --- | --- |
| PyPI nexent 版本 | **1.8.1**（本地平台是 v2.7.0） | 大版本差 |
| 文档 API 兼容性 | 1.8.1 下 `agent_run/AgentRunInfo/AgentConfig/ModelConfig` **import 全通过** | 基本可用 |
| 最小 agent_run | **4.1s 端到端跑通**（deepseek-flash 直连，45 事件） | SDK 生态 Windows 本机可装可用 |
| **决定性差异** | 1.8.1 的 `final_answer` 事件返回**原始 DSML 标记**（`<code>final_answer("成功")</code>`），平台北向 API 已解析为纯文本 | **PyPI 1.8.1 不能用于对齐平台口径的评测/集成** |

## 正式实施路径（WP-3.2 待办）

1. **源码安装 v2.7.0 SDK**（官方 environment-setup.md"源码安装"路径）：本地仓库已有 → `uv pip install -e "C:\Users\anoth\nexent\sdk"`（新 venv，清华镜像）；或 GitHub 拉 v2.7.0 tag。
2. 装完先跑 `from nexent.core.agents.run_agent import agent_run` + 一次最小调用，核对 final_answer 是否已是解析后文本（与北向口径对齐才算可用）。
3. 批跑评测：KnowledgeBaseSearchTool(index_names=["高血压健康管理"]) 必填；SDK 直跑无平台护栏/记忆/子 Agent——材料口径只作"实验提速工具"。

## 踩坑记录

- uv 默认信任代理环境变量：**境内安装一律 `unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY ALL_PROXY` + 清华/阿里镜像**（与 requests trust_env=False 同源原则）。
