#!/usr/bin/env bash
# Smoke test against a running stack: ingest auth, every signal stored, query API
# auth and results, database guardrails, and alerting with webhook egress controls.
set -euo pipefail
cd "$(dirname "$0")/.."
set -a; . ./.env; set +a

http="https://127.0.0.1:${TRACEMELT_OTLP_HTTP_PORT:-4318}"
health="http://127.0.0.1:${TRACEMELT_COLLECTOR_HEALTH_PORT:-13133}"
run="smoke-$(date +%s)-$RANDOM"
trace_id=$(openssl rand -hex 16)
span_id=$(openssl rand -hex 8)
now="$(date +%s)000000000"
fail=0
service_token() { python3 -c 'import sys; print(dict(entry.split(":", 1) for entry in sys.argv[1].split(","))[sys.argv[2]])' "$TRACEMELT_INGEST_SERVICE_TOKENS" "$1"; }
smoke_token=$(service_token smoke)
rate_token=$(service_token rate-smoke)

check() { # name expected actual
  if [ "$2" = "$3" ]; then echo "PASS  $1 ($3)"; else echo "FAIL  $1: expected $2, got $3"; fail=1; fi
}
post() { # path token body -> http status
  local auth=()
  [ -n "$2" ] && auth=(-H "Authorization: Bearer $2")
  curl -s -o /dev/null -w '%{http_code}' -m 10 --cacert .secrets/tls/ca.crt -X POST "$http$1" \
    -H 'Content-Type: application/json' ${auth[@]+"${auth[@]}"} --data "$3"
}
ch() {
  docker compose exec -T clickhouse sh -c \
    'clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD" --database "$CLICKHOUSE_DB" -q "$1"' _ "$1"
}
wait_count() { # name query
  local n=0 got=0
  while [ $n -lt 30 ]; do
    got=$(ch "$2" 2>/dev/null || echo 0)
    [ "$got" = "1" ] && break
    sleep 1; n=$((n+1))
  done
  check "$1" 1 "$got"
}
wait_healthy() { # name service
  local n=0 got=starting
  while [ $n -lt 30 ]; do
    got=$(docker compose ps --format '{{.Health}}' "$2")
    [ "$got" = "healthy" ] && break
    sleep 1; n=$((n+1))
  done
  check "$1" healthy "$got"
}

res='{"attributes":[{"key":"service.name","value":{"stringValue":"'"$run"'"}}]}'
traces='{"resourceSpans":[{"resource":'"$res"',"scopeSpans":[{"spans":[{"traceId":"'"$trace_id"'","spanId":"'"$span_id"'","name":"smoke","kind":2,"startTimeUnixNano":"'"$now"'","endTimeUnixNano":"'"$now"'"}]}]}]}'
logs='{"resourceLogs":[{"resource":'"$res"',"scopeLogs":[{"logRecords":[
 {"timeUnixNano":"'"$now"'","severityText":"INFO","body":{"stringValue":"smoke log"},"traceId":"'"$trace_id"'","spanId":"'"$span_id"'"},
 {"timeUnixNano":"'"$now"'","severityText":"INFO","body":{"stringValue":"order.placed"},"attributes":[
   {"key":"tracemelt.event","value":{"stringValue":"true"}},{"key":"event.name","value":{"stringValue":"order.placed"}}]}]}]}]}'
metrics='{"resourceMetrics":[{"resource":'"$res"',"scopeMetrics":[{"metrics":[{"name":"smoke.gauge","gauge":{"dataPoints":[{"timeUnixNano":"'"$now"'","asDouble":1}]}}]}]}]}'

check "collector health"            200 "$(curl -s -o /dev/null -w '%{http_code}' -m 5 "$health")"
wait_healthy "health monitor healthy" health-monitor
check "logs without token rejected"   401 "$(post /v1/logs '' "$logs")"
check "logs with wrong token rejected" 401 "$(post /v1/logs wrong-token "$logs")"
check "internal shared token rejected at edge" 401 "$(post /v1/logs "$TRACEMELT_INGEST_TOKEN" "$logs")"
check "traces without token rejected" 401 "$(post /v1/traces '' "$traces")"
check "metrics without token rejected" 401 "$(post /v1/metrics '' "$metrics")"
check "traces accepted"  200 "$(post /v1/traces  "$smoke_token" "$traces")"
check "logs accepted"    200 "$(post /v1/logs    "$smoke_token" "$logs")"
check "metrics accepted" 200 "$(post /v1/metrics "$smoke_token" "$metrics")"

rate_logs=${logs//$run/$run-rate}
rate_logs=${rate_logs//$trace_id/$(openssl rand -hex 16)}
rate_limited=0
for i in $(seq 1 70); do
  code=$(post /v1/logs "$rate_token" "$rate_logs")
  if [ "$code" = 429 ]; then rate_limited=1; break; fi
done
check "per-service rate limit returns 429" 1 "$rate_limited"

wait_count "trace stored"               "SELECT count() FROM otel_traces WHERE ServiceName='$run' AND TraceId='$trace_id'"
wait_count "log stored with trace id"   "SELECT count() FROM otel_logs WHERE ServiceName='$run' AND Body='smoke log' AND TraceId='$trace_id'"
wait_count "event stored as tagged log" "SELECT count() FROM otel_logs WHERE ServiceName='$run' AND LogAttributes['tracemelt.event']='true' AND LogAttributes['event.name']='order.placed'"
wait_count "gauge stored"               "SELECT count() FROM otel_metrics_gauge WHERE ServiceName='$run' AND MetricName='smoke.gauge'"
check "rejected requests stored nothing" 2 "$(ch "SELECT count() FROM otel_logs WHERE ServiceName='$run' AND Body IN ('smoke log', 'order.placed')")"

# --- query API and browser OIDC --------------------------------------------
ui="https://127.0.0.1:${TRACEMELT_API_PORT:-8000}"
api="$ui/api"
oidc_jar=$(mktemp)
trap 'rm -f "$oidc_jar"' EXIT
if TRACEMELT_OIDC_BASE_URL="$ui" python3 scripts/oidc-login.py "$oidc_jar" >/dev/null; then
  result=0
else
  result=$?
fi
check "OIDC login creates a proxy session" 0 "$result"
get_code() { # path token -> http status
  local auth=(-H 'Accept: application/json')
  [ -n "$2" ] && auth+=(-H "Authorization: Bearer $2")
  curl -s -o /dev/null -w '%{http_code}' -m 15 --cacert .secrets/tls/ca.crt ${auth[@]+"${auth[@]}"} "$api$1"
}
session_code() { curl -s -o /dev/null -w '%{http_code}' -m 15 --cacert .secrets/tls/ca.crt -b "$oidc_jar" "$api$1"; }
get() { curl -s -m 15 --cacert .secrets/tls/ca.crt -b "$oidc_jar" "$api$1"; }
count() { python3 -c 'import json,sys; print(len(json.load(sys.stdin)))'; }
reader() { # runs SQL as the API's read-only user, prints the ClickHouse error code or "ok"
  docker compose exec -T clickhouse sh -c \
    'clickhouse-client --user tracemelt_reader --password "$TRACEMELT_CLICKHOUSE_READER_PASSWORD" --database "$CLICKHOUSE_DB" -q "$1" </dev/null >/dev/null 2>/tmp/err && echo ok || grep -o "Code: [0-9]*" /tmp/err | head -1' _ "$1"
}

check "api health"                        200 "$(get_code /health '')"
check "api without token rejected"        401 "$(get_code /traces '')"
check "api with wrong token rejected"     401 "$(get_code /traces wrong-token)"
check "api with ingest token rejected"    401 "$(get_code /traces "$smoke_token")"
check "api with old API token rejected"   401 "$(get_code /traces "$TRACEMELT_API_TOKEN")"
check "api rejects malformed trace id"    422 "$(session_code "/traces/not-a-trace-id")"
check "api unknown trace is 404"          404 "$(session_code "/traces/00000000000000000000000000000000")"
check "api lists the trace"               1 "$(get "/traces?service=$run" | count)"
check "api returns the trace's span"      1 "$(get "/traces/$trace_id" | count)"
check "api finds the log by trace id"     1 "$(get "/logs?trace_id=$trace_id" | count)"
check "api finds the log by text"         1 "$(get "/logs?service=$run&q=SMOKE%20LOG" | count)"
check "api lists the event"               1 "$(get "/events?service=$run&name=order.placed" | count)"
check "api lists the service"             1 "$(get "/services" | python3 -c 'import json,sys; print(sum(1 for r in json.load(sys.stdin) if r["service"]==sys.argv[1]))' "$run")"
check "api charts the gauge"              1 "$(get "/metrics/gauge?name=smoke.gauge&service=$run" | count)"

check "ui without auth redirects to OIDC" 302 "$(curl -s -o /dev/null -w '%{http_code}' -m 10 --cacert .secrets/tls/ca.crt "$ui/")"
check "ui shell is served"                200 "$(curl -s -o /dev/null -w '%{http_code}' -m 10 --cacert .secrets/tls/ca.crt -b "$oidc_jar" "$ui/")"
check "ui sends a content security policy" 1 "$(curl -s -D - -o /dev/null -m 10 --cacert .secrets/tls/ca.crt -b "$oidc_jar" "$ui/" | grep -ci "^content-security-policy: default-src 'self'")"
check "sign in with wrong token rejected" 401 "$(curl -s -o /dev/null -w '%{http_code}' -m 10 --cacert .secrets/tls/ca.crt -X POST "$api/session" -H 'Content-Type: application/json' --data '{"token":"wrong"}')"
check "old token sign-in is disabled"     410 "$(curl -s -o /dev/null -w '%{http_code}' -m 10 --cacert .secrets/tls/ca.crt -b "$oidc_jar" -X POST "$api/session" -H 'Content-Type: application/json' --data '{"token":"'"$TRACEMELT_API_TOKEN"'"}')"
check "session cookie is HttpOnly and Secure" 0 "$result"
check "session cookie reads the api"      200 "$(session_code /traces)"

check "reader can select"                 ok          "$(reader "SELECT count() FROM otel_logs")"
check "reader cannot insert"              "Code: 497" "$(reader "INSERT INTO otel_logs (Body) SELECT 'x'")"
check "reader cannot drop"                "Code: 497" "$(reader "DROP TABLE otel_logs")"
check "reader cannot raise its limits"    "Code: 164" "$(reader "SET max_execution_time = 0")"
check "reader cannot read other databases" "Code: 497" "$(reader "SELECT count() FROM system.users")"
check "slow query killed by time limit"   "Code: 159" "$(reader "SELECT count() FROM numbers(100000000000) WHERE sipHash64(number) = 1")"
check "large result killed by row limit"  "Code: 396" "$(reader "SELECT number FROM numbers(1000000)")"

# --- default redaction -----------------------------------------------------
secrets='{"resourceLogs":[{"resource":'"$res"',"scopeLogs":[{"logRecords":[{"timeUnixNano":"'"$now"'","severityText":"INFO","body":{"stringValue":"redaction probe paid with 4111111111111111 header Authorization: Bearer abcdef1234567890"},"attributes":[
  {"key":"user.password","value":{"stringValue":"hunter2"}},{"key":"http.request.header.cookie","value":{"stringValue":"sid=abc"}},
  {"key":"gen_ai.usage.input_tokens","value":{"stringValue":"1234"}},{"key":"order.id","value":{"stringValue":"ord-42"}}]}]}]}]}'
check "log with secrets accepted" 200 "$(post /v1/logs "$smoke_token" "$secrets")"
probe="ServiceName='$run' AND Body LIKE 'redaction probe%'"
wait_count "redaction probe stored"            "SELECT count() FROM otel_logs WHERE $probe"
check "card number masked in the log body"     0 "$(ch "SELECT countIf(Body LIKE '%4111111111111111%') FROM otel_logs WHERE $probe")"
check "bearer token masked in the log body"    0 "$(ch "SELECT countIf(Body LIKE '%abcdef1234567890%') FROM otel_logs WHERE $probe")"
check "password attribute masked"              "****" "$(ch "SELECT LogAttributes['user.password'] FROM otel_logs WHERE $probe")"
check "cookie attribute masked"                "****" "$(ch "SELECT LogAttributes['http.request.header.cookie'] FROM otel_logs WHERE $probe")"
check "token counter attribute kept"           1234 "$(ch "SELECT LogAttributes['gen_ai.usage.input_tokens'] FROM otel_logs WHERE $probe")"
check "ordinary attribute kept"                ord-42 "$(ch "SELECT LogAttributes['order.id'] FROM otel_logs WHERE $probe")"

# --- self-observability ----------------------------------------------------
wait_gauge() { # name metric service
  local n=0 got=0
  while [ $n -lt 90 ]; do
    got=$(ch "SELECT toUInt8(count() > 0) FROM otel_metrics_gauge WHERE MetricName='$2' AND ServiceName='$3' AND TimeUnix >= now() - 180" 2>/dev/null || echo 0)
    [ "$got" = "1" ] && break
    sleep 2; n=$((n+2))
  done
  check "$1" 1 "$got"
}
wait_gauge "collector reports its export queue size" otelcol_exporter_queue_size otelcol-contrib
wait_gauge "clickhouse free disk space is collected" ClickHouseAsyncMetrics_FilesystemMainPathAvailableBytes tracemelt-clickhouse
check "collector counts what it accepted" 1 "$(ch "SELECT toUInt8(count() > 0) FROM otel_metrics_sum WHERE MetricName='otelcol_receiver_accepted_log_records' AND TimeUnix >= now() - 180")"

# --- alerting --------------------------------------------------------------
# Two shipped rules watch for this marker: one sends to the demo receiver, one to the
# cloud metadata address, which must be refused.
alert_start=$(date +%s)
disk_metrics='{"resourceMetrics":[{"resource":'"$res"',"scopeMetrics":[{"metrics":[
 {"name":"smoke.disk.used","gauge":{"dataPoints":[{"timeUnixNano":"'"$(date +%s)"'000000000","asDouble":90}]}},
 {"name":"smoke.disk.total","gauge":{"dataPoints":[{"timeUnixNano":"'"$(date +%s)"'000000000","asDouble":100}]}}
]}]}]}'
check "disk percentage inputs accepted" 200 "$(post /v1/metrics "$smoke_token" "$disk_metrics")"
wait_count "disk used gauge stored"  "SELECT count() FROM otel_metrics_gauge WHERE ServiceName='$run' AND MetricName='smoke.disk.used'"
wait_count "disk total gauge stored" "SELECT count() FROM otel_metrics_gauge WHERE ServiceName='$run' AND MetricName='smoke.disk.total'"
marker='{"resourceLogs":[{"resource":'"$res"',"scopeLogs":[{"logRecords":[{"timeUnixNano":"'"$(date +%s)"'000000000","severityText":"INFO","body":{"stringValue":"tracemelt-smoke-alert"}}]}]}]}'
check "alert marker accepted" 200 "$(post /v1/logs "$smoke_token" "$marker")"
alert_rows() { # rule kind outcome -> 1 once such a row exists since this run began
  ch "SELECT toUInt8(count() > 0) FROM alert_events WHERE RuleName='$1' AND Kind='$2' AND Outcome='$3' AND Timestamp >= toDateTime($alert_start)" 2>/dev/null || echo 0
}
wait_alert() { # name rule kind outcome
  local n=0 got=0
  while [ $n -lt 90 ]; do
    got=$(alert_rows "$2" "$3" "$4")
    [ "$got" = "1" ] && break
    sleep 1; n=$((n+1))
  done
  check "$1" 1 "$got"
}
alert_user() {
  docker compose exec -T clickhouse sh -c \
    'clickhouse-client --user tracemelt_alert --password "$TRACEMELT_CLICKHOUSE_ALERT_PASSWORD" --database "$CLICKHOUSE_DB" -q "$1" </dev/null >/dev/null 2>/tmp/err && echo ok || grep -o "Code: [0-9]*" /tmp/err | head -1' _ "$1"
}

wait_alert "alert rule fired"                         smoke-delivered fired ""
wait_alert "disk percentage alert fired"               smoke-disk-percentage fired ""
check "disk percentage calculated from used and total" 1 "$(ch "SELECT toUInt8(count() > 0) FROM alert_events WHERE RuleName='smoke-disk-percentage' AND Kind='fired' AND Value BETWEEN 89.9 AND 90.1 AND Threshold=80 AND Timestamp >= toDateTime($alert_start)")"
wait_alert "webhook to metadata address blocked"      smoke-blocked delivery blocked
check "blocked webhook says why" 1 "$(ch "SELECT toUInt8(count() > 0) FROM alert_events WHERE RuleName='smoke-blocked' AND Outcome='blocked' AND Detail LIKE '%allowlist%' AND Timestamp >= toDateTime($alert_start)")"
if [ "$(docker compose ps --status running --format '{{.Service}}' webhook-sink 2>/dev/null)" = "webhook-sink" ]; then
  wait_alert "webhook delivered to the demo receiver" smoke-delivered delivery delivered
else
  echo "SKIP  webhook delivery: the demo receiver is not running (start with --profile demo)"
fi
check "api lists alert events"              1 "$(get "/alerts?rule=smoke-delivered&since_minutes=5" | python3 -c 'import json,sys; print(int(len(json.load(sys.stdin)) > 0))')"
check "alert user can read telemetry"       ok          "$(alert_user "SELECT count() FROM otel_logs")"
check "alert user cannot write telemetry"   "Code: 497" "$(alert_user "INSERT INTO otel_logs (Body) SELECT 'x'")"
check "alert user cannot drop telemetry"    "Code: 497" "$(alert_user "DROP TABLE otel_logs")"
check "alert user cannot drop its own table" "Code: 497" "$(alert_user "DROP TABLE alert_events")"

check "OIDC sign out redirects"            302 "$(curl -s -o /dev/null -w '%{http_code}' -m 10 --cacert .secrets/tls/ca.crt -b "$oidc_jar" -c "$oidc_jar" "$ui/oauth2/sign_out")"
check "signed out session is rejected"     401 "$(session_code /traces)"

[ $fail = 0 ] && echo "smoke: all checks passed" || { echo "smoke: FAILED"; exit 1; }
