#!/usr/bin/env bash
set -euo pipefail

# 云服务器一键初始化与部署脚本（Ubuntu / Debian / CentOS Linux 通用）。
# 自动检查 Docker Compose、生成 deployment/.env、识别 nexent_network 是否存在（不存在则自动启用独立网络模式）、
# 构建镜像并拉起 neo4j / mcp / mcp-fga / a2a-auditor / cockpit 五大核心服务，最后探活输出端口状态。

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
ENV_FILE="${REPO_ROOT}/deployment/.env"
ENV_EXAMPLE="${REPO_ROOT}/deployment/.env.example"

if ! command -v docker >/dev/null 2>&1; then
  echo "[ERROR] 未检测到 docker，请先在云服务器安装 Docker Engine + Compose v2。" >&2
  exit 1
fi

if ! docker compose version >/dev/null 2>&1; then
  echo "[ERROR] 未检测到 docker compose v2 插件，请升级 Docker Compose。" >&2
  exit 1
fi

if [[ ! -f "${ENV_FILE}" ]]; then
  cp "${ENV_EXAMPLE}" "${ENV_FILE}"
  # 生成随机 Neo4j 强口令替换占位符，避免使用弱默认密码
  RAND_PW="$(python3 -c 'import secrets; print(secrets.token_urlsafe(16))')"
  python3 - "${ENV_FILE}" "${RAND_PW}" <<'PY'
import sys
from pathlib import Path
p = Path(sys.argv[1])
pw = sys.argv[2]
txt = p.read_text(encoding="utf-8")
txt = txt.replace("neo4j/CHANGE_ME_STRONG_PASSWORD", f"neo4j/{pw}")
txt = txt.replace("NEO4J_PASSWORD=CHANGE_ME_STRONG_PASSWORD", f"NEO4J_PASSWORD={pw}")
p.write_text(txt, encoding="utf-8")
PY
  echo "[INIT] 已生成 ${ENV_FILE}（已自动写入随机 NEO4J_AUTH，请继续补填 DEEPSEEK_API_KEY 等模型密钥）"
fi

COMPOSE_ARGS=(
  --env-file "${ENV_FILE}"
  -f "${REPO_ROOT}/deployment/docker-compose.yml"
)

if docker network inspect nexent_network >/dev/null 2>&1; then
  echo "[NET] 检测到已存在的 nexent_network（联动 Nexent 平台模式）"
else
  echo "[NET] 未检测到 nexent_network，自动叠加 docker-compose.standalone.yml（独立核心底座模式）"
  COMPOSE_ARGS+=(-f "${REPO_ROOT}/deployment/docker-compose.standalone.yml")
fi

echo "[BUILD & UP] 构建标准运行镜像并启动 5 大核心容器..."
docker compose "${COMPOSE_ARGS[@]}" up -d --build

echo "[HEALTH] 等待服务就绪（最多 20s）..."
sleep 5
for url in \
  "http://127.0.0.1:8350/health" \
  "http://127.0.0.1:8400/api/health"; do
  if command -v curl >/dev/null 2>&1; then
    code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 "$url" || echo "000")"
    echo "  Probe $url -> HTTP $code"
  fi
done

docker compose "${COMPOSE_ARGS[@]}" ps
echo ""
echo "部署完成！组员可使用以下命令通过 SSH 隧道安全连接本地开发："
echo "  bash scripts/collab/ssh_tunnel_dev.sh <user>@<cloud-server-ip>"
