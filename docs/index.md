# tracemelt

!!! warning "Status: prototype"
    OTLP ingest into ClickHouse, a read-only query API, a web UI, a basic
    alert engine and unpublished Node.js and Python SDKs exist. Applies to: `dev` (no release exists).

tracemelt is a planned open-source, OpenTelemetry-native observability
platform for metrics, events, logs and traces (MELT). It is intended to be
self-hostable and licensed under Apache-2.0.

## What exists today

| Component | Status |
|---|---|
| Documentation site (MkDocs Material, mike, GitHub Pages) | prototype |
| OTLP ingest (OpenTelemetry Collector to ClickHouse), TLS edge with named tokens and rate limits | prototype, verified 2026-12-07 |
| Query API (read-only, OIDC protected, gauges only for metrics) | prototype, verified 2026-12-08 |
| Web UI (overview, traces with waterfall, logs, gauge metrics, events), OIDC login | prototype, verified 2026-12-08 |
| Alert engine (four threshold signals, webhook with an allowlist) and independent ClickHouse outage monitor; see [limitations](alerting/rules.md#limitations) | prototype, verified 2026-12-07 |
| Node.js and Python SDKs (not on npm or PyPI; see [limitations](instrumentation/sdks.md#limitations)) | prototype, verified 2026-11-28 |
| Infrastructure metrics receivers | planned |

"Planned" means no code for it is in the repository.

## Intended design

The first two items are implemented in the prototype. The rest are design decisions:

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
