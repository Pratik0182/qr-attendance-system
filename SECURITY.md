# Security Policy

## Reporting a Vulnerability

Please do not open a public GitHub issue for security vulnerabilities.
Instead, report suspected issues privately to the repository maintainers via GitHub Security Advisories or email the department maintainer listed in your deployment configuration.

Include:
- Affected route, module, or configuration option.
- Minimal reproduction steps using local dummy accounts.
- Expected security behavior and observed impact.

## Deployment Security Checklist

Before exposing an instance to real students or faculty:

1. Set `APP_ENV=production` and generate a strong random `SECRET_KEY` (at least 32 characters).
2. Set `DATABASE_URL` to a managed PostgreSQL database (for example Neon, Supabase, or Render).
3. Keep `SEED_DEMO=0` so fictional demo accounts are never created.
4. Set `SESSION_COOKIE_SECURE=true` and serve strictly over HTTPS (required by mobile browsers for camera access).
5. Configure `TRUSTED_PROXY_HOPS` accurately (`1` for Vercel or a single Nginx proxy) and optionally set `CAMPUS_ALLOWED_CIDRS` if campus Wi-Fi uses NAT with fixed public egress IPs.
6. Create the initial administrator account with `BOOTSTRAP_ADMIN_EMAIL` and `BOOTSTRAP_ADMIN_PASSWORD`, then clear the bootstrap password after first login if desired.
