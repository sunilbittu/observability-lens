"""Postgres persistence for tracemelt application state."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
from contextlib import contextmanager
from typing import Any

import psycopg
from psycopg.rows import dict_row

log = logging.getLogger("tracemelt.db")

MIGRATIONS = [
    (1, """
        CREATE TABLE users (
            email TEXT PRIMARY KEY,
            role TEXT NOT NULL DEFAULT 'viewer' CHECK (role IN ('viewer', 'operator', 'admin')),
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );

        CREATE TABLE teams (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL UNIQUE,
            description TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );

        CREATE TABLE team_members (
            team_id TEXT NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
            email TEXT NOT NULL REFERENCES users(email) ON DELETE CASCADE,
            role TEXT NOT NULL CHECK (role IN ('viewer', 'operator')),
            PRIMARY KEY (team_id, email)
        );

        CREATE TABLE team_services (
            team_id TEXT NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
            service TEXT NOT NULL,
            PRIMARY KEY (team_id, service)
        );

        CREATE TABLE service_accounts (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL UNIQUE,
            team_id TEXT REFERENCES teams(id) ON DELETE SET NULL,
            token_hash TEXT NOT NULL UNIQUE,
            enabled BOOLEAN NOT NULL DEFAULT true,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            last_used_at TIMESTAMPTZ
        );

        CREATE TABLE rules (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL UNIQUE,
            enabled BOOLEAN NOT NULL DEFAULT true,
            config JSONB NOT NULL,
            version INTEGER NOT NULL DEFAULT 1,
            created_by TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );

        CREATE TABLE alert_states (
            rule_id TEXT NOT NULL REFERENCES rules(id) ON DELETE CASCADE,
            series_key TEXT NOT NULL,
            labels JSONB NOT NULL DEFAULT '{}',
            status TEXT NOT NULL CHECK (status IN ('pending', 'firing', 'ok')),
            value DOUBLE PRECISION NOT NULL DEFAULT 0,
            pending_since TIMESTAMPTZ,
            first_fired_at TIMESTAMPTZ,
            last_fired_at TIMESTAMPTZ,
            last_evaluated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            detail TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (rule_id, series_key)
        );

        CREATE TABLE alert_events (
            id BIGSERIAL PRIMARY KEY,
            rule_id TEXT REFERENCES rules(id) ON DELETE SET NULL,
            rule_name TEXT NOT NULL,
            series_key TEXT NOT NULL,
            labels JSONB NOT NULL DEFAULT '{}',
            kind TEXT NOT NULL CHECK (kind IN ('fired', 'resolved', 'delivery')),
            value DOUBLE PRECISION,
            outcome TEXT NOT NULL DEFAULT '',
            detail TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE INDEX alert_events_created ON alert_events(created_at DESC);
        CREATE INDEX alert_events_rule ON alert_events(rule_name, created_at DESC);

        CREATE TABLE silences (
            id TEXT PRIMARY KEY,
            rule_id TEXT REFERENCES rules(id) ON DELETE CASCADE,
            series_key TEXT,
            service TEXT,
            starts_at TIMESTAMPTZ NOT NULL,
            ends_at TIMESTAMPTZ NOT NULL,
            comment TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CHECK (ends_at > starts_at)
        );
        CREATE INDEX silences_active ON silences(starts_at, ends_at);

        CREATE TABLE outbox (
            id TEXT PRIMARY KEY,
            event_id BIGINT NOT NULL REFERENCES alert_events(id) ON DELETE CASCADE,
            destination TEXT NOT NULL,
            payload JSONB NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'delivered', 'blocked')),
            attempts INTEGER NOT NULL DEFAULT 0,
            next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            last_error TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            delivered_at TIMESTAMPTZ
        );
        CREATE INDEX outbox_pending ON outbox(next_attempt_at) WHERE status = 'pending';

        CREATE TABLE audit_log (
            id BIGSERIAL PRIMARY KEY,
            actor TEXT NOT NULL,
            action TEXT NOT NULL,
            resource_type TEXT NOT NULL,
            resource_id TEXT NOT NULL,
            detail JSONB NOT NULL DEFAULT '{}',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE INDEX audit_log_created ON audit_log(created_at DESC);
    """),
    (2, "ALTER TABLE users ALTER COLUMN role SET DEFAULT 'viewer'"),
    (3, """
        ALTER TABLE teams ADD COLUMN tenant_id TEXT;
        UPDATE teams SET tenant_id = 'tenant_' || id WHERE tenant_id IS NULL;
        ALTER TABLE teams ALTER COLUMN tenant_id SET NOT NULL;
        ALTER TABLE teams ADD CONSTRAINT teams_tenant_id_unique UNIQUE (tenant_id);
        ALTER TABLE silences ADD COLUMN tenant_id TEXT;

        CREATE TABLE tenant_quotas (
            tenant_id TEXT PRIMARY KEY,
            requests_per_minute INTEGER NOT NULL DEFAULT 600 CHECK (requests_per_minute >= 0),
            bytes_per_day BIGINT NOT NULL DEFAULT 1073741824 CHECK (bytes_per_day >= 0),
            max_metric_series INTEGER NOT NULL DEFAULT 10000 CHECK (max_metric_series >= 0),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        INSERT INTO tenant_quotas(tenant_id) VALUES ('default');

        CREATE TABLE ingest_rate_buckets (
            tenant_id TEXT NOT NULL,
            window_start TIMESTAMPTZ NOT NULL,
            requests BIGINT NOT NULL,
            PRIMARY KEY (tenant_id, window_start)
        );

        CREATE TABLE ingest_daily_usage (
            tenant_id TEXT NOT NULL,
            day DATE NOT NULL,
            bytes BIGINT NOT NULL,
            PRIMARY KEY (tenant_id, day)
        );

        CREATE TABLE tenant_metric_series (
            tenant_id TEXT NOT NULL,
            series_hash TEXT NOT NULL,
            metric_name TEXT NOT NULL,
            first_seen TIMESTAMPTZ NOT NULL DEFAULT now(),
            last_seen TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (tenant_id, series_hash)
        );
        CREATE INDEX tenant_metric_series_active ON tenant_metric_series(tenant_id, last_seen);

        UPDATE rules SET config = jsonb_set(config, '{tenant}', '"default"', true)
        WHERE config->>'tenant' IS NULL;
    """),
    (4, "ALTER TABLE silences ADD COLUMN IF NOT EXISTS tenant_id TEXT"),
    (5, r"""
        -- Tamper-evident audit chain. Each row stores prev_hash (the previous row's
        -- row_hash, '' for the first row) and row_hash = sha256 over prev_hash and the
        -- canonical row content. Fields are length-prefixed so boundaries are unambiguous.
        ALTER TABLE audit_log ADD COLUMN prev_hash TEXT;
        ALTER TABLE audit_log ADD COLUMN row_hash TEXT;

        CREATE FUNCTION audit_row_hash(prev TEXT, row_id BIGINT, actor TEXT, action TEXT,
                                       resource_type TEXT, resource_id TEXT, detail TEXT,
                                       created TEXT) RETURNS TEXT AS $fn$
            SELECT encode(sha256(convert_to(
                length(prev)::text || ':' || prev ||
                length(row_id::text)::text || ':' || row_id::text ||
                length(actor)::text || ':' || actor ||
                length(action)::text || ':' || action ||
                length(resource_type)::text || ':' || resource_type ||
                length(resource_id)::text || ':' || resource_id ||
                length(detail)::text || ':' || detail ||
                length(created)::text || ':' || created, 'UTF8')), 'hex')
        $fn$ LANGUAGE sql IMMUTABLE;

        CREATE FUNCTION audit_created_text(ts TIMESTAMPTZ) RETURNS TEXT AS $fn$
            SELECT to_char(ts AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"')
        $fn$ LANGUAGE sql IMMUTABLE;

        -- Backfill existing rows in id order. They are chained as they stand at migration
        -- time, so this proves nothing about edits made before this migration ran.
        DO $backfill$
        DECLARE
            r RECORD;
            previous TEXT := '';
            current TEXT;
        BEGIN
            FOR r IN SELECT * FROM audit_log ORDER BY id LOOP
                current := audit_row_hash(previous, r.id, r.actor, r.action, r.resource_type,
                                          r.resource_id, r.detail::text, audit_created_text(r.created_at));
                UPDATE audit_log SET prev_hash = previous, row_hash = current WHERE id = r.id;
                previous := current;
            END LOOP;
        END
        $backfill$;

        ALTER TABLE audit_log ALTER COLUMN prev_hash SET NOT NULL;
        ALTER TABLE audit_log ALTER COLUMN row_hash SET NOT NULL;

        CREATE TABLE audit_chain_start (
            only_row BOOLEAN PRIMARY KEY DEFAULT true CHECK (only_row),
            started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            backfilled_through_id BIGINT NOT NULL
        );
        INSERT INTO audit_chain_start(backfilled_through_id)
            SELECT coalesce(max(id), 0) FROM audit_log;

        -- Serialise writers so chain order equals id order, then assign the id and hashes.
        CREATE FUNCTION audit_chain_insert() RETURNS trigger AS $fn$
        DECLARE
            previous TEXT;
        BEGIN
            PERFORM pg_advisory_xact_lock(7272698350);
            SELECT row_hash INTO previous FROM audit_log ORDER BY id DESC LIMIT 1;
            NEW.prev_hash := coalesce(previous, '');
            NEW.id := nextval(pg_get_serial_sequence('audit_log', 'id'));
            NEW.created_at := now();
            NEW.row_hash := audit_row_hash(NEW.prev_hash, NEW.id, NEW.actor, NEW.action,
                NEW.resource_type, NEW.resource_id, NEW.detail::text, audit_created_text(NEW.created_at));
            RETURN NEW;
        END
        $fn$ LANGUAGE plpgsql;
        CREATE TRIGGER audit_log_chain BEFORE INSERT ON audit_log
            FOR EACH ROW EXECUTE FUNCTION audit_chain_insert();

        CREATE FUNCTION audit_immutable() RETURNS trigger AS $fn$
        BEGIN
            RAISE EXCEPTION 'audit_log is append-only' USING ERRCODE = 'restrict_violation';
        END
        $fn$ LANGUAGE plpgsql;
        CREATE TRIGGER audit_log_no_change BEFORE UPDATE OR DELETE ON audit_log
            FOR EACH ROW EXECUTE FUNCTION audit_immutable();
        CREATE TRIGGER audit_log_no_truncate BEFORE TRUNCATE ON audit_log
            FOR EACH STATEMENT EXECUTE FUNCTION audit_immutable();
    """),
    (6, r"""
        -- Restores (pg_restore COPY) fire the insert trigger. Rows that arrive with their own
        -- row_hash keep their id, timestamp and hashes so a restored chain still verifies.
        CREATE OR REPLACE FUNCTION audit_chain_insert() RETURNS trigger AS $fn$
        DECLARE
            previous TEXT;
        BEGIN
            IF NEW.row_hash IS NOT NULL THEN
                RETURN NEW;
            END IF;
            PERFORM pg_advisory_xact_lock(7272698350);
            SELECT row_hash INTO previous FROM audit_log ORDER BY id DESC LIMIT 1;
            NEW.prev_hash := coalesce(previous, '');
            NEW.id := nextval(pg_get_serial_sequence('audit_log', 'id'));
            NEW.created_at := now();
            NEW.row_hash := audit_row_hash(NEW.prev_hash, NEW.id, NEW.actor, NEW.action,
                NEW.resource_type, NEW.resource_id, NEW.detail::text, audit_created_text(NEW.created_at));
            RETURN NEW;
        END
        $fn$ LANGUAGE plpgsql;
    """),
]


def connection_kwargs() -> dict[str, Any]:
    return {
        "host": os.environ.get("TRACEMELT_POSTGRES_HOST", "postgres"),
        "port": int(os.environ.get("TRACEMELT_POSTGRES_PORT", "5432")),
        "dbname": os.environ.get("TRACEMELT_POSTGRES_DB", "tracemelt"),
        "user": os.environ.get("TRACEMELT_POSTGRES_USER", "tracemelt"),
        "password": os.environ.get("TRACEMELT_POSTGRES_PASSWORD", ""),
        "connect_timeout": 5,
    }


def connect(*, autocommit: bool = False):
    return psycopg.connect(**connection_kwargs(), autocommit=autocommit)


def rows(sql: str, parameters: tuple | dict = ()) -> list[dict[str, Any]]:
    with connect() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(sql, parameters)
            return list(cursor.fetchall())


def row(sql: str, parameters: tuple | dict = ()) -> dict[str, Any] | None:
    result = rows(sql, parameters)
    return result[0] if result else None


def execute(sql: str, parameters: tuple | dict = ()) -> None:
    with connect() as conn:
        conn.execute(sql, parameters)


@contextmanager
def transaction():
    with connect() as conn:
        with conn.transaction():
            yield conn


def audit(conn, actor: str, action: str, resource_type: str, resource_id: str,
          detail: dict[str, Any] | None = None) -> None:
    conn.execute(
        "INSERT INTO audit_log(actor, action, resource_type, resource_id, detail) VALUES (%s, %s, %s, %s, %s)",
        (actor, action, resource_type, resource_id, json.dumps(detail or {})),
    )


def audit_row_hash(prev: str, row_id: int, actor: str, action: str, resource_type: str,
                   resource_id: str, detail: str, created: str) -> str:
    """Python mirror of the Postgres audit_row_hash function (migration 5)."""
    payload = "".join(f"{len(value)}:{value}" for value in
                      (prev, str(row_id), actor, action, resource_type, resource_id, detail, created))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


AUDIT_PAGE = 1000


def verify_audit_chain(fetch_page=None) -> dict[str, Any]:
    """Walk the chain in id order and report the first row that does not verify.

    fetch_page(after_id, limit) returns rows with id, actor, action, resource_type,
    resource_id, detail (jsonb as text), created (UTC text), prev_hash and row_hash.
    """
    fetch_page = fetch_page or _fetch_audit_page
    previous = ""
    checked = 0
    after = 0
    while True:
        page = fetch_page(after, AUDIT_PAGE)
        for item in page:
            reason = None
            if item["prev_hash"] != previous:
                reason = "prev_hash does not match the preceding row (row removed, inserted or reordered)"
            elif item["row_hash"] != audit_row_hash(
                    item["prev_hash"], item["id"], item["actor"], item["action"], item["resource_type"],
                    item["resource_id"], item["detail"], item["created"]):
                reason = "row_hash does not match the row content (row modified)"
            if reason:
                return {"ok": False, "rows_checked": checked, "first_broken_id": item["id"], "reason": reason}
            previous = item["row_hash"]
            checked += 1
            after = item["id"]
        if len(page) < AUDIT_PAGE:
            return {"ok": True, "rows_checked": checked, "first_broken_id": None, "reason": None,
                    "head_hash": previous or None}


def _fetch_audit_page(after_id: int, limit: int) -> list[dict[str, Any]]:
    return rows("""
        SELECT id, actor, action, resource_type, resource_id, detail::text AS detail,
               audit_created_text(created_at) AS created, prev_hash, row_hash
        FROM audit_log WHERE id > %s ORDER BY id LIMIT %s
    """, (after_id, limit))


def migrate() -> None:
    with connect() as conn:
        conn.execute("SELECT pg_advisory_lock(7272698349)")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY,
                applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
            )
        """)
        applied = {r[0] for r in conn.execute("SELECT version FROM schema_migrations").fetchall()}
        for version, statements in MIGRATIONS:
            if version in applied:
                continue
            log.info("applying Postgres migration %d", version)
            with conn.transaction():
                conn.execute(statements)
                conn.execute("INSERT INTO schema_migrations(version) VALUES (%s)", (version,))
        conn.execute("SELECT pg_advisory_unlock(7272698349)")


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _bootstrap_rules(conn) -> None:
    path = os.environ.get("TRACEMELT_ALERT_BOOTSTRAP_RULES")
    if not path or conn.execute("SELECT count(*) FROM rules").fetchone()[0]:
        return
    from .alerts import parse_rules

    with open(path, encoding="utf-8") as handle:
        rules = parse_rules(handle.read())
    for rule in rules:
        rule_id = "rule_" + secrets.token_hex(12)
        config = {key: value for key, value in rule.__dict__.items()}
        conn.execute(
            "INSERT INTO rules(id, name, config, created_by) VALUES (%s, %s, %s, %s)",
            (rule_id, rule.name, json.dumps(config), "bootstrap"),
        )
        audit(conn, "bootstrap", "create", "rule", rule_id, {"name": rule.name})
    log.info("bootstrapped %d alert rules", len(rules))


def bootstrap() -> None:
    email = os.environ.get("TRACEMELT_BOOTSTRAP_ADMIN_EMAIL") or os.environ.get("TRACEMELT_DEX_USER_EMAIL")
    with transaction() as conn:
        if email:
            conn.execute(
                "INSERT INTO users(email, role) VALUES (%s, 'admin') ON CONFLICT (email) DO NOTHING",
                (email.lower(),),
            )
        credentials = os.environ.get("TRACEMELT_INGEST_SERVICE_TOKENS", "")
        for entry in credentials.split(","):
            name, separator, token = entry.partition(":")
            if not separator:
                continue
            conn.execute("""
                INSERT INTO service_accounts(id, name, token_hash)
                VALUES (%s, %s, %s) ON CONFLICT (name) DO NOTHING
            """, ("sa_" + secrets.token_hex(12), name, token_hash(token)))
        conn.execute("""
            INSERT INTO tenant_quotas(tenant_id) SELECT tenant_id FROM teams
            ON CONFLICT (tenant_id) DO NOTHING
        """)
        _bootstrap_rules(conn)


def healthy() -> bool:
    try:
        return row("SELECT 1 AS ok")["ok"] == 1
    except Exception:
        return False


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    migrate()
    bootstrap()
    log.info("Postgres schema is ready")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
