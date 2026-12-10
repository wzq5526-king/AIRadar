#!/usr/bin/env bash
# 部署脚本公共辅助。
#
# 部署账号（airadar）不是 root，也不在 docker 组里，
# 服务器只允许它通过 sudo 执行 /usr/bin/docker 与 /usr/bin/docker compose。
# 因此脚本内部不能直接调用 docker，必须统一经过 airadar_docker，
# 否则非 root 部署会在 “permission denied” 上中断。

# 解析可用的 docker 调用方式，只判断一次，避免每条命令都重复探测。
# 数组保存完整命令前缀，调用时只追加子命令与参数。
# root 直接用 docker；部署账号需要 sudo /usr/bin/docker。
AIRADAR_DOCKER=(docker)
if [[ "$(id -u)" -ne 0 ]] && sudo -n /usr/bin/docker version >/dev/null 2>&1; then
  AIRADAR_DOCKER=(sudo /usr/bin/docker)
fi

# 统一的 docker 入口：root 直接调用，部署账号走 sudo
airadar_docker() {
  if [[ "$(id -u)" -eq 0 ]]; then
    docker "$@"
    return
  fi
  "${AIRADAR_DOCKER[@]}" "$@"
}

# compose 入口。
# sudo 会清空环境变量，且不允许通过命令行注入变量，
# 因此镜像标签统一写在 compose 项目目录的 .env 里，由 compose 自己读取。
#
# 注意：root 执行时直接调用 docker，不要再套 sudo，
# 否则 sudo 会要求输入密码（"a terminal is required"）而中断脚本。
airadar_compose() {
  if [[ "$(id -u)" -eq 0 ]]; then
    docker compose "$@"
    return
  fi
  sudo "${AIRADAR_DOCKER[@]:1}" compose "$@"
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
