# Configuration reference

!!! warning "Status: prototype"
    Describes the Phase 3 Compose stack and Helm chart. No tagged
    release exists.

## Ports

| Port | Service | Default binding | Purpose |
|---|---|---|---|
| 4317 | edge | `TRACEMELT_BIND`, default `127.0.0.1` | OTLP gRPC over TLS, managed bearer token and rate limit. |
| 4318 | edge | `TRACEMELT_BIND`, default `127.0.0.1` | OTLP HTTP over TLS, managed bearer token and rate limit. |
| 13133 | collector | loopback only | Unauthenticated collector health. |
| 8000 | edge | loopback only | HTTPS UI and API through OIDC. |
| 5432 | Postgres | not published | Application state, internal network only. |
| 8123, 9000 | ClickHouse | not published | Telemetry, internal network only. |

## Generated environment

`scripts/init-env.sh` writes a new `.env`; `scripts/init-edge.sh` adds missing
TLS, service credential, OIDC, Postgres and writer settings to an older file.
The file is ignored by git. Nothing has a default password.

| Variable | Default | Meaning |
|---|---|---|
| `TRACEMELT_INGEST_TOKEN` | generated | Internal edge-to-collector credential; rejected externally. |
| `TRACEMELT_INGEST_SERVICE_TOKENS` | generated | Initial `service:token` accounts imported by `db-init`; not a live token list. |
| `TRACEMELT_FLEET_TARGETS` | collector, tail-sampler, ingest-auth | API only. `name=role=url,...` health endpoints probed by `GET /api/fleet`. |
| `TRACEMELT_INGEST_RATE_PER_MINUTE` | `300` | Sustained OTLP requests per minute for each presented token. |
| `TRACEMELT_INGEST_RATE_BURST` | `50` | Burst above the sustained rate; excess receives 429. |
| `TRACEMELT_CLICKHOUSE_DB` | `otel` | Telemetry database. |
| `TRACEMELT_CLICKHOUSE_USER` | `tracemelt` | Administrative identity used by schema-init and local backup scripts. |
| `TRACEMELT_CLICKHOUSE_PASSWORD` | generated | Admin password; changing it after volume creation does not rotate ClickHouse. |
| `TRACEMELT_CLICKHOUSE_READER_PASSWORD` | generated | Password for select-only, limited `tracemelt_reader`. |
| `TRACEMELT_CLICKHOUSE_ALERT_PASSWORD` | generated | Password for select-only `tracemelt_alert`. |
| `TRACEMELT_CLICKHOUSE_WRITER_PASSWORD` | generated | Password for `tracemelt_writer`, with only SELECT and INSERT on telemetry tables. |
| `TRACEMELT_POSTGRES_DB` | `tracemelt` | Application-state database. |
| `TRACEMELT_POSTGRES_USER` | `tracemelt` | Application-state user. |
| `TRACEMELT_POSTGRES_PASSWORD` | generated | Postgres password. |
| `TRACEMELT_POSTGRES_HOST`, `TRACEMELT_POSTGRES_PORT` | `postgres`, `5432` | Connection location used by API, alerts and ingest-auth. |
| `TRACEMELT_BACKUP_PASSWORD` | generated | Letters/digits password for the ClickHouse zip. |
| `TRACEMELT_API_TOKEN` | generated | Legacy non-OIDC test identity; rejected by the external OIDC edge. |
| `TRACEMELT_RETENTION` | `72h` | Initial exporter TTL; storage-init replaces it with the tiered policy below. |
| `TRACEMELT_TELEMETRY_TTL_DAYS` | `90` | Raw telemetry expiration. |
| `TRACEMELT_HOT_HOURS` | `24` | Age before rows move to the cold volume. |
| `TRACEMELT_DOWNSAMPLE_TTL_DAYS` | `365` | Hourly rollup retention. |
| `TRACEMELT_TABLE_ENGINE` | `MergeTree` | Use `ReplicatedMergeTree` for HA. |
| `TRACEMELT_TAIL_SAMPLE_PERCENT` | `100` | Baseline whole-trace retention; errors, slow traces and traces with a `tracemelt.keep=true` span are always kept. |
| `TRACEMELT_BIND` | `127.0.0.1` | Host address for OTLP ports. |
| `TRACEMELT_OTLP_GRPC_PORT`, `TRACEMELT_OTLP_HTTP_PORT` | `4317`, `4318` | Host OTLP ports. |
| `TRACEMELT_COLLECTOR_HEALTH_PORT` | `13133` | Host collector health port. |
| `TRACEMELT_API_PORT` | `8000` | Host UI/API port. |

## OIDC and access control

| Variable | Default | Meaning |
|---|---|---|
| `TRACEMELT_OIDC_CLIENT_SECRET` | generated | oauth2-proxy client secret. |
| `TRACEMELT_OIDC_COOKIE_SECRET` | generated | Proxy cookie encryption secret. |
| `TRACEMELT_OIDC_PROXY_SECRET` | generated | Proof that verified identity headers came from the trusted edge. |
| `TRACEMELT_DEX_USER_EMAIL` | `demo@tracemelt.local` | Local login and bootstrap admin. |
| `TRACEMELT_DEX_USER_PASSWORD` | generated | Local Dex password, stored by Dex as bcrypt. |
| `TRACEMELT_BOOTSTRAP_ADMIN_EMAIL` | Dex email | First global admin, inserted without replacing an existing role. |
| `TRACEMELT_OIDC_DEFAULT_ROLE` | `viewer` | Role assigned at first login; only viewer/operator are accepted. |
| `TRACEMELT_OIDC_ISSUER_URL` | local Dex URL | OIDC issuer. |
| `TRACEMELT_OIDC_CLIENT_ID` | `tracemelt` | OIDC client ID. |
| `TRACEMELT_OIDC_REDIRECT_URL` | local callback | Registered oauth2-proxy callback. |
| `TRACEMELT_OIDC_SKIP_DISCOVERY` | `true` locally | Set false for provider discovery. |
| `TRACEMELT_OIDC_LOGIN_URL`, `TRACEMELT_OIDC_REDEEM_URL`, `TRACEMELT_OIDC_JWKS_URL`, `TRACEMELT_OIDC_PROFILE_URL` | local Dex | Explicit endpoints; set empty to use discovery. |
| `TRACEMELT_OIDC_EMAIL_DOMAINS` | `*` | Allowed email domains; restrict this in real deployments. |
| `TRACEMELT_OIDC_WHITELIST_DOMAINS` | local host | Allowed post-login redirect domains. |

Roles are viewer, operator and admin. Team service assignments are exact names.
See [OIDC](../operations/oidc.md).

## Alerts and webhooks

| Variable | Default | Meaning |
|---|---|---|
| `TRACEMELT_ALERT_INTERVAL_SECONDS` | `30` | Evaluation interval, minimum 5 seconds. Rules reload from Postgres each pass. |
| `TRACEMELT_ALERT_BOOTSTRAP_RULES` | unset except db-init | Optional TOML imported only when no rules exist. |
| `TRACEMELT_WEBHOOK_ALLOWED_HOSTS` | `webhook-sink` | Allowed webhook hosts. |
| `TRACEMELT_WEBHOOK_PRIVATE_HOSTS` | `webhook-sink` | Allowed hosts that may resolve privately; loopback/link-local remain blocked. |
| `TRACEMELT_HEALTH_CHECK_INTERVAL_SECONDS` | `10` | Independent ClickHouse probe interval. |
| `TRACEMELT_CLICKHOUSE_OUTAGE_FAILURES` | `3` | Failed probes before outage notification. |
| `TRACEMELT_CLICKHOUSE_OUTAGE_COOLDOWN_SECONDS` | `3600` | Delivered outage notification cooldown. |
| `TRACEMELT_CLICKHOUSE_OUTAGE_WEBHOOK_URL` | demo receiver | Outage webhook destination. |
| `TRACEMELT_HEALTH_MONITOR_STATE` | volume path | Persistent SQLite monitor state. |

## Storage and limits

ClickHouse owns `otel_logs`, `otel_traces`, trace-ID materialized views,
`otel_metrics_gauge`, `otel_metrics_sum`, `otel_metrics_histogram`,
`otel_metrics_exponential_histogram` and `otel_metrics_summary`. The exporter's
DDL runs in `schema-init`. Events are specially tagged log rows.

Postgres owns schema migrations, users, teams, service accounts, rules,
alert_states, alert_events, silences, outbox and audit_log. See
[ADR 0006](../project/adr/0006-postgres-application-state.md).

| Limit | Value |
|---|---|
| OTLP request | 4 MiB. |
| Collector container | 512 MiB, Go limit 400 MiB, memory limiter at 80%. |
| Collector disk queue | 5000 batches. |
| Export retry | Up to 10 minutes per batch, then dropped. |
| API query | 10 seconds, 1 GB, 10000 result rows, 16 concurrent queries per reader. |
| Alert measurement | 10000 raw histogram rows or grouped series per pass. |
| Outbox retry | 5 second initial exponential backoff, capped at one hour; no maximum age. |

## Known limitations

- Up to 5 seconds of telemetry sits in the collector batch processor; a crash
  can lose it. Outages beyond the 10-minute export retry bound drop batches.
- A collector first started while ClickHouse is down can leave the optional log
  `EventName` column empty until restarted with ClickHouse available.
- Managed account names replace `service.name`; tenant IDs are authenticated at
  the gateway. Admins and the `default` tenant still need careful review.
- Team service lists and quotas are exact, not a full capacity scheduler or
  arbitrary OpenTelemetry policy engine.
- External OIDC compatibility is not verified by this repository.
- Backups are manual and local; live cutover restore is not tested.
- Built-in Postgres and local Dex are not highly available. ClickHouse HA is
  optional and must be enabled explicitly.
- Development TLS has no automatic rotation or mutual TLS.
