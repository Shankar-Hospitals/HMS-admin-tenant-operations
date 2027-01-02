# 10 Business decision register

Task numbers such as R001 mean HMS-R001 in the [backlog](07_PRIORITIZED_IMPLEMENTATION_BACKLOG.md).

25 decisions. The first eleven affect Release 1, so please answer them first. "Recommended" is my suggestion, not a decision.

Answered 28 Dec: BD-01 is B, for a doctor who is on leave or unavailable for long only; asking a colleague for a review is a separate flow. BD-12 is C, no import.

Answered 29 Dec: BD-07, only billing refunds. One person may hold more than one role; HMS-R069 builds that after the planned Release 1 tasks.

Answered 1 Jan 2027: BD-17, any nurse of the department or the doctor may skip vitals, with a reason. BD-16 in part: lab tests are on a separate bill, paid at the billing desk in reception before the lab starts (HMS-R070); medicines are paid at the pharmacy.

Already decided, so not asked again: allergy checks only; English prescription PDF; reception may take payments; procedures are billed only if the patient agrees; a patient sent for a test stays in consultation; no server-wide Razorpay fallback.

| ID | Question | Options | Recommended | For | Against | Effect on work | Depends on | Approver |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| BD-01 | May one doctor take over another's patient? | A. Never. B. With a recorded hand-over. C. Anyone in the department | B | Safe and practical | One extra step | Doctors must hand over | R003 | Medical head |
| BD-02 | How may a completed prescription be changed? | A. Never. B. Amend with a reason. C. Freely | B | Matches notes | Pharmacy must see the change | Pharmacist calls the doctor for changes | R002 | Medical head |
| BD-03 | Which lab values are critical, and who is told? | A. Lab head sets limits. B. Published defaults. C. No alerts | A, starting from B | Fits this lab | Needs time to approve | Doctor must acknowledge | R017 | Lab head, medical head |
| BD-04 | Must a second person verify lab results? | A. Always. B. Setting by shift. C. Never | B | Works at night | Less strict at night | Lab roster | R018, R050 | Lab head |
| BD-05 | May lab or pharmacy start before the patient arrives? | A. No. B. Pharmacy may prepare; lab may not. C. Both | B | Shorter wait | Some prepared stock is returned | Arrival step matters | R007, R051 | Operations head |
| BD-06 | Must patients pay before seeing the doctor? | A. Always. B. Warn only. C. By department | C, with warn as default | Flexible | More setup | Reception and billing | R009, R043 | Finance head |
| BD-07 | Who may refund, and when does a token cancel create one? | A. Billing with approval. B. Reception up to a limit. C. Admin only | A | Control | Patient waits | Billing desk | R011, R042 | Finance head |
| BD-08 | What happens to medicines not in stock, and how long is stock held? | A. Part-give, hold 30 min. B. Wait for full stock. C. Buy outside | A plus C | Patient leaves with something | Second visit for the rest | Pharmacy counter | R013, R015 | Pharmacy head |
| BD-09 | What must a pharmacy bill show? | A. Batch, expiry, maker on every line. B. Only scheduled medicines | A | One rule, easy recall | Longer bill | None | R014 | Pharmacist in charge, legal |
| BD-10 | How much data may be lost, and how long may the system be down? | A. 24 h and 1 day. B. 15 min and 4 h. C. Near zero | B | Affordable and safe | Extra storage and drills | Named on-call person | R019, R027 | Management, IT |
| BD-11 | In what order are priority patients seen? | A. Emergency, urgent, pregnant, disabled, senior, normal. B. Fewer groups. C. Doctor decides | A, doctor may override | Clear | Normal patients wait longer | Queue desk explains | R020 | Medical head |
| BD-12 | What comes over from MocDoc? | A. Patients, bookings, stock. B. A plus 12 months of visits. C. Nothing | A first, history as read-only files | Achievable | Two places for history | Keep MocDoc access | R030 | Management |
| BD-13 | Do doctors accept the new consultation layout? | A. New layout. B. Current. C. Choice per doctor in the trial | C, then A | Lower risk | Two layouts for a while | Short training | R035 | Doctors' group |
| BD-14 | May staff register with age only and one name? | A. Yes, marked estimated. B. No | A | True to real patients | Less exact age | Desk is faster | R036 | Operations head |
| BD-15 | Which vitals are required in each department? | A. Full set. B. Set by department and age. C. All optional | B | Honest data | Needs a list from each head | Nurse is faster | R037 | Department heads |
| BD-16 | How are payments split between accounts? | A. One account. B. By department, separate bills. C. By department, one bill split automatically | B first | Clear settlement and refunds | Patient may pay twice | Finance setup | R044 | Finance head |
| BD-17 | Who may skip pre-vitals? | A. Nobody. B. Doctor or senior nurse with a reason. C. Reception too | B | Safe for urgent cases | Needs monthly check | Urgent patients | R045 | Medical head |
| BD-18 | Who may read the audit log? | A. Admin. B. Admin and an auditor. C. Department heads too | B | Independent check | One more account | None | R046 | Management |
| BD-19 | Is self check-in wanted? | A. Now. B. After online booking. C. No | B | Less desk load later | Later benefit | Kiosk space | R048 | Operations head |
| BD-20 (decided 1 January 2027: A, MSG91, for SMS and WhatsApp; messages as listed in `docs/MSG91_TEMPLATES_SHANKAR_HOSPITAL.md`) | Which message service and which messages? | A. MSG91. B. Twilio. C. Another | Use the hospital's current account | Built for both | Template approval takes time | Patient contact | R049 | Operations head |
| BD-21 (decided 1 January 2027: no insurance in OPD; packages and health cards are in use; doctor share for consultants only; the accountant uses Tally) | Are insurance, packages, doctor share and Tally used in OPD today? | A. Yes, needed at cutover. B. After. C. No | Decide from actual use | Avoids surprise | May move the date | Finance | R052, R053 | Finance head |
| BD-22 | When to join ABDM and connect lab machines? | A. Before cutover. B. After. C. Not now | B, unless a scheme or the lab needs it | Keeps focus | Typing continues | Lab | R054, R065 | Management, lab head |
| BD-23 | What follows OPD? | A. Emergency then inpatient. B. Inpatient first. C. Both | A | Smaller step first | MocDoc stays longer for beds | Large change | R058 to R063 | Management |
| BD-24 | Keep the 26 February home service date? | A. Keep. B. Move after OPD cutover. C. Manual version first | B | OPD safety first | Later income | Home care team | R064 | Management |
| BD-25 | Which AI, CRM and tracking trials are acceptable? | A. None. B. One at a time with consent. C. All | B | Controlled | Slower | Privacy notices | R066 to R068 | Management, legal |
