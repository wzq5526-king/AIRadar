#!/usr/bin/env bash
# 应用回滚：恢复上一版本镜像。
# 不执行 Alembic downgrade，不覆盖数据库。数据库不兼容时需人工恢复流程。
set -euo pipefail

TAG="${1:?必须提供目标回滚版本}"
DEPLOY_DIR="${DEPLOY_DIR:-/opt/airadar/deploy}"
ENV_DIR="${ENV_DIR:-/opt/airadar/env}"
LOG_DIR="${LOG_DIR:-/opt/airadar/logs}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# shellcheck source=lib-common.sh
source "$SCRIPT_DIR/lib-common.sh"

mkdir -p "$LOG_DIR"
LOG_FILE="$LOG_DIR/rollback-$(date +%Y%m%d-%H%M%S).log"

log() { printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" | tee -a "$LOG_FILE"; }

cd "$DEPLOY_DIR"

if [[ -f "$ENV_DIR/images.env" ]]; then
  # shellcheck disable=SC1091
  source "$ENV_DIR/images.env"
fi
if [[ -f "$ENV_DIR/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "$ENV_DIR/.env"
  set +a
fi

export AIRADAR_IMAGE_TAG="$TAG"

log "===== 回滚开始 (target=$TAG) ====="

# 1. 目标镜像必须可用
IMAGE_REF="${AIRADAR_REGISTRY:-docker.io}/airadar/api:${TAG}"
if ! airadar_docker image inspect "$IMAGE_REF" >/dev/null 2>&1; then
  log "回滚失败：目标镜像不可用 $IMAGE_REF"
  exit 1
fi
log "目标镜像可用: $TAG"

# 2. 停止会写入 SQLite 的服务
airadar_docker compose stop airadar-api airadar-worker 2>&1 | tee -a "$LOG_FILE"

# 3. 启动目标版本（不执行迁移）
airadar_docker compose up -d --pull never 2>&1 | tee -a "$LOG_FILE"

# 4. 健康检查
if ! bash "$SCRIPT_DIR/healthcheck.sh" 2>&1 | tee -a "$LOG_FILE"; then
  log "回滚后健康检查失败，请人工介入"
  exit 1
fi

# 5. 记录版本
printf 'AIRADAR_IMAGE_TAG=%s\n' "$TAG" > "$ENV_DIR/images.env"
printf 'AIRADAR_DEPLOYED_AT=%s\n' "$(date -Is)" >> "$ENV_DIR/images.env"
airadar_write_compose_tag "$TAG" "$DEPLOY_DIR/.env"

log "===== 回滚成功 (tag=$TAG) ====="
log "注意：数据库未回退，如新版本有破坏性数据变更需人工恢复"
exit 0
