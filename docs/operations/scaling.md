# Scaling, sampling and retention

!!! warning "Status: prototype"
    Two-replica ClickHouse replication/failover and standard/HA Helm rendering
    are tested locally. The built-in Postgres is still a single instance.

## Collector gateways and tail sampling

The `ingest-auth` process runs the quota/auth gateway on OTLP HTTP `4318` and
gRPC `4317`. Collector gateway replicas receive raw telemetry and route traces
with the collector's native `load_balancing` exporter using `traceID` consistent
hashing. Logs and metrics go directly to ClickHouse.

A separate `tail-sampler` tier makes whole-trace decisions and writes to
ClickHouse. This separation is required: sending spans directly to unrelated
replicas would make tail decisions incomplete. The default baseline is 100% so
upgrading does not change retained traffic. Errors and traces over 250 ms are
always retained. So is any trace that contains a span with the attribute
`tracemelt.keep` set to `"true"`: set it on checkout, payment and other money-path
spans in your instrumentation.

Change the baseline with `TRACEMELT_TAIL_SAMPLE_PERCENT`. Lower values reduce
baseline traffic but can discard successful short traces. Tail decisions are
stateful; use per-pod queues and the headless sampler service in Kubernetes.
Queue/retry bounds still apply, so an extended storage outage can drop data.

Helm uses a StatefulSet for both collector tiers. Each pod gets its own
ReadWriteOnce queue volume. `collector.replicas` and `tailSampling.replicas`
control the replica counts.

## ClickHouse high availability

Set:

```yaml
highAvailability:
  enabled: true
  clickhouseReplicas: 3
  keeperReplicas: 3
  clusterName: tracemelt
```

The chart then deploys three ClickHouse pods and a three-node Keeper ensemble.
The exporter creates the database with `ENGINE = Replicated` and tables with
`ReplicatedMergeTree`. Keeper handles metadata consensus. `clickhouse-headless`
provides stable identities and `clickhouse` provides a client endpoint.

`keeperReplicas` must be three with the built-in ensemble. To use an external
Keeper or a different replica count, disable the built-in configuration and
provide equivalent cluster macros and service DNS.

`scripts/ha-test.sh` starts an isolated two-replica test stack and verifies:

- replicated DDL and readback;
- writes while one replica is stopped;
- missed rows arriving after that replica recovers.

It removes only its own volumes. It does not modify the main Compose stack.

## Downsampling

`storage-init` creates hourly materialized views:

- `otel_metrics_gauge_hourly`: sum/count/min/max per service and tenant;
- `otel_metrics_histogram_hourly`: count/sum/bucket counts per service, tenant
  and explicit bucket set.

One-time backfill markers import existing rows without intentionally repeating
backfill on later starts. Hourly tables preserve tenant identity but not the full
resource-label set. Do not use them to reconstruct arbitrary per-pod history.

Queries use raw telemetry for windows under eight days and coarse steps below
one hour. They use hourly rollups for ranges beyond seven days or steps of at
least one hour. Histogram averages and percentiles retain the same response
schema. UI ranges now include 7d and 90d. Alert windows still use raw data.

Default retention is 90 days for raw telemetry and 365 days for rollups. Set
`TRACEMELT_TELEMETRY_TTL_DAYS`, `TRACEMELT_DOWNSAMPLE_TTL_DAYS` and
`TRACEMELT_HOT_HOURS` before storage initialization.

## Tiered storage

`deploy/clickhouse/tiering.xml` defines a `default` volume on the main disk and a
`cold` volume. Raw rows move to cold after 24 hours and expire after 90 days;
rollups use the same policy with 365-day retention. Compose mounts the
`clickhouse-cold` volume. Helm creates independent hot and cold PVCs per replica.

This is a storage policy, not automatic cloud backup. ClickHouse does not make
cold data highly durable by itself; use replicated volumes and complete backup
sets. See [Back up and restore](backup-and-restore.md).

## Remaining limits

- Built-in Postgres and local Dex remain single-node.
- Rollup backfill is one-time, not a general historical rebuild framework.
- Replica startup and DNS convergence can produce temporary retries or loss
  outside configured queue bounds.
- Tail sampling and downsampling should be tuned against production volume and
  cardinality before lowering retention or sampling percentages.
