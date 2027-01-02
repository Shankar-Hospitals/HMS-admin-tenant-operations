# MSG91 WhatsApp and SMS templates for HMS — Shankar Hospital

As of 1 Jan 2027 (first version 2 Dec 2026). Shared copy: https://claude.ai/artifact/Dtp1twyYtzrfYFoEXJ2eGa

MSG91 is the message service HMS uses for patient SMS and WhatsApp (decided 1 January 2027). Register 11 WhatsApp templates and 12 SMS templates in the hospital's own MSG91 account. Every SMS template also needs a DLT registration first. HMS sends patient messages only from these approved templates, never as free text.

- **WhatsApp (11):** templates 1 to 9, 11 and 12 below, category Utility.
- **SMS (12):** templates 1 to 9, 11 and 12, plus template 10, the patient sign-in code (OTP).
- **Order of sending:** HMS tries WhatsApp first and falls back to SMS, so register both versions.
- **Start with these four:** 1, 2, 4 and 10. They cover booking, reminder, cancellation and sign-in, which is enough for the first test on a real phone.
- **Language:** start with English. Other languages can be added later as extra versions of the same template.

If a template is missing, HMS does not send that message and records the reason on the notification.

⚠️ **SMS templates with plain `{#var#}` are no longer enough.** TRAI now requires each variable to carry a tag that says what it holds, and messages that fail the check are rejected ([TRAI direction, 18 November 2025](https://trai.gov.in/sites/default/files/2025-11/Directions_18112025_0.PDF)). Any template already registered from the 2 December list must be changed. The SMS texts below use the new tags and at most 3 variables, because more needs a written reason ([Fast2SMS guide](https://www.fast2sms.com/help/dlt-template-format/)). WhatsApp texts are not affected.

## Templates to register

The variables must appear in the template text in the order shown. HMS fills them in the order you enter them on Message Templates. SMS leaves out the patient name to stay within 3 variables.

| # | HMS key | When it is sent | WhatsApp variables, in order | SMS variables, in order |
| --- | --- | --- | --- | --- |
| 1 | `appt_confirmed` | Appointment booked or confirmed | patient_name, appointment_date, appointment_time, doctor_name | appointment_date, appointment_time, doctor_name |
| 2 | `appt_reminder` | Day before, and 2 hours before | patient_name, appointment_date, appointment_time, doctor_name | appointment_date, appointment_time, doctor_name |
| 3 | `appt_rescheduled` | Appointment moved (new date and time) | patient_name, appointment_date, appointment_time, doctor_name | appointment_date, appointment_time, doctor_name |
| 4 | `appt_cancelled` | Appointment cancelled | patient_name, appointment_date, appointment_time, doctor_name | appointment_date, appointment_time, doctor_name |
| 5 | `doctor_delayed` | Doctor running late | patient_name, appointment_time, doctor_name, expected_time | appointment_time, doctor_name, expected_time |
| 6 | `doctor_unavailable` | Doctor cannot attend | patient_name, appointment_date, appointment_time, doctor_name (with 3 buttons) | appointment_date, appointment_time, doctor_name |
| 7 | `doctor_available` | Doctor disruption undone; appointment stands | patient_name, appointment_date, appointment_time, doctor_name | appointment_date, appointment_time, doctor_name |
| 8 | `patient_welcome` | New patient registered | patient_name, uhid | uhid |
| 9 | `prescription_ready` | Prescription finalised | patient_name, doctor_name (PDF attached) | doctor_name, document_link |
| 10 | `otp` | Patient sign-in code | Not used | Uses MSG91's OTP service (##OTP##) |
| 11 | `feedback_request` | After the visit, when patient feedback is turned on | patient_name, doctor_name, feedback_link | doctor_name, feedback_link |
| 12 | `lab_report_ready` | When the lab presses Send | patient_name (PDF attached) | document_link |

Values HMS sends: patient first name; date as `05 Dec 2026`; time as `02:30 PM`; the doctor's full name as stored in HMS. The `hospital_name` variable is also available, but writing the hospital name into the text is simpler (see the rules section).

## Suggested wording

The wording can be changed, but keep the variables in the same order, and do not end an SMS with a variable. Each template is shown in three forms: DLT, the MSG91 SMS template, and the MSG91 WhatsApp template.

1. **Appointment confirmed** (`appt_confirmed`)
   - DLT: `Your appointment at Shankar Hospital is confirmed for {#alphanumeric#} at {#alphanumeric#} with {#alphanumeric#}. Thank you.`
   - MSG91 SMS: `Your appointment at Shankar Hospital is confirmed for ##var1## at ##var2## with ##var3##. Thank you.`
   - WhatsApp: `Dear {{1}}, your appointment at Shankar Hospital is confirmed for {{2}} at {{3}} with {{4}}.`
2. **Appointment reminder** (`appt_reminder`)
   - DLT: `Reminder: your appointment at Shankar Hospital is on {#alphanumeric#} at {#alphanumeric#} with {#alphanumeric#}. Thank you.`
   - MSG91 SMS: `Reminder: your appointment at Shankar Hospital is on ##var1## at ##var2## with ##var3##. Thank you.`
   - WhatsApp: `Reminder: Dear {{1}}, your appointment at Shankar Hospital is on {{2}} at {{3}} with {{4}}.`
3. **Appointment rescheduled** (`appt_rescheduled`)
   - DLT: `Your appointment at Shankar Hospital has been moved to {#alphanumeric#} at {#alphanumeric#} with {#alphanumeric#}. Thank you.`
   - MSG91 SMS: `Your appointment at Shankar Hospital has been moved to ##var1## at ##var2## with ##var3##. Thank you.`
   - WhatsApp: `Dear {{1}}, your appointment at Shankar Hospital has been moved to {{2}} at {{3}} with {{4}}.`
4. **Appointment cancelled** (`appt_cancelled`)
   - DLT: `Your appointment at Shankar Hospital on {#alphanumeric#} at {#alphanumeric#} with {#alphanumeric#} has been cancelled.`
   - MSG91 SMS: `Your appointment at Shankar Hospital on ##var1## at ##var2## with ##var3## has been cancelled.`
   - WhatsApp: `Dear {{1}}, your appointment at Shankar Hospital on {{2}} at {{3}} with {{4}} has been cancelled.`
5. **Doctor running late** (`doctor_delayed`)
   - DLT: `For your {#alphanumeric#} appointment at Shankar Hospital, {#alphanumeric#} is running late. The new expected time is {#alphanumeric#}. Thank you for waiting.`
   - MSG91 SMS: `For your ##var1## appointment at Shankar Hospital, ##var2## is running late. The new expected time is ##var3##. Thank you for waiting.`
   - WhatsApp: `Dear {{1}}, for your {{2}} appointment, {{3}} is running late. New expected time: {{4}}. Shankar Hospital`
6. **Doctor unavailable** (`doctor_unavailable`)
   - DLT: `Your appointment at Shankar Hospital on {#alphanumeric#} at {#alphanumeric#} cannot go ahead as {#alphanumeric#} is unavailable. Please call us to reschedule.`
   - MSG91 SMS: `Your appointment at Shankar Hospital on ##var1## at ##var2## cannot go ahead as ##var3## is unavailable. Please call us to reschedule.`
   - WhatsApp: `Dear {{1}}, your appointment at Shankar Hospital on {{2}} at {{3}} cannot go ahead as {{4}} is unavailable. Please choose an option below.` Add 3 Quick Reply buttons in this order: **Reschedule**, **Another doctor**, **Cancel**.
7. **Appointment stands** (`doctor_available`)
   - DLT: `Your appointment at Shankar Hospital on {#alphanumeric#} at {#alphanumeric#} with {#alphanumeric#} will go ahead as booked.`
   - MSG91 SMS: `Your appointment at Shankar Hospital on ##var1## at ##var2## with ##var3## will go ahead as booked.`
   - WhatsApp: `Dear {{1}}, your appointment at Shankar Hospital on {{2}} at {{3}} with {{4}} will go ahead as booked.`
8. **Welcome** (`patient_welcome`)
   - DLT: `Welcome to Shankar Hospital. Your patient ID (UHID) is {#alphanumeric#}. Please keep it for your next visit.`
   - MSG91 SMS: `Welcome to Shankar Hospital. Your patient ID (UHID) is ##var1##. Please keep it for your next visit.`
   - WhatsApp: `Dear {{1}}, welcome to Shankar Hospital. Your patient ID (UHID) is {{2}}.`
9. **Prescription ready** (`prescription_ready`)
   - DLT: `Your prescription from {#alphanumeric#} at Shankar Hospital is ready. Open it here: {#url#} - Shankar Hospital`
   - MSG91 SMS: `Your prescription from ##var1## at Shankar Hospital is ready. Open it here: ##var2## - Shankar Hospital`
   - WhatsApp: header type **Document**; body `Dear {{1}}, your prescription from {{2}} at Shankar Hospital is attached.` HMS attaches the PDF as prescription.pdf.
10. **Sign-in code** (`otp`, SMS only)
    - DLT: `{#numeric#} is your Shankar Hospital sign-in code. It is valid for 5 minutes. Do not share it with anyone.`
    - MSG91: create it under **OTP** templates, not normal SMS templates: `##OTP## is your Shankar Hospital sign-in code. It is valid for 5 minutes. Do not share it with anyone.`
    - No WhatsApp version is needed.
11. **Patient feedback** (`feedback_request`)
    - DLT: `Thank you for visiting Shankar Hospital. Please tell us how your visit with {#alphanumeric#} went: {#url#} - Shankar Hospital`
    - MSG91 SMS: `Thank you for visiting Shankar Hospital. Please tell us how your visit with ##var1## went: ##var2## - Shankar Hospital`
    - WhatsApp: `Dear {{1}}, thank you for visiting {{2}} at Shankar Hospital. Please tell us how your visit went: {{3}} Your answer helps us improve.`
12. **Lab report ready** (`lab_report_ready`), for the lab's Send button
    - DLT: `Your lab report from Shankar Hospital is ready. Open it here: {#url#} - Shankar Hospital`
    - MSG91 SMS: `Your lab report from Shankar Hospital is ready. Open it here: ##var1## - Shankar Hospital`
    - WhatsApp: header type **Document**; body `Dear {{1}}, your lab report from Shankar Hospital is attached.`

## Rules and DLT checklist

| Where | Placeholder style |
| --- | --- |
| DLT portal | `{#alphanumeric#}` for names, dates, times and UHID; `{#numeric#}` for the sign-in code; `{#url#}` for links |
| MSG91 SMS template | `##var1##`, `##var2##`, … numbered in order |
| MSG91 OTP template | `##OTP##` |
| MSG91 WhatsApp template | `{{1}}`, `{{2}}`, … numbered in order; category Utility |

- **Hospital name:** write it into the text rather than using a variable. DLT approves fixed names more easily.
- **Where the tag goes:** Airtel, Jio, Vi and BSNL take the tag inside the text, as shown above. SmartPing and Tata have a separate tagging section instead ([MSG91 on variable tags](https://msg91.com/help/dlt-registration-in-india/variable-tagging-on-dlt-sms-templates)).
- **Variable length:** at most 40 characters for `{#alphanumeric#}`, and at most 120 for a link. HMS links fit (about 100 to 120 characters with `https://www.shankarhospital.in`) once the update that shortens prescription links is on the server.
- **To check first:** the rule says `{#alphanumeric#}` holds letters and numbers only. HMS sends `02:30 PM` and names such as `Dr. A Kumar`, which hold a colon and a full stop. No page we found says whether these pass, so test template 1 with **Test DLT** in MSG91 before registering the rest. If it fails, HMS needs a small change to how it writes times and names.

DLT steps (SMS only):

- [ ] Register the 6-letter sender ID (header) on the DLT portal.
- [ ] Whitelist the HMS web address used in links (URL/CTA whitelisting, as a dynamic URL) before registering templates 9, 11 and 12, or they will be refused.
- [ ] Register templates 1 to 12 as content type **Service Implicit**.
- [ ] Create each SMS template in MSG91 with its DLT template ID and the sender ID.
- [ ] Create the 11 WhatsApp templates in MSG91 and wait for Meta approval.

## Entering approved templates in HMS

Once MSG91 approves a template, add it in HMS under **Administration → Settings → Message Templates**, one row per template and channel (WhatsApp and SMS are separate rows).

| Field in HMS | What to enter |
| --- | --- |
| Message | The HMS key from the table above, e.g. `appt_confirmed` |
| Channel | WhatsApp or SMS |
| Vendor | MSG91 |
| Language | `en` |
| MSG91 WhatsApp template name / MSG91 SMS flow ID | WhatsApp: the template name. SMS: the MSG91 template (flow) ID. OTP: the MSG91 OTP template ID |
| DLT template ID | SMS only, for reference |
| Variables | The variable names in the same order as the placeholders, e.g. for SMS `appointment_date, appointment_time, doctor_name` |
| Quick-reply button codes | Template 6 WhatsApp only: `reschedule, other_doctor, cancel`, in that order |
| Has a document header (PDF) | Templates 9 and 12, WhatsApp only: ticked |

The MSG91 connection itself (Administration → Settings → Integrations) holds only the account details: the auth key and, for WhatsApp, the integrated number. Template IDs go only on Message Templates.

## Setting up MSG91, step by step

1. **DLT registration.** Register the hospital as a principal entity on one operator's DLT portal. MSG91's guide lists PAN, proof of identity and address, and GST, and an authorisation letter if the person registering is not an owner or director ([MSG91 guide](https://msg91.com/guide/steps-for-dlt-process-registration)). It puts approval at 1 to 3 days and the sender ID at 1 to 3 days more.
2. **MSG91 account.** Open it in the hospital's name and add the DLT entity ID and the sender ID to it.
3. **WhatsApp number.** In MSG91 open WhatsApp, Number, Add Number. It needs a verified Meta business account with owner access, a number that is not in use on ordinary WhatsApp, and money in the WhatsApp wallet ([MSG91 onboarding](https://msg91.com/help/whatsapp/whatsapp-number-integration---onboarding)). MSG91 also has a second way for a number already on the WhatsApp Business app.
4. **SMS templates.** Under SMS, Templates, Create Template, enter the DLT template ID, the sender ID and the text exactly as approved ([MSG91 steps](https://msg91.com/help/how-to-create-flow-id-to-send-sms-via-api)).
5. **Connection in HMS.** A hospital admin enters the auth key, a webhook secret of their own choice and the WhatsApp number on **Administration → Settings → Integrations**, and chooses MSG91 for SMS and WhatsApp. Never send the auth key by chat or email.
6. **Delivery reports.** Copy the webhook address from **View details** of that connection into MSG91, with the header `X-HMS-Webhook-Secret` holding the same webhook secret.
7. **Templates in HMS.** Enter the approved templates as described above.
8. **First test.** Book, move and cancel one appointment for a staff member's own number. Each message must arrive and show as delivered in HMS.
