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
[alert limitations](../alerting/rules.md#remaining-limitations). Ingest is verified: the collector accepts authenticated
OTLP and writes traces, logs, events and metrics to ClickHouse, the query API
reads them back, and the web UI shows them, including the trace waterfall and
the jump from a log record to its trace. A demo workload exists. An alert
rule fires and its webhook is delivered. Alert rules are created in a file,
not in the UI.

Acceptance: a new user can follow the quickstart without guessing, and every
command has a recorded expected output.

## Phase 1: harden single-node

State: done on 2026-12-08. Secrets come from the environment. OTLP uses TLS,
named per-service credentials and per-token rate limits. The UI and API use
HTTPS and a verified OIDC login with no direct API port. The collector has a
persistent queue tested with a 300 second outage and a collector restart.
ClickHouse has no published ports, queries use a read-only limited user, and
webhooks use an allowlist with SSRF protection. Self-metrics include an 80%
disk usage alert, and an independent outage monitor has persistent cooldowns.
Default redaction, backup with a tested restore into a scratch database and
fail-open SDK tests are verified.

External identity-provider compatibility is unverified. RBAC, teams and
service accounts belong to Phase 2.

The Node.js and Python SDKs exist with fail-open, overload and shutdown
tests. Both are published as `tracemelt` 0.1.0 on npm and PyPI.

Scope: secrets from the environment, authenticated OTLP ingest, an
authenticated UI and API, a persistent collector queue, query guardrails,
webhook allowlisting with SSRF protection, self-metrics, disk and retention
alerts, backup and restore, PII redaction defaults, fail-open SDK defaults.

## Phase 2: production shape

State: done on 2026-12-08.

Delivered: versioned Postgres migrations for rules, per-series state, outbox,
silences, users, teams, service accounts and audit; OIDC with
viewer/operator/admin roles and team service scopes; separate ClickHouse admin,
writer, reader and alert-reader users; alert resolution, dedup and durable
notification retries; histogram averages and bucket-interpolated percentiles;
per-series alerting; a Helm chart; matched backup/restore and upgrade docs.

Acceptance: 110 stack smoke checks, 170 API tests, 59 SDK tests, strict docs and
Helm lint/render passed. A matched ClickHouse/Postgres backup restored into
scratch databases. A 60-second outage and collector restart preserved all 40
records without duplicates; the independent monitor delivered once. Desktop and
mobile browser checks covered histogram and administration views.

## Phase 3: scale and enterprise

State: in progress.

Implemented scope: replicated ClickHouse and Keeper, per-pod collector gateway
and tail-sampler queues, consistent-hash trace routing, hourly gauge/histogram
rollups, hot/cold TTLs, enforced tenant identity and scoped queries, persistent
request/byte/series quotas, cardinality controls, HA Helm configuration, an
isolated replication test, and Phase 3 migration guides. Acceptance (`scripts/phase3-test.sh`, `scripts/ha-test.sh`) passes locally, including
money-path sampling and gRPC quotas. A retention cost model and migration
guides are published. First versions of two enterprise items now exist: audit
tamper evidence (a hash chain on the audit log, an admin verify endpoint, filtered
json/csv export, and Postgres triggers that make the table append-only) and a
read-only fleet inventory (health, `up_since` and `last_seen` for the collector
gateway, tail sampler and ingest-auth). See
[Audit controls and fleet inventory](../operations/audit-and-fleet.md). Not built:
an external anchor for the audit chain (deleting the newest rows is not detected, and a
database superuser can rewrite the chain), audit retention, per-tenant audit views,
fleet version reporting (no tier exposes one), per-replica inventory, and any remote
configuration push or fleet-wide rollout. Verification: `helm lint` and `helm template` pass for
standard and HA values, and both collector configs pass `otelcol-contrib validate`
(0.166.0). `scripts/upgrade-test.sh` upgrades a Phase 2 schema holding audit data
and verifies the chain. `scripts/phase3-test.sh` loses the tail sampler while spans
arrive and recovers the trace. Not verified: any run on a real Kubernetes cluster
(Keeper readiness, the DNS resolver to sampler pods, pod loss of a collector
gateway), a full Phase 2 to 3 upgrade of ClickHouse, and Helm lint in CI.

## Phase 4: hosted service and customer onboarding

State: planned. Existing SDKs, tenant scopes, service accounts and quotas are
foundations; the self-service hosted customer journey is not built or verified.

Delivery model: we operate a shared tracemelt backend and web UI. Customers
install `tracemelt` with `npm install tracemelt` or `pip install tracemelt`,
initialize it with their service token and hosted OTLP endpoint, restart their
application, and sign in to our web UI to view their telemetry. Package
installation alone does not enable collection. Supported automatic
instrumentation collects supported signals; business metrics require explicit
instrumentation. Customers do not need to deploy ClickHouse, Postgres,
collectors or the tracemelt UI.

Planned scope:

- Signup, organization creation and login, with automatic tenant provisioning
  and tenant-scoped customer roles. Global operator administration stays
  separate from customer access.
- Guided service setup with secure service-token issuance, one-time token
  display, rotation and revocation, plus copyable Node.js and Python
  initialization examples containing the hosted endpoint.
- First-data verification in the web UI, with actionable guidance when
  telemetry has not arrived and a path to the service's metrics, traces and logs.
- Shared hosting with enforced tenant isolation, per-tenant ingest and
  cardinality limits, retention policies and usage visibility. Capacity and
  operating costs are measured from telemetry volume, retention and query load.
- Repeatable versioned releases using the published container images described
  below, trusted TLS, verified production identity-provider integration,
  off-server database backups with tested restoration, monitoring, and
  documented upgrades, rollback and incident recovery.

Acceptance:

- A new customer can sign up, create a service, install and initialize either
  published SDK, and find its telemetry in the hosted UI without deploying
  backend infrastructure or requiring manual database changes by an operator.
- Two independent customer organizations cannot ingest into, query or manage
  each other's data or resources, including by supplying forged tenant labels
  or identifiers. Customer roles never receive global admin access.
- Token rotation and revocation, quota rejection, and SDK behavior during a
  backend outage are verified end to end. First-data guidance works for both
  successful setup and missing or invalid configuration.
- Representative customer traffic is load-tested to establish supported ingest
  rates, query concurrency, storage growth and a monthly infrastructure budget.
- Production deployment, backup restoration and upgrade/rollback checks pass in
  the actual hosting environment before customer launch. Any remaining
  single-instance failure points and recovery expectations are documented.

## Future scope

State: planned. No code exists for these items.

- Published container images. Only two images are built from this repository:
  `tracemelt/api` (the API and web UI) and `tracemelt/schema-init`. Everything
  else in the stack is an upstream image. The plan is to publish both to GitHub
  Container Registry from a GitHub Actions workflow on a version tag, built for
  amd64 and arm64, and to point the Helm chart defaults at them. Docker Compose
  would keep building from source by default. Today `tracemelt/api:dev` cannot
  be pulled from any registry. This also needs a first release tag, which does
  not exist yet.

## Related

- [Project status](../index.md)
- [Changelog](changelog.md)
