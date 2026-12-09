# Multi-tenancy, quotas and cardinality

!!! warning "Status: prototype"
    The tenant boundary is enforced at ingest and at every query. Admins remain
    global operators and must not be used as tenant-scoped personas.

## Identity flow

1. NGINX forwards the caller's bearer token to the OTLP gateway.
2. The gateway hashes the token and loads its managed service account and tenant
   from Postgres. Static environment accounts are imported into `default`.
3. The gateway applies the tenant's persistent quotas and forwards raw OTLP to a
   collector with an internal credential plus authenticated service and tenant
   metadata.
4. The collector's resource processor writes `service.name` and
   `tracemelt.tenant.id` into every resource. Client-supplied values are replaced,
   not trusted. Telemetry missing the new attribute is read as `default`.

Both OTLP HTTP and gRPC use the same policy. HTTP and gRPC quota rejections use
backpressure semantics so standard OpenTelemetry exporters retry rather than
silently losing accepted telemetry.

## Tenants and teams

Admins assign a unique lowercase `tenant_id` to each team in **Settings**. Team
members inherit its tenant and exact service list. A user with several teams sees
the union of those tenants and services. Users and accounts without a team use
`default`. An admin has no tenant restriction.

Tenant scope applies to traces, individual trace details, logs, events, metrics,
alert states/history, rules, silences and the notification outbox. Non-admin
operators can only mutate rules and silences for their tenants. Audit entries and
quota administration remain admin-only; the audit log is global and has no tenant
scope. `GET /api/fleet` shows shared ingest infrastructure health to every
operator and returns no tenant data.

Deleting a team does not delete historical telemetry, usage accounting or audit
history. Its accounts fall back to `default` unless reassigned; review these
before removing the team.

## Quotas

Each tenant has three persistent limits in **Settings → Tenant quotas**:

| Limit | Behavior when exceeded |
|---|---|
| `requests_per_minute` | The whole request is refused with HTTP 429 or gRPC `RESOURCE_EXHAUSTED`. Fixed one-minute windows reset. |
| `bytes_per_day` | The whole request is refused. Bytes count the compressed request envelope, not stored row size. The UTC day resets. |
| `max_metric_series` | New active metric series are refused for 24 hours. Existing series remain writable. |

`0` disables a limit. Defaults are 600 requests/minute, 1 GiB/day and 10,000
active metric series; the NGINX per-token limit may still be lower. Quota checks
are transactional, and a tenant advisory lock coordinates new-series admission
across gateway replicas.

Metric series identity includes resource attributes, scope, metric name and
 datapoint attributes. Logs and traces do not consume metric-series quota. Series
are considered active for 24 hours; this is a concurrency limit, not permanent
deletion or retention. Capacity planning and S3/object storage costs still need
separate measurement.

## Cardinality controls

The series cap is the main protection against unbounded cardinality. Operators
should also:

- Keep identifiers such as user, order, request and trace IDs out of metric
  attributes and span names. Use route templates.
- Keep the SDK's per-call attribute bounds and the collector's redaction enabled.
- Watch `active_series` and rejected requests before increasing a quota.
- Use downsampling and retention rather than retaining high-resolution data
  indefinitely.

## Verification

`scripts/smoke.sh` checks managed-account rotation, tenant-scoped queries and
RBAC. Unit tests cover protobuf/JSON series identity and every quota type. The
HA replica and tiered-storage checks are independent of the tenant data path.
