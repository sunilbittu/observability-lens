# Configuration reference

!!! warning "Status: prototype"
    Describes the single-node Docker Compose stack as verified on 2026-12-07.
    Applies to: `dev`.

## Ports

| Port | Service | Bound to | Purpose |
|---|---|---|---|
| 4317 | edge | `TRACEMELT_BIND`, default `127.0.0.1` | OTLP gRPC over TLS, named bearer token and rate limit required |
| 4318 | edge | `TRACEMELT_BIND`, default `127.0.0.1` | OTLP HTTP over TLS, named bearer token and rate limit required |
| 13133 | collector | `127.0.0.1` only | Health check, no authentication |
| 8000 | edge | `127.0.0.1` only | HTTPS [web UI](../using-tracemelt/ui.md) and [query API](../api/query-api.md), protected by OIDC |
| 8123, 9000 | ClickHouse | not published | Reachable only on the Compose network |

The collector has no published OTLP ports. NGINX terminates TLS and applies
named-token authentication and per-token rate limits before forwarding to the
collector. See [ingest security](../operations/ingest-security.md). Keep
`TRACEMELT_BIND` on loopback unless the edge and its certificate are intended
for external clients. The API also has no direct host port: NGINX checks OIDC
authentication before forwarding a verified identity. See
[OIDC](../operations/oidc.md).

## Environment variables

All values live in `.env`, written by `scripts/init-env.sh`. The file is
ignored by git.

| Variable | Default | Meaning |
|---|---|---|
| `TRACEMELT_INGEST_TOKEN` | generated | Internal collector token set by the edge after authentication. Rejected when sent directly to the edge. |
| `TRACEMELT_INGEST_SERVICE_TOKENS` | generated | Comma-separated `service:token` credentials accepted at the edge. See [ingest security](../operations/ingest-security.md). |
| `TRACEMELT_INGEST_RATE_PER_MINUTE` | `300` | Sustained OTLP requests per minute for each named token. Not written by `init-env.sh`. |
| `TRACEMELT_INGEST_RATE_BURST` | `50` | Burst allowance above the sustained per-token rate. Excess requests get HTTP 429. Not written by `init-env.sh`. |
| `TRACEMELT_CLICKHOUSE_USER` | `tracemelt` | ClickHouse user, created on first start. |
| `TRACEMELT_CLICKHOUSE_PASSWORD` | generated | Password for that user. |
| `TRACEMELT_CLICKHOUSE_READER_PASSWORD` | generated | Password of the read-only ClickHouse user `tracemelt_reader` that the query API uses. Can be changed later; restart `clickhouse` and `api`. |
| `TRACEMELT_CLICKHOUSE_ALERT_PASSWORD` | generated | Password of the ClickHouse user `tracemelt_alert` that the alert engine uses. |
| `TRACEMELT_ALERT_INTERVAL_SECONDS` | `30` | Seconds between evaluation passes, minimum 5. Not written by `init-env.sh`. |
| `TRACEMELT_HEALTH_CHECK_INTERVAL_SECONDS` | `10` | Seconds between ClickHouse `SELECT 1` health checks, 1 to 300. Not written by `init-env.sh`. |
| `TRACEMELT_CLICKHOUSE_OUTAGE_FAILURES` | `3` | Consecutive failed health checks before an outage notification, 1 to 100. Not written by `init-env.sh`. |
| `TRACEMELT_CLICKHOUSE_OUTAGE_COOLDOWN_SECONDS` | `3600` | Minimum time between delivered outage notifications, 0 to 604800. Failed or blocked attempts retry after 60 seconds. Not written by `init-env.sh`. |
| `TRACEMELT_CLICKHOUSE_OUTAGE_WEBHOOK_URL` | `http://webhook-sink:8080/alerts` | Destination for outage notifications. The usual webhook allowlist and SSRF rules apply. Not written by `init-env.sh`. |
| `TRACEMELT_WEBHOOK_ALLOWED_HOSTS` | `webhook-sink` | Hosts alert webhooks may be sent to. See [webhooks](../alerting/rules.md#where-webhooks-may-go). Not written by `init-env.sh`. |
| `TRACEMELT_WEBHOOK_PRIVATE_HOSTS` | `webhook-sink` | Allowed hosts that may resolve to private addresses. Not written by `init-env.sh`. |
| `TRACEMELT_BACKUP_PASSWORD` | generated | Password for backup archives. Letters and digits only. See [back up and restore](../operations/backup-and-restore.md). |
| `TRACEMELT_API_TOKEN` | generated | Legacy token retained for non-OIDC tests; rejected by the external OIDC edge. |
| `TRACEMELT_OIDC_CLIENT_SECRET` | generated | Secret shared by oauth2-proxy and the OIDC client registration. |
| `TRACEMELT_OIDC_COOKIE_SECRET` | generated | oauth2-proxy cookie-encryption secret. |
| `TRACEMELT_OIDC_PROXY_SECRET` | generated | Required on the verified-identity header NGINX sends to the private API. |
| `TRACEMELT_DEX_USER_EMAIL` | `demo@tracemelt.local` | Local development login email. |
| `TRACEMELT_DEX_USER_PASSWORD` | generated | Local development login password; stored by Dex only as a bcrypt hash. |
| `TRACEMELT_OIDC_ISSUER_URL` | local `/dex` URL | OIDC issuer. External providers are unverified. |
| `TRACEMELT_OIDC_SKIP_DISCOVERY` | `true` | Set `false` to use provider discovery. |
| `TRACEMELT_OIDC_CLIENT_ID` | `tracemelt` | OIDC client identifier. |
| `TRACEMELT_OIDC_REDIRECT_URL` | local `/oauth2/callback` URL | Public oauth2-proxy callback registered with the provider. |
| `TRACEMELT_OIDC_LOGIN_URL`, `TRACEMELT_OIDC_REDEEM_URL`, `TRACEMELT_OIDC_JWKS_URL`, `TRACEMELT_OIDC_PROFILE_URL` | local Dex endpoints | Explicit provider endpoints. Set all four empty when using discovery. |
| `TRACEMELT_OIDC_EMAIL_DOMAINS` | `*` | Allowed email domains; restrict this in a real deployment. |
| `TRACEMELT_OIDC_WHITELIST_DOMAINS` | local host and port | Domains allowed in post-login redirects. |
| `TRACEMELT_CLICKHOUSE_DB` | `otel` | Database that holds the `otel_*` tables. |
| `TRACEMELT_RETENTION` | `72h` | TTL for all signals. Applied when tables are created; changing it later does not alter existing tables. |
| `TRACEMELT_BIND` | `127.0.0.1` | Host address for the OTLP ports. |
| `TRACEMELT_OTLP_GRPC_PORT` | `4317` | Host port for OTLP gRPC over TLS. |
| `TRACEMELT_OTLP_HTTP_PORT` | `4318` | Host port for OTLP HTTP over TLS. |
| `TRACEMELT_COLLECTOR_HEALTH_PORT` | `13133` | Host port for the collector health check. |
| `TRACEMELT_API_PORT` | `8000` | Host port for the HTTPS web UI and query API. |

The ClickHouse user and password are set only when the data volume is first
created. Editing them in `.env` afterwards does not change the database.

## Tables

The collector's `clickhouseexporter` creates and owns every table. tracemelt
does not define telemetry schema. The DDL runs in the one-shot `schema-init`
job on every `docker compose up`, see
[ADR 0001](../project/adr/0001-schema-init-job.md).

`otel_logs`, `otel_traces`, `otel_traces_trace_id_ts`,
`otel_traces_trace_id_ts_mv`, `otel_metrics_gauge`, `otel_metrics_sum`,
`otel_metrics_histogram`, `otel_metrics_exponential_histogram`,
`otel_metrics_summary`.

tracemelt owns one table, `alert_events`, created by the alert engine. See
[what is recorded](../alerting/rules.md#what-is-recorded).

Events are rows in `otel_logs` with `LogAttributes['tracemelt.event'] = 'true'`
and `LogAttributes['event.name']` set.

## Limits

| Limit | Value |
|---|---|
| OTLP request size | 4 MiB (gRPC and HTTP) |
| Collector memory | 512 MiB container limit, `GOMEMLIMIT` 400 MiB, `memory_limiter` at 80% |
| Export queue | 5000 batches, stored on disk in the `collector-queue` volume |
| Export retry | Up to 10 minutes per batch, then the batch is dropped |

## Durability, as tested

On 2026-11-27 `scripts/outage-test.sh 300` passed: ClickHouse was stopped for
300 seconds, 20 log records were sent, the collector was restarted while
ClickHouse was still down, 20 more records were sent, and all 40 were in
ClickHouse 26 seconds after it came back, with no duplicates.

On 2026-12-07 `scripts/outage-test.sh 60` also passed: the health monitor
delivered an outage webhook while ClickHouse was stopped, restarting the
monitor did not duplicate it, and all 40 queued records arrived without
duplicates after recovery.

## Known limitations

- **A collector started during a ClickHouse outage leaves `EventName` empty.**
  It cannot inspect the table columns at startup, so the optional `EventName`
  column in `otel_logs` stays empty until the collector is restarted with
  ClickHouse up. See [ADR 0001](../project/adr/0001-schema-init-job.md).
- **Up to 5 seconds of data sits in memory.** The batch processor holds data
  before it reaches the on-disk queue. A collector crash loses that window.
- **Outages longer than 10 minutes drop data.** Retries are bounded on
  purpose. The `collector-export-queue-backlog` rule warns when batches are
  waiting, and the independent health monitor sends outage webhooks.
- **Alerting is basic.** See [alert limitations](../alerting/rules.md#limitations).
- **Static ingest credentials.** Named tokens live in the environment; there
  are no central service accounts or enforcement of `service.name` resource
  attributes. See [ingest security](../operations/ingest-security.md#limitations).
- **Redaction is a safety net**, see [what is masked](../operations/self-observability.md#what-is-masked-by-default).
- **Backups are manual**, see [back up and restore](../operations/backup-and-restore.md#limitations).
- **Development TLS only.** The local CA is self-signed; automatic certificate
  rotation and mutual TLS are not implemented.
- **One OIDC viewer level.** No RBAC, teams or service accounts. Only local Dex
  is verified; external providers need their own validation. See
  [OIDC limitations](../operations/oidc.md#limitations).

## Related

- [Quickstart](../getting-started/quickstart.md)
- [Query API reference](../api/query-api.md)
- [Self-observability and data handling](../operations/self-observability.md)
- [Back up and restore](../operations/backup-and-restore.md)
- [Alert rules and limitations](../alerting/rules.md)
- [Roadmap](../project/roadmap.md)
