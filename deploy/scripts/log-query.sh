#!/usr/bin/env bash
# 查询归档的容器日志。
#
# 用法：
#   log-query.sh                          列出所有可用日期与服务
#   log-query.sh <YYYYMMDD>               查看某天的全部服务日志
#   log-query.sh <YYYYMMDD> <service>     查看某天某个服务的日志
#   log-query.sh --tail <service> [N]     查看某服务最近 N 行（实时日志）
#   log-query.sh --find <关键词>          在归档里搜关键词（当天全部）
set -euo pipefail

LOG_DIR="${LOG_DIR:-/opt/airadar/logs/containers}"

log() { printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*"; }

if [[ ! -d "$LOG_DIR" ]]; then
  log "日志目录不存在：$LOG_DIR（可能尚未执行过归档）"
  exit 0
fi

# --- --tail：看实时日志 ---
if [[ "${1:-}" == "--tail" ]]; then
  SERVICE="${2:-airadar-api}"
  LINES="${3:-100}"
  SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  DEPLOY_DIR="${DEPLOY_DIR:-/opt/airadar/deploy}"
  # shellcheck source=lib-common.sh
  source "$SCRIPT_DIR/lib-common.sh"
  CID="$(airadar_compose -f "$DEPLOY_DIR/compose.yml" ps -q "$SERVICE" 2>/dev/null | head -1 || true)"
  if [[ -z "$CID" ]]; then
    log "服务 $SERVICE 未运行"
    exit 1
  fi
  airadar_docker logs --tail "$LINES" "$CID" 2>&1
  exit 0
fi

# --- --find：在当天归档里搜关键词 ---
if [[ "${1:-}" == "--find" ]]; then
  KEYWORD="${2:-}"
  if [[ -z "$KEYWORD" ]]; then
    log "用法：log-query.sh --find <关键词>"
    exit 1
  fi
  grep -rn -- "$KEYWORD" "$LOG_DIR" 2>/dev/null | tail -100
  exit 0
fi

# --- 无参数：列出可用归档 ---
if [[ -z "${1:-}" ]]; then
  DATES="$(ls -1 "$LOG_DIR" 2>/dev/null | grep -oE '[0-9]{8}-[0-9]{6}\.log$' | cut -d- -f1 | sort -u | tr '\n' ' ')"
  if [[ -z "${DATES:-}" ]]; then
    log "暂无归档日志"
    exit 0
  fi
  log "可用日期：$DATES"
  log "服务列表：$(ls -1 "$LOG_DIR" 2>/dev/null | sed -E 's/-[0-9]{8}-[0-9]{6}\.log$//' | sort -u | tr '\n' ' ')"
  log "总占用：$(du -sh "$LOG_DIR" 2>/dev/null | cut -f1)"
  exit 0
fi

DAY="$1"
SERVICE="${2:-}"

if [[ -n "$SERVICE" ]]; then
  FILES=$(ls -1 "$LOG_DIR/${SERVICE}-${DAY}"-*.log 2>/dev/null || true)
  if [[ -z "$FILES" ]]; then
    log "无 $DAY 的 $SERVICE 归档"
    exit 1
  fi
  for file in $FILES; do
    printf '\n========== %s ==========\n' "$(basename "$file")"
    cat "$file"
  done
  exit 0
fi

# 某天的全部服务（按时间顺序拼接）
FOUND=0
for file in $(ls -1 "$LOG_DIR"/*-"$DAY"-*.log 2>/dev/null | sort); do
  FOUND=1
  printf '\n========== %s ==========\n' "$(basename "$file")"
  cat "$file"
done
if [[ "$FOUND" -eq 0 ]]; then
  log "无 $DAY 的归档日志"
fi
exit 0
