# OPD State Diagrams

## Visit lifecycle

```mermaid
stateDiagram-v2
    [*] --> REGISTERED
    REGISTERED --> WAITING_FOR_NURSE
    WAITING_FOR_NURSE --> IN_PRE_VITAL
    IN_PRE_VITAL --> WAITING_FOR_DOCTOR
    WAITING_FOR_NURSE --> WAITING_FOR_DOCTOR: vitals skipped with a reason (HMS-R045)
    WAITING_FOR_DOCTOR --> IN_CONSULTATION
    IN_CONSULTATION --> CONSULTATION_COMPLETED
    CONSULTATION_COMPLETED --> CLOSED
    REGISTERED --> CANCELLED
    WAITING_FOR_NURSE --> CANCELLED
    IN_PRE_VITAL --> CANCELLED
    WAITING_FOR_DOCTOR --> CANCELLED: token cancelled at the desk (HMS-R011)
    IN_CONSULTATION --> CANCELLED
```

`WAITING_FOR_DOCTOR` to `IN_CONSULTATION` is refused (402) while the visit's bill is unpaid, only in a department whose
`payment_rule` is `block` and never for an emergency token (HMS-R043).

Vitals are skipped only through `POST /vitals/{visit_id}/skip`, by the patient's doctor or a named senior nurse, from
`WAITING_FOR_NURSE` or `IN_PRE_VITAL`. Vitals taken afterwards do not change the status (HMS-R045).

### Waiting for test (A-61)

Not a visit status: `visits.sent_for_test_at` is set while the visit stays `IN_CONSULTATION`.

```mermaid
stateDiagram-v2
    [*] --> WithDoctor: IN_CONSULTATION
    WithDoctor --> Waiting: POST /visits/{id}/send-for-test
    Waiting --> Back: every ordered procedure done or cancelled, every lab order verified or declined
    Waiting --> WithDoctor: POST /visits/{id}/call-back-in
    Back --> WithDoctor: POST /visits/{id}/call-back-in
```

### Lab sample (HMS-R018)

```mermaid
stateDiagram-v2
    [*] --> ordered
    ordered --> sample_pending: patient comes to the lab; the lab itself needs the tests paid (HMS-R070)
    ordered --> cancelled: the patient declines at the billing desk, reason required
    sample_pending --> cancelled: the same
    cancelled --> ordered: billed after all
    sample_pending --> sample_collected: tests paid, sample recorded with its number
    sample_collected --> processing
    sample_collected --> rejected: reason required
    processing --> rejected: reason required
    rejected --> sample_pending: take a new sample, linked to the rejected one
    processing --> result_ready: results entered; the report file can be added or replaced
    result_ready --> verified: by a second person when the hospital asks for it
    verified --> completed
```

HMS-R070: an order on a bill cannot be declined. An emergency token, a sample taken again, and a hospital with
`lab_payment` `later` or without billing need no payment first.

### Correction of verified lab results (HMS-R050)

```mermaid
stateDiagram-v2
    [*] --> Waiting: right values entered with a reason
    Waiting --> InForce: verified (by another person where the hospital asks for one)
    Waiting --> Withdrawn: dropped
    InForce --> [*]: results changed, next version of the report
    Withdrawn --> [*]: nothing changed
```

The lab order keeps its status (`verified` or `completed`). One correction waits at a time.

### Critical lab result alert (HMS-R017)

```mermaid
stateDiagram-v2
    [*] --> Open: lab confirms a critical value and verifies
    Open --> Open: lab records who was told by phone
    Open --> Escalated: not acknowledged in time, or no doctor on the visit
    Open --> Acknowledged: the visit's doctor
    Escalated --> Acknowledged: the visit's doctor, or a department doctor or hospital admin with a note
    Acknowledged --> [*]
```

`Escalated` is worked out from the time, not stored.

### Prescription (HMS-R002)

```mermaid
stateDiagram-v2
    [*] --> Editable: first save
    Editable --> Editable: save again
    Editable --> Locked: consultation completed, version 1 recorded
    Locked --> Locked: amended with a reason, next version recorded
```

An amendment of the medicines is refused while the pharmacy is dispensing or after medicines were given out. A cancelled
or out-of-stock pharmacy order goes back to pending when the medicines change; removing every medicine cancels it.

## Appointment status (A-07, A-10)

Every change is recorded in `appointment_status_history` (from, to, actor, reason, at) and writes an outbox
event. `set_status()` refuses any transition not shown here (API: 400). `completed`, `cancelled` and `no_show`
are terminal; the only exception is an admin correction of a wrong no-show (`revert-no-show`, hospital admin, same
day, reason required, audited). `held` (A-11) reserves a slot until `hold_expires_at`; it is confirmed (`scheduled`), cancelled, or released by the
worker when it expires — an expired hold stops counting against capacity at once.

```mermaid
stateDiagram-v2
    [*] --> held: POST /appointments/holds (A-11), or the patient online (HMS-R047)
    [*] --> scheduled: book
    [*] --> checked_in: walk-in (A-09)
    held --> scheduled: POST /appointments/{id}/confirm (A-11), or the patient online, or the fee was paid online
    held --> confirmed: allowed by the rules, not used yet
    held --> cancelled: cancel / hold expired (worker, A-11)
    scheduled --> confirmed
    confirmed --> scheduled: reschedule
    scheduled --> checked_in: check-in
    confirmed --> checked_in: check-in
    scheduled --> cancelled: cancel
    confirmed --> cancelled: cancel
    checked_in --> cancelled: cancel
    scheduled --> no_show: no-show endpoint / past-day job
    confirmed --> no_show: no-show endpoint / past-day job
    checked_in --> completed: consultation completed
    no_show --> scheduled: admin correction, same day, reason (A-10a)
    completed --> [*]
    cancelled --> [*]
```

Rescheduling a `scheduled` appointment keeps its status (no history row; `appointment.rescheduled` is emitted).
When consultation completion finds the visit's appointment still `scheduled`/`confirmed` (visit opened without
check-in) it records `checked_in` then `completed`; a cancelled/no-show appointment is left as is.

## Independent workflows

```mermaid
flowchart LR
    V[Visit] --> P[Prescription]
    P --> PQ[Pharmacy queue]
    V --> L[Lab order]
    V --> I[Invoice]
    I --> PAY[Payment records]
    V --> F[Feedback]
    V --> T[TAT timestamps]
```

Pharmacy, lab, billing, feedback, and TAT state never replace the canonical Visit status. Completed clinical documentation requires controlled amendment. Payment webhooks are signature-verified and idempotent. Feedback is unique per visit.

### Visit bill (A-14)

```mermaid
stateDiagram-v2
    [*] --> draft: registration / check-in / first charge
    [*] --> paid: waived follow-up (₹0)
    draft --> partially_paid: payment < balance
    draft --> paid: payment = balance
    pending --> partially_paid: payment < balance
    pending --> paid: payment = balance
    partially_paid --> paid: payment = balance
    partially_paid --> refunded: everything paid is returned, bill closed (HMS-R042)
    paid --> partially_paid: charge added (a procedure; on the lab bill, more tests) after a payment
    paid --> pending: charge added to a ₹0 paid bill
    draft --> cancelled
    pending --> cancelled
    paid --> refunded
```

Cancelling a token (HMS-R011) cancels the visit, its appointment and a visit bill with only the unpaid consultation fee,
without a separate approval. A part-paid one is reduced to what was collected and becomes `paid`, so that billing can
return the money with a credit note.

Lab charges are never added to the visit bill (HMS-R070). A visit also has at most one live lab bill, with the same states.

One live visit bill per visit; after `cancelled`/`refunded` the next charge opens a new one.

A-15: `draft`/`pending` → `cancelled` needs a reason and a hospital admin (directly or by approving a request);
a `paid` bill moves to `refunded` only through credit notes, once the credited total equals what was paid.

```mermaid
stateDiagram-v2
    [*] --> PENDING: discount above limit / cancellation by non-admin
    [*] --> APPROVED: discount within the requester's limit
    PENDING --> APPROVED: approver (not the requester)
    PENDING --> REJECTED: approver
```

### Refund (HMS-R044)

```mermaid
stateDiagram-v2
    [*] --> completed: at the counter, or online with refunds by hand
    [*] --> pending: online money, automatic refunds
    pending --> completed: Razorpay took the refund
    pending --> failed: refused, or no answer after all attempts
    completed --> failed: Razorpay reports refund.failed
    failed --> pending: sent again
    failed --> completed: returned another way (note)
```

### Payment while booking (HMS-R047)

One per appointment (`appointment_prepayments`).

```mermaid
stateDiagram-v2
    [*] --> created: Razorpay order for a held time
    created --> paid: Razorpay confirms the money (webhook, check or worker)
    created --> to_return: paid, but the time was released or cancelled meanwhile
    paid --> used: check-in, all of it on the visit's bill
    paid --> to_return: cancelled, or the bill took only a part
    paid --> returning: missed appointment, billing returns it
    paid --> returned: missed appointment, returned another way (note)
    to_return --> returning: automatic refunds, or billing
    to_return --> returned: returned another way (note)
    returning --> returned: Razorpay took the refund
    returning --> to_return: refused, or no answer after all attempts
    returned --> to_return: Razorpay reports refund.failed
```

### Cashier shift (A-16)

```mermaid
stateDiagram-v2
    [*] --> OPEN: open (one per user)
    OPEN --> CLOSED: close with counted totals (remarks if variance ≠ 0)
    CLOSED --> OPEN: reopen (hospital_admin, reason; previous close kept in history)
```

Counter payments are accepted only while the collecting user's shift is `OPEN`.

### Patient allergy (A-17)

```mermaid
stateDiagram-v2
    [*] --> active: recorded (nurse, doctor, admin) or copied from vitals text
    active --> active: type / severity / reaction updated (audited)
    active --> inactive: inactivated with a reason (row kept)
```

---

## Pharmacy fulfillment state

```mermaid
stateDiagram-v2
    [*] --> PENDING
    PENDING --> CALLED
    CALLED --> DISPENSING
    DISPENSING --> DISPENSED: everything given or bought outside
    DISPENSING --> PARTIALLY_DISPENSED: part given, the rest still owed
    PARTIALLY_DISPENSED --> DISPENSING: the rest is started (a new dispense)
    DISPENSING --> PENDING: stock hold time passed (PARTIALLY_DISPENSED if part was given before)
    PENDING --> CANCELLED
    CALLED --> CANCELLED
    DISPENSING --> CANCELLED: stock released, bill cancelled or refunded
```

`OUT_OF_STOCK` may be retained as an operational stock condition/status where the existing implementation requires it, but it must not invalidate the doctor's prescription. A zero-stock item may result in `OUTSIDE_PURCHASE` or partial fulfillment while the original prescription remains unchanged.

Stock deduction occurs only for quantities actually dispensed. `DISPENSED` is set only by dispensing the order, which
takes the stock in the same transaction; `PATCH /pharmacy/{id}/status` refuses it (HMS-R006).

Each round of giving is one dispense with at most one bill (HMS-R013, R015):

```mermaid
stateDiagram-v2
    [*] --> DRAFT: review started
    DRAFT --> VALIDATED: medicines still owed are listed
    VALIDATED --> READY_FOR_BILLING: stock held, nothing left owed
    VALIDATED --> PARTIALLY_FULFILLED: stock held, some medicine left owed
    VALIDATED --> OUTSIDE_FULFILLED: only bought outside, no bill
    READY_FOR_BILLING --> CONFIRMED: bill paid, stock taken
    PARTIALLY_FULFILLED --> CONFIRMED: bill paid, stock taken
    READY_FOR_BILLING --> EXPIRED: hold time passed, nothing paid
    PARTIALLY_FULFILLED --> EXPIRED: hold time passed, nothing paid
    READY_FOR_BILLING --> CANCELLED
    PARTIALLY_FULFILLED --> CANCELLED
```

`CONFIRMED` and `OUTSIDE_FULFILLED` finish a dispense. The order is `DISPENSED` when no medicine is owed after that, and
`PARTIALLY_DISPENSED` otherwise. A controlled medicine is given in full or not at all. Lock order: bill, dispense, stock
batches in id order.

### Patient route step (HMS-R007)

```mermaid
stateDiagram-v2
    [*] --> AWAITING_PATIENT: consultation completed
    AWAITING_PATIENT --> PRESENTED: arrival confirmed, or the department starts work
    AWAITING_PATIENT --> NOT_PRESENTED: the waiting time of the department passed (HMS-R051)
    NOT_PRESENTED --> PRESENTED_LATE: patient comes after all
    PRESENTED --> IN_SERVICE
    PRESENTED_LATE --> IN_SERVICE
    IN_SERVICE --> COMPLETED: order or bill finished
    COMPLETED --> IN_SERVICE: a charge is added to the paid bill
    PRESENTED --> CANCELLED: order or bill cancelled
    IN_SERVICE --> CANCELLED: order or bill cancelled
```

The department's own work moves its step, in the same transaction:

| Step | `IN_SERVICE` | `COMPLETED` | `CANCELLED` |
| --- | --- | --- | --- |
| Pharmacy | dispensing started, or given in part | medicine dispensed | order cancelled |
| Lab | first sample collected | every order verified (a rejected sample is taken again) | the patient declined every test |
| Billing | part paid | bill paid | bill cancelled |

These steps cannot be completed by hand. A bill paid from elsewhere completes its step without recording an arrival.
Lock order: the order or bill, then the route, then the step.

---

## Minor procedure order state (A-29)

Two independent fields on `procedure_orders`. Ordering adds no charge; reception bills only if the patient wants it.

```mermaid
stateDiagram-v2
    state "status" as S {
        [*] --> ORDERED: doctor orders
        ORDERED --> DONE: nurse, bill paid
        ORDERED --> DONE: urgent (reason), bill later
        ORDERED --> CANCELLED: cancel (unbilled) or patient declines
    }
    state "billing_status" as B {
        [*] --> UNBILLED
        UNBILLED --> BILLED: reception adds to bill
        UNBILLED --> DECLINED: patient declines (not once done)
    }
```

## Packages, health cards and months of doctor share (HMS-R053)

The state of a package or card a patient bought is not stored: it follows from its bill.

```mermaid
stateDiagram-v2
    state "check-up package" as P {
        [*] --> unpaid: sold on a bill
        unpaid --> paid: bill paid in full, its parts can start
        unpaid --> ended: bill cancelled
        paid --> ended: charge credited in full
    }
    state "health card" as C {
        [*] --> c_unpaid: sold on a bill
        c_unpaid --> later: paid, an older card still runs
        c_unpaid --> active: paid
        later --> active: first day
        active --> expired: last day passed
    }
    state "month of doctor share" as M {
        [*] --> open
        open --> closed: finance closes it, the month is over and the one before is closed
    }
```

A package past `valid_until` stays `paid`: only its consultations stop being free. A closed month is never opened again.

## Correction of stock (HMS-R056)

```mermaid
stateDiagram-v2
    [*] --> PENDING: asked with a reason
    PENDING --> APPROVED: by another person, stock and ledger change
    PENDING --> REJECTED: by another person, with a note
    PENDING --> WITHDRAWN: by the person who asked
```

A batch has at most one correction that waits. If the stock no longer allows it, approving is refused and it stays `PENDING`.

## Patient merge state (A-52)

```mermaid
stateDiagram-v2
    [*] --> MERGED: admin merges duplicate into kept record
    MERGED --> UNDONE: admin undoes (reason)
```

## Outbox event state (A-03)

Every business event is written to the tenant table `outbox_events` by `emit_event()` in the same
transaction as the change; a rolled-back change leaves no event. The worker (A-04) moves rows through:

```mermaid
stateDiagram-v2
    [*] --> pending: emit_event() + COMMIT
    pending --> processing: worker claims (FOR UPDATE SKIP LOCKED)
    processing --> done: handler succeeded
    processing --> pending: handler failed, attempts < N (available_at pushed back)
    processing --> processing: lease expired, another worker reclaims (attempts + 1)
    processing --> dead: handler failed, attempts = N (last_error kept)
```

Worker rules (A-04, `app/worker/`): a claim sets `attempts + 1` and a lease (`available_at = now() +
OUTBOX_LEASE_SECONDS`), so a crashed worker's events are picked up again after the lease. Results are
recorded only if the row is still `processing` with the same `attempts`, so a worker that lost its lease
cannot overwrite the new owner's result. Retry delay is `OUTBOX_BACKOFF_BASE_SECONDS · 2^(attempts−1)`,
capped at `OUTBOX_BACKOFF_MAX_SECONDS`; `dead` after `OUTBOX_MAX_ATTEMPTS`. Events with no registered
handler go straight to `done`.

Events emitted today (payload = IDs and non-sensitive fields only; names, phone numbers, e-mail,
Aadhaar and UHID are rejected by `emit_event()`):

| Event type | Aggregate | Emitted when |
| --- | --- | --- |
| `appointment.booked` | appointment | `POST /api/v1/appointments`; walk-in registration (A-09); hold confirmed (A-11), also by the patient online (HMS-R047) |
| `appointment.rescheduled` | appointment | `PATCH /api/v1/appointments/{id}/reschedule`; disruption reply, bulk reschedule or move (A-12); moved by the patient online or from the link in a message (HMS-R047) |
| `appointment.cancelled` | appointment | `PATCH /api/v1/appointments/{id}/cancel`; by the patient online or from the link (HMS-R047) |
| `appointment.checked_in` | appointment | `POST /api/v1/appointments/{id}/checkin`; `POST /api/v1/queue` with an `appointment_id` (A-10a); walk-in registration (A-09); consultation completion of a visit opened without check-in |
| `appointment.no_show` | appointment | `POST /api/v1/appointments/{id}/no-show` (`automatic=false`); worker job `appointment_no_show` (`automatic=true`) |
| `appointment.completed` | appointment | consultation completion (`complete_consultation`) |
| `appointment.held` | appointment | `POST /api/v1/appointments/holds` (A-11); `POST /api/public/v1/{slug}/me/appointments/holds` (HMS-R047) |
| `appointment.hold_expired` | appointment | worker job `appointment_hold_expiry` (A-11) |
| `schedule.disruption_created` | schedule_disruption | `POST /api/v1/schedule-disruptions` (A-12) |
| `schedule.disruption_cancelled` | schedule_disruption | `POST /api/v1/schedule-disruptions/{id}/undo` (A-12) |
| `appointment.no_show_reverted` | appointment | `POST /api/v1/appointments/{id}/revert-no-show` (A-10a) |
| `prepayment.return_requested` | appointment_prepayment | money paid while booking is to be returned through Razorpay (HMS-R047) |
| `visit.closed` | visit | `VisitWorkflowService.transition(..., CLOSED)` |
| `invoice.paid` | invoice | an invoice becomes fully `paid` by a payment (desk payment, Razorpay webhook or sync, pharmacy cash or Razorpay verify). Not emitted for ₹0 fee-waived invoices created already `paid`. |

The existing WebSocket broadcasts are unchanged; they remain best-effort UI notifications, not the system of record.

---

## Patient notification state (A-05)

`notifications.status` (one row per patient message; `channel` is the channel of the latest send):

```mermaid
stateDiagram-v2
    [*] --> queued: send_notification() + COMMIT
    queued --> sent: worker sends on WhatsApp, or on SMS (WhatsApp failed / not configured)
    queued --> failed: no channel could send (no template, no phone, provider error)
    sent --> delivered: MSG91 delivery report
    delivered --> read: MSG91 read report
    sent --> read: MSG91 read report
    sent --> failed: MSG91 failure report
    sent --> sent: WhatsApp undelivered at fallback_due_at → SMS sent once
    failed --> sent: WhatsApp failure report → SMS sent once
```

Rules: each channel is attempted at most once per notification (`whatsapp_attempted_at` / `sms_attempted_at` are
committed before the provider call); the only retry is an SMS the provider rejected before accepting it (outbox
backoff). A timeout is never retried. Reports never move a status backwards. Outbox events:
`notification.requested`, `notification.sms_fallback`, `notification.reply_received`.


### Referral (A-18)

```mermaid
stateDiagram-v2
    [*] --> BOOKED: internal referral (appointment booked in the same transaction)
    [*] --> REFERRED: external referral (letter PDF)
    BOOKED --> SEEN: receiving consultation completed
    BOOKED --> CANCELLED: referring doctor / admin, with reason
    REFERRED --> CANCELLED: referring doctor / admin, with reason
```

### Specialist opinion (A-64)

```mermaid
stateDiagram-v2
    [*] --> REQUESTED: visit's doctor asks a doctor or department
    REQUESTED --> ANSWERED: specialist signs an opinion, or asks to see the patient
    REQUESTED --> DECLINED: specialist, with reason
    REQUESTED --> CANCELLED: visit's doctor / admin, with reason
```

The visit stays `IN_CONSULTATION` with its own doctor, and cannot be completed while an opinion is `REQUESTED`, or
`ANSWERED` and unread. If the specialist asked to see the patient (`visit_needed`), that is a new visit, arranged at
reception after this one is closed. `billing_status` (`NONE`, `UNBILLED`, `BILLED`) is only for the report review fee.

### Medical certificate (A-27)

```mermaid
stateDiagram-v2
    [*] --> ISSUED: visit's doctor issues (MC-number)
    ISSUED --> CANCELLED: issuing doctor / admin, with reason (kept; PDF marked CANCELLED)
```

### Procedure consent form (A-27)

```mermaid
stateDiagram-v2
    [*] --> PENDING_SIGNATURE: visit's doctor creates (CF-number)
    PENDING_SIGNATURE --> SIGNED: signature on screen or scanned paper form
    PENDING_SIGNATURE --> CANCELLED: doctor / admin, with reason
    SIGNED --> CANCELLED: consent withdrawn, with reason (kept; PDF marked CANCELLED)
```

## Patient picture (A-59)

`PENDING` → `APPROVED` (doctor) → `RETIRED`. `PENDING` → `RETIRED` is allowed; nothing leaves `RETIRED`.
