# Send telemetry from your app

!!! warning "Status: prototype"
    Verified on 2026-12-09 with `tracemelt` 0.1.0 from npm (Node.js 24.16, an
    Express app) and from PyPI (Python 3.12, import and command check only).
    Applies to: `dev` (no server release exists).

This tutorial connects an application you already have to a running tracemelt
server using the published SDK. It takes about ten minutes. The SDK is a client:
it needs a tracemelt server to send to, so the first section shows how to run
one.

## Run the server first

Skip this section if you already have a tracemelt server and its details. To run
one on your own machine, you need Docker with Compose v2, `curl`, `openssl` and
`python3`. Clone the repository, then:

```bash
scripts/init-env.sh
docker compose up -d --build
```

Expected output of the first command:

```text
wrote .env
wrote TLS certificates, per-service ingest credentials and OIDC secrets
```

The [quickstart](quickstart.md) lists the services that should be running and a
smoke test that checks them. Once the stack is up:

1. Trust `.secrets/tls/ca.crt` in your browser or operating system. The stack
   generates its own certificate authority.
2. Open `https://127.0.0.1:8000/` and sign in with `TRACEMELT_DEX_USER_EMAIL`
   and `TRACEMELT_DEX_USER_PASSWORD` from `.env`. This local user is an admin.
3. Go to **Settings → Service accounts** and create an account named after your
   app, for example `my-app`. Use lowercase letters, digits, `.`, `_` or `-`.
   Copy the token when it is shown. It is not shown again.

To try the SDK before creating an account, `scripts/service-token.sh storefront`
prints one of the starter tokens made by `init-env.sh`. The server then records
your data under the name `storefront`, so create your own account for real use.

On your own machine the values for the next steps are:

| Item | Value |
|---|---|
| Endpoint | `https://127.0.0.1:4318` |
| Ingest token | The token you copied |
| CA certificate | `.secrets/tls/ca.crt` in the repository |

The stack listens on loopback only by default (`TRACEMELT_BIND`), so only apps
on the same machine can send to it. To receive data from other machines, set
`TRACEMELT_BIND` and see the
[configuration reference](../reference/configuration.md).

## Before you start

You need three things from whoever runs the tracemelt server:

| Item | Example | Where it comes from |
|---|---|---|
| Endpoint | `https://tracemelt.example.com:4318` | The server's OTLP HTTP address (port `4318` by default). |
| Ingest token | `4f9c...` | An admin creates a service account in **Settings → Service accounts**. The token is shown once. |
| CA certificate | `ca.crt` | Only if the server uses a private certificate. A publicly trusted certificate needs none. |

If you run the server, create the account first. See
[ingest security](../operations/ingest-security.md). Use one account per
application: the server records the account name as the service name and the
account's team as the tenant.

Use Node.js 22.15 or newer, or Python 3.10 or newer.

## 1. Install the SDK

=== "Node.js"

    ```bash
    npm install tracemelt
    ```

=== "Python"

    ```bash
    pip install tracemelt
    ```

## 2. Set the connection

```bash
export TRACEMELT_SERVICE_NAME=my-app
export TRACEMELT_ENDPOINT=https://tracemelt.example.com:4318
export TRACEMELT_INGEST_TOKEN=<your-token>
```

`TRACEMELT_ENDPOINT` is the base URL. Do not add `/v1/traces`.

If the server uses a private certificate, trust its CA:

=== "Node.js"

    ```bash
    export NODE_EXTRA_CA_CERTS=/path/to/ca.crt
    ```

=== "Python"

    ```bash
    export REQUESTS_CA_BUNDLE=/path/to/ca.crt
    ```

!!! note
    Set `NODE_EXTRA_CA_CERTS` in the shell before the process starts. Node.js
    reads it at startup, so putting it in a `.env` file loaded by your app has
    no effect.

## 3. Start your app through the SDK

=== "Node.js"

    ```bash
    node -r tracemelt/register app.js
    ```

=== "Python"

    ```bash
    tracemelt app.py
    ```

    Use `tracemelt -m package.module` to run a module.

For a Next.js app, create `instrumentation.js` in the project root and call
`init()` from `register()` when `process.env.NEXT_RUNTIME` is `'nodejs'`.

The SDK instruments common libraries automatically (HTTP servers, Express,
database clients) and sends traces and metrics. It never stops your app: if
the server is unreachable or the token is wrong, the app keeps running and
telemetry is dropped.

## 4. Check that it arrived

Send a few requests to your app, then open the tracemelt web UI and select
**Overview**. Your service name appears after its first request, normally
within 10 seconds. Select **Traces** to see requests as span waterfalls.

Trace data waits for the server's tail-sampling decision, so a trace can take
about 10 seconds longer than metrics to appear.

## 5. Add your own measurements

The helpers record business numbers without any setup:

=== "Node.js"

    ```js
    const tracemelt = require('tracemelt');

    tracemelt.count('orders');
    tracemelt.gauge('queue.depth', 7);
    tracemelt.timing('checkout.latency', 12.5);
    tracemelt.event('order.placed', { product: 'kettle', quantity: 2 });
    ```

=== "Python"

    ```python
    import tracemelt

    tracemelt.count("orders")
    tracemelt.gauge("queue.depth", 7)
    tracemelt.timing("checkout.latency", 12.5)
    tracemelt.event("order.placed", {"product": "kettle", "quantity": 2})
    ```

Gauges and timings are charted under **Metrics**. Events appear under
**Events**. The [SDK reference](../instrumentation/sdks.md) lists every setting
and helper.

## If nothing appears

Turn on the SDK's own messages and restart:

```bash
export TRACEMELT_DEBUG=true
```

| Symptom | Cause |
|---|---|
| `unable to verify the first certificate` | The CA is not trusted. Set `NODE_EXTRA_CA_CERTS` or `REQUESTS_CA_BUNDLE` in the shell before starting. |
| `401` from the server | The token is wrong or the account is disabled. Ask an admin to rotate it. |
| `429` from the server | The account or its tenant is over its rate or volume quota. See [multi-tenancy and quotas](../operations/multi-tenancy.md). |
| No messages and no data | `TRACEMELT_ENDPOINT` is unset, so telemetry stays off. The debug output says so. |
| Failed requests do not show as errors | A 4xx response is recorded with an unset status. Only 5xx responses and thrown errors mark a span as an error. |

## Related

- [SDK reference](../instrumentation/sdks.md)
- [Quickstart](quickstart.md)
- [Ingest security](../operations/ingest-security.md)
