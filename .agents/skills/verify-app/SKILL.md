---
name: verify-app
description: Run syntax checks, automated tests, health check, and headless UI verification for qr-attendance-system.
---

# Verify App Runbook

1. Run Python syntax compile check:
   `python -m compileall -q main.py app scripts tests`
2. Run the full unittest suite:
   `APP_ENV=testing python -m unittest discover -s tests -v`
3. Start the app with a disposable demo DB:
   `SEED_DEMO=1 DATABASE_URL=sqlite:///./data/verify.db python -m scripts.init_db`
   `SEED_DEMO=1 DATABASE_URL=sqlite:///./data/verify.db uvicorn main:app --port 8012`
4. Confirm `GET /health` returns HTTP `200` with `{"status": "ok"}`.
5. Check desktop (`1440x900`), tablet (`768x1024`), and mobile (`390x844`) views for zero horizontal overflow and zero console errors.
6. Remove temporary `data/verify.db` when finished.
