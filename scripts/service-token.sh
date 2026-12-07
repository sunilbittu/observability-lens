#!/usr/bin/env bash
# Prints one named ingest token from .env for client configuration.
set -euo pipefail
cd "$(dirname "$0")/.."

if [ $# -ne 1 ]; then
  echo "usage: scripts/service-token.sh SERVICE" >&2
  exit 2
fi

python3 - "$1" <<'PY'
from pathlib import Path
import sys

service = sys.argv[1]
env = dict(line.split("=", 1) for line in Path(".env").read_text().splitlines() if "=" in line)
tokens = dict(entry.split(":", 1) for entry in env["TRACEMELT_INGEST_SERVICE_TOKENS"].split(","))
try:
    print(tokens[service])
except KeyError:
    raise SystemExit(f"no ingest token for {service}; see docs/operations/ingest-security.md")
PY
