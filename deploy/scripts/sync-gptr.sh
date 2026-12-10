#!/usr/bin/env bash
# 把 GPT Researcher 上游源码同步到服务器 vendor 目录。
#
# 服务器所在网络无法直连 github.com 的 git 协议，但 codeload 可用，
# 因此按 tarball 方式下载并解压。版本固定为 v3.8.0，
# 因为官方 latest 停在 2025-03（pip 0.12.8），缺少 /report/ REST 接口。
set -euo pipefail

GPTR_VERSION="${1:-v3.8.0}"
GPTR_DIR="${GPTR_DIR:-/opt/airadar/vendor/gptr}"
LOG_DIR="${LOG_DIR:-/opt/airadar/logs}"
GPTR_REPO="${GPTR_REPO:-assafelovic/gpt-researcher}"
MARKER="$GPTR_DIR/.gptr-version"
# 离线包路径：服务器到 codeload 速度很慢时，由本机下载后 scp 上传，
# 再用「bash sync-gptr.sh <版本> <离线包>」安装，避免服务器长时间等待。
GPTR_ARCHIVE="${2:-}"
# 约定位置：服务器上预置的离线包。存在时优先使用，
# 避免服务器到 codeload 的慢速链路（实测 15MB 需要 5 分钟以上）。
PRELOADED_ARCHIVE="${GPTR_ARCHIVE:-${GPTR_DIR%/gptr}/gptr-v3.8.0.tar.gz}"
if [[ -z "$GPTR_ARCHIVE" && -f "$PRELOADED_ARCHIVE" ]]; then
  GPTR_ARCHIVE="$PRELOADED_ARCHIVE"
fi

mkdir -p "$LOG_DIR" "$GPTR_DIR"

log() { printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*"; }

if [[ -f "$MARKER" ]] && [[ "$(cat "$MARKER")" == "$GPTR_VERSION" ]]; then
  log "gptr 源码已是 ${GPTR_VERSION}，跳过下载"
  exit 0
fi

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

if [[ -n "$GPTR_ARCHIVE" ]]; then
  if [[ ! -f "$GPTR_ARCHIVE" ]]; then
    log "离线包不存在: $GPTR_ARCHIVE"
    exit 1
  fi
  log "使用离线包: $GPTR_ARCHIVE"
  cp "$GPTR_ARCHIVE" "$TMP_DIR/gptr.tar.gz"
else
  TARBALL_URL="https://codeload.github.com/${GPTR_REPO}/tar.gz/${GPTR_VERSION}"
  log "下载 gptr 源码包: $TARBALL_URL"
  curl -fsSL --max-time 900 --retry 3 --retry-delay 5 "$TARBALL_URL" -o "$TMP_DIR/gptr.tar.gz"
fi

# 解压到临时目录，源包顶层是 <repo>-<commit>/ 结构
tar -xzf "$TMP_DIR/gptr.tar.gz" -C "$TMP_DIR"
EXTRACTED="$(find "$TMP_DIR" -maxdepth 1 -mindepth 1 -type d -name 'gpt-researcher-*' | head -1)"
if [[ -z "$EXTRACTED" ]]; then
  log "解压失败：未找到 gpt-researcher-* 目录"
  exit 1
fi

# 保留既有目录里可能存在的 outputs 等运行时目录，只替换源码
if [[ "$GPTR_DIR" == "/" || -z "$GPTR_DIR" ]]; then
  log "gptr 目标目录非法: $GPTR_DIR"
  exit 1
fi
find "$GPTR_DIR" -mindepth 1 -maxdepth 1 -not -name 'outputs' -exec rm -rf {} +
cp -a "$EXTRACTED/." "$GPTR_DIR/"
printf '%s\n' "$GPTR_VERSION" > "$MARKER"

log "gptr 源码已就绪: $GPTR_VERSION ($GPTR_DIR)"
