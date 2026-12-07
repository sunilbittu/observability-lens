"""ClickHouse health monitor tests. No network or running ClickHouse required."""

import socket
import sqlite3

from app import health_monitor


class Clock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


def make_monitor(tmp_path, clock=None, healthy=False, outcome="delivered"):
    clock = clock or Clock()
    calls = []

    def probe():
        return healthy, "SELECT 1 succeeded" if healthy else "ConnectionRefusedError"

    def deliver(payload):
        calls.append(payload)
        return outcome, "http 204" if outcome == "delivered" else outcome

    monitor = health_monitor.Monitor(tmp_path / "monitor.db", probe, deliver, clock=clock)
    return monitor, calls, clock


def test_fires_only_after_threshold_then_respects_cooldown(tmp_path):
    monitor, calls, _ = make_monitor(tmp_path)
    assert monitor.run_once()[0] == "degraded"
    assert monitor.run_once()[0] == "degraded"
    assert monitor.run_once()[0] == "delivered"
    assert monitor.run_once()[0] == "cooling_down"
    assert len(calls) == 1
    assert calls[0]["rule"] == "clickhouse-outage"
    assert calls[0]["value"] == 3
    assert calls[0]["threshold"] == 3
    assert calls[0]["window_seconds"] == 30


def test_failed_delivery_waits_before_retrying(tmp_path):
    monitor, calls, clock = make_monitor(tmp_path, outcome="failed")
    monitor.run_once()
    monitor.run_once()
    assert monitor.run_once()[0] == "failed"
    assert monitor.run_once()[0] == "retry_wait"
    assert len(calls) == 1
    clock.advance(61)
    assert monitor.run_once()[0] == "failed"
    assert len(calls) == 2


def test_notification_cooldown_survives_restart(tmp_path):
    monitor, calls, clock = make_monitor(tmp_path)
    monitor.run_once()
    monitor.run_once()
    assert monitor.run_once()[0] == "delivered"

    restarted = health_monitor.Monitor(
        tmp_path / "monitor.db", lambda: (False, "ConnectionRefusedError"),
        lambda payload: calls.append(payload) or ("delivered", "http 204"), clock=clock)
    assert restarted.run_once()[0] == "cooling_down"
    assert len(calls) == 1


def test_recovery_resets_failures_without_resolution_webhook(tmp_path):
    monitor, calls, _ = make_monitor(tmp_path)
    monitor.run_once()
    monitor.run_once()
    monitor.run_once()
    monitor.probe = lambda: (True, "SELECT 1 succeeded")
    assert monitor.run_once()[0] == "recovered"
    assert len(calls) == 1

    monitor.probe = lambda: (False, "ConnectionRefusedError")
    assert monitor.run_once()[0] == "degraded"
    assert monitor.run_once()[0] == "degraded"
    assert monitor.run_once()[0] == "cooling_down"
    assert len(calls) == 1


def test_heartbeat_and_failure_count_are_persisted(tmp_path):
    monitor, _, clock = make_monitor(tmp_path, healthy=True)
    assert monitor.run_once()[0] == "ok"
    with sqlite3.connect(tmp_path / "monitor.db") as conn:
        row = conn.execute("SELECT last_pass, consecutive_failures, firing FROM monitor_state").fetchone()
    assert row == (clock(), 0, 0)


def test_webhook_egress_rules_apply_to_outage_notifications(monkeypatch):
    def resolve(host, port, type=None):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", port))]

    monkeypatch.setattr(health_monitor.webhook.socket, "getaddrinfo", resolve)
    deliver = health_monitor.make_deliver(
        "http://169.254.169.254/latest/meta-data/", frozenset({"169.254.169.254"}), frozenset())
    outcome, detail = deliver({})
    assert outcome == "blocked"
    assert "link-local" in detail
