# HMS Implementation Backlog

Programme start: Mon 30 Nov 2026. Week numbers below count from that date.
Track A = HMS gaps and features (MocDoc replacement). Track B = home service (starts week 3).

How to use: ask Claude Code for **one task ID at a time** (see `CLAUDE.md`). Tick the box when the
pull request is merged. "Gap n" refers to the architecture review findings.

Gates: G1 Fri 11 Dec (A-01..A-08, A-37) · G2 Fri 15 Jan (A-09..A-23, A-38..A-41) · G3 pilot Mon 18 Jan ·
G4 cutover Fri 5 Feb (+A-24, A-25) · G5 home service live Fri 26 Feb · G6 Fri 5 Mar (A-26..A-35).

---

## Track A — Foundations (weeks 1–2, gate G1)

### [x] A-00 Developer setup fixes — week 1, day 1
**Goal:** A fresh clone sets up and tests cleanly on a standalone server, with no manual workarounds.
**Context (found during server setup on 29 Nov):**
- `alembic/env.py` reads only the `DATABASE_URL` environment variable and otherwise falls back to a
  hard-coded `postgres:postgres@localhost:5432/hospital` URL in `alembic.ini`.
- `app/scripts/seed.py` fails on a fresh database: it creates the tenant schema after migrations ran, so
  the schema is empty when pharmacy seed data is inserted; it prints passwords only at the end, so a failure
  leaves users with unknown passwords; it is not safe to re-run.
- `pytest` cannot import `app` unless `PYTHONPATH` is set (CI sets it).
- `.env.example` mixes Docker-only variables (`POSTGRES_*`, `PGADMIN_*`) with app settings; the app's
  settings reject unknown keys, so a standalone setup fails.
- `tests/conftest.py` defaults to `localhost:5432/hospital` and otherwise uses the app's `.env` database,
  so tests can write into the dev database.
**Scope:**
- `alembic/env.py` takes the URL from `app.core.config.settings` (which loads `.env`); remove the
  credentials from `alembic.ini`.
- Seed: after creating a tenant schema, run tenant migrations for it (reuse the same code path the tenant
  onboarding API uses; if onboarding has the same gap, fix both), then seed; idempotent on re-run; print
  generated passwords only after a successful commit.
- `pytest.ini`: add `pythonpath = .`.
- Split config: root `.env.example` holds only settings the app reads (standalone is the primary setup);
  Docker-only variables move to `infra/.env.example` and stay optional. README describes the standalone
  setup first (native PostgreSQL + Redis, venv, uvicorn, Vite dev server).
- Tests require an explicit `TEST_DATABASE_URL` (or a DB name ending in `_test`) and refuse to run against
  any other database.
**Acceptance criteria:**
- On an empty database: `alembic upgrade head` then `python -m app.scripts.seed` succeeds; running the seed
  again makes no duplicates and exits cleanly.
- Onboarding a second tenant through the API creates a fully migrated schema (test).
- `pytest tests/ -q` works from `backend/` with no extra environment variables except the test DB URL.
- Test run against a database not named `*_test` is refused with a clear message.

### [x] A-01 Secure kiosk and display WebSocket access — week 1 — P0 security
**Goal:** No unauthenticated client can subscribe to tenant event channels.
**Context:** `backend/app/websocket/router.py` accepts `token == "kiosk"` for both `queue:update` and
`pos:payment`. `pos:payment` events carry patient name, UHID and amount. JWT path does not check token type.
**Scope:**
- Add a per-device kiosk credential (table of kiosk devices per tenant: id, name, hashed secret,
  allowed channels, is_active, last_seen). Admin endpoints to create (show secret once), list, revoke.
- `pos:payment` requires a valid kiosk credential or a staff access token for that tenant.
- `queue:update` requires the tenant display token, a kiosk credential, or a staff access token.
- Reject refresh tokens (`type != "access"`) on WebSocket.
- Update the frontend POS/kiosk page to use the device credential.
**Acceptance criteria (tests):**
- `token=kiosk` is refused on every channel.
- A revoked kiosk credential is refused; an active one connects only to its allowed channels.
- A refresh token is refused; an access token for another tenant is refused.
**Out of scope:** redesigning payment kiosk UX.

### [x] A-02 Move startup DDL into Alembic — week 1
**Goal:** Alembic is the only way the schema changes.
**Context:** `db/engine.py:init_db()` and `scripts/ensure_schema.py` add columns and indexes at startup;
`entrypoint.sh` runs both.
**Scope:** Write Alembic migration(s) that create everything those scripts add, idempotently for existing
databases. Remove the DDL from `init_db()` and delete `ensure_schema.py` from the entrypoint.
**Acceptance criteria:**
- Fresh database: `alembic upgrade head` alone produces the same schema as before (compare with a schema
  dump in a test or CI step).
- Existing staging database upgrades without error.
- CI "all tenant schemas at sole head" check still passes.

### [x] A-03 Transactional outbox — week 1
**Goal:** Every business event is recorded durably in the same transaction as the change.
**Scope:**
- Tenant table `outbox_events`: id, event_type, aggregate_type, aggregate_id, payload (JSONB),
  created_at, available_at, attempts, last_error, processed_at, status (pending|processing|done|dead).
- Helper `emit_event(session, event_type, aggregate, payload)` — adds a row, never commits.
- Emit from: appointment booked / rescheduled / cancelled / checked in; visit closed; invoice paid.
- Keep the existing WebSocket broadcasts.
**Acceptance criteria:**
- Booking writes exactly one `appointment.booked` event; a rolled-back booking writes none.
- Payload contains IDs only plus non-sensitive fields (no phone, no name).

### [x] A-04 Worker process — weeks 1–2 — depends A-03
**Goal:** All background work runs outside the API process.
**Scope:**
- `app/worker/` entry point (`python -m app.worker`), run as its own process: a systemd unit
  (`infra/systemd/hms-worker.service`) for the standalone server; optionally a `worker` service in
  `infra/docker-compose.yml` for later container use.
- Outbox consumer: polls each active tenant schema, claims rows with `FOR UPDATE SKIP LOCKED`, dispatches
  to registered handlers, retries with exponential backoff, marks `dead` after N attempts.
- Simple scheduler for periodic jobs (cron-like, tenant-aware).
- Move `routing_expiry_loop` from `main.py` lifespan into the worker.
**Acceptance criteria:**
- Two worker instances never process the same event twice (test with concurrent claims).
- A handler that raises is retried, then marked dead with the error recorded.
- The API process (uvicorn) starts no background loops.

### [x] A-05 Notification service on MSG91 — week 2 — depends A-04
**Goal:** All patient messages go through MSG91 with delivery tracking and SMS fallback.
**Context:** `core/sms.py` sends via synchronous Twilio inside async handlers (gap 1). MSG91 adapter
(`integrations/msg91.py`) supports one SMS template and no WhatsApp (gap 4).
**Scope:**
- Template registry (tenant table + admin API): `template_key` (e.g. `appt_confirmed`, `appt_reminder`,
  `doctor_delayed`, `doctor_unavailable`, `appt_rescheduled`, `appt_cancelled`, `otp`, `home_visit_*`),
  channel, MSG91 template/flow ID, WhatsApp template name, ordered variable names, language.
- Extend the MSG91 adapter: WhatsApp template send (with quick-reply buttons) and SMS flow send by template.
- `notifications` table: appointment_id/patient_id, template_key, channel, status
  (queued|sent|delivered|read|failed), provider_message_id, error, timestamps.
- `send_notification(patient, template_key, variables, channels=["whatsapp","sms"])` enqueues via the outbox;
  the worker sends WhatsApp first and falls back to SMS when WhatsApp fails or is undelivered after a
  configurable delay.
- Webhook endpoint for MSG91 delivery reports and inbound replies (signed/secret-verified, tenant resolved
  from route), updating `notifications` and emitting `notification.reply_received`.
- Replace Twilio usage for patient messages (booking confirmation, welcome, prescription) with templates.
  Staff credential messages may stay on the existing path for now but must not block the event loop.
**Acceptance criteria:**
- Booking produces a queued notification; worker sends it via a mocked MSG91 client.
- WhatsApp failure triggers SMS fallback once; no duplicate SMS on retry.
- Delivery webhook updates status; unknown/invalid signature is rejected.
- No synchronous HTTP call remains in any `async def` route (grep test or lint rule).

**Risks and follow-ups after A-05 (merged in #22) — for planning.** Each item: risk → fix → suggested home.

*Before patient messages go live (setup, no code):*
1. **MSG91 formats untested against a real account.** The WhatsApp bulk request
   (`integrations/msg91.py::send_whatsapp_template`) and the report fields read by
   `services/notification_webhooks.py` follow MSG91's documentation only.
   → Fix: in MSG91 TEST mode send each template once (WhatsApp + SMS), capture real delivery-report and
   button-reply webhook bodies, and adjust `_ID_KEYS` / `_STATUS_KEYS` / `_STATUS_MAP` and the request
   shape; add the captured bodies (with phone numbers removed) as test fixtures. → Small task before G3 pilot.
2. **Nothing is sent until each tenant is configured.** → Per tenant: register templates
   (`POST /api/v1/notification-templates` for `appt_confirmed`, `patient_welcome`, `prescription_ready`, both
   channels), set the MSG91 connection's `whatsapp_integrated_number` and `webhook_secret`, select MSG91 for the
   `WHATSAPP` and `SMS` routes, set `PUBLIC_BASE_URL` in `.env`, and configure the MSG91 webhook URL with the
   `X-HMS-Webhook-Secret` header. → Add to the go-live runbook (A-24/A-25); consider a seed for default templates.
3. **Worker must run in production** (A-04): install and enable `infra/systemd/hms-worker.service`, otherwise no
   message is sent and patient routes do not expire. → Go-live runbook.

*Security / data:*
4. **`/uploads` is publicly served** (`app.main` mounts it) and in-house prescription/invoice PDFs live under
   `uploads/documents/`; anyone with a file name can download a patient document.
   → Fix: move `LocalFileDocumentStorage` root outside the mounted directory (or exclude `documents/` from the
   mount) and serve documents only via staff endpoints or the signed link. → New small P1 security task, soon.
5. **Staff-credential SMS logs phone numbers** (`core/sms.py`, "Credentials sent ... to <phone>").
   → Fix: log user id / masked number only; longer term move staff credentials to MSG91 templates too.
   → Small task, or with A-08.
6. **`notifications.variables` stores patient first name and UHID** (tenant schema, not the outbox).
   → Accepted for now; if needed, render variables at send time from IDs instead, or purge variables after
   delivery (retention job in the worker). → Decide during DPDP/retention review.
7. **Public rate limiter fails open** if Redis is down (`core/rate_limit.py`).
   → Fine for document links; A-08 must decide fail-closed for OTP send/verify. → A-08.
8. **MSG91 webhook has no rate limit** (secret-protected, like the Razorpay webhook). → Optional: per-endpoint
   limit using `hit_rate_limit`. → With A-08.

*Correctness / schema:*
9. **Model vs migration drift.** A-05 found `prescriptions.consultation_id/doctor_id/status` declared in the model
   but never migrated (fixed in 0099). Other tables may have the same problem; SQLite tests hide it because they
   build tables from the models. → Fix: a test that migrates a fresh tenant schema to head and compares every
   tenant model's columns with the database (fail on any difference); fix what it finds in one migration.
   → New task, high value, before G2.
10. **0099 downgrade** drops the three `prescriptions` columns even on databases that had them before 0099.
    → Only matters if someone downgrades; note in the runbook (do not downgrade past 0099 on production).
11. **Patient prescription PDF has less content** than the old Cloudinary PDF (no diagnosis, notes, lab tests,
    follow-up): it renders the OPD snapshot only. → Decide with doctors; if needed, add those fields to the
    snapshot captured at consultation completion (`consultation_completion._document_snapshot`) and to
    `prescription_pdf_service`. → OPD/pharmacy task (weeks 5–6).
12. **Notification stuck `queued`** if its outbox event goes `dead` for a reason other than an SMS rejection
    (e.g. repeated PDF generation failure). → Fix: worker job that marks notifications `failed` when their event
    is `dead`, plus an admin list of failed notifications. → With A-06/A-07 or reports.

*Functional gaps (expected, already planned elsewhere):*
13. Reschedule / cancel / reminder / doctor-delayed messages are not emitted yet (template keys exist).
    → Appointment tasks (A-09+); reminders need a scheduled job.
14. `notification.reply_received` is emitted but nothing acts on it. → Planned reply-handling task (reschedule /
    cancel from the button).
15. No frontend for the template registry (API only). → Small frontend task with tenant admin screens.
16. **A-08 overlap:** A-05 created `/api/public/v1` (router in `app/api/public/v1/`) and the Redis limiter
    `core/rate_limit.py`. A-08 should extend these rather than add a second public router; the document route has
    no tenant slug because the tenant comes from the signed token.

*Carried over from earlier tasks:*
17. Pharmacy billing still stores money as `float` (e.g. `invoice.paid_amount = float(total)`) → Decimal, with the
    billing tasks (weeks 3–6).
18. Lab reports still upload to Cloudinary (`api/v1/lab.py`, now off the event loop). → Move to in-house storage
    + signed links like prescriptions when lab is next touched (decision 1 Dec: keep documents in-house).

### [x] A-05a Document exposure, log hygiene and schema guard — week 1 — follow-up to A-05 (risks 4, 5, 9)
**Goal:** Close the patient-document exposure found in A-05 and stop model/migration drift from recurring.
**Scope:**
- `/uploads` static mount serves only an allow-list of public subdirectories (`tenant-logos`); everything else —
  in particular `documents/` (prescription and invoice PDFs) — returns 404, including path tricks.
  Documents stay where they are (no file moves); they are reachable only via staff endpoints or signed links.
- Staff-credential SMS/WhatsApp helpers (`core/sms.py`) log masked phone numbers only.
- Schema guard test: migrate a fresh tenant schema to head and compare with the tenant models. Missing tables
  and missing columns always fail. Column type and nullability differences fail unless listed in a recorded
  baseline of the differences known on 1 Dec (fixing those is a follow-up). Index/constraint naming is out of scope.
**Out of scope:** fixing the baseline type/nullability differences (needs data checks), index/FK naming
differences, moving document files, lab reports on Cloudinary.
**Acceptance criteria:**
- A file under `uploads/documents/` cannot be fetched via `/uploads/...` (including `..`, encoded and double-slash
  paths); tenant logos still load.
- No phone number appears in log output of the credential helpers (success, failure, not-configured paths).
- The guard test fails when a model column is missing from the migrated schema and when a new type/nullability
  difference appears; it passes on the current head.

### [x] A-06 Facilities master — week 1 — depends A-02
**Scope:** Tenant table `facilities` (id, code, name, address, timezone, is_active). Migrate existing
`facility_id` values to a default facility row and add FKs where the column exists. Add `facility_id` to
`doctor_schedules` and `appointments`. Admin CRUD API.
**Acceptance criteria:** availability can be filtered by facility; existing data belongs to the default
facility after migration; tests for both.
**Done (#24):** migration 0100 — default facility `MAIN` with id = tenant id; all existing `facility_id` values
merged into it (NULL kept on tenant-wide config tables); FKs on every `facility_id` column (31 in dev).
`appointments.facility_id` is added here, so A-07 doesn't need to add it again.
**Follow-ups:** (1) login still derives the facility from `pharmacy_locations` and gives none when there are none;
fall back to the default facility. (2) Availability uses the tenant timezone, not `facilities.timezone`.
(3) Run 0100 on a copy of staging data before production (it rewrites facility ids; a unique constraint that
includes `facility_id` with rows under two old ids would fail the migration). (4) Tokens issued before 0100 may
carry an old pharmacy facility id until they expire or the user logs in again.

### [x] A-07 Appointment model extension — week 2 — depends A-06
**Scope:**
- New columns: `channel` (desk|phone|web|app|home), `appt_type` (opd|walkin|home|tele), `facility_id`,
  `status` adds `held`, `hold_expires_at`, `original_slot_time`, `expected_time`, `disruption_id`,
  `cancel_reason`, `cancelled_by`, `cancelled_at`, `slot_kind` (slot|overflow).
- Data migration: map old `type` (walkin|phone|online) to channel/type.
- Remove duplicated slot logic in `api/v1/appointments.py` (`_doctor_slot_times`, `_slot_generator`) in
  favour of `services/doctor_availability_service.py`.
- Fix N+1 in list (batch-load patients and doctors).
- Status history table `appointment_status_history` (from, to, actor, reason, at).
**Acceptance criteria:** existing appointment tests pass unchanged; new fields round-trip through API;
list of 200 appointments issues a constant number of queries.
**Done (#25):** migration 0101; old `type` kept and mapped both ways; `GET /appointments/{id}/history`; cancel takes
an optional reason; list batch-loads patients/doctors (≤ 4 queries) and its date filter now uses the tenant timezone
for the whole local day (it stopped at 23:00 IST).
**Follow-ups:** (1) `held` is reserved but nothing creates it; a held appointment counts against capacity → release
of expired holds in A-11. (2) `disruption_id` has no FK until `schedule_disruptions` exists (A-12). (3) Appointments
from before A-07 have no history rows. (4) No endpoint sets `confirmed`, `completed` or `no_show` yet. (5) Booking
still also takes an in-process `asyncio.Lock` besides the PostgreSQL row lock → remove when booking is next touched.

### [x] A-08 Public and field API foundation — week 2 — depends A-05
**Scope:**
- Router groups `/api/public/v1/{tenant_slug}/...` and `/api/field/v1/...`; tenant resolved from slug
  (public) or token (field); add `slug` to tenants.
- Patient auth: `POST otp/send`, `POST otp/verify` via MSG91 → short-lived patient access token
  (`role=patient`, `patient_ids` the phone may act for) + refresh token. Phone with several patients
  (family) returns the list to choose from.
- Field-staff auth: `role=field_staff` users with device binding (device id registered at first login).
- Rate limiting (Redis): OTP send per phone and per IP; verify attempts; general per-IP limit on public routes.
- Middleware: patient/field tokens are rejected on `/api/v1/*`; staff tokens rejected on public routes.
**Acceptance criteria:** tests for OTP flow (mocked MSG91), rate-limit lockout, cross-route token rejection,
tenant slug isolation.
**Done (#26):** migration 0102. Decisions: HMS generates the OTP (HMAC stored), the worker sends it through the
tenant's MSG91 OTP template via the outbox, verification is local (no MSG91 call from a handler); OTP send/verify and
field login limits **fail closed** (503 without Redis; settles A-05 risk 7), the general public per-IP limit fails
open; Indian 10-digit mobiles only; patient/field tokens use their own derived signing keys; slug back-filled from
the schema name, nullable (no slug = not reachable publicly).
**Follow-ups:** (1) MSG91 webhook rate limit (A-05 risk 8) not added. (2) Show/edit `slug` in super-admin tenant
APIs and UI. (3) No field-staff logout endpoint (device release / password change end sessions). (4) OTP is sent on
the worker's next poll (default 2 s) and only if the tenant's MSG91 SMS route + OTP template are configured →
go-live runbook. (5) `test_pf1_migration_contract` leaves the public schema at 0093 for later tests (test hygiene).

## Track A — Appointments (weeks 3–4)

### [x] A-09 Walk-ins through appointments with overflow — week 3 — depends A-07
**Scope:**
- `overflow_capacity` per schedule session.
- Walk-in registration (reception visit/queue flow) creates an appointment `appt_type=walkin`: takes the
  next free slot in the current session if any (`slot_kind=slot`), else uses overflow (`slot_kind=overflow`);
  refuse with a clear message when both are full (with supervisor override + reason).
- Online availability excludes slots consumed by walk-ins.
**Acceptance criteria:** walk-in consumes a free slot; with none left it uses overflow; overflow full →
refused; override recorded; concurrent walk-ins never exceed slot + overflow capacity.
**Done (#27):** migration 0103 (`overflow_capacity`, default 0). Decisions (2 Dec): the walk-in uses the session in
progress, else the next one today, and the slot in progress counts as free; the override is open to receptionists (and
hospital admins) with a mandatory reason, recorded in status history + audit `WALKIN_OVERRIDE`; with no session left
today the walk-in is registered as overflow without a capacity check (receptionist/doctor discretion). Fixed on the way:
`POST /api/v1/queue` never set `visits.facility_id` (NOT NULL since 0092), so walk-in registration failed on PostgreSQL.
**Follow-ups:** (1) Reception UI: show the 409 `walkin_session_full` message and offer the override reason (today a
failed issue shows nothing). (2) Existing sessions have `overflow_capacity = 0` → admins set values before pilot.
(3) Walk-in session is not matched to the receptionist's facility (login token facility unreliable, A-06 follow-up 1).
(4) Check production/staging logs for failed walk-in registrations since 0092.

### [x] A-10 Appointment lifecycle completion — week 3 — depends A-05, A-07
**Scope:** no-show endpoint; worker job marks past-day unattended appointments `no_show`;
`ConsultationCompletionService` marks the linked appointment `completed`; reschedule and cancel send
templates; every transition writes status history and an outbox event.
**Acceptance criteria:** each terminal state reachable and tested; illegal transitions refused.
**Done (#28):** no migration. Transition rules enforced in `set_status()` (completed, cancelled, no_show terminal;
illegal reschedule/cancel/no-show → 400). `POST /appointments/{id}/no-show` only after the slot time; worker job
`appointment_no_show` (15 min, per tenant) marks earlier-local-day scheduled/confirmed appointments without a visit.
"ConsultationCompletionService" is `complete_consultation()`: it marks the appointment completed (records checked_in
first if the visit was opened without check-in; leaves cancelled/no_show alone). Reschedule/cancel queue
`appt_rescheduled`/`appt_cancelled` (not for walk-ins; cancel reason never sent). Behaviour change: a no_show
appointment can no longer be rescheduled or cancelled.
**Follow-ups:** (1) Register `appt_rescheduled` and `appt_cancelled` templates per tenant (go-live runbook).
(2) `POST /api/v1/queue` with an `appointment_id` doesn't mark the appointment checked_in (completion now covers it).
(3) Frontend no-show button. (4) A wrongly marked no-show can't be undone (terminal) → decide if an admin correction is
needed.

### [x] A-10a Follow-ups before A-11 — week 3 — follow-up to A-05, A-06, A-08, A-09, A-10
**Goal:** Close the small follow-ups that affect the pilot or A-11 before starting A-11 (agreed 2 Dec).
**Scope:**
1. Login: when the tenant has no single active pharmacy facility, the token's `facility_id` falls back to the
   default facility (A-06 #1; appointment check-in returns 403 without it).
2. `POST /api/v1/queue` with an `appointment_id`: the appointment must belong to the patient and allow check-in;
   it is marked `checked_in` (history + `appointment.checked_in`) (A-10 #2).
3. Worker job: a notification still `queued` whose `notification.requested` event is `dead` becomes `failed`
   (A-05 #12; reminders in A-11 multiply notification volume).
4. Rate limit on the MSG91 webhook, per client IP, fail open (A-05 #8, A-08 #1).
5. Test hygiene: `test_pf1_migration_contract` restores the database to head (A-08 #5).
6. Reception (frontend): a refused walk-in shows the "session full" message and lets the receptionist enter an
   override reason; other issue errors are shown (A-09 #1).
7. Doctor schedules (frontend): overflow capacity on new sessions and editable on existing ones (A-09 #2).
8. Appointments (frontend): "No-show" button for past scheduled/confirmed appointments (A-10 #3).
9. Undo a wrong no-show: hospital admin, same tenant-local day as the slot, reason required → back to
   `scheduled`; history, outbox event and audit (A-10 #4). Backend + button.
**Acceptance criteria:** each item covered by a test (backend pytest; frontend vitest for 6–9 where logic is
testable); full backend suite and frontend lint/type-check/unit tests green.
**Done (#29):** no migration. Closes A-05 #8 and #12, A-06 #1, A-08 #1 and #5, A-09 #1 and the UI part of #2,
A-10 #2, #3 and #4. Decisions: login facility = the only active pharmacy facility, else the default facility; undo
no-show = hospital admin, same tenant-local day, reason required (separate correction path; `no_show` stays terminal
otherwise); MSG91 webhook limit 600/min per IP, fails open.
**Follow-ups:** (1) Frontend `tsc` has 3 errors already on main (`UsersAdminPage.tsx` zod `required_error`,
`authStore.test.ts`), so `npm run build` likely fails → small fix. (2) Reception issue dialog has no page test (helper
tested only). (3) "Undo no-show" uses `window.prompt` for the reason → proper dialog when the page is next touched.

### [x] A-10b Frontend build fix and go-live runbook — week 3 — follow-up to A-10a
**Goal:** `npm run build` works again on main; all go-live setup steps collected in one document (agreed 2 Dec).
**Scope:**
- Fix the TypeScript errors that stop `npm run build` (`tsc -b`): zod 4 removed `required_error`
  (`UsersAdminPage.tsx`); `authStore.test.ts` used Node's `Buffer`, which the app's TS config does not include.
  No behaviour change.
- `docs/GO_LIVE_RUNBOOK.md`: servers and processes, migrations, MSG91 verification, per-tenant setup (connection,
  routes, webhook, templates, slug), data setup (schedules, overflow), checks after go-live, known limitations.
**Acceptance criteria:** `npm run build`, `type-check`, lint and unit tests green; runbook covers every open
ops/setup follow-up in this backlog.
**Done (#30):** `npm run build`, type-check, lint and unit tests green again; `docs/GO_LIVE_RUNBOOK.md` added (keep it
current: each task that adds a setup step updates it). Closes A-10a #1.
**Follow-ups:** (1) No systemd unit for the API in `infra/systemd/` (worker only). (2) CI (`task7-e2e.yml`) runs only
on manual dispatch and its last runs failed → make it green and run it on pull requests before the pilot.

### [x] A-11 Holds, confirmations and reminders — week 3 — depends A-05, A-07
**Scope:** `hold` → `confirm` flow with `hold_expires_at` (default 5 min); worker releases expired holds;
reminders day before (configurable time) and 2 h before; no reminder for cancelled/checked-in.
Also (decided 2 Dec): remove the in-process `asyncio.Lock` from booking (A-07 #5; the PostgreSQL row lock stays);
worker job clears `notifications.variables` **30 days** after a notification is sent or failed (template key,
status and timestamps kept for audit) (A-05 #6, data minimisation).
**Acceptance criteria:** held slot unavailable to others until expiry; expired hold frees capacity;
reminders scheduled and skipped correctly; variables cleared after 30 days and not before.
**Done (#31):** migration 0104 (reminder markers, held-expiry index). `POST /appointments/holds` and
`POST /appointments/{id}/confirm` (confirm takes the schedule lock; expired → 409); `occupies_capacity()` makes an
expired hold free its place at once in availability, booking, reschedule and walk-ins; worker jobs
`appointment_hold_expiry` (1 min), `appointment_reminders` (5 min; day before from 18:00 tenant time, and 2 h before;
not for appointments booked after the reminder was due) and `notification_variables_retention` (30 days). In-process
booking lock removed; the SQLite booking concurrency test moved to PostgreSQL. Closes A-07 #1 and #5, A-05 #6.
**Follow-ups:** (1) Reminder timing is one `.env` setting for all hospitals → per-tenant column if hospitals differ.
(2) Both reminders share `appt_reminder`. (3) Nothing sets `confirmed` yet (reply buttons, A-12). (4) Public hold
flow for the website is A-24.

### [x] A-05b Vendor-neutral patient messaging — week 4 — depends A-05, A-08; before A-12 and the pilot (G3)
**Decision (2 Dec):** each hospital has its own messaging account and may use a different vendor (MSG91, Twilio, …);
the hospital admin enters the account details and templates. Other vendors are added later as enhancements.
**Context:** vendor credentials per hospital (Integrations admin) and the vendor per channel (communication routes)
already exist; patient-message delivery, OTP and delivery reports are MSG91-only, and templates store
MSG91-specific ids (`msg91_template_id`, `whatsapp_template_name`).
**Scope:**
- Templates per vendor: `notification_templates` records the vendor and that vendor's template reference (plus the
  DLT template id for Indian SMS); migrate existing MSG91 rows.
- A provider interface for template messages (WhatsApp, SMS) and OTP; adapters for MSG91 (existing code) and Twilio
  (async — no synchronous Twilio client in async code). Delivery uses the vendor selected for the channel.
- Patient OTP sent through the SMS channel's vendor.
- Delivery-status webhook for Twilio (signature-verified), alongside MSG91's.
- Template admin screens (frontend): list, create, edit, deactivate per vendor and channel, showing the variables each
  template key needs (A-05 #15).
- Update `docs/GO_LIVE_RUNBOOK.md` (per-vendor setup).
**Out of scope:** vendors other than MSG91 and Twilio; staff credential messages.
**Acceptance criteria:** the same notification is sent via MSG91 or Twilio depending on the tenant's route (mocked
providers); OTP via either vendor; Twilio status webhook updates status and rejects a bad signature; templates
managed from the UI; existing MSG91 templates keep working after the migration.
**Done (#32):** migration 0105 (templates get `provider`, `provider_template_ref`, `dlt_template_id`; old MSG91 id
columns folded in and dropped; one template per key/channel/language/vendor). Common `send_template` interface with the
MSG91 mapping and a new async Twilio adapter (Content templates); vendor chosen from the tenant's channel route; OTP via
MSG91's OTP service or the tenant's `otp` template (Twilio); signed Twilio status webhook; `GET
/notification-templates/keys`; Admin → Message Templates screen. Legacy MSG91 template fields still accepted. Closes
A-05 #15.
**Follow-ups:** (1) Twilio WhatsApp buttons carry no per-message payload → A-12 reply handling must match Twilio
replies on the replied-to message id. (2) `dlt_template_id` stored for reference only. (3) Staff credential SMS still
uses the synchronous Twilio client (`core/sms.py`). (4) Verify the Twilio request format against a real test account
(runbook, next to the MSG91 check). (5) Rehearse 0105 on staging data (moves template ids).

### [x] A-12 Doctor disruption handling — week 4 — depends A-10
**Scope:**
- `schedule_disruptions` (doctor, facility, type delay|block|leave, start/end, delay_minutes, reason_internal,
  created_by, cancelled_at). Block/leave also create schedule exceptions.
- Impact preview endpoint: affected appointments split by checked-in / not arrived.
- Apply: delay → update `expected_time`, send `doctor_delayed`; block/leave → mark affected, send
  `doctor_unavailable` with buttons (reschedule / other doctor / cancel); bulk actions for staff.
- Handle `notification.reply_received`: reschedule to next free slot, move to chosen doctor, or cancel.
- Throttle: max one delay message per patient per 30 min unless time moves ≥ 15 min.
- Undo disruption → "doctor available" message.
- Front desk screen in React.
**Acceptance criteria:** tests for each type, throttle, reply handling, undo; checked-in patients not messaged.
**Done (#33):** migration 0106 (`schedule_disruptions`; appointments get `disruption_reply`,
`disruption_notified_at`, `delay_notified_at`, `delay_notified_expected_time`; `disruption_id` becomes an FK, ON DELETE
SET NULL). `/api/v1/schedule-disruptions` (preview, create, list, affected appointments, undo, bulk
reschedule/cancel, alternatives, move); receptionist and hospital admin manage, a doctor sees their own. Delay sets
`expected_time` and sends `doctor_delayed`; block/leave add a schedule exception and send `doctor_unavailable`; undo
sends `doctor_available` to patients still waiting. Replies: `reschedule` → next free slot within 7 days, else flagged;
`other_doctor` → flagged with alternatives for staff; `cancel` → cancelled. Twilio replies matched on the replied-to
message id (button ids `reschedule`, `other_doctor`, `cancel`). No reply → stays scheduled and flagged, no reminders,
no automatic no-show. Checked-in patients never messaged. Front desk → Doctor Disruptions screen.
**Follow-ups:** (1) The 30-minute delay throttle is per appointment, not per patient (a patient with two appointments
in the window can get two messages). (2) Times on the screen use the browser's timezone, not `tenant_timezone()`.
(3) Checked-in patients are only listed as "tell at the desk"; no in-app prompt. (4) Verify the `doctor_*` templates
and reply webhooks against real MSG91 and Twilio accounts (runbook). (5) 0106 adds an FK on `appointments`; rehearse on
staging data.

### [x] A-12b Menu regrouping and Operations Manager role — done on main (2026-12-02)
**Scope (agreed in chat):** regroup the menu into standard HMS modules (labels/grouping only); new role
`operations_manager`: monitors operations, no clinical content, no billing/revenue (PO and stock values stay
visible), manages doctor schedules & slots, doctor disruptions, nurse roster and indent approval.
**Done:** menu regrouped (d62e5c8). Role added to the agreed endpoints only (exact allow-list test); dashboard
returns no revenue/invoice figures for the role; migration 0107 grants view-only pharmacy stock and purchasing
permissions; screens opened by the role hide their action buttons and show a "View only" note; Queue never loads
invoices for it. Staff Users can create the role.
**Follow-ups:** (1) ~~WebSocket channels are not role-filtered~~ — fixed on main: staff tokens reach only their
role's channels (`STAFF_CHANNEL_ROLES`; `pos:payment` = hospital_admin, receptionist, billing_officer). (2) Recall detail lists affected patients/dispensings
(patient-safety list) under `PHARMACY_RECALL_VIEW`, which the role has. (3) No lab or pharmacy dispensing screen
for the role (results and prescriptions are clinical); it sees lab and pharmacy workload as dashboard counts.
(4) Goods Receipts shows the list only for the role (receipt detail sits in the receive form).
(5) Pages that other non-writing roles open (nurse, doctor) still rely on the backend to refuse actions; only the
operations manager gets the view-only treatment.

## Track A — Review follow-ups (week 2; from the main-branch review of 3 Dec 2026, HEAD 40a3ac2)

Found by running the full suite on main (928 backend tests, 140 frontend tests, all passing) and checking the
"Git Main Branch Analysis" findings against the code. Most of that document's recommendations are already in
this backlog (A-13..A-36, B-xx); only the gaps below are new. Do them in order; A-37 first so every later task is
checked by CI on main.

### [ ] A-37 CI on main — week 2 — before G1
**Scope:** `.github/workflows/task7-e2e.yml` (rename to `ci.yml`) runs only on `phase1-stabilization` branches,
so nothing checks main. Trigger on `pull_request` to `main` and `push` to `main` (keep `workflow_dispatch`).
Replace the hard-coded `alembic upgrade 0088` / `0087 → 0088 → 0089` steps with version-agnostic checks:
fresh DB `upgrade head`; exactly one head; `downgrade -1` then `upgrade head` round trip. Keep the existing
backend pytest, frontend type-check/lint/unit/build and Playwright jobs unchanged.
**Acceptance criteria:** a PR to main runs the workflow and it passes on current main; adding a second Alembic
head makes it fail; no migration revision numbers appear in the workflow file.
**Out of scope:** new tests; branch-protection settings (Ops sets "require CI" on main after this merges).

### [ ] A-38 Audit log reliability and trusted client IP — week 2 — depends A-37 — high-risk: tenant middleware
**Scope:** `app/middleware/audit.py`: (1) a failed audit write is currently logged at DEBUG and lost; log at
ERROR (no patient data in the message) and count failures so A-40/A-23 monitoring can alert on them;
(2) the test run shows `coroutine 'AsyncSession.close' was never awaited` on the failure path — fix session
cleanup; (3) `ip_address` is taken from `X-Forwarded-For` as sent by the client, so it can be forged. Use the
existing `app/core/rate_limit.client_ip()` instead, which trusts `X-Real-IP` only from the local nginx.
**Acceptance criteria:** tests: forged `X-Forwarded-For` / `X-Real-IP` from a non-local peer is ignored; `X-Real-IP` from
the local nginx is recorded; a failing audit write logs at ERROR and increments the counter; no un-awaited
coroutine warnings from the audit middleware in the suite.
**Out of scope:** moving audit writes to the outbox; business audit events in `audit_service`.

### [ ] A-39 Payments use the hospital's own Razorpay connection — week 2–3 — depends A-37 — high-risk: payments
**Scope:** hospitals can store Razorpay credentials (`tenant_provider_connections`, `capability='payment'`), but
every payment path still uses the global `settings.RAZORPAY_KEY_ID`: `main.py` (`/api/v1/billing/config`,
which also has no auth dependency), `api/v1/billing.py`, `api/v1/pharmacy.py`, `api/v1/queue.py`,
`api/v1/appointments.py`. Add one resolver in `tenant_integration_service` that returns the tenant's active
Razorpay key id/secret for the current environment (LIVE, else TEST); use it in all five places and for order
creation in `core/razorpay_service`. Move `/billing/config` into the billing router behind staff auth (keep
the path). Global settings stay only as a fallback when `ALLOW_GLOBAL_RAZORPAY_FALLBACK=true` (default false
in production), with a WARNING log.
**Acceptance criteria:** two tenants with different Razorpay keys each get their own key id in config, POS,
pharmacy and appointment payment responses; webhook verification still uses the tenant-resolved secret;
unauthenticated `/api/v1/billing/config` → 401; with no tenant connection and fallback off, payment endpoints
return a clear 409 "payments not configured" instead of calling Razorpay.
**Out of scope:** different providers per facility or department (A-43).

### [ ] A-40 Health, readiness and production API docs — week 2–3 — depends A-37 — part of A-23 pulled forward
**Scope:** keep `/health` as liveness. Add `/health/ready`: checks PostgreSQL (`SELECT 1`), Redis (`PING`) and
the worker (the worker writes a heartbeat key to Redis every loop with a TTL; ready fails if it is missing);
returns 503 with the failing component names and no secrets. Swagger/ReDoc/OpenAPI are always on: disable them
when `ENVIRONMENT=production` unless `EXPOSE_API_DOCS=true`. Keep them on in dev, test and E2E (CI uses
`/api/openapi.json`).
**Acceptance criteria:** tests for ready-OK, DB down, Redis down, stale worker heartbeat; docs routes 404 in
production settings and 200 in test settings; `docs/DEPLOYMENT.md` and the nginx/systemd notes point health
checks at `/health/ready`.

### [ ] A-41 Repo and documentation hygiene — week 2 — no code behaviour change
**Scope:** move root `test_onboard.py`, `test_pharmacy*.py` into `backend/tests/` if still valid (else delete
with a note), delete `debug_migration.py`; `docs/DEPLOYMENT.md`, `docs/RELEASE_A_*.md` reference migration
0089 — replace fixed revision numbers with "alembic heads / upgrade head"; update `docs/RBAC_MATRIX.md` for
`operations_manager` and current roles, and add a test that every role in the code appears in the matrix;
make the test suite set a test integration master key itself (today
`test_worker_a04.py::test_api_lifespan_starts_no_background_loops` fails unless `INTEGRATION_MASTER_KEY` is
exported).
**Acceptance criteria:** repo root has no test or debug scripts; full suite passes with only
`TEST_DATABASE_URL` set; RBAC matrix test passes.

### Additions to existing tasks (from the same review)
- **A-23:** add (1) an authorization test for the public `/pos/:tenantSchema` and `/display/...` routes: with no
  or a revoked kiosk credential nothing is received; (2) review the MSG91 webhook rate limit, which fails open
  when Redis is down — confirm signature checking still blocks forged calls and log when the limit is bypassed.
- **A-22:** the MocDoc dedup rule (phone + name + DOB) should also be used at registration: today
  `patients._find_duplicate_candidates` matches only phone or Aadhaar.

## Track A — Review follow-ups, later (after A-16 / A-24)

### [x] A-42 Presentation window per department (done in HMS-R051) — after A-17
**Scope:** `patient_route_configurations` is per tenant and facility; add optional `destination`
(PHARMACY|LAB|BILLING) so each department can have its own window; lookup order department+facility →
facility → tenant → 30 min. Expiry keeps the current "did not present" status (never "refused").
**Acceptance criteria:** lab and pharmacy steps on the same visit get different deadlines when configured.

### [x] A-43 Payment provider per department (done in HMS-R044; per facility is open) — after A-16, A-39 — high-risk: payments
Needs acceptance criteria written first (planning step). Direction: payment connections gain optional
`facility_id` and `department` (OPD, PHARMACY, LAB); resolver from A-39 picks the most specific active
connection; settlement and shift reports (A-16) split by connection.

### [ ] A-44 Self check-in kiosk and QR check-in — after A-24
Needs acceptance criteria written first. Direction: reuse kiosk device credentials (A-01, `kiosk_devices`) with
a new grantable channel; patient checks in by booking QR or OTP (public API, A-24); creates the same check-in as
reception; prints/shows the token.

## Track A — OPD readiness before cutover (from the OPD readiness review of 14 Dec 2026, HEAD 3e754c2)

The review found the OPD ready for the pilot (G3) but not for MocDoc cutover (G4) until the items below are
done. Do them **in this order**, one task ID per branch and pull request, as for every other task. Items 1–6
are cutover blockers (target G2/G4); 7–11 land during the pilot; 12 onwards before ER or later.
Review document: https://claude.ai/artifact/HqTKTn9bQqjFWprGanEZfw

| Order | Task | Target |
| --- | --- | --- |
| 1 | A-45 Staff login lockout and server-side "must change password" | G2 |
| 2 | A-22 MocDoc import (scope above) — needs a sample MocDoc export from the hospital | G2 |
| 3 | A-46 Doctor registration number | G2 |
| 4 | A-26 Drug–allergy and drug–drug interaction warnings | G4 |
| 5 | A-28 Doctor templates, favourites and order sets | G4 |
| 6 | A-47 Consultation version history, provisional/final diagnosis and advice | G4 |
| 7 | A-48 DPDP privacy notice and consent record | pilot |
| 8 | A-27 Medical certificates and consent forms | pilot |
| 9 | A-49 Abnormal vitals flags | pilot |
| 10 | A-50 Billing and register carry-overs from A-14..A-21 | pilot |
| 11 | A-51 Prescription and advice in the patient's language | pilot |
| 12 | A-29 Minor procedures billed via tariff | before ER |
| 13 | A-52 Patient merge | before ER |
| 14 | A-53 Follow-up recall list | before ER |
| 15 | A-54 Clinical reports (top diagnoses, chronic-disease registers) | before ER |
| 16 | A-55 AI ambient scribe pilot | in backlog order (HMS-R066, Release 5) |
| 17 | A-56 AI patient-friendly visit summary | in backlog order (HMS-R066, Release 5) |
| 18 | A-57 AI ICD-10 code suggestion | in backlog order (HMS-R066, Release 5) |
| 19 | A-58 Patient screen in OPD rooms: name, timer and prescription | requested 24 Dec |
| 20 | A-59 Approved picture library for the patient screen | after A-58 |
| 21 | A-60 Local model that suggests a picture from the notes | after A-59 |
| 22 | A-61 Waiting for test during a consultation | requested 26 Dec |
| 23 | A-62 Keep typed notes when the doctor switches patients | requested 27 Dec |
| 24 | A-63 Keep typed notes when the doctor leaves the page | requested 27 Dec |
| 25 | A-64 Specialist opinion on a visit | requested 28 Dec |

A-24/A-25 (website), A-35 (ABDM), A-30 (insurance) and A-44 (kiosk) keep their existing places. If the hospital
is empanelled under PM-JAY or a state scheme, A-35 moves up to order 7.

### [ ] A-45 Staff login lockout and server-side "must change password" — before G2 — high-risk: authentication
Closes A-23 security findings S-1 and S-2 (`docs/SECURITY_REVIEW_A23.md`).
**Scope:** (1) S-1: per-account failed-login counter in Redis for `/api/v1/auth/login`, keyed on the account
(not the typed login id, so email and username share one counter); after `LOGIN_MAX_FAILED_ATTEMPTS` (default
5) failures within `LOGIN_FAILURE_WINDOW_SECONDS` (default 900) the account is locked for
`LOGIN_LOCKOUT_SECONDS` (default 900). A locked account gets 423 with a generic message, even with the right
password; a successful login clears the counter. Unknown login ids get the same 401 as a wrong password (no
account enumeration). Lockout and admin unlock write audit events (no password, no typed login id in logs).
`POST /api/v1/users/{id}/unlock` for hospital_admin (own tenant) and super_admin. If Redis is down, login still
works (fail open, logged at WARNING; the nginx `hms_auth` limit remains). (2) S-2: `get_current_user` refuses
every staff route with 403 `password_change_required` while the user's `must_change_password` is set, except
`POST /api/v1/auth/change-password`; logout and refresh do not use it and keep working. The check reads the
flag from the database row already loaded, not from the token claim.
**Acceptance criteria:** tests: 5 wrong passwords → 6th attempt with the right password gets 423; counter
resets after a successful login; email and username share a counter; unknown id → 401 and no lockout entry;
admin unlock clears the lock and is audited, and a hospital_admin cannot unlock another tenant's user; Redis
down → login still works; a user with `must_change_password` gets 403 on a normal route and 200 on
change-password, and the token from change-password works on the normal route; existing auth tests pass.
**Out of scope:** CAPTCHA, IP-based blocking in the API, field-staff login (already limited), session timeout
in the frontend, frontend unlock button (API only; admin UI can follow).

### [ ] A-46 Doctor registration number — before G2
**Scope:** `doctors.registration_number` (String(50)) and `registration_council` (String(100), e.g. NMC or a
state medical council), nullable for existing rows; editable in the doctor master (API and admin screen).
Printed under the doctor's name on the prescription PDF, the external referral letter and the A-27
certificates when present. Fills the prescriber registration column in the Schedule H/H1/X register (A-19),
which is blank today for OPD prescriptions.
**Acceptance criteria:** migration adds the columns to every tenant schema and downgrades; API create/update/read
tests; prescription PDF snapshot test shows the number; Schedule H register row shows the prescriber's number;
a doctor without a number still prints and the register shows it as blank, not "None".
**Out of scope:** verifying numbers against the NMC register.

### [ ] A-26 Drug–allergy and drug–drug interaction warnings — before G4 — high-risk: prescribing safety
**Decision (14 Dec 2026): allergy checks only for now.** Part (1) ships; part (2), drug–drug interactions, waits
until the hospital chooses a data source (hospital-curated table or a licensed database such as CIMS or
Medi-Span) and becomes its own task then.
**Scope:** (1) drug–allergy: when a prescription item is added or the prescription is finalised, match the
item's generic name and drug class (medicine master) against the patient's active drug allergies (A-17);
(2) drug–drug: check each pair of items in the prescription, and against the patient's other active
prescriptions in the last 30 days, using `drug_interactions` (generic or class A, generic or class B,
severity minor|moderate|major|contraindicated, note). Warnings are returned by the prescription API and shown
inline on the prescription screen. Major and contraindicated warnings block finalising unless the doctor
enters an override reason; overrides are stored on the item and audited. Pharmacy queue shows overridden
warnings to the pharmacist. Admin/pharmacist CRUD for the interaction table.
**Acceptance criteria:** tests: allergy to penicillin class blocks amoxicillin without a reason and allows it
with one; minor interaction warns without blocking; a pair across two prescriptions in 30 days is detected;
override is audited and visible in the pharmacy queue API; no warnings for a patient with "known no
allergies"; frontend test for the warning and reason dialog.
**Out of scope:** dose-range checks, renal/hepatic adjustment, pregnancy categories, AI.

### [ ] A-28 Doctor templates, favourites and order sets — before G4
**Scope:** per-doctor (and per-department, shared) templates: (1) consultation templates — prefilled chief
complaint, history, examination and advice text by specialty; (2) favourite diagnoses (ICD-10 codes);
(3) Rx sets — a named list of prescription items with dose, frequency, duration and instructions; (4) order
sets — lab tests and follow-up interval. On the consultation and prescription screens: pick a template or set
to insert; "save current as favourite". Items still go through A-26 checks and stock lookup when inserted.
**Acceptance criteria:** CRUD tests with ownership (a doctor edits only their own; hospital_admin manages
department sets); inserting an Rx set creates normal prescription items; a set with an inactive medicine
inserts the rest and reports the skipped one; frontend tests for insert and save-as-favourite.
**Out of scope:** AI-generated templates, cross-hospital template sharing.

### [ ] A-47 Consultation version history, provisional/final diagnosis and advice — before G4
**Scope:** (1) amending a completed consultation stores the previous version in `consultation_versions`
(full snapshot, version number, amended_by, amended_at, reason required) instead of overwriting; the
consultation screen shows "amended" with a history view; (2) split diagnosis into provisional and final
(both ICD-10 lists; existing `diagnosis_icd10` becomes final, migrated in place); (3) add an `advice` text
field, printed on the prescription PDF. Snapshot for the PDF taken at completion and at each amendment.
**Acceptance criteria:** amend without a reason → 422; two amendments give versions 1–3 with the right
authors; previous text is retrievable unchanged; existing consultations migrate with no data loss
(migration test); PDF shows advice and final diagnosis; MIS and ICD-10 search still use final diagnosis.
**Out of scope:** e-signature, amendment approval workflow.

### [x] A-48 DPDP privacy notice and consent record — pilot
**Scope:** per-hospital privacy notice (versioned text, English and the local language) shown at registration
(reception screen and the public booking API); `patient_consents` (patient, notice version, purposes:
treatment, messaging, research; given_at, channel, captured_by, withdrawn_at). Messaging consent gates
non-transactional WhatsApp/SMS in the notification service. Withdraw consent from the patient record. Audit
every change.
**Acceptance criteria:** registration records consent with the current notice version; a new notice version
asks again at the next visit; withdrawn messaging consent stops reminders but not clinical messages the
hospital must send; tests for each.
**Out of scope:** consent manager integration, data erasure and export (later task once DPDP timelines are
confirmed), ABDM consent artefacts (A-35).

### [x] A-27 Medical certificates and consent forms — pilot
**Scope:** certificate types: sick leave (from/to dates, diagnosis optional), fitness, and a free "to whom it
may concern" with hospital-controlled templates; procedure consent forms from templates with patient or
guardian name and signature capture (image) or a printed-and-scanned upload. PDF with doctor name and
registration number (A-46), serial number per hospital, stored per visit and listed on the patient record;
cancel with reason (never delete).
**Acceptance criteria:** serial numbers unique under concurrency (PostgreSQL test); certificate PDF snapshot
test; only doctors issue certificates; cancelled certificate shows as cancelled in the list and on the PDF.
**Out of scope:** IPD consents, e-sign providers.

### [x] A-49 Abnormal vitals flags — pilot
**Scope:** per-hospital ranges (defaults: SpO2 < 92, systolic ≥ 180 or < 90, diastolic ≥ 110, pulse > 120 or
< 50, temperature ≥ 39 °C, respiratory rate > 24 or < 10, glucose < 70 or > 300 mg/dL). Server-side
validation of physiologically impossible values (422). Flags returned on the vitals and queue APIs; red marker
on nurse and doctor queues and the consultation header; completing vitals with a critical flag emits a
real-time event to the doctor queue and an outbox event. Flags are advisory and never block.
**Acceptance criteria:** tests for each default boundary; hospital override of a range; impossible value
rejected; queue API exposes the flag; frontend test for the marker.
**Out of scope:** early-warning scores (NEWS2) and triage — ER task.

### [x] A-50 Billing and register carry-overs from A-14..A-21 — pilot — high-risk: billing totals
**Scope:** the follow-ups listed in `docs/SECURITY_REVIEW_A23.md`: refunds netted from cashier shift totals;
pharmacy refunds issued through credit notes; `invoice.paid` emitted once per payment; scheduled-drug returns
shown in the Schedule H/H1/X register; and the open gap where a pharmacy online-payment bill at a hospital
without Razorpay still creates an invoice.
**Acceptance criteria:** shift close with a refund reconciles (expected = collections − refunds); pharmacy
refund creates a credit note that reconciles; one outbox event per payment; return appears in the register;
online payment without Razorpay → 409 and no invoice. Concurrency test on PostgreSQL for refund vs shift close.
**Out of scope:** Tally export (A-33).

### [x] A-51 Prescription and advice in the patient's language — pilot
**Scope:** per-hospital second language (Kannada first); medicine master and frequency/timing/route labels get
translated display strings maintained by the hospital (not machine translation); the prescription PDF prints
medicine instructions in English plus the second language when the patient's preferred language is set
(new `patients.preferred_language`). Needs a font that covers the script (Noto Sans Kannada).
**Acceptance criteria:** PDF snapshot in English and bilingual; missing translation falls back to English;
patient language editable at registration.
**Out of scope:** free-text advice translation (A-56 covers AI-assisted, doctor-approved text).

### [x] A-52 Patient merge — before ER — high-risk: patient merge
Direction: admin-only merge of a duplicate UHID into a surviving one;
all visits, appointments, bills, prescriptions, allergies and documents move; the merged UHID stays as an
alias that resolves to the survivor; full audit; no un-merge without admin and audit. Uses the A-22 dedup rule.

Done (migration 0125: `patients.merged_into_id`, `merged_at`; table `patient_merges`). Acceptance criteria, covered
by `backend/tests/test_patient_merge_a52.py` and `frontend/src/features/admin/patientMerge.test.tsx`:
- Hospital admin only (`/api/v1/patient-merges`, screen Administration → People → Merge Duplicate Patients).
  A preview shows how many rows of each kind will move and changes nothing.
- Every tenant table with `patient_id` is listed as moved or kept; a test fails when a new table is in neither.
  Moved: visits, appointments, tokens, vitals, consultations, prescriptions, lab, bills, pharmacy, returns,
  allergies, alerts, certificates, consent forms, privacy consents, notifications, referrals, routes,
  procedures. Kept: `audit_logs` (history is never rewritten).
- A duplicate allergy the kept patient already has is switched off and moved as history.
- The duplicate becomes inactive with `merged_into_id`; searching its UHID (or previous-system number) finds the
  kept patient; plain reactivate is refused (409). The kept patient's details are not changed.
- Refused: same patient, missing patient, either side already merged, kept record inactive, or a visit in
  progress on the duplicate (409).
- Both patient rows are locked; two admins merging the same duplicate at once: one wins (PostgreSQL test).
- Undo (admin, reason) moves back exactly the rows the merge moved, switches the allergies back on, reactivates
  the duplicate; rows added after the merge stay. Refused if already undone or the kept record was merged since.
- Merge and undo are audited (MERGE / UNMERGE on the merge record, UPDATE on the duplicate patient), with counts
  and UHIDs only. Migration reversible.

Not in this task: suggesting duplicates automatically (the A-22 dedup rule is not built yet; the admin enters the
two UHIDs), and blocking new visits on a merged record from every booking path.

### [x] A-53 Follow-up recall list — before ER
Direction: daily list of patients whose `follow_up_date` passed
without a visit, by doctor and department; reception marks called/booked/declined; optional reminder through
the template registry and outbox.

Done (migration 0126, `follow_up_recalls`). Acceptance criteria, covered by
`backend/tests/test_follow_up_recalls_a53.py` and `frontend/src/features/appointments/followUpRecall.test.tsx`:
- Due = a completed consultation whose `follow_up_date` is before the tenant's today, and the patient has no later
  (non-cancelled) visit and no held/scheduled/confirmed appointment made since. Draft consultations, cancelled
  visits, inactive and merged patient records are left out. Default window: the last 30 days; filters for
  date range, doctor and department.
- Reception (receptionist, admin) records NO_ANSWER or CALLED (stays on the list,
  attempts counted) or BOOKED / DECLINED (drops off; `include_closed` shows them). BOOKED may link an appointment,
  which must be the same patient's. Every outcome is audited (old and new status).
- Screen: Front Office → Follow-up Recall, with a call link, note and one-tap outcomes.
- `follow_up_recalls` is moved by patient merge (A-52). Migration reversible.

Not in this task: the optional patient reminder message (needs a registered vendor template; add it when the
hospital registers a follow-up template).

### [x] A-54 Clinical reports — before ER
Direction: top diagnoses by period, department and doctor (final
ICD-10); chronic-disease registers (diabetes, hypertension) built from diagnoses; NABH OPD quality indicators
(waiting time, consultation time, return-within-72-hours).

Done (no migration). Acceptance criteria, covered by `backend/tests/test_clinical_reports_a54.py` and
`frontend/src/features/reports/clinicalReports.test.tsx`:
- Hospital admin and doctors only (Reports → Clinical Reports; `/api/v1/reports/clinical/...`). A doctor is always
  limited to their own visits (403 when asking for another doctor, or with no doctor profile).
- Top diagnoses: final ICD-10 codes on consultations completed in the period (tenant-local days, default this month
  to date, at most 366 days), counted per consultation and per patient; filters for doctor, department, facility;
  `group_by=department|doctor` gives the top N within each group.
- Chronic registers: every active, unmerged patient ever given a final diagnosis in E10–E14 (diabetes) or
  I10–I15 (hypertension), with first and latest diagnosis, diagnosed visits, codes and last visit. Each read of a
  register is audited (it lists patients).
- NABH OPD quality for visits in the period: waiting time (arrival → consultation start) and consultation time
  (start → completion) as median, mean and 90th percentile minutes with the number measured; return within
  72 hours = visits whose patient had a completed consultation in the 72 hours before, as a count and rate.

### [ ] A-55 AI ambient scribe pilot — in backlog order (HMS-R066)
**Timing (decision 1 Jan 2027):** the AI items A-55 to A-57 are built when their turn comes in the backlog
(HMS-R066, Release 5). They do not wait for the MocDoc cutover.
**Decision needed before start:** vendor or model, data processing agreement, data residency, and the doctors
in the pilot. Needs acceptance criteria written first. Direction: with recorded patient consent (A-48), audio of
the consultation is transcribed and drafted into complaint, history, examination, diagnosis and advice through
the outbox and worker; the doctor edits and completes as today; the record marks AI-drafted fields; audio is
deleted after drafting. Pilot with 2–3 doctors for 4 weeks, measuring time per consult and edit rate.

### [ ] A-56 AI patient-friendly visit summary — in backlog order (HMS-R066)
Needs acceptance criteria written first. Direction: worker drafts a plain-language summary (English and the
second language) from the completed consultation; the doctor approves before it is sent; delivery through the
template registry as a document link, never as a free-text message body.

### [ ] A-57 AI ICD-10 code suggestion — in backlog order (HMS-R066)
Needs acceptance criteria written first. Direction: suggest up to 3 ICD-10 codes from the diagnosis text,
shown beside the existing ICD-10 search; the doctor must pick; accepted vs ignored suggestions are logged
for quality review.

### [x] A-58 Patient screen in OPD rooms: name, timer and prescription — requested 24 Dec
**Scope:** an optional patient-facing window on the room PC's second display. It shows the hospital logo; the
patient's name, time called in and a running timer from Call In; and the saved prescription when the doctor
presses "Display to patient", in English and the patient's language (A-51). On or off per hospital (setting) and
per room (that computer's browser). Nothing internal is ever sent to it.
**Acceptance criteria:** shows only a saved prescription, after allergy warnings are answered; clears on
completion, next patient, sign-out, expired session and closed tab; the view leaves out reasons, warnings, prices
and diagnosis; only the visit's doctor or a hospital admin can load it.
**Out of scope:** pictures (A-59), a rooms master list.

### [x] A-59 Approved picture library for the patient screen — migration 0124
**Decision 24 Dec:** pictures come from a library approved by the hospital's doctors, never drawn by AI.
**Scope:** upload with source, licence, credit line and ICD-10 codes; a doctor approves; the consultation page suggests
approved pictures for the entered diagnosis, or finds them by name; the doctor shows one and draws on it live.
**Acceptance criteria:** nothing unapproved is suggested or shown; the most specific code match comes first; only
PNG/JPEG/WEBP, re-encoded without hidden data and not publicly served; picture and prescription never show together;
the picture clears with the rest of the patient screen (A-58).
**Out of scope:** the starter pictures themselves (the hospital chooses and uploads them), saving drawings.

### [x] A-60 Local model that suggests a picture from the notes
**Decision 24 Dec:** when no ICD-10 code matches, a small text model on the hospital's own server reads the notes and
suggests approved pictures (A-59); notes never leave the hospital and the doctor confirms.
**Scope:** "Suggest from the notes" on the consultation page; the outbox and worker ask the model
(llama.cpp server, `PICTURE_MODEL_URL`); off until that address is set. No migration.
**Acceptance criteria:** the model can only choose approved pictures, or none; nothing reaches the patient until the
doctor presses Show; the model address must be localhost or a private IP; notes are sent without patient details, are
encrypted while they wait, deleted when read, and never logged; only the doctor who asked can read the answer; a slow or
missing model never delays patient messages or the consultation.
**Out of scope:** installing the model on the server (needs the hospital's go-ahead), suggesting a diagnosis (A-57).

### [x] A-61 Waiting for test during a consultation — migration 0127
**Decision 26 Dec:** a patient sent for an ECG or other immediate test stays in consultation and moves to a "Waiting for
test" list, so the doctor can call the next patient.
**Scope:** "Send for test" on the consultation and prescription pages (saves first); the list with each test's progress
and a "Back" mark; "Call back in". Re-saving a prescription no longer restarts lab work.
**Acceptance criteria:** unfinished notes are saved before the patient leaves; the visit status does not change; "Back"
shows only when every test ordered in HMS is finished (lab: verified); only the visit's doctor or a hospital admin can
send or call back; a started lab order keeps its status and result when the prescription is saved again, also when the
lab updates it at the same moment.
**Out of scope:** storing the ECG tracing, a nurse or display-board view of waiting patients, taking the waiting time out
of consultation-time reports.

### [x] A-62 Keep typed notes when the doctor switches patients
**Scope:** on the consultation page, typed notes are saved as a draft before another patient is called in, called back in
or opened. No API change, no migration.
**Acceptance criteria:** nothing is required to save the draft; nothing is saved when nothing changed; if saving fails,
the patient stays open with the text and the reason, and the next one is not called; an unfinished amendment is never
saved by itself, because it needs a reason; pressing Call In again after it failed keeps the text.
**Out of scope:** leaving the page (A-63), and Cancel, which discards on purpose.

### [x] A-63 Keep typed notes when the doctor leaves the page
**Scope:** unsaved consultation notes are saved as a draft before the menu, a link, the Back button or Sign out takes the
doctor away. Closing or reloading the tab shows the browser's "Leave site?" question, and the notes are sent for saving
meanwhile. No API change, no migration. The app moves to a React Router data router, which `useLeaveGuard` needs.
**Acceptance criteria:** if saving fails, the page stays open with the text and the reason; nothing is saved or asked when
nothing changed; clicking twice never saves twice; a user whose session has ended can still reach the sign-in page.
**Out of scope:** unsaved medicines on the prescription page, notes typed when the session ends, a power cut or crash.

### [x] A-64 Specialist opinion on a visit
**Scope:** the visit's doctor asks another doctor, or a department, for an opinion and keeps the patient. The specialist
reads the visit (notes, vitals, allergies, medicines, verified lab results, attached files) and signs a reply: an opinion
from the reports, or that they need to see the patient (routine or urgent). The visit's doctor writes the prescription and
closes the case. The specialist then sees the patient on a new visit, arranged at reception. Migration 0128 (`specialist_opinions`,
`specialist_opinion_files`).
**Decisions (28 Dec):** this is not a hand-over; a hand-over is only for a doctor on leave or unavailable for a long
time. When the specialist wants to see the patient, the main doctor closes the case first. The patient then comes as a
walk-in or on a future appointment. An urgent patient goes straight into the specialist's queue with urgent priority, and
the receptionist decides whether the fee is paid before or after. The new visit has the specialist's normal fee. A review
from reports is free unless the hospital sets a fee.
**Acceptance criteria:**
- The specialist cannot change the notes or the prescription. A signed opinion cannot be changed, and an unsigned draft
  is not shown to the visit's doctor.
- The consultation cannot be completed while an opinion is awaited or unread. The doctor can always cancel the request.
- Reception's list opens the token or booking form with the patient and the specialist filled in, once the case is closed.
  An urgent patient is listed earlier, marked as waiting for the main doctor.
- Urgent patients come before ordinary ones in the nurse's and the doctor's lists (they were sorted as ordinary before).
- Two doctors taking one department request, or two receptionists billing one opinion, never both succeed.
- Open requests follow the visit's current doctor.
**Out of scope:** the hand-over itself, skipping vitals for an urgent patient, earlier opinions in the History tab.

## Release 1 — findings of the 27 Dec review (HMS-R tasks)

Full scope and acceptance criteria: `docs/reviews/hms-comprehensive-review/07_PRIORITIZED_IMPLEMENTATION_BACKLOG.md`.
Approved to start on 28 Dec. HMS-R030 (A-22, MocDoc import) is dropped.

### [x] HMS-R001, R003 Only the visit's doctor changes the visit and its notes
**Decision 28 Dec (BD-01):** another doctor takes a patient over only when the doctor is on leave or unavailable for
long, and it is recorded. Asking a colleague for a review is a separate flow where the first doctor keeps the patient.
**Out of scope:** moving the bill's doctor on a hand-over.

### [x] HMS-R002 Completed prescriptions are locked and amended with a reason — migration 0129
**Default used (BD-02, not yet confirmed):** amend with a reason; earlier versions are kept.

### [x] HMS-R004 Lists show today's and open work, one page at a time — migration 0130 (indexes)
**Measured on 30,000 visits, pharmacy orders and bills and 10,000 lab orders, all still open:** each list under 0.25 s
and under 100 KB (before: up to 50 s and 48.9 MB, and an error for closed visits).
**Out of scope:** the repeated visit requests of the nurse and doctor pages (R021).

### [x] HMS-R017 Critical lab results are confirmed and alert the doctor — migration 0131
**Default used (BD-03, not yet confirmed):** the lab head sets the limits. HMS has none built in, so nothing is critical by
itself until limits are entered under Logo & Colors in the admin menu (`/admin/branding`).
**Out of scope:** SMS or phone alerts, reading values from an uploaded PDF, abnormal ranges by sex and age.

### [x] HMS-R005 50 users at the same time — migration 0132 (index only)
The queue page asks for its bills once instead of once per patient, the nurse's and doctor's pages combine their lists,
and pages spread the refresh after a live update over 0.2 to 2.5 seconds instead of all refreshing at the same instant.
**Measured 28 Dec** with `scripts/load/morning_rush.py`, 50 users, 30 minutes, 100 patients an hour, 30,000 older visits, two API processes
in a 4-core container that also ran the database and the test: reads p95 577 ms, writes p95 87 ms, no error, no timeout.
Right after a live update the lab list and the doctor's waiting list took longer (p95 about 1.2 s).
**Still to do:** repeat the run on the staging server.

### [x] HMS-R006 Medicine is marked as dispensed only by dispensing it
Also closes a second shortcut: `verify-payment` set "dispensed" without taking stock. No migration.

### [x] HMS-R007 The patient's route follows pharmacy, lab and billing
**Default used (BD-05, not yet confirmed):** if a department starts work on a patient nobody confirmed, the patient is
recorded as arrived. No migration; steps left open before this change are not corrected.

### [x] HMS-R008 The routing screen finds patients by name, phone, UHID or token
Tabs for waiting, arrived and not arrived; departments also see patients on their way. No migration.
**Out of scope:** an EXIT step can be confirmed as arrived, but no role can finish it.

### [x] HMS-R009 Billing home with today's dues and search
Billing officers land on it. The insurance payment button is hidden until claims exist (R052). No migration.
Does not depend on BD-06 (pay before the doctor), which stays with R043.

### [x] HMS-R010 Failures are shown instead of empty lists or silence
Every worklist uses `components/shared/ListState` (loading, error with retry, possibly out of date, empty). A banner says
when HMS cannot be reached. A save without its own error text on the page sets `meta: { failed: '…' }` on the mutation,
and the shared notice shows it with the server's reason. Requests no longer wait silently for the network. No migration.
**Out of scope:** billing officers are offered Indents in the menu, but the API refuses them the list; the screen now says so.

### [x] HMS-R011 Cancelling or moving a token carries the visit, appointment and bill along
`services/token_desk.py`. Cancel is possible until the doctor calls the patient. Another doctor or department is possible
until the pre-vitals are complete; after that only the recorded hand-over (BD-01). No migration.
**Default used (BD-07, not yet confirmed):** the desk never refunds. It says what is due, and billing returns it with a
credit note.
**Out of scope:** a refund due after a change to a cheaper doctor is shown at the desk and kept in the audit log, but not
on the billing home (R042).

### [x] HMS-R012 The same walk-in submitted twice gives one token
Migration 0133: `queue_tokens.idempotency_key`. A second open visit with the same doctor on one day needs a reason, which
is audited.

### [x] HMS-R013 Pharmacists give what is in stock
No migration. Per medicine: give, bought outside, or still owed. The rest of an order is a new dispense with its own bill.
Part-filling a controlled medicine is refused. Default of BD-08 used, not yet confirmed.

### [x] HMS-R014 Batch, expiry and maker on the pharmacy bill
No migration. The server makes the bill from the batches it allocated, one line per batch. Default of BD-09 used, not yet
confirmed. Older bills are unchanged.

### [x] HMS-R015 Stock held for unfinished orders is released
No migration. Worker job every two minutes, hold time 30 minutes (BD-08, not yet confirmed). Paid orders, and orders with
an online payment request, keep their stock.

### [x] HMS-R019 Documents are backed up with the database
No migration. Every 15 minutes, encrypted for a key that is not on the server, each document stored once. Restore script,
restore test and rehearsal in CI. A full dump each time instead of WAL archiving, because WAL would include the insurance
app's database. The server still needs the key, the off-server target and one recorded restore test.

### [x] HMS-R016 Lab report files stay inside the hospital
Migration 0134 (`lab_report_files`). The outside service is removed. A report is fixed once the results are verified;
corrections come with HMS-R050.

### [x] HMS-R018 Samples, rejection reasons and second-person verification
Migration 0135 (`lab_samples`). One sample number per order, also when its tests need different tubes. Second-person
verification is a setting, off by default, with optional night hours (BD-04, not yet confirmed).

### [x] HMS-R020 One priority order on every list
No migration. Emergency, urgent, pregnant, disabled, senior citizen, normal (BD-11, not yet confirmed), with one badge.

### [x] HMS-R021 Three broken calls
No migration. Visit timing, creating a visit directly, and the doctor's "being prepared by nurse" count answer again.

### [x] HMS-R022 Store managers can choose medicines on a purchase order
Migration 0136 (one permission). The page has a medicine search and says when a list cannot be loaded. Approving stays
with the hospital admin.

### [x] HMS-R023 Honest message status
Migration 0137 (index). New accounts and password resets say what happened to the message and show the one-time password
to the admin. Failed patient messages are counted on the dashboard and listed with the reason. Staff messages need a
Twilio account in `.env`; without one nothing is sent and the screen says so.

### [x] HMS-R024 Unsaved medicines are kept
Migration 0138 (new table `prescription_drafts`). What a doctor types on the prescription page is kept a moment later,
on leaving and on signing out, and comes back marked "Not prescribed yet". The pharmacy never sees it, and a
consultation cannot be completed while it is there. An unsaved amendment is not kept: the page asks to save or cancel it.

### [x] HMS-R025 One internet address does not lock out the hospital
No migration. nginx lets 60 people sign in at once from one address and gives session renewal its own limit. An open page
renews its session once, not once for every list, and a busy or unreachable server no longer signs people out. The
sign-in page says when a password was not checked. The account lock is unchanged.

### [x] HMS-R026 Libraries with known security advisories
No migration. Pillow 13, python-multipart 0.0.37, FastAPI 0.136.3 with Starlette 1.11.2, axios 1.23 and pytest 9.2;
PyJWT replaces python-jose, which has advisories without a fix. Open sessions stay valid. reportlab stays at 4.2.5. The
workflow `library-audit.yml` checks both lists on every pull request and every Monday. One Pillow advisory has no fixed
version yet and is excepted there: it concerns ImageMath, which HMS does not use.

### [x] HMS-R027 Errors and alerts reach a named person
No migration. A check every 2 minutes reports a stopped part, a failed backup, server errors, a slow worker, jobs given up,
failed patient messages and a full disk to the on-call person's chat. A fault gives the user a code that finds it in the
log. Logs hold the kind and place of an error, never its text, and no search words, tokens or document links. The server
needs the webhook, the person's name and the alert drill (`docs/STANDALONE_DEPLOYMENT.md`, section 5).

### [x] HMS-R028 Numbers of the hospital's own day
No migration. "Today" starts at midnight in the hospital instead of 05:30, also for stock expiry and date checks. The
dashboard matches the MIS reports and the lab page: it no longer counts future appointments as today's, cancelled visits
as in progress or verified lab results as pending, and it shows money collected less refunds instead of paid bills.
**Numbers change on the day it is installed; tell the managers.**

### [x] HMS-R029 Setup checklist for a new hospital
No migration. Administration, Settings, Setup Checklist shows ten items as ready, not ready or not used, with a link to where
each is entered; the admin's dashboard says how many are missing. New hospitals start with a standard ICD-10 list (12,014
codes of three and four characters, US edition ICD-10-CM); an existing hospital loads it with one click. Lab tests and
prices other than consultation fees still have no page (HMS-R043 covers prices).

### [x] HMS-R031 Old nurse dispatch panel and status names
No migration. The nurse page no longer has the Dispatch Queue, which could never fill, or manual closing. Screens ask for
visits only by their current status names; `frontend/src/lib/visitStatus.ts` reads the old names for old visits. "Last visit"
at the token desk and at check-in no longer counts a cancelled visit or today's open one. The deprecated dispatch route stays
until the check in `docs/API.md` finds no old names.

### [x] HMS-R032 Lists on tablets and phones
No migration. `components/shared/ListTable` is the one table for lists: below 1024 px each row becomes a labelled card, above
it the table scrolls sideways with the action column fixed. Use it for every new list, with `cards={false}` for grids of
figures. Appointments, consultation and prescription pages stack on a phone. `e2e/lists-on-small-screens.spec.ts` checks that
every control is in reach at 390, 820, 1024 and 1366 px.

### [x] HMS-R033 Contrast and missing labels
No migration. The shades used for small text are set once, in `frontend/src/index.css` (`--text-*`), and pass 4.5:1 on
white, on the page tint and on the pale badges. Every field and button has a name: `components/shared/FormField` ties a
label, its field and its error together, and `src/controlNames.test.ts` reads every screen's source and fails when a
name is missing. `e2e/accessibility.spec.ts` runs axe (WCAG A and AA) on the home page of each role and the main forms,
and works the reception desk with the keyboard alone. The account menu opens by keyboard and touch, not only on hover. A
hospital that picks a very light main colour can still get weak contrast.

### [x] HMS-R034 One patient header
No migration. Every worklist item carries UHID, age and sex (`services/patient_labels.py`), and every staff card shows
them under the name. `components/shared/PatientHeader` is on the pre-vitals, consultation, prescription, dispensing, lab
result and billing screens: name, UHID, age, sex, token, priority, and consent and allergies for the roles that could
already read them. Lab and billing staff see no allergies or consent, because their roles may not read them today. The
allergy box now says when allergies could not be loaded or none are recorded, instead of staying empty.

### [x] HMS-R035 Doctor's notes first
Migration 0139 (`doctors.consultation_layout`). Business decision BD-13 is not confirmed; the recommended default is
used: each doctor chooses during the trial, and everyone starts on the earlier screen. The new screen has vitals and
earlier visits on the left, notes on the right with the buttons always in view, and opinion, referral, certificates and
procedures behind "More". The prescription page follows the same choice. In both layouts the nurse's complaint starts
the doctor's complaint and can be changed, and adding a medicine puts the cursor in the search box, then in the dose.
One medicine takes 6 clicks from opening the patient to completing. Medicines and tests stay on their own page. To turn
the trial off for a doctor, set the column to `classic`; when the group decides, remove the other layout.

### [x] HMS-R036 Faster, safer registration
Migration 0140 (`patients.dob_estimated`). Business decision BD-14 is not confirmed; the recommended default is used.
The desk can type an age in years or months instead of a birth date; HMS keeps an estimated birth date and marks it
"(est.)" wherever the age is shown. One name is enough. The form asks before it closes when something was typed. A
possible duplicate shows age and sex and can be chosen in one click. The registration link stays under the search
results, because relatives share phones, and what was searched for is carried into the form. A department with one
doctor needs no choice. A new walk-in takes 5 clicks to a token, 7 where the hospital has published a privacy notice.
Age-based rules, such as critical lab limits, use the estimated date.

### [x] HMS-R037 Vitals by department and age
The hospital admin sets, for each department and age range, which vitals are required, optional or not asked (Logo &
Colors page). Without a rule every vital is still required. A required measurement that could not be taken needs a
reason, which the doctor sees. Allergies are always asked. Migration 0141 adds `vitals.not_taken`. BD-15's default was
used; department heads must agree to their sets.

### [x] HMS-R038 A home page for each role
Signing in, and opening the site again, takes each role to its own work: reception to the OPD queue, nurses to vitals,
doctors to consultation, pharmacists to dispensing, the lab to its worklist, billing to the bills to collect, the store
manager to the stock alerts, auditors to inventory counts. A module that the hospital's plan leaves out is skipped. The
hospital admin and operations manager keep the dashboard. The store manager's menu now shows the Pharmacy Dashboard,
which the server always allowed.

### [x] HMS-R040 Duplicate and dead links
The second cash shift route and the billing page's link to a nurse page that does not exist are gone. Billing officers
are no longer offered Indents, which the server always refused them. An address without a screen says so instead of
silently opening the home page. A test fails when two routes share an address or when a menu item, home or link leads
nowhere.

### [x] HMS-R041 Load screens faster
Each screen's code is fetched when it is first opened. The scripts needed to sign in went from about 1,350 kB to 385 kB
before compression, and the build fails above 400 kB. The sign-in form no longer needs the form libraries. If a screen's
file is gone because HMS was updated while the tab was open, the page says so and offers a reload.

### [x] HMS-R039 Shared screen parts
One dictionary (`frontend/src/lib/statuses.ts`) names every status in words, and StatusBadge shows it. Dialog and
ConfirmDialog are the only pop-up windows: the keyboard moves into them and back, Escape closes them unless something
was typed, and the browser's own confirm and prompt boxes are gone. PageHeader titles the staff pages. ListTable,
ListState, FormField and PatientHeader came with R010, R032, R033 and R034. `sharedParts.test.ts` fails when a page goes
round them.

### [x] HMS-R069 One login, several roles
A main role plus further roles, ticked by the hospital admin on Manage Staff (`users.extra_roles`, migration 0142). A check
passes when any of the roles is allowed, and the audit log names that role. A role taken away stops working at once. Rules
in `backend/app/core/roles.py` and `frontend/src/lib/roles.ts`; the table of limits is in docs/API.md. A doctor's login
keeps one role: the limit to their own patients would clash with a second role. Two-person rules compare people.

### [x] HMS-R042 The money screens
On the bill page: split payment, discount, cancel bill, return money (part or all), the list of payments and credit notes,
and a statement of the visit to print. New page Discount limits (hospital admin). Billing approvals names the patient and
the bill. The billing home has a "To return" list. Rules are in `docs/API.md`, "Money screens (HMS-R042)".
Migration 0143: `invoices.refund_due`, so that what is owed after a move to a cheaper doctor (HMS-R011) is kept on the bill.
**New rule:** a part-paid bill can be closed by returning what was paid; before, it could be neither cancelled nor refunded.
**Kept:** hospital admins can still refund, next to the billing role (decision of 24 Dec); the desk cannot (BD-07).
**Out of scope:** HMS records a refund of an online payment, but the money is sent back in Razorpay by hand. Refunds need no
second person. Refunds owed since before migration 0143 after a doctor change are only in the audit log.

### [x] HMS-R043 Prices on screen, and bills made from them
New page Services and Prices (hospital admin): services with GST and code, price history, a new price from a chosen day,
rate plans, and billing rules. The bill page has a service picker; the server sets the price. Rules are in `docs/API.md`,
"Prices on screen and billing from them (HMS-R043)". Migration 0144: `departments.payment_rule`.
**Changed:** the desk can no longer type a charge; billing and hospital admins can. The hospital can allow the desk again.
**BD-06 default used, not confirmed:** by department, with a warning to the doctor as default.
**Fixed on the way:** renaming a doctor, or editing a lab test, put an older price back over a newer one on the price list.
**Out of scope:** a price for one branch can be set by API only (the page shows it). There is no lab test page yet. Finance
must sign off the opening tariff.

### [x] HMS-R044 A payment account for the pharmacy and the lab
Covers A-43 by department. Razorpay accounts for pharmacy and lab next to the hospital's, a lab bill of its own where the
lab has one, refunds through the account that took the money, and the day-end report by account. Rules are in `docs/API.md`,
"Payment accounts by department (HMS-R044)". Migration 0145. Nothing changes until an account is added or
`online_refunds` is set to `automatic`. To go back, disable the department's account: new bills use the hospital's.
**BD-16 default used, not confirmed:** B, by department with separate bills.
**Fixed on the way:** the connection test was a stub, so a LIVE account could not be enabled from its page.
**Out of scope:** an account per branch; other providers than Razorpay; a package that contains lab tests stays on the
hospital bill. A real Razorpay test account must be tried before go-live. The worker needs a restart.

### [x] HMS-R045 See a patient without vitals when care cannot wait
The patient's doctor, or a nurse of the department, sends the patient on with a reason. The chart and
the doctor's list say that vitals were not taken, by whose decision and why. The nurse can still take them. MIS reports have
a monthly count by department, person and reason. Rules are in `docs/API.md`, "To the doctor without vitals (HMS-R045)".
Migration 0146: four columns on `visits`. To go back, turn it off on the same page.
**BD-17 answered 1 Jan 2027:** any nurse or the doctor, with a reason. Nurses are no longer named as senior (changed with R070).
**Out of scope:** the department's payment rule still applies at Call In; the report is read on screen, not sent.

### [x] HMS-R046 Let managers read the audit log
The hospital admin and an auditor search who changed what by day, person, patient, action and kind of record
(`/admin/audit-log`). Each search is recorded in the log itself. The auditor is a new staff role that stands alone. Rules are
in `docs/API.md`, "Audit log (HMS-R046)". Migration 0147: two indexes on `audit_logs`. To go back, take the page away.
**BD-18 default used, not confirmed:** B, the admin and an auditor. Added on top: the auditor does not see the contents of
clinical and other patient records, only who, when and which fields.
**Out of scope:** ordinary sign-ins are not recorded; locks, unlocks and resets by the platform are in the platform's own log.

### [x] HMS-R047 Open online booking (A-24, A-25)
Patients choose a doctor and a free time, sign in with a code by SMS, and book, move or cancel (`/book/{slug}`, linked from the
website). Messages can carry a link that opens one appointment. Off until the hospital admin turns it on. Rules are in
`docs/API.md`, "Online booking (HMS-R047, A-24, A-25)". No migration. To go back, turn it off.
**Different from A-24:** the patient signs in before a time is held, not after. Otherwise anyone could block a doctor's day.
**Paying while booking** (second pull request, migration 0149 `appointment_prepayments`): off, if the patient wants, or always. The
money waits without a bill, goes on the visit's bill at check-in, and is returned when no bill takes it. To go back, set it to off;
the migration cannot be undone once money was paid.
**Needs:** a live SMS account with the code template, `PUBLIC_BASE_URL`, and for paying a live Razorpay account with the events
`payment.captured` and `refund.failed`. Not tried with a real Razorpay account yet.

### [x] HMS-R070 Lab tests are paid at the billing desk before the lab starts
Hospital's decision of 1 Jan 2027: every OPD lab test is billed, on a separate bill, and the lab starts after the payment.
Reception and billing have a list "Lab tests to bill"; a patient may decline with a reason. The lab list shows "Waiting for
payment". Rules are in `docs/API.md`, "Lab tests are paid before the lab starts (HMS-R070)". Migration 0148: three columns on
`lab_orders`. To go back, set "When the lab may start" to "At once" on Services and Prices; the separate lab bill stays.
**Confirmed 1 Jan 2027:** emergency patients are not held back, and their tests are billed later.
**Out of scope:** medicines stay at the pharmacy (confirmed 1 Jan); no message to the patient about the lab bill.

### [ ] HMS-R049 Prove reminders and collect feedback
**Done:** patients can be asked by message how the visit was (`docs/API.md`, "Feedback"), and the hospital sees the answers under
Reports, Patient Feedback. Off until the hospital admin turns it on. No migration. To go back, turn it off.
**Open:** booking, reminder, cancellation and follow-up messages on a real phone. Needs the message service (BD-20), a live account
and registered texts.
- **Messages (1 January 2027):** the hospital chose MSG91 (BD-20). The texts to register follow India's tagged-variable rules (`docs/MSG91_TEMPLATES_SHANKAR_HOSPITAL.md`), prescription links are short enough for an SMS, and Integrations shows the address for MSG91's delivery reports. Left: the proof on a real phone.

### [x] HMS-R050 Issue proper lab reports and sample labels
**Done:** the lab prints the hospital's own report of verified results, with marks and the names of who tested and verified. A
correction makes a new version and keeps the earlier one. Labels with a barcode, finding an order by scanning it, and sending the
report by link (`docs/API.md`, "Lab report, corrections and sample label"). Migration 0150. Uploading a file works as before.
**Open:** the lab head's yes to the layout; an uploaded file cannot be replaced after verification.

### [x] HMS-R051 Set waiting time by department (A-42)
**Done:** pharmacy, lab and billing can each have their own waiting time in a branch; an empty one uses the branch's general
time, then the hospital's, then 30 minutes. An administrator sets them on Logo & Colors (`docs/API.md`, "Waiting time by
department"). Migration 0151. Patients already sent keep the time they were given; "did not come" still cancels nothing.

### [x] HMS-R055 Harden the browser session
**Done:** the refresh token of the web app is in an HTTP-only, same-site cookie (`docs/API.md`, "Staying signed in"); only the
access token, one hour long, can be read by a script. The nginx site sends a content policy that refuses inline scripts
(`infra/nginx/hms-headers.conf`). No migration. Everyone signs in once more within an hour of the update.
**Open:** a Razorpay payment with the policy switched on.

### [x] HMS-R056 Finish stock control screens
**Done:** the page Stock and Movements shows every batch, warns when its movements do not add up, and lists each movement with who
did it. A correction needs a reason and the approval of another person, and then shows in the ledger with both names. An
administrator sets who may sell at the retail counter, and the limits for outside prescriptions, in Pharmacy Setup. Substitutes were
already part of the dispensing window (HMS-R013). Migration 0156; `backend/tests/test_stock_screens_r056.py`.

**Held stock counted once.** Inventory counts and the pharmacy dashboard (value, expiry, movement) added held stock to the
balance, although `reserved_quantity` is part of `available_quantity`. A full shelf then showed a shortage. Counts that are
open during the update are corrected when they are applied, because the variance is taken from the saved balance.

## Track A — Billing (weeks 3–6)

### [ ] A-13 Service/tariff master and rate plans — week 3
**Scope:** `services` (code, name, category consultation|lab|procedure|package|pharmacy, SAC/HSN,
GST rate, is_active); `rate_plans` (general, corporate, staff, senior, insurance…); `service_prices`
(service × rate plan × facility, effective dates). Patient/visit carries a rate plan. Consultation fee and
lab prices read from tariff (migrate existing doctor fee and lab price into services).
**Acceptance criteria:** price lookup by plan and date; fallback to general plan; migration preserves current prices.

### [ ] A-14 Consolidated visit bill and GST lines — week 4 — depends A-13
**Scope:** invoice lines as a table (`invoice_lines`: service, qty, rate, discount, taxable value, GST rate,
CGST, SGST, IGST, HSN/SAC, source ref) instead of JSON; one open bill per visit aggregating consultation,
lab, procedure and pharmacy lines (pharmacy may still issue a separate retail invoice when sold without a
visit); invoice PDF shows GST breakup. All money as Decimal.
**Acceptance criteria:** totals and tax rounding tested; existing invoices migrated to lines; PDF snapshot test.

### [ ] A-15 Discount approval, cancellation, credit notes — week 5 — depends A-14
**Scope:** discount limits per role (% and amount); above limit requires approver (request/approve flow);
bill cancellation with reason and approver; credit notes against paid bills linked to refunds.
**Acceptance criteria:** over-limit blocked without approval; cancelled bill immutable with audit; credit note totals reconcile.

### [ ] A-16 Shift and day-end cash closing — week 5 — depends A-14
**Scope:** cashier shift open/close; collections by user and payment mode; counted vs system totals with
variance and remarks; day-end report per facility; reopen requires admin.
**Acceptance criteria:** totals match payments in shift; payments blocked on closed shift.

## Track A — OPD, pharmacy, reports (weeks 5–6)

### [ ] A-17 Patient allergies and follow-up rules — week 5 — depends A-07
**Scope:** `patient_allergies` (allergen, type drug|food|other, reaction, severity, recorded_by); migrate from
vitals text where structured; banner on nurse, doctor, pharmacy screens. Follow-up: per-doctor free
follow-up window (days, count); check-in applies it automatically; "book follow-up" from consultation using
`follow_up_date`.
Also (decided 2 Dec, A-05 #11): the patient prescription PDF carries the full consultation — diagnosis, advice,
follow-up date, lab tests ordered, allergies, history, examination findings and vitals — captured in the snapshot at
consultation completion (`consultation_completion._document_snapshot`, `prescription_pdf_service`). A per-hospital
setting hides the diagnosis on the copy sent to the patient (WhatsApp link).
**Acceptance criteria:** banner data exposed on visit APIs; free follow-up applied within window only; PDF shows
the new sections; diagnosis hidden on the patient copy when the hospital turns it off.

### [ ] A-18 Referrals — week 6 — depends A-17
**Scope:** internal referral/cross-consult creates a linked appointment (same day or later) with referral note;
external referral letter PDF.
**Acceptance criteria:** referral visible to receiving doctor; letter PDF generated.

### [ ] A-19 Schedule H/H1/X register — week 6
**Scope:** report from dispensing data for products with schedule category H, H1, X: date, patient, prescriber,
product, batch, quantity; filter by date range; print/PDF/CSV.
**Acceptance criteria:** only scheduled products included; matches dispense records in test data.

### [ ] A-20 MIS reports — week 6 — depends A-16
**Scope:** OPD census (new/repeat, by department, doctor, channel), revenue by department/doctor/service,
collections by mode, appointment no-show rate.
**Acceptance criteria:** report totals equal sums of underlying test records.

## Track A — Migration and go-live (weeks 6–7)

### [ ] A-21 UHID series and Aadhaar encryption — week 6 — depends A-02
**Scope:** UHID generation from a PostgreSQL sequence continuing the MocDoc series format (format configurable
per tenant; confirm the MocDoc format and that it fits `String(20)`); `legacy_uhid` column + index; Aadhaar
optional, encrypted at rest (use the integration master-key mechanism), `aadhaar_last4` for display/search;
migrate existing values.
**Acceptance criteria:** concurrent registrations get unique sequential UHIDs; Aadhaar not readable in DB;
search by last 4 works.

### [ ] A-22 MocDoc import — dropped by decision of 28 Dec
**Scope:** import scripts (CSV/Excel from MocDoc export): patients (keep MocDoc UHID), doctors, schedules,
future appointments, pharmacy opening stock by batch. Dedup report (phone + name + DOB). `--dry-run` mode
producing an error and duplicate report; idempotent re-runs.
**Acceptance criteria:** dry run on sample export → report; second run creates no duplicates.

### [ ] A-23 UAT readiness and hardening — week 7
**Scope:** fix UAT defects; security review of A-01..A-22; standalone deployment for staging/production:
systemd units for API (gunicorn/uvicorn workers on 127.0.0.1:8100) and worker, frontend built with
`npm run build` and served by an nginx site for HMS (its own server block/domain, alongside the insurance
app's existing nginx config, with HTTPS); daily off-server PostgreSQL backups (`pg_dump` of the `hms`
database) and a tested restore; health checks and error monitoring for API and worker; runbook for go-live
and rollback.
**Acceptance criteria:** restore test documented; UAT sign-off.

## Track A — Website (weeks 8–9)

### [ ] A-24 Public booking API — weeks 8–9 — depends A-08, A-11
**Done in HMS-R047.**
**Scope:** departments/doctors list, cached availability (short TTL, invalidated by outbox events), hold,
confirm, my appointments, reschedule/cancel within policy, self-service link for disruption messages,
Razorpay prepaid option using existing webhook flow.
**Acceptance criteria:** end-to-end test hold → OTP → confirm → visible at front desk; rate limits enforced.

### [ ] A-25 Website integration — week 9 — depends A-24
**HMS side done in HMS-R047:** a booking page to link to. Open: the link on the hospital's website.
Website team integrates; API docs and test tenant provided. Done when online bookings appear live at the front desk.

## Track A — Should items (weeks 10–14)

- [ ] **A-26** Drug–allergy and drug–drug interaction warnings at prescribing; override reason recorded. Detailed and moved earlier: see "OPD readiness before cutover".
- [ ] **A-27** Medical certificates (sick leave, fitness) and consent forms; PDF, stored per visit. Detailed and moved earlier: see "OPD readiness before cutover".
- [ ] **A-28** Specialty templates and doctor favourites (Rx sets, diagnoses, order sets). Detailed and moved earlier: see "OPD readiness before cutover".
- [x] **A-29** Minor procedure orders billed via tariff. Migration 0123 (`procedure_orders`).
  Flow (decision 24 Dec): the doctor's order adds no charge; the patient goes to reception, which bills it only if
  they want it; a patient who declines, or just leaves, pays nothing. The nurse does it once the bill is paid, or
  first when staff mark it urgent (with a reason), and reception bills it afterwards.
  Acceptance criteria, all covered by `backend/tests/test_procedure_orders_a29.py` and
  `frontend/src/features/procedures/procedures.test.tsx`:
  - Only the visit's assigned doctor orders; only active tariff services of category `procedure` with a price on the
    visit's rate plan (or the general plan) can be ordered; the price is snapshotted at ordering.
  - Ordering and doing the procedure add no bill line. Billing (receptionist, billing officer, admin) adds exactly one
    line to the visit's consolidated bill at the snapshotted price with the service's GST and SAC
    (`source = 'procedure'`); concurrent billing adds it once (PostgreSQL test); a paid bill reopens with the balance.
  - Decline (with a reason) leaves it never billed and cancels an order not yet done; a done order cannot be declined.
  - Mark done needs the bill paid, unless `urgent` with a reason. A cancelled order cannot be billed; a billed order
    cannot be cancelled here (credit note first).
  - Every step is audited and broadcast on `visit:update`. Migration reversible.
- [x] **A-29b** Receptionists take payments (decision 24 Dec), closing the A-29 gap where reception could add a
  procedure to the bill but not open the billing screen. The Billing & Payments screen and menu item now include
  receptionists; the backend already allowed them to create invoices, take payments and open cash shifts.
  Refunds, cancellations, credit notes, discount approvals and discount limits stay with billing officers and
  admins (unchanged). Covered by `backend/tests/test_reception_payments_a29b.py` (role contract) and
  `frontend/src/components/shared/navConfig.test.ts`.
- [ ] **A-30** Insurance/TPA (pre-auth, claim status, co-pay split) and corporate credit with monthly statements.
- [x] **A-31** Health check packages (billed as one item, components tracked), and health cards (HMS-R053). Booking a package online
  as one item is not part of it. Acceptance criteria: one price on the bill; its tests and procedures are ordered at the sale and wait
  for the full payment; consultations are free until the last day; refund or cancellation ends it; a card's discount and free
  consultations are applied by HMS, once paid; two desks at once cannot sell or use the same thing twice.
  Migrations 0152, 0153; `backend/tests/test_packages_r053.py`, `test_health_cards_r053.py`.
- [x] **A-32** Doctor revenue share rules and monthly payout report (HMS-R053). Acceptance criteria: consultants only, never residents;
  a fixed amount a month that the first full fees go towards, then a part of each fee for the hospital, set per doctor; a share set
  per procedure; the full fee counts, once the work is done and paid; nothing for lab tests or medicines;
  a closed month never changes and later refunds count in their own month; a doctor sees only the own statement.
  Answers of 2 January 2027: a consultation inside a package counts towards the fixed amount, procedures do not; per package the doctor
  gets an amount or the usual fee less a percentage (migration 0157).
  Migration 0154; `backend/tests/test_doctor_share_r053.py`.
- [x] **A-33** Accounting export to Tally (HMS-R053). Acceptance criteria: bills, credit notes, money received and given back per day, in
  balance and equal to the revenue and collection reports; the hospital's own ledger names; no patient in the file; a day imported twice
  counts once, and days that changed later come again. Migration 0155; `backend/tests/test_tally_r053.py`. Open: a trial import in the
  accountant's Tally.
- [ ] **A-34** Barcode scanning at GRN and dispensing; reorder level → suggested purchase order.
- [ ] **A-35** ABDM: ABHA creation/linking and Scan & Share registration (sandbox first).
- [ ] **A-36** Zoho CRM sync consumer on the outbox + backfill (after contract).

Each needs its own acceptance criteria written before it starts; ask for them as a planning step.

---

## Track B — Home service (starts week 3)

### [ ] B-00 Accounts and keys — week 1 — Ops
Google Play and Apple developer accounts in the hospital's name (Apple organisation enrolment needs a D-U-N-S
number), maps API key (Google Maps or Mappls), MSG91 templates for home-visit messages.

### [ ] B-01 Home service data model — week 3 — depends A-07, A-13
`home_services` (linked to tariff services), `home_zones` (pincode list), `home_windows`
(zone × date × start/end × capacity), `home_visits` (appointment_id, address, geo, window, assigned staff,
status). Booking a window decrements capacity under a row lock.
**Acceptance:** concurrent bookings never exceed capacity; unserviceable pincode refused.

### [ ] B-02 Assignment and field API — week 4 — depends B-01, A-08
Status flow assigned → started → arrived → in_service → completed (+ cancelled, failed); field endpoints:
my visits today, update status, add notes/photos, record payment collected. Arrival verified by patient OTP
or geofence.
**Acceptance:** staff see only their visits; illegal transitions refused; each transition emits an outbox event.

### [ ] B-03 Location tracking — week 5 — depends B-02
Location pings accepted only while a visit is `started`; stored per visit; retention job (e.g. 90 days);
live position pushed to the customer's channel only for their own visit.
**Acceptance:** pings refused outside a trip; customer cannot subscribe to other visits.

### [ ] B-04 Dispatcher screens (React) — weeks 5–6 — depends B-02, B-03
Map of staff and visits, unassigned list by zone/window, assign/reassign, late/not-started alerts.

### [ ] B-05 Flutter foundation — weeks 3–4 — depends A-08
Two apps (customer, field staff) in one repo with a shared API client package; OTP login (customer) and
device login (field); environment config; CI builds; crash reporting.

### [ ] B-06 Field-staff app — weeks 5–6 — depends B-02, B-03, B-05
Today's visits, navigation hand-off, status buttons, arrival OTP/geofence, notes, photo, payment collected,
background location only during a trip (with permission prompts and battery care).

### [ ] B-07 Customer app — weeks 7–8 — depends B-01, B-03, A-24
Book a home visit (service, address, pincode check, window), pay via Razorpay, my visits, live tracking, receipts.

### [ ] B-08 Home-visit notifications — week 6 — depends A-05, B-02
Templates: booked, assigned, on the way (with tracking link), arrived, completed; via the notification service.

### [ ] B-09 Field test — weeks 9–10
3–5 staff on real visits for two weeks; defects fixed.

### [ ] B-10 Store release — weeks 11–12
Play Store and App Store submissions with reviewer test accounts; release.
