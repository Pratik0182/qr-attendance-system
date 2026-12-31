## Summary
- What changed and why.

## Security & Data Checks
- [ ] No secrets, `.env`, or real student records committed.
- [ ] State-changing routes enforce CSRF and RBAC checks.
- [ ] Database changes work with both SQLite and PostgreSQL.

## Verification
- [ ] `APP_ENV=testing python -m unittest discover -s tests -v` passes.
- [ ] UI changes checked on desktop and mobile viewports with zero console errors.
