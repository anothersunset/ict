#!/usr/bin/env bash
set -euo pipefail

# 组员本地开发 SSH 安全隧道脚本（模式 A：本地轻量 Python 开发 + 云端共享底座）
# 将云服务器上的 Neo4j / MCP / MCP-FGA / A2A / 驾驶舱 / Nexent 端口加密映射到本地 127.0.0.1，
# 避免数据库与内部微服务端口裸露在公网。
#
# 用法：
#   bash scripts/collab/ssh_tunnel_dev.sh ubuntu@1.2.3.4
#   SSH_PORT=2222 bash scripts/collab/ssh_tunnel_dev.sh root@my-cloud.example.com

if [[ $# -lt 1 ]]; then
  echo "用法: $0 <user>@<server_host> [extra_ssh_args...]" >&2
  echo "示例: $0 ubuntu@123.45.67.89" >&2
  exit 2
fi

TARGET="$1"
shift
SSH_PORT="${SSH_PORT:-22}"

echo "正在建立到 ${TARGET} (SSH port ${SSH_PORT}) 的安全开发隧道..."
echo "本地映射端点："
echo "  - Neo4j Browser / Bolt : http://127.0.0.1:7474 | bolt://127.0.0.1:7687"
echo "  - MCP Open / FGA       : http://127.0.0.1:8300/mcp | http://127.0.0.1:8309/mcp"
echo "  - A2A 1.0 Auditor      : http://127.0.0.1:8350/.well-known/agent-card.json"
echo "  - 治理驾驶舱 UI        : http://127.0.0.1:8400"
echo "  - Nexent Web / NB      : http://127.0.0.1:3000 | http://127.0.0.1:5013"
echo "按 Ctrl+C 关闭隧道。"

exec ssh -N -T \
  -p "${SSH_PORT}" \
  -o ExitOnForwardFailure=yes \
  -o ServerAliveInterval=30 \
  -o ServerAliveCountMax=3 \
  -L 127.0.0.1:7474:127.0.0.1:7474 \
  -L 127.0.0.1:7687:127.0.0.1:7687 \
  -L 127.0.0.1:8300:127.0.0.1:8300 \
  -L 127.0.0.1:8309:127.0.0.1:8309 \
  -L 127.0.0.1:8350:127.0.0.1:8350 \
  -L 127.0.0.1:8400:127.0.0.1:8400 \
  -L 127.0.0.1:5013:127.0.0.1:5013 \
  -L 127.0.0.1:3000:127.0.0.1:3000 \
  "${TARGET}" "$@"
