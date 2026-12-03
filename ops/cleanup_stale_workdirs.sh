#!/usr/bin/env bash
# M4: Safe Cleanup of Stale Local SSD Workdirs (> 7 days idle). NEVER touches NAS snapshots or DB.
set -euo pipefail

WORK_DIR="${HOST_WORK_SSD_DIR:-/data/protoforge/work}"
IDLE_DAYS="${IDLE_DAYS:-7}"

if [ ! -d "$WORK_DIR" ]; then
  echo "[cleanup] Work dir $WORK_DIR does not exist; skipping."
  exit 0
fi

echo "[cleanup] Removing project workdirs in $WORK_DIR unmodified for > ${IDLE_DAYS} days..."
find "$WORK_DIR" -mindepth 2 -maxdepth 2 -type d -mtime +"$IDLE_DAYS" -print -exec rm -rf {} +
echo "[cleanup] Done (NAS immutable snapshots untouched)."
