# 01 Executive assessment

**Smart Hospital HMS, reviewed on 27 December 2026**
Commit `7b6784a5a114b75fcc15e6e9c7998cba9494e907`, main, after PR 85.

## Verdict

| Stage | Ready? |
| --- | --- |
| Internal testing with made-up patients | **Yes** |
| Controlled OPD pilot | **Not yet.** Ready after the 25 pilot tasks in Release 1 |
| Production OPD | **No** |
| Replacing MocDoc for OPD | **No.** Also needs data import, lab reports, refund and tariff screens, and live messages |
| Replacing MocDoc for the whole hospital | **No.** Emergency and inpatient are not built |

The base is good. The normal OPD journey works from booking to payment, hospitals are well separated, and simultaneous bookings and payments are handled correctly. The blockers are specific and can be fixed without a rewrite.

## Score

| Area | Weight | From reading the code | From running it | Target |
| --- | --- | --- | --- | --- |
| UI and UX | 20% | 6.5 | 5.9 | 9.0 |
| Business flow | 25% | 7.5 | 6.8 | 9.5 |
| OPD completeness | 20% | 7.0 | 6.4 | 9.0 |
| Clinical safety and security | 15% | 7.0 | 6.2 | 9.5 |
| Performance and scale | 10% | 5.5 | 4.4 | not set |
| Production readiness | 10% | 6.0 | 5.8 | 9.0 |
| **Weighted total** | | **6.8** | **6.1** | |

The running score is the one to use. Each area's score is the average of a short list of criteria shown in documents 03 to 06, with evidence beside each. The marks are my judgement. The code-only score is a single judgement per area.

## How mature it is

| Module | Score | State |
| --- | --- | --- |
| Doctor | 8.0 | Strong notes and versions; prescriptions not locked |
| Administration | 7.5 | Broad; some screens missing |
| Front office | 7.5 | Fast and safe booking; token changes are not |
| Nursing | 7.0 | Works; too many required fields |
| Pharmacy | 6.5 | Strong stock control; weak dispensing screen |
| Billing | 5.5 | Strong API; few screens |
| Patient experience | 5.0 | Built; not proven with real services |
| Laboratory | 4.5 | Basic steps only |

## Strengths

- Data from one hospital could not be reached from another in any test.
- One seat with six simultaneous bookings gave one booking. Six simultaneous payments gave one payment.
- Completed consultation notes keep every version and need a reason to change.
- Stock is tracked by batch, with earliest expiry given first.
- 1,236 backend, 285 frontend and 57 browser tests pass.
- Sign-in lockout, forced password change and encrypted Aadhaar are in place.

## Ten most critical findings

| No. | Finding | Task |
| --- | --- | --- |
| 1 | A receptionist can close a visit with no vitals and no doctor | R001 |
| 2 | A completed prescription can be replaced with no trace on the record | R002 |
| 3 | Any doctor can change another doctor's notes and prescription | R003 |
| 4 | Critical lab results raise no alert, and one person can enter and verify | R017, R018 |
| 5 | Main lists have no limit. The nurse screen slows within days and fails after about 55 days at 300 visits a day | R004 |
| 6 | Medicine can be marked dispensed with no stock movement or bill | R006 |
| 7 | When the server fails, staff see "no patients" or nothing at all | R010 |
| 8 | Patient documents are not in the backup | R019 |
| 9 | One missing medicine blocks the whole order, and pharmacy bills lack batch and expiry | R013, R014 |
| 10 | Billing staff cannot search for a patient, and routing does not match the departments | R007, R008, R009 |

For finding 2, the audit log does record that the prescription changed. The prescription itself shows nothing.

## What blocks go-live

**Before the pilot:** the 25 tasks marked Pilot in document 07, at 69 to 109 developer days.

**Before MocDoc is switched off for OPD:** five more Release 1 tasks, plus R042, R043, R049 and R050 from Release 3.

On these estimates the 18 January pilot is at risk, and the evidence does not support the 5 February cutover. Document 08 gives the options.

## Decisions to make first

| Decision | Recommended |
| --- | --- |
| Approve Release 1, and move the cutover date | Yes |
| BD-01 and BD-02: doctor hand-over and prescription changes | Allow both, with a record and a reason |
| BD-03: critical lab limits | Lab head approves a list |
| BD-08: short stock | Give what is there; offer outside purchase |
| BD-10: acceptable data loss and downtime | 15 minutes and 4 hours |

## Limits of this review

I tested a copy with made-up patients on a throwaway database. I did not touch the hospital server or its data. I did not test real SMS, WhatsApp, payments, printers, scanners or a second screen, watch real staff, or open MocDoc. Load figures come from a small shared machine. No application code was changed.

## Documents

| No. | Document |
| --- | --- |
| 02 | [Functional inventory](02_FUNCTIONAL_INVENTORY.md) |
| 03 | [UI and UX review](03_UI_UX_REVIEW.md) |
| 04 | [Business flow review](04_BUSINESS_FLOW_REVIEW.md) |
| 05 | [Technical and security review](05_TECHNICAL_SECURITY_REVIEW.md) |
| 06 | [Functional gap analysis](06_FUNCTIONAL_GAP_ANALYSIS.md) |
| 07 | [Implementation backlog](07_PRIORITIZED_IMPLEMENTATION_BACKLOG.md) |
| 08 | [Roadmap](08_IMPLEMENTATION_ROADMAP.md) |
| 09 | [UAT and regression plan](09_UAT_AND_REGRESSION_PLAN.md) |
| 10 | [Business decisions](10_BUSINESS_DECISION_REGISTER.md) |

Task numbers written as R001 mean HMS-R001 in document 07.
