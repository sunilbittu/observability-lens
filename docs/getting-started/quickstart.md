# Quickstart

!!! warning "Status: prototype"
    Verified on 2026-12-08 with Docker 29.5.3, Compose v5.1.4, collector
    contrib 0.166.0 and ClickHouse 26.8.48.11 on macOS (arm64). This covers
    OTLP ingest into ClickHouse, the query API, the web UI and alerting.
    The SDKs have their own page. Applies to: `dev`.

This tutorial starts the single-node stack and proves that authenticated
OTLP data reaches ClickHouse.

## Before you start

You need Docker with Compose v2, `curl`, `openssl` and `python3`. Ports `4317`,
`4318`, `8000` and `13133` must be free on loopback, or change them in `.env` after step 1.

## 1. Generate secrets

```bash
scripts/init-env.sh
```

Expected output:

```text
wrote .env
wrote TLS certificates, per-service ingest credentials and OIDC secrets
```

The script generates ClickHouse credentials, an internal collector token,
named tokens for each sender, a local development CA and OIDC secrets. It
refuses to overwrite an existing `.env`. On an older installation, run
`scripts/init-edge.sh` to add these without changing existing secrets.

## 2. Start the stack

```bash
docker compose --profile demo up -d --build
docker compose ps --format '{{.Service}}\t{{.State}}'
```

Expected output, after the images have been pulled:

```text
alerts	running
api	running
clickhouse	running
collector	running
demo	running
dex	running
edge	running
health-monitor	running
ingest-auth	running
oauth2-proxy	running
postgres	running
tail-sampler	running
webhook-sink	running
```

The `demo` profile adds a sample workload (three services that send traces,
logs, events, gauges and latency histograms) and a receiver for alert webhooks. Leave the flag
out to run without them. Only `edge` publishes OTLP or the UI/API, and HTTPS
is required.

## 3. Run the smoke test

```bash
scripts/smoke.sh
```

Expected output:

```text
PASS  collector health (200)
PASS  health monitor healthy (healthy)
PASS  logs without token rejected (401)
...
PASS  internal shared token rejected at edge (401)
PASS  per-service rate limit returns 429 (1)
PASS  OIDC login creates a proxy session (0)
...
PASS  ui without auth redirects to OIDC (302)
PASS  session cookie is HttpOnly and Secure (0)
...
PASS  slow query killed by time limit (Code: 159)
PASS  large result killed by row limit (Code: 396)
smoke: all checks passed
```

There are 111 `PASS` lines. Some checks wait for the next metrics scrape,
container health, alert evaluation or a resolution window, so the test takes a
few minutes. Any `FAIL` line names the check and what it got.

The test sends one span, logs (one an event), a gauge and a histogram over OTLP
HTTPS, then reads them through an authenticated OIDC session. It verifies
managed account creation, rotation and revocation; RBAC and team scopes;
read-only/writer database identities; redaction and self-metrics. Alert checks
cover percentage and histogram math, per-series state, silence, resolution,
webhook delivery, blocked metadata addresses and a failed notification remaining
in Postgres after an alert-engine restart.

## 4. Send your own telemetry

Use the [Node.js or Python SDK](../instrumentation/sdks.md), or point any
OpenTelemetry SDK at the TLS edge. Select a named token and trust the local
CA:

```bash
export TRACEMELT_INGEST_TOKEN="$(scripts/service-token.sh storefront)"
export OTEL_EXPORTER_OTLP_ENDPOINT=https://127.0.0.1:4318
export OTEL_EXPORTER_OTLP_HEADERS="Authorization=Bearer $TRACEMELT_INGEST_TOKEN"
export NODE_EXTRA_CA_CERTS="$PWD/.secrets/tls/ca.crt"  # Node.js
export REQUESTS_CA_BUNDLE="$PWD/.secrets/tls/ca.crt"   # Python
```

## 5. Look at it

Trust `.secrets/tls/ca.crt` in your browser or operating system, then open
`https://127.0.0.1:8000/`. Sign in with `TRACEMELT_DEX_USER_EMAIL` and
`TRACEMELT_DEX_USER_PASSWORD` from `.env` and approve the login. With the demo
workload running, **Overview** lists `storefront`, `inventory` and `payments`.
See [Use the web UI](../using-tracemelt/ui.md) and
[OIDC](../operations/oidc.md).

The same data is available from the query API after an OIDC login:

```bash
export TRACEMELT_OIDC_BASE_URL=https://127.0.0.1:8000
JAR=$(mktemp)
python3 scripts/oidc-login.py "$JAR"
curl --cacert .secrets/tls/ca.crt -b "$JAR" \
  "$TRACEMELT_OIDC_BASE_URL/api/services"
rm -f "$JAR"
```

Expected output, with your own service names:

```text
OIDC login succeeded
[{"service":"smoke-1795785046-21234","spans":1,"error_spans":0}]
```

## 6. See an alert

The demo payments service fails for 3 minutes out of every 12. When it does,
the shipped rules fire and the receiver prints what it was sent:

```bash
docker compose logs webhook-sink
```

Expected output within 12 minutes of starting the demo:

```text
webhook-sink-1  | alert 1: payments-failed-spans: failed spans for payments is 40, which is > 5 over 60s
```

The same firings are listed under **Alerts** in the UI. See
[Alert rules and limitations](../alerting/rules.md) to write your own.

## If something fails

| Symptom | Cause and fix |
|---|---|
| `required variable ... is missing a value: run scripts/init-env.sh` | No `.env`. Run step 1. |
| `port is already allocated` | Another process holds an OTLP port. Change the `TRACEMELT_*_PORT` values in `.env`. |
| `alerts` keeps restarting | The rules file is invalid. `docker compose logs alerts` names the rule and the reason. |
| `health-monitor` stays unhealthy | The monitor loop is not updating its state. Check `docker compose logs health-monitor`; this does not by itself mean ClickHouse is down. |
| Smoke test fails at `collector health` | The collector is still starting or is restarting. Check `docker compose logs collector`. |
| `schema-init` exits with an error | ClickHouse was not reachable when the tables were being created. Check `docker compose logs schema-init clickhouse`, then run `docker compose up -d` again. |
| OIDC login fails or loops | Check `docker compose logs dex oauth2-proxy edge`. Confirm the issuer, redirect URL and local CA, and use the generated `TRACEMELT_DEX_*` credentials. |

## Stop and clean up

```bash
docker compose down        # keeps data
docker compose down -v     # deletes telemetry, queues, monitor state and local Dex state
```

## Related

- [Ingest TLS, credentials and rate limits](../operations/ingest-security.md)
- [OIDC for the UI and API](../operations/oidc.md)
- [Node.js and Python SDKs](../instrumentation/sdks.md)
- [Use the web UI](../using-tracemelt/ui.md)
- [Alert rules and limitations](../alerting/rules.md)
- [Query API reference](../api/query-api.md): endpoints and guardrails.
- [Configuration reference](../reference/configuration.md): ports, environment variables, limits.
- [Roadmap](../project/roadmap.md)
