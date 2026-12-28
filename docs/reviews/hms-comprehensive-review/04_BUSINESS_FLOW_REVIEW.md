# 04 Business flow review

Task numbers such as R001 mean HMS-R001 in the [backlog](07_PRIORITIZED_IMPLEMENTATION_BACKLOG.md).

**Score: 6.8 out of 10 from the running app.** The normal path from booking to a completed visit works. The weak points are ways around the path, and what happens after the doctor completes the visit.

## 1. How the score was made

| Criterion | Score | Evidence |
| --- | --- | --- |
| Visit cannot skip steps | 5.5 | Transitions are checked, but the wrong roles may trigger them |
| Walk-in and appointment entry | 8.5 | Both join the same flow; double submit is the gap |
| Capacity under simultaneous use | 9.0 | One seat, six requests, one success |
| Patient routing after the visit | 4.5 | States drift from the departments |
| Billing kept apart from clinical state | 7.5 | Backend is right; screen wording mixes them |
| Exceptions | 5.5 | Token cancel, partial stock and pre-vitals bypass |
| Records agree with each other | 5.0 | Token, visit, route and order can disagree |
| Completion | 8.5 | Completes once, with one route |
| **Average** | **6.8** | |

## 2. As it is now

```mermaid
flowchart TD
  A[Appointment] --> C[Check-in]
  W[Walk-in] --> T[Token, visit and bill]
  C --> T
  T --> N[Waiting for nurse]
  N --> V[Pre-vitals]
  V --> D[Waiting for doctor]
  D --> K[Consultation]
  K --> X[Completed, then closed]
  X --> R[Route steps created]
  R --> P[Pharmacy]
  R --> L[Lab]
  R --> B[Billing]
  P -. state not sent back .-> R
  L -. state not sent back .-> R
  B -. state not sent back .-> R
  T -. status route lets reception, nurse or billing close .-> X
  D -. token cancelled, visit stays .-> D
```

## 3. As it should be

```mermaid
flowchart TD
  A[Appointment] --> C[Check-in, two identifiers]
  W[Walk-in, one request key] --> T[Token, visit and bill]
  C --> T
  T --> N[Waiting for nurse]
  N --> V[Pre-vitals, set by department]
  N -->|urgent, with reason| D
  V --> D[Waiting for doctor, by priority]
  D --> K[Assigned doctor or audited cover]
  K --> X[Completion service only]
  X --> R[Route steps, patient told where to go]
  R <-->|same transaction| P[Pharmacy: full, part or outside]
  R <-->|same transaction| L[Lab: critical alert]
  R <-->|same transaction| B[Billing: dues list]
  P --> E[Journey finished]
  L --> E
  B --> E
  R --> M[Did not arrive: call list]
  M -->|comes late| R
```

## 4. Visit states

These match `backend/app/services/visit_workflow.py:60-69`.

```mermaid
stateDiagram-v2
  [*] --> REGISTERED
  REGISTERED --> WAITING_FOR_NURSE
  WAITING_FOR_NURSE --> IN_PRE_VITAL
  IN_PRE_VITAL --> WAITING_FOR_DOCTOR
  WAITING_FOR_DOCTOR --> IN_CONSULTATION
  IN_CONSULTATION --> CONSULTATION_COMPLETED
  CONSULTATION_COMPLETED --> CLOSED
  REGISTERED --> CANCELLED
  WAITING_FOR_NURSE --> CANCELLED
  IN_PRE_VITAL --> CANCELLED
  WAITING_FOR_DOCTOR --> CANCELLED
  IN_CONSULTATION --> CANCELLED
  CLOSED --> [*]
  CANCELLED --> [*]
```

**The order is right, the permission is wrong.** `PATCH /visits/{id}/status` lets five roles make any of these moves (`api/visits.py:38`, `:304`). A receptionist closed a visit that had no vitals and no doctor (R001).

| Move | Who should do it | Checked today |
| --- | --- | --- |
| To waiting for nurse | Reception, check-in | Role list only |
| To pre-vitals | Nurse of that department | Role list only on this route |
| To waiting for doctor | Vitals service | Vitals service checks; this route does not |
| To consultation | Assigned doctor | Not checked on this route |
| To completed and closed | Completion service | Service is safe; this route goes round it |
| To cancelled | Reception, with reason | No reason on this route |

## 5. Route step states (PF-1)

```mermaid
stateDiagram-v2
  [*] --> AWAITING_PATIENT
  AWAITING_PATIENT --> PRESENTED
  AWAITING_PATIENT --> NOT_PRESENTED: time limit passed
  NOT_PRESENTED --> PRESENTED_LATE
  PRESENTED --> IN_SERVICE
  PRESENTED_LATE --> IN_SERVICE
  IN_SERVICE --> COMPLETED
  AWAITING_PATIENT --> DECLINED
  AWAITING_PATIENT --> EXTERNAL_PURCHASE_CONFIRMED
  AWAITING_PATIENT --> CANCELLED
  COMPLETED --> [*]
```

DECLINED, external purchase and CANCELLED may also be recorded after the patient arrives. The states are sound and late arrival works. Three things are not consistent:

| Department event | Route step today | Should be | Task |
| --- | --- | --- | --- |
| Medicine dispensed and paid | Stays PRESENTED | COMPLETED | R007 |
| Lab result verified | Stays PRESENTED | COMPLETED | R007 |
| Bill paid | Stays AWAITING_PATIENT | COMPLETED | R007 |
| Route step completed by hand | Pharmacy order stays pending | Not allowed by hand | R007 |
| Lab order processed before arrival | Allowed | Hospital decision BD-05 | R018 |
| Step expired | Leaves the list, found only by Visit ID | "Did not arrive" list with search | R008 |

## 6. Rules that hold

- Doctor cannot start before pre-vitals are complete (400).
- Missing or impossible vitals are refused.
- Five completions at the same moment give one success, one note version and one route.
- Completed notes change only by an amendment with a reason, and earlier text is kept.
- Paying or not paying does not change the clinical state. That is right.
- Billing twice for the same dispensing returns the same bill.
- Six payments at once give one success. Overpayment is refused.
- A follow-up inside the free period gives a zero-value bill.

## 7. Rules that do not hold

| Rule in the project documents | What happens | Severity | Task |
| --- | --- | --- | --- |
| Visit states change only through controlled operations | Five roles can set any next state | Critical | R001 |
| Completed clinical records are not silently overwritten | Prescription can be replaced after closure | Critical | R002 |
| Doctors act only on authorised patients | Another doctor can start, edit, amend and prescribe | Critical | R003 |
| Any pre-vitals bypass is audited | There is no bypass | High | R045 |
| Dispensing moves stock | One route sets "dispensed" without stock | Critical | R006 |
| One token stands for one visit | Cancel and doctor change update only one side | High | R011 |

## 8. Exceptions

| Exception | Today | Needed |
| --- | --- | --- |
| Doctor unavailable | Slots refused; disruption tool moves bookings | Rehearse in UAT |
| No nurse rostered | A nurse with no department sees an empty list (read from source, not run) | Say why, and alert the admin |
| Patient leaves before the doctor | Token cancels, visit stays | R011 |
| Medicine short | Whole order blocked on screen | R013 |
| Sample rejected | Works by API; no reason, no button | R018 |
| Critical result | No alert | R017 |
| Patient comes late | Works, but only by Visit ID | R008 |
| Refund | Works by API; no screen | R042 |
| Payment not confirmed by the provider | Repeat callbacks handled once in the browser suite | Rehearse with a live test account |

## 9. Old names in the code

| Item | What it is | Action |
| --- | --- | --- |
| `prescription_done`, `dispatched_*`, `billing_pending` in `visit_workflow.py:31-45` | Compatibility for old rows. They map to CONSULTATION_COMPLETED | Keep until a data check finds none |
| `POST /visits/{id}/dispatch` (`visits.py:401`) | Deprecated API | Remove after the UI goes (R031) |
| Dispatch Queue in `NurseVitalsPage.tsx:658-760` | Obsolete screen, always empty | Remove (R031) |
| Nurse "Close Visit" (`NurseVitalsPage.tsx:751`) | Obsolete screen on top of a real defect | Remove, with R001 |
| `resulted` in `admin.py:182` | Real defect: old lab status gives a wrong count | Fix (R028) |
| `vitals_recorded` in `ConsultationPage.tsx:222` | Real defect: rejected by the API | Fix (R021) |
| "Visit closed. Patient discharge complete." in `BillingPage.tsx:193` | Wrong wording: payment does not close a visit | Fix (R009) |

## 10. Who owns what

| Area | Owns | Must not change |
| --- | --- | --- |
| Reception | Patient, booking, token | Vitals, notes, closing a visit |
| Nurse | Vitals, procedures done | Prescription, closing a visit |
| Doctor | Notes, diagnosis, prescription, completion | Payment |
| Pharmacy | Dispensing, stock | Prescription wording |
| Lab | Sample, result, verification | Diagnosis |
| Billing | Bill, payment, refund | Clinical state |
