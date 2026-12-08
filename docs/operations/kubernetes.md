# Kubernetes with Helm

!!! warning "Status: prototype"
    The chart is rendered and linted in CI. It is not a highly available deployment:
    Postgres, ClickHouse and the collector queue each use one persistent volume.

The chart in `deploy/helm/tracemelt` deploys the complete Phase 2 stack. It uses
an external OIDC provider; use Docker Compose for the local Dex development flow.

## Prerequisites

- Kubernetes 1.30 or newer and Helm 3.
- Persistent volume provisioner.
- A DNS name and TLS certificate for the UI/API. OTLP gRPC and HTTP also need
  TLS entries or a load balancer for the edge service.
- An OIDC client registered with the redirect URL
  `https://tracemelt.example.com/oauth2/callback`.

## Secrets

Create the application secret with strong, independent values:

```bash
kubectl create namespace tracemelt
kubectl -n tracemelt create secret generic tracemelt-secrets \
  --from-literal=clickhouse-admin-password="$CH_ADMIN" \
  --from-literal=clickhouse-reader-password="$CH_READER" \
  --from-literal=clickhouse-alert-password="$CH_ALERT" \
  --from-literal=clickhouse-writer-password="$CH_WRITER" \
  --from-literal=postgres-password="$POSTGRES" \
  --from-literal=ingest-token="$INGEST_INTERNAL" \
  --from-literal=oidc-client-secret="$OIDC_CLIENT" \
  --from-literal=oidc-cookie-secret="$(openssl rand -hex 16)" \
  --from-literal=oidc-proxy-secret="$(openssl rand -hex 32)" \
  --from-literal=ingest-service-tokens="storefront:$STOREFRONT,payments:$PAYMENTS"
```

`ingest-service-tokens` is optional and imports missing account names at
migration time without overwriting existing credentials. Manage accounts later
in **Settings**. Tokens
are stored as SHA-256 hashes; creation and rotation return the plaintext once.

Create a standard TLS secret:

```bash
kubectl -n tracemelt create secret tls tracemelt-tls --cert=tls.crt --key=tls.key
```

The chart never generates or commits these secrets.

## Install

Build and publish `tracemelt/api:dev` and `tracemelt/schema-init:0.166.0` to a
registry the cluster can pull from, and override the image names in values.

```bash
helm install tracemelt deploy/helm/tracemelt -n tracemelt \
  --set bootstrapAdminEmail=admin@example.com \
  --set oidc.issuerUrl=https://id.example.com \
  --set oidc.redirectUrl=https://tracemelt.example.com/oauth2/callback \
  --set oidc.whitelistDomains=tracemelt.example.com \
  --set oidc.emailDomains=example.com
```

The `db-init` job creates or migrates the Postgres schema and imports the initial
accounts and rules. The `schema-init` job lets the collector exporter create its
ClickHouse tables. API readiness remains false until both Postgres and
ClickHouse answer.

Expose the `edge` service ports `4317`, `4318` and `8000`. `service.type` and
`ingress` values are available; an ingress normally handles only UI/API port
`8000`, while OTLP uses a separate load balancer. Set the ingress controller's
backend-protocol annotation to HTTPS as appropriate.

## Storage and scaling

- `postgres.storage` and `clickhouse.storage` size the primary data volumes.
- `collector.queueStorage` holds telemetry during a ClickHouse outage.
- `healthMonitor.storage` holds outage notification cooldown state.
- `replicaCount` scales stateless API, OIDC, ingest-auth, alert and edge pods.
  Alert transitions use Postgres advisory locks; outbox claims use row locks.
- Keep Postgres, ClickHouse, collector and health-monitor at one replica. Their
  present storage and schema shape does not provide clustered high availability.

## Upgrade

See [Upgrades](upgrades.md). Always back up both databases before `helm upgrade`.
