#!/usr/bin/env bash
# Restores a backup set into scratch ClickHouse and Postgres databases, then removes them.
set -euo pipefail
cd "$(dirname "$0")/.."
set -a; . ./.env; set +a
: "${TRACEMELT_BACKUP_PASSWORD:?add TRACEMELT_BACKUP_PASSWORD to .env}"
archive="${1:?usage: scripts/restore-test.sh backups/<name>.zip}"
[ -f "$archive" ] || { echo "no such file: $archive" >&2; exit 1; }
pg_archive="${archive%.zip}.postgres"

db="${TRACEMELT_CLICKHOUSE_DB:-otel}"
scratch="tracemelt_restore_check"
inside="/var/lib/clickhouse/backups/restore-check.zip"
fail=0

case "$TRACEMELT_BACKUP_PASSWORD" in *[!A-Za-z0-9]*) echo "TRACEMELT_BACKUP_PASSWORD may contain only letters and digits" >&2; exit 1;; esac
ch() {
  docker compose exec -T -e BACKUP_PASSWORD="$TRACEMELT_BACKUP_PASSWORD" clickhouse sh -c \
    'clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD" -q "$(printf "%s" "$1" | sed "s/__PW__/$BACKUP_PASSWORD/")"' _ "$1" </dev/null
}
pg() { docker compose exec -T postgres sh -c '"$@"' _ "$@"; }
check() { if [ "$2" = "$3" ]; then echo "PASS  $1 ($3)"; else echo "FAIL  $1: expected $2, got $3"; fail=1; fi; }
cleanup() {
  ch "DROP DATABASE IF EXISTS $scratch SYNC" >/dev/null 2>&1 || true
  docker compose exec -T clickhouse rm -f "$inside" >/dev/null 2>&1 || true
  pg psql --user "$TRACEMELT_POSTGRES_USER" --dbname postgres -c "DROP DATABASE IF EXISTS $scratch WITH (FORCE)" >/dev/null 2>&1 || true
  pg rm -f /tmp/restore-check.postgres >/dev/null 2>&1 || true
}
trap cleanup EXIT

cleanup
docker compose exec -T clickhouse mkdir -p /var/lib/clickhouse/backups
docker compose cp "$archive" "clickhouse:$inside" >/dev/null 2>&1
docker compose exec -T -u root clickhouse chown clickhouse:clickhouse "$inside"

wrong=$(docker compose exec -T clickhouse sh -c \
  'clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD" -q "$1" >/dev/null 2>&1 && echo restored || echo refused' _ \
  "RESTORE DATABASE \`$db\` AS $scratch FROM File('$inside') SETTINGS password = 'not-the-password'" </dev/null)
check "restore with a wrong password is refused" refused "$wrong"
ch "DROP DATABASE IF EXISTS $scratch SYNC" >/dev/null
ch "RESTORE DATABASE \`$db\` AS $scratch FROM File('$inside') SETTINGS password = '__PW__'" >/dev/null
check "restore completed" 1 "$(ch "SELECT count() FROM system.databases WHERE name = '$scratch'")"

echo "ClickHouse rows restored (live count in brackets):"
for table in otel_logs otel_traces otel_metrics_gauge otel_metrics_sum alert_events; do
  restored=$(ch "SELECT count() FROM $scratch.$table" 2>/dev/null || echo missing)
  live=$(ch "SELECT count() FROM \`$db\`.$table" 2>/dev/null || echo missing)
  echo "  $table: $restored ($live)"
done

check "restored logs are not empty"   1 "$(ch "SELECT toUInt8(count() > 0) FROM $scratch.otel_logs")"
check "restored traces are not empty" 1 "$(ch "SELECT toUInt8(count() > 0) FROM $scratch.otel_traces")"
check "a restored log record reads back" 1 "$(ch "SELECT toUInt8(length(Body) > 0 AND ServiceName != '') FROM $scratch.otel_logs ORDER BY Timestamp DESC LIMIT 1")"
check "a restored trace reads back by id" 1 "$(ch "SELECT toUInt8(count() > 0) FROM $scratch.otel_traces WHERE TraceId = (SELECT any(TraceId) FROM $scratch.otel_traces)")"

if [ -f "$pg_archive" ]; then
  docker compose cp "$pg_archive" postgres:/tmp/restore-check.postgres >/dev/null 2>&1
  pg psql --user "$TRACEMELT_POSTGRES_USER" --dbname postgres -c "CREATE DATABASE $scratch" >/dev/null
  pg pg_restore --exit-on-error --no-owner --user "$TRACEMELT_POSTGRES_USER" --dbname "$scratch" /tmp/restore-check.postgres
  check "Postgres restore completed" t "$(pg psql --user "$TRACEMELT_POSTGRES_USER" --dbname "$scratch" -Atc "SELECT to_regclass('rules') IS NOT NULL")"
  echo "Postgres rows restored:"
  for table in users teams service_accounts rules alert_states outbox audit_log; do
    echo "  $table: $(pg psql --user "$TRACEMELT_POSTGRES_USER" --dbname "$scratch" -Atc "SELECT count(*) FROM $table")"
  done
  check "restored alert rules are present" t "$(pg psql --user "$TRACEMELT_POSTGRES_USER" --dbname "$scratch" -Atc "SELECT count(*) > 0 FROM rules")"
else
  echo "SKIP  Postgres state: $pg_archive does not exist (pre-Phase-2 backup)"
fi

[ $fail = 0 ] && echo "restore test: all checks passed" || { echo "restore test: FAILED"; exit 1; }
