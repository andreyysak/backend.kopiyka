#!/usr/bin/env bash
# Daily backup: a PostgreSQL dump and the receipt files, kept BACKUP_KEEP_DAYS days.
#
#   BACKUP_DIR     where dumps are written (default /var/backups/kopiyka)
#   DATABASE_URL   plain libpq URL, e.g. postgresql://user:pass@localhost/kopiyka
#                  (the asyncpg "+asyncpg" part is removed here)
#   STORAGE_DIR    receipt files (default /var/lib/kopiyka/storage)
#   RCLONE_REMOTE  optional, e.g. b2:kopiyka-backups : dumps and files are copied there too
#
# Cron: 15 3 * * * kopiyka /opt/kopiyka/deploy/backup.sh >> /var/log/kopiyka-backup.log 2>&1
set -euo pipefail

BACKUP_DIR="${BACKUP_DIR:-/var/backups/kopiyka}"
STORAGE_DIR="${STORAGE_DIR:-/var/lib/kopiyka/storage}"
KEEP_DAYS="${BACKUP_KEEP_DAYS:-14}"
: "${DATABASE_URL:?DATABASE_URL is required}"

url="${DATABASE_URL/+asyncpg/}"
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -p "$BACKUP_DIR"
dump="$BACKUP_DIR/kopiyka-$stamp.dump"

# Custom format: compressed, and pg_restore can pick what to restore
pg_dump --format=custom --no-owner --file="$dump.partial" "$url"
mv "$dump.partial" "$dump"
echo "dump written: $dump ($(du -h "$dump" | cut -f1))"

find "$BACKUP_DIR" -name 'kopiyka-*.dump' -mtime "+$KEEP_DAYS" -delete

if [[ -n "${RCLONE_REMOTE:-}" ]]; then
  rclone copy "$dump" "$RCLONE_REMOTE/db/"
  # Receipt files are never rewritten: syncing only adds (and removes what the app removed)
  rclone sync "$STORAGE_DIR" "$RCLONE_REMOTE/storage/"
  rclone delete "$RCLONE_REMOTE/db/" --min-age "${KEEP_DAYS}d"
  echo "copied to $RCLONE_REMOTE"
fi
