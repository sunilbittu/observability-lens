"""Alert transition and outbox behavior with a fake transactional store."""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pytest

from app import alert_state, alerts


class Result:
    def __init__(self, value=None):
        self.value = value
        self.rowcount = 1

    def fetchone(self):
        return self.value


class Conn:
    def __init__(self, current=None, silenced=False):
        self.current = current
        self.silenced = silenced
        self.calls = []

    def execute(self, sql, parameters=()):
        self.calls.append((sql, parameters))
        if "FROM alert_states" in sql:
            return Result(self.current)
        if "FROM silences" in sql:
            return Result((1,) if self.silenced else None)
        if "RETURNING id" in sql:
            return Result((42,))
        if "FROM outbox WHERE id" in sql:
            return Result((parameters[0],))
        return Result()

    def matching(self, text):
        return [call for call in self.calls if text in call[0]]


@pytest.fixture
def connection(monkeypatch):
    holder = []

    @contextmanager
    def transaction():
        yield holder[0]

    monkeypatch.setattr(alert_state.db, "transaction", transaction)
    monkeypatch.setattr(alert_state, "RuleState", alert_state.RuleState)
    yield holder


def rule(**overrides):
    base = dict(name="r", signal="error_spans", comparator=">", threshold=5,
                window_seconds=60, cooldown_seconds=300, webhook_url="https://hooks.example.com/a")
    return alerts.Rule(**{**base, **overrides})


def measurement():
    return alerts.Measurement({"host.name": "a"}, 9, 1)


def state_row(status="firing", cooldown_elapsed=False, pending=False):
    now = datetime.now(timezone.utc)
    last_fired = now - timedelta(seconds=400 if cooldown_elapsed else 1)
    return ("rule-1", measurement().key, {"host.name": "a"}, status, 9,
            now - timedelta(seconds=10) if pending else None, last_fired, last_fired, now, "detail")


def test_first_breach_atomically_records_state_event_and_outbox(connection):
    conn = Conn()
    connection.append(conn)
    outcome = alert_state.RuleState("rule-1").apply(rule(), measurement(), True)
    assert outcome == "fired"
    assert len(conn.matching("INSERT INTO alert_states")) == 1
    assert len(conn.matching("INSERT INTO alert_events")) == 1
    outbox = conn.matching("INSERT INTO outbox")
    assert len(outbox) == 1
    assert "notification_" in outbox[0][1][0]


def test_active_breach_is_deduplicated_during_cooldown(connection):
    conn = Conn(state_row())
    connection.append(conn)
    outcome = alert_state.RuleState("rule-1").apply(rule(), measurement(), True)
    assert outcome == "cooling_down"
    assert conn.matching("INSERT INTO alert_events") == []
    assert conn.matching("INSERT INTO outbox") == []


def test_active_breach_with_zero_cooldown_is_still_deduplicated(connection):
    conn = Conn(state_row())
    connection.append(conn)
    outcome = alert_state.RuleState("rule-1").apply(rule(cooldown_seconds=0), measurement(), True)
    assert outcome == "firing"
    assert conn.matching("INSERT INTO alert_events") == []


def test_resolution_is_a_new_durable_notification(connection):
    conn = Conn(state_row())
    connection.append(conn)
    outcome = alert_state.RuleState("rule-1").apply(rule(), measurement(), False)
    assert outcome == "resolved"
    event = conn.matching("INSERT INTO alert_events")[0]
    assert "resolved" in event[1]
    assert len(conn.matching("INSERT INTO outbox")) == 1


def test_active_silence_suppresses_notification(connection):
    conn = Conn(silenced=True)
    connection.append(conn)
    assert alert_state.RuleState("rule-1").apply(rule(), measurement(), True) == "silenced"
    assert conn.matching("INSERT INTO alert_events") == []


def test_for_duration_keeps_a_pending_state_without_notifying(connection):
    conn = Conn()
    connection.append(conn)
    assert alert_state.RuleState("rule-1").apply(rule(for_seconds=60), measurement(), True) == "pending"
    saved = conn.matching("INSERT INTO alert_states")[0][1]
    assert saved[3] == "pending"
    assert conn.matching("INSERT INTO alert_events") == []


def test_per_series_lock_uses_rule_and_canonical_series(connection):
    conn = Conn()
    connection.append(conn)
    alert_state.RuleState("rule-1").apply(rule(), measurement(), True)
    lock = conn.matching("pg_advisory_xact_lock")[0][1]
    assert lock == ("rule-1", '{"host.name":"a"}')


@pytest.mark.parametrize("delivery,expected", [
    (("delivered", "http 200"), "delivered"),
    (("failed", "timeout"), "pending"),
    (("blocked", "link-local"), "blocked"),
])
def test_outbox_delivery_records_every_outcome(monkeypatch, delivery, expected):
    item = {
        "id": "notification-1", "event_id": 42, "destination": "https://hooks.example.com/a",
        "payload": {"notification_id": "notification-1"}, "attempts": 2,
        "rule_id": "rule-1", "rule_name": "r", "series_key": "{}", "value": 9,
    }
    monkeypatch.setattr(alert_state.db, "rows", lambda *a: [item])
    conn = Conn()

    @contextmanager
    def transaction():
        yield conn

    monkeypatch.setattr(alert_state.db, "transaction", transaction)
    assert alert_state.deliver_pending(lambda *a: delivery) == 1
    update = conn.matching("UPDATE outbox")[0]
    assert update[1][0] == 3
    if expected == "pending":
        assert "next_attempt_at" in update[0]
    else:
        assert f"status = '{expected}'" in update[0]
    assert conn.matching("INSERT INTO alert_events")[0][1][4] == delivery[0]
