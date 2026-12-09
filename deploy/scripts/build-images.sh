#!/usr/bin/env bash
# 在服务器本地用目标提交的源码构建镜像。
#
# 服务器没有配置镜像仓库凭据时，镜像由服务器自己构建，
# 标签与提交一致（airadar/api:<sha>），便于回滚时精确定位版本。
set -euo pipefail

TAG="${1:?必须提供镜像版本}"
SOURCE_DIR="${SOURCE_DIR:-/opt/airadar/src}"
REGISTRY="${AIRADAR_REGISTRY:-docker.io}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# shellcheck source=lib-common.sh
source "$SCRIPT_DIR/lib-common.sh"

log() { printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*"; }

if [[ ! -d "$SOURCE_DIR/deploy/docker" ]]; then
  log "源码目录不可用: $SOURCE_DIR"
  exit 1
fi

for name in api web trendradar; do
  case "$name" in
    api) dockerfile="api.Dockerfile" ;;
    web) dockerfile="web.Dockerfile" ;;
    trendradar) dockerfile="trendradar.Dockerfile" ;;
  esac
  log "构建镜像 ${REGISTRY}/airadar/${name}:${TAG}"
  airadar_docker build \
    -f "$SOURCE_DIR/deploy/docker/$dockerfile" \
    -t "${REGISTRY}/airadar/${name}:${TAG}" \
    "$SOURCE_DIR"
done

log "镜像构建完成: $TAG"
