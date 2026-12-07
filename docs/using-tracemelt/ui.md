# Use the web UI

!!! warning "Status: prototype"
    The login flow and views are covered by `scripts/smoke.sh` as of
    2026-12-08. There are no automated browser-rendering tests. Applies to: `dev`.

The UI is static HTML, CSS and JavaScript served by the query API. It makes no
third-party requests.

## Open it

1. Start the stack with the demo workload:

    ```bash
    docker compose --profile demo up -d --build
    ```

2. Trust `.secrets/tls/ca.crt` and open `https://127.0.0.1:8000/`.
3. Sign in with `TRACEMELT_DEX_USER_EMAIL` and
   `TRACEMELT_DEX_USER_PASSWORD` from `.env`, then approve the login.

oauth2-proxy issues an `HttpOnly`, `Secure`, host-prefixed session cookie.
The OIDC tokens and password are not kept in browser storage. Sign out returns
to the proxy's login flow. See [OIDC](../operations/oidc.md) for external
provider settings and API examples.

## Views

| View | What it shows |
|---|---|
| Overview | Services with span counts and failure rate, and the latest failed traces. Select a service to see its traces. |
| Traces | Recent traces, filtered by service or failed only. Select a trace to open it. |
| Trace | A waterfall of every span, nested by parent. A failed span has a mark beside its name and a red strip under its bar. Select a span for its attributes. Log records that carry the trace id are listed below. |
| Logs | Log records, with a text search on the message and a service filter. **Open trace** jumps to the trace a record belongs to. |
| Metrics | Gauge metrics, charted as the average per service. Hover, or focus the chart and use the arrow keys, to read values; or switch to a table. Lines break where data is missing. |
| Events | Log records tagged as events, with their attributes. |
| Alerts | What the alert engine recorded: each firing and the outcome of its webhook. Read-only. |

The time range (15m, 1h, 6h, 24h) applies to every view. List views refresh
every 10 seconds while the tab is visible.

## Find a failed request

1. On **Overview**, select one of the latest failed traces.
2. In the waterfall, the bars with a red strip are the spans that failed. The
   deepest failed span is usually the cause.
3. Select that span to read its status message and attributes.
4. Read the log records under the waterfall for what each service logged.

With the demo workload, the payments service slows down and fails for 3
minutes out of every 12, so failed `POST /checkout` traces appear regularly.

## Limitations

- Every authenticated user is a viewer. There are no roles, teams or audit log.
- Only local Dex is verified. External provider compatibility has not been
  tested, and there is no back-channel logout or group synchronization.
- Alerts are read-only: rules are edited in a file, see [Alert rules](../alerting/rules.md).
- No Dashboards or Infrastructure views. Sum metrics and histograms
  are listed but cannot be charted.
- Lists show the newest 100 traces or 200 records, with no paging.
- Times are shown in the browser's time zone.

## Related

- [Query API reference](../api/query-api.md)
- [Quickstart](../getting-started/quickstart.md)
