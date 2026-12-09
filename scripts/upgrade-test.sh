#!/usr/bin/env bash
# Upgrade-path test: Phase 2 Postgres schema with audit data -> current migrations.
# Uses a throwaway Postgres container; does not touch the main Compose stack.
set -euo pipefail
cd "$(dirname "$0")/.."
name="tracemelt-upgrade-test-$$"
port=55432
cleanup() { docker rm -f "$name" >/dev/null 2>&1 || true; }
trap cleanup EXIT
docker run -d --name "$name" -e POSTGRES_PASSWORD=pw -e POSTGRES_DB=tm -p "127.0.0.1:$port:5432" postgres:17.6-alpine >/dev/null
for _ in $(seq 1 30); do
  docker exec "$name" pg_isready -U postgres >/dev/null 2>&1 && break
  sleep 1
done
sleep 2
export TRACEMELT_POSTGRES_HOST=127.0.0.1 TRACEMELT_POSTGRES_PORT=$port TRACEMELT_POSTGRES_DB=tm \
  TRACEMELT_POSTGRES_USER=postgres TRACEMELT_POSTGRES_PASSWORD=pw
PYTHONPATH=api .venv/bin/python -I - <<'PY'
import sys
sys.path.insert(0, "api")
from app import db

def check(name, ok):
    print(("PASS  " if ok else "FAIL  ") + name)
    if not ok:
        raise SystemExit(1)

full = list(db.MIGRATIONS)
db.MIGRATIONS[:] = [m for m in full if m[0] <= 4]
db.migrate()
check("phase 2 schema (migrations 1-4) applied", True)
with db.transaction() as conn:
    for i in range(25):
        db.audit(conn, f"user{i % 3}@example.com", "create", "rule", f"r{i}", {"n": i})
before = db.row("SELECT count(*) AS n FROM audit_log")["n"]
check(f"{before} pre-upgrade audit rows written", before == 25)

db.MIGRATIONS[:] = full
db.migrate()
check("upgrade to current migrations", db.row("SELECT max(version) AS v FROM schema_migrations")["v"] == full[-1][0])
report = db.verify_audit_chain()
check("backfilled chain verifies", report["ok"] and report["rows_checked"] == before)
with db.transaction() as conn:
    db.audit(conn, "after@example.com", "update", "rule", "r1", {})
report = db.verify_audit_chain()
check("new rows extend the chain", report["ok"] and report["rows_checked"] == before + 1)
db.migrate()
check("re-running migrate is idempotent", db.verify_audit_chain()["ok"])
try:
    db.execute("UPDATE audit_log SET actor='x' WHERE id=1")
    check("audit UPDATE is rejected", False)
except Exception:
    check("audit UPDATE is rejected", True)
print("upgrade test: all checks passed")
PY
