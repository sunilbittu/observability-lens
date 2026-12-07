#!/bin/sh
set -eu

raw=$(htpasswd -bnBC 10 "" "$TRACEMELT_DEX_USER_PASSWORD")
hash=${raw#*:}
umask 077
cat > /config/dex.yaml <<EOF
issuer: ${TRACEMELT_OIDC_ISSUER_URL}
storage:
  type: sqlite3
  config:
    file: /var/lib/dex/dex.db
web:
  http: 0.0.0.0:5556
staticClients:
  - id: tracemelt
    name: tracemelt
    secret: ${TRACEMELT_OIDC_CLIENT_SECRET}
    redirectURIs:
      - ${TRACEMELT_OIDC_REDIRECT_URL}
enablePasswordDB: true
staticPasswords:
  - email: "${TRACEMELT_DEX_USER_EMAIL}"
    hash: "${hash}"
    username: demo
    userID: "08a8684b-db88-4b73-90a9-3cd1661f5466"
logger:
  level: info
EOF
chown 1001:1001 /config/dex.yaml
chown 1001:1001 /data
