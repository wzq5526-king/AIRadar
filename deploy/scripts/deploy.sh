#!/usr/bin/env bash
# 完整部署流程：Preflight → pull → backup → stop → migrate → up → healthcheck
# 不做零停机承诺；单机 Compose 部署期间存在短暂中断。
set -euo pipefail

TAG="${1:?必须提供镜像版本}"
DEPLOY_DIR="${DEPLOY_DIR:-/opt/airadar/deploy}"
ENV_DIR="${ENV_DIR:-/opt/airadar/env}"
LOG_DIR="${LOG_DIR:-/opt/airadar/logs}"
mkdir -p "$LOG_DIR"
LOG_FILE="$LOG_DIR/deploy-$(date +%Y%m%d-%H%M%S).log"

log() { printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" | tee -a "$LOG_FILE"; }

cd "$DEPLOY_DIR"

# 载入运行配置与镜像版本记录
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

log "===== 部署开始 (tag=$TAG) ====="

# 1. 检查目标版本和运行条件
log "[1/8] Preflight"
./scripts/preflight.sh "$TAG" | tee -a "$LOG_FILE"

# 2. 先拉取新镜像，确保迁移使用的就是目标版本
log "[2/8] 拉取镜像"
docker compose pull 2>&1 | tee -a "$LOG_FILE"

# 3. 迁移前生成一致性备份
log "[3/8] 部署前备份"
./scripts/backup.sh pre-deploy 2>&1 | tee -a "$LOG_FILE"

# 4. 迁移期间停止写入 SQLite
log "[4/8] 停止 API 与 Worker"
docker compose stop airadar-api airadar-worker 2>&1 | tee -a "$LOG_FILE"

# 5. 用目标镜像执行一次性迁移
log "[5/8] 数据库迁移"
docker compose run --rm --no-deps airadar-api alembic upgrade head 2>&1 | tee -a "$LOG_FILE"

# 6. 按目标版本更新容器
log "[6/8] 启动容器"
docker compose up -d 2>&1 | tee -a "$LOG_FILE"

# 7. 验证服务可用性
log "[7/8] 健康检查"
if ! ./scripts/healthcheck.sh 2>&1 | tee -a "$LOG_FILE"; then
  log "[8/8] 健康检查失败"
  log "部署失败。上一版本仍可通过 rollback.sh 恢复。"
  exit 1
fi

# 8. 成功后记录当前版本
log "[8/8] 记录版本"
printf 'AIRADAR_IMAGE_TAG=%s\n' "$TAG" > "$ENV_DIR/images.env"
printf 'AIRADAR_DEPLOYED_AT=%s\n' "$(date -Is)" >> "$ENV_DIR/images.env"

log "===== 部署成功 (tag=$TAG) ====="
exit 0
