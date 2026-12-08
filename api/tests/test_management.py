"""Audited rule, service-account, silence, and last-admin management checks."""

import os
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

os.environ.update(
    TRACEMELT_API_TOKEN="test-token",
    TRACEMELT_CLICKHOUSE_HOST="unused",
    TRACEMELT_CLICKHOUSE_READER_USER="unused",
    TRACEMELT_CLICKHOUSE_READER_PASSWORD="unused",
    TRACEMELT_CLICKHOUSE_DB="unused",
)

import pytest
from fastapi.testclient import TestClient

from app import main

AUTH = {"Authorization": "Bearer test-token"}


class Result:
    rowcount = 1

    def __init__(self, value=None):
        self.value = value

    def fetchone(self):
        return self.value


class Conn:
    def __init__(self, values=None):
        self.values = list(values or [])
        self.calls = []

    def execute(self, sql, parameters=()):
        self.calls.append((sql, parameters))
        value = self.values.pop(0) if self.values else None
        return Result(value)


@pytest.fixture
def http():
    return TestClient(main.app)


@pytest.fixture
def transaction(monkeypatch):
    conn = Conn()

    @contextmanager
    def transaction():
        yield conn

    monkeypatch.setattr(main.db, "transaction", transaction)
    return conn


def valid_rule():
    return {"name": "errors", "signal": "error_spans", "comparator": ">", "threshold": 1,
            "window_seconds": 60, "cooldown_seconds": 300}


def test_invalid_rule_is_rejected_before_postgres(http):
    response = http.post("/api/rules", headers=AUTH, json={"name": "Bad"})
    assert response.status_code == 422


def test_rule_creation_is_audited(http, transaction, monkeypatch):
    monkeypatch.setattr(main.db, "row", lambda *a: {"id": "rule-1", "config": valid_rule()})
    response = http.post("/api/rules", headers=AUTH, json=valid_rule())
    assert response.status_code == 201
    audit = [call for call in transaction.calls if "INSERT INTO audit_log" in call[0]]
    assert len(audit) == 1 and audit[0][1][0] == "local-admin"


def test_service_account_plaintext_is_returned_once_but_never_stored_or_audited(http, transaction, monkeypatch):
    account = {"id": "sa-1", "name": "storefront", "team_id": None, "enabled": True,
               "created_at": None, "updated_at": None, "last_used_at": None}
    monkeypatch.setattr(main.db, "row", lambda *a: account)
    response = http.post("/api/service-accounts", headers=AUTH, json={"name": "storefront"})
    token = response.json()["token"]
    assert response.status_code == 201 and len(token) == 64
    insert = transaction.matching("INSERT INTO service_accounts")[0][1] if hasattr(transaction, "matching") else \
        [call for call in transaction.calls if "INSERT INTO service_accounts" in call[0]][0][1]
    assert token not in insert and len(insert[3]) == 64
    serialized = repr(transaction.calls)
    assert token not in serialized


def test_last_admin_cannot_be_demoted(http, monkeypatch):
    conn = Conn(values=[("admin",), (1,)])

    @contextmanager
    def transaction():
        yield conn

    monkeypatch.setattr(main.db, "transaction", transaction)
    response = http.put("/api/users/admin@example.com", headers=AUTH, json={"role": "viewer"})
    assert response.status_code == 409


def test_silence_requires_forward_time_range(http):
    now = datetime.now(timezone.utc)
    response = http.post("/api/silences", headers=AUTH, json={
        "starts_at": now.isoformat(), "ends_at": (now - timedelta(seconds=1)).isoformat(),
    })
    assert response.status_code == 422
