# 07 Prioritised implementation backlog

70 tasks: 68 from the review, HMS-R069 added on 29 Dec 2026 and HMS-R070 on 1 Jan 2027, both at the hospital's request. As written on 27 Dec: **None has been started, and none should start without your approval.** This list adds to `docs/IMPLEMENTATION_BACKLOG.md`. Where a task exists there, its ID is named and that task's text still applies.

Priority: P0 must be fixed before the stage it blocks, P1 next, P2 useful, P3 later. "Pilot" tasks come before a controlled pilot. "Cutover" tasks come before MocDoc is switched off for OPD. Effort is in developer days including tests and review. It is my estimate from the size of the change, not a measured speed.

## Overview

| ID | Task | Release | Before | Priority | Severity | Days |
| --- | --- | --- | --- | --- | --- | --- |
| [HMS-R001](#hms-r001) | Stop staff moving a visit through its states by hand | 1 | Pilot | P0 | Critical | 2 to 3 |
| [HMS-R002](#hms-r002) | Lock the prescription once the consultation is completed | 1 | Pilot | P0 | Critical | 4 to 6 |
| [HMS-R003](#hms-r003) | Only the assigned doctor may write to a consultation or prescription | 1 | Pilot | P0 | Critical | 2 to 4 |
| [HMS-R004](#hms-r004) | Limit every worklist by date, status and page | 1 | Pilot | P0 | Critical | 6 to 9 |
| [HMS-R005](#hms-r005) | Meet the 50-user load target | 1 | Pilot | P1 | High | 3 to 5 |
| [HMS-R006](#hms-r006) | Remove the shortcut that marks medicine as dispensed | 1 | Pilot | P0 | Critical | 1 to 2 |
| [HMS-R007](#hms-r007) | Keep patient routing in step with pharmacy, lab and billing | 1 | Pilot | P0 | High | 4 to 6 |
| [HMS-R008](#hms-r008) | Make the routing screen usable by patients' names | 1 | Pilot | P1 | High | 3 to 5 |
| [HMS-R009](#hms-r009) | Give billing a worklist and search | 1 | Pilot | P0 | High | 4 to 6 |
| [HMS-R010](#hms-r010) | Show failures instead of empty lists or silence | 1 | Pilot | P0 | High | 4 to 6 |
| [HMS-R011](#hms-r011) | Make cancelling or editing a token update the visit | 1 | Pilot | P0 | High | 3 to 5 |
| [HMS-R012](#hms-r012) | Stop double submission creating two walk-in visits | 1 | Pilot | P1 | High | 2 to 3 |
| [HMS-R013](#hms-r013) | Let pharmacists give what is in stock | 1 | Pilot | P0 | High | 5 to 7 |
| [HMS-R014](#hms-r014) | Print batch, expiry and maker on the pharmacy bill | 1 | Pilot | P0 | High | 2 to 3 |
| [HMS-R015](#hms-r015) | Release stock held for unfinished orders | 1 | Cutover | P1 | High | 1 to 2 |
| [HMS-R016](#hms-r016) | Make lab report upload work, inside the hospital | 1 | Pilot | P0 | High | 2 to 4 |
| [HMS-R017](#hms-r017) | Flag critical lab results and alert the doctor | 1 | Pilot | P0 | Critical | 5 to 8 |
| [HMS-R018](#hms-r018) | Complete the sample and verification steps | 1 | Cutover | P1 | High | 4 to 6 |
| [HMS-R019](#hms-r019) | Back up patient documents and prove a restore | 1 | Pilot | P0 | Critical | 3 to 5 |
| [HMS-R020](#hms-r020) | Honour every priority offered at the token desk | 1 | Pilot | P1 | High | 1 to 2 |
| [HMS-R021](#hms-r021) | Fix three broken calls | 1 | Pilot | P1 | Medium | 1 to 2 |
| [HMS-R022](#hms-r022) | Let store managers choose medicines on a purchase order | 1 | Pilot | P1 | High | 1 |
| [HMS-R023](#hms-r023) | Say honestly whether an SMS was sent | 1 | Pilot | P1 | High | 2 to 4 |
| [HMS-R024](#hms-r024) | Keep unsaved medicines when leaving the prescription page | 1 | Pilot | P1 | High | 2 to 3 |
| [HMS-R025](#hms-r025) | Do not lock out the hospital behind one internet address | 1 | Pilot | P1 | High | 1 |
| [HMS-R026](#hms-r026) | Upgrade libraries with known security advisories | 1 | Cutover | P1 | High | 2 to 4 |
| [HMS-R027](#hms-r027) | Add error tracking and alerts | 1 | Pilot | P1 | High | 3 to 5 |
| [HMS-R028](#hms-r028) | Count by the hospital day and use current lab states | 1 | Cutover | P1 | Medium | 2 to 3 |
| [HMS-R029](#hms-r029) | Check a new hospital is fully set up before go-live | 1 | Pilot | P1 | High | 3 to 4 |
| [HMS-R030](#hms-r030) | Import MocDoc data | 1 | Cutover | P0 | Critical | 8 to 12 |
| [HMS-R031](#hms-r031) | Remove the old nurse dispatch panel and legacy status queries | 2 | - | P2 | Medium | 2 to 3 |
| [HMS-R032](#hms-r032) | Make lists work on tablets and phones | 2 | - | P1 | High | 4 to 6 |
| [HMS-R033](#hms-r033) | Fix contrast and missing labels | 2 | - | P2 | Medium | 3 to 4 |
| [HMS-R034](#hms-r034) | Show who the patient is on every card and header | 2 | - | P1 | High | 3 to 5 |
| [HMS-R035](#hms-r035) | Put the doctor's notes first | 2 | - | P1 | High | 8 to 12 |
| [HMS-R036](#hms-r036) | Speed up and protect registration | 2 | - | P1 | High | 3 to 4 |
| [HMS-R037](#hms-r037) | Set required vitals by department | 2 | - | P1 | High | 4 to 6 |
| [HMS-R038](#hms-r038) | Give each role its own home page | 2 | - | P2 | Medium | 3 to 4 |
| [HMS-R039](#hms-r039) | Build a small shared set of screen parts | 2 | - | P2 | Medium | 6 to 9 |
| [HMS-R040](#hms-r040) | Clean up duplicate and dead links | 2 | - | P3 | Low | 1 |
| [HMS-R041](#hms-r041) | Load screens faster | 2 | - | P3 | Low | 1 to 2 |
| [HMS-R069](#hms-r069) | Let one login hold several roles | 2 | - | P1 | High | 6 to 10 |
| [HMS-R042](#hms-r042) | Finish the money screens | 3 | Cutover | P0 | High | 8 to 12 |
| [HMS-R043](#hms-r043) | Manage tariffs on screen and bill from them | 3 | Cutover | P0 | High | 5 to 8 |
| [HMS-R044](#hms-r044) | Send each department's money to its own account | 3 | - | P1 | High | 8 to 12 |
| [HMS-R045](#hms-r045) | Add an authorised way to skip pre-vitals | 3 | - | P1 | High | 2 to 4 |
| [HMS-R046](#hms-r046) | Let managers read the audit log | 3 | - | P2 | Medium | 4 to 6 |
| [HMS-R047](#hms-r047) | Open online booking | 3 | - | P1 | High | 12 to 18 |
| [HMS-R070](#hms-r070) | Take payment for lab tests before the lab starts | 3 | - | P1 | High | 3 to 4 |
| [HMS-R048](#hms-r048) | Add self check-in | 3 | - | P3 | Low | 6 to 9 |
| [HMS-R049](#hms-r049) | Prove reminders and collect feedback | 3 | Cutover | P1 | High | 4 to 6 |
| [HMS-R050](#hms-r050) | Issue proper lab reports and sample labels | 3 | Cutover | P0 | High | 7 to 10 |
| [HMS-R051](#hms-r051) | Set waiting time by department | 3 | - | P2 | Medium | 2 to 3 |
| [HMS-R052](#hms-r052) | Insurance, TPA and corporate credit | 3 | - | P1 | High | 20 to 30 |
| [HMS-R053](#hms-r053) | Packages, doctor share, Tally and pharmacy barcodes | 3 | - | P2 | Medium | 20 to 30 |
| [HMS-R054](#hms-r054) | Connect to ABDM | 3 | - | P2 | Medium | 15 to 25 |
| [HMS-R055](#hms-r055) | Harden the browser session | 3 | - | P2 | Medium | 3 to 5 |
| [HMS-R056](#hms-r056) | Finish stock control screens | 3 | - | P2 | Medium | 6 to 9 |
| [HMS-R057](#hms-r057) | Bring the plans up to date | 3 | - | P3 | Low | 1 |
| [HMS-R058](#hms-r058) | Emergency department first version | 4 | - | P1 | High | 35 to 50 |
| [HMS-R059](#hms-r059) | Admission, beds, nursing and discharge | 4 | - | P1 | High | 80 to 120 |
| [HMS-R060](#hms-r060) | Operating theatre | 4 | - | P2 | High | 35 to 50 |
| [HMS-R061](#hms-r061) | Intensive care | 4 | - | P2 | High | 40 to 60 |
| [HMS-R062](#hms-r062) | Radiology orders and image links | 4 | - | P2 | Medium | 30 to 45 |
| [HMS-R063](#hms-r063) | Ward medicines and store requests | 4 | - | P2 | Medium | 20 to 30 |
| [HMS-R064](#hms-r064) | Home service | 4 | - | P2 | Medium | 60 to 90 |
| [HMS-R065](#hms-r065) | Connect lab machines and other systems | 5 | - | P2 | Medium | 30 to 50 |
| [HMS-R066](#hms-r066) | AI help for doctors | 5 | - | P3 | Low | 20 to 35 |
| [HMS-R067](#hms-r067) | CRM link | 5 | - | P3 | Low | 6 to 10 |
| [HMS-R068](#hms-r068) | Staff and patient movement tracking | 5 | - | P3 | Low | 40 to 80 |

## Release 1: Critical OPD stabilisation

30 tasks, 86 to 136 developer days.

### HMS-R001

**Stop staff moving a visit through its states by hand**

| Field | Detail |
| --- | --- |
| Existing backlog ID | None (noted in A-62 memory, not in backlog) |
| Module | OPD workflow |
| Finding | Reception, nurse, billing and admin can PATCH a visit through every state to CLOSED with no vitals, consultation, prescription or route. |
| Evidence | `backend/app/api/v1/visits.py:38` (role list), `visits.py:304-350`. Run: a receptionist took a new visit to CLOSED with 6 calls. |
| Business impact | A patient can disappear from the doctor queue as "seen". Reports count consultations that never happened. |
| Priority | P0 |
| Severity | Critical |
| Proposed solution | Allow only named operations (call to nurse, start pre-vitals, start consultation) per role. Refuse CONSULTATION_COMPLETED and CLOSED here; only the completion service may set them. Record the real role in the audit row, not RECEPTION. |
| Affected components | visits.py, visit_workflow.py, frontend visitService and callers |
| Dependencies | None |
| Estimated effort | 2 to 3 developer days |
| Acceptance criteria | Each role gets 403 for a transition it does not own; CLOSED and CONSULTATION_COMPLETED are refused on this route for every role; nurse call-in and doctor call-in still work. |
| Regression tests | Role by transition matrix; full OPD chain; existing Playwright release-a-chain |
| Risks | A screen may depend on a transition that is removed; search callers first |
| Rollback | Revert the PR; no schema change |
| Business approval required | No |
| Status | Done, merged 28 Dec |

### HMS-R002

**Lock the prescription once the consultation is completed**

| Field | Detail |
| --- | --- |
| Existing backlog ID | A-47 (covers notes, not prescriptions) |
| Module | Prescription |
| Finding | A finalised prescription on a CLOSED visit can be replaced with no reason, version or warning. |
| Evidence | `backend/app/api/v1/prescriptions.py:274` (POST overwrites) and `:363-411` (PATCH). Run: Paracip x10 became Dolo x5 on a closed visit; status stayed "finalized". |
| Business impact | The record can differ from what the patient was given. Clinical and legal risk. |
| Priority | P0 |
| Severity | Critical |
| Proposed solution | Reject changes after completion unless they are an amendment with a reason. Keep every version, as consultation notes do. If dispensing has started, tell the pharmacy and block changes to dispensed lines. |
| Affected components | prescriptions.py, new prescription_versions table, consultation_versions.py pattern, PrescriptionPage, pharmacy_dispensing.py |
| Dependencies | HMS-R003 |
| Estimated effort | 4 to 6 developer days |
| Acceptance criteria | POST and PATCH after completion return 409; amendment without reason 422; amendment stores the old version and shows it; dispensed lines cannot change. |
| Regression tests | Immutability, version history, amendment while dispensing, concurrent amend |
| Risks | Needs one additive migration; pharmacy must read the current version |
| Rollback | Downgrade drops the new table only; API flag to reopen editing is not advised |
| Business approval required | Yes, BD-02 |
| Status | Done, merged 28 Dec |

### HMS-R003

**Only the assigned doctor may write to a consultation or prescription**

| Field | Detail |
| --- | --- |
| Existing backlog ID | Noted as a follow-up to A-61/A-46, no task ID |
| Module | Clinical access |
| Finding | Another doctor can start, edit, amend and prescribe on a visit that is not theirs. |
| Evidence | `backend/app/api/v1/consultations.py:193-235`, `prescriptions.py:363`, `visits.py:304`. POST consultation already returns 403. Run: all three writes by the wrong doctor succeeded. |
| Business impact | Notes or medicines can be recorded under the wrong doctor. |
| Priority | P0 |
| Severity | Critical |
| Proposed solution | Use the existing `authorized_clinical_visit` helper on every clinical write. Add an audited cover/hand-over action so a colleague can take a visit legitimately. |
| Affected components | consultations.py, prescriptions.py, visits.py, services/clinical_visit_access.py |
| Dependencies | None |
| Estimated effort | 2 to 4 developer days |
| Acceptance criteria | Wrong doctor gets 403 on start, save, amend and prescribe; after an audited hand-over the new doctor can work. |
| Regression tests | Role and ownership matrix; hand-over; hospital admin behaviour |
| Risks | Doctors who informally cover each other are blocked until hand-over exists; ship both together |
| Rollback | Revert the PR |
| Business approval required | Yes, BD-01 |
| Status | Done, merged 28 Dec |

### HMS-R004

**Limit every worklist by date, status and page**

| Field | Detail |
| --- | --- |
| Existing backlog ID | None |
| Module | Performance |
| Finding | Main lists return all rows ever created and are polled every 30 seconds. |
| Evidence | `visits.py:125-246`, `pharmacy.py:1019`, `lab.py:129`, `billing.py:154`. Measured: pharmacy 50.1 s and 48.9 MB at 30,000 orders; closed visits 31.2 s at 9,000, HTTP 500 at 30,000 (more than 32,767 query arguments). |
| Business impact | At an assumed 300 OPD visits a day the nurse page takes about 10 s after 10 days and fails for good after about 55 days. |
| Priority | P0 |
| Severity | Critical |
| Proposed solution | Default lists to today plus still-open work. Add date, status, page and page-size parameters with a hard maximum. Replace per-row lookups with joins. Remove "all closed visits" from the nurse and doctor pages. |
| Affected components | visits.py, pharmacy.py, lab.py, billing.py, four pages and their services; additive indexes |
| Dependencies | None |
| Estimated effort | 6 to 9 developer days |
| Acceptance criteria | With 30,000 visits, 30,000 pharmacy orders and 10,000 lab orders each list answers under 500 ms p95 and under 300 KB; no list is unlimited. |
| Regression tests | Volume test on PostgreSQL; open orders from earlier days still shown; paging |
| Risks | Hiding older open work; the "still open" rule must be tested |
| Rollback | Revert the PR; indexes are harmless |
| Business approval required | No |
| Status | Done, merged 28 Dec |

### HMS-R005

**Meet the 50-user load target**

| Field | Detail |
| --- | --- |
| Existing backlog ID | A-23 (go-live checks, no load target) |
| Module | Performance |
| Finding | At 50 users on day-one data p95 was 7.0 s, mostly from list endpoints. |
| Evidence | Load run in 05, section 4. One API process in a shared 4-core container. |
| Business impact | Slow screens at peak OPD time. |
| Priority | P1 |
| Severity | High |
| Proposed solution | After R004, re-measure on the staging server with two workers. Tune the pool, cut repeated calls (queue page about 20, nurse 14, doctor 13), combine page data into one call. |
| Affected components | queue.py, visits.py, db session settings, QueuePage PaymentCell |
| Dependencies | HMS-R004 |
| Estimated effort | 3 to 5 developer days |
| Acceptance criteria | 50 users for 30 minutes: p95 under 800 ms for reads and 1.5 s for writes, no 5xx, no timeouts. |
| Regression tests | Scripted load run kept in the repo |
| Risks | Results depend on server hardware |
| Rollback | Configuration can be reverted |
| Business approval required | No |
| Status | Done, merged 28 Dec; repeat the run on the staging server |

### HMS-R006

**Remove the shortcut that marks medicine as dispensed**

| Field | Detail |
| --- | --- |
| Existing backlog ID | Noted in earlier review, no ID |
| Module | Pharmacy |
| Finding | PATCH status "dispensed" completes an order with no stock movement, batch or bill. |
| Evidence | `backend/app/api/v1/pharmacy.py:1079-1103`. Confirmed in the run. |
| Business impact | Stock and money do not match medicines given out. |
| Priority | P0 |
| Severity | Critical |
| Proposed solution | Refuse "dispensed" and "partially dispensed" on this route. Only the dispensing service may set them. |
| Affected components | pharmacy.py, pharmacyService.ts |
| Dependencies | None |
| Estimated effort | 1 to 2 developer days |
| Acceptance criteria | Route returns 409 for dispensed; normal dispensing still completes the order. |
| Regression tests | Status matrix; stock ledger reconciles |
| Risks | Hidden caller; search first |
| Rollback | Revert the PR |
| Business approval required | No |
| Status | Done, merged 28 Dec |

### HMS-R007

**Keep patient routing in step with pharmacy, lab and billing**

| Field | Detail |
| --- | --- |
| Existing backlog ID | PF-1, A-42 (related) |
| Module | Patient routing |
| Finding | A pharmacy step stays PRESENTED after the medicine is dispensed and paid. Lab stays PRESENTED after verification. Billing stays AWAITING. Completing a route step leaves the pharmacy order open. |
| Evidence | `services/patient_routing.py:74-95` and `:205-225`; no call from pharmacy_dispensing.py, lab.py or invoice_payments.py. Confirmed for all three. |
| Business impact | Reception sees patients as waiting who have left. Not-presented figures are wrong. |
| Priority | P0 |
| Severity | High |
| Proposed solution | The owning module drives the step: start of dispensing sets IN_SERVICE, dispensed sets COMPLETED, and so on. Remove manual "complete" for steps with an owning order. |
| Affected components | patient_routing.py, pharmacy_dispensing.py, lab.py, invoice_payments.py |
| Dependencies | HMS-R006 |
| Estimated effort | 4 to 6 developer days |
| Acceptance criteria | Each department action moves the step in the same transaction; no step can be COMPLETED while its order is open; expired step reopens as PRESENTED_LATE. |
| Regression tests | Each destination, partial dispensing, rejection, expiry race, retry |
| Risks | Extra locking between modules; fix lock order |
| Rollback | Revert the PR; steps remain readable |
| Business approval required | Yes, BD-05 |
| Status | Done, merged 28 Dec |

### HMS-R008

**Make the routing screen usable by patients' names**

| Field | Detail |
| --- | --- |
| Existing backlog ID | None |
| Module | Patient routing |
| Finding | The screen shows "PF-1" and visit UUIDs, never a patient name. Department staff see zero waiting. Doctors get 403. Buttons offered to reception return 403. Not-presented patients can only be found by raw Visit ID. |
| Evidence | `frontend/src/features/routing/PatientRoutingPage.tsx:66-92`; `backend/app/api/v1/routing.py:47-62`. |
| Business impact | Staff cannot use the feature, so late patients are lost. |
| Priority | P1 |
| Severity | High |
| Proposed solution | Return patient name, UHID, token and doctor. Search by name, phone, UHID or token. Tabs: Waiting, Arrived, Not arrived. Let departments see patients still on their way. Show only buttons the role may use. |
| Affected components | routing.py, PatientRoutingPage.tsx, navConfig.ts |
| Dependencies | HMS-R007 |
| Estimated effort | 3 to 5 developer days |
| Acceptance criteria | A pharmacist finds a late patient by phone and reopens the step in 3 clicks or fewer; no UUID on screen. |
| Regression tests | Role views, search, permission-aware buttons, Playwright |
| Risks | Showing names to more roles; keep to roles that serve the patient |
| Rollback | Revert the PR |
| Business approval required | No |
| Status | Done, merged 29 Dec |

### HMS-R009

**Give billing a worklist and search**

| Field | Detail |
| --- | --- |
| Existing backlog ID | A-14 (statement exists without screen) |
| Module | Billing |
| Finding | Billing officers land on an empty page titled Command Center. Billing says "Search for an active visit" but has no search box or dues list. |
| Evidence | `frontend/src/App.tsx:82`; `features/billing/BillingPage.tsx:146`; screenshots 23 and 24. |
| Business impact | A cashier cannot find a patient without help from reception. |
| Priority | P0 |
| Severity | High |
| Proposed solution | Billing home with today's dues, search by name, phone, UHID, token or bill number, and filters for unpaid, part-paid and paid. Hide the Insurance button until claims exist (R052). |
| Affected components | BillingPage.tsx, DashboardPage route, billing.py list |
| Dependencies | HMS-R004 |
| Estimated effort | 4 to 6 developer days |
| Acceptance criteria | A billing officer finds any of today's patients in 2 actions; unpaid total equals the day-end report. |
| Regression tests | Search, role landing, totals, paging |
| Risks | None significant |
| Rollback | Revert the PR |
| Business approval required | Yes, BD-06 |
| Status | Done, merged 29 Dec |

### HMS-R010

**Show failures instead of empty lists or silence**

| Field | Detail |
| --- | --- |
| Existing backlog ID | A-62/A-63 fixed notes only |
| Module | All screens |
| Finding | When the API is down pharmacy says "No pending pharmacy orders", lab "0 active", doctor "No patients waiting". A payment refused because no cash shift is open shows nothing. Offline saving shows only "Saving…". |
| Evidence | `features/lab/LabPage.tsx:42`, `PharmacyPage.tsx`, `ConsultationPage.tsx`, `BillingPage.tsx`; screenshots 18, 21 and 26. |
| Business impact | Staff believe there is no work, or that a payment was taken. |
| Priority | P0 |
| Severity | High |
| Proposed solution | One shared list wrapper with loading, empty, error-with-retry and stale-data states. Show server messages on every write. Offer "Open cash shift" from the payment error. Add a connection-lost banner. |
| Affected components | Shared components, all worklist pages, api client |
| Dependencies | None |
| Estimated effort | 4 to 6 developer days |
| Acceptance criteria | With the API stopped, every worklist shows an error and retry, never an empty message; a refused payment shows the reason. |
| Regression tests | Component tests per page; Playwright with blocked API |
| Risks | Too many messages; one per page |
| Rollback | Revert the PR |
| Business approval required | No |
| Status | Done, merged 29 Dec |

### HMS-R011

**Make cancelling or editing a token update the visit**

| Field | Detail |
| --- | --- |
| Existing backlog ID | A-10, PR 83 (related) |
| Module | Reception |
| Finding | Cancelling a token when the patient waits for the doctor leaves the visit in the doctor queue and the bill paid. Changing the doctor on a token changes only the token. |
| Evidence | `backend/app/api/v1/queue.py:409-541`. Confirmed in the run. |
| Business impact | The doctor waits for a patient who left; the wrong doctor sees the patient. |
| Priority | P0 |
| Severity | High |
| Proposed solution | Allow cancel up to WAITING_FOR_DOCTOR and cancel visit, appointment and bill together, or refuse with a clear message. On doctor change, move the visit, fee and queue together. Return a refund-due notice. |
| Affected components | queue.py, visit_workflow.py, appointment_lifecycle.py, invoice_lines.py |
| Dependencies | HMS-R001 |
| Estimated effort | 3 to 5 developer days |
| Acceptance criteria | After cancel no open visit remains; after doctor change the visit is only in the new doctor queue and the fee is right. |
| Regression tests | Cancel from each state; paid and unpaid; change of doctor with a different fee; two tokens on one day |
| Risks | Refund rule needs a decision |
| Rollback | Revert the PR |
| Business approval required | Yes, BD-07 |
| Status | Done, merged 29 Dec |

### HMS-R012

**Stop double submission creating two walk-in visits**

| Field | Detail |
| --- | --- |
| Existing backlog ID | A-09 (capacity only) |
| Module | Reception |
| Finding | Submitting the same walk-in twice gives two tokens, visits and bills. |
| Evidence | `services/walkin_booking.py`, `queue.py:66`. Confirmed in the run. |
| Business impact | Double billing and a phantom patient in the queue. |
| Priority | P1 |
| Severity | High |
| Proposed solution | Accept an idempotency key from the screen and refuse a second open visit for the same patient, doctor and day unless staff confirm with a reason. |
| Affected components | queue.py, walkin_booking.py, QueuePage.tsx |
| Dependencies | None |
| Estimated effort | 2 to 3 developer days |
| Acceptance criteria | Same key returns the first token; second open visit needs confirmation; two real visits on one day remain possible. |
| Regression tests | Concurrent identical submissions on PostgreSQL |
| Risks | Blocking a true second visit; the override covers it |
| Rollback | Revert the PR |
| Business approval required | No |
| Status | Done, merged 29 Dec |

### HMS-R013

**Let pharmacists give what is in stock**

| Field | Detail |
| --- | --- |
| Existing backlog ID | Noted in earlier review, no ID; API from P28 |
| Module | Pharmacy |
| Finding | One out-of-stock medicine blocks the whole order on screen, although the API supports part-filling and outside purchase. |
| Evidence | `features/pharmacy/PharmacyDispenseModal.tsx:66` always sends partial=false; API `pharmacy.py:1488` and `:1229`; screenshot 20. |
| Business impact | Patients leave with nothing, or staff work outside the system. |
| Priority | P0 |
| Severity | High |
| Proposed solution | Rebuild the dispensing window: per line show quantity prescribed, stock, batch, expiry, price, quantity to give, and outside purchase. Offer substitution where allowed. Remove the stray empty table in the header. |
| Affected components | PharmacyDispenseModal.tsx, pharmacyService.ts |
| Dependencies | HMS-R006 |
| Estimated effort | 5 to 7 developer days |
| Acceptance criteria | With one of two medicines out of stock the other is dispensed and billed, the first is marked outside or pending, and the order shows part-dispensed. |
| Regression tests | Short stock, zero stock, outside purchase, later completion, bill total |
| Risks | Part-filled controlled drugs have extra rules; keep them blocked |
| Rollback | Revert the PR |
| Business approval required | Yes, BD-08 |
| Status | Done, merged 29 Dec |

### HMS-R014

**Print batch, expiry and maker on the pharmacy bill**

| Field | Detail |
| --- | --- |
| Existing backlog ID | A-14, A-19 (related) |
| Module | Pharmacy billing |
| Finding | Bill lines have blank batch, expiry and manufacturer although stock was allocated by batch. |
| Evidence | `PharmacyDispenseModal.tsx:87` sends blanks; `services/invoice_lines.py:277` stores what is sent. |
| Business impact | The bill may not meet drug-sale record rules; recalls are harder to trace from the bill. |
| Priority | P0 |
| Severity | High |
| Proposed solution | Fill the three fields on the server from the batch allocation. One line per batch when split. Ignore client values. |
| Affected components | invoice_lines.py, pharmacy_dispensing.py, invoice PDF |
| Dependencies | None |
| Estimated effort | 2 to 3 developer days |
| Acceptance criteria | Every dispensed line on the bill and PDF carries batch, expiry and manufacturer matching the stock ledger. |
| Regression tests | Single batch, split batch, reprint, return |
| Risks | Old bills stay blank; do not rewrite them |
| Rollback | Revert the PR |
| Business approval required | Yes, BD-09 |
| Status | Done, merged 29 Dec |

### HMS-R015

**Release stock held for unfinished orders**

| Field | Detail |
| --- | --- |
| Existing backlog ID | Noted in earlier review, no ID |
| Module | Pharmacy |
| Finding | The function that releases expired holds is never called. |
| Evidence | `services/pharmacy_dispensing.py:524`; no caller in backend/app. |
| Business impact | Medicine on the shelf appears unavailable. |
| Priority | P1 |
| Severity | High |
| Proposed solution | Run it from the worker for every hospital every few minutes; show the hold time on the order. |
| Affected components | app/worker.py, pharmacy_dispensing.py |
| Dependencies | None |
| Estimated effort | 1 to 2 developer days |
| Acceptance criteria | A hold older than the limit is released and the order returns to pending; a paid order is never released. |
| Regression tests | Expiry, race with payment, many hospitals |
| Risks | Release during payment; lock the dispense row |
| Rollback | Turn off the job |
| Business approval required | Yes, BD-08 |
| Status | Done, merged 29 Dec |

### HMS-R016

**Make lab report upload work, inside the hospital**

| Field | Detail |
| --- | --- |
| Existing backlog ID | GO_LIVE_RUNBOOK item on Cloudinary |
| Module | Laboratory |
| Finding | Uploading a report always fails with a 500. If configured, it would send files named with patient details to an outside service. |
| Evidence | `backend/app/api/v1/lab.py:431-460`: `settings.CLOUDINARY_CLOUD_NAME` does not exist in Settings. |
| Business impact | No report files can be attached. Latent privacy risk. |
| Priority | P0 |
| Severity | High |
| Proposed solution | Store files through the existing document storage with a signed, expiring link. Remove the outside service. |
| Affected components | lab.py, services/document_storage.py, document_links.py, LabPage.tsx |
| Dependencies | HMS-R019 |
| Estimated effort | 2 to 4 developer days |
| Acceptance criteria | PDF and image upload, view and replace work; wrong type or size refused; another hospital gets 404. |
| Regression tests | Upload, type and size limits, access by role and tenant |
| Risks | Disk growth; monitor |
| Rollback | Revert the PR |
| Business approval required | No |
| Status | Done, merged 29 Dec 2026 |

### HMS-R017

**Flag critical lab results and alert the doctor**

| Field | Detail |
| --- | --- |
| Existing backlog ID | None |
| Module | Laboratory |
| Finding | Hb 3.1 (range 12 to 16) was saved and verified with no warning. The API has a critical flag, but only if staff fill it in, and the screen does not. |
| Evidence | `backend/app/api/v1/lab.py:246-297`, `:556-559`; `LabPage.tsx`. |
| Business impact | A life-threatening result can go unnoticed. |
| Priority | P0 |
| Severity | Critical |
| Proposed solution | Compare each value with range and critical limits on the server. Require confirmation, alert the doctor on screen, record who was told and when, and escalate if not acknowledged. |
| Affected components | lab.py, lab test master, clinical_alerts.py, ConsultationPage, LabResultsPage |
| Dependencies | None |
| Estimated effort | 5 to 8 developer days |
| Acceptance criteria | A value beyond the critical limit cannot be verified without confirmation; the doctor sees an alert at once; acknowledgement is recorded. |
| Regression tests | Numeric and text results, age and sex ranges, missing range, doctor offline |
| Risks | Wrong limits cause alarm fatigue; lab head must sign them off |
| Rollback | Hospital setting to turn alerts off |
| Business approval required | Yes, BD-03 |
| Status | Done, merged 28 Dec; the lab head must enter the limits |

### HMS-R018

**Complete the sample and verification steps**

| Field | Detail |
| --- | --- |
| Existing backlog ID | None |
| Module | Laboratory |
| Finding | Rejecting a sample needs no reason. The screen has no recollect action. The same person may enter and verify. Orders can be processed before the patient presents. |
| Evidence | `lab.py:210-245`, `:298-366`; `LabPage.tsx:78`. Recollection works by API. |
| Business impact | Weak quality control; hard to explain a wrong result. |
| Priority | P1 |
| Severity | High |
| Proposed solution | Require a rejection reason, add recollect, sample ID and time, and a hospital setting for second-person verification. Show arrival status on the card. |
| Affected components | lab.py, LabPage.tsx, hospital_settings |
| Dependencies | HMS-R017 |
| Estimated effort | 4 to 6 developer days |
| Acceptance criteria | Reject without reason is refused; recollect creates a linked sample; with the setting on, self-verification returns 403. |
| Regression tests | Reject, recollect, verify by role |
| Risks | A small lab may have one technician on night duty; make it a setting |
| Rollback | Setting off |
| Business approval required | Yes, BD-04 |
| Status | Done, merged 29 Dec 2026; second-person verification is off until the hospital turns it on |

### HMS-R019

**Back up patient documents and prove a restore**

| Field | Detail |
| --- | --- |
| Existing backlog ID | A-23, runbook restore test |
| Module | Operations |
| Finding | The nightly backup covers PostgreSQL only. Uploaded and generated files sit on one disk, unencrypted. |
| Evidence | `infra/backup/hms-backup.sh:35`; `services/document_storage.py:47-61`. |
| Business impact | A disk failure loses signed documents for good. Up to 24 hours of data can be lost. |
| Priority | P0 |
| Severity | Critical |
| Proposed solution | Add the uploads folder to the backup, encrypt off-server copies, keep checksums, and turn on PostgreSQL WAL archiving. Do and document a timed restore. |
| Affected components | Infra/backup, systemd timer, runbook |
| Dependencies | None |
| Estimated effort | 3 to 5 developer days |
| Acceptance criteria | A clean server is restored from backup with matching file checksums; restore time and data-loss window are recorded and accepted. |
| Regression tests | Restore rehearsal; checksum check; failed-backup alert |
| Risks | Backup storage cost and access control |
| Rollback | Keep the old job running until the new one is proven |
| Business approval required | Yes, BD-10 |
| Status | Done, merged 29 Dec 2026; the server needs its key, off-server target and a recorded restore test |

### HMS-R020

**Honour every priority offered at the token desk**

| Field | Detail |
| --- | --- |
| Existing backlog ID | A7 queue priority (historic) |
| Module | Queue |
| Finding | Urgent, pregnant and disabled are offered but sorted as normal. |
| Evidence | `backend/app/api/v1/visits.py:241-243`. |
| Business impact | An urgent patient waits in normal order. |
| Priority | P1 |
| Severity | High |
| Proposed solution | One shared priority list for API and screen with an agreed order, and a visible badge. |
| Affected components | visits.py, queue_sla.py, QueuePage.tsx |
| Dependencies | None |
| Estimated effort | 1 to 2 developer days |
| Acceptance criteria | Each offered priority sorts as agreed on nurse and doctor lists. |
| Regression tests | Sorting per value, mixed queues |
| Risks | None |
| Rollback | Revert the PR |
| Business approval required | Yes, BD-11 |
| Status | Done, waiting for review; order as recommended in BD-11, not yet confirmed |

### HMS-R021

**Fix three broken calls**

| Field | Detail |
| --- | --- |
| Existing backlog ID | Memory notes, no ID |
| Module | OPD |
| Finding | Visit timing returns 500, creating a visit directly returns 500, and the doctor page asks for a status the API rejects (422) every 30 seconds. |
| Evidence | `visits.py:272-303` (Invoice not imported), `visits.py:84`, `ConsultationPage.tsx:222-223`. |
| Business impact | Turnaround report missing; "being prepared by nurse" never appears; log noise. |
| Priority | P1 |
| Severity | Medium |
| Proposed solution | Import the model, remove or repair the unused create route, and request IN_PRE_VITAL. |
| Affected components | visits.py, ConsultationPage.tsx |
| Dependencies | None |
| Estimated effort | 1 to 2 developer days |
| Acceptance criteria | All three return 2xx in a normal OPD run; no 4xx polling in the browser console. |
| Regression tests | One regression test each |
| Risks | None |
| Rollback | Revert the PR |
| Business approval required | No |
| Status | Done, waiting for review |

### HMS-R022

**Let store managers choose medicines on a purchase order**

| Field | Detail |
| --- | --- |
| Existing backlog ID | None |
| Module | Purchasing |
| Finding | The product list is empty because the store manager gets 403. |
| Evidence | `backend/app/api/v1/master_data.py:640-660`; screenshot 27. |
| Business impact | Purchase orders cannot be raised by the person whose job it is. |
| Priority | P1 |
| Severity | High |
| Proposed solution | Give store managers read access to medicine products. Show an error, not an empty list. |
| Affected components | master_data.py, PurchaseOrderPage.tsx |
| Dependencies | None |
| Estimated effort | 1 developer day |
| Acceptance criteria | A store manager raises a PO in the browser; still cannot approve it. |
| Regression tests | Role matrix; Playwright PO flow |
| Risks | None |
| Rollback | Revert the PR |
| Business approval required | No |
| Status | Done, waiting for review |

### HMS-R023

**Say honestly whether an SMS was sent**

| Field | Detail |
| --- | --- |
| Existing backlog ID | A-05b (delivery status exists) |
| Module | Messaging |
| Finding | The screen says new credentials were sent by SMS when no SMS service is set up. All 31 messages in the test run failed with no visible warning. |
| Evidence | `backend/app/api/v1/users.py:325`; UsersAdminPage; notifications table. |
| Business impact | Staff are locked out and patients miss messages unnoticed. |
| Priority | P1 |
| Severity | High |
| Proposed solution | Return the real state (queued, failed, not configured). Show a one-time password handover option for admins. Add a failed-messages panel and a daily count. |
| Affected components | users.py, doctors.py, UsersAdminPage, admin dashboard |
| Dependencies | None |
| Estimated effort | 2 to 4 developer days |
| Acceptance criteria | With no provider the screen says so and offers a safe alternative; failed messages are visible to an admin. |
| Regression tests | Configured, not configured, provider failure |
| Risks | Do not show passwords in logs |
| Rollback | Revert the PR |
| Business approval required | No |
| Status | Done, waiting for review; the server needs a Twilio account before staff messages can be sent |

### HMS-R024

**Keep unsaved medicines when leaving the prescription page**

| Field | Detail |
| --- | --- |
| Existing backlog ID | Follow-up to A-63 |
| Module | Prescription |
| Finding | Medicines typed but not saved are lost without warning. |
| Evidence | `features/doctor/PrescriptionPage.tsx`; reusable guard in `frontend/src/lib/leaveGuard.ts`. |
| Business impact | A doctor may believe a medicine was prescribed. |
| Priority | P1 |
| Severity | High |
| Proposed solution | Autosave a draft prescription and use the existing leave guard. Add a DRAFT status separate from finalised. |
| Affected components | PrescriptionPage.tsx, prescriptions.py |
| Dependencies | HMS-R002 |
| Estimated effort | 2 to 3 developer days |
| Acceptance criteria | Leaving and returning shows the same medicines; pharmacy never sees a draft. |
| Regression tests | Leave, refresh, sign out, session expiry |
| Risks | None significant |
| Rollback | Revert the PR |
| Business approval required | No |
| Status | Done, waiting for review |

### HMS-R025

**Do not lock out the hospital behind one internet address**

| Field | Detail |
| --- | --- |
| Existing backlog ID | A-23 (nginx example) |
| Module | Security |
| Finding | Login and token refresh allow 10 requests a minute per IP with a burst of 5. |
| Evidence | `infra/nginx/hms-site.conf.example:11` and `:56`. |
| Business impact | At shift change staff behind one router may be refused. |
| Priority | P1 |
| Severity | High |
| Proposed solution | Keep a strict limit per account (already exists) and raise the per-IP limit for the hospital address. Give refresh its own limit. |
| Affected components | Nginx example, runbook |
| Dependencies | None |
| Estimated effort | 1 developer day |
| Acceptance criteria | 50 staff sign in within 5 minutes from one address; brute force on one account is still locked. |
| Regression tests | Scripted sign-in burst on staging |
| Risks | Too loose a limit; the account lock remains |
| Rollback | Restore the old config |
| Business approval required | No |
| Status | Done, waiting for review; the server needs the new nginx file |

### HMS-R026

**Upgrade libraries with known security advisories**

| Field | Detail |
| --- | --- |
| Existing backlog ID | None |
| Module | Security |
| Finding | Pillow 11.0.0, python-jose 3.3.0 and python-multipart 0.0.12 have advisories; axios has one moderate. |
| Evidence | Pip-audit and npm audit, 27 Dec. |
| Business impact | Public advisories on upload and token-handling code. |
| Priority | P1 |
| Severity | High |
| Proposed solution | Upgrade pillow to 13 or later, python-multipart and axios to fixed versions, and python-jose or a maintained JWT library. Add both audits to CI. |
| Affected components | Backend requirements, frontend package.json, CI |
| Dependencies | None |
| Estimated effort | 2 to 4 developer days |
| Acceptance criteria | Both audits report no high or critical items; full suites pass; existing sessions still validate. |
| Regression tests | Token tests, logo and picture upload, webhook signature |
| Risks | Library behaviour changes; reportlab stays at 4.2.5 by decision |
| Rollback | Pin the old versions |
| Business approval required | No |
| Status | Done, waiting for review; the server needs `pip install` and `npm ci` on the next update |

### HMS-R027

**Add error tracking and alerts**

| Field | Detail |
| --- | --- |
| Existing backlog ID | A-23, A-40 (health checks only) |
| Module | Operations |
| Finding | No error tracking, metrics or alerting was found beyond health and readiness checks. |
| Evidence | `docs/GO_LIVE_RUNBOOK.md`; health routes from A-40. |
| Business impact | Failures are found by users. |
| Priority | P1 |
| Severity | High |
| Proposed solution | Structured errors with request IDs and no patient data, uptime check, alerts for 5xx rate, worker lag, dead events, disk, backup failure and failed messages. |
| Affected components | App logging, worker, server monitoring |
| Dependencies | None |
| Estimated effort | 3 to 5 developer days |
| Acceptance criteria | A forced 500, a stopped worker and a failed backup each alert a named person within 5 minutes. |
| Regression tests | Alert drill |
| Risks | Logs must not hold patient data |
| Rollback | Turn off the exporter |
| Business approval required | Yes, BD-10 |
| Status | Done, waiting for review; the server needs a chat webhook, the name of the person on call, and the drill |

### HMS-R028

**Count by the hospital day and use current lab states**

| Field | Detail |
| --- | --- |
| Existing backlog ID | A-19/A-20 (timezone helper) |
| Module | Dashboards |
| Finding | The queue summary counts visits from any day. Day starts at 05:30 IST in places. The admin lab card reads "Resulted 0" after a result is verified. |
| Evidence | `queue.py:381`, `date.today()` uses, `api/v1/admin.py:182-185`; screenshot 28. |
| Business impact | Managers see wrong numbers. |
| Priority | P1 |
| Severity | Medium |
| Proposed solution | Use `tenant_timezone()` everywhere and one shared definition for each count. |
| Affected components | queue.py, admin.py, reports |
| Dependencies | None |
| Estimated effort | 2 to 3 developer days |
| Acceptance criteria | At 00:01 and 05:29 IST the counts belong to the right day; dashboard equals the detail lists. |
| Regression tests | Boundary-time tests |
| Risks | Numbers will change; tell users |
| Rollback | Revert the PR |
| Business approval required | No |
| Status | Done, waiting for review; tell managers that the dashboard numbers change |

### HMS-R029

**Check a new hospital is fully set up before go-live**

| Field | Detail |
| --- | --- |
| Existing backlog ID | G2 checklist |
| Module | Administration |
| Finding | A new hospital has no ICD-10 list, privacy notice or formulary, and nothing says so. Consent is not asked until a notice exists. |
| Evidence | Run: fresh hospital created through the super admin API; privacy notice 404. |
| Business impact | Doctors cannot code diagnoses; consent is skipped. |
| Priority | P1 |
| Severity | High |
| Proposed solution | Setup checklist page with status per item and links; load ICD-10 by default. |
| Affected components | tenant_provisioning.py, admin page |
| Dependencies | None |
| Estimated effort | 3 to 4 developer days |
| Acceptance criteria | The checklist shows red until doctors, schedules, tariffs, ICD-10, formulary, stock, lab tests, notice, messages and payments are ready. |
| Regression tests | Fresh hospital; partly set up hospital |
| Risks | None |
| Rollback | Hide the page |
| Business approval required | No |
| Status | Done, waiting for review |

### HMS-R030

**Import MocDoc data**

| Field | Detail |
| --- | --- |
| Existing backlog ID | A-22 |
| Module | Data migration |
| Finding | No import exists. |
| Evidence | Backlog A-22 is open; no script in the repo. |
| Business impact | Without history and stock MocDoc cannot be switched off. |
| Priority | P0 |
| Severity | Critical |
| Proposed solution | Do A-22 as written: patients, doctors, schedules, future bookings, opening stock by batch, with dry run and duplicate report. |
| Affected components | Import scripts, patient_identity.py |
| Dependencies | Sample export from the hospital |
| Estimated effort | 8 to 12 developer days |
| Acceptance criteria | As in A-22, plus signed reconciliation of counts and stock value. |
| Regression tests | Dry run, repeat run, duplicates, bad rows |
| Risks | Wrong merges; keep MocDoc IDs and allow undo |
| Rollback | Restore the pre-import dump |
| Business approval required | Yes, BD-12 |
| Status | Dropped by decision of 28 Dec 2026 |

## Release 2: UI and UX modernisation

12 tasks, 44 to 66 developer days.

### HMS-R031

**Remove the old nurse dispatch panel and legacy status queries**

| Field | Detail |
| --- | --- |
| Existing backlog ID | None |
| Module | Nurse |
| Finding | "Dispatch Queue (0)" can never fill. The page makes five queries for retired statuses and offers manual closure. |
| Evidence | `features/nurse/NurseVitalsPage.tsx:7`, `:157`, `:337-343`, `:658-760`; `visits.py:401` (deprecated route). |
| Business impact | Confusing screen and wasted calls. |
| Priority | P2 |
| Severity | Medium |
| Proposed solution | Remove the panel and queries. Keep status aliases for old rows until a data check shows none remain, then remove the deprecated route. |
| Affected components | NurseVitalsPage.tsx, visits.py, visit_workflow.py:31-45 |
| Dependencies | HMS-R007 |
| Estimated effort | 2 to 3 developer days |
| Acceptance criteria | No retired status is requested; historic visits still open. |
| Regression tests | Nurse page tests; legacy row read test |
| Risks | Old rows; keep aliases |
| Rollback | Revert the PR |
| Business approval required | No |
| Status | Done, waiting for review |

### HMS-R032

**Make lists work on tablets and phones**

| Field | Detail |
| --- | --- |
| Existing backlog ID | None |
| Module | All lists |
| Finding | On a tablet the queue table hides Payment and Actions. On a phone appointment buttons are off-screen. |
| Evidence | `features/queue/QueuePage.tsx:292`; screenshots 03, 04 and 05. |
| Business impact | Reception and nurses cannot act on a tablet. |
| Priority | P1 |
| Severity | High |
| Proposed solution | Card layout below 1024 px and a scrollable table with a fixed action column above it. |
| Affected components | QueuePage, AppointmentsPage, shared table |
| Dependencies | HMS-R039 |
| Estimated effort | 4 to 6 developer days |
| Acceptance criteria | Every row action is reachable at 820 and 390 px. |
| Regression tests | Playwright at four sizes |
| Risks | None |
| Rollback | Revert the PR |
| Business approval required | No |
| Status | Done, waiting for review |

### HMS-R033

**Fix contrast and missing labels**

| Field | Detail |
| --- | --- |
| Existing backlog ID | None |
| Module | Accessibility |
| Finding | Contrast fails on every page checked. Selects, inputs and icon buttons lack names. |
| Evidence | Axe run at 1366 px: nurse 23, pharmacy 19, appointments 19, doctor 15 contrast nodes. `text-gray-400` is used 166 times. |
| Business impact | Hard to read in bright rooms and with a screen reader. |
| Priority | P2 |
| Severity | Medium |
| Proposed solution | Darken the muted text colours in one place, label every control, add axe to CI. |
| Affected components | Index.css, tailwind config, forms |
| Dependencies | HMS-R039 |
| Estimated effort | 3 to 4 developer days |
| Acceptance criteria | No axe A or AA violations on role home pages and main forms. |
| Regression tests | Axe in CI; keyboard-only run |
| Risks | Slight visual change |
| Rollback | Revert the PR |
| Business approval required | No |
| Status | Done, waiting for review |

### HMS-R034

**Show who the patient is on every card and header**

| Field | Detail |
| --- | --- |
| Existing backlog ID | None |
| Module | Patient safety |
| Finding | Cards show name and token but not UHID, age or sex. Two patients can share a name. |
| Evidence | Screenshots 11, 14, 19 and 22. |
| Business impact | Wrong-patient risk. |
| Priority | P1 |
| Severity | High |
| Proposed solution | One patient header: name, age, sex, UHID, token, allergy, consent, priority. Use it on nurse, doctor, pharmacy, lab and billing. |
| Affected components | New PatientHeader component, list responses |
| Dependencies | HMS-R004 |
| Estimated effort | 3 to 5 developer days |
| Acceptance criteria | Two identifiers are visible on every worklist card and work page. |
| Regression tests | Component tests; same-name patients |
| Risks | More data on screen; not on public displays |
| Rollback | Revert the PR |
| Business approval required | No |
| Status | Done, waiting for review |

### HMS-R035

**Put the doctor's notes first**

| Field | Detail |
| --- | --- |
| Existing backlog ID | A-28 (templates) |
| Module | Doctor |
| Finding | The chief complaint box starts at 960 px on a 768 px screen, below certificates and procedures. The nurse's complaint is not carried over. |
| Evidence | `features/doctor/ConsultationPage.tsx`; page 1,910 px tall; screenshot 15. |
| Business impact | Scrolling for every patient. |
| Priority | P1 |
| Severity | High |
| Proposed solution | Two-column work area: patient, vitals and history on the left; notes, diagnosis, medicines, tests and follow-up on the right; certificates, referral and procedures in a "More" menu; fixed Complete button. |
| Affected components | ConsultationPage.tsx split by section, PrescriptionPage.tsx |
| Dependencies | HMS-R034 |
| Estimated effort | 8 to 12 developer days |
| Acceptance criteria | Complaint box visible without scrolling at 1366x768; one-medicine consultation in 7 clicks or fewer; nurse complaint pre-filled and editable. |
| Regression tests | Autosave, leave guard, amendment, waiting for test |
| Risks | Doctors must test the layout first |
| Rollback | Layout setting during trial |
| Business approval required | Yes, BD-13 |
| Status | Done, waiting for review |

### HMS-R036

**Speed up and protect registration**

| Field | Detail |
| --- | --- |
| Existing backlog ID | PR 82 (forms) |
| Module | Reception |
| Finding | Age cannot be typed, last name is required, clicking outside loses the form, and a found duplicate cannot be chosen. |
| Evidence | `components/shared/RegisterPatientModal.tsx:32-33`, `:258`. |
| Business impact | Slow desk; false birth dates; duplicate patients. |
| Priority | P1 |
| Severity | High |
| Proposed solution | Accept age or date of birth (mark estimated), make last name optional, confirm before closing, let staff pick the existing patient. |
| Affected components | RegisterPatientModal.tsx, patients.py, AppointmentsPage |
| Dependencies | None |
| Estimated effort | 3 to 4 developer days |
| Acceptance criteria | New walk-in to token in 7 clicks or fewer; duplicate can be selected in 1 click. |
| Regression tests | Age-only patient, one-name patient, duplicate chosen |
| Risks | Estimated birth date affects age ranges; label it |
| Rollback | Revert the PR |
| Business approval required | Yes, BD-14 |
| Status | Done, waiting for review |

### HMS-R037

**Set required vitals by department**

| Field | Detail |
| --- | --- |
| Existing backlog ID | A-49 (flag ranges) |
| Module | Nurse |
| Finding | All 16 vitals fields are required for every patient. |
| Evidence | `features/nurse/NurseVitalsPage.tsx`; screenshot 12. |
| Business impact | Slow; staff may enter made-up values. |
| Priority | P1 |
| Severity | High |
| Proposed solution | Hospital setting per department: required, optional or hidden, and by age. "Not taken" with a reason. |
| Affected components | Hospital_settings, vitals.py, NurseVitalsPage.tsx |
| Dependencies | None |
| Estimated effort | 4 to 6 developer days |
| Acceptance criteria | Each department shows its own set; the server enforces it; a refusal reason is stored. |
| Regression tests | Department and age rules, bypass, BMI |
| Risks | Clinical head must approve the sets |
| Rollback | Fall back to the full set |
| Business approval required | Yes, BD-15 |
| Status | Done, waiting for review |

### HMS-R038

**Give each role its own home page**

| Field | Detail |
| --- | --- |
| Existing backlog ID | A-12b (menus) |
| Module | Navigation |
| Finding | Several roles land on a nearly empty Command Center. |
| Evidence | `frontend/src/App.tsx:82`; screenshot 23. |
| Business impact | An extra click at every sign-in. |
| Priority | P2 |
| Severity | Medium |
| Proposed solution | Role homes: reception queue, nurse station, consultation, dispensing, lab worklist, billing dues, stock alerts, admin dashboard. |
| Affected components | App.tsx, DashboardPage |
| Dependencies | HMS-R009 |
| Estimated effort | 3 to 4 developer days |
| Acceptance criteria | Every role lands on its work. |
| Regression tests | Landing per role |
| Risks | None |
| Rollback | Revert the PR |
| Business approval required | No |
| Status | Done, waiting for review |

### HMS-R039

**Build a small shared set of screen parts**

| Field | Detail |
| --- | --- |
| Existing backlog ID | None |
| Module | Design system |
| Finding | Tables, badges, dialogs and buttons are re-made per page with different colours and wording; statuses appear as "checked in" or raw codes. |
| Evidence | 290 red, green and amber text colour classes written directly in pages; screenshots 01, 19 and 22. |
| Business impact | Inconsistent and slow to change. |
| Priority | P2 |
| Severity | Medium |
| Proposed solution | Shared PageHeader, DataTable, StatusBadge, PatientHeader, FormField, ConfirmDialog, ListState and plain-language status names. Move pages over one at a time. |
| Affected components | Components/ui, all features |
| Dependencies | None |
| Estimated effort | 6 to 9 developer days |
| Acceptance criteria | New and changed pages use the shared parts; one status dictionary. |
| Regression tests | Component tests; screenshots before and after |
| Risks | Scope growth; limit to the ten parts |
| Rollback | Page by page |
| Business approval required | No |
| Status | Done, waiting for review |

### HMS-R040

**Clean up duplicate and dead links**

| Field | Detail |
| --- | --- |
| Existing backlog ID | None |
| Module | Navigation |
| Finding | Two `/cash-shift` routes exist and the first wins. Billing has a link to `/nurse`, which does not exist. |
| Evidence | `App.tsx:164-165`; `BillingPage.tsx:160`. |
| Business impact | Small; future edits may have no effect. |
| Priority | P3 |
| Severity | Low |
| Proposed solution | Remove the second route, correct the link, and add a real "page not found" screen. |
| Affected components | App.tsx, BillingPage.tsx |
| Dependencies | None |
| Estimated effort | 1 developer day |
| Acceptance criteria | One route per path; unit test fails on duplicates. |
| Regression tests | Route uniqueness test |
| Risks | None |
| Rollback | Revert the PR |
| Business approval required | No |
| Status | Done, waiting for review |

### HMS-R041

**Load screens faster**

| Field | Detail |
| --- | --- |
| Existing backlog ID | None |
| Module | Frontend performance |
| Finding | One 1,066 kB script holds every screen. |
| Evidence | Production build, 27 Dec. |
| Business impact | Slow first load on weak Wi-Fi. |
| Priority | P3 |
| Severity | Low |
| Proposed solution | Load each role's screens on demand. |
| Affected components | App.tsx, vite config |
| Dependencies | None |
| Estimated effort | 1 to 2 developer days |
| Acceptance criteria | First load script under 400 kB before compression. |
| Regression tests | Build size check in CI |
| Risks | A stale tab after deployment; add a reload prompt |
| Rollback | Revert the PR |
| Business approval required | No |
| Status | Done, waiting for review |

### HMS-R069

**Let one login hold several roles**

| Field | Detail |
| --- | --- |
| Existing backlog ID | None. Asked for on 29 Dec 2026, from the BD-07 answer |
| Module | Users and access |
| Finding | A user has exactly one role. A person who works at reception and billing needs two logins and must sign out to switch. |
| Evidence | `backend/app/models/public/user.py` (`users.role`), `require_role()` in `backend/app/core/dependencies.py`, `frontend/src/App.tsx` (`RoleGuard`). |
| Business impact | Slower work at the desk and a longer turnaround time for patients. |
| Priority | P1 |
| Severity | High |
| Proposed solution | A main role plus further roles per user, set by the hospital admin. The verified token carries them; a check passes when any of the user's roles is allowed. The menu shows the pages of all roles. Rules that restrict a role (a doctor's own patients, the smaller lists for nurse and reception) are decided one by one. |
| Affected components | users table, sign-in and tokens, `require_role` and about 60 direct role checks, user admin page, menu and route guards, audit log |
| Dependencies | The planned Release 1 tasks first |
| Estimated effort | 6 to 10 developer days |
| Acceptance criteria | One login with reception and billing registers a patient, takes a payment and gives a refund without signing out. Removing a role works at once. A user with one role sees and can do exactly what they could before. The audit log names the role that allowed the action. |
| Regression tests | Role matrix for one role and for pairs, removing a role during a session, privilege escalation, separation rules |
| Risks | High: sign-in and every permission check. One person holding both sides of a two-person rule (discount approval, stock witness, lab verification) must still be stopped, by comparing people and not roles. Combinations with super admin are not allowed. |
| Rollback | Give each user only the main role |
| Business approval required | No; approved 29 Dec 2026. The hospital decides which roles may be combined |
| Status | Done, waiting for review. A doctor's login keeps one role |

## Release 3: Patient journey and operational completeness

16 tasks, 123 to 188 developer days.

### HMS-R042

**Finish the money screens**

| Field | Detail |
| --- | --- |
| Existing backlog ID | A-15, A-50 (APIs done) |
| Module | Billing |
| Finding | Refund, credit note, cancel bill, discount limits, part or split payment and visit statement exist in the API without screens. |
| Evidence | `billing.py:366`, `:443`, `:582`, `:617`, `:894`, `:1002`. |
| Business impact | Finance needs a developer or a workaround. |
| Priority | P0 |
| Severity | High |
| Proposed solution | Add these to the bill page with approval steps and reasons. |
| Affected components | BillingPage.tsx split, billingService.ts |
| Dependencies | HMS-R009 |
| Estimated effort | 8 to 12 developer days |
| Acceptance criteria | Each action can be done on screen by the allowed role and refused for others; day-end agrees. |
| Regression tests | Refund limits, repeat refund, split payment, approvals |
| Risks | Money errors; human review needed |
| Rollback | Hide the buttons |
| Business approval required | Yes, BD-07 |
| Status | Done, waiting for review |

### HMS-R043

**Manage tariffs on screen and bill from them**

| Field | Detail |
| --- | --- |
| Existing backlog ID | A-13 (API done) |
| Module | Billing |
| Finding | No screen for services, prices or rate plans. Bill lines are free text. |
| Evidence | `api/v1/tariff.py`; no matching frontend feature. |
| Business impact | Prices differ by cashier. |
| Priority | P0 |
| Severity | High |
| Proposed solution | Tariff admin screen, price history, and a service picker on the bill. Free text only with permission. |
| Affected components | New admin feature, BillingPage.tsx |
| Dependencies | HMS-R042 |
| Estimated effort | 5 to 8 developer days |
| Acceptance criteria | A price change applies from its date; bills show the service code. |
| Regression tests | Dates, rate plans, GST |
| Risks | Wrong opening tariff; finance signs it off |
| Rollback | Keep free text available |
| Business approval required | Yes, BD-06 |
| Status | Done, waiting for review |

### HMS-R044

**Send each department's money to its own account**

| Field | Detail |
| --- | --- |
| Existing backlog ID | A-43, A-39 |
| Module | Payments |
| Finding | One Razorpay account per hospital. Pharmacy, lab and hospital may need different accounts. |
| Evidence | `services/razorpay_keys.py`; backlog A-43 has no acceptance criteria. |
| Business impact | Settlement and tax records mix. |
| Priority | P1 |
| Severity | High |
| Proposed solution | Choose the connection by facility and department at order time. Store it on the payment. Webhook and refund use the same connection. Block mixed bills or split them by department. |
| Affected components | razorpay_keys.py, invoice_payments.py, webhooks, cash_shifts.py |
| Dependencies | HMS-R042, HMS-R043 |
| Estimated effort | 8 to 12 developer days |
| Acceptance criteria | A pharmacy payment settles to the pharmacy account; refund goes back through it; reports split by account. |
| Regression tests | Missing account, wrong webhook secret, mixed bill, refund |
| Risks | High-risk: payments |
| Rollback | Fall back to the hospital account |
| Business approval required | Yes, BD-16 |
| Status | Done, waiting for review |

### HMS-R045

**Add an authorised way to skip pre-vitals**

| Field | Detail |
| --- | --- |
| Existing backlog ID | None |
| Module | OPD workflow |
| Finding | The canonical flow allows an audited bypass, but no code provides one. |
| Evidence | Search for "bypass" in backend/app finds no visit bypass; doctor start returns 400. |
| Business impact | An urgent patient waits, or staff enter false vitals. |
| Priority | P1 |
| Severity | High |
| Proposed solution | Allowed roles may send a patient direct to the doctor with a reason; the chart shows "vitals not taken". |
| Affected components | visit_workflow.py, vitals.py, queue and doctor pages |
| Dependencies | HMS-R001 |
| Estimated effort | 2 to 4 developer days |
| Acceptance criteria | Bypass needs role and reason, is audited, and shows on the chart. |
| Regression tests | Role, reason, later vitals |
| Risks | Overuse; report monthly |
| Rollback | Turn off by setting |
| Business approval required | Yes, BD-17 |
| Status | Done, waiting for review |

### HMS-R046

**Let managers read the audit log**

| Field | Detail |
| --- | --- |
| Existing backlog ID | A-38 (recording done) |
| Module | Audit |
| Finding | Audit rows are written but there is no screen. An auditor role is named in migrations but cannot be created. |
| Evidence | `users.py:27`; migration 0088; no audit route. |
| Business impact | Incidents need database access. |
| Priority | P2 |
| Severity | Medium |
| Proposed solution | Read-only search by patient, user, date and action. Add the auditor role. |
| Affected components | New route and page, users.py |
| Dependencies | None |
| Estimated effort | 4 to 6 developer days |
| Acceptance criteria | Search returns who changed what; viewing is itself audited; other roles 403. |
| Regression tests | Role, tenant, paging |
| Risks | Patient data on screen; restrict |
| Rollback | Hide the page |
| Business approval required | Yes, BD-18 |
| Status | Done, waiting for review |

### HMS-R047

**Open online booking**

| Field | Detail |
| --- | --- |
| Existing backlog ID | A-24, A-25 |
| Module | Patient access |
| Finding | Public API base exists; booking does not. |
| Evidence | Backlog A-24 and A-25 open. |
| Business impact | MocDoc advertises online booking. |
| Priority | P1 |
| Severity | High |
| Proposed solution | As in A-24 and A-25. |
| Affected components | Api/public, website |
| Dependencies | Messaging live |
| Estimated effort | 12 to 18 developer days |
| Acceptance criteria | As in A-24. |
| Regression tests | As in A-24, plus rate limits |
| Risks | Abuse; one-time codes and limits |
| Rollback | Turn off per hospital |
| Business approval required | No |
| Status | Done |

### HMS-R070

**Take payment for lab tests before the lab starts**

| Field | Detail |
| --- | --- |
| Existing backlog ID | None |
| Module | Billing, laboratory |
| Finding | Lab tests were billed when the results were verified, after the work; nothing stopped an unpaid test. |
| Evidence | verify_lab_results in backend/app/api/v1/lab.py was the only caller of create_lab_invoice_if_needed. |
| Business impact | Tests done and never paid. |
| Priority | P1 |
| Severity | High |
| Proposed solution | A list of tests to bill at the billing desk, a separate lab bill, and a lab that waits for the payment. |
| Dependencies | HMS-R018, HMS-R044 |
| Acceptance criteria | No sample is taken for an unpaid OPD test, except for an emergency; no test is billed twice. |
| Regression tests | Payment, part payment, later tests, emergency, decline, two desks at once |
| Rollback | Setting "When the lab may start" |
| Business approval required | Given 1 Jan 2027 |
| Status | Done, waiting for review |

### HMS-R048

**Add self check-in**

| Field | Detail |
| --- | --- |
| Existing backlog ID | A-44, A-24 |
| Module | Patient access |
| Finding | Kiosk devices exist in the API without an admin screen or check-in flow. |
| Evidence | `tenants.py:211-255`. |
| Business impact | Queue at the desk. |
| Priority | P3 |
| Severity | Low |
| Proposed solution | As in A-44 after its criteria are written. |
| Affected components | Kiosk pages |
| Dependencies | HMS-R047 |
| Estimated effort | 6 to 9 developer days |
| Acceptance criteria | Set in planning. |
| Regression tests | Set in planning |
| Risks | Wrong patient checked in; confirm two identifiers |
| Rollback | Turn off devices |
| Business approval required | Yes, BD-19 |
| Status | Proposed, not started |

### HMS-R049

**Prove reminders and collect feedback**

| Field | Detail |
| --- | --- |
| Existing backlog ID | A-11, A-53, A-05b |
| Module | Patient messages |
| Finding | Reminders and follow-up logic exist, but no real provider was tested. Feedback has an API and no screen. |
| Evidence | `appointment_reminders.py`, `feedback.py:21`; all test messages failed because none is configured. |
| Business impact | Missed visits; no patient voice. |
| Priority | P1 |
| Severity | High |
| Proposed solution | Register templates, test on real phones, add a feedback link and results page. |
| Affected components | Integrations, templates, feedback page |
| Dependencies | Vendor account |
| Estimated effort | 4 to 6 developer days |
| Acceptance criteria | Booking, reminder, cancellation and follow-up arrive on a real phone and show as delivered. |
| Regression tests | Delivery webhook, opt-out, wrong number |
| Risks | Template approval takes time outside our control |
| Rollback | Turn off the channel |
| Business approval required | Yes, BD-20 |
| Status | Feedback done (PR 103). BD-20 decided (MSG91); messages on a real phone wait for the MSG91 account and approved templates |

### HMS-R050

**Issue proper lab reports and sample labels**

| Field | Detail |
| --- | --- |
| Existing backlog ID | A-34 (pharmacy barcode) |
| Module | Laboratory |
| Finding | No branded lab report PDF or sample barcode was found. |
| Evidence | `lab.py:473` returns uploaded files only. |
| Business impact | Reports typed elsewhere. |
| Priority | P0 |
| Severity | High |
| Proposed solution | Versioned PDF with ranges, flags, technician and verifier; barcode label; send by link. |
| Affected components | Lab report service, LabPage |
| Dependencies | HMS-R017, HMS-R018 |
| Estimated effort | 7 to 10 developer days |
| Acceptance criteria | A verified order prints a report with flags; a correction creates a new version. |
| Regression tests | Versions, flags, access |
| Risks | Layout needs lab sign-off |
| Rollback | Keep upload |
| Business approval required | Yes, BD-04 |
| Status | Done, waiting for review; the layout needs the lab head's yes. BD-04 default used (a second person verifies, when the hospital turns it on) |

### HMS-R051

**Set waiting time by department**

| Field | Detail |
| --- | --- |
| Existing backlog ID | A-42 |
| Module | Patient routing |
| Finding | One presentation window for all departments. |
| Evidence | Backlog A-42; `patient_routing.py:63-72`. |
| Business impact | Lab and pharmacy patients expire at the wrong time. |
| Priority | P2 |
| Severity | Medium |
| Proposed solution | As in A-42. |
| Affected components | patient_routing.py, settings |
| Dependencies | HMS-R007 |
| Estimated effort | 2 to 3 developer days |
| Acceptance criteria | As in A-42. |
| Regression tests | As in A-42 |
| Risks | None |
| Rollback | Fall back to the hospital value |
| Business approval required | Yes, BD-05 |
| Status | Done, waiting for review. BD-05 default used (HMS-R007); no department has its own time until an administrator sets one |

### HMS-R052

**Insurance, TPA and corporate credit**

| Field | Detail |
| --- | --- |
| Existing backlog ID | A-30 |
| Module | Billing |
| Finding | The Insurance button only marks a bill paid. |
| Evidence | `BillingPage.tsx:22`; no claim model. |
| Business impact | Unpaid claims look like income. |
| Priority | P1 |
| Severity | High |
| Proposed solution | As in A-30 after criteria are written. |
| Affected components | New billing area |
| Dependencies | HMS-R042 |
| Estimated effort | 20 to 30 developer days |
| Acceptance criteria | Set in planning. |
| Regression tests | Pre-auth, part approval, rejection, co-pay |
| Risks | Payer rules vary |
| Rollback | Keep the button hidden |
| Business approval required | Yes, BD-21 |
| Status | Left out: the hospital has no insurance in OPD (BD-21, 1 January 2027) |

### HMS-R053

**Packages, doctor share, Tally and pharmacy barcodes**

| Field | Detail |
| --- | --- |
| Existing backlog ID | A-31, A-32, A-33, A-34 |
| Module | Finance and stock |
| Finding | Not built. |
| Evidence | Backlog items open. |
| Business impact | Manual spreadsheets remain. |
| Priority | P2 |
| Severity | Medium |
| Proposed solution | As in each task; plan them separately. |
| Affected components | Billing, reports, pharmacy |
| Dependencies | HMS-R043 |
| Estimated effort | 20 to 30 developer days |
| Acceptance criteria | Set per task. |
| Regression tests | Set per task |
| Risks | None yet |
| Rollback | Per task |
| Business approval required | Yes, BD-21 |
| Status | Packages (A-31, with health cards) and doctor share (A-32) and the Tally file (A-33) done, waiting for review; a trial import in a real Tally is open. Pharmacy barcodes (A-34) not started |

### HMS-R054

**Connect to ABDM**

| Field | Detail |
| --- | --- |
| Existing backlog ID | A-35 |
| Module | National health network |
| Finding | Not built. |
| Evidence | Backlog A-35 open. |
| Business impact | May be needed for schemes and expected by patients. |
| Priority | P2 |
| Severity | Medium |
| Proposed solution | Sandbox first: ABHA linking and Scan and Share. |
| Affected components | Integration service |
| Dependencies | HMS-R030 |
| Estimated effort | 15 to 25 developer days |
| Acceptance criteria | Set in planning. |
| Regression tests | Sandbox certification |
| Risks | Outside approval |
| Rollback | Turn off |
| Business approval required | Yes, BD-22 |
| Status | Proposed, not started |

### HMS-R055

**Harden the browser session**

| Field | Detail |
| --- | --- |
| Existing backlog ID | None |
| Module | Security |
| Finding | Login tokens are kept in browser local storage and the site has no content security policy. |
| Evidence | `features/auth/authStore.ts`; `infra/nginx/hms-site.conf.example`. |
| Business impact | A script injection could steal a session. |
| Priority | P2 |
| Severity | Medium |
| Proposed solution | Add a policy in report-only mode, then enforce. Move the refresh token to a secure, HTTP-only cookie. |
| Affected components | auth.py, authStore.ts, nginx |
| Dependencies | None |
| Estimated effort | 3 to 5 developer days |
| Acceptance criteria | No token readable by script except the short-lived access token; policy blocks inline script. |
| Regression tests | Login, refresh, several tabs, sign out |
| Risks | Signs everyone out once |
| Rollback | Revert |
| Business approval required | No |
| Status | Done, waiting for review. The policy is enforced at once, after the whole browser suite ran with it; a Razorpay payment is still to be tried |

### HMS-R056

**Finish stock control screens**

| Field | Detail |
| --- | --- |
| Existing backlog ID | P27 and P28 (APIs done) |
| Module | Pharmacy |
| Finding | Stock ledger, adjustment, substitution and retail setup have APIs without full screens. |
| Evidence | `pharmacy.py:836`, `:877`, `:1263`; `pharmacy_retail.py:204`. |
| Business impact | Staff cannot explain a stock difference. |
| Priority | P2 |
| Severity | Medium |
| Proposed solution | Add ledger and adjustment views with approval, and settings. |
| Affected components | Pharmacy features |
| Dependencies | HMS-R013 |
| Estimated effort | 6 to 9 developer days |
| Acceptance criteria | An adjustment needs a reason and approval and shows in the ledger. |
| Regression tests | Approval, reconciliation |
| Risks | None |
| Rollback | Hide the page |
| Business approval required | No |
| Status | Done, waiting for review |

### HMS-R057

**Bring the plans up to date**

| Field | Detail |
| --- | --- |
| Existing backlog ID | A-41 (repo hygiene) |
| Module | Documentation |
| Finding | Tasks A-13 to A-21, A-26, A-28, A-37 to A-41 and A-45 to A-47 are merged but still unticked. OPD_WORKFLOW points to a file path that does not exist. |
| Evidence | `docs/IMPLEMENTATION_BACKLOG.md`; `docs/OPD_WORKFLOW.md`; rules file is at the repo root. |
| Business impact | People plan work already done. |
| Priority | P3 |
| Severity | Low |
| Proposed solution | Tick merged tasks with PR numbers, fix paths, and link this review. |
| Affected components | Docs only |
| Dependencies | None |
| Estimated effort | 1 developer day |
| Acceptance criteria | Every merged task is ticked. |
| Regression tests | Link check |
| Risks | None |
| Rollback | Revert |
| Business approval required | No |
| Status | Proposed, not started |

## Release 4: Hospital expansion

7 tasks, 300 to 445 developer days.

### HMS-R058

**Emergency department first version**

| Field | Detail |
| --- | --- |
| Existing backlog ID | ER plan, after 5 Mar |
| Module | Emergency |
| Finding | Not built. |
| Evidence | No ER model, route or page. |
| Business impact | ER stays outside the HMS. |
| Priority | P1 |
| Severity | High |
| Proposed solution | Triage, quick registration, unknown patient, ER doctor notes, observation, transfer or discharge, medico-legal flag. |
| Affected components | New module |
| Dependencies | R1 complete |
| Estimated effort | 35 to 50 developer days |
| Acceptance criteria | Set in planning. |
| Regression tests | Triage order, unknown patient merge |
| Risks | Different flow from OPD; do not reuse OPD states |
| Rollback | Feature flag |
| Business approval required | Yes, BD-23 |
| Status | Proposed, not started |

### HMS-R059

**Admission, beds, nursing and discharge**

| Field | Detail |
| --- | --- |
| Existing backlog ID | None |
| Module | Inpatient |
| Finding | `admit-patient` exists on bills only; no bed or admission model. |
| Evidence | `billing.py:803`. |
| Business impact | About 100 beds stay on MocDoc. |
| Priority | P1 |
| Severity | High |
| Proposed solution | Admission, bed board, nursing chart, medicine chart, daily charges, deposits, discharge summary and final bill. |
| Affected components | New module |
| Dependencies | HMS-R043 |
| Estimated effort | 80 to 120 developer days |
| Acceptance criteria | Set in planning. |
| Regression tests | Bed double booking, transfers, medicine times |
| Risks | Largest item; phase it by ward |
| Rollback | Feature flag; ward by ward |
| Business approval required | Yes, BD-23 |
| Status | Proposed, not started |

### HMS-R060

**Operating theatre**

| Field | Detail |
| --- | --- |
| Existing backlog ID | None |
| Module | Theatre |
| Finding | Not built. |
| Evidence | No model or page. |
| Business impact | Theatre stays on paper or MocDoc. |
| Priority | P2 |
| Severity | High |
| Proposed solution | Schedule, checklist, consent, anaesthesia record, implants and charges. |
| Affected components | New module |
| Dependencies | HMS-R059 |
| Estimated effort | 35 to 50 developer days |
| Acceptance criteria | Set in planning. |
| Regression tests | Clashes, checklist stop points |
| Risks | Clinical sign-off |
| Rollback | Feature flag |
| Business approval required | Yes, BD-23 |
| Status | Proposed, not started |

### HMS-R061

**Intensive care**

| Field | Detail |
| --- | --- |
| Existing backlog ID | None |
| Module | ICU |
| Finding | Not built. |
| Evidence | No model or page. |
| Business impact | ICU stays on paper. |
| Priority | P2 |
| Severity | High |
| Proposed solution | Hourly chart, scores, infusions, ventilator settings; device link later. |
| Affected components | New module |
| Dependencies | HMS-R059 |
| Estimated effort | 40 to 60 developer days |
| Acceptance criteria | Set in planning. |
| Regression tests | Chart accuracy, alarms |
| Risks | High clinical risk; parallel run |
| Rollback | Feature flag |
| Business approval required | Yes, BD-23 |
| Status | Proposed, not started |

### HMS-R062

**Radiology orders and image links**

| Field | Detail |
| --- | --- |
| Existing backlog ID | None |
| Module | Radiology |
| Finding | Not built. |
| Evidence | No model or page. |
| Business impact | Scans ordered outside the HMS. |
| Priority | P2 |
| Severity | Medium |
| Proposed solution | Order, schedule, report and link to an existing image system before building one. |
| Affected components | New module, DICOM link |
| Dependencies | HMS-R050 |
| Estimated effort | 30 to 45 developer days |
| Acceptance criteria | Set in planning. |
| Regression tests | Order to report |
| Risks | Image system choice |
| Rollback | Feature flag |
| Business approval required | Yes, BD-23 |
| Status | Proposed, not started |

### HMS-R063

**Ward medicines and store requests**

| Field | Detail |
| --- | --- |
| Existing backlog ID | P32/P33 (stock moves) |
| Module | Inpatient pharmacy |
| Finding | Requisitions and transfers exist, without ward dispensing. |
| Evidence | `requisitions.py`, `p32.py`. |
| Business impact | Ward stock is not tracked. |
| Priority | P2 |
| Severity | Medium |
| Proposed solution | Ward orders, unit dose, returns, sub-store stock. |
| Affected components | Pharmacy, nursing |
| Dependencies | HMS-R059 |
| Estimated effort | 20 to 30 developer days |
| Acceptance criteria | Set in planning. |
| Regression tests | Returns, stock balance |
| Risks | Stock errors |
| Rollback | Feature flag |
| Business approval required | Yes, BD-23 |
| Status | Proposed, not started |

### HMS-R064

**Home service**

| Field | Detail |
| --- | --- |
| Existing backlog ID | B-00 to B-10 |
| Module | Home service |
| Finding | Data model and apps not started. |
| Evidence | Backlog Track B open; field API base exists from A-08. |
| Business impact | Planned launch 26 Feb. |
| Priority | P2 |
| Severity | Medium |
| Proposed solution | As in Track B. |
| Affected components | Field API, apps |
| Dependencies | HMS-R043 |
| Estimated effort | 60 to 90 developer days |
| Acceptance criteria | As in Track B. |
| Regression tests | As in Track B |
| Risks | Launch date is close |
| Rollback | Feature flag |
| Business approval required | Yes, BD-24 |
| Status | Proposed, not started |

## Release 5: Advanced capabilities

4 tasks, 96 to 175 developer days.

### HMS-R065

**Connect lab machines and other systems**

| Field | Detail |
| --- | --- |
| Existing backlog ID | None |
| Module | Interoperability |
| Finding | No HL7, FHIR or machine link found. |
| Evidence | Repo search. |
| Business impact | Results typed by hand. |
| Priority | P2 |
| Severity | Medium |
| Proposed solution | Machine gateway on the hospital network, two-way for the main analysers; FHIR where ABDM needs it. |
| Affected components | Integration service |
| Dependencies | HMS-R050 |
| Estimated effort | 30 to 50 developer days |
| Acceptance criteria | A result arrives against the right sample without typing. |
| Regression tests | Wrong sample, repeat message, machine offline |
| Risks | Machine makers' cooperation |
| Rollback | Manual entry |
| Business approval required | Yes, BD-22 |
| Status | Proposed, not started |

### HMS-R066

**AI help for doctors**

| Field | Detail |
| --- | --- |
| Existing backlog ID | A-55, A-56, A-57 |
| Module | AI |
| Finding | Built in backlog order (Release 5); not tied to the MocDoc cutover (decision 1 Jan 2027). |
| Evidence | Backlog items open; A-60 local model is live. |
| Business impact | Saves typing. |
| Priority | P3 |
| Severity | Low |
| Proposed solution | Pilot with consent; the doctor confirms every word. |
| Affected components | ConsultationPage, local or approved vendor |
| Dependencies | HMS-R035 |
| Estimated effort | 20 to 35 developer days |
| Acceptance criteria | As in A-55 to A-57. |
| Regression tests | Accuracy on approved samples |
| Risks | Privacy and wrong text |
| Rollback | Turn off |
| Business approval required | Yes, BD-25 |
| Status | Proposed, not started |

### HMS-R067

**CRM link**

| Field | Detail |
| --- | --- |
| Existing backlog ID | A-36 |
| Module | CRM |
| Finding | Outbox is ready; no consumer. |
| Evidence | Backlog A-36. |
| Business impact | Marketing lists by hand. |
| Priority | P3 |
| Severity | Low |
| Proposed solution | As in A-36, with consent. |
| Affected components | Worker consumer |
| Dependencies | Contract |
| Estimated effort | 6 to 10 developer days |
| Acceptance criteria | As in A-36. |
| Regression tests | Retry, opt-out |
| Risks | Sharing patient data |
| Rollback | Stop the consumer |
| Business approval required | Yes, BD-25 |
| Status | Proposed, not started |

### HMS-R068

**Staff and patient movement tracking**

| Field | Detail |
| --- | --- |
| Existing backlog ID | Project goal; no ID |
| Module | Smart hospital |
| Finding | Not built, and out of scope until assigned. |
| Evidence | `copilot-instructions.md` section 27. |
| Business impact | Future aim of the project. |
| Priority | P3 |
| Severity | Low |
| Proposed solution | Start with token and room events already recorded. Then a small badge or tag trial in one area. Avoid face recognition unless legal advice supports it. |
| Affected components | Event service, room list |
| Dependencies | HMS-R059 |
| Estimated effort | 40 to 80 developer days |
| Acceptance criteria | Set in planning. |
| Regression tests | Accuracy, privacy, opt-out |
| Risks | High privacy impact |
| Rollback | Stop the trial |
| Business approval required | Yes, BD-25 |
| Status | Proposed, not started |
