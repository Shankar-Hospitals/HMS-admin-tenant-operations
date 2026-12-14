# Security review: A-01 to A-22 (task A-23)

Reviewed on 13 Dec 2026, on the A-21 stack (main plus PRs 49 to 52). The method was to read the code and to
inspect the routes the running FastAPI app registers. No penetration test was run. A-22 (MocDoc import) was
skipped by decision. Data migration is a separate activity.

## Summary

No P0 findings. Two findings should be fixed before production cutover (G4): **S-1** and **S-2**. Three need
settings at install time, covered in `docs/STANDALONE_DEPLOYMENT.md`. The rest are accepted or noted.

| # | Finding | Severity | Status |
| --- | --- | --- | --- |
| S-1 | Staff login (`/api/v1/auth/login`) has no rate limit or lockout in the API | Medium | nginx `hms_auth` zone (10/min per IP) in this PR; API-level lockout is a follow-up |
| S-2 | `must_change_password` is enforced only by the frontend; the backend accepts the token for every route | Medium | Follow-up task |
| S-3 | WebSocket token in the query string, and patient document token in the path, end up in nginx access logs | Low | Fixed in this PR: the HMS nginx site logs `/ws/` without the query and doesn't log `/api/public/v1/documents/` |
| S-4 | CORS `ALLOWED_ORIGINS` defaults to localhost, with `allow_credentials=True` | Config | Production `.env` must list only the HMS domain (deployment step 3) |
| S-5 | API docs (`/api/docs`, OpenAPI) | Config | Off when `ENVIRONMENT=production` (A-40). Set it. |
| S-6 | The master key now protects Aadhaar too (A-21); losing it loses that data | Config | Backed up separately from the dumps, never copied by the backup script (deployment step 4) |
| S-7 | Field-staff refresh and change-password have no per-user limit | Low | Covered by the nginx `hms_api` zone and the token requirement; accepted |
| S-8 | Rate limits other than OTP and field login fail open when Redis is down | Low | By design (A-08); the health check reports Redis down |

## What was checked

**Unauthenticated routes.** These are all the routes the app registers without an auth dependency, and each is
expected:

- staff `auth/login`, `refresh` and `logout`;
- patient OTP `send` and `verify`, plus `refresh` and `logout` (`/api/public/v1/{slug}/auth/...`);
- field `auth/login` and `refresh`;
- `GET /api/public/v1/documents/{token}`, a signed, expiring link (A-05a);
- the integration webhooks (MSG91 and Twilio, signature or secret checked; Razorpay, signature checked);
- the legacy `/api/v1/billing/razorpay/webhook`, which returns 410;
- `/health` and `/health/ready`.

**Tenant isolation.** The tenant comes from the verified JWT. `X-Tenant-Schema` has been removed entirely
(`middleware/tenant.py`). Public routes resolve the tenant from the active tenant `slug`. WebSocket connections
check the staff JWT's tenant, or the kiosk or display credential, against the path tenant (A-01). Webhooks resolve
the tenant from the verified endpoint id or the signed payload.

**Public and field API separation (A-08).** Patient and field tokens are signed with keys derived per audience
from `SECRET_KEY` (`core/client_tokens.py`). Staff `/api/v1` routes don't accept them.

**Rate limits.**
- Every `/api/public/v1/{slug}` route is limited per IP (`public_tenant` dependency).
- OTP send and verify are limited per IP and per phone, and fail closed.
- Document links are limited per IP.
- Field login is limited per IP and per user, and fails closed.
- `client_ip()` trusts `X-Real-IP` only from the local nginx, and the nginx site sets it.

**Sensitive data.**
- Aadhaar is optional, AES-256-GCM encrypted, and searchable only through an HMAC hash or its last 4 digits (A-21).
- API responses show only the masked value. The audit log redacts any key containing "aadhaar".
- SMS and WhatsApp logs mask phone numbers. No OTP, token or password is logged.
- Signed document links replace public file URLs (A-05a).
- `.env` and the master key file stay outside the repository.

**Money and concurrency.** These are covered by the earlier tasks' tests, on PostgreSQL:
- booking row locks;
- UHID allocation through a sequence, with 12 concurrent registrations (A-21);
- invoice totals, credit notes and cash-shift closing (A-14 to A-16).

**Payments.** Razorpay webhooks verify the signature before parsing. The tenant comes from the order notes, with a
fallback to the payment notes. An amount above the balance is rejected; a lower one is recorded as a part-payment
(A-14).

## Follow-ups (not changed in A-23)

1. **S-1:** a per-account failed-login counter in Redis, with a lockout and an audit event, alongside the nginx
   limit.
2. **S-2:** a backend dependency that rejects every route except `auth/change-password`, `auth/me` and `logout`
   while `must_change_password` is set, with a test.
3. Items carried over from the A-14 to A-21 reports:
   - refunds are not netted from cash-shift totals;
   - pharmacy refunds bypass credit notes;
   - `invoice.paid` is emitted twice;
   - doctors have no registration-number field, so the Schedule H register's OPD prescriber column is blank;
   - scheduled-drug returns are not shown in the register.
