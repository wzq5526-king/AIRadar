#!/usr/bin/env bash
# 清理历史 Docker 镜像与构建缓存。
#
# 背景：每次部署都会构建 api / web / trendradar 三个镜像。
# trendradar 单个 1.4GB，攒几个版本就能吃掉十几 GB——
# 实测 /var/lib/containerd 一度涨到 20G，其中大半是早已不用的历史版本。
#
# 策略：每个仓库保留最近 N 个版本（默认 3，够回滚用），其余删除。
# 当前运行中的镜像永不删除。
set -euo pipefail

DEPLOY_DIR="${DEPLOY_DIR:-/opt/airadar/deploy}"
ENV_DIR="${ENV_DIR:-/opt/airadar/env}"
# 每个仓库保留的版本数。3 个足够回滚到上一版或上上版。
KEEP_VERSIONS="${IMAGE_KEEP_VERSIONS:-3}"
# 是否清理构建缓存（prune -a 会删掉所有未使用的缓存层）。
PRUNE_CACHE="${IMAGE_PRUNE_CACHE:-1}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# shellcheck source=lib-common.sh
source "$SCRIPT_DIR/lib-common.sh"

log() { printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*"; }

# 当前部署使用的版本必须保留
CURRENT_TAG=""
if [[ -f "$ENV_DIR/images.env" ]]; then
  # shellcheck disable=SC1091
  source "$ENV_DIR/images.env"
  CURRENT_TAG="${AIRADAR_IMAGE_TAG:-}"
fi

log "===== 镜像清理开始 (保留 $KEEP_VERSIONS 个版本) ====="
if [[ -n "$CURRENT_TAG" ]]; then
  log "当前部署版本: $CURRENT_TAG"
fi

# 正在运行的镜像 ID，永远不删
RUNNING_IDS="$(airadar_docker ps -q 2>/dev/null | xargs -r airadar_docker inspect --format '{{.Image}}' 2>/dev/null || true)"
# 全部容器（包括已停止）引用的镜像，也不删
ALL_CONTAINER_IDS="$(airadar_docker ps -aq 2>/dev/null | xargs -r airadar_docker inspect --format '{{.Image}}' 2>/dev/null || true)"

in_use() {
  local img_id="$1"
  [[ -z "$img_id" ]] && return 1
  [[ "$RUNNING_IDS" == *"$img_id"* ]] && return 0
  [[ "$ALL_CONTAINER_IDS" == *"$img_id"* ]] && return 0
  return 1
}

REPOS=("airadar/api" "airadar/web" "airadar/trendradar" "airadar/gpt-researcher")
DELETED=0

for repo in "${REPOS[@]}"; do
  # 按创建时间倒序取所有该仓库的镜像
  mapfile -t IMAGES < <(
    airadar_docker images "$repo" --format '{{.ID}}|{{.CreatedAt}}|{{.Tag}}' 2>/dev/null \
      | sort -t'|' -k2 -r
  )
  [[ "${#IMAGES[@]}" -eq 0 ]] && continue

  KEPT=0
  for entry in "${IMAGES[@]}"; do
    img_id="${entry%%|*}"
    tag="${entry##*|}"
    # local 标签是本地构建产物，保留一份
    if [[ "$tag" == "local" ]]; then
      continue
    fi
    if [[ "$tag" == "$CURRENT_TAG" ]]; then
      KEPT=$((KEPT + 1))
      continue
    fi
    if [[ "$KEPT" -lt "$KEEP_VERSIONS" ]]; then
      KEPT=$((KEPT + 1))
      continue
    fi
    # 正在被容器使用的跳过
    if in_use "$img_id"; then
      log "跳过 $repo:$tag（容器仍在使用）"
      continue
    fi
    if airadar_docker rmi "$img_id" >/dev/null 2>&1; then
      log "删除 $repo:$tag"
      DELETED=$((DELETED + 1))
    fi
  done
done

# --- 清理无人使用的基础镜像 ---
# 构建 Dockerfile 需要这些基础镜像，删了下次构建要重新拉（慢但不影响正确性）：
#   python:3.12-slim-bookworm  api/gptr/trendradar 的 FROM
#   nginx:1.27-alpine         web 的 runtime FROM
#   node:22-alpine            web 的 builder FROM
# 保留它们，其余无人引用的镜像删掉。
KEEP_BASE_IMAGES=(
  "python:3.12-slim"
  "python:3.12-slim-bookworm"
  "nginx:1.27-alpine"
  "node:22-alpine"
)

mapfile -t ALL_IMAGES < <(
  airadar_docker images --format '{{.ID}}|{{.Repository}}:{{.Tag}}' 2>/dev/null
)
for entry in "${ALL_IMAGES[@]}"; do
  [[ -n "$entry" ]] || continue
  img_id="${entry%%|*}"
  ref="${entry##*|}"

  # 属于上面已处理的仓库就跳过
  skip=0
  for repo in "${REPOS[@]}"; do
    [[ "$ref" == "$repo"* ]] && skip=1 && break
  done
  [[ "$skip" -eq 1 ]] && continue

  # 构建所需的基础镜像保留
  keep=0
  for base in "${KEEP_BASE_IMAGES[@]}"; do
    [[ "$ref" == *"$base" ]] && keep=1 && break
  done
  [[ "$keep" -eq 1 ]] && continue

  # 正在被容器使用的跳过
  if in_use "$img_id"; then
    continue
  fi

  if airadar_docker rmi "$img_id" >/dev/null 2>&1; then
    log "删除闲置镜像 $ref"
    DELETED=$((DELETED + 1))
  fi
done

# --- 构建缓存 ---
if [[ "$PRUNE_CACHE" == "1" ]]; then
  # 先用 prune 删掉悬空层（不删正在使用的）
  if airadar_docker builder prune -f >/dev/null 2>&1; then
    log "构建缓存清理完成（悬空层）"
  fi
  # -a 会删掉所有未被镜像引用的缓存层，下一次构建会慢一点，
  # 但能释放最多空间。定时任务里做是合适的。
  if airadar_docker builder prune -af >/dev/null 2>&1; then
    log "构建缓存清理完成（全部未使用层）"
  fi
fi

log "===== 镜像清理完成：删除 $DELETED 个镜像 ====="

# --- 清理过期的本地备份快照 ---
# 每次部署前会做一次快照。Restic 异地备份目前未配置（RESTIC_REPOSITORY
# 为空），本地快照是唯一副本，所以保留策略偏保守：
#   - 数量上限默认 20 个；
#   - 额外保护：最近 3 天内的快照一律保留，不受数量上限约束。
BACKUP_DIR="${BACKUP_DIR:-/opt/airadar/data/backups}"
KEEP_SNAPSHOTS="${BACKUP_KEEP_SNAPSHOTS:-20}"
PROTECT_DAYS="${BACKUP_PROTECT_DAYS:-3}"
if [[ -d "$BACKUP_DIR" ]]; then
  mapfile -t SNAPSHOTS < <(
    find "$BACKUP_DIR" -maxdepth 1 -type d -name 'snapshot-*' 2>/dev/null | sort -r
  )
  TOTAL=${#SNAPSHOTS[@]}
  REMOVED=0
  INDEX=0
  for snap in "${SNAPSHOTS[@]}"; do
    INDEX=$((INDEX + 1))
    # 数量在上限内，或最近 PROTECT_DAYS 天内的，都保留
    if [[ "$INDEX" -le "$KEEP_SNAPSHOTS" ]]; then
      continue
    fi
    if [[ -n "$(find "$snap" -maxdepth 0 -mtime -"$PROTECT_DAYS" 2>/dev/null)" ]]; then
      continue
    fi
    rm -rf "$snap" && REMOVED=$((REMOVED + 1))
  done
  if [[ "$REMOVED" -gt 0 ]]; then
    log "清理旧备份快照 $REMOVED 个（共 $TOTAL 个，保留最近 $KEEP_SNAPSHOTS 个 + $PROTECT_DAYS 天内全部）"
  fi
fi

# --- 清理 sqlite 目录里的临时备份 ---
# prune-non-ai / prune-expired 会生成 airadar.db.bak-<时间戳>，
# 它们和正式快照重复，且没有清理机制。
SQLITE_DIR="${SQLITE_DIR:-/opt/airadar/data/sqlite}"
if [[ -d "$SQLITE_DIR" ]]; then
  REMOVED=$(find "$SQLITE_DIR" -maxdepth 1 -name 'airadar.db.bak-*' -mtime +1 -delete 2>/dev/null | wc -l)
  if [[ "$REMOVED" -gt 0 ]]; then
    log "清理过期数据库临时备份 $REMOVED 个"
  fi
fi

airadar_docker system df 2>/dev/null | head -6 || true
exit 0
