"""tracemelt query and management API."""

from __future__ import annotations

import csv
import hashlib
import hmac
import io
import json
import logging
import mimetypes
import os
import re
import secrets
import threading
from dataclasses import asdict
from datetime import datetime
from pathlib import Path as FsPath
from typing import Annotated, Any, Literal

import clickhouse_connect
from clickhouse_connect import common
from clickhouse_connect.driver.exceptions import ClickHouseError
from fastapi import APIRouter, Cookie, Depends, FastAPI, Header, HTTPException, Path, Query, Request, Response
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from psycopg import Error as PostgresError

from . import alert_state, alerts, db, fleet, identity

log = logging.getLogger("tracemelt.api")
common.set_setting("autogenerate_session_id", False)
_client = None
_client_lock = threading.Lock()


def get_client():
    global _client
    if _client is None:
        with _client_lock:
            if _client is None:
                _client = clickhouse_connect.get_client(
                    host=os.environ["TRACEMELT_CLICKHOUSE_HOST"],
                    port=int(os.environ.get("TRACEMELT_CLICKHOUSE_HTTP_PORT", "8123")),
                    username=os.environ["TRACEMELT_CLICKHOUSE_READER_USER"],
                    password=os.environ["TRACEMELT_CLICKHOUSE_READER_PASSWORD"],
                    database=os.environ["TRACEMELT_CLICKHOUSE_DB"],
                    connect_timeout=5,
                    send_receive_timeout=15,
                )
    return _client


SESSION_COOKIE = "tracemelt_session"
SESSION_SECONDS = 12 * 3600


def _session_value() -> str:
    key = os.environ["TRACEMELT_API_TOKEN"].encode()
    return hmac.new(key, b"tracemelt-session-v1", hashlib.sha256).hexdigest()


def _same(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


def require_token(authorization: Annotated[str | None, Header()] = None,
                  tracemelt_session: Annotated[str | None, Cookie()] = None,
                  x_tracemelt_proxy_auth: Annotated[str | None, Header()] = None,
                  x_forwarded_email: Annotated[str | None, Header()] = None) -> identity.Identity:
    if os.environ.get("TRACEMELT_OIDC_PROXY") == "1":
        if x_forwarded_email and len(x_forwarded_email) <= 320 and x_tracemelt_proxy_auth and \
                _same(x_tracemelt_proxy_auth, os.environ["TRACEMELT_OIDC_PROXY_SECRET"]):
            return identity.for_email(x_forwarded_email)
    elif authorization and authorization.startswith("Bearer ") and \
            _same(authorization[len("Bearer "):], os.environ["TRACEMELT_API_TOKEN"]):
        return identity.local_admin()
    elif tracemelt_session and _same(tracemelt_session, _session_value()):
        return identity.local_admin()
    raise HTTPException(status_code=401, detail="missing or invalid authentication",
                        headers={"WWW-Authenticate": "Bearer"})


def require_role(role: str):
    def dependency(user: Annotated[identity.Identity, Depends(require_token)]) -> identity.Identity:
        if not user.can(role):
            raise HTTPException(status_code=403, detail=f"{role} role required")
        return user
    return dependency


CurrentUser = Annotated[identity.Identity, Depends(require_token)]
Operator = Annotated[identity.Identity, Depends(require_role("operator"))]
Admin = Annotated[identity.Identity, Depends(require_role("admin"))]

_LIMIT_CODES = {
    "Code: 159": (504, "query exceeded the time limit"),
    "Code: 241": (422, "query exceeded the memory limit"),
    "Code: 396": (422, "query exceeded the result row limit"),
}


def run(sql: str, parameters: dict[str, Any]) -> list[dict[str, Any]]:
    try:
        result = get_client().query(sql, parameters=parameters)
    except ClickHouseError as exc:
        text = str(exc)
        for code, (status, detail) in _LIMIT_CODES.items():
            if code in text:
                raise HTTPException(status_code=status, detail=detail) from exc
        log.error("clickhouse query failed: %s", text[:500])
        raise HTTPException(status_code=502, detail="storage query failed") from exc
    except Exception as exc:
        global _client
        _client = None
        log.error("clickhouse unreachable: %s", str(exc)[:500])
        raise HTTPException(status_code=503, detail="storage unavailable") from exc
    return [dict(zip(result.column_names, row)) for row in result.result_rows]


Since = Annotated[int, Query(ge=1, le=129600, description="Look back this many minutes (max 90 days).")]
Limit = Annotated[int, Query(ge=1, le=1000)]
Service = Annotated[str | None, Query(max_length=200)]
TraceId = Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")]
TraceIdQuery = Annotated[str | None, Query(pattern=r"^[0-9a-f]{32}$")]

_IS_ERROR = "lower(StatusCode) IN ('error', 'status_code_error')"
_SCOPE = """(
    ({scoped:UInt8} = 0 OR has({allowed:Array(String)}, ServiceName))
    AND ({tenant_scoped:UInt8} = 0 OR has({tenants:Array(String)},
        coalesce(nullIf(ResourceAttributes['tracemelt.tenant.id'], ''), 'default')))
)"""

app = FastAPI(title="tracemelt query API", version="0.0.0", docs_url=None, redoc_url=None, openapi_url=None)
api = APIRouter(prefix="/api", dependencies=[Depends(require_token)])


@app.exception_handler(PostgresError)
def postgres_unavailable(request: Request, exc: PostgresError):
    log.error("Postgres request failed: %s", str(exc)[:500])
    return JSONResponse(status_code=503, content={"detail": "application state unavailable"})


def scope(user: identity.Identity, service: str | None = None) -> dict[str, Any]:
    if service and user.restricted and service not in user.services:
        raise HTTPException(status_code=403, detail="service is outside your teams")
    return {"scoped": int(user.restricted), "allowed": user.services,
            "tenant_scoped": int(user.tenant_scoped), "tenants": user.tenants}


@app.get("/api/auth-mode")
def auth_mode() -> dict[str, bool]:
    return {"oidc": os.environ.get("TRACEMELT_OIDC_PROXY") == "1"}


@app.get("/api/health")
def health() -> dict[str, str]:
    try:
        get_client().query("SELECT 1")
        if not db.healthy():
            raise RuntimeError("Postgres unavailable")
    except Exception as exc:
        global _client
        _client = None
        raise HTTPException(status_code=503, detail="storage unavailable") from exc
    return {"status": "ok"}


class SignIn(BaseModel):
    token: str = Field(min_length=1, max_length=512)


@app.post("/api/session", status_code=204)
def sign_in(body: SignIn, response: Response) -> None:
    if os.environ.get("TRACEMELT_OIDC_PROXY") == "1":
        raise HTTPException(status_code=410, detail="token sign-in is disabled; use OIDC")
    if not _same(body.token, os.environ["TRACEMELT_API_TOKEN"]):
        raise HTTPException(status_code=401, detail="invalid token")
    response.set_cookie(SESSION_COOKIE, _session_value(), max_age=SESSION_SECONDS, path="/",
                        httponly=True, samesite="strict",
                        secure=os.environ.get("TRACEMELT_COOKIE_SECURE") == "1")


@app.delete("/api/session", status_code=204)
def sign_out(response: Response) -> None:
    if os.environ.get("TRACEMELT_OIDC_PROXY") == "1":
        raise HTTPException(status_code=410, detail="token sign-out is disabled; use OIDC")
    response.delete_cookie(SESSION_COOKIE, path="/")


@api.get("/session")
def session(user: CurrentUser) -> dict[str, Any]:
    return {"signed_in": True, "email": user.email, "role": user.role, "teams": user.teams}


@api.get("/services")
def services(user: CurrentUser, since_minutes: Since = 60) -> list[dict[str, Any]]:
    parameters = {"since": since_minutes, **scope(user)}
    return run(
        f"""
        SELECT ServiceName AS service, count() AS spans, countIf({_IS_ERROR}) AS error_spans
        FROM otel_traces
        WHERE Timestamp >= now() - toIntervalMinute({{since:UInt32}}) AND {_SCOPE}
        GROUP BY ServiceName ORDER BY spans DESC LIMIT 500
        """, parameters,
    )


@api.get("/traces")
def traces(user: CurrentUser, since_minutes: Since = 60, limit: Limit = 50, service: Service = None,
           errors_only: bool = False) -> list[dict[str, Any]]:
    parameters = {"since": since_minutes, "service": service or "", "errors_only": int(errors_only),
                  "limit": limit, **scope(user, service)}
    return run(
        f"""
        SELECT TraceId AS trace_id,
               min(Timestamp) AS started_at,
               max(Duration) AS duration_ns,
               count() AS spans,
               countIf({_IS_ERROR}) AS error_spans,
               argMin(SpanName, Timestamp) AS first_span,
               argMin(ServiceName, Timestamp) AS first_service
        FROM otel_traces
        WHERE Timestamp >= now() - toIntervalMinute({{since:UInt32}}) AND {_SCOPE}
          AND ({{service:String}} = '' OR TraceId IN (
                SELECT TraceId FROM otel_traces
                WHERE Timestamp >= now() - toIntervalMinute({{since:UInt32}}) AND ServiceName = {{service:String}}
                  AND {_SCOPE}))
        GROUP BY TraceId
        HAVING {{errors_only:UInt8}} = 0 OR error_spans > 0
        ORDER BY started_at DESC LIMIT {{limit:UInt32}}
        """, parameters,
    )


@api.get("/traces/{trace_id}")
def trace(trace_id: TraceId, user: CurrentUser) -> list[dict[str, Any]]:
    spans = run(
        f"""
        SELECT SpanId AS span_id, ParentSpanId AS parent_span_id, SpanName AS name,
               ServiceName AS service, SpanKind AS kind, Timestamp AS started_at,
               Duration AS duration_ns, StatusCode AS status_code, StatusMessage AS status_message,
               {_IS_ERROR} AS is_error, SpanAttributes AS attributes
        FROM otel_traces
        WHERE TraceId = {{trace_id:String}} AND {_SCOPE}
        ORDER BY Timestamp LIMIT 5000
        """,
        {"trace_id": trace_id, **scope(user)},
    )
    if not spans:
        raise HTTPException(status_code=404, detail="trace not found")
    return spans


def _logs(user: identity.Identity, events_only: bool, since: int, limit: int, service: str | None,
          q: str | None, trace_id: str | None, event_name: str | None) -> list[dict[str, Any]]:
    return run(
        f"""
        SELECT Timestamp AS timestamp, ServiceName AS service, SeverityText AS severity,
               Body AS body, TraceId AS trace_id, SpanId AS span_id, LogAttributes AS attributes
        FROM otel_logs
        WHERE Timestamp >= now() - toIntervalMinute({{since:UInt32}}) AND {_SCOPE}
          AND ({{service:String}} = '' OR ServiceName = {{service:String}})
          AND ({{q:String}} = '' OR positionCaseInsensitive(Body, {{q:String}}) > 0)
          AND ({{trace_id:String}} = '' OR TraceId = {{trace_id:String}})
          AND ({{events_only:UInt8}} = 0 OR LogAttributes['tracemelt.event'] = 'true')
          AND ({{event_name:String}} = '' OR LogAttributes['event.name'] = {{event_name:String}})
        ORDER BY Timestamp DESC LIMIT {{limit:UInt32}}
        """,
        {"since": since, "service": service or "", "q": q or "", "trace_id": trace_id or "",
         "events_only": int(events_only), "event_name": event_name or "", "limit": limit,
         **scope(user, service)},
    )


@api.get("/logs")
def logs(user: CurrentUser, since_minutes: Since = 60, limit: Limit = 100, service: Service = None,
         q: Annotated[str | None, Query(max_length=200)] = None, trace_id: TraceIdQuery = None) -> list[dict[str, Any]]:
    return _logs(user, False, since_minutes, limit, service, q, trace_id, None)


@api.get("/events")
def events(user: CurrentUser, since_minutes: Since = 60, limit: Limit = 100, service: Service = None,
           name: Annotated[str | None, Query(max_length=200)] = None) -> list[dict[str, Any]]:
    return _logs(user, True, since_minutes, limit, service, None, None, name)


def _pg_scope(user: identity.Identity) -> tuple[bool, list[str], bool, list[str]]:
    return user.restricted, user.services, user.tenant_scoped, user.tenants


@api.get("/alerts")
def alert_events(user: CurrentUser, since_minutes: Since = 1440, limit: Limit = 200,
                 rule: Annotated[str | None, Query(max_length=64)] = None) -> list[dict[str, Any]]:
    restricted, services, tenant_scoped, tenants = _pg_scope(user)
    return db.rows("""
        SELECT e.id, e.created_at AS timestamp, e.kind, e.rule_name AS rule, e.series_key,
               e.labels, e.value, e.outcome, e.detail
        FROM alert_events e LEFT JOIN rules r ON r.id = e.rule_id
        WHERE e.created_at >= now() - (%s || ' minutes')::interval
          AND (%s = '' OR e.rule_name = %s)
          AND (%s = false OR COALESCE(r.config->>'service', e.labels->>'service', '') = ANY(%s))
          AND (%s = false OR COALESCE(r.config->>'tenant', 'default') = ANY(%s))
        ORDER BY e.created_at DESC LIMIT %s
    """, (since_minutes, rule or "", rule or "", restricted, services, tenant_scoped, tenants, limit))


@api.get("/alert-states")
def alert_states(user: CurrentUser) -> list[dict[str, Any]]:
    restricted, services, tenant_scoped, tenants = _pg_scope(user)
    return db.rows("""
        SELECT s.rule_id, r.name AS rule, s.series_key, s.labels, s.status, s.value,
               s.first_fired_at, s.last_fired_at, s.last_evaluated_at, s.detail, r.version
        FROM alert_states s JOIN rules r ON r.id = s.rule_id
        WHERE (%s = false OR COALESCE(r.config->>'service', s.labels->>'service', '') = ANY(%s))
          AND (%s = false OR COALESCE(r.config->>'tenant', 'default') = ANY(%s))
        ORDER BY s.status, r.name, s.series_key
    """, (restricted, services, tenant_scoped, tenants))


@api.get("/metrics")
def metrics(user: CurrentUser, since_minutes: Since = 60) -> list[dict[str, Any]]:
    return run(
        f"""
        SELECT name, any(type) AS type, max(chartable) AS chartable, sum(points) AS points FROM (
            SELECT MetricName AS name, 'gauge' AS type, 1 AS chartable, count() AS points
            FROM otel_metrics_gauge WHERE TimeUnix >= now() - toIntervalMinute({{since:UInt32}}) AND {_SCOPE}
            GROUP BY MetricName
            UNION ALL
            SELECT MetricName AS name, 'sum' AS type, 0 AS chartable, count() AS points
            FROM otel_metrics_sum WHERE TimeUnix >= now() - toIntervalMinute({{since:UInt32}}) AND {_SCOPE}
            GROUP BY MetricName
            UNION ALL
            SELECT MetricName AS name, 'histogram' AS type, 1 AS chartable, count() AS points
            FROM otel_metrics_histogram WHERE TimeUnix >= now() - toIntervalMinute({{since:UInt32}}) AND {_SCOPE}
            GROUP BY MetricName
            UNION ALL
            SELECT MetricName AS name, 'gauge' AS type, 1 AS chartable, sum(ValueCount) AS points
            FROM otel_metrics_gauge_hourly WHERE Timestamp >= now() - toIntervalMinute({{since:UInt32}}) AND {_SCOPE}
            GROUP BY MetricName
            UNION ALL
            SELECT MetricName AS name, 'histogram' AS type, 1 AS chartable, sum(Count) AS points
            FROM otel_metrics_histogram_hourly WHERE Timestamp >= now() - toIntervalMinute({{since:UInt32}}) AND {_SCOPE}
            GROUP BY MetricName
        ) GROUP BY name ORDER BY name LIMIT 2000
        """,
        {"since": since_minutes, **scope(user)},
    )


@api.get("/metrics/gauge")
def gauge_series(user: CurrentUser, name: Annotated[str, Query(min_length=1, max_length=255)],
                 since_minutes: Since = 60,
                 step_seconds: Annotated[int, Query(ge=10, le=86400)] = 60,
                 service: Service = None) -> list[dict[str, Any]]:
    rollup = since_minutes > 10080 or step_seconds >= 3600
    effective_step = max(step_seconds, 3600) if rollup else step_seconds
    if since_minutes * 60 // effective_step > 1500:
        raise HTTPException(status_code=422, detail="too many buckets: raise step_seconds or lower since_minutes")
    if rollup:
        sql = f"""
            SELECT Timestamp AS bucket, ServiceName AS service,
                   sum(ValueSum) / sum(ValueCount) AS avg, min(MinValue) AS min, max(MaxValue) AS max
            FROM otel_metrics_gauge_hourly
            WHERE MetricName = {{name:String}}
              AND Timestamp >= now() - toIntervalMinute({{since:UInt32}}) AND {_SCOPE}
              AND ({{service:String}} = '' OR ServiceName = {{service:String}})
            GROUP BY bucket, service ORDER BY bucket, service LIMIT 10000
        """
    else:
        sql = f"""
            SELECT toStartOfInterval(TimeUnix, toIntervalSecond({{step:UInt32}})) AS bucket,
                   ServiceName AS service, avg(Value) AS avg, min(Value) AS min, max(Value) AS max
            FROM otel_metrics_gauge
            WHERE MetricName = {{name:String}}
              AND TimeUnix >= now() - toIntervalMinute({{since:UInt32}}) AND {_SCOPE}
              AND ({{service:String}} = '' OR ServiceName = {{service:String}})
            GROUP BY bucket, service ORDER BY bucket, service LIMIT 10000
        """
    return run(sql, {"name": name, "since": since_minutes, "step": step_seconds, "service": service or "",
                     **scope(user, service)})


@api.get("/metrics/histogram")
def histogram_series(user: CurrentUser, name: Annotated[str, Query(min_length=1, max_length=255)],
                     since_minutes: Since = 60,
                     step_seconds: Annotated[int, Query(ge=10, le=86400)] = 60,
                     service: Service = None) -> list[dict[str, Any]]:
    rollup = since_minutes > 10080 or step_seconds >= 3600
    effective_step = max(step_seconds, 3600) if rollup else step_seconds
    if since_minutes * 60 // effective_step > 1500:
        raise HTTPException(status_code=422, detail="too many buckets: raise step_seconds or lower since_minutes")
    if rollup:
        sql = f"""
            SELECT Timestamp AS bucket, ServiceName AS service, ExplicitBounds AS bounds,
                   BucketCounts AS counts, Count AS count, Sum AS sum
            FROM otel_metrics_histogram_hourly
            WHERE MetricName = {{name:String}}
              AND Timestamp >= now() - toIntervalMinute({{since:UInt32}}) AND {_SCOPE}
              AND ({{service:String}} = '' OR ServiceName = {{service:String}})
            ORDER BY bucket, service LIMIT 10000
        """
    else:
        sql = f"""
            SELECT toStartOfInterval(TimeUnix, toIntervalSecond({{step:UInt32}})) AS bucket,
                   ServiceName AS service, ExplicitBounds AS bounds, BucketCounts AS counts,
                   Count AS count, Sum AS sum
            FROM otel_metrics_histogram
            WHERE MetricName = {{name:String}}
              AND TimeUnix >= now() - toIntervalMinute({{since:UInt32}}) AND {_SCOPE}
              AND ({{service:String}} = '' OR ServiceName = {{service:String}})
            ORDER BY bucket, service LIMIT 10000
        """
    raw = run(sql, {"name": name, "since": since_minutes, "step": step_seconds, "service": service or "",
                    **scope(user, service)})
    grouped: dict[tuple[Any, str], dict[str, Any]] = {}
    for item in raw:
        key = (item["bucket"], item["service"])
        bounds = [float(value) for value in item["bounds"]]
        counts = [float(value) for value in item["counts"]]
        if len(counts) != len(bounds) + 1:
            raise HTTPException(status_code=422, detail="histogram has inconsistent bucket counts")
        aggregate = grouped.setdefault(key, {"bounds": bounds, "counts": [0.0] * len(counts), "sum": 0.0, "count": 0})
        if aggregate["bounds"] != bounds:
            raise HTTPException(status_code=422, detail="histogram buckets changed within a time bucket")
        aggregate["counts"] = [a + b for a, b in zip(aggregate["counts"], counts)]
        aggregate["sum"] += float(item["sum"])
        aggregate["count"] += int(item["count"])
    result = []
    for (bucket, service_name), item in grouped.items():
        count = item["count"]
        result.append({
            "bucket": bucket, "service": service_name,
            "avg": item["sum"] / count if count else 0.0,
            "p50": alerts._histogram_quantile(item["bounds"], item["counts"], 0.50),
            "p90": alerts._histogram_quantile(item["bounds"], item["counts"], 0.90),
            "p95": alerts._histogram_quantile(item["bounds"], item["counts"], 0.95),
            "p99": alerts._histogram_quantile(item["bounds"], item["counts"], 0.99),
            "count": count,
        })
    return sorted(result, key=lambda item: (item["bucket"], item["service"]))


class RoleInput(BaseModel):
    role: Literal["viewer", "operator", "admin"]


@api.get("/users")
def users(user: Admin) -> list[dict[str, Any]]:
    return db.rows("SELECT email, role, created_at, updated_at FROM users ORDER BY email")


@api.put("/users/{email}")
def set_user_role(email: str, body: RoleInput, user: Admin) -> dict[str, Any]:
    email = email.lower()
    if len(email) > 320 or "@" not in email:
        raise HTTPException(status_code=422, detail="valid email required")
    with db.transaction() as conn:
        if body.role != "admin":
            current = conn.execute("SELECT role FROM users WHERE email = %s", (email,)).fetchone()
            if current and current[0] == "admin" and conn.execute(
                    "SELECT count(*) FROM users WHERE role = 'admin'").fetchone()[0] == 1:
                raise HTTPException(status_code=409, detail="cannot demote the last admin")
        conn.execute("""
            INSERT INTO users(email, role) VALUES (%s, %s)
            ON CONFLICT (email) DO UPDATE SET role = EXCLUDED.role, updated_at = now()
        """, (email, body.role))
        db.audit(conn, user.email, "set_role", "user", email, {"role": body.role})
    return {"email": email, "role": body.role}


class TeamInput(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=500)
    tenant_id: str = Field(default="", pattern=r"^$|^[a-z0-9][a-z0-9._-]{0,63}$")
    services: list[str] = Field(default_factory=list, max_length=500)
    members: dict[str, Literal["viewer", "operator"]] = Field(default_factory=dict, max_length=500)


def _team(team_id: str) -> dict[str, Any]:
    team = db.row("SELECT id, name, description, tenant_id, created_at, updated_at FROM teams WHERE id = %s", (team_id,))
    if not team:
        raise HTTPException(status_code=404, detail="team not found")
    team["services"] = [r["service"] for r in db.rows(
        "SELECT service FROM team_services WHERE team_id = %s ORDER BY service", (team_id,))]
    team["members"] = db.rows(
        "SELECT email, role FROM team_members WHERE team_id = %s ORDER BY email", (team_id,))
    return team


def _validate_team(body: TeamInput) -> None:
    if any(not service or len(service) > 200 for service in body.services):
        raise HTTPException(status_code=422, detail="team service names must be 1 to 200 characters")
    if any(len(email) > 320 or "@" not in email for email in body.members):
        raise HTTPException(status_code=422, detail="team members must have valid email addresses")


@api.get("/teams")
def teams(user: Admin) -> list[dict[str, Any]]:
    return [_team(item["id"]) for item in db.rows("SELECT id FROM teams ORDER BY name")]


@api.post("/teams", status_code=201)
def create_team(body: TeamInput, user: Admin) -> dict[str, Any]:
    _validate_team(body)
    team_id = "team_" + secrets.token_hex(12)
    _write_team(team_id, body, user, "create")
    return _team(team_id)


@api.put("/teams/{team_id}")
def update_team(team_id: str, body: TeamInput, user: Admin) -> dict[str, Any]:
    _validate_team(body)
    if not db.row("SELECT id FROM teams WHERE id = %s", (team_id,)):
        raise HTTPException(status_code=404, detail="team not found")
    _write_team(team_id, body, user, "update")
    return _team(team_id)


def _write_team(team_id: str, body: TeamInput, user: identity.Identity, action: str) -> None:
    with db.transaction() as conn:
        current = conn.execute("SELECT tenant_id FROM teams WHERE id = %s", (team_id,)).fetchone()
        tenant_id = body.tenant_id or (current[0] if current else "tenant_" + team_id)
        conn.execute("""
            INSERT INTO teams(id, name, description, tenant_id) VALUES (%s, %s, %s, %s)
            ON CONFLICT (id) DO UPDATE SET name = EXCLUDED.name, description = EXCLUDED.description,
                tenant_id = EXCLUDED.tenant_id, updated_at = now()
        """, (team_id, body.name, body.description, tenant_id))
        conn.execute("INSERT INTO tenant_quotas(tenant_id) VALUES (%s) ON CONFLICT DO NOTHING", (tenant_id,))
        conn.execute("DELETE FROM team_members WHERE team_id = %s", (team_id,))
        conn.execute("DELETE FROM team_services WHERE team_id = %s", (team_id,))
        for email, role in body.members.items():
            email = email.lower()
            conn.execute("INSERT INTO users(email) VALUES (%s) ON CONFLICT (email) DO NOTHING", (email,))
            conn.execute("INSERT INTO team_members(team_id, email, role) VALUES (%s, %s, %s)", (team_id, email, role))
        for service in body.services:
            conn.execute("INSERT INTO team_services(team_id, service) VALUES (%s, %s)", (team_id, service))
        db.audit(conn, user.email, action, "team", team_id,
                 {"name": body.name, "tenant_id": tenant_id, "services": body.services, "members": body.members})


@api.delete("/teams/{team_id}", status_code=204)
def delete_team(team_id: str, user: Admin) -> None:
    with db.transaction() as conn:
        if conn.execute("DELETE FROM teams WHERE id = %s", (team_id,)).rowcount == 0:
            raise HTTPException(status_code=404, detail="team not found")
        db.audit(conn, user.email, "delete", "team", team_id)


class ServiceAccountInput(BaseModel):
    name: str = Field(pattern=r"^[a-z0-9][a-z0-9._-]{0,63}$")
    team_id: str | None = None


@api.get("/service-accounts")
def service_accounts(user: Admin) -> list[dict[str, Any]]:
    return db.rows("""
        SELECT s.id, s.name, s.team_id, t.name AS team, s.enabled, s.created_at, s.updated_at, s.last_used_at
        FROM service_accounts s LEFT JOIN teams t ON t.id = s.team_id ORDER BY s.name
    """)


def _service_account(account_id: str) -> dict[str, Any]:
    account = db.row("""
        SELECT id, name, team_id, enabled, created_at, updated_at, last_used_at
        FROM service_accounts WHERE id = %s
    """, (account_id,))
    if not account:
        raise HTTPException(status_code=404, detail="service account not found")
    return account


def _check_team(team_id: str | None) -> None:
    if team_id and not db.row("SELECT id FROM teams WHERE id = %s", (team_id,)):
        raise HTTPException(status_code=422, detail="team does not exist")


@api.post("/service-accounts", status_code=201)
def create_service_account(body: ServiceAccountInput, user: Admin) -> dict[str, Any]:
    _check_team(body.team_id)
    account_id, token = "sa_" + secrets.token_hex(12), secrets.token_hex(32)
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO service_accounts(id, name, team_id, token_hash) VALUES (%s, %s, %s, %s)",
            (account_id, body.name, body.team_id, db.token_hash(token)),
        )
        db.audit(conn, user.email, "create", "service_account", account_id, {"name": body.name, "team_id": body.team_id})
    return {**_service_account(account_id), "token": token}


@api.post("/service-accounts/{account_id}/rotate")
def rotate_service_account(account_id: str, user: Admin) -> dict[str, Any]:
    _service_account(account_id)
    token = secrets.token_hex(32)
    with db.transaction() as conn:
        conn.execute("UPDATE service_accounts SET token_hash = %s, updated_at = now() WHERE id = %s",
                     (db.token_hash(token), account_id))
        db.audit(conn, user.email, "rotate", "service_account", account_id)
    return {**_service_account(account_id), "token": token}


@api.delete("/service-accounts/{account_id}", status_code=204)
def disable_service_account(account_id: str, user: Admin) -> None:
    _service_account(account_id)
    with db.transaction() as conn:
        conn.execute("UPDATE service_accounts SET enabled = false, updated_at = now() WHERE id = %s", (account_id,))
        db.audit(conn, user.email, "disable", "service_account", account_id)


def _rule_record(item: dict[str, Any]) -> dict[str, Any]:
    return {**item, "config": item["config"]}


def _assign_rule_tenant(user: identity.Identity, body: dict[str, Any]) -> dict[str, Any]:
    if not user.tenant_scoped:
        return body
    tenant = body.get("tenant") or (user.tenants[0] if len(user.tenants) == 1 else "")
    if tenant not in user.tenants:
        raise HTTPException(status_code=403, detail="rule tenant is outside your teams")
    return {**body, "tenant": tenant}


def _check_rule_tenant(user: identity.Identity, rule_id: str) -> None:
    rule = db.row("SELECT config->>'tenant' AS tenant FROM rules WHERE id = %s", (rule_id,))
    if not rule:
        raise HTTPException(status_code=404, detail="rule not found")
    if user.tenant_scoped and rule["tenant"] not in user.tenants:
        raise HTTPException(status_code=403, detail="rule tenant is outside your teams")


@api.get("/rules")
def list_rules(user: Operator) -> list[dict[str, Any]]:
    return [_rule_record(item) for item in db.rows("""
        SELECT id, name, enabled, config, version, created_by, created_at, updated_at FROM rules
        WHERE (%s = false OR COALESCE(config->>'tenant', 'default') = ANY(%s)) ORDER BY name
    """, (user.tenant_scoped, user.tenants))]


@api.post("/rules", status_code=201)
def create_rule(body: dict[str, Any], user: Operator) -> dict[str, Any]:
    try:
        rule = alerts.validate_rule(_assign_rule_tenant(user, body))
    except alerts.RuleError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    rule_id = "rule_" + secrets.token_hex(12)
    with db.transaction() as conn:
        conn.execute("INSERT INTO rules(id, name, config, created_by) VALUES (%s, %s, %s, %s)",
                     (rule_id, rule.name, json.dumps(asdict(rule)), user.email))
        db.audit(conn, user.email, "create", "rule", rule_id, asdict(rule))
    return db.row("SELECT id, name, enabled, config, version, created_by, created_at, updated_at FROM rules WHERE id = %s", (rule_id,))


@api.put("/rules/{rule_id}")
def update_rule(rule_id: str, body: dict[str, Any], user: Operator) -> dict[str, Any]:
    _check_rule_tenant(user, rule_id)
    try:
        rule = alerts.validate_rule(_assign_rule_tenant(user, body))
    except alerts.RuleError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    with db.transaction() as conn:
        updated = conn.execute("""
            UPDATE rules SET name = %s, config = %s, version = version + 1, updated_at = now()
            WHERE id = %s
        """, (rule.name, json.dumps(asdict(rule)), rule_id))
        if updated.rowcount == 0:
            raise HTTPException(status_code=404, detail="rule not found")
        conn.execute("DELETE FROM alert_states WHERE rule_id = %s", (rule_id,))
        db.audit(conn, user.email, "update", "rule", rule_id, asdict(rule))
    return db.row("SELECT id, name, enabled, config, version, created_by, created_at, updated_at FROM rules WHERE id = %s", (rule_id,))


class EnabledInput(BaseModel):
    enabled: bool


@api.patch("/rules/{rule_id}")
def set_rule_enabled(rule_id: str, body: EnabledInput, user: Operator) -> dict[str, Any]:
    _check_rule_tenant(user, rule_id)
    with db.transaction() as conn:
        if conn.execute("UPDATE rules SET enabled = %s, updated_at = now() WHERE id = %s",
                        (body.enabled, rule_id)).rowcount == 0:
            raise HTTPException(status_code=404, detail="rule not found")
        db.audit(conn, user.email, "enable" if body.enabled else "disable", "rule", rule_id)
    return db.row("SELECT id, name, enabled, config, version, created_by, created_at, updated_at FROM rules WHERE id = %s", (rule_id,))


@api.delete("/rules/{rule_id}", status_code=204)
def delete_rule(rule_id: str, user: Operator) -> None:
    _check_rule_tenant(user, rule_id)
    with db.transaction() as conn:
        if conn.execute("DELETE FROM rules WHERE id = %s", (rule_id,)).rowcount == 0:
            raise HTTPException(status_code=404, detail="rule not found")
        db.audit(conn, user.email, "delete", "rule", rule_id)


class SilenceInput(BaseModel):
    rule_id: str | None = None
    series_key: str | None = Field(default=None, max_length=1000)
    service: str | None = Field(default=None, max_length=200)
    tenant_id: str | None = Field(default=None, max_length=64)
    starts_at: datetime
    ends_at: datetime
    comment: str = Field(default="", max_length=500)


@api.get("/silences")
def list_silences(user: Operator) -> list[dict[str, Any]]:
    return db.rows("""
        SELECT s.*, r.name AS rule FROM silences s LEFT JOIN rules r ON r.id = s.rule_id
        WHERE (%s = false OR COALESCE(s.tenant_id, r.config->>'tenant', 'default') = ANY(%s))
          AND (%s = false OR COALESCE(s.service, r.config->>'service', '') = ANY(%s))
        ORDER BY s.ends_at DESC LIMIT 1000
    """, (user.tenant_scoped, user.tenants, user.restricted, user.services))


@api.post("/silences", status_code=201)
def create_silence(body: SilenceInput, user: Operator) -> dict[str, Any]:
    if body.ends_at <= body.starts_at:
        raise HTTPException(status_code=422, detail="ends_at must be after starts_at")
    tenant_id = body.tenant_id
    if body.rule_id:
        _check_rule_tenant(user, body.rule_id)
        rule = db.row("SELECT config->>'tenant' AS tenant FROM rules WHERE id = %s", (body.rule_id,))
        tenant_id = tenant_id or rule["tenant"]
    if user.tenant_scoped:
        tenant_id = tenant_id or (user.tenants[0] if len(user.tenants) == 1 else "")
        if tenant_id not in user.tenants:
            raise HTTPException(status_code=403, detail="silence tenant is outside your teams")
        if body.service and user.restricted and body.service not in user.services:
            raise HTTPException(status_code=403, detail="silence service is outside your teams")
    silence_id = "silence_" + secrets.token_hex(12)
    with db.transaction() as conn:
        conn.execute("""
            INSERT INTO silences(id, rule_id, series_key, service, tenant_id, starts_at, ends_at, comment, created_by)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, (silence_id, body.rule_id, body.series_key, body.service, tenant_id, body.starts_at,
              body.ends_at, body.comment, user.email))
        db.audit(conn, user.email, "create", "silence", silence_id, body.model_dump(mode="json"))
    return db.row("SELECT * FROM silences WHERE id = %s", (silence_id,))


@api.delete("/silences/{silence_id}", status_code=204)
def delete_silence(silence_id: str, user: Operator) -> None:
    silence = db.row("SELECT tenant_id, service FROM silences WHERE id = %s", (silence_id,))
    if not silence:
        raise HTTPException(status_code=404, detail="silence not found")
    if user.tenant_scoped and silence["tenant_id"] not in user.tenants:
        raise HTTPException(status_code=403, detail="silence tenant is outside your teams")
    if user.restricted and silence["service"] and silence["service"] not in user.services:
        raise HTTPException(status_code=403, detail="silence service is outside your teams")
    with db.transaction() as conn:
        conn.execute("DELETE FROM silences WHERE id = %s", (silence_id,))
        db.audit(conn, user.email, "delete", "silence", silence_id)


@api.get("/outbox")
def outbox(user: Operator, status: Literal["pending", "delivered", "blocked"] | None = None) -> list[dict[str, Any]]:
    return db.rows("""
        SELECT o.id, o.event_id, o.destination, o.status, o.attempts, o.next_attempt_at,
               o.last_error, o.created_at, o.delivered_at
        FROM outbox o JOIN alert_events e ON e.id = o.event_id LEFT JOIN rules r ON r.id = e.rule_id
        WHERE (%s = '' OR o.status = %s)
          AND (%s = false OR COALESCE(r.config->>'tenant', 'default') = ANY(%s))
        ORDER BY o.created_at DESC LIMIT 1000
    """, (status or "", status or "", user.tenant_scoped, user.tenants))


class QuotaInput(BaseModel):
    requests_per_minute: int = Field(ge=0, le=1000000)
    bytes_per_day: int = Field(ge=0, le=1099511627776)
    max_metric_series: int = Field(ge=0, le=100000000)


@api.get("/quotas")
def quotas(user: Admin) -> list[dict[str, Any]]:
    return db.rows("""
        SELECT q.*, COALESCE(r.requests, 0) AS requests_this_minute,
               COALESCE(d.bytes, 0) AS bytes_today,
               (SELECT count(*) FROM tenant_metric_series s
                WHERE s.tenant_id = q.tenant_id AND s.last_seen >= now() - interval '24 hours') AS active_series
        FROM tenant_quotas q
        LEFT JOIN ingest_rate_buckets r ON r.tenant_id = q.tenant_id AND r.window_start = date_trunc('minute', now())
        LEFT JOIN ingest_daily_usage d ON d.tenant_id = q.tenant_id AND d.day = CURRENT_DATE
        ORDER BY q.tenant_id
    """)


@api.put("/quotas/{tenant_id}")
def set_quota(tenant_id: str, body: QuotaInput, user: Admin) -> dict[str, Any]:
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", tenant_id):
        raise HTTPException(status_code=422, detail="invalid tenant id")
    with db.transaction() as conn:
        conn.execute("""
            INSERT INTO tenant_quotas(tenant_id, requests_per_minute, bytes_per_day, max_metric_series)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (tenant_id) DO UPDATE SET requests_per_minute = EXCLUDED.requests_per_minute,
                bytes_per_day = EXCLUDED.bytes_per_day, max_metric_series = EXCLUDED.max_metric_series,
                updated_at = now()
        """, (tenant_id, body.requests_per_minute, body.bytes_per_day, body.max_metric_series))
        db.audit(conn, user.email, "set_quota", "tenant", tenant_id, body.model_dump())
    return {"tenant_id": tenant_id, **body.model_dump()}


@api.get("/audit")
def audit_log(user: Admin, limit: Limit = 200) -> list[dict[str, Any]]:
    return db.rows("""
        SELECT id, actor, action, resource_type, resource_id, detail, created_at
        FROM audit_log ORDER BY created_at DESC LIMIT %s
    """, (limit,))


@api.get("/audit/verify")
def audit_verify(user: Admin) -> dict[str, Any]:
    result = db.verify_audit_chain()
    start = db.row("SELECT started_at, backfilled_through_id FROM audit_chain_start")
    return {**result, "chain_started_at": start and start["started_at"],
            "backfilled_through_id": start and start["backfilled_through_id"]}


_AUDIT_COLUMNS = ["id", "created_at", "actor", "action", "resource_type", "resource_id", "detail",
                  "prev_hash", "row_hash"]


def _csv_cell(value: Any) -> Any:
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


@api.get("/audit/export")
def audit_export(user: Admin, format: Literal["json", "csv"] = "json",
                 since: datetime | None = None, until: datetime | None = None,
                 actor: Annotated[str | None, Query(max_length=320)] = None,
                 action: Annotated[str | None, Query(max_length=64)] = None,
                 limit: Annotated[int, Query(ge=1, le=100000)] = 10000) -> Response:
    # The audit log is global: it has no tenant column, and only admins (global operators) read it.
    rows = db.rows("""
        SELECT id, created_at, actor, action, resource_type, resource_id, detail, prev_hash, row_hash
        FROM audit_log
        WHERE (%(since)s::timestamptz IS NULL OR created_at >= %(since)s)
          AND (%(until)s::timestamptz IS NULL OR created_at < %(until)s)
          AND (%(actor)s::text IS NULL OR actor = %(actor)s)
          AND (%(action)s::text IS NULL OR action = %(action)s)
        ORDER BY id LIMIT %(limit)s
    """, {"since": since, "until": until, "actor": actor, "action": action, "limit": limit})
    with db.transaction() as conn:
        db.audit(conn, user.email, "export", "audit_log", "audit_log",
                 {"format": format, "rows": len(rows), "since": since and since.isoformat(),
                  "until": until and until.isoformat(), "actor": actor, "action": action})
    if format == "json":
        body = json.dumps(rows, default=str)
        return Response(body, media_type="application/json",
                        headers={"Content-Disposition": 'attachment; filename="audit.json"'})
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(_AUDIT_COLUMNS)
    for item in rows:
        writer.writerow([_csv_cell(json.dumps(item[c], sort_keys=True) if c == "detail" else
                                   str(item[c]) if c == "created_at" else item[c])
                         for c in _AUDIT_COLUMNS])
    return Response(out.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="audit.csv"'})


@api.get("/fleet")
def fleet_inventory(user: Operator) -> dict[str, Any]:
    return fleet.inventory()


app.include_router(api)

_SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; object-src 'none'; "
                               "base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
}


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    for name, value in _SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    if request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    return response


mimetypes.add_type("font/woff2", ".woff2")
app.mount("/", StaticFiles(directory=FsPath(__file__).parent / "static", html=True), name="ui")
