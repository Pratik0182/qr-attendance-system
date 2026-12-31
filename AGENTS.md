# AGENTS.md

Lean repository guide for coding agents working in `qr-attendance-system`.

## Working Rules
- **Karpathy**: Read callers and tests before editing, surface assumptions and trade-offs explicitly, keep diffs surgical.
- **Ponytail**: Make the smallest complete change that solves the problem. No speculative abstractions or extra frameworks.
- **Context7**: Verify current FastAPI, SQLAlchemy 2.0, bcrypt, Jinja2, and PostgreSQL driver APIs before introducing new patterns.
- **Evidence first**: Run verification commands and read actual output before claiming tests or UI flows pass.
- **Git hygiene**: Never run `git add -A`. Never commit `.env`, secrets, SQLite `.db` files, or real student data. Keep commit messages short, focused, and free of em dashes.

## Architecture Invariants
- All passwords use direct `bcrypt` hashing via `app/utils/security.py` (SHA-256 + base64 pre-hash for >72-byte passwords). Do not reintroduce `passlib`.
- Every state-changing POST route must depend on `require_csrf` (`app/utils/csrf.py`).
- Student routes must call `require_student_owner` so students cannot read or submit for another roll number.
- Teacher routes must call `require_course_access` (or `_require_session_access`) so instructors cannot access courses they do not own.
- Reverse-proxy IP extraction must use `get_client_ip()` (`app/utils/network.py`), which walks `X-Forwarded-For` from the right according to `TRUSTED_PROXY_HOPS`.
- `SEED_DEMO=1` is explicit opt-in only. Never auto-seed demo accounts in production.
- `Attendance` enforces `UniqueConstraint("session_id", "student_id")`. Manual edits must upsert rather than delete rows so QR audit timestamps are preserved.
- Database layer supports SQLite (local/tests) and PostgreSQL (`DATABASE_URL` normalized to `postgresql+psycopg://`). Always use `utcnow()` and `as_utc()` for timestamp comparisons.
- Exported CSV cells must pass through `sanitize_csv_cell()`.

## Exact Verify Commands
```bash
# Compile check
python -m compileall -q main.py app scripts tests

# Full unit & integration test suite
APP_ENV=testing python -m unittest discover -s tests -v

# Initialize local demo DB (PowerShell: set env vars first)
SEED_DEMO=1 python -m scripts.init_db

# Run dev server
SEED_DEMO=1 uvicorn main:app --reload
```
