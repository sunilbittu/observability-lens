# Audit controls and fleet inventory

!!! warning "Status: prototype"
    Small first versions. The audit chain is tamper evidence, not tamper proof,
    and the fleet view is read-only inventory. Applies to: `dev`.

## Audit log tamper evidence

Every row in `audit_log` stores `prev_hash` and `row_hash`. `row_hash` is the
SHA-256 of the previous row's hash plus the row's id, actor, action, resource,
detail and UTC timestamp (each field length-prefixed). A Postgres trigger fills
these in on insert and takes an advisory lock so concurrent writers form one
chain in id order. Migrations 5 and 6 add this.

Existing rows were chained in id order when migration 5 ran. That only protects
them from that moment: an edit made before the migration cannot be detected. The
single row in `audit_chain_start` records when the chain began and the last
backfilled id, and `GET /api/audit/verify` returns both.

### Verify

```bash
curl -s --cookie "$JAR" "$TRACEMELT_OIDC_BASE_URL/api/audit/verify"
```

Admin only. The API walks the whole chain, recomputes every hash in Python and
returns `ok`, `rows_checked`, and on failure `first_broken_id` and `reason`. A
modified row and a removed middle row are both detected.

### Export

```bash
curl -s --cookie "$JAR" \
  "$TRACEMELT_OIDC_BASE_URL/api/audit/export?format=csv&since=2026-01-01T00:00:00Z&action=set_role"
```

Admin only. Filters: `since` (inclusive), `until` (exclusive), `actor`,
`action` (exact match), `format` (`json` or `csv`) and `limit` (default 10000,
max 100000). Rows come oldest first and include `prev_hash` and `row_hash`, so
a filtered export can be checked against the chain. The CSV prefixes cells that
start with `=`, `+`, `-` or `@` with an apostrophe so spreadsheets do not run
them as formulas; JSON is exact. Each export is itself audited as `export`.

### Append-only enforcement

Postgres triggers reject `UPDATE`, `DELETE` and `TRUNCATE` on `audit_log` with
`audit_log is append-only`. The application has no code path that changes or
deletes audit rows, and nothing legitimate does: there is no audit retention.
Rows are never pruned, so the table grows without bound. If you add retention
later it must drop the triggers deliberately, and the chain will need a new
start point.

Restores replay rows through `COPY`. Rows that arrive with their own
`row_hash` keep their id, timestamp and hashes, so a restored chain still
verifies.

### Limits

- A database superuser or table owner can disable the triggers, edit rows and
  recompute every hash. The chain detects edits by someone who cannot also
  rewrite the whole chain; it does not stop a privileged insider.
- Deleting the newest rows leaves a valid shorter chain. There is no external
  anchor (no periodic head hash published elsewhere), so tail truncation is not
  detected. Store the `head_hash` from `/audit/verify` somewhere separate if you
  need that.
- Verification reads the whole table; it is not incremental.
- The audit log is global. It has no tenant column and only admins, who are
  global operators, can read or export it. Per-tenant audit views do not exist.
- Only mutations made through the API are audited. Reads are not, apart from
  exports.

## Fleet inventory

```bash
curl -s --cookie "$JAR" "$TRACEMELT_OIDC_BASE_URL/api/fleet"
```

Operator or admin. The API probes the ingest tiers in parallel with a 2 second
timeout each and returns, per component, `status` (`healthy`, `unhealthy` or
`unreachable`), `version`, `up_since`, `latency_ms`, `detail` and `last_seen`.
A failed probe is reported, never raised.

| Component | Default target | Helm Service of that name |
|---|---|---|
| `collector` (gateway) | `http://collector:13133/` | Exists, but does not declare port 13133 |
| `tail-sampler` | `http://tail-sampler:13133/` | Headless, so pod port 13133 resolves directly |
| `ingest-auth` | `http://ingest-auth:8001/health` | Exists, declares 8001 |

Override with `TRACEMELT_FLEET_TARGETS=name=role=url,name=role=url`. Targets
come only from this variable, never from a request.

### Limits

- Read only. There is no configuration push, restart or scaling.
- `version` is `null` for all three tiers today: the collector `health_check`
  extension and `ingest-auth` do not report one. The field is filled only if a
  target returns a `version` key.
- `up_since` comes from the collector health response; `ingest-auth` has none.
- `last_seen` is the last successful probe seen by that API process, held in
  memory. It resets when the API restarts, and with several API replicas each
  keeps its own.
- One probe per Service name. In Kubernetes the StatefulSet pods behind the
  Service are not listed individually, so a single unhealthy replica can hide
  behind a healthy one.
- Verified only against Docker Compose. In Helm, the `collector` Service does not
  expose port 13133, so that component will report `unreachable` until the port is
  added to the Service (or `TRACEMELT_FLEET_TARGETS` points at pod addresses). The
  chart was deliberately not changed.
- It shows shared infrastructure to every operator, including operators scoped
  to a tenant. No tenant data is returned.
- Not probed: ClickHouse, Keeper, Postgres, the edge and the alert engine.
