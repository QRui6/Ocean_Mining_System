#!/bin/bash
# COAWST 每日自动入库
# 逻辑：检查最近 N 天（默认 2 天），数据库缺哪个批次、远程又有文件，就补齐
# 用法：bash daily_update.sh [天数]
# 建议：每天 22:30 跑一次；当天模型没跑完时，第二天会自动补上

set -u

DAYS=${1:-2}
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ -f "$HERE/.env" ]; then . "$HERE/.env"; fi

: "${COAWST_SSH_KEY:?缺少 COAWST_SSH_KEY（SSH 私钥路径）}"
: "${COAWST_SSH_HOST:?缺少 COAWST_SSH_HOST（user@host）}"
: "${COAWST_DB_PASSWORD:?缺少 COAWST_DB_PASSWORD}"

COAWST_SSH_PORT="${COAWST_SSH_PORT:-22}"
COAWST_REMOTE_ROOT="${COAWST_REMOTE_ROOT:-/work/home/dcm_ylx/Forecast/COAWST}"
COAWST_DATA_ROOT="${COAWST_DATA_ROOT:-/e/OceanMiningData}"
DB_HOST="${COAWST_DB_HOST:-127.0.0.1}"
DB_PORT="${COAWST_DB_PORT:-5432}"
DB_NAME="${COAWST_DB_NAME:-ship_monitoring}"
DB_USER="${COAWST_DB_USER:-postgres}"

PIPELINE="$HERE/pipeline_daily.sh"
BASE="$COAWST_DATA_ROOT"
LOG="$BASE/daily_update.log"

KEY="$COAWST_SSH_KEY"
HOST="$COAWST_SSH_HOST"
PORT="$COAWST_SSH_PORT"
SSHOPT="-i $KEY -p $PORT -o BatchMode=yes -o ConnectTimeout=20 -o UserKnownHostsFile=/dev/null -o StrictHostKeyChecking=no"
REMOTE_ROOT="$COAWST_REMOTE_ROOT"

export PGPASSWORD="$COAWST_DB_PASSWORD"
export PGCLIENTENCODING=UTF8

log() { echo "[$(date '+%F %T')] $*" | tee -a "$LOG"; }

# 数据库里是否已有该批次
has_batch() {
  local n
  n=$(psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -At \
        -c "SELECT count(*) FROM point_forecasts_hourly WHERE base_date = DATE '$1';" 2>/dev/null | tr -d ' ')
  [ "${n:-0}" -gt 0 ]
}

# 远程是否存在该日期目录且有 wrfout
remote_ready() {
  ssh $SSHOPT "$HOST" "test -d $REMOTE_ROOT/$1 && ls $REMOTE_ROOT/$1/wrfout_d01_* >/dev/null 2>&1 && echo YES || echo NO" 2>/dev/null | tr -d '\r' | grep -q YES
}

log "===== daily_update start (days=$DAYS)"

PENDING=()
for i in $(seq 0 $((DAYS - 1))); do
  D=$(date -d "-$i day" +%Y%m%d)

  if has_batch "$D"; then
    log "$D 已在库中，跳过"
    continue
  fi

  if ! remote_ready "$D"; then
    log "$D 远程尚未就绪，跳过（次日会重试）"
    continue
  fi

  log "$D 待补"
  PENDING+=("$D")
done

if [ ${#PENDING[@]} -eq 0 ]; then
  log "无待处理批次"
  log "===== daily_update done"
  exit 0
fi

log "开始处理: ${PENDING[*]}"
bash "$PIPELINE" "${PENDING[@]}"
RC=$?

# 结果汇总
for D in "${PENDING[@]}"; do
  n=$(psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -At \
       -c "SELECT count(*) FROM point_forecasts_hourly WHERE base_date = DATE '$D';" 2>/dev/null | tr -d ' ')
  log "$D 入库行数: ${n:-0}"
done

log "===== daily_update done (pipeline rc=$RC)"
exit $RC
