"""OTLP metric identity and persistent tenant quota checks."""

from contextlib import contextmanager
from datetime import datetime, timezone

import pytest
from google.protobuf import json_format
from opentelemetry.proto.collector.metrics.v1 import metrics_service_pb2

from app import ingest_gateway


def metric_request():
    request = metrics_service_pb2.ExportMetricsServiceRequest()
    resource = request.resource_metrics.add()
    resource.resource.attributes.add(key="service.name").value.string_value = "payments"
    scope = resource.scope_metrics.add()
    scope.scope.name = "test"
    metric = scope.metrics.add(name="queue.depth")
    point = metric.gauge.data_points.add()
    point.as_double = 3
    point.attributes.add(key="host.name").value.string_value = "a"
    return request


def test_metric_series_are_stable_across_protobuf_and_json():
    request = metric_request()
    binary = request.SerializeToString()
    text = json_format.MessageToJson(request).encode()
    assert ingest_gateway.metric_series(binary, "application/x-protobuf") == \
        ingest_gateway.metric_series(text, "application/json")
    assert len(ingest_gateway.metric_series(binary, "application/x-protobuf")) == 1


def test_metric_series_include_datapoint_attributes():
    first = metric_request()
    second = metric_request()
    second.resource_metrics[0].scope_metrics[0].metrics[0].gauge.data_points[0].attributes[0].value.string_value = "b"
    assert ingest_gateway.metric_series(first.SerializeToString(), "") != \
        ingest_gateway.metric_series(second.SerializeToString(), "")


def test_invalid_metric_payload_is_rejected():
    with pytest.raises(ingest_gateway.InvalidTelemetry):
        ingest_gateway.metric_series(b"not protobuf", "application/x-protobuf")


class Result:
    def __init__(self, one=None, all_rows=None):
        self.one = one
        self.all_rows = all_rows or []

    def fetchone(self):
        return self.one

    def fetchall(self):
        return self.all_rows


class Conn:
    def __init__(self, quota, rate=1, daily=1, known=None, active=0):
        self.quota = quota
        self.rate = rate
        self.daily = daily
        self.known = known or set()
        self.active = active
        self.calls = []

    def execute(self, sql, parameters=()):
        self.calls.append((sql, parameters))
        if "SELECT * FROM tenant_quotas" in sql:
            return Result(one=self.quota)
        if "INSERT INTO tenant_quotas" in sql:
            return Result()
        if "ingest_rate_buckets" in sql:
            return Result(one=(self.rate,))
        if "ingest_daily_usage" in sql:
            return Result(one=(self.daily,))
        if "SELECT series_hash" in sql:
            return Result(all_rows=[(item,) for item in self.known])
        if "SELECT count(*) FROM tenant_metric_series" in sql:
            return Result(one=(self.active,))
        return Result()


def run_quota(monkeypatch, conn, series=None):
    @contextmanager
    def transaction():
        yield conn
    monkeypatch.setattr(ingest_gateway.db, "transaction", transaction)
    ingest_gateway.check_quota(
        {"tenant_id": "acme"}, 10, series or [],
    )


def test_request_rate_quota(monkeypatch):
    quota = ("acme", 2, 1000, 100, datetime.now(timezone.utc))
    conn = Conn(quota, rate=3)
    with pytest.raises(ingest_gateway.QuotaExceeded, match="requests per minute"):
        run_quota(monkeypatch, conn)
    assert not any("ingest_daily_usage" in sql for sql, _ in conn.calls)


def test_daily_byte_quota(monkeypatch):
    quota = ("acme", 10, 1000, 100, datetime.now(timezone.utc))
    conn = Conn(quota, daily=1001)
    with pytest.raises(ingest_gateway.QuotaExceeded, match="daily ingest byte"):
        run_quota(monkeypatch, conn)


def test_metric_series_quota_counts_only_new_active_series(monkeypatch):
    quota = ("acme", 10, 1000, 2, datetime.now(timezone.utc))
    conn = Conn(quota, active=2)
    with pytest.raises(ingest_gateway.QuotaExceeded, match="active metric-series"):
        run_quota(monkeypatch, conn, [("new", "queue.depth")])


def test_known_metric_series_can_be_updated_at_the_limit(monkeypatch):
    quota = ("acme", 10, 1000, 2, datetime.now(timezone.utc))
    conn = Conn(quota, known={"known"}, active=2)
    run_quota(monkeypatch, conn, [("known", "queue.depth")])
    assert any("ON CONFLICT (tenant_id, series_hash) DO UPDATE" in sql for sql, _ in conn.calls)


def test_missing_credential_fails_before_quota(monkeypatch):
    monkeypatch.setattr(ingest_gateway, "authenticate_database", lambda value: None)
    with pytest.raises(PermissionError):
        ingest_gateway._authorize("Bearer bad", b"", "/v1/logs", "application/json")


def test_ingest_auth_keeps_the_gateway_servers_referenced(monkeypatch):
    """An unreferenced grpc.Server is garbage-collected and silently stops listening."""
    import gc
    import weakref
    from app import db, ingest_auth, ingest_gateway

    class Server:
        pass

    refs = []

    def start():
        servers = (Server(), Server())
        refs.extend(weakref.ref(server) for server in servers)
        return servers

    monkeypatch.setattr(db, "migrate", lambda: None)
    monkeypatch.setattr(ingest_gateway, "start", start)
    alive = []

    class Health:
        def __init__(self, *args):
            pass

        def serve_forever(self):
            gc.collect()
            alive.extend(ref() is not None for ref in refs)

    monkeypatch.setattr(ingest_auth, "ThreadingHTTPServer", Health)
    ingest_auth.main()
    assert alive == [True, True]
