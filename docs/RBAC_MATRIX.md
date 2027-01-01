# RBAC Matrix

Backend dependencies are authoritative. Frontend route and navigation guards are UX only.

| Capability | Receptionist | Nurse | Doctor | Pharmacist | Lab technician | Billing officer | Hospital admin | Super admin |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Patient search/register | Yes | No | Yes | No | No | No | Yes | Platform only |
| Register visit / queue token | Yes | No | No | No | No | No | Yes | No tenant access |
| Nurse queue / pre-vitals | No | Yes | No | No | No | No | Yes | No tenant access |
| Doctor queue / consultation | No | No | Yes | No | No | No | Yes | No tenant access |
| Prescription | No | No | Yes | Read for dispensing | No | No | Yes | No tenant access |
| Lab order/result workflow | Coordination projection only | Operational projection only | Create/read owned visits and download owned reports | No | Operate | No | Operate/audit | No tenant access |
| Pharmacy dispensing | Read | Read | No | Operate | No | No | Yes | No tenant access |
| Billing/payment | Read | Limited payment admission | No | Pharmacy billing context | No | Operate | Yes | Platform configuration only |
| Feedback read/submit | Submit/read | Submit/read | Submit/read | No | No | No | Manage | No tenant access |
| Nurse roster | No | Read own | No | No | No | No | Manage | No tenant access |
| Tenant features/plan | No | No | No | No | No | No | No | Manage platform-wide |
| User/role management | No | No | No | No | No | No | Manage tenant staff | Manage platform users/tenants |
| Audit records | No direct access | No direct access | No direct access | No direct access | No direct access | No direct access | Tenant administration scope | Platform scope |

## Roles

Every role a user account can hold. `backend/tests/test_repo_hygiene_a41.py` fails if a role in the code is missing here.

| Role id | Who | How the account is created |
| --- | --- | --- |
| `receptionist` | Receptionist | Staff Users (hospital admin) |
| `nurse` | Nurse | Staff Users |
| `doctor` | Doctor | `/api/v1/doctors/onboard` |
| `pharmacist` | Pharmacist | Staff Users |
| `lab_technician` | Lab technician | Staff Users |
| `billing_officer` | Billing officer | Staff Users |
| `hospital_admin` | Hospital admin | Staff Users or tenant provisioning |
| `store_manager` | Store manager | Staff Users |
| `operations_manager` | Operations manager | Staff Users |
| `field_staff` | Home-visit field staff | Staff Users |
| `auditor` | Auditor | Staff Users |
| `super_admin` | Platform administrator | Platform only; not tied to a tenant |

The capability table above covers the clinical and front-office roles. The other roles are described below.

### Operations manager (`operations_manager`)

Monitors operations. Sees no clinical content (prescriptions, results, consultation notes) and no billing or
revenue figures; purchase-order and stock values stay visible. `test_operations_manager_role.py` pins the
exact endpoint allow-list.

| Capability | Access |
| --- | --- |
| Dashboard | Operational counts only; no revenue or invoice figures |
| Patients, appointments, visits, queue, routing steps, feedback | Read |
| Departments, doctors, facilities, staff users, nurse departments | Read |
| Doctor schedules, exceptions and availability | Manage |
| Doctor schedule disruptions (preview, apply, undo, move appointments) | Manage |
| Nurse roster | Manage, including audit history |
| Indents (requisitions) | Create, approve and edit |
| Pharmacy stock and purchasing | View only: inventory, stock ledger, quarantine, recalls, transfers, counts, purchase orders, goods receipts, suppliers, medicine master (migration `0107`) |
| Pharmacy dispensing, pharmacy dashboard/reports, retail, billing/payment | No |
| Lab results, prescriptions, consultations | No |
| Tenant features, user/role management | No |

### Store manager (`store_manager`)

Runs pharmacy stores and procurement through Pharmacy permissions: purchase orders, goods receipts, suppliers,
inventory, stock ledger, transfers, quarantine, recalls, physical counts, alerts, dashboard and reports. Manages
indents (requisitions). No clinical, dispensing or billing access.

### Field staff (`field_staff`)

Signs in only on `/api/field/v1` with a field token. Field tokens are refused on `/api/v1` staff endpoints, and
staff login rejects the role.

### Auditor (`auditor`)

Read-only Pharmacy oversight through permissions: dashboard, reports and export, audit trail, alerts and
inventory counts. Reads the audit log (HMS-R046): in full for money, stock, staff and settings; for clinical and other
patient records only who, when and which fields. Changes nothing. The role is never combined with another one, so that
the auditor does not check their own work.

## Enforcement rules

- Every tenant route is protected by tenant context and role dependencies.
- `super_admin` uses `/api/v1/super/*` and is blocked from tenant-scoped routes.
- Doctors are filtered to their assigned doctor and department.
- Nurses are filtered to assigned departments and roster scope.
- Lab Nurse projection is limited to patient/visit coordination, ordering Doctor, test identity/sample type, collection instructions/status/timestamps, overall processing status and a verified critical-result boolean. It excludes result values, ranges, interpretation, comments, reports and financial data.
- Lab Receptionist projection is limited to patient/visit coordination, test names, collection pending/completed and overall status. It excludes all result, critical, note and report fields.
- Feature dependencies are evaluated from tenant entitlements; missing or invalid tenant context is rejected.
- The client cannot submit role, tenant, workflow status, payment state, or audit identity as an authorization override.

---

## Pharmacy Extended Permissions

The current Pharmacist/Hospital Admin capabilities remain valid. The expanded Pharmacy module introduces granular permissions using the existing authorization framework rather than frontend role-name checks.

Initial P25 permissions should be equivalent to:

- `PHARMACY_MASTER_VIEW`
- `PHARMACY_MASTER_CREATE`
- `PHARMACY_MASTER_EDIT`
- `PHARMACY_FORMULARY_MANAGE`

Future permissions should distinguish:

- pharmacy dispensing
- pharmacy manager approval
- supplier/procurement management
- GRN receiving
- inventory viewing
- stock adjustment
- stock transfer
- physical count
- variance approval
- reports/audit

Future operational roles may include `PHARMACIST`, `PHARMACY_MANAGER`, and `STORE_MANAGER`, but roles/permissions must reuse the repository's existing RBAC model and require task-level approval before schema changes.

Platform Super Admin does not automatically receive tenant clinical/pharmacy mutation rights.

## PF-1 Routing Permissions

Doctor may complete an authorized consultation and read its routing summary.
Receptionist, Nurse, and Hospital Admin may confirm presentation and record
authorized outcomes. Pharmacist, Lab Technician, and Billing Officer may
transition only their own destination steps at the authorized facility.
Super Admin has no tenant clinical-routing access.
