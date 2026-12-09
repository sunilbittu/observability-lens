# ADR 0007: Tenant gateway, replicated storage and trace routing

!!! warning "Status: accepted"
    Defines the Phase 3 scale and tenant architecture. Built-in Postgres remains
    a single-node limitation.

## Context

Phase 2 service lists controlled UI visibility but did not prove tenant identity
at ingest. A single collector limited tail-sampling locality and gateway
capacity, and raw-only telemetry made long retention expensive. Replicated
ClickHouse requires schema and data replication, not just multiple pods.

## Decision

- Authenticated service-account metadata becomes `service.name` and
  `tracemelt.tenant.id` through the resource processor. Client values are
  replaced. Missing legacy attributes mean `default`.
- A raw OTLP gateway enforces persistent per-tenant request, daily-byte and
  active-series quotas. New-series admission uses a tenant advisory transaction
  lock; existing series remain writable at the cap.
- Non-admin identities always have tenant scope. Admins remain global. Alerts,
  silences and outbox access use the same scope as telemetry.
- Collector gateways route traces with the native `load_balancing` exporter by
  trace ID to a separate tail-sampling tier. Each StatefulSet pod owns its queue.
- ClickHouse HA uses a Replicated database and ReplicatedMergeTree with Keeper.
  A service endpoint accepts reads/writes on any replica.
- Materialized views aggregate gauges and histograms hourly. Long/coarse metric
  queries use rollups; alerts use raw data. Hot/cold TTLs manage raw and rollup
  retention independently.

## Consequences

- Tenant identity and quota enforcement are consistent for HTTP and gRPC.
- Gateway and sampler tiers can scale without splitting a trace or sharing an
  RWO queue. Postgres is still required and remains a single failure domain.
- Hourly tables drop non-tenant resource labels, so they cannot reconstruct
  arbitrary per-pod histories.
- HA migration is a new-cluster restore, not an in-place engine conversion.
- Replicas, DNS convergence and queue bounds can still cause data loss during
  extended failures. These mechanisms do not replace backups.
