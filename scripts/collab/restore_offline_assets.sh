#!/usr/bin/env bash
set -euo pipefail

# 离线资产恢复脚本（供组员或云服务器新环境初始化使用）。
# 用法：
#   bash scripts/collab/restore_offline_assets.sh                    # 校验 SHA256 并解压 dist_bundles/*.tar.gz
#   bash scripts/collab/restore_offline_assets.sh --bootstrap-neo4j  # 若无快照包，从仓内 JSONL 重建 gv0-dev + gv1-rc2

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
BUNDLE_DIR="${HTN_BUNDLE_DIR:-${REPO_ROOT}/dist_bundles}"
BOOTSTRAP_NEO4J=0

for arg in "$@"; do
  case "$arg" in
    --bootstrap-neo4j) BOOTSTRAP_NEO4J=1 ;;
    *) echo "Unknown option: $arg" >&2; exit 2 ;;
  esac
done

if [[ -f "${BUNDLE_DIR}/SHA256SUMS.txt" ]]; then
  echo "[1/3] 校验离线资产包 SHA256..."
  (cd "${BUNDLE_DIR}" && sha256sum -c SHA256SUMS.txt)
fi

echo "[2/3] 解压代码仓离线目录（assets/raw / chinese-clip）..."
if [[ -f "${BUNDLE_DIR}/htn_raw_assets.tar.gz" ]]; then
  tar -C "${REPO_ROOT}" -xzf "${BUNDLE_DIR}/htn_raw_assets.tar.gz"
  echo "  -> 已恢复 assets/raw/"
fi
if [[ -f "${BUNDLE_DIR}/htn_chinese_clip.tar.gz" ]]; then
  tar -C "${REPO_ROOT}" -xzf "${BUNDLE_DIR}/htn_chinese_clip.tar.gz"
  echo "  -> 已恢复 experiment_ingest/models/chinese-clip/"
fi

echo "[3/3] 恢复 Neo4j 图谱数据..."
if [[ -f "${BUNDLE_DIR}/htn_neo4j_data.tar.gz" ]] && command -v docker >/dev/null 2>&1; then
  COMPOSE_FILE="${REPO_ROOT}/deployment/docker-compose.yml"
  ENV_FILE="${REPO_ROOT}/deployment/.env"
  if [[ -f "${ENV_FILE}" ]]; then
    docker compose --env-file "${ENV_FILE}" -f "${COMPOSE_FILE}" stop neo4j >/dev/null 2>&1 || true
  fi
  VOL_NAME="deployment_neo4j_data"
  docker volume create "${VOL_NAME}" >/dev/null
  docker run --rm -v "${VOL_NAME}:/target" -v "${BUNDLE_DIR}:/backup:ro" python:3.12-slim \
    sh -c "rm -rf /target/* && tar -C /target -xzf /backup/htn_neo4j_data.tar.gz"
  echo "  -> 已将快照导入 Docker 卷 ${VOL_NAME}（请重新启动 neo4j 容器生效）"
elif [[ "${BOOTSTRAP_NEO4J}" -eq 1 ]]; then
  echo "  -> 从仓内 JSONL 初始化基线图谱 gv0-dev 与双时序演化版 gv1-rc2..."
  HTN_AGENT_ROOT="${REPO_ROOT}" python3 "${REPO_ROOT}/graph/neo4j/load_candidates.py"
  HTN_AGENT_ROOT="${REPO_ROOT}" python3 "${REPO_ROOT}/graph/neo4j/bitemporal_evolution.py"
else
  echo "  -> 未执行 Neo4j 恢复（如需从 JSONL 灌库请加 --bootstrap-neo4j，或放入 htn_neo4j_data.tar.gz）"
fi
