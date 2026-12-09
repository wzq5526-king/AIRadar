#!/usr/bin/env bash
# 把指定 Git 提交同步到服务器源码目录。
#
# 服务器所在网络无法直连 github.com 的 git 协议，但 codeload 可用，
# 因此这里按 tarball 方式下载并解压，失败时调用方应改用
# “CI 打包 → scp 上传” 的方式。
set -euo pipefail

REF="${1:?必须提供 Git 提交或标签}"
SOURCE_DIR="${SOURCE_DIR:-/opt/airadar/src}"
SOURCE_REPO_URL="${SOURCE_REPO_URL:-https://github.com/wzq5526-king/AIRadar.git}"
LOG_DIR="${LOG_DIR:-/opt/airadar/logs}"
MARKER="$SOURCE_DIR/.airadar-src"

mkdir -p "$LOG_DIR"

log() { printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*"; }

# codeload 使用 owner/repo 形式，这里从仓库地址推导
SLUG="${SOURCE_REPO_URL#https://github.com/}"
SLUG="${SLUG%.git}"
TARBALL_URL="https://codeload.github.com/${SLUG}/tar.gz/${REF}"

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

log "下载源码包: $TARBALL_URL"
curl -fsSL --max-time 300 --retry 3 --retry-delay 5 "$TARBALL_URL" -o "$TMP_DIR/src.tar.gz"

mkdir -p "$SOURCE_DIR"
tar -xzf "$TMP_DIR/src.tar.gz" -C "$SOURCE_DIR" --strip-components=1
printf '%s\n' "$REF" > "$MARKER"

log "源码已就绪: $REF ($SOURCE_DIR)"
