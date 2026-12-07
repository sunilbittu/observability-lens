# ADR 0005: OIDC at the UI edge

!!! warning "Status: prototype"
    Accepted on 2026-12-08 for the single-node stack. Applies to: `dev`.

## Context

The query API and UI shared one bearer token. Every browser user had the same
credential, with no standard login, identity propagation or path to roles.
Embedding a bespoke user system in FastAPI would add security-sensitive code
without producing those standards.

## Decision

- oauth2-proxy provides the OpenID Connect relying party. Dex is the local
  development identity provider, with a generated password stored only as a
  bcrypt hash in its runtime configuration.
- NGINX terminates HTTPS and uses `auth_request` against oauth2-proxy. Only
  after that check succeeds does it forward the request to the private API with
  the verified email and a shared proxy-authentication header.
- The API has no published host port. In OIDC mode it accepts identity only
  when both the verified email and proxy-authentication header are present.
  The old token session endpoints and old API token are rejected externally.
- oauth2-proxy uses `HttpOnly`, `Secure`, host-prefixed cookies. Login, callback
  and sign-out paths remain on oauth2-proxy; the UI redirects expired sessions
  to them.
- External issuer, discovery, client, redirect and email-domain settings are
  configurable. Dex is the default local provider, not a tracemelt user system.

## Consequences

- Unauthenticated UI requests go to the OIDC login flow and unauthenticated API
  requests receive HTTP 401. Verified on 2026-12-08 with a complete Dex login,
  approval and authenticated API session.
- There is one authenticated viewer level. RBAC, teams, service accounts and an
  audit log remain Phase 2 work.
- The proxy-authentication header must stay secret and the API must never be
  published directly. External identity-provider compatibility has not been
  tested; the verified provider is the pinned local Dex deployment.
- Dex's SQLite database holds its signing keys and login state. It is not
  included in ClickHouse backups. An external provider is recommended for a
  real deployment.

## Alternatives rejected

- **Keep the shared API token.** It cannot represent users or integrate with
  an organization's identity lifecycle.
- **Build users and sessions into FastAPI.** More custom security code and more
  work to reach the same standard protocol.
- **Trust arbitrary `X-Forwarded-Email` values.** NGINX overwrites identity
  headers only after `auth_request` succeeds and also requires the proxy secret.
