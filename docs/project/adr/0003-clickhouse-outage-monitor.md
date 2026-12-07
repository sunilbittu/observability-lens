# ADR 0003: Independent ClickHouse outage monitor

!!! warning "Status: prototype"
    Accepted on 2026-12-07 for the single-node stack. To be replaced by
    external monitoring and Postgres-backed state in Phase 2. Applies to: `dev`.

## Context

The rule engine reads telemetry and cooldown state from ClickHouse. A complete
ClickHouse outage therefore stops both rule evaluation and notification. The
collector can queue telemetry during an outage, but it cannot warn through a
rule whose own data and state are unavailable.

The monitor must not re-notify every time its container restarts. In-memory
cooldowns cannot provide that property, and a local JSON file is not suitable
for production-shaped alert state.

## Decision

- A separate `health-monitor` process runs `SELECT 1` against ClickHouse every
  10 seconds and treats three consecutive failures as an outage.
- Outage notifications go directly to the configured webhook through the same
  host allowlist and SSRF protections as alert-rule webhooks.
- Notification timestamps and the consecutive-failure count live in a SQLite
  database on the `health-monitor-data` volume. Deliveries are suppressed for
  the configured cooldown; failed or blocked deliveries are retried after 60
  seconds.
- The monitor starts when the ClickHouse container starts, without waiting for
  it to become healthy. Its own container health check verifies that the
  monitor loop is alive, not that ClickHouse is healthy.
- Exactly one monitor instance may run. Recovery resets the failure state but
  does not send a resolution notification.

## Consequences

- An outage can produce a webhook while ClickHouse and the rule engine are
  unavailable. Verified on 2026-12-07 with a 60 second outage: the notification
  arrived while ClickHouse was stopped and restarting the monitor did not
  duplicate it.
- Outage notifications are not written to `alert_events` and do not appear in
  the Alerts UI. Recovery is visible only in the monitor logs.
- The monitor is independent of ClickHouse but runs on the same host. It cannot
  detect a total host, Docker daemon or network failure.
- SQLite provides durable state for one node, not distributed coordination or
  a general notification outbox. The state volume is not included in the
  ClickHouse backup; deleting it resets the monitor's cooldown history.

## Alternatives rejected

- **Keep monitoring in the rule engine.** It cannot evaluate or persist state
  during the outage it is meant to report.
- **Keep cooldowns in memory or a JSON file.** Restarts can duplicate
  notifications, and JSON does not provide transactional state updates.
- **Add Prometheus and Alertmanager for this one check.** They are suitable for
  a larger external monitoring deployment but add two systems to operate before
  the single-node prototype has proved the outage path.
