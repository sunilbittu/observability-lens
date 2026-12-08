# Back up and restore

!!! warning "Status: prototype"
    Scratch-database restores are supported by `scripts/restore-test.sh`.
    Restoring over a live production database has not been tested.

Phase 2 needs a **matched backup set**: ClickHouse contains telemetry and
Postgres contains users, teams, service accounts, rules, alert state, silences,
outbox notifications and audit history. Backing up only ClickHouse is no longer
a complete application backup.

## Take a backup

```bash
scripts/backup.sh
```

Expected output:

```text
wrote backups/tracemelt-20261208T091500Z.zip (2.0M)
wrote backups/tracemelt-20261208T091500Z.postgres (80K)
```

- The `.zip` is a password-protected ClickHouse backup. Its password is
  `TRACEMELT_BACKUP_PASSWORD` in `.env`.
- The `.postgres` is a custom-format `pg_dump`. Store it with the same care as
  the database: it contains configuration, identities and token hashes.
- Both files are written with mode `0600` in the git-ignored `backups/` folder.

The zip password is a deterrent, not strong encryption. Encrypt the complete
backup set again before sending it to storage you do not control. Store `.env`
separately from the archives.

## Test the backup set

```bash
scripts/restore-test.sh backups/tracemelt-20261208T091500Z.zip
```

The script derives the Postgres filename by replacing `.zip` with `.postgres`.
It restores ClickHouse as `tracemelt_restore_check`, restores Postgres into a
scratch database of the same name, reads telemetry and application tables, and
then drops both scratch databases. Live data is not modified. A wrong ClickHouse
password must be refused. Old backups without `.postgres` produce an explicit
SKIP and do not prove that application state is recoverable.

Run this after every backup you intend to rely on.

## Restore after data loss

The following is the tested restore primitive, not a verified production
cutover. Stop writers first:

```bash
docker compose stop collector alerts ingest-auth api
```

Copy the ClickHouse archive into the container and restore it as `otel`:

```bash
docker compose cp backups/tracemelt-TIMESTAMP.zip \
  clickhouse:/var/lib/clickhouse/backups/restore.zip
docker compose exec clickhouse clickhouse-client \
  --user "$TRACEMELT_CLICKHOUSE_USER" --password "$TRACEMELT_CLICKHOUSE_PASSWORD" \
  --query "RESTORE DATABASE otel FROM File('/var/lib/clickhouse/backups/restore.zip') SETTINGS password = '$TRACEMELT_BACKUP_PASSWORD'"
```

Recreate the application database, then restore its matching dump:

```bash
docker compose exec postgres dropdb -U "$TRACEMELT_POSTGRES_USER" --if-exists "$TRACEMELT_POSTGRES_DB"
docker compose exec postgres createdb -U "$TRACEMELT_POSTGRES_USER" "$TRACEMELT_POSTGRES_DB"
docker compose cp backups/tracemelt-TIMESTAMP.postgres postgres:/tmp/restore.postgres
docker compose exec postgres pg_restore --no-owner -U "$TRACEMELT_POSTGRES_USER" \
  -d "$TRACEMELT_POSTGRES_DB" /tmp/restore.postgres
```

Run `docker compose up -d --build`, check `db-init`, and run
`scripts/smoke.sh`. Do not restore only one side of the set unless you
intentionally accept the resulting identity, state and telemetry mismatch.

## Limitations

- No scheduler, backup retention policy, incremental backups or automatic remote
  shipping are provided.
- Full ClickHouse backups need free space on the data volume while the archive
  is copied out.
- The collector queue is not backed up. Data waiting there may arrive after a
  restore or be lost if its volume is lost.
- Health-monitor SQLite state and local Dex state are not included.
- Data newer than the backup is lost on restore, and restored telemetry remains
  subject to the ClickHouse TTL.
- Highly available or point-in-time recovery belongs to later phases.

See [Upgrades](upgrades.md) for the pre-upgrade procedure.
