# HMS OPD API Contract

## Base URLs

- Development API: `http://localhost:8000`
- OpenAPI JSON: `/api/openapi.json`
- Swagger UI: `/api/docs`
- Health: `/health` (liveness), `/health/ready` (readiness; see below)
- Static uploads: `/uploads/tenant-logos/...` only. Nothing else under the uploads directory is served (A-05a);
  patient documents are available only through staff endpoints or signed links (`/api/public/v1/documents/{token}`).

Authenticated tenant APIs use `Authorization: Bearer <access-token>`. Tenant identity comes from the signed JWT and is never accepted from a client tenant header or body field.

## Core Resources

| Area | Main endpoints | Required linkage |
| --- | --- | --- |
| Patients | `/api/v1/patients` | Patient identity and UHID |
| Visits | `/api/v1/visits`, `/api/v1/visits/{visit_id}/tat` | `visit_id` encounter backbone |
| Queue | `/api/v1/queue`, `/api/v1/queue/summary` | Queue token, priority metadata, visit and SLA summary |
| Pre-vitals | `/api/v1/vitals` | Visit |
| Consultation | `/api/v1/consultations` | Visit |
| Prescriptions | `/api/v1/prescriptions` | Visit and consultation |
| Lab | `/api/v1/lab` | Visit and independent lab status; `visit_id` is a real, backend-enforced filter and Doctor requests are additionally scoped server-side to their own visits |
| Pharmacy | `/api/v1/pharmacy` | Prescription and visit |
| Billing | `/api/v1/billing` | Visit, invoice, payment, refund |
| Feedback | `/api/v1/feedback` | One feedback record per visit |
| Nurse roster | `/api/v1/nurse-roster` | Nurse, department, date, shift |

## Feedback

`POST /api/v1/feedback` accepts `visit_id`, `rating` from 1 to 5, optional `comments`, and `channel` (`qr`, `sms`, `whatsapp`, `kiosk`, or `staff`). A visit can have one feedback record. Duplicate submissions return `409`.

**Asking patients (HMS-R049).** Off at first. `GET` and `PUT /api/v1/feedback/settings` `{enabled}` (hospital_admin); `link_ready`
is false while `PUBLIC_BASE_URL` or the hospital's public address is missing. When on, the worker job `feedback_requests` (every 10
minutes) sends the template `feedback_request` for closed visits: 2 to 48 hours after they closed, between 9:00 and 20:00 of the
hospital's time, once for a visit and at most once in 30 days for a patient. A patient who declined messages gets none.
The link opens `/book/{slug}/feedback/{token}` for 14 days. Behind it, without a sign-in and rate limited:
`GET /api/public/v1/{slug}/visit-feedback/{token}` → `{doctor_name, day, answered}` and `POST` of the same address `{rating, comments?}`
(204; 409 when answered already; 404 for a wrong or old link).

`GET /api/v1/feedback?date_from=&date_to=&doctor_id=&limit=` (operations_manager, hospital_admin) lists answers, newest first, at most
1000, with `doctor_name`, `visit_day` and, for the hospital admin only, `uhid`. Visits that were asked and did not answer are left out.
The screen is Reports, Patient Feedback.

## Tenant Communication Integrations

Hospital administrators manage provider connections through `/api/v1/integrations`. Provider credentials are write-only and stored using the configured integration secret store.

- `GET /api/v1/integrations/providers` lists supported providers, channels, and configuration fields.
- `GET /api/v1/integrations/connections` lists this tenant's configured connections without returning secret values.
- `POST /api/v1/integrations/connections` creates a tenant-scoped provider connection.
- `GET /api/v1/integrations/communication-routes` returns the tenant's independent `SMS` and `WHATSAPP` provider/environment selections.
- `PUT /api/v1/integrations/communication-routes/{channel}` selects an enabled communication connection for one channel. The provider connection must belong to the authenticated tenant and support that channel.
- `DELETE /api/v1/integrations/communication-routes/{channel}` clears the channel selection.

MSG91 is configurable for SMS and WhatsApp (A-05). Its connection takes an optional public field `whatsapp_integrated_number` (needed for the `WHATSAPP` route) and an optional secret `webhook_secret` (needed for the MSG91 webhook). Patient messages (appointment confirmation, welcome, prescription ready) are sent by the worker through MSG91 templates; Twilio is used only for staff credential messages.

The backend MSG91 adapter implements OTP send/verify/retry and SMS Flow requests with the tenant's selected SMS connection. Activation and password-reset endpoints are not part of this provider phase. See the [MSG91 SMS manual test procedure](./MSG91_SMS_MANUAL_TEST.md) for controlled development testing.

## Razorpay keys per hospital (online payments)

Razorpay keys come from the hospital's own Razorpay connection (Integrations: provider `razorpay`, capability
`payment`, key ID plus secrets `key_secret` and `webhook_secret`), not from server settings. The enabled
connection is used; if a hospital has both, LIVE wins over TEST.

- Walk-in registration (`POST /api/v1/queue`) and appointment check-in create the Razorpay order with those keys
  and send the POS `payment_request` with the hospital's `razorpay_key_id`. Without a Razorpay connection (or,
  for walk-ins, without the `razorpay` feature) registration still succeeds: no order and no POS request are
  made, and the draft invoice stays open for payment at the counter.
- `GET /api/v1/billing/public-config` returns the hospital's key ID (`""` when not set up). `GET
  /api/v1/billing/config` returns the same and is kept for older clients; both need a staff token (401 without
  one; it used to be unauthenticated) (A-39).
- `POST /api/v1/billing/{invoice_id}/sync-payment` and `POST /api/v1/billing/{invoice_id}/resend-pos` answer
  **409** "Payments not configured" when the hospital has no active Razorpay connection (A-39).
- The pharmacy online-payment request still creates the invoice without a Razorpay order in that case (follow-up).
- There is no server-wide Razorpay fallback: `RAZORPAY_*` settings were removed (e54c9da).
- Walk-in billing timestamps are recorded on the visit (`billing_started_at`; also `billing_completed_at` for a
  waived follow-up), not on the invoice.

## Facilities (A-06)

A facility is a site of the hospital tenant. Every `facility_id` column in the tenant schema references
`facilities`; exactly one active facility is the default (code `MAIN`; for existing tenants its id is the tenant id).

- `GET /api/v1/facilities?include_inactive=false` — any tenant staff role; default facility first.
- `POST /api/v1/facilities` — hospital_admin: `code` (`A-Z0-9_-`, unique, 409 on duplicate), `name`, optional
  `address`, `timezone` (IANA name, default `Asia/Kolkata`), `is_default`. Audited.
- `PATCH /api/v1/facilities/{id}` — hospital_admin: `name`, `address`, `timezone`, `is_active`, `is_default`.
  Setting `is_default=true` moves the default; the default facility cannot be deactivated or un-defaulted (409).
  Facilities are never deleted. Audited.

Facility on scheduling:

- Doctor schedules carry `facility_id` (create/update accept it; omitted = default facility; unknown or inactive
  = 422). Doctor onboarding schedules follow the same rule.
- `GET /api/v1/appointments/slots?doctor_id=&date=&facility_id=` and
  `GET /api/v1/doctor-schedules/{doctor_id}/availability?from_date=&to_date=&facility_id=` return only sessions at
  that facility when `facility_id` is given; each slot includes `facility_id`. Booked counts are per doctor and slot
  across facilities.
- A booked appointment takes the facility of the schedule session it was booked into (`facility_id` in
  `AppointmentRead`).
- Pharmacy location setup uses the default facility when the tenant has no pharmacy locations yet.

## Service tariff and rate plans (A-13)

`services` (what the hospital charges for), `rate_plans` (general, corporate, staff, senior, insurance, other) and
`service_prices` (service × rate plan × facility, `effective_from`–`effective_to` inclusive; `facility_id` null =
all facilities; `effective_to` null = open-ended). Exactly one active plan is the default (`GENERAL`). Money is a
decimal string in JSON.

Read roles: hospital_admin, receptionist, billing_officer (not operations_manager). Write: hospital_admin; every
write is audited.

- `GET /api/v1/tariff/rate-plans?include_inactive=false` — default plan first.
- `POST /api/v1/tariff/rate-plans` — `code` (stored upper-case, unique, 409), `name`, `plan_type`, `notes`.
- `PATCH /api/v1/tariff/rate-plans/{id}` — `name`, `notes`, `is_active`. The default plan cannot be deactivated (422).
- `GET /api/v1/tariff/services?q=&category=&include_inactive=false&limit=100`
- `POST /api/v1/tariff/services` — `code` (unique, 409), `name`, `category`
  (`consultation|lab|procedure|package|pharmacy`), `sac_hsn`, `gst_rate` (0–100, default 0).
- `PATCH /api/v1/tariff/services/{id}` — `name`, `sac_hsn`, `gst_rate`, `is_active`. A service linked to a doctor
  or lab test takes its name and status from that master (changing them here = 422).
- `GET /api/v1/tariff/services/{id}/prices` — all price periods.
- `POST /api/v1/tariff/services/{id}/prices` — `rate_plan_id` (active, else 422), `facility_id` (optional),
  `price` (≥ 0), `effective_from`, `effective_to`. A period overlapping another for the same service, plan and
  facility = 409. Prices are never edited in place.
- `POST /api/v1/tariff/prices/{id}/end` — `effective_to`: shortens a period (the only change allowed).
- `GET /api/v1/tariff/price?service_id=&rate_plan_id=&facility_id=&on=` — price quote; `on` defaults to today in
  the tenant timezone. Resolution order: requested plan at the facility → requested plan, all facilities → default
  plan at the facility → default plan, all facilities. An inactive requested plan falls back to the default.
  Returns `price`, `rate_plan_id` actually used, `service_price_id`, the period and `fell_back_to_general`; 404 when
  no price applies.

Where prices are read:

- Patients carry `rate_plan_id` (`POST/PATCH /api/v1/patients`, `PatientRead`; null = default plan; unknown or
  inactive = 422). Each new visit records `rate_plan_id` (`VisitRead`): the patient's active plan, else the default.
- The consultation fee on walk-in registration (`POST /api/v1/queue`), appointment check-in and the billing-page
  prefill (`doctor_consultation_fee` in `VisitRead`) is the tariff price of the doctor's consultation service for
  the visit's plan and facility.
- Lab order and prescription lab-test snapshots take the price for the visit's plan and facility and record
  `rate_plan_id` (the plan the price came from) in each test snapshot.
- Every doctor has a consultation service (`CONS-…`) and every Lab Test Master row a lab service (`LAB-<code>`).
  Creating a doctor or lab test, or changing `consultation_fee` / `price` through the existing endpoints, starts
  a new default-plan, all-facility price from that day; earlier periods are kept. The legacy columns remain and
  are still returned, but billing reads the tariff.

## Consolidated visit bill and GST lines (A-14)

Every invoice has lines in `invoice_lines` with a GST breakup; `invoices.line_items` (JSON) is now a read-only
mirror of those lines for older clients (each entry adds `source`, `qty`, `rate`, `discount`, `taxable_value`,
`gst_rate`, `cgst`, `sgst`, `igst`, `hsn_sac`, `total`; `amount` = line total).

- **One open bill per visit** (`source = "visit"`): consultation and procedure charges; lab charges have their own (HMS-R070). Registration and
  check-in open it with the consultation line (a waived follow-up records the fee as a full discount and the ₹0
  bill as `paid`); the billing desk, or else lab verification, adds the order's tests to the lab bill once; `POST /api/v1/billing` adds charges to it.
  At most one live (not cancelled/refunded) visit bill exists per visit (database-enforced). Adding a charge to a
  paid bill reopens it: `partially_paid` (or `pending` when nothing was paid) for the balance.
- **Pharmacy** dispenses keep their own invoice (`source = "pharmacy_dispense"`), because payment authorises the
  dispense; their lines are tax-inclusive at MRP. Retail sales without a visit are unchanged.
- **Line arithmetic**: tax-exclusive (tariff services): taxable = qty × rate − discount, CGST = SGST =
  round(taxable × GST% / 2) (IGST for an inter-state line). Tax-inclusive (MRP): the patient pays qty × MRP; the
  tax is carved out and any rounding paisa stays in the taxable value. Rounding is half-up to the paisa per line;
  header `subtotal` = Σ(taxable + discount), `discount` = Σ discount, `tax` = Σ GST, `total` = Σ line totals, so
  `total = subtotal − discount + tax` always holds.
- **Payments**: every path (counter, Razorpay webhook, Razorpay sync, nurse desk "admit", pharmacy Razorpay verify)
  records a `payments` row and adds to `paid_amount`. A Razorpay webhook payment must be positive and no more than
  the balance (it may be less than the total of a bill that gained charges after its order was created). POS
  requests and orders are for the balance.

Endpoints:

- `POST /api/v1/billing` — `{visit_id, line_items: [{service_id? | description, amount (unit rate, legacy),
  rate?, qty?, gst_rate?, hsn_sac?}], discount?}`. A `service_id` line takes the service's name, SAC and GST rate.
  A bill-level `discount` is spread over the new lines (to the paisa) before GST. A non-zero `tax` is refused (422):
  GST comes from the lines. Returns the visit bill (201). No longer 409 when a draft exists: the charges are added.
- `GET /api/v1/billing/visit/{visit_id}` — the live visit bill when there is one, else the latest invoice.
- `GET /api/v1/billing/queue-bills` — the same bill for every visit with a queue token from the last 24 hours, in one
  call: `[{visit_id, id, status, total, razorpay_order_id}]` (HMS-R005; the queue page asked once per patient).
- `GET /api/v1/billing/worklist?state=unpaid|part_paid|paid` (HMS-R009) — the billing home: bills made today that are
  still to be collected, or bills paid today, with patient, UHID, token, doctor and balance. `older=true` lists the due
  bills from before today. `q` searches every bill by name, phone, UHID, today's token (up to three digits) or receipt
  number instead, and adds today's visits without a bill (`status: "no_bill"`, `id` is the visit's). Paging as for the
  worklists. Receptionist, billing officer and hospital admin; the caller's facility only.
- `GET /api/v1/billing/dues` — `{today_total, today_count, older_total, older_count}` still to collect. The day-end report
  (`GET /api/v1/cash-shifts/reports/day-end`) returns the same figure for its day as `dues_total` and `dues_count`.
- `GET /api/v1/billing/visit/{visit_id}/statement` — every live invoice of the visit with its lines, totals,
  paid, balance and a GST summary by rate.
- `GET /api/v1/billing/{invoice_id}/lines` — the invoice's lines.
- Invoice PDF (`POST /api/v1/billing/{id}/documents/finalize`) prints HSN/SAC, qty, rate, discount, taxable value,
  GST %, CGST, SGST, IGST and amount per line, and a GST summary by rate. Documents finalized before A-14 are
  unchanged.

## Discount approval, cancellation and credit notes (A-15)

- **Discount limits** per role: `GET /api/v1/billing/discount-limits`; `PUT /api/v1/billing/discount-limits/{role}`
  `{max_percent, max_amount}` (hospital_admin; audited). No row = 0, so every discount by that role needs approval;
  `hospital_admin` is never limited. The check is cumulative (the bill's existing discount + the new one), against
  both the percent of the bill's gross and the amount.
- `POST /api/v1/billing/{invoice_id}/discount-requests` `{amount | percent, reason}` → within the caller's limit the
  discount is applied at once (`status: APPROVED`); above it the request is `PENDING`. One pending discount request
  per bill (409). Discounts are spread over the lines in proportion to their net and GST is recomputed; a discount
  may not take the bill below what has been paid (409). Pharmacy dispense invoices cannot be discounted.
- `POST /api/v1/billing` with a `discount` above the caller's limit → 403 (add the charges, then request it).
- `GET /api/v1/billing/approval-requests?status=PENDING&invoice_id=` — discount and cancellation requests.
- `POST /api/v1/billing/approval-requests/{id}/approve|reject` `{note}` (billing_officer, hospital_admin). The
  requester cannot decide their own request (403); a discount needs an approver whose own limit covers it; a
  cancellation needs a hospital admin.
- **Cancellation** `POST /api/v1/billing/{id}/cancel` `{reason}` (required, 422 when blank): only when nothing has
  been collected (else 409, use a credit note). hospital_admin cancels at once and is recorded as approver; a
  billing officer gets **202** `{"approval_request": {...}}`. Pharmacy dispense invoices keep their own permission
  and are cancelled at once. `InvoiceRead` adds `cancelled_at`, `cancelled_by`, `cancel_reason`,
  `cancel_approved_by`, `refunded_amount`. A cancelled bill and its lines are immutable (database triggers).
- **Credit notes** `POST /api/v1/billing/{id}/credit-notes` `{reason, lines?: [{invoice_line_id, amount}]}` on a
  fully paid bill (part-paid: see HMS-R042): per line up to what is still creditable, or (no `lines`) everything still refundable. Each line
  carries the original GST in proportion (`taxable + CGST + SGST + IGST = total`); numbered `CN-000001` per
  hospital; paired with one refund of the same amount (`refunds.credit_note_id`). When all collected money has
  been refunded the bill becomes `refunded`. `GET /api/v1/billing/{id}/credit-notes` lists them.
  `POST /api/v1/billing/{id}/refund` (full refund) now issues a credit note for the refundable amount.
- Every step is audited (`DISCOUNT`, `REQUEST_DISCOUNT`, `APPROVE_*`, `REJECT_*`, `REQUEST_CANCEL`, `CANCEL`,
  `CREDIT_NOTE`, `REFUND`).

## Prices on screen and billing from them (HMS-R043)

Page `/admin/tariff` (hospital admin). Tariff readers are the hospital admin, billing officer and receptionist.

- `POST /api/v1/tariff/services/{id}/price-changes` (hospital admin): `price`, `effective_from` (today or later, else 422),
  optional `rate_plan_id` (default: the general plan) and `facility_id`. The price in force ends the day before; one
  planned for later stays; a price that starts the same day is corrected. A general price from today is also written to
  the doctor's fee or the lab test.
- `GET /api/v1/tariff/services` now takes `page` with `limit`, answers `X-Total-Count`, and gives today's general `price`.
- `GET /api/v1/tariff/catalogue?visit_id=&q=&limit=20`: what can be charged on this visit at today's price for its rate
  plan and facility, the visit's doctor first. `price` is null where there is none. `may_type_charges` is for this user.
- `PUT /api/v1/tariff/visits/{visit_id}/rate-plan` (billing officer, hospital admin): `rate_plan_id`, kept on the visit and
  the patient. Charges already on a bill keep their price.
- `GET`, `PUT /api/v1/tariff/billing-rules`: `typed_charges` is `billing` (default: billing officer and hospital admin) or
  `counter` (reception too). PUT: hospital admin.
- `POST /api/v1/billing`: a line with `service_id` and no amount is charged at the list price. **Changed:** a line without a
  service, or at another price than the list, is 403 for a user without that right. A service with no price today is 422,
  unless a user with the right gives the amount. A price other than the list is written to the audit log.
- Bill lines carry `details.service_code`; it is also in `line_items`, on the statement and on the PDF.
- Editing a doctor or lab test changes its price only when the fee or price itself was sent. `consultation_fee` of a doctor
  is today's price from the list.
- `PATCH /api/v1/departments/{id}`: `payment_rule` is `warn` (default), `block` or `off` (BD-06). `GET /api/v1/visits` gives
  `payment_notice` (`warn`, `block` or null) for a patient still to see the doctor with an unpaid visit bill. With `block`,
  calling the patient in and starting the consultation answer **402**. An emergency token is never held back, and a visit
  without a bill counts as nothing to pay.

## Payment accounts by department (HMS-R044)

- **Accounts.** Next to the hospital's Razorpay connection (`razorpay`) a hospital can add `razorpay_pharmacy` and
  `razorpay_lab` (capability `payment`, the same fields). A department without an enabled account uses the hospital's. One
  that is enabled but incomplete answers 409; its money never goes to another account. No account per branch yet.
- **Which bill, which account.** Pharmacy bills belong to the pharmacy account, lab bills to the lab account, the rest to the
  hospital's. The account is stored on the online order (`invoices.payment_account`), the payment and the refund (`account`;
  empty means hospital). Sync, webhook and refund use the stored one, also when the set-up changed meanwhile.
- **Lab bill.** Lab charges go on a bill of their own, `source` `visit_lab`, one open per visit, with or without a lab
  account (**changed** by HMS-R070).
  `POST /billing` with lab services and other charges makes both bills, spreads the discount over them, and returns the
  visit bill with `lab_bill_id`. Lab charges billed before stay where they are. A package stays on the hospital bill.
- **Webhook.** Each connection has its own address, `POST /api/v1/integrations/webhooks/razorpay/{endpoint_id}`, and secret.
  An order of another account is 400. `refund.failed` is handled too; both events must be chosen in Razorpay.
- `POST /billing/{id}/resend-pos` (now also billing officer) makes the online order when the bill has none, or when its order
  is paid and money is owed again. Two calls at once make one order. 502 when Razorpay does not accept it.
- `PUT /tariff/billing-rules` `online_refunds`: `manual` (default, HMS only records the refund) or `automatic`. Each rule may be
  sent alone. With `automatic` a credit note that returns online money sends it to Razorpay from the worker, through the
  account that took it, over several payments when one is not enough. `GET .../credit-notes` lists them as `refunds`
  (`status` `pending`, `completed`, `failed`; `failure`).
- `POST /billing/refunds/{refund_id}/retry` sends a failed refund again; `.../returned-by-hand` `{note}` closes it. Billing
  officer and hospital admin, audited, 409 unless it failed. `GET /billing/worklist?state=to_refund` lists these bills
  (`refund_failed`).
- The day-end report has `accounts`: `collected`, `refunded`, their `_online` part and `net` for each account, counter money
  included. Refunds not made yet are not in it.
- `POST /integrations/connections/{provider}/test` now really tests a Razorpay connection (`success`, `error`). A LIVE one can
  be enabled only after its present keys passed.

## Money screens (HMS-R042)

- **No double payment or refund.** `POST /billing/{id}/pay` and `/payments` take an optional `expected_paid` (the bill's
  `paid_amount` as shown to the cashier); `/refund` and `/credit-notes` take `expected_refunded` (`refunded_amount`). When
  the bill has moved on meanwhile the answer is 409 and nothing is saved. The bill page always sends them.
- **Part-paid bills.** `/refund`, and `/credit-notes` without `lines`, also close a `partially_paid` bill: the credit note is
  for the whole charge, the refund is what was paid, and the bill becomes `refunded` with nothing left to collect. With
  `lines` it is 409. A credit note's answer has `refund_amount` and `refund_method` next to its `total`.
- **Money to return.** `GET /billing/worklist?state=to_refund` lists, whatever their date, bills with money of a cancelled
  visit and bills overpaid after a move to a cheaper doctor. The latter is `invoices.refund_due` (migration 0143, also in
  `InvoiceRead`); a credit note brings it down. Rows have `visit_cancelled`.
- `GET /billing/approval-requests` adds `visit_id`, `patient_name`, `uhid`, age, sex and `bill_total` to each request.
- `GET /billing/visit/{visit_id}/statement` adds `refunded_amount`, per bill and in total.
- Returning money and cancelling: billing officer and hospital admin. Discounts and payments: reception too.

## Cashier shifts and day-end closing (A-16)

- Roles that collect money (`receptionist`, `billing_officer`, `nurse`, `pharmacist`, `hospital_admin`) open a
  shift: `POST /api/v1/cash-shifts/open` `{opening_float}` → 201. One `OPEN` shift per user (409 otherwise).
- **Counter payments need an open shift.** `POST /api/v1/billing/{id}/pay`, admit-patient collection and pharmacy
  cash billing return **409** `"Open a cash shift before collecting payments"` without one. Each `payments` row
  records `shift_id` and `collected_by`. Online/webhook payments (Razorpay, POS sync) are not tied to a shift.
- `GET /api/v1/cash-shifts/current` — the caller's open shift with live `collections` per mode and
  `collected_total`, or `null`.
- `GET /api/v1/cash-shifts?day=YYYY-MM-DD&facility_id=` — shifts opened that day (tenant timezone). Cashiers see
  their own; `billing_officer` and `hospital_admin` see all (the operations manager sees no billing).
- `POST /api/v1/cash-shifts/{id}/close` `{counted: {cash: "1500.00", upi: "..."}, remarks}` — own shift only
  (hospital_admin may close anyone's). Stores `system_totals` (sum of the shift's payments per mode; cash includes
  the opening float), `counted`, per-mode `variance` (counted − system) and totals. `remarks` are required when any
  variance is not zero (409). Closing locks the shift row, so a payment in flight either lands before the totals
  are taken or is rejected.
- `POST /api/v1/cash-shifts/{id}/reopen` `{reason}` — hospital_admin only. The previous close is kept in
  `close_history`; the shift goes back to `OPEN`.
- `GET /api/v1/cash-shifts/reports/day-end?day=&facility_id=` (billing_officer, hospital_admin)
  — per facility and day: every shift with its collections, counted and variance, plus totals
  by mode and by user, and the count of shifts still open.
- Open, close and reopen are audited (`OPEN`, `CLOSE`, `REOPEN` on resource `cashier_shift`).

## Refunds in cash shifts, pharmacy refunds, one payment at a time (A-50)

- **Refund mode.** `POST /api/v1/billing/{id}/refund` and `POST /api/v1/billing/{id}/credit-notes` accept an
  optional `refund_method` (`cash`, `upi`, `card`, `razorpay`). Omitted, the money goes back the way the bill's latest
  payment came in: a gateway payment (Razorpay webhook or sync, no shift) is refunded as `razorpay`; a counter
  payment in its own mode. Each `refunds` row now records `payment_method`, `shift_id` and `refunded_by`
  (migration 0121; older rows get the bill's payment method and no shift).
- **Counter refunds need an open cash shift.** A refund in any mode except `razorpay` returns **409**
  `"Open a cash shift before refunding at the counter"` when the caller has no open shift. The refund is stamped
  with that shift, which is share-locked like a payment, so a refund racing the shift close is either in the
  closed totals or refused.
- **Shift close nets refunds:** expected per mode = collections − refunds (+ the opening float for cash).
  `GET /api/v1/cash-shifts/current` and the shift list add `refunds` per mode and `refunded_total`; the day-end
  report adds `refunds` and `refunded_total` per shift, plus `refunds_by_mode`, `refunds_total` and `net_total`.
- **Pharmacy cancel** `POST /api/v1/pharmacy/dispenses/{id}/cancel` on a paid, not yet dispensed bill now refunds
  through a credit note (GST reversed per line, `CN-…` number) instead of zeroing `paid_amount`. The bill keeps its
  `paid_amount`, gets `refunded_amount = total` and status `refunded`. A counter-paid bill needs the caller's open
  shift (409 otherwise, nothing changes).
  An unpaid bill on the dispense is cancelled with it; a part-paid one returns 409 (use a credit note first).
- **Cancelling from the pharmacy queue** `PATCH /api/v1/pharmacy/{pq_id}/status` `{status: "cancelled", notes}` now
  also ends the dispense in progress, with the same stock release, bill cancellation, refund and shift rule as above
  (it used to change only the queue row). `notes` is kept as the reason. Needs `PHARMACY_BILLING_CANCEL` as well when
  a dispense is in progress. 409 once medicine has been dispensed.
- **Continuing an order** `GET /api/v1/pharmacy/{pq_id}/dispense` → `{dispense, invoice}`: the dispense in progress on
  a queue item (status, location) and its bill, so the dispensing window reopens at the step it was left. Both are
  null when nobody has started the order. Needs `PHARMACY_DISPENSE_START`.
- **One payment at a time.** `pay`, `payments`, `sync-payment`, `admit-patient` and the pharmacy
  `verify-payment` lock the invoice row first, so two requests for the same balance record one payment and one
  `invoice.paid` event; the second gets 400/409 (or the already-paid bill for admit-patient).
- **Online pharmacy bill without Razorpay:** `POST /api/v1/pharmacy/{pq_id}/bill` with `payment_method: online`
  returns **409** `"Payments not configured: …"` before any invoice is created (it used to create the invoice and
  then fail).

## Prescription instructions in the patient's language (A-51)

- **Patient language:** `patients.preferred_language` (migration 0122). `POST /api/v1/patients` and
  `PATCH /api/v1/patients/{id}` accept `preferred_language` (`kn`; `null`, `""` or `en` = English; anything
  else 422). `PatientRead` returns it.
- **Hospital second language:** `GET /api/v1/translations/settings` (receptionist, nurse, doctor, pharmacist,
  billing_officer, hospital_admin) → `{second_language, supported: [{code, name, native_name}]}`;
  `PUT /api/v1/translations/settings` `{second_language}` (hospital_admin, audited). Supported now: `kn` (Kannada).
- **Translations** (`display_translations`, maintained by the hospital, no machine translation):
  `GET /api/v1/translations?language=` (doctor, pharmacist, hospital_admin; defaults to the second language, 409
  when none is set) → the standard keys, the saved translations and `missing` standard keys per kind;
  `PUT /api/v1/translations` `{language, kind, source_key, text}` upserts (hospital_admin, audited; the key is
  trimmed and lower-cased); `DELETE /api/v1/translations/{id}` (hospital_admin, audited). Kinds: `frequency`
  (OD, BD, TID, QID, SOS, QHS, Q4H, Q6H, Q8H and the M-A-E-N slots m, a, e, n), `timing` (before/after/with food),
  `route`, `label` (day(s), week(s), month(s), heading) and `medicine` (the name as prescribed).
- **PDF:** when consultation completion snapshots the prescription and the patient's language is the hospital's
  second language, the snapshot gets a `translation` section with whatever wording is translated (missing parts
  are `null`; English patients' snapshots are unchanged). **The PDF still prints English only** (decision 17 Dec:
  stay on reportlab 4.2.5, which cannot shape Kannada text). Printing the line needs reportlab ≥ 4.4 with
  `uharfbuzz` and a Kannada font; that is a separate follow-up.

## Patient allergies, free follow-ups and the prescription PDF (A-17)

- **Allergies** (`patient_allergies`): `GET /api/v1/patient-allergies/patient/{patient_id}?include_inactive=`
  (nurse, doctor, pharmacist, receptionist, hospital_admin); `POST /api/v1/patient-allergies`
  `{patient_id, allergen, allergy_type: drug|food|other, reaction?, severity: mild|moderate|severe|unknown}` → 201
  (nurse, doctor, hospital_admin; 409 when the allergen is already active for the patient, case-insensitive);
  `PATCH /api/v1/patient-allergies/{id}` `{allergy_type?, reaction?, severity?}`;
  `POST /api/v1/patient-allergies/{id}/inactivate` `{reason}`. All audited (`patient_allergy`). Rows are never
  deleted. Free text in `vitals.allergies` was copied by the migration with `source: "vitals"`.
- **Banner**: `GET /api/v1/patient-allergies/banner/visit/{visit_id}` and `/banner/patient/{patient_id}` →
  `{allergies, known_no_allergies, alerts, follow_up_of_visit_id}` (`known_no_allergies` from the latest vitals, only
  when no allergy is recorded; `alerts` = active clinical alerts). `GET /api/v1/visits/{id}` adds `allergies`,
  `known_no_allergies` and `follow_up_of_visit_id`.
- **Free follow-up rule**: doctors carry `free_follow_up_days` (default 7, 0 = off) and `free_follow_up_visits`
  (default 1), set with `PATCH /api/v1/doctors/{id}`. Walk-in (`POST /api/v1/queue`) and appointment check-in
  (`POST /api/v1/appointments/{id}/checkin`) apply it on the server: a revisit to the same doctor within the window
  of the last paid visit is free until that visit's free revisits are used; the visit gets `follow_up_of_visit_id`.
  `waive_fee: true` is now only a request: when the rule does not allow it the call fails with **422**
  `"Not eligible for a free follow-up: …"`. `GET /api/v1/follow-ups/eligibility?patient_id=&doctor_id=` previews
  the decision `{eligible, reason, window_days, free_visits, used, index_visit_id, index_visit_date, days_since}`.
- **Book follow-up**: `POST /api/v1/follow-ups/book` `{visit_id, slot_time?}` (the visit's doctor, receptionist,
  hospital_admin) books an appointment with the same doctor on the consultation's saved `follow_up_date` (first
  free slot unless `slot_time` is given; 422 without a follow-up date, 409 when the day is full).
- **Prescription PDF** now carries the consultation captured at completion: vitals, allergies, chief complaint,
  history, examination, diagnosis (ICD-10), advice/instructions, lab tests ordered and the follow-up date
  (`clinical` in the snapshot; earlier snapshots are unchanged).
- **Patient copy setting**: `GET|PUT /api/v1/settings/clinical-documents` `{show_diagnosis_on_patient_copy}`
  (PUT: hospital_admin, audited; default true). When false, the WhatsApp/SMS link sends a separate
  `prescription_patient` document without the diagnosis; the hospital's copy is unchanged.

## Doctor registration number (A-46)

- `registration_number` (max 50) and `registration_council` (max 100) on `POST /api/v1/doctors`,
  `POST /api/v1/doctors/onboard`, `PATCH /api/v1/doctors/{id}` and every doctor read. Both optional; text is
  trimmed and an empty string clears the value.
- Printed as "Reg. No. KMC-12345 (Karnataka Medical Council)" under the doctor's name on the prescription PDF
  (snapshots taken from A-46 on) and on the external referral letter. Fills `prescriber_registration_number`
  for OPD rows of the Schedule H/H1/X register (blank when the doctor has none).

## Patient screen in the consulting room (A-58)

An optional window on the consulting room PC's second display. The doctor's tab sends it everything inside the
browser (`/patient-screen`, BroadcastChannel); it calls no API, needs no login and stores nothing.

- `GET|PUT /api/v1/settings/patient-screen` `{enabled}` (GET: doctor, hospital_admin; PUT: hospital_admin, audited;
  default **false**). Both also return `suggest_from_notes`: whether this server has a local model (A-60). A room without a second display turns it off on its own computer (kept in that browser).
- `GET /api/v1/prescriptions/{visit_id}/patient-view` (the visit's doctor, hospital_admin; 404 until a prescription is
  saved) → `{visit_id, patient_name, doctor_name, medicines: [{medicine, strength, dose, frequency, timing, route,
  duration, instructions, translation}], lab_tests: [{test_name, notes}], instructions, language}`. Leaves out
  safety warnings, override and free-text reasons, prices and the diagnosis. `translation` holds the A-51 wording when
  the patient's language is the hospital's second language, with `null` for missing parts.
- Visit reads add `consultation_started_at`, set when the doctor presses **Call In**. The patient's name, this time and
  a running timer show from then until the consultation is completed or the next patient is called in.
- The window returns to the hospital logo when the doctor signs out, the session expires, or the HMS tab closes.

## Approved pictures for the patient screen (A-59)

`patient_pictures` (tenant schema, migration 0124). A picture is `PENDING`, then `APPROVED` by a doctor, then `RETIRED`.
There is no edit: retire a picture and upload it again, so that every change is approved. All writes are audited.

- `GET /api/v1/patient-pictures?status=&codes=&codes=` (doctor, hospital_admin). With `codes` (ICD-10) it returns only
  approved pictures for those diagnoses, the most specific link first; a picture linked to `M17` also covers `M17.1`.
- `POST /api/v1/patient-pictures` (doctor, hospital_admin; multipart `title`, `icd10_codes` comma-separated, `source`,
  `licence`, `credit?`, `file`) → 201 `PENDING`. PNG, JPEG or WEBP up to 8 MB, otherwise 422. The file is re-encoded as
  PNG, which removes hidden data such as a photo's location, and stored outside the public uploads folders.
- `POST /api/v1/patient-pictures/{id}/approve` (doctor only; 409 unless `PENDING`) and `/{id}/retire` (doctor,
  hospital_admin; 409 when already retired).
- `GET /api/v1/patient-pictures/{id}/image` (doctor, hospital_admin).

The doctor's browser passes the chosen picture and the drawing to the patient window; the drawing is not stored.

### Suggestions from the notes (A-60)

For notes without a matching ICD-10 code. A model on the hospital's own server (`PICTURE_MODEL_URL`, localhost or a
private IP only) picks from the approved pictures; the doctor decides what to show.

- `POST /api/v1/patient-pictures/suggestions` `{notes}` (doctor) → 202 `{id, status: "pending", pictures: []}`. 409 when no
  model is set up, 422 without notes, 429 after 10 requests a minute, 503 when Redis is down. Only the first 4,000
  characters are used.
- `GET /api/v1/patient-pictures/suggestions/{id}` (the doctor who asked; otherwise 404) → `status` `pending`, `done` or
  `failed`, and up to three approved `pictures`, best first (empty when none fits). Gone after 3 minutes (404).

The notes wait encrypted in Redis, without a patient or visit id, until the worker handles
`picture.suggestion_requested` (empty payload), which deletes them. Nothing is kept in PostgreSQL except the event.

## Prescribing safety: drug allergies (A-26)

- `POST /api/v1/prescriptions` and `PATCH /api/v1/prescriptions/{visit_id}` check every item against the patient's
  active **drug** allergies (generic name, therapeutic class, medicine name). An allergy warning is blocking:
  without a `safety_override_reason` on the item the save answers
  `422 {"detail": {"code": "SAFETY_OVERRIDE_REQUIRED", "message", "warnings": [...]}}` and nothing is stored.
  Each saved item carries `safety_warnings` and `safety_override_reason`; overrides are audited as
  `PRESCRIPTION_SAFETY_OVERRIDE`.
- Warning: `{type: "allergy", severity: "allergy", blocking: true, item_index, medicine, other, note}`. The shape
  leaves room for interaction warnings (`other_index` for a pair) once the hospital chooses an interaction data
  source; drug–drug interactions are not checked yet (decision 14 Dec 2026).
- `POST /api/v1/prescriptions/safety-check` `{visit_id, items}` (doctor, hospital_admin) → `{warnings, blocking}`;
  stores nothing. The prescription screen calls it before saving.
- Pharmacy queue items show `has_safety_overrides`; the item dicts in `medicines` carry the warnings and reason.

## Referrals (A-18)

- `POST /api/v1/referrals` (the visit's doctor, hospital_admin) `{visit_id, kind: internal|external, reason,
  clinical_summary?, urgency: routine|urgent, …}` → 201, numbered `REF-000001` per hospital, audited.
  - **internal** `{to_doctor_id, slot_time? | on_date?}`: books an appointment with that doctor in the same
    transaction (at `slot_time`, else the first free slot on `on_date`, default today; never in the past). Status
    `BOOKED`, `appointment_id` set, appointment notes `Referral REF-…`. 409 when the day has no free slot; 422 when
    referring to the visit's own doctor.
  - **external** `{external_doctor_name? , external_facility?, external_specialty?}` (at least one): status
    `REFERRED`, no appointment.
- `GET /api/v1/referrals/incoming?status_filter=` — internal referrals to the calling doctor (all for an admin).
- `GET /api/v1/referrals/visit/{visit_id}` → `{made: [...], received}`; `received` is the referral whose appointment
  this visit was checked in from, so the receiving doctor sees the reason and summary.
- Completing the receiving consultation marks the referral `SEEN`.
- `POST /api/v1/referrals/{id}/cancel` `{reason}` (referring doctor or admin; 409 once seen or cancelled).
  Cancelling does not cancel the booked appointment.
- `GET /api/v1/referrals/{id}/letter` → referral letter PDF (patient name, UHID, age, gender, recipient, reason,
  summary, diagnosis, vitals, allergies, lab tests, referring doctor; no phone or Aadhaar). Stored write-once as
  document type `referral_letter`; a new version only when the content changed.

## Specialist opinions (A-64)

The visit's doctor asks for an opinion and keeps the patient. Paths are under `/api/v1/opinions`. "Visit's doctor" means
the doctor the visit has now, or a hospital_admin. "Specialist" means the doctor asked, or any doctor of the department
asked until one of them takes the request. Every change is audited, without clinical text.

| Method | Path | Who | Notes |
| --- | --- | --- | --- |
| POST | `` | visit's doctor (not admin) | Asks a doctor or a department. 201. 409 unless the visit is in consultation, or if that doctor or department already has an open request on it. |
| GET | `/mine` | doctor | Requests on the caller's open visits: awaited, declined, or answered and unread. |
| GET | `/visit/{visit_id}` | visit's doctor | All requests on a visit. Never includes an unsigned draft. |
| POST | `/{id}/files` | visit's doctor | Multipart `file`, `label`. PDF, JPEG or PNG, up to 10 MB, 10 files per request. |
| GET | `/{id}/files/{file_id}` | visit's doctor, specialist | The file. |
| POST | `/{id}/cancel` | visit's doctor | `{reason}`. |
| POST | `/{id}/read` | visit's doctor | Marks a signed opinion as read. |
| GET | `/incoming` | doctor | Open requests, urgent first, then those answered in the last 7 days. |
| GET | `/{id}/case` | specialist | The visit, read only: saved notes, vitals, allergies, medicines, verified lab results. No phone number. |
| GET | `/{id}/lab-reports/{order_id}` | specialist | The file of a verified lab report of this visit (HMS-R016). |
| PUT | `/{id}/draft` | specialist | Saves a draft. |
| POST | `/{id}/sign` | specialist | Final. `{findings?, advice?, suggested_medicines?, visit_needed?}`; `visit_needed` is `routine` or `urgent` when the specialist needs to see the patient. 422 without findings or `visit_needed`. |
| POST | `/{id}/decline` | specialist | `{reason}`. |
| GET | `/reception` | reception, billing | `to_bill`: review fees to add. `see_specialist`: patients to send to the specialist, for 24 hours after the case is closed. Urgent ones are listed earlier with `ready: false`. |
| POST | `/{id}/bill` | reception, billing | 204. Adds the report review fee to the visit bill. |
| POST | `/{id}/patient-declines` | reception, billing | 204. `{reason}`. The patient does not want to see the specialist, and leaves the list. |
| GET, PUT | `/settings` | hospital_admin | `{review_fee}`, default `"0"`. Not charged when the specialist needs to see the patient. |

- The specialist sees the patient on a new visit, made with the usual `POST /api/v1/queue` (`priority: urgent` for an
  urgent patient) or `POST /api/v1/appointments`. It has the specialist's normal fee, paid before or after. The patient
  leaves reception's list once a visit or appointment with that doctor is made after the reply.
- `GET /api/v1/visits` sorts by the same priorities as the queue: emergency, urgent, pregnant, disabled, senior citizen,
  normal. Before, only emergency and senior citizen came ahead of the rest.
- `POST` complete-consultation returns 409 while an opinion on the visit is awaited or unread.
- `test_wait.tests` on `GET /api/v1/visits` also lists open opinions, so a patient sent away shows as back when answered.

## Schedule H/H1/X drug register (A-19)

A new report in the existing Pharmacy reports framework (`/api/v1/pharmacy-dashboard`), so it uses the same
permissions (`PHARMACY_REPORT_VIEW` to view, `PHARMACY_REPORT_EXPORT` to download), facility scope and
366-day range limit. Pharmacists can see it.

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/pharmacy-dashboard/reports/scheduled-drugs` | Paged rows. Query: `start_date`, `end_date`, `pharmacy_location_id`, `medicine_id`, `batch_number`, `schedule` (`H`, `H1` or `X`; omitted means all three). |
| GET | `/pharmacy-dashboard/reports/scheduled-drugs/export` | CSV, same filters (the generic export endpoint gains `schedule`). Audited. |
| GET | `/pharmacy-dashboard/reports/scheduled-drugs/pdf` | Landscape A4 register PDF, same filters, max 10,000 rows. Audited as `PHARMACY_REPORT_EXPORTED` with `format: pdf`. |

Each row is one batch issued: `dispensed_at` (in the tenant time zone), `schedule`, `source` (`OPD` or `RETAIL`),
`reference` (dispense id, or the retail receipt number), `patient_name`, `patient_uhid` (or the retail customer
reference), `prescriber_name`, `prescriber_registration_number` (retail only for now), `product_name`, `strength`,
`batch_number`, `expiry_date`, `quantity`.

Sources:
- OPD: `pharmacy_dispense_allocations` with status `CONSUMED`, a stock transaction and a confirmed quantity above
  zero, dated by the dispense's `completed_at`. Proposed or released allocations are not included.
- Retail counter sales with status `FULLY_DISPENSED`, dated by `dispensed_at`, one row per sale allocation.
- A-50 returns, with a **negative** `quantity`, dated the day they came back: `OPD_RETURN` (patient returns once
  accepted, statuses `ACCEPTED`, `REFUND_PENDING`, `REFUNDED`, `RESTOCKED`; only items accepted as restockable;
  `reference` is the return reference, prescriber from the original prescription) and `RETAIL_RETURN` (counter-sale
  returns, `reference` is the return number).

A product is included when its `schedule_category` normalises to `H`, `H1` or `X`; `SCHEDULE_H1`, `Schedule H1`,
`H-1` and `h1` all count as H1. OTC and blank categories are excluded. Patient returns are not netted off: the
register records what was supplied.

## UHID series and Aadhaar (A-21)

**UHID.** New patients get `<prefix><separator><number>`, e.g. `SSSH-00001`, from the hospital's `uhid_seq`
PostgreSQL sequence, so concurrent registrations never collide. A generated UHID that already exists (an imported
record) is skipped. Existing UHIDs are never changed. The default format is `UHID-00001`.

| Method | Path | Roles | Notes |
| --- | --- | --- | --- |
| GET | `/settings/uhid` | hospital_admin | `{prefix, separator, digits, next_number, next_uhid}` |
| PUT | `/settings/uhid` | hospital_admin | Body `{prefix (1–10 letters/digits), separator ("-", "/" or ""), digits (3–9), next_number?}`. `next_number` continues a series (e.g. after the previous system's last number) and can only move forward. A format longer than 20 characters is rejected (422). Audited as `UHID_SETTINGS_UPDATED`. |

**Patients API changes** (`/patients`):
- `aadhar_number` is **optional** on create and update (12 digits; spaces/hyphens allowed; `""` or `null` on
  update clears it). It is stored encrypted (AES-256-GCM under the integration master key) with a keyed hash for
  matching and the last four digits. It is never returned.
- Responses: `aadhar_number` is removed; new `aadhaar_last4`, `aadhaar_masked` (`XXXX XXXX 1234`) and
  `legacy_uhid`. Duplicate candidates (409 on create) carry `aadhaar_masked` instead of the number.
- New optional `legacy_uhid` (max 30) on create and update: the patient's number in the previous system.
- Search `q`: 4 digits also match the Aadhaar last four; 12 digits match the full Aadhaar (via the hash); `q` also
  matches `legacy_uhid`.
- Audit records hold only `aadhaar_last4`, never the number.

Migration `0114` encrypts existing Aadhaar values and drops the plaintext column; it needs the integration master
key (it stops before changing anything if the key is missing and there are Aadhaar values to move).

## MIS reports (A-20)

Read-only reports under `/api/v1/reports/mis`. Query: `start_date`, `end_date` (tenant-local dates, inclusive;
both default to today, at most 366 days) and optional `facility_id`. Each response echoes `start_date`, `end_date`,
`timezone` and `facility_id`. Money is returned as decimal strings.

| Method | Path | Roles | Returns |
| --- | --- | --- | --- |
| GET | `/reports/mis/opd-census` | hospital_admin, billing_officer, operations_manager | `total`, `new`, `repeat`, and `by_department`, `by_doctor`, `by_channel` (each `{key, name, total, new, repeat}`) |
| GET | `/reports/mis/no-shows` | hospital_admin, billing_officer, operations_manager | `totals` and `by_doctor`, `by_channel`: `{booked, attended, no_show, pending, no_show_rate}` |
| GET | `/reports/mis/vitals-skipped` | hospital_admin | HMS-R045: `visits`, `skipped`, `taken_later`, `share` (percent), and `by_department`, `by_person`, `by_reason` (each `{key, name, visits, skipped, taken_later}`) |
| GET | `/reports/mis/revenue` | hospital_admin, billing_officer | `totals` and `by_department`, `by_doctor`, `by_service`: `{discount, tax, billed, credited, net}` |
| GET | `/reports/mis/collections` | hospital_admin, billing_officer | `by_mode` (`{mode, hospital, pharmacy_counter, total, count}`), `collected`, `refunded`, `net` |

How each figure is counted:
- **Census:** visits by registration time; cancelled visits are left out. *New* means the patient has no earlier
  non-cancelled visit; otherwise *repeat*. Channel is the linked appointment's channel; a visit with no
  appointment counts as `desk`.
- **Revenue:** invoice lines by bill date (`invoices.created_at`), cancelled bills left out, less credit-note
  lines by credit-note date (`credited`). Lab and pharmacy lines form their own departments (`Laboratory`,
  `Pharmacy`); every line of a visit counts towards the visit's doctor. Pharmacy counter (retail) sales are a
  `Pharmacy counter` department with no doctor, less retail returns by return date. `net = billed − credited`.
- **Collections:** captured hospital payments and retail pharmacy payments by payment time, by mode; refunds
  (hospital refunds and retail returns) by their date. `net = collected − refunded`.
- **Vitals skipped:** the visits of the census that went to the doctor without pre-vitals; `taken_later` are those whose
  vitals were completed afterwards.
- **No-shows:** appointments by slot time; held and cancelled ones are left out. `no_show_rate` =
  no-shows ÷ (attended + no-shows) × 100, one decimal, where attended is `checked_in` or `completed`;
  `null` when nothing has an outcome yet. Appointments still `scheduled`/`confirmed` are counted as `pending`.

Every group list adds up to its total. The operations manager sees no billing figures (API and menu).

## Public and field APIs (A-08)

Three route groups, each accepting only its own kind of bearer token (the middleware answers `403` for the wrong
kind; patient and field tokens are signed with their own keys derived from `SECRET_KEY`, so they never verify as
staff tokens):

| group | callers | token | tenant from |
| --- | --- | --- | --- |
| `/api/v1/...` | staff web app | staff JWT | the token |
| `/api/public/v1/{tenant_slug}/...` | website, patient app | patient token (or none) | the URL slug |
| `/api/field/v1/...` | field-staff app | field-staff token | the token |

`/api/public/v1/documents/{token}` (A-05) has no slug: the tenant comes from the signed link.

**Tenant slug.** `tenants.slug` (lower case, `a-z0-9-`, unique). Existing tenants got the schema name with `_` → `-`;
new tenants get it the same way. An unknown slug or inactive hospital returns `404`. A patient token is only
accepted for the hospital that issued it (`403` otherwise).

**Rate limits (Redis).** Every `/{tenant_slug}/...` route: `PUBLIC_RATE_LIMIT_PER_MINUTE` per IP (fails open).
OTP send: `OTP_SEND_LIMIT_PER_PHONE` and `OTP_SEND_LIMIT_PER_IP`; OTP verify: `OTP_VERIFY_LIMIT_PER_PHONE` and
`OTP_VERIFY_LIMIT_PER_IP`; field login: `FIELD_LOGIN_LIMIT_PER_USERNAME` and `FIELD_LOGIN_LIMIT_PER_IP` — all per
`OTP_RATE_WINDOW_SECONDS` (default 15 min). Over the limit: `429`. These credential limits **fail closed**: if Redis
is unreachable they answer `503`.

Patient sign-in (`/api/public/v1/{tenant_slug}/auth/...`):

- `POST otp/send` `{phone}` (10-digit Indian mobile; `+91`/`0` prefix allowed) → `202 {challenge_id, expires_in}`.
  The same answer whether or not the phone belongs to a patient. HMS generates the code, stores only an HMAC of it,
  and the worker sends it through the tenant's SMS vendor and `otp` template (`patient.otp_requested` outbox event; the payload
  holds only the challenge id). The code is valid `OTP_TTL_SECONDS` (default 5 min).
- `POST otp/verify` `{challenge_id, otp}` → `{access_token, refresh_token, token_type, expires_in, patients}`.
  `patients` lists everyone registered with that phone (`id`, `first_name`, `uhid`) so a family can choose; the
  access token carries `role=patient` and `patient_ids`. A code works once and allows `OTP_MAX_VERIFY_ATTEMPTS`
  tries. Wrong or expired code: `400`.
- `POST refresh` `{refresh_token}` → new token pair. Refresh tokens rotate; presenting an older one ends the session
  (`401`).
- `POST logout` `{refresh_token}` → `204`.
- `GET /api/public/v1/{tenant_slug}/me` (patient token) → `{patients}`.

Access tokens last `PATIENT_ACCESS_TOKEN_MINUTES` (15), sessions `PATIENT_REFRESH_TOKEN_DAYS` (30).

Field staff (`role=field_staff`, created by a hospital admin through `POST /api/v1/users`; they cannot sign in on
`/api/v1/auth/login`, `403`):

- `POST /api/field/v1/auth/login` `{login_id, password, device_id}` → `{access_token, refresh_token, token_type,
  expires_in, must_change_password, device_registered}`. The first login registers the device (only a SHA-256 of
  `device_id` is stored); a login from another device is refused (`403`) until an admin releases it.
- `POST /api/field/v1/auth/refresh` `{refresh_token}`.
- `POST /api/field/v1/auth/change-password` `{current_password, new_password}` → new tokens; older sessions end.
- `GET /api/field/v1/me`.
- `POST /api/v1/users/{user_id}/field-device/release` (hospital_admin, same tenant) releases the device and ends the
  user's sessions; the next login registers a new device. Audited.

## Appointments (A-07)

`AppointmentRead` (list, get, book, reschedule, cancel) now also returns:

| field | meaning |
| --- | --- |
| `channel` | how it was booked: `desk` \| `phone` \| `web` \| `app` \| `home` |
| `appt_type` | `opd` \| `walkin` \| `home` \| `tele` |
| `slot_kind` | `slot` (uses a slot's capacity) \| `overflow` (walk-in beyond the slots, A-09) |
| `original_slot_time` | the first booked slot; kept when rescheduled |
| `expected_time` | expected consultation time when the doctor is delayed (A-12); `null` = on time |
| `hold_expires_at` | for `held` appointments (A-11); `null` otherwise |
| `disruption_id` | the doctor disruption affecting it (A-12); `null` otherwise |
| `cancel_reason`, `cancelled_by`, `cancelled_at` | set when cancelled |

`status` may also be `held` (reserved for the hold → confirm flow, A-11; nothing creates it yet; a held
appointment counts against slot capacity like a scheduled one).

- `POST /api/v1/appointments` accepts optional `channel` and `appt_type`. The old `type`
  (`walkin` | `phone` | `online`) still works: when `channel`/`appt_type` are missing they come from `type`
  (walkin → desk/walkin, phone → phone/opd, online → web/opd; no `type` = phone). When only the new fields are
  sent, `type` is derived for old readers (`walkin` for walk-ins, `online` for web/app, else `phone`).
  `status`, `slot_kind` and the hold/cancel/disruption fields cannot be set by the client.
- `PATCH /api/v1/appointments/{id}/cancel` accepts an optional body `{"reason": "..."}` (max 500 chars); an empty
  body still works. Records `cancel_reason`, `cancelled_by` (user from the token) and `cancelled_at`.
- `GET /api/v1/appointments/{id}/history` — receptionist, nurse, doctor, hospital_admin: status changes, oldest
  first: `from_status` (`null` for the booking), `to_status`, `actor_user_id`, `reason`, `changed_at`. Booking,
  check-in, cancel and a reschedule that changes the status are recorded; existing appointments have no history
  before A-07.
- `GET /api/v1/appointments?date=` uses the tenant timezone and covers the whole local day (it used to stop at
  23:00 IST). Patients and doctors are loaded in two batched queries, not one per appointment.

## Appointment lifecycle (A-10)

- Status changes follow fixed rules (see `docs/STATE_DIAGRAMS.md`); `completed`, `cancelled` and `no_show` are
  terminal. Reschedule, cancel and no-show of an appointment in a status that does not allow it → 400. Changed:
  a `no_show` appointment can no longer be rescheduled or cancelled (book a new one).
- `POST /api/v1/appointments/{id}/no-show` — receptionist, hospital_admin; optional body `{"reason": "..."}` (max 500).
  Only `scheduled`/`confirmed` appointments whose slot time has passed (else 400). Writes history and
  `appointment.no_show`.
- The worker job `appointment_no_show` (every 15 min, per tenant) marks `scheduled`/`confirmed` appointments from an
  earlier tenant-local day that have no visit as `no_show` (history actor `null`, `automatic=true`).
- Completing a consultation marks the visit's appointment `completed` (`appointment.completed`).
- Rescheduling queues `appt_rescheduled` and cancelling queues `appt_cancelled` (MSG91 via the outbox; sent only
  when the tenant has those templates). Walk-ins get no message.

## Several roles in one login (HMS-R069)

A user has one main `role` and may have further ones in `extra_roles` (column `public.users.extra_roles`, migration 0142;
empty unless a hospital admin sets it).

- `POST /api/v1/users` and `PATCH /api/v1/users/{user_id}` (hospital_admin) take `extra_roles`, the whole list; `[]` takes
  them all away. `GET /api/v1/users` returns it, and `?role=nurse` finds people by any of their roles.
- May be combined: receptionist, nurse, billing_officer, hospital_admin, lab_technician, pharmacist, store_manager,
  operations_manager. Not doctor, super_admin, field_staff, auditor or patient, neither as main nor as further role → `422`.
- The access token carries `extra_roles` (left out when there are none). A role counts only while the token **and** the database both have it: one taken
  away stops working with the next request, one given works from the next sign-in or token refresh (within 60 minutes).
  An open live-update connection (WebSocket) keeps its channel until it reconnects. A new main role signs the person out.
- An endpoint opens when any of the roles is allowed. The request is made with the role that allowed it, the main role
  first, and both audit logs (`public.audit_log`, `audit_logs`) name that role.
- A limit on a role applies unless another of the person's roles may use the same endpoint without it. Decided one by one:

  | Limit | With another role |
  | --- | --- |
  | Nurse: visits of their own departments, own roster | Falls away with reception, billing or administration |
  | Nurse and reception: short lab list | Full list with the laboratory role; nurse and reception together get the nurse's list |
  | Pharmacist: no sales, valuation or audit reports; own pharmacy locations in retail; cancels a stock count only before it is submitted | Falls away only with a role that has that pharmacy permission itself (store manager, hospital admin) |
  | Operations manager: no revenue figures; view only | Stays, except where the other role may open the same screen |
  | Department staff: only their own routing steps | Steps of all their departments; everything with reception, nurse or administration |
  | Discount limit | The best of the person's roles |

- Two-person rules compare people, not roles: discount and cancellation requests, lab results (when the hospital asks for a
  second person), stock counts, quarantine, recalls, transfers and controlled retail sales. Nobody decides their own.

## Operations Manager role (`operations_manager`)

Created by a hospital admin (`POST /api/v1/users`, Admin → Staff Users). Monitors operations; no clinical content,
no billing or revenue; runs schedules, disruptions, nurse roster and indent approval. The exact endpoint list is
asserted in `backend/tests/test_operations_manager_role.py`.

- **Read only:** appointments (list, detail, history, slots), patients (list, detail; not `/history`), queue and
  summary, visits (list, detail, TAT), routing steps and visit routing, feedback, departments, doctors, facilities,
  staff users list, nurse departments.
- **Manage:** `/doctor-schedules/*`, `/schedule-disruptions/*`, nurse roster (list, create, update, audit),
  indents (raise, list, stats, approve status/items/amount).
- **Pharmacy (permissions, migration 0107):** view-only inventory, stock ledger, quarantine, recalls, transfers,
  inventory counts, purchase orders, goods receipts, suppliers, medicine catalogue. Not the dispensing queue,
  retail, returns, pharmacy dashboard or reports.
- **Never:** billing, consultations, prescriptions, vitals, lab orders/results, clinical alerts, integrations,
  message templates, user management, settings.
- `GET /api/v1/admin/stats` returns `revenue_today`, `revenue_total`, `invoices_paid_today`, `invoices_draft` as
  `null` for this role (the queries are not run).

## Doctor disruptions (A-12)

`/api/v1/schedule-disruptions` — receptionist and hospital_admin (a doctor may list their own). Screen: Front Desk →
Doctor Disruptions.

- `POST /preview` (same body as create) → `{checked_in: [...], not_arrived: [...]}`: appointments with a slot in the
  window (scheduled, confirmed, checked in). Changes nothing.
- `POST ""` — body `{doctor_id, disruption_type: delay|block|leave, start_at, end_at, delay_minutes (delay only),
  reason_internal?, facility_id?}`. Links the window's appointments (`appointments.disruption_id`) and:
  - **delay**: `expected_time` = slot + delay; patients not arrived get `doctor_delayed` (variable `expected_time`),
    at most one per appointment per 30 min unless the time moves ≥ 15 min. Checked-in patients: time updated, no message.
  - **block / leave**: creates a schedule exception (nothing new can be booked in the window); patients not arrived
    get `doctor_unavailable` (WhatsApp buttons `reschedule`, `other_doctor`, `cancel`). They stay `scheduled` until
    acted on, get no reminders and are not marked no-show while waiting. Checked-in patients are not messaged.
  - Audit `DISRUPTION_CREATED`; event `schedule.disruption_created`. `reason_internal` is never sent to patients.
- Replies (worker, `notification.reply_received` on `doctor_unavailable`; first reply only):
  `reschedule` → the doctor's next free slot after the disruption within 7 days (`appt_rescheduled`), else flagged
  `reschedule_no_slot`; `other_doctor` → flagged for staff; `cancel` → cancelled (`appt_cancelled`).
  The outcome is in `disruption_reply` (`reschedule`, `reschedule_no_slot`, `other_doctor`, `moved`, `cancel`).
- `GET ""?doctor_id=&active_only=true`, `GET /{id}/appointments` (patient, slot, expected time, checked in, told,
  reply).
- `POST /{id}/bulk` `{action: reschedule|cancel, appointment_ids}` → `{done, failed: [{appointment_id, reason}]}` —
  only appointments still waiting on this disruption.
- `GET /appointments/{id}/alternatives` — same-department doctors with their first free slot (7 days);
  `POST /appointments/{id}/move` `{doctor_id, slot_time}` — moves (schedule lock + capacity; 409 when full) and
  sends `appt_rescheduled`.
- `POST /{id}/undo` — lifts the exception, clears delays, sends `doctor_available` to patients who were told and are
  still waiting (not moved or cancelled); 409 if already undone. Audit `DISRUPTION_CANCELLED`.
- Twilio button replies arrive on the Twilio webhook (`ButtonPayload` + `OriginalRepliedMessageSid`) and are matched
  on the replied-to message; the Content template's button ids must be `reschedule`, `other_doctor`, `cancel`.

## Vendor-neutral patient messaging (A-05b)

Each hospital chooses its vendor per channel (`PUT /api/v1/integrations/communication-routes/{SMS|WHATSAPP}`):
MSG91 or Twilio. Patient messages, OTP and delivery reports go through that vendor.

- Templates (`/api/v1/notification-templates`, hospital admin; screen: Admin → Message Templates) now have
  `provider` (`msg91` | `twilio`, default `msg91`), `provider_template_ref` and optional `dlt_template_id`
  (digits; Indian SMS DLT registration, kept for reference). One template per key, channel, language and vendor.
  - MSG91: SMS → flow id; WhatsApp → template name (per-message quick-reply payloads and document header supported).
  - Twilio: Content SID (`HX` + 32 hex) for WhatsApp and SMS; values are sent as `ContentVariables` `{"1": …}` in the
    listed variable order; a WhatsApp media template takes the document URL as its **last** variable. Quick-reply
    buttons are defined in the Twilio template itself (per-message payloads are not supported).
  - Still accepted: `msg91_template_id` (SMS) and `whatsapp_template_name` (WhatsApp) mean `provider=msg91` with that
    ref; reads return them for MSG91 templates.
- `GET /api/v1/notification-templates/keys` — the keys HMS sends, with a description, the variables a template may
  use and the allowed channels (`otp` is SMS only, variables `otp`, `expiry_minutes`).
- Delivery uses the template registered for the vendor of the channel's route; with none, the message is recorded as
  unsendable ("no active twilio template …"). A vendor timeout is never retried (it may have been sent).
- Patient OTP: MSG91 uses its OTP service with the tenant's MSG91 `otp` SMS template (its ref is the MSG91 OTP
  template id), falling back to the `otp_template_id` an older connection holds; Twilio sends the tenant's `otp` SMS
  template. With no template the code is not sent and the reason is recorded on the challenge.
- Connections (`/api/v1/integrations/connections`) hold account, credential and sender details only. MSG91 no longer
  asks for `otp_template_id` / `sms_template_id`, nor Twilio for `region`; values already saved are still accepted
  and are kept when a connection is amended. The provider catalogue returns a `help` text for each field.
- `PUT /api/v1/integrations/communication-routes/{channel}` → `422` when the connection lacks the sender for that
  channel: Twilio WhatsApp needs `whatsapp_sender`; Twilio SMS needs `sender_phone_number` or
  `messaging_service_sid`; MSG91 WhatsApp needs `whatsapp_integrated_number`.
- `POST /api/v1/integrations/webhooks/twilio/{integration_endpoint_id}` — Twilio status callbacks (form-encoded).
  `X-Twilio-Signature` is checked with the connection's auth token over `PUBLIC_BASE_URL` + path (403 if missing or
  wrong); 404 unknown endpoint; per-IP rate limit (429). `MessageStatus` sent/delivered/read/failed/undelivered update
  the notification (forward only). HMS sets this URL as `StatusCallback` on every Twilio message when
  `PUBLIC_BASE_URL` is set.
- Twilio connection fields: `account_sid`, `api_key_sid`, `sender_phone_number` and/or `messaging_service_sid` (SMS),
  `whatsapp_sender` (WhatsApp); secrets `api_key_secret`, `auth_token` (needed to verify status callbacks).

## Holds, confirmations and reminders (A-11)

- `POST /api/v1/appointments/holds` — receptionist, hospital_admin; same body and checks as booking. Creates a `held`
  appointment with `hold_expires_at` = now + `APPOINTMENT_HOLD_MINUTES` (default 5). The slot counts as taken until
  then; 409 when full. No message is sent. Emits `appointment.held`.
- `POST /api/v1/appointments/{id}/confirm` — a live hold becomes `scheduled` (`hold_expires_at` cleared), emits
  `appointment.booked` and queues `appt_confirmed`. 404 unknown, 400 not a hold, 409 hold expired.
- An expired hold stops counting against capacity immediately (availability, booking, reschedule, walk-ins); the worker
  job `appointment_hold_expiry` (every minute) then cancels it (reason "hold expired", actor `null`,
  `appointment.hold_expired`). Cancelling a hold sends no message; a hold cannot be rescheduled (400).
- Reminders (worker job `appointment_reminders`, every 5 min, template `appt_reminder`, same variables as
  `appt_confirmed`), only for `scheduled`/`confirmed` appointments, each sent once:
  - day before: from `REMINDER_DAY_BEFORE_LOCAL_TIME` (default `18:00`, tenant-local) for tomorrow's appointments
    booked before that time; never sent late on the day itself;
  - `REMINDER_HOURS_BEFORE` (default 2) hours before: slots in the next 2 h that were booked before the window opened.
  A reschedule clears both markers (`reminder_day_before_at`, `reminder_hours_before_at`).
- Booking no longer takes an in-process lock; capacity relies on the schedule row lock only.
- Worker job `notification_variables_retention` (hourly): `notifications.variables` emptied
  `NOTIFICATION_VARIABLES_RETENTION_DAYS` (default 30) days after a notification was sent or failed.

## Follow-ups before A-11 (A-10a)

- Login and token refresh: the token's `facility_id` is the tenant's only active pharmacy facility, else the default
  facility (before, tenants with no or several pharmacy locations got none, so check-in answered 403).
- `POST /api/v1/queue` with an `appointment_id`: 404 unknown appointment; 400 when it belongs to another patient or its
  status cannot be checked in; 409 when it is already checked in. Otherwise the appointment becomes `checked_in`
  (history + `appointment.checked_in`) and the visit takes its facility.
- `POST /api/v1/appointments/{id}/revert-no-show` — hospital_admin only; body `{"reason": "..."}` (required, max 500).
  Only a `no_show` whose slot is today (tenant timezone); back to `scheduled`. Writes history (reason), the event
  `appointment.no_show_reverted` and an audit entry `NO_SHOW_REVERTED`.
- The MSG91 webhook is limited per client IP (`MSG91_WEBHOOK_RATE_LIMIT_PER_MINUTE`, default 600; 429 when exceeded;
  fails open without Redis).
- Worker job `notification_dead_events` (every 5 min, per tenant): a notification still `queued` whose
  `notification.requested` event is `dead` becomes `failed` with an error note.

## Walk-ins through appointments (A-09)

- Doctor schedules have `overflow_capacity` (create/update/read; integer ≥ 0, default 0): how many walk-ins a
  session takes once its slots are full.
- **Cancelling a token** `POST /api/v1/queue/{id}/cancel` `{notes}` also cancels the visit, its appointment and the
  unpaid consultation bill (HMS-R011). Possible until the doctor calls the patient, then 409. The answer has `refund_due`
  (collected; billing returns it with a credit note) and `open_charges` (other charges, left to billing). The billing
  worklist shows `refund_due` on bills of cancelled visits. `PATCH /queue/{id}/status` no longer accepts `cancelled`, and
  `PATCH /appointments/{id}/cancel` answers 409 for a patient who is checked in.
- **Moving a token** `PATCH /api/v1/queue/{id}` with another `doctor_id` or `department_id` moves the visit, appointment
  and consultation fee (HMS-R011). 409 once the pre-vitals are complete (use the hand-over) or the doctor is full
  (`walkin_session_full`; repeat with `walkin_override_reason`); 422 when a new department comes without one of its
  doctors. A new department gives a new `token_no`. `refund_due` is set when the new fee is lower than what was paid.
- `POST /api/v1/queue` takes `idempotency_key` (8 to 64 characters): the same key returns the token already issued
  (HMS-R012). A second open visit with the same doctor (without a doctor: department) today is refused with 409
  `{code: "open_visit_exists", message, token_id, token_no}` unless `second_visit_reason` is given.
- `POST /api/v1/queue` with a `doctor_id` and no `appointment_id` is a walk-in. It now also creates an appointment
  (`appt_type=walkin`, `channel=desk`, `type=walkin`, status `checked_in`, booked by the receptionist), returned as
  the token's `appointment_id` and linked to the visit:
  1. the doctor's session in progress, else the next one today (a session fully blocked by schedule exceptions is
     skipped); the earliest free slot that has not ended — the slot in progress counts — (`slot_kind=slot`);
  2. no free slot → an overflow place while `overflow_capacity` allows (`slot_kind=overflow`, `slot_time` = arrival,
     or the session start if the patient arrives before it);
  3. overflow full → **409** with `detail = {"code": "walkin_session_full", "message", "schedule_id", "capacity",
     "overflow_capacity"}`. Send `walkin_override_reason` (max 500 chars, not blank) to register anyway as overflow;
     the reason goes to the appointment's status history and an audit entry (`WALKIN_OVERRIDE`). Receptionists and
     hospital admins may override;
  4. no session left today (or none scheduled) → registered as overflow at the arrival time without a capacity
     check, at the receptionist's and doctor's discretion.
  Unknown doctor → 404. Tokens with an `appointment_id` or without a doctor create no appointment.
- Online availability and booking count only `slot_kind=slot` appointments, so walk-ins in slots make those slots
  unavailable and overflow walk-ins never use a slot. Walk-ins and bookings lock the same schedule row, so together
  they never exceed slot + overflow capacity.
- The walk-in emits `appointment.booked` (with `slot_kind` and `walkin_outcome`: `slot` | `overflow` | `override` |
  `unscheduled`) and `appointment.checked_in` (with visit and token). The visit now gets `facility_id` (the session's
  facility, else the default facility).

## Patient Notifications (A-05)

Patient messages are never sent from a request. Booking, registration and pharmacy payment call
`send_notification()`, which records a `notifications` row (`queued`) and an outbox event in the same
transaction; the worker sends it via MSG91 — WhatsApp first, SMS if WhatsApp fails or is undelivered after
`WHATSAPP_FALLBACK_DELAY_SECONDS`. Statuses: see `docs/STATE_DIAGRAMS.md`.

Template registry (hospital_admin only; tenant from the JWT):

- `GET /api/v1/notification-templates` lists templates.
- `POST /api/v1/notification-templates` creates one: `template_key` (e.g. `appt_confirmed`, `patient_welcome`,
  `prescription_ready`), `channel` (`whatsapp` | `sms`), `language` (default `en`), `msg91_template_id` (SMS flow
  ID, required for `sms`), `whatsapp_template_name` (required for `whatsapp`), ordered `variables`, up to 3
  quick-reply `buttons` (WhatsApp only), `has_document` (WhatsApp document header), `is_active`.
  `409` if the key/channel/language already exists; `422` on invalid combinations.
- `PATCH /api/v1/notification-templates/{id}` updates fields (re-validated as a whole). Deactivate with
  `is_active=false`; templates are not deleted. Create and update are audited.

**What became of the messages (HMS-R023, hospital admin only; screens: dashboard and Admin → Message Templates)**

- `GET /api/v1/notifications/summary?days=7` (1 to 31) → `{days: [{day, sent, failed, waiting, no_consent}], stuck}`,
  today first, in the hospital's time zone. `sent` means the vendor accepted it (or it was delivered or read).
  `no_consent` messages were held back because the patient did not agree, and are not counted as failed. `stuck` counts
  messages still waiting after 15 minutes: the worker is probably not running.
- `GET /api/v1/notifications/failed?date_from=&date_to=&page=&page_size=` → the failed messages, newest first (today
  when no date is given), with patient, message and reason. `X-Total-Count` holds the number of matches.
- Migration `0137_notifications_by_day`: index on `notifications.created_at`.

Variables used by the built-in call sites (the registry entry must list the names it uses, in template order):

| template_key | variables available |
| --- | --- |
| `appt_confirmed` | `patient_name`, `hospital_name`, `appointment_date`, `appointment_time`, `doctor_name` |
| `appt_rescheduled` | same as `appt_confirmed` (the new time) |
| `appt_cancelled` | same as `appt_confirmed` (the cancelled time; the cancel reason is never sent) |
| `appt_reminder` | same as `appt_confirmed` (day-before and hours-before reminders, A-11) |
| `feedback_request` | `patient_name`, `hospital_name`, `doctor_name`, `feedback_link` (made at sending, HMS-R049) |
| `doctor_delayed` | same as `appt_confirmed` + `expected_time` (A-12) |
| `doctor_unavailable` | same as `appt_confirmed`; WhatsApp buttons `reschedule`, `other_doctor`, `cancel` (A-12) |
| `doctor_available` | same as `appt_confirmed` (disruption undone, A-12) |
| `patient_welcome` | `patient_name`, `hospital_name`, `uhid` |
| `prescription_ready` | `patient_name`, `hospital_name`, `doctor_name`, `document_link` |

`appt_confirmed`, `appt_rescheduled`, `appt_reminder` and `doctor_unavailable` can also use `appointment_link` (HMS-R047): the
patient opens it to move or cancel. It is filled at send time and never stored.

`document_link` is filled at send time with a signed link to the in-house prescription PDF (built from the OPD
snapshot). The link is at most 120 characters for a usual address, the limit of India's SMS rules (HMS-R049). SMS templates receive the values as `var1..varN` in the listed order.

Public document link (no login; rate limited per IP, `PUBLIC_DOCUMENT_RATE_LIMIT_PER_MINUTE`):

- `GET /api/public/v1/documents/{token}` returns the PDF (`application/pdf`, `Cache-Control: no-store`). The token
  is signed with a key used only for document links and expires after `DOCUMENT_LINK_TTL_HOURS`; the tenant comes
  from the token. Invalid, expired or unknown links return `404`; too many requests return `429`.

## TAT

`GET /api/v1/visits/{visit_id}/tat` returns persisted semantic timestamps and calculated seconds for nurse wait, pre-vitals, doctor wait, consultation, total OPD, lab, pharmacy, and billing stages. Missing timestamps produce `null`, not an inferred duration.

## Queue SLA and Priority

`GET /api/v1/queue/summary` returns waiting counts, longest persisted wait, breach counts, and the configured SLA threshold for `WAITING_FOR_NURSE` and `WAITING_FOR_DOCTOR`. Configure thresholds with `QUEUE_SLA_NURSE_MINUTES` and `QUEUE_SLA_DOCTOR_MINUTES`.

Queue priorities are `normal`, `senior_citizen`, `pregnant`, `disabled`, `urgent`, and `emergency`. Non-normal assignments should include `priority_reason`; the API persists the assigning user and timestamp and records priority changes in the tenant audit log.

Every list (`GET /queue`, `GET /visits`) is sorted by one order (HMS-R020, BD-11): emergency, urgent, pregnant, disabled, senior citizen, normal; within one priority by token number. The order is `PRIORITY_ORDER` in `backend/app/services/queue_sla.py`, and the screens keep the order they receive.

## Webhooks and WebSockets

### MSG91 delivery reports and replies (A-05)

`POST /api/v1/integrations/webhooks/msg91/{endpoint_id}` — configure this URL in MSG91 with the header
`X-HMS-Webhook-Secret: <webhook_secret of the connection>`. The tenant comes from `endpoint_id` (the connection's
endpoint ID); a missing or wrong secret returns `401`, an unknown endpoint `404`, a non-JSON body `400`. The body is
one report object or a list. Delivery reports update `notifications` (forward only: sent → delivered → read;
`failed` only from `sent`). A WhatsApp quick-reply tap carries the payload `hms:<notification_id>:<button>` and
emits the outbox event `notification.reply_received` (IDs and the button code only). Returns
`{"status": "ok", "processed": n}`.

### PF-1 compatibility

`POST /api/v1/visits/{visit_id}/dispatch` is deprecated. It is retained for
verified legacy clients only and delegates to the PF-1 routing domain. `close`
is idempotent for an already-closed Visit; `pharmacy`, `lab`, and `billing`
record patient presentation only. It does not create or reset operational
queues and does not change the Visit clinical state. No HMS screen calls it any more (HMS-R031). Remove it, and the old
status names in `VisitStatus.normalize`, once this finds nothing in any hospital's schema:

```sql
SELECT status, count(*) FROM visits WHERE status NOT IN ('REGISTERED', 'WAITING_FOR_NURSE', 'IN_PRE_VITAL',
  'WAITING_FOR_DOCTOR', 'IN_CONSULTATION', 'CONSULTATION_COMPLETED', 'CLOSED', 'CANCELLED') GROUP BY status;
```

- Razorpay webhook: `POST /api/v1/billing/razorpay/webhook`; raw-body HMAC verification and tenant resolution are mandatory.
- WebSocket: `/ws/{tenant_schema}/{channel}?token=<credential>`. Accepted credentials (A-01):

  | Credential | Channels | Notes |
  | --- | --- | --- |
  | Staff **access** token (JWT) | the channels of the user's role (below) | Same validation as REST (user/tenant active, session version, forced logout). Its tenant must equal the URL tenant. Refresh tokens are refused. |
  | Kiosk device credential `hmsk_…` | only the device's `allowed_channels` (`pos:payment`, `queue:update`) | Per device, revocable; must belong to the URL tenant. |
  | Tenant display token | `queue:update` only | PII-free TV display boards; rotate with `POST /api/v1/tenants/display-token/rotate`. |

  Staff channels by role (`STAFF_CHANNEL_ROLES` in `app/websocket/manager.py`; the frontend skips the others):

  | Channel | Staff roles |
  | --- | --- |
  | `queue:update`, `appointment:update` | hospital_admin, receptionist, nurse, doctor, operations_manager |
  | `visit:update` | the above + billing_officer, pharmacist, lab_technician |
  | `pharmacy:update` | hospital_admin, pharmacist, nurse |
  | `lab:update` | hospital_admin, lab_technician, doctor |
  | `indent:update` | hospital_admin, receptionist, nurse, doctor, pharmacist, lab_technician, store_manager, operations_manager |
  | `pos:payment` | hospital_admin, receptionist, billing_officer |

  The old shared `token=kiosk` is refused on every channel. Refused handshakes close with
  `4001` (unknown credential), `4003` (credential not valid for this tenant or channel),
  `4004` (unknown channel) or `4005` (invalid tenant).

### Kiosk devices (A-01)

All `hospital_admin` only; the tenant comes from the caller's token. Create and revoke are audited.

- `POST /api/v1/tenants/kiosk-devices` — body `{"name": str, "allowed_channels": ["pos:payment" | "queue:update", ...]}`.
  Returns `201` with the device plus `credential` and `pos_url_path` (`/pos/{tenant}#key={credential}`, a pairing link).
  **The credential is shown only in this response**; only a hash is stored. Other channels → `422`.
- `GET /api/v1/tenants/kiosk-devices` — list: `id`, `name`, `allowed_channels`, `is_active`, `created_at`,
  `last_seen_at`, `revoked_at`. Never returns the credential.
- `POST /api/v1/tenants/kiosk-devices/{id}/revoke` — deactivates the device; new connections with its
  credential are refused immediately. Idempotent. Unknown or other-tenant id → `404`.

## Health and readiness (A-40)

- `GET /health` — liveness. `200 {"status": "ok"}` whenever the API process answers.
- `GET /health/ready` — readiness, no auth. Checks PostgreSQL (`SELECT 1`), Redis (`PING`) and the worker
  heartbeat (the worker writes `hms:worker:heartbeat` to Redis every loop with a TTL of
  `max(30, 10 × WORKER_POLL_INTERVAL_SECONDS)` seconds). `200 {"status": "ready", "checks": {...}}` when all
  pass; `503 {"status": "not_ready", "failing": ["redis", "worker"], "checks": {...}}` otherwise. Only component
  names are returned, never error details.
- `/api/docs`, `/api/redoc` and `/api/openapi.json` are disabled (404) when `ENVIRONMENT=production`, unless
  `EXPOSE_API_DOCS=true`. They stay on in development, test and CI.

## Staff sign-in protection (A-45)

- `POST /api/v1/auth/login` counts failed sign-ins per account (email and username share one counter). After
  `LOGIN_MAX_FAILED_ATTEMPTS` (default 5) failures within `LOGIN_FAILURE_WINDOW_SECONDS` (900) the account is
  locked for `LOGIN_LOCKOUT_SECONDS` (900): every attempt, even with the right password, gets
  `423 {"detail": "Account temporarily locked ..."}`. A successful sign-in clears the counter. Unknown login ids
  get the usual `401`. The lock is recorded in `public.platform_audit_log` as `STAFF_LOGIN_LOCKED` (ids only).
  If Redis is down, sign-in still works (logged at WARNING); the nginx `hms_auth` limit still applies.
- `POST /api/v1/users/{user_id}/unlock` (hospital_admin, own hospital; doctors included) → `200 {"detail",
  "was_locked"}`; other hospital's user → `404`; Redis unavailable → `503`. Audited as `UNLOCK_LOGIN`.
- `POST /api/v1/super/tenants/{tenant_id}/users/{user_id}/unlock` `{reason}` (super_admin) → same response;
  recorded in `public.platform_audit_log` as `STAFF_LOGIN_UNLOCKED` with the reason.
- While a user's `must_change_password` is set (new account or admin reset), every staff route answers
  `403 {"detail": "Password change required. ..."}` with header `X-Password-Change-Required: true`, except
  `POST /api/v1/auth/change-password` and `GET /api/v1/tenants/branding`. Login, refresh and logout keep working.
  The check reads the user row, not the token claim. Staff WebSocket connections are refused in that state.

## Minor procedures (A-29)

The doctor orders; ordering adds no charge. Reception bills it only if the patient wants it. The nurse marks it done
once the bill is paid, or first when it is urgent (with a reason); reception then bills it afterwards.

| Method | Path | Roles | Notes |
| --- | --- | --- | --- |
| GET | `/api/v1/procedure-orders/options?visit_id=` | doctor, nurse, hospital_admin | Active `procedure` services with this visit's price (`null` = not priced, cannot be ordered). |
| POST | `/api/v1/procedure-orders` | doctor (assigned) | `{visit_id, service_id, qty, notes}` → 201. Price snapshotted. 422 unpriced/inactive/not a procedure; 409 visit closed or cancelled. |
| GET | `/api/v1/procedure-orders/visit/{visit_id}` | nurse, doctor, receptionist, billing_officer, hospital_admin | Orders on the visit, each with `billing_status` and `paid`. |
| GET | `/api/v1/procedure-orders/pending?queue=nurse\|billing&facility_id=` | nurse, receptionist, billing_officer, hospital_admin | `nurse`: ordered, not done. `billing`: not billed or declined, not cancelled. Adds `uhid`, `patient_name`, `paid`. |
| POST | `/api/v1/procedure-orders/{id}/bill` | receptionist, billing_officer, hospital_admin | Adds one line to the visit bill (`source = 'procedure'`). 409 if already billed/declined or cancelled. |
| POST | `/api/v1/procedure-orders/{id}/decline` | receptionist, billing_officer, hospital_admin | `{reason}`. Never billed; an order not yet done is cancelled. 409 once done or billed. |
| POST | `/api/v1/procedure-orders/{id}/done` | nurse, doctor (assigned), hospital_admin | `{notes, urgent, urgent_reason}`. 409 "Not paid yet" unless the bill is paid or `urgent` (422 without a reason). |
| POST | `/api/v1/procedure-orders/{id}/cancel` | nurse, doctor (assigned), hospital_admin | `{reason}`. Only ordered, unbilled orders (409 once billed: credit note first). |

Statuses: `status` ORDERED → DONE \| CANCELLED; `billing_status` UNBILLED → BILLED \| DECLINED.

Taking payment (A-29b): receptionists, billing officers and admins can create invoices and take payments
(`POST /billing`, `/billing/{id}/pay`, `/billing/{id}/payments`) and use the Billing & Payments screen. Refunds,
cancellations, credit notes and discount approvals remain billing officer / hospital admin only.

## Patient merge (A-52)

Hospital admin only.

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/api/v1/patient-merges/preview?source_id=&target_id=` | `{source_uhid, target_uhid, counts: {table: n}}`. Changes nothing. |
| POST | `/api/v1/patient-merges` | `{source_patient_id, target_patient_id, reason}` → 201. Moves every row of the duplicate (source) to the patient kept (target); the source becomes inactive with `merged_into_id`. 422 same/missing patient; 409 already merged, kept record inactive, or a visit in progress on the source. |
| GET | `/api/v1/patient-merges` | Recent merges, newest first, with `status` MERGED/UNDONE and `counts`. |
| POST | `/api/v1/patient-merges/{id}/undo` | `{reason}`. Moves back exactly the rows the merge moved; rows added since stay. 409 if already undone or the kept record was merged since. |

`GET /api/v1/patients?q=` also returns the kept patient when `q` is a merged duplicate's UHID or previous-system
number. `PatientRead` gains `merged_into_id`. `POST /patients/{id}/reactivate` returns 409 for a merged record.
New tokens/walk-ins, appointment bookings and holds, appointment check-in and `POST /visits` return 409
"This record was merged into UHID …" for a merged record.

## Waiting for test (A-61)

A patient sent for an ECG, lab test or other test mid-consultation. The visit stays `IN_CONSULTATION`.

| Method | Path | Roles | Notes |
| --- | --- | --- | --- |
| POST | `/api/v1/visits/{id}/send-for-test` | the visit's doctor, hospital_admin | `{note?}` (max 200). Returns `test_wait`. Sending again restarts the wait. 409 unless the visit is in consultation; audited. |
| POST | `/api/v1/visits/{id}/call-back-in` | the visit's doctor, hospital_admin | 204. Allowed before the tests are finished. 409 if the patient is not waiting; audited. |

`GET /api/v1/visits` adds `test_wait`: `null`, or `{sent_at, note, tests: [{name, done}], back, back_at}`. `back` is true
once every procedure on the visit is done or cancelled and every lab order is verified or declined; tests finished before the
patient was sent are left out. Both calls, and lab verification, send `visit:update`.

`POST /api/v1/prescriptions` no longer resets lab work that has started: a test whose sample was taken (or later) keeps
its order, status and result even if it is taken off the form. Other tests go on the visit's unstarted order (`ordered`,
`sample_pending`), or on a new one. `GET /prescriptions/{visit_id}` and `/patient-view` list the tests of all the
visit's lab orders.

## Who may change a visit's clinical record (HMS-R001, R002, R003)

| Method | Path | Roles | Notes |
| --- | --- | --- | --- |
| PATCH | `/api/v1/visits/{id}/status` | the visit's doctor, hospital_admin | Only `IN_CONSULTATION`; any other status is 409. Completing, closing and cancelling have their own routes. Reception, billing and nurses can no longer call it. |
| GET | `/api/v1/visits/cover` | doctor | Open visits (waiting for doctor or in consultation) of colleagues in the caller's department. |
| POST | `/api/v1/visits/{id}/hand-over` | doctor, hospital_admin | `{reason: ON_LEAVE\|UNAVAILABLE, note?, doctor_id?}`. A doctor takes the visit over personally; a hospital admin names `doctor_id`. Same department only. Moves `visits.doctor_id`, the token and the prescription; the bill does not change. Audited `HAND_OVER`. |
| PATCH | `/api/v1/prescriptions/{visit_id}` | the visit's doctor, hospital_admin | After completion this is an amendment and needs `amendment_reason` (422 without). 409 while the pharmacy is dispensing or once medicines were given out, unless the medicines are left out of the request. |
| GET | `/api/v1/prescriptions/{visit_id}/versions` | as for reading the prescription | Every version since completion: number, reason, who, when, medicines, advice. |

Consultation and prescription writes by a doctor other than the visit's doctor return 403. Reading is unchanged.
`POST /api/v1/prescriptions` returns 409 once the consultation is completed. An amendment sends
`prescription_amended` to the pharmacy. Asking a colleague for a review is not a hand-over: the first doctor keeps the
visit.

## Dispensed status and patient routing (HMS-R006, R007)

- `PATCH /api/v1/pharmacy/{pq_id}/status` returns 409 for `dispensed` and `partially_dispensed`, and for any change to an
  order that is already dispensed. Medicine is dispensed through `bill`, `verify-payment` or `dispenses/{id}/confirm`.
- `PATCH /api/v1/pharmacy/{pq_id}/verify-payment` now takes the stock before it answers `dispensed`. If the payment was
  captured but the stock cannot be taken (for example an expired batch), the payment stays recorded and the call returns
  409 with the reason; calling it again finishes the order. The Razorpay webhook keeps such a payment too.
- Paying a pharmacy bill at the billing counter dispenses the order in the same transaction (it was refused with 409).
- `POST /api/v1/routing/steps/{id}/complete` returns 409 for pharmacy, lab and billing steps: they follow the department's
  work (see `docs/STATE_DIAGRAMS.md`).
- `GET /api/v1/routing/steps?tab=waiting|arrived|not_arrived` (HMS-R008) returns today's steps of one tab, and
  `?q=` finds steps of the last 30 days by patient name, phone, UHID or today's token (a number of up to three digits is
  only a token). Both add `patient_name`, `uhid`, `token_no`, `doctor_name` and `actions`: what this user may do now
  (`present`, `start`, `complete`). Pharmacy, lab and billing see their own steps, also of patients still on their way;
  doctors see their own patients. Paging as for the worklists below. Without `tab` or `q` the call is unchanged.

## Part-giving, batch details and stock holds in the pharmacy (HMS-R013, R014, R015)

- `GET /api/v1/pharmacy/dispenses/{id}/items` adds, per medicine: `in_stock` (free stock at the location, null once stock
  is held), `batches` (`batch_number`, `expiry_date`, `mrp`, `quantity`, first expiry first; after stock is held, the
  batches held), `manufacturer`, `is_controlled_drug`, `substitute_name` and `substitutes` (equal products on the
  formulary, with stock).
- `POST /api/v1/pharmacy/dispenses/{id}/prepare?facility_id=` with `{lines: [{dispense_item_id, give, outside}]}` holds the
  stock to give, records what the patient buys outside and makes the order ready for billing, in one transaction. 409 with
  the reason, and nothing changed, when the plan does not fit: more than prescribed, more than the stock, part of a
  controlled medicine, or an order already prepared. A line left out is neither given nor bought outside. When nothing is
  given from stock the dispense ends as `OUTSIDE_FULFILLED` without a bill. Needs the fulfil, allocate and reserve
  permissions, and the outside-purchase permission when `outside` is used. The separate steps (`allocation-proposal`,
  `reserve`, `fulfill-internally`, `outside-purchase`) still work.
- An order with medicine still owed becomes `partially_dispensed` and stays in the list. `POST /pharmacy/{pq_id}/start`
  then opens a new dispense for the rest only, with its own bill. Cancelling that one, or its hold running out, returns
  the order to `partially_dispensed`; what was given stays given.
- `POST .../substitution` works only before stock is held (`VALIDATED`). Sending the prescribed product undoes it. The
  substitute is what is held, billed and entered in the stock ledger.
- `POST /pharmacy/{pq_id}/bill` ignores `line_items`: the server bills one line per batch given, with quantity, MRP, GST,
  batch, expiry (`MM/YYYY`) and maker from the batch and the product. `details.allocation_id` and `source_ref` are the
  stock ledger's `reference_id`. The invoice PDF prints batch, expiry and maker under the medicine. Older bills are unchanged.
- `hold_expires_at` on `GET /pharmacy` rows and `GET /pharmacy/{pq_id}/dispense` says when held stock goes back.
  `PHARMACY_RESERVATION_TTL_MINUTES` is now 30 (was 15). The worker job `pharmacy_stock_hold_expiry` runs every two
  minutes for every hospital. It never releases stock for a paid or part-paid bill, or for a bill with an online payment
  request: that stock stays held until the payment is checked or the order is cancelled.

## Worklists: one page at a time (HMS-R004)

`GET /api/v1/visits`, `/api/v1/pharmacy`, `/api/v1/lab` and `/api/v1/billing` still return a plain list, but never the
whole table. By default they return today's rows (hospital time zone) plus older ones that are still open:

| List | Older rows kept | Date used |
| --- | --- | --- |
| visits | not `CLOSED` or `CANCELLED` | created |
| pharmacy | not `dispensed` or `cancelled` | last change |
| lab | not `completed` or `cancelled` (a rejected sample is still to be taken again); also completed today | ordered |
| billing | `draft`, `pending`, `partially_paid` | created |

- `date_from`, `date_to` (`YYYY-MM-DD`): every row of those days instead, whatever its status. 422 if reversed.
- `patient_id` (visits) or `visit_id` (lab, billing): every row of that patient or visit.
- `status` narrows any of these. `GET /visits` takes several, separated by commas (HMS-R005):
  `status=WAITING_FOR_NURSE,IN_PRE_VITAL`. `page` starts at 1; `page_size` is 100 by default and at most 200.
- `X-Total-Count` is the number of matching rows on all pages.
- Today's rows come first (visits: emergency, then senior citizen), then older rows, newest first. Bills are newest first.

## Who the patient is (HMS-R034)

Every item of the staff worklists (`/visits`, `/queue`, `/appointments`, `/lab`, `/pharmacy` and `/billing/worklist`) and
`GET /visits/{id}` carries `uhid`, `patient_age` and `patient_gender` next to `patient_name`. `patient_age` is text on the
hospital's day: years from two years on (`34 y`), before that months or days (`7 m`, `12 d`); an age given without a birth
date is counted on from the day it was written down. `GET /visits/{id}` also carries the token number and its priority.
In `/lab`, nurses and reception get `uhid` only, without age or sex (decision CD-RA-03).
These fields are never part of WebSocket messages, the token display or the patient screen.

## Registering with an age or one name (HMS-R036)

`POST /api/v1/patients`: `last_name` is optional (stored as an empty text). Without `dob`, send `age` (years, 0 to 130) or
`age_months` (0 to 35); HMS works out the birth date on the hospital's day and answers `dob_estimated: true`. A `dob` that is
sent is exact and wins over an age. `PATCH /patients/{id}`: a `dob` makes the date exact; an `age` moves only an estimated or
missing date. Worklists show an estimated age as `34 y (est.)`. The 409 for a possible duplicate also gives `patient_age` and
`patient_gender` for each match, because relatives often share a phone.

## Consultation screen of a doctor (HMS-R035)

| Method | Path | Roles | Notes |
| --- | --- | --- | --- |
| GET, PUT | `/api/v1/doctors/me/consultation-layout` | doctor | `{layout: classic\|notes_first}`. Each doctor changes only their own screen; `classic` until they do. 404 for a login that is not linked to a doctor. |

## Critical lab results (HMS-R017)

Results are compared on the server when they are entered and again when they are verified. `result.flags` maps each
result key to `{level: critical|abnormal|unchecked, direction, limit, source: limits|range|staff}`. `critical` comes from
the test's critical limits or from the lab (`critical_flags` in the request), `abnormal` from a plain reference range such
as `12-16`, and `unchecked` means that the test has limits but the result is not a plain number in the test's unit.

| Method | Path | Roles | Notes |
| --- | --- | --- | --- |
| POST | `/api/v1/lab/{order_id}/verify` | lab_technician, hospital_admin | Optional `{critical_confirmed}`. 409 `{code: CRITICAL_CONFIRMATION_REQUIRED, critical: [...]}` while a critical value is not confirmed. Confirming opens an alert and sends `lab:update`. |
| GET | `/api/v1/lab/critical-alerts` | doctor, lab_technician, hospital_admin | Alerts not acknowledged. Doctor: own patients', and the department's once escalated. Admin: escalated. Lab: all. |
| POST | `/api/v1/lab/critical-alerts/{id}/acknowledge` | doctor, hospital_admin | `{note?}`; the note is required unless the caller is the visit's doctor (422). The first acknowledgement stands. Audited. |
| POST | `/api/v1/lab/critical-alerts/{id}/inform` | lab_technician, hospital_admin | `{name}` of the person told by phone. The alert stays open. 409 once acknowledged. Audited. |
| GET, PUT | `/api/v1/lab/critical-settings` | lab_technician (read), hospital_admin | `{enabled, escalation_minutes}`; default on, 30 minutes (5 to 1440). Off: no confirmation and no alerts. |
| PUT | `/api/v1/lab/tests/{test_id}/critical-limits` | hospital_admin | `{limits: [{sex, age_from, age_to, low, high}]}`, replaces the list. No limits are built in. Audited. |

An alert is escalated when it has waited `escalation_minutes`, or at once when the visit has no doctor. It follows the
visit's current doctor after a hand-over. When sex or age is unknown, every limit that cannot be ruled out applies.
`GET /api/v1/lab` adds `critical_alert` (who was told, who acknowledged, when) to the order.

## Lab report, corrections and sample label (HMS-R050)

Migration 0150: table `lab_result_corrections`, columns `lab_results.revision` and `corrected_at`. Roles: lab_technician and
hospital_admin; the two `GET` of the report also for the patient's doctor.

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/api/v1/lab/{order_id}/report.pdf?version=` | The hospital's own report of verified values: logo, patient, sample, usual range, LOW, HIGH or CRITICAL mark, who tested and who verified. Made when first opened and never changed. Without `version` the present one. 409 before verification, 404 when no values were typed (only a file) or the version does not exist. |
| GET | `/api/v1/lab/{order_id}/report/versions` | `[{version, created_at, is_current}]` |
| POST | `/api/v1/lab/{order_id}/report/send` | Queues the message `lab_report_ready` (`patient_name`, `hospital_name`, `document_link`), 202. 409 while a critical result was not seen by a doctor, a correction waits, the patient has no phone number, or no text is registered. Audited. |
| GET | `/api/v1/lab/{order_id}/label.pdf?copies=` | Labels of 50 by 25 mm with name, UHID, age, sex, tests and the sample number as Code 128. 409 without a sample. |
| POST | `/api/v1/lab/{order_id}/correction` | `{results, notes?, critical_flags?, reason}`: **all** values as they should be. Only for verified or completed orders, one at a time (409). The earlier results count until it is verified. Audited. |
| POST | `/api/v1/lab/{order_id}/correction/verify` | Optional `{critical_confirmed}`. 403 and 409 as for `/verify`. Changes the results, keeps the earlier ones, makes the next version of the report. A new critical value alerts the doctor again; an open alert about a value that was wrong is closed. |
| POST | `/api/v1/lab/{order_id}/correction/withdraw` | Drops the waiting correction. |

`GET /api/v1/lab?search=` finds orders by a whole sample number (`S-000123`, as the label's barcode gives it) or UHID, also old and
finished ones. Orders have `corrections`, results `revision` and `corrected_at`. A patient's link always opens the present version.

## Lab report files, samples and verification (HMS-R016, HMS-R018)

| Method | Path | Roles | Notes |
| --- | --- | --- | --- |
| POST | `/api/v1/lab/{order_id}/results/upload` | lab_technician, hospital_admin | Multipart `file`: PDF, JPEG or PNG up to 10 MB, judged by its content. Adds or replaces the report while the order is `result_ready`; a replaced file is kept. 413 too large, 422 wrong type, 409 before results or after verification, 503 not stored. Audited. |
| GET | `/api/v1/lab/{order_id}/results/report` | doctor (own visits), lab_technician, hospital_admin | The file itself (`no-store`). It needs the staff login; there is no public link. 404 none, 503 missing or damaged. Before HMS-R016 this returned `{url}` of an outside service. |
| POST | `/api/v1/lab/{order_id}/reject` | lab_technician, hospital_admin | `{reason}`, 3 to 500 characters, **required**. Only after a sample was collected (400). Audited with the reason. |
| PATCH | `/api/v1/lab/{order_id}/status?new_status=` | lab_technician, hospital_admin | `sample_pending` after a rejection asks for a new sample; `sample_collected` records a sample with its number, time and collector, linked to the rejected one. |
| POST | `/api/v1/lab/{order_id}/verify` | lab_technician, hospital_admin | 403 when a second person is required and the caller entered the results. |
| GET, PUT | `/api/v1/lab/verification-settings` | lab_technician (read), hospital_admin | `{second_person, alone_from, alone_to}`; default off. Between the two times (HH:MM, hospital time, may pass midnight) one person may do both. Audited. |

`result.report_url` is the path of the report file, or null. `GET /api/v1/lab` adds `samples` (`label` such as `S-000123`,
`attempt`, `replaces_sample_id`, `collected_at`, `rejected_at`, `rejection_reason`) and `patient_arrival` (`status`,
`presented_at`; null while the patient has not been sent to the lab).

## Follow-up recall (A-53)

| Method | Path | Roles | Notes |
| --- | --- | --- | --- |
| GET | `/api/v1/follow-up-recalls?date_from=&date_to=&doctor_id=&department_id=&include_closed=` | receptionist, hospital_admin | Completed consultations whose follow-up date passed with no later visit or booked appointment. Default: last 30 days, open only (none recorded, NO_ANSWER, CALLED). 422 if `date_to` < `date_from`. |
| POST | `/api/v1/follow-up-recalls/{consultation_id}` | receptionist, hospital_admin | `{status: NO_ANSWER\|CALLED\|BOOKED\|DECLINED, note, appointment_id}`. Counts attempts; audited. 422 unknown consultation or another patient's appointment; 409 no follow-up date. |

## Clinical reports (A-54)

Hospital admin and doctor. A doctor is always limited to their own visits: passing another `doctor_id` returns 403.
Periods are tenant-local days (`start_date`, `end_date`; default this month to date; 1–366 days, else 422).

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/api/v1/reports/clinical/top-diagnoses?start_date=&end_date=&limit=&group_by=department\|doctor&doctor_id=&department_id=&facility_id=` | `{completed_consultations, rows: [{group_id, group_name, code, description, consultations, patients, rank}]}` from final ICD-10 on completed consultations. |
| GET | `/api/v1/reports/clinical/chronic-register?condition=diabetes\|hypertension&doctor_id=&department_id=` | `{condition, icd10_blocks, patients, rows: [{patient_id, uhid, patient_name, phone, first_diagnosed_at, last_diagnosed_at, last_visit_at, diagnosed_visits, codes}]}`. Active, unmerged patients. Audited (READ). |
| GET | `/api/v1/reports/clinical/opd-quality?start_date=&end_date=&doctor_id=&department_id=&facility_id=` | `{visits, waiting_time, consultation_time, return_within_72h: {returns, visits, rate_percent}}`; times as `{count, mean_minutes, median_minutes, p90_minutes}`. |

## Error conventions

- `401`: missing or invalid authentication
- `403`: role, tenant, or feature entitlement failure, or a password change is required (A-45)
- `423`: staff account locked after repeated failed sign-ins (A-45)
- `404`: resource not found
- `409`: duplicate or conflicting workflow operation
- `422`: invalid input

OpenAPI generated by FastAPI is authoritative for complete request and response schemas.

---

## Pharmacy API Expansion

`/api/v1/pharmacy` remains the Pharmacy API namespace. Exact route names must follow the current repository conventions after P25.1 analysis.

P25 should provide controlled resources equivalent to:

- Generic Medicine Master
- Dosage Form Master
- Route Master
- Manufacturer Master
- Medicine Product Master
- Hospital Formulary
- Medicine autocomplete/search

Suggested search contract:

`GET /api/v1/pharmacy/medicines/search?q=para`

Search may match generic name, brand name, medicine code and composition, but results must be limited to active/prescribable formulary entries for the authenticated tenant/facility as applicable.

The API must not require positive stock to return a clinically prescribable formulary medicine.

Future P26-P34 resources under the Pharmacy namespace include suppliers, purchase orders, GRNs, inventory batches, stock ledger, dispensing, returns, transfers, counts and reports.

All tenant identity continues to come from authenticated server-trusted context.

## Doctor templates, favourites and order sets (A-28)

Base path `/api/v1/clinical-templates`. Roles: doctor and hospital_admin.

| Method | Path | Who | Notes |
| --- | --- | --- | --- |
| GET | `/clinical-templates?kind=` | doctor, admin | Doctor sees own, own department's and hospital-wide templates (active only). Admin sees shared ones. Each row has `scope`: `own`, `department` or `hospital`. |
| POST | `/clinical-templates` | doctor, admin | Body `{kind, name, content, scope?, department_id?}`. A doctor always creates an `own` template; only an admin can create `department` or `hospital` scope (403 otherwise, 422 for an unknown department). |
| PATCH | `/clinical-templates/{id}` | owner doctor / admin | `name`, `content`, `is_active`. A doctor edits only their own; an admin edits only shared templates (403 otherwise). Audited. |
| GET | `/clinical-templates/{id}/apply` | doctor, admin | For `rx_set` and `order_set` only (422 for other kinds). Returns `{items, skipped, follow_up_days}`; medicines or tests that are no longer active are listed in `skipped` and left out of `items`. Nothing is written: the doctor reviews the inserted rows and saves the prescription as usual, so A-26 safety checks still run. |

`content` by kind:

- `consultation`: `chief_complaint`, `history`, `examination`, `notes` (all optional text).
- `diagnosis`: `code` (ICD-10, upper-cased) and `description`.
- `rx_set`: `items` (1 to 30 prescription items, same shape as prescription items).
- `order_set`: `lab_test_ids` (up to 30) and optional `follow_up_days` (1 to 365).

Migration: `0117_clinical_templates` (tenant schemas).

## Consultation amendments, version history, provisional diagnosis and advice (A-47)

Base path `/api/v1/consultations`.

- New fields on create, update and read: `provisional_diagnosis_icd10` (same item shape and ICD-10 master check as
  `diagnosis_icd10`) and `advice` (text, up to 4000 characters, printed on the prescription PDF). `diagnosis_icd10`
  is the **final** diagnosis; MIS, ICD-10 search and the PDF keep using it. The PDF prints the provisional diagnosis
  only while no final diagnosis is recorded, and hides both on the patient copy when the hospital hides diagnoses.
- `PATCH /consultations/{visit_id}` on a `completed` or `amended` consultation:
  - needs `status: "amended"` (otherwise 400, unchanged) and `amendment_reason` (1 to 1000 characters; blank → 422);
  - stores the amended content as the next version with the author and reason, audits `AMEND` with the reason;
  - retakes the prescription PDF snapshot, so the next PDF request produces a new document version; earlier PDFs
    stay as older versions.
  - `status: "amended"` on a draft (PATCH) or on create → 422.
- Completion (`status: "completed"` on create or PATCH) stores version 1.
- `GET /consultations/{visit_id}/versions` (doctor, nurse, pharmacist, hospital_admin): versions oldest first,
  each `{version, snapshot, reason, created_by, created_by_name, created_by_role, created_at}`. `snapshot` holds
  `status, chief_complaint, history, examination, provisional_diagnosis_icd10, diagnosis_icd10, advice, notes,
  follow_up_date` exactly as saved.

Migration `0118_consultation_versions` (tenant schemas): adds the two columns and `consultation_versions`, and
stores version 1 (author unknown) for every consultation already completed or amended.

## Privacy notice and patient consent (A-48, DPDP)

Staff API (`/api/v1`):

| Method | Path | Who | Notes |
| --- | --- | --- | --- |
| GET | `/privacy-notices/current` | receptionist, nurse, doctor, hospital_admin | Current notice (highest version); 404 when none is published. |
| GET | `/privacy-notices` | hospital_admin | All versions, newest first. |
| POST | `/privacy-notices` | hospital_admin | `{text_en, local_language?, text_local?}` publishes the next version (earlier versions never change). Language code and local text go together (422 otherwise). Audited `PUBLISH`. |
| GET | `/patients/{id}/consents` | receptionist, nurse, doctor, hospital_admin | `{current_notice_version, needs_consent, purposes: {treatment, messaging, research}}`; each purpose is the latest answer `{granted, active, notice_version, channel, given_at, withdrawn_at, withdraw_reason}` or null. `needs_consent` is true while nothing is recorded for the current version (new patient or new notice). |
| POST | `/patients/{id}/consents` | receptionist, hospital_admin | `{notice_version, purposes: {treatment, messaging, research}}` (all three required). `notice_version` must be the current one: otherwise `422 {code: "PRIVACY_NOTICE_OUTDATED", current_notice_version}`; 409 when no notice is published. Audited `CONSENT_RECORDED`. |
| POST | `/patients/{id}/consents/{purpose}/withdraw` | receptionist, hospital_admin | `{reason?}`. 409 when there is no active consent for the purpose; 404 for an unknown purpose. Audited `CONSENT_WITHDRAWN`. |

- `POST /patients` accepts an optional `consent: {notice_version, purposes}`; it is recorded with the patient in
  the same transaction (an outdated version → 422 and the patient is not saved).
- Public API (`/api/public/v1/{tenant_slug}`, rate limited): `GET /privacy-notice`; with a patient token,
  `GET /me/consents?patient_id=` and `POST /me/consents {patient_id, notice_version, purposes}` for a patient
  record on the token only (404 otherwise). Channel `public`, no staff `captured_by`.
- Messaging gate: `appt_reminder`, `patient_welcome` and `feedback_request` are not sent when the patient's latest messaging answer
  is declined or withdrawn; the notification is marked `failed` with error
  `not sent: patient has not consented to non-essential messages`. The check runs at send time, so a withdrawal
  after queueing still stops it. Booking confirmations and changes, doctor delays, prescription links and OTPs
  are always sent. A patient with no messaging record yet (registered before A-48) is not blocked.

Migration `0119_privacy_consent` (tenant schemas): `privacy_notices`, `patient_consents` (new tables only).

## Medical certificates and procedure consent forms (A-27)

Staff API (`/api/v1`). Nothing is deleted: cancelling keeps the record with its reason, it stays in the lists,
and its PDF prints CANCELLED with the reason.

| Method | Path | Who | Notes |
| --- | --- | --- | --- |
| GET | `/certificate-templates?kind=&include_inactive=` | doctor, hospital_admin | Active templates (admins may include retired ones). |
| GET | `/certificate-templates/placeholders` | doctor, hospital_admin | Per kind: allowed `{placeholders}` and the built-in wording used when no template is picked. |
| POST | `/certificate-templates` | hospital_admin | `{kind: sick_leave\|fitness\|general\|consent, name, body}`. Only the kind's placeholders, written `{name}`; `{{` `}}` print braces (422 otherwise). Audited. |
| PATCH | `/certificate-templates/{id}` | hospital_admin | `{name?, body?, is_active?}`. Issued certificates keep the text they were issued with. Audited. |
| POST | `/certificates` | doctor (the visit's own) | `{visit_id, kind, template_id?, from_date?, to_date?, diagnosis?, addressed_to?, remarks?}`. Sick leave needs `from_date` and `to_date` (to ≥ from, under a year); fitness needs `from_date` (fit from); only sick leave has `to_date`. Diagnosis is optional and printed only when given. Numbered `MC-000001` per hospital. 403 for another doctor's visit, 409 for a cancelled visit. Audited `ISSUE`. |
| GET | `/certificates/visit/{visit_id}` | doctor, nurse, receptionist, hospital_admin | `{certificates, consent_forms}` for the visit, newest first, cancelled included. |
| GET | `/certificates/patient/{patient_id}` | same | The same for the whole patient record. |
| POST | `/certificates/{id}/cancel` | issuing doctor, hospital_admin | `{reason}`; 409 if already cancelled. Audited `CANCEL`. |
| GET | `/certificates/{id}/pdf` | doctor, nurse, receptionist, hospital_admin | PDF with doctor name, qualification and registration number (A-46). Stored write-once; a new version only when the content changes (e.g. after cancelling). |
| POST | `/consent-forms` | doctor (the visit's own) | `{visit_id, procedure_name, template_id?}` → `PENDING_SIGNATURE`, numbered `CF-000001` per hospital. Audited. |
| POST | `/consent-forms/{id}/signature` | doctor, nurse, receptionist | `{signer_name, signer_relation ("self" or e.g. "mother"), witness_name?, signature_png}` (PNG data URL or base64, ≤ 500 KB) → `SIGNED`. 409 unless pending. Audited `SIGN`. |
| POST | `/consent-forms/{id}/scan` | doctor, nurse, receptionist | Multipart `file` (PDF, JPEG or PNG by content, ≤ 5 MB), `signer_name`, `signer_relation`, `witness_name?`: the form printed, signed on paper and scanned. Same rules as above. |
| POST | `/consent-forms/{id}/cancel` | the form's doctor, hospital_admin | `{reason}`: cancels an unsigned form or records that a signed consent was withdrawn. Audited `CANCEL`. |
| GET | `/consent-forms/{id}/pdf` | doctor, nurse, receptionist, hospital_admin | Unsigned: blank signature lines to print. Signed on screen: the signature image. Scanned: a note that the paper copy is on file. |
| GET | `/consent-forms/{id}/signed-file` | same | The stored signature image or scan, checked against its SHA-256 (503 if it does not match). |

Placeholders: certificates `{patient_name} {age} {gender} {uhid} {date} {from_date} {to_date} {days}
{doctor_name} {diagnosis}`; consent `{patient_name} {age} {gender} {uhid} {date} {procedure} {doctor_name}`.

Migration `0120_certificates_consents` (tenant schemas): `certificate_templates`, `medical_certificates`,
`consent_forms` and sequences `medical_certificate_number_seq`, `consent_form_number_seq` (new objects only).
Signature images and scans are stored under `uploads/consents/` with the same write-once storage as documents.

## Vitals each department asks for (HMS-R037)

| Method | Path | Roles | Notes |
|---|---|---|---|
| GET | `/vitals/requirements` | hospital_admin | The hospital's rules. |
| PUT | `/vitals/requirements` | hospital_admin | Replaces them; audited. 422 for an unknown vital, a wrong age range or two rules for the same department and ages. |
| GET | `/vitals/requirements/{visit_id}` | nurse, doctor, hospital_admin | The level of each vital for this visit: `required`, `optional` or `hidden`. |

- A rule has `department_id` (null for all departments), `age_from`, `age_to` (from, and under, in years) and `levels`.
  The closest rule applies: department and age, then department, then age, then all. With no rule every vital is required.
- `POST /vitals` takes `not_taken`: `{vital: reason}` for a required measurement that could not be taken. Completing the
  vitals with a required one neither entered nor explained returns 422 naming what is missing. Allergies, or "known no
  allergies", are always required. Drafts are not checked.
- Existing callers that send the full set are not affected.

## To the doctor without vitals (HMS-R045)

When care cannot wait, the patient's own doctor, or any nurse of the patient's department, sends the patient
from the nurse to the doctor without pre-vitals. A reason is required.

| Method | Path | Roles | Notes |
|---|---|---|---|
| POST | `/vitals/{visit_id}/skip` | nurse, doctor | `{reason: "URGENT"\|"REFUSED"\|"NOT_NEEDED"\|"OTHER", note?}`; `OTHER` needs a note. 204. 403 for a nurse who is not in the patient's department, for another doctor, and when it is turned off; 409 unless the patient is still with the nurse. |
| GET | `/vitals/skip-allowed` | nurse, doctor, hospital_admin | `{allowed}`: whether this user's screen should offer it. |
| GET, PUT | `/vitals/skip-rule` | hospital_admin | `{enabled}`. Default: on. Audited. **Changed** by the decision of 1 Jan 2027: nurses are no longer named, and `nurse_ids` is ignored. |

- The visit moves to `WAITING_FOR_DOCTOR` and keeps when, who and why. `GET /visits` and `GET /visits/{id}` return them as
  `vitals_skip: {at, by_name, reason, note, taken_later}`. The audit log has `vitals.skipped`, and `visit:update` is
  broadcast with `event: "vitals_skipped"`.
- `POST /vitals` still accepts the vitals of such a visit while the patient waits for the doctor or is in consultation. The
  visit's status does not change then. `GET /visits?status=...&vitals_owed=true` adds these patients to the nurse's list.
- The payment rule of the department (HMS-R043) still applies when the doctor calls the patient in.
- `GET /reports/mis/vitals-skipped` counts them, see "MIS reports (A-20)".

## Lab tests are paid before the lab starts (HMS-R070)

The patient pays for OPD lab tests at the billing desk, on a lab bill of their own, and then the lab starts.

| Method | Path | Roles | Notes |
|---|---|---|---|
| GET | `/lab/to-bill?visit_id=` | receptionist, billing_officer, hospital_admin | Orders of the last 30 days that are not on a bill, and those declined today; with `visit_id` all of that visit's. Names of the tests, `amount` before GST (null: a test has no price), `holds_lab`, `declined`. No results. |
| POST | `/lab/{order_id}/bill` | the same | Puts the tests on the lab bill once and returns `{id, visit_id, invoice_id}`; again: the same bill. Takes up a declined order again. 409 for a cancelled visit or a test without a price. |
| POST | `/lab/{order_id}/decline` | the same | `{reason}`. The order becomes `cancelled`, nothing is billed. 409 once it is on a bill or the lab has started. Audited. |

- **Changed:** `PATCH /lab/{id}/status` to `sample_pending` or `sample_collected` is **402** until the order is paid. Payments
  count from the top of the lab bill, so tests added later do not hold back those already paid.
- Never held back: an emergency token, a sample that is taken again, work that had started before the update. Tests not
  billed by then are billed when the results are verified, as before.
- `GET /lab` has `payment` for each order: `waiting`, `billed`, `paid`, or null (not billed). The routing screen has `pay_first`.
- The doctor's form no longer changes an order that is on a bill; new tests go on a new order. `POST /billing` with a lab
  service that waits on the doctor's order is 409, so that it is not charged twice.
- `PUT /tariff/billing-rules` `lab_payment`: `first` (default) or `later`, the lab starts at once. Without the billing feature it
  is always `later`.
- Medicines are paid for at the pharmacy, as before.

## Audit log (HMS-R046)

Read only; there is no way to change or delete an entry. Roles: hospital_admin and auditor, everyone else gets `403`.

- `GET /api/v1/audit-logs` answers newest first, with `page`, `page_size` (up to 200) and the number of matches in `X-Total-Count`.
  Filters: `date_from` and `date_to` (days of the hospital, by default the last 7, at most 366, else `422`), `user_id`, `uhid`
  (the whole UHID; `404` when unknown; duplicates merged into the patient are included), `action`, `resource_type`.
- An entry has `at`, `user_name` (null: HMS itself; "Platform support" for someone outside the hospital), `role`, `action`,
  `resource_type`, `resource_id`, `patient_uhid`, `visit_id`, `reason`, `source_ip`, `request_id`, and `changes`: the fields
  that differ, as `{field, before, after}`. Passwords, tokens and the like are always `[REDACTED]`. No patient names are added.
- For an auditor, entries on records outside money, stock, staff and settings have `contents_hidden: true`: the fields are named,
  `before`, `after` and `reason` are left out. The open kinds are listed in `app/api/v1/audit_logs.py`; a new kind is closed.
- Every call writes an entry of its own: action `READ`, resource `audit_log`, with the filters used.
- `GET /api/v1/audit-logs/options` gives `people`, `actions` and `resource_types` for the search form.
- `auditor` is created with `POST /api/v1/users`. It is never a further role and takes none (`422`).

## Online booking (HMS-R047, A-24, A-25)

**For the website.** Link to `https://<HMS domain>/book/{tenant_slug}`. That page does everything below, so the website needs no
code. The address is shown to the hospital admin on the Logo & Colors page once online booking is on. A website or app may
call the API itself instead; from a browser on another address, that address must be in `ALLOWED_ORIGINS`.

Base: `/api/public/v1/{tenant_slug}`. The sign-in is the one of "Public and field APIs (A-08)". Times are sent and
returned with an offset; show them in `timezone` from `GET booking`.

Without a sign-in:

- `GET booking` → `hospital_name`, `logo_url`, `contact_phone`, `timezone`, `open`, `days_ahead`, `change_until_hours`, `today`,
  `pay_online`.
  While `open` is false every other booking call answers `409`.
- `GET doctors` → doctors with a schedule that the admin has not hidden.
- `GET doctors/{doctor_id}/slots?from=&days=` → `[{day, slots}]`, only free times. Answers may be up to 30 seconds old;
  the time is checked again when it is held.

Signed in:

- `POST me/patients` registers a patient on the phone that is signed in (`409` for the same name again, at most
  `BOOKING_MAX_PATIENTS_PER_PHONE`). Renew the sign-in afterwards (`auth/refresh`): the new patient is in the next token.
- `GET me/appointments` → `{upcoming, past}`.
- `POST me/appointments/holds` `{patient_id, doctor_id, slot_time, channel}` (`web` or `app`) keeps the time;
  `hold_seconds_left` says for how long. A new hold of the same phone replaces the last. `409`: taken, or too many open.
- `POST me/appointments/{id}/confirm` books it. Repeating it changes nothing.
- `POST me/appointments/{id}/move` `{slot_time}` and `.../cancel` `{reason?}`, until `change_until_hours` before the time.
  When the doctor is away, until the time itself. `can_change` says whether it is still allowed.

**Link in a message.** `GET appointment-links/{token}`, `POST .../move` and `POST .../cancel` do the same for one appointment
without a sign-in. HMS makes the link when a message is sent (`appointment_link`, see "Patient Notifications"); it stops
working a day after the appointment and needs `PUBLIC_BASE_URL`. Wrong or old links answer `404`.

**Limits.** Writes: `BOOKING_LIMIT_PER_PHONE` (15) and `BOOKING_LIMIT_PER_IP` (60) an hour, `429` above, `503` when Redis is
away. At most `BOOKING_MAX_OPEN_PER_PHONE` (5) appointments to come for one phone. Bookings are audited and appear at the
desk with `channel` `web` or `app`.

**Settings** (hospital_admin): `GET` and `PUT /api/v1/settings/online-booking`: `enabled` (off at first), `days_ahead`,
`min_notice_minutes`, `change_until_hours`, `hidden_doctor_ids`. The answer adds `page_path`, `sms_ready` (false: no live SMS
account, so no codes) and `notice_ready` (false: no privacy notice, so no consent is asked).

### Paying while booking

`pay_online` in the settings is `off` (at first), `optional` or `required`. It counts as `off` while the hospital has no live
Razorpay account, or no billing or Razorpay feature (`payments_ready` in the settings), so bookings never stop because of it.

- A held appointment has `to_pay`: the fee that check-in would bill, GST included; `null` when there is nothing to pay (a free
  follow-up, no fee) or `pay_online` is `off`. With `required`, `confirm` answers `409` while a fee is due.
- `POST me/appointments/{id}/payment` → `{key_id, order_id, amount_paise, currency, hold_seconds_left}` for Razorpay Checkout. The
  time is kept for 15 minutes more. Asking again gives the same order, so nobody pays twice. `409`: not held, nothing to pay, or paid.
- `POST me/appointments/{id}/payment/check` → the appointment. Call it when Checkout closes. HMS asks Razorpay; it does not
  believe what the page says. The appointment is booked when `status` is `scheduled` and `paid_online` is set. Own limits: four times those above.
- The webhook of the hospital's Razorpay account (`payment.captured`, `refund.failed`) does the same without the page, and the
  worker asks every 3 minutes about orders of the last 3 hours that nobody reported.
- The patient's appointments show `paid_online`, `to_return` and `returned`. The desk's appointment list shows `paid_online`.

At check-in the payment goes on the visit's bill with the day it was paid. A higher fee by then leaves a balance at the counter.
Money that no bill takes goes back: the appointment was cancelled by anyone, the payment came after the time was released, or the fee
was lower. With `online_refunds` `automatic` the worker sends it; with `manual` billing does. For a missed appointment billing always
decides. Day-end and MIS reports count the money on the day it was paid, before and after check-in, and its return on the day of the return.

| Method | Path | Who | Notes |
| --- | --- | --- | --- |
| GET | `/billing/online-payments` | billing_officer, hospital_admin | What is to be returned, and what patients who did not come have paid. Oldest first, at most 200. |
| POST | `/billing/online-payments/{id}/return` | billing_officer, hospital_admin | Through Razorpay. 204; `409` when it is being returned already. A refusal comes back to the list with `failure`. |
| POST | `/billing/online-payments/{id}/returned-by-hand` | billing_officer, hospital_admin | `{note}`: how. 204. |

## Abnormal vitals flags (A-49)

Flags are advisory: they never block saving or completing vitals. Each flagged vital has a `low` bound (flag when
the value is below it) and a `high` bound (flag when the value is above it; `high` is the highest value not
flagged). Defaults: SpO2 low 92; systolic low 90, high 179 (flags ≥ 180); diastolic high 109 (≥ 110); pulse low 50,
high 120; temperature high 38.9 °C (≥ 39, compared at 0.1 °C); respiratory rate low 10, high 24; blood glucose
low 70, high 300 mg/dL.

| Method | Path | Who | Notes |
| --- | --- | --- | --- |
| GET | `/vitals/flag-ranges` | nurse, doctor, hospital_admin | `{ranges: {field: {low, high}}}` with the hospital's overrides applied. |
| PUT | `/vitals/flag-ranges` | hospital_admin | `{ranges: {field: {low?, high?}}}` replaces the hospital's overrides (a vital left out uses the default; `null` turns a bound off). 422 for an unknown vital or low above high. Stored in hospital settings (`vital_flag_ranges`); audited. |

- A flag is `{field, label, value, unit, direction: "low"|"high", limit, text}`.
- `POST /vitals` and `GET /vitals/{visit_id}` return `flags`. `GET /visits`, `GET /visits/{id}` and `GET /queue`
  return `vital_flags` from the visit's recorded vitals (draft or completed; empty when none).
- Completing vitals with any flag writes an outbox event `vitals.critical` (payload: `visit_id`, `doctor_id`,
  `department_id`, `flags` with `field, value, direction, limit`) in the same transaction, and broadcasts
  `visit:update` `{event: "critical_vitals", visit_id, doctor_id, department_id, vital_flags}` to the tenant.
  The vitals `vitals_recorded` broadcast also carries `vital_flags`.
- Impossible values are rejected with 422: the existing per-field limits, plus a diastolic BP at or above the
  systolic.

## Staff sign-in details (HMS-R023)

`POST /api/v1/users`, `POST /api/v1/users/{id}/reset-password`, `POST /api/v1/doctors/onboard` and
`POST /api/v1/doctors/{id}/reset-password` (hospital_admin) take `send_via`: `sms`, `whatsapp` or `none`, and answer with
the one-time password (`temp_password` for a new account, `temporary_password` for a reset) and `delivery_status`:

| `delivery_status` | Meaning |
| --- | --- |
| `sent` | The provider accepted the message. This does not prove that it arrived. |
| `failed` | The provider refused it or could not be reached. |
| `not_configured` | No Twilio account is set for staff messages (`TWILIO_*` in `.env`), so nothing was sent. |
| `no_phone` | The person has no phone number in HMS, so nothing was sent. |
| `not_requested` | `send_via` was `none`. |

The password is returned once, is never logged or audited, and must be changed at the first sign-in. A reset no longer
needs a phone number; its body is optional and `send_via` defaults to `sms`.

## Medicine list for store managers (HMS-R022)

`GET /api/v1/master-data/medicine-products` and `GET /api/v1/master-data/medicine-products/{id}` are also open to
`store_manager` (migration `0136_store_manager_medicine_view` grants `PHARMACY_MASTER_VIEW`; the other master lists still
check the role). Approving a purchase order stays with `hospital_admin`.

## Unsaved medicines (HMS-R024)

| Method | Path | Roles | Notes |
| --- | --- | --- | --- |
| GET | `/api/v1/prescriptions/{visit_id}/draft` | the visit's doctor, hospital_admin | `{form, saved_at, saved_by_name}`, or `null`. |
| PUT | `/api/v1/prescriptions/{visit_id}/draft` | the visit's doctor, hospital_admin | `{medicines, lab_tests, instructions}` as typed, incomplete rows included. 409 once the consultation is completed or the visit is cancelled; 422 above 100 rows or 200 KB. |
| DELETE | `/api/v1/prescriptions/{visit_id}/draft` | the visit's doctor, hospital_admin | Also when there is none. |

A draft is a separate record (`prescription_drafts`), not a prescription status: no pharmacy, lab, billing or patient view
reads it. `POST /api/v1/prescriptions` removes it in the same transaction. Completing the consultation returns 409 while
one exists, so typed medicines are either saved or discarded.

## Request ids and faults (HMS-R027)

Every answer carries `X-Request-ID`; a client may send its own (8 to 64 letters, digits or hyphens). The audit log uses the
same id. An unexpected fault answers 500 with `{"detail": "...", "request_id": "..."}`; the first 8 characters are the code
that the user sees and that finds the error in the server's log.

## Today is the hospital's day (HMS-R028)

"Today" begins at midnight in the hospital's time zone, everywhere: lists, counts, reports, expiry of stock and dates that
must not be in the future. A purchase order or goods receipt without a date gets that day.

- `GET /api/v1/queue/summary` counts the patients who came today, like the token list.
- `GET /api/v1/admin/stats`: visits are counted as in the OPD census (by registration, without cancelled visits);
  appointments are today's only, without unconfirmed holds. `revenue_today` and `revenue_total` are the money taken less
  refunds, as in the collections report, pharmacy counter included; `invoices_paid_today` are bills fully paid today.
  `lab_resulted` counts `result_ready`, `verified` and `completed`; cancelled lab and pharmacy orders are left out.

## Setup checklist (HMS-R029, hospital_admin only)

- `GET /api/v1/setup-checklist` returns `{ready, items: [{key, state, detail}]}`. `state` is `ready`, `missing` or `not_used`
  (the feature is switched off for the hospital). Keys: `doctors`, `schedules`, `tariffs`, `icd10`, `formulary`, `stock`,
  `lab_tests`, `privacy_notice`, `messages`, `payments`. `ready` is true when nothing is missing. It blocks nothing.
- `POST /api/v1/setup-checklist/icd10` adds the standard diagnosis list and returns `{added}`. Codes the hospital already has
  keep their wording and stay switched off if they were. A new hospital gets the list when it is created.
- `GET /api/v1/master-data/icd10?q=` now puts codes and descriptions that start with `q` first, then the shortest wording.

## Waiting time by department (HMS-R051, hospital_admin only)

- `GET /api/v1/routing/waiting-times` returns `{minutes, pharmacy, lab, billing}` for the branch of the signed-in user. `null`
  means that the department uses `minutes`. Without any setting `minutes` is the hospital's general time, or 30.
- `PUT /api/v1/routing/waiting-times` takes the same four fields, 1 to 1440 minutes each; 422 otherwise. A department sent as
  `null` or left out goes back to `minutes`. Changes are audited and count for patients sent afterwards.

## Staying signed in (HMS-R055)

The web app sends `X-Session-Cookie: 1` with `POST /api/v1/auth/login` and `/auth/change-password`. The answer then has
`refresh_token: null`, and the refresh token is set as the cookie `hms_refresh`: HTTP-only, `SameSite=Strict`, for
`/api/v1/auth` only, and `Secure` over https. Without that header the answers are as before.

- `POST /api/v1/auth/refresh` takes `{user_id}` with the cookie, or `{refresh_token}` as before. `user_id` is the person the
  page is signed in as; 401 when the cookie belongs to someone who signed in from another tab since.
- `POST /api/v1/auth/logout` takes the same. It removes the cookie when it is that person's. When it is someone else's, the
  access token in the `Authorization` header ends the page's own session and the cookie stays.

## Check-up packages, health cards and doctor share (HMS-R053: A-31, A-32)

**Packages.** A price-list entry of category `package` with parts is sold as one charge on the visit's bill.

- `GET /api/v1/tariff/services/{id}/package`; `PUT` (hospital_admin): `valid_days` (1 to 730), `parts` (`service_id` of a lab test,
  a procedure or a doctor's consultation, or `department_id` for a consultation with any of its doctors; `qty`), and what a consultant
  gets per consultation: `doctor_amount` (default 0) or `doctor_less` (the doctor's usual fee less this percentage). Counts for new sales; packages sold keep what they were sold with. Without
  parts the entry stays a plain charge.
- Billing it (`source: "package"` line) orders the lab tests and procedures. Nothing of it starts before the bill is paid in full.
  Consultations are free at check-in until `valid_until`; afterwards they cost the normal fee, tests and procedures still go on.
- A package that is cancelled or fully credited ends: its unfinished tests and procedures go back to the desk as ordinary ones.
- `GET /api/v1/patient-packages?patient_id=` (receptionist, billing_officer, hospital_admin): packages with the state of each part.
- `POST /api/v1/patient-packages/{id}/valid-until` (billing_officer, hospital_admin): `valid_until`, `reason`; audited.

**Health cards.** A price-list entry of category `card`, for one person.

- `GET /api/v1/tariff/services/{id}/card` (`null` = not set); `PUT` (hospital_admin): `months`, `consultation_percent`, `lab_percent`,
  `free_consultations`. A card without terms cannot be sold.
- It counts once its bill is paid, on that bill too. A renewal starts the day after the old card ends. The discount is put on
  consultations and lab tests by HMS and needs no approval; procedures, packages and medicines get none.
- `GET /api/v1/patient-packages/cards?patient_id=`.

What covers a consultation is decided in this order: free follow-up, package, health card.
`GET /api/v1/follow-ups/eligibility` also returns `covered_by` and `to_pay` for the screen.

**Doctor share.** Finance is billing_officer and hospital_admin. `month` is always the first day of a month.

- `GET /api/v1/doctor-share/terms` (finance). `PUT /api/v1/doctor-share/terms/{doctor_id}` (hospital_admin): `effective_from` (first day
  of a month), `is_consultant`, `monthly_amount`, `guaranteed`, `hospital_kind` (`amount` per consultation or `percent` of the fee),
  `hospital_part`. 422 when a resident is given anything, 409 when the month is closed. A doctor without terms gets no share.
- `GET /api/v1/doctor-share/procedures` (finance). `PUT /api/v1/doctor-share/procedures/{service_id}` (hospital_admin):
  `effective_from`, `doctor_kind` (`amount` each or `percent` of the price), `doctor_part`.
- `GET /api/v1/doctor-share/statement?month=&doctor_id=` (finance): totals per doctor; with `doctor_id` also each charge (UHID, no name).
- `GET /api/v1/doctor-share/mine?month=` (doctor): the own statement.
- `POST /api/v1/doctor-share/close` (finance): `month`, `expected_total` (409 when the amounts changed since). Months are closed in
  order, after they are over, once, for good.

The full consultation fees go to the doctor until they reach `monthly_amount`; of every fee after that the hospital keeps its part.
With `guaranteed`, a month that is over and did not reach the amount is filled up to it. Example: 50,000 a month, fee 1,000, hospital
250: 50 patients in full, then 750 each. A consultation inside a package brings what is set for the package; it counts towards
`monthly_amount`, and the hospital keeps no further part of it. Procedures the doctor did come on top.
The full fee counts: without GST, before any discount, also of a health card. A charge counts in the month in which both the
work is done and the patient has paid what was asked. Free follow-ups, fees waived in full, lab tests and medicines never count (code of
medical ethics 6.4). A charge credited in full later is taken back in that month, by what it had brought in its own; a partial
refund does not change the share.

## Stock, movements and corrections (HMS-R056)

`facility_id` comes from the token and no longer has to be sent. All lists take `page`.

- `GET /api/v1/pharmacy/inventory/batches?pharmacy_location_id=` (PHARMACY_INVENTORY_VIEW): new `q` (medicine, code or batch number). Each
  batch also has `medicine_name`, `is_being_counted` and `ledger_difference`: the balance minus what its movements add up to; 0 is right.
- `GET /api/v1/pharmacy/inventory/ledger?pharmacy_location_id=` (PHARMACY_STOCK_LEDGER_VIEW): new `day_from`, `day_to` (the hospital's days).
  Each movement also has `medicine_name`, `batch_number`, `performed_by_name` and, for a correction, `approved_by_name`.
- `POST /api/v1/pharmacy/inventory/adjustments` (PHARMACY_STOCK_ADJUST_REQUEST: pharmacist, store_manager, hospital_admin):
  `inventory_batch_id`, `quantity` (signed), `reason` (3 to 255 letters), `reference_id`. **Changed:** it asks for a correction (`PENDING`) and
  moves no stock. 409 when one of this batch waits already; 422 when the batch is expired, counted, not active, or would fall below
  what is held.
- `GET .../adjustments?pharmacy_location_id=&waiting=`: those that wait first, then the newest.
- `POST .../adjustments/{id}/decision` (PHARMACY_STOCK_ADJUST: store_manager, hospital_admin): `approve`, `note` (needed to refuse). 403 for
  the person who asked. Approving checks the stock again (409 when it no longer fits) and writes the movement `STOCK_ADJUSTMENT`.
- `POST .../adjustments/{id}/withdraw`: by the person who asked.

Disposal of stock that was already in quarantine no longer counts a second time in reconciliation and `GET .../balance`.

**Retail counter** (hospital_admin): `GET /api/v1/pharmacy/retail/authorizations` lists the active pharmacists with the locations where they
may sell; `DELETE .../authorizations/{user_id}/{pharmacy_location_id}` takes it back.

## File for Tally (HMS-R053: A-33; billing_officer, hospital_admin)

- `GET /api/v1/tally`: `last_day` in a file, `yesterday`, and `changed`: days that are different since they were in a file (400 days back).
- `GET`/`PUT /api/v1/tally/names`: `ledgers` and `voucher_types` as they are called in Tally. The keys are fixed and all needed.
- `POST /api/v1/tally/file`: `first`, `last` (1 to 62 days, all over; 409 for today). Answers the XML file and records the days; days that
  changed since they were in a file are added to it.

A day has up to four vouchers with totals only, no patient: bills (by the bill's day and kind, with GST, as the revenue report), credit
notes and returns, money received by way of payment (money paid while booking on the day it was paid), money given back. All go
through one ledger, what patients owe. `REMOTEID` is the same for the same hospital, day and kind, so that a second import changes the
voucher instead of adding one; a voucher that became empty is sent with `ACTION="Delete"`. Counter sales keep their GST as one sum: it is
split in halves, and returns at the counter are posted as cash. The file follows Tally's published examples; it was not imported into a real Tally yet.
