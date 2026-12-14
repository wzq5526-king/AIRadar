#!/usr/bin/env bash
# 完整部署流程：Preflight → 准备镜像 → 备份 → 停服 → 迁移 → 启动 → 健康检查
#
# 两种镜像来源：
#   IMAGE_MODE=build  在服务器本地用目标提交的源码构建镜像（默认，不需要仓库凭据）
#   IMAGE_MODE=pull   从镜像仓库拉取镜像（需要仓库中已经存在对应标签）
#
# 部署账号不是 root，所有 docker 调用都经过 lib-common.sh 的 airadar_docker，
# 避免出现 “permission denied” 导致流程中断。
# 不做零停机承诺；单机 Compose 部署期间存在短暂中断。
set -euo pipefail

TAG="${1:?必须提供镜像版本}"
DEPLOY_DIR="${DEPLOY_DIR:-/opt/airadar/deploy}"
ENV_DIR="${ENV_DIR:-/opt/airadar/env}"
LOG_DIR="${LOG_DIR:-/opt/airadar/logs}"
SOURCE_DIR="${SOURCE_DIR:-/opt/airadar/src}"
IMAGE_MODE="${IMAGE_MODE:-build}"
export SOURCE_DIR IMAGE_MODE
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# shellcheck source=lib-common.sh
source "$SCRIPT_DIR/lib-common.sh"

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

# 内部检索端点的共享令牌：API 与上游深研引擎共用，必须稳定且不入 Git。
# 已存在则复用，避免每次部署都让上游鉴权失效。
INTERNAL_TOKEN_FILE="$ENV_DIR/internal-search-token"
if [[ ! -s "$INTERNAL_TOKEN_FILE" ]]; then
  mkdir -p "$ENV_DIR"
  # 32 字节随机，十六进制编码
  (head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n') > "$INTERNAL_TOKEN_FILE"
  chmod 600 "$INTERNAL_TOKEN_FILE"
  log "已生成内部检索端点令牌"
fi
INTERNAL_SEARCH_TOKEN="$(cat "$INTERNAL_TOKEN_FILE")"
export INTERNAL_SEARCH_TOKEN

# 令牌需要同时出现在 compose 项目 .env 与运行配置 env/.env：
# 前者供 compose 插值使用，后者通过 env_file 注入 api 容器。
# 两处都做「去掉旧值再追加」，保证幂等且不会残留过期值。
upsert_env_var() {
  local file="$1" key="$2" value="$3"
  [[ -f "$file" ]] || touch "$file"
  grep -v "^${key}=" "$file" > "$file.tmp" || true
  printf '%s=%s\n' "$key" "$value" >> "$file.tmp"
  mv "$file.tmp" "$file"
}

upsert_env_var "$DEPLOY_DIR/.env" "INTERNAL_SEARCH_TOKEN" "$INTERNAL_SEARCH_TOKEN"
upsert_env_var "$ENV_DIR/.env" "INTERNAL_SEARCH_TOKEN" "$INTERNAL_SEARCH_TOKEN"

# 提前把镜像版本写入 compose 使用的 .env：
# compose 会优先使用进程环境变量，但部署账号经 sudo 调用时环境会被清空，
# 提前写入可以保证后续 stop/run/up 全部指向目标版本。
airadar_write_compose_tag "$TAG" "$DEPLOY_DIR/.env"

log "===== 部署开始 (tag=$TAG, mode=$IMAGE_MODE) ====="

# 1. 检查目标版本和运行条件
log "[1/8] Preflight"
bash "$SCRIPT_DIR/preflight.sh" "$TAG" | tee -a "$LOG_FILE"

# 2. 准备镜像
if [[ "$IMAGE_MODE" == "build" ]]; then
  log "[2/8] 本地构建镜像"
  bash "$SCRIPT_DIR/build-images.sh" "$TAG" 2>&1 | tee -a "$LOG_FILE"
else
  log "[2/8] 拉取镜像"
  airadar_compose pull 2>&1 | tee -a "$LOG_FILE"
fi

# 3. 迁移前生成一致性备份
log "[3/8] 部署前备份"
bash "$SCRIPT_DIR/backup.sh" pre-deploy 2>&1 | tee -a "$LOG_FILE"

# 4. 迁移期间停止写入 SQLite
log "[4/8] 停止 API 与 Worker"
airadar_compose stop airadar-api airadar-worker 2>&1 | tee -a "$LOG_FILE"

# 5. 用目标镜像执行一次性迁移
log "[5/8] 数据库迁移"
RESOLVED_IMAGE="$(airadar_compose config 2>/dev/null | grep -m1 -E '^\s+image:.*airadar/api:' | tr -d ' ' || true)"
if [[ "$RESOLVED_IMAGE" != *"airadar/api:${TAG}"* ]]; then
  log "编排文件解析出的镜像不是目标版本: ${RESOLVED_IMAGE:-未知}"
  exit 1
fi
log "确认编排使用目标镜像: $RESOLVED_IMAGE"
airadar_compose run --rm --no-deps airadar-api alembic upgrade head 2>&1 | tee -a "$LOG_FILE"

# 5.1 导出模型配置供 GPT Researcher 使用
# 上游通过容器环境变量读取模型与密钥，无法访问 AIRadar 数据库，
# 因此在启动容器前把默认配置导出到 env 文件。
log "[5.1/8] 导出模型配置到环境变量"
airadar_compose run --rm --no-deps --entrypoint python airadar-api \
  -m airadar.cli export-model-env --output /data/model-env/gptr.env \
  2>&1 | tee -a "$LOG_FILE" || log "警告：模型配置导出失败，GPT Researcher 可能无法调用模型"

# 6. 按目标版本更新容器
log "[6/8] 启动容器"

# 6.0 重建前归档日志
# 容器一旦重建，Docker 的 json-file 日志目录随旧容器一起删除，
# 两次归档定时任务之间的日志会永久丢失。这里在重建前先把
# 现有日志导出到宿主机归档目录，补上这个缺口。
# 失败不阻断部署——归档只是尽力而为，不能因为日志问题挡住发布。
if [[ -x "$SCRIPT_DIR/log-rotate.sh" ]]; then
  log "[6.0/8] 重建前归档容器日志"
  bash "$SCRIPT_DIR/log-rotate.sh" 2>&1 | tee -a "$LOG_FILE" || log "警告：日志归档失败，不影响部署"
fi

if [[ "$IMAGE_MODE" == "build" ]]; then
  # 镜像已在本地构建完成，避免向远端仓库发起不必要的拉取
  airadar_compose up -d --pull never 2>&1 | tee -a "$LOG_FILE"
else
  airadar_compose up -d 2>&1 | tee -a "$LOG_FILE"
fi

# 7. 验证服务可用性
log "[7/8] 健康检查"
if ! bash "$SCRIPT_DIR/healthcheck.sh" 2>&1 | tee -a "$LOG_FILE"; then
  log "[8/8] 健康检查失败"
  log "部署失败。上一版本仍可通过 rollback.sh 恢复。"
  exit 1
fi

# 8. 成功后记录当前版本
log "[8/8] 记录版本"
printf 'AIRADAR_IMAGE_TAG=%s\n' "$TAG" > "$ENV_DIR/images.env"
printf 'AIRADAR_DEPLOYED_AT=%s\n' "$(date -Is)" >> "$ENV_DIR/images.env"
airadar_write_compose_tag "$TAG" "$DEPLOY_DIR/.env"

log "===== 部署成功 (tag=$TAG) ====="
exit 0
