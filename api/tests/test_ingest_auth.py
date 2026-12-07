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
