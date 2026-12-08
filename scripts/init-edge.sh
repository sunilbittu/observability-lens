#!/usr/bin/env bash
# Generates local TLS material and named ingest credentials. Safe to run again.
set -euo pipefail
cd "$(dirname "$0")/.."

if [ ! -f .env ]; then
  echo "no .env: run scripts/init-env.sh first" >&2
  exit 1
fi

umask 077
mkdir -p .secrets/tls
changed=0

if [ -s .secrets/tls/ca.crt ] && ! openssl x509 -in .secrets/tls/ca.crt -noout -text | grep -q 'X509v3 Key Usage'; then
  rm -f .secrets/tls/ca.key .secrets/tls/ca.crt .secrets/tls/server.key .secrets/tls/server.crt
fi

if [ ! -s .secrets/tls/ca.key ] || [ ! -s .secrets/tls/ca.crt ]; then
  openssl req -x509 -newkey rsa:2048 -nodes -days 3650 \
    -keyout .secrets/tls/ca.key -out .secrets/tls/ca.crt \
    -subj "/CN=tracemelt local development CA" \
    -addext "basicConstraints=critical,CA:true" \
    -addext "keyUsage=critical,keyCertSign,cRLSign" >/dev/null 2>&1
  changed=1
fi

if [ -s .secrets/tls/server.crt ] && ! openssl x509 -in .secrets/tls/server.crt -noout -text | grep -q 'X509v3 Key Usage'; then
  rm -f .secrets/tls/server.key .secrets/tls/server.crt
fi

if [ ! -s .secrets/tls/server.key ] || [ ! -s .secrets/tls/server.crt ]; then
  openssl req -newkey rsa:2048 -nodes \
    -keyout .secrets/tls/server.key -out .secrets/tls/server.csr \
    -subj "/CN=localhost" >/dev/null 2>&1
  openssl x509 -req -days 825 -CAcreateserial \
    -in .secrets/tls/server.csr -out .secrets/tls/server.crt \
    -CA .secrets/tls/ca.crt -CAkey .secrets/tls/ca.key \
    -extfile <(printf 'subjectAltName=DNS:localhost,DNS:edge,IP:127.0.0.1\nbasicConstraints=critical,CA:false\nkeyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth') >/dev/null 2>&1
  rm -f .secrets/tls/server.csr
  changed=1
fi

if ! grep -q '^TRACEMELT_INGEST_SERVICE_TOKENS=' .env; then
  {
    printf 'TRACEMELT_INGEST_SERVICE_TOKENS='
    printf 'storefront:%s,' "$(openssl rand -hex 32)"
    printf 'inventory:%s,' "$(openssl rand -hex 32)"
    printf 'payments:%s,' "$(openssl rand -hex 32)"
    printf 'smoke:%s,' "$(openssl rand -hex 32)"
    printf 'rate-smoke:%s,' "$(openssl rand -hex 32)"
    printf 'outage:%s\n' "$(openssl rand -hex 32)"
  } >> .env
  changed=1
else
  added=$(python3 -c '
from pathlib import Path
import secrets
path = Path(".env")
lines = path.read_text().splitlines()
added = "0"
for i, line in enumerate(lines):
    if line.startswith("TRACEMELT_INGEST_SERVICE_TOKENS="):
        tokens = dict(entry.split(":", 1) for entry in line.split("=", 1)[1].split(","))
        if "outage" not in tokens:
            lines[i] = line + ",outage:" + secrets.token_hex(32)
            path.write_text("\n".join(lines) + "\n")
            added = "1"
        break
print(added)
')
  [ "$added" = 1 ] && changed=1
fi

if ! grep -q '^TRACEMELT_CLICKHOUSE_WRITER_PASSWORD=' .env; then
  printf 'TRACEMELT_CLICKHOUSE_WRITER_PASSWORD=%s\n' "$(openssl rand -hex 24)" >> .env
  changed=1
fi

if ! grep -q '^TRACEMELT_POSTGRES_PASSWORD=' .env; then
  cat >> .env <<ENV
TRACEMELT_POSTGRES_DB=tracemelt
TRACEMELT_POSTGRES_USER=tracemelt
TRACEMELT_POSTGRES_PASSWORD=$(openssl rand -hex 24)
ENV
  changed=1
fi

if ! grep -q '^TRACEMELT_OIDC_CLIENT_SECRET=' .env; then
  cat >> .env <<ENV
TRACEMELT_OIDC_CLIENT_SECRET=$(openssl rand -hex 32)
TRACEMELT_OIDC_COOKIE_SECRET=$(openssl rand -hex 16)
TRACEMELT_OIDC_PROXY_SECRET=$(openssl rand -hex 32)
TRACEMELT_DEX_USER_EMAIL=demo@tracemelt.local
TRACEMELT_DEX_USER_PASSWORD=$(openssl rand -hex 16)
ENV
  changed=1
fi

if [ "$changed" = 1 ]; then
  echo "wrote TLS certificates, per-service ingest credentials and OIDC secrets"
else
  echo "TLS certificates, ingest credentials and OIDC secrets already exist"
fi
