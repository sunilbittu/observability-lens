"""Read-only inventory and health of the ingest tiers. No configuration is pushed."""

from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any

# name, role, health URL. Names match the Compose services and the Helm Services.
DEFAULT_TARGETS = (
    ("collector", "collector gateway", "http://collector:13133/"),
    ("tail-sampler", "tail sampler", "http://tail-sampler:13133/"),
    ("ingest-auth", "ingest auth", "http://ingest-auth:8001/health"),
)
TIMEOUT_SECONDS = 2.0

_last_seen: dict[str, str] = {}
_lock = threading.Lock()


def targets() -> list[tuple[str, str, str]]:
    """Operator-set only: TRACEMELT_FLEET_TARGETS='name=role=url,...'. Never taken from requests."""
    raw = os.environ.get("TRACEMELT_FLEET_TARGETS", "")
    if not raw.strip():
        return list(DEFAULT_TARGETS)
    parsed = []
    for entry in raw.split(","):
        parts = entry.strip().split("=", 2)
        if len(parts) == 3 and parts[2].startswith(("http://", "https://")):
            parsed.append((parts[0], parts[1], parts[2]))
    return parsed


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def probe(name: str, role: str, url: str, timeout: float = TIMEOUT_SECONDS) -> dict[str, Any]:
    started = time.monotonic()
    result: dict[str, Any] = {"name": name, "role": role, "status": "unreachable",
                              "version": None, "up_since": None, "latency_ms": None, "detail": ""}
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:  # noqa: S310 operator-configured URL
            body = response.read(65536)
            code = response.status
        result["latency_ms"] = round((time.monotonic() - started) * 1000)
        try:
            info = json.loads(body)
        except ValueError:
            info = {}
        if isinstance(info, dict):
            version = info.get("version")
            result["version"] = str(version)[:64] if version else None
            up_since = info.get("upSince")
            result["up_since"] = str(up_since)[:64] if up_since else None
        if 200 <= code < 300:
            result["status"] = "healthy"
        else:
            result["status"] = "unhealthy"
            result["detail"] = f"HTTP {code}"
    except urllib.error.HTTPError as exc:
        result["status"] = "unhealthy"
        result["latency_ms"] = round((time.monotonic() - started) * 1000)
        result["detail"] = f"HTTP {exc.code}"
    except Exception as exc:  # timeouts, DNS, refused: all reported, never raised
        result["detail"] = type(exc).__name__
    with _lock:
        if result["status"] == "healthy":
            _last_seen[name] = _now()
        result["last_seen"] = _last_seen.get(name)
    return result


def inventory() -> dict[str, Any]:
    items = targets()
    with ThreadPoolExecutor(max_workers=max(1, len(items))) as pool:
        components = list(pool.map(lambda item: probe(*item), items))
    return {"checked_at": _now(), "components": components}
