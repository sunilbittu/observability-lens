"""ClickHouse rollup creation, historical backfill, and tiered TTL checks."""

from datetime import datetime

import pytest

from app import storage


class Client:
    def __init__(self):
        self.commands = []
        self.markers = set()

    def query(self, sql, parameters=None):
        if "SELECT now()" in sql:
            return type("Result", (), {"result_rows": [(datetime(2026, 12, 8, 12, 0),)]})()
        marker = parameters["name"]
        count = int(marker in self.markers)
        return type("Result", (), {"result_rows": [(count,)]})()

    def command(self, sql, parameters=None):
        self.commands.append((sql, parameters or {}))
        if "INSERT INTO tracemelt_storage_state" in sql:
            self.markers.add(parameters["name"])


def run(monkeypatch, client):
    monkeypatch.setenv("TRACEMELT_CLICKHOUSE_USER", "admin")
    monkeypatch.setenv("TRACEMELT_CLICKHOUSE_PASSWORD", "secret")
    monkeypatch.setattr(storage.clickhouse_connect, "get_client", lambda **kwargs: client)
    assert storage.main() == 0


def test_storage_job_creates_rollups_backfills_once_and_sets_all_ttls(monkeypatch):
    client = Client()
    run(monkeypatch, client)
    run(monkeypatch, client)
    sql = "\n".join(command[0] for command in client.commands)
    assert "CREATE TABLE IF NOT EXISTS otel_metrics_gauge_hourly" in sql
    assert "CREATE TABLE IF NOT EXISTS otel_metrics_histogram_hourly" in sql
    assert "sumForEach(BucketCounts)" in sql
    assert "tracemelt.tenant.id" in sql
    assert "TO VOLUME 'cold'" in sql
    backfills = [command for command in client.commands if command[0].startswith("INSERT INTO otel_metrics_")]
    assert len(backfills) == 2
    assert len(client.markers) == 2
    ttl_tables = [command for command in client.commands if "MODIFY TTL" in command[0]]
    assert len(ttl_tables) == 14


def test_storage_engine_is_validated(monkeypatch):
    monkeypatch.setenv("TRACEMELT_TABLE_ENGINE", "MergeTree; DROP TABLE otel_logs")
    monkeypatch.setenv("TRACEMELT_CLICKHOUSE_USER", "admin")
    monkeypatch.setenv("TRACEMELT_CLICKHOUSE_PASSWORD", "secret")
    with pytest.raises(ValueError, match="TRACEMELT_TABLE_ENGINE"):
        storage.main()
