#!/usr/bin/env bash
# Isolated two-replica ClickHouse replication test. Does not touch the main Compose project.
set -euo pipefail
cd "$(dirname "$0")/.."
compose="docker compose -f deploy/ha/compose.yaml"
cleanup() {
  status=$?
  if [ "$status" != 0 ]; then $compose logs --tail 40 schema-init ch1 ch2 keeper || true; fi
  $compose down -v >/dev/null 2>&1 || true
  exit "$status"
}
trap cleanup EXIT

$compose up -d --build keeper ch1 ch2 >/dev/null
for attempt in $(seq 1 60); do
  if $compose exec -T keeper sh -c 'echo ruok | nc -w 2 127.0.0.1 9181' >/dev/null 2>&1; then break; fi
  sleep 1
done
ch() { $compose exec -T "$1" clickhouse-client -q "$2"; }
for replica in ch1 ch2; do
  for attempt in $(seq 1 60); do
    if ch "$replica" 'SELECT 1' >/dev/null 2>&1; then break; fi
    sleep 1
  done
done
$compose up -d schema-init >/dev/null
$compose wait schema-init >/dev/null

ch ch1 "INSERT INTO otel.otel_logs(Timestamp, Body, ServiceName) VALUES (now(),'before-failure', 'ha-test')"
for attempt in $(seq 1 60); do
  count=$(ch ch2 "SELECT count() FROM otel.otel_logs WHERE ServiceName='ha-test'" 2>/dev/null || echo 0)
  [ "$count" = 1 ] && break
  sleep 1
done
[ "$count" = 1 ] || { echo 'FAIL  replicated DDL/readback'; exit 1; }
echo 'PASS  replicated DDL and cross-replica readback'

$compose stop ch1 >/dev/null
ch ch2 "INSERT INTO otel.otel_logs(Timestamp, Body, ServiceName) VALUES (now(),'during-failure', 'ha-test')"
count=$(ch ch2 "SELECT count() FROM otel.otel_logs WHERE ServiceName='ha-test'")
[ "$count" = 2 ] || { echo 'FAIL  write while a replica is stopped'; exit 1; }
echo 'PASS  writes continue while one replica is stopped'

$compose start ch1 >/dev/null
for attempt in $(seq 1 60); do
  count=$(ch ch1 "SELECT count() FROM otel.otel_logs WHERE ServiceName='ha-test'" 2>/dev/null || echo 0)
  [ "$count" = 2 ] && break
  sleep 1
done
[ "$count" = 2 ] || { echo 'FAIL  replica recovery'; exit 1; }
echo 'PASS  recovered replica receives missed rows'
echo 'ha test: all checks passed'
