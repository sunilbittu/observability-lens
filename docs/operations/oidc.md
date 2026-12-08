# OIDC for the UI and API

!!! warning "Status: prototype"
    Verified on 2026-12-08 with a complete login, approval and authenticated
    API session against local Dex. External identity providers have not been
    tested. Applies to: `dev`.

The API has no published host port. NGINX serves HTTPS and checks each request
with oauth2-proxy before forwarding a verified email and proxy-authentication
header to the private API. Unauthenticated API requests receive HTTP 401;
browser requests go to the OIDC login flow.

## Local sign-in

Run `scripts/init-env.sh`, or `scripts/init-edge.sh` on an older installation,
to generate the OIDC client, cookie, proxy and demo-user secrets. Start the
stack, then open `https://127.0.0.1:8000/`.

Use the values in `.env`:

- `TRACEMELT_DEX_USER_EMAIL`, default `demo@tracemelt.local`.
- `TRACEMELT_DEX_USER_PASSWORD`, generated independently for this installation.

The local certificate covers `localhost`, `127.0.0.1` and `edge`. Trust
`.secrets/tls/ca.crt` in the browser or operating system for a warning-free
local setup. Do not disable certificate verification for a real deployment.

To change the demo password, update `TRACEMELT_DEX_USER_PASSWORD` and run:

```bash
docker compose up -d --force-recreate dex-config-init dex oauth2-proxy
```

This writes a new bcrypt hash; the plaintext password is not stored in Dex's
configuration. Existing proxy sessions expire according to oauth2-proxy's
cookie settings.

## Query the API

`scripts/oidc-login.py` performs the same login and approval flow and saves the
proxy cookie. It also requires the callback cookie to be `HttpOnly` and
`Secure`:

```bash
export TRACEMELT_OIDC_BASE_URL=https://127.0.0.1:8000
JAR=$(mktemp)
python3 scripts/oidc-login.py "$JAR"
curl --cacert .secrets/tls/ca.crt -b "$JAR" \
  "$TRACEMELT_OIDC_BASE_URL/api/services"
rm -f "$JAR"
```

Expected output after the smoke test, with your own service names:

```text
OIDC login succeeded
[{"service":"smoke-1795785046-21234","spans":1,"error_spans":0}]
```

The old `TRACEMELT_API_TOKEN` is rejected externally. `POST` and `DELETE
/api/session` return HTTP 410 because sessions belong to oauth2-proxy. Public
endpoints are `GET /api/health` and `GET /api/auth-mode`.

## Roles and teams

The local Dex email is bootstrapped as the first admin. Admins assign `viewer`,
`operator` or `admin` in **Settings**. Operators manage alert rules, silences and
delivery inspection; admins also manage identities, teams and service accounts.

Team membership optionally limits a viewer or operator to exact service names.
An admin is unrestricted. The first login for another OIDC identity creates a
user with `TRACEMELT_OIDC_DEFAULT_ROLE`, default `viewer`; change that role in
Settings to grant more access. Role and team changes are audited and apply on
the next request without changing the OIDC session.

## External OIDC provider

Override settings in `.env` for the provider and public tracemelt URL. Example:

```dotenv
TRACEMELT_OIDC_ISSUER_URL=https://id.example.com
TRACEMELT_OIDC_SKIP_DISCOVERY=false
TRACEMELT_OIDC_CLIENT_ID=tracemelt
TRACEMELT_OIDC_CLIENT_SECRET=replace-with-the-client-secret
TRACEMELT_OIDC_REDIRECT_URL=https://tracemelt.example.com/oauth2/callback
TRACEMELT_OIDC_WHITELIST_DOMAINS=tracemelt.example.com
TRACEMELT_OIDC_EMAIL_DOMAINS=example.com
TRACEMELT_OIDC_LOGIN_URL=
TRACEMELT_OIDC_REDEEM_URL=
TRACEMELT_OIDC_JWKS_URL=
TRACEMELT_OIDC_PROFILE_URL=
```

The empty endpoint overrides let discovery provide those URLs. Alternatively,
set them explicitly for a provider without discovery. Register the redirect URL
with the provider and configure its CA if it is not publicly trusted. The local
Dex containers can remain unused or be removed from a production Compose
override.

Restart `oauth2-proxy` after changing these values. External providers are
supported by oauth2-proxy's generic OIDC implementation, but no external
provider has been verified in this repository yet.

## Limitations

- The API must never be published directly: identity requires both the verified
  email and the secret proxy-authentication header.
- Team service lists contain exact names; they are not general label policies.
- Local Dex is development infrastructure, not a user-management product. Its
  SQLite signing keys and state are not included in the database backup set.
- External provider compatibility, back-channel logout and automatic group
  synchronization remain unimplemented or unverified.

## Related

- [ADR 0005: OIDC at the UI edge](../project/adr/0005-oidc-proxy.md)
- [Use the web UI](../using-tracemelt/ui.md)
- [Configuration reference](../reference/configuration.md)
- [Ingest security](ingest-security.md)
