#!/usr/bin/env bash
# SQLite 一致性备份 + Restic 加密上传。
# SQLite 开启 WAL 后不能直接复制主库文件，必须使用 Online Backup API。
set -euo pipefail

REASON="${1:-scheduled}"
DEPLOY_DIR="${DEPLOY_DIR:-/opt/airadar/deploy}"
DATA_DIR="${DATA_DIR:-/opt/airadar/data}"
BACKUP_DIR="$DATA_DIR/backups"
STAMP=$(date +%Y%m%d-%H%M%S)
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# shellcheck source=lib-common.sh
source "$SCRIPT_DIR/lib-common.sh"

log() { printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*"; }

mkdir -p "$BACKUP_DIR"
SNAPSHOT_DIR="$BACKUP_DIR/snapshot-$STAMP"
mkdir -p "$SNAPSHOT_DIR"

log "===== 备份开始 (reason=$REASON) ====="

# --- SQLite 一致性快照 ---
# 注意：不要写成 `ps ... | grep -q airadar-api`。grep -q 命中后会立即退出，
# ps 收到 SIGPIPE 返回非 0，在 set -o pipefail 下会让整个条件为假，
# 导致快照分支被静默跳过。改成先取变量再匹配。
RUNNING_SERVICES="$(airadar_compose -f "$DEPLOY_DIR/compose.yml" ps --services --status running 2>/dev/null || true)"
if [[ "$RUNNING_SERVICES" == *"airadar-api"* ]]; then
  log "使用运行中的 API 容器生成 SQLite 一致性快照"
  airadar_compose -f "$DEPLOY_DIR/compose.yml" exec -T airadar-api python -c "
import os, sqlite3
db = os.environ.get('DATABASE_URL', '').replace('sqlite:///', '')
target = os.environ.get('BACKUP_TARGET', '/tmp/airadar-snapshot.db')
source = sqlite3.connect(db)
dest = sqlite3.connect(target)
source.backup(dest)
dest.close()
source.close()
print(target)
" >/dev/null 2>&1 || true

  # 从容器复制出快照
  # 用单行 python -c：多行代码经 sudo + compose exec 传参时容易被截断。
  SNAP_PY='import os,sqlite3;db=os.environ.get("DATABASE_URL","").replace("sqlite:///","");s=sqlite3.connect(db);d=sqlite3.connect("/tmp/airadar-snapshot.db");s.backup(d);d.close();s.close()'
  if airadar_compose -f "$DEPLOY_DIR/compose.yml" exec -T airadar-api \
      python -c "$SNAP_PY" 2>/dev/null; then
    airadar_compose -f "$DEPLOY_DIR/compose.yml" exec -T airadar-api cat /tmp/airadar-snapshot.db \
      > "$SNAPSHOT_DIR/airadar.db" 2>/dev/null || true
    airadar_compose -f "$DEPLOY_DIR/compose.yml" exec -T airadar-api rm -f /tmp/airadar-snapshot.db || true
  fi
fi

# 容器不可用时的降级方案：使用 sqlite3 CLI 的 .backup
if [[ ! -s "$SNAPSHOT_DIR/airadar.db" ]]; then
  log "容器快照不可用，尝试 sqlite3 .backup 降级方案"
  if command -v sqlite3 >/dev/null && [[ -f "$DATA_DIR/sqlite/airadar.db" ]]; then
    sqlite3 "$DATA_DIR/sqlite/airadar.db" ".backup '$SNAPSHOT_DIR/airadar.db'" || true
  fi
fi

if [[ -s "$SNAPSHOT_DIR/airadar.db" ]]; then
  log "SQLite 一致性快照已生成"
  if command -v sqlite3 >/dev/null; then
    if sqlite3 "$SNAPSHOT_DIR/airadar.db" "PRAGMA integrity_check;" | grep -q "^ok$"; then
      log "快照完整性检查通过"
    else
      log "快照完整性检查失败"
      exit 1
    fi
  fi
else
  log "未能生成 SQLite 快照"
  exit 1
fi

# --- 证据与报告 ---
for dir in evidence reports; do
  if [[ -d "$DATA_DIR/$dir" ]]; then
    cp -a "$DATA_DIR/$dir" "$SNAPSHOT_DIR/" 2>/dev/null || true
  fi
done
log "证据与报告已复制"

# --- Restic 上传 ---
if [[ -f "${ENV_DIR:-/opt/airadar/env}/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "${ENV_DIR:-/opt/airadar/env}/.env"
  set +a
fi

if [[ -n "${RESTIC_REPOSITORY:-}" ]] && command -v restic >/dev/null; then
  export RESTIC_PASSWORD="${RESTIC_PASSWORD:-}"
  if restic -r "$RESTIC_REPOSITORY" snapshots >/dev/null 2>&1; then
    if restic -r "$RESTIC_REPOSITORY" backup "$SNAPSHOT_DIR" \
        --tag "reason=$REASON" --tag "stamp=$STAMP" --tag "airadar" 2>&1 | tail -5; then
      log "Restic 上传成功"

      # 保留策略：7 个日备份 + 4 个周备份
      restic -r "$RESTIC_REPOSITORY" forget \
        --keep-daily 7 --keep-weekly 4 --prune 2>&1 | tail -3 || true
      log "保留策略已应用 (7 日 + 4 周)"
    else
      log "Restic 上传失败"
      exit 1
    fi
  else
    log "Restic 仓库不可访问: $RESTIC_REPOSITORY"
    exit 1
  fi
else
  log "未配置 Restic 仓库或未安装 restic，跳过异地上传（本地快照保留）"
fi

log "===== 备份完成: $SNAPSHOT_DIR ====="
exit 0
