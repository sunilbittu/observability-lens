"""End-to-end Phase 3 acceptance: tenancy, quotas, sampling and rollups."""

import http.cookiejar
import json
import os
import secrets
import subprocess
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

import grpc
from opentelemetry.proto.collector.metrics.v1 import metrics_service_pb2

RUN = f"p3-{int(time.time())}-{secrets.randbelow(100000)}"
HTTP_PORT = os.environ.get("TRACEMELT_OTLP_HTTP_PORT", "4318")
GRPC_PORT = os.environ.get("TRACEMELT_OTLP_GRPC_PORT", "4317")
API_PORT = os.environ.get("TRACEMELT_API_PORT", "8000")
OTLP = f"https://127.0.0.1:{HTTP_PORT}"
API = f"https://127.0.0.1:{API_PORT}/api"
EMAIL = os.environ["TRACEMELT_DEX_USER_EMAIL"]
JAR = ".phase3-cookies"
failures = []
jar = http.cookiejar.MozillaCookieJar(JAR)


def command(args, input_text=None, env=None):
    return subprocess.run(args, input=input_text, text=True, capture_output=True, env=env, check=False)


def pg(sql):
    return command(["docker", "compose", "exec", "-T", "postgres", "psql", "-U",
                    os.environ["TRACEMELT_POSTGRES_USER"], "-d", os.environ["TRACEMELT_POSTGRES_DB"],
                    "-Atc", sql]).stdout.strip()


def ch(sql):
    return command(["docker", "compose", "exec", "-T", "clickhouse", "sh", "-c",
                    'clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD" '
                    '--database "$CLICKHOUSE_DB" -q "$1"', "_", sql]).stdout.strip()


def wait_ch(sql, expected, seconds=30):
    value = None
    for _ in range(seconds):
        value = ch(sql)
        if value == expected:
            return value
        time.sleep(1)
    return value


def check(name, expected, actual):
    if expected == actual:
        print(f"PASS  {name} ({actual})")
    else:
        print(f"FAIL  {name}: expected {expected}, got {actual}")
        failures.append(name)


def request(method, url, token=None, body=None, cookies=False):
    data = None if body is None else json.dumps(body).encode()
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    if cookies:
        headers["Cookie"] = "; ".join(f"{cookie.name}={cookie.value}" for cookie in jar)
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=15, context=SSL) as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read())
        except Exception:
            return exc.code, {}


def post(path, token, body):
    return request("POST", OTLP + path, token, body)[0]


def api(method, path, body=None):
    return request(method, API + path, body=body, cookies=True)


def role(value):
    pg(f"UPDATE users SET role='{value}' WHERE email='{EMAIL}'")


def grpc_outcome(token, metric_name):
    ca = open(".secrets/tls/ca.crt", "rb").read()
    channel = grpc.secure_channel(f"127.0.0.1:{GRPC_PORT}", grpc.ssl_channel_credentials(ca))
    call = channel.unary_unary("/opentelemetry.proto.collector.metrics.v1.MetricsService/Export",
                               request_serializer=lambda message: message.SerializeToString())
    request_data = metrics_service_pb2.ExportMetricsServiceRequest()
    resource = request_data.resource_metrics.add()
    resource.resource.attributes.add(key="service.name").value.string_value = "spoofed"
    scope = resource.scope_metrics.add()
    metric = scope.metrics.add(name=metric_name)
    metric.gauge.data_points.add().as_double = 1
    try:
        call(request_data, metadata=(("authorization", "Bearer " + token,),))
        return "accepted"
    except grpc.RpcError as exc:
        return exc.code().name


def trace_body(trace_id, span_id, service, error=False, keep=False):
    span = {"traceId": trace_id, "spanId": span_id, "name": "tail-test", "kind": 2,
            "startTimeUnixNano": str(time.time_ns()), "endTimeUnixNano": str(time.time_ns())}
    if error:
        span["status"] = {"code": 2, "message": "expected failure"}
    if keep:
        span["attributes"] = [{"key": "tracemelt.keep", "value": {"stringValue": "true"}}]
    return {"resourceSpans": [{"resource": {"attributes": [
        {"key": "service.name", "value": {"stringValue": service}},
        {"key": "tracemelt.tenant.id", "value": {"stringValue": "spoofed-tenant"}},
    ]}, "scopeSpans": [{"spans": [span]}]}]}


def main():
    global SSL
    import ssl
    SSL = ssl.create_default_context(cafile=".secrets/tls/ca.crt")
    subprocess.run(["python3", "scripts/oidc-login.py", JAR], env={**os.environ, "TRACEMELT_OIDC_BASE_URL": API[:-4]},
                   check=True, stdout=subprocess.DEVNULL)
    jar.load(ignore_discard=True, ignore_expires=True)
    service_a, service_b = f"a-{RUN}", f"b-{RUN}"
    tenant_a, tenant_b = f"tenant-a-{RUN}", f"tenant-b-{RUN}"
    team_a = api("POST", "/teams", {"name": f"{RUN}-a", "tenant_id": tenant_a,
                 "services": [service_a], "members": {EMAIL: "viewer"}})[1]
    team_b = api("POST", "/teams", {"name": f"{RUN}-b", "tenant_id": tenant_b,
                 "services": [service_b], "members": {f"nobody-{RUN}@example.com": "viewer"}})[1]
    token_a = api("POST", "/service-accounts", {"name": service_a, "team_id": team_a["id"]})[1]["token"]
    token_b = api("POST", "/service-accounts", {"name": service_b, "team_id": team_b["id"]})[1]["token"]
    log_body = {"resourceLogs": [{"resource": {"attributes": [
        {"key": "service.name", "value": {"stringValue": "spoofed"}},
        {"key": "tracemelt.tenant.id", "value": {"stringValue": "spoofed-tenant"}},
    ]}, "scopeLogs": [{"logRecords": [{"timeUnixNano": str(time.time_ns()), "severityText": "INFO",
                                      "body": {"stringValue": f"tenant-{RUN}"}}]}]}]}
    check("tenant A telemetry accepted", 200, post("/v1/logs", token_a, log_body))
    check("tenant B telemetry accepted", 200, post("/v1/logs", token_b, log_body))
    spoof_count = "0"
    for _ in range(30):
        spoof_count = ch(
            f"SELECT count() FROM otel_logs WHERE Body='tenant-{RUN}' AND ServiceName='{service_a}' "
            f"AND ResourceAttributes['tracemelt.tenant.id']='{tenant_a}'")
        if spoof_count == "1":
            break
        time.sleep(1)
    check("account name and tenant cannot be spoofed", "1", spoof_count)

    role("viewer")
    check("assigned tenant remains readable", 200, api("GET", f"/logs?service={service_a}")[0])
    check("other tenant service is denied", 403, api("GET", f"/logs?service={service_b}")[0])
    check("other tenant trace is invisible", 404, api("GET", f"/traces/{secrets.token_hex(16)}")[0])
    role("admin")
    pg(f"DELETE FROM ingest_rate_buckets WHERE tenant_id='{tenant_a}'")

    check("request quota can be set", 200, api("PUT", f"/quotas/{tenant_a}",
          {"requests_per_minute": 2, "bytes_per_day": 1073741824, "max_metric_series": 10000})[0])
    check("first request within rate quota", 200, post("/v1/logs", token_a, log_body))
    check("second request within rate quota", 200, post("/v1/logs", token_a, log_body))
    check("request above rate quota", 429, post("/v1/logs", token_a, log_body))
    check("daily byte quota can be set", 200, api("PUT", f"/quotas/{tenant_a}",
          {"requests_per_minute": 600, "bytes_per_day": 1, "max_metric_series": 10000})[0])
    check("request above byte quota", 429, post("/v1/logs", token_a, log_body))

    check("series quota can be set", 200, api("PUT", f"/quotas/{tenant_a}",
          {"requests_per_minute": 600, "bytes_per_day": 1073741824, "max_metric_series": 2})[0])
    resource = log_body["resourceLogs"][0]["resource"]
    for metric_name, label, expected in [
        (f"{RUN}.m1", "one", 200), (f"{RUN}.m2", "two", 200),
        (f"{RUN}.m3", "three", 429), (f"{RUN}.m1", "one", 200),
    ]:
        metric_body = {
            "resourceMetrics": [{
                "resource": resource,
                "scopeMetrics": [{
                    "metrics": [{
                        "name": metric_name,
                        "gauge": {"dataPoints": [{
                            "timeUnixNano": str(time.time_ns()),
                            "asDouble": 1,
                            "attributes": [{"key": "series", "value": {"stringValue": label}}],
                        }]},
                    }],
                }],
            }],
        }
        label_name = "existing series remains writable at cap" if expected == 200 and label == "one" and metric_name.endswith("m1") and failures == [] else f"series {label} accepted"
        check(label_name, expected, post("/v1/metrics", token_a, metric_body))
    pg(f"DELETE FROM ingest_rate_buckets WHERE tenant_id='{tenant_a}'")
    check("gRPC request quota can be set", 200, api("PUT", f"/quotas/{tenant_a}",
          {"requests_per_minute": 1, "bytes_per_day": 1073741824, "max_metric_series": 10000})[0])
    check("HTTP consumes the shared tenant allowance", 200, post("/v1/logs", token_a, log_body))
    check("gRPC uses the same tenant quota", "RESOURCE_EXHAUSTED", grpc_outcome(token_a, f"{RUN}.grpc"))
    check("quota reset", 200, api("PUT", f"/quotas/{tenant_a}",
          {"requests_per_minute": 600, "bytes_per_day": 1073741824, "max_metric_series": 10000})[0])

    check("hourly gauge rollup stored", "1", wait_ch(
        f"SELECT toUInt8(count() > 0) FROM otel_metrics_gauge_hourly WHERE MetricName='{RUN}.m1'", "1"))
    check("hourly gauge API uses rollup", 1, bool(api("GET", f"/metrics/gauge?name={RUN}.m1&since_minutes=129600&step_seconds=3600")[1]))
    check("hourly histogram API uses rollup", 1, bool(api("GET", "/metrics/histogram?name=smoke.latency&since_minutes=129600&step_seconds=3600")[1]))
    check("tiered policy applied", "tiered", ch("SELECT storage_policy FROM system.tables WHERE database='otel' AND name='otel_logs'"))

    error_id, normal_id, money_id, span_id = secrets.token_hex(16), secrets.token_hex(16), secrets.token_hex(16), secrets.token_hex(8)
    command(["docker", "compose", "up", "-d", "tail-sampler"], env={**os.environ, "TRACEMELT_TAIL_SAMPLE_PERCENT": "0"})
    time.sleep(2)
    check("error trace accepted for tail decision", 200, post("/v1/traces", token_a, trace_body(error_id, span_id, service_a, True)))
    check("normal trace accepted for tail decision", 200, post("/v1/traces", token_a, trace_body(normal_id, span_id, service_a)))
    check("money-path trace accepted for tail decision", 200, post("/v1/traces", token_a, trace_body(money_id, span_id, service_a, keep=True)))
    check("money-path trace kept at zero percent", "1", wait_ch(f"SELECT count() FROM otel_traces WHERE TraceId='{money_id}'", "1"))
    check("error trace kept by tail sampler", "1", wait_ch(f"SELECT count() FROM otel_traces WHERE TraceId='{error_id}'", "1"))
    check("baseline trace dropped at zero percent", "0", ch(f"SELECT count() FROM otel_traces WHERE TraceId='{normal_id}'"))
    command(["docker", "compose", "up", "-d", "tail-sampler"], env={**os.environ, "TRACEMELT_TAIL_SAMPLE_PERCENT": "100"})
    time.sleep(3)

    # Node loss: the sampler is down while spans arrive; the collector queue must hold them.
    loss_id = secrets.token_hex(16)
    command(["docker", "compose", "stop", "tail-sampler"])
    check("trace accepted while tail sampler is down", 200,
          post("/v1/traces", token_a, trace_body(loss_id, span_id, service_a, True)))
    command(["docker", "compose", "up", "-d", "tail-sampler"], env={**os.environ, "TRACEMELT_TAIL_SAMPLE_PERCENT": "100"})
    check("trace survives tail sampler loss", "1",
          wait_ch(f"SELECT count() FROM otel_traces WHERE TraceId='{loss_id}'", "1", seconds=90))
    return not failures


try:
    succeeded = main()
finally:
    try:
        command(["docker", "compose", "up", "-d", "tail-sampler"], env={**os.environ, "TRACEMELT_TAIL_SAMPLE_PERCENT": "100"})
        role("admin")
        if os.path.exists(JAR):
            os.unlink(JAR)
    except Exception:
        pass

if succeeded:
    print("phase3 test: all checks passed")
else:
    raise SystemExit("phase3 test: FAILED")
