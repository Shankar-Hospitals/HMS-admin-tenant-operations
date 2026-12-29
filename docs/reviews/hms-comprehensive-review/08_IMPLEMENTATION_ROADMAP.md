# 08 Implementation roadmap

Task numbers such as R001 mean HMS-R001 in the [backlog](07_PRIORITIZED_IMPLEMENTATION_BACKLOG.md).

Nothing here starts without approval. Effort is in developer days including tests and review, and is an estimate. Calendar time assumes three developers working in parallel at about 4 productive days a week each.

| Release | Purpose | Tasks | Developer days | About, with 3 developers |
| --- | --- | --- | --- | --- |
| 1, pilot part | Safe to try with real patients in one department | 25 | 69 to 109 | 6 to 9 weeks |
| 1, cutover part | Safe to leave MocDoc for OPD | 5 | 17 to 27 | 1 to 2 weeks |
| 2 | Faster, clearer screens | 12 | 44 to 66 | 3 to 5 weeks |
| 3 | Complete the patient journey | 16 | 123 to 188 | 10 to 16 weeks |
| 4 | Emergency, inpatient, theatre, ICU, radiology, home | 7 | 300 to 445 | 25 to 37 weeks |
| 5 | Machines, AI, CRM, movement tracking | 4 | 96 to 175 | 8 to 15 weeks |

Releases 4 and 5 are rough sizes. They need their own planning first.

## What this means for the current dates

| Date in the plan | Reading |
| --- | --- |
| 15 January, UAT gate | Not supported on this estimate. The 14 P0 pilot tasks alone need 47 to 74 days, about 4 to 6 weeks with three developers |
| 18 January, pilot | At risk. The full pilot part needs 6 to 9 weeks with three developers. Either move the pilot or approve a smaller one: one department, day-one data, no lab files, MocDoc as fallback |
| 5 February, OPD cutover | Not supported by the evidence. The import has not begun, and the cutover part plus R042, R043, R049 and R050 adds 41 to 63 days |
| 26 February, home service | Competes for the same people. See BD-24 |

Earlier tasks in this project merged faster than these estimates suggest. Re-plan the dates from the real pace of the first five tasks.

A later cutover is safer than a cutover with open P0 items.

## Order inside Release 1

```mermaid
flowchart LR
  subgraph S1[1. Clinical safety]
    R001 --> R011
    R003 --> R002 --> R024
    R017
    R006
  end
  subgraph S2[2. Speed and visibility]
    R004 --> R005
    R004 --> R009
    R010
  end
  subgraph S3[3. Departments]
    R006 --> R007 --> R008
    R006 --> R013
    R014
    R019 --> R016
  end
  subgraph S4[4. Operations]
    R027
    R029
    R023
    R025
  end
  S1 --> PILOT[Pilot gate]
  S2 --> PILOT
  S3 --> PILOT
  S4 --> PILOT
  PILOT --> S5[Cutover: R015, R018, R026, R028, R030, R042, R043, R049, R050]
```

R012, R020, R021 and R022 are small and can fill gaps.

## First five tasks

| Order | Task | Why first |
| --- | --- | --- |
| 1 | HMS-R001 Stop hand-moved visit states | Small, and removes the easiest way to lose a patient |
| 2 | HMS-R003 Assigned doctor only | Needed by the next task |
| 3 | HMS-R002 Lock completed prescriptions | Highest clinical and legal risk |
| 4 | HMS-R004 Limit the worklists | Without it the system slows within days |
| 5 | HMS-R017 Critical lab alerts | A dangerous result can go unseen |

HMS-R006 and HMS-R019 can run beside them, because they touch other files.

## Gates

| After | Continue only when |
| --- | --- |
| Release 1, pilot part | Pilot gate in 09 is signed |
| Pilot | 5 working days with no wrong-patient event and money agreeing daily |
| Release 1, cutover part | Import figures signed; restore rehearsed; MocDoc fallback ready |
| Release 2 | UI score measured again; users rate 4 of 5 |
| Release 3 | Department payments agree with bank settlement for one month |
| Release 4 | Each ward runs in parallel before switching |

## Working rules

- One task, one branch, one pull request, as `CLAUDE.md` says.
- You merge. Tasks touching money, stock, tokens, sign-in or prescriptions need a human review.
- Do not mix Release 2 redesign into Release 1 fixes.
- Take a backup before any database change.
