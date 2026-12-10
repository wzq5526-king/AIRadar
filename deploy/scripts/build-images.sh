#!/usr/bin/env bash
# 在服务器本地用目标提交的源码构建镜像。
#
# 服务器没有配置镜像仓库凭据时，镜像由服务器自己构建，
# 标签与提交一致（airadar/api:<sha>），便于回滚时精确定位版本。
#
# api 与 web 的构建上下文是 AIRadar 仓库；
# trendradar 与 gptr 是上游项目，构建上下文是服务器上的 vendor 源码目录。
set -euo pipefail

TAG="${1:?必须提供镜像版本}"
SOURCE_DIR="${SOURCE_DIR:-/opt/airadar/src}"
TRENDRADAR_DIR="${TRENDRADAR_DIR:-/opt/airadar/vendor/trendradar}"
GPTR_DIR="${GPTR_DIR:-/opt/airadar/vendor/gptr}"
REGISTRY="${AIRADAR_REGISTRY:-docker.io}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# shellcheck source=lib-common.sh
source "$SCRIPT_DIR/lib-common.sh"

log() { printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*"; }

if [[ ! -d "$SOURCE_DIR/deploy/docker" ]]; then
  log "源码目录不可用: $SOURCE_DIR"
  exit 1
fi

build_image() {
  local name="$1" dockerfile="$2" context="$3"
  if [[ ! -d "$context" ]]; then
    log "构建上下文不存在: $context"
    exit 1
  fi
  log "构建镜像 ${REGISTRY}/airadar/${name}:${TAG} (context=$context)"
  airadar_docker build \
    -f "$SOURCE_DIR/deploy/docker/$dockerfile" \
    -t "${REGISTRY}/airadar/${name}:${TAG}" \
    "$context"
}

build_image api api.Dockerfile "$SOURCE_DIR"
build_image web web.Dockerfile "$SOURCE_DIR"
build_image trendradar trendradar.Dockerfile "$TRENDRADAR_DIR"

# gptr 固定 v3.8.0 源码自建（官方 latest 缺少 /report/ REST 接口）
# 上游源码同步失败时跳过，保留上一版 gpt-researcher 容器继续服务。
if [[ "${SKIP_GPTR:-0}" == "1" ]]; then
  log "跳过 gpt-researcher 镜像构建（上游源码不可用）"
else
  build_image gpt-researcher gptr.Dockerfile "$GPTR_DIR"
fi

log "镜像构建完成: $TAG"
