# Ingest TLS, credentials and rate limits

!!! warning "Status: prototype"
    Verified on 2026-12-07 with authenticated OTLP HTTP and gRPC requests,
    invalid-credential rejection and a real HTTP 429 response. Applies to: `dev`.

Only the `edge` service publishes OTLP ports. NGINX terminates TLS, validates a
named token through `ingest-auth`, rate-limits the request and forwards it to
the collector over the private Compose network. The collector's own ports are
not published to the host.

## Local development certificate

`scripts/init-env.sh` calls `scripts/init-edge.sh`, which creates:

- `.secrets/tls/ca.crt`: the local CA to give to OTLP clients.
- `.secrets/tls/server.crt` and `server.key`: the edge server certificate.
- Named random tokens in `TRACEMELT_INGEST_SERVICE_TOKENS` in `.env`.

The development certificate covers `localhost`, `127.0.0.1` and the Compose
host name `edge`. Everything under `.secrets/` is ignored by git. Run
`scripts/init-edge.sh` on an existing installation; it preserves existing
certificates and credentials and adds any missing test credential.

For a real deployment, replace the server certificate and key with a pair for
the public DNS name, keep `TRACEMELT_BIND` restricted unless the edge should be
public, and restart `edge`. Do not distribute the CA private key.

## Named credentials

The environment variable is a comma-separated list of `service:token` entries.
Tokens must be 32 to 256 characters; service names use lowercase letters,
digits, dot, dash and underscore. Generate a token with:

```bash
openssl rand -hex 32
```

Expected output: 64 hexadecimal characters. Add `api:<token>` to the list and
restart the verifier:

```bash
docker compose up -d ingest-auth
```

Use a different token for every sender. Remove its entry and restart
`ingest-auth` to revoke it. The older `TRACEMELT_INGEST_TOKEN` is now only the
collector's internal credential and is rejected at the external edge.

### Client configuration

Use the HTTPS endpoint and the CA. For example, for the `storefront` token:

```bash
export OTEL_EXPORTER_OTLP_ENDPOINT=https://127.0.0.1:4318
export OTEL_EXPORTER_OTLP_HEADERS="Authorization=Bearer $(scripts/service-token.sh storefront)"
export NODE_EXTRA_CA_CERTS="$PWD/.secrets/tls/ca.crt"  # Node.js
export REQUESTS_CA_BUNDLE="$PWD/.secrets/tls/ca.crt"   # Python
```

Use your SDK's CA setting for other languages. gRPC clients use the same CA and
bearer token with port `4317`.

## Rate limits

| Variable | Default | Meaning |
|---|---|---|
| `TRACEMELT_INGEST_RATE_PER_MINUTE` | `300` | Sustained requests per minute for each token. |
| `TRACEMELT_INGEST_RATE_BURST` | `50` | Extra requests allowed above the sustained rate. |

Excess requests receive HTTP 429. Configure the OpenTelemetry SDK's retry and
batch settings and back off when this happens. The limit applies independently
to OTLP HTTP and gRPC requests using the same credential.

## Limitations

- A credential's name does not constrain the `service.name` in the telemetry.
  It is not resource-level authorization; Phase 2 service accounts will provide
  centrally managed identity and policy.
- Limits are per token, not a global capacity plan. Set them from measured
  collector and ClickHouse capacity.
- The development CA is not a public trust solution. Automatic certificate
  rotation, mutual TLS and per-IP limits are not implemented.
- `ingest-auth` reloads the static token list only when restarted.

## Related

- [ADR 0004: ingest edge](../project/adr/0004-ingest-edge.md)
- [Configuration reference](../reference/configuration.md)
- [Quickstart](../getting-started/quickstart.md)
- [Node.js and Python SDKs](../instrumentation/sdks.md)
