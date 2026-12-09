# tracemelt web UI

React + Vite, self-hosted Mulish, Tailwind CSS and locally owned shadcn components.
Tables use TanStack Table v8; charts use Recharts through shadcn's chart container.
All telemetry and management data comes from the existing same-origin FastAPI API.

## Production

From the repository root:

```sh
docker compose up -d --build api
```

The multi-stage Dockerfile builds the frontend before copying it into the Python
runtime. Node.js is not needed in the running API container. Open the HTTPS origin
configured by `TRACEMELT_API_PORT` in `.env` (currently port 18000 locally).

## Frontend development

```sh
cd api/ui
npm ci
npm run dev
```

Vite uses port 5173 and proxies `/api` to `http://127.0.0.1:8001`. This is intended
for a separately running local API; the Docker API is intentionally not published.
For an integrated OIDC session use the production build through the TLS gateway:

```sh
npm run build
docker compose up -d --build --no-deps api
```

Build output goes to `api/app/static/`. Edit `src/` and `public/`; generated JS/CSS
and `index.html` are replaced on each build. Keep the generated bundle with source
changes so direct Python runs can serve the UI without a Node build.

## Verification

```sh
npm test
npm run build
npm run test:e2e
```

Browser tests use an isolated Chrome profile and mocked API contracts. They cover
sorting, filtering, safe text rendering, trace expansion, chart keyboard access,
rule editor validation, quotas, roles, error recovery and mobile routes. Locally
they use installed Google Chrome; set `CI=1` to use Playwright Chromium in CI.

For read-only integration checks against the running local HTTPS stack:

```sh
node scripts/verify-live.mjs
```

This reads `.env`, completes the existing Dex login with the helper script, and
stores short-lived cookies only in a private temporary directory which it removes
on exit. It writes screenshots to `.impeccable/review/` and never changes app data.

The blue glass treatment is limited to navigation. Data surfaces remain nearly
opaque. Reduced motion, reduced transparency and unsupported backdrop filters
have solid, usable fallbacks. No content depends on entrance animations.
