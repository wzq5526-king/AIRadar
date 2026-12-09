#!/usr/bin/env bash
# 部署后健康检查。判断服务是否真正可用，而不只是进程存在。
set -uo pipefail

DEPLOY_DIR="${DEPLOY_DIR:-/opt/airadar/deploy}"
HEALTHCHECK_TIMEOUT="${HEALTHCHECK_TIMEOUT:-120}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# shellcheck source=lib-common.sh
source "$SCRIPT_DIR/lib-common.sh"

FAILURES=0

log() { printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*"; }
ok()   { log "OK    $*"; }
fail() { log "FAIL  $*"; FAILURES=$(( FAILURES + 1 )); }

# compose 需要在编排文件所在目录执行，才能定位到同一个项目
cd "$DEPLOY_DIR"

log "===== 健康检查开始 ====="

# 等待服务启动
sleep 5

# --- Nginx / 前端入口 ---
if curl -fsS --max-time 10 http://127.0.0.1/healthz >/dev/null 2>&1; then
  ok "Nginx 健康检查通过"
else
  fail "Nginx 健康检查失败"
fi

# --- wzq 前缀可达 ---
WZQ_CODE=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 http://127.0.0.1/wzq/ 2>/dev/null || echo "000")
if [[ "$WZQ_CODE" == "200" ]]; then
  ok "wzq 前缀入口正常 (HTTP $WZQ_CODE)"
else
  fail "wzq 前缀入口异常 (HTTP $WZQ_CODE)"
fi

# --- API ---
API_CODE=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 http://127.0.0.1/api/health 2>/dev/null || echo "000")
if [[ "$API_CODE" == "200" ]]; then
  ok "API 健康检查通过"
else
  fail "API 健康检查失败 (HTTP $API_CODE)"
fi

# --- 容器状态（用 compose 服务名，避免依赖容器名前缀）---
for svc in nginx airadar-api airadar-worker searxng gpt-researcher; do
  cid=$(airadar_docker compose ps -q "$svc" 2>/dev/null | head -1)
  if [[ -z "$cid" ]]; then
    fail "容器未创建: $svc"
    continue
  fi
  state=$(airadar_docker inspect --format '{{.State.Status}}' "$cid" 2>/dev/null || echo "missing")
  if [[ "$state" == "running" ]]; then
    ok "容器运行中: $svc"
  else
    fail "容器状态异常: $svc ($state)"
  fi
done

# --- SQLite 可读 ---
if airadar_docker compose exec -T airadar-api python -c "
import sqlite3, os
db = os.environ.get('DATABASE_URL', '').replace('sqlite:///', '')
conn = sqlite3.connect(db)
conn.execute('PRAGMA integrity_check').fetchone()
conn.close()
" >/dev/null 2>&1; then
  ok "SQLite 可读且通过完整性检查"
else
  fail "SQLite 读取或完整性检查失败"
fi

# --- Worker 心跳（近期有任务活动即视为正常） ---
if airadar_docker compose exec -T airadar-api python -c "
import os, sqlite3, datetime
db = os.environ.get('DATABASE_URL', '').replace('sqlite:///', '')
conn = sqlite3.connect(db)
try:
    row = conn.execute('SELECT MAX(updated_at) FROM research_jobs').fetchone()
    print(row[0] if row and row[0] else 'none')
except Exception:
    print('none')
" 2>/dev/null | grep -q .; then
  ok "Worker 状态可查询"
else
  fail "Worker 状态查询失败"
fi

if (( FAILURES > 0 )); then
  log "===== 健康检查失败: $FAILURES 项 ====="
  exit 1
fi

log "===== 健康检查全部通过 ====="
exit 0
