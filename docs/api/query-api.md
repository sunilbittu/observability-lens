# API reference

!!! warning "Status: prototype"
    Paths and response fields may change before the first tagged release.

The API exposes read-only ClickHouse telemetry queries and audited management of
Postgres application state. NGINX exposes it with oauth2-proxy over HTTPS; the
API itself has no published host port or Kubernetes service outside the cluster.

## Authentication and authorization

Every endpoint except `GET /api/health` and `GET /api/auth-mode` requires an
OIDC proxy session. The old API and ingest tokens are rejected externally.
`GET /api/session` returns the email, global role and team memberships.

| Role | Access |
|---|---|
| `viewer` | Read telemetry, current alert states and alert history. |
| `operator` | Viewer plus rules, silences and notification-outbox visibility. |
| `admin` | Operator plus users, teams, service accounts and audit history. |

A user with team memberships can read only services explicitly assigned to
those teams. Team restrictions apply to traces, individual trace details, logs,
events, metrics and alert records. An admin, or a user with no team memberships,
is unrestricted. Unknown OIDC users receive `TRACEMELT_OIDC_DEFAULT_ROLE`,
which defaults to `viewer` and cannot be used to assign `admin`.

Log in through the configured provider and use the proxy cookie:

```bash
export TRACEMELT_OIDC_BASE_URL=https://127.0.0.1:8000
JAR=$(mktemp)
python3 scripts/oidc-login.py "$JAR"
curl --cacert .secrets/tls/ca.crt -b "$JAR" \
  "$TRACEMELT_OIDC_BASE_URL/api/services"
rm -f "$JAR"
```

## Telemetry endpoints

| Path | Parameters | Returns |
|---|---|---|
| `/api/services` | `since_minutes` | Services with span and error-span counts. |
| `/api/traces` | `since_minutes`, `limit`, `service`, `errors_only` | Recent traces, newest first. |
| `/api/traces/{trace_id}` | none | Up to 5000 accessible spans; `404` if none are visible. |
| `/api/logs` | `since_minutes`, `limit`, `service`, `q`, `trace_id` | Logs with substring search and trace correlation. |
| `/api/events` | `since_minutes`, `limit`, `service`, `name` | Logs tagged `tracemelt.event = "true"`. |
| `/api/alerts` | `since_minutes`, `limit`, `rule` | Firing, resolution and delivery history from Postgres. |
| `/api/alert-states` | none | Current per-rule, per-series incident state. |
| `/api/metrics` | `since_minutes` | Gauge, sum and histogram names. Gauges and histograms are chartable. |
| `/api/metrics/gauge` | `name`, `since_minutes`, `step_seconds`, `service` | Per-service average, minimum and maximum per time bucket. |
| `/api/metrics/histogram` | `name`, `since_minutes`, `step_seconds`, `service` | Per-service `avg`, `p50`, `p90`, `p95`, `p99` and sample `count`. |

Histograms with the same explicit bounds are aggregated within each service and
time bucket. Percentiles use linear interpolation within the selected bucket;
they are estimates from the stored distribution, not raw observations. Mismatched
bounds or bucket counts return `422` rather than a fabricated result.

All endpoints bound their parameters. `since_minutes` is 1–129600, `limit` is
1–1000, `step_seconds` is 10–86400 with at most 1500 requested buckets, and trace
IDs are exactly 32 lowercase hexadecimal characters. ClickHouse enforces query
time, memory and row limits through the API's select-only user.

## Management endpoints

| Method and path | Role | Purpose |
|---|---|---|
| `GET`, `POST /api/rules` | operator | List or create validated rules. |
| `PUT`, `DELETE /api/rules/{id}` | operator | Replace or delete a rule. Replacement resets its incident states. |
| `PATCH /api/rules/{id}` | operator | Set `{"enabled": true}` or `false`. |
| `GET`, `POST /api/silences` | operator | List or create time-bounded silences. |
| `DELETE /api/silences/{id}` | operator | Remove a silence. |
| `GET /api/outbox` | operator | Inspect pending, delivered and blocked notifications. |
| `GET /api/users` | admin | List identities. |
| `PUT /api/users/{email}` | admin | Set `viewer`, `operator` or `admin`; the last admin cannot be demoted. |
| `GET`, `POST /api/teams` | admin | List or create teams with `services` and `members`. |
| `PUT`, `DELETE /api/teams/{id}` | admin | Replace or delete a team. |
| `GET`, `POST /api/service-accounts` | admin | List accounts or create one. Creation returns the token once. |
| `POST /api/service-accounts/{id}/rotate` | admin | Replace the token and return the new plaintext once. |
| `DELETE /api/service-accounts/{id}` | admin | Disable an account. |
| `GET /api/audit` | admin | Newest audited mutations, bounded by `limit`. |
| `GET /api/audit/verify` | admin | Recompute the audit hash chain; returns `ok`, `rows_checked`, `first_broken_id`, `reason`, `head_hash`. |
| `GET /api/audit/export` | admin | Oldest-first export with `since`, `until`, `actor`, `action`, `format=json\|csv`, `limit` (max 100000). Itself audited. |
| `GET /api/fleet` | operator | Health, `up_since` and `last_seen` of the collector gateway, tail sampler and ingest-auth. Read only. |

Validation failures return `422`; a valid request for an unauthorized action
returns `403`; unavailable Postgres returns `503` without database details.
Audit detail never includes a service-account plaintext token. See
[Audit controls and fleet inventory](../operations/audit-and-fleet.md) for what the
chain does and does not prove.

## Limitations

- Counters remain stored but are not charted or alertable.
- Trace list duration still reports the longest span, not necessarily the full
  root-to-last-span elapsed time.
- Log search is a substring scan and can hit the ClickHouse time limit.
- Lists have bounded limits but no cursor pagination or caching.
- There is no public CORS or legacy API-token mode.
