#!/usr/bin/env bash
# 部署脚本公共辅助。
#
# 部署账号（airadar）不是 root，也不在 docker 组里，
# 服务器只允许它通过 sudo 执行 /usr/bin/docker 与 /usr/bin/docker compose。
# 因此脚本内部不能直接调用 docker，必须统一经过 airadar_docker，
# 否则非 root 部署会在 “permission denied” 上中断。

# 解析可用的 docker 调用方式，只判断一次，避免每条命令都重复探测
AIRADAR_DOCKER_PREFIX=()
if [[ "$(id -u)" -eq 0 ]]; then
  AIRADAR_DOCKER_PREFIX=()
elif sudo -n /usr/bin/docker version >/dev/null 2>&1; then
  AIRADAR_DOCKER_PREFIX=(sudo /usr/bin/docker)
else
  AIRADAR_DOCKER_PREFIX=()
fi

# 统一的 docker 入口：root 直接调用，部署账号走 sudo
airadar_docker() {
  if (( ${#AIRADAR_DOCKER_PREFIX[@]} > 0 )); then
    "${AIRADAR_DOCKER_PREFIX[@]}" docker "$@"
  else
    docker "$@"
  fi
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
