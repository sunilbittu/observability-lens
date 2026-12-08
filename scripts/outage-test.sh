#!/usr/bin/env bash
# Durability test. Stops ClickHouse, sends logs, restarts the collector while
# ClickHouse is still down, sends more logs, then checks every record arrives.
# Usage: scripts/outage-test.sh [outage_seconds]   (default 300)
# This stops and starts the stack's ClickHouse. Do not run it against data you need online.
set -euo pipefail
cd "$(dirname "$0")/.."
set -a; . ./.env; set +a

outage="${1:-300}"
http="https://127.0.0.1:${TRACEMELT_OTLP_HTTP_PORT:-4318}"
health="http://127.0.0.1:${TRACEMELT_COLLECTOR_HEALTH_PORT:-13133}"
run="outage-$(date +%s)-$RANDOM"
fail=0
outage_token=$(python3 -c 'import os; print(dict(entry.split(":", 1) for entry in os.environ["TRACEMELT_INGEST_SERVICE_TOKENS"].split(","))["outage"])')

check() { if [ "$2" = "$3" ]; then echo "PASS  $1 ($3)"; else echo "FAIL  $1: expected $2, got $3"; fail=1; fi; }
ch() {
  docker compose exec -T clickhouse sh -c \
    'clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD" --database "$CLICKHOUSE_DB" -q "$1"' _ "$1"
}
send() { # first last -> number of requests answered 200, retrying rate limits
  local ok=0 i code attempt
  for i in $(seq "$1" "$2"); do
    for attempt in $(seq 1 15); do
      code=$(curl -s -o /dev/null -w '%{http_code}' -m 10 --cacert .secrets/tls/ca.crt -X POST "$http/v1/logs" \
        -H 'Content-Type: application/json' -H "Authorization: Bearer $outage_token" \
        --data '{"resourceLogs":[{"resource":{"attributes":[{"key":"service.name","value":{"stringValue":"'"$run"'"}}]},"scopeLogs":[{"logRecords":[{"timeUnixNano":"'"$(date +%s)"'000000000","body":{"stringValue":"record '"$i"'"}}]}]}]}')
      if [ "$code" = 200 ]; then ok=$((ok + 1)); break; fi
      case "$code" in
        000|429|502|503|504) sleep 1 ;;
        *) echo "record $i was refused with HTTP $code" >&2; break ;;
      esac
      if [ "$attempt" = 15 ] && [ "$code" != 200 ]; then
        echo "record $i exhausted retries with HTTP $code" >&2
      fi
    done
  done
  echo "$ok"
}
wait_health() {
  local n=0
  until [ "$(curl -s -o /dev/null -w '%{http_code}' -m 2 "$health")" = 200 ] || [ $n -ge 30 ]; do sleep 1; n=$((n + 1)); done
}
outage_alerts() {
  docker compose logs --no-color webhook-sink 2>/dev/null | python3 -c \
    'import sys; print(sum("clickhouse-outage:" in line for line in sys.stdin))'
}

monitor_demo=0
alerts_before=0
if [ "$(docker compose ps --status running --format '{{.Service}}' webhook-sink 2>/dev/null)" = "webhook-sink" ]; then
  monitor_demo=1
  # This destructive test needs a fresh notification even after a recent real outage.
  docker compose exec -T health-monitor python -c \
    'import os,sqlite3; db=os.environ["TRACEMELT_HEALTH_MONITOR_STATE"]; conn=sqlite3.connect(db); conn.execute("UPDATE monitor_state SET consecutive_failures=0, firing=0, last_attempt=NULL, last_delivered=NULL WHERE id=1"); conn.commit(); conn.close()'
  alerts_before=$(outage_alerts)
fi

start=$(date +%s)
docker compose stop clickhouse >/dev/null 2>&1
echo "clickhouse stopped, outage will last ${outage}s"

check "20 records accepted while clickhouse is down" 20 "$(send 1 20)"
sleep 10   # let the batch processor hand the records to the on-disk queue

docker compose restart collector >/dev/null 2>&1
wait_health
check "collector healthy after restart with clickhouse down" 200 "$(curl -s -o /dev/null -w '%{http_code}' -m 2 "$health")"
check "20 more records accepted after the restart" 20 "$(send 21 40)"

while [ $(( $(date +%s) - start )) -lt "$outage" ]; do sleep 5; done
check "collector still running at end of outage" running "$(docker compose ps --format '{{.State}}' collector)"
check "health monitor running with clickhouse down" running "$(docker compose ps --format '{{.State}}' health-monitor)"
if [ "$monitor_demo" = 1 ] && [ "$outage" -ge 30 ]; then
  check "outage webhook delivered while clickhouse is down" "$((alerts_before + 1))" "$(outage_alerts)"
  docker compose restart health-monitor >/dev/null 2>&1
  sleep 10
  check "monitor restart does not duplicate the outage webhook" "$((alerts_before + 1))" "$(outage_alerts)"
else
  echo "SKIP  outage webhook checks: need the demo receiver and an outage of at least 30s"
fi

docker compose start clickhouse >/dev/null 2>&1
echo "clickhouse started after $(( $(date +%s) - start ))s"

n=0; got=0
while [ $n -lt 120 ]; do
  got=$(ch "SELECT uniqExact(Body) FROM otel_logs WHERE ServiceName='$run'" 2>/dev/null || echo 0)
  [ "$got" = 40 ] && break
  sleep 2; n=$((n + 1))
done
check "distinct records in clickhouse" 40 "$got"
echo "recovered after $((n * 2))s"
check "no duplicate rows" 40 "$(ch "SELECT count() FROM otel_logs WHERE ServiceName='$run'")"

[ $fail = 0 ] && echo "outage test: all checks passed" || { echo "outage test: FAILED"; exit 1; }
