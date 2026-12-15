#!/usr/bin/env bash
# Proves a dump can be restored: loads it into a throwaway database and counts rows.
#
#   deploy/verify_restore.sh /var/backups/kopiyka/kopiyka-20261215T031500Z.dump
#
# Needs a PostgreSQL role that may create databases. PGHOST/PGUSER/PGPASSWORD as usual.
set -euo pipefail

dump="${1:?path to a .dump file}"
name="kopiyka_restore_check_$$"
trap 'dropdb --if-exists "$name"' EXIT

createdb "$name"
pg_restore --no-owner --dbname="$name" "$dump"

for table in users expenses receipts exchange_rates; do
  count="$(psql --tuples-only --no-align --dbname="$name" -c "SELECT count(*) FROM $table")"
  echo "$table: $count rows"
done
revision="$(psql --tuples-only --no-align --dbname="$name" -c 'SELECT version_num FROM alembic_version')"
echo "alembic revision: $revision"
echo "restore OK"
