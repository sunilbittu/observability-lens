# tracemelt

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

All three audiences are in scope; no single audience has been prioritized:

- On-call engineers investigating failures across traces, logs, metrics and alerts.
- Platform engineers operating telemetry infrastructure and managing access.
- Application developers debugging their services.

## Product Purpose

tracemelt is a self-hosted, OpenTelemetry-native observability prototype for metrics, events, logs and traces (MELT). It helps engineers inspect service health, investigate failed requests, correlate telemetry, and manage alerts and access.

Success means users can find relevant telemetry, move from a log to its trace, inspect the span waterfall, understand alert state and delivery, and perform management tasks allowed by their role.

## Positioning

OTLP is the only ingest contract. The OpenTelemetry Collector writes telemetry into ClickHouse; Postgres stores application and alerting state. Events are structured logs marked `tracemelt.event = "true"`, not a separate proprietary signal.

The project is Apache-2.0 licensed and intended for self-hosting. Preserve its prototype status. Do not imply a released, hosted, enterprise-ready, or production-proven service.

## Operating Context

The browser UI is a React application built with Vite and served as static assets by FastAPI. Docker Compose runs the local stack, including ClickHouse, Postgres, the collector, TLS gateway, Dex and oauth2-proxy. A Helm chart exists for Kubernetes.

Users sign in through OIDC over HTTPS. Viewer, operator and admin roles control capabilities; teams scope service visibility. The local Dex identity is bootstrapped as an admin.

The UI offers Overview, Traces, Logs, Metrics, Events, Alerts and admin Settings. Shared time ranges are 15 minutes, 1 hour, 6 hours, 24 hours, 7 days and 90 days. Main lists refresh every 10 seconds while visible; active management edits are preserved. Timestamps use the browser's time zone.

Local public ports are configurable through `.env`; use the configured origin rather than assuming the internal listener port. Secrets and credentials must remain outside product documentation and source control.

## Capabilities and Constraints

- Trace filtering, parent-nested span waterfalls, attributes and correlated logs.
- Log text search, service filters, structured events and trace links.
- Gauge charts and histogram averages and estimated percentiles, with a table alternative.
- Per-series alert state, history, resolution, silences and durable notification retries. Operators can edit rule configuration.
- Admin management of roles, teams, service accounts, tenant quotas and audit records. Quota controls expose requests per minute, bytes per day and active metric-series caps, alongside current usage. Newly created or rotated service-account tokens are shown once.
- Team visibility is service-level scoping, not a complete multi-tenant security boundary. A user without team memberships is unrestricted; admins remain global.
- Only the local Dex identity-provider flow has been verified. External OIDC compatibility must be validated. Back-channel logout and OIDC group synchronization are absent.
- Counters are stored but not charted. Lists contain bounded recent results without pagination. No dashboard builder or infrastructure topology view exists.
- High availability, downsampling, tiered storage, full multi-tenancy, tail sampling and broader cardinality controls remain outside this UI migration's verified capability claims. Tenant quota controls already present in Settings are preserved.
- Node.js and Python SDKs exist but are not published to npm or PyPI.
- The existing UI makes no third-party requests, renders API values as text, and keeps OIDC tokens and passwords out of browser storage.

## Brand Commitments

Use the name `tracemelt`. Preserve the user's repository design law for future interface work. This product record does not choose or replace the incumbent visual identity.

## Evidence on Hand

- `README.md` and `docs/index.md`: prototype status, scope and architecture.
- `docs/using-tracemelt/ui.md`: implemented workflows and limitations.
- `docs/project/roadmap.md` and `docs/project/changelog.md`: delivered versus planned work and recorded validation.
- `api/app/static/`: incumbent UI, real assets and implementation.
- `demo/`: synthetic sample workload for local demonstrations, not customer evidence.
- `scripts/smoke.sh` and repository tests: validation procedures. Recorded historical results are not proof that a future revision has passed.

No customer endorsements, adoption figures, pricing or comparative performance claims have been established. Do not fabricate them or present demo telemetry as customer production data.

## Product Principles

- Preserve an open OTLP ingest contract and self-hosted operation.
- Support investigation across signals using real telemetry and explicit correlations.
- Make permissions, service scope and management consequences understandable.
- State prototype limitations and distinguish implemented behavior from roadmap intent.
- Keep credentials private and retain authenticated, encrypted access.

## Open Decisions

Audience prioritization, comparative market positioning, product-specific accessibility requirements and measurable usability targets remain undecided. Do not treat their absence as permission to invent claims or requirements.
