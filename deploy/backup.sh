#!/usr/bin/env bash
# Back up the LexGraph PostgreSQL database.
#
# Usage:  ./deploy/backup.sh
# Cron:   15 3 * * * /opt/lexgraph/deploy/backup.sh >> /var/log/lexgraph-backup.log 2>&1
#
# Restore:
#   gunzip -c backups/lexgraph-YYYY-MM-DD-HHMMSS.sql.gz \
#     | docker compose -f compose.prod.yaml exec -T db psql -U lexgraph -d lexgraph

set -euo pipefail

cd "$(dirname "$0")/.."

BACKUP_DIR="${BACKUP_DIR:-backups}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"
STAMP="$(date +%F-%H%M%S)"
OUT="${BACKUP_DIR}/lexgraph-${STAMP}.sql.gz"

mkdir -p "$BACKUP_DIR"

docker compose -f compose.prod.yaml exec -T db \
  pg_dump --clean --if-exists -U lexgraph -d lexgraph \
  | gzip -9 > "$OUT"

find "$BACKUP_DIR" -name 'lexgraph-*.sql.gz' -mtime "+${RETENTION_DAYS}" -delete

echo "backup written: $OUT"
