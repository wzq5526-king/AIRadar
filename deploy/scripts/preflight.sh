#!/usr/bin/env bash
# 部署前检查。阻断项失败时以非零码退出。
set -euo pipefail

TAG="${1:?必须提供镜像版本}"
LOG_DIR="${LOG_DIR:-/opt/airadar/logs}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# shellcheck source=lib-common.sh
source "$SCRIPT_DIR/lib-common.sh"

mkdir -p "$LOG_DIR"
LOG_FILE="$LOG_DIR/preflight-$(date +%Y%m%d-%H%M%S).log"

FAILED=0
WARNINGS=0

log() { printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" | tee -a "$LOG_FILE"; }

ok()    { log "OK    $*"; }
warn()  { log "WARN  $*"; WARNINGS=$((WARNINGS + 1)); }
fail()  { log "FAIL  $*"; FAILED=$((FAILED + 1)); }

log "===== Preflight 开始 (tag=$TAG) ====="

# --- 系统 ---
if [[ -r /etc/os-release ]]; then
  . /etc/os-release
  log "系统: ${PRETTY_NAME:-unknown}"
  [[ "${VERSION_ID:-}" == "24.04" ]] || warn "建议使用 Ubuntu 24.04，当前为 ${VERSION_ID:-unknown}"
fi

# --- 资源 ---
CPU=$(nproc)
MEM_GB=$(awk '/MemTotal/ {printf "%d", $2/1024/1024}' /proc/meminfo)
DISK_GB=$(df -BG --output=size / | tail -1 | tr -dc '0-9')
log "资源: ${CPU} 核 / ${MEM_GB}GB 内存 / 根分区 ${DISK_GB}GB"

(( CPU >= 2 )) || fail "CPU 少于 2 核"
(( MEM_GB >= 4 )) || fail "内存少于 4GB，建议 8GB"
(( DISK_GB >= 30 )) || fail "根分区剩余空间不足 30GB"

SWAP_ON="$(swapon --show 2>/dev/null || true)"
if [[ -z "$SWAP_ON" ]]; then
  warn "未配置 Swap，建议配置 2-4GB 应急 Swap"
else
  ok "Swap 已启用"
fi

# --- 时区与时间同步 ---
TZ_NAME=$(timedatectl show -p Timezone --value 2>/dev/null || echo unknown)
log "时区: $TZ_NAME"
[[ "$TZ_NAME" == "Asia/Shanghai" ]] || warn "时区不是 Asia/Shanghai，当前 $TZ_NAME"

if command -v timedatectl >/dev/null; then
  SYNC=$(timedatectl show -p NTPSynchronized --value 2>/dev/null || echo unknown)
  [[ "$SYNC" == "yes" ]] || warn "时间未同步（NTP=$SYNC）"
fi

# --- Docker ---
if command -v docker >/dev/null; then
  ok "Docker: $(airadar_docker --version)"
else
  fail "Docker 未安装"
fi

if airadar_docker compose version >/dev/null 2>&1; then
  ok "Docker Compose: $(airadar_docker compose version | head -1)"
else
  fail "Docker Compose v2 不可用"
fi

# --- 目录可写 ---
# 数据目录由容器内用户（uid 10001）写入，部署账号只需要能读取；
# 需要写入的是部署账号自己的目录。
for dir in /opt/airadar/deploy /opt/airadar/src /opt/airadar/logs \
           /opt/airadar/env /opt/airadar/data/backups; do
  if [[ -d "$dir" && -w "$dir" ]]; then
    ok "目录可写: $dir"
  else
    fail "目录不存在或不可写: $dir"
  fi
done

# --- 数据目录存在性 ---
for dir in /opt/airadar/data/sqlite /opt/airadar/data/evidence \
           /opt/airadar/data/cache /opt/airadar/data/reports; do
  if [[ -d "$dir" ]]; then
    ok "数据目录存在: $dir"
  else
    fail "数据目录不存在: $dir"
  fi
done

# --- 配置文件 ---
if [[ -f /opt/airadar/env/.env ]]; then
  ok "配置文件存在: /opt/airadar/env/.env"
  if grep -qE '^LLM_API_KEY=.+' /opt/airadar/env/.env 2>/dev/null || true; then
    ok "LLM_API_KEY 已配置"
  else
    warn "LLM_API_KEY 未配置，学习卡与深研将不可用"
  fi
else
  fail "缺少 /opt/airadar/env/.env"
fi

# --- 端口 ---
LISTEN_80="$(ss -lnt 2>/dev/null | grep -E ':80\s' || true)"
if [[ -n "$LISTEN_80" ]]; then
  ok "80 端口已被占用（可能是既有 Nginx），部署前需确认复用或冲突"
else
  ok "80 端口可用"
fi

# --- 镜像可达性 ---
REGISTRY="${AIRADAR_REGISTRY:-docker.io}"
for image in "airadar/api:${TAG}" "airadar/web:${TAG}"; do
  FULL="${REGISTRY}/${image}"
  if airadar_docker manifest inspect "$FULL" >/dev/null 2>&1; then
    ok "镜像可访问: $FULL"
  else
    warn "无法访问镜像（可能尚未推送或本地已有）: $FULL"
  fi
done

# --- 外部依赖连通性 ---
check_http() {
  local name="$1" url="$2"
  local code
  code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 12 "$url" 2>/dev/null) || code=""
  if [[ "$code" =~ ^[0-9]{3}$ ]] && [[ "$code" != "000" ]]; then
    ok "$name 可达 ($code): $url"
  else
    warn "$name 不可达: $url"
  fi
}

check_http "GitHub API" "https://api.github.com"
check_http "GitHub" "https://github.com"

# --- 备份仓库 ---
if [[ -f /opt/airadar/env/.env ]] && grep -qE '^RESTIC_REPOSITORY=.+' /opt/airadar/env/.env 2>/dev/null || true; then
  ok "Restic 仓库已配置"
else
  warn "RESTIC_REPOSITORY 未配置，部署前备份无法上传到异地存储"
fi

log "----- 汇总: 阻断 $FAILED 项, 警告 $WARNINGS 项 -----"

if (( FAILED > 0 )); then
  log "===== Preflight 失败，阻断部署 ====="
  exit 1
fi

log "===== Preflight 通过 ====="
exit 0
