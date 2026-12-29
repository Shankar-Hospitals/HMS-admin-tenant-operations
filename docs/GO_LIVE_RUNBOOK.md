# HMS go-live runbook

Everything that must be done **outside the code** before the pilot (G3, 18 Jan) and cutover (G4, 5 Feb).
Collected from the follow-ups of A-04 to A-10b in `docs/IMPLEMENTATION_BACKLOG.md`; keep this file current
when a task adds a setup step. Tick items per environment (staging, then production).

Deployment model: standalone (systemd services behind nginx, native PostgreSQL and Redis; see `CLAUDE.md`).

---

## 1. Server and processes

- [ ] **Install, deploy and rollback** follow `docs/STANDALONE_DEPLOYMENT.md` (A-23).
- [ ] **API service.** Install and enable `infra/systemd/hms-api.service` (uvicorn, 2 workers, `127.0.0.1:8100`)
      and the HMS nginx site `infra/nginx/hms-site.conf.example` with HTTPS for the HMS domain.
- [ ] **Backups.** `hms-backup.timer` enabled (every 15 minutes), `/etc/hms/backup.env` names the off-server target and
      the public key, the private key is kept off the server in two places, one restore test with documents recorded in `docs/STANDALONE_DEPLOYMENT.md` section 4. The integration master key is backed up separately.
- [ ] **Monitoring.** `hms-healthcheck.timer` enabled with `HMS_ALERT_WEBHOOK` and `HMS_ALERT_CONTACT` (the person on
      call); a test alert arrived (`hms-healthcheck.sh --test`) and the drill in `docs/STANDALONE_DEPLOYMENT.md` section 5
      is done; an external uptime check on
      `https://<HMS domain>/health/ready`.
- [ ] **Security settings.** `ENVIRONMENT=production`, `ALLOWED_ORIGINS` lists only the HMS domain; open items in
      `docs/SECURITY_REVIEW_A23.md`.
- [ ] **Worker service (required).** Install and enable `infra/systemd/hms-worker.service`
      (`systemctl enable --now hms-worker`). Without the worker **no patient message is sent** (appointment,
      OTP, prescription), patient routes never expire, no-shows are never marked and dead notifications are never
      failed. Exactly one worker per environment is enough; several are safe (jobs take an advisory lock).
- [ ] **Health checks.** After `systemctl start` of the API and worker, `curl -fsS http://127.0.0.1:8100/health/ready`
      must return 200. Point uptime monitoring at `/health/ready` (503 names the failing component: `database`,
      `redis` or `worker`). Leave `EXPOSE_API_DOCS` unset so API docs are off in production.
- [ ] **Redis** running. OTP send/verify and field-staff login **fail closed** (503) without Redis; the other
      rate limits fail open.
- [ ] **`.env`** (never commit it): `SECRET_KEY` (long random; patient and field tokens derive their keys from it,
      so rotating it signs everyone out), `DATABASE_URL`, `REDIS_URL`, `PUBLIC_BASE_URL` (the public https origin,
      used in patient document links — without it, prescription links cannot be sent).
- [ ] **Frontend** built with `npm ci && npm run build` (green since A-10b) and served by nginx.
- [ ] **CI.** `.github/workflows/ci.yml` runs on every pull request and push to `main` (A-37). Confirm the latest
      run on `main` is green and that "require CI" is set on `main` in GitHub branch protection.

## 2. Database and migrations

- [ ] **Backup before every migration run** (`sudo systemctl start hms-backup`; stop the timer while migrating).
- [ ] **Rehearse on a copy of staging data first**: `alembic upgrade head` (public, then every tenant schema).
      Migration **0100** rewrites facility ids into one default facility per tenant; a unique constraint that
      includes `facility_id` with rows under two old ids would fail it — the rehearsal shows this before production.
- [ ] **Never downgrade past 0099 on production**: its downgrade drops `prescriptions.consultation_id`,
      `doctor_id` and `status`, even where they existed before 0099.
- [ ] After upgrading: `alembic heads` shows a single head and `alembic current` shows it for every tenant.
- [ ] Users signed in before 0100 may carry an old pharmacy facility id in their token until it expires or they
      sign in again — ask staff to sign out and in after the cutover migration.

## 3. MSG91 verification (once, in MSG91 TEST mode) — owner: hospital / product

The request formats follow MSG91's documentation and have **not** been tried against a real account.

- [ ] Send each template once through HMS, on WhatsApp and SMS, to a staff phone.
- [ ] Send one patient OTP (website/app sign-in) and confirm it arrives and verifies.
- [ ] Capture the real **delivery-report** and **WhatsApp button-reply** webhook bodies MSG91 posts back. Hand them
      over (phone numbers removed): `services/notification_webhooks.py` (`_ID_KEYS`, `_STATUS_KEYS`, `_STATUS_MAP`)
      and the WhatsApp request shape may need adjusting; the bodies become test fixtures.
- [ ] Confirm notifications move `queued → sent → delivered/read` in HMS.

## 4. Per-tenant setup (each hospital)

**Messaging vendor.** Each hospital uses its own account with **MSG91 or Twilio** (A-05b); the hospital admin
enters the details. Choose one vendor per channel (SMS, WhatsApp) under Admin → Integrations → communication routes,
then register that vendor's templates (Admin → Message Templates). The vendors can differ per channel, e.g. SMS through
MSG91 and WhatsApp through Twilio.

**Where each detail goes.** The connection (Admin → Integrations) holds only the account, credentials and sender
numbers. Every template id — MSG91 flow ids and WhatsApp template names, Twilio Content SIDs, and the OTP template —
goes on Admin → Message Templates. A route can only be chosen once the connection has the sender for that channel.

**Twilio connection** (if Twilio is the vendor for a channel):

- [ ] Account SID, API key SID and **API key secret**; **auth token** (verifies delivery-status callbacks and
      patients' button replies — without it A-12 replies cannot be accepted).
- [ ] SMS: sender phone number or messaging service SID (DLT registration for India is done in Twilio).
- [ ] WhatsApp: `whatsapp_sender` (the approved WhatsApp number).
- [ ] `PUBLIC_BASE_URL` set — HMS sends the status-callback URL
      `https://<host>/api/v1/integrations/webhooks/twilio/<integration_endpoint_id>` with every message.
- [ ] Content templates approved in Twilio; register each with its Content SID (`HX…`). Put the variables in the
      order the Twilio template numbers them; a WhatsApp media template takes the document link as its last variable.
- [ ] An **`otp`** SMS template (variables `otp`, `expiry_minutes`) — Twilio has no OTP service in HMS.
- [ ] Only one of SMS sender number / messaging service SID is needed for SMS; `whatsapp_sender` only for WhatsApp.
- [ ] `doctor_unavailable` WhatsApp Content template with quick-reply button **ids** `reschedule`, `other_doctor`,
      `cancel` (A-12), and the WhatsApp sender's **incoming-message webhook** set to the same
      `.../webhooks/twilio/<integration_endpoint_id>` URL so button replies reach HMS.

**MSG91 connection** (if MSG91 is the vendor; Admin → Integrations; API `POST /api/v1/integrations/connections`, secrets via
`POST /api/v1/integrations/connections/msg91/secret`, then `.../test` and `.../enable`):

- [ ] Auth key (secret) and `webhook_secret`; `whatsapp_integrated_number` if MSG91 sends WhatsApp.
- [ ] An **`otp`** SMS template for MSG91 under Message Templates: its reference is the **MSG91 OTP template id**
      (patient sign-in through MSG91's OTP service). Connections saved before this change keep working from the
      OTP template id they already hold until this is added.
- [ ] Select MSG91 for the **SMS** and **WHATSAPP** communication routes (`PUT /api/v1/integrations/communication-routes/{channel}`).
- [ ] In the MSG91 dashboard, set the webhook URL to
      `https://<host>/api/v1/integrations/webhooks/msg91/<integration_endpoint_id>` with header
      `X-HMS-Webhook-Secret: <webhook_secret>`.

**Message templates** (Admin → Message Templates, or `POST /api/v1/notification-templates`). Register each key for
the vendor of each channel — MSG91: WhatsApp template name / SMS flow id; Twilio: Content SID — variables in template
order:

| template_key | variables | used by |
| --- | --- | --- |
| `appt_confirmed` | `patient_name`, `hospital_name`, `appointment_date`, `appointment_time`, `doctor_name` | booking |
| `appt_rescheduled` | same as `appt_confirmed` (new time) | reschedule (A-10) |
| `appt_cancelled` | same as `appt_confirmed` (cancelled time) | cancel (A-10) |
| `patient_welcome` | `patient_name`, `hospital_name`, `uhid` | registration |
| `appt_reminder` | same as `appt_confirmed` | day-before and 2-hours-before reminders (A-11) |
| `doctor_delayed` | same as `appt_confirmed` + `expected_time` | doctor running late (A-12) |
| `doctor_unavailable` | same as `appt_confirmed`; WhatsApp buttons `reschedule`, `other_doctor`, `cancel` | block / leave (A-12) |
| `doctor_available` | same as `appt_confirmed` | disruption undone (A-12) |
| `prescription_ready` | `patient_name`, `hospital_name`, `doctor_name`, `document_link` | consultation completion |

- [ ] All nine registered for both channels (missing ones are recorded as unsendable, not sent).
- [ ] Reminder timing: `REMINDER_DAY_BEFORE_LOCAL_TIME` (default 18:00 tenant time) and `REMINDER_HOURS_BEFORE`
      (default 2) in `.env` — one setting for all hospitals for now. Doctor-delayed/unavailable templates come with A-12.

**Public website / app access**

- [ ] Tenant **slug** set (it is the `{tenant_slug}` in `/api/public/v1/{tenant_slug}/...`). It was back-filled from
      the schema name; a tenant without a slug is not reachable publicly. There is no API/UI for it yet
      (A-08 #2) — set it in SQL: `UPDATE public.tenants SET slug = '<slug>' WHERE schema_name = '<schema>';`
      (2–63 characters: lowercase letters, digits and hyphens, starting with a letter or digit).

## 5. Data setup (each hospital) — owner: hospital admin

- [ ] Default facility exists and is correct (name, address, timezone) — Facilities admin.
- [ ] Doctors, departments and **weekly schedule sessions** configured (Admin → Doctor Schedules).
- [ ] **Overflow capacity per session** (Doctor Schedules → "Overflow"). Existing sessions start at **0**: once
      a session's slots are full, every walk-in then needs a receptionist override with a reason (A-09).
- [ ] Field-staff users (home service) created with role `field_staff`; each binds to one device at first login.
- [ ] Consultation fees and Razorpay connection (if online payment is used).

## 6. Checks after go-live (first days)

- [ ] **Walk-in failures before A-09.** Since migration 0092, walk-in registration (`POST /api/v1/queue`) failed
      on PostgreSQL (`visits.facility_id` NOT NULL) until #27. Check staging/production logs for 500s on that route
      and re-register affected patients if needed.
- [ ] Worker log: periodic jobs run (`routing_expiry`, `notification_fallback`, `notification_dead_events`,
      `appointment_no_show`, `appointment_hold_expiry`, `appointment_reminders`,
      `notification_variables_retention`); no outbox events piling up as `dead`
      (`SELECT event_type, count(*) FROM <schema>.outbox_events WHERE status = 'dead' GROUP BY 1`).
- [ ] Notifications stuck or failed: `SELECT template_key, status, error FROM <schema>.notifications
      WHERE status IN ('queued', 'failed') ORDER BY created_at DESC LIMIT 50` — usually a missing template or route.
- [ ] Automatic no-shows look right the morning after the first day (only past-day appointments without a visit).

## 7. Known limitations at pilot (accepted for now)

- Patient prescription PDF shows the OPD snapshot only (no diagnosis, notes, lab tests, follow-up) — doctors to
  decide (A-05 #11).
- `notifications.variables` keeps the patient's first name and UHID — to be settled in the DPDP/retention review
  (A-05 #6).
- Availability uses the tenant timezone, not each facility's (matters only with facilities in other timezones).
- A wrongly marked no-show can be undone only by a hospital admin on the same day (A-10a).
- Lab report files are stored in the uploads folder (`lab-reports/`) and are part of the backup (HMS-R016, HMS-R019).
