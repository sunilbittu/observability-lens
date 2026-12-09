# Changelog

!!! warning "Status: prototype"
    No version of tracemelt has been released. Entries below describe changes
    to this repository. Applies to: `dev`.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## Unreleased

### Fixed

- OTLP gRPC ingest stopped listening because `ingest-auth` discarded its `grpc.Server`
  reference; the gRPC quota path was unreachable.

### Added

- Audit tamper evidence: a Postgres-maintained SHA-256 hash chain on `audit_log`
  (migrations 5 and 6), `GET /api/audit/verify`, `GET /api/audit/export` (json or csv,
  filtered), and triggers that reject UPDATE, DELETE and TRUNCATE on the table.
- `GET /api/fleet`: read-only health, `up_since` and `last_seen` for the collector gateway,
  tail sampler and ingest-auth. No remote configuration.
- Phase 3 multi-tenancy: authenticated tenant metadata on every signal,
  tenant-scoped telemetry and alert administration, and default-tenant migration.
- Persistent per-tenant request, daily-byte and active-metric-series quotas for
  OTLP HTTP and gRPC, with transactional new-series admission and 429/backpressure.
- Money-path tail policy: traces with a `tracemelt.keep=true` span are always kept.
- Retention cost model and migration guides (Grafana, SigNoz, Datadog, ELK).
- Dedicated tail-sampling tier with trace-ID consistent-hash routing, per-pod
  persistent queues, and error/latency/baseline policies.
- Hourly gauge and histogram rollups, bounded historical backfill, 7d/90d UI
  ranges, and hot/cold ClickHouse retention.
- Optional three-replica ClickHouse with three-node Keeper, Replicated database
  and tables, headless service discovery, and isolated failover testing.
- Multi-tenancy, scaling and Phase 3 migration guides.
- Phase 2 application state in Postgres: transactional migrations, managed
  rules, per-series incidents, silences, durable notification outbox and audit.
- Viewer/operator/admin RBAC, team service scopes, and managed service accounts
  with hashed tokens, one-time creation/rotation and immediate disable.
- Alert resolution, sustained breach durations, grouping by up to three
  attributes, coordinated workers and capped exponential webhook retries.
- Histogram averages and bucket-interpolated p50/p90/p95/p99 queries and charts;
  `histogram_avg` and `histogram_quantile` alert signals.
- Separate ClickHouse writer identity; the alert identity is now read-only.
- Helm chart for the full stack with external OIDC, existing secrets, persistent
  volumes and repeatable migration jobs.
- Matched ClickHouse/Postgres backup sets, scratch restores for both, and
  Kubernetes and upgrade guides.
- Single-node Docker Compose stack: OpenTelemetry Collector contrib 0.166.0
  writing to ClickHouse 26.8.48.11.
- OTLP ingest requires TLS and a named per-service bearer token. The internal
  shared collector token and invalid requests get HTTP 401 at the edge.
- Per-token OTLP rate limits return HTTP 429 above the configured allowance.
- OIDC for the UI and API: oauth2-proxy with local Dex, HTTPS-only access,
  verified identity headers, secure proxy cookies and no direct API port.
  Legacy API-token login is rejected externally.
- On-disk collector export queue with bounded retries.
- One-shot `schema-init` job creates the exporter's tables, so the collector
  can start and queue data while ClickHouse is down.
- `scripts/outage-test.sh` to test durability across a ClickHouse outage.
- Read-only query API (FastAPI) for services, traces, logs, events and gauge
  metrics, guarded by a bearer token.
- Web UI served by the query API: overview, traces with a span waterfall,
  logs with a jump to the trace, gauge charts and events.
- Browser sign-in: `POST /api/session` exchanges the API token for an
  `HttpOnly` session cookie. Strict content security policy on every response.
- Demo workload behind `docker compose --profile demo`.
- Alert engine: `log_count`, `error_spans` and `metric_avg` threshold rules
  from `deploy/alerts/rules.toml`, with cooldowns that survive a restart.
- Alert webhooks with egress controls: host allowlist, public addresses only
  unless a host is explicitly listed as private, loopback and link-local
  always refused, no redirects, connection pinned to the checked address.
- `alert_events` table, `GET /api/alerts` and an Alerts view in the UI.
- ClickHouse user `tracemelt_alert`: reads telemetry, writes only
  `alert_events`.
- Demo webhook receiver in the `demo` profile.
- Default redaction in the collector: values of sensitive attribute keys,
  bearer tokens and card-shaped numbers are masked in attributes and log
  bodies before storage.
- Self-observability: the collector's own metrics and a short list of
  ClickHouse metrics are collected, with shipped alert rules for the export
  queue, disk usage above 80% and part count.
- `metric_percentage` alert signal: averages two gauges independently and
  returns their percentage, with missing data and zero denominators handled
  as `no_data`.
- Independent ClickHouse outage monitor: three failed `SELECT 1` checks send a
  webhook even while the rule engine cannot run. SQLite persists cooldowns,
  failed deliveries retry, and the outage test checks delivery and restart
  behavior.
- `scripts/backup.sh` and `scripts/restore-test.sh`, run in CI.
- Node.js and Python SDKs in `sdk/` (Node.js published to npm as `tracemelt` 0.1.0; Python not yet published): thin wrappers over the
  upstream OpenTelemetry SDKs with `count`, `gauge`, `timing` and `event`
  helpers, a `node -r tracemelt/register` hook and a `tracemelt` command for
  Python. Fail-open, bounded queues, console and logging capture off by
  default.
- ClickHouse user `tracemelt_reader`: select-only, with time, memory and row
  limits it cannot raise.
- `scripts/init-env.sh` to generate secrets and `scripts/smoke.sh` to verify
  ingest end to end.
- Configuration reference page.
- Apache-2.0 `LICENSE` and a `README`.
- Roadmap and changelog pages.
- Strict docs build as a gate before every docs deploy.

### Changed

- Project name in the docs is now tracemelt. The repository and docs URL
  remain `observability-lens`.
- The landing page and quickstart describe only what is in the repository.
  The quickstart is now a verified ingest tutorial.
- Quickstart moved to `getting-started/quickstart.md`. The old
  `/quickstart/` URL no longer resolves.

### Fixed

- Development certificates now include CA and server key-usage extensions
  required by Python 3.14's stricter TLS verification.
- The ingest edge resolves the collector at request time, so a collector
  restart does not leave NGINX sending to a stale container IP address.
- Broken link to a missing roadmap page, which made `mkdocs build --strict`
  fail.
- Unclosed code block in the quickstart.
- GitHub Pages 404: Pages now serves the `gh-pages` branch root and the site
  root redirects to `dev`.
