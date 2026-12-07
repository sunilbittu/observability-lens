# Roadmap

!!! warning "Status: planned"
    Only items marked done have code in the repository. There are no dates.
    Applies to: `dev` (no release exists).

Phases are worked in order. A phase is complete only when its acceptance
checks have been run and the results recorded.

## Phase -1: truth and docs live

State: in progress.

| Check | State |
|---|---|
| Docs URL returns 200 | done |
| GitHub Pages serves the `gh-pages` branch root | done |
| `mkdocs build --strict` passes | done |
| Navigation references only existing files | done |
| Every page carries a status banner | done |
| `/latest/` returns 200 | not done: no release exists, the site root points at `dev` |
| Ports and environment variables reference | done |
| Alerting limitations page | done |
| Remaining Wave 1 pages (MELT model, architecture, data model, no-data troubleshooting) | not done: they describe components that do not exist yet |

## Phase 0: verify the quickstart

State: done on 2026-11-27, with alerting limited as described in
[alert limitations](../alerting/rules.md#limitations). Ingest is verified: the collector accepts authenticated
OTLP and writes traces, logs, events and metrics to ClickHouse, the query API
reads them back, and the web UI shows them, including the trace waterfall and
the jump from a log record to its trace. A demo workload exists. An alert
rule fires and its webhook is delivered. Alert rules are created in a file,
not in the UI.

Acceptance: a new user can follow the quickstart without guessing, and every
command has a recorded expected output.

## Phase 1: harden single-node

State: started. Done so far: secrets from the environment, token
authenticated OTLP ingest, a persistent collector queue (tested with a 300
second outage and a collector restart), ClickHouse with no published ports,
query guardrails on a read-only ClickHouse user, a token guard on the API,
a webhook allowlist with SSRF protection,
collector and ClickHouse self-metrics with alert rules, including an 80% disk
usage rule, an independent ClickHouse outage monitor with persistent cooldowns,
default redaction, backup with a tested restore into a scratch database.

Not done: TLS, rate limits, per-service ingest credentials, OIDC for the UI.

The Node.js and Python SDKs exist with fail-open, overload and shutdown
tests. They are not published.

Scope: secrets from the environment, authenticated OTLP ingest, an
authenticated UI and API, a persistent collector queue, query guardrails,
webhook allowlisting with SSRF protection, self-metrics, disk and retention
alerts, backup and restore, PII redaction defaults, fail-open SDK defaults.

## Phase 2: production shape

State: planned.

Scope: Postgres for rules, state, outbox and audit; OIDC and RBAC; separate
ClickHouse users; alert resolution, silences, dedup and durable notification
retries; histogram averages and real percentiles; per-series alerting; a Helm
chart; upgrade documentation.

## Phase 3: scale and enterprise

State: planned.

Scope: highly available ClickHouse, collector gateway replicas, downsampling,
tiered storage, multi-tenancy, quotas, tail sampling, cardinality controls and
migration guides.

## Related

- [Project status](../index.md)
- [Changelog](changelog.md)
