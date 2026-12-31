---
name: security-review
description: Audit auth, RBAC, CSRF, rotating QR tokens, proxy IP handling, and CSV safety before shipping changes.
---

# Security Review Runbook

Check each boundary on every changed route or service:
1. **Authentication**: Passwords verified with `verify_password()`; sessions cleared on login before setting identity keys.
2. **Authorization (RBAC / IDOR)**: Student routes call `require_student_owner`; teacher routes call `require_course_access` or `_require_session_access`; admin actions verify `user.role == "admin"`.
3. **CSRF**: All POST/PUT/DELETE routes depend on `require_csrf`; forms include hidden `csrf_token` and fetch calls read `<meta name="csrf-token">`.
4. **QR anti-proxy**: Token checks HMAC signature, expiry (+ grace), session `status == "active"`, nonce in `{current_nonce, previous_nonce}`, enrollment, and optional subnet check.
5. **Proxy IP spoofing**: Uses `get_client_ip()` walking `X-Forwarded-For` from the right with `TRUSTED_PROXY_HOPS`. When `CAMPUS_ALLOWED_CIDRS` is set, it is authoritative.
6. **CSV & XSS**: Exports sanitize cells with `sanitize_csv_cell()`. JS embedded values use `| tojson`. No secrets or `.env` files tracked by git.
