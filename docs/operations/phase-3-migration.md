# Phase 2 to Phase 3 migration

!!! warning "Status: prototype"
    Forward migrations are supported. Test the backup set and each data path in
    a scratch environment before an HA cutover.

## Before changing anything

1. Deploy and verify the Phase 2 target revision.
2. Back up ClickHouse and Postgres together and test both scratch restores:

   ```bash
   scripts/backup.sh
   scripts/restore-test.sh backups/tracemelt-TIMESTAMP.zip
   ```

3. Record current tenants, service accounts, rule names and retention settings.
4. Plan the first tenant ID for each team. Existing accounts and telemetry belong
   to `default` until reassigned.

## Apply application changes

For Compose:

```bash
scripts/init-edge.sh
docker compose --profile demo up -d --build
docker compose logs db-init storage-init
```

`db-init` applies migration 3, adding tenant IDs, quota state and silence scope.
Existing rules gain `tenant: default`; existing teams receive generated tenant
IDs. Existing telemetry without `tracemelt.tenant.id` is treated as `default`.
Users and accounts without a team remain in `default`, so upgrade does not lock
out current users.

`storage-init` creates hourly rollups, performs a one-time historical backfill,
and applies tiered TTL policies. Existing retention changes to 90 days by
default, with rows moving to cold storage after 24 hours. Set different values
before running the job if that is not intended.

The first startup also adds the quota gateway, tail sampler and cold volume.
Baseline tail sampling remains 100%.

## Reassign tenants

1. Give each existing team a unique meaningful `tenant_id` in Settings.
2. Assign each service account to the correct team before using it as a tenant
   boundary. Account names now override `service.name` at ingest.
3. Verify every expected service appears only under its assigned tenant.
4. Update rules with the intended `tenant`. Non-admin operators can only change
   rules in their own tenants.
5. Set quotas and metric-series caps before exposing the gateway externally.

Do not remove `default` until you have accounted for legacy rows, self-metrics,
unassigned accounts and unassigned users.

## HA ClickHouse cutover

A single-node backup is not a live replicated-cluster migration. Use a new HA
cluster and restore a tested backup set, or take a maintenance window and build
replication explicitly. Do not convert existing tables to `ReplicatedMergeTree`
while writers are active.

1. Deploy the chart with `highAvailability.enabled=true` and three replicas.
2. Wait for Keeper, schema-init and storage-init to complete.
3. Restore telemetry into the replicated database and application state into
   Postgres. Match backup sets by timestamp.
4. Start the gateway, sampler, alerts and API.
5. Run smoke and replication tests, then rehearse stopping one ClickHouse pod.
6. Only then switch the external endpoint and resume normal ingest.

For custom clusters, preserve database/table engine settings and the cluster's
macro/service definitions. A different replica count requires changing those
definitions, not just the StatefulSet count.

## Rollout order for other changes

- Deploy the gateway and collectors before lowering baseline tail sampling.
- Keep raw retention until hourly backfill and queries are verified.
- Enable cold volumes before applying TTL moves; missing cold paths fail the
  storage job instead of silently dropping the policy.
- Increase replica counts after each pod has its own queue PVC.
- Keep 100% tail sampling until error, latency and loss measurements are known.

## Rollback

Do not run Phase 2 binaries against migrated Postgres or ClickHouse schemas.
Restore the matching backup set if a rollback is required. Phase 2 cannot read
tenant quotas, and its tenant-unaware gateway must not be exposed after tenant
enforcement has started.

See [Upgrades](upgrades.md), [Scaling](scaling.md) and
[Multi-tenancy](multi-tenancy.md).
