"""Postgres alert transitions, silences, audit history, and durable delivery."""

from __future__ import annotations

import json
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from . import db


def _payload(rule, measurement, kind: str, notification_id: str, now: datetime) -> dict[str, Any]:
    from .alerts import describe
    status = "firing" if kind == "fired" else "resolved"
    text = describe(rule, measurement.value, measurement.labels)
    if kind == "resolved":
        text = "RESOLVED: " + text
    return {
        "notification_id": notification_id,
        "rule": rule.name,
        "signal": rule.signal,
        "service": rule.service,
        "series": measurement.labels,
        "status": status,
        "value": measurement.value,
        "comparator": rule.comparator,
        "threshold": rule.threshold,
        "window_seconds": rule.window_seconds,
        "fired_at": now.isoformat(timespec="seconds"),
        "text": text,
    }


class RuleState:
    def __init__(self, rule_id: str):
        self.rule_id = rule_id

    def apply(self, rule, measurement, breached: bool) -> str:
        now = datetime.now(timezone.utc)
        with db.transaction() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s), hashtext(%s))", (self.rule_id, measurement.key))
            current = conn.execute(
                "SELECT * FROM alert_states WHERE rule_id = %s AND series_key = %s FOR UPDATE",
                (self.rule_id, measurement.key),
            ).fetchone()
            silenced = conn.execute("""
                SELECT 1 FROM silences
                WHERE starts_at <= %s AND ends_at > %s
                  AND (rule_id IS NULL OR rule_id = %s)
                  AND (series_key IS NULL OR series_key = %s)
                  AND (service IS NULL OR service = %s)
                  AND (tenant_id IS NULL OR tenant_id = %s)
                LIMIT 1
            """, (now, now, self.rule_id, measurement.key, rule.service, rule.tenant)).fetchone() is not None
            detail = _payload(rule, measurement, "fired" if breached else "resolved", "", now)["text"]
            status = current[3] if current else "ok"
            pending_since = current[5] if current else None
            first_fired = current[6] if current else None
            last_fired = current[7] if current else None

            if breached:
                if status != "firing" and rule.for_seconds:
                    pending_since = pending_since or now
                    if (now - pending_since).total_seconds() < rule.for_seconds:
                        self._save(conn, rule, measurement, "pending", pending_since, first_fired, last_fired, detail, now)
                        return "pending"
                if silenced:
                    self._save(conn, rule, measurement, "firing", None, first_fired, last_fired, detail, now)
                    return "silenced"
                if last_fired is not None:
                    elapsed = (now - last_fired).total_seconds()
                    if elapsed < rule.cooldown_seconds:
                        self._save(conn, rule, measurement, "firing", None, first_fired, last_fired, detail, now)
                        return "cooling_down"
                    if status == "firing" and rule.cooldown_seconds > 0:
                        return self._notify(conn, rule, measurement, "fired", now, pending_since, first_fired)
                    if status == "firing":
                        self._save(conn, rule, measurement, "firing", None, first_fired, last_fired, detail, now)
                        return "firing"
                return self._notify(conn, rule, measurement, "fired", now, pending_since, first_fired)

            if status == "firing":
                self._save(conn, rule, measurement, "ok", None, first_fired, last_fired, detail, now)
                if silenced:
                    return "silenced"
                self._notify(conn, rule, measurement, "resolved", now, None, first_fired, save=False)
                return "resolved"
            self._save(conn, rule, measurement, "ok", None, first_fired, last_fired, detail, now)
            return "ok"

    def _save(self, conn, rule, measurement, status: str, pending_since, first_fired, last_fired,
              detail: str, now: datetime) -> None:
        conn.execute("""
            INSERT INTO alert_states(
                rule_id, series_key, labels, status, value, pending_since,
                first_fired_at, last_fired_at, last_evaluated_at, detail)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (rule_id, series_key) DO UPDATE SET
                labels = EXCLUDED.labels, status = EXCLUDED.status, value = EXCLUDED.value,
                pending_since = EXCLUDED.pending_since, first_fired_at = EXCLUDED.first_fired_at,
                last_fired_at = EXCLUDED.last_fired_at, last_evaluated_at = EXCLUDED.last_evaluated_at,
                detail = EXCLUDED.detail
        """, (self.rule_id, measurement.key, json.dumps(measurement.labels), status,
              measurement.value, pending_since, first_fired, last_fired, now, detail))

    def _notify(self, conn, rule, measurement, kind: str, now: datetime,
                pending_since, first_fired, save: bool = True) -> str:
        notification_id = "notification_" + secrets.token_hex(12)
        payload = _payload(rule, measurement, kind, notification_id, now)
        event = conn.execute("""
            INSERT INTO alert_events(rule_id, rule_name, series_key, labels, kind, value, detail)
            VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id
        """, (self.rule_id, rule.name, measurement.key, json.dumps(measurement.labels),
              kind, measurement.value, payload["text"])).fetchone()
        if rule.webhook_url:
            conn.execute(
                "INSERT INTO outbox(id, event_id, destination, payload) VALUES (%s, %s, %s, %s)",
                (notification_id, event[0], rule.webhook_url, json.dumps(payload)),
            )
        if kind == "fired":
            self._save(conn, rule, measurement, "firing", None, first_fired or now, now, payload["text"], now)
        return kind


class PostgresState:
    def for_rule(self, rule_id: str) -> RuleState:
        return RuleState(rule_id)

    def rules(self) -> list[tuple[str, Any]]:
        from .alerts import validate_rule
        return [(item["id"], validate_rule(item["config"])) for item in db.rows(
            "SELECT id, config FROM rules WHERE enabled ORDER BY name")]


def deliver_pending(deliver, limit: int = 20) -> int:
    claimed = db.rows("""
        SELECT o.id, o.event_id, o.destination, o.payload, o.attempts,
               e.rule_id, e.rule_name, e.series_key, e.value
        FROM outbox o JOIN alert_events e ON e.id = o.event_id
        WHERE o.status = 'pending' AND o.next_attempt_at <= now()
        ORDER BY o.created_at LIMIT %s
    """, (limit,))
    processed = 0
    for item in claimed:
        with db.transaction() as conn:
            locked = conn.execute(
                "SELECT id FROM outbox WHERE id = %s AND status = 'pending' FOR UPDATE SKIP LOCKED",
                (item["id"],),
            ).fetchone()
            if not locked:
                continue
            outcome, detail = deliver(item["destination"], item["payload"])
            attempts = item["attempts"] + 1
            if outcome == "delivered":
                conn.execute("""
                    UPDATE outbox SET status = 'delivered', attempts = %s, last_error = '',
                        delivered_at = now() WHERE id = %s
                """, (attempts, item["id"]))
            elif outcome == "blocked":
                conn.execute(
                    "UPDATE outbox SET status = 'blocked', attempts = %s, last_error = %s WHERE id = %s",
                    (attempts, detail[:500], item["id"]),
                )
            else:
                delay = min(3600, 5 * (2 ** min(attempts - 1, 10)))
                conn.execute("""
                    UPDATE outbox SET attempts = %s, next_attempt_at = %s, last_error = %s WHERE id = %s
                """, (attempts, datetime.now(timezone.utc) + timedelta(seconds=delay), detail[:500], item["id"]))
            conn.execute("""
                INSERT INTO alert_events(rule_id, rule_name, series_key, kind, value, outcome, detail)
                VALUES (%s, %s, %s, 'delivery', %s, %s, %s)
            """, (item["rule_id"], item["rule_name"], item["series_key"], item["value"], outcome, detail[:500]))
            processed += 1
    return processed
