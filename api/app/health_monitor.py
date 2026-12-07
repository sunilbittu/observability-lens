"""ClickHouse outage monitoring that does not depend on ClickHouse. Status: prototype.

Runs outside the alert engine and keeps notification state in SQLite, so a complete
ClickHouse outage can still produce a webhook. Run exactly one instance.
"""

from __future__ import annotations

import logging
import os
import signal
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

from . import webhook

log = logging.getLogger("tracemelt.health_monitor")


def probe_clickhouse(host: str, port: int, user: str, password: str, database: str) -> tuple[bool, str]:
    request = urllib.request.Request(
        f"http://{host}:{port}/", data=b"SELECT 1",
        headers={"X-ClickHouse-User": user, "X-ClickHouse-Key": password, "X-ClickHouse-Database": database})
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            body = response.read(16)
        if body.strip() == b"1":
            return True, "SELECT 1 succeeded"
        return False, "SELECT 1 returned an unexpected response"
    except (OSError, urllib.error.URLError) as exc:
        return False, type(exc).__name__


def make_deliver(url: str, allowed: frozenset[str], private: frozenset[str]):
    def deliver(payload: dict) -> tuple[str, str]:
        try:
            destination = webhook.check(url, allowed, private)
        except webhook.Blocked as exc:
            return "blocked", str(exc)
        return webhook.send(destination, payload)
    return deliver


class Monitor:
    def __init__(self, db_path: str, probe, deliver, failure_threshold: int = 3,
                 cooldown_seconds: int = 3600, retry_seconds: int = 60,
                 check_interval_seconds: int = 10, clock=time.time):
        self.db_path = db_path
        self.probe = probe
        self.deliver = deliver
        self.failure_threshold = failure_threshold
        self.cooldown_seconds = cooldown_seconds
        self.retry_seconds = retry_seconds
        self.check_interval_seconds = check_interval_seconds
        self.clock = clock
        directory = os.path.dirname(db_path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS monitor_state (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    last_pass REAL NOT NULL,
                    consecutive_failures INTEGER NOT NULL,
                    firing INTEGER NOT NULL,
                    last_attempt REAL,
                    last_delivered REAL
                )""")
            conn.execute(
                "INSERT OR IGNORE INTO monitor_state (id, last_pass, consecutive_failures, firing) VALUES (1, ?, 0, 0)",
                (clock(),))

    def _connect(self):
        return sqlite3.connect(self.db_path, timeout=5)

    def _write(self, now: float, failures: int, firing: bool,
               last_attempt: float | None, last_delivered: float | None) -> None:
        with self._connect() as conn:
            conn.execute("""
                UPDATE monitor_state
                SET last_pass = ?, consecutive_failures = ?, firing = ?, last_attempt = ?, last_delivered = ?
                WHERE id = 1""", (now, failures, int(firing), last_attempt, last_delivered))

    def run_once(self) -> tuple[str, str]:
        now = self.clock()
        with self._connect() as conn:
            conn.row_factory = sqlite3.Row
            state = conn.execute("SELECT * FROM monitor_state WHERE id = 1").fetchone()
        healthy, detail = self.probe()
        if healthy:
            recovered = bool(state["firing"] or state["consecutive_failures"])
            self._write(now, 0, False, state["last_attempt"], state["last_delivered"])
            return ("recovered" if recovered else "ok"), detail

        failures = int(state["consecutive_failures"]) + 1
        if failures < self.failure_threshold:
            self._write(now, failures, False, state["last_attempt"], state["last_delivered"])
            return "degraded", f"check {failures}/{self.failure_threshold} failed: {detail}"

        last_attempt = state["last_attempt"]
        last_delivered = state["last_delivered"]
        if last_delivered is not None and now - last_delivered < self.cooldown_seconds:
            self._write(now, failures, True, last_attempt, last_delivered)
            return "cooling_down", detail
        if last_attempt is not None and now - last_attempt < self.retry_seconds:
            self._write(now, failures, True, last_attempt, last_delivered)
            return "retry_wait", detail

        payload = {
            "rule": "clickhouse-outage",
            "signal": "health_check",
            "service": "tracemelt-clickhouse",
            "value": failures,
            "comparator": ">=",
            "threshold": self.failure_threshold,
            "window_seconds": failures * self.check_interval_seconds,
            "fired_at": datetime.fromtimestamp(now, timezone.utc).isoformat(timespec="seconds"),
            "text": f"clickhouse-outage: SELECT 1 failed {failures} consecutive checks; last error: {detail}",
        }
        outcome, delivery_detail = self.deliver(payload)
        if outcome == "delivered":
            last_delivered = now
        self._write(now, failures, True, now, last_delivered)
        return outcome, delivery_detail


def _hosts(name: str) -> frozenset[str]:
    return frozenset(h.strip().lower() for h in os.environ.get(name, "").split(",") if h.strip())


def _int_env(name: str, default: int, low: int, high: int) -> int:
    value = int(os.environ.get(name, str(default)))
    if not low <= value <= high:
        raise ValueError(f"{name} must be from {low} to {high}")
    return value


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    try:
        interval = _int_env("TRACEMELT_HEALTH_CHECK_INTERVAL_SECONDS", 10, 1, 300)
        threshold = _int_env("TRACEMELT_CLICKHOUSE_OUTAGE_FAILURES", 3, 1, 100)
        cooldown = _int_env("TRACEMELT_CLICKHOUSE_OUTAGE_COOLDOWN_SECONDS", 3600, 0, 604800)
    except ValueError as exc:
        log.error("invalid configuration: %s", exc)
        return 2

    monitor = Monitor(
        os.environ.get("TRACEMELT_HEALTH_MONITOR_STATE", "/var/lib/tracemelt/health-monitor.db"),
        lambda: probe_clickhouse(
            os.environ["TRACEMELT_CLICKHOUSE_HOST"],
            int(os.environ.get("TRACEMELT_CLICKHOUSE_HTTP_PORT", "8123")),
            os.environ["TRACEMELT_CLICKHOUSE_ALERT_USER"],
            os.environ["TRACEMELT_CLICKHOUSE_ALERT_PASSWORD"],
            os.environ.get("TRACEMELT_CLICKHOUSE_DB", "otel")),
        make_deliver(
            os.environ.get("TRACEMELT_CLICKHOUSE_OUTAGE_WEBHOOK_URL", "http://webhook-sink:8080/alerts"),
            _hosts("TRACEMELT_WEBHOOK_ALLOWED_HOSTS"), _hosts("TRACEMELT_WEBHOOK_PRIVATE_HOSTS")),
        failure_threshold=threshold, cooldown_seconds=cooldown, check_interval_seconds=interval)

    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    log.info("monitoring ClickHouse every %ds; fires after %d failures", interval, threshold)
    while not stop.is_set():
        started = time.monotonic()
        try:
            outcome, detail = monitor.run_once()
            if outcome != "ok":
                log.info("ClickHouse health: %s: %s", outcome, detail[:300])
        except Exception as exc:
            log.error("health pass failed: %s", str(exc)[:300])
        stop.wait(max(1.0, interval - (time.monotonic() - started)))
    log.info("stopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
