# ADR 0006: Postgres application state and coordinated alert delivery

!!! warning "Status: accepted"
    Supersedes [ADR 0002](0002-alert-rules-file.md) for Phase 2. ClickHouse
    remains the telemetry store; Postgres owns mutable application state.

## Context

Phase 1 file rules and ClickHouse cooldown rows could not provide audited rule
editing, roles, silences, incident resolution, durable delivery or coordinated
workers. A webhook attempted directly after inserting a row was not recoverable.

## Decision

- Postgres stores users, teams, service-account token hashes, rules, per-series
  alert state, silences, event history, a notification outbox and audit records.
- Schema changes are numbered transactional migrations serialized by an
  advisory lock. A one-shot job runs before dependent Compose services.
- A rule and canonical JSON series key identify an incident. A transaction
  advisory lock serializes evaluators for that incident.
- Firing or resolving and enqueueing its notification commit together. The
  outbox retains failed deliveries and retries with capped exponential backoff.
- Delivery workers lock outbox rows with `FOR UPDATE SKIP LOCKED`. Notification
  IDs let receivers deduplicate a retry after an ambiguous response.
- The alert ClickHouse identity becomes read-only. The collector uses a separate
  insert/select identity; only schema-init uses the administrative identity.
- OIDC identifies people. Global viewer/operator/admin roles authorize actions;
  optional team memberships restrict telemetry to explicitly named services.

## Consequences

- Rules can be changed without restarting the alert engine, and every mutation
  is audited.
- Resolution and delivery survive process restarts. Multiple evaluators do not
  intentionally enqueue the same transition concurrently.
- A delivered response can still be ambiguous if the process fails after the
  receiver commits but before the outbox commits. Receiver-side idempotency is
  required for exactly-once effects.
- Postgres becomes required and must be backed up with ClickHouse.
- Team service lists are exact names, not arbitrary OpenTelemetry policy.
