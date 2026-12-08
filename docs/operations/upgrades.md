# Upgrades

!!! warning "Status: prototype"
    Forward migrations are tested by stack startup. Rollback of a new schema to
    older application code is not supported.

## Before an upgrade

1. Read the changelog for the target revision.
2. Run the smoke test and record the current schema version:

   ```bash
   scripts/smoke.sh
   docker compose exec postgres psql -U "$TRACEMELT_POSTGRES_USER" \
     -d "$TRACEMELT_POSTGRES_DB" -c 'SELECT * FROM schema_migrations ORDER BY version'
   ```

3. Back up both data stores and test the complete backup set:

   ```bash
   scripts/backup.sh
   scripts/restore-test.sh backups/tracemelt-TIMESTAMP.zip
   ```

   A Phase 2 backup has a `.zip` ClickHouse archive and a `.postgres` custom
   dump with the same timestamp. Keep both together and `.env` separately.

## Docker Compose

For an installation created before Phase 2, add the new Postgres and ClickHouse
writer credentials without replacing existing secrets:

```bash
scripts/init-edge.sh
```

Then build and start:

```bash
docker compose --profile demo up -d --build
docker compose logs db-init
scripts/smoke.sh
```

`db-init` obtains a Postgres advisory lock and applies each entry in
`app.db.MIGRATIONS` once inside a transaction. `schema_migrations` records the
result. The API, ingest authenticator and alert engine wait for this job.

Existing environment ingest tokens and the local Dex email are bootstrapped with
`ON CONFLICT DO NOTHING`; changing `.env` later does not rotate them. Use
**Settings** for managed account rotation and user roles. The initial TOML rules
are imported only if the rules table is empty. After that, the file is inert.

### Phase 1 alert history

The old ClickHouse `alert_events` table is not deleted or imported. New rule
history, state and delivery attempts are written to the Postgres table of the
same name. Consequently, old alert history is not shown in the Phase 2 UI, and
old cooldowns do not suppress the first evaluation after upgrade. Silence a
rule before upgrading if a duplicate first notification would be harmful.

## Helm

The chart's `db-init` job runs on install and upgrade. Confirm that the API image
contains the migrations expected by the target chart before changing workloads.

```bash
helm upgrade tracemelt deploy/helm/tracemelt -n tracemelt -f values.yaml
kubectl -n tracemelt logs job/tracemelt-db-init
kubectl -n tracemelt get pods
```

Migration jobs use Helm post-install/pre-upgrade hooks with
`before-hook-creation` cleanup, so each install or upgrade runs them after the
required databases exist and before upgraded workloads replace old ones. Application
schema changes remain forward-only.

## Rollback

Stop the collector, API, alert engine and ingest authenticator before a restore.
Restoring to recover from data loss is a full backup-set operation; restoring
over a live production database has not been tested. See
[Back up and restore](backup-and-restore.md).

Rolling back only the container image after a migration can fail if old code
expects older tables. Restore the matching application-state backup or remain
on the newer schema. ClickHouse exporter-owned schema upgrades must additionally
be checked against the collector release notes.

## Verification checklist

- Postgres migration versions are at the target revision.
- Authenticated OTLP arrives with a managed service-account token.
- A viewer cannot mutate rules; an operator can.
- A grouped rule fires independently for two series and resolves.
- A failed webhook remains pending and retries after an alert-engine restart.
- Histogram average and percentile queries return data.
- Backup and scratch restore include both databases.
