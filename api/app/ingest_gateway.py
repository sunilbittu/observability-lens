"""Raw OTLP forwarding with persistent per-tenant quotas and series limits."""

from __future__ import annotations

import gzip
import hashlib
import http.client
import json
import logging
import os
import threading
from concurrent import futures
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import grpc
from google.protobuf import json_format
from opentelemetry.proto.collector.metrics.v1 import metrics_service_pb2

from . import db
from .ingest_auth import authenticate_database

log = logging.getLogger("tracemelt.ingest_gateway")


class QuotaExceeded(Exception):
    pass


class InvalidTelemetry(Exception):
    pass


def _attribute_value(value):
    kind = value.WhichOneof("value")
    if kind is None:
        return None
    item = getattr(value, kind)
    if kind == "array_value":
        return [_attribute_value(child) for child in item.values]
    if kind == "kvlist_value":
        return {child.key: _attribute_value(child.value) for child in item.values}
    if kind == "bytes_value":
        return item.hex()
    return item


def _attributes(attributes) -> str:
    return json.dumps(
        sorted((item.key, _attribute_value(item.value)) for item in attributes),
        separators=(",", ":"), ensure_ascii=True,
    )


def metric_series(body: bytes, content_type: str, content_encoding: str = "") -> list[tuple[str, str]]:
    request = metrics_service_pb2.ExportMetricsServiceRequest()
    try:
        if content_encoding.lower() == "gzip":
            body = gzip.decompress(body)
        if content_type.startswith("application/json"):
            json_format.Parse(body, request)
        else:
            request.ParseFromString(body)
    except Exception as exc:
        raise InvalidTelemetry("invalid OTLP metrics payload") from exc
    result = []
    for resource in request.resource_metrics:
        resource_attributes = _attributes(resource.resource.attributes)
        for scope in resource.scope_metrics:
            scope_id = f"{scope.scope.name}:{scope.scope.version}"
            for metric in scope.metrics:
                data_kind = metric.WhichOneof("data")
                if not data_kind:
                    continue
                points = getattr(metric, data_kind).data_points
                for point in points:
                    identity = "|".join((resource_attributes, scope_id, metric.name, _attributes(point.attributes)))
                    yield_hash = hashlib.sha256(identity.encode()).hexdigest()
                    result.append((yield_hash, metric.name))
    return result


def check_quota(account: dict, byte_count: int, series: list[tuple[str, str]]) -> None:
    tenant = account["tenant_id"]
    now = datetime.now(timezone.utc)
    minute = now.replace(second=0, microsecond=0)
    day = now.date()
    with db.transaction() as conn:
        quota = conn.execute(
            "SELECT * FROM tenant_quotas WHERE tenant_id = %s", (tenant,),
        ).fetchone()
        if quota is None:
            conn.execute("INSERT INTO tenant_quotas(tenant_id) VALUES (%s)", (tenant,))
            quota = (tenant, 600, 1073741824, 10000, now)
        rate = conn.execute("""
            INSERT INTO ingest_rate_buckets(tenant_id, window_start, requests) VALUES (%s, %s, 1)
            ON CONFLICT (tenant_id, window_start) DO UPDATE SET requests = ingest_rate_buckets.requests + 1
            RETURNING requests
        """, (tenant, minute)).fetchone()
        if quota[1] and rate[0] > quota[1]:
            raise QuotaExceeded(f"tenant {tenant} exceeded {quota[1]} requests per minute")
        usage = conn.execute("""
            INSERT INTO ingest_daily_usage(tenant_id, day, bytes) VALUES (%s, %s, %s)
            ON CONFLICT (tenant_id, day) DO UPDATE SET bytes = ingest_daily_usage.bytes + EXCLUDED.bytes
            RETURNING bytes
        """, (tenant, day, byte_count)).fetchone()
        if quota[2] and usage[0] > quota[2]:
            raise QuotaExceeded(f"tenant {tenant} exceeded its daily ingest byte quota")
        unique_series = list(dict.fromkeys(series))
        if unique_series and quota[3]:
            conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (tenant,))
            hashes = [item[0] for item in unique_series]
            known = {item[0] for item in conn.execute(
                "SELECT series_hash FROM tenant_metric_series WHERE tenant_id = %s AND series_hash = ANY(%s) "
                "AND last_seen >= now() - interval '24 hours'", (tenant, hashes),
            ).fetchall()}
            new = [item for item in unique_series if item[0] not in known]
            if new:
                active = conn.execute(
                    "SELECT count(*) FROM tenant_metric_series WHERE tenant_id = %s "
                    "AND last_seen >= now() - interval '24 hours'", (tenant,),
                ).fetchone()[0]
                if active + len(new) > quota[3]:
                    raise QuotaExceeded(f"tenant {tenant} exceeded its active metric-series quota")
            for series_hash, metric_name in unique_series:
                conn.execute("""
                    INSERT INTO tenant_metric_series(tenant_id, series_hash, metric_name) VALUES (%s, %s, %s)
                    ON CONFLICT (tenant_id, series_hash) DO UPDATE SET last_seen = now()
                """, (tenant, series_hash, metric_name))


def _authorize(authorization: str, body: bytes, path: str, content_type: str,
               content_encoding: str = "") -> dict:
    account = authenticate_database(authorization)
    if account is None:
        raise PermissionError("missing or invalid ingest credential")
    series = metric_series(body, content_type, content_encoding) if path == "/v1/metrics" else []
    check_quota(account, len(body), series)
    return account


class Handler(BaseHTTPRequestHandler):
    def _reply(self, status: int, body: bytes = b"", content_type: str = "application/json") -> None:
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Type", content_type)
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        try:
            account = _authorize(
                self.headers.get("Authorization", ""), body, self.path,
                self.headers.get("Content-Type", "application/x-protobuf"),
                self.headers.get("Content-Encoding", ""),
            )
            connection = http.client.HTTPConnection("collector", 4318, timeout=15)
            connection.request("POST", self.path, body=body, headers={
                "Content-Type": self.headers.get("Content-Type", "application/x-protobuf"),
                "Content-Encoding": self.headers.get("Content-Encoding", ""),
                "Authorization": "Bearer " + os.environ["TRACEMELT_INGEST_TOKEN"],
                "X-Tracemelt-Service": account["name"],
                "X-Tracemelt-Tenant": account["tenant_id"],
            })
            response = connection.getresponse()
            payload = response.read()
            self._reply(response.status, payload, response.getheader("Content-Type", "application/json"))
            connection.close()
        except PermissionError as exc:
            self._reply(401, json.dumps({"error": str(exc)}).encode())
        except (QuotaExceeded, InvalidTelemetry) as exc:
            status = 429 if isinstance(exc, QuotaExceeded) else 400
            self._reply(status, json.dumps({"error": str(exc)}).encode())
        except Exception as exc:
            log.warning("ingest forwarding failed: %s", type(exc).__name__)
            self._reply(503, json.dumps({"error": "collector unavailable"}).encode())

    def log_message(self, *args):
        pass


class GRPCProxy(grpc.GenericRpcHandler):
    def __init__(self):
        self.channel = grpc.insecure_channel("collector:4317")

    def service(self, details):
        def call(request, context):
            metadata = dict(context.invocation_metadata())
            try:
                signal_path = "/v1/metrics" if details.method == "/opentelemetry.proto.collector.metrics.v1.MetricsService/Export" else details.method
                account = _authorize(
                    metadata.get("authorization", ""), request, signal_path,
                    "application/x-protobuf",
                )
            except PermissionError as exc:
                context.abort(grpc.StatusCode.UNAUTHENTICATED, str(exc))
            except QuotaExceeded as exc:
                context.abort(grpc.StatusCode.RESOURCE_EXHAUSTED, str(exc))
            except InvalidTelemetry as exc:
                context.abort(grpc.StatusCode.INVALID_ARGUMENT, str(exc))
            except Exception as exc:
                log.warning("gRPC authorization failed: %s", type(exc).__name__)
                context.abort(grpc.StatusCode.UNAVAILABLE, "credential or quota store unavailable")
            forward = self.channel.unary_unary(details.method)
            return forward(request, metadata=(
                ("authorization", "Bearer " + os.environ["TRACEMELT_INGEST_TOKEN"]),
                ("x-tracemelt-service", account["name"]),
                ("x-tracemelt-tenant", account["tenant_id"]),
            ), timeout=15)

        return grpc.unary_unary_rpc_method_handler(call)


def start() -> tuple[ThreadingHTTPServer, grpc.Server]:
    httpd = ThreadingHTTPServer(("0.0.0.0", 4318), Handler)
    grpc_server = grpc.server(futures.ThreadPoolExecutor(max_workers=32), handlers=[GRPCProxy()])
    grpc_server.add_insecure_port("0.0.0.0:4317")
    grpc_server.start()
    threading.Thread(target=httpd.serve_forever, name="otlp-http", daemon=True).start()
    log.info("OTLP gateway listening on HTTP 4318 and gRPC 4317")
    return httpd, grpc_server
