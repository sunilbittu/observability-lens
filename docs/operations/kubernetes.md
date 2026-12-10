# Kubernetes with Helm

!!! warning "Status: prototype"
    Standard and HA charts are rendered and linted in CI. Built-in Postgres is
    still a single instance; HA ClickHouse is optional.

The chart in `deploy/helm/tracemelt` deploys the complete Phase 3 stack. It uses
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
- `collector.replicas` and `tailSampling.replicas` scale per-pod queues and trace
  routing. Keep Postgres and health-monitor at one replica.
- `highAvailability.enabled=true` creates three ClickHouse replicas, three
  Keeper nodes and Replicated tables. `storage.coldStorage` adds each replica's
  cold PVC. See [Scaling and retention](scaling.md).

## High availability

`highAvailability.enabled=true` replicates ClickHouse and Keeper only. Also set
`replicaCount` to 2 or more, otherwise losing one node can stop ingest. Postgres
remains a single instance, so losing its node is still an outage. Replicas are
spread across nodes by preference; setting `affinity` replaces that default.

### Rebuild a ClickHouse replica that lost its disk

A replica that restarts with an empty volume reports Ready but has no `otel`
database, so queries routed to it fail. Keeper still holds its old
registration, and `helm upgrade` fails until you remove it. For a lost
`clickhouse-2`:

```bash
ch() { kubectl -n tracemelt exec -i "$1" -c clickhouse -- \
  sh -c 'clickhouse-client --user tracemelt --password "$CLICKHOUSE_PASSWORD"'; }

echo "SYSTEM DROP DATABASE REPLICA 'clickhouse-2' FROM SHARD '01' FROM ZKPATH '/clickhouse/databases/otel'" | ch clickhouse-0
echo "CREATE DATABASE otel ENGINE = Replicated('/clickhouse/databases/otel', '{shard}', '{replica}')" | ch clickhouse-2
echo "SYSTEM DROP REPLICA 'clickhouse-2' FROM DATABASE otel" | ch clickhouse-0
```

Tables and rows then copy back from the healthy replicas.

## Upgrade

See [Upgrades](upgrades.md). Always back up both databases before `helm upgrade`.
