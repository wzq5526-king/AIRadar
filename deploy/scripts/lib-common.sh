#!/usr/bin/env bash
# 部署脚本公共辅助。
#
# 部署账号（airadar）不是 root，也不在 docker 组里，
# 服务器只允许它通过 sudo 执行 /usr/bin/docker 与 /usr/bin/docker compose。
# 因此脚本内部不能直接调用 docker，必须统一经过 airadar_docker，
# 否则非 root 部署会在 “permission denied” 上中断。

# 解析可用的 docker 调用方式，只判断一次，避免每条命令都重复探测。
# 数组保存完整命令前缀，调用时只追加子命令与参数。
AIRADAR_DOCKER=(docker)
if [[ "$(id -u)" -ne 0 ]] && sudo -n /usr/bin/docker version >/dev/null 2>&1; then
  AIRADAR_DOCKER=(sudo /usr/bin/docker)
fi

# 统一的 docker 入口：root 直接调用，部署账号走 sudo
airadar_docker() {
  "${AIRADAR_DOCKER[@]}" "$@"
}

# compose 入口：sudo 默认会清空环境变量，
# 镜像标签必须显式透传，否则 compose 会退回 .env 里的旧标签，
# 导致容器继续运行旧镜像。
airadar_compose() {
  if (( ${#AIRADAR_DOCKER[@]} == 0 )); then
    docker compose "$@"
    return
  fi
  local env_args=()
  if [[ -n "${AIRADAR_IMAGE_TAG:-}" ]]; then
    env_args+=("AIRADAR_IMAGE_TAG=${AIRADAR_IMAGE_TAG}")
  fi
  if [[ -n "${AIRADAR_REGISTRY:-}" ]]; then
    env_args+=("AIRADAR_REGISTRY=${AIRADAR_REGISTRY}")
  fi
  sudo ${env_args[@]+"${env_args[@]}"} "${AIRADAR_DOCKER[@]:1}" compose "$@"
}

# 把镜像版本写入 compose 使用的 .env，保证后续手动 up -d 仍指向当前版本
airadar_write_compose_tag() {
  local tag="$1"
  local env_file="$2"
  local tmp
  tmp="$(mktemp)"
  if [[ -f "$env_file" ]]; then
    grep -v '^AIRADAR_IMAGE_TAG=' "$env_file" > "$tmp" || true
  fi
  printf 'AIRADAR_IMAGE_TAG=%s\n' "$tag" >> "$tmp"
  cat "$tmp" > "$env_file"
  rm -f "$tmp"
}
