#!/usr/bin/env bash
# Backs up ClickHouse telemetry and Postgres application state as one named backup set.
set -euo pipefail
cd "$(dirname "$0")/.."
set -a; . ./.env; set +a
: "${TRACEMELT_BACKUP_PASSWORD:?add TRACEMELT_BACKUP_PASSWORD to .env}"

db="${TRACEMELT_CLICKHOUSE_DB:-otel}"
name="tracemelt-$(date -u +%Y%m%dT%H%M%SZ)"
inside="/var/lib/clickhouse/backups/$name.zip"

case "$TRACEMELT_BACKUP_PASSWORD" in *[!A-Za-z0-9]*) echo "TRACEMELT_BACKUP_PASSWORD may contain only letters and digits" >&2; exit 1;; esac
ch() {
  docker compose exec -T -e BACKUP_PASSWORD="$TRACEMELT_BACKUP_PASSWORD" clickhouse sh -c \
    'clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD" -q "$(printf "%s" "$1" | sed "s/__PW__/$BACKUP_PASSWORD/")"' _ "$1" </dev/null
}

mkdir -p backups
ch "BACKUP DATABASE \`$db\` TO File('$inside') SETTINGS password = '__PW__'" >/dev/null
docker compose cp "clickhouse:$inside" "backups/$name.zip" >/dev/null 2>&1
docker compose exec -T clickhouse rm -f "$inside"

pg_inside="/tmp/$name.postgres"
docker compose exec -T postgres sh -c 'pg_dump --format=custom --user "$POSTGRES_USER" --dbname "$POSTGRES_DB" --file "$1"' _ "$pg_inside"
docker compose cp "postgres:$pg_inside" "backups/$name.postgres" >/dev/null 2>&1
docker compose exec -T postgres rm -f "$pg_inside"
chmod 600 "backups/$name.zip" "backups/$name.postgres"
echo "wrote backups/$name.zip ($(du -h "backups/$name.zip" | cut -f1))"
echo "wrote backups/$name.postgres ($(du -h "backups/$name.postgres" | cut -f1))"
