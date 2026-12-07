# ADR 0004: TLS and named ingest credentials at the edge

!!! warning "Status: prototype"
    Accepted on 2026-12-07 for the single-node stack. Applies to: `dev`.

## Context

The collector's bearer-token extension accepts one shared token and provides
neither TLS termination nor request-rate limiting. Publishing its OTLP ports
directly would leave every sender with the same credential and no protection
against a broken or abusive client exhausting the stack.

## Decision

- A pinned NGINX container is the only published OTLP entry point. It terminates
  TLS on ports 4317 and 4318 and forwards to the collector on the private
  Compose network. Upstream names are resolved through Docker at request time
  so a collector restart does not leave a cached container address.
- Named credentials are supplied through `TRACEMELT_INGEST_SERVICE_TOKENS`.
  A small stateless verifier checks them with constant-time token comparison.
  NGINX replaces an accepted credential with the collector's internal shared
  token, which is not accepted at the external edge.
- NGINX applies a per-credential request-rate limit and returns HTTP 429 when
  the allowance is exhausted. Clients are expected to retry with backoff.
- `scripts/init-edge.sh` generates a local development CA, a server certificate
  and random named credentials. Production deployments replace the development
  certificate with one trusted by their senders.

## Consequences

- OTLP HTTP and gRPC both require TLS and a named token. Missing, invalid and
  internal shared tokens are rejected before reaching the collector.
- Credentials can be revoked independently by removing an entry and restarting
  `ingest-auth`. The verifier needs no database and can be replicated.
- The credential name is an audit label, not proof that the telemetry's
  `service.name` resource attribute matches. Resource-level authorization and
  centrally managed service accounts remain Phase 2 work.
- Limits are per credential, not a global capacity guarantee. TLS does not
  protect a deployment whose proxy or credential environment is compromised.
- The local CA is for development only. There is no certificate rotation,
  automated issuance or mutual TLS support yet.

## Alternatives rejected

- **Publish the collector directly.** Leaves shared credentials, plaintext
  transport and no edge rate limit in place.
- **Implement a custom Go proxy.** Duplicates mature TLS, gRPC proxying and
  rate-limiting behavior for no measured benefit.
- **Add a database for static credentials now.** Postgres-backed service
  accounts are the Phase 2 design; a database is unnecessary for the
  single-node environment-file prototype.
