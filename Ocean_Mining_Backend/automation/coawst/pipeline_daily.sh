#!/bin/bash
# COAWST 日批次：远程下载 -> 点级入库 -> 删除原始大文件
# 用法: bash pipeline_daily.sh 20261127 20261128 ...
set -u

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# 本机配置放在同目录 .env（已被 .gitignore 忽略），模板见 .env.example
if [ -f "$HERE/.env" ]; then . "$HERE/.env"; fi

: "${COAWST_SSH_KEY:?缺少 COAWST_SSH_KEY（SSH 私钥路径）}"
: "${COAWST_SSH_HOST:?缺少 COAWST_SSH_HOST（user@host）}"
: "${COAWST_DB_PASSWORD:?缺少 COAWST_DB_PASSWORD}"

COAWST_SSH_PORT="${COAWST_SSH_PORT:-22}"
COAWST_REMOTE_ROOT="${COAWST_REMOTE_ROOT:-/work/home/dcm_ylx/Forecast/COAWST}"
COAWST_DATA_ROOT="${COAWST_DATA_ROOT:-/e/OceanMiningData}"
COAWST_PYTHON="${COAWST_PYTHON:-python}"
DB_HOST="${COAWST_DB_HOST:-127.0.0.1}"
DB_PORT="${COAWST_DB_PORT:-5432}"
DB_NAME="${COAWST_DB_NAME:-ship_monitoring}"
DB_USER="${COAWST_DB_USER:-postgres}"

KEY="$COAWST_SSH_KEY"
HOST="$COAWST_SSH_HOST"
PORT="$COAWST_SSH_PORT"
SSHOPT="-i $KEY -p $PORT -o BatchMode=yes -o ConnectTimeout=20 -o UserKnownHostsFile=/dev/null -o StrictHostKeyChecking=no -o ServerAliveInterval=30"

REMOTE_ROOT="$COAWST_REMOTE_ROOT"
BASE="$COAWST_DATA_ROOT"
PY="$COAWST_PYTHON"
SCRIPT="$HERE/build_point_forecasts.py"
export PYTHONPATH="$HERE/.pydeps"
export PGPASSWORD="$COAWST_DB_PASSWORD"
export PGCLIENTENCODING=UTF8
LOG="$BASE/pipeline.log"

log() { echo "[$(date '+%F %T')] $*" | tee -a "$LOG"; }

# 0=存在, 1=不存在, 2=连接异常（不能当作不存在）
exists() {
  local out
  for i in 1 2 3; do
    out=$(ssh $SSHOPT "$HOST" "test -f '$1' && echo YES || echo NO" 2>/dev/null | tr -d '\r')
    case "$out" in
      YES) return 0;;
      NO)  return 1;;
    esac
    sleep 8
  done
  return 2
}

# 返回 0=下载成功, 1=失败（连接/传输）, 2=远端确实不存在（允许，要素写 NULL）
fetch_if() {
  exists "$1"; local e=$?
  if [ $e -eq 2 ]; then log "  SSH ERROR probing $(basename "$1")"; return 1; fi
  if [ $e -eq 1 ]; then log "  ABSENT $(basename "$1")"; return 2; fi
  fetch "$1" "$2"
}

fetch() {
  local remote="$1" local="$2"
  local size have mb skipped
  size=""
  for i in 1 2 3; do
    size=$(ssh $SSHOPT "$HOST" "stat -c %s '$remote'" 2>/dev/null | tr -d '\r')
    [ -n "$size" ] && break
    sleep 8
  done
  if [ -z "$size" ]; then log "  SSH ERROR stat $(basename "$remote")"; return 1; fi
  if [ -f "$local" ] && [ "$(stat -c %s "$local" 2>/dev/null)" = "$size" ]; then
    log "  SKIP $(basename "$local")"; return 0
  fi
  local part="$local.part"
  for attempt in 1 2 3 4 5 6; do
    have=$(stat -c %s "$part" 2>/dev/null || echo 0)
    if [ "$have" -ge "$size" ]; then mv -f "$part" "$local"; log "  OK $(basename "$local") $size"; return 0; fi
    mb=$((have / 1048576)); skipped=$((mb * 1048576))
    if [ "$skipped" -gt 0 ]; then
      log "  RESUME $(basename "$local") from ${mb}MB (try $attempt)"
      # .part 可能不是 1MB 整数倍，先截断到 MB 边界，否则续写会重复一段造成文件损坏
      truncate -s "$skipped" "$part" 2>/dev/null
      ssh $SSHOPT "$HOST" "dd if='$remote' bs=1048576 skip=$mb 2>/dev/null" >> "$part" 2>/dev/null
    else
      log "  GET $(basename "$local") $size bytes (try $attempt)"
      ssh $SSHOPT "$HOST" "cat '$remote'" > "$part" 2>/dev/null
    fi
    sleep 5
  done
  log "  FAIL $(basename "$local")"; return 1
}

for D in "$@"; do
  Y=${D:0:4}; M=${D:4:2}; DD=${D:6:2}
  T="$BASE/$D"
  mkdir -p "$T"
  log "===== $D START free=$(df -h /e | tail -1 | awk '{print $4}')"
  ok=1; got=0
  REMOTES=("$REMOTE_ROOT/$D/wrfout_d01_${Y}-${M}-${DD}_00:00:00" "$REMOTE_ROOT/$D/roms_his.nc")
  LOCALS=("$T/wrfout_d01_${Y}-${M}-${DD}_00_00_00" "$T/roms_his.nc")
  for e in hs pp dp hw; do
    REMOTES+=("$REMOTE_ROOT/$D/wave.$e"); LOCALS+=("$T/wave.$e")
  done
  for i in "${!REMOTES[@]}"; do
    fetch_if "${REMOTES[$i]}" "${LOCALS[$i]}"; rc=$?
    if [ $rc -eq 0 ]; then got=$((got+1)); elif [ $rc -eq 1 ]; then ok=0; fi
  done
  logname=$(ssh $SSHOPT "$HOST" "ls -1 $REMOTE_ROOT/$D 2>/dev/null | grep coawst_full | head -1" 2>/dev/null | tr -d '\r')
  if [ -n "$logname" ]; then fetch_if "$REMOTE_ROOT/$D/$logname" "$T/$logname" >/dev/null 2>&1 || true; fi

  if [ "$ok" -ne 1 ]; then log "===== $D DOWNLOAD FAILED (file existed but transfer error), skip"; continue; fi
  if [ "$got" -eq 0 ]; then log "===== $D NO ELEMENT FILES, skip"; continue; fi
  log "===== $D got $got files"

  log "===== $D BUILD"
  if ! "$PY" -u "$SCRIPT" --date "$D" --out "$BASE/sql/point_forecasts_$D.sql" >> "$LOG" 2>&1; then
    log "===== $D BUILD FAILED"; continue
  fi

  log "===== $D INSERT"
  if ! psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -v ON_ERROR_STOP=1 \
        -f "$BASE/sql/point_forecasts_$D.sql" >> "$LOG" 2>&1; then
    log "===== $D INSERT FAILED"; continue
  fi

  log "===== $D INSERTED, removing raw"
  find "$T" -maxdepth 1 -name 'wrfout_d01_*' -delete
  rm -f "$T/roms_his.nc"
  log "===== $D DONE free=$(df -h /e | tail -1 | awk '{print $4}')"
done

log "===== ALL DONE"
