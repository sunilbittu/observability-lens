# tracemelt

!!! warning "Status: prototype"
    OTLP ingest into ClickHouse, a query and management API, a web UI,
    Postgres-backed alerting/RBAC, a Helm chart and Node.js and Python SDKs
    exist. The Node.js SDK is on npm; the Python SDK is not yet on PyPI. Applies to: `dev` (no release exists).

tracemelt is a planned open-source, OpenTelemetry-native observability
platform for metrics, events, logs and traces (MELT). It is intended to be
self-hostable and licensed under Apache-2.0.

## What exists today

| Component | Status |
|---|---|
| Documentation site (MkDocs Material, mike, GitHub Pages) | prototype |
| OTLP ingest (OpenTelemetry Collector to ClickHouse), TLS edge with managed tokens and rate limits | prototype |
| Query/management API with OIDC, RBAC, teams and audit | prototype |
| Web UI (traces, logs, events, gauges, histograms, alert and admin management) | prototype |
| Postgres-backed alert engine (six signals, per-series state, resolution, silences and durable outbox) | prototype |
| Independent ClickHouse outage monitor | prototype |
| Tenant-aware ingest, quotas and metric-series caps | prototype |
| Collector gateway replicas and tail sampling | prototype |
| Hourly rollups and hot/cold retention | prototype |
| Replicated ClickHouse with Keeper | prototype, replication/failover verified locally |
| Helm chart with external OIDC and persistent volumes | prototype, standard and HA rendering |
| Node.js SDK (on npm) and Python SDK (not yet on PyPI; see [limitations](instrumentation/sdks.md#limitations)) | prototype |
| Advanced infrastructure topology views and highly available Postgres | planned |

"Planned" means no code for it is in the repository.

## Architecture

The following are implemented in the prototype:

- OTLP is the only ingest contract. No proprietary telemetry protocol.
- The OpenTelemetry Collector (contrib) receives OTLP on gRPC `4317` and HTTP `4318`.
- ClickHouse stores telemetry in tables owned by the collector's `clickhouseexporter`.
- Events are structured logs tagged with `tracemelt.event = "true"`, not a new signal.

## Where to go next

- [Quickstart](getting-started/quickstart.md): start the stack and prove data reaches ClickHouse.
- [Node.js and Python SDKs](instrumentation/sdks.md): send telemetry from an application.
- [Use the web UI](using-tracemelt/ui.md): sign in and find a failed request.
- [Alert rules and limitations](alerting/rules.md)
- [Self-observability and data handling](operations/self-observability.md): what tracemelt reports about itself and what it masks.
- [Back up and restore](operations/backup-and-restore.md)
- [Query API reference](api/query-api.md): endpoints, limits and guardrails.
- [Configuration reference](reference/configuration.md): ports, environment variables, limits and known limitations.
- [Roadmap](project/roadmap.md): phases, their acceptance criteria and current state.
- [Changelog](project/changelog.md): what has changed in this repository.
