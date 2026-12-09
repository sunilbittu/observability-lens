"""Database-backed bearer-token verification for the ingest edge."""

from __future__ import annotations

import hmac
import json
import logging
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import db

_SERVICE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")


def parse_tokens(text: str) -> dict[str, str]:
    if not text:
        raise ValueError("at least one ingest credential is required")
    if len(text) > 65536:
        raise ValueError("TRACEMELT_INGEST_SERVICE_TOKENS is too long")
    tokens = {}
    for entry in text.split(","):
        service, separator, token = entry.partition(":")
        if not separator or not _SERVICE.fullmatch(service):
            raise ValueError("each credential must be service:token with a lowercase service name")
        if not 32 <= len(token) <= 256:
            raise ValueError(f"token for {service} must be 32 to 256 characters")
        if service in tokens:
            raise ValueError(f"duplicate credential for {service}")
        tokens[service] = token
    if not tokens:
        raise ValueError("at least one ingest credential is required")
    return tokens


def authenticate(authorization: str, tokens: dict[str, str]) -> str | None:
    if not authorization.startswith("Bearer "):
        return None
    presented = authorization[len("Bearer "):]
    found = None
    for service, expected in tokens.items():
        if hmac.compare_digest(presented, expected):
            found = service
    return found


def authenticate_database(authorization: str) -> dict | None:
    if not authorization.startswith("Bearer "):
        return None
    token = authorization[len("Bearer "):]
    if not 32 <= len(token) <= 256:
        return None
    account = db.row("""
        SELECT s.id, s.name, s.team_id, COALESCE(t.tenant_id, 'default') AS tenant_id
        FROM service_accounts s LEFT JOIN teams t ON t.id = s.team_id
        WHERE s.token_hash = %s AND s.enabled
    """, (db.token_hash(token),))
    if account:
        db.execute("UPDATE service_accounts SET last_used_at = now() WHERE id = %s", (account["id"],))
    return account


class Handler(BaseHTTPRequestHandler):
    def _json(self, status: int, body: dict) -> None:
        payload = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        if self.path == "/health":
            self._json(200 if db.healthy() else 503, {"status": "ok" if db.healthy() else "unavailable"})
            return
        if self.path != "/validate":
            self._json(404, {"error": "not found"})
            return
        try:
            account = authenticate_database(self.headers.get("Authorization", ""))
        except Exception:
            self._json(503, {"error": "credential store unavailable"})
            return
        if account is None:
            self.send_response(401)
            self.send_header("WWW-Authenticate", "Bearer")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_response(204)
        self.send_header("X-Tracemelt-Service", account["name"])
        if account["team_id"]:
            self.send_header("X-Tracemelt-Team", account["team_id"])
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args):
        pass


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    db.migrate()
    from . import ingest_gateway
    # Keep references: an unreferenced grpc.Server is garbage-collected and stops listening.
    http_gateway, grpc_gateway = ingest_gateway.start()
    logging.getLogger("tracemelt.ingest_auth").info("using database-backed ingest credentials")
    ThreadingHTTPServer(("0.0.0.0", 8001), Handler).serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
