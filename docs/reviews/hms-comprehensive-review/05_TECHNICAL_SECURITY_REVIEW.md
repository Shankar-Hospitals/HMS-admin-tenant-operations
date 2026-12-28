# 05 Technical, security and performance review

Task numbers such as R001 mean HMS-R001 in the [backlog](07_PRIORITIZED_IMPLEMENTATION_BACKLOG.md).

| Area | Score from the running app |
| --- | --- |
| Clinical safety and security | 6.2 |
| Performance and scale | 4.4 |
| Production readiness | 5.8 |

The architecture is sound and should be kept. No rewrite is needed. The urgent work is a small set of permission gaps and lists with no limit.

## 1. Architecture

| Part | Finding |
| --- | --- |
| FastAPI, PostgreSQL, Redis, React | Good fit; keep |
| One PostgreSQL schema per hospital | Works well; isolation held in every test I ran |
| Outbox and worker | Good base for messages and links to other systems |
| Workflow service | Right idea; the status route lets callers go round it |
| Database changes | One Alembic head (0127); upgrade worked on 5 empty databases |
| Large pages | Consultation, appointments and queue pages exceed 1,000 lines. That alone is not a defect. Split them only while redesigning them (R035) |
| Differences between hospital schemas | A cached-query error appeared when two hospitals had different table shapes. Restart the API after every migration and never build a hospital outside the migrations |

## 2. Security

| Criterion | Score | Evidence |
| --- | --- | --- |
| Hospital isolation | 9.0 | Cross-hospital reads gave 404, even with a forged header |
| Sign-in and sessions | 8.0 | Lockout, forced password change, session versions, sign-out |
| Role permissions | 5.0 | Status route and doctor writes (R001, R003) |
| Records cannot be changed silently | 4.5 | Notes safe, prescriptions not (R002) |
| Medicine safety | 6.5 | Allergy check and earliest-expiry stock; part-fill and holds weak |
| Lab safety | 3.0 | No critical alert, self-verification, upload broken |
| Audit | 6.5 | Events stored; wrong source role; no viewer |
| Privacy | 7.0 | Consent, encrypted Aadhaar, public display hides data; consent skipped until set up |
| Browser and web server | 6.0 | HTTPS headers present; no content policy; tokens in local storage |
| Libraries | 6.0 | Known advisories to clear (R026) |
| **Average** | **6.2** | |

### Findings

| Severity | Finding | Source | Task |
| --- | --- | --- | --- |
| Critical | Five roles can close any visit in their hospital | `backend/app/api/v1/visits.py:38`, `:304` | R001 |
| Critical | Any doctor can change another doctor's notes and prescription | `consultations.py:193`, `prescriptions.py:363` | R003 |
| Critical | Finalised prescription can be replaced | `prescriptions.py:274`, `:363` | R002 |
| Critical | "Dispensed" can be set with no stock movement | `pharmacy.py:1079` | R006 |
| High | Report upload is written for an outside file host with public links. It cannot run today | `lab.py:431-460` | R016 |
| High | Per-address sign-in limit may block a whole hospital | `infra/nginx/hms-site.conf.example:11`, `:56` | R025 |
| High | Documents stored unencrypted on one disk and not backed up | `document_storage.py:47-61`, `hms-backup.sh:35` | R019 |
| Medium | No content security policy; tokens readable by script | nginx example, `authStore.ts` | R055 |
| Medium | Library advisories: pillow 11.0.0, python-jose 3.3.0, python-multipart 0.0.12, axios | pip-audit, npm audit | R026 |
| Low | Session-expired message is technical | session dialog | R010 |

I did not do a penetration test. One by an outside tester is recommended before cutover.

## 3. The ten earlier findings

| No. | Earlier finding | Result | Evidence |
| --- | --- | --- | --- |
| 1 | Old nurse dispatch is still active | **Confirmed**, as an obsolete screen | `NurseVitalsPage.tsx:658-760`; five queries for old statuses |
| 2 | Billing closes the visit | **Partially confirmed** | Backend keeps them apart; wording at `BillingPage.tsx:193` mixes them, and billing staff can close by the status route |
| 3 | Routing needs a raw Visit ID | **Confirmed** | `PatientRoutingPage.tsx:73-81` |
| 4 | Duplicate `/cash-shift` route | **Confirmed**, low impact | `App.tsx:164-165` |
| 5 | Billing goes to `/nurse` | **Partially confirmed** | `BillingPage.tsx:160`; the unknown path falls back to the role's home |
| 6 | Document storage may lose files | **Confirmed** | One local disk; the backup leaves files out |
| 7 | Pharmacy and lab routing disagree | **Confirmed by running it** | 04, section 5 |
| 8 | Screens are too complex | **Partially confirmed** | The order of content is the problem, not the line count |
| 9 | Weak loading and error handling | **Confirmed by running it** | Screenshots 18, 21 and 26 |
| 10 | Lists do not scale | **Confirmed by measuring** | Section 4 |

None was fully resolved or a false alarm. These other faults from the 26 December review **are** resolved on main by PRs 79 to 85: notes carried to the wrong patient, prescription lost on Complete, rejected Call In, dispensing place picker, cancel without a reason, order stranded when the window closed, forms that failed silently, and lost typed notes. Browser and unit tests for them pass.

## 4. Performance

Measured on a shared 4-core container with one API process, the load generator and the database together. A real server with two processes should do better, but the growth pattern stays the same.

| Criterion | Score | Weight |
| --- | --- | --- |
| 20 users, first day | 7.0 | 1 |
| 50 users, first day | 3.5 | 2 |
| Growth of data | 1.5 | 2 |
| Booking under simultaneous use | 9.0 | 1 |
| Screen download size | 5.0 | 1 |
| **Weighted** | **4.4** | |

### Users

| Test | Typical (p50) | Slow (p95) | Errors |
| --- | --- | --- | --- |
| 20 users, first-day data | 60 ms | 517 ms | 0 |
| 50 users, first-day data | 737 ms | 7.0 s | No server errors; 58 refusals because the session was full |
| 20 users, 9,000 closed visits | not useful | 30 s | 20 timeouts |
| 50 users, 9,000 closed visits | about 10 s | timeouts | Not usable |

### Data growth

| List | Rows | Time | Size |
| --- | --- | --- | --- |
| Pharmacy orders | 30,000 | 50.1 s | 48.9 MB |
| Lab orders | 10,000 | 19.8 s | 5.5 MB |
| Bills | 30,000 | 3.2 s | 25.6 MB |
| Closed visits | 3,000 | 10.5 s | 2.3 MB |
| Closed visits | 9,000 | 31.2 s | 6.9 MB |
| Closed visits | 30,000 | Fails (500) | none |
| Queue, patients, appointments | same data | 0.06 s or less | small |

Screens ask for these lists every 30 seconds. The visit list fails for good above about 16,384 closed visits, because the query then has more than 32,767 arguments. At an assumed 300 visits a day that is about 55 days. The hospital's real daily number will move that date.

### Load test to keep (R005)

| Scenario | Users and data | Pass when |
| --- | --- | --- |
| Morning rush | 50 users, 30 min, 100 patients an hour, one year of data | p95 under 800 ms read, 1.5 s write; no 5xx |
| Sign-in rush | 50 sign-ins in 5 min from one address | No refusal |
| Last seat | 20 bookings for one seat | One success |
| Pharmacy peak | 10 pharmacists on the same 20 batches | Stock never below zero |
| Payment replies | Each callback sent 5 times | One payment |
| Live updates | 100 open screens, Redis restarted | Screens recover in 60 s |
| Long run | 20 users for 8 hours | No memory or connection growth |

## 5. Production readiness

| Criterion | Score | Evidence |
| --- | --- | --- |
| Deployment steps | 8.0 | systemd, nginx example, runbook |
| Backup and restore | 5.0 | Nightly database dump; files left out; restore not recorded |
| Monitoring | 4.0 | Health checks only |
| Tests and CI | 8.5 | 1,236 backend, 285 frontend and 57 browser tests pass; main is green |
| Migrations | 8.0 | One head; clean upgrade |
| Outside services proven live | 4.5 | SMS, WhatsApp and payments not proven here |
| MocDoc data import | 1.0 | Not started |
| Rollback and support | 7.0 | Runbook has steps; people not named |
| **Average** | **5.8** | |

The HMS server has 8 cores, according to the project notes, and shares space with the insurance app. Give each service its own memory limit and keep a second machine ready to restore onto.

## 6. Indian health and data rules

This is not legal advice. The hospital's lawyer or compliance officer must confirm each line.

| Topic | Standing | What the HMS needs |
| --- | --- | --- |
| Digital Personal Data Protection Rules, notified 14 November 2025, main duties after about 18 months ([PIB](https://pib.gov.in/PressReleasePage.aspx?PRID=2190655), [India Briefing](https://www.india-briefing.com/news/dpdp-rules-2025-india-data-protection-law-compliance-40769.html)) | Mandatory; exact dates need confirmation | Notice, consent, security measures, one year of logs, breach plan with 72-hour detail |
| Medicine bills and Schedule H1 records ([summary](https://blog.petpooja.com/finance-compliance/pharmacy-billing-software-what-chemist-bill-carry/), [Drugs Rules](https://cdsco.gov.in/opencms/resources/UploadCDSCOWeb/2022/drug_rules/Drugs%20Rules,%201945.pdf)) | Mandatory; I read the summary, not the full rules | Batch, expiry and maker (R014); H1 register kept 3 years |
| Keeping records ([summary](https://lawbhoomi.com/how-long-must-hospitals-preserve-medical-records/)) | 3 years commonly cited; longer for children and medico-legal cases; state rules vary | Retention setting and legal hold; needs confirmation |
| ABDM ([vendor article](https://nirmitee.io/blog/abdm-compliance-ab-pmjay-hospitals-2026-deadline/)) | I found no general duty for private hospitals; schemes may ask for it | R054 |
| NABH digital standards ([draft](https://portal.nabh.co/Announcement/Draft%20NABH%20Standards%20for%20HIS%20and%20EMR%20Systems%20-%2023rd%20July%202024.pdf)) | Recommended; draft not read in detail | Check before Release 3 |
| GST on hospital and pharmacy bills | Mandatory where it applies | Accountant signs off tariffs |

## 7. What I could not test

- The hospital server and its data. I did not touch them.
- Real SMS, WhatsApp, Razorpay, printers, barcode readers, second screens and tablets.
- Real staff using the screens.
- A failed online payment through a live account. The automated tests cover it.
