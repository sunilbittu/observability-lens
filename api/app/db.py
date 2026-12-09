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
