# 03 UI and UX review

Task numbers such as R001 mean HMS-R001 in the [backlog](07_PRIORITIZED_IMPLEMENTATION_BACKLOG.md).

**Score: 5.9 out of 10 from the running app.** The target is 9. The screens are clean and consistent in tone, but staff can be misled when something fails, key actions vanish on a tablet, and the doctor and billing screens need the most work.

I ran every role in a browser at 1920x1080, 1366x768, 820x1180 and 390x844, using made-up patients. Pictures are in [screenshots](screenshots/). I did not watch real staff at work, so timing by real users is still needed.

## 1. How the score was made

Each line is my judgement against the evidence beside it. The score is the plain average.

| Criterion | Score | Evidence |
| --- | --- | --- |
| Role navigation | 7.5 | Menus are grouped by role; some roles land on an empty page |
| Patient identification | 5.0 | No UHID, age or sex on nurse, doctor, pharmacy or lab cards |
| Clicks and typing | 6.5 | See section 3 |
| Clear next step | 6.0 | Queue is clear; routing, billing and dispensing are not |
| Errors, loading and empty states | 4.0 | Failure shown as "no patients" |
| Tablet and phone | 4.5 | Actions cut off |
| Accessibility | 5.0 | Contrast fails on every page checked |
| Consistency | 6.5 | Good colour base; badges, tables and wording differ by page |
| Forms | 6.5 | Good checks; too many required fields |
| Live updates | 7.5 | WebSocket updates work; polling is heavy |
| **Average** | **5.9** | |

## 2. Screen by screen

### Reception

![Reception queue](screenshots/01-reception-queue-1366.jpg)

| Now | Recommended | Task |
| --- | --- | --- |
| Queue table with about 20 API calls to load | One call; show UHID, age and sex under the name | R005, R034 |
| Raw status such as "checked in" for every stage | Show the real stage: With nurse, With doctor, Done | R039 |
| On a tablet, Payment and Actions are cut off | Cards below 1024 px | R032 |
| Registration needs a last name and date of birth | Age or date of birth; one name allowed | R036 |
| A click outside closes the form and loses the data | Ask first | R036 |
| "Review & Confirm" works with no doctor chosen | Disable and say what is missing | R036 |

![Tablet view with Actions cut off](screenshots/03-reception-queue-tablet.jpg)

### Patient routing

![Routing as reception sees it](screenshots/09-routing-reception.jpg)

The heading is "PF-1", a project code. Cards show Visit IDs, not names. The pharmacist sees [zero patients](screenshots/10-routing-pharmacist-empty.jpg) while reception sees them all.

Recommended: tabs for *On the way*, *Arrived* and *Did not arrive*, with a search by name, phone, UHID or token, and one button per card (R008).

### Nurse

![Nurse form](screenshots/12-nurse-vitals-filled.jpg)

The form is clear and has good range checks. All 16 vitals are required for every patient, including children and eye patients. The "Dispatch Queue" panel on the right can never fill. Recommended: required vitals by department (R037), remove the panel (R031), and use that space for the patient's last visit.

### Doctor

![Consultation](screenshots/15-doctor-consultation-open.jpg)

At 1366x768 the doctor sees allergies, referral, certificates, procedures and vitals. The notes start at 960 px down. The nurse's chief complaint is not carried over.

Recommended layout:

```text
+-----------------------------------------------------------------------+
| #24 Name, 42 F, UHID | ALLERGY: Penicillin | BP 160/100 !  | 04:12    |
+----------------------+------------------------------------------------+
| Vitals and trend     | Chief complaint (from nurse, editable)         |
| Last 3 visits        | History and examination                        |
| Current medicines    | Diagnosis (ICD-10 search)                      |
| Lab results          | Medicines        [templates] [repeat last]     |
|                      | Tests | Advice | Follow-up                     |
+----------------------+------------------------------------------------+
| Saved 10:32          | More v   Send for test   [Complete visit]      |
+-----------------------------------------------------------------------+
```

Certificates, referral and procedures move under "More". Medicines move onto the same page, which also removes the lost-medicine problem (R024, R035). Test this with two or three doctors before building it.

### Pharmacy

![One item out of stock blocks the order](screenshots/20-pharmacy-short-stock-blocked.jpg)

The window shows "From prescription" where the quantity should be, a misplaced heading at the top right, and no batch, expiry, stock or price. One short item stops the whole order.

Recommended line layout (R013):

| Medicine | Prescribed | In stock | Batch and expiry | Give now | Rest |
| --- | --- | --- | --- | --- | --- |
| Paracetamol 500 | 10 | 240 | B123, 08/27 | 10 | none |
| Dolo 650 | 5 | 0 | none | 0 | Buy outside / Later / Substitute |

### Laboratory

![Lab worklist](screenshots/22-lab-worklist.jpg)

One card list holds every stage. Recommended: tabs for *To collect*, *In progress*, *To verify*, *Rejected* and *Done*, with a sample ID, test name, waiting time and arrival state. Out-of-range values turn amber and critical values red, with a required confirmation (R017, R018).

### Billing

![Billing with no search](screenshots/24-billing-no-search.jpg)

The page asks the user to search but has no search box. After a refused payment [nothing appears](screenshots/26-payment-refused-no-message.jpg). Recommended home: today's dues, a search box, shift state at the top, and the bill on the right (R009, R010, R042).

### Dashboards and administration

The [admin dashboard](screenshots/28-admin-dashboard.jpg) is useful but has a wrong lab count (R028). Each card should open the list behind it. The [purchase order](screenshots/27-store-purchase-order.jpg) screen has an empty medicine list for the store manager (R022).

## 3. Clicks measured in the browser

| Task | Now | Target | How |
| --- | --- | --- | --- |
| New walk-in to token | 9 clicks, 3 typed fields | 7 | Remember department and doctor; combine review and confirm |
| New walk-in to paid | about 12 clicks | 9 | Collect payment in the token step |
| Nurse vitals | 5 clicks, 12 typed fields | 3 clicks, fields by department | R037 |
| Consultation with one medicine | 9 clicks, 6 typed fields, long scroll | 7, no scroll | R035 |
| Dispense and bill | 5 steps | 3 | One window with one confirm |
| Find a late patient | Needs the raw Visit ID | 3 clicks | R008 |

## 4. When things go wrong

| Situation | What the screen says now | What it should say |
| --- | --- | --- |
| Pharmacy API down | [No pending pharmacy orders](screenshots/21-pharmacy-api-down.jpg) | Could not load orders. Retry |
| Doctor API down | [No patients waiting](screenshots/18-doctor-api-down.jpg) | Could not load patients. Retry |
| Payment with no open shift | Nothing | Open a cash shift to take payments |
| Internet lost while typing | Saving… | No connection. Your notes are kept and will be saved |
| Password reset without SMS set up | Sent by SMS | SMS is not set up. Give this password in person |

Typed notes did survive the lost connection and saved when it returned.

## 5. Accessibility and devices

| Check | Result |
| --- | --- |
| Colour contrast (axe, WCAG A and AA) | Fails on every page checked; nurse 23, pharmacy 19, appointments 19, doctor 15 items |
| Labels | Missing on selects in queue, nurse, appointments and prescription; inputs in billing and appointments; icon buttons |
| Page scrolls sideways | No, at any size |
| Tablet | [Queue actions hidden](screenshots/03-reception-queue-tablet.jpg) |
| Phone | [Appointment buttons off-screen](screenshots/05-appointments-mobile.jpg) |
| Screen reader, real tablets, printers | Not tested |

Automatic checks find only part of the problems. A keyboard-only run by a person is still needed.

## 6. Design system

Keep the current blue theme, Inter font, Tailwind and React. There is no reason to replace them.

| Part | Rule |
| --- | --- |
| Colour | Blue for action, green done, amber waiting, red danger only; always with a word or icon |
| Muted text | Dark enough for 4.5 to 1 contrast; stop using `text-gray-400` for text |
| Text size | 14 px or larger for work data |
| Touch size | 44 px on tablets |
| Status words | One dictionary, for example WAITING_FOR_NURSE shows "Waiting for nurse" |
| Shared parts | PageHeader, PatientHeader, DataTable, StatusBadge, ListState, ConfirmDialog, FormField, Money, DateTime, EmptyAction |
| Icons | One icon set; replace the emoji on the billing screen |

Build the parts first (R039), then move pages in this order: billing, pharmacy, doctor, nurse, reception, lab.

## 7. Proposed menus

| Role | Lands on | Menu |
| --- | --- | --- |
| Reception | Today's queue | Queue, Appointments, Patients, Collect payment, Late patients |
| Nurse | Nurse station | Station, Procedures, Roster |
| Doctor | Consultation | Consultation, Lab results, My reports |
| Pharmacist | Dispensing | Dispensing, Retail counter, Returns, Stock |
| Store manager | Stock alerts | Purchase orders, Goods receipt, Stock count, Transfers, Suppliers |
| Lab | Worklist | Worklist, Critical results, Reports |
| Billing | Today's dues | Dues, Bills, Shift, Refunds, Approvals, Reports |
| Hospital admin | Dashboard | Dashboard, Reports, Staff, Setup, Messages, Audit |

## 8. How to reach 9

The score should be measured again, not assumed, after Release 2. Accept 9 only when: no failure looks like an empty list; every action works on a tablet; axe finds no A or AA problems; the click targets above are met; and at least two real users per role rate their main task 4 out of 5 or better.

## 9. All screenshots

All patients shown are made up.

| No. | Screen |
| --- | --- |
| 01 | [Reception queue 1366](screenshots/01-reception-queue-1366.jpg) |
| 02 | [Reception queue 1920](screenshots/02-reception-queue-1920.jpg) |
| 03 | [Reception queue tablet](screenshots/03-reception-queue-tablet.jpg) |
| 04 | [Reception queue mobile](screenshots/04-reception-queue-mobile.jpg) |
| 05 | [Appointments mobile](screenshots/05-appointments-mobile.jpg) |
| 06 | [Appointments 1366](screenshots/06-appointments-1366.jpg) |
| 07 | [Walkin issue token](screenshots/07-walkin-issue-token.jpg) |
| 08 | [Register patient](screenshots/08-register-patient.jpg) |
| 09 | [Routing reception](screenshots/09-routing-reception.jpg) |
| 10 | [Routing pharmacist empty](screenshots/10-routing-pharmacist-empty.jpg) |
| 11 | [Nurse station](screenshots/11-nurse-station.jpg) |
| 12 | [Nurse vitals filled](screenshots/12-nurse-vitals-filled.jpg) |
| 13 | [Nurse tablet](screenshots/13-nurse-tablet.jpg) |
| 14 | [Doctor queue](screenshots/14-doctor-queue.jpg) |
| 15 | [Doctor consultation open](screenshots/15-doctor-consultation-open.jpg) |
| 16 | [Prescription builder](screenshots/16-prescription-builder.jpg) |
| 17 | [Consultation completed](screenshots/17-consultation-completed.jpg) |
| 18 | [Doctor api down](screenshots/18-doctor-api-down.jpg) |
| 19 | [Pharmacy queue](screenshots/19-pharmacy-queue.jpg) |
| 20 | [Pharmacy short stock blocked](screenshots/20-pharmacy-short-stock-blocked.jpg) |
| 21 | [Pharmacy api down](screenshots/21-pharmacy-api-down.jpg) |
| 22 | [Lab worklist](screenshots/22-lab-worklist.jpg) |
| 23 | [Billing dashboard empty](screenshots/23-billing-dashboard-empty.jpg) |
| 24 | [Billing no search](screenshots/24-billing-no-search.jpg) |
| 25 | [Billing visit](screenshots/25-billing-visit.jpg) |
| 26 | [Payment refused no message](screenshots/26-payment-refused-no-message.jpg) |
| 27 | [Store purchase order](screenshots/27-store-purchase-order.jpg) |
| 28 | [Admin dashboard](screenshots/28-admin-dashboard.jpg) |
| 29 | [Doctor mobile](screenshots/29-doctor-mobile.jpg) |
| 30 | [Lab tablet](screenshots/30-lab-tablet.jpg) |
