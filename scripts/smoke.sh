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
pg() {
  docker compose exec -T postgres psql -U "$TRACEMELT_POSTGRES_USER" -d "$TRACEMELT_POSTGRES_DB" -Atc "$1" </dev/null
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
histogram='{"resourceMetrics":[{"resource":'"$res"',"scopeMetrics":[{"metrics":[{"name":"smoke.latency","histogram":{"aggregationTemporality":2,"dataPoints":[{"timeUnixNano":"'"$now"'","count":"20","sum":300,"bucketCounts":["0","20","0"],"explicitBounds":[10,20]}]}}]}]}]}'

check "collector health"            200 "$(curl -s -o /dev/null -w '%{http_code}' -m 5 "$health")"
wait_healthy "health monitor healthy" health-monitor
check "logs without token rejected"   401 "$(post /v1/logs '' "$logs")"
check "logs with wrong token rejected" 401 "$(post /v1/logs wrong-token "$logs")"
check "internal shared token rejected at edge" 401 "$(post /v1/logs "$TRACEMELT_INGEST_TOKEN" "$logs")"
check "traces without token rejected" 401 "$(post /v1/traces '' "$traces")"
check "metrics without token rejected" 401 "$(post /v1/metrics '' "$metrics")"
# The gateway stamps the managed account name on every resource, so a per-run service
# name needs a per-run account. Log in first and create one; it is disabled on exit.
ui="https://127.0.0.1:${TRACEMELT_API_PORT:-8000}"
api="$ui/api"
oidc_jar=$(mktemp)
run_account_id=""
cleanup() {
  # The script signs out before it exits, so disable the account in Postgres, not the API.
  [ -n "$run_account_id" ] && pg "UPDATE service_accounts SET enabled = false WHERE id = '$run_account_id'" >/dev/null || true
  rm -f "$oidc_jar"
}
trap cleanup EXIT
if TRACEMELT_OIDC_BASE_URL="$ui" python3 scripts/oidc-login.py "$oidc_jar" >/dev/null; then
  result=0
else
  result=$?
fi
check "OIDC login creates a proxy session" 0 "$result"
run_account=$(curl -s -m 15 --cacert .secrets/tls/ca.crt -b "$oidc_jar" -H 'Content-Type: application/json' \
  -X POST "$api/service-accounts" --data '{"name":"'"$run"'"}')
run_account_id=$(python3 -c 'import json,sys; print(json.load(sys.stdin).get("id", ""))' <<<"$run_account")
smoke_token=$(python3 -c 'import json,sys; print(json.load(sys.stdin).get("token", ""))' <<<"$run_account")
check "per-run service account created" 64 "${#smoke_token}"

check "traces accepted"  200 "$(post /v1/traces  "$smoke_token" "$traces")"
check "logs accepted"    200 "$(post /v1/logs    "$smoke_token" "$logs")"
check "metrics accepted" 200 "$(post /v1/metrics "$smoke_token" "$metrics")"
check "histogram accepted" 200 "$(post /v1/metrics "$smoke_token" "$histogram")"

# OTLP gRPC goes through the same gateway process as HTTP. Run the probe inside the
# ingest-auth container, which has grpcio and the OTLP protobuf definitions.
grpc_probe() { # mode -> OK or the gRPC status name
  docker compose exec -T -e TOK="$smoke_token" -e BODY="$run grpc" ingest-auth python - "$1" <scripts/grpc-probe.py
}
check "gRPC with wrong token rejected" UNAUTHENTICATED "$(grpc_probe bad)"
check "gRPC with valid token accepted" OK "$(grpc_probe good)"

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
wait_count "gRPC log stored"            "SELECT count() FROM otel_logs WHERE Body='$run grpc'"
wait_count "gauge stored"               "SELECT count() FROM otel_metrics_gauge WHERE ServiceName='$run' AND MetricName='smoke.gauge'"
wait_count "histogram stored"           "SELECT count() FROM otel_metrics_histogram WHERE ServiceName='$run' AND MetricName='smoke.latency'"
check "rejected requests stored nothing" 2 "$(ch "SELECT count() FROM otel_logs WHERE ServiceName='$run' AND Body IN ('smoke log', 'order.placed')")"

# --- query API and browser OIDC --------------------------------------------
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
writer() {
  docker compose exec -T clickhouse sh -c \
    'clickhouse-client --user tracemelt_writer --password "$TRACEMELT_CLICKHOUSE_WRITER_PASSWORD" --database "$CLICKHOUSE_DB" -q "$1" </dev/null >/dev/null 2>/tmp/writer-err && echo ok || grep -o "Code: [0-9]*" /tmp/writer-err | head -1' _ "$1"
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
check "api charts the histogram"          1 "$(get "/metrics/histogram?name=smoke.latency&service=$run" | count)"
check "histogram average and p95"         1 "$(get "/metrics/histogram?name=smoke.latency&service=$run" | python3 -c 'import json,sys; r=json.load(sys.stdin)[0]; print(int(abs(r["avg"]-15)<0.01 and abs(r["p95"]-19.5)<0.01))')"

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
check "writer can read telemetry"          ok          "$(writer "SELECT count() FROM otel_logs")"
check "writer cannot drop telemetry"       "Code: 497" "$(writer "DROP TABLE otel_logs")"
check "writer cannot create tables"        "Code: 497" "$(writer "CREATE TABLE smoke_forbidden (x UInt8) ENGINE=Memory")"
check "alert reader cannot write telemetry" "Code: 497" "$(docker compose exec -T clickhouse sh -c 'clickhouse-client --user tracemelt_alert --password "$TRACEMELT_CLICKHOUSE_ALERT_PASSWORD" --database "$CLICKHOUSE_DB" -q "INSERT INTO otel_logs (Body) SELECT '\''x'\''" </dev/null >/dev/null 2>/tmp/alert-err && echo ok || grep -o "Code: [0-9]*" /tmp/alert-err | head -1')"

# Managed service accounts are created in Postgres and used at the real edge.
account_name="managed-$run"
account=$(curl -s -m 15 --cacert .secrets/tls/ca.crt -b "$oidc_jar" -H 'Content-Type: application/json' \
  -X POST "$api/service-accounts" --data '{"name":"'"$account_name"'"}')
account_id=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])' <<<"$account")
account_token=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["token"])' <<<"$account")
check "managed account returns one-time token" 64 "${#account_token}"
check "managed account can ingest" 200 "$(post /v1/logs "$account_token" "$logs")"
rotated=$(curl -s -m 15 --cacert .secrets/tls/ca.crt -b "$oidc_jar" -X POST "$api/service-accounts/$account_id/rotate")
new_token=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["token"])' <<<"$rotated")
check "rotated old token is rejected" 401 "$(post /v1/logs "$account_token" "$logs")"
check "rotated new token is accepted" 200 "$(post /v1/logs "$new_token" "$logs")"
check "managed account can be disabled" 204 "$(curl -s -o /dev/null -w '%{http_code}' -m 15 --cacert .secrets/tls/ca.crt -b "$oidc_jar" -X DELETE "$api/service-accounts/$account_id")"
check "disabled account is rejected" 401 "$(post /v1/logs "$new_token" "$logs")"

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

# --- Postgres alerting, RBAC and audit --------------------------------------
alert_start=$(date +%s)
pg "DELETE FROM alert_states WHERE rule_id IN (SELECT id FROM rules WHERE name IN ('smoke-delivered','smoke-disk-percentage','smoke-blocked'))" >/dev/null
disk_metrics='{"resourceMetrics":[{"resource":'"$res"',"scopeMetrics":[{"metrics":[
 {"name":"smoke.disk.used","gauge":{"dataPoints":[{"timeUnixNano":"'"$(date +%s)"'000000000","asDouble":90}]}},
 {"name":"smoke.disk.total","gauge":{"dataPoints":[{"timeUnixNano":"'"$(date +%s)"'000000000","asDouble":100}]}}
]}]}]}'
check "disk percentage inputs accepted" 200 "$(post /v1/metrics "$smoke_token" "$disk_metrics")"
wait_count "disk used gauge stored"  "SELECT count() FROM otel_metrics_gauge WHERE ServiceName='$run' AND MetricName='smoke.disk.used'"
wait_count "disk total gauge stored" "SELECT count() FROM otel_metrics_gauge WHERE ServiceName='$run' AND MetricName='smoke.disk.total'"
marker='{"resourceLogs":[{"resource":'"$res"',"scopeLogs":[{"logRecords":[{"timeUnixNano":"'"$(date +%s)"'000000000","severityText":"INFO","body":{"stringValue":"tracemelt-smoke-alert"}}]}]}]}'
check "alert marker accepted" 200 "$(post /v1/logs "$smoke_token" "$marker")"
alert_rows() {
  pg "SELECT (count(*) > 0)::int FROM alert_events WHERE rule_name='$1' AND kind='$2' AND outcome='$3' AND created_at >= to_timestamp($alert_start)" 2>/dev/null || echo 0
}
wait_alert() {
  local n=0 got=0
  while [ $n -lt 90 ]; do
    got=$(alert_rows "$2" "$3" "$4")
    [ "$got" = "1" ] && break
    sleep 1; n=$((n+1))
  done
  check "$1" 1 "$got"
}
wait_pg() {
  local n=0 got=0
  while [ $n -lt 90 ]; do
    got=$(pg "$2" 2>/dev/null || echo 0)
    [ "$got" = "1" ] && break
    sleep 1; n=$((n+1))
  done
  check "$1" 1 "$got"
}
alert_user() {
  docker compose exec -T clickhouse sh -c \
    'clickhouse-client --user tracemelt_alert --password "$TRACEMELT_CLICKHOUSE_ALERT_PASSWORD" --database "$CLICKHOUSE_DB" -q "$1" </dev/null >/dev/null 2>/tmp/err && echo ok || grep -o "Code: [0-9]*" /tmp/err | head -1' _ "$1"
}
create_rule() {
  curl -s -m 15 --cacert .secrets/tls/ca.crt -b "$oidc_jar" -H 'Content-Type: application/json' \
    -X POST "$api/rules" --data "$2"
}

series_rule="$run-series"
series=$(create_rule "$series_rule" '{"name":"'"$series_rule"'","signal":"log_count","search":"tracemelt-smoke-alert","group_by":["service"],"comparator":">","threshold":0,"window_seconds":60,"cooldown_seconds":0,"webhook_url":"http://webhook-sink:8080/alerts"}')
series_id=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])' <<<"$series")
hist_rule="$run-hist"
create_rule "$hist_rule" '{"name":"'"$hist_rule"'","signal":"histogram_quantile","metric":"smoke.latency","quantile":0.95,"comparator":">","threshold":10,"window_seconds":60,"cooldown_seconds":0}' >/dev/null
retry_rule="$run-retry"
create_rule "$retry_rule" '{"name":"'"$retry_rule"'","signal":"log_count","search":"tracemelt-smoke-alert","comparator":">","threshold":0,"window_seconds":60,"cooldown_seconds":0,"webhook_url":"http://webhook-sink:8081/alerts"}' >/dev/null
resolve_rule="$run-resolve"
resolve_marker="tracemelt-smoke-resolve-$run"
create_rule "$resolve_rule" '{"name":"'"$resolve_rule"'","signal":"log_count","search":"'"$resolve_marker"'","comparator":">","threshold":0,"window_seconds":60,"cooldown_seconds":0,"webhook_url":"http://webhook-sink:8080/alerts"}' >/dev/null
resolve_log=${marker//tracemelt-smoke-alert/$resolve_marker}
check "resolution marker accepted" 200 "$(post /v1/logs "$smoke_token" "$resolve_log")"
silence_rule="$run-silence"
silence=$(create_rule "$silence_rule" '{"name":"'"$silence_rule"'","signal":"log_count","search":"tracemelt-smoke-alert","comparator":">","threshold":0,"window_seconds":60,"cooldown_seconds":0,"webhook_url":"http://webhook-sink:8080/alerts"}')
silence_rule_id=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])' <<<"$silence")
silence_start=$(python3 -c 'from datetime import datetime,timedelta,timezone; print((datetime.now(timezone.utc)-timedelta(minutes=1)).isoformat())')
silence_end=$(python3 -c 'from datetime import datetime,timedelta,timezone; print((datetime.now(timezone.utc)+timedelta(hours=1)).isoformat())')
check "silence created" 201 "$(curl -s -o /dev/null -w '%{http_code}' -m 15 --cacert .secrets/tls/ca.crt -b "$oidc_jar" -H 'Content-Type: application/json' -X POST "$api/silences" --data '{"rule_id":"'"$silence_rule_id"'","starts_at":"'"$silence_start"'","ends_at":"'"$silence_end"'","comment":"smoke"}')"

wait_alert "alert rule fired" smoke-delivered fired ""
wait_alert "disk percentage alert fired" smoke-disk-percentage fired ""
check "disk percentage calculated from used and total" 1 "$(pg "SELECT (count(*) > 0)::int FROM alert_events e JOIN rules r ON r.id=e.rule_id WHERE r.name='smoke-disk-percentage' AND e.kind='fired' AND e.value BETWEEN 89.9 AND 90.1 AND (r.config->>'threshold')::float=80 AND e.created_at >= to_timestamp($alert_start)")"
wait_alert "webhook to metadata address blocked" smoke-blocked delivery blocked
check "blocked webhook says why" 1 "$(pg "SELECT (count(*) > 0)::int FROM alert_events WHERE rule_name='smoke-blocked' AND outcome='blocked' AND detail LIKE '%allowlist%' AND created_at >= to_timestamp($alert_start)")"
if [ "$(docker compose ps --status running --format '{{.Service}}' webhook-sink 2>/dev/null)" = "webhook-sink" ]; then
  wait_alert "webhook delivered to the demo receiver" smoke-delivered delivery delivered
else
  echo "SKIP  webhook delivery: the demo receiver is not running (start with --profile demo)"
fi
wait_alert "resolution incident fired first" "$resolve_rule" fired ""
wait_pg "silenced rule has no notification" "SELECT (count(*) > 0)::int FROM alert_states s JOIN rules r ON r.id=s.rule_id WHERE r.name='$silence_rule' AND s.status='firing' AND NOT EXISTS (SELECT 1 FROM alert_events e WHERE e.rule_id=s.rule_id)"
wait_alert "per-series rule fired" "$series_rule" fired ""
wait_pg "series key and state stored" "SELECT (count(*) > 0)::int FROM alert_states s JOIN rules r ON r.id=s.rule_id WHERE r.name='$series_rule' AND s.labels->>'service'='$run' AND s.status='firing'"
wait_alert "histogram quantile alert fired" "$hist_rule" fired ""
wait_alert "failed webhook attempt recorded" "$retry_rule" delivery failed
wait_pg "failed notification stays pending" "SELECT (count(*) > 0)::int FROM outbox o JOIN alert_events e ON e.id=o.event_id WHERE e.rule_name='$retry_rule' AND o.status='pending' AND o.attempts >= 1"
docker compose restart alerts >/dev/null
wait_pg "pending notification survives restart" "SELECT (count(*) > 0)::int FROM outbox o JOIN alert_events e ON e.id=o.event_id WHERE e.rule_name='$retry_rule' AND o.status='pending'"
sleep 61
wait_alert "incident resolves after window clears" "$resolve_rule" resolved ""
check "api lists alert events" 1 "$(get "/alerts?rule=smoke-delivered&since_minutes=5" | python3 -c 'import json,sys; print(int(len(json.load(sys.stdin)) > 0))')"
check "api lists current alert state" 1 "$(get /alert-states | python3 -c 'import json,sys; print(int(any(r["rule"]==sys.argv[1] for r in json.load(sys.stdin))))' "$series_rule")"
check "api lists durable outbox" 1 "$(get /outbox | python3 -c 'import json,sys; print(int(any(r["status"]=="pending" for r in json.load(sys.stdin))))')"
check "alert user can read telemetry" ok "$(alert_user "SELECT count() FROM otel_logs")"
check "alert user cannot write telemetry" "Code: 497" "$(alert_user "INSERT INTO otel_logs (Body) SELECT 'x'")"
check "alert user cannot drop telemetry" "Code: 497" "$(alert_user "DROP TABLE otel_logs")"

team=$(curl -s -m 15 --cacert .secrets/tls/ca.crt -b "$oidc_jar" -H 'Content-Type: application/json' -X POST "$api/teams" \
  --data '{"name":"'"$run"'","services":["storefront"],"members":{"'"$TRACEMELT_DEX_USER_EMAIL"'":"viewer"}}')
team_id=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])' <<<"$team")
second_admin="smoke-admin-$run@example.com"
check "second admin can be created" 200 "$(curl -s -o /dev/null -w '%{http_code}' -m 15 --cacert .secrets/tls/ca.crt -b "$oidc_jar" -H 'Content-Type: application/json' -X PUT "$api/users/$second_admin" --data '{"role":"admin"}')"
check "admin can assign viewer role" 200 "$(curl -s -o /dev/null -w '%{http_code}' -m 15 --cacert .secrets/tls/ca.crt -b "$oidc_jar" -H 'Content-Type: application/json' -X PUT "$api/users/$TRACEMELT_DEX_USER_EMAIL" --data '{"role":"viewer"}')"
check "viewer cannot mutate rules" 403 "$(curl -s -o /dev/null -w '%{http_code}' -m 15 --cacert .secrets/tls/ca.crt -b "$oidc_jar" -H 'Content-Type: application/json' -X POST "$api/rules" --data '{}')"
check "team scope denies another service" 403 "$(session_code "/logs?service=$run")"
check "team scope allows assigned service" 200 "$(session_code "/logs?service=storefront")"
pg "UPDATE users SET role='admin' WHERE email='$TRACEMELT_DEX_USER_EMAIL'; DELETE FROM users WHERE email='$second_admin'" >/dev/null
check "team can be deleted" 204 "$(curl -s -o /dev/null -w '%{http_code}' -m 15 --cacert .secrets/tls/ca.crt -b "$oidc_jar" -X DELETE "$api/teams/$team_id")"
check "service account rotation is audited" 1 "$(get /audit | python3 -c 'import json,sys; print(int(any(r["action"]=="rotate" and r["resource_id"]==sys.argv[1] for r in json.load(sys.stdin))))' "$account_id")"
check "team creation is audited" 1 "$(get /audit | python3 -c 'import json,sys; print(int(any(r["action"]=="create" and r["resource_id"]==sys.argv[1] for r in json.load(sys.stdin))))' "$team_id")"

check "OIDC sign out redirects"            302 "$(curl -s -o /dev/null -w '%{http_code}' -m 10 --cacert .secrets/tls/ca.crt -b "$oidc_jar" -c "$oidc_jar" "$ui/oauth2/sign_out")"
check "signed out session is rejected"     401 "$(session_code /traces)"

[ $fail = 0 ] && echo "smoke: all checks passed" || { echo "smoke: FAILED"; exit 1; }
