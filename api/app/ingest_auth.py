"""Per-service bearer-token verification for the ingest edge. Status: prototype.

This is a static credential verifier, not a user identity system. NGINX calls it
with auth_request and replaces accepted credentials with the collector's token.
"""

from __future__ import annotations

import hmac
import json
import logging
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

_SERVICE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_TOKENS = {}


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
            self._json(200, {"status": "ok"})
            return
        if self.path != "/validate":
            self._json(404, {"error": "not found"})
            return
        service = authenticate(self.headers.get("Authorization", ""), _TOKENS)
        if service is None:
            self.send_response(401)
            self.send_header("WWW-Authenticate", "Bearer")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_response(204)
        self.send_header("X-Tracemelt-Service", service)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args):
        pass


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    global _TOKENS
    try:
        _TOKENS = parse_tokens(os.environ.get("TRACEMELT_INGEST_SERVICE_TOKENS", ""))
    except ValueError as exc:
        logging.getLogger("tracemelt.ingest_auth").error("invalid configuration: %s", exc)
        return 2
    logging.getLogger("tracemelt.ingest_auth").info("loaded %d ingest credentials", len(_TOKENS))
    ThreadingHTTPServer(("0.0.0.0", 8001), Handler).serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
