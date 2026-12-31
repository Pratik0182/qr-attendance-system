---
name: deploy-release
description: Prepare and verify production deployments on Vercel or Render with PostgreSQL.
---

# Deploy Release Runbook

1. Confirm CI passes on the target branch (`python -m compileall` + `unittest`).
2. Provision a managed PostgreSQL database (Neon, Supabase, or Render Postgres).
3. Configure required production environment variables:
   - `APP_ENV=production`
   - `SECRET_KEY` (32+ random characters)
   - `DATABASE_URL` (`postgresql://...`)
   - `DB_NULL_POOL=1` (on Vercel serverless)
   - `SESSION_COOKIE_SECURE=true`
   - `TRUSTED_PROXY_HOPS=1` (behind Vercel or a single Nginx proxy)
   - `SEED_DEMO=0`
   - `BOOTSTRAP_ADMIN_EMAIL`, `BOOTSTRAP_ADMIN_NAME`, `BOOTSTRAP_ADMIN_PASSWORD`
4. Run `python -m scripts.init_db` once against production DB (or let first request initialize schema).
5. Verify `GET /health` returns HTTP `200` with `"database": "postgresql"`.
6. Sign in as the bootstrap admin, create courses, import rosters via CSV, and run one test QR session before sharing with faculty.
