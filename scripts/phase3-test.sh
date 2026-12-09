#!/usr/bin/env bash
# Phase 3 acceptance harness. Requires the API development dependencies.
set -euo pipefail
cd "$(dirname "$0")/.."
set -a; . ./.env; set +a
if ! .venv/bin/python -c 'import grpc' >/dev/null 2>&1; then
  python3 -m venv .venv
  .venv/bin/pip install -r api/requirements-dev.txt >/dev/null
fi
.venv/bin/python scripts/phase3-test.py
