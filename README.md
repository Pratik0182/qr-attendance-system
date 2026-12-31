<div align="center">

# QR Attendance System

Fast, anti-proxy classroom attendance for college departments. Built with FastAPI, SQLAlchemy 2.0, Jinja2, direct bcrypt hashing, and rotating HMAC-SHA256 QR codes.

[![CI](https://github.com/Pratik0182/qr-attendance-system/actions/workflows/ci.yml/badge.svg)](https://github.com/Pratik0182/qr-attendance-system/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115%2B-009688?logo=fastapi&logoColor=white)
![PostgreSQL & SQLite](https://img.shields.io/badge/database-PostgreSQL%20%7C%20SQLite-336791?logo=postgresql&logoColor=white)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

[Features](#features) &bull;
[Screenshots](#screenshots) &bull;
[Local Setup](#local-setup) &bull;
[Deployment](#production-deployment) &bull;
[Security](#security-model) &bull;
[API Routes](#api-routes) &bull;
[Testing](#testing)

</div>

---

## Features

- **Rotating anti-proxy QR sessions**: Faculty project a full-screen, high-contrast QR code that auto-rotates every 15 to 30 seconds with a smooth countdown bar, live check-in headcount, elapsed timer, and Pause / Resume / Rotate / End controls (with keyboard shortcuts).
- **Real authentication and RBAC**: Password-hashed `bcrypt` accounts for admins, instructors, and students. Teachers can only view, edit, and export courses they own. Students can only read and submit attendance for their own roll number.
- **Configurable campus network check**: Safely extracts client IPs behind reverse proxies using `TRUSTED_PROXY_HOPS`, supports `CAMPUS_ALLOWED_CIDRS` for NAT campus Wi-Fi, and lets instructors toggle subnet enforcement per session when students use mobile data.
- **Roster management and CSV bulk import**: Create courses and sections, enroll individual students, or upload a UTF-8 CSV with row-level validation reporting.
- **Manual overrides with audit trail**: Mark students `Present`, `Excused`, or `Absent` with optional notes while preserving original QR check-in timestamps via upserts and a unique `(session_id, student_id)` constraint.
- **Mobile-first student scanner**: Camera-first scanning via native `BarcodeDetector` with automatic `jsQR` fallback and collapsible manual token entry, instant feedback cards, course-wise percentage rings, and below-75% shortage alerts.
- **One-click CSV exports**: Download per-session attendance logs or semester course summaries with spreadsheet formula neutralization.
- **Zero-config local dev, PostgreSQL in production**: Runs on SQLite locally and connects to managed PostgreSQL (Neon, Supabase, Render) via `DATABASE_URL` in production, with a `/health` connectivity probe.

## Screenshots

### Landing & Portal Selection
![Sign-in overview](assets/screenshots/01-signin-overview.png)

### Faculty Dashboard & Session Controls
![Teacher dashboard](assets/screenshots/02-teacher-dashboard.png)

### Full-Screen Live Rotating QR Projector View
![Live QR projector view](assets/screenshots/03-live-qr-projector.png)

### Mobile Student Scanner & Confirmation
<p align="center">
  <img src="assets/screenshots/04-mobile-student-scanner.png" alt="Mobile student scanner" width="320">
</p>

### Student Attendance Summary & Shortage Alerts
![Student attendance dashboard](assets/screenshots/05-student-attendance.png)

## Local Setup (1 Command)

Requires Python 3.11 or 3.12.

```powershell
# Windows PowerShell
.\run.ps1
```

```bash
# macOS / Linux
chmod +x run.sh
./run.sh
```

That creates the virtual environment, installs dependencies, seeds fictional demo data (`SEED_DEMO=1`), and starts the app at `http://127.0.0.1:8000`. The sign-in pages include one-click **Try a demo account** buttons whenever `SEED_DEMO=1`.

Demo credentials (for manual entry):
- Admin: `admin@demo.edu` / `AdminDemo@2026`
- Instructor: `r.verma@demo.edu` / `FacultyDemo@2026`
- Student: `24CS001` or `24CS005` / `StudentDemo@2026`

## Production Deployment

### Option A: Simplest (Render Blueprint)
This repository includes [render.yaml](render.yaml), which automatically provisions a free PostgreSQL database, generates `SECRET_KEY`, configures HTTPS cookies, and sets `/health`.

1. On Render, click **New +** -> **Blueprint** and connect this GitHub repo.
2. Fill in only two fields when prompted: `BOOTSTRAP_ADMIN_EMAIL` and `BOOTSTRAP_ADMIN_PASSWORD`.
3. Click **Apply**. Once live, sign in at `/teacher/login` with those admin credentials to add instructors, create courses, and import student rosters via CSV.

### Option B: Vercel + Neon Postgres
This app also includes [vercel.json](vercel.json) for Vercel Python deployments. Set these env vars in the Vercel dashboard (see [.env.example](.env.example) for optional settings):

| Variable | Production Value | Purpose |
| --- | --- | --- |
| `APP_ENV` | `production` | Enables fail-fast secret checks and HSTS |
| `SECRET_KEY` | 32+ char random string | Signs session cookies (and derives QR key if `QR_SECRET_KEY` unset) |
| `DATABASE_URL` | `postgresql://...` | Neon, Supabase, or Render PostgreSQL connection string |
| `DB_NULL_POOL` | `1` on Vercel | Prevents holding idle connections across serverless cold starts |
| `SESSION_COOKIE_SECURE` | `true` | Restricts cookies to HTTPS |
| `TRUSTED_PROXY_HOPS` | `1` | Walks `X-Forwarded-For` from the right behind one proxy |
| `CAMPUS_ALLOWED_CIDRS` | Optional CIDR list | Authoritative campus NAT egress IP allowlist |
| `QR_TOKEN_TTL_SECONDS` | `20` | Default QR rotation interval (15 to 30 seconds recommended) |
| `SEED_DEMO` | `0` | Must stay disabled in production |
| `BOOTSTRAP_ADMIN_EMAIL` | Dept admin email | Creates initial admin account on first startup / `init_db` |
| `BOOTSTRAP_ADMIN_PASSWORD` | Strong password | Password for the initial admin account |

Generate a strong `SECRET_KEY`:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Initialize schema and verify health after deploying:

```bash
python -m scripts.init_db
curl https://<your-domain>/health
```

> Note: Mobile browsers require HTTPS to access the device camera for QR scanning. Vercel and Render both provision TLS automatically.

## Security Model

- **Passwords**: Direct `bcrypt` hashing with SHA-256 + base64 pre-hashing for passwords longer than 72 bytes.
- **Sessions & CSRF**: `itsdangerous`-signed HttpOnly `SameSite=Lax` cookies, session rotation on sign-in, and per-session CSRF token validation on every state-changing `POST` route.
- **Rate limiting**: Sliding-window limits on login and QR submission endpoints (in-memory for single instances; swap to Redis for multi-instance traffic).
- **Proxy-safe subnet checks**: `X-Forwarded-For` is ignored when `TRUSTED_PROXY_HOPS=0` and walked from the right edge when `TRUSTED_PROXY_HOPS > 0`, preventing spoofed header bypasses.
- **QR token integrity**: HMAC-SHA256 tokens bind to `session_id`, rotating `nonce` (with brief previous-nonce grace), and expiry timestamp.
- **CSV & template safety**: Exported cells pass through formula neutralization, and JavaScript values embedded in templates use `| tojson`.

See [SECURITY.md](SECURITY.md) for reporting vulnerabilities and deployment checklists.

## API Routes

| Method & Route | Role | Purpose |
| --- | --- | --- |
| `GET /health` | Public | Database connectivity and runtime status |
| `GET/POST /student/login` | Public | Student authentication (roll number + password) |
| `GET/POST /teacher/login` | Public | Faculty/admin authentication (email + password) |
| `POST /logout` | Signed-in | CSRF-protected session sign-out |
| `GET /student/attendance/{roll_number}` | Student (owner) | Attendance rings, shortage alerts, calendar, history |
| `GET /student/attendance-data/{roll_number}` | Student (owner) | Monthly calendar JSON feed |
| `GET /student/scan-qr/{roll_number}` | Student (owner) | Mobile camera QR scanner |
| `POST /student/submit-attendance/{roll_number}` | Student (owner) | Rotating QR validation and check-in |
| `GET /teacher` | Faculty / Admin | Course hub, metrics, course and admin provisioning |
| `POST /teacher/courses` | Faculty / Admin | Create course/section |
| `POST /teacher/admin/faculty` | Admin | Create instructor or admin account |
| `GET /teacher/dashboard/{course_code}` | Course owner / Admin | Attendance summary, session launcher, history |
| `POST /teacher/courses/{course_code}/sessions` | Course owner / Admin | Start a rotating QR session |
| `GET /teacher/sessions/{session_id}/project` | Course owner / Admin | Full-screen projector QR view |
| `GET /teacher/api/sessions/{session_id}/qr` | Course owner / Admin | Rotating signed QR token & PNG payload |
| `GET /teacher/api/sessions/{session_id}/feed` | Course owner / Admin | Live checked-in headcount & roster JSON |
| `POST /teacher/sessions/{session_id}/control` | Course owner / Admin | Pause, resume, rotate, end, toggle subnet |
| `GET/POST /teacher/sessions/{session_id}/manual` | Course owner / Admin | Manual `Present` / `Excused` / `Absent` grid |
| `GET /teacher/courses/{course_code}/roster` | Course owner / Admin | Roster management & CSV import view |
| `POST /teacher/courses/{course_code}/roster/add` | Course owner / Admin | Enroll single student |
| `POST /teacher/courses/{course_code}/roster/import` | Course owner / Admin | Bulk CSV import with validation report |
| `POST /teacher/courses/{course_code}/roster/{student_id}/remove` | Course owner / Admin | Unenroll student from course |
| `GET /teacher/courses/{course_code}/export.csv` | Course owner / Admin | Download semester summary CSV |
| `GET /teacher/sessions/{session_id}/export.csv` | Course owner / Admin | Download single-session CSV |

## Architecture

| Area | Location |
| --- | --- |
| App entry, middleware, `/health`, error handlers | [main.py](main.py) |
| Configuration and PostgreSQL/SQLite engine | [app/config.py](app/config.py), [app/database.py](app/database.py), [app/models.py](app/models.py) |
| Route handlers | [app/routes/](app/routes/) |
| Attendance, QR, and seeding services | [app/services/](app/services/) |
| Auth, CSRF, bcrypt, proxy IP, rate limit helpers | [app/utils/](app/utils/) |
| Jinja2 templates & shared design system | [templates/](templates/), [static/](static/) |
| Database initialization CLI | [scripts/init_db.py](scripts/init_db.py) |
| Unit & integration test suite | [tests/](tests/) |

## Testing

Run the syntax check and full test suite:

```bash
python -m compileall -q main.py app scripts tests
APP_ENV=testing python -m unittest discover -s tests -v
```

In PowerShell:

```powershell
python -m compileall -q main.py app scripts tests
$env:APP_ENV="testing"; python -m unittest discover -s tests -v
```

## License

Released under the [MIT License](LICENSE).
