#!/usr/bin/env bash
set -euo pipefail

# 离线资产打包脚本：将不进 Git 的原始 PDF 语料、Neo4j 图谱数据卷（可选）与 Chinese-CLIP 模型（可选）
# 打包至 dist_bundles/ 并生成 SHA256SUMS.txt，便于上传到云服务器供组员按需拉取。
# 用法：
#   bash scripts/collab/pack_offline_assets.sh                # 仅打包 assets/raw (+ 自动检测 Neo4j)
#   bash scripts/collab/pack_offline_assets.sh --with-clip    # 额外打包 1.5GB chinese-clip 权重
#   bash scripts/collab/pack_offline_assets.sh --skip-neo4j   # 跳过 Neo4j 导出

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
OUT_DIR="${REPO_ROOT}/dist_bundles"
WITH_CLIP=0
SKIP_NEO4J=0

for arg in "$@"; do
  case "$arg" in
    --with-clip) WITH_CLIP=1 ;;
    --skip-neo4j) SKIP_NEO4J=1 ;;
    *) echo "Unknown option: $arg" >&2; exit 2 ;;
  esac
done

mkdir -p "${OUT_DIR}"

echo "[1/3] 打包原始指南 PDF 语料 (assets/raw)..."
if [[ -d "${REPO_ROOT}/assets/raw" ]]; then
  tar -C "${REPO_ROOT}" --exclude="*:WPSSyncID*" -czf "${OUT_DIR}/htn_raw_assets.tar.gz" assets/raw
  echo "  -> 生成 ${OUT_DIR}/htn_raw_assets.tar.gz ($(du -sh "${OUT_DIR}/htn_raw_assets.tar.gz" | cut -f1))"
else
  echo "  ! 未找到 assets/raw，跳过"
fi

echo "[2/3] 导出 Neo4j 图谱数据卷 (只读备份 gv0-dev / gv1-rc2 / gv2-rc1)..."
if [[ "${SKIP_NEO4J}" -eq 1 ]]; then
  echo "  -> 已按 --skip-neo4j 跳过"
elif command -v docker >/dev/null 2>&1 && docker ps -a --format '{{.Names}}' | grep -qx 'htn-neo4j'; then
  NEO4J_VOL="$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Name}}{{end}}{{end}}' htn-neo4j || true)"
  if [[ -n "${NEO4J_VOL}" ]]; then
    docker run --rm -v "${NEO4J_VOL}:/source:ro" -v "${OUT_DIR}:/backup" python:3.12-slim \
      tar -C /source -czf /backup/htn_neo4j_data.tar.gz .
    echo "  -> 生成 ${OUT_DIR}/htn_neo4j_data.tar.gz ($(du -sh "${OUT_DIR}/htn_neo4j_data.tar.gz" | cut -f1))"
  else
    echo "  ! 未探测到 htn-neo4j /data 命名卷，跳过（组员可使用 restore_offline_assets.sh --bootstrap-neo4j 从 JSONL 重建）"
  fi
else
  echo "  ! 未检测到运行中的 Docker/htn-neo4j，跳过在线卷导出"
fi

echo "[3/3] 检查 Chinese-CLIP 多模态权重..."
if [[ "${WITH_CLIP}" -eq 1 ]]; then
  if [[ -d "${REPO_ROOT}/experiment_ingest/models/chinese-clip" ]]; then
    tar -C "${REPO_ROOT}" -czf "${OUT_DIR}/htn_chinese_clip.tar.gz" experiment_ingest/models/chinese-clip
    echo "  -> 生成 ${OUT_DIR}/htn_chinese_clip.tar.gz ($(du -sh "${OUT_DIR}/htn_chinese_clip.tar.gz" | cut -f1))"
  else
    echo "  ! 未找到 experiment_ingest/models/chinese-clip，跳过"
  fi
else
  echo "  -> 默认跳过（如需打包 1.5GB CLIP 权重请加 --with-clip）"
fi

(
  cd "${OUT_DIR}"
  rm -f SHA256SUMS.txt
  shopt -s nullglob
  files=(*.tar.gz)
  if [[ ${#files[@]} -gt 0 ]]; then
    sha256sum "${files[@]}" > SHA256SUMS.txt
    echo "已写入 ${OUT_DIR}/SHA256SUMS.txt："
    cat SHA256SUMS.txt
  fi
)
