# Use the web UI

!!! warning "Status: prototype"
    The login flow and API views are covered by stack smoke tests. There are no
    automated browser-rendering tests yet.

The UI is static HTML, CSS and JavaScript served by the query API. It makes no
third-party requests and renders API values as text rather than HTML.

## Open it

1. Start the stack with `docker compose --profile demo up -d --build`.
2. Trust `.secrets/tls/ca.crt` and open `https://127.0.0.1:8000/`.
3. Sign in with `TRACEMELT_DEX_USER_EMAIL` and
   `TRACEMELT_DEX_USER_PASSWORD` from `.env`, then approve the login.

oauth2-proxy issues an `HttpOnly`, `Secure`, host-prefixed session cookie. OIDC
tokens and passwords are not kept in browser storage. The local Dex identity is
bootstrapped as an admin.

## Views

| View | What it shows |
|---|---|
| Overview | Accessible services, span counts, failure rates and latest failed traces. |
| Traces | Recent traces filtered by service or failure; select one for a parent-nested span waterfall, attributes and correlated logs. |
| Logs | Text search, service filter and links to the corresponding trace. |
| Metrics | Gauges and histograms per service. Histograms offer average, p50, p90, p95 and p99. Hover or use arrow keys, and switch to a table. |
| Events | Structured event logs, attributes and trace links. |
| Alerts | Current per-series states, firing/resolution/delivery history. Operators also get rule editing, enable/disable, silences and the notification outbox. |
| Settings | Admins manage global roles, teams, service accounts and the audit log. |

The time range (15m, 1h, 6h, 24h) applies to telemetry and alert history. Main
list views refresh every 10 seconds while visible. Rule and settings editors are
not refreshed underneath an active edit.

## Manage alerting

Operators can create or edit the JSON rule configuration in **Alerts**. Group by
`service` or other attributes to create independent series. A silence requires
an end time and reason. Delivery failures remain in the outbox with attempts,
next retry and last error.

Rule updates reset incident state. Token creation and rotation display the new
service-account token once; copy it into a secret manager immediately. Audit
entries contain the mutation and actor but not the token.

## Teams and visibility

Admins assign exact service names and members to a team. Members who are viewers
or operators see only the union of their teams' services. Admins remain global.
A user with no team memberships is unrestricted, so use explicit memberships
when tenant-like separation is needed. This is service-level visibility, not a
complete multi-tenant security boundary.

## Limitations

- Only local Dex login is verified in this repository; Helm expects an external
  OIDC provider that you must validate.
- There is no back-channel logout or OIDC group synchronization.
- Counters are stored but not charted. Histogram percentiles are estimates from
  explicit buckets, not raw observations.
- Lists show bounded recent results with no paging.
- Times are shown in the browser's time zone.
- No dashboard builder or infrastructure topology view exists.
