#!/usr/bin/env bash
# A ClickHouse replica that loses its disk must rebuild without manual steps.
# DESTRUCTIVE: deletes the volumes of one replica. Run it only on a test cluster
# with the chart installed and highAvailability.enabled=true.
#
#   KUBE_CONTEXT=kind-test scripts/replica-rebuild-test.sh [replica-ordinal]
set -euo pipefail
: "${KUBE_CONTEXT:?set KUBE_CONTEXT to the test cluster}"
NAMESPACE=${NAMESPACE:-tracemelt}
victim=clickhouse-${1:-2}
source_pod=clickhouse-0
[ "$victim" = "$source_pod" ] && source_pod=clickhouse-1

k() { kubectl --context "$KUBE_CONTEXT" -n "$NAMESPACE" "$@"; }
ch() {
  echo "$2" | k exec -i "$1" -c clickhouse -- sh -c \
    'clickhouse-client --user tracemelt --password "$CLICKHOUSE_PASSWORD"'
}
fail() { echo "FAIL  $1"; exit 1; }

run=rebuild-$(date +%s)
ch "$source_pod" "INSERT INTO otel.otel_logs(Timestamp, Body, ServiceName) SELECT now(), '$run', 'ha-test' FROM numbers(1000)"
tables=$(ch "$source_pod" "SELECT count() FROM system.tables WHERE database='otel'")
old_uid=$(k get pod "$victim" -o jsonpath='{.metadata.uid}')

k delete pvc "data-$victim" "cold-$victim" --wait=false >/dev/null
k delete pod "$victim" >/dev/null

# Poll until the new pod is Ready. Ready must mean it has the data.
deadline=$((SECONDS + 300))
while :; do
  [ "$SECONDS" -lt "$deadline" ] || fail "$victim was not rebuilt within 300s"
  state=$(k get pod "$victim" -o jsonpath='{.metadata.uid} {.status.conditions[?(@.type=="Ready")].status}' 2>/dev/null || true)
  if [ "${state% *}" != "$old_uid" ] && [ "${state#* }" = True ]; then break; fi
  sleep 2
done
rows=$(ch "$victim" "SELECT count() FROM otel.otel_logs WHERE Body='$run'" 2>&1) \
  || fail "$victim is Ready but cannot be queried: ${rows%%$'\n'*}"
[ "$rows" = 1000 ] || fail "$victim is Ready with $rows of 1000 rows"
echo "PASS  $victim was Ready only once it held all rows"

now=$(ch "$victim" "SELECT count() FROM system.tables WHERE database='otel'")
[ "$now" = "$tables" ] || fail "$victim has $now of $tables tables"
echo "PASS  all $tables tables are back"

health=$(ch "$victim" "SELECT countIf(is_readonly), min(active_replicas)=max(total_replicas) FROM system.replicas WHERE database='otel'")
[ "$health" = $'0\t1' ] || fail "replication is unhealthy: $health"
echo "PASS  replication is healthy"
