# 06 Functional gap analysis

Task numbers such as R001 mean HMS-R001 in the [backlog](07_PRIORITIZED_IMPLEMENTATION_BACKLOG.md).

**Completeness score: 6.4 out of 10 for OPD, from the running app.** Reception, nurse and doctor work is mostly there. Lab, billing screens and patient contact are furthest behind.

| OPD area | Score | Main gap |
| --- | --- | --- |
| Administration | 7.5 | Tariff, kiosk and audit screens |
| Front office | 7.5 | Token changes, duplicates |
| Nursing | 7.0 | Vitals by department, bypass |
| Doctor | 8.0 | Prescription drafts and locking |
| Pharmacy | 6.5 | Part dispensing |
| Laboratory | 4.5 | Reports, critical alerts, barcode |
| Billing | 5.5 | Search, refunds and tariffs on screen |
| Patient experience | 5.0 | Live messages, online booking, feedback |
| **Average** | **6.4** | |

## 1. Compared with MocDoc

MocDoc's column shows what its own website says. I did not have a MocDoc account, so none of it was tested. Sources: [MocDoc hospital system](https://mocdoc.com/hospital-management-system) and [MocDoc Hyderabad](https://mocdoc.com/india/ts/hospital-software-hyderabad).

| Function | MocDoc says | HMS today | Needed before cutover? |
| --- | --- | --- | --- |
| Online, walk-in and call-in booking | Yes | Walk-in and desk booking; online planned | Only if the hospital uses it now |
| Token and queue | Yes | Yes | Done, with fixes |
| Clinical notes, ICD-10 | Yes | Yes | Done |
| Prescriptions in local languages | Yes | English only, by decision | Hospital decision |
| Lab samples with barcode | Yes | No | Confirm with the lab |
| Two-way analyser link | Yes | No | Confirm with the lab |
| Several levels of result checking | Yes | One; same person allowed | Yes |
| Branded lab reports with ranges | Yes | No | Yes |
| Pharmacy with barcode | Yes | Stock and batch yes; barcode no | Confirm with pharmacy |
| Reorder and expiry alerts | Yes | Alerts exist | Check in UAT |
| Billing and insurance | Yes | Billing yes; insurance no | If insurance OPD patients exist |
| Packages | Yes | No | If sold today |
| Tally, SAP or Odoo link | Yes | No | Finance decision |
| WhatsApp, SMS, email | Yes | Built; not proven live | Yes |
| Doctor and patient mobile apps | Yes | No | No |
| ABDM, PM-JAY, claim exchange | Yes | No | If schemes are used |
| Inpatient, beds, theatre | Yes | No | Not for OPD; keep MocDoc for these |
| AI scribe | Yes | Planned | No |

The hospital should list the MocDoc functions it really uses. That list, not the website, decides the cutover (BD-12).

Common features in larger hospital systems, such as links to machines and image systems, are treated here as planning items. I make no claim about any other named product.

## 2. Go-live essentials for OPD

| Gap | Task |
| --- | --- |
| Safe visit states, prescriptions and doctor access | R001, R002, R003 |
| Lists that stay fast as data grows | R004, R005 |
| Pharmacy: part-fill, batch on bills, no shortcut, release of holds | R006, R013, R014, R015 |
| Lab: critical alert, report upload, sample steps | R016, R017, R018 |
| Billing search and clear errors | R009, R010 |
| Routing that matches the departments | R007, R008 |
| Backup of files, restore test, alerts | R019, R027 |
| Messages proven on real phones | R023, R049 |
| MocDoc data | R030 |
| Refund and tariff screens | R042, R043 |
| Lab report PDF | R050 |

The last two rows sit in Release 3 by type of work, but must be finished before MocDoc is switched off for OPD.

## 3. Payments by department

This is a stated business requirement. Pharmacy, lab and hospital may each need their own provider, merchant account and settlement account.

| Question | Today | Needed (R044, extends A-43) |
| --- | --- | --- |
| Which account takes the payment? | One Razorpay account per hospital | Chosen by facility and department, most specific first |
| What if none is set up? | Payment refused | Clear message; no silent use of another account |
| Which account refunds? | Hospital account | The account that took the payment, stored on the payment |
| One bill with several departments? | One payment | Split by department, or refuse mixed online payment (BD-16) |
| Provider callbacks | Checked with the hospital's key | Checked with the key of that connection |
| Day-end report | By shift | By shift and by settlement account |

## 4. After OPD

| Area | Smallest useful version | Task |
| --- | --- | --- |
| Emergency | Triage, quick registration, notes, observation, transfer | R058 |
| Inpatient | Admission, beds, nursing and medicine charts, daily charges, discharge | R059 |
| Theatre | Schedule, checklist, notes, charges | R060 |
| ICU | Hourly chart, scores, infusions | R061 |
| Radiology | Order, report, link to images | R062 |
| Ward pharmacy | Ward orders, returns, sub-stores | R063 |
| Home service | Track B | R064 |

## 5. Connections and AI

| Item | When | Note |
| --- | --- | --- |
| ABDM | Release 3 | Sandbox first; needs outside approval |
| HL7 and analysers | Release 5, earlier if the lab depends on it today | Per machine |
| FHIR | With ABDM | Only the records ABDM needs |
| DICOM | With radiology | Link before building |
| AI notes, summaries, coding | In backlog order (Release 5), not tied to cutover | Doctor confirms every result; notes should stay in the hospital or under a signed agreement |
| Movement tracking | Last | Tags before cameras; legal advice before any face recognition |
