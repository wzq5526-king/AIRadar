#!/usr/bin/env bash
# 远程部署入口：由 GitHub Actions 上传到服务器后执行。
#
# 流程：接收源码包 → 解压到 SOURCE_DIR → 刷新服务器编排文件 → 构建镜像 → 部署 → 健康检查
# 部署账号不是 root，脚本内所有 docker 调用都通过 lib-common.sh 的 airadar_docker。
set -euo pipefail

TAG="${1:?必须提供版本}"
ACTION="${2:-deploy}"
SOURCE_TARBALL="${3:?必须提供源码包路径}"
SOURCE_DIR="${SOURCE_DIR:-/opt/airadar/src}"
DEPLOY_DIR="${DEPLOY_DIR:-/opt/airadar/deploy}"
IMAGE_MODE="${IMAGE_MODE:-build}"
MARKER="$SOURCE_DIR/.airadar-src"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export SOURCE_DIR DEPLOY_DIR IMAGE_MODE

log() { printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*"; }

log "===== 远程部署入口 (action=$ACTION, tag=$TAG) ====="

# 1. 解压源码包
# 源码目录是部署专用的空目录，只有带标记文件时才允许清理，避免误删。
if [[ -d "$SOURCE_DIR" && -f "$MARKER" ]]; then
  log "清理旧源码目录: $SOURCE_DIR"
  find "$SOURCE_DIR" -mindepth 1 -maxdepth 1 -not -name '.airadar-src' -exec rm -rf {} +
else
  mkdir -p "$SOURCE_DIR"
fi

log "解压源码包: $SOURCE_TARBALL"
tar -xzf "$SOURCE_TARBALL" -C "$SOURCE_DIR"
printf '%s\n' "$TAG" > "$MARKER"

# 归档中的脚本可能没有执行位，统一补齐，避免直接调用时 Permission denied
chmod +x "$SOURCE_DIR/deploy/scripts"/*.sh

# 2. 刷新服务器上的编排文件与脚本
# deploy/.env（镜像版本与仓库前缀）属于服务器本地配置，不在仓库中覆盖。
#
# 注意：这里必须用「覆盖内容」而不是「替换文件」。
# cp --remove-destination 会删除目标再新建，inode 随之改变；
# 而容器里的 bind mount 仍绑定旧 inode，容器读到的将是旧内容
# （曾导致 SearXNG 配置更新后不生效）。改用 cp -f 原地覆盖。
cp -f "$SOURCE_DIR/deploy/compose.yml" "$DEPLOY_DIR/compose.yml"
cp -f "$SOURCE_DIR/deploy/searxng/settings.yml" "$DEPLOY_DIR/searxng/settings.yml"
cp -f "$SOURCE_DIR/deploy/scripts"/*.sh "$DEPLOY_DIR/scripts/"
cp -f "$SOURCE_DIR/deploy/docker"/* "$DEPLOY_DIR/docker/" 2>/dev/null || true
chmod +x "$DEPLOY_DIR/scripts"/*.sh

# systemd 单元（日志归档定时器等）。新增或修改单元后要 reload + 重启 timer，
# 否则服务器上跑的仍是旧单元。
if [[ -d "$SOURCE_DIR/deploy/systemd" ]]; then
  for unit in "$SOURCE_DIR/deploy/systemd"/*.service "$SOURCE_DIR/deploy/systemd"/*.timer; do
    [[ -f "$unit" ]] || continue
    name="$(basename "$unit")"
    if ! cmp -s "$unit" "/etc/systemd/system/$name"; then
      log "更新 systemd 单元: $name"
      cp -f "$unit" "/etc/systemd/system/$name"
      systemctl daemon-reload
      systemctl enable --now "$name" 2>/dev/null || true
    fi
  done
fi

# 3. 同步 GPT Researcher 上游源码（固定 v3.8.0）
# 服务器无法直连 github.com git 协议，codeload 可用；失败不阻断其它组件部署。
GPTR_VERSION="${GPTR_VERSION:-v3.8.0}"
if [[ -f "$SOURCE_DIR/deploy/scripts/sync-gptr.sh" ]]; then
  log "同步 gptr 上游源码: $GPTR_VERSION"
  if ! bash "$SOURCE_DIR/deploy/scripts/sync-gptr.sh" "$GPTR_VERSION"; then
    log "警告：gptr 源码同步失败，将跳过 gpt-researcher 镜像构建"
    SKIP_GPTR=1
  fi
fi

# 4. 部署或回滚
if [[ "$ACTION" == "rollback" ]]; then
  # 回滚到指定版本：先构建该版本的镜像，再按该版本启动容器
  bash "$SOURCE_DIR/deploy/scripts/build-images.sh" "$TAG"
  bash "$SOURCE_DIR/deploy/scripts/rollback.sh" "$TAG"
else
  bash "$SOURCE_DIR/deploy/scripts/deploy.sh" "$TAG"
fi

log "===== 远程部署入口完成 (action=$ACTION, tag=$TAG) ====="
