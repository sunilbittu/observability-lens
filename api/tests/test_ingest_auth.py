"""Static per-service ingest credential parsing and verification."""

import pytest

from app import ingest_auth

A = "a" * 64
B = "b" * 64


def test_parses_named_service_credentials():
    tokens = ingest_auth.parse_tokens(f"storefront:{A},payments:{B}")
    assert tokens == {"storefront": A, "payments": B}


@pytest.mark.parametrize("text,message", [
    ("", "at least one"),
    (f"storefront:{A},storefront:{B}", "duplicate"),
    ("storefront", "service:token"),
    (f"Store Front:{A}", "service:token"),
    ("storefront:short", "32 to 256"),
    (f"storefront:{'x' * 257}", "32 to 256"),
])
def test_invalid_credentials_are_rejected(text, message):
    with pytest.raises(ValueError, match=message):
        ingest_auth.parse_tokens(text)


def test_authenticates_only_an_exact_bearer_token():
    tokens = {"storefront": A, "payments": B}
    assert ingest_auth.authenticate(f"Bearer {A}", tokens) == "storefront"
    assert ingest_auth.authenticate(f"Bearer {B}", tokens) == "payments"
    assert ingest_auth.authenticate(f"Bearer {A[:-1]}c", tokens) is None
    assert ingest_auth.authenticate(A, tokens) is None
    assert ingest_auth.authenticate("Basic " + A, tokens) is None
    assert ingest_auth.authenticate("", tokens) is None


def test_database_authentication_uses_hash_and_updates_last_used(monkeypatch):
    from app import ingest_auth
    token = "a" * 32
    account = {"id": "sa-1", "name": "storefront", "team_id": "team-1"}
    calls = []
    monkeypatch.setattr(ingest_auth.db, "row", lambda sql, parameters: account)
    monkeypatch.setattr(ingest_auth.db, "execute", lambda sql, parameters: calls.append(parameters))
    assert ingest_auth.authenticate_database("Bearer " + token) == account
    assert calls == [("sa-1",)]


def test_database_authentication_rejects_missing_account_without_update(monkeypatch):
    from app import ingest_auth
    monkeypatch.setattr(ingest_auth.db, "row", lambda *a: None)
    monkeypatch.setattr(ingest_auth.db, "execute", lambda *a: (_ for _ in ()).throw(AssertionError("updated")))
    assert ingest_auth.authenticate_database("Bearer " + "b" * 32) is None
    assert ingest_auth.authenticate_database("Basic anything") is None
