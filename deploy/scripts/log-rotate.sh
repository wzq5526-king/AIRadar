#!/usr/bin/env bash
# 容器日志归档与保留。
#
# 背景：Docker 默认用 json-file 驱动，日志绑定在容器 ID 上——
# 容器一旦重建（每次部署都会重建），旧日志目录随之删除，
# 历史日志全部丢失。max-file/max-size 只能限制单容器内的大小，
# 跨容器生命周期保留必须归档到宿主机目录。
#
# 做法：每天把各容器的日志导出成带日期的文本文件，
# 保留最近 12 天（可配），更早的自动删除。
# 导出用 docker logs 而非直接读 json 文件——后者依赖容器 ID 路径，
# 容器重建后路径就变了，且文件格式随 Docker 版本变化。
set -euo pipefail

DEPLOY_DIR="${DEPLOY_DIR:-/opt/airadar/deploy}"
LOG_DIR="${LOG_DIR:-/opt/airadar/logs/containers}"
# 保留天数：12 天。
RETENTION_DAYS="${LOG_RETENTION_DAYS:-12}"
# 归档文件名带时分秒，同一天可多次归档而不互相覆盖。
STAMP="$(date +%Y%m%d-%H%M%S)"
DAY="$(date +%Y%m%d)"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# shellcheck source=lib-common.sh
source "$SCRIPT_DIR/lib-common.sh"

log() { printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*"; }

mkdir -p "$LOG_DIR"

# 需要归档的容器：只归档本项目自己的服务，不碰其它容器。
SERVICES=(
  airadar-api
  airadar-worker
  nginx
  searxng
  gpt-researcher
)

log "===== 日志归档开始 (保留 ${RETENTION_DAYS} 天) ====="

ARCHIVED=0
for service in "${SERVICES[@]}"; do
  # 找到该 compose 服务对应的容器 ID（可能有多副本，取第一个）
  cid="$(airadar_compose -f "$DEPLOY_DIR/compose.yml" ps -q "$service" 2>/dev/null | head -1 || true)"
  if [[ -z "$cid" ]]; then
    log "跳过 $service：容器未运行"
    continue
  fi

  out="$LOG_DIR/${service}-${STAMP}.log"
  # 导出上一次归档之后的增量（用日志时间戳做游标更准，
  # 这里用 --since 配合上次归档时间戳文件）
  since_file="$LOG_DIR/.${service}.last"
  since="24h"
  if [[ -f "$since_file" ]]; then
    since="$(cat "$since_file")"
  fi

  if airadar_docker logs --since "$since" "$cid" > "$out" 2>/dev/null; then
    SIZE="$(wc -c < "$out")"
    LINES="$(wc -l < "$out")"
    log "归档 $service -> $(basename "$out")  ${LINES} 行 / ${SIZE} 字节"
    ARCHIVED=$((ARCHIVED + 1))
    # 记录本次归档的起点时间，供下次增量导出
    date -u '+%Y-%m-%dT%H:%M:%SZ' > "$since_file"
  else
    log "归档 $service 失败"
    rm -f "$out"
  fi
done

# --- 清理过期归档 ---
if [[ "$RETENTION_DAYS" -gt 0 ]]; then
  # 按文件名里的日期判断过期，而不是 mtime——归档文件的 mtime 会被
  # 后续操作改写，用它判断会导致该删的没删、或者误删新文件。
  DELETED=0
  while IFS= read -r file; do
    [[ -f "$file" ]] || continue
    name="$(basename "$file")"
    # 文件名形如 <service>-YYYYMMDD-HHMMSS.log，
    # 日期是倒数第二段（用 grep -oE 取出，避免服务名带横线时切错）。
    file_day="$(echo "$name" | grep -oE '[0-9]{8}-[0-9]{6}\.log$' | cut -d- -f1)"
    [[ -n "$file_day" ]] || continue
    # 解析 YYYYMMDD；解析失败就跳过，不冒险删
    file_epoch="$(date -d "${file_day:0:4}-${file_day:4:2}-${file_day:6:2}" +%s 2>/dev/null || echo '')"
    [[ -n "$file_epoch" ]] || continue
    today_epoch="$(date +%s)"
    age_days=$(( (today_epoch - file_epoch) / 86400 ))
    if [[ "$age_days" -ge "$RETENTION_DAYS" ]]; then
      rm -f "$file"
      DELETED=$((DELETED + 1))
    fi
  done < <(find "$LOG_DIR" -name '*-[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]-[0-9][0-9][0-9][0-9][0-9][0-9].log' -type f 2>/dev/null)
  if [[ "$DELETED" -gt 0 ]]; then
    log "清理过期日志 $DELETED 个文件（保留 ${RETENTION_DAYS} 天）"
  fi
fi

# 统计占用
TOTAL="$(du -sh "$LOG_DIR" 2>/dev/null | cut -f1)"
log "===== 日志归档完成：$ARCHIVED 个服务，当前占用 ${TOTAL:-未知} ====="
exit 0
