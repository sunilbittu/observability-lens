"""Audit hash chain, audit export/verify endpoints, and read-only fleet inventory."""

import csv
import io
import json
import os
import urllib.error
from contextlib import contextmanager
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

os.environ.update(
    TRACEMELT_API_TOKEN="test-token",
    TRACEMELT_CLICKHOUSE_HOST="unused",
    TRACEMELT_CLICKHOUSE_READER_USER="unused",
    TRACEMELT_CLICKHOUSE_READER_PASSWORD="unused",
    TRACEMELT_CLICKHOUSE_DB="unused",
)

import pytest
from fastapi.testclient import TestClient

from app import db, fleet, identity, main

AUTH = {"Authorization": "Bearer test-token"}


def make_chain(count=5):
    chain, previous = [], ""
    for n in range(1, count + 1):
        item = {"id": n, "actor": "a@x", "action": "create", "resource_type": "rule",
                "resource_id": f"r{n}", "detail": '{"n": %d}' % n, "created": f"2026-01-01T00:00:0{n}.000000Z"}
        item["prev_hash"] = previous
        item["row_hash"] = db.audit_row_hash(previous, n, item["actor"], item["action"], item["resource_type"],
                                             item["resource_id"], item["detail"], item["created"])
        previous = item["row_hash"]
        chain.append(item)
    return chain


def pager(chain):
    return lambda after, limit: [r for r in chain if r["id"] > after][:limit]


def test_hash_format_is_length_prefixed_and_unambiguous():
    a = db.audit_row_hash("", 1, "ab", "c", "t", "i", "{}", "z")
    b = db.audit_row_hash("", 1, "a", "bc", "t", "i", "{}", "z")
    assert a != b and len(a) == 64


def test_intact_chain_verifies():
    result = db.verify_audit_chain(pager(make_chain()))
    assert result["ok"] and result["rows_checked"] == 5 and result["first_broken_id"] is None


def test_empty_chain_is_ok():
    assert db.verify_audit_chain(pager([]))["ok"]


def test_modified_row_is_reported_as_first_broken():
    chain = make_chain()
    chain[2]["actor"] = "mallory"
    result = db.verify_audit_chain(pager(chain))
    assert not result["ok"] and result["first_broken_id"] == 3 and "modified" in result["reason"]


def test_deleted_middle_row_is_reported():
    chain = make_chain()
    del chain[1]
    result = db.verify_audit_chain(pager(chain))
    assert not result["ok"] and result["first_broken_id"] == 3 and "removed" in result["reason"]


def test_deleting_the_newest_rows_is_not_detectable():
    # Documented limit: without an external anchor a truncated tail still verifies.
    assert db.verify_audit_chain(pager(make_chain()[:3]))["ok"]


def test_verify_pages_through_large_chains(monkeypatch):
    monkeypatch.setattr(db, "AUDIT_PAGE", 2)
    assert db.verify_audit_chain(pager(make_chain(7)))["rows_checked"] == 7


def test_migration_installs_chain_and_immutability():
    sql = dict(db.MIGRATIONS)[5]
    for needle in ("BEFORE INSERT ON audit_log", "BEFORE UPDATE OR DELETE ON audit_log",
                   "BEFORE TRUNCATE ON audit_log", "SET NOT NULL", "audit_chain_start"):
        assert needle in sql
    # backfill must run before the immutability trigger exists
    assert sql.index("$backfill$") < sql.index("audit_log_no_change")


def test_restore_keeps_rows_that_carry_their_own_hash():
    assert "IF NEW.row_hash IS NOT NULL" in dict(db.MIGRATIONS)[6]


@pytest.fixture
def http():
    return TestClient(main.app)


@pytest.fixture
def operator(monkeypatch):
    monkeypatch.setenv("TRACEMELT_OIDC_PROXY", "1")
    monkeypatch.setenv("TRACEMELT_OIDC_PROXY_SECRET", "s")

    def login(role):
        monkeypatch.setattr(identity, "for_email", lambda email: identity.Identity(email=email, role=role))
        return {"X-Forwarded-Email": f"{role}@x", "X-Tracemelt-Proxy-Auth": "s"}
    return login


def test_audit_endpoints_are_admin_only(http, operator, monkeypatch):
    monkeypatch.setattr(db, "rows", lambda *a, **k: [])
    for role in ("viewer", "operator"):
        for path in ("/api/audit/verify", "/api/audit/export"):
            assert http.get(path, headers=operator(role)).status_code == 403
    assert http.get("/api/audit/verify").status_code == 401


def test_verify_endpoint(http, monkeypatch):
    monkeypatch.setattr(db, "verify_audit_chain", lambda: {"ok": True, "rows_checked": 3, "first_broken_id": None, "reason": None})
    monkeypatch.setattr(db, "row", lambda *a, **k: {"started_at": "t", "backfilled_through_id": 2})
    body = http.get("/api/audit/verify", headers=AUTH).json()
    assert body["ok"] and body["rows_checked"] == 3 and body["backfilled_through_id"] == 2


class Conn:
    def __init__(self):
        self.calls = []

    def execute(self, sql, parameters=()):
        self.calls.append((sql, parameters))


@pytest.fixture
def export_env(monkeypatch):
    conn, seen = Conn(), {}
    stamp = datetime(2026, 1, 1, tzinfo=timezone.utc)
    data = [{"id": 1, "created_at": stamp, "actor": "=cmd|x", "action": "create", "resource_type": "rule",
             "resource_id": "r1", "detail": {"k": "v"}, "prev_hash": "", "row_hash": "h1"}]

    def rows(sql, parameters=()):
        seen["params"] = parameters
        return data

    @contextmanager
    def transaction():
        yield conn

    monkeypatch.setattr(db, "rows", rows)
    monkeypatch.setattr(db, "transaction", transaction)
    return conn, seen


def test_export_json_passes_filters_as_bound_parameters_and_is_audited(http, export_env):
    conn, seen = export_env
    response = http.get("/api/audit/export", headers=AUTH,
                        params={"actor": "x'; DROP TABLE audit_log;--", "action": "create",
                                "since": "2026-01-01T00:00:00Z"})
    assert response.status_code == 200 and response.json()[0]["row_hash"] == "h1"
    assert seen["params"]["actor"] == "x'; DROP TABLE audit_log;--" and seen["params"]["since"].year == 2026
    assert "attachment" in response.headers["content-disposition"]
    audited = [c for c in conn.calls if "INSERT INTO audit_log" in c[0]]
    assert audited and audited[0][1][1] == "export"


def test_export_csv_neutralises_formulas_and_keeps_header(http, export_env):
    response = http.get("/api/audit/export", headers=AUTH, params={"format": "csv"})
    assert response.headers["content-type"].startswith("text/csv")
    parsed = list(csv.reader(io.StringIO(response.text)))
    assert parsed[0][:3] == ["id", "created_at", "actor"] and parsed[1][2] == "'=cmd|x"
    assert json.loads(parsed[1][6]) == {"k": "v"}


def test_export_rejects_bad_format_and_limit(http, export_env):
    assert http.get("/api/audit/export", headers=AUTH, params={"format": "xml"}).status_code == 422
    assert http.get("/api/audit/export", headers=AUTH, params={"limit": 0}).status_code == 422


# ---- fleet ----

class Health(BaseHTTPRequestHandler):
    def do_GET(self):
        code = 503 if self.path == "/down" else 200
        self.send_response(code)
        self.end_headers()
        self.wfile.write(b'{"status": "Server available", "upSince": "2026-01-01T00:00:00Z", "version": "1.2.3"}')

    def log_message(self, *args):
        pass


@pytest.fixture
def server():
    httpd = HTTPServer(("127.0.0.1", 0), Health)
    Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}"
    httpd.shutdown()


def test_probe_healthy_reports_version_and_last_seen(server):
    fleet._last_seen.clear()
    result = fleet.probe("c", "collector gateway", server + "/")
    assert result["status"] == "healthy" and result["version"] == "1.2.3"
    assert result["up_since"] == "2026-01-01T00:00:00Z" and result["last_seen"]
    assert "url" not in result


def test_probe_unhealthy_keeps_previous_last_seen(server):
    fleet._last_seen.clear()
    first = fleet.probe("c", "r", server + "/")
    down = fleet.probe("c", "r", server + "/down")
    assert down["status"] == "unhealthy" and down["last_seen"] == first["last_seen"]


def test_probe_unreachable_never_raises_and_has_no_last_seen():
    fleet._last_seen.clear()
    result = fleet.probe("c", "r", "http://127.0.0.1:1/", timeout=0.5)
    assert result["status"] == "unreachable" and result["last_seen"] is None and result["detail"]


def test_targets_default_and_env_override(monkeypatch):
    assert [t[0] for t in fleet.targets()] == ["collector", "tail-sampler", "ingest-auth"]
    monkeypatch.setenv("TRACEMELT_FLEET_TARGETS", "a=role a=http://h:1/,bad,b=r=file:///etc/passwd")
    assert fleet.targets() == [("a", "role a", "http://h:1/")]


def test_fleet_endpoint_roles_and_shape(http, operator, monkeypatch):
    monkeypatch.setattr(fleet, "inventory", lambda: {"checked_at": "t", "components": []})
    assert http.get("/api/fleet", headers=operator("viewer")).status_code == 403
    assert http.get("/api/fleet", headers=operator("operator")).status_code == 200
    assert http.get("/api/fleet", headers=operator("admin")).json()["components"] == []
    assert http.get("/api/fleet").status_code == 401


def test_inventory_reports_every_target_even_when_all_down(monkeypatch):
    monkeypatch.setenv("TRACEMELT_FLEET_TARGETS", "a=r=http://127.0.0.1:1/,b=r=http://127.0.0.1:2/")
    monkeypatch.setattr(fleet, "TIMEOUT_SECONDS", 0.5)
    body = fleet.inventory()
    assert [c["status"] for c in body["components"]] == ["unreachable", "unreachable"]
