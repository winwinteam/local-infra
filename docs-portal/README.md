# `local-infra` Unified Docs Portal

Single publishing app for **GitHub Pages (`github.io`)** and **Cloudflare Workers Static Assets** covering every service in this monorepo.

## Monorepo Convention

- **Service docs (`<service>/docs/*.md`)**: pure Markdown documentation owned by each service (e.g. `chdb_brain/docs/`, `langfuse/docs/`, future `grafana/docs/`, `hyperdx/docs/`).
- **Platform runbooks (`docs/*.md`)**: cross-cutting runbooks and standards.
- **OpenAPI specs**:
  - `chdb_brain`: generated automatically from `chdb_brain/app/src/` via `chdb_brain/scripts/build_scalar_docs.py` (no `chdb` runtime required).
  - Any other service: drop `openapi.json`, `openapi.yaml`, or `openapi.yml` in `<service>/docs/` and `build_portal.py` automatically registers it in the multi-spec **Scalar** UI (`/api/`).

## Local Build (no `chdb` or Node required)

```bash
uv run --no-project --with pydantic --with starlette --with markdown \
  python3 docs-portal/scripts/build_portal.py --out docs-portal/public
```

Serve locally:

```bash
python3 -m http.server -d docs-portal/public 8080
```

- Portal home: `http://127.0.0.1:8080/`
- Multi-spec Scalar API reference: `http://127.0.0.1:8080/api/`

## Deployment

Automated via [`.github/workflows/docs-portal.yml`](../.github/workflows/docs-portal.yml):

1. **GitHub Pages (`github.io`):** enable **Settings → Pages → Source: GitHub Actions**. Publishes to `https://winwinteam.github.io/local-infra/`.
2. **Cloudflare Workers Static Assets (`cf` CLI + Vite plugin, Node `>= 22.18.0`):**
   - Set repository secrets `CLOUDFLARE_API_TOKEN` and `CLOUDFLARE_ACCOUNT_ID`.
   - Manual deploy:
     ```bash
     cd docs-portal
     npm install
     npm run deploy
     ```
