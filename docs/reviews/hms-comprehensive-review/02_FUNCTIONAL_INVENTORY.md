# 02 Functional inventory

Task numbers such as R001 mean HMS-R001 in the [backlog](07_PRIORITIZED_IMPLEMENTATION_BACKLOG.md).

Reviewed at commit `7b6784a` (main, after PR 85) on 27 December 2026. Paths are relative to the repository root. `api/` means `backend/app/api/v1/`, `svc/` means `backend/app/services/`, `ui/` means `frontend/src/features/`.

## How to read the status

| Code | Meaning |
| --- | --- |
| **Verified** | Fully implemented, and worked when I ran it in this review |
| **Not re-checked** | Implemented with automated tests that passed, but I did not walk through it myself |
| **Partial** | Some of the function is missing or broken |
| **Backend only** | The API exists, no screen uses it |
| **Frontend only** | The screen exists, the backend does not support it fully |
| **Conflicts with flow** | Works, but not the way the current OPD flow says |
| **Planned** | In the backlog, not built |
| **Missing** | Not built and not in the backlog |
| **N/A for OPD** | Outside the current OPD release |

A tick in the backlog was never used as proof. Several merged tasks are still unticked there (HMS-R057).

## 1. Administration

| Function | Status | Evidence | Gap |
| --- | --- | --- | --- |
| Hospital creation and features (super admin) | Verified | `api/super_admin.py:577`, `:488`; `test_phase_a2_super_admin_access_denial.py` | New hospital has no ICD-10, privacy notice or formulary (R029) |
| Tenant isolation | Verified | `test_tenant_isolation_phase1_task1.py`; cross-tenant reads gave 404 even with a forged tenant header | None found |
| Users and roles | Verified | `api/users.py:89-328` | Auditor role cannot be created (`users.py:27`, R046) |
| Forced password change, lockout, session end | Verified | `api/auth.py:325`; `test_login_lockout_a45.py`, `test_session_invalidation_phase1_task6.py` | Reset screen claims an SMS was sent (R023) |
| Unlock staff account | Backend only | `api/users.py:240` | No button found |
| Departments and doctors | Verified | `api/departments.py`, `api/doctors.py:81`; `test_doctor_management_completion.py` | None found |
| Doctor schedules and leave | Verified | `api/doctor_schedules.py:52-226`; leave slot booking gave 409 | None found |
| Doctor disruption handling | Not re-checked | `api/disruptions.py`; `test_disruptions_a12.py` | None found |
| Nurse roster and departments | Not re-checked | `api/nurse_roster.py`, `api/nurse_departments.py`; `test_nurse_roster_release_a.py` | A nurse with no department sees an empty list with no reason |
| Facilities | Backend only | `api/facilities.py`; `test_facilities_a06.py` | No screen |
| Tariffs and rate plans | Backend only | `api/tariff.py:74-249`; `test_tariff_a13.py` | R043 |
| Medicine and ICD-10 masters | Verified | `api/master_data.py`; import worked | Store manager cannot read products (R022) |
| Message providers and templates | Partial | `api/integrations.py`, `api/notification_templates.py` | No real provider tested (R049) |
| Branding | Not re-checked | `api/tenants.py:84-139`; `test_tenant_branding_self_service.py` | None found |
| Kiosk devices | Backend only | `api/tenants.py:211-255` | R048 |
| UHID series | Not re-checked | `api/uhid_settings.py`; `test_uhid_aadhaar_a21.py` | None found |
| Patient merge and undo | Not re-checked | `api/patient_merges.py`; `test_patient_merge_a52.py` | No duplicate suggestions |
| Audit trail | Backend only | `svc/audit_service.py`; `test_audit_phase16.py` | No viewer; status changes record the wrong source role (R001, R046) |
| Admin dashboard | Partial | `api/admin.py:83-225` | Lab "Resulted" uses an old status (R028) |

## 2. Front office

| Function | Status | Evidence | Gap |
| --- | --- | --- | --- |
| Patient search and registration | Verified | `api/patients.py:109-233`; `components/shared/RegisterPatientModal.tsx` | Age, last name and duplicate choice (R036) |
| Duplicate detection | Verified | Same phone gave 409 with candidates | Candidate cannot be selected on screen |
| Privacy consent | Partial | `api/privacy.py`; `test_privacy_consent_a48.py` | Skipped until a notice is set up |
| Appointment booking | Verified | `api/appointments.py:113-161` | None found |
| Capacity under load | Verified | 6 bookings for 1 seat at once: one 201, five 409 | None found |
| Reschedule, no-show, history | Not re-checked | `api/appointments.py:338-503`; `test_appointment_lifecycle_a10.py` | None found |
| Appointment cancel | Partial | `api/appointments.py:426` | Screen asks for no confirmation or reason |
| Holds and confirmation | Backend only | `api/appointments.py:172`, `:281`; `test_holds_reminders_a11.py` | Used once public booking is built |
| Check-in | Verified | `api/appointments.py:543`; second check-in gave 400 | None found |
| Walk-in token | Partial | `api/queue.py:66`; `svc/walkin_booking.py` | Double submit makes two visits (R012) |
| Token edit and cancel | Conflicts with flow | `api/queue.py:409-541` | Visit is not updated (R011) |
| Priority | Partial | `api/visits.py:241-243` | Urgent, pregnant and disabled ignored (R020) |
| Display board | Not re-checked | `/display/:tenantSchema/:displayToken`; `test_public_display_privacy_phase1_task4.py` | No real screen tested |
| Follow-up recall | Not re-checked | `api/follow_up_recalls.py`; `test_follow_up_recalls_a53.py` | Message needs a template |

## 3. Clinical

| Function | Status | Evidence | Gap |
| --- | --- | --- | --- |
| Nurse queue and call-in | Verified | `ui/nurse/NurseVitalsPage.tsx`; `test_nurse_queue_phase7.py` | Loads all closed visits (R004) |
| Pre-vitals, BMI, drafts | Verified | `api/vitals.py:68-224`; bad and missing values refused | Same required set for all departments (R037) |
| Abnormal vitals flags | Verified | `svc/vital_flags.py`; `test_vital_flags_a49.py` | None found |
| Authorised pre-vitals bypass | Missing | No code found; the flow document allows one | R045 |
| Old nurse dispatch panel | Conflicts with flow | `NurseVitalsPage.tsx:658-760` | Dead UI (R031) |
| Doctor queue and call-in | Verified | `test_doctor_queue_phase9.py` | Other doctors can start a visit through the status route (R003) |
| Consultation notes, autosave | Verified | `api/consultations.py:80-308` | Wrong doctor can edit (R003) |
| Completion | Verified | `svc/consultation_completion.py`; 5 at once: one 200, four 400 | None found |
| Amendment and versions | Verified | `svc/consultation_versions.py`; `test_consultation_versions_a47.py` | Wrong doctor can amend |
| Prescription writing | Partial | `api/prescriptions.py:274-411` | Not locked, no versions, no drafts (R002, R024) |
| Allergy check | Not re-checked | `svc/prescription_safety.py`; `test_prescription_safety_a26.py` | Drug interactions are off by decision |
| Prescription PDF | Not re-checked | `svc/prescription_document.py` | English only by decision |
| Templates | Not re-checked | `api/clinical_templates.py`; `test_clinical_templates_a28.py` | None found |
| Referral | Not re-checked | `api/referrals.py`; `test_referrals_a18.py` | None found |
| Certificates and consent forms | Not re-checked | `api/certificates.py`; `test_certificates_a27.py` | None found |
| Minor procedures | Not re-checked | `api/procedure_orders.py`; `test_procedure_orders_a29.py` | None found |
| Waiting for test | Not re-checked | `api/visits.py:375-389`; `test_waiting_for_test_a61.py` | None found |
| Patient screen and pictures | Not re-checked | `ui/patient-screen`; `test_patient_screen_a58.py`, `a59`, `a60` | Real second screen not tested |
| Patient routing (PF-1) | Partial | `svc/patient_routing.py`; `test_pf1_patient_routing.py` | R007, R008 |
| Visit timing report | Partial | `api/visits.py:272` | 500 error (R021) |

## 4. Pharmacy

| Function | Status | Evidence | Gap |
| --- | --- | --- | --- |
| Prescription queue | Partial | `api/pharmacy.py:1019` | Unlimited list (R004) |
| Dispense, earliest expiry first, bill | Verified | `svc/pharmacy_dispensing.py`; `pharmacy-p28.spec.ts` | Bill lacks batch data (R014) |
| Part dispensing and outside purchase | Backend only | `api/pharmacy.py:1229`, `:1488` | R013 |
| Substitution | Backend only | `api/pharmacy.py:1263` | R013, R056 |
| Stock hold | Partial | `svc/pharmacy_dispensing.py:524` | Never released (R015) |
| Status shortcut to "dispensed" | Conflicts with flow | `api/pharmacy.py:1079-1103` | R006 |
| Retail counter | Not re-checked | `api/pharmacy_retail.py`; `pharmacy-ra4-retail.spec.ts` | Not part of cash shifts |
| Purchase orders | Partial | `api/pharmacy.py:136-284`; approval separation worked | Store manager screen cannot pick products (R022) |
| Goods receipt and stock | Verified | `api/pharmacy.py:337-584` | None found |
| Patient and supplier returns | Not re-checked | `api/returns.py`; `pharmacy-p30-*.spec.ts` | Refund after a return has no pay-out step |
| Quarantine, recall, transfer, stock count | Not re-checked | `api/quarantine.py`, `p32.py`, `p33.py`; matching browser tests | None found |
| Dashboard, alerts, Schedule H register | Not re-checked | `api/pharmacy_dashboard.py`; `test_schedule_register_a19.py` | None found |
| Barcode scanning | Planned | A-34 | R053 |

## 5. Laboratory

| Function | Status | Evidence | Gap |
| --- | --- | --- | --- |
| Order from consultation | Verified | `svc/lab_order_service.py` | None found |
| Sample, processing, result, verify | Partial | `api/lab.py:165-366`; `test_lab_release_a.py` | Same person may do all (R018) |
| Reject and recollect | Partial | `api/lab.py:210` | No reason; no recollect button |
| Critical results | Partial | `api/lab.py:267`, `:556` | No automatic check or alert (R017) |
| Report upload | Partial | `api/lab.py:367-460` | Always fails (R016) |
| Lab report PDF | Missing | No generator found | R050 |
| Sample barcode | Missing | No code found | R050 |
| Lab billing | Verified | `svc/lab_billing_service.py` | None found |
| Analyser connection | Missing | No code found | R065 |

## 6. Billing and finance

| Function | Status | Evidence | Gap |
| --- | --- | --- | --- |
| Consultation bill and free follow-up | Verified | `api/billing.py:295`; zero-value paid bill for a free follow-up | None found |
| One bill per visit with GST lines | Verified | `svc/invoice_lines.py`; `test_invoice_lines_a14.py` | Free-text lines (R043) |
| Counter payment | Verified | `api/billing.py:443`; 6 at once: one succeeds | Refusal not shown (R010) |
| Part payment | Backend only | `api/billing.py:443` | R042 |
| Online payment (Razorpay) | Not re-checked | `test_razorpay_webhook.py`, `test_razorpay_tenant_keys_a39.py`, browser suite | No live account tested |
| Payment provider by department | Planned | A-43 | R044 |
| Bill search and dues list | Missing | `BillingPage.tsx:146` | R009 |
| Refund, credit note, cancel | Backend only | `api/billing.py:582`, `:617`, `:1002` | R042 |
| Discount approval | Verified | `api/billing.py:926-992`; self-approval gave 403 | Limits have no screen |
| Cash shift | Verified | `api/cash_shifts.py`; variance needs a remark | Reopen and list have no screen |
| Day-end and MIS reports | Verified / Not re-checked | `api/cash_shifts.py:108`; `api/mis_reports.py` | Some counts use the wrong day (R028) |
| Insurance button | Frontend only | `BillingPage.tsx:22` | Only marks paid; A-30 planned (R052) |
| Packages, doctor share, Tally | Planned | A-31, A-32, A-33 | R053 |

## 7. Patient experience

| Function | Status | Evidence | Gap |
| --- | --- | --- | --- |
| Reminders and messages | Partial | `svc/appointment_reminders.py`; `test_notifications_a05.py` | No live provider (R049) |
| Patient document link | Not re-checked | `svc/document_links.py`; `test_public_documents_a05.py` | None found |
| Feedback | Backend only | `api/feedback.py` | R049 |
| Online booking and website | Planned | A-24, A-25 | R047 |
| Patient app | Planned | B-07 | R064 |
| Self check-in | Planned | A-44 | R048 |

## 8. Hospital expansion

| Area | Status | Note |
| --- | --- | --- |
| Emergency | N/A for OPD; planned | Named in the project plan, not built |
| Inpatient, beds, nursing, discharge | N/A for OPD | Only `admit-patient` on a bill (`api/billing.py:803`) |
| Theatre, ICU, radiology | N/A for OPD | Not built |
| Home service | Planned | Track B; the field API base exists |
| ABDM, HL7, FHIR, DICOM | Planned / Missing | A-35 for ABDM; no code for the rest |
| Movement tracking | N/A for OPD | Project aim; needs its own approval |
