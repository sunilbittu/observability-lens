#!/bin/sh
# Rebuilds an HA ClickHouse replica that came back with an empty disk.
#   replica.sh ready    readiness probe
#   replica.sh repair   sidecar loop
#
# Keeper still holds the lost replica's registrations, so they have to be
# dropped before otel can be recreated. Nothing happens unless another replica
# is active, so there is always somewhere to copy the data back from.
set -u
database=/clickhouse/databases/otel
shard=01
self=$HOSTNAME
marker=/var/lib/clickhouse/tracemelt-rebuilding

q() {
  clickhouse-client --host 127.0.0.1 --user tracemelt \
    --password "$CLICKHOUSE_PASSWORD" --query "$1"
}

has_database() { q "SELECT count() FROM system.databases WHERE name = 'otel'"; }

active_peers() {
  paths=''
  i=0
  while [ "$i" -lt "$REPLICAS" ]; do
    peer=clickhouse-$i
    [ "$peer" = "$self" ] || paths="$paths${paths:+,}'$database/replicas/$shard|$peer'"
    i=$((i + 1))
  done
  q "SELECT count() FROM system.zookeeper WHERE path IN ($paths) AND name = 'active'"
}

# Succeeds when this replica is missing data that a peer can supply.
needs_rebuild() {
  exists=$(has_database) || return 1
  [ "$exists" = 0 ] || [ -e "$marker" ] || return 1
  peers=$(active_peers 2>/dev/null) || return 1
  [ "$peers" -gt 0 ]
}

# Registrations for tables this replica no longer has on disk.
drop_stale_tables() {
  uuids=$(q "SELECT name FROM system.zookeeper WHERE path = '/clickhouse/tables'
             AND name NOT IN (SELECT toString(uuid) FROM system.tables)") || return 1
  for uuid in $uuids; do
    path=/clickhouse/tables/$uuid/$shard
    found=$(q "SELECT count() FROM system.zookeeper WHERE path = '$path/replicas' AND name = '$self'") || return 1
    [ "$found" = 0 ] || q "SYSTEM DROP REPLICA '$self' FROM ZKPATH '$path'" || return 1
  done
}

rebuild() {
  echo "rebuilding $self from its peers"
  touch "$marker" || return 1
  exists=$(has_database) || return 1
  if [ "$exists" = 0 ]; then
    found=$(q "SELECT count() FROM system.zookeeper WHERE path = '$database/replicas' AND name = '$shard|$self'") || return 1
    [ "$found" = 0 ] || q "SYSTEM DROP DATABASE REPLICA '$self' FROM SHARD '$shard' FROM ZKPATH '$database'" || return 1
  fi
  drop_stale_tables || return 1
  q "CREATE DATABASE IF NOT EXISTS otel ENGINE = Replicated('$database', '{shard}', '{replica}')" || return 1
  q "SYSTEM SYNC DATABASE REPLICA otel" || return 1
  tables=$(q "SELECT name FROM system.tables WHERE database = 'otel' AND engine LIKE 'Replicated%'") || return 1
  for table in $tables; do
    q "SYSTEM SYNC REPLICA otel.\`$table\` LIGHTWEIGHT" || return 1
  done
  rm -f "$marker"
  echo "rebuilt $self"
}

case "${1:-}" in
  ready)
    exists=$(has_database) || exit 1
    [ "$exists" = 1 ] && [ ! -e "$marker" ] && exit 0
    # No reachable peer means there is nothing to wait for. This is the normal
    # state during the first install, before schema-init has run.
    peers=$(active_peers 2>/dev/null) || exit 0
    [ "$peers" = 0 ]
    ;;
  repair)
    while true; do
      # Check twice, so a CREATE DATABASE that is still in flight can finish. A
      # replica that missed it during the first install is filled in here too.
      if needs_rebuild 2>/dev/null && sleep 15 && needs_rebuild; then
        rebuild || echo "rebuild of $self failed, retrying"
      fi
      sleep 10
    done
    ;;
  *)
    echo "usage: replica.sh ready|repair" >&2
    exit 2
    ;;
esac
