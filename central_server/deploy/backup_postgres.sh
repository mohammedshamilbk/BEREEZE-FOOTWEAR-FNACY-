#!/usr/bin/env bash
# central_server/deploy/backup_postgres.sh
# Daily PostgreSQL backup with 30-day retention.
# Schedule via cron: 0 2 * * * /opt/bereeze/central_server/deploy/backup_postgres.sh

set -euo pipefail

BACKUP_DIR="${BACKUP_DIR:-/opt/bereeze/backups}"
CONTAINER_NAME="${CONTAINER_NAME:-bereeze_central_pg}"
PG_USER="${POSTGRES_USER:-bereeze_admin}"
PG_DB="${POSTGRES_DB:-bereeze_central}"
RETENTION_DAYS="${RETENTION_DAYS:-30}"

mkdir -p "$BACKUP_DIR"
STAMP="$(date -u +%Y%m%d_%H%M%S)"
OUT_FILE="${BACKUP_DIR}/bereeze_central_${STAMP}.sql.gz"

docker exec -t "$CONTAINER_NAME" pg_dump -U "$PG_USER" -d "$PG_DB" --no-owner --clean --if-exists | gzip > "$OUT_FILE"

find "$BACKUP_DIR" -name "bereeze_central_*.sql.gz" -mtime +"$RETENTION_DAYS" -delete
echo "Backup written: $OUT_FILE"
