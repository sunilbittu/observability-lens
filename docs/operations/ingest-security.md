# Ingest TLS, service accounts and rate limits

!!! warning "Status: prototype"
    Managed credentials are stored as hashes in Postgres. Team ownership is an
    administrative scope; it does not rewrite or validate OTLP resource labels.

Only the `edge` service publishes OTLP ports. NGINX terminates TLS, validates a
bearer token through `ingest-auth`, rate-limits the request and forwards it with
the collector's internal credential over the private network. The collector's
OTLP ports and ClickHouse are not published.

## Local development certificate

`scripts/init-env.sh` creates a development CA, edge certificate and initial
random service credentials. The certificate covers `localhost`, `127.0.0.1` and
`edge`. Trust `.secrets/tls/ca.crt` locally. Existing installations can run
`scripts/init-edge.sh` to add missing Phase 2 secrets without replacing current
credentials.

For a real deployment, use a certificate for the public DNS name. Keep
`TRACEMELT_BIND` restricted unless the edge should be public, and never
distribute the CA private key. Automatic certificate rotation and mutual TLS
remain unimplemented.

## Managed service accounts

The initial `TRACEMELT_INGEST_SERVICE_TOKENS` entries are imported by `db-init`
when an account name does not already exist. The plaintext environment values
are not read by `ingest-auth`; only SHA-256 token hashes are stored. Existing
accounts are not overwritten when the environment changes.

Admins create, rotate and disable accounts in **Settings → Service accounts** or
through `/api/service-accounts`. Creation and rotation return the plaintext token
once. Disable takes effect on the next ingest request without a restart.
`last_used_at` helps identify stale credentials, and all mutations are audited.

An account may belong to a team and its tenant. The collector replaces
`service.name` with the managed account name and stamps the authenticated tenant
on every resource. Client-supplied service or tenant attributes are not trusted.
See [Multi-tenancy and quotas](multi-tenancy.md).

Use a different account for every sender. The old `TRACEMELT_INGEST_TOKEN` is
only the internal collector credential and is rejected at the external edge.

### Client configuration

For a bootstrapped local account:

```bash
export OTEL_EXPORTER_OTLP_ENDPOINT=https://127.0.0.1:4318
export OTEL_EXPORTER_OTLP_HEADERS="Authorization=Bearer $(scripts/service-token.sh storefront)"
export NODE_EXTRA_CA_CERTS="$PWD/.secrets/tls/ca.crt"
export REQUESTS_CA_BUNDLE="$PWD/.secrets/tls/ca.crt"
```

`scripts/service-token.sh` reads only the initial local environment. For an
account created or rotated in Settings, copy the one-time token into your secret
manager and configure that value instead. gRPC clients use the same CA and bearer
token on port `4317`.

## Rate limits

| Variable | Default | Meaning |
|---|---|---|
| `TRACEMELT_INGEST_RATE_PER_MINUTE` | `300` | Sustained requests per minute for each token. |
| `TRACEMELT_INGEST_RATE_BURST` | `50` | Extra requests above the sustained rate. |

Excess requests receive HTTP 429. Configure the OpenTelemetry SDK's retry and
batch settings and back off when this happens. The allowance applies to the
presented token; rotation does not create a separate long-term capacity budget.

Limits are per token, not a global capacity plan. Set them from measured
collector and ClickHouse capacity. Per-IP and per-team quotas are not yet
implemented.
