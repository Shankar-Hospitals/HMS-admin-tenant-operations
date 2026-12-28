# 09 UAT and regression plan

Task numbers such as R001 mean HMS-R001 in the [backlog](07_PRIORITIZED_IMPLEMENTATION_BACKLOG.md).

Part A records what I ran in this review. Part B is the plan for the hospital.

All runs used made-up patients on throwaway databases. "API" means I called the running API. "Browser" means I used the real screens. "Suite" means the repository's own automated tests.

# Part A. Results from this review

## A1. Automated checks

| Check | Result |
| --- | --- |
| Backend tests, full run on a new database | 1,236 passed, 0 failed, 12 min 06 s |
| Frontend unit tests | 285 passed in 56 files |
| Browser tests in the repository | 57 passed, 4.2 min |
| Type check, lint, production build | Passed |
| Database upgrade from empty, 5 times | Passed |
| CI for `7b6784a` | Green |

Passing tests did not reveal most defects below, because no test covers those cases. Each fix must add one.

## A2. Main scenarios

| No. | Scenario | Expected | Actual | Result | How | Task |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | Register a new patient | Patient and UHID | Created | Pass; form issues | Browser | R036 |
| 2 | Find an existing patient | Found, no duplicate | Found | Pass | Browser | none |
| 3 | Book and check in | One visit, waiting for nurse | As expected; second check-in refused | Pass | API, Suite | none |
| 4 | Walk-in | Token, visit, bill | As expected | Pass | Browser | none |
| 5 | Pay the consultation | Paid, receipt | Works with an open shift | Pass; silent without a shift | Browser | R010 |
| 6 | Nurse call-in and vitals | Waiting for doctor | As expected | Pass | Browser | none |
| 7 | Consult and prescribe | Saved | Saved | Pass; can be changed later | Browser | R002 |
| 8 | Complete the visit | Closed, route made | As expected | Pass | Browser | none |
| 9 | Route the patient | Department sees and finishes the step | States drift | **Fail**, High | API, Browser | R007 |
| 10 | Pharmacy dispense | Stock, bill, paid | Works when all in stock; batch blank | **Partial**, High | Browser, API | R013, R014 |
| 11 | Lab order to result | Verified result reaches doctor | Works; file upload fails | **Partial**, High | API, Suite | R016 |
| 12 | Additional billing | Added once | As expected | Pass | Suite | R043 |
| 13 | Refund and recovery | Refund once, right role | API works; no screen | **Partial**, High | API | R042 |
| 14 | Follow-up and reminder | Booked, message sent | Booking and free follow-up work; messages fail, no provider set up | **Partial**, Medium | API | R049 |
| 15 | Get a document | Right file, right person | Prescription and invoice versions work; pharmacist refused invoice PDF | **Partial**, Medium | API, Suite | R014 |
| 16 | Close the cash shift | Variance explained | Remark required; report agrees | Pass | API | none |

## A3. Things that go wrong

| No. | Scenario | Expected | Actual | Result | How | Task |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | Duplicate patient | Warned | Warned with candidates | Pass | API, Browser | R036 |
| 2 | Doctor on leave | Refused | 409 | Pass | API | none |
| 3 | Session full | Refused | 409; one seat, one success | Pass | API | none |
| 4 | No nurse available | Clear message | Empty list | **Fail by source reading**, Medium | Not run | R010 |
| 5 | Incomplete vitals | Refused | Refused | Pass | API | none |
| 6 | Wrong doctor | Refused | Create refused; start, edit, amend and prescribe allowed | **Fail**, Critical | API | R003 |
| 7 | Reception closes a visit | Refused | Allowed | **Fail**, Critical | API | R001 |
| 8 | Internet lost while consulting | Notes kept, user told | Notes kept; user not told | **Partial**, Medium | Browser | R010 |
| 9 | Same walk-in sent twice | One visit | Two | **Fail**, High | API | R012 |
| 10 | Payment fails online | Bill stays unpaid | As expected in tests | Pass | Suite | none |
| 11 | Payment callback repeated | One payment | One | Pass | Suite | none |
| 12 | Medicine out of stock | Give the rest | Whole order blocked | **Fail**, High | Browser | R013 |
| 13 | Part dispensing | Part-dispensed | Works by API only | **Partial**, High | API | R013 |
| 14 | Sample rejected | Reason, recollect | No reason needed; recollect by API only | **Partial**, High | API | R018 |
| 15 | Critical lab result | Alert, second check | No alert; same person verified | **Fail**, Critical | API | R017 |
| 16 | Patient does not arrive | Listed as such | Marked, then leaves the list | **Partial**, High | API | R008 |
| 17 | Patient arrives late | Reopened | Works with the Visit ID | Pass; hard to use | API | R008 |
| 18 | Amend completed notes | Reason, versions | As expected | Pass | API | none |
| 19 | Change a completed prescription | Refused or amended | Replaced silently | **Fail**, Critical | API | R002 |
| 20 | Many completions at once | One | One 200, four 400 | Pass | API | none |
| 21 | Another hospital's data | Not found | 404 | Pass | API, Suite | none |
| 22 | Cancel a token before the doctor | Visit cancelled | Visit stays in queue | **Fail**, High | API | R011 |
| 23 | Mark dispensed by shortcut | Refused | Allowed, no stock movement | **Fail**, Critical | API | R006 |

# Part B. Plan

## B1. Setup

- A staging copy of the server with made-up data and one year of history.
- Two hospitals, two departments, two doctors, one user per role.
- Test accounts for SMS or WhatsApp and Razorpay.
- Never use real patient data.

## B2. Role UAT

| Role | Tasks to complete without help | Accept when |
| --- | --- | --- |
| Reception (2 people) | 10 walk-ins, 5 bookings, cancel, change doctor, duplicate, payment | Targets in 03 met; no wrong visit |
| Nurse (2) | 10 patients, one child, one urgent, one with a missing reading | Right fields by department |
| Doctor (3) | 10 consultations, amend, refer, send for test, hand over | No lost text; layout rated 4 of 5 |
| Pharmacist (2) | Full, part, outside, return, late patient | Stock count equals ledger |
| Lab (2) | Collect, reject, recollect, critical, verify, report | Every critical value acknowledged |
| Billing (2) | Find, part pay, refund, credit note, close shift | Day-end equals cash and provider report |
| Store (1) | Order, receive, count, adjust | Stock value agrees |
| Admin (1) | New user, tariff, message setup, reports, audit search | No developer needed |

## B3. Regression sets

| Set | Must cover | Runs |
| --- | --- | --- |
| Full OPD journey | Booking and walk-in to paid and dispensed | Every PR |
| Clinical safety | Wrong doctor, locked records, allergy, critical result, wrong patient | Every PR |
| Money | Totals, GST, repeat payment, refund limits, shift, department accounts | Every PR |
| Hospital isolation | Every new route, forged header, WebSocket, files | Every PR |
| Simultaneous use | Booking, token, stock, completion, payment on PostgreSQL | Every PR |
| Speed | List limits with 30,000 rows; load table in 05 | Weekly and before release |
| Recovery | Redis, worker, database restart; lost internet; restore from backup | Before release |
| Browsers and access | Chrome, Edge and a tablet at 4 sizes; keyboard only; axe | Before release |

## B4. Go-live acceptance

| Gate | Pass when | Signed by |
| --- | --- | --- |
| Pilot start | All Release 1 pilot tasks done; no open Critical; restore rehearsed; messages reach real phones | Medical head, IT |
| During pilot | One department, 5 working days, daily review, MocDoc kept as fallback | Department head |
| Pilot exit | No wrong-patient event, no lost record, money agrees every day, users rate 4 of 5 | Medical head, finance |
| OPD cutover | Release 1 cutover tasks, R042, R043, R049, R050 and import reconciliation done | Hospital management |
| Rollback | MocDoc can take new patients within 1 hour; export of HMS visits is ready | IT |
