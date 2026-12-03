#!/usr/bin/env bash
# M4: Automated PostgreSQL Backup (add to crontab: 0 3 * * * /opt/protoforge/ops/backup_pg.sh)
set -euo pipefail

BACKUP_DIR="${BACKUP_DIR:-/data/protoforge/backups/pg}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"
CONTAINER="${PG_CONTAINER:-protoforge-postgres}"
PG_USER="${POSTGRES_USER:-protoforge}"
PG_DB="${POSTGRES_DB:-protoforge}"

mkdir -p "$BACKUP_DIR"
STAMP=$(date +"%Y%m%d_%H%M%S")
OUT_FILE="${BACKUP_DIR}/protoforge_${STAMP}.sql.gz"

echo "[backup_pg] Dumping ${PG_DB} from ${CONTAINER} -> ${OUT_FILE}"
docker exec "$CONTAINER" pg_dump -U "$PG_USER" -d "$PG_DB" | gzip > "$OUT_FILE"

echo "[backup_pg] Pruning backups older than ${RETENTION_DAYS} days..."
find "$BACKUP_DIR" -name "protoforge_*.sql.gz" -mtime +"$RETENTION_DAYS" -delete
echo "[backup_pg] Done."
